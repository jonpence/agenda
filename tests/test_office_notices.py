"""Notification consumers pull IDs from disposable offices. No harness participates."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from agenda import cli, office_notices
from agenda import office_mail as mail
from agenda.office_notices import Notices
from agenda.office_store import OfficeError, Store


def test_office_help_distinguishes_inbox_request_and_notice_routing(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["office", "--help"])
    assert exit_info.value.code == 0
    lines = capsys.readouterr().out.splitlines()
    summaries = {}
    for name, words in {"bind": ("inbox", "subscriber"), "unbind": ("stop", "inbox"),
                        "register": ("request", "subscriber"), "pending": ("wait", "unseen"),
                        "seen": ("acknowledge", "id", "pending")}.items():
        summary, = (line.split(None, 1)[1] for line in lines if line.split()[:1] == [name])
        assert all(word in summary for word in words)
        summaries[name] = summary
    assert len(set(summaries.values())) == len(summaries)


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


def test_seen_request_never_acknowledges_a_follow_up_by_inference(board):
    notices, writer, source, target = board
    project = writer.inboxes[target]["project"]
    notices.bind(target, "reader")
    request = mail.send(writer, source, target, "T-1", "", "check")["id"]
    follow = mail.respond(writer, source, request, "", "update")["id"]
    notices.seen("reader", [request], project=project)
    later = mail.respond(writer, source, request, "", "more")["id"]
    notices.seen("reader", [request], project=project)
    assert [n["id"] for n in notices.pending("reader", project)] == [follow, later]
    notices.seen("reader", [follow, later], project=project)
    assert notices.pending("reader", project) == []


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


def test_wait_only_counts_live_assignments_in_this_project(board):
    notices, writer, source, target = board
    project = writer.inboxes[source]["project"]
    read = notices.waiter("sender", project)
    notices.bind(target, "sender")
    request = mail.send(writer, source, target, "T-1", "", "test")["id"]
    # The same subscriber has a binding and an unseen request elsewhere.
    with pytest.raises(OfficeError, match="no bound inbox"):
        read()
    notices.register(request, "sender")
    assert not read()
    question = mail.respond(writer, target, request, "", "question")["id"]
    answer = mail.respond(writer, target, request, "", "answer", final=True)["id"]
    assert [n["id"] for n in read()] == [question, answer]
    notices.seen("sender", [answer])
    assert [n["id"] for n in read()] == [question]
    notices.seen("sender", [question])
    with pytest.raises(OfficeError, match="no bound inbox"):
        read()
    assert notices.pending("sender", project) == []


def test_local_changes_alone_wake_a_wait_and_seen_notices_stay_seen(board, tmp_path):
    notices, writer, source, target = board
    project = writer.inboxes[source]["project"]
    other = Notices(writer, tmp_path)
    spare = uuid4().hex
    with writer.transaction():
        writer.add("inboxes", dict(id=spare, project=project, name="spare"))
    other.bind(spare, "agent")
    read = notices.waiter("agent", project)
    sent = mail.send(writer, source, target, "T-1", "", "outgoing")["id"]
    reply = mail.respond(writer, target, sent, "", "done", final=True)["id"]
    incoming = mail.send(writer, target, source, "T-1", "", "incoming")["id"]
    assert read() == []
    other.register(sent, "agent")
    assert [e["id"] for e in read()] == [reply]
    other.seen("agent", [reply])
    assert read() == []
    other.bind(source, "agent")
    assert [e["id"] for e in read()] == [incoming]
    other.seen("agent", [incoming])
    assert read() == []
    other.unbind(spare, "agent")
    assert read() == []
    other.bind(source, "another", replace=True)
    with pytest.raises(OfficeError, match="no bound inbox"):
        read()


def test_quiet_wait_skips_history_but_periodically_revalidates(board, monkeypatch):
    notices, writer, source, target = board
    notices.bind(target, "reader")
    project = writer.inboxes[target]["project"]
    writer._git("pack-refs", "--all")
    read = notices.waiter("reader", project)
    clock = [10]
    monkeypatch.setattr(office_notices, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))
    original = notices.store.reload
    calls = []

    def counted():
        calls.append(1)
        return original()

    monkeypatch.setattr(notices.store, "reload", counted)
    assert not read() and not read() and len(calls) == 1
    ident = mail.send(writer, source, target, "T-1", "", "new")["id"]
    assert read()[0]["id"] == ident and len(calls) == 2
    notices.seen("reader", [ident])
    assert not read()
    (writer.root / "messages" / (ident + ".json")).write_text("{}")
    clock[0] += 31
    with pytest.raises(OfficeError, match="Changed office record"):
        read()


def test_interrupted_commit_wakes_even_without_a_new_git_revision(board, monkeypatch):
    notices, writer, source, target = board
    notices.bind(target, "reader")
    read = notices.waiter("reader", writer.inboxes[target]["project"])
    assert read() == []
    git = writer._git

    def fail_commit(*args, **kwargs):
        if args[0] == "commit":
            raise OfficeError("interrupted")
        return git(*args, **kwargs)

    monkeypatch.setattr(writer, "_git", fail_commit)
    with pytest.raises(OfficeError, match="interrupted"):
        mail.send(writer, source, target, "T-1", "", "new")
    assert read()[0]["kind"] == "request"


def test_two_waiters_share_a_notice_without_holding_locks_or_acknowledging(board, tmp_path, monkeypatch):
    notices, writer, source, target = board
    notices.bind(target, "reader")
    project = writer.inboxes[target]["project"]
    both_idle = Barrier(3, timeout=10)
    published = Barrier(3, timeout=10)

    class Clock:
        def monotonic(self):
            return 0

        def sleep(self, seconds):
            both_idle.wait()
            published.wait()

    monkeypatch.setattr(cli, "time", Clock())
    second = Notices(Store(writer.root), tmp_path)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(cli._mail_wait, n.waiter("reader", project), None) for n in (notices, second)]
        both_idle.wait()
        request = mail.send(writer, source, target, "T-1", "", "review")["id"]
        published.wait()
        expected = notices.pending("reader")
        assert expected[0]["id"] == request
        assert all(f.result(timeout=10) == expected for f in futures)
    assert notices.pending("reader") == expected
