"""Explicit office mail commands. Leave the standalone mailbox entirely untouched."""
from . import office_mail
from .office_cards import Correspondence, associate
from .office_store import OfficeError


def _participant(office, message):
    return any(office.store.inboxes[message[key]]["project"] == office.project for key in ("source", "target"))


def visible_messages(office):
    return (m for m in office.store.messages.values() if _participant(office, m))


def _visible(office, ident):
    message = office.store.messages.get(ident)
    if not message or not _participant(office, message):
        raise OfficeError("No such message for this project")
    return message


def message(office, ident):
    """Check a single message without walking unrelated rounds in the same thread."""
    return describe(office, _visible(office, ident))


def _card(office, message):
    request = office.store.messages[message["request"]] if message["request"] else message
    project = office.store.inboxes[request["source"]]["project"]
    return f"{office.alias(project)}:{message['card']}"


def _filter(office, card):
    return card if ":" in card else f"{office.alias(office.project)}:{card}"


def describe(office, message):
    return dict(message, card=_card(office, message),
                source_id=message["source"], target_id=message["target"],
                source=office.label(message["source"]), target=office.label(message["target"]))


def threads(office, card=None):
    records = office.store.messages
    wanted = _filter(office, card) if card is not None else None
    return [dict(records[row["id"]], body=records[row["id"]]["body"].splitlines()[0], answer=row["answer"],
                 associated=row["associated"])
            for row in Correspondence(office).for_card(wanted)]


def thread(office, ident):
    _visible(office, ident)
    return [m for m in office_mail.history(office.store, ident) if _participant(office, m)]


def _list(a, office, cli):
    incoming = a.action == "inbox"
    waiting = incoming and a.wait
    if incoming and not waiting and a.timeout is not None:
        raise OfficeError("mail inbox --timeout requires --wait")
    select = office_mail.inbox if incoming else office_mail.outbox
    skip = set(a.skip) if incoming else set()
    wanted = _filter(office, a.card) if a.card else None
    first = True

    def read():
        nonlocal first
        if not first:
            office.store.reload()
        if a.address:
            boxes = [office.local(a.address)]
        else:
            boxes = [b["id"] for b in office.store.inboxes.values() if b["project"] == office.project]
        matching = {row["id"] for row in Correspondence(office).for_card(wanted)} if wanted else None
        rows = [m for box in sorted(boxes, key=office.label) for m in select(office.store, box)
                if matching is None or m["id"] in matching]
        if first and skip - {m["id"] for m in rows}:
            raise OfficeError("--skip must name a pending request matching the inbox and card filters")
        first = False
        return [m for m in rows if m["id"] not in skip]

    return cli._mail_wait(read, a.timeout) if waiting else read()


def _post(a, B, office, cli):
    sender = office.local(a.sender)
    who = cli._who(a)
    if who:
        cli._mail_name(who)
    body = cli._literal_body(a)
    if not body.strip():
        raise OfficeError("mail needs a nonempty message")
    if a.action != "send":
        _visible(office, a.id)
        return office_mail.respond(office.store, sender, a.id, who, body, final=a.action == "reply")
    if not a.thread:
        cli._ids_exist(B, [a.card])
    if (a.base is None) != (a.head is None):
        raise OfficeError("give both --base and --head, or neither")
    base = head = ""
    if a.head is not None:
        base, head = cli._mail_commit(B, a.base), cli._mail_commit(B, a.head)
    return office_mail.send(office.store, sender, office.address(a.to), a.card, who, body, base, head, a.thread)


def _print(cli, message):
    heading = f"{message['card']}  {message['kind']} {message['id']}  {message['source']} -> {message['target']}"
    if "superseded_by" in message:
        heading += f"  SUPERSEDED by {message['superseded_by']}"
    if message["who"]:
        heading += f"  by {message['who']}"
    print("## " + heading if cli.FMT == "markdown" else cli.P(heading, "bold"))
    print(f"{message['time']}  thread {message['thread']}")
    if message["request"]:
        print(f"request {message['request']}")
    if message["head"]:
        print(f"{message['base']}..{message['head']}")
    if message.get("associated"):
        print("Associated cards: " + ", ".join(message["associated"]))
    if "answer" in message:
        print(f"answered by {message['answer']}" if message["answer"] else "waiting for an answer")
    print()
    print(cli.P.body(message["body"]))


def run(a, B, office):
    from . import cli

    if a.action == "associate":
        result = associate(a, B, office)
        if cli.FMT == "json":
            return cli.print_json(result)
        print("  ".join(f"{k}={v}" for k, v in result.items()))
        return 0
    if a.action in ("send", "say", "reply"):
        from .office_sync import automatic
        result = _post(a, B, office, cli)
        automatic(office.store)
    elif a.action in ("inbox", "outbox"):
        result = _list(a, office, cli)
    elif a.action == "wait":
        if a.after and not a.activity:
            raise OfficeError("--after requires --activity")
        _visible(office, a.id)

        def read():
            office.store.reload()
            return office_mail.activity(office.store, a.id, after=a.after, final=not a.activity)

        result = cli._mail_wait(read, a.timeout)
    elif a.action == "threads":
        result = threads(office, a.card)
    elif a.action == "thread":
        result = thread(office, a.id)
    else:
        raise OfficeError("Unsupported office mail command")

    if not result and (a.action == "wait" or (a.action == "inbox" and a.wait)):
        if cli.FMT == "json":
            cli.print_json(result)
        return 1
    many = isinstance(result, list)
    rows = [describe(office, m) for m in (result if many else [result])]
    if cli.FMT == "json":
        cli.print_json(rows if many else rows[0])
    elif not rows:
        print("no matching mail")
    else:
        for i, row in enumerate(rows):
            if i:
                print()
            _print(cli, row)
    return 0
