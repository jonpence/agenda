"""A human check keeps a card open while taking it out of the work queue."""
import io
import json
import sys
from pathlib import Path

import pytest

from agenda import cli


@pytest.fixture
def run(tmp_path, capsys):
    def invoke(command, *args, rc=0):
        result = cli.main([command, "--dir", str(tmp_path / "todo"), *args])
        out = capsys.readouterr()
        assert result == rc, (out.out, out.err)
        return out.err if rc == 2 else out.out

    invoke("init", "--name", "test", "--kind", "T=work")
    invoke("new", "T", "Print preview", "--next", "--priority", "1", "--accept", "Margins fit")
    return invoke


def test_waiting_releases_packages_and_stays_visible_but_never_assignable(run, monkeypatch):
    run("brief", "T-1", "--as", "ui", "--writes", "view")
    run("brief", "T-1", "--as", "tests", "--writes", "tests")
    steps = "Change paper size.\nCheck both margins."
    monkeypatch.setattr(sys, "stdin", io.StringIO(steps))
    run("wait-for-check", "T-1", "--steps", "-")
    assert "w waiting" in run("list")
    assert "agenda list --status waiting" in run("pick")
    assert "T-1" not in run("list", "--status", "open")
    waiting, = json.loads(run("list", "--status", "waiting", "--format", "json"))
    assert waiting["human_check"] == steps and waiting["status"] == "waiting"
    assert not waiting["next"] and not waiting["done"] and not waiting["claims"]
    backlog = cli.Backlog(str(Path(waiting["path"]).parent))
    assert not cli._read_claims(backlog)
    for fmt in ("table", "markdown"):
        assert steps in run("show", "T-1", "--brief", "--format", fmt)
    assert steps in run("brief", "T-1")
    assert "read-only" in run("brief", "T-1", "--writes", "ui", rc=2)
    assert "read-only" in run("brief", "T-1", "--writes", "ui", "--no-record", rc=2)
    assert json.loads(run("pick", "--active", "--blocked", "--claim", "--any-kind", "--format", "json")) == []
    assert json.loads(run("next", "--format", "json"))["suggested"] is None
    run("check")
    run("reopen", "T-1", "--note", "Right margin clipped")
    card, = json.loads(run("pick", "--format", "json"))
    assert card["status"] == "open" and not card["claims"] and not card["started"]


def test_retry_keeps_both_attempts_and_only_closure_unblocks_work(run):
    run("new", "T", "Export dialog", "--depends", "T-1", "--priority", "2")
    run("new", "T", "Keyboard shortcut", "--priority", "3")
    run("wait-for-check", "T-1", "--steps", "Try landscape")
    assert run("pick").startswith("T-3")
    assert "awaiting human check: T-1" in run("show", "T-2")
    assert "awaiting human check: T-1" in run("show", "T-2", "--format", "markdown")
    card = json.loads(run("show", "T-2", "--format", "json"))[0]
    assert card["blocked_by"] == card["waiting_on"] == ["T-1"]
    assert run("pick", "--claim", "--blocked").startswith("T-3")
    run("brief", "T-2", "--writes", "view", rc=2)
    run("edit", "T-2", "--status", "active", rc=2)
    run("reopen", "T-1", "--note", "Bottom edge missing")
    assert run("pick").startswith("T-1")
    assert "BLOCKED" in run("show", "T-2")
    run("wait-for-check", "T-1", "--steps", "Try portrait too")
    run("done", "T-1", "--met", "all", rc=2)
    run("done", "T-1", "--note", "Looks good", rc=2)
    assert "now unblocked: T-2" in run("done", "T-1", "--met", "all", "--note", "Reviewer checked both sizes")
    assert run("pick").startswith("T-2")
    text = run("show", "T-1")
    assert "## Human check" not in text
    assert all(t in text for t in ("Try landscape", "Bottom edge missing", "Try portrait too", "Reviewer checked both sizes"))
    assert "T-1" not in run("list", "--status", "waiting")
    run("wait-for-check", "T-1", "--steps", "Again", rc=2)
    run("check")


def test_invalid_transitions_do_not_rewrite_cards_or_allocate_handoffs(run, tmp_path):
    path = tmp_path / "todo/T-1.md"
    before = path.read_bytes()
    run("wait-for-check", "T-1", "--steps", "  ", rc=2)
    run("wait-for-check", "T-1", "--steps", "Try\n## Notes\ntext", rc=2)
    run("reopen", "T-1", "--note", "oops", rc=2)
    run("edit", "T-1", "--set", "status=waiting", rc=2)
    run("edit", "T-1", "--status", "waiting", rc=2)
    assert path.read_bytes() == before
    run("wait-for-check", "T-1", "--steps", "Look for two pages")
    before = path.read_bytes()
    run("wait-for-check", "T-1", "--steps", "replace", rc=2)
    run("reopen", "T-1", "--note", " ", rc=2)
    run("handoff", "--next", "T-1", "--note", "next", "--force", rc=2)
    for args in (("--status", "done"), ("--set", "status=open"), ("--status", "active"), ("--next",),
                 ("--section", "Human check", ""), ("--set", "done=2026-01-01")):
        run("edit", "T-1", *args, rc=2)
    assert path.read_bytes() == before
    assert run("annotate", "T-1", "--title", "A note").startswith("N-1 ")
    run("wait-for-check", "N-1", "--steps", "test", rc=2)


def test_check_catches_malformed_waits_and_next_ignores_stale_pins(run, tmp_path):
    run("new", "T", "Keyboard shortcut")
    run("handoff", "--next", "T-1", "--note", "Original handoff", "--force")
    run("wait-for-check", "T-1", "--steps", "Change size")
    path = tmp_path / "todo/T-1.md"
    original = path.read_text()
    for bad in (original.replace("Change size", "  "), original + "\n## Human check\nDuplicate",
                original.replace("next = false", "next = true")):
        path.write_text(bad)
        assert "waiting" in run("check", rc=1)
        result = json.loads(run("next", "--format", "json"))
        assert not result["next"] and result["suggested"]["id"] == "T-2"
    path.write_text(original)
    run("check")


def test_revised_instructions_and_a_dropped_check_are_preserved(run):
    run("wait-for-check", "T-1", "--steps", "Use letter paper")
    run("edit", "T-1", "--section", "Human check", "Use A4")
    run("done", "T-1", "--drop", "--note", "Preview retired")
    card, = json.loads(run("show", "T-1", "--format", "json"))
    assert card["status"] == "dropped"
    assert all(text in card["body"] for text in ("Use letter paper", "Use A4", "Preview retired"))
    run("check")


def test_waiting_keeps_a_pinned_dependent_out_of_next_until_closure(run):
    run("new", "T", "Export", "--depends", "T-1", "--next")
    run("wait-for-check", "T-1", "--steps", "Try landscape")
    assert json.loads(run("next", "--format", "json"))["next"] == []
    run("done", "T-1", "--met", "all", "--note", "Reviewer checked landscape")
    assert json.loads(run("next", "--format", "json"))["next"][0]["id"] == "T-2"
