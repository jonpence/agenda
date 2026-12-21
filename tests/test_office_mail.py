"""Office conversations and legacy migration use independent, disposable repositories."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from agenda import office_mail as mail, state
from agenda.mail import Mailbox
from agenda.office_store import OfficeError, Store


@pytest.fixture
def office(tmp_path):
    store = Store(tmp_path / "office", create=True)
    with store.transaction():
        for name in ("compiler", "library", "editor"):
            project = uuid4().hex
            store.add("projects", dict(id=project, alias=name))
            store.add("inboxes", dict(id=uuid4().hex, project=project, name="main"))
    return store, *store.inboxes


def test_one_history_across_projects_and_rounds(office):
    store, sender, recipient, other = office
    root = mail.send(store, sender, recipient, "T-1", "builder", "Check", "base", "head")
    ident = root["id"]
    reader = Store(store.root)
    assert mail.inbox(reader, recipient) == mail.outbox(reader, sender) == [root]
    assert mail.inbox(reader, other) == []
    first = mail.respond(reader, recipient, ident, "reviewer", "What scope?")
    assert mail.inbox(reader, recipient) == [root]
    assert mail.activity(reader, ident, final=True) is None
    second = mail.respond(store, sender, ident, "builder", "Only parser")
    answer = mail.respond(reader, recipient, ident, "reviewer", "Approved", final=True)
    assert mail.inbox(reader, recipient) == []
    assert mail.activity(reader, ident, final=True) == answer
    assert mail.activity(reader, ident) == first
    assert mail.activity(reader, ident, first["id"]) == second
    assert mail.activity(reader, ident, second["id"]) == answer
    assert mail.activity(reader, ident, answer["id"]) is None
    for event in (first, second, answer):
        assert (event["base"], event["head"], event["card"]) == ("base", "head", "T-1")
    assert first["target"] == answer["target"] == sender
    assert second["target"] == recipient
    follow = mail.send(store, sender, other, "T-1", "builder", "Check more", thread=ident)
    reopened = Store(store.root)
    assert mail.history(reopened, first["id"]) == [root, first, second, answer, follow]
    assert mail.activity(reopened, follow["id"]) is None
    assert mail.inbox(reopened, other) == [follow]
    with pytest.raises(OfficeError, match="Cursor"):
        mail.activity(reopened, follow["id"], first["id"])


def test_rejects_invalid_source_thread_and_late_activity(office):
    store, sender, recipient, other = office
    request = mail.send(store, sender, recipient, "T-1", "", "Check")
    ident = request["id"]
    with pytest.raises(OfficeError, match="participants"):
        mail.respond(store, other, ident, "", "Question")
    with pytest.raises(OfficeError, match="recipient"):
        mail.respond(store, sender, ident, "", "Accepted", final=True)
    with pytest.raises(OfficeError, match="project"):
        mail.send(store, other, recipient, "T-1", "", "Check", thread=ident)
    with pytest.raises(OfficeError, match="card"):
        mail.send(store, sender, recipient, "T-2", "", "Check", thread=ident)
    answer = mail.respond(store, recipient, ident, "", "Done", final=True)
    with pytest.raises(OfficeError, match="answered"):
        mail.respond(store, recipient, ident, "", "Question")
    assert mail.history(Store(store.root), ident) == [request, answer]


def test_concurrent_replies_cannot_both_close_a_request(office):
    store, sender, recipient, _ = office
    request = mail.send(store, sender, recipient, "T-1", "", "Check")
    gate = Barrier(2, timeout=20)

    def answer(_):
        writer = Store(store.root)
        gate.wait()
        try:
            return mail.respond(writer, recipient, request["id"], "", "Accepted", final=True)
        except OfficeError as error:
            assert "already answered" in str(error)
            return None

    with ThreadPoolExecutor(2) as pool:
        winner, = filter(None, pool.map(answer, range(2)))
    assert mail.history(Store(store.root), request["id"]) == [request, winner]


@pytest.fixture
def original(tmp_path):
    box = Mailbox(tmp_path / "legacy", "sample")
    box.init()
    return box


def test_migration_is_repeatable_and_preserves_each_original_round(office, original):
    store, sender, _, _ = office
    project = store.inboxes[sender]["project"]
    request = original.send("T-1", "review", "builder", "Check", "base", "head")
    original.reply(request["id"], "tester", "Reviewed")
    follow = original.send("T-1", "main", "", "Again", thread=request["id"])
    before = {p: p.read_bytes() for p in original.directory.iterdir()}
    preview = mail.migrate(store, project, original, dry_run=True)
    assert preview == dict(dry_run=True, messages=3, added=3, existing=0, inboxes_added=1, pending=1)
    assert not store.messages and len(store.inboxes) == 3
    assert mail.migrate(store, project, original) == dict(preview, dry_run=False)
    assert mail.migrate(store, project, original)["added"] == 0
    assert before == {p: p.read_bytes() for p in original.directory.iterdir()}
    assert [m["id"] for m in mail.inbox(store, sender)] == [follow["id"]]
    for old in original.read():
        migrated = store.messages[old["id"]]
        assert all(old[k] == migrated[k] for k in ("id", "time", "thread", "base", "head", "body", "who", "card"))
        assert old["reply_to"] == migrated["request"]
        if old["to"]:
            assert store.inboxes[migrated["target"]]["name"] == old["to"]
    original.reply(follow["id"], "", "Reviewed again")
    assert mail.migrate(store, project, original)["added"] == 1
    assert not mail.inbox(store, sender)


def test_migration_detects_conflicting_answers_without_partial_import(office, original):
    store, sender, _, _ = office
    project = store.inboxes[sender]["project"]
    request = original.send("T-1", "main", "", "Check")
    mail.migrate(store, project, original)
    mail.respond(store, sender, request["id"], "", "Approved", final=True)
    original.reply(request["id"], "", "Declined")
    original.send("T-2", "review", "", "More")
    for preview in (True, False):
        with pytest.raises(OfficeError):
            mail.migrate(store, project, original, dry_run=preview)
    restored = Store(store.root)
    assert len(restored.messages) == 2 and len(restored.inboxes) == 3


def test_migration_rechecks_source_on_retry_even_if_cached(office, original):
    store, sender, _, _ = office
    project = store.inboxes[sender]["project"]
    original.send("T-1", "main", "", "Check")
    original.read()
    next(original.directory.glob("request-*.json")).write_text("{")
    with pytest.raises(OfficeError, match="original mailbox"):
        mail.migrate(store, project, original)
    assert not Store(store.root).messages


def test_interrupted_import_retries_from_journal_without_duplicates(office, original, monkeypatch):
    store, sender, _, _ = office
    project = store.inboxes[sender]["project"]
    root = original.send("T-1", "review", "", "Check")
    reply = original.reply(root["id"], "", "Done")
    publish = state.publish

    def interrupt(path, writer):
        if path.parent.name == "messages":
            raise OSError("simulated interruption")
        return publish(path, writer)

    with monkeypatch.context() as patch:
        patch.setattr(state, "publish", interrupt)
        with pytest.raises(OfficeError):
            mail.migrate(store, project, original)
    resumed = Store(store.root)
    assert resumed.pending()
    mail.migrate(resumed, project, original)
    assert not resumed.pending()
    assert set(resumed.messages) == {root["id"], reply["id"]}


def test_simultaneous_requests_from_different_projects_keep_card_context(office):
    store, compiler, library, editor = office
    gate = Barrier(2, timeout=20)

    def send(source):
        writer = Store(store.root)
        gate.wait()
        return mail.send(writer, source, library, "T-1", "builder", "Check release")

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(send, [compiler, editor])
    answer = mail.respond(store, library, second["id"], "", "Done", final=True)
    assert answer["target"] == editor
    assert mail.inbox(store, library) == [first]
    assert mail.activity(store, first["id"]) is None
    assert mail.activity(store, second["id"]) == answer


def test_migration_rejects_unsupported_inbox_before_publishing(office, original):
    store, sender, _, _ = office
    project = store.inboxes[sender]["project"]
    original.send("T-1", "two words", "", "Check")
    for dry_run in (True, False):
        with pytest.raises(OfficeError, match="inbox"):
            mail.migrate(store, project, original, dry_run=dry_run)
    assert not Store(store.root).messages
