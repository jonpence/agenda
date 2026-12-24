"""Connect local Git backlogs to private offices. Paths never enter office history."""
import os
from contextlib import nullcontext
from pathlib import Path
import re
from uuid import uuid4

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


def open_store(name, create=False, *, snapshot=False):
    root = home() / _name(name)
    pin = str(home() / (name + ".identity"))
    with nullcontext() if snapshot else state.locked(pin):
        expected = state.read(pin, "id", str)
        if expected and not root.is_dir():
            raise OfficeError("Office missing. Restore the original office before continuing")
        store = Store(root, create=create and not expected, snapshot=snapshot)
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


def _marker(B, store):
    from . import cli
    if not cli.git_of(B)[0]:
        raise OfficeError("Joining an office requires a Git project")
    path, _ = cli._record(B, "office-" + store.id)
    return Path(path)


def _links(store):
    return str(home() / (store.id + ".links"))


def _connections(store):
    return state.read(_links(store), "projects", dict) or {}


def _location(B):
    from . import cli
    return cli.checkout_of(B)[0]


def _check(store, B, links):
    marker = _marker(B, store)
    ident = state.read(str(marker), "project", str)
    if ident not in store.projects or links.get(ident, {}).get("location") != _location(B):
        raise OfficeError("Project not connected here. Use office join or discover")
    return ident


class Connection:
    def __init__(self, store, project):
        self.store = store
        self.project = project

    def alias(self, project):
        return self.store.projects[project]["alias"]

    def label(self, ident):
        box = self.store.inboxes[ident]
        return self.alias(box["project"]) + ":" + box["name"]

    def address(self, name):
        wanted = name if ":" in name else self.alias(self.project) + ":" + name
        for ident in self.store.inboxes:
            if self.label(ident) == wanted:
                return ident
        raise OfficeError("Unknown office inbox")

    def local(self, name):
        ident = self.address(name)
        if self.store.inboxes[ident]["project"] != self.project:
            raise OfficeError("Expected an inbox in the current project")
        return ident


def connected(B, name, *, snapshot=False):
    store = open_store(name, snapshot=snapshot)
    with nullcontext() if snapshot else state.locked(_links(store)):
        return Connection(store, _check(store, B, _connections(store)))


def _add_inbox(store, project, name):
    for box in store.inboxes.values():
        if box["project"] == project and box["name"] == name:
            return box
    record = dict(id=uuid4().hex, project=project, name=_name(name))
    store.add("inboxes", record)
    return record


def _bind_path(store, links, ident, B):
    links[ident] = dict(location=_location(B), backlog=B.root)
    state.write(_links(store), {"projects": links})


def join(store, B, alias, reconnect=False):
    marker = _marker(B, store)
    _name(alias)
    with state.locked(_links(store)):
        links = _connections(store)
        here = state.read(str(marker), "project", str)
        with store.transaction():
            ident = next((i for i, p in store.projects.items() if p["alias"] == alias), None)
            if here and ident != here:
                raise OfficeError("This backlog already has a different project identity")
            if ident and not here and not reconnect:
                raise OfficeError("Existing project. Use --reconnect to attach it explicitly")
            if ident in links and links[ident]["location"] != _location(B) and not reconnect:
                raise OfficeError("Already connected elsewhere. Use discover or --reconnect")
            if not ident:
                if reconnect:
                    raise OfficeError("Cannot reconnect an unknown project")
                ident = uuid4().hex
                from .office_projects import roots
                store.add("projects", dict(id=ident, alias=alias, roots=roots(B)))
            _add_inbox(store, ident, "main")
        marker.parent.mkdir(parents=True, exist_ok=True)
        state.write(str(marker), {"project": ident})
        _bind_path(store, links, ident, B)
        return store.projects[ident]


def leave(store, B):
    with state.locked(_links(store)):
        links = _connections(store)
        ident = _check(store, B, links)
        del links[ident]
        state.write(_links(store), {"projects": links})
        return dict(disconnected=store.projects[ident]["alias"])


def discover(store, folder):
    """Only rediscover known local identities. Never match on a folder name alone."""
    from . import cli
    candidates = {}
    if not Path(folder).is_dir():
        raise OfficeError("Expected a directory to search")
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if "todo.toml" not in files:
            continue
        B = cli.Backlog(root)
        if not cli.git_of(B)[0]:
            continue
        ident = state.read(str(_marker(B, store)), "project", str)
        if ident in store.projects:
            candidates.setdefault(ident, {})[os.path.normcase(os.path.realpath(B.root))] = B
    result = []
    with state.locked(_links(store)):
        links = _connections(store)
        for ident, project in store.projects.items():
            choices = candidates.get(ident, {})
            old = links.get(ident)
            if old and Path(old["backlog"], "todo.toml").is_file():
                prior = cli.Backlog(old["backlog"])
                if cli.git_of(prior)[0] and state.read(str(_marker(prior, store)), "project", str) == ident:
                    # Keep the selected branch when other worktrees share its marker.
                    # A separate clone with the same marker still needs disambiguation.
                    choices = {path: b for path, b in choices.items() if _location(b) != _location(prior)}
                    choices[os.path.normcase(os.path.realpath(prior.root))] = prior
            status = "missing"
            if len(choices) > 1:
                status = "ambiguous"
            elif choices:
                _bind_path(store, links, ident, next(iter(choices.values())))
                status = "connected"
            result.append(dict(project=project["alias"], status=status))
    return result


def _summary(name, store):
    from .office_sync import status
    return dict(name=name, id=store.id, projects=len(store.projects), inboxes=len(store.inboxes),
                messages=len(store.messages), pending_commit=store.pending(), **status(store))


def _setup(a):
    from . import office_remote, office_sync
    _name(a.office)
    restoring = a.action == "restore"
    if (a.manual or not restoring) and not a.backup:
        raise OfficeError("Explicit --backup consent is required")
    if a.trust_remote and not a.remote:
        raise OfficeError("--trust-remote requires --remote")
    if restoring and a.source and not a.projects:
        raise OfficeError("--source requires --projects DIRECTORY")
    config = office_remote.destination(github=a.office if a.github == "" else a.github, remote=a.remote,
                                       trust=a.trust_remote, backup=a.backup, create=not restoring)
    if restoring:
        from .office_projects import recover
        store = office_sync.restore(a.office, config, auto=not a.manual)
        projects = recover(store, a.projects, a.source)
        return dict(_summary(a.office, store), checkouts=projects)
    store = open_store(a.office, create=True)
    office_sync.configure(store, config, auto=not a.manual)
    return _summary(a.office, store)


def execute(a):
    from . import cli, office_sync
    if a.action == "doctor":
        from .office_doctor import diagnose
        return diagnose(a.office, a.repair)
    if a.action == "restore" or (a.action == "init" and (a.github is not None or a.remote is not None
                                                       or a.backup or a.manual or a.trust_remote)):
        return _setup(a)
    if a.action in ("sync", "disconnect-backup"):
        store = open_store(a.office)
        return office_sync.sync(store, a.prefer) if a.action == "sync" else office_sync.disconnect(store)
    if a.action == "next":
        from .office_next import recommend
        return recommend(open_store(a.office), project=a.project, show_all=a.all)
    if a.action == "overview":
        from .office_overview import overview
        return overview(open_store(a.office))
    if a.action == "reconnect":
        from .office_projects import recover
        return recover(open_store(a.office), a.projects, a.source)
    if a.action == "list":
        return [_summary(p.stem, open_store(p.stem)) for p in sorted(home().glob("*.identity"))]
    if a.action in ("init", "status", "discover", "join", "leave"):
        store = open_store(a.office, create=a.action == "init")
        if a.action == "join":
            result = join(store, cli._load(a), a.alias, a.reconnect)
            office_sync.automatic(store)
            return result
        if a.action == "leave":
            return leave(store, cli._load(a))
        if a.action == "discover":
            return discover(store, a.folder)
        if a.action == "init":
            office_sync.automatic(store)
        return _summary(a.office, store)
    B = cli._load(a)
    if a.action in ("link", "unlink"):
        from .office_cards import link_cards
        return link_cards(a, B)
    office = connected(B, a.office)
    store, project = office.store, office.project
    if a.action == "inbox":
        if a.operation == "add":
            if not a.name:
                raise OfficeError("Specify an inbox name")
            with store.transaction():
                _add_inbox(store, project, a.name)
            office_sync.automatic(store)
        elif a.name:
            raise OfficeError("List takes no inbox name")
        return [dict(id=i, address=office.label(i)) for i in sorted(store.inboxes, key=office.label)]
    if a.action == "migrate":
        from .office_mail import migrate
        result = migrate(store, project, cli._mailbox(B)[0], a.dry_run)
        if not a.dry_run:
            office_sync.automatic(store)
        return result
    return notices(office, a)


def cmd(a):
    from . import cli
    try:
        result = execute(a)
    except KeyboardInterrupt:
        if a.action == "pending" and a.wait:
            return 130
        raise
    if cli.FMT == "json":
        cli.print_json(result)
    elif a.action == "next":
        from .office_next import render
        print(render(result, markdown=cli.FMT == "markdown"))
    else:
        for row in result if isinstance(result, list) else [result]:
            print("  ".join(f"{k}={v}" for k, v in row.items()))
    if a.action == "pending" and a.wait and not result:
        return 1
    if a.action == "doctor" and any(row["status"] == "problem" for row in result):
        return 1


def commands(sub_parser):
    from .cli import _seconds
    p = sub_parser("office", "manage optional private correspondence across local Git projects")
    group = p.add_subparsers(dest="action", required=True)

    def command(name, help_text, description=None):
        q = sub_parser(name, help_text, description, group=group)
        q.set_defaults(func=cmd)
        if name != "list":
            q.add_argument("office", metavar="OFFICE")
        return q

    init = command("init", "initialize an office or configure a private backup")
    restore = command("restore", "restore into a fresh office and optionally reconnect projects")
    for p in (init, restore):
        dest = p.add_mutually_exclusive_group(required=p is restore)
        dest.add_argument("--github", nargs="?", const="", metavar="OWNER/REPO", help="private GitHub repository")
        dest.add_argument("--remote", help="absolute bare Git directory or repository URL")
        p.add_argument("--trust-remote", action="store_true", help="explicitly trust an unverifiable destination")
        p.add_argument("--backup", action="store_true", help="consent to publishing correspondence to this destination")
        p.add_argument("--manual", action="store_true", help="after setup publish only on explicit sync")
    reconnect = command("reconnect", "attach projects to a recovered office using Git history")
    for p in (restore, reconnect):
        p.add_argument("--projects", metavar="DIRECTORY", help="look for matching local projects here")
        p.add_argument("--source", action="append", default=[], metavar="ALIAS=REPOSITORY",
                       help="explicit trusted source to clone for a missing checkout (repeatable)")
    command("sync", "exchange immutable office records with the configured backup").add_argument(
        "--prefer", action="append", nargs=2, default=[], metavar=("ACCEPTED", "OTHER"),
        help="explicitly reconcile two competing final answer IDs, preserving both (repeatable)")
    command("disconnect-backup", "stop synchronization without changing either repository")
    command("doctor", "check office integrity, bindings, checkouts and backup health").add_argument(
        "--repair", action="store_true", help="finish pending commits and repair verified local indexes")
    command("list", "list initialized offices")
    command("status", "inspect local history and commit status")
    command("overview", "count outstanding requests and human checks across the office",
            "Read office totals and project and inbox counts from any directory. See unanswered requests, "
            "clarifications, known human checks and the last local backup status. "
            "Use office next for a recommended action or office pending for a subscriber's unseen notices.")
    p = command("next", "recommend whose turn it is across projects, including mail and human checks",
                "From any directory, find the next action across this office. Clarifications and human checks "
                "come before replies, prerequisites and other ready cards. This advice never claims work or "
                "acknowledges mail. Use office overview for totals or pick for a free card in one backlog.")
    p.add_argument("--project", metavar="ALIAS", help="only actions for this project")
    p.add_argument("--all", action="store_true", help="show every available action and blocked card")
    for action in ("link", "unlink"):
        p = command(action, f"{action} a local card and another project's card privately")
        p.add_argument("card", metavar="ID")
        p.add_argument("other", metavar="ALIAS:ID")
        p.add_argument("--depends", action="store_true", help="the local card requires the other card to be done")
    p = command("join", "connect the current Git backlog and create its main inbox")
    p.add_argument("--as", dest="alias", required=True)
    p.add_argument("--reconnect", action="store_true", help="explicitly attach an existing project identity here")
    command("leave", "disconnect this checkout without removing correspondence")
    command("discover", "find relocated Git backlogs by local identity").add_argument("folder")
    p = command("inbox", "list addresses or create a local inbox")
    p.add_argument("operation", choices=["add", "list"])
    p.add_argument("name", nargs="?")
    command("migrate", "import an idle legacy mailbox without switching listeners").add_argument("--dry-run", action="store_true")
    notifications = {
        "bind": "route an inbox's notices to a local subscriber",
        "unbind": "stop routing an inbox's notices to that subscriber",
        "register": "route a sent request's follow-ups and answers to a local subscriber",
        "pending": "list or wait for a subscriber's unseen notices in this project",
        "seen": "acknowledge handled notices by their id from pending",
    }
    for name, summary in notifications.items():
        p = command(name, summary)
        p.add_argument("--subscriber", required=True)
        if name in ("bind", "unbind"):
            p.add_argument("address")
        if name == "bind":
            p.add_argument("--replace", action="store_true")
        if name == "register":
            p.add_argument("request")
        if name == "pending":
            p.add_argument("--wait", action="store_true", help="wait for any unseen notice for this subscriber here")
            p.add_argument("--timeout", type=_seconds, metavar="SECONDS",
                           help="limit --wait to this many seconds (zero checks once, timeout exits 1)")
        if name == "seen":
            p.add_argument("ids", nargs="+", metavar="NOTICE_ID",
                           help="use the id field from office pending for each handled notice. "
                                "For a follow-up with id X and request Y, pass X. This leaves other notices pending.")


def notices(office, a):
    from .office_notices import Notices
    routes = Notices(office.store, home() / ".local")
    user = a.subscriber
    if a.action == "bind":
        routes.bind(office.local(a.address), user, a.replace)
    elif a.action == "unbind":
        routes.unbind(office.local(a.address), user)
    elif a.action == "register":
        record = office.store.messages.get(a.request)
        if not record or office.store.inboxes[record["source"]]["project"] != office.project:
            raise OfficeError("Expected a request sent from this project")
        routes.register(a.request, user)
    elif a.action == "pending":
        if a.wait:
            from .cli import _mail_wait
            return _mail_wait(routes.waiter(user, office.project), a.timeout)
        if a.timeout is not None:
            raise OfficeError("office pending --timeout requires --wait")
        return routes.pending(user, office.project)
    else:
        routes.seen(user, a.ids, project=office.project)
    return dict(action=a.action, subscriber=user)
