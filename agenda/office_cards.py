"""Resolve private project identities to verified, local checkout snapshots."""
from collections import defaultdict
from functools import cached_property
from pathlib import Path
from uuid import uuid4

from . import office, office_projects, state
from .office_store import OfficeError


class Reader:
    """One command sees a single backlog per project, even across linked worktrees."""

    def __init__(self, store):
        self.store = store
        self._paths = office._connections(store)
        self._cache = {}
        self._aliases = {p["alias"]: key for key, p in store.projects.items()}

    @classmethod
    def here(cls, backlog, name):
        return cls.connected(backlog, office.connected(backlog, name))

    @classmethod
    def connected(cls, backlog, connection):
        reader = cls(connection.store)
        reader.local = connection.project
        reader._verify(reader.local, backlog)
        reader._cache[reader.local] = backlog
        return reader

    def project(self, alias):
        if alias not in self._aliases:
            raise OfficeError("Unknown office project")
        return self._aliases[alias]

    def alias(self, project):
        return self.store.projects[project]["alias"]

    def folder_aliases(self, folder):
        """Compare a move stub with known bindings without opening a path from prose."""
        return [alias for alias, key in self._aliases.items()
                if isinstance(self._paths.get(key), dict) and self._paths[key].get("backlog") == folder]

    def node(self, reference):
        alias, sep, ident = reference.partition(":")
        return (self.project(alias), ident) if sep else (self.local, reference)

    def label(self, node):
        return f"{self.alias(node[0])}:{node[1]}"

    def _verify(self, project, backlog):
        roots = self.store.projects[project].get("roots")
        if (office._check(self.store, backlog, self._paths) != project
                or (roots and office_projects.roots(backlog) != roots)):
            raise OfficeError("Project identity or Git history changed")

    def backlog(self, project):
        from . import cli
        if project not in self._cache:
            self._cache[project] = None
            try:
                path = self._paths[project]["backlog"]
                if isinstance(path, str) and Path(path).is_absolute():
                    backlog = cli.Backlog(path)
                    self._verify(project, backlog)
                    if not backlog.problems and all(Path(c.path).stem == c.id for c in backlog.cards.values()):
                        self._cache[project] = backlog
            except (KeyError, ValueError, TypeError, AttributeError, OSError, cli.TodoError, OfficeError,
                    state.StateError, cli.publication.PublicationError):
                pass
        if self._cache[project] is None:
            raise OfficeError(f"Project {self.alias(project)} unavailable. Check its backlog and office connection")
        return self._cache[project]

    @cached_property
    def dependencies(self):
        from .office_dependencies import Dependencies
        return Dependencies(self)

    def view(self, project):
        backlog = self.backlog(project)
        if backlog.office_dependencies is None:
            backlog.office_dependencies = {ident: rows for ident in backlog.cards
                                           if (rows := self.dependencies.states((project, ident)))}
        return backlog

    def identity(self, node):
        return dict(project=self.alias(node[0]), qualified_id=self.label(node))

    def active(self, kind):
        return (link for key, link in self.store.links.items()
                if link["kind"] == kind and key not in self.store.removals)

    def require_card(self, node):
        if node[1] not in self.backlog(node[0]).cards:
            raise OfficeError(f"Unknown card {self.label(node)}")

    def change(self, kind, source, target, remove):
        """Collapse concurrent copies for display and retire every observed copy on removal."""
        matches = [link for link in self.active(kind) if _matches(link, source, target)]
        if remove:
            for link in matches:
                self.store.add("removals", dict(id=link["id"]))
        elif not matches:
            self.store.add("links", dict(id=uuid4().hex, kind=kind, project=source[0], card=source[1],
                                         peer=target[0], other=target[1]))
        return bool(matches) == remove

    def relations(self, node):
        peers = set()
        for link in self.active("relates"):
            source, target = endpoints(link)
            if node in (source, target):
                peers.add(target if node == source else source)
        rows = []
        for peer in sorted(peers, key=self.label):
            try:
                card = self.backlog(peer[0]).cards.get(peer[1])
                status = card.status if card else "missing"
            except OfficeError:
                status = "unavailable"
            rows.append(dict(card=self.label(peer), status=status))
        return rows

    @cached_property
    def correspondence(self):
        return Correspondence(office.Connection(self.store, self.local))

    def details(self, node):
        return dict(office_links=self.relations(node), correspondence=self.correspondence.for_card(self.label(node)))


def details_text(details):
    lines = [f"Related: {row['card']} ({row['status']})" for row in details["office_links"]]
    for row in details["correspondence"]:
        state = "answered" if row["answer"] else "pending"
        lines.append(f"Mail {row['id']} ({state}) {row['source']} -> {row['target']} on {row['card']}"
                     + (f" with {', '.join(row['associated'])}" if row["associated"] else ""))
    return "\n\n" + "\n".join(lines) if lines else ""


def endpoints(link):
    return (link["project"], link["card"]), (link["peer"], link["other"])


def _matches(link, source, target):
    pair = endpoints(link)
    return pair == (source, target) or (link["kind"] == "relates" and pair == (target, source))


def link_cards(a, backlog):
    from .office_sync import automatic
    reader = Reader.here(backlog, a.office)
    source = reader.local, a.card
    target = reader.node(a.other)
    if target[0] == reader.local:
        raise OfficeError("Specify a card in another project as ALIAS:ID")
    kind = "depends" if a.depends else "relates"
    remove = a.action == "unlink"
    with reader.store.transaction():
        if not remove:
            reader.require_card(source)
            reader.require_card(target)
            if a.depends:
                reader.dependencies.check_add(source, target)
        changed = reader.change(kind, source, target, remove)
    automatic(reader.store)
    return dict(action=a.action, kind=kind, card=reader.label(source), other=reader.label(target), changed=changed)


class Correspondence:
    """Index only the requests visible from this project. A thread can change recipients."""

    def __init__(self, connection):
        store = connection.store
        attached = defaultdict(set)
        for key, link in store.links.items():
            if link["kind"] == "thread" and key not in store.removals:
                attached[link["other"], link["project"]].add(f"{connection.alias(link['project'])}:{link['card']}")
        answers = {m["request"]: m["id"] for m in store.messages.values()
                   if m["kind"] == "reply" and m["id"] not in store.resolutions}
        self._cards = defaultdict(list)
        self._requests = []
        for m in store.messages.values():
            if m["kind"] != "request":
                continue
            source, target = (store.inboxes[m[k]]["project"] for k in ("source", "target"))
            if connection.project not in (source, target):
                continue
            origin = f"{connection.alias(source)}:{m['card']}"
            others = attached[m["thread"], source] | attached[m["thread"], target]
            row = dict(id=m["id"], thread=m["thread"], card=origin, associated=sorted(others),
                       source=connection.label(m["source"]), target=connection.label(m["target"]),
                       answer=answers.get(m["id"]))
            self._requests.append(row)

        def order(row):
            root, ident = row["thread"], row["id"]
            return store.messages[root]["time"], root, ident != root, store.messages[ident]["time"], ident

        self._requests.sort(key=order)
        for row in self._requests:
            for card in {row["card"], *row["associated"]}:
                self._cards[card].append(row)

    def for_card(self, card=None):
        return self._requests if card is None else self._cards.get(card, [])


def associate(a, backlog, connection):
    from .office_sync import automatic
    reader = Reader.connected(backlog, connection)
    source = reader.local, a.card
    with reader.store.transaction():
        request = reader.store.messages.get(a.id)
        if not request or request["kind"] != "request":
            raise OfficeError("Expected a visible request ID")
        origin = reader.store.inboxes[request["source"]]["project"]
        if reader.local not in (origin, reader.store.inboxes[request["target"]]["project"]):
            raise OfficeError("Expected a visible request ID")
        if source == (origin, request["card"]):
            raise OfficeError("The originating card always belongs to the conversation")
        if not a.remove:
            reader.require_card(source)
        changed = reader.change("thread", source, (origin, request["thread"]), a.remove)
    automatic(reader.store)
    return dict(thread=request["thread"], card=reader.label(source), changed=changed)
