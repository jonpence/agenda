"""Use disposable records to exercise real relationships, dates and visibility."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import subprocess

import pytest

from agenda.conversations import Conversations
from agenda.query import FIELDS, Query, QueryError
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.saved_searches import SavedSearches
from agenda.search import SearchIndex


def snapshot(repos, name="compiler", office=None, mail=False):
    reader = Reader(repos[name] / "todo", office=office)
    return SearchIndex(Resolver(reader), Conversations(reader.threads() if office or mail else ()))


@pytest.mark.parametrize("text", ["priorty:high", "sort:body", "priority:3..1", 'body:"bad', "status:broken",
                                  "priority:<", "created:2025-02-29", "type:card OR", "type:card ()", "has:bad",
                                  "type:card (open", "type:card )", "idle:4", "sort:bad", "query: OR a"])
def test_errors_never_broaden_queries(text):
    with pytest.raises(QueryError):
        Query(text)


def test_plain_queries_and_grouping():
    for text in ("two words", "press:T-12", "T-1", "press:0001", "two OR three"):
        assert Query(text).literal == text
    assert Query("literal: type:card").literal == "type:card"
    assert Query("review:T-1", ("review",)).literal == "review:T-1"
    q = Query('type:card (status:open OR status:active) "red ink" sort:-priority,created')
    assert q.sort == ["-priority", "created"]
    assert len(q.filters()) == 3
    assert q.filters()[1][1] == ["type:card", '"red ink"']
    assert Query("query: a OR b").expression(extra="priority:2") == "( a OR b ) priority:2"


def test_scoped_ids_and_explicit_field_intent():
    scope = ("press", "blocker")
    for text in ("press:T-1", "PRESS:0001", "blocker:T-1"):
        assert Query(text, scope).literal == text
    assert Query("query: blocker:T-1", scope).terms[0].key == "blocker"
    assert Query("blocker:T-1 status:open", scope).terms[0].key == "blocker"
    assert Query("literal:blockr:T-1", scope).literal == "blockr:T-1"
    assert Query("depends:T-1", scope).terms[0].key == "depends"
    assert Query("-blocker:T-1", scope).terms[0].negative
    for text in ("blockr:T-1", "blockr:0001", "off.line:T-1"):
        with pytest.raises(QueryError, match="scope.*literal:"):
            Query(text, scope)
    for text in ("blockr:T-1 status:open", "query: blockr:T-1"):
        with pytest.raises(QueryError, match="Try blocker:"):
            Query(text, scope)


def test_accepted_check_changes_readiness_and_sole_blocker_counts(organization, reader_command):
    run = reader_command
    run("new", "T", "Strict", "--depends", "T-1", output=False)
    run("new", "T", "Export", "--depends", "T-1", "--accept-waiting", "T-1", output=False)
    assert snapshot(organization).find("unblocks:2")[0].source.id == "T-1"
    run("wait-for-check", "T-1", "--steps", "Try portrait", output=False)
    find = snapshot(organization).find
    view = Reader(organization["compiler"] / "todo").overview()
    assert [r["card"] for r in view.rows["turns"]] == ["T-3"]
    assert [r["card"] for r in view.rows["blocked"]] == ["T-2"]
    assert [h.source.id for h in find("ready:yes accept-waiting:T-1")] == ["T-3"]
    assert [h.source.id for h in find("blocker:T-1")] == ["T-2"]
    assert [h.source.id for h in find("unblocks:1")] == ["T-1"]
    run("edit", "T-3", "--status", "active", output=False)
    run("reopen", "T-1", "--note", "Clipped", output=False)
    find = snapshot(organization).find
    assert [h.source.id for h in find("at-risk:T-1 has:at-risk blocked:yes")] == ["T-3"]
    assert [h.source.id for h in find("unblocks:2")] == ["T-1"]


def test_cards_sections_decisions_notes_and_ordering(organization, reader_command):
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as f:
        f.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-paper.md").write_text("# Paper\n\n## Not settled\n\n- Cotton weight\n")
    run("new", "T", "Print", "--depends", "T-1", "--decisions", "0001", "--priority", "1",
        "--description", "Review T-1", "--accept", "Keep the red ink", "--size", "S", output=False)
    run("new", "T", "Cover", "--depends", "T-1", "T-2", "--priority", "2", output=False)
    run("annotate", "T-2", "--title", "Finish", "--note", "Review the foil", "--author", "press", output=False)
    index = snapshot(organization)
    find = index.find
    assert [h.source.id for h in find("type:card sort:priority,-created")] == ["T-2", "T-3", "T-1"]
    assert [h.source.id for h in find("type:card sort:-size,priority")] == ["T-2", "T-3", "T-1"]
    assert [h.source.id for h in find("type:card sort:size,priority")] == ["T-2", "T-3", "T-1"]
    assert [h.source.id for h in find("priority:1..2 -size:M")] == ["T-2"]
    assert [h.source.id for h in find("priority:1..2 -has:size")] == ["T-3"]
    assert [h.source.id for h in find("ready:yes unblocks:1 backlinks:>=3")] == ["T-1"]
    assert len(find("has:blocker blocked:yes depends:T-1")) == 2
    hit, = find('mentions:T-1 criteria:"red ink" decision:0001')
    assert hit.original[slice(*hit.span)] == "red ink"
    note, = find("type:annotation author:press card:T-2 foil")
    assert index.preview(note).text == "Review the foil" and note.field == "N-1"
    assert not find("type:annotation mentions:T-1")
    assert not find("type:annotation backlinks:>=0")
    assert not find("type:card foil")
    question, = find("type:decision has:unsettled cited-by:T-2 unsettled:cotton")
    assert question.original[slice(*question.span)] == "Cotton"
    pytest.importorskip("markdown_it")
    heading, = find('type:decision heading:"Not settled"')
    assert heading.original[slice(*heading.span)] == "Not settled"


def test_negative_text_includes_empty_applicable_sections_only(organization, reader_command):
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-ink.md").write_text("# Ink\n")
    run("new", "T", "With notes", "--note", "Merged yesterday", "--size", "M", output=False)
    run("new", "T", "Different notes", "--note", "Tested", "--size", "S", output=False)
    run("new", "T", "Omitted section", output=False)
    path = root / "T-4.md"
    path.write_text(path.read_text().split("## Notes")[0])
    index = snapshot(organization)

    def ids(expr):
        return {h.source.id for h in index.find(expr)}

    assert ids("notes:merged") == {"T-2"}
    assert ids("-notes:merged") == {"T-1", "T-3", "T-4"}
    assert ids("has:notes -notes:merged") == {"T-3"}
    assert ids("-has:notes") == {"T-1", "T-4"}
    assert ids("-size:M") == {"T-3"}
    assert ids("-unsettled:ink") == {"0001"}
    assert ids("type:decision -notes:merged") == set()
    decision = next(row for row in index.rows if row.kind == "decision")
    decision.unknown = (*decision.unknown, "unsettled")
    assert not ids("-unsettled:ink") and not ids("-has:unsettled")
    SavedSearches(index.resolver).change("pending", query="type:card (-notes:merged OR size:S) sort:id")
    assert [row["id"] for row in run("query", "@pending")["results"]] == ["T-1", "T-3", "T-4"]


def test_file_separators_are_local_to_exact_path_matching(organization, reader_command):
    run = reader_command
    run("new", "T", "Layout", "--files", "src/new page/proof.py", output=False)
    run("new", "T", "Other", "--files", "src/new page/proof.py.old", output=False)
    run("review", "T-1", "round", "--who", "reader", "--event", "first", "--body", "Review",
        "--base", "HEAD", "--head", "HEAD", "--scope", "Layout", "--checks", "Print", "--omitted", "Screen")
    run("review", "T-1", "finding", "--who", "reader", "--event", "spacing", "--body", "Margin",
        "--round", "first", "--severity", "high", "--file", "src/new page/proof.py", "--line", "2", "--expected", "Gap")
    index = snapshot(organization)
    needle = r'file:"src\new page\proof.py"'
    for query in (needle, r'file:"src\new page/PROOF.py"', 'file:"src/new page/proof.py"'):
        assert {h.source.id for h in index.find(query)} == {"T-2", "spacing"}
    assert [h.source.id for h in index.find("type:card -" + needle)] == ["T-3"]
    assert not index.find('file:"new page/proof.py"')
    for text in (r'path:"src\new page/"', 'file:*.py', 'file:"src/new page/?????.py"'):
        assert {h.source.id for h in index.find(text + " -file:*.old")} == {"T-2", "spacing"}
    assert index.suggestions("path") == ["src/", "src/new page/"]
    assert Query("literal: " + needle).literal == needle
    assert not Query(r"title:src\layout").terms[0].test("src/layout")
    assert Query("file:src/layout").terms[0].test(r"src\layout")
    SavedSearches(index.resolver).change("proof", query=needle)
    assert {h["id"] for h in run("query", "@proof")["results"]} == {"T-2", "spacing"}


def test_path_and_file_patterns_match_declared_paths_only(organization, reader_command):
    run = reader_command
    for files in (["src/layout/ink.toml"], [r"src\layout\paper/ink.TOML"],
                  ["src/layouts/ink.toml"], ["src/layout/page.py", "docs/ink.toml"], ["ink.toml"]):
        run("new", "T", "Print", "--files", *files, output=False)
    index = snapshot(organization)

    def ids(text):
        return {h.source.id for h in index.find(text)}

    assert ids("path:src/layout/") == ids(r"path:SRC\layout") == {"T-2", "T-3", "T-5"}
    assert ids("file:src/layout/*.toml") == {"T-2"}
    assert ids("file:ink.toml") == {"T-6"}
    assert ids('file:"*.toml"') == ids("has:path") == {"T-2", "T-3", "T-4", "T-5", "T-6"}
    assert ids("-has:path") == {"T-1"}
    assert ids("-path:src/layout") == {"T-4", "T-6"}
    assert ids("-file:*.py") == {"T-2", "T-3", "T-4", "T-6"}
    assert ids("path:src/layout file:*.toml") == {"T-2", "T-3", "T-5"}
    glob = r"file:src\layout/**/i?k.toml"
    assert ids(glob) == {"T-2", "T-3"}
    SavedSearches(index.resolver).change("inks", query=glob)
    assert {r["id"] for r in run("query", "@inks")["results"]} == ids(glob)


def test_path_scope_keeps_identical_declarations_in_different_projects_distinct(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
        run("new", "T", "Print", "--files", "src/ink.py", at=project, output=False)
    for term in ("path:src/", "file:src/**/*.py"):
        def labels(text):
            return {r["label"] for r in run("query", text, "--office", "studio")["results"]}
        assert labels(term) == {"compiler:T-2", "editor:T-2"}
        assert labels("project:editor " + term) == {"editor:T-2"}


def test_overlap_counts_before_filtering_and_claims(organization, reader_command):
    from agenda import cli

    run = reader_command
    for files in (["src/layout/ink.py", "src/layout/INK.py", "book.txt"],
                  [r"SRC\layout", "book.txt"], ["src/layout/copy.py"], ["src/layouts/ink.py"],
                  ["cover.txt"], ["book.txt"], ["src/*.py"]):
        run("new", "T", "Print", "--files", *files, output=False)
    run("edit", "T-3", "--status", "active", output=False)
    run("done", "T-7", "--note", "Printed", output=False)
    # A different worktree can hold live claims while this copy still reads open.
    backlog = cli.Backlog(str(organization["compiler"] / "todo"))
    cli.claim(backlog, "T-6", "first", ["book.txt"])
    cli.claim(backlog, "T-6", "second", ["book.txt"])
    cli.claim(backlog, "T-1")
    index = snapshot(organization)

    def ids(text):
        return {h.source.id for h in index.find(text)}

    assert ids("shares-files:t-2") == {"T-3", "T-6", "T-7"}
    assert ids("-shares-files:compiler:T-2") == {"T-4", "T-5"}
    assert ids("shares-path:T-2") == {"T-3", "T-4", "T-6", "T-7"}
    assert ids("-shares-path:T-2") == {"T-5"}
    assert ids("shares-files:T-3 -shares-files:T-6") == {"T-4"}
    assert ids("ready:yes conflicts:2 overlaps:2") == {"T-2"}
    assert ids("overlaps:0 ready:yes") == ids("ready:yes -overlaps:>0") == {"T-5"}
    assert ids("-has:overlaps") == ids("-has:shares-path") == {"T-1", "T-8"}
    assert not ids("ready:yes unscoped:0")
    assert ids("unscoped:0") == {"T-1"}
    assert ids("unscoped:1 conflicts:0") == {"T-5"}
    assert "T-1" not in index.suggestions("shares-files")
    with pytest.raises(QueryError, match="relative files"):
        index.find("-shares-path:T-1")
    with pytest.raises(QueryError, match="unavailable"):
        index.find("ready:yes OR -shares-files:T-99")
    with pytest.raises(QueryError, match="Cannot sort"):
        Query("sort:shares-path")
    result = run("query", "ready:yes sort:-conflicts,overlaps,unscoped", "--limit", "1")
    row, = result["results"]
    assert row["id"] == "T-2" and row["sort_values"] == dict(conflicts=2, overlaps=2, unscoped=1)


def test_overlap_chain_and_partial_declarations(organization, reader_command):
    run = reader_command
    for files in (["a"], ["a", "b"], ["b"], ["b", "../outside"], ["c"]):
        run("new", "T", "Print", "--files", *files, output=False)
    run("wait-for-check", "T-3", "--steps", "Inspect the proof", output=False)
    run("edit", "T-5", "--status", "active", output=False)
    index = snapshot(organization)
    # A partial list can establish a collision but never prove two cards disjoint.
    assert {h.source.id for h in index.find("shares-files:T-4")} == {"T-3", "T-5"}
    assert {h.source.id for h in index.find("shares-files:T-3")} == {"T-2", "T-4", "T-5"}
    assert {h.source.id for h in index.find("shares-path:T-2")} == {"T-3"}
    assert {h.source.id for h in index.find("-shares-path:T-2")} == {"T-4", "T-6"}
    assert [h.source.id for h in index.find("overlaps:1 conflicts:0")] == ["T-2"]
    assert [h.source.id for h in index.find("overlaps:2 conflicts:1")] == ["T-4"]
    assert [h.source.id for h in index.find("overlaps:0 unscoped:1")] == ["T-6"]
    assert {h.source.id for h in index.find("-has:conflicts")} == {"T-1", "T-5"}


def test_distinct_incoming_sources_across_projects(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "editor"):
        root = organization[project] / "todo"
        with (root / "todo.toml").open("a", encoding="utf8") as f:
            f.write('\n[decisions]\npath = "records"\n')
        (root / "records").mkdir()
        (root / "records/0001-paper.md").write_text("# Stock\n\ncompiler:T-1 and compiler:T-1\n")
        run("office", "join", "studio", "--as", project, at=project)
        run("new", "T", "Print", "--description", "compiler:T-1 twice compiler:T-1",
            "--decisions", "0001", at=project, output=False)
    run("edit", "T-2", "--add", "depends=T-1", "--status", "active", output=False)
    run("wait-for-check", "T-2", "--steps", "Check", at="editor", output=False)
    run("edit", "T-1", "--section", "Description", "Self-link to T-1", output=False)
    run("new", "T", "Old T-1", output=False)
    run("edit", "T-3", "--status", "done", output=False)
    run("annotate", "T-1", "--title", "Reference", "--note", "T-3", "--author", "desk", output=False)
    index = snapshot(organization, office="studio")
    hit, = index.find("backlinks:>=7 live-backlinks:2 decision-backlinks:2")
    assert hit.label == "compiler:T-1"
    fields = "live-backlinks,decision-backlinks,linking-card,linking-decision"
    report = run("query", "type:card id:compiler:T-1", "--office", "studio", "--show", fields)
    assert report["results"][0]["fields"] == {
        "live-backlinks": 2, "decision-backlinks": 2,
        "linking-card": ["compiler:T-2", "editor:T-2"], "linking-decision": ["compiler:0001", "editor:0001"]}
    assert "compiler:T-2, editor:T-2" in hit.snippet
    assert "compiler:0001, editor:0001" in index.preview(hit).text
    assert index.find("type:card sort:-live-backlinks")[0].label == hit.label
    assert index.find("type:card sort:-decision-backlinks")[0].label == hit.label
    assert index.find("id:compiler:T-3 type:card live-backlinks:0")
    assert len(index.find("type:decision live-backlinks:1")) == 2
    assert index.find("type:card linking-card:editor:T-2 linking-decision:compiler:0001")
    live = 'type:card links-to:"compiler:T-1" (status:open OR status:active OR status:waiting)'
    assert sorted(h.label for h in index.find(live)) == report["results"][0]["fields"]["linking-card"]
    decisions = run("query", "type:decision links-to:compiler:T-1", "--office", "studio", "--show", "links-to")
    assert [r["fields"]["links-to"] for r in decisions["results"]] == [["compiler:T-1"]] * 2
    assert {h.label for h in index.find("links-to:editor:0001")} == {"editor:T-2"}
    assert index.find("status:done links-to:compiler:T-1")
    assert not index.find("links-to:compiler:T-3")  # Only an annotation mentions T-3.
    organization["editor"].rename(organization["editor"].with_name("offline"))
    partial = snapshot(organization, office="studio")
    assert not partial.find("live-backlinks:>=0 OR decision-backlinks:>=0")
    assert not partial.find("-live-backlinks:2 OR -linking-decision:editor:0001")
    assert all(h.sort_values[0][1] is None for h in partial.find("type:card sort:live-backlinks"))


def test_overlap_projects_and_unavailable_targets(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
        for path in ("src/page.py", "src/", "another.txt"):
            run("new", "T", "Print", "--files", path, at=project, output=False)
    index = snapshot(organization, "compiler", "studio")
    assert [h.label for h in index.find("shares-files:T-2")] == ["compiler:T-3"]
    assert [h.label for h in index.find("shares-files:EDITOR:T-2")] == ["editor:T-3"]
    assert [h.label for h in index.find("-shares-files:editor:T-2")] == ["editor:T-4"]
    assert len(index.find("overlaps:1")) == 4
    assert len(index.find("overlaps:0")) == 2
    assert "editor:T-2" in index.suggestions("shares-path")
    organization["editor"].rename(organization["editor"].with_name("offline"))
    partial = snapshot(organization, "compiler", "studio")
    assert "editor" in partial.unavailable
    assert [h.label for h in partial.find("overlaps:0")] == ["compiler:T-4"]
    with pytest.raises(QueryError, match="unavailable"):
        partial.find("-shares-files:editor:T-2")


def test_file_pattern_boundaries_and_literal_metacharacters():
    def matches(text, name):
        return Query(text).terms[0].test(name)

    assert matches("path:src/layout/", "src/layout")
    assert not matches("path:src/layout/", "src/layouts")
    assert matches("file:**/src/**/test?.py", "a/src/src/b/test2.py")
    assert not matches("file:**/src/**/test?.py", "a/src/test12.py")
    assert matches("file:src/[id]/*.py", "src/[id]/test.py")
    assert not matches("file:src/[id]/*.py", "src/i/test.py")
    assert matches("file:=src/*.py", "src/*.py")
    assert not matches("file:=src/*.py", "src/test.py")
    assert not matches("title:*.py", "test.py")
    for bad in ("path:/", "path:src/*"):
        with pytest.raises(QueryError, match="literal path"):
            Query(bad)


def test_review_fix_is_unresolved_until_verified(organization, reader_command):
    def event(kind, ident, *args):
        reader_command("review", "T-1", kind, "--who", "reviewer", "--event", ident, "--body", "Report", *args)

    event("round", "first", "--base", "HEAD", "--head", "HEAD", "--scope", "Data",
          "--checks", "Small input", "--omitted", "Large batches")
    event("finding", "last-row", "--round", "first", "--severity", "high", "--file", "input.txt",
          "--line", "101", "--expected", "Keep the final record")
    event("fix", "fixed", "--head", "HEAD", "--finding", "last-row")
    index = snapshot(organization)
    hit, = index.find('unresolved:yes disposition:"awaiting recheck" severity:high line:>=100 expected:final')
    assert hit.source.id == "last-row" and hit.original[slice(*hit.span)] == "final"
    assert index.find("checks:small omitted:large scope:data has:revision")
    event("recheck", "checked", "--head", "HEAD", "--finding", "last-row", "--result", "pass")
    current = snapshot(organization)
    assert not current.find("unresolved:yes")
    assert current.find("disposition:verified unresolved:no")
    assert current.find("result:pass finding:last-row")


def test_mail_terms_apply_to_the_same_visible_letter_and_round(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    args = ("--office", "studio")

    def ask(body, *extra, to="editor:main"):
        return run("mail", "send", "T-1", "--to", to, "--body", body, *extra, *args)["id"]

    hidden = ask("Secret opening", "--who", "hidden-author", to="library:main")
    first = ask("First proof", "--thread", hidden)
    run("mail", "reply", first, "--body", "Approved", *args, at="editor")
    second = ask("More paper?\nCheck the fold.", "--thread", hidden)
    follow = run("mail", "say", second, "--body", "Which edition?", *args, at="editor")["id"]
    index = snapshot(organization, "editor", "studio")
    assert hidden not in repr(index.rows)
    assert "hidden-author" not in index.suggestions("author")
    assert not index.find("type:request waiting:us proof")
    assert not index.find("type:thread waiting:us proof")
    assert not index.find("type:thread from:compiler:main edition")
    hit, = index.find("type:request waiting:us direction:incoming fold messages:2 sort:created")
    assert hit.source.id == second and index.preview(hit).text.endswith("fold.")
    message, = index.find("type:message from:editor:main role:followup waiting:us edition")
    assert message.source.id == follow
    thread, = index.find("type:thread rounds:2 messages:4 edition")
    assert thread.source.id == follow and thread.result_id == first
    assert index.preview(thread).text == "Which edition?"
    assert len(index.find("type:request response-time:>=0s answered:yes")) == 1
    assert len(index.find("type:card has:mail")) == 1
    assert len(index.find("type:request waiting:us OR type:card ready:yes")) == 4
    assert not index.find("type:request waiting:them")
    assert index.suggestions("from") == ["compiler:main", "editor:main"]
    assert len(index.find("type:request subject:paper")) == 1
    assert len(index.find("type:request sort:-activity")) == 2
    assert index.find("type:request sort:-activity")[0].source.id == second
    assert index.find("type:message sort:created")[0].source.id == first
    assert len(index.find("type:message inbox:editor:main card:compiler:T-1")) == 4
    for key in FIELDS:
        assert hidden not in index.suggestions(key)


def test_relative_dates_refresh_and_standalone(organization, reader_command):
    run = reader_command
    run("mail", "init")
    run("mail", "send", "T-1", "--to", "press", "--body", "Cover")
    index = snapshot(organization, mail=True)
    now = datetime.now(UTC)
    q = Query("type:request idle:>3d age:<1w")
    assert not index.run(q, now)
    assert len(index.run(q, now + timedelta(days=4))) == 1
    assert len(index.find("type:request answered:no to:press")) == 1
    with pytest.raises(QueryError, match="Standalone"):
        index.find("waiting:them")
    assert len(index.find(f"type:request created:{now.date()}")) == 1


def test_saved_queries_are_explicit_scoped_and_checked(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library"):
        run("office", "join", "studio", "--as", name, at=name)
    first, second = [SavedSearches(snapshot(organization, name, "studio").resolver) for name in ("compiler", "library")]
    assert first.read() == first.defaults and not Path(first.path).exists()
    original = first.defaults["morning"]
    first.change("@morning", query="desk:yes", previous=("morning", original))
    second.change("morning", query="waiting:us", previous=("morning", original))
    assert SavedSearches(snapshot(organization, "compiler", "studio").resolver).read() == first.defaults | {"morning": "desk:yes"}
    with pytest.raises(QueryError, match="exists"):
        first.change("Morning", query="sort:created")
    first.change("early", query="desk:yes", previous=("morning", "desk:yes"))
    with pytest.raises(QueryError, match="changed"):
        first.change("morning", query="desk:no", previous=("morning", "desk:yes"))
    first.change(None, previous=("early", "desk:yes"))
    assert "morning" not in first.read() and second.read() == second.defaults | {"morning": "waiting:us"}
    first.restore_missing()
    assert first.read() == first.defaults
    run("mail", "init")
    local = SavedSearches(snapshot(organization, mail=True).resolver)
    assert local.read() == local.defaults and local.path != first.path
    local.change("papers", query="type:request sort:-created")
    assert "Check release" not in Path(local.path).read_text()
    current = snapshot(organization, mail=True).resolver
    current.reader._mail_identity = "0"*32
    assert SavedSearches(current).read() == local.defaults
    organization["library"].rename(organization["library"].with_name("offline"))
    partial = snapshot(organization, "compiler", "studio")
    assert "library" in partial.unavailable
    assert not partial.find("project:library") and not partial.find("unblocks:0")
    assert "library" not in partial.suggestions("project")
    assert partial.find("type:card project:compiler")


def test_revisit_measures_age_from_filing_and_uses_current_blockers(organization, reader_command):
    run = reader_command
    for title, priority, day in (("Later", 5, 3), ("Earlier", 3, 1), ("Urgent", 2, 2), ("Boundary", 4, 6)):
        run("new", "T", title, "--priority", str(priority), "--date", f"2026-05-{day:02d}",
            "--depends", "T-1", output=False)
    run("new", "T", "Independent", "--priority", "3", "--date", "2026-05-01", output=False)
    run("new", "T", "Closed", "--priority", "3", "--date", "2026-05-01", "--depends", "T-1", output=False)
    run("done", "T-7", "--note", "Finished", output=False)

    def matches():
        index = snapshot(organization)
        query = SavedSearches(index.resolver).read()["revisit"]
        return [h.source.id for h in index.run(Query(query), datetime(2026, 5, 20, tzinfo=UTC))]

    assert matches() == []
    run("done", "T-1", "--note", "Ready", output=False)
    assert matches() == ["T-3", "T-2"]


def test_examples_are_usable_without_writing_and_preserve_existing_aliases(organization, reader_command):
    from agenda import state

    run = reader_command
    run("mail", "init")
    run("mail", "send", "T-1", "--to", "press", "--body", "Fold?")
    local = snapshot(organization, mail=True)
    run("office", "init", "studio")
    for name in ("compiler", "library"):
        run("office", "join", "studio", "--as", name, at=name)
    run("mail", "send", "T-1", "--to", "library:main", "--body", "Proof?", "--office", "studio")
    for index in (local, snapshot(organization, "compiler", "studio"), snapshot(organization, "library", "studio")):
        store = SavedSearches(index.resolver)
        for query in store.read().values():
            index.find(query)
        assert not Path(store.path).exists()
        items = store.read()
        assert bool(index.find(items["morning"])) == (index.resolver.local != "compiler")
        assert ("reply" in items) == bool(index.resolver.office)
        assert {"unblock", "stale", "questions", "revisit", "reconsider"} <= items.keys()
        with state.locked(store.path):
            state.write(store.path, {"queries": {"morning": "desk:check", "paper": "cotton", "revisit": "ink", "reconsider": "paper"}})
        assert store.read()["morning"] == "desk:check"
        store.change(None, previous=("checks", items["checks"]))
        reopened = SavedSearches(index.resolver)
        assert "checks" not in reopened.read()
        reopened.restore_missing()
        assert reopened.read() == items | {"morning": "desk:check", "paper": "cotton", "revisit": "ink", "reconsider": "paper"}
        assert items["findings"] not in Path(store.path).read_text()


def test_staleness_is_lazy_and_unknown_is_not_no(organization, reader_command):
    root = organization["compiler"]
    reader_command("edit", "T-1", "--add", "files=proof.txt", output=False)
    proof = root / "proof.txt"
    proof.write_text("print")
    for args in (("add", "."), ("commit", "-m", "Add proof")):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                       cwd=root, check=True, capture_output=True)
    proof.unlink()
    reader_command("new", "T", "Uncommitted", output=False)
    index = snapshot(organization)
    assert index.find("file:proof.txt") and not index.stale_loaded
    assert [h.source.id for h in index.find("stale:yes")] == ["T-1"]
    assert not index.find("stale:no")


def test_unseen_is_a_visit_sort_with_leftmost_precedence(organization, reader_command):
    for name in ("Plates", "Folio", "Archive"):
        reader_command("new", "T", name, output=False)
    index = snapshot(organization)
    for row in index.rows:
        if row.kind == "card":
            day = 1 if row.values["id"] in {"T-1", "T-3"} else 2
            row.values["created"] = datetime(2026, 1, day, tzinfo=UTC)
    arrivals = {hit.identity for hit in index.find("type:card") if hit.source.id in {"T-3", "T-4"}}

    def ids(order, current=arrivals):
        hits = index.run(Query("type:card sort:" + order), arrivals=current)
        return [h.source.id for h in hits]

    assert ids("unseen,created") == ["T-3", "T-4", "T-1", "T-2"]
    assert ids("created,unseen") == ["T-3", "T-1", "T-4", "T-2"]
    assert ids("-unseen,created") == ["T-1", "T-2", "T-3", "T-4"]
    assert ids("unseen,created", ()) == ids("created") == ["T-1", "T-3", "T-2", "T-4"]
    with pytest.raises(QueryError):
        Query("unseen:yes")


def test_compose_groups_sort_and_literal_names(organization, reader_command):
    from agenda.saved_searches import resolve
    reader_command("new", "T", "Blue paper", output=False)
    reader_command("new", "T", "Green paper", output=False)
    index = snapshot(organization)
    resolver = index.resolver
    store = SavedSearches(resolver)
    store.change("colors", query="title:blue OR title:green sort:-id")
    store.change("blue", query="Blue paper")
    store.change("short", query="@colors -title:green sort:id")
    store.change("all", query="(@short OR @colors OR @blue) sort:id")
    assert resolve("@colors", resolver).sort == ["-id"]
    assert resolve("@colors type:card", resolver).sort == []
    assert [h.source.id for h in index.find("@colors -title:blue")] == ["T-3"]
    assert [h.source.id for h in index.find("@ALL")] == ["T-2", "T-3"]
    assert [h.source.id for h in index.find("@all sort:-id")] == ["T-3", "T-2"]
    assert [h.source.id for h in index.find("@blue type:card")] == ["T-2"]
    assert resolve("proof@example.invalid", resolver).literal == "proof@example.invalid"
    assert resolve("literal: @missing", resolver).literal == "@missing"
    mixed = resolve('(@blue OR "@missing") title:@missing proof@example.invalid', resolver)
    assert [term.value for term in mixed.terms] == ["Blue paper", "@missing", "@missing", "proof@example.invalid"]
    assert "@blue" in mixed.expression(extra="type:card") and "@blue" not in mixed.text
    store.change("literal", query="literal: @blue")
    assert resolve("@literal type:card", resolver).terms[0].value == "@blue"
    with pytest.raises(QueryError, match="one sort"):
        resolve("@all sort:id sort:priority", resolver)


def test_compose_validates_graph_before_writing_and_on_read(organization):
    from agenda import state
    from agenda.saved_searches import resolve
    resolver = snapshot(organization).resolver
    store = SavedSearches(resolver)
    store.change("base", query="type:card")
    store.change("first", query="@base priority:1")
    store.change("second", query="(@BASE OR @first)")
    store.change("order", query="sort:created")
    path = Path(store.path)
    original = path.read_bytes()
    for name, query, err in (("base", "@second", "cycle"), ("new", "type:card", "@first, @second"),
                             (None, None, "@first, @second"), ("base", "@gone", "@gone"),
                             ("base", "sort:id", "filter or text")):
        with pytest.raises(QueryError, match=err):
            store.change(name, query=query, previous=("base", "type:card"))
        assert path.read_bytes() == original
    with pytest.raises(QueryError, match="too large"):
        store.change("big", query=" OR ".join(["@second"] * 40))
    with pytest.raises(QueryError, match="filter or text"):
        resolve("(@order OR @first)", resolver)
    assert path.read_bytes() == original
    for items, message in (({"x": "(@y)", "y": "(@x)"}, "cycle"),
                           ({"x": "(@removed)"}, "@removed"),
                           ({f"x{i}": f"(@x{i-1})" if i else "type:card" for i in range(13)}, "12 nested")):
        state.write(store.path, {"queries": {k: "compose:v1 " + v for k, v in items.items()}})
        broken = path.read_bytes()
        with pytest.raises(QueryError, match=message):
            store.read()
        with pytest.raises(QueryError, match=message):
            store.change("more", query="type:card")
        assert path.read_bytes() == broken
        assert resolve("type:card", resolver).terms[0].value == "card"


def test_compose_preserves_preexisting_literal_names_and_fails_closed_in_plain_parser(organization):
    from agenda import state
    from agenda.saved_searches import resolve

    resolver = snapshot(organization).resolver
    store = SavedSearches(resolver)
    old = {"mention": "ask @checks", "note": "type:card @checks", "ordinary": "type:decision"}
    with state.locked(store.path):
        state.write(store.path, {"queries": old})
    assert resolve("@mention", resolver).literal == "ask @checks"
    assert resolve("@note", resolver).terms[-1].value == "@checks"
    assert state.read(store.path, "queries", dict) == old
    store.change("urgent", query="@checks priority:1")
    stored = state.read(store.path, "queries", dict)
    assert stored["ordinary"] == old["ordinary"]
    with pytest.raises(QueryError, match="compose"):
        Query(stored["urgent"])
    assert store.read()["urgent"] == "@checks priority:1"
    assert resolve("@urgent", resolver).terms[0].key == "desk"
    assert resolve("@mention", resolver).literal == "ask @checks"
    assert resolve("@note", resolver).terms[-1].value == "@checks"


def test_temporary_selection_cannot_be_saved_or_shadow_an_older_alias(organization):
    from agenda import state
    from agenda.saved_searches import resolve

    index = snapshot(organization)
    store = SavedSearches(index.resolver)
    with pytest.raises(QueryError, match="only in the reader"):
        index.run(resolve("@selection", index.resolver))
    with pytest.raises(QueryError, match="reserved"):
        store.change("selection", query="type:card")
    for value in ("@selection", "@checks OR @selection", "type:request card:@selection", "-shares-files:@selection"):
        with pytest.raises(QueryError, match="temporary"):
            store.change("temporary", query=value)
    assert not Path(store.path).exists()
    with state.locked(store.path):
        state.write(store.path, {"queries": {"selection": "type:card", "example": "card:@selection"}})
    assert resolve("@selection", index.resolver).text == "type:card"
    assert not resolve("@example", index.resolver).uses_selection
    assert not resolve('title:"see card:@selection here"', index.resolver).uses_selection
    assert resolve("id:@selection", index.resolver).uses_selection
    store.change("renamed", query="type:card", previous=("selection", "type:card"))
    assert resolve("@selection", index.resolver).uses_selection


def test_whole_words_observe_unicode_and_id_boundaries():
    for needle, good, bad in (
        ("ink", "(INK), -ink!", "ink2 ink_jar pink blue-ink ink-proof inké 猫ink"),
        ("12", "#12.", "T-12 123 X12"),
        ("T-12", "press:T-12", "T-123 T-12-a prep-T-12"),
        ("café", "CAFÉ.", "cafés"),
        ("cafe", "cafe!", "cafe\u0301"),
        ("猫", "「猫」", "小猫"),
        ("C++", "C++.", "C++17"),
        ('"red ink"', "red ink.", "red inkjet red ink_pad"),
    ):
        q = Query("word:" + needle)
        assert q.pattern.search(good)
        assert not q.pattern.search(bad)
    assert Query("body:ink").pattern.search("pink")
    assert Query("literal:word:ink").literal == "word:ink"
    assert Query("word:T-12", ("word",)).literal == "word:T-12"
    assert Query('word:"a a"').pattern.search("ba a a").span() == (3, 6)
    for text in ("word:", 'word:""', 'word:"   "', "-word:", "sort:word", "callout:"):
        with pytest.raises(QueryError):
            Query(text)
    with pytest.raises(QueryError, match="note / tip / important / warning / caution"):
        Query("callout:danger")


def test_whole_phrases_share_offsets_with_results_and_preview(organization, reader_command):
    body = "Inkjet prints red  inkjet. 🖋 Red  ink, then red  ink."
    reader_command("new", "T", "Printing", "--description", body, output=False)
    index = snapshot(organization)
    text = 'type:card (word:"red  ink" OR word:gold) -word:pink'
    hit, = index.find(text)
    pos = body.index("Red")
    assert hit.span == (pos, pos + 8) == index.preview(hit).span
    assert hit.snippet[slice(*hit.emphasis)] == "Red ink"
    assert [m[0] for m in Query(text).pattern.finditer(body)] == ["Red  ink", "red  ink"]
    assert [h.source.id for h in index.find("type:card -word:ink")] == ["T-1"]
    assert reader_command("query", text)["results"][0]["id"] == "T-2"
    fields = reader_command("query", "--fields")
    assert "Whole word" in fields["word"]["description"] and not fields["word"]["sortable"]
    assert fields["callout"]["multiple"] and "warning" in fields["callout"]["choices"]


def test_callouts_are_lazy_and_require_a_parser(organization, monkeypatch):
    import sys
    index = snapshot(organization)
    monkeypatch.setitem(sys.modules, "agenda.markdown", None)
    assert index.find("word:release")
    assert index.callouts is None
    with pytest.raises(QueryError, match="markdown-it-py"):
        index.find("type:card -has:callout")


def test_callout_only_in_first_literal_quote_marker(organization, reader_command):
    pytest.importorskip("markdown_it")
    raw = r"""[!WARNING] plain

> Ordinary quote
> [!WARNING] later

> First paragraph
>
> [!WARNING] second paragraph

> \[!WARNING] escaped

> [!WARNING]suffix

> [!other] unknown

> `[!WARNING]` inline

```md
> [!WARNING] Check again.
```

> [!warning] Check again.

> > [!TIP] Nested.
"""
    run = reader_command
    run("new", "T", "Ink", "--description", raw, output=False)
    index = snapshot(organization)
    assert not index.find("callout:note OR callout:important OR callout:caution")
    hit, = index.find("type:card callout:WARNING")
    pos = raw.index("warning")
    assert hit.span == (pos, pos + 7) == index.preview(hit).span
    assert hit.snippet[slice(*hit.emphasis)] == "warning"
    assert hit.callout == "WARNING" and hit.snippet == "warning  Check again."
    assert index.find("has:callout")[0].span == hit.span
    assert index.find("type:card callout:tip")[0].original.count("TIP") == 1
    assert [h.source.id for h in index.find("type:card -callout:warning")] == ["T-1"]
    columns = run("query", "type:card sort:callout", "--show", "callout")["results"]
    assert [r["fields"]["callout"] for r in columns] == [["warning", "tip"], []]


def test_callouts_search_visible_decisions_reviews_annotations_and_mail(organization, reader_command):
    pytest.importorskip("markdown_it")
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-ink.md").write_text("# Ink\n\n> [!NOTE]\n> Use blue.\n")
    run("review", "T-1", "round", "--who", "reviewer", "--event", "first", "--body", "Proof",
        "--base", "HEAD", "--head", "HEAD", "--scope", "Paper", "--checks", "> [!IMPORTANT] Trim",
        "--omitted", "Large batches")
    run("annotate", "T-1", "--title", "Finish", "--note", "> [!TIP] Foil", "--author", "press", output=False)
    run("office", "init", "studio")
    for name in ("compiler", "editor", "library"):
        run("office", "join", "studio", "--as", name, at=name)
    for target, kind in (("editor", "CAUTION"), ("library", "WARNING")):
        run("mail", "send", "T-1", "--to", target + ":main", "--office", "studio",
            "--body", f"> [!{kind}]\n> Check the trim.")
    index = snapshot(organization, "editor", "studio")
    assert not index.find("callout:warning OR (type:card callout:tip)")
    for record, kind in (("decision", "note"), ("annotation", "tip"), ("review", "important"),
                         ("message", "caution"), ("request", "caution"), ("thread", "caution")):
        hit, = index.find(f"type:{record} callout:{kind}")
        assert hit.original[slice(*hit.span)] == kind.upper()
        assert index.preview(hit).span == hit.span
