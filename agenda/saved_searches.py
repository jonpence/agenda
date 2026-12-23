"""Explicit, local saves. Each participant sees only its own definitions."""
from pathlib import Path
import re

from . import cli, state
from .query import Query, QueryError
from .references import fingerprint


def examples(office):
    """A fresh, editable starting set. Standalone mail cannot attribute an obligation."""
    requests = "waiting:us" if office else "answered:no"
    searches = {
        "morning": f"desk:yes OR (type:request {requests}) sort:created",
        "checks": "desk:check sort:priority,created",
        "decisions": "desk:decision sort:priority,created",
        "unblock": "ready:yes sort:-unblocks,priority",
        "revisit": "type:card status:open blocked:no has:depends priority:3..5 age:>2w sort:created",
        "blocked": "type:card (status:open OR status:active) priority:1..2 blocked:yes sort:priority,-created",
        "findings": "unresolved:yes (severity:high OR severity:critical) sort:-severity,created",
        "rechecks": 'disposition:"awaiting recheck" sort:created',
        "questions": "type:decision has:unsettled",
        "stale": "type:card stale:yes -status:active sort:priority,created",
        "unsized": "status:open priority:1..2 -has:size sort:priority,-activity",
        "unanswered": "type:request answered:no sort:created",
    }
    if office:
        searches.update(reply="type:request waiting:us sort:created",
                        followup="type:request waiting:them idle:>3d sort:activity")
    return searches


def alias(value):
    name = value.strip().removeprefix("@").lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name):
        raise QueryError("Start with a letter. Use up to 48 letters, numbers, dashes or underscores.")
    return name


class SavedSearches:
    def __init__(self, resolver):
        self.projects = tuple(resolver.projects)
        self.defaults = examples(resolver.office)
        key = fingerprint([resolver.office, resolver.projects[resolver.local], resolver.reader.mail_identity()])
        self.path = str(Path(cli.HOST.state_dir()) / "searches" / (key + ".json"))

    def _custom(self):
        try:
            items = state.read(self.path, "queries", dict) or {}
            for name, query in items.items():
                # A null override keeps a removed example hidden across restarts.
                if alias(name) != name or (query is not None and (
                        not isinstance(query, str) or not query.strip() or query.startswith(("@", "?")))):
                    raise ValueError
            return items
        except (OSError, ValueError, state.StateError, RecursionError):
            raise QueryError("Cannot read local searches. Check the local search file before saving.") from None

    def read(self):
        return {k: v for k, v in (self.defaults | self._custom()).items() if v is not None}

    def restore_missing(self):
        """Keep every user definition, including a replacement with the same name."""
        try:
            with state.locked(self.path):
                items = self._custom()
                for name in self.defaults:
                    if name in items and items[name] is None:
                        del items[name]
                state.write(self.path, {"queries": items})
        except (OSError, state.StateError):
            raise QueryError("Cannot restore examples. Check the state directory.") from None

    def change(self, name, *, query=None, previous=None):
        """A rename or update must still refer to the definition the user saw."""
        try:
            with state.locked(self.path):
                items = self._custom()
                if previous:
                    old, expected = previous
                    if items.get(old, self.defaults.get(old)) != expected:
                        raise QueryError("Saved search changed. Reopen it before editing.")
                    if old in self.defaults:
                        items[old] = None
                    else:
                        del items[old]
                if name is not None:
                    key = alias(name)
                    if items.get(key, self.defaults.get(key)) is not None:
                        raise QueryError(f"@{key} already exists. Choose another name or update it explicitly.")
                    if not query or not query.strip() or query.startswith(("@", "?")):
                        raise QueryError("Choose a search to save.")
                    Query(query, self.projects)
                    items[key] = query
                state.write(self.path, {"queries": items})
        except (OSError, state.StateError):
            raise QueryError("Cannot write local searches. Check the state directory.") from None
