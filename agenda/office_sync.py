"""Exchange only validated office records, never the working repository's Git history."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import office_remote, state
from .office_store import OfficeError, Store, _GROUPS, _RECORD, validate


class Conflict(OfficeError):
    """Both histories must remain available for a human decision."""


def _file(store):
    return str(store.root / ".git" / "agenda-backup.json")


def _get(store):
    data = state.read(_file(store), "office_backup", dict, shared=True)
    if data == {}:
        return None
    if data is not None:
        if (data.get("office") != store.id or not isinstance(data.get("destination"), dict)
                or type(data.get("auto")) is not bool or not isinstance(data.get("covered"), dict)
                or data.get("error") not in ("", "unavailable", "conflict")
                or not isinstance(data.get("tip"), str)
                or not re.fullmatch(r"(?:[0-9a-f]{40})?", data["tip"])):
            raise OfficeError("Invalid local backup settings")
    return data


def _save(store, data):
    state.write(_file(store), {"office_backup": data}, shared=True)


def _git(root, *args, network=False):
    # Keep credential helpers for transport. Never inherit the caller's Git directory, index or hooks.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    if network:
        for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_ALLOW_PROTOCOL", "GIT_SSH"):
            if key in os.environ:
                env[key] = os.environ[key]
    else:
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_CEILING_DIRECTORIES=str(root.parent), GIT_NO_REPLACE_OBJECTS="1")
    env.setdefault("GIT_ALLOW_PROTOCOL", "https:ssh:file")
    cmd = ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false",
           "-c", "core.hooksPath=" + os.devnull, "-c", "http.followRedirects=false",
           "-c", "push.followTags=false", "-c", "fetch.fsckObjects=true", *args]
    try:
        result = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise OfficeError("Cannot reach the backup. Check Git access and retry") from None
    if result.returncode:
        raise OfficeError("Git backup operation failed. Check access or concurrent updates and retry")
    return result.stdout


def _endpoint(root, config, publishing=False):
    url = office_remote.verify(config, publishing=publishing)
    # Check Git's effective destination including pushInsteadOf before exposing any records.
    flags = ["--push"] if publishing else []
    _git(root, "config", "--local", "remote.agenda.url", url)
    try:
        actual = _git(root, "remote", "get-url", "--all", *flags, "agenda", network=True)
    finally:
        _git(root, "config", "--local", "--unset-all", "remote.agenda.url")
    if actual.splitlines() != [os.fsencode(url)]:
        raise OfficeError("Git redirects the configured destination. Refusing backup")
    return url


def _probe(root, config):
    url = _endpoint(root, config)
    refs = _git(root, "ls-remote", "--refs", "--", url, network=True).splitlines()
    for ref in refs:
        match = re.fullmatch(rb"([0-9a-f]{40})\trefs/heads/main", ref)
        if match:
            return url, match[1].decode("ascii")
    if refs:
        raise OfficeError("Expected an empty destination or an office on main")
    return url, ""


def _snapshot(root, config, expected="", last=""):
    """Fetch into an empty directory. Inspect modes and names before materializing files."""
    root.mkdir()
    _git(root, "init", "--quiet", "--template=", "-b", "main")
    url, tip = _probe(root, config)
    if not tip:
        if not expected or last:
            raise OfficeError("Backup has no office history. Check the destination")
        # Create the first manifest using the office identity, without attaching any local history.
        from uuid import uuid4
        blank = root.with_name(uuid4().hex)
        return Store(blank, create=True, initial_id=expected), tip
    _git(root, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--", url, "refs/heads/main", network=True)
    if _git(root, "rev-parse", "FETCH_HEAD").strip().decode("ascii") != tip:
        raise OfficeError("Backup changed during fetch. Retry synchronization")
    if last:
        _git(root, "merge-base", "--is-ancestor", last, tip)
        if _git(root, "diff", "--no-renames", "--name-only", "--diff-filter=DMT", last, tip):
            raise Conflict("Backup rewrote previously published records")
    if _git(root, "log", "--format=", "--name-only", "--diff-filter=MDRT", "-m", tip, "--",
            "office.json", *_GROUPS).strip():
        raise Conflict("Backup history includes changed or deleted records")
    for entry in _git(root, "ls-tree", "-rz", tip).split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            if not meta.startswith(b"100644 blob ") or not (
                    name == b"office.json" or _RECORD.fullmatch(name.decode("utf8", "replace"))):
                raise OfficeError("Unexpected file in backup. Verify the destination")
    _git(root, "update-ref", "refs/heads/main", tip)
    _git(root, "read-tree", "--reset", "-u", tip)
    remote = Store(root)
    if expected and remote.id != expected:
        raise Conflict("Backup belongs to another office")
    return remote, tip


def _combine(local, remote, decisions=()):
    """Check both sides before importing even one record. Never pick a winner by timestamp."""
    groups = {}
    for group in _GROUPS:
        left, right = getattr(local, group), getattr(remote, group)
        if any(left[key] != right[key] for key in left.keys() & right.keys()):
            raise Conflict("Different office records share an ID. Preserve both copies")
        groups[group] = left | right
    for accepted, other in decisions:
        decision = dict(id=other, accepted=accepted)
        if (accepted == other or groups["resolutions"].setdefault(other, decision) != decision
                or accepted not in groups["messages"] or other not in groups["messages"]):
            raise Conflict("Specify the two competing final answer IDs, accepted ID first")
    following = {}
    for message in groups["messages"].values():
        if message["id"] in groups["resolutions"]:
            continue
        prev = message["previous"]
        if prev and prev in following:
            ids = " ".join(sorted([following[prev], message["id"]]))
            raise Conflict(f"Competing activity for request {message['request']}. Review both message IDs {ids}")
        following[prev] = message["id"]
    try:
        validate(**groups)
    except OfficeError:
        raise Conflict("Incompatible office records. Inspect both histories before reconciliation") from None
    return groups


def _add_missing(store, groups):
    for group, records in groups.items():
        for ident in records.keys() - getattr(store, group).keys():
            store.add(group, records[ident])


def _transfer(store, data, decisions):
    config = data["destination"]
    with tempfile.TemporaryDirectory(prefix="office-") as tmp:
        remote, tip = _snapshot(Path(tmp) / "copy", config, store.id, data["tip"])
        if any(remote._committed.get(k) != v for k, v in data["covered"].items()):
            raise Conflict("Previously backed up records changed")
        with store.transaction():
            groups = _combine(store, remote, decisions)
            _add_missing(store, groups)
        with remote.transaction():
            _add_missing(remote, groups)
        head = remote._git("rev-parse", "HEAD").strip().decode("ascii")
        if head != tip:
            url = _endpoint(remote.root, config, publishing=True)
            _git(remote.root, "push", "--quiet", "--no-verify", "--", url, "HEAD:refs/heads/main", network=True)
        remote.reload()
        data.update(tip=head, covered=remote._committed, error="")


def _transfer_checked(store, data, decisions=()):
    try:
        _transfer(store, data, decisions)
    except (OSError, state.StateError, OfficeError) as exc:
        data["error"] = "conflict" if isinstance(exc, Conflict) else "unavailable"
        _save(store, data)
        if isinstance(exc, OfficeError):
            raise
        raise OfficeError("Backup interrupted. Check local storage and retry") from None
    _save(store, data)
    return status(store.reload(), data)


def _settings(store, config, auto):
    return dict(office=store.id, destination=config, auto=auto, covered={}, tip="", error="")


def configure(store, config, auto=True):
    with state.locked(_file(store)):
        current = _get(store)
        if current and current["destination"] != config:
            raise OfficeError("Office already has a different destination. Disconnect backup first")
        data = current or _settings(store, config, auto)
        data["auto"] = auto
        _save(store, data)
        return _transfer_checked(store, data)


def disconnect(store):
    with state.locked(_file(store)):
        _save(store, {})
    return dict(backup="local only")


def sync(store, decisions=()):
    with state.locked(_file(store)):
        data = _get(store)
        if not data:
            raise OfficeError("Configure backup before synchronizing")
        return _transfer_checked(store, data, decisions)


def automatic(store):
    """A backup error must never turn a locally recorded send into a failed send."""
    try:
        with state.locked(_file(store)):
            data = _get(store)
            if data and data["auto"]:
                _transfer_checked(store, data)
    except (OSError, state.StateError, OfficeError):
        print("Recorded locally. Backup pending. Run office sync for details before retrying backup.", file=sys.stderr)


def status(store, data=None):
    if data is None:
        data = _get(store)
    if not data:
        return dict(backup="local only", pending_backup=0)
    count = sum(data["covered"].get(k) != v for k, v in store._committed.items()) + store.pending()
    return dict(backup=data.get("error") or ("pending" if count else "current"), pending_backup=count,
                automatic=data["auto"], last_backup=data["tip"])


def health(store):
    data = _get(store)
    result = status(store, data)
    if data:
        try:
            with tempfile.TemporaryDirectory(prefix="probe-") as tmp:
                remote, tip = _snapshot(Path(tmp) / "check", data["destination"], store.id, data["tip"])
                _combine(store, remote)
                if tip != data["tip"] or result["pending_backup"]:
                    result["backup"] = "pending"
                else:
                    result["backup"] = "current"
        except Conflict:
            result["backup"] = "conflict"
        except (OSError, OfficeError, state.StateError):
            result["backup"] = "unavailable"
    return result


def restore(name, config, *, auto=True):
    """Install a validated backup only into an unused office location."""
    from . import office

    root = office.home() / office._name(name)
    pin = str(root) + ".identity"
    with state.locked(pin):
        if os.path.lexists(root) or os.path.lexists(pin):
            raise OfficeError("Choose a new office name. Restore never overwrites an office")
        with tempfile.TemporaryDirectory(dir=office.home(), prefix=".restore-") as tmp:
            restored, tip = _snapshot(Path(tmp) / "copy", config)
            # Machine-local records are keyed by office ID. A restore cannot inherit old listeners.
            for marker in office.home().glob("*.identity"):
                if state.read(str(marker), "id", str) == restored.id:
                    raise OfficeError("Office already attached. Restore into a fresh Agenda home")
            if list((office.home() / ".local/notices").glob(restored.id + ".json*")) or Path(office._links(restored)).exists():
                raise OfficeError("Previous local bindings exist. Restore into a fresh Agenda home")
            if config["backup"]:
                data = _settings(restored, config, auto)
                data.update(tip=tip, covered=restored._committed)
                _save(restored, data)
            restored.root.rename(root)
            state.write(pin, {"id": restored.id})
    return Store(root)
