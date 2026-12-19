"""Ids are given once in a repository on this machine: two worktrees, a branch not merged, a dry run, annotations and
move all keep clear of what was given elsewhere, and the first time a repository is met its other worktrees and
branches are read, naming any id that is already two cards."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agenda import cli as T


def run(capsys, *argv):
    rc = T.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main",
                    "-c", "core.autocrlf=false", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, capsys):
    """A repository with a backlog (todo/, kind T) holding T-1, committed on main."""
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init")
    d = str(r / "todo")
    assert T.main(["init", "--dir", d, "--name", "test", "--kind", "T=engineering"]) == 0
    assert T.main(["new", "--dir", d, "T", "the first", "--date", "2026-01-01"]) == 0
    git(r, "add", "-A")
    git(r, "commit", "-m", "first")
    reset_record(r)  # simulate first use after upgrade
    capsys.readouterr()
    return r


def record(repo):
    return Path(T._record(T.Backlog(str(repo / "todo")), "ids")[0])


def reset_record(repo):
    path = record(repo)
    path.unlink()
    Path(str(path) + ".initialized").unlink()


def ids_given(repo):
    with open(record(repo), encoding="utf-8") as f:
        return json.load(f)["repos"]


def test_two_worktrees_never_give_one_number(repo, tmp_path, capsys):
    git(repo, "worktree", "add", "-b", "a", str(tmp_path / "wt-a"))
    git(repo, "worktree", "add", "-b", "b", str(tmp_path / "wt-b"))
    rc, out, _ = run(capsys, "new", "--dir", str(tmp_path / "wt-a" / "todo"), "T", "found in a")
    assert rc == 0 and out.startswith("T-2  found in a") and "given already" not in out
    rc, out, _ = run(capsys, "new", "--dir", str(tmp_path / "wt-b" / "todo"), "T", "found in b")
    assert out.startswith("T-3  found in b")
    assert "(T-2 given already in another worktree or on a branch)" in out
    rc, out, _ = run(capsys, "new", "--dir", str(repo / "todo"), "T", "on main")
    assert out.startswith("T-4  on main") and "(T-2 to T-3 given already" in out
    assert list(ids_given(repo).values()) == [{"T": 4}]            # one repository, whichever worktree it was read from


def test_the_first_time_a_repository_is_met_its_branches_are_read(repo, capsys):
    git(repo, "checkout", "-b", "elsewhere")
    d = str(repo / "todo")
    for n in range(4):
        assert T.main(["new", "--dir", d, "T", f"on the branch {n}"]) == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "branch work")
    git(repo, "checkout", "main")
    reset_record(repo)
    capsys.readouterr()
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "on main")
    assert out.startswith("T-6  on main") and "(T-2 to T-5 given already" in out


def test_an_id_that_is_two_cards_already_is_named_once(repo, tmp_path, capsys):
    git(repo, "worktree", "add", "-b", "a", str(tmp_path / "wt-a"))
    d_main, d_a = str(repo / "todo"), str(tmp_path / "wt-a" / "todo")
    T.Item(os.path.join(d_a, "T-2.md"), {"id": "T-2", "title": "made in a", "kind": "T", "priority": 3,
                                          "status": "open", "created": "2026-01-02"}).save(T.CARD_FIELDS)
    T.Item(os.path.join(d_main, "T-2.md"), {"id": "T-2", "title": "made on main", "kind": "T", "priority": 3,
                                             "status": "open", "created": "2026-01-02"}).save(T.CARD_FIELDS)
    rc, out, err = run(capsys, "new", "--dir", d_main, "T", "the third")     # cards an older agenda wrote by hand
    assert rc == 0 and out.startswith("T-3")
    assert 'T-2 is 2 different cards: "made on main" here; "made in a" in worktree' in err
    rc, out, err = run(capsys, "new", "--dir", d_main, "T", "the fourth")
    assert err == ""                                                          # said once, when the repository is met


def test_a_dry_run_gives_the_same_id_and_records_nothing(repo, capsys):
    d = str(repo / "todo")
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "maybe", "--dry-run")
    assert out.startswith("T-2  maybe") and not os.path.exists(record(repo))
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "maybe", "--dry-run")
    assert out.startswith("T-2  maybe")
    rc, out, _ = run(capsys, "new", "--dir", d, "T", "for real")
    assert out.startswith("T-2  for real")


def test_cards_from_a_file_and_annotations_keep_clear_too(repo, tmp_path, capsys):
    git(repo, "worktree", "add", "-b", "a", str(tmp_path / "wt-a"))
    d_main, d_a = str(repo / "todo"), str(tmp_path / "wt-a" / "todo")
    run(capsys, "new", "--dir", d_a, "T", "in a")
    plan = tmp_path / "cards.toml"
    plan.write_text('[defaults]\nkind = "T"\n\n[[card]]\nkey = "x"\ntitle = "one"\n\n[[card]]\ntitle = "two"\n'
                    'depends = ["x"]\n', encoding="utf-8")
    rc, out, _ = run(capsys, "new", "--dir", d_main, "--from-file", str(plan))
    assert "x -> T-3 " in out and "- -> T-4 " in out and "depends T-3" in out
    assert "(T-2 given already" in out
    rc, out, _ = run(capsys, "annotate", "--dir", d_a, "--title", "a note in a")
    assert out.startswith("N-1")
    rc, out, _ = run(capsys, "annotate", "--dir", d_main, "--title", "a note on main")
    assert out.startswith("N-2") and "(N-1 given already" in out
    assert ids_given(repo)[next(iter(ids_given(repo)))] == {"T": 4, "notes": 2}


def test_a_damaged_record_requires_explicit_recovery_from_worktrees_and_a_confirmed_floor(repo, tmp_path, capsys):
    git(repo, "worktree", "add", "-b", "a", str(tmp_path / "wt-a"))
    run(capsys, "new", "--dir", str(tmp_path / "wt-a" / "todo"), "T", "in a")
    with open(record(repo), "w", encoding="utf-8") as f:
        f.write("not json")
    rc, out, _ = run(capsys, "new", "--dir", str(repo / "todo"), "T", "on main")
    assert rc == 2 and not (repo / "todo/T-3.md").exists()
    d = str(repo / "todo")
    assert run(capsys, "state", "--dir", d, "--repair")[0] == 2
    assert '"T": 2' in run(capsys, "state", "--dir", d, "--repair", "--dry-run")[1]
    assert record(repo).read_text() == "not json"
    assert run(capsys, "state", "--dir", d, "--repair", "--floor", "T-2")[0] == 0
    assert run(capsys, "new", "--dir", d, "T", "after repair")[1].startswith("T-3")


def test_move_keeps_an_id_only_when_no_worktree_or_branch_has_it(repo, tmp_path, capsys):
    """The target's own files may not have T-2 while a worktree of it does: the card then gets the next free id."""
    src = str(tmp_path / "src" / "todo")
    assert T.main(["init", "--dir", src, "--name", "src", "--kind", "T=engineering"]) == 0
    for title in ("one", "two", "three"):
        assert T.main(["new", "--dir", src, "T", title]) == 0
    git(repo, "worktree", "add", "-b", "a", str(tmp_path / "wt-a"))
    run(capsys, "new", "--dir", str(tmp_path / "wt-a" / "todo"), "T", "in a")          # T-2, in the worktree only
    rc, out, _ = run(capsys, "move", "--dir", src, "T-2", "T-3", "--to", str(repo / "todo"))
    assert rc == 0, out
    assert "T-2     -> T-4" in out and "T-3     -> T-3" in out                        # T-3 was free everywhere
    rc, out, _ = run(capsys, "new", "--dir", str(repo / "todo"), "T", "after the move")
    assert out.startswith("T-5")


def test_a_card_renamed_on_a_branch_is_one_card(repo, capsys):
    d = str(repo / "todo")
    git(repo, "checkout", "-b", "renamed")
    assert T.main(["edit", "--dir", d, "T-1", "--title", "the first, renamed"]) == 0
    git(repo, "commit", "-am", "rename")
    git(repo, "checkout", "main")
    capsys.readouterr()
    rc, out, err = run(capsys, "new", "--dir", d, "T", "the second")
    assert out.startswith("T-2") and err == ""


def start(root, home, *args):
    env = dict(os.environ, AGENDA_HOME=str(home), PYTHONPATH=str(Path(T.__file__).resolve().parents[1]))
    return subprocess.Popen([sys.executable, "-m", "agenda", *args], cwd=root, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf8")


def finish(process):
    try:
        out, err = process.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert process.returncode == 0, err
    return out


def test_separate_homes_share_numbers_and_claims_even_when_writing_together(repo, tmp_path):
    other = tmp_path / "linked"
    git(repo, "worktree", "add", "-b", "work", str(other))
    a, b = tmp_path / "a", tmp_path / "b"
    assert finish(start(repo, a, "new", "T", "alpha")).startswith("T-2 ")
    assert finish(start(other, b, "new", "T", "beta")).startswith("T-3 ")
    writers = [start(repo, a, "new", "T", "gamma"), start(other, b, "new", "T", "delta")]
    assert sorted(finish(x).split()[0] for x in writers) == ["T-4", "T-5"]
    picks = [start(root, home, "pick", "--claim", "--format", "json") for root, home in [(repo, a), (other, b)]]
    ids = [json.loads(finish(x))[0]["id"] for x in picks]
    assert len(set(ids)) == 2 and "T-1" in ids
    assert not a.exists() and not b.exists()
    finish(start(other, b, "done", "T-1"))
    assert all(e["card"] != "T-1" for e in T.live_claims(T.Backlog(str(repo / "todo"))))


def test_migrate_old_homes_preserves_claims_and_reservations(repo, tmp_path, capsys):
    d = str(repo / "todo")
    legacy = T.checkout_of(T.Backlog(d))[0]
    home = Path(T.HOST.state_dir())
    home.mkdir(exist_ok=True)
    old = tmp_path / "old"
    old.mkdir()
    (home / "ids.json").write_text(json.dumps({"repos": {legacy: {"T": 8, "notes": 5}}}))
    (old / "ids.json").write_text(json.dumps({"repos": {legacy: {"T": 12}}}))
    entry = dict(repo=legacy, where=str(repo), who="a", name="api", writes=["src/*"], card="T-1",
                 time=T.datetime.datetime.now().isoformat())
    (old / "claims.json").write_text(json.dumps({"claims": [entry]}))
    args = ("state", "--dir", d, "--from-home", str(old))
    assert run(capsys, *args, "--dry-run")[0] == 0 and not record(repo).exists()
    assert run(capsys, *args)[0] == 0
    assert T.live_claims(T.Backlog(d)) == [dict(entry, repo="todo")]
    assert run(capsys, "new", "--dir", d, "T", "after upgrade")[1].startswith("T-13 ")
    assert run(capsys, "annotate", "--dir", d, "--title", "new note")[1].startswith("N-6 ")
    (old / "claims.json").write_text(json.dumps({"claims": [dict(entry, who="b")]}))
    assert run(capsys, *args)[0] == 2
    assert T.live_claims(T.Backlog(d))[0]["who"] == "a"


def test_branch_arriving_after_initialization_and_explicit_conflict_check(repo, tmp_path, capsys):
    d = str(repo / "todo")
    assert run(capsys, "new", "--dir", d, "T", "local")[0] == 0
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-b", "remote", str(other))
    for n in (2, 10):
        text = (other / "todo/T-1.md").read_text().replace("T-1", f"T-{n}").replace("the first", f"other {n}")
        (other / f"todo/T-{n}.md").write_text(text)
    git(other, "add", "todo")
    git(other, "commit", "-m", "more")
    git(repo, "worktree", "remove", str(other))
    assert run(capsys, "new", "--dir", d, "T", "after fetch")[1].startswith("T-11 ")
    assert run(capsys, "check", "--dir", d)[0] == 0
    rc, out, _ = run(capsys, "check", "--dir", d, "--branches")
    assert rc == 1 and "T-2" in out and "branch remote" in out


def test_missing_or_unusable_shared_record_never_falls_back(repo, capsys):
    d = str(repo / "todo")
    assert run(capsys, "state", "--dir", d)[0] == 0
    path = record(repo)
    path.unlink()
    assert run(capsys, "new", "--dir", d, "T", "missing")[0] == 2
    path.mkdir()
    assert run(capsys, "new", "--dir", d, "T", "unwritable")[0] == 2
    assert not (repo / "todo/T-2.md").exists()
    assert not (Path(T.HOST.state_dir()) / "ids.json").exists()


def test_publication_failure_does_not_reuse_a_reserved_number(repo, monkeypatch, capsys):
    d = str(repo / "todo")

    def fail(*args):
        raise OSError("publication interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(T.Item, "save", fail)
        assert run(capsys, "new", "--dir", d, "T", "lost")[0] == 2
    assert run(capsys, "new", "--dir", d, "T", "next")[1].startswith("T-3 ")


def test_packages_and_same_named_backlogs_are_isolated(repo, tmp_path, monkeypatch, capsys):
    other = tmp_path / "linked"
    git(repo, "worktree", "add", "-b", "work", str(other))
    d, linked = str(repo / "todo"), str(other / "todo")
    assert run(capsys, "brief", "--dir", d, "T-1", "--as", "first", "--writes", "src/a")[0] == 0
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "second"))
    rc, _, err = run(capsys, "brief", "--dir", linked, "T-1", "--as", "second", "--writes", "src/a")
    assert rc == 0 and "overlaps" in err
    assert run(capsys, "brief", "--dir", linked, "T-1", "--finish", "first")[0] == 0
    assert [e["name"] for e in T.live_claims(T.Backlog(d))] == ["second"]
    separate = str(repo / "other/todo")
    assert run(capsys, "init", "--dir", separate, "--name", "other", "--kind", "T=engineering")[0] == 0
    assert run(capsys, "new", "--dir", separate, "T", "first")[1].startswith("T-1 ")
    assert not T.live_claims(T.Backlog(separate))


def test_failed_git_lookup_or_scan_does_not_publish(repo, monkeypatch, capsys):
    d = str(repo / "todo")
    with monkeypatch.context() as patch:
        patch.setattr(T, "_git", lambda *args: None)
        assert run(capsys, "new", "--dir", d, "T", "lost")[0] == 2
        assert run(capsys, "pick", "--dir", d, "--claim")[0] == 2

    def fail(*args):
        raise OSError("cannot scan")

    monkeypatch.setattr(T, "_scan", fail)
    assert run(capsys, "new", "--dir", d, "T", "lost")[0] == 2
    assert not (repo / "todo/T-2.md").exists()
    assert not record(repo).exists()
