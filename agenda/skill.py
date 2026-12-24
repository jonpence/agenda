"""Install a chosen copy of the bundled Agenda skill without replacing local edits."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from . import __version__, state


BUNDLE = Path(__file__).resolve().parent / "skills" / "agenda"
FILES = ("references/cards.md", "references/office.md", "references/reviews.md", "SKILL.md")
RECEIPT = ".agenda-skill.json"
AGENTS = {"codex": ".agents", "claude": ".claude"}


def commands(sub):
    skill = sub.add_parser("skill", help="locate or install the optional Agenda agent skill")
    actions = skill.add_subparsers(required=True)
    path = actions.add_parser("path", help="print the installed skill directory",
                              description="Print the directory containing SKILL.md. No backlog is required.")
    path.set_defaults(func=show_path)
    for name, summary in (
        ("status", "inspect a copy without writing files"),
        ("install", "install or refresh a copy, preserving local edits"),
        ("update", "refresh an existing copy only, preserving local edits"),
    ):
        p = actions.add_parser(name, help=summary, description=summary.capitalize() + ". No backlog is required.")
        target = p.add_mutually_exclusive_group(required=True)
        target.add_argument("--agent", choices=AGENTS, help="codex uses ~/.agents/skills/agenda, "
                            "claude uses ~/.claude/skills/agenda")
        target.add_argument("--dest", metavar="DIR", help="exact directory for SKILL.md and its references")
        if name != "status":
            p.add_argument("--dry-run", action="store_true", help="preview changes without writing files")
        p.add_argument("--format", choices=("table", "json"), help="print text or JSON")
        p.set_defaults(func=run, operation=name, color=None)


def show_path(a):
    if not (BUNDLE / "SKILL.md").is_file():
        raise state.StateError("This installation is missing the bundled Agenda skill.")
    print(BUNDLE)


def _check(path, *, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    valid = stat.S_ISDIR if directory else stat.S_ISREG
    if not valid(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise state.StateError(f"Expected a regular {'directory' if directory else 'file'} without links at {path}")
    return True


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _revision(files):
    return _digest(json.dumps(files, sort_keys=True).encode())[:12]


def _receipt(path):
    if not _check(path):
        return None
    try:
        record = json.loads(path.read_bytes())
        files = record["files"]
        if (record["schema"] == 1 and isinstance(record["agenda"], str) and record["agenda"].isprintable()
                and isinstance(files, dict) and "SKILL.md" in files and files.keys() <= set(FILES)
                and all(re.fullmatch("[0-9a-f]{64}", value) for value in files.values())):
            return record
    except (ValueError, KeyError, TypeError):
        pass
    raise state.StateError(f"Invalid or unsupported skill receipt at {path}. Inspect the copy or choose another directory.")


def _hash(path):
    return _digest(path.read_bytes()) if _check(path) else None


def _plan(a, root, wanted):
    _check(root, directory=True)
    _check(root / "references", directory=True)
    _check(root / (RECEIPT + ".lock"))
    previous = _receipt(root / RECEIPT)
    old = previous["files"] if previous else {}
    changes, edits = [], []
    for name, digest in wanted.items():
        actual = _hash(root / name)
        # If a previous run stopped before writing the receipt, some files
        # already match the new bundle. Leave those files in place on retry.
        if actual == digest:
            continue
        if actual == old.get(name):
            changes.append(name)
        else:
            edits.append(name)
    if edits:
        status = "edited"
    elif previous:
        status = "outdated" if changes or old != wanted else "current"
    else:
        status = "missing" if changes else "current"

    reason = None
    if edits:
        reason = "Local changes found. Compare with 'agenda skill path' or choose another directory."
    elif a.operation == "update" and status == "missing":
        reason = "No installed skill here. Use 'agenda skill install' first."
    if old != wanted:
        changes.append(RECEIPT)
    installed = None
    if previous:
        installed = {"agenda": previous["agenda"], "revision": _revision(previous["files"])}
    return dict(destination=str(root), status=status, installed=installed,
                bundled={"agenda": __version__, "revision": _revision(wanted)},
                changes=[] if reason else changes, edited=edits, blocked=reason), previous


def _replace(path, data, expected):
    changed = f"{path} changed during installation. Check status and retry."
    if expected is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Preserve the exact bytes on Windows so line ending conversion
        # cannot make a fresh copy look edited.
        if not state.publish(path, lambda stream: stream.buffer.write(data)):
            raise state.StateError(changed)
        return
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        if _hash(path) != expected:
            raise state.StateError(changed)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _apply(a, root, data, wanted):
    receipt = root / RECEIPT
    with state.locked(str(receipt)):
        plan, previous = _plan(a, root, wanted)
        changes = plan["changes"]
        if not changes:
            return plan, []
        old = previous["files"] if previous else {}
        for name in changes:
            if name != RECEIPT:
                _replace(root / name, data[name], old.get(name))
        # Write the receipt last so a retry can identify unchanged files
        # from the previous installation after an interrupted update.
        if _receipt(receipt) != previous:
            raise state.StateError(f"{receipt} changed during installation. Check status and retry.")
        state.write(receipt, dict(schema=1, agenda=__version__, files=wanted))
        result, _ = _plan(a, root, wanted)
        return result, changes


def _destination(a):
    if a.agent:
        home = Path.home() / AGENTS[a.agent]
        _check(home, directory=True)
        _check(home / "skills", directory=True)
        root = home / "skills" / "agenda"
    else:
        if not a.dest:
            raise state.StateError("Choose a skill directory with --dest DIR.")
        root = Path(os.path.abspath(os.path.expanduser(a.dest)))
    _check(root, directory=True)
    if root.resolve().is_relative_to(BUNDLE):
        raise state.StateError("Choose a destination outside the bundled skill.")
    return root


def run(a):
    from . import cli

    root = _destination(a)
    data = {name: (BUNDLE / name).read_bytes() for name in FILES}
    wanted = {name: _digest(body) for name, body in data.items()}
    plan, _ = _plan(a, root, wanted)
    applied = []
    if a.operation != "status" and not a.dry_run and plan["changes"]:
        plan, applied = _apply(a, root, data, wanted)
    if cli.FMT == "json":
        print(json.dumps(dict(plan, applied=applied)))
    else:
        print(f"{plan['status']}   {root}")
        for key in ("installed", "bundled"):
            if item := plan[key]:
                print(f"  {key}: Agenda {item['agenda']}  skill {item['revision']}")
        for label, names in (("edited", plan["edited"]), ("would write", plan["changes"]), ("wrote", applied)):
            for name in names:
                print(f"  {label}: {name}")
        if plan["blocked"]:
            print(plan["blocked"])
    return 1 if plan["blocked"] and a.operation != "status" else 0
