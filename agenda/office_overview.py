"""Local workload and last known backup status. Reading never contacts a remote."""
from collections import defaultdict

from . import office, office_sync, state
from .office_cards import Reader
from .office_store import OfficeError


def overview(store):
    # Use the validated successor order, even when senders' clocks disagree.
    following = {m["previous"] for m in store.messages.values() if m["previous"]}
    threads = defaultdict(set)
    counts = defaultdict(lambda: dict(requests=0, incoming=0, outgoing=0, clarifications=0))
    for ident, last in store.messages.items():
        if ident in following or last["kind"] == "reply":
            continue
        request = last if last["kind"] == "request" else store.messages[last["request"]]
        source, target = request["source"], request["target"]
        senders = {("inbox", source), ("project", store.inboxes[source]["project"])}
        recipients = {("inbox", target), ("project", store.inboxes[target]["project"])}
        # A clarification awaits the other side. The original recipient still owes a final answer.
        for key in senders | recipients | {("office", None)}:
            threads[key].add(request["thread"])
            row = counts[key]
            row["requests"] += 1
            row["incoming"] += key in recipients
            row["outgoing"] += key in senders
            if last["kind"] == "say" and (key[0] == "office" or key == ("inbox", last["target"])
                                          or key == ("project", store.inboxes[last["target"]]["project"])):
                row["clarifications"] += 1

    def summary(kind, ident):
        key = kind, ident
        return dict(kind=kind, conversations=len(threads[key]), **counts[key])

    total = summary("office", None)
    del total["incoming"], total["outgoing"]
    try:
        total.update(office_sync.status(store))
    except (OfficeError, state.StateError, OSError):
        total.update(backup="unknown", pending_backup=None)
    total.update(pending_commit=store.pending(), known_human_checks=0, unavailable=0)
    result = [total]
    reader = Reader(store)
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
    return result
