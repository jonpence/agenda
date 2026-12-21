"""One conversation, viewed from either inbox. The caller refreshes the store between polls."""
from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import uuid4

from .mail import Mailbox, MailError
from .office_store import OfficeError, validate


def _request(store, ident):
    message = store.messages.get(ident)
    if not message or message["kind"] != "request":
        raise OfficeError("Expected a request ID")
    return message


def _order(message):
    return datetime.fromisoformat(message["time"]), message["id"]


def _chain(start, successors):
    """A validated chain has one head and no forks. Clocks cannot reorder its messages."""
    while start:
        yield start
        start = successors.get(start["id"])


def _round(store, request):
    events = {m["previous"]: m for m in store.messages.values() if m["request"] == request and m["id"] not in store.resolutions}
    return list(_chain(_request(store, request), events))


def send(store, source, target, card, who, body, base="", head="", thread=""):
    with store.transaction():
        if source not in store.inboxes or target not in store.inboxes:
            raise OfficeError("Unknown source or target inbox")
        if thread:
            root = _request(store, thread)
            owner = store.inboxes[root["source"]]["project"]
            if root["thread"] != thread or root["card"] != card or owner != store.inboxes[source]["project"]:
                raise OfficeError("Expected the root request for this project and card")
        ident = uuid4().hex
        message = dict(id=ident, thread=thread or ident, request="", previous="", kind="request",
                       source=source, target=target, card=card, who=who, body=body, base=base, head=head,
                       time=datetime.now(UTC).isoformat())
        store.add("messages", message)
    return message


def respond(store, source, request, who, body, final=False):
    with store.transaction():
        records = _round(store, request)
        question, last = records[0], records[-1]
        if source not in (question["source"], question["target"]):
            raise OfficeError("Only participants can respond")
        if final and source != question["target"]:
            raise OfficeError("Only the recipient can give the final answer")
        if last["kind"] == "reply":
            raise OfficeError("Request already answered")
        target = question["source"] if source == question["target"] else question["target"]
        message = dict(question, id=uuid4().hex, request=request, previous=last["id"],
                       kind="reply" if final else "say", source=source, target=target,
                       who=who, body=body, time=datetime.now(UTC).isoformat())
        store.add("messages", message)
    return message


def pending_rounds(store):
    """Yield each unanswered request and its latest message in causal order within that round."""
    followed = {m["previous"] for m in store.messages.values() if m["previous"]}
    for ident, last in store.messages.items():
        if ident not in followed and last["kind"] != "reply":
            yield (last if last["kind"] == "request" else store.messages[last["request"]]), last


def inbox(store, target):
    if target not in store.inboxes:
        raise OfficeError("Unknown inbox")
    answered = {m["request"] for m in store.messages.values() if m["kind"] == "reply"}
    return sorted((m for m in store.messages.values() if m["kind"] == "request"
                   and m["target"] == target and m["id"] not in answered), key=_order)


def outbox(store, source):
    if source not in store.inboxes:
        raise OfficeError("Unknown inbox")
    return sorted((m for m in store.messages.values() if m["kind"] == "request" and m["source"] == source),
                  key=_order)


def history(store, ident):
    if ident not in store.messages:
        raise OfficeError("Unknown message")
    thread = store.messages[ident]["thread"]
    records = [m for m in store.messages.values() if m["thread"] == thread]
    successors = {m["previous"]: m for m in records if m["previous"] and m["id"] not in store.resolutions}
    requests = sorted((m for m in records if m["kind"] == "request"), key=lambda m: (m["id"] != thread, _order(m)))
    result = []
    for request in requests:
        result.extend(_chain(request, successors))
        for ident, decision in sorted(store.resolutions.items()):
            reply = store.messages[ident]
            if reply["request"] == request["id"]:
                result.append(dict(reply, superseded_by=decision["accepted"]))
    return result


def activity(store, request, after="", final=False):
    """Use a message ID in this round as a durable cursor. Repeat a poll without consuming anything."""
    records = _round(store, request)
    for index, message in enumerate(records):
        if message["id"] == (after or request):
            return next((m for m in records[index + 1:] if not final or m["kind"] == "reply"), None)
    raise OfficeError("Cursor must belong to the requested round")


def _snapshot(box):
    # Bypass a long-lived reader's cache to verify every source file, including old answers.
    try:
        reader = Mailbox(box.directory, box.key)
        if box.identity() != reader.identity():
            raise OfficeError("Mailbox changed during migration")
        return {m["id"]: m for m in reader.read()}
    except MailError:
        raise OfficeError("Cannot verify the original mailbox") from None


def _convert(store, project, original):
    if project not in store.projects:
        raise OfficeError("Unknown project")
    # Old messages have an author credit but no originating inbox. Keep that credit
    # exactly as written and use this project's main inbox as the return address.
    names = {m["to"] for m in original.values() if not m["reply_to"]} | {"main"}
    local = {b["name"]: b for b in store.inboxes.values() if b["project"] == project}
    additions = {}
    for name in sorted(names - local.keys()):
        ident = uuid4().hex
        additions[ident] = local[name] = dict(id=ident, project=project, name=name)
    records = {}
    for ident, old in original.items():
        record = old.copy()
        request = record.pop("reply_to")
        record.pop("to")
        sender = local["main"]["id"]
        recipient = local[original[request or ident]["to"]]["id"]
        records[ident] = dict(record, request=request, previous=request, kind="reply" if request else "request",
                              source=recipient if request else sender, target=sender if request else recipient)
        if ident in store.messages and store.messages[ident] != records[ident]:
            raise OfficeError("Message ID conflicts with existing correspondence")
    validate(store.projects, store.inboxes | additions, store.messages | records, store.resolutions,
             store.links, store.removals)
    return additions, records


def migrate(store, project, box, dry_run=False):
    """Copy a stationary mailbox. Never mutate the source or implicitly switch a listener."""
    if dry_run:
        store.reload()
    with nullcontext() if dry_run else store.transaction():
        original = _snapshot(box)
        additions, records = _convert(store, project, original)
        new = records.keys() - store.messages.keys()
        replies = sum(bool(m["reply_to"]) for m in original.values())
        if not dry_run:
            for item in additions.values():
                store.add("inboxes", item)
            for ident in sorted(new):
                store.add("messages", records[ident])
            if _snapshot(box) != original:
                raise OfficeError("Mailbox changed during migration. Pause writers and retry")
    if not dry_run:
        store.reload()
        if any(store.messages.get(k) != v for k, v in records.items()):
            raise OfficeError("Destination verification failed. Keep the original mailbox")
        if _snapshot(box) != original:
            raise OfficeError("Mailbox changed after import. Pause writers and repeat migration")
    return dict(dry_run=dry_run, messages=len(records), added=len(new), existing=len(records) - len(new),
                inboxes_added=len(additions), pending=len(records) - 2 * replies)
