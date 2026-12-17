"""stale: the open cards whose files changed since the card was last edited. A card's files are its files field,
backticked paths, and a backticked name that is exactly one tracked file's name or stem; deleted and moved files
come first; show and pick print a line for a stale card."""
import json
import os
import subprocess

import pytest

from agenda import cli as T


def run(capsys, *argv):
    rc = T.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main",
                    "-c", "core.autocrlf=false", *args], cwd=cwd, check=True, capture_output=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


@pytest.fixture
def repo(tmp_path, capsys):
    """src/a.py, src/Widget.cs, src/keep/b.py and cards naming them in each way, all committed."""
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init")
    write(str(r / "src" / "a.py"), "a\n" * 10)
    write(str(r / "src" / "Widget.cs"), "w\n" * 10)
    write(str(r / "src" / "keep" / "b.py"), "b\n")
    d = str(r / "todo")
    assert T.main(["init", "--dir", d, "--name", "t", "--kind", "T=engineering"]) == 0
    assert T.main(["new", "--dir", d, "T", "by path", "--description", "Change `src/a.py` here.",
                   "--date", "2026-01-01"]) == 0
    assert T.main(["new", "--dir", d, "T", "by name", "--description", "The `Widget` type and `T-1`.",
                   "--date", "2026-01-01"]) == 0
    assert T.main(["new", "--dir", d, "T", "by field", "--files", "src/keep", "src/new.py",
                   "--date", "2026-01-01"]) == 0
    assert T.main(["new", "--dir", d, "T", "names nothing", "--date", "2026-01-01"]) == 0
    git(r, "add", "-A")
    git(r, "commit", "-m", "start")
    capsys.readouterr()
    return r


def test_a_card_whose_file_changed_a_lot_is_stale(repo, capsys):
    d = str(repo / "todo")
    rc, out, _ = run(capsys, "stale", "--dir", d)
    assert rc == 0 and "0 of 4 open card(s) changed under them" in out and "3 name files git has" in out
    write(str(repo / "src" / "a.py"), "A\n" * 40)
    git(repo, "commit", "-am", "rewrite a")
    rc, out, _ = run(capsys, "stale", "--dir", d)
    assert "T-1" in out and "50 lines in 1 file(s); 1 commit(s)" in out and "T-2" not in out
    rc, out, _ = run(capsys, "stale", "--dir", d, "--min-lines", "51")
    assert "T-1" not in out
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "stale? since it was last edited (" in out and "50 lines in 1 file(s)" in out
    run(capsys, "edit", "--dir", d, "T-1", "--note", "looked again: still right")
    git(repo, "commit", "-am", "card read again")                       # a card edited since starts again
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "stale?" not in out


def test_deleted_and_moved_files_come_first(repo, capsys):
    d = str(repo / "todo")
    write(str(repo / "src" / "a.py"), "A\n" * 40)
    git(repo, "mv", "src/Widget.cs", "src/Gadget.cs")
    git(repo, "rm", "-q", "-r", "src/keep")
    git(repo, "commit", "-am", "churn")
    rc, out, _ = run(capsys, "stale", "--dir", d)
    lines = out.splitlines()
    assert "src/keep deleted" in out and "src/Widget.cs moved to src/Gadget.cs" in out
    assert lines.index(next(ln for ln in lines if ln.startswith("T-1"))) > 2    # by lines, after the gone ones
    js = json.loads(run(capsys, "stale", "--dir", d, "--format", "json")[1])
    assert {r["id"]: r["gone"] for r in js} == {"T-2": {"src/Widget.cs": "moved to src/Gadget.cs"},
                                                "T-3": {"src/keep": "deleted, with the 1 file(s) in it"}, "T-1": {}}
    assert js[2]["paths"] == ["src/a.py"] and js[0]["paths"] == ["src/Widget.cs"]


def test_a_file_to_be_made_and_a_folder_that_is_there_are_not_changes(repo, capsys):
    d = str(repo / "todo")
    write(str(repo / "src" / "keep" / "c.py"), "c\n" * 100)            # a folder's churn is not counted
    write(str(repo / "src" / "new.py"), "n\n" * 100)                    # the file the card was to make
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "work")
    js = {r["id"]: r for r in json.loads(run(capsys, "stale", "--dir", d, "--all", "--format", "json")[1])}
    assert js["T-3"]["gone"] == {} and js["T-3"]["stale"] is True and js["T-3"]["lines"] == 100
    assert not js["T-1"]["stale"]


def test_a_card_not_committed_or_outside_git_says_nothing(repo, tmp_path, capsys):
    d = str(repo / "todo")
    run(capsys, "new", "--dir", d, "T", "new", "--description", "about `src/a.py`")
    write(str(repo / "src" / "a.py"), "A\n" * 40)
    rc, out, _ = run(capsys, "stale", "--dir", d)
    assert "T-5" not in out and "not committed" in out
    plain = str(tmp_path / "plain" / "todo")
    T.main(["init", "--dir", plain, "--name", "p", "--kind", "T=x"])
    capsys.readouterr()
    rc, _, err = run(capsys, "stale", "--dir", plain)
    assert rc == 2 and "is not in a git repository" in err
