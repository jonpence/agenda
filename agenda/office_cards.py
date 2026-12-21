"""Resolve private project identities to verified, local checkout snapshots."""
from pathlib import Path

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
