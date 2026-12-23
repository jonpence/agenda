"""Resolve typed destinations and passages within a single read-only snapshot."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import re

from . import cli, mail
from .conversations import request_id
from .reader import AmbiguousRecord, MissingRecord, SourceUnavailable


@dataclass(frozen=True)
class Destination:
    kind: str
    project: str  # For mail this is the viewing participant, never an inferred sender.
    office: str | None
    id: str
    card: str | None = None  # Keep the owning card for direct review lookup.
    revision: str | None = None
    line: int | None = None
    section: str | None = None

    @property
    def record(self):
        return replace(self, section=None) if self.section else self


SECTION_PREFIX = "agenda:section/"
SECTION_LINK = rf"{SECTION_PREFIX}([a-f0-9]{{32}})/d(\d+)/([a-f0-9]{{32}})"


def fingerprint(value):
    """Portable opaque identifiers, never used to grant access."""
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()[:32]


class SectionError(MissingRecord):
    """A safe explanation for the reader, without record contents or paths."""


@dataclass(frozen=True)
class Reference:
    source: Destination
    relation: str
    field: str
    text: str
    target: Destination | None
    span: tuple[int, int] | None = None
    problem: str | None = None


def _link(source, relation, field, text, resolve, span=None):
    try:
        return Reference(source, relation, field, text, resolve(text), span)
    except SectionError as exc:
        problem = str(exc)
    except MissingRecord:
        problem = "missing or outside this view"
    except AmbiguousRecord:
        problem = "ambiguous"
    except SourceUnavailable:
        problem = "source unavailable"
    return Reference(source, relation, field, text, None, span, problem)


def _qualified(alias, ident):
    return f"{alias}:{ident}" if alias is not None else ident


# Standard move stubs include a second copy of the ID in a suggested command.
# Neither that command nor a literal folder in the description is a local card.
_MOVE = re.compile(r"^Moved to (?P<target>\S+) .*?on \d{4}-\d{2}-\d{2}: .*", re.MULTILINE)
_FOLDER = re.compile(r" in ((?:[A-Za-z]:)?(?:/|\\).*?)(?= on \d{4}-\d{2}-\d{2}|; |\. | \(|\.?$)", re.MULTILINE)


# Keep card captures intact. Punctuation can surround a link, but never follow a URL prefix.
_MENTION = re.compile(cli._REF.pattern + rf"|(?<![\w:/.-])(?:(?P<letter>{mail.MESSAGE_LINK})"
                      rf"|(?P<section>{SECTION_PREFIX}[^\s,;)\]>}}\x60'\"*]*?))"
                      r"(?=\*{0,3}(?:$|[\s,;)\]>}\x60'\"]|\.(?!\w)))")
_EMPHASIS = re.compile(r"(?<![\w:/.-])(_{1,3})([A-Za-z0-9][\w:./-]*)\1(?![\w-])")


def _unwrapped(match):
    # Underscores are word characters. Treat a pair around a whole reference
    # like spaces for scanning only, keeping every source offset unchanged.
    if not _MENTION.fullmatch(match[2]):
        return match[0]
    pad = " " * len(match[1])
    return pad + match[2] + pad


class Resolver:
    def __init__(self, reader):
        self.reader = reader
        self._senders = {}
        self._decisions = {}
        self._headings = {}
        self._events = {}
        self.prepared = {}
        project = reader.project()
        self.office = project["office_id"]
        self.local = project["alias"]
        self.projects = reader.project_ids()
        # Standalone search labels use the backlog name, while navigation uses None.
        self.search_projects = tuple(self.projects) if self.office else (project["name"] or "Local",)
        self.aliases = {key: alias for alias, key in self.projects.items()}

    def _destination(self, kind, ident, alias=None, card=None):
        alias = self.local if alias is None else alias
        if alias not in self.projects:
            raise MissingRecord("Unknown project in this view")
        return Destination(kind, self.projects[alias], self.office, ident, card)

    def alias(self, destination):
        if destination.office != self.office or destination.project not in self.aliases:
            raise MissingRecord("Outside this view")
        alias = self.aliases[destination.project]
        if destination.kind in ("message", "thread") and alias != self.local:
            raise MissingRecord("Outside this participant's mail")
        return alias

    def card(self, reference, alias=None):
        if ":" in reference:
            alias, reference = reference.split(":", 1)
        target = self._destination("card", reference, alias)
        self.reader.require_card(_qualified(self.alias(target), reference))
        return target

    def preview(self, target):
        """Identify the resolved card, even when its source only said T-1."""
        ref = _qualified(self.alias(target), target.id)
        if target.kind == "message":
            row = self._message(target)
            return f"{row['card']}   ·   {row['body'].splitlines()[0][:120]}"
        if target.kind == "review":
            return f"{_qualified(self.alias(target), target.card)}   ·   Review   ·   {target.id}"
        if target.kind == "revision":
            return f"Local commit   ·   {ref}"
        if target.kind == "file":
            return f"{ref}   ·   {target.revision or 'Working file'}"
        if target.kind == "decision":
            if target.section:
                return f"{ref}   ·   Section   ·   {self.heading(target).title}"
            row = self.decision_records(self.alias(target)).get(target.id)
            if row is None:
                raise MissingRecord(target.id)
            return f"{ref}   ·   {row['title']}   ·   Decision"
        row = self.reader.card_summary(ref)
        return f"{ref}   ·   {row['title']}   ·   {row['status'].capitalize()}   ·   P{row['priority']}"

    def decision_records(self, alias):
        if alias not in self._decisions:
            self._decisions[alias] = self.reader.decision_texts(alias)
        return self._decisions[alias]

    def decision(self, ident, alias=None):
        if ident not in self.decision_records(alias):
            raise MissingRecord(ident)
        return self._destination("decision", ident, alias)

    def _scope(self, project):
        if self.office:
            return fingerprint(["office", self.office, project])
        if not self.reader.section_origin:
            raise SectionError("Section links need a Git commit or a connected office.")
        return fingerprint(["git", self.reader.section_origin])

    def heading(self, target):
        record = target.record
        alias = self.alias(record)
        if record not in self._headings:
            row = self.decision_records(alias).get(record.id)
            if not row:
                raise SectionError("Decision unavailable in this view.")
            try:
                from . import markdown
            except ImportError:
                raise SectionError("Section links require the desktop reader.") from None
            text = row["body"]
            tokens = markdown.parse(text)
            if tokens is None:
                raise SectionError("This decision is too large for section links.")
            outline = {}
            for heading in markdown.headings(text, tokens):
                outline[heading.key] = None if heading.key in outline else heading
            self._headings[record] = outline
        outline = self._headings[record]
        if target.section not in outline:
            raise SectionError("Section missing or renamed.")
        if not outline[target.section]:
            raise SectionError("Ambiguous section. Several headings share this path.")
        if not outline[target.section].title.strip():
            raise SectionError("A section needs a heading to be linked.")
        return outline[target.section]

    def section_link(self, source, key):
        self.heading(replace(source, section=key))
        return f"{SECTION_PREFIX}{self._scope(source.project)}/d{source.id}/{key}"

    def section(self, address):
        match = re.fullmatch(SECTION_LINK, address)
        if not match:
            raise SectionError("Malformed section link.")
        scope, ident, key = match.groups()
        projects = [p for p in self.aliases if self._scope(p) == scope]
        if len(projects) != 1:
            raise SectionError("Section outside this project or office.")
        target = Destination("decision", projects[0], self.office, ident, section=key)
        self.heading(target)
        return target

    def file(self, source, name, *, revision=None, line=None):
        self.alias(source)
        return Destination("file", source.project, self.office, name, revision=revision, line=line)

    def revision(self, source, oid):
        return self._destination("revision", oid, self.alias(source))

    def review_events(self, card):
        alias = self.alias(card)
        if card not in self._events:
            events = self.reader.review_events(_qualified(alias, card.id))
            self._events[card] = {e["id"]: e for e in events}
        return self._events[card]

    def evidence(self, target):
        """Refresh may already have read the active preview on its worker."""
        alias = self.alias(target)
        if target in self.prepared:
            result = self.prepared[target]
            if result is None:
                raise SourceUnavailable("Evidence unavailable")
            return result
        if target.kind == "review":
            return self.reader.review(_qualified(alias, target.card))
        if target.kind == "revision":
            return self.reader.revision(target.id, alias)
        if target.kind == "file":
            return self.reader.file_text(target.id, alias, revision=target.revision)
        raise MissingRecord(target.id)

    def review(self, ident, card):
        if card is None:
            raise AmbiguousRecord("Specify the reviewed card")
        if card.kind != "card":
            raise MissingRecord("Expected a card")
        alias = self.alias(card)
        if ident not in self.review_events(card):
            raise MissingRecord(ident)
        return self._destination("review", ident, alias, card.id)

    def conversation(self, ident):
        """Resolve a visible thread once, even when every message contains links."""
        messages = self.reader.thread(ident)
        for row in messages:
            self._senders[row["id"]] = self._sender(row)
        return messages

    def message(self, ident):
        if ident.startswith(mail.MESSAGE_PREFIX):
            ident = self.reader.message_id(ident)
        if ident not in self._senders:
            self._senders[ident] = self._sender(self.reader.message(ident))
        return self._destination("message", ident)

    def message_link(self, ident):
        target = self.message(ident)
        return mail.message_link("office" if self.office else "local", self.reader.mail_identity(), target.id)

    def thread(self, message):
        """Enter through a visible message. The root itself may be private."""
        rows = self.reader.thread(message)
        return self._destination("thread", rows[0]["thread"])

    def messages(self, thread):
        self.alias(thread)
        if thread.kind == "thread":
            for row in self.reader.threads():
                if row["thread"] == thread.id:
                    return self.reader.thread(row["id"])
        raise MissingRecord("No visible round")

    def _sender(self, message):
        if self.office is None:
            return None
        return message["source"].split(":", 1)[0]

    def _message(self, source):
        self.alias(source)
        return self.reader.message(source.id)

    def mentions(self, source, text, field="body"):
        """Offsets are Unicode positions in the original field, before rendering."""
        alias = self.alias(source)
        if source.kind == "message":
            self.message(source.id)
            alias = self._senders[source.id]
        elif source.kind == "thread":
            raise AmbiguousRecord("Choose a specific message for prose")

        stubs = {m.start("target"): m for m in _MOVE.finditer(text)} if source.kind == "card" else {}
        skip = 0
        for match in _MENTION.finditer(_EMPHASIS.sub(_unwrapped, text) if "_" in text else text):
            if match.start() < skip:
                continue
            if match["letter"]:
                yield _link(source, "mention", field, match[0], self.message, match.span())
                continue
            if match["section"]:
                yield _link(source, "mention", field, match[0], self.section, match.span())
                continue
            move = stubs.get(match.start())
            folder = _FOLDER.match(text, match.end()) if not match[1] else None
            if move:
                skip = move.end()
            elif folder:
                skip = folder.end()

            def resolve(token, folder=folder, move=move):
                if folder:
                    return self.card(token, self.reader.moved_project(folder[1]))
                if move and ":" not in token:
                    raise AmbiguousRecord("Unknown move destination")
                return self.card(token, alias)

            yield _link(source, "moved" if move else "mention", field, match[0], resolve, match.span())

    def relationships(self, source):
        """Declared edges only. No text scanning, graph changes or mail acknowledgments."""
        alias = self.alias(source)

        if source.kind == "card":
            yield from self.card_links(source, self.reader.card(_qualified(alias, source.id)))
        elif source.kind == "message":
            message = self._message(source)
            for row in self.reader.threads():
                if row["id"] == request_id(message):
                    yield from self.round_cards(source, row)
                    break

    def card_links(self, source, data):
        alias = self.alias(source)

        def card(token):
            return self.card(token, alias)

        for field, relation in (("depends", "dependency"), ("relates", "related"), ("found", "found")):
            for ident in data[field]:
                yield _link(source, relation, field, ident, card)
        for row in data.get("office_dependencies", []):
            yield _link(source, "dependency", "office_dependencies", row["target"], card)
        for row in data.get("office_links", []):
            yield _link(source, "related", "office_links", row["card"], card)
        for ident in data["decisions"]:
            yield _link(source, "decision", "decisions", ident, lambda i: self.decision(i, alias))

    def round_cards(self, source, request):
        """Use the structured, qualified cards on this visible round, never the reply author's project."""
        self.alias(source)
        yield _link(source, "origin", "card", request["card"], self.card)
        for ident in request.get("associated", []):
            yield _link(source, "association", "associated", ident, self.card)
