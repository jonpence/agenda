"""Resolve private project identities to verified, local checkout snapshots."""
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
        connection = office.connected(backlog, name)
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

    def details(self, node):
        return dict(office_links=self.relations(node))


def details_text(details):
    lines = [f"Related: {row['card']} ({row['status']})" for row in details["office_links"]]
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
    remove = a.action == "unlink"
    with reader.store.transaction():
        if not remove:
            reader.require_card(source)
            reader.require_card(target)
        changed = reader.change("relates", source, target, remove)
    automatic(reader.store)
    return dict(action=a.action, card=reader.label(source), other=reader.label(target), changed=changed)
