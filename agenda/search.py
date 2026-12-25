"""Disposable search and inbound references for one reader and one mail participant."""
from collections import defaultdict
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
from functools import cached_property
import re

from . import cli, mail, search_data
from .overlap import Overlaps
from .query import DRIFT_FIELDS, EDIT_FIELDS, FIELDS, HISTORY_FIELDS, QueryError, matching, timestamp
from .saved_searches import resolve
from .reader import MissingRecord, SourceUnavailable
from .references import Destination, SECTION_PREFIX, SectionError


@dataclass(frozen=True)
class Passage:
    field: str
    text: str
    heading: str = ""
    number: int = 0
    verdict: str | None = None


def card_passages(body):
    """Share the rendered criterion text and exact field addresses with the reader."""
    for n, (name, text) in enumerate(cli.split_sections(body)):
        if not text:
            continue
        if name != cli.CRITERIA:
            yield Passage(f"section:{n}", text, name)
            continue
        lead, items = cli.criteria(text)
        if lead or not items:
            yield Passage(f"section:{n}", "\n".join(lead) if items else text, name)
            name = ""
        for i, item in enumerate(items, 1):
            yield Passage(f"criteria:{n}:{i}", item.text, name, i, item.verdict)
            name = ""
            if item.reason:
                yield Passage(f"reason:{n}:{i}", item.reason)


@dataclass(frozen=True)
class Pin:
    """A window-local search position. Never retain a result or passage in tab history."""
    query: str
    kind: str | None = None
    selected: tuple[Destination, str] | None = None
    row: int = 0
    scroll: int = 0
    alias: str | None = None
    watched: Destination | None = None
    original: str | None = None  # Display only. Match and edit the captured query.


@dataclass(frozen=True)
class Hit:
    source: Destination
    kind: str
    label: str
    title: str
    snippet: str
    field: str = ""
    span: tuple[int, int] | None = None
    emphasis: tuple[int, int] | None = None
    original: str | None = None
    target: Destination | None = None
    relation: str = ""
    sort_labels: tuple[str, ...] = ()
    result_id: str = ""
    sort_values: tuple[tuple[str, object], ...] = ()
    decision_diff: bool = False
    link_summary: str = ""
    callout: str = ""
    occurrences: tuple = ()
    position: int = 0

    def occurrence(self, position):
        """Keep the result identity and sort keys while moving to another source span."""
        occurrence = self.occurrences[position]
        excerpt = Record(self.source, self.kind, self.label, self.title, ()).hit(occurrence.passage, occurrence.span)
        return replace(self, position=position, field=excerpt.field, original=excerpt.original,
                       snippet=excerpt.snippet, span=excerpt.span, emphasis=excerpt.emphasis)

    def evidence(self):
        counts = {}
        for o in self.occurrences:
            key = o.vocabulary, o.term, o.field
            counts[key] = counts.get(key, 0) + 1
        return [dict(vocabulary=name, term=term, field=field, count=n)
                for (name, term, field), n in counts.items()]

    @property
    def sort_label(self):
        return "  ·  ".join(self.sort_labels)

    @property
    def identity(self):
        return result_identity(self.source, self.kind, self.result_id)


def result_identity(source, kind, ident):
    # The first visible request can be both a thread and an individual message.
    return (replace(source, id=ident) if ident else source), kind


def result_id(row):
    return row.values["id"] if row.kind in ("thread", "request", "annotation") else ""


@dataclass(frozen=True)
class Preview:
    title: str
    text: str
    span: tuple[int, int] | None = None
    caption: str = ""


@dataclass(frozen=True)
class Record:
    source: Destination
    kind: str
    label: str
    title: str
    passages: tuple[Passage, ...]
    detail: str = ""

    @property
    def opening(self):
        return next((p.text for p in self.passages if p.field != "title" and p.text), "")

    def hit(self, passage=None, span=None, *, emphasis=None, target=None):
        text = passage.text if passage else self.detail or self.opening or self.title
        # A declared link has a generated label, not a range in the original prose.
        relation = text[:emphasis[1]] if emphasis else ""
        mark = span or emphasis
        start = max(0, mark[0] - 28) if mark else 0
        if start:
            # Avoid cutting the first word in half.
            start = text.rfind(" ", max(0, start-12), start) + 1 or (start if start > 12 else 0)
        prefix = "…" if start else ""
        excerpt = prefix + re.sub(r"\s+", " ", text[start:start+160].lstrip())
        if mark:
            left = len(prefix) + len(re.sub(r"\s+", " ", text[start:mark[0]].lstrip()))
            length = len(re.sub(r"\s+", " ", text[mark[0]:mark[1]]))
            emphasis = left, left + length
        return Hit(self.source, self.kind, self.label, self.title, excerpt, passage.field if passage else "",
                   span, emphasis, text if span else None, target, relation)


GROUPS = {"mention": "Mentions", "dependency": "Required by", "related": "Related cards",
          "found": "Discovered here", "moved": "Moves", "decision": "Cards citing this decision",
          "origin": "Conversations started here", "association": "Associated conversations"}


ACTIONS = {"dependency": "Depends on", "related": "Related to", "found": "Found while working on",
           "decision": "Cites decision", "origin": "Started from", "association": "Associated with"}


FILE_COUNTS = {"overlaps", "conflicts", "unscoped"}


def compares_files(query):
    return (any(t.key in FILE_COUNTS or (t.key and FIELDS[t.key].format == "reference") for t in query.terms)
            or any(s.lstrip("-") in FILE_COUNTS for s in query.sort))


class SearchIndex:
    """Build once on demand. Never index raw office records or private thread roots."""

    def __init__(self, resolver, conversations, *, stop=None):
        self.stop = stop
        self.resolver = resolver
        self.records = []
        self.rows = []
        self.vocabularies = {}
        self.collections, self.shared = resolver.reader.search_definitions()
        self.callouts = None
        self.stale_loaded = False
        self.edits = self.drift = None
        self.notes = set()
        self.links = defaultdict(lambda: defaultdict(list))
        self.unavailable = set()
        self.unavailable_projects = set()
        self.missing_decisions = False
        self.local = resolver.reader.project()["name"] or "Local"
        self.desk = {row["qualified_id"]: row["groups"] for row in resolver.reader.desk().cards}
        for alias in resolver.projects:
            try:
                self._project(alias)
            except SourceUnavailable:
                self.unavailable.add(alias or self.local)
                self.unavailable_projects.add(resolver.projects[alias])
        for entry in conversations.rounds:
            try:
                self._thread(conversations, entry)
            except (MissingRecord, SourceUnavailable):
                self.unavailable.add("mail")
        search_data.link_rows(self)

    def _add(self, record, edges=()):
        if self.stop and self.stop.is_set():
            raise CancelledError
        self.records.append(record)
        for passage in record.passages:
            for link in self.resolver.mentions(record.source, passage.text, passage.field):
                if link.target:
                    hit = record.hit(passage, link.span, target=link.target)
                    self.links[link.target.record][GROUPS[link.relation]].append(hit)
        for link in edges:
            if link.target:
                detail = f"{ACTIONS[link.relation]} {link.text}"
                if record.kind == "Message":
                    detail += f"   ·   {record.passages[0].text}"
                start = len(ACTIONS[link.relation]) + 1
                hit = record.hit(Passage(f"{link.field}:{link.text}", detail),
                                 emphasis=(start, start + len(link.text)), target=link.target)
                self.links[link.target][GROUPS[link.relation]].append(hit)

    def _project(self, alias):
        project = alias or self.local
        reader = self.resolver.reader
        try:
            decisions = self.resolver.decision_records(alias)
        except SourceUnavailable:
            self.missing_decisions = True
            self.unavailable.add(f"{project} decisions")
        else:
            for ident, row in decisions.items():
                source = self.resolver.decision(ident, alias)
                self._add(Record(source, "Decision", f"{project}:{ident}", row["title"],
                                 (Passage("body", row["body"]),)))
                self.rows.append(search_data.decision(self.records[-1], project, row))
        self.vocabularies[project] = reader.vocabularies(alias)
        kinds = reader.project(alias)["kinds"]
        for row in reader.cards(alias):
            ref = row.get("qualified_id", row["id"])
            source = self.resolver.card(ref)
            passages = [Passage("title", row["title"]), *card_passages(row["body"])]
            events, notes = [], []
            unknown = []
            try:
                context = reader.context(ref, inbound=False)
                row["office_links"] = context["office_links"]
                notes = context["notes"]
                for note in notes:
                    passages.append(Passage(note["id"] + ":title", note["title"]))
                    passages.append(Passage(note["id"], note["body"]))
            except SourceUnavailable:
                self.unavailable.add(f"{project} annotations")
                unknown.extend(("relates", "activity", "idle"))
            try:
                events = list(self.resolver.review_events(source).values())
                statuses = search_data.statuses(events)
                for event in events:
                    self._review(source, project, event, statuses)
            except SourceUnavailable:
                self.unavailable.add(f"{project} reviews")
                unknown.extend(("review", "activity", "idle"))
            self._add(Record(source, "Card", f"{project}:{source.id}", row["title"], tuple(passages)),
                      self.resolver.card_links(source, row))
            record = self.records[-1]
            agent = kinds.get(row["kind"], {}).get("agent", True)
            item = search_data.card(record, project, row, self.desk.get(ref, ()), events, notes, agent)
            item.unknown = tuple(unknown)
            self.rows.append(item)
            for note in notes:
                key = source.project, note["id"]
                if key not in self.notes:
                    self.notes.add(key)
                    self.rows.append(search_data.annotation(record, project, note))

    def _review(self, card, project, event, statuses):
        source = self.resolver.review(event["id"], card)
        fields = [Passage(f"review:{source.id}", event["body"])]
        fields.extend(Passage(key, event[key]) for key in ("scope", "checks", "omitted", "expected") if key in event)
        title = f"{event['kind'].capitalize()}  ·  {event['id']}  ·  {event['who']}"
        if "file" in event:
            title += f"  ·  {event['file']}:{event['line']}"
        record = Record(source, "Review", f"{project}:{card.id}", title, tuple(fields))
        self._add(record)
        self.rows.append(search_data.review(record, project, event, statuses))
        if event["kind"] == "finding":
            self.links[card]["Findings on this card"].append(record.hit())

    def _thread(self, conversations, entry):
        letters = conversations.letters(self.resolver, entry)
        records = {}
        for letter in letters:
            message = letter.message
            source = self.resolver.message(message["id"])
            request = letter.request
            label = request["card"] if self.resolver.office else f"{self.local}:{request['card']}"
            sender, recipient = letter.parties
            if source.id == entry:
                rounds = conversations.rounds[entry]
                status = "Open" if any(not r["answer"] for r in rounds) else "Answered"
                count = f"{len(rounds)} round" + ("s" if len(rounds) != 1 else "")
                detail = f"{status}   ·   {count}   ·   {sender} → {recipient}"
                self.records.append(Record(source, "Thread", label, request["body"], (), detail))
            edges = self.resolver.round_cards(source, request) if source.id == request["id"] else ()
            title = f"{letter.role}  ·  {sender} → {recipient}" if recipient else f"{letter.role}  ·  {sender}"
            self._add(Record(source, "Message", label, title, (Passage("body", message["body"]),)), edges)
            records[source.id] = self.records[-1]
        self.rows.extend(search_data.correspondence(records, letters, entry, self.local,
                                                    self.resolver.reader.local_inboxes))

    def backlinks(self, target):
        groups = self.links.get(target, {})
        return {name: groups[name] for name in (*GROUPS.values(), "Findings on this card") if name in groups}

    def preview(self, hit):
        """Use only this snapshot's visible records, even for a thread's opening letter."""
        source = hit.source.record
        record = next((r for r in self.records if r.source == source and r.kind == hit.kind), None)
        if hit.result_id:
            record = next((r.record for r in self.rows if r.record.source == source
                           and r.kind == hit.kind.lower() and r.values["id"] == hit.result_id), None)
        if not record:
            return None
        if hit.link_summary:
            return Preview(record.title, hit.link_summary)
        if hit.decision_diff:
            report = (self.drift or {}).get((source.project, source.id))
            if not report or not report.changes:
                return None
            return Preview(record.title, report.diff(), caption=f"Decision changes since {report.base[:7]}")
        if record.kind == "Thread" and not hit.result_id:
            return Preview(record.detail, record.title)
        if hit.source.section:
            try:
                heading = self.resolver.heading(hit.source)
            except (SectionError, SourceUnavailable):
                return None
            return Preview(record.title, record.passages[0].text, heading.span, "Section")
        first = record.opening
        if hit.relation:
            if not any(hit in group for group in self.backlinks(hit.target).values()):
                return None
            text = hit.relation + ("\n\n" + first if first else "")
            return Preview(record.title, text, hit.emphasis)
        if not hit.field:
            return Preview(record.title, first)
        passage = next((p for p in record.passages if p.field == hit.field), None)
        if hit.field == "title" and hit.kind == "Request" and hit.original == record.title:
            passage = Passage("title", record.title)
        if not passage or passage.text != hit.original:
            return None
        caption = f"Criterion {passage.number}" if passage.number else passage.heading
        if hit.target:
            mentions = [h for h in self.backlinks(hit.target.record).get("Mentions", ())
                        if h.source == hit.source and h.field == hit.field and h.target == hit.target]
            if hit in mentions and len(mentions) > 1:
                caption = f"Mention {mentions.index(hit)+1} of {len(mentions)}"
        if hit.occurrences:
            o = hit.occurrences[hit.position]
            caption = f"{o.vocabulary}  ·  {o.term}  ·  {hit.position + 1} of {len(hit.occurrences)}"
        if hit.field == "title":
            return Preview(record.title, first, caption=caption)
        return Preview(record.title, passage.text, hit.span, caption)

    def section_hits(self, query):
        unavailable = "Section unavailable in this view."
        try:
            target = self.resolver.section(query)
        except SectionError as exc:
            return [], str(exc)
        except SourceUnavailable:
            return [], unavailable
        return [Hit(target, "Decision", record.label, record.title, self.resolver.heading(target).title)
                for record in self.records if record.source == target.record], unavailable

    def find(self, query):
        return self.run(resolve(query, self.resolver))

    def pin_baseline(self, query, hits, previous):
        """Keep known matches through gaps in a partial snapshot."""
        seen = frozenset(hit.identity for hit in hits)
        if not previous:
            return seen
        if self.missing_vocabularies(query):
            return seen | previous
        missing = self.unavailable
        if missing - {"mail"} or ("mail" in missing and self.resolver.reader.mail_identity()):
            # An offline project can also affect other projects' references and counts.
            return seen | previous
        fields = query.history_fields
        if history := fields & (EDIT_FIELDS | DRIFT_FIELDS):
            uncertain = {r.record.source for r in self.rows if r.kind == "card" and history.intersection(r.unknown)}
            seen |= {key for key in previous if key[0] in uncertain}
        if "stale" in fields:
            # An unavailable Git comparison is unknown, not a change in status.
            seen |= {key for key in previous if key[1] == "Card" and (key[0].project, key[0].id) not in self.stale}
        return seen

    def needs_history(self, fields):
        return (("stale" in fields and not self.stale_loaded)
                or (bool(fields & EDIT_FIELDS) and self.edits is None)
                or (bool(fields & DRIFT_FIELDS) and self.drift is None))

    def load_history(self, fields, stop=None):
        """The GUI loads only requested comparisons on a worker. The owner applies them to rows."""
        reader = self.resolver.reader
        if "stale" in fields and not self.stale_loaded:
            self.stale = reader.stale_cards(stop)
            self.stale_loaded = True
        if fields & EDIT_FIELDS and self.edits is None:
            self.edits = reader.card_edits(stop)
        if fields & DRIFT_FIELDS and self.drift is None:
            self.drift = reader.decision_changes(stop)

    @cached_property
    def card_rows(self):
        return {row.record.source: row for row in self.rows if row.kind == "card"}

    @cached_property
    def overlaps(self):
        index = Overlaps()
        for row in self.rows:
            if row.kind == "card" and row.record.source.project not in self.unavailable_projects:
                index.add(row.record.source, row.declarations, row.values["status"], row.values["claimed"] == "yes")
        for row in self.rows:
            if row.kind == "card":
                if row.record.source in index.paths:
                    row.values.update(index.counts(row.record.source))
                else:
                    row.unknown += tuple(FILE_COUNTS)
        return index

    @cached_property
    def coverage(self):
        projects = ((alias or self.local, key) for alias, key in self.resolver.projects.items())
        return tuple(self.overlaps.coverage(sorted(projects, key=lambda item: item[0].casefold()),
                                            self.unavailable_projects))

    def selection_matches(self, query, selected):
        if selected is None:
            raise QueryError("@selection is available only in the reader.")
        if not selected:
            raise QueryError("No cards selected. Mark a card with Ctrl+M or use a batch.")
        if any(c not in self.card_rows or c.project in self.unavailable_projects for c in selected):
            raise QueryError("Selected card unavailable. Clear the selection or restore access and refresh.")
        labels = {self.card_rows[c].record.label for c in selected}
        matches = {}
        for term in query.terms:
            if not term.selection:
                continue
            if term.key == "card":
                matches[term] = labels
            elif term.key == "id":
                matches[term] = selected
            else:
                index = self.overlaps
                if not selected.issubset(index.complete):
                    raise QueryError("Each selected card needs a complete list of relative files or folders.")
                shared = set()
                for card in selected:
                    shared.update(index.neighbors(card, siblings=term.key == "shares-path"))
                if term.negative:
                    projects = {card.project for card in selected}
                    shared = {c for c in index.complete if c.project in projects} - shared
                matches[term] = shared - selected
        return matches

    def missing_vocabularies(self, query):
        if not any(t.key and FIELDS[t.key].format == "vocabulary" for t in query.terms):
            return []
        return sorted(f"{alias or self.local} vocabulary {name}" for alias in self.resolver.projects
                      for name in query.vocabulary_names(alias or self.local)
                      if name not in self.vocabularies.get(alias or self.local, {}))

    def comparisons(self, query, selected=None):
        comparisons = self.selection_matches(query, selected) if query.uses_selection else {}
        available = None
        groups = {}
        for t in query.terms:
            if t.collection:
                group = t.group(self.collections)
                if available is None:
                    available = {(r.kind, r.record.label) for r in self.rows if r.kind in ("card", "decision")}
                if t.value not in groups:
                    members = set()
                    for ident in group.ids:
                        if ":" in ident:
                            if not self.resolver.office:
                                raise QueryError(f"${t.value} needs an office for {ident}. Use --office.")
                            label = ident
                        else:
                            label = f"{self.resolver.local or self.local}:{ident}"
                        if (group.kind, label) not in available:
                            raise QueryError(f"${t.value} target {label} missing or unavailable in this view.")
                        members.add(label)
                    groups[t.value] = group.kind, members
                comparisons[t] = groups[t.value]
            if t.key and FIELDS[t.key].format == "vocabulary":
                comparisons[t] = {project: lists[t.value] for project, lists in self.vocabularies.items()
                                  if t.value in lists}
                if not comparisons[t]:
                    raise QueryError(f"Vocabulary {t.value} unavailable. Check [vocabulary.{t.value}] in todo.toml.")
        if not compares_files(query):
            return comparisons
        index = self.overlaps
        refs = [t for t in query.terms if t.key and FIELDS[t.key].format == "reference"]
        if not refs:
            return comparisons
        local = self.resolver.projects[self.resolver.local]
        targets = {}
        for row in self.rows:
            card = row.record.source
            if row.kind == "card" and card in index.paths:
                targets[row.record.label.casefold()] = card
                if card.project == local:
                    targets[card.id.casefold()] = card
        for term in refs:
            if term.present or term.selection:
                continue
            target = targets.get(term.value.casefold())
            if not target:
                raise QueryError(f"Card “{term.value}” unavailable in this view. Use T-15 or press:T-15.")
            if target not in index.complete:
                raise QueryError(f"Card “{term.value}” needs a complete list of relative files or folders.")
            comparisons[term] = target, index.neighbors(target, siblings=term.key == "shares-path")
        return comparisons

    def suggestions(self, key):
        field = FIELDS[key]
        if field.format == "vocabulary":
            return sorted({name for lists in self.vocabularies.values() for name in lists})
        if field.format == "reference":
            local = self.resolver.projects[self.resolver.local]
            return sorted((r.record.label if r.record.source.project != local else r.record.source.id
                           for r in self.rows if r.kind == "card" and r.record.source in self.overlaps.complete),
                          key=str.casefold)
        if key in FILE_COUNTS:
            _ = self.overlaps
        if field.choices:
            return field.choices
        if field.format in ("text", "duration"):
            return ()
        values = set()
        for row in self.rows:
            if row.kind in field.types and key not in row.unknown:
                for v in row.values_for(key, None):
                    if key == "path":
                        path = v.replace("\\", "/")
                        values.update(path[:i+1] for i, c in enumerate(path) if c == "/")
                        continue
                    values.add(str(v.date() if field.format == "date" else v))
        return sorted(values, key=str.casefold)

    def _load_callouts(self):
        try:
            from .markdown import callouts
        except ImportError:
            raise QueryError('Callout searches need the Markdown parser. Run python -m pip install "markdown-it-py>=4.4,<5".') from None
        # A request, message and thread can all present the same letter.
        cache = {}
        for row in self.rows:
            kinds, spans = [], []
            for p in row.passages["body"]:
                if "[!" not in p.text:
                    continue
                if p.text not in cache:
                    cache[p.text] = {(start, start + len(kind)): caption for kind, start, caption in callouts(p.text)}
                for start, end in cache[p.text]:
                    kind = p.text[start:end].lower()
                    kinds.append(kind)
                    spans.append((p, start))
            if kinds:
                row.values["callout"] = kinds
                row.spans["callout"] = spans
        self.callouts = cache

    def prepare_fields(self, fields):
        if "callout" in fields and self.callouts is None:
            self._load_callouts()
        if any(key in FILE_COUNTS for key in fields):
            _ = self.overlaps
        fields = set(fields)
        self.load_history(fields)
        if not fields.intersection(HISTORY_FIELDS) and "mail" not in self.unavailable:
            return
        for row in self.rows:
            if row.kind != "card":
                continue
            key = row.record.source.project, row.record.source.id
            unknown = set()
            if "stale" in fields:
                stale = self.stale.get(key)
                if stale is None:
                    unknown.add("stale")
                else:
                    row.values["stale"] = search_data.flag(stale)
            if fields & EDIT_FIELDS:
                edited, state = self.edits.get(key, (None, "unknown"))
                row.values["edit-state"] = state
                row.values["edited"] = timestamp(edited)
                if state == "unknown" and not row.values["edited"]:
                    unknown.update(("edited", "since-edit"))
            if fields & DRIFT_FIELDS:
                report = self.drift.get(key)
                if report is None or report.drift is None:
                    unknown.update(DRIFT_FIELDS)
                else:
                    row.values["decision-drift"] = search_data.flag(report.drift)
                    row.values["changed-decision"] = [change.ident for change in report.changes]
            if "mail" in self.unavailable:
                unknown.add("mail")
            if unknown:
                row.unknown += tuple(sorted(unknown.difference(row.unknown)))

    def run(self, query, now=None, *, arrivals=(), selected=None):
        if query.literal is not None:
            return self.literal(query.literal)
        if not self.resolver.office and any(t.key in ("direction", "waiting") for t in query.terms):
            raise QueryError("Standalone mail has no project sides. Try answered:no or to: instead.")
        fields = query.history_fields
        requested = {t.key for t in query.terms} | {k.lstrip("-") for k in query.sort}
        self.prepare_fields(requested)
        links = [name for count, name in (("live-backlinks", "linking-card"), ("decision-backlinks", "linking-decision"))
                 if count in requested or name in requested]
        hits = []
        def unseen(row):
            return result_identity(row.record.source, row.kind.capitalize(), result_id(row)) in arrivals

        comparisons = self.comparisons(query, selected)
        for row, passage, span, values, occurrences in matching(self.rows, query, now, comparisons,
                                                               unseen=unseen if arrivals else None):
            if row.kind == "annotation" and not passage:
                passage = row.record.passages[0]
                span = (0, len(passage.text))
            record = row.record
            hit = record.hit(passage, span)
            if passage and "callout" in requested and span in self.callouts.get(passage.text, {}):
                marker = passage.text[slice(*span)]
                caption = self.callouts[passage.text][span]
                hit = replace(hit, callout=marker.upper(), snippet=f"{marker}  {caption}".rstrip(),
                              emphasis=(0, len(marker)))
            elif row.kind == "request" and passage and span and span[1] <= len(record.title):
                hit = replace(hit, snippet=record.detail, emphasis=None)
            elif "word" in requested and hit.field == "title" and record.opening:
                hit = replace(hit, snippet=record.hit().snippet, emphasis=None)
            if row.kind == "card" and not passage and row.values["desk"][0] == "yes":
                labels = {"check": "Ready to try", "decision": "Decision"}
                hit = replace(hit, snippet="   ·   ".join(labels[v] for v in row.values["desk"][1:]))
            if row.kind == "card" and not passage:
                if fields & DRIFT_FIELDS and row.values.get("decision-drift") == "yes":
                    report = self.drift[record.source.project, record.source.id]
                    hit = replace(hit, decision_diff=True, snippet="Decisions  ·  " + report.summary())
                elif fields & EDIT_FIELDS:
                    edited = row.values.get("edited")
                    when = f"Last edit {edited.date()}  ·  " if edited else ""
                    hit = replace(hit, snippet=when + row.values["edit-state"])
                if "stale" in fields and row.values.get("stale") == "yes":
                    detail = "  ·  " + hit.snippet if hit.decision_diff else ""
                    hit = replace(hit, snippet="Source files changed" + detail)
            if links and row.kind in ("card", "decision") and not passage and not hit.decision_diff:
                changed = "stale" in fields and row.values.get("stale") == "yes"
                details = [hit.snippet] if changed else []
                for key in links:
                    label = "Unfinished cards" if key == "linking-card" else "Decisions"
                    refs = "unavailable" if key in row.unknown else ", ".join(row.values[key]) or "none"
                    details.append(f"{label}  ·  {refs}")
                hit = replace(hit, snippet="    ".join(details), link_summary="\n\n".join(details))
            if occurrences:
                order = {p.field: i for i, p in enumerate(record.passages)}
                ordered = tuple(sorted(occurrences, key=lambda o: (order.get(o.passage.field, -1), o.span)))
                hit = replace(hit, occurrences=ordered, callout="", link_summary="", decision_diff=False).occurrence(0)
            ident = result_id(row)
            labels = tuple(v.label for v in values if v.label)
            # The gold dot already represents unseen. Never export window state.
            parts = tuple((key.lstrip("-"), v.value) for key, v in zip(query.sort, values)
                          if key.lstrip("-") != "unseen")
            hits.append(replace(hit, kind=row.kind.capitalize(), sort_labels=labels, result_id=ident, sort_values=parts))
        return hits

    def literal(self, query):
        """Exact IDs first, then labels and titles, then the first matching passage per record."""
        query = query.strip()
        if query.casefold().startswith(SECTION_PREFIX):
            return self.section_hits(query)[0]
        if query.casefold().startswith(mail.MESSAGE_PREFIX):
            # A pasted link must not fall through to a thread, partial ID or prose match.
            try:
                target = self.resolver.message(query)
            except (MissingRecord, SourceUnavailable):
                return []
            return [record.hit() for record in self.records if record.kind == "Message" and record.source == target]
        pattern = re.compile(re.escape(query), re.I)
        ranked = [[], [], [], []]
        for record in self.records:
            ident = record.source.id
            if query.casefold() == ident.casefold() or (record.kind in ("Card", "Decision")
                                                        and query.casefold() == record.label.casefold()):
                rank = 0
            elif pattern.search(ident) or pattern.search(record.label):
                rank = 1
            elif pattern.search(record.title):
                rank = 2
            else:
                for passage in record.passages:
                    if match := pattern.search(passage.text):
                        ranked[3].append(record.hit(passage, match.span()))
                        break
                continue
            ranked[rank].append(record.hit())
        return [hit for group in ranked for hit in group]
