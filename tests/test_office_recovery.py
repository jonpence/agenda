"""Rehearse machine loss with only three bare backups and empty local state."""
import json
from pathlib import Path
import subprocess

from agenda import cli, office


def git(folder, *args):
    return subprocess.check_output(["git", *args], cwd=folder, text=True).strip()


def test_disaster_recovery_to_new_home_and_checkout_paths(organization, tmp_path, monkeypatch, capsys):
    backup = organization["remote"]
    projects = ("compiler", "library")
    sources = {}
    work = tmp_path

    def run(*args, at=None, rc=0):
        options = ["--dir", str(work / at / "todo")] if at else []
        result = cli.main([*args, *options, "--format", "json"])
        out, err = capsys.readouterr()
        assert result == rc, (args, out, err)
        assert not err
        return json.loads(out)

    def mail(at, *args):
        return run("mail", *args, "--office", "studio", at=at)

    for alias in projects:
        sources[alias] = tmp_path / (alias + ".git")
        git(tmp_path, "clone", "--bare", "--no-hardlinks", str(organization[alias]), str(sources[alias]))
    remote = ["--remote", str(backup), "--trust-remote", "--backup"]
    run("office", "init", "studio", *remote)
    for alias in projects:
        run("office", "join", "studio", "--as", alias, at=alias)
        run("office", "bind", "studio", "main", "--subscriber", "old-" + alias, at=alias)
    closed = mail("compiler", "send", "T-1", "--to", "library:main", "--body", "Review")["id"]
    mail("library", "reply", closed, "--body", "Approved")
    pending = mail("library", "send", "T-1", "--to", "compiler:main", "--body", "Check new API")["id"]
    mail("compiler", "say", pending, "--body", "Which version?")
    cursor = mail("library", "say", pending, "--body", "Version two")["id"]
    run("office", "register", "studio", pending, "--subscriber", "old-sender", at="library")
    mail("compiler", "associate", pending, "T-1")
    run("office", "link", "studio", "T-1", "library:T-1", at="compiler")
    run("office", "link", "studio", "T-1", "library:T-1", "--depends", at="compiler")
    original = office.open_store("studio")
    before = {key: getattr(original, key) for key in ("id", "projects", "inboxes", "messages", "links")}
    inbox = mail("compiler", "inbox")
    threads = [mail("compiler", "thread", r) for r in (closed, pending)]
    assert [r["id"] for r in inbox] == [pending]
    files = git(backup, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert len(files) == 1 + 2 + 2 + 5 + 3
    for path in files:
        body = git(backup, "show", "main:" + path)
        assert "old-" not in body and tmp_path.name not in body
    for alias in projects:
        assert git(organization[alias], "status", "--porcelain") == ""
        organization[alias].rename(tmp_path / ("lost-" + alias))
    office.home().parent.rename(tmp_path / "lost-state")

    work = tmp_path / "new-projects"
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "new-home"))
    assert run("office", "list") == []
    args = [option for alias, url in sources.items() for option in ("--source", alias + "=" + str(url))]
    restored = run("office", "restore", "studio", *remote, "--projects", str(work), *args)
    assert restored["checkouts"] == [{"project": alias, "status": "connected"} for alias in projects]
    after = office.open_store("studio")
    assert all(getattr(after, key) == value for key, value in before.items())
    card, = run("show", "T-1", "--office", "studio", at="compiler")
    assert card["office_links"] == [dict(card="library:T-1", status="open")]
    assert card["blocked_by"] == ["library:T-1"]
    assert run("pick", "--office", "studio", at="compiler") == []
    assert {m["id"] for m in card["correspondence"]} == {closed, pending}
    assert mail("compiler", "inbox") == inbox
    assert [mail("compiler", "thread", r) for r in (closed, pending)] == threads
    assert run("office", "pending", "studio", "--subscriber", "old-compiler", at="compiler") == []
    for alias in projects:
        run("office", "bind", "studio", "main", "--subscriber", "new-" + alias, at=alias)
    notices = run("office", "pending", "studio", "--subscriber", "new-compiler", at="compiler")
    assert any(row["id"] == pending for row in notices)
    answer = mail("compiler", "reply", pending, "--body", "Verified after recovery")
    assert mail("library", "wait", pending, "--activity", "--after", cursor, "--timeout", "0") == answer
    assert not mail("compiler", "inbox")
    # Answering a message cannot mark a separate project's work complete.
    assert run("pick", "--office", "studio", at="compiler") == []
    assert answer["id"] in git(backup, "ls-tree", "-r", "--name-only", "main")
    assert all(row["status"] == "ok" for row in run("office", "doctor", "studio"))
    assert all((Path(work) / alias / "todo/T-1.md").is_file() for alias in projects)
