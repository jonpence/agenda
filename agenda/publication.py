"""Opt-in checks for public backlog records. Diagnostics never include matched text."""
import re
import subprocess
import tomllib
from pathlib import Path


class PublicationError(Exception):
    pass


EMAIL = re.compile(r"(?<![\w.+-])[\w.!#$%&'*+/=?^_~-]+@[\w-]+(?:\.[\w-]+)+")
# Require a token boundary so URLs and repository-relative paths remain usable.
ABSOLUTE = re.compile(r"""(?:^|[\s("'=<\x60\[{])(?:[A-Za-z]:[\\/]|\\{2,}[^\\\s]|/(?!/)[^/\s]|//[\w.-]+/)""")
RECORD = re.compile(r"(?:[A-Z][A-Za-z]*-\d+|notes/N-[^/]+|reviews/[^/]+/[^/]+)\.md", re.I)


def load(settings, home):
    if "publication" not in settings:
        return None
    config = settings["publication"]
    if (not isinstance(config, dict) or set(config) != {"scope"} or not isinstance(config["scope"], str)
            or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", config["scope"])):
        raise PublicationError("todo.toml: [publication] requires a lowercase scope (letters, digits, - or _)")
    scope = config["scope"]
    path = Path(home, "publication", scope + ".toml")
    try:
        local = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        local = {"terms": []}
    except (OSError, ValueError):
        raise PublicationError("Cannot read local publication rules") from None
    terms = local.get("terms")
    if (set(local) != {"terms"} or not isinstance(terms, list)
            or any(not isinstance(t, str) or not t.strip() or len(t.splitlines()) != 1 for t in terms)):
        raise PublicationError("Local publication rules require a terms array of nonempty strings")
    return Policy(scope, tuple(t.strip().casefold() for t in terms))


class Policy:
    def __init__(self, scope, terms):
        self.scope = scope
        self.terms = terms

    def rule(self, line):
        if "@" in line and EMAIL.search(line):
            return "email address"
        if ABSOLUTE.search(line):
            return "absolute path"
        folded = line.casefold()
        if any(term in folded for term in self.terms):
            return "local term"

    def problems(self, name, text):
        if rule := self.rule(name):
            yield f"record:1: {rule}"
            name = "record"
        for number, line in enumerate(text.splitlines(), 1):
            rule = self.rule(line)
            if rule:
                yield f"{name}:{number}: {rule}"

    def require(self, name, text):
        issue = next(self.problems(name, text), None)
        if issue:
            raise PublicationError(issue)

    def working_tree(self, root):
        for pattern in ("*.md", "notes/N-*.md", "reviews/*/*.md"):
            for path in sorted(Path(root).glob(pattern)):
                name = path.relative_to(root).as_posix()
                if RECORD.fullmatch(name):
                    yield from self.problems(name, path.read_text(encoding="utf-8-sig"))


def staged(root, home):
    """Read stage-zero object IDs once. Never substitute working files or run checkout filters."""
    def git(*args, data=None):
        result = subprocess.run(["git", *args], cwd=root, input=data, capture_output=True)
        if result.returncode:
            raise PublicationError("Cannot read Git index")
        return result.stdout

    objects = {}
    for entry in git("ls-files", "--stage", "-z", "--", ".").split(b"\0"):
        if not entry:
            continue
        info, raw = entry.split(b"\t", 1)
        name = raw.decode("utf8", "replace")
        if name == "todo.toml" or RECORD.fullmatch(name):
            mode, oid, stage = info.split()
            if stage != b"0" or mode not in (b"100644", b"100755"):
                raise PublicationError("Expected ordinary staged backlog files without conflicts")
            objects[name] = oid
    if "todo.toml" not in objects:
        raise PublicationError("Missing staged todo.toml")
    blobs = git("cat-file", "--batch", data=b"".join(oid + b"\n" for oid in objects.values()))
    files = {}
    offset = 0
    for name, oid in objects.items():
        end = blobs.find(b"\n", offset)
        header = blobs[offset:end].split()
        if len(header) != 3 or header[:2] != [oid, b"blob"]:
            raise PublicationError("Cannot read staged backlog blob")
        offset = end + 1 + int(header[2])
        try:
            files[name] = blobs[end + 1:offset].decode("utf-8-sig")
        except UnicodeError:
            raise PublicationError("Invalid UTF-8 in staged backlog") from None
        offset += 1
    try:
        config = tomllib.loads(files.pop("todo.toml"))
    except ValueError:
        raise PublicationError("Invalid staged todo.toml") from None
    policy = load(config, home)
    if not policy:
        raise PublicationError("Missing [publication] in staged todo.toml")
    return [issue for name, text in files.items() for issue in policy.problems(name, text)]
