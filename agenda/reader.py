"""Structured, read-only access for one backlog and its chosen mail source.

Create a fresh Reader for a refresh. Queries return detached rows in CLI JSON
form. A qualified card lookup never changes the participant reading the mail.
"""
from contextlib import contextmanager
from copy import deepcopy
from functools import cached_property, wraps
from pathlib import Path

from . import cli, evidence, mail, office as offices, office_cards, office_commands, publication, reviews, state
from .office_store import OfficeError


class MissingRecord(LookupError):
    """No such record is visible in this scope."""


class AmbiguousRecord(LookupError):
    """More context is needed to choose a unique destination."""


class SourceUnavailable(Exception):
    """The source could not be opened or verified. Do not substitute another one."""


@contextmanager
def _source_errors():
    try:
        yield
    except (cli.TodoError, OfficeError, mail.MailError, reviews.ReviewError, publication.PublicationError,
            state.StateError, OSError, ValueError) as exc:
        raise SourceUnavailable(str(exc)) from exc


def _read(query):
    """Never hand a caller a mutable reference into a cached backlog or office."""
    @wraps(query)
    def read(*args, **kwargs):
        with _source_errors():
            return deepcopy(query(*args, **kwargs))
    return read


class Reader:
    @_source_errors()
    def __init__(self, root, *, office=None):
        self._reviews = {}
        self._git_views = {}
        self._local = cli.Backlog(root)
        if self._local.problems or any(Path(c.path).stem != c.id for c in self._local.cards.values()):
            raise SourceUnavailable("Check the local backlog for invalid card files")
        self._connection = self._projects = None
        if office is not None:
            self._connection = offices.connected(self._local, office, snapshot=True)
            self._projects = office_cards.Reader.connected(self._local, self._connection)

    def _project(self, alias):
        if self._projects:
            return self._projects.local if alias is None else self._projects.project(alias)
        if alias is not None:
            raise SourceUnavailable("Qualified references require an office")
        return None

    def _backlog(self, project):
        return self._projects.view(project) if self._projects else self._local

    def _card(self, reference):
        if not self._projects and ":" in reference:
            raise SourceUnavailable("Qualified references require an office")
        project, ident = self._projects.node(reference) if self._projects else (None, reference)
        backlog = self._backlog(project)
        item = backlog.cards.get(ident)
        if item is None:
            raise MissingRecord(reference)
        return backlog, item, (project, item.id)

    @_read
    def project_ids(self):
        """Keep identities available even if a sender's checkout is offline."""
        if self._connection:
            return {p["alias"]: key for key, p in self._connection.store.projects.items()}
        return {None: cli.checkout_of(self._local)[0]}

    @cached_property
    @_source_errors()
    def section_origin(self):
        """Local clones share Git roots and the backlog's location within the repository."""
        root = self._preview_root(None)
        roots = reviews._git(root, "rev-list", "--max-parents=0", "HEAD")
        if roots and all(reviews.OID.fullmatch(oid) for oid in roots.splitlines()):
            return sorted(roots.splitlines()), Path(self._local.root).resolve().relative_to(root).as_posix()

    @_read
    def moved_project(self, folder):
        aliases = self._projects.folder_aliases(folder) if self._projects else []
        if len(aliases) > 1:
            raise AmbiguousRecord("Multiple projects match the move")
        if not aliases:
            raise MissingRecord("Move destination outside this office")
        return aliases[0]

    @_read
    def require_card(self, reference):
        """Validate a link without loading review history or correspondence."""
        self._card(reference)

    @_read
    def card_summary(self, reference):
        """The preview needs no review, claim or mail lookups."""
        _, card, _ = self._card(reference)
        return dict(title=card.title, status=card.status, priority=card.priority)

    @_read
    def search_definitions(self):
        return self._local.collections, self._local.searches

    @_read
    def vocabularies(self, alias=None):
        return self._backlog(self._project(alias)).vocabularies

    @_read
    def project(self, alias=None):
        """Use the identity and local record ID as a key, never a display name alone."""
        project = self._project(alias)
        backlog = self._backlog(project)
        return dict(id=project if self._projects else cli.checkout_of(backlog)[0],
                    office_id=self._connection.store.id if self._connection else None,
                    alias=self._projects.alias(project) if self._projects else None,
                    name=backlog.name, kinds=backlog.kinds, priorities=backlog.priorities)

    @_read
    def overview(self, project=None):
        """Office totals or one project's workload. Mail visibility stays with the launching project."""
        from . import workload
        if self._projects:
            return workload.connected(self._projects, project)
        self._project(project)
        try:
            requests = self.threads()
        except SourceUnavailable:
            requests = None
        return workload.standalone(self._local, requests)

    @_read
    def desk(self, project=None):
        """Use each backlog's own kind policy. No mailbox or claim reads are needed."""
        from .workload import Desk
        result = Desk()
        if self._projects:
            aliases = [project] if project is not None else sorted(self.project_ids())
            for alias in aliases:
                key = self._project(alias)
                try:
                    backlog = self._projects.backlog(key)
                except OfficeError:
                    result.unavailable.append(alias)
                else:
                    result.include(backlog, alias)
        else:
            self._project(project)
            result.include(self._local, None)
        result.cards.sort(key=lambda row: (row["order"], row["qualified_id"]))
        return result

    @_read
    def cards(self, project=None, *, status="any", kinds=None, max_priority=None):
        """Same filters and priority order as list. Pass status=None for unfinished work."""
        key = self._project(project)
        backlog = self._backlog(key)
        items = cli.select_cards(backlog, status=status, kinds=kinds, max_priority=max_priority)
        return [cli.card_json(backlog, card) | (self._projects.identity((key, card.id)) if self._projects else {})
                for card in sorted(items, key=backlog.sort_key)]

    @_read
    def context(self, reference, *, inbound=True):
        """Extra detail for the selected card, including inbound references."""
        backlog, item, node = self._card(reference)
        return dict(related=[dict(id=c.id, title=c.title, status=c.status, how=how)
                             for c, how in backlog.related(item)] if inbound else [],
                    office_links=self._projects.relations(node) if self._projects else [],
                    notes=[cli.note_json(n) for n in backlog.notes_for(item.id)])

    def _history(self, field, stop):
        from . import decision_drift

        result = {}
        for alias, project in self.project_ids().items():
            if stop and stop.is_set():
                return {}
            try:
                with _source_errors():
                    backlog = self._backlog(self._project(alias))
                    if project not in self._git_views:
                        self._git_views[project] = cli.GitView(backlog)
                    view = self._git_views[project]
                    cards = backlog.cards.values()
                    if field == "drift":
                        reports = decision_drift.compare(view, cards)
                        result.update({(project, key): value for key, value in reports.items()})
                        continue
                    for item in cards:
                        if stop and stop.is_set():
                            return {}
                        if field == "edit":
                            result[project, item.id] = view.history.edit(item)
                        elif item.open:
                            if report := view.report(item):
                                result[project, item.id] = report["stale"]
                            elif view.top and view.base(item):
                                # Git verified the card but it names no comparable paths.
                                # Pins may forget an old match without matching stale:no.
                                result[project, item.id] = None
            except SourceUnavailable:
                continue
        return result

    def stale_cards(self, stop=None):
        return self._history("stale", stop)

    def card_edits(self, stop=None):
        return self._history("edit", stop)

    def decision_changes(self, stop=None):
        return self._history("drift", stop)

    @_read
    def review_events(self, reference):
        """Written evidence only. Browsing cards need not compare Git revisions."""
        backlog, item, node = self._card(reference)
        if node not in self._reviews:
            self._reviews[node] = self._read_events(backlog, item)
        return self._reviews[node]

    @staticmethod
    def _read_events(backlog, item):
        folder = Path(backlog.root, "reviews", item.id)
        try:
            evidence.checked(backlog.root, f"reviews/{item.id}")
        except FileNotFoundError:
            return []
        for path in folder.glob("*.md"):
            evidence.checked(folder, path.name)
        return reviews.load(backlog.root, item.id)

    def _preview_root(self, project):
        backlog = self._backlog(self._project(project))
        return Path(cli.checkout_of(backlog)[1]).resolve()

    @_read
    def file_text(self, name, project=None, *, revision=None):
        return evidence.file_text(self._preview_root(project), name, revision)

    @_read
    def revision(self, oid, project=None):
        return evidence.commit(self._preview_root(project), oid)

    @_read
    def card(self, reference):
        backlog, item, node = self._card(reference)
        return cli.item_json(backlog, item, self._projects, node)

    @_read
    def decision_texts(self, project=None):
        """Full records only inside the selected checkout. Keep CLI summaries unchanged."""
        backlog = self._backlog(self._project(project))
        folder = backlog.decisions_dir()
        if not folder:
            return {}
        base = self._preview_root(project)
        relative = Path(folder).absolute().relative_to(base)
        directory = evidence.checked(base, relative.as_posix()) if relative.parts else base
        for path in directory.glob("*.md"):
            evidence.checked(directory, path.name)
        records = backlog.records()
        if problems := backlog.record_problems():
            raise SourceUnavailable(problems[0])
        return {r.id: dict(title=r.title, body=r.body, open=r.open, closed=r.closed, heading=backlog.unsettled)
                for r in records.values()}

    @_read
    def decisions(self, project=None):
        backlog = self._backlog(self._project(project))
        records = backlog.records()
        if problems := backlog.record_problems():
            raise SourceUnavailable(problems[0])
        naming = cli.decision_cards(backlog)
        return [cli.record_json(r.id, r, naming.get(r.id, [])) for r in records.values()]

    @_read
    def review(self, reference):
        backlog, item, _ = self._card(reference)
        return reviews.history(backlog.root, item.id, self.review_events(reference))

    @cached_property
    def _standalone(self):
        box, _, _ = cli._mailbox(self._local)
        rows = box.read()
        self._mail_identity = box.identity()
        return rows

    def mail_identity(self):
        return self._connection.store.id if self._connection else getattr(self, "_mail_identity", None)

    def message_id(self, value):
        """Resolve the source before looking up the message in this participant's view."""
        if self._connection:
            kind = "office"
        else:
            with _source_errors():
                _ = self._standalone  # Pin the identity and messages in the same snapshot.
            kind = "local"
        try:
            return mail.message_id(value, kind, self.mail_identity())
        except mail.MailError:
            raise MissingRecord("Message unavailable in this view") from None

    @cached_property
    def local_inboxes(self):
        """Office inbox IDs for the launching project. Standalone mail has no project sides."""
        if not self._connection:
            return frozenset()
        return frozenset(key for key, box in self._connection.store.inboxes.items()
                         if box["project"] == self._connection.project)

    @_read
    def visible_messages(self):
        """Only IDs in the current participant's mailbox can announce new activity."""
        if self._connection:
            return {row["id"] for row in office_commands.visible_messages(self._connection)}
        return set(self._standalone_messages)

    @_read
    def threads(self, card=None):
        """One summary per visible request, including answered rounds and removed cards."""
        if self._connection:
            return [office_commands.describe(self._connection, m)
                    for m in office_commands.threads(self._connection, card)]
        if card is not None and ":" in card:
            raise SourceUnavailable("Qualified references require an office")
        return cli.mail_history(self._standalone, card=card)

    @_read
    def message(self, ident):
        """Validate a single link in a list without reading the whole thread for each one."""
        if self._connection:
            try:
                return office_commands.message(self._connection, ident)
            except OfficeError as exc:
                raise MissingRecord(ident) from exc
        try:
            return self._standalone_messages[ident]
        except KeyError as exc:
            raise MissingRecord(ident) from exc

    @cached_property
    def _standalone_messages(self):
        return {row["id"]: row for row in self._standalone}

    @_read
    def thread(self, message):
        """Start from a visible message, even when the original round is private."""
        if not message:
            raise MissingRecord(message)
        if self._connection:
            try:
                rows = office_commands.thread(self._connection, message)
            except OfficeError as exc:
                raise MissingRecord(message) from exc
            return [office_commands.describe(self._connection, m) for m in rows]
        messages = self._standalone
        try:
            return cli.mail_history(messages, message=message)
        except cli.TodoError as exc:
            raise MissingRecord(message) from exc
