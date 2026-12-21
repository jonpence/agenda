"""Connect local Git backlogs to private offices. Paths never enter office history."""
import os
from pathlib import Path
import re

from . import state
from .office_store import OfficeError, Store


def _name(value):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,47}", value) or re.fullmatch("con|prn|aux|nul|com[1-9]|lpt[1-9]", value):
        raise OfficeError("Expected a short lowercase name starting with a letter")
    return value


def home():
    from . import cli
    # Sandboxes may redirect local application data separately for each process.
    base = Path(cli.HOST.state_dir()) if os.getenv("AGENDA_HOME") else Path.home() / ".local/share/agenda"
    return base / "offices"


def open_store(name, create=False):
    root = home() / _name(name)
    pin = str(home() / (name + ".identity"))
    with state.locked(pin):
        expected = state.read(pin, "id", str)
        if expected and not root.is_dir():
            raise OfficeError("Office missing. Restore the original office before continuing")
        store = Store(root, create=create and not expected)
        if expected is None:
            if not create:
                raise OfficeError("Office has not been attached")
            state.write(pin, {"id": store.id})
        elif expected != store.id:
            raise OfficeError("Office identity changed")
        elif create:
            with store.transaction():
                pass
        return store


def _summary(name, store):
    return dict(name=name, id=store.id, projects=len(store.projects), inboxes=len(store.inboxes),
                messages=len(store.messages), pending_commit=store.pending(), backup="local only")


def execute(a):
    if a.action == "list":
        return [_summary(p.stem, open_store(p.stem)) for p in sorted(home().glob("*.identity"))]
    return _summary(a.office, open_store(a.office, create=a.action == "init"))
def cmd(a):
    from . import cli
    result = execute(a)
    if cli.FMT == "json":
        return cli.print_json(result)
    for row in result if isinstance(result, list) else [result]:
        print("  ".join(f"{k}={v}" for k, v in row.items()))


def commands(sub_parser):
    p = sub_parser("office", "manage optional private correspondence across local Git projects")
    group = p.add_subparsers(dest="action", required=True)

    def command(name, help_text):
        q = sub_parser(name, help_text, group=group)
        q.set_defaults(func=cmd)
        if name != "list":
            q.add_argument("office", metavar="OFFICE")
        return q

    command("init", "initialize or recover a local office without connecting a project")
    command("list", "list initialized offices")
    command("status", "inspect local history and commit status")
