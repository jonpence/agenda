"""Literal, local previews. Nothing in a document is a command or a Git expression."""
from pathlib import Path
import re
import stat

from . import reviews


MAX_BYTES = 256 * 1024


def relative(name):
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if (":" in name or "\0" in name or any(
            part.rstrip(" .").casefold() in ("", ".git") or re.match(
                r"(?i)^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$) *(?:\.|$)", part)
            for part in name.split("/"))):
        raise ValueError("Expected a project-relative file")
    return name


def checked(base, name):
    """Walk from the trusted checkout, rejecting links before descending into them."""
    path = Path(base)
    for part in relative(name).split("/"):
        path /= part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Links cannot be previewed")
    if not path.resolve(strict=True).is_relative_to(Path(base).resolve(strict=True)):
        raise ValueError("Outside the checkout")
    return path


def _object(root, kind, oid):
    if not reviews.OID.fullmatch(oid) or reviews._git(root, "cat-file", "-t", oid) != kind + "\n":
        raise ValueError("Object unavailable")
    if int(reviews._git(root, "cat-file", "-s", oid) or MAX_BYTES+1) > MAX_BYTES:
        raise ValueError("Object too large")
    raw = reviews.git_bytes(root, "cat-file", kind, oid)
    if raw is None:
        raise ValueError("Object unavailable")
    return raw


def file_text(base, name, revision=None):
    name = relative(name)
    if revision is None:
        path = checked(base, name)
        if not path.is_file():
            raise ValueError("Expected a regular file")
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES+1)
    else:
        if not reviews.OID.fullmatch(revision):
            raise ValueError("Expected a commit ID")
        # Read the stored blob directly. Never check out a file or run a filter.
        entry = reviews._git(base, "--literal-pathspecs", "ls-tree", "-z", revision, "--", name) or ""
        info, _, path = entry.partition("\t")
        if path != name + "\0" or not info.startswith(("100644 blob ", "100755 blob ")):
            raise ValueError("No regular file at this revision")
        raw = _object(base, "blob", info.split()[2])
    if len(raw) > MAX_BYTES or b"\0" in raw:
        raise ValueError("Expected a small text file")
    return raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def commit(base, oid):
    """Show the recorded message and first-parent changes, even in a shallow checkout."""
    raw = _object(base, "commit", oid).decode("utf-8", "replace")
    header, _, message = raw.partition("\n\n")
    parents = [line[7:] for line in header.splitlines() if line.startswith("parent ")]
    if not all(reviews.OID.fullmatch(parent) for parent in parents):
        raise ValueError("Invalid parent")
    paths = reviews._git(base, "diff-tree", "--root", "--no-ext-diff", "--no-textconv", "--no-renames",
                         "--no-commit-id", "--name-only", "-r", "-z", *parents[:1], oid, "--")
    return dict(message=message.strip(), parents=parents,
                paths=paths.rstrip("\0").split("\0") if paths else ([] if paths == "" else None))
