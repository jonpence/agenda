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
