"""Reconnect projects by committed history. Clone only from explicit local source arguments."""
from collections import Counter, defaultdict
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from . import cli, office, office_remote
from .office_store import OfficeError


def _git(path, *args, protocol=""):
    # Avoid caller-selected repositories, hooks, filters, templates and remote helpers.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    if protocol and protocol not in os.getenv("GIT_ALLOW_PROTOCOL", protocol).split(":"):
        raise OfficeError("Project transport is disabled")
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL=protocol, GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                                 "-c", "core.longpaths=true", "-c", "submodule.recurse=false",
                                 "-c", "http.followRedirects=false", *args],
                                cwd=path, env=env, capture_output=True, timeout=300 if protocol else 30)
    except (subprocess.SubprocessError, OSError):
        raise OfficeError("Cannot read project history") from None
    if result.returncode:
        raise OfficeError("Cannot read project history")
    return result.stdout


def _history(top):
    if _git(top, "rev-parse", "--is-shallow-repository").strip() != b"false":
        return []
    ids = _git(top, "rev-list", "--max-parents=0", "HEAD", "--").decode("ascii").splitlines()
    return sorted(ids)


def roots(B):
    """An unborn, unavailable or shallow history needs explicit manual reconnection."""
    top = cli.git_of(B)[0]
    if top:
        try:
            return _history(top)
        except OfficeError:
            pass
    return []


def _link(path):
    # Older Python versions on Windows lack Path.is_junction().
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _sources(store, sources):
    allowed = {p["alias"] for p in store.projects.values()}
    trusted = {}
    for pair in sources:
        alias, _, source = pair.partition("=")
        if office._name(alias) not in allowed or alias in trusted:
            raise OfficeError("Unknown or duplicate project source")
        if not source or not source.isprintable() or ".." in re.split(r"[\\/]", source):
            raise OfficeError("Invalid project source")
        url, _ = office_remote._parse(source)
        if Path(url).is_absolute():
            if not Path(url).is_dir() or _link(Path(source)):
                raise OfficeError("Expected a local Git directory")
            protocol = "file"
        else:
            protocol = "https" if source.startswith("https://") else "ssh"
        trusted[alias] = (url, protocol)
    return trusted


def _checkouts(folder):
    """Only ordinary checkouts. A linked worktree shares its primary checkout's marker."""
    for root, dirs, _files in os.walk(folder):
        top = Path(root)
        if ".git" in dirs and not _link(top / ".git"):
            yield top
        dirs[:] = [d for d in dirs if not d.startswith(".") and not _link(top / d)]


def _backlog(top):
    names = _git(top, "ls-tree", "-r", "-z", "--name-only", "HEAD").split(b"\0")
    configs = [os.fsdecode(name) for name in names if name.split(b"/")[-1] == b"todo.toml"]
    if len(configs) != 1:
        return None
    config = top / configs[0]
    if not config.is_file() or config.resolve() != config.absolute() or _link(config):
        return None
    try:
        B = cli.Backlog(config.parent)
    except (cli.TodoError, UnicodeError, OSError):
        return None
    # Prevent a repository redirecting connection metadata to a different Git directory.
    root, common = cli.git_of(B)
    if not root or Path(root).resolve() != top.resolve():
        return None
    if (config.parent / common).resolve() != top / ".git":
        return None
    if (top / ".git" / "agenda").resolve() != top / ".git" / "agenda":
        return None
    return B


def _clone(folder, alias, source, protocol, expected):
    dest = folder / alias
    if os.path.lexists(dest):
        return None, "occupied"
    try:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            candidate = Path(tmp) / "checkout"
            _git(folder, "clone", "--no-checkout", "--no-hardlinks", "--template=", "--",
                 source, str(candidate), protocol=protocol)
            if _history(candidate) != expected:
                return None, "wrong-history"
            _git(candidate, "read-tree", "-mu", "HEAD")
            if not _backlog(candidate):
                return None, "ambiguous"
            if os.path.lexists(dest):
                return None, "occupied"
            candidate.rename(dest)
        return _backlog(dest), "cloned"
    except (OfficeError, OSError):
        return None, "clone-failed"


def recover(store, folder=None, sources=()):
    """Attach a unique matching checkout or report why manual reconnection is needed."""
    trusted = _sources(store, sources)
    if trusted and not folder:
        raise OfficeError("Specify a destination folder for project clones")
    projects = sorted(store.projects.values(), key=lambda p: p["alias"])
    histories = Counter(tuple(p.get("roots", [])) for p in projects)
    matches = defaultdict(list)
    if folder:
        folder = Path(folder).absolute()
        if folder.exists() and (not folder.is_dir() or _link(folder)):
            raise OfficeError("Expected an ordinary directory for project recovery")
        if trusted:
            folder.mkdir(parents=True, exist_ok=True)
            if any(os.path.lexists(d / ".git") for d in [folder, *folder.parents]):
                raise OfficeError("Choose a clone destination outside existing projects")
        for top in _checkouts(folder):
            try:
                key = tuple(_history(top))
                if key in histories and key:
                    matches[key].append(_backlog(top))
            except OfficeError:
                continue
    result = []
    for p in projects:
        alias = p["alias"]
        key = tuple(p.get("roots", []))
        candidates = matches[key]
        status, B = "missing", None
        if not key or histories[key] > 1 or len(candidates) > 1:
            status = "ambiguous"
        elif candidates:
            B, status = candidates[0], "ambiguous"
        elif alias in trusted:
            B, status = _clone(folder, alias, *trusted[alias], list(key))
        if B:
            office.join(store, B, alias, reconnect=True)
            status = "connected"
        result.append(dict(project=alias, status=status))
    return result
