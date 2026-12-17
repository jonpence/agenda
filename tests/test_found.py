"""found: the cards whose work turned a card up. Given, or filled in when the card worked on here is plain (the one
active in this checkout, else the one the branch is named for); read both ways; checked, listed and moved as relates
is; never written when empty."""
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
                    *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def backlog(tmp_path, capsys):
    d = str(tmp_path / "todo")
    assert T.main(["init", "--dir", d, "--name", "test", "--kind", "T=engineering", "--kind", "D=a person"]) == 0
    for title in ("the work", "other work"):
        assert T.main(["new", "--dir", d, "T", title, "--date", "2026-01-01"]) == 0
    capsys.readouterr()
    return d


def test_found_is_read_both_ways_and_listed(backlog, capsys):
    d = backlog
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "a fault it showed", "--found", "T-1")
    assert rc == 0 and "found while working on T-1" not in out        # given, so nothing to say of how
    cards = T.Backlog(d).cards
    assert cards["T-3"].found == ["T-1"]
    assert 'found = ["T-1"]' in open(cards["T-3"].path, encoding="utf-8").read()
    assert "found" not in open(cards["T-2"].path, encoding="utf-8").read()     # empty is not written
    rc, out, _ = run(capsys, "show", "--dir", d, "T-3")
    assert "found while working on: T-1" in out and "(found while working on it)" in out
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "T-3" in out and "(found during it)" in out
    rc, out, _ = run(capsys, "list", "--dir", d, "--found", "T-1")
    assert "T-3" in out and "T-2 " not in out and "1 card(s)" in out
    md = run(capsys, "show", "--dir", d, "T-3", "--format", "markdown")[1]
    assert "- found while working on: T-1" in md
    js = json.loads(run(capsys, "list", "--dir", d, "--format", "json")[1])
    assert [c["found"] for c in js] == [[], [], ["T-1"]]


def test_found_names_cards_that_are_there(backlog, capsys):
    d = backlog
    assert run(capsys, "new", "--dir", d, "T", "x", "--found", "T-9")[0] == 2
    assert run(capsys, "new", "--dir", d, "T", "x", "--found", "none", "T-1")[0] == 2
    assert run(capsys, "edit", "--dir", d, "T-2", "--add", "found=T-9")[0] == 2
    run(capsys, "edit", "--dir", d, "T-2", "--set", 'found=["T-9", "T-2"]')
    rc, out, _ = run(capsys, "check", "--dir", d)
    assert rc == 1 and "found names T-9, which is not a card" in out and "found names the card itself" in out


def test_the_branch_names_the_card_worked_on(backlog, tmp_path, capsys):
    d = backlog
    git(tmp_path, "init")
    git(tmp_path, "checkout", "-b", "claude/t-1-the-work-a1b2c3")
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "turned up")
    assert "found while working on T-1 (from the branch name claude/t-1-the-work-a1b2c3; --found none leaves it " \
           "out)" in out
    assert T.Backlog(d).cards["T-3"].found == ["T-1"]
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "not from it", "--found", "none")
    assert T.Backlog(d).cards["T-4"].found == [] and "found while" not in out
    git(tmp_path, "checkout", "-b", "claude/t-99-gone")                       # no such card: nothing is guessed
    run(capsys, "new", "--dir", d, "T", "from nowhere")
    assert T.Backlog(d).cards["T-5"].found == []


def test_the_one_active_card_wins_over_the_branch(backlog, tmp_path, capsys):
    d = backlog
    git(tmp_path, "init")
    git(tmp_path, "checkout", "-b", "claude/t-1-the-work")
    run(capsys, "edit", "--dir", d, "T-2", "--status", "active")
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "turned up")
    assert "found while working on T-2 (the card active here)" in out
    run(capsys, "edit", "--dir", d, "T-1", "--status", "active")             # two active: the branch says
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "again")
    assert T.Backlog(d).cards["T-4"].found == ["T-1"]


def test_cards_from_a_file_are_found_the_same_way(backlog, tmp_path, capsys):
    d = backlog
    git(tmp_path, "init")
    git(tmp_path, "checkout", "-b", "t-2-other")
    plan = tmp_path / "cards.toml"
    plan.write_text('[[card]]\nkey = "a"\nkind = "T"\ntitle = "one"\n\n[[card]]\nkind = "T"\ntitle = "two"\n'
                    'found = ["a"]\n', encoding="utf-8")
    rc, out, _ = run(capsys, "new", "--dir", d, "--from-file", str(plan))
    assert rc == 0 and "(found: from the branch name t-2-other" in out
    cards = T.Backlog(d).cards
    assert cards["T-3"].found == ["T-2"] and cards["T-4"].found == ["T-3"]    # a key is its card's new id
    plan.write_text('[defaults]\nkind = "T"\nfound = []\n\n[[card]]\ntitle = "three"\n', encoding="utf-8")
    run(capsys, "new", "--dir", d, "--from-file", str(plan))
    assert T.Backlog(d).cards["T-5"].found == []


def test_move_carries_found_between_moved_cards_and_cuts_the_rest(backlog, tmp_path, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "found in one", "--found", "T-1")
    run(capsys, "new", "--dir", d, "T", "found in two", "--found", "T-2")
    dst = str(tmp_path / "dst" / "todo")
    assert T.main(["init", "--dir", dst, "--name", "dst", "--kind", "T=engineering"]) == 0
    rc, out, _ = run(capsys, "move", "--dir", d, "T-1", "T-3", "T-4", "--to", dst)
    assert rc == 0, out
    moved = T.Backlog(dst).cards
    assert moved["T-3"].found == ["T-1"] and moved["T-4"].found == []
    assert "found T-2 in" in moved["T-4"].section("Notes")
    assert os.path.exists(os.path.join(dst, "T-4.md"))
