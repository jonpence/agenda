"""Walkthrough and local recovery checks for the optional post office."""
import json
import os
import shlex
from pathlib import Path
import subprocess

import pytest

from agenda import cli, office


@pytest.fixture
def run(organization, capsys):
    def invoke(*args, at="compiler", rc=0):
        code = cli.main([*args, "--dir", str(organization[at] / "todo"), "--format", "json"])
        out, err = capsys.readouterr()
        assert code == rc, (out, err)
        return json.loads(out) if rc == 0 else err

    invoke("office", "init", "studio")
    return invoke


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def test_identity_and_restart(run):
    first = run("office", "init", "studio")
    second = run("office", "init", "other")
    assert first["id"] != second["id"]
    assert run("office", "list") == [second, first]
    run("office", "init", "../invalid", rc=2)
    home = office.home()
    (home / "studio").rename(home / "moved")
    run("office", "init", "studio", rc=2)
    (home / "other").rename(home / "studio")
    run("office", "status", "studio", rc=2)


def test_join_discover_and_leave_are_local(run, organization, tmp_path):
    compiler = organization["compiler"]
    project = run("office", "join", "studio", "--as", "compiler")
    assert run("office", "join", "studio", "--as", "compiler") == project
    run("office", "join", "studio", "--as", "other", rc=2)
    run("office", "join", "studio", "--as", "compiler", at="library", rc=2)
    boxes = run("office", "inbox", "studio", "add", "review")
    assert [b["address"] for b in boxes] == ["compiler:main", "compiler:review"]
    linked = organization["linked"] = tmp_path / "linked"
    git(compiler, "worktree", "add", "-b", "linked", str(linked))
    assert run("office", "inbox", "studio", "list", at="linked") == boxes
    git(compiler, "worktree", "remove", str(linked))
    assert git(compiler, "status", "--porcelain") == ""
    moved = tmp_path / "moved"
    compiler.rename(moved)
    organization["compiler"] = moved
    run("office", "inbox", "studio", "list", rc=2)
    assert run("office", "discover", "studio", str(tmp_path)) == [{"project": "compiler", "status": "connected"}]
    assert run("office", "inbox", "studio", "list") == boxes
    run("office", "leave", "studio")
    run("office", "inbox", "studio", "list", rc=2)
    assert run("office", "join", "studio", "--as", "compiler") == project
    assert run("office", "inbox", "studio", "list") == boxes
    assert git(moved, "status", "--porcelain") == ""
    records = office.home() / "studio"
    for name in git(records, "ls-files").splitlines():
        assert str(tmp_path) not in (records / name).read_text()


def test_import_requires_explicit_action_and_preserves_original(run):
    run("mail", "init")
    old = run("mail", "send", "T-1", "--to", "review", "--body", "Check")
    run("office", "join", "studio", "--as", "compiler")
    assert run("mail", "inbox", "--office", "studio") == []
    assert run("office", "migrate", "studio", "--dry-run")["added"] == 1
    assert run("mail", "inbox", "--office", "studio") == []
    assert run("office", "migrate", "studio")["added"] == 1
    assert run("office", "migrate", "studio")["added"] == 0
    assert run("mail", "inbox", "review", "--office", "studio")[0]["id"] == old["id"]
    assert run("mail", "inbox", "review") == [old]
    run("mail", "say", old["id"], "--body", "hello", rc=2)


def test_two_project_notifications_and_late_registration(run):
    for alias in ("compiler", "library"):
        run("office", "join", "studio", "--as", alias, at=alias)
    run("office", "bind", "studio", "main", "--subscriber", "lead", at="library")
    run("office", "bind", "studio", "main", "--subscriber", "second", at="library", rc=2)
    run("office", "bind", "studio", "main", "--subscriber", "second", "--replace", at="library")
    req = run("mail", "send", "T-1", "--office", "studio", "--to", "library:main", "--body", "Check")
    assert run("office", "pending", "studio", "--subscriber", "second", at="library")[0]["id"] == req["id"]
    answer = run("mail", "reply", req["id"], "--office", "studio", "--body", "Checked", at="library")
    run("office", "register", "studio", req["id"], "--subscriber", "author", at="library", rc=2)
    run("office", "register", "studio", req["id"], "--subscriber", "author")
    assert run("office", "pending", "studio", "--subscriber", "author")[0]["id"] == answer["id"]
    run("office", "seen", "studio", answer["id"], "--subscriber", "author")
    assert run("office", "pending", "studio", "--subscriber", "author") == []
    run("office", "seen", "studio", answer["id"], "--subscriber", "author")
    run("office", "seen", "studio", req["id"], "--subscriber", "second", at="library")
    assert run("office", "status", "studio")["pending_commit"] == 0
    assert not (Path(os.environ["AGENDA_HOME"]) / "mail").exists()


def test_seen_suggests_only_pending_notice_ids_for_this_request_and_project(run):
    for alias in ("compiler", "library"):
        run("office", "join", "studio", "--as", alias, at=alias)
        run("office", "bind", "studio", "main", "--subscriber", "reader", at=alias)
    req = run("mail", "send", "T-1", "--office", "studio", "--to", "library:main", "--body", "Check")["id"]
    question = run("mail", "say", req, "--office", "studio", "--body", "Which?", at="library")["id"]
    other = run("mail", "say", req, "--office", "studio", "--body", "Both")["id"]
    answer = run("mail", "reply", req, "--office", "studio", "--body", "Checked", at="library")["id"]
    pending = run("office", "pending", "studio", "--subscriber", "reader")
    assert [n["id"] for n in pending] == [question, answer]
    error = run("office", "seen", "studio", question, req, "--subscriber", "reader", rc=2)
    assert req in error and f"{question} (say)" in error and f"{answer} (reply)" in error
    assert other not in error and "Which?" not in error and "Checked" not in error
    assert run("office", "pending", "studio", "--subscriber", "reader") == pending
    run("office", "seen", "studio", question, "--subscriber", "reader")
    error = run("office", "seen", "studio", req, "--subscriber", "reader", rc=2)
    assert question not in error and answer in error
    error = run("office", "seen", "studio", req, "--subscriber", "unrelated", rc=2)
    assert error == run("office", "seen", "studio", "unknown", "--subscriber", "unrelated", rc=2)


def test_seen_help_distinguishes_follow_up_and_request_ids(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["office", "seen", "--help"])
    assert exit_info.value.code == 0
    assert "id X and request Y, pass X" in " ".join(capsys.readouterr().out.split())


def test_walkthrough_uses_the_documented_commands(organization, capsys):
    readme = Path(cli.__file__).parents[1] / "README.md"
    example = readme.read_text(encoding="utf8").split("### Cross-project correspondence")[1].split("### ")[0]
    request = ""
    for line in example.splitlines():
        if not line.startswith("agenda "):
            continue
        args = shlex.split(line.replace("REQUEST", request))[1:]
        assert not {"--github", "--remote", "--backup"}.intersection(args)
        status = cli.main(args)
        out, err = capsys.readouterr()
        assert status == 0, (args, err)
        if args[:2] == ["mail", "send"]:
            request = next(iter(office.open_store("studio").messages))
            assert request in out
    assert request and "empty list" in out


def test_redirected_state_and_multiple_matching_clones(organization, run, monkeypatch, tmp_path):
    import shutil

    run("office", "join", "studio", "--as", "library", at="library")
    def extended(path):
        return "\\\\?\\" + str(path) if os.name == "nt" else path

    shutil.copytree(extended(organization["library"]), extended(tmp_path / "copy"))
    result = run("office", "discover", "studio", str(tmp_path))
    assert result == [{"project": "library", "status": "ambiguous"}]
    monkeypatch.delenv("AGENDA_HOME")
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "one"))
    first = run("office", "init", "another")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "two"))
    assert run("office", "status", "another") == first


def test_pending_wait_rechecks_each_kind_of_event_and_keeps_the_output(run, organization, capsys, monkeypatch):
    from agenda import office_mail

    for project in ("compiler", "library"):
        run("office", "join", "studio", "--as", project, at=project)
        run("office", "bind", "studio", "main", "--subscriber", "worker", at=project)
    writer = office.open_store("studio")
    boxes = {writer.projects[b["project"]]["alias"]: b["id"] for b in writer.inboxes.values()}
    source, target = boxes["compiler"], boxes["library"]
    pending = ("office", "pending", "studio", "--subscriber", "worker")

    class Clock:
        now = 0
        emit = None

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds
            emit, self.emit = self.emit, None
            assert emit is not None, "slept with a notice already available or missed the event"
            emit()

    clock = Clock()
    monkeypatch.setattr(cli, "time", clock)

    def arrive(at, emit, kind):
        clock.emit = emit
        result = run(*pending, "--wait", "--timeout", "1", at=at)
        assert clock.emit is None and len(result) == 1 and result[0]["kind"] == kind
        assert run(*pending, at=at) == run(*pending, "--wait", at=at) == result
        args = [*pending, "--dir", str(organization[at] / "todo"), "--format", "table"]
        assert cli.main(args) == 0
        text = capsys.readouterr().out
        assert result[0]["id"] in text and "private body" not in text
        assert cli.main([*args, "--wait"]) == 0
        assert capsys.readouterr().out == text
        run("office", "seen", "studio", result[0]["id"], "--subscriber", "worker", at=at)
        return result[0]["id"]

    request = arrive("library", lambda: office_mail.send(writer, source, target, "T-1", "", "private body"), "request")
    arrive("compiler", lambda: office_mail.respond(writer, target, request, "", "private body"), "say")
    arrive("library", lambda: office_mail.respond(writer, source, request, "", "private body"), "say")
    arrive("compiler", lambda: office_mail.respond(writer, target, request, "", "private body", final=True), "reply")


def test_pending_wait_timeout_assignment_loss_and_interrupt(run, organization, capsys, monkeypatch):
    from agenda.office_notices import Notices

    run("office", "join", "studio", "--as", "compiler")
    pending = ("office", "pending", "studio", "--subscriber", "worker")
    problem = run(*pending, "--wait", rc=2)
    assert "no bound inbox" in problem and "registered" in problem
    assert run(*pending) == []
    assert "--wait" in run(*pending, "--timeout", "1", rc=2)
    run("office", "bind", "studio", "main", "--subscriber", "worker")
    args = [*pending, "--wait", "--dir", str(organization["compiler"] / "todo")]
    calls = []
    original = Notices._pending

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(Notices, "_pending", counted)
    assert cli.main([*args, "--timeout", "0", "--format", "json"]) == 1
    assert capsys.readouterr() == ("[]\n", "") and len(calls) == 1
    assert cli.main([*args, "--timeout", "0"]) == 1
    assert capsys.readouterr() == ("", "")

    class Clock:
        now = 0
        action = None

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds
            if self.action:
                self.action()

    clock = Clock()
    monkeypatch.setattr(cli, "time", clock)
    assert cli.main([*args, "--timeout", "3", "--format", "json"]) == 1
    assert clock.now == 3 and capsys.readouterr() == ("[]\n", "")

    def interrupt():
        raise KeyboardInterrupt

    clock.action = interrupt
    assert cli.main(args) == 130
    assert capsys.readouterr() == ("", "")
    writer = office.open_store("studio")
    routes = Notices(writer, office.home() / ".local")
    clock.action = lambda: routes.unbind(next(iter(writer.inboxes)), "worker")
    assert run(*pending, "--wait", "--timeout", "2", rc=2) == problem
