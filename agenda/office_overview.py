"""Local workload and last known backup status. Reading never contacts a remote."""
from collections import defaultdict

from . import office, office_mail, office_sync, state
from .office_cards import Reader
from .office_store import OfficeError


def overview(store):
    result, _ = workload(Reader(store))
    total = result[0]
    try:
        total.update(office_sync.status(store))
    except (OfficeError, state.StateError, OSError):
        total.update(backup="unknown", pending_backup=None)
    total.update(pending_commit=store.pending())
    return result


def workload(reader, *, scope=None):
    """Return the totals and the rounds behind a selected row of the report."""
    store = reader.store
    rounds = []
    threads = defaultdict(set)
    counts = defaultdict(lambda: dict(requests=0, incoming=0, outgoing=0, clarifications=0))
    for request, last in office_mail.pending_rounds(store):
        source, target = request["source"], request["target"]
        senders = {("inbox", source), ("project", store.inboxes[source]["project"])}
        recipients = {("inbox", target), ("project", store.inboxes[target]["project"])}
        # A clarification awaits the other side. The original recipient still owes a final answer.
        for key in senders | recipients | {("office", None)}:
            threads[key].add(request["thread"])
            row = counts[key]
            fields = ["requests"]
            if key in recipients:
                fields.append("incoming")
            if key in senders:
                fields.append("outgoing")
            if last["kind"] == "say" and (key[0] == "office" or key == ("inbox", last["target"])
                                          or key == ("project", store.inboxes[last["target"]]["project"])):
                fields.append("clarifications")
            for name in fields:
                row[name] += 1
            if key == scope:
                rounds.append((request, last, fields))

    def summary(kind, ident):
        key = kind, ident
        return dict(kind=kind, conversations=len(threads[key]), **counts[key])

    total = summary("office", None)
    del total["incoming"], total["outgoing"]
    total.update(known_human_checks=0, unavailable=0)
    result = [total]
    for project in sorted(store.projects, key=reader.alias):
        row = summary("project", project)
        row.update(project=reader.alias(project))
        try:
            backlog = reader.backlog(project)
            waiting = sum(c.status == "waiting" for c in backlog.cards.values())
            row.update(checkout="available", human_checks=waiting)
            total["known_human_checks"] += waiting
        except OfficeError:
            row.update(checkout="unavailable", human_checks=None)
            total["unavailable"] += 1
        result.append(row)
    connection = office.Connection(store, None)
    for inbox in sorted(store.inboxes, key=connection.label):
        result.append(dict(summary("inbox", inbox), inbox=connection.label(inbox)))
    return result, rounds
