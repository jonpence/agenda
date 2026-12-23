"""Exercise the public mail commands, including linked worktrees with unrelated Agenda homes."""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agenda import cli


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main",
                           "-c", "core.autocrlf=false", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def backlog(tmp_path, capsys):
    root = tmp_path / "repo"
    d = str(root / "todo")
    assert cli.main(["init", "--dir", d, "--name", "Test", "--kind", "T=work"]) == 0
    for title in ("first", "second"):
        assert cli.main(["new", "--dir", d, "T", title]) == 0
    capsys.readouterr()
    return root / "todo"


@pytest.fixture
def mail(backlog, capsys):
    def run(*args, rc=0, d=backlog):
        code = cli.main(["mail", *args, "--dir", str(d), "--format", "json"])
        out, err = capsys.readouterr()
        assert code == rc, (out, err)
        if code == 2:
            assert not out
            return err
        return json.loads(out)
    return run


def test_only_init_creates_and_non_git_obeys_host_state_dir(mail, tmp_path, monkeypatch):
    class Local(cli.Host):
        def state_dir(self):
            return str(tmp_path / "custom")

    monkeypatch.setattr(cli, "HOST", Local())
    assert "manifest" in mail("where", rc=2)
    assert "manifest" in mail("inbox", "main", "--wait", "--timeout", "0", rc=2)
    assert not (tmp_path / "custom").exists()
    address = mail("init")
    assert address == mail("init") == mail("where")
    assert Path(address["path"]).is_relative_to(tmp_path / "custom")
    assert "Git" in mail("send", "T-1", "--to", "main", "--body", "hi", "--base", "HEAD", "--head", "HEAD", rc=2)


def test_return_address_is_the_request_and_replies_are_final(mail, monkeypatch, backlog):
    mail("init")
    card = backlog / "T-1.md"
    before = card.read_bytes()
    first = mail("send", "T-1", "--to", "main", "--body", "Review me")
    assert first["thread"] == first["id"] and not first["who"]
    monkeypatch.setenv("AGENDA_WHO", "Another builder")
    other = mail("send", "T-1", "--to", "main", "--body", "Another question")
    assert other["who"] == "Another builder"
    assert mail("inbox", "other") == []
    assert mail("inbox", "main", "--card", "T-2", "--wait", "--timeout", "0", rc=1) == []
    assert {m["id"] for m in mail("inbox", "main", "--wait")} == {first["id"], other["id"]}
    monkeypatch.setattr(sys, "stdin", io.StringIO("\ufeffRésumé\r\n\r\n第二行"))
    answer = mail("reply", first["id"], "--who", "reviewer", "--body", "-")
    assert answer["who"] == "reviewer" and answer["body"] == "Résumé\n\n第二行"
    assert mail("inbox", "main") == [other]
    assert mail("wait", first["id"]) == mail("wait", first["id"], "--timeout", "0") == answer
    assert mail("wait", other["id"], "--timeout", "0", rc=1) is None
    assert "already answered" in mail("reply", first["id"], "--body", "overwrite", rc=2)
    assert "no such" in mail("reply", answer["id"], "--body", "third", rc=2)
    assert card.read_bytes() == before


def test_lost_ids_and_two_rounds_when_timestamps_are_equal(mail, monkeypatch):
    from agenda import mail as store

    class Frozen(store.datetime):
        @classmethod
        def now(cls, tz):
            return cls(2026, 1, 1, tzinfo=tz)

    monkeypatch.setattr(store, "datetime", Frozen)
    mail("init")
    mail("send", "T-1", "--to", "main", "--body", "First\nMore text")
    # The sender died before reading stdout. The reviewer can leave an answer before the sender comes back.
    first, = mail("inbox", "main")
    answer = mail("reply", first["id"], "--body", "Changes requested")
    summary, = mail("threads", "T-1")
    assert summary["id"] == first["id"] and summary["answer"] == answer["id"]
    assert mail("threads", "T-2") == []
    second = mail("send", "T-1", "--thread", summary["thread"], "--to", "main", "--body", "Recheck")
    assert mail("wait", second["id"], "--timeout", "0", rc=1) is None
    assert mail("inbox", "main") == [second]
    final = mail("reply", second["id"], "--body", "Approved")
    assert mail("wait", second["id"]) == final
    assert mail("thread", final["id"]) == [first, answer, second, final]
    assert len(mail("threads", "T-1")) == 2
    assert "root" in mail("send", "T-2", "--to", "main", "--thread", first["id"], "--body", "wrong", rc=2)


def test_bad_inputs_do_not_create_messages(mail):
    mail("init")
    for args in (("T-3", "--to", "main", "--body", "hi"), ("T-1", "--to", " ", "--body", "hi"),
                 ("T-1", "--to", "main", "--body", "  "), ("T-1", "--to", "main", "--body", "hi", "--head", "x")):
        assert mail("send", *args, rc=2)
    assert "no such" in mail("wait", "../unknown", rc=2)
    assert "no such" in mail("thread", "unknown", rc=2)
    assert mail("inbox", "main") == []


def test_wait_checks_the_deadline_and_can_wait_hours(monkeypatch):
    class Clock:
        now = 0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = Clock()
    monkeypatch.setattr(cli, "time", clock)
    assert cli._mail_wait(lambda: clock.now >= 1, 1)
    assert not cli._mail_wait(lambda: False, 2)
    assert clock.now == 3
    assert cli._mail_wait(lambda: clock.now >= 7200, None)
    assert clock.now == 7200


def test_git_identity_is_per_backlog_and_git_errors_never_fall_back(mail, backlog, monkeypatch):
    git(backlog.parent, "init")
    nested = backlog.parent / "another" / "todo"
    nested.mkdir(parents=True)
    (nested / "todo.toml").write_bytes((backlog / "todo.toml").read_bytes())
    first = mail("init")
    assert Path(first["path"]).is_relative_to(backlog.parent / ".git")
    assert first["id"] != mail("init", d=nested)["id"]
    monkeypatch.setattr(cli, "_git", lambda *args: None)
    assert "common Git" in mail("init", rc=2)


def test_real_waiters_in_linked_worktrees_use_one_mailbox_and_pin_revisions(mail, backlog, tmp_path):
    repo = backlog.parent
    git(repo, "init")
    git(repo, "add", "todo/todo.toml")
    git(repo, "commit", "-m", "before cards")
    linked = tmp_path / "other"
    git(repo, "worktree", "add", "-b", "review", str(linked))
    git(repo, "add", "todo")
    git(repo, "commit", "-m", "cards")
    head = git(repo, "rev-parse", "HEAD")
    assert not (linked / "todo" / "T-1.md").exists()
    here = mail("init")
    assert "commit" in mail("send", "T-1", "--to", "main", "--base", "missing", "--head", "HEAD", "--body", "x", rc=2)

    def start(directory, *args):
        # Use this checkout's code even when another version of Agenda is installed.
        env = dict(os.environ, PYTHONPATH=str(Path(cli.__file__).resolve().parents[1]),
                   AGENDA_HOME=str(directory / "different-home"), PYTHONUTF8="1")
        return subprocess.Popen([sys.executable, "-m", "agenda", "mail", *args, "--format", "json"],
                                cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf8")

    def receive(process):
        try:
            out, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert process.returncode == 0, err
        return json.loads(out)

    assert receive(start(linked, "where")) == here
    inbox = start(linked, "inbox", "main", "--wait", "--timeout", "10")
    sent = mail("send", "T-1", "--to", "main", "--base", "HEAD~", "--head", "HEAD", "--body", "review")
    assert receive(inbox) == [sent]
    assert sent["base"] == git(linked, "rev-parse", "HEAD")
    git(repo, "commit", "--allow-empty", "-m", "branch moved")
    waiter = start(repo, "wait", sent["id"], "--timeout", "10")
    reply = receive(start(linked, "reply", sent["id"], "--body", "looks good"))
    assert receive(waiter) == reply
    link = f"agenda:message/local/{here['id']}/{reply['id']}"
    assert receive(start(linked, "thread", link)) == [sent, reply]
    for invalid in (link + "/extra", link[:-1], link + " " + link, link.replace("/local/", "/office/"),
                    link.replace(here["id"], "0" * 32), link + "\n--office studio"):
        error = mail("thread", invalid, rc=2)
        assert "no such" in error and invalid not in error
    assert reply["head"] == sent["head"] == head
    assert mail("thread", sent["id"], d=linked / "todo") == [sent, reply]
    assert git(repo, "status", "--porcelain") == git(linked, "status", "--porcelain") == ""


def test_interrupt_then_poll_again_without_reading_unrelated_history(mail, backlog, monkeypatch):
    from agenda import mail as store

    mail("init")
    request = mail("send", "T-1", "--to", "main", "--body", "Please review")
    other = mail("send", "T-2", "--to", "main", "--body", "Something else")

    def stop(seconds):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(cli.time, "sleep", stop)
        assert cli.main(["mail", "wait", request["id"], "--dir", str(backlog)]) == 130
    assert mail("inbox", "main", "--card", "T-1") == [request]
    mail("reply", other["id"], "--body", "unrelated")
    expected = mail("reply", request["id"], "--body", "answer")
    read = store._load

    def only_this_request(path):
        assert other["id"] not in path.name
        return read(path)

    monkeypatch.setattr(store, "_load", only_this_request)
    assert mail("wait", request["id"]) == expected


def test_wait_does_not_miss_an_answer_published_at_the_deadline(mail, monkeypatch):
    from agenda.mail import Mailbox

    info = mail("init")
    request = mail("send", "T-1", "--to", "main", "--body", "review")
    other = Mailbox(info["path"], info["key"])
    ticks = iter([0, 0, 1, 1])

    class Clock:
        def monotonic(self):
            return next(ticks)

        def sleep(self, seconds):
            assert seconds == 1
            other.reply(request["id"], "reviewer", "Passed")

    monkeypatch.setattr(cli, "time", Clock())
    result = mail("wait", request["id"], "--timeout", "1")
    assert result["body"] == "Passed"


def test_mail_plain_and_markdown_views(backlog, mail, capsys):
    mail("init")
    sent = mail("send", "T-1", "--to", "main", "--body", "Review")
    reply = mail("reply", sent["id"], "--body", "Looks good", "--who", "reviewer")
    sections = []
    for args in (["thread", sent["id"]], ["threads", "T-1"], ["wait", sent["id"], "--format", "markdown"]):
        assert cli.main(["mail", *args, "--dir", str(backlog)]) == 0
        out = capsys.readouterr().out
        for name, message in (("request", sent), ("reply", reply)):
            out = out.replace(message["id"], f"<{name}>").replace(message["time"], "<time>")
        sections.append(out)
    view = "\n".join(sections)
    path = Path(__file__).parent / "golden" / "mail.txt"
    if os.environ.get("AGENDA_UPDATE_GOLDEN"):
        path.write_text(view, encoding="utf-8", newline="\n")
    assert view == path.read_text(encoding="utf-8")


def test_file_input_is_explicit_and_a_bad_path_never_spends_the_answer(mail, tmp_path):
    mail("init")
    path = tmp_path / "review.md"
    path.write_text("file contents", encoding="utf-8")
    request = mail("send", "T-1", "--to", "main", "--body", str(path))
    assert request["body"] == str(path)
    missing = str(tmp_path / "typo.md")
    assert "--body-file" in mail("reply", request["id"], "--body-file", missing, rc=2)
    for content in (b"\xff", b"  "):
        path.write_bytes(content)
        assert mail("reply", request["id"], "--body-file", str(path), rc=2)
    assert mail("inbox", "main") == [request]
    path.write_bytes(b"\xef\xbb\xbfFirst\r\nSecond\r\n")
    mail("reply", request["id"], "--body-file", str(path))
    assert mail("wait", request["id"])["body"] == "First\nSecond"


def test_skip_is_local_to_one_watch_and_bare_inbox_finds_misaddressed_mail(mail):
    mail("init")
    stray = mail("send", "T-1", "--to", "mian", "--body", "typo")
    first = mail("send", "T-1", "--to", "main", "--body", "parked")
    second = mail("send", "T-2", "--to", "main", "--body", "also parked")
    skip = ["--skip", first["id"], "--skip", second["id"]]
    assert mail("inbox", "--wait", "main", *skip, "--timeout", "0", rc=1) == []
    new = mail("send", "T-1", "--to", "main", "--body", "ready")
    assert mail("inbox", "main", "--wait", *skip, "--timeout", "0") == [new]
    pending = mail("inbox")
    assert pending[-1] == stray
    assert {m["id"] for m in pending[:-1]} == {first["id"], second["id"], new["id"]}
    assert "--wait" in mail("inbox", "main", "--timeout", "2", rc=2)


def test_skip_requires_a_pending_request_in_the_selected_inbox(mail):
    mail("init")
    parked = mail("send", "T-1", "--to", "main", "--body", "parked")
    elsewhere = mail("send", "T-1", "--to", "other", "--body", "elsewhere")
    closed = mail("send", "T-1", "--to", "main", "--body", "answered")
    answer = mail("reply", closed["id"], "--body", "done")
    for invalid in ("typo", "0" * 32, elsewhere["id"], closed["id"], answer["id"]):
        error = mail("inbox", "main", "--skip", invalid, "--wait", "--timeout", "0", rc=2)
        assert "--skip" in error and invalid in error
    assert "--skip" in mail("inbox", "main", "--card", "T-2", "--skip", parked["id"], rc=2)
    assert "mistake" in mail("inbox", "main", "--skip", parked["id"], "--skip", "mistake", rc=2)
    assert mail("inbox", "main") == [parked]


def test_answering_a_parked_request_does_not_interrupt_a_running_watch(mail, monkeypatch):
    from agenda.mail import Mailbox

    info = mail("init")
    other = Mailbox(info["path"], info["key"])
    parked = mail("send", "T-1", "--to", "main", "--body", "parked")

    class Clock:
        now = 0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds
            if self.now == 1:
                other.reply(parked["id"], "", "done")
            elif self.now == 2:
                other.send("T-1", "main", "", "new")

    monkeypatch.setattr(cli, "time", Clock())
    received, = mail("inbox", "main", "--skip", parked["id"], "--wait", "--timeout", "3")
    assert received["body"] == "new"


def test_short_read_lock_is_retried_but_a_persistent_error_ends_the_watch(mail, monkeypatch):
    from agenda import mail as store

    mail("init")
    request = mail("send", "T-1", "--to", "main", "--body", "ready")
    read = store._load
    attempts = 0
    persistent = False

    def locked(path):
        nonlocal attempts
        attempts += 1
        if attempts == 1 or persistent:
            raise PermissionError("locked")
        return read(path)

    monkeypatch.setattr(store, "_load", locked)
    assert mail("inbox", "main", "--wait", "--timeout", "3") == [request]
    persistent = True
    assert "locked" in mail("inbox", "main", "--wait", rc=2)
