"""Compare the desktop reader with normal CLI reads on disposable repositories."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agenda import cli, state
from agenda.reader import MissingRecord, Reader, SourceUnavailable


@pytest.fixture
def run(reader_command):
    return reader_command


def protect(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Reader attempted a write")

    monkeypatch.setattr(state, "write", reject)
    monkeypatch.setattr(state, "publish", reject)
    monkeypatch.setattr(cli, "claim", reject)
    monkeypatch.setattr(cli, "IdBook", reject)


def records(organization):
    roots = [Path(os.environ["AGENDA_HOME"])]
    for project in ("compiler", "library", "editor"):
        roots.extend([organization[project] / "todo", organization[project] / ".git/agenda"])
    return {p: p.read_bytes() for root in roots for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts and p.suffix != ".lock"}


def test_unavailable_mail_is_not_an_empty_mailbox_or_a_missing_message(run, organization, monkeypatch):
    root = organization["compiler"] / "todo"
    before = records(organization)
    with monkeypatch.context() as checks:
        protect(checks)
        reader = Reader(root)
        assert reader.decisions() == []
        assert reader.card("T-1")["id"] == "T-1"
        with pytest.raises(MissingRecord):
            reader.card("T-404")
        with pytest.raises(SourceUnavailable):
            reader.threads()
        with pytest.raises(SourceUnavailable):
            reader.card("library:T-1")
        with pytest.raises(SourceUnavailable):
            Reader(root.parent / "absent")
        assert records(organization) == before
    run("mail", "init")
    active = Reader(root)
    assert active.threads() == []
    with pytest.raises(SourceUnavailable):
        active.threads("library:T-1")
    with pytest.raises(MissingRecord):
        active.thread("unknown")
    with pytest.raises(MissingRecord):
        active.thread(None)


def test_refresh_keeps_identity_and_rejects_unreadable_sources(organization, run):
    root = organization["compiler"] / "todo"
    first = Reader(root)
    original = first.card("T-1")
    run("edit", "T-1", "--title", "Updated proof", output=False)
    refreshed = Reader(root)
    assert first.project()["id"] == refreshed.project()["id"]
    assert first.card("T-1") == original
    assert refreshed.card("T-1")["title"] == "Updated proof"
    with pytest.raises(MissingRecord):
        refreshed.review("T-404")
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "absent"\n')
    with pytest.raises(SourceUnavailable):
        Reader(root).decisions()
    (root / "T-1.md").write_text("Incomplete edit")
    with pytest.raises(SourceUnavailable):
        Reader(root)


@pytest.mark.parametrize("connected", [False, True])
def test_card_decision_review_and_mail_match_cli(run, organization, monkeypatch, connected):
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-export.md").write_text("# CSV export\n\n## Not settled\n\nRow count?\n")
    run("edit", "T-1", "--add", "decisions=0001", output=False)
    run("review", "T-1", "report", "--event", "proof", "--head", "HEAD", "--who", "writer", "--body", "Verified")
    run("mail", "init")
    standalone = run("mail", "send", "T-1", "--to", "review", "--body", "Local proof")["id"]
    run("mail", "reply", standalone, "--body", "Checked")
    run("office", "init", "studio")
    identity = run("office", "join", "studio", "--as", "compiler")
    run("office", "join", "studio", "--as", "library", at="library")
    office = ("--office", "studio")
    private = run("mail", "send", "T-1", "--to", "library:main", "--body", "Shared proof", *office)["id"]
    run("office", "bind", "studio", "main", "--subscriber", "author")
    run("mail", "say", private, "--body", "Which copy?", *office, at="library")
    pending = run("office", "pending", "studio", "--subscriber", "author")
    assert len(pending) == 1
    options = office if connected else ()
    visible, hidden = (private, standalone) if connected else (standalone, private)
    before = records(organization)
    protect(monkeypatch)
    reader = Reader(root, office="studio" if connected else None)
    if connected:
        assert reader.project()["id"] == identity["id"]
    assert reader.cards() == run("list", "--all", *options)
    card = reader.card("T-1")
    assert card == run("show", "T-1", *options)[0]
    assert reader.decisions() == run("decisions")
    assert reader.review("T-1") == run("review", "T-1")
    assert reader.threads() == reader.threads("T-1") == run("mail", "threads", "T-1", *options)
    assert reader.thread(visible) == run("mail", "thread", visible, *options)
    with pytest.raises(MissingRecord):
        reader.thread(hidden)
    card["decisions"].clear()
    assert reader.card("T-1")["decisions"] == ["0001"]
    assert records(organization) == before
    assert run("office", "pending", "studio", "--subscriber", "author") == pending


def test_base_commands_and_help_do_not_need_qt(organization):
    subprocess.run([sys.executable, "-IB", "-c", """
import sys
from agenda import cli, reader
assert cli.main(['list']) == 0
assert cli.main(['query', '@morning']) == 0
for args in (['--help'], ['query', '--help']):
    try:
        cli.main(args)
    except SystemExit as exc:
        assert exc.code == 0
assert not {'PySide6', 'agenda.gui', 'markdown_it', 'pygments'} & sys.modules.keys()
"""], cwd=organization["compiler"], capture_output=True, check=True)


def test_round_visibility_is_fixed_to_the_selected_participant(run, organization):
    run("office", "init", "studio")
    for project in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
    office = ("--office", "studio")
    first = run("mail", "send", "T-1", "--to", "library:main", "--body", "First round", *office)["id"]
    second = run("mail", "send", "T-1", "--to", "editor:main", "--thread", first, "--body", "Second round", *office)["id"]
    run("mail", "associate", second, "T-1", *office, at="editor")
    reply = run("mail", "reply", second, "--body", "Ready", *office, at="editor")["id"]
    root = organization["editor"] / "todo"
    reader = Reader(root, office="studio")
    assert reader.cards("compiler") == run("list", "--all", "--project", "compiler", *office, at="editor")
    assert reader.review("compiler:T-1") == run("review", "T-1")
    assert reader.decisions("compiler") == []
    assert reader.project("compiler")["id"] != reader.project()["id"]
    assert reader.card("compiler:T-1") == run("show", "compiler:T-1", *office, at="editor")[0]
    assert [r["id"] for r in reader.card("compiler:T-1")["correspondence"]] == [second]
    assert reader.threads() == reader.threads("T-1") == reader.threads("compiler:T-1")
    assert [r["id"] for r in reader.threads()] == [second]
    assert [r["id"] for r in reader.thread(reply)] == [second, reply]
    assert reader.thread(second) == run("mail", "thread", second, *office, at="editor")
    assert reader.threads()[0]["thread"] == first
    with pytest.raises(MissingRecord):
        reader.thread(first)
    organization["compiler"].rename(root.parent.parent / "away")
    fresh = Reader(root, office="studio")
    with pytest.raises(SourceUnavailable):
        fresh.card("compiler:T-1")
    assert fresh.card("T-1")["id"] == "T-1"
    assert fresh.thread(second) == reader.thread(second)


def test_card_filters_match_list_in_priority_order(run, organization):
    run("new", "T", "Urgent", "--priority", "1", output=False)
    run("new", "T", "Verify", "--priority", "2", output=False)
    run("edit", "T-1", "--status", "active", output=False)
    run("done", "T-2", "--note", "Verified", output=False)
    run("wait-for-check", "T-3", "--steps", "Read the proof", output=False)
    reader = Reader(organization["compiler"] / "todo")
    for status in (None, "any", *cli.STATUSES):
        options = ("--status", status) if status else ()
        assert reader.cards(status=status, kinds=["T"], max_priority=2) == run(
            "list", *options, "--kind", "T", "--max-priority", "2")
    assert reader.cards(status=None) == run("list")
