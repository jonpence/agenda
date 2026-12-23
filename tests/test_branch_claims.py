"""Exercise opt-in branch claims against disposable linked worktrees."""
import json
from pathlib import Path
import subprocess

import pytest

from agenda import branch_claims, cli


def git(root, *args):
    result = subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                             *args], cwd=root, capture_output=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.decode().strip()


@pytest.fixture
def pair(organization, reader_command):
    root = organization["compiler"]
    work = root.with_name("print work")
    for path in ("old page", "obsolete", "paper", "binding", ".gitignore"):
        (root / path).write_text("ignored\n")
    for path in ("planned", "old page", "new page", "obsolete", "paper", "binding", "loose", "ignored", "upstream"):
        reader_command("new", "T", "Check " + path, "--files", path, output=False)
    git(root, "add", ".")
    git(root, "commit", "-m", "Paper")
    git(root, "worktree", "add", "-b", "print/book", str(work))
    return root, work


def brief(root, capsys, *args, code=0):
    result = cli.main(["brief", "--dir", str(root / "todo"), *args])
    out, err = capsys.readouterr()
    assert result == code, (out, err)
    return err


TRACK = ("--branch", "print/book", "--base", "main")


def test_named_claim_merges_evidence_without_granting_new_writes(pair, capsys, reader_command):
    root, work = pair
    run = reader_command
    assert "merge base" in brief(root, capsys, "T-1", "--as", "book", "--writes", "planned", *TRACK)
    git(work, "mv", "old page", "new page")
    git(work, "rm", "obsolete")
    git(work, "commit", "-m", "Rename and delete")
    (work / "paper").write_text("sheet")
    git(work, "add", "paper")
    (work / "binding").write_text("leather")
    (work / "loose").write_text("loose")
    (work / "ignored").write_text("ignored")
    (root / "upstream").write_text("elsewhere")
    index = Path(git(work, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    store = Path(cli._record(cli.Backlog(root / "todo"), "claims")[0])
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (index, store)]
    card, = run("show", "T-1")
    claim, = card["claims"]
    assert card["files"] == [] and claim["writes"] == ["planned"]
    obs = claim["observed"]
    assert obs["issues"] == []
    assert obs["head"] == git(work, "rev-parse", "HEAD")
    assert obs["merge_base"] == obs["base_head"] == git(root, "rev-parse", "main")
    assert obs["committed"] == ["new page", "obsolete", "old page"]
    assert obs["staged"] == ["paper"] and obs["unstaged"] == ["binding"] and obs["untracked"] == ["loose"]
    assert "untracked: loose" in run("show", "T-1", output=False)
    assert {r["id"] for r in run("query", "ready:yes conflicts:1 unscoped:0")["results"]} == {
        f"T-{n}" for n in range(2, 9)}
    assert run("query", "shares-files:T-1")["total"] == 7
    assert run("query", "file:loose")["total"] == 1
    assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in (index, store)] == before
    assert "observed" not in json.loads(store.read_text())["claims"][0]
    assert "observed on print/book for T-1" in brief(root, capsys, "T-2", "--writes", "loose")
    assert "loose overlaps loose" in brief(root, capsys, "T-1", "--as", "book", "--writes", "planned")
    assert "warning" not in brief(root, capsys, "T-1", "--as", "book", "--writes", "planned", "--no-branch")
    assert "observed" not in run("show", "T-1")[0]["claims"][0]


def test_follows_base_advance_rebase_and_lost_checkout(pair, capsys, reader_command):
    root, work = pair
    run = reader_command
    brief(root, capsys, "T-1", "--writes", "planned", *TRACK)
    (work / "paper").write_text("edition")
    git(work, "commit", "-am", "Edition")
    old = git(work, "rev-parse", "HEAD")
    original = git(root, "rev-parse", "HEAD")
    (root / "upstream").write_text("change")
    git(root, "add", "upstream")
    git(root, "commit", "-m", "Independent change")

    def observe():
        return run("show", "T-1")[0]["claims"][0]["observed"]

    first = observe()
    assert first["merge_base"] == original != first["base_head"]
    assert first["committed"] == ["paper"]
    git(work, "-c", "core.longpaths=true", "rebase", "main")
    second = observe()
    assert second["merge_base"] == first["base_head"] and second["head"] != old
    assert second["committed"] == ["paper"]
    git(work, "switch", "--detach")
    assert observe()["issues"]
    assert run("query", "id:T-6 conflicts:1 unscoped:1")["total"] == 1
    assert run("query", "id:T-1 conflicts:0")["total"] == 0
    git(work, "switch", "print/book")
    assert not observe()["issues"]
    git(work, "branch", "-m", "renamed")
    assert "branch unavailable" in observe()["issues"][0]
    assert run("query", "ready:yes conflicts:0 unscoped:0")["total"] == 0
    assert "incomplete" in brief(root, capsys, "T-2", "--writes", "other")


def test_missing_base_keeps_dirty_paths_and_declared_warnings(pair, capsys, reader_command):
    root, work = pair
    (work / "loose").write_text("new")
    assert "base unavailable" in brief(root, capsys, "T-1", "--writes", "planned", "--branch", "print/book",
                                       "--base", "missing")
    reader_command("edit", "T-1", "--status", "active", output=False)
    obs = reader_command("show", "T-1")[0]["claims"][0]["observed"]
    assert obs["issues"] and obs["untracked"] == ["loose"]
    assert reader_command("query", "ready:yes conflicts:1 unscoped:1")["total"] == 2
    warnings = brief(root, capsys, "T-2", "--writes", "planned", "loose")
    assert "incomplete" in warnings and "planned overlaps planned" in warnings and "loose overlaps loose" in warnings


def test_legacy_claims_and_invalid_options(organization, capsys, reader_command, monkeypatch):
    root = organization["compiler"]
    for flags in (("--branch", "book"), ("--base", "main"), ("--branch", "HEAD~1", "--base", "main"),
                  ("--branch", "main", "--base", "main"), ("--branch=-bad", "--base", "main"),
                  ("--no-record", *TRACK), ("--finish", *TRACK)):
        brief(root, capsys, "T-1", "--writes", "paper", *flags, code=2)
    brief(root, capsys, "T-1", *TRACK, code=2)
    assert reader_command("show", "T-1")[0]["status"] == "open"
    monkeypatch.setattr(branch_claims, "observe", lambda *a: pytest.fail("unexpected Git inspection"))
    brief(root, capsys, "T-1", "--writes", "planned")
    assert set(reader_command("show", "T-1")[0]["claims"][0]) == {"name", "where", "who", "time", "writes"}


def test_index_and_worktree_are_independent_and_a_racing_tip_is_incomplete(pair, monkeypatch):
    root, work = pair
    git(work, "mv", "old page", "new page")
    (work / "new page").write_text("changed again")
    original = branch_claims._tip
    calls = []

    def moving(folder, branch):
        calls.append(branch)
        return original(folder, branch) if len(calls) < 3 else None

    monkeypatch.setattr(branch_claims, "_tip", moving)
    obs = branch_claims.observe(root, root, "print/book", "main")
    assert obs["staged"] == ["new page", "old page"]
    assert obs["unstaged"] == ["new page"]
    assert obs["issues"] == ["refs changed during inspection"]


def test_unavailable_git_diff_keeps_other_evidence_and_never_fetches(pair, monkeypatch):
    root, work = pair
    (work / "loose").write_text("loose")
    run = subprocess.run

    def local_only(args, **kwargs):
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
        assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        if "diff" in args:
            return subprocess.CompletedProcess(args, 128)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", local_only)
    obs = branch_claims.observe(root, root, "print/book", "main")
    assert obs["issues"] == ["committed changes unavailable"]
    assert obs["untracked"] == ["loose"]


def test_two_observed_branches_warn_for_file_directory_replacement(pair, capsys):
    root, work = pair
    second = root.with_name("second")
    git(root, "worktree", "add", "-b", "second", str(second))
    (work / "loose").write_text("sheet")
    (second / "loose").mkdir()
    (second / "loose/leaf").write_text("leaf")
    (second / "new page").write_text("draft")
    (work / "new page").write_text("draft")
    brief(root, capsys, "T-1", "--writes", "planned", *TRACK)
    err = brief(root, capsys, "T-2", "--writes", "unrelated", "--branch", "second", "--base", "main")
    assert err.count("loose/leaf overlaps loose") == 1
    assert err.count("new page overlaps new page") == 1
    err = brief(root, capsys, "T-1", "--writes", "planned")
    assert err.count("loose overlaps loose/leaf") == 1
