"""Read real Git revisions in disposable checkouts, including cards with no source files."""
from datetime import UTC, datetime
import json

import pytest

from agenda import cli, reviews
from agenda.conversations import Conversations
from agenda.query import Query
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.search import SearchIndex
from test_stale import git


def command(root, capsys, *args):
    assert cli.main([*args, "--dir", str(root / "todo")]) == 0
    return capsys.readouterr().out


def snapshot(root):
    return SearchIndex(Resolver(Reader(root / "todo")), Conversations())


def commit(root, monkeypatch, when):
    with monkeypatch.context() as env:
        env.setenv("GIT_COMMITTER_DATE", when)
        env.setenv("GIT_AUTHOR_DATE", when)
        git(root, "add", "-A")
        git(root, "commit", "-m", "Update records")


@pytest.fixture
def records(tmp_path, capsys, monkeypatch):
    root = tmp_path / "printing"
    root.mkdir()
    git(root, "init")
    command(root, capsys, "init", "--name", "press", "--kind", "T=work")
    with (root / "todo/todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "../records"\n')
    (root / "records").mkdir()
    (root / "records/0001-ink.md").write_text("# Ink\nUse blue.\n")
    (root / "records/0002-paper stock.md").write_text("# Stock\nUse linen.\n")
    command(root, capsys, "new", "T", "Order ink", "--decisions", "0001,0002", "--date", "2025-01-01")
    command(root, capsys, "new", "T", "Print proof", "--decisions", "0001", "--date", "2025-01-01")
    command(root, capsys, "new", "T", "Bind", "--date", "2025-01-01")
    commit(root, monkeypatch, "2025-01-01T23:00:00-02:00")
    return root


def test_edit_uses_commit_time_even_after_review_and_checkout(records, capsys, monkeypatch, tmp_path):
    root = records
    command(root, capsys, "edit", "T-1", "--note", "Check the quantity")
    commit(root, monkeypatch, "2025-01-07T12:00:00Z")
    command(root, capsys, "review", "T-1", "report", "--head", "HEAD", "--body", "Verified", "--who", "reader")
    commit(root, monkeypatch, "2025-01-08T12:00:00Z")
    clone = tmp_path / "copy"
    git(root, "clone", "--no-local", str(root), str(clone))
    index = snapshot(clone)
    now = datetime(2025, 1, 10, 12, tzinfo=UTC)
    assert index.find("has:review") and index.edits is None and index.drift is None
    hits = index.run(Query("edited:>=2025-01-02 sort:edited,id"), now)
    assert [h.source.id for h in hits] == ["T-2", "T-3", "T-1"]
    assert dict(hits[-1].sort_values)["edited"] == "2025-01-07T12:00:00+00:00"
    for expression in ("edited:<=3d", "since-edit:3d", "edited:2025-01-07"):
        assert [h.source.id for h in index.run(Query(expression), now)] == ["T-1"]
    assert index.drift is None and not index.stale_loaded
    row = next(r for r in index.rows if r.kind == "card" and r.values["id"] == "T-1")
    assert row.values["activity"] > row.values["edited"] > row.values["created"]


def test_edit_state_and_missing_history(records, capsys, monkeypatch):
    root = records
    command(root, capsys, "edit", "T-1", "--note", "Review ink")
    command(root, capsys, "new", "T", "Fresh", "--decisions", "0001")
    git(root, "add", "todo/T-1.md", "todo/T-4.md")
    command(root, capsys, "edit", "T-2", "--note", "Check proof")
    index = snapshot(root)
    assert [h.source.id for h in index.find("edit-state:modified has:edited")] == ["T-1", "T-2"]
    assert [h.source.id for h in index.find("edit-state:clean")] == ["T-3"]
    assert [h.source.id for h in index.find("edit-state:uncommitted -has:edited")] == ["T-4"]
    assert not index.find("id:T-4 decision-drift:no")
    index = snapshot(root)
    monkeypatch.setenv("PATH", "")
    assert len(index.find("edit-state:unknown")) == 4
    assert not index.find("-edited:2025-01-01") and not index.find("has:edited")
    assert not index.find("id:T-1 -decision-drift:yes")
    assert "unavailable" in command(root, capsys, "stale", "--diff", "T-1")


def test_one_line_drift_has_a_diff_and_a_separate_baseline_per_card(records, capsys, monkeypatch):
    root = records
    ink = root / "records/0001-ink.md"
    ink.write_text("# Ink\nUse gold.\n")
    assert not snapshot(root).find("stale:yes")
    assert "0001 edited" in command(root, capsys, "show", "T-1")
    assert "0001 edited" in command(root, capsys, "stale", "--decisions", "--min-lines", "9999")
    diff, = json.loads(command(root, capsys, "stale", "--diff", "T-1", "--format", "json"))
    assert "-Use blue.\n+Use gold." in diff["diff"] and diff["decision_drift"]
    assert "0002" not in diff["diff"]
    command(root, capsys, "edit", "T-2", "--note", "Use the current decision")
    commit(root, monkeypatch, "2025-01-02T01:00:00Z")  # Same second as the previous card edit.
    index = snapshot(root)
    hit, = index.find("decision-drift:yes changed-decision:0001")
    assert hit.source.id == "T-1" and "0001 edited" in hit.snippet
    assert index.preview(hit).text == diff["diff"]
    assert [h.source.id for h in index.find("decision-drift:no")] == ["T-2", "T-3"]
    assert "T-2" not in command(root, capsys, "stale", "--decisions")
    ink.write_text("# Ink\nUse blue.\n")
    assert [h.source.id for h in snapshot(root).find("decision-drift:yes")] == ["T-2"]


def test_moves_deletion_ambiguity_and_unreadable_records(records, capsys):
    root = records
    folder = root / "records"
    (folder / "0002-paper stock.md").unlink()
    (folder / "0001-ink.md").rename(folder / "0001-colour.md")
    row, = json.loads(command(root, capsys, "stale", "--diff", "T-1", "--format", "json"))
    assert [c["reason"] for c in row["changes"]] == ["moved", "deleted"]
    assert "--- records/0001-ink.md\n+++ records/0001-colour.md" in row["diff"]
    assert "-Use linen." in row["diff"]
    (folder / "0001-copy.md").write_text("Duplicate")
    index = snapshot(root)
    assert not index.find("id:T-2 decision-drift:no")
    assert not index.find("id:T-2 decision-drift:yes")
    assert index.find("id:T-1 decision-drift:yes")
    (folder / "0001-copy.md").unlink()
    (folder / "0001-colour.md").write_bytes(b"\x00")
    assert not snapshot(root).find("id:T-2 decision-drift:yes")


def test_history_is_shared_across_named_queries_and_pin_refresh(records, capsys, monkeypatch):
    root = records
    calls = []
    original = reviews.git_bytes

    def observe(folder, *args, **kwargs):
        calls.append(args)
        return original(folder, *args, **kwargs)

    monkeypatch.setattr(reviews, "git_bytes", observe)
    (root / "records/0001-ink.md").write_text("# Ink\nUse gold.\n")
    text = command(root, capsys, "query", "--ask", "old", "edited:2025-01-02", "--ask", "drift",
                   "decision-drift:yes", "--show", "edited,edit-state,decision-drift,changed-decision", "--format", "json")
    results = json.loads(text)
    assert results["old"]["total"] == 3 and results["drift"]["total"] == 2
    fields = results["drift"]["results"][0]["fields"]
    assert fields == {"edited": "2025-01-02T01:00:00+00:00", "edit-state": "clean",
                      "decision-drift": True, "changed-decision": ["0001"]}
    assert sum("log" in args for args in calls) == sum("status" in args for args in calls) == 1
    assert not any("ls-tree" in args for args in calls)
    index = snapshot(root)
    expr = "decision-drift:yes"
    previous = {hit.identity for hit in index.find(expr)}
    assert len(previous) == 2
    # A reader with a verified checkout can lose access to Git after the snapshot is created.
    index = snapshot(root)
    monkeypatch.setenv("PATH", "")
    assert index.pin_baseline(Query(expr), index.find(expr), previous) == previous


def test_reconsider_reasons_and_pin_arrivals(records, capsys, monkeypatch):
    from agenda.saved_searches import examples

    root = records
    for card in ("T-1", "T-3"):
        command(root, capsys, "edit", card, "--add", "files=ink.txt")
    ink = root / "ink.txt"
    ink.write_text("Blue\n")
    commit(root, monkeypatch, "2025-01-04T12:00:00Z")
    expr = Query(examples(False)["reconsider"])
    assert not snapshot(root).find("@reconsider")
    (root / "records/0001-ink.md").write_text("# Ink\nUse gold.\n")
    index = snapshot(root)
    earlier = index.pin_baseline(expr, index.find("@reconsider"), set())
    assert len(earlier) == 2
    ink.write_text("Gold\n" * 50)
    index = snapshot(root)
    hits = index.find("@reconsider")
    both, decision, files = sorted(hits, key=lambda hit: hit.source.id)
    assert "Source files changed" in both.snippet and "0001" in both.snippet
    assert both.decision_diff and "Use gold" in index.preview(both).text
    assert "0001" in decision.snippet and "Source" not in decision.snippet
    assert files.snippet == "Source files changed"
    seen = index.pin_baseline(expr, hits, earlier)
    assert seen - earlier == {files.identity}
    (root / "records/0001-ink.md").write_text("# Ink\nUse blue.\n")
    index = snapshot(root)
    remaining = index.pin_baseline(expr, index.find("@reconsider"), seen)
    assert remaining == {both.identity, files.identity}
    assert not index.find("id:T-2 stale:no")
    (root / "records/0001-ink.md").write_text("# Ink\nUse red.\n")
    index = snapshot(root)
    assert index.pin_baseline(expr, index.find("@reconsider"), remaining) - remaining == {decision.identity}
    index = snapshot(root)
    monkeypatch.setenv("PATH", "")
    assert index.pin_baseline(expr, index.find("@reconsider"), seen) == seen


def test_shallow_boundary_never_invents_an_edit(records, capsys, tmp_path, monkeypatch):
    (records / "records/0001-ink.md").write_text("Changed")
    commit(records, monkeypatch, "2025-01-05T00:00:00Z")
    clone = tmp_path / "shallow"
    git(records, "clone", "--no-local", "--depth=1", str(records), str(clone))
    index = snapshot(clone)
    assert not index.find("has:edited")
    assert not index.find("id:T-1 decision-drift:no")
    assert "unavailable" in command(clone, capsys, "stale", "--diff", "T-1")


def test_moved_directory_and_changed_text(records, capsys):
    (records / "records").rename(records / "policy")
    settings = records / "todo/todo.toml"
    settings.write_text(settings.read_text().replace("../records", "../policy"))
    (records / "policy/0001-ink.md").write_text("Changed")
    rows = json.loads(command(records, capsys, "stale", "--decisions", "--format", "json"))
    first, second = rows[0]["changes"]
    assert first["reason"] == "moved and edited" and first["after"] == "policy/0001-ink.md"
    assert second["reason"] == "moved" and second["before"] == "records/0002-paper stock.md"


def test_projects_do_not_share_card_or_decision_numbers(organization, reader_command, monkeypatch):
    for name in ("compiler", "library"):
        root = organization[name]
        with (root / "todo/todo.toml").open("a", encoding="utf8") as config:
            config.write('\n[decisions]\npath = "records"\n')
        (root / "todo/records").mkdir()
        (root / "todo/records/0001-format.md").write_text("Paper")
        reader_command("edit", "T-1", "--add", "decisions=0001", at=name, output=False)
        commit(root, monkeypatch, "2025-01-01T00:00:00Z")
    reader_command("office", "init", "studio")
    for name in ("compiler", "library"):
        reader_command("office", "join", "studio", "--as", name, at=name)
    (organization["library"] / "todo/records/0001-format.md").write_text("Linen")
    data = reader_command("query", "decision-drift:yes", "--office", "studio", "--show", "changed-decision")
    hit, = data["results"]
    assert hit["label"] == "library:T-1" and hit["fields"]["changed-decision"] == ["0001"]
