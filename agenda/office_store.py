"""Immutable office records. Git keeps history, a private journal covers interrupted commits."""
import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from . import state


class OfficeError(Exception):
    pass


_ID = re.compile("[0-9a-f]{32}")
_NAME = re.compile("[a-z][a-z0-9_-]{0,47}")
_GROUPS = ("projects", "inboxes", "messages", "resolutions", "links", "removals")
_RECORD = re.compile(r"(" + "|".join(_GROUPS) + r")/(" + _ID.pattern + r")\.json")
_CARD = re.compile(r"[A-Z][A-Za-z]*-\d+")
_FIELDS = "id thread request kind card source target who body base head time previous"


def _require(ok, problem):
    if not ok:
        raise OfficeError(problem)


def _fields(records, keys):
    fields = set(keys.split())
    for key, item in records.items():
        _require(isinstance(item, dict) and item.keys() == fields
                 and all(isinstance(v, str) for v in item.values())
                 and item["id"] == key and _ID.fullmatch(key), "Invalid office record fields or identity")


def validate(projects, inboxes, messages, resolutions=None, links=None, removals=None):
    """Validate the entire proposed graph independently of file order or clock order."""
    # Older projects have no Git fingerprints. Never infer a checkout from its alias.
    for key, record in projects.items():
        _require(isinstance(record, dict), "Invalid project")
        fields = record.copy()
        roots = fields.pop("roots", [])
        _require(isinstance(roots, list) and all(isinstance(oid, str)
                 and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", oid) for oid in roots)
                 and roots == sorted(set(roots)), "Invalid project history")
        _fields({key: fields}, "id alias")
    _fields(inboxes, "id project name")
    _fields(messages, _FIELDS)
    aliases = set()
    for p in projects.values():
        _require(_NAME.fullmatch(p["alias"]) and p["alias"] not in aliases, "Invalid or duplicate project alias")
        aliases.add(p["alias"])
    names = set()
    for b in inboxes.values():
        key = b["project"], b["name"]
        _require(b["project"] in projects and _NAME.fullmatch(b["name"]) and key not in names,
                 "Invalid or duplicate inbox")
        names.add(key)
    for m in messages.values():
        try:
            utc = datetime.fromisoformat(m["time"]).tzinfo == UTC
        except ValueError:
            utc = False
        _require(utc and m["body"].strip() and _CARD.fullmatch(m["card"])
                 and bool(m["base"]) == bool(m["head"]) and m["source"] in inboxes and m["target"] in inboxes,
                 "Invalid office message")
    # Explicit reconciliation retains the losing reply unchanged. Each decision
    # selects a competing final answer to exactly the same preceding message.
    resolutions = resolutions or {}
    _fields(resolutions, "id accepted")
    for ident, decision in resolutions.items():
        other = messages.get(decision["accepted"])
        losing = messages.get(ident)
        _require(losing and other and losing["kind"] == other["kind"] == "reply"
                 and losing["previous"] == other["previous"] and losing["request"] == other["request"],
                 "Only competing final answers may be reconciled")
        seen = set()
        while ident in resolutions:
            _require(ident not in seen, "Contradictory answer decisions")
            seen.add(ident)
            ident = resolutions[ident]["accepted"]
    participants = {}
    following = {}
    for m in messages.values():
        root = messages.get(m["thread"])
        _require(root and root["kind"] == "request" and root["thread"] == root["id"] and m["card"] == root["card"],
                 "Missing or mismatched thread root")
        if m["kind"] == "request":
            _require(not m["request"] and not m["previous"]
                     and inboxes[m["source"]]["project"] == inboxes[root["source"]]["project"],
                     "Invalid request or source project")
            participants.setdefault(m["thread"], set()).update(
                inboxes[m[endpoint]]["project"] for endpoint in ("source", "target"))
            continue
        request = messages.get(m["request"])
        _require(request and request["kind"] == "request"
                 and all(request[k] == m[k] for k in ("thread", "card", "base", "head")),
                 "Message does not match request")
        endpoints = m["source"], m["target"]
        forward = request["source"], request["target"]
        _require(m["kind"] in ("say", "reply") and (endpoints == forward[::-1]
                 or (m["kind"] == "say" and endpoints == forward)), "Invalid message direction")
        previous = messages.get(m["previous"])
        _require(previous and (m["id"] in resolutions or previous["id"] not in following) and
                 (previous == request or (previous["kind"] == "say" and previous["request"] == request["id"])),
                 "Broken, forked or closed conversation")
        if m["id"] not in resolutions:
            following[previous["id"]] = m["id"]
    # A disconnected cycle can have valid predecessors but no path from a request.
    for m in messages.values():
        if m["kind"] == "request":
            current = m["id"]
            while current in following:
                current = following.pop(current)
    _require(not following, "Cycle in conversation")

    # Links use stable identities. A checkout is only needed to inspect current card state.
    links = {} if links is None else links
    removals = {} if removals is None else removals
    _fields(links, "id kind project card peer other")
    _fields(removals, "id")
    _require(removals.keys() <= links.keys(), "Removal references an unknown link")
    for link in links.values():
        project, peer, other = link["project"], link["peer"], link["other"]
        _require(project in projects and peer in projects and _CARD.fullmatch(link["card"]),
                 "Unknown project or invalid local card in link")
        if link["kind"] == "thread":
            _require(other in participants and project in participants[other]
                     and inboxes[messages[other]["source"]]["project"] == peer,
                     "Expected a thread root, originating project and participating project")
        else:
            _require(link["kind"] in ("relates", "depends") and peer != project and _CARD.fullmatch(other),
                     "Expected a cross-project card link")


def _write(stream, record):
    stream.reconfigure(newline="\n")
    stream.write(json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False) + "\n")


def _read(path, data=None):
    try:
        return json.loads(path.read_bytes() if data is None else data)
    except (ValueError, RecursionError):
        raise OfficeError("Invalid office JSON") from None


def _blob(data, oid):
    # Git's tree names the exact bytes. Accept a checkout with native line endings.
    digest = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
    return digest(b"blob %d\0" % len(data) + data).hexdigest()


class Store:
    """One dedicated local Git repository. Only the writer holding the office lock may append."""

    def __init__(self, root, create=False, *, initial_id=None, snapshot=False):
        self.root = Path(root).absolute()
        self.id = None
        self._committed = {}
        self._writing = False
        self._snapshot = snapshot
        self._journal = self.root / ".git" / "agenda-pending.json"
        _require(not self.root.is_symlink() and not self._journal.parent.is_symlink(), "Invalid office root")
        if not create:
            _require(self._journal.parent.is_dir(), "Office has not been initialized")
        if snapshot:
            # An optimistic desktop read never holds the writer's lock. A concurrent
            # publication can fail validation, in which case the reader retries.
            _require(not create, "Cannot create a read-only snapshot")
            self._load()
            return
        with self._lock():
            if create:
                self._initialize(initial_id)
            self._load()
            if create:
                self._commit()

    @contextmanager
    def _lock(self):
        try:
            with state.locked(str(self.root) + ".office"):
                yield
        except OSError as exc:
            raise OfficeError("Cannot access office files") from exc

    def _git(self, *args, data=None, optional=False):
        # A caller may be in a hook with its own repository and index selected.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_CEILING_DIRECTORIES=str(self.root.parent))
        result = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.longpaths=true",
                                 "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgSign=false",
                                 "-c", "user.name=Agenda", "-c", "user.email=agenda@example.invalid", *args],
                                cwd=self.root, env=env, input=data, capture_output=True)
        if result.returncode and not optional:
            raise OfficeError(f"Office git {args[0]} failed")
        return result.stdout

    def _initialize(self, initial_id):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (self.root / "office.json").exists():
            return
        # The marker precedes Git so an interrupted init can resume without adopting an unrelated repository.
        marker = self.root / ".agenda-initializing"
        if not any(self.root.iterdir()):
            state.write(str(marker), {"schema": 1, "id": initial_id or uuid4().hex})
        if not self._journal.exists():
            _require(marker.is_file() and all(p.name in (marker.name, ".git") for p in self.root.iterdir()),
                     "Refusing to initialize a nonempty directory")
            self._git("init", "-q", "-b", "main")
            state.write(str(self._journal), {"office.json": _read(marker)})
        marker.unlink(missing_ok=True)

    def _load(self):
        git = self.root / ".git"
        _require(git.is_dir() and not git.is_symlink() and not self.root.is_symlink(), "Missing office Git repository")
        _require(self._git("symbolic-ref", "--short", "HEAD").strip() == b"main", "Office must be on main")
        self._pending = _read(self._journal) if self._journal.exists() else {}
        _require(isinstance(self._pending, dict), "Invalid office journal")
        files = {}
        if "office.json" not in self._pending or self._git("rev-parse", "--verify", "-q", "HEAD", optional=True):
            for line in self._git("ls-tree", "-r", "-z", "HEAD").split(b"\0"):
                if not line:
                    continue
                info, raw = line.split(b"\t", 1)
                name = raw.decode("utf8", "replace")
                if name == "office.json" or _RECORD.fullmatch(name):
                    mode, _, oid = info.decode("ascii").split()
                    _require(mode == "100644", "Invalid office record mode")
                    files[name] = oid
            _require("office.json" in files, "Missing committed office identity")
        _require(self._committed.items() <= files.items(), "Committed office history changed")
        for group in _GROUPS:
            folder = self.root / group
            _require(not folder.is_symlink(), "Invalid office folder")
            for path in folder.glob("*.json"):
                key = f"{group}/{path.name}"
                _require(key in files or key in self._pending, "Unexpected office record")
        records = {group: {} for group in _GROUPS}
        identity = None
        for name in sorted(files.keys() | self._pending.keys()):
            match = _RECORD.fullmatch(name)
            _require(name == "office.json" or match, "Invalid office record path")
            path = self.root / name
            _require(not path.is_symlink(), "Invalid office file")
            if name in files:
                data = path.read_bytes().replace(b"\r\n", b"\n")
                _require(_blob(data, files[name]) == files[name], "Changed office record")
                item = _read(path, data)
                if name in self._pending:
                    _require(item == self._pending.pop(name), "Conflicting office journal")
            else:
                item = self._pending[name]
                _require(not path.exists() or _read(path) == item, "Changed pending record")
            if match:
                records[match[1]][match[2]] = item
            else:
                _require(isinstance(item, dict) and item.keys() == {"schema", "id"}
                         and type(item["schema"]) is int and item["schema"] == 1 and isinstance(item["id"], str)
                         and _ID.fullmatch(item["id"]), "Invalid office identity or unsupported schema")
                identity = item["id"]
        _require(identity and self.id in (None, identity), "Missing or changed office identity")
        validate(**records)
        self.id = identity
        self._committed = files
        for group, collection in records.items():
            setattr(self, group, collection)

    def poll_revision(self):
        """Change hint for an idle reader only. A pending journal always needs a full read."""
        with self._lock():
            git = self.root / ".git"
            if (self._journal.exists() or git.is_symlink() or self.root.is_symlink()
                    or (git / "HEAD").read_bytes().strip() != b"ref: refs/heads/main"):
                return None
            # Avoid a Git subprocess each second for an ordinary loose branch ref.
            try:
                return (git / "refs/heads/main").read_bytes().strip()
            except FileNotFoundError:
                return self._git("rev-parse", "--verify", "HEAD").strip()

    def reload(self):
        with self._lock():
            self._load()
        return self

    def pending(self):
        return len(self._pending)

    @contextmanager
    def transaction(self):
        _require(not self._snapshot, "Cannot write a read-only snapshot")
        with self._lock():
            self._load()
            self._writing = True
            try:
                yield self
                validate(**{group: getattr(self, group) for group in _GROUPS})
                self._commit()
            except BaseException:
                self._load()
                raise
            finally:
                self._writing = False

    def add(self, group, record):
        _require(self._writing and group in _GROUPS and isinstance(record, dict)
                 and isinstance(record.get("id"), str) and _ID.fullmatch(record["id"]), "Invalid append")
        ident = record["id"]
        collection = getattr(self, group)
        _require(ident not in collection, "Duplicate office record")
        collection[ident] = self._pending[f"{group}/{ident}.json"] = record.copy()

    def _commit(self):
        if self._pending:
            state.write(str(self._journal), self._pending)
            for name, record in self._pending.items():
                path = self.root / name
                path.parent.mkdir(exist_ok=True)
                if not state.publish(path, lambda f, r=record: _write(f, r)):
                    _require(_read(path) == record, "Office record collision")
            paths = b"".join(name.encode("ascii") + b"\0" for name in self._pending)
            spec = ("--pathspec-from-file=-", "--pathspec-file-nul")
            self._git("add", "-f", *spec, data=paths)
            self._git("commit", "--only", "-qm", "Record office correspondence", *spec, data=paths)
            self._pending.clear()
        self._journal.unlink(missing_ok=True)
