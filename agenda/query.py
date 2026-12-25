"""Structured reader queries. One vocabulary for validation, help, completion and ordering."""
from dataclasses import dataclass, field as default_field
from datetime import UTC, date, datetime
from difflib import get_close_matches
from fnmatch import translate
from heapq import merge
import re

from . import card_filters, mail, vocabulary
from .project_searches import TARGETS
from .references import SECTION_PREFIX


class QueryError(ValueError):
    pass


TYPES = ("card", "decision", "annotation", "review", "thread", "request", "message")
MAIL = TYPES[-3:]
CARD = ("card",)
REVIEW = ("review",)
NOTE = ("annotation",)
DECISION = ("decision",)
BOOL = ("yes", "no")
CALLOUTS = ("note", "tip", "important", "warning", "caution")
SCALARS = ("date", "number", "duration")
EDIT_FIELDS = frozenset(("edited", "since-edit", "edit-state"))
DRIFT_FIELDS = frozenset(("decision-drift", "changed-decision"))
HISTORY_FIELDS = EDIT_FIELDS | DRIFT_FIELDS | {"stale"}


@dataclass(frozen=True)
class Field:
    types: tuple
    description: str
    format: str
    choices: tuple

    @property
    def sortable(self):
        return self.format not in ("text", "reference", "vocabulary")

    @property
    def hint(self):
        if self.choices:
            return " / ".join(self.choices)
        return {"vocabulary": "project list name", "text": 'contains   "two words"', "number": "1..3, >=2", "date": "YYYY-MM-DD, >=, ..",
                "duration": ">3d, 1h..2w", "revision": "commit prefix",
                "reference": "T-15 or press:T-15"}.get(self.format, "exact value")


FIELDS = {}


def field(name, types, description, fmt="value", choices=()):
    if name in TARGETS:
        kinds = " or ".join(sorted(TARGETS[name]))
        description += f" (also accepts a {kinds} collection, $name)"
    FIELDS[name] = Field(types, description, fmt, BOOL if fmt == "bool" else choices)


field("type", TYPES, "Kind of result", choices=TYPES)
field("project", TYPES, "Project or originating project of a request")
field("id", TYPES, "Local or qualified record ID")
field("title", TYPES, "Title or caption", "text")
field("body", TYPES, "Record text", "text")
field("word", TYPES, "Whole word or quoted phrase in IDs, titles or text", "text")
field("vocab", TYPES, "Named vocabulary in visible titles and text", "vocabulary")
field("vocab.title", CARD + NOTE + DECISION + ("request",), "Named vocabulary in the title", "vocabulary")
field("vocab.body", TYPES, "Named vocabulary in record text", "vocabulary")
for section in ("description", "criteria", "notes", "check"):
    field("vocab." + section, CARD, "Named vocabulary in card " + section, "vocabulary")
field("callout", TYPES, "Markdown callout in record text", choices=CALLOUTS)
field("created", TYPES, "Date created", "date")
field("activity", TYPES, "Latest recorded visible activity", "date")
field("age", TYPES, "Time since creation", "duration")
field("idle", TYPES, "Time since latest activity", "duration")
field("mentions", TYPES, "Reference in visible text")
field("backlinks", TYPES, "Number of incoming links", "number")
field("links-to", CARD + DECISION, "Qualified ID of a card or decision this record links to")
field("live-backlinks", CARD + DECISION, "Distinct open, active or waiting cards linking here", "number")
field("decision-backlinks", CARD + DECISION, "Distinct decision records linking here", "number")
field("linking-card", CARD + DECISION, "Qualified ID of an unfinished card linking here")
field("linking-decision", CARD + DECISION, "Qualified ID of a decision linking here")
field("name", CARD, "Short card name")
field("kind", CARD, "Card kind")
field("status", CARD, "Card status", choices=card_filters.STATUSES)
field("priority", CARD, "Priority, lowest number first", "number")
field("size", CARD, "Estimated size")
field("needs", CARD, "Work needed", choices=("design", "routine"))
field("edited", CARD, "Last committed card edit in UTC (date or time since, e.g. >30d)", "date")
field("since-edit", CARD, "Time since the last committed card edit", "duration")
field("edit-state", CARD, "Local card changes relative to HEAD", choices=("clean", "modified", "uncommitted", "unknown"))
field("decision-drift", CARD, "A cited decision changed since the last card commit", "bool")
field("changed-decision", CARD, "ID of a cited decision that changed")
field("started", CARD, "Date started", "date")
field("done", CARD, "Completion date", "date")
field("claimant", CARD, "Live claimant")
field("file", CARD + REVIEW, "Exact file or glob (*.toml)")
field("path", CARD + REVIEW, "At or below a path (src/)")
field("shares-files", CARD, "Same file or containing folder as another card", "reference")
field("shares-path", CARD, "Also include files in the same non-root directory", "reference")
field("overlaps", CARD, "Other unfinished cards sharing files", "number")
field("conflicts", CARD, "Other active or claimed cards sharing files", "number")
field("unscoped", CARD, "Other active or claimed cards without a complete file list", "number")
field("depends", CARD, "Prerequisite card")
field("accept-waiting", CARD, "Prerequisite allowed to await a human check")
field("at-risk", CARD, "Started work with an unavailable implementation")
field("blocker", CARD, "Current blocker")
field("relates", CARD, "This card names the ID in relates, or an office link connects them")
field("linked", CARD, "Either direction of depends, found or relates (list --relates)")
field("found", CARD, "Discovered while working on")
field("decision", CARD, "Decision cited")
field("verdict", CARD, "Criterion verdict", choices=("met", "unmet", "unchecked"))
field("desk", CARD, "On the human Desk", choices=("yes", "no", "decision", "check"))
field("next", CARD, "Marked next", "bool")
field("ready", CARD, "Available to pick", "bool")
field("claimed", CARD, "Has a live claim", "bool")
field("blocked", CARD, "Has a blocker", "bool")
field("unblocks", CARD, "Cards with this sole blocker", "number")
field("stale", CARD, "Stale by the Git change threshold", "bool")
field("mail", CARD, "Linked correspondence")
field("review", CARD, "Recorded review events")
for key in ("description", "criteria", "notes", "check"):
    field(key, CARD, "Human check" if key == "check" else key.capitalize(), "text")
field("heading", DECISION, "Section heading", "text")
field("unsettled", DECISION, "Still open question", "text")
field("cited-by", DECISION, "Card citing this decision")
field("card", NOTE + REVIEW + MAIL, "Linked card")
field("author", NOTE + REVIEW + MAIL, "Recorded author")
field("pinned", NOTE, "Pinned annotation", "bool")
field("handoff", NOTE, "Handoff annotation", "bool")
field("event", REVIEW, "Review event", choices=("report", "round", "finding", "fix", "recheck", "dismiss", "correct", "merge"))
field("round", REVIEW, "Review round ID")
field("finding", REVIEW, "Finding ID")
field("severity", REVIEW, "Finding severity", choices=("low", "medium", "high", "critical"))
field("line", REVIEW, "File line", "number")
field("revision", REVIEW, "Base or head commit", "revision")
field("result", REVIEW, "Recheck outcome", choices=("pass", "fail"))
field("unresolved", REVIEW, "Finding still open", "bool")
field("disposition", REVIEW, "Current finding status")
for key in ("scope", "checks", "omitted", "expected"):
    field(key, REVIEW, "Review " + key, "text")
field("from", MAIL, "Sender address")
field("to", MAIL, "Recipient address")
field("inbox", MAIL, "Either inbox")
field("direction", MAIL, "Direction from this project", choices=("incoming", "outgoing"))
field("subject", MAIL, "Opening line of the request", "text")
field("origin", MAIL, "Originating card")
field("associated", MAIL, "Associated card")
field("answered", MAIL, "Has a final answer", "bool")
field("waiting", MAIL, "Project owing the final answer", choices=("us", "them"))
field("role", ("message", "thread"), "Letter role", choices=("request", "followup", "answer", "superseded"))
field("rounds", ("thread",), "Visible request rounds", "number")
field("messages", ("thread", "request"), "Visible letters", "number")
field("response-time", MAIL, "Request to final answer", "duration")


def timestamp(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def scalar(fmt, raw):
    try:
        if fmt == "date":
            return date.fromisoformat(raw)
        if fmt == "number" and raw.isdecimal():
            return int(raw)
        if fmt == "duration" and (m := re.fullmatch(r"(\d+)([smhdw])", raw)):
            return int(m[1]) * dict(s=1, m=60, h=3600, d=86400, w=604800)[m[2]]
    except ValueError:
        pass
    raise QueryError(f"Invalid {fmt} “{raw}”. Use " + {"number": "1..3", "date": "YYYY-MM-DD", "duration": "3d or 12h"}[fmt])


def compare(fmt, raw):
    if ".." in raw:
        lo, _, hi = raw.partition("..")
        a, b = scalar(fmt, lo), scalar(fmt, hi)
        if a > b:
            raise QueryError("Put the lower end of the range first.")
        return lambda v: a <= v <= b
    op, value = re.fullmatch(r"(<=|>=|<|>|=)?(.*)", raw).groups()
    return card_filters.comparison(op or "=", scalar(fmt, value))


def lookup(key, *, qualified=False):
    if key not in FIELDS:
        close = get_close_matches(key, FIELDS, n=1)
        hint = f"Try {close[0]}:" if close else "See query --fields or type ? in the reader."
        if qualified:
            raise QueryError(f"Unknown field or project “{key}” in this scope. {hint} "
                             "Check the selected office or use literal: to search as text.")
        raise QueryError(f"Unknown field “{key}”. {hint}")
    return FIELDS[key]


@dataclass(frozen=True)
class Term:
    key: str
    value: str
    negative: bool
    present: bool
    test: object
    pattern: object
    selection: bool = False
    collection: bool = False

    def group(self, collections):
        group = collections.get(self.value)
        if group is None:
            raise QueryError(f"Unknown collection ${self.value}. Check [collections.{self.value}] in todo.toml.")
        if group.kind not in TARGETS[self.key]:
            raise QueryError(f"{self.key}: cannot use {group.kind} collection ${self.value}.")
        return group


def _glob(parts, names):
    """Match whole components. Only the most recent ** needs to grow on a mismatch."""
    i = j = 0
    star = None
    while j < len(names):
        if i < len(parts) and parts[i] is None:
            star, retry = i, j
            i += 1
        elif i < len(parts) and parts[i](names[j]):
            i += 1
            j += 1
        elif star is not None:
            retry += 1
            i, j = star + 1, retry
        else:
            return False
    return all(part is None for part in parts[i:])


def file_test(key, value):
    """Match one declaration at a time, independent of the host filesystem."""
    path = value.replace("\\", "/")
    if key == "path":
        root = path.rstrip("/")
        if not root or "*" in root or "?" in root:
            raise QueryError("Use a literal path like path:src/ or a glob like file:src/**/*.py.")
        return lambda v: (p := v.casefold().replace("\\", "/")) == root or p.startswith(root + "/")
    if "*" not in path and "?" not in path:
        return lambda v: v.casefold().replace("\\", "/") == path
    if path.startswith("="):
        return lambda v: v.casefold().replace("\\", "/") == path[1:]
    # Keep brackets in filenames literal, including when a different component has a wildcard.
    parts = [None if part == "**" else re.compile(translate(part.replace("[", "[[]"))).match
             for part in path.split("/")]
    if len(parts) == 1:
        parts.insert(0, None)
    return lambda v: _glob(parts, v.casefold().replace("\\", "/").split("/"))


class _WholeWord:
    def __init__(self, value):
        self.literal = re.compile(re.escape(value), re.I)

    def finditer(self, text):
        start = 0
        while match := self.literal.search(text, start):
            if vocabulary.joins(text, match.start(), -1) or vocabulary.joins(text, match.end() - 1, 1):
                # A rejected phrase can overlap a later valid occurrence.
                start = match.start() + 1
            else:
                yield match
                start = match.end()

    def search(self, text):
        return next(self.finditer(text), None)


class _Highlights:
    """Apply each positive term's own boundaries when painting a mixed query."""
    def __init__(self, patterns):
        self.patterns = patterns

    def finditer(self, text):
        streams = (p.finditer(text) for p in self.patterns)
        return merge(*streams, key=lambda m: m.start())

    def search(self, text):
        return next(self.finditer(text), None)


def term(token):
    neg = token.startswith("-")
    raw = token[1:] if neg else token
    key, sep, value = raw.partition(":")
    if not sep or raw.startswith('"'):
        key, value = "", raw
    key = key.casefold()
    if value.startswith("$") and key in TARGETS:
        if not vocabulary.NAME.fullmatch(value[1:].lower()):
            raise QueryError(f"Use a collection name like {key}:$proofs or quote a literal value.")
        return Term(key, value[1:].lower(), neg, False, None, None, collection=True)
    if value.startswith("$") and key in ("shares-files", "shares-path"):
        raise QueryError(f"{key}: needs a single card or @selection.")
    if key in ("id", "card", "shares-files", "shares-path") and value.lower() == "@selection":
        return Term(key, value, neg, False, None, None, selection=True)
    value = value.removeprefix('"').removesuffix('"').replace(r'\"', '"').replace("\\\\", "\\")
    if not value or (key == "word" and not value.strip()) or (sep and not key and not raw.startswith('"')):
        raise QueryError(f"Complete “{token}”. See query --fields or use Ctrl+Space in the reader.")
    present = key == "has"
    if present:
        key = value.casefold()
    field = lookup(key, qualified=bool(QUALIFIED.fullmatch(raw)) and not present) if key else None
    if field and field.format == "vocabulary":
        if present or not vocabulary.NAME.fullmatch(value.lower()):
            raise QueryError(f"Use a named list, for example {key}:retired.")
        return Term(key, value.lower(), neg, False, None, None)
    if present:
        return Term(key, "", neg, True, None, None)
    fmt = field.format if field else "text"
    folded = value.casefold()
    if field and field.choices and folded not in field.choices:
        raise QueryError(f"Invalid {key} “{value}”. Try {field.hint}.")
    pattern = None
    if key == "edited" and re.search(r"\d[smhdw]$", folded):
        key, fmt = "since-edit", "duration"
    if fmt in SCALARS:
        test = compare(fmt, folded)
    elif fmt == "text":
        pattern = _WholeWord(value) if key == "word" else re.compile(re.escape(value), re.I)
        test = pattern.search
    elif fmt == "revision":
        def test(v):
            return v.casefold().startswith(folded)
    elif key in ("file", "path"):
        test = file_test(key, folded)
    else:
        test = card_filters.one_of((value,), ignore_case=True)
    return Term(key, value, neg, False, test, pattern)


TOKEN = re.compile(r'(?:[^\s()"]|"(?:[^"\\]|\\.)*")+|[()]')
FIELD_TOKEN = re.compile(r"(?:^|[\s(])-?(?:[a-zA-Z][\w-]*|(?i:vocab)\.[\w-]+):")
QUALIFIED = re.compile(r"[\w.-]+:(?:[a-z]+-\d+|\d{4,})", re.I)
PRIVATE_ALIAS = re.compile(r"@[a-zA-Z][a-zA-Z0-9_-]{0,47}")
ALIAS = re.compile(r"@(?:(?i:project)\.)?[a-zA-Z][a-zA-Z0-9_-]{0,47}")


def references(text):
    """Recognize whole, unquoted names only. Addresses and field values are ordinary text."""
    if "@" not in text or text.startswith("literal:"):
        return ()
    return tuple(m[0][1:].lower() for m in TOKEN.finditer(text.removeprefix("query:"))
                 if ALIAS.fullmatch(m[0]))


def quote(text):
    if re.search(r'[\s()"\\:]', text) or text.startswith(("-", "@")) or text.upper() == "OR":
        return '"' + text.replace("\\", "\\\\").replace('"', r'\"') + '"'
    return text


def tokenize(text):
    def check_gap(start, stop):
        gap = text[start:stop]
        if gap.strip():
            offset = start + len(gap) - len(gap.lstrip())
            line = text.count("\n", 0, offset) + 1
            column = offset - text.rfind("\n", 0, offset)
            raise QueryError(f"Close the quoted phrase with a double quote. Line {line}, column {column}.")

    end = 0
    for match in TOKEN.finditer(text):
        check_gap(end, match.start())
        end = match.end()
        yield match[0]
    check_gap(end, len(text))


def literal_query(text, projects):
    """Return the literal needle, or None when field syntax is active."""
    if text.startswith("literal:"):
        return text[8:].lstrip()
    if text.startswith("query:"):
        return None
    if not text.startswith("-") and QUALIFIED.fullmatch(text):
        prefix = text.partition(":")[0].casefold()
        if projects is None:  # Syntax-only callers cannot rule out an unknown project.
            return None if prefix in FIELDS else text
        return text if any(prefix == name.casefold() for name in projects if name) else None
    if text.lower().startswith((SECTION_PREFIX, mail.MESSAGE_PREFIX)) or not FIELD_TOKEN.search(text):
        return text
    return None


class Query:
    """Keep literal search intact. A field or the explicit query prefix enables grammar."""
    def __init__(self, text, projects=None, *, source_tokens=None):
        self.pin_text = self.text = text = text.strip()
        self.pin_tokens = None
        self.literal = literal_query(text, projects)
        self.sort = []
        self.terms = []
        self.tokens = []
        # Match the expanded predicate, but keep names intact when editing filters and ordering.
        self.edit_tokens = self.tokens if source_tokens is None else source_tokens
        self.types = set()
        self.pattern = None
        self.direct = text.lower().startswith((SECTION_PREFIX, mail.MESSAGE_PREFIX))
        if self.literal is not None:
            if self.literal:
                self.pattern = re.compile(re.escape(self.literal), re.I)
            return
        text = text.removeprefix("query:").strip()
        for token in tokenize(text):
            if token.lower().startswith("sort:"):
                if self.sort:
                    raise QueryError("Use one sort list, e.g. sort:priority,-created.")
                for name in token[5:].lower().split(","):
                    key = name.removeprefix("-")
                    if key not in ("relevance", "unseen") and not lookup(key).sortable:
                        raise QueryError(f"Cannot sort by {key}. Try sort:created.")
                    self.sort.append(name)
            else:
                self.tokens.append(token)
        if len(self.tokens) > 256:
            raise QueryError("Use at most 256 search terms.")
        self.pos = 0
        self.tree = self._parse() if self.tokens else ()
        if self.pos != len(self.tokens):
            raise QueryError("Unexpected closing parenthesis.")
        if not self.terms and not self.sort:
            raise QueryError("Enter a query or choose a filter.")
        patterns = [t.pattern for t in self.terms if t.pattern and not t.negative]
        if patterns:
            self.pattern = patterns[0] if len(patterns) == 1 else _Highlights(patterns)
        # Offer extra result types only for deliberate searches for those records.
        for t in self.terms:
            if t.key == "type" and not t.negative:
                self.types.add(t.value.lower())
            elif t.key and len(FIELDS[t.key].types) == 1:
                self.types.update(FIELDS[t.key].types)

    def vocabulary_names(self, project):
        """Ignore branches ruled out by explicit project filters, even inside nested groups."""
        def visit(tree):
            names = set()
            possible = False
            for group in tree:
                branch = set()
                for item in group:
                    if isinstance(item, Term):
                        if item.key == "project" and not item.present and item.test(project) == item.negative:
                            break
                        if item.key and FIELDS[item.key].format == "vocabulary":
                            branch.add(item.value)
                    else:
                        nested = visit(item)
                        if nested is None:
                            break
                        branch.update(nested)
                else:
                    possible = True
                    names.update(branch)
            return names if possible else None
        return visit(self.tree) or set()

    @property
    def uses_selection(self):
        return any(t.selection for t in self.terms)

    @property
    def history_fields(self):
        keys = {t.key for t in self.terms} | {k.lstrip("-") for k in self.sort}
        return keys & HISTORY_FIELDS

    def _parse(self, depth=0):
        if depth > 24:
            raise QueryError("Use fewer nested groups.")
        groups, group = [], []
        while self.pos < len(self.tokens):
            token = self.tokens[self.pos]
            if token == ")":
                break
            self.pos += 1
            if token.upper() == "OR":
                if not group:
                    raise QueryError("Add a condition before OR.")
                groups.append(group)
                group = []
            elif token == "(":
                group.append(self._parse(depth+1))
                if self.pos == len(self.tokens):
                    raise QueryError("Close the group with ).")
                self.pos += 1
            else:
                item = term(token)
                self.terms.append(item)
                group.append(item)
        if not group:
            raise QueryError("Missing condition in the group or after OR.")
        return groups + [group]

    def expression(self, *, sort=None, extra=None):
        if self.direct:
            return self.literal
        tokens = self.edit_tokens[:]
        if not tokens and self.literal:
            tokens.append(quote(self.literal))
        if extra:
            if any(t.upper() == "OR" for t in tokens):
                tokens = ["(", *tokens, ")"]
            tokens.append(extra)
        order = self.sort if sort is None else sort
        if order:
            tokens.append("sort:" + ",".join(order))
        text = " ".join(tokens)
        return text if FIELD_TOKEN.search(text) else "query: " + text

    def filters(self):
        """One removable chip per top-level condition. Never split alternatives."""
        tokens = self.edit_tokens
        if not tokens:
            return []
        depth, start = 0, 0
        groups = []
        for i, token in enumerate(tokens):
            if token == "(": depth += 1
            elif token == ")": depth -= 1
            elif token.upper() == "OR" and not depth:
                return [(" ".join(tokens), [])]
            if not depth:
                groups.append((" ".join(tokens[start:i+1]), tokens[:start] + tokens[i+1:]))
                start = i+1
        return groups


@dataclass(frozen=True)
class SortValue:
    """Keep the comparison key, the source value and the short reader label distinct."""
    key: object
    value: object
    label: str


@dataclass
class Row:
    """One independently matchable unit. The record retains the exact destination and passage."""
    record: object
    kind: str
    values: dict
    passages: dict
    group: str = ""
    unknown: tuple = ()
    spans: dict = default_field(default_factory=dict)
    declarations: tuple = ()

    def values_for(self, key, now):
        if key in self.unknown:
            return []
        if key in ("age", "idle", "since-edit"):
            value = self.values.get({"age": "created", "idle": "activity", "since-edit": "edited"}[key])
            return [(now - value).total_seconds()] if value else []
        raw = self.values.get("file" if key == "path" else key)
        items = raw if isinstance(raw, (tuple, list, set)) else [raw]
        return [v for v in items if v is not None and v != ""]

    def match(self, t, now, comparisons):
        """Only known, applicable text can be treated as an empty string."""
        key = "" if t.key == "word" else t.key
        if key and (self.kind not in FIELDS[key].types or key in self.unknown):
            return None
        if key and FIELDS[key].format == "vocabulary":
            entries = comparisons[t].get(self.values["project"])
            if not entries:
                return None
            scope = key.partition(".")[2]
            found = vocabulary.occurrences(self, t.value, entries, scope)
            if t.negative:
                return None if next(found, None) else (4, None, None)
            evidence = tuple(found)
            if not evidence:
                return None
            first = evidence[0]
            return (2 if first.field == "title" else 3, first.passage, first.span, evidence)
        if t.collection:
            kind, members = comparisons[t]
            if key == "id" and self.kind != kind:
                return None
            values = self.values_for(key, now)
            if not values:
                return None
            # Mentions may include the same bare ID for several different destinations.
            # Only the qualified entries identify which project the writer referred to.
            if key in ("id", "decision", "changed-decision", "associated"):
                values = (v if ":" in v else f"{self.values['project']}:{v}" for v in values)
            match = not members.isdisjoint(values)
            return (4, None, None) if match != t.negative else None
        if t.selection:
            members = comparisons[t]
            if key == "card":
                match = not members.isdisjoint(self.values.get("card", ()))
            elif self.kind != "card":
                return None
            else:
                match = self.record.source in members
            # File comparisons already exclude unknowns and the selected cards.
            if key in ("id", "card"):
                match = match != t.negative
            return (4, None, None) if match else None
        if key and FIELDS[key].format == "reference":
            if t.present:
                return (4, None, None) if ("overlaps" in self.values) != t.negative else None
            target, neighbors = comparisons[t]
            card = self.record.source
            if card.project != target.project or card == target or (t.negative and "overlaps" not in self.values):
                return None
            return (4, None, None) if (card in neighbors) != t.negative else None
        values = self.values_for(key, now)
        if key == "id" and ":" in t.value:
            values = [f"{self.values['project']}:{self.values['id']}"]
        passages = self.passages.get(key, ())
        if not key:
            values = [self.values["id"], self.record.label, self.record.title]
            passages = self.passages["body"]
        if key == "callout":
            for kind, (p, start) in zip(values, self.spans.get(key, ())):
                if t.present or t.test(kind):
                    return None if t.negative else (0, p, (start, start + len(kind)))
            return (4, None, None) if t.negative else None
        if t.present:
            return (4, None, None) if bool(values or any(p.text for p in passages)) != t.negative else None
        if key and not values and not passages and FIELDS[key].format != "text":
            return None
        for i, v in enumerate(values):
            if t.test(v.date() if isinstance(v, datetime) else v):
                if t.negative:
                    return None
                if key in self.spans or (not key and i == 2 and "title" in self.spans):
                    p, start = self.spans[key or "title"][i if key else 0]
                    a, b = t.pattern.search(v).span()
                    return 2, p, (start + a, start + b)
                if key:
                    return (4, None, None)
                rank = 0 if i < 2 and v.casefold() == t.value.casefold() else (1 if i < 2 else 2)
                if i == 2 and self.passages.get("title"):
                    p = self.passages["title"][0]
                    return rank, p, t.pattern.search(v).span()
                return rank, None, None
        for p in passages:
            if found := t.pattern.search(p.text):
                return None if t.negative else (2 if key == "title" else 3, p, found.span())
        return (4, None, None) if t.negative else None

    def evaluate(self, tree, now, comparisons):
        if not tree:
            return 4, None, None
        for group in tree:
            best = (5, None, None)
            evidence = []
            for item in group:
                match = (self.match(item, now, comparisons) if isinstance(item, Term)
                         else self.evaluate(item, now, comparisons))
                if match is None:
                    break
                if len(match) == 4:
                    evidence.extend(match[3])
                if match[0] < best[0]:
                    best = match[:3]
            else:
                if evidence:
                    return (*best, tuple(dict.fromkeys(evidence)))
                return best

    def order(self, name, rank, now):
        if name == "relevance":
            return SortValue(rank, rank, "")
        values = self.values_for(name, now) if self.kind in FIELDS[name].types else ()
        if not values:
            return SortValue(None, None, "—")
        v = values[0]
        if isinstance(v, datetime):
            return SortValue(v, v.isoformat(), v.date().isoformat())
        if FIELDS[name].format == "duration":
            for scale, suffix in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
                if v >= scale or scale == 1:
                    return SortValue(v, v, f"{v/scale:.1f}{suffix}")
        if name == "severity":
            return SortValue(FIELDS[name].choices.index(v), v, v)
        return SortValue(v.casefold() if isinstance(v, str) else v, v, str(v))


def matching(rows, query, now=None, comparisons=None, *, unseen=None):
    now = now or datetime.now(UTC)
    matches = []
    order = query.sort or ["relevance"]
    for row in rows:
        if row.kind in ("annotation", "request") and row.kind not in query.types:
            continue
        match = row.evaluate(query.tree, now, comparisons)
        if match:
            values = []
            for key in order:
                name = key.lstrip("-")
                if name == "unseen":
                    # Ascending puts the current visit's arrivals first. Outside a pin all tie.
                    values.append(SortValue(0 if unseen and unseen(row) else 1, None, ""))
                else:
                    values.append(row.order(name, match[0], now))
            matches.append((row, match, values))
    matches.sort(key=lambda m: (m[0].kind, m[0].record.label, m[0].values["id"], m[0].record.source.id))
    for i, key in reversed(list(enumerate(order))):
        present, missing = [], []
        for entry in matches:
            (missing if entry[2][i].key is None else present).append(entry)
        present.sort(key=lambda m, index=i: m[2][index].key, reverse=key.startswith("-"))
        matches = present + missing
    seen = set()
    for row, match, values in matches:
        _, passage, span = match[:3]
        if row.group:
            if row.group in seen:
                continue
            seen.add(row.group)
        yield row, passage, span, values, match[3] if len(match) == 4 else ()
