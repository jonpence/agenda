"""Compare only declared decision IDs against the card's committed baseline."""
from dataclasses import dataclass
from difflib import unified_diff
import os
from pathlib import Path, PurePosixPath
import tomllib

from . import cli, evidence, reviews


@dataclass(frozen=True)
class Change:
    ident: str
    reason: str
    old_path: str
    new_path: str | None
    before: str
    after: str

    def patch(self):
        # A pure move has no changed lines, so unified_diff would omit both filenames.
        if self.before == self.after and self.old_path != self.new_path:
            return f"--- {self.old_path}\n+++ {self.new_path or '/dev/null'}\n"
        lines = unified_diff(self.before.splitlines(keepends=True), self.after.splitlines(keepends=True),
                             self.old_path, self.new_path or "/dev/null")
        return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                       for line in lines)


@dataclass(frozen=True)
class Comparison:
    base: str | None
    changes: tuple = ()
    unknown: tuple = ()

    @property
    def drift(self):
        if self.changes:
            return True
        return None if self.unknown else False

    def summary(self):
        return ", ".join([f"{c.ident} {c.reason}" for c in self.changes] +
                         [f"{ident} unavailable" for ident in self.unknown])

    def diff(self):
        return "\n\n".join(f"{c.ident} {c.reason}\n{c.patch()}".rstrip("\n") for c in self.changes)


def _blobs(root, names):
    """Batch by object ID so many cards citing the same revision read its bytes once."""
    names = sorted(set(names))
    if not names:
        return {}
    listing = reviews.git_bytes(root, "cat-file", "--batch-check=%(objectname) %(objectmode) %(objectsize)",
                                data="".join(n + "\n" for n in names).encode())
    if listing is None or len(rows := listing.splitlines()) != len(names):
        return {}
    requests = {}
    for name, line in zip(names, rows):
        parts = line.split()
        if (len(parts) == 3 and parts[1] in (b"100644", b"100755") and parts[2].isdigit()
                and int(parts[2]) <= evidence.MAX_BYTES):
            requests[name] = parts[0]
    if not requests:
        return {}
    ids = sorted(set(requests.values()))
    data = reviews.git_bytes(root, "cat-file", "--batch", data=b"".join(oid + b"\n" for oid in ids))
    if data is None:
        return {}
    texts = {}
    start = 0
    for oid in ids:
        header = data.find(b"\n", start)
        parts = data[start:header].split()
        if header < 0 or len(parts) != 3 or parts[:2] != [oid, b"blob"] or not parts[2].isdigit():
            return {}
        start = header + 1
        end = start + int(parts[2])
        if data[end:end+1] != b"\n":
            return {}
        raw = data[start:end]
        start = end + 1
        if b"\0" not in raw:
            try:
                texts[oid] = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError:
                continue
    return {name: texts[oid] for name, oid in requests.items() if oid in texts}


def _folder(view, setting):
    if not isinstance(setting, str) or not setting or os.path.isabs(setting):
        raise ValueError("Expected a relative decision directory")
    folder = Path(os.path.abspath(os.path.join(view.B.root, setting)))
    relative = folder.relative_to(Path(view.top)).as_posix()
    if "\n" in relative or "\r" in relative:
        raise ValueError("Unexpected line break")
    return evidence.relative(relative) + "/" if relative != "." else ""


def _paths(names, ids):
    paths = {}
    for name in names:
        match = cli.RECORD_RE.fullmatch(PurePosixPath(name).name)
        if match and match[1] in ids:
            paths[match[1]] = name if match[1] not in paths else None
    return paths


def _current(view, ids):
    prefix = _folder(view, view.B.decisions_path)
    base = Path(view.top)
    try:
        folder = evidence.checked(base, prefix[:-1]) if prefix else base
        paths = _paths((prefix + path.name for path in folder.iterdir()), ids)
    except FileNotFoundError:
        paths = {}
    records = {}
    for ident, path in paths.items():
        if path and "\n" not in path and "\r" not in path:
            try:
                records[ident] = (path, evidence.file_text(base, path))
            except (OSError, ValueError):
                pass
    return paths, records


def _historical(view, pairs, current):
    # Look up unchanged names in bulk. Only a missing name or a deletion needs
    # a directory listing to find the old filename by decision ID.
    configs = {oid: oid + ":" + view.prefix + cli.SETTINGS for oid, _ in pairs}
    texts = _blobs(view.top, configs.values())
    folders = {}
    for oid, key in configs.items():
        try:
            folders[oid] = _folder(view, tomllib.loads(texts[key])["decisions"]["path"])
        except (KeyError, ValueError, TypeError):
            continue
    guesses = {(oid, ident): folders[oid] + PurePosixPath(current[ident]).name
               for oid, ident in pairs if oid in folders and current.get(ident)}
    blobs = _blobs(view.top, (oid + ":" + name for (oid, _), name in guesses.items()))
    missing = {}
    for oid, ident in pairs:
        if oid in folders and oid + ":" + guesses.get((oid, ident), "") not in blobs:
            missing.setdefault(oid, set()).add(ident)
    for oid, ids in missing.items():
        listing = reviews._git(view.top, "--literal-pathspecs", "ls-tree", "--name-only", "-z",
                               oid, "--", folders[oid] or ".")
        if listing:
            for ident, name in _paths(listing.split("\0"), ids).items():
                if name and "\n" not in name and "\r" not in name:
                    guesses[oid, ident] = name
    keys = {pair: pair[0] + ":" + name for pair, name in guesses.items()}
    blobs.update(_blobs(view.top, set(keys.values()) - blobs.keys()))
    return {pair: (guesses[pair], blobs[key]) for pair, key in keys.items() if key in blobs}


def compare(view, cards):
    """A known change is useful even if another citation cannot be checked."""
    cited = {card.id: tuple(dict.fromkeys(i for i in card.decisions if isinstance(i, str))) for card in cards}
    if not any(cited.values()) or not view.history.complete:
        return {key: Comparison(None, unknown=ids) for key, ids in cited.items()}
    bases = {card.id: base[0] for card in cards if cited[card.id] and (base := view.base(card))}
    pairs = {(oid, ident) for key, oid in bases.items() for ident in cited[key]}
    if not pairs:
        return {key: Comparison(None, unknown=ids) for key, ids in cited.items()}
    try:
        paths, current = _current(view, {ident for _, ident in pairs})
        old = _historical(view, pairs, paths)
    except (OSError, ValueError):
        return {key: Comparison(None, unknown=ids) for key, ids in cited.items()}
    result = {}
    for key, ids in cited.items():
        changes, unknown = [], []
        oid = bases.get(key)
        for ident in ids:
            if (oid, ident) not in old or (ident in paths and ident not in current):
                unknown.append(ident)
                continue
            previous, before = old[oid, ident]
            path, after = current.get(ident, (None, ""))
            if path is None:
                reason = "deleted"
            elif previous != path:
                reason = "moved and edited" if before != after else "moved"
            elif before != after:
                reason = "edited"
            else:
                continue
            changes.append(Change(ident, reason, previous, path, before, after))
        result[key] = Comparison(oid, tuple(changes), tuple(unknown))
    return result
