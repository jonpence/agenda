"""Provision and check a destination without sending office files or changing Git settings."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from .office_store import OfficeError


_CONFIG = {"url", "provider", "identity", "trust", "backup"}
_INVALID = "Expected an absolute local path or a credential-free HTTPS or SSH repository"
_HOST = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*"
_REPO = r"[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9_.-]+"


def _gh(*args):
    """Use the operator's GitHub CLI login. Keep stdout, stderr and exception details private."""
    env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    env.pop("GH_DEBUG", None)
    env.pop("GH_REPO", None)
    try:
        return subprocess.run(["gh", *args], stdin=subprocess.DEVNULL, capture_output=True,
                              env=env, timeout=45, check=False)
    except (OSError, subprocess.SubprocessError):
        raise OfficeError("Cannot run GitHub CLI. Check installation, login and connectivity") from None


def _name(value):
    if not isinstance(value, str):
        raise OfficeError("Expected a GitHub repository name")
    value = value.removesuffix(".git")
    if "/" not in value and re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        user = _gh("api", "--hostname", "github.com", "user", "--jq", ".login")
        if user.returncode or not re.fullmatch(rb"[A-Za-z0-9][A-Za-z0-9_-]*", user.stdout.strip()):
            raise OfficeError("Cannot determine GitHub account. Check GitHub CLI login")
        value = user.stdout.strip().decode("ascii") + "/" + value
    if not re.fullmatch(_REPO, value) or value.split("/")[1] in (".", ".."):
        raise OfficeError("Expected GitHub OWNER/NAME or NAME")
    return value


def _parse(remote):
    if isinstance(remote, Path):
        remote = str(remote)
    if not isinstance(remote, str) or not remote or re.search(r"[\x00-\x1f\x7f]", remote):
        raise OfficeError(_INVALID)
    if Path(remote).is_absolute() and not remote.startswith(("//", "\\\\")):
        try:
            return str(Path(remote).resolve()), None
        except (OSError, ValueError, RuntimeError):
            raise OfficeError(_INVALID) from None
    # Permit the conventional SSH transport user. Reject passwords, tokens, URL escapes,
    # queries, fragments, remote helpers and ambiguous path components before invoking Git.
    scp = re.fullmatch(rf"git@({_HOST}):(.+)", remote)
    if scp:
        host, path = scp.groups()
        host, port, scheme = host.lower(), None, "ssh"
    else:
        try:
            parts = urlsplit(remote)
            host, port, scheme = parts.hostname, parts.port, parts.scheme
        except ValueError:
            raise OfficeError(_INVALID) from None
        if (not remote.startswith(("https://", "ssh://")) or not host or not re.fullmatch(_HOST, host)
                or parts.username not in ((None, "git") if scheme == "ssh" else (None,))
                or parts.password is not None or "?" in remote or "#" in remote or port == 0):
            raise OfficeError(_INVALID)
        path = parts.path.removeprefix("/")
    path = path.removesuffix("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in (".", "..") for part in path.split("/")):
        raise OfficeError(_INVALID)
    if host == "github.com" or host.endswith(".github.com"):
        if (host != "github.com" or port not in (None, 443 if scheme == "https" else 22)
                or not re.fullmatch(_REPO, path)):
            raise OfficeError("Use the canonical GitHub repository URL")
        return remote, _name(path)
    return remote, None


def _github_id(name, create=False):
    response = _gh("api", "--hostname", "github.com", "--include", f"repos/{name}")
    headers, _, body = response.stdout.replace(b"\r\n", b"\n").partition(b"\n\n")
    status = re.match(rb"HTTP/[0-9.]+ (\d{3})(?:\s|$)", headers)
    if response.returncode and status and status[1] == b"404" and create:
        # Only a definite absence permits creation. Another initializer may win the race.
        # Check the result independently even if creation reported an error.
        _gh("repo", "create", name, "--private")
        return _github_id(name)
    if response.returncode or not status or status[1] != b"200":
        raise OfficeError("Cannot verify GitHub destination. Check access and connectivity")
    try:
        repo = json.loads(body)
    except (ValueError, RecursionError):
        raise OfficeError("Cannot read GitHub repository metadata") from None
    if (not isinstance(repo, dict) or repo.get("visibility") != "private" or repo.get("private") is not True
            or type(repo.get("id")) is not int or repo["id"] <= 0
            or not isinstance(repo.get("full_name"), str) or repo["full_name"].lower() != name.lower()):
        raise OfficeError("Expected the named private GitHub repository")
    return str(repo["id"])


def destination(*, github=None, remote=None, trust=False, backup=False, create=False):
    """Identify an existing destination or create a private GitHub repository by explicit request."""
    if create and backup is not True:
        raise OfficeError("Creating or attaching a backup requires explicit backup consent")
    if (github is None) == (remote is None):
        raise OfficeError("Choose one GitHub repository or remote destination")
    if github is not None:
        name = _name(github)
        url = f"https://github.com/{name}.git"
    else:
        url, name = _parse(remote)
    if name:
        ident = _github_id(name, create=create and github is not None)
        return dict(url=url, provider="github", identity=ident, trust=False, backup=backup is True)
    if trust is not True:
        raise OfficeError("Unverifiable destination requires explicit trust")
    return dict(url=url, provider="external", identity="", trust=True, backup=backup is True)


def verify(config, publishing=False):
    """Reclassify stored URLs and recheck private visibility and pinned identity before every push."""
    if (not isinstance(config, dict) or config.keys() != _CONFIG or not isinstance(config["url"], str)
            or type(config["backup"]) is not bool or type(config["trust"]) is not bool):
        raise OfficeError("Invalid office destination settings")
    if publishing and not config["backup"]:
        raise OfficeError("Publishing requires explicit backup consent")
    current = destination(remote=config["url"], trust=config["trust"], backup=config["backup"])
    if current != config:
        raise OfficeError("Office destination changed. Verify the repository before reconnecting")
    return current["url"]
