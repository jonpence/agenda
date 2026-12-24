"""Project-owned literal vocabulary lists and evidence in original passage coordinates."""
from dataclasses import dataclass, replace
from functools import cached_property
import json
import re
import unicodedata


NAME = re.compile(r"[a-z][a-z0-9_-]{0,47}")
DEFAULTS = {"match": "word", "case_sensitive": False, "whitespace": "flexible"}
SPACE = re.compile(r"[ \t\r\n]+")
BLOCK = re.compile(r"(?:#{1,6}(?:[ \t]|$)|>|~~~|```|(?:[-+*]|\d+[.)])(?:[ \t]|$))")


def joins(text, edge, step):
    """An internal hyphen joins two word characters, including the digits in T-12."""
    def word(i):
        if 0 <= i < len(text):
            c = text[i]
            return c == "_" or c.isalnum() or unicodedata.category(c).startswith("M")
        return False

    neighbor = edge + step
    return word(neighbor) or (0 <= neighbor < len(text) and text[neighbor] == "-"
                              and word(edge) and word(neighbor + step))


def flexible(text):
    """Collapse spaces and soft wraps. Keep boundaries between source blocks unmatchable."""
    chunks = []
    offsets = []
    start = 0
    for m in SPACE.finditer(text):
        if m[0] == " ":
            continue
        a, b = m.span()
        gap = m[0].replace("\r\n", "\n").replace("\r", "\n")
        hard = "\n" in gap and (
            gap.count("\n") > 1 or "  \n" in gap or (a and text[a-1] == "\\") or BLOCK.match(text, b)
            or text.startswith(("#", ">", "~~~", "```"), text.rfind("\n", 0, a) + 1))
        chunks.extend((text[start:a], "\n" if hard else " "))
        offsets.extend(range(start, a+1))
        start = b
    if not chunks:
        return text, None
    offsets.extend(range(start, len(text)+1))
    return "".join(chunks) + text[start:], offsets


@dataclass(frozen=True)
class Entry:
    text: str
    match: str
    case_sensitive: bool
    whitespace: str

    @cached_property
    def needle(self):
        return SPACE.sub(" ", self.text) if self.whitespace == "flexible" else self.text

    @cached_property
    def ascii_needle(self):
        return self.needle.lower() if self.needle.isascii() else None

    @cached_property
    def pattern(self):
        return re.compile(re.escape(self.needle), 0 if self.case_sensitive else re.I)

    def spans(self, text):
        if self.match == "exact":
            if self.pattern.fullmatch(text):
                yield 0, len(text)
            return
        start = 0
        while m := self.pattern.search(text, start):
            a, b = m.span()
            if ((self.match != "substring" and joins(text, a, -1))
                    or (self.match == "word" and joins(text, b-1, 1))):
                start = a + 1
            else:
                yield a, b
                start = b


def _options(table, where, extra):
    if not isinstance(table, dict):
        raise ValueError(f"{where} must be a table")
    unknown = table.keys() - DEFAULTS.keys() - extra
    if unknown:
        raise ValueError(f"{where}: unknown setting {min(unknown)}")
    options = {k: table[k] for k in DEFAULTS if k in table}
    if options.get("match", "word") not in ("word", "prefix", "substring", "exact"):
        raise ValueError(f"{where}: match must be word, prefix, substring or exact")
    if options.get("whitespace", "flexible") not in ("flexible", "exact"):
        raise ValueError(f"{where}: whitespace must be flexible or exact")
    if not isinstance(options.get("case_sensitive", False), bool):
        raise ValueError(f"{where}: case_sensitive must be true or false")
    return options


def load(tables):
    if not isinstance(tables, dict):
        raise ValueError("vocabulary must contain named tables")
    result = {}
    for name, table in tables.items():
        where = f"[vocabulary.{name}]"
        if not NAME.fullmatch(name):
            raise ValueError(f"{where}: use a lowercase letter followed by up to 47 lowercase letters, digits, - or _")
        defaults = DEFAULTS | _options(table, where, {"description", "terms"})
        if not isinstance(table.get("description", ""), str):
            raise ValueError(f"{where}: description must be text")
        terms = table.get("terms")
        if not isinstance(terms, list) or not terms:
            raise ValueError(f"{where}: terms must be a nonempty list")
        entries = {}
        for i, value in enumerate(terms, 1):
            label = f"{where} term {i}"
            item = {"text": value} if isinstance(value, str) else value
            options = defaults | _options(item, label, {"text"})
            text = item.get("text")
            if (not isinstance(text, str) or not text.strip() or text != text.strip()
                    or len(text.splitlines()) != 1):
                raise ValueError(f"{label}: use nonempty single-line text without surrounding spaces")
            entry = Entry(text, **options)
            key = (entry.needle if entry.case_sensitive else entry.needle.casefold(), *options.values())
            if key in entries:
                raise ValueError(f"{label}: duplicate entry")
            entries[key] = entry
        result[name] = tuple(entries.values())
    return result


def settings(tables):
    """Preserve validated inline overrides when init or import rewrites settings."""
    def write(value):
        if isinstance(value, dict):
            return "{ " + ", ".join(f"{k} = {write(v)}" for k, v in value.items()) + " }"
        if isinstance(value, list):
            return "[" + ", ".join(map(write, value)) + "]"
        return json.dumps(value, ensure_ascii=False)

    for name, table in tables.items():
        yield ""
        yield f"[vocabulary.{name}]"
        for key, value in table.items():
            yield f"{key} = {write(value)}"


@dataclass(frozen=True)
class Occurrence:
    vocabulary: str
    term: str
    field: str
    passage: object
    span: tuple[int, int]


def _passages(row, scope):
    """A decision heading or an implicit subject already occurs in the body."""
    titles = row.passages["title"]
    body = row.passages["body"]
    if row.kind == "request" and "title" not in row.spans:
        titles = (replace(body[0], text=row.record.title, field="title"),)
    if scope == "title" and not titles and row.kind in ("decision", "request"):
        title = row.record.title
        if not title:
            return
        offset = 0
        if row.kind == "decision":
            fenced = False
            for line in body[0].text.split("\n"):
                if line.lstrip().startswith("```"):
                    fenced = not fenced
                if not fenced and re.match(r"^#\s+", line) and line.rstrip().endswith(title):
                    offset += len(line.rstrip()) - len(title)
                    break
                offset += len(line) + 1
            else:
                return
        yield "title", body[0], title, offset
        return
    if not scope or scope == "title":
        for p in titles:
            yield "title", p, p.text, 0
    if scope == "title":
        return
    sections = {p.field: key for key in ("description", "criteria", "notes", "check")
                for p in row.passages.get(key, ())}
    for p in row.passages.get(scope or "body", ()):
        yield sections.get(p.field, "body"), p, p.text, 0


def occurrences(row, name, entries, scope):
    """Search each visible passage once, keeping annotations separate from card text."""
    for field, p, source, start in _passages(row, scope):
        if not source:
            continue
        versions = {}
        for entry in entries:
            mode = entry.whitespace
            if mode not in versions:
                text, offsets = flexible(source) if mode == "flexible" else (source, None)
                versions[mode] = text, offsets, text.lower() if text.isascii() else None
            text, offsets, lower = versions[mode]
            # Skip costly pattern searches only when ASCII lowercasing agrees with re.I.
            if lower is not None and entry.ascii_needle and entry.ascii_needle not in lower:
                continue
            for a, b in entry.spans(text):
                if offsets:
                    a, b = offsets[a], offsets[b]
                yield Occurrence(name, entry.text, field, p, (start + a, start + b))
