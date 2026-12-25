"""Compose private aliases with read-only searches from the invoking backlog."""
from pathlib import Path
import re

from . import cli, state
from .query import ALIAS, TOKEN, Query, QueryError, literal_query, quote, references, tokenize
from .project_searches import TARGETS
from .references import fingerprint


# Older clients reject this field on use, but can still list and preserve the string.
COMPOSED = "compose:v1 "
SHARED = "compose:v2 "


def project_syntax(text):
    if text.startswith("literal:"):
        return False
    return (any(name.startswith("project.") for name in references(text))
            or any(m[0].lower().lstrip("-").partition(":")[0] in TARGETS and ":$" in m[0]
                   for m in TOKEN.finditer(text.removeprefix("query:"))))


def stored_expression(text, projects):
    """Decode opt-in compositions. Preserve bare @words in older saved searches as text."""
    if text.startswith(SHARED):
        return text[len(SHARED):]
    composed = text.startswith(COMPOSED)
    text = text.removeprefix(COMPOSED)
    if project_syntax(text):
        if not composed and literal_query(text, projects) is not None:
            return "literal: " + text

        def protect_project(match):
            token = match[0]
            if token.lower().startswith("@project.") and ALIAS.fullmatch(token):
                return quote(token)
            key, _, value = token.partition(":")
            if key.lower().lstrip("-") in TARGETS and value.startswith("$"):
                return key + ':"' + value + '"'
            return token
        text = TOKEN.sub(protect_project, text)
    if composed:
        return text
    if "@selection" in text.lower() and not text.startswith("literal:"):
        # Older field values were literal, including in structured expressions.
        def protect(match):
            token = match[0]
            key, _, value = token.partition(":")
            if key.lower().lstrip("-") in ("id", "card", "shares-files", "shares-path") and value.lower() == "@selection":
                return key + ":" + quote(value)
            return token
        text = TOKEN.sub(protect, text)
    if not references(text):
        return text
    if literal_query(text, projects) is not None:
        return "literal: " + text
    tokens = tokenize(text.removeprefix("query:"))
    return "query: " + " ".join(quote(t) if ALIAS.fullmatch(t) else t for t in tokens)


def examples(office):
    """A fresh, editable starting set. Standalone mail cannot attribute an obligation."""
    requests = "waiting:us" if office else "answered:no"
    searches = {
        "morning": f"desk:yes OR (type:request {requests}) sort:created",
        "checks": "desk:check sort:priority,created",
        "decisions": "desk:decision sort:priority,created",
        "unblock": "ready:yes sort:-unblocks,priority",
        "reconsider": "type:card status:open (decision-drift:yes OR stale:yes) sort:priority,created",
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


class _MissingProjectSearch(QueryError):
    """A different checkout may restore a missing project search."""


class Definitions:
    """Compile one local snapshot. Keep a bounded, grouped predicate per referenced name."""

    def __init__(self, items, projects, collections):
        self.collections = collections
        self.items = items
        self.projects = projects
        self.compiled = {}

    def named(self, name, path=()):
        if name in self.compiled:
            return self.compiled[name]
        trail = " → ".join("@" + key for key in (*path, name))
        if name not in self.items:
            error = _MissingProjectSearch if name.startswith("project.") else QueryError
            raise error(f"Unknown saved search {trail}. Use --saved to list names in this scope.")
        if name in path:
            raise QueryError(f"Saved search cycle through {trail}.")
        if len(path) >= 12:
            raise QueryError(f"Use at most 12 nested saved searches. Check {trail}.")
        text = self.items[name]
        shared = name.startswith("project.")
        if shared:
            if len(text) > 32000:
                raise QueryError(f"@{name} is too large. Use at most 32,000 characters.")
            for ref in references(text):
                if not ref.startswith("project."):
                    raise QueryError(f"@{name} cannot use private or temporary name @{ref}.")
        result = self.compile(text, (*path, name))
        query = result[0]
        if shared:
            if query.direct or not (query.tokens or query.literal):
                raise QueryError(f"@{name} needs a filter or text.")
            for term in query.terms:
                if term.collection:
                    term.group(self.collections)
            query.pin_text = "@" + name
            query.pin_tokens = ["@" + name]
            query.edit_tokens = query.pin_tokens
        if query.uses_selection:
            raise QueryError("The reader selection is temporary. Remove @selection before saving.")
        self.compiled[name] = result
        return result

    def compile(self, text, path=()):
        if not references(text):
            return Query(text, self.projects), 0
        tokens, source, pinned = [], [], []
        depth = length = 0
        for token in tokenize(text.removeprefix("query:")):
            pin_group = None
            if not token.lower().startswith("sort:"):
                source.append(token)
            if token.lower() == "@selection" and "selection" not in self.items:
                group = ["id:@selection"]
            elif ALIAS.fullmatch(token):
                child, level = self.named(token[1:].lower(), path)
                depth = max(depth, level + 1)
                if len(path) + depth > 12:
                    raise QueryError(f"Use at most 12 nested saved searches. Check {token}.")
                if child.direct or not (child.tokens or child.literal):
                    raise QueryError(f"{token} needs a filter or text to use inside a query.")
                predicate = child.tokens or [quote(child.literal)]
                group = ["(", *predicate, ")"]
                if child.pin_tokens:
                    # A project alias already supplies its own grouping on refresh.
                    pin_group = child.pin_tokens if len(child.pin_tokens) == 1 else ["(", *child.pin_tokens, ")"]
            else:
                group = [token]
            length += sum(len(t) + 1 for t in group)
            if len(tokens) + len(group) > 256 or length > 32000:
                raise QueryError("Expanded search is too large. Use at most 256 tokens and 32,000 characters.")
            tokens.extend(group)
            pinned.extend(pin_group or group)
        query = Query("query: " + " ".join(tokens), self.projects, source_tokens=source)
        if pinned != tokens:
            query.pin_text = "query: " + " ".join(pinned)
            query.pin_tokens = [t for t in pinned if not t.lower().startswith("sort:")]
        return query, depth

    def resolve(self, text):
        # A saved name inherits its definition's sort order only when used alone.
        if ALIAS.fullmatch(text) and (text.lower() != "@selection" or "selection" in self.items):
            return self.named(text[1:].lower())[0]
        return self.compile(text)[0]

    def validate(self):
        for name in self.items:
            try:
                self.named(name)
            except _MissingProjectSearch:
                # Keep a private alias editable across checkouts. Running it still
                # requires its shared names, as does validating a tracked definition.
                if name.startswith("project."):
                    raise
            except QueryError as exc:
                raise QueryError(f"Check @{name}. {exc}") from None
        return self


def resolve_pin(text, resolver):
    """Refresh tracked names without consulting the user's current private definitions."""
    if not references(text):
        return Query(text, resolver.search_projects)
    collections, searches = resolver.reader.search_definitions()
    return Definitions(searches, resolver.search_projects, collections).resolve(text)


def query_resolver(resolver):
    """Read saved definitions once for this participant, only if a query needs them."""
    definitions = shared = None

    def compile_query(text):
        nonlocal definitions, shared
        text = text.strip()
        names = references(text)
        if not names:
            return Query(text, resolver.search_projects)
        if all(name.startswith("project.") for name in names):
            if shared is None:
                collections, searches = resolver.reader.search_definitions()
                shared = Definitions(searches, resolver.search_projects, collections)
            return shared.resolve(text)
        if definitions is None:
            definitions = SavedSearches(resolver).definitions()
        return definitions.resolve(text)

    return compile_query


def resolve(text, resolver):
    return query_resolver(resolver)(text)


class SavedSearches:
    def __init__(self, resolver):
        self.projects = resolver.search_projects
        self.defaults = examples(resolver.office)
        self.collections, self.shared = resolver.reader.search_definitions()
        key = fingerprint([resolver.office, resolver.projects[resolver.local], resolver.reader.mail_identity()])
        self.path = str(Path(cli.HOST.state_dir()) / "searches" / (key + ".json"))

    def _custom(self):
        try:
            items = state.read(self.path, "queries", dict) or {}
            for name, query in items.items():
                # A null override keeps a removed example hidden across restarts.
                if alias(name) != name:
                    raise ValueError
                if query is not None:
                    if not isinstance(query, str) or query.startswith(("@", "?")):
                        raise ValueError
                    text = stored_expression(query.strip(), self.projects)
                    if not text.strip() or text.startswith("?"):
                        raise ValueError
                    items[name] = text
            return items
        except (OSError, ValueError, state.StateError, RecursionError):
            raise QueryError("Cannot read local searches. Check the local search file before saving.") from None

    def definitions(self, custom=None):
        merged = self.defaults | (self._custom() if custom is None else custom)
        private = {k: v for k, v in merged.items() if v is not None}
        return Definitions(private | self.shared, self.projects, self.collections).validate()

    def read(self):
        return self.definitions().items

    def _save(self, items):
        self.definitions(items)
        encoded = {key: SHARED + text if text and project_syntax(text) else
                   COMPOSED + text if text and references(text) else text
                   for key, text in items.items()}
        state.write(self.path, {"queries": encoded})

    def restore_missing(self):
        """Keep every user definition, including a replacement with the same name."""
        try:
            with state.locked(self.path):
                items = self._custom()
                for name in self.defaults:
                    if name in items and items[name] is None:
                        del items[name]
                self._save(items)
        except (OSError, state.StateError):
            raise QueryError("Cannot restore examples. Check the state directory.") from None

    def change(self, name, *, query=None, previous=None):
        """A rename or update must still refer to the definition the user saw."""
        try:
            with state.locked(self.path):
                items = self._custom()
                if previous:
                    old, expected = previous
                    if old.startswith("project."):
                        raise QueryError("Project searches are read-only here. Edit [searches] in todo.toml.")
                    if items.get(old, self.defaults.get(old)) != expected:
                        raise QueryError("Saved search changed. Reopen it before editing.")
                    if name is None or alias(name) != old:
                        users = sorted("@" + k for k, v in (self.defaults | items).items()
                                       if v and old in references(v))
                        if users:
                            raise QueryError(f"@{old} is used by {', '.join(users)}. Update those searches first.")
                    if old in self.defaults:
                        items[old] = None
                    else:
                        del items[old]
                if name is not None:
                    key = alias(name)
                    if key == "selection" and not (previous and previous[0] == key):
                        raise QueryError("@selection is reserved for the current reader selection.")
                    if items.get(key, self.defaults.get(key)) is not None:
                        raise QueryError(f"@{key} already exists. Choose another name or update it explicitly.")
                    query = (query or "").strip()
                    if not query or query.startswith("?") or (query.startswith("@") and not references(query)):
                        raise QueryError("Choose a search to save.")
                    # A name on its own would otherwise reopen the alias picker.
                    items[key] = "query: " + query if ALIAS.fullmatch(query) else query
                    if project_syntax(query):
                        parsed, _ = self.definitions(items).named(key)
                        for term in parsed.terms:
                            if term.collection:
                                term.group(self.collections)
                self._save(items)
        except (OSError, state.StateError):
            raise QueryError("Cannot write local searches. Check the state directory.") from None
