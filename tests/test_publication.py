"""All records and Git objects here belong to disposable backlogs."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agenda import cli


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           *args], cwd=repo, capture_output=True, check=True)


@pytest.fixture
def board(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    root = repo / "todo"

    def run(cmd, *args, rc=0):
        result = cli.main([cmd, "--dir", str(root), *args])
        streams = capsys.readouterr()
        output = streams.out + streams.err
        assert result == rc, output
        return output

    run("init", "--kind", "T=work")
    config = root / "todo.toml"
    config.write_text(config.read_text() + '\n[publication]\nscope = "sample"\n')
    local = Path(os.environ["AGENDA_HOME"], "publication", "sample.toml")
    local.parent.mkdir(parents=True)
    local.write_text('terms = ["FictionalWidget"]')
    run("new", "T", "Sample")
    git(repo, "add", "todo")
    git(repo, "commit", "-m", "base")
    return root, run, local


@pytest.mark.parametrize("bad", ["test@example.invalid", "/opt/sample/file", r"D:\sample\file",
                                 "D:/sample/file", r"\\server\share", "fiCTionalWidget"])
def test_no_preview_or_reservation(board, bad):
    root, run, _ = board
    for flags in (["--dry-run"], []):
        out = run("new", "T", bad, *flags, rc=2)
        assert "T-2.md:" in out and bad not in out
        assert not (root / "T-2.md").exists()
    run("new", "T", "See https://example.invalid/demo or src/sample.py")
    assert (root / "T-2.md").exists()


def test_batch_and_multi_edit_validate_before_writing(board):
    root, run, _ = board
    batch = root.parent / "input.toml"
    batch.write_text('[[card]]\nkind="T"\ntitle="first"\n[[card]]\nkind="T"\ntitle="last"\n'
                     'accept=["avoid FictionalWidget"]\n')
    for flags in ([], ["--dry-run"]):
        out = run("new", "--from-file", str(batch), *flags, rc=2)
        assert "local term" in out and "FictionalWidget" not in out and "first" not in out
        assert not (root / "T-2.md").exists()
    run("new", "T", "Another")
    with (root / "T-2.md").open("a") as f:
        f.write("FictionalWidget")
    run("edit", "T-1", "T-2", "--note", "extra", rc=2)
    assert "extra" not in (root / "T-1.md").read_text()


def test_all_records_and_handoff_are_checked(board):
    root, run, _ = board
    for args in [
        ("edit", "T-1", "--note"), ("edit", "T-1", "--title"), ("done", "T-1", "--note"),
        ("wait-for-check", "T-1", "--steps"),
        ("annotate", "--title", "Comment", "--author"),
        ("handoff", "--force", "--next", "T-1", "--note"),
        ("review", "T-1", "report", "--head", "HEAD", "--who", "test", "--body"),
    ]:
        out = run(*args, "FictionalWidget", rc=2)
        assert "local term" in out and "FictionalWidget" not in out
        assert not git(root.parent, "status", "--porcelain").stdout


def test_index_is_independent_of_working_files_and_settings(board):
    root, run, local = board
    path = root / "T-1.md"
    original = path.read_bytes()
    bad = original + b"FictionalWidget\n"
    path.write_bytes(bad)
    assert "local term" in run("check", rc=1)
    run("check", "--staged")
    git(root, "add", "T-1.md")
    path.write_bytes(original)
    run("check")
    (root / "todo.toml").unlink()
    out = run("check", "--staged", rc=1)
    assert "T-1.md:" in out and "local term" in out and "FictionalWidget" not in out
    local.unlink()
    run("check", "--staged")


def test_scope_survives_rewrite_and_bad_local_config_fails_closed(board):
    root, run, local = board
    run("init", "--kind", "D=choice")
    local.write_text('terms = "FictionalWidget"')
    assert "FictionalWidget" not in run("new", "T", "Normal", rc=2)
    cfg = root / "todo.toml"
    cfg.write_text(cfg.read_text().replace('"sample"', '"another"'))
    run("new", "T", "FictionalWidget")
    cfg.write_text(cfg.read_text().split("[publication]")[0])
    run("new", "T", "test@example.invalid")
    run("check")


def test_editor_cannot_publish_rejected_draft(board, monkeypatch):
    root, run, _ = board

    def edit(args):
        draft = Path(args[-1])
        assert draft != root / "T-1.md"
        draft.write_text(draft.read_text() + "FictionalWidget\n")
        return 0

    monkeypatch.setattr(subprocess, "call", edit)
    assert "local term" in run("edit", "T-1", "--editor", rc=2)
    assert "FictionalWidget" not in (root / "T-1.md").read_text()


def test_hand_edits_checked_before_structural_diagnostics(board):
    root, run, _ = board
    run("annotate", "--title", "Inspect")
    run("review", "T-1", "report", "--head", "HEAD", "--who", "tester", "--body", "Checked", "--event", "test")
    for path in ("notes/N-1.md", "reviews/T-1/test.md"):
        (root / path).write_text("FictionalWidget\n")
    git(root, "add", ".")
    for flags in ([], ["--staged"]):
        out = run("check", *flags, rc=1)
        assert "notes/N-1.md:1: local term" in out and "reviews/T-1/test.md:1: local term" in out
        assert "FictionalWidget" not in out


def test_default_publication_rules_survive_redirected_state(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENDA_HOME")
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))
    host = cli.Host()
    for folder in ("first", "second"):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / folder))
        assert Path(host.publication_home()) == tmp_path / ".config" / "agenda"


def test_hook_checks_linked_worktree_index(board, monkeypatch):
    root, run, _ = board
    repo = root.parent
    linked = repo.parent / "linked"
    git(repo, "worktree", "add", "-b", "topic", str(linked))
    # Install the sample hook only in the temporary repository.
    hook = repo / ".git/hooks/pre-commit"
    sample = Path(cli.__file__).parents[1] / "hooks/pre-commit"
    hook.write_bytes(sample.read_bytes())
    hook.chmod(0o755)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    card = linked / "todo/T-1.md"
    card.write_text(card.read_text() + "Good edit")
    try:
        git(linked, "commit", "-am", "allowed")
    except subprocess.CalledProcessError as exc:
        pytest.fail(exc.stderr.decode(errors="replace"))
    card.write_text(card.read_text() + " FictionalWidget")
    git(linked, "add", "todo")
    with pytest.raises(subprocess.CalledProcessError) as failure:
        git(linked, "commit", "-m", "rejected")
    assert b"local term" in failure.value.stderr
