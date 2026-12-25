"""Tracked query definitions. Only the invoking backlog supplies names to a search."""
from dataclasses import dataclass
import re

from . import cli, office, vocabulary


CARD = frozenset(("card",))
DECISION = frozenset(("decision",))
TARGETS = {
    **dict.fromkeys(("id", "mentions", "links-to"), CARD | DECISION),
    **dict.fromkeys(("depends", "accept-waiting", "at-risk", "blocker", "relates", "linked", "found",
                     "linking-card", "cited-by", "card", "origin", "associated"), CARD),
    **dict.fromkeys(("decision", "changed-decision", "linking-decision"), DECISION),
}


@dataclass(frozen=True)
class Collection:
    kind: str
    ids: tuple[str, ...]


def load(settings):
    collections, searches = {}, {}
    for table in ("collections", "searches"):
        entries = settings.get(table, {})
        if not isinstance(entries, dict):
            raise ValueError(f"[{table}] needs a table of names")
        for name in entries:
            if not vocabulary.NAME.fullmatch(name):
                raise ValueError(f"Invalid name in [{table}]. Use a short lowercase name starting with a letter.")
    for name, data in settings.get("collections", {}).items():
        label = f"[collections.{name}]"
        if not isinstance(data, dict) or data.keys() != {"type", "ids"} or data["type"] not in ("card", "decision"):
            raise ValueError(f'{label} needs type = "card" or "decision" and ids')
        kind, ids = data["type"], data["ids"]
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise ValueError(f"{label} needs a nonempty list of string IDs")
        if len(set(ids)) != len(ids):
            raise ValueError(f"{label} contains duplicate IDs")
        for value in ids:
            alias, sep, ident = value.rpartition(":")
            if sep:
                try:
                    office._name(alias)
                except office.OfficeError:
                    raise ValueError(f"{label} has an invalid project alias in {value!r}") from None
            if not (cli.ID_RE.fullmatch(ident) if kind == "card" else re.fullmatch("[0-9]+", ident)):
                raise ValueError(f"{label} has an invalid {kind} ID {value!r}")
        collections[name] = Collection(kind, tuple(ids))
    for name, text in settings.get("searches", {}).items():
        if not isinstance(text, str) or not text.strip() or text.strip().startswith("?"):
            raise ValueError(f"[searches] {name} needs a search expression")
        searches["project." + name] = text.strip()
    return collections, searches


def problems(backlog, reader):
    """Check local targets offline and qualified ones through a verified office connection."""
    from .saved_searches import Definitions, QueryError

    for name, group in backlog.collections.items():
        for value in group.ids:
            target, ident = backlog, value
            if ":" in value:
                if reader is None:
                    continue
                try:
                    project, ident = reader.node(value)
                    target = reader.backlog(project)
                except office.OfficeError:
                    yield f"todo.toml [collections.{name}] unavailable target {value}"
                    continue
            if group.kind == "decision" and target.record_problems():
                yield f"todo.toml [collections.{name}] unavailable decision {value}"
            elif ident not in (target.cards if group.kind == "card" else target.records()):
                yield f"todo.toml [collections.{name}] missing {group.kind} {value}"
    definitions = Definitions(backlog.searches, None, backlog.collections)
    for name in backlog.searches:
        try:
            query, _ = definitions.named(name)
            for term in query.terms:
                if term.key.startswith("vocab") and term.value not in backlog.vocabularies:
                    yield f"todo.toml @{name} missing vocabulary {term.value}"
        except QueryError as exc:
            yield f"todo.toml @{name}. {exc}"
