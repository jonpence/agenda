"""Notification consumers pull IDs from disposable offices. No harness participates."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from agenda import office_mail as mail
from agenda.office_notices import Notices
from agenda.office_store import OfficeError, Store


@pytest.fixture
def board(tmp_path):
    store = Store(tmp_path / "office", create=True)
    with store.transaction():
        for alias in ("compiler", "library"):
            project = uuid4().hex
            store.add("projects", dict(id=project, alias=alias))
            store.add("inboxes", dict(id=uuid4().hex, project=project, name="main"))
    return Notices(Store(store.root), tmp_path), store, *store.inboxes


def test_separate_senders_reverse_answers_and_scoped_acknowledgment(board, tmp_path):
    notices, writer, source, target = board
    notices.bind(source, "default")
    notices.bind(target, "reviewer")
    first = mail.send(writer, source, target, "T-1", "same", "one")["id"]
    second = mail.send(writer, source, target, "T-1", "same", "two")["id"]
    notices.register(first, "first")
    notices.register(second, "second")
    incoming = notices.pending("reviewer")
    assert {m["id"] for m in incoming} == {first, second}
    assert all(m["kind"] == "request" and m["id"] == m["request"] for m in incoming)
    two = mail.respond(writer, target, second, "", "two", final=True)["id"]
    one = mail.respond(writer, target, first, "", "one", final=True)["id"]
    assert notices.pending("reviewer") == notices.pending("default") == []
    assert notices.pending("second") == [dict(id=two, request=second, kind="reply")]
    with pytest.raises(OfficeError):
        notices.seen("first", [one, two])
    assert notices.pending("first") == [dict(id=one, request=first, kind="reply")]
    notices.seen("first", [one])
    notices.seen("first", [one])
    restarted = Notices(Store(writer.root), tmp_path)
    assert restarted.pending("first") == []
    assert restarted.pending("second") == notices.pending("second")
    assert mail.activity(writer, first)["body"] == "one"
    assert mail.inbox(writer, target) == []


def test_late_registration_reroutes_unhandled_activity_one_round_only(board):
    notices, writer, source, target = board
    first = mail.send(writer, source, target, "T-1", "", "request")["id"]
    question = mail.respond(writer, target, first, "", "question")["id"]
    follow = mail.respond(writer, source, first, "", "clarification")["id"]
    answer = mail.respond(writer, target, first, "", "answer", final=True)["id"]
    second = mail.send(writer, source, target, "T-1", "", "next round", thread=first)["id"]
    last = mail.respond(writer, target, second, "", "done", final=True)["id"]
    notices.bind(source, "default")
    notices.bind(target, "reviewer")
    assert {m["id"] for m in notices.pending("default")} == {question, answer, last}
    assert notices.pending("reviewer") == [dict(id=follow, request=first, kind="say")]
    notices.seen("default", [last])
    notices.register(second, "second")
    assert notices.pending("second") == []
    notices.register(first, "first")
    notices.register(first, "first")
    with pytest.raises(OfficeError):
        notices.register(first, "other")
    with pytest.raises(OfficeError):
        notices.register(answer, "first")
    assert notices.pending("default") == []
    assert notices.pending("first") == [dict(id=question, request=first, kind="say"),
                                         dict(id=answer, request=first, kind="reply")]


def test_unattended_inbox_and_explicit_handover(board):
    notices, writer, source, target = board
    request = mail.send(writer, source, target, "T-1", "", "message")["id"]
    assert notices.pending("prior") == []
    notices.bind(target, "prior")
    expected = notices.pending("prior")
    with pytest.raises(OfficeError):
        notices.bind(target, "new")
    with pytest.raises(OfficeError):
        notices.unbind(target, "new")
    notices.unbind(target, "prior")
    assert notices.pending("prior") == []
    notices.bind(target, "prior")
    notices.bind(target, "new", replace=True)
    assert notices.pending("new") == expected and len(expected) == 1
    with pytest.raises(OfficeError):
        notices.seen("prior", [request])
    notices.seen("new", [request])
    notices.bind(target, "prior", replace=True)
    assert notices.pending("prior") == []
    assert mail.inbox(writer, target)[0]["id"] == request


def test_concurrent_claims_and_local_state_are_isolated(board, tmp_path):
    notices, writer, source, target = board
    other = Notices(Store(writer.root), tmp_path)
    isolated = Notices(Store(tmp_path / "another", create=True), tmp_path)
    before = writer._git("rev-parse", "HEAD")
    with pytest.raises(OfficeError):
        Notices(writer, writer.root)
    with pytest.raises(OfficeError):
        notices.bind(target, "invalid name")

    def claim(poller, name):
        try:
            poller.bind(source, name)
            return True
        except OfficeError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(claim, (notices, other), ("one", "two"))) == 1
    assert notices.path != isolated.path
    assert writer._git("rev-parse", "HEAD") == before
    assert not writer._git("status", "--porcelain")
