"""Exercise the public command against real, disposable reader scopes."""
import json
import sys

import pytest

from agenda import cli
from agenda.query import FIELDS, QueryError
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.saved_searches import SavedSearches
from test_reader import protect, records


def test_discovery_without_a_backlog_or_gui(capsys):
    assert cli.main(["query", "--fields", "--format", "json"]) == 0
    fields = json.loads(capsys.readouterr().out)
    assert fields.keys() == FIELDS.keys()
    assert fields["priority"]["types"] == ["card"]
    assert fields["priority"]["sortable"] and not fields["title"]["sortable"]
    assert fields["ready"]["selectable"] and fields["blocker"]["multiple"]
    assert not fields["body"]["selectable"] and not fields["shares-files"]["selectable"]
    assert fields["linked"]["multiple"] and fields["linked"]["selectable"]
    assert fields["ready"]["choices"] == ["yes", "no"]
    assert fields["path"]["types"] == ["card", "review"]
    assert fields["file"]["format"] == "value"
    assert "glob" in fields["file"]["description"]
    assert cli.main(["query", "--fields", "--format", "wide"]) == 0
    assert "Available to pick" in capsys.readouterr().out


def test_order_limit_identity_and_unavailable_sources(reader_command, organization, monkeypatch):
    run = reader_command
    run("new", "T", "Print | preview", "--priority", "1", output=False)
    run("annotate", "T-2", "--title", "Finish", "--note", "Gold leaf", output=False)
    before = records(organization)
    protect(monkeypatch)
    query = "type:card sort:priority"
    data = run("query", query, "--limit", "1")
    assert data["total"] == 2 and data["unavailable"] == ["mail"]
    assert run("query", "type:card sort:unseen,priority", "--limit", "1") == data
    assert run("query", "type:card sort:priority,-unseen", "--limit", "1") == data
    row, = data["results"]
    assert (row["type"], row["id"], row["label"], row["sort_label"]) == ("card", "T-2", "compiler:T-2", "1")
    full, other = run("query", "type:card sort:-unblocks,priority,size,created,age")["results"]
    assert full["sort_values"]["unblocks"] == 0 and full["sort_values"]["priority"] == 1
    assert other["sort_values"]["size"] is None
    assert full["sort_values"]["created"].endswith("+00:00") and isinstance(full["sort_values"]["age"], (int, float))
    assert str(organization["compiler"]) not in repr(data)
    assert run("query", "status:waiting") == dict(total=0, results=[], unavailable=["mail"])
    assert run("query", "Print | preview")["results"][0]["id"] == "T-2"
    note, = run("query", "type:annotation gold")["results"]
    assert (note["id"], note["source_id"], note["snippet"]) == ("N-1", "T-2", "Gold leaf")
    output = run("query", query, "--format", "markdown", output=False)
    assert r"Print \| preview" in output and output.index("T-2") < output.index("T-1")
    assert "1 of 2 matches" in run("query", query, "--limit", "1", output=False)
    assert records(organization) == before


def test_list_and_query_select_the_same_cards_in_the_same_scope(reader_command, organization):
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as f:
        f.write('\n[kinds.Dec]\nname = "choice"\nagent = false\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-paper.md").write_text("# Paper\n")
    run("new", "T", "Print", "--next", "--found", "T-1", "--decisions", "0001", "--priority", "2",
        "--date", "2025-01-02", "--files", "src/print.py", output=False)
    run("new", "T", "Bind", "--priority", "2", "--date", "2025-01-01", output=False)
    run("new", "T", "Proof", "--priority", "1", "--date", "2025-01-03", output=False)
    run("new", "Dec", "Paper", "--priority", "3", "--date", "2025-01-04", output=False)
    run("edit", "T-1", "--status", "done", output=False)
    run("edit", "T-3", "--status", "active", output=False)
    run("wait-for-check", "T-4", "--steps", "Check the proof", output=False)

    def listing(*args):
        return [c["id"] for c in run("list", *args)]

    def compare(args, expression, expected):
        results = run("query", expression)["results"]
        assert sorted(listing(*args)) == sorted(r["id"] for r in results) == sorted(expected)

    unfinished = ["T-4", "T-3", "T-2", "Dec-1"]
    assert listing() == unfinished
    assert listing("--sort", "date") == ["T-3", "T-2", "T-4", "Dec-1"]
    assert listing("--sort", "id") == ["Dec-1", "T-2", "T-3", "T-4"]
    compare([], "status:open OR status:active OR status:waiting", unfinished)
    compare(["--all"], "type:card", [*unfinished, "T-1"])
    compare(["--status", "open"], "status:open", ["T-2", "Dec-1"])
    compare(["--status", "done"], "status:done", ["T-1"])
    compare(["--all", "--kind", "Dec"], "kind:Dec", ["Dec-1"])
    assert [c["id"] for c in Reader(root).cards(kinds="Dec")] == ["Dec-1"]
    compare(["--all", "--kind", "T", "Dec"], "kind:T OR kind:Dec", [*unfinished, "T-1"])
    compare(["--all", "--max-priority", "2"], "priority:<=2", ["T-2", "T-3", "T-4"])
    for option, term in [
        (["--next"], "next:yes"), (["--decision", "0001"], "decision:0001"),
        (["--found", "T-1"], "found:T-1"), (["--file", "src/print.py"], "file:src/print.py"),
        (["--relates", "T-1"], "linked:T-1"),
    ]:
        compare(["--all", *option], term, ["T-2"])
    compare(["--status", "open", "--kind", "T", "--next", "--max-priority", "2", "--decision", "0001"],
            "status:open kind:T next:yes priority:<=2 decision:0001", ["T-2"])


def test_list_keeps_its_local_patterns_and_reports_bad_targets_even_with_no_candidates(
        reader_command, organization, capsys):
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as f:
        f.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    run("new", "T", "Print proof", "--files", "src/layout/print.py", output=False)
    for option, pattern, expression in [
        ("--file", "layout", "file:layout"),
        ("--file", "src/*.py", "file:src/*.py"),
        ("--grep", "^print.*proof$", 'title:"^print.*proof$"'),
    ]:
        assert [c["id"] for c in run("list", option, pattern)] == ["T-2"]
        assert not run("query", expression)["results"]
    assert not run("list", "--kind", "t")
    assert run("query", "kind:t path:src/layout")["results"][0]["id"] == "T-2"
    for option, target, error, term in [
        ("--relates", "T-99", "no card or annotation 'T-99'", "linked:T-99"),
        ("--found", "T-99", "no card or annotation 'T-99'", "found:T-99"),
        ("--decision", "0099", "no such record", "decision:0099"),
    ]:
        assert cli.main(["list", "--dir", str(root), "--status", "done", option, target]) == 2
        assert error in capsys.readouterr().err
        assert not run("query", term)["results"]


def test_local_list_never_builds_a_search_index_or_reads_other_sources(reader_command, monkeypatch):
    from agenda import mail, office_cards, reviews
    from agenda.search import SearchIndex

    def unexpected(*args, **kwargs):
        pytest.fail("Local list reached outside the backlog")

    reader_command("new", "T", "Print", "--found", "T-1", "--next", output=False)
    monkeypatch.setattr(SearchIndex, "__init__", unexpected)
    monkeypatch.setattr(Reader, "__init__", unexpected)
    monkeypatch.setattr(office_cards.Reader, "__init__", unexpected)
    monkeypatch.setattr(mail.Mailbox, "read", unexpected)
    monkeypatch.setattr(reviews, "load", unexpected)
    monkeypatch.setattr(cli.Backlog, "records", unexpected)
    rows = reader_command("list", "--kind", "T", "--max-priority", "3", "--next", "--relates", "T-1", "--found", "T-1")
    assert [c["id"] for c in rows] == ["T-2"]


def test_linked_follows_list_in_both_directions_without_changing_relates(reader_command, organization):
    run = reader_command
    run("new", "T", "Centre", "--relates", "T-1", output=False)
    run("new", "T", "Follow-up", "--relates", "T-2", output=False)
    run("new", "T", "Requires both", "--depends", "T-2", "--relates", "T-2", output=False)
    run("new", "T", "Discovery", "--found", "T-2", output=False)
    run("new", "T", "Indirect", "--depends", "T-3", "--description", "See T-2", output=False)
    run("new", "T", "Only mentions T-2", output=False)
    run("edit", "T-1", "--status", "done", output=False)

    def ids(query):
        return sorted(r["id"] for r in run("query", query)["results"])

    for card in ("T-1", "T-2", "T-3", "T-4", "T-5"):
        expected = sorted(c["id"] for c in run("list", "--all", "--relates", card))
        assert ids(f"linked:{card}") == ids(f"linked:compiler:{card}") == expected
    assert ids("linked:T-2") == ["T-1", "T-3", "T-4", "T-5"]
    assert ids("relates:T-2") == ["T-3", "T-4"]
    assert ids("depends:T-2") == ["T-4"]
    assert ids("found:T-2") == ["T-5"]
    assert ids("type:card -has:linked") == ["T-7"]
    assert ids("type:card -linked:T-2") == ["T-2", "T-6"]
    assert run("query", "id:T-7", "--show", "linked")["results"][0]["fields"]["linked"] == []
    assert ids("linked:T-2 status:open") == sorted(c["id"] for c in run("list", "--relates", "T-2"))
    saved = SavedSearches(Resolver(Reader(organization["compiler"] / "todo")))
    saved.change("adjacent", query="linked:T-2")
    assert ids("@adjacent status:done") == ["T-1"]


def test_linked_keeps_office_edges_qualified_and_handles_partial_views(reader_command, organization):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    run("new", "T", "Local", "--found", "T-1", output=False)
    run("office", "link", "studio", "T-1", "library:T-1")
    run("office", "link", "studio", "T-1", "editor:T-1", "--depends")

    def rows(query):
        return {r["label"]: r["fields"]["linked"] for r in
                run("query", query, "--office", "studio", "--show", "linked")["results"]}

    assert rows("linked:T-1") == {"compiler:T-2": ["compiler:T-1"]}
    assert rows("linked:compiler:T-1") == {
        "compiler:T-2": ["compiler:T-1"], "library:T-1": ["compiler:T-1"], "editor:T-1": ["compiler:T-1"]}
    assert rows("linked:library:T-1") == rows("linked:editor:T-1") == {
        "compiler:T-1": ["compiler:T-2", "editor:T-1", "library:T-1"]}
    assert not rows("depends:compiler:T-1")
    assert not run("query", "linked:library:T-1")["results"]
    organization["editor"].rename(organization["editor"].with_name("offline"))
    assert not rows("-has:linked OR -linked:editor:T-1")
    assert rows("id:compiler:T-1") == {"compiler:T-1": None}


def test_saved_searches_follow_the_reader_mailbox(reader_command, organization):
    run = reader_command
    run("mail", "init")
    reader = Reader(organization["compiler"] / "todo")
    reader.threads()
    saved = SavedSearches(Resolver(reader))
    saved.change("morning", query="status:open", previous=("morning", saved.defaults["morning"]))
    assert run("query", "--saved") == saved.read()
    assert run("query", "@Morning") == run("query", "status:open")
    assert run("query", "@morning")["total"] == 1
    saved.change("proofs", query="(@morning OR @checks) sort:id")
    assert run("query", "@proofs type:card sort:id") == run("query", "status:open sort:id")
    assert run("batch", "@proofs type:card") == run("batch", "status:open")
    assert run("query", "@morning", at="editor")["total"] == 0
    assert "@morning" in run("query", "--saved", output=False)
    assert "reply" not in run("query", "--saved")


def test_inline_name_and_literal_escapes_in_cli(reader_command, organization):
    run = reader_command
    run("new", "T", "Check @checks", "--files", "proof", output=False)
    assert run("query", "Check @checks")["total"] == 0
    for text in ("literal: Check @checks", 'type:card "@checks"', "title:@checks"):
        row, = run("query", text)["results"]
        assert row["id"] == "T-2"
    assert run("batch", "type:card @checks") == run("batch", "type:card desk:check")


def test_unknown_prefix_and_standalone_display_name(reader_command, organization):
    saved = SavedSearches(Resolver(Reader(organization["compiler"] / "todo")))
    with pytest.raises(QueryError, match="literal:"):
        saved.change("typo", query="blockr:T-1")
    saved.change("first", query="compiler:T-1")
    assert reader_command("query", "@first")["total"] == 1
    assert reader_command("query", "literal: blockr:T-1")["total"] == 0


def test_private_opening_and_visible_thread_have_distinct_identities(reader_command, organization, monkeypatch):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    args = ("--office", "studio")
    hidden = run("mail", "send", "T-1", "--to", "library:main", "--body", "Private draft", *args)["id"]
    entry = run("mail", "send", "T-1", "--to", "editor:main", "--thread", hidden, "--body", "Proof", *args)["id"]
    follow = run("mail", "say", entry, "--body", "Check the binding", *args, at="editor")["id"]
    before = records(organization)
    protect(monkeypatch)

    def query(text):
        return run("query", text, *args, at="editor")

    assert query("--saved")["reply"] == "type:request waiting:us sort:created"
    mail = query("@reply")
    assert query("(@reply OR @reply) type:request sort:created") == mail
    assert query("(@reply OR type:message) draft")["total"] == 0
    assert not mail["unavailable"]
    request, = mail["results"]
    assert request["id"] == entry and request["label"] == "compiler:T-1"
    visible = run("query", "type:thread binding", *args, "--show", "from,card,messages,answered", at="editor")
    assert hidden not in repr(visible)
    assert visible["results"][0]["fields"]["card"] == ["compiler:T-1"]
    assert visible["results"][0]["fields"]["messages"] == 2
    assert visible["results"][0]["fields"]["from"] == "editor:main"
    data = query("type:thread binding")
    thread, = data["results"]
    assert thread["id"] == entry and thread["source_id"] == follow
    assert "binding" in thread["snippet"]
    all_mail = query("type:message OR type:thread OR type:request")
    assert all_mail["total"] == 4
    assert hidden not in repr(all_mail) and "Private draft" not in repr(all_mail)
    report = run("query", "--ask", "reply", "@reply", "--ask", "letters", "type:message OR type:thread OR type:request",
                 "--ask", "private", "Private draft", *args, at="editor")
    assert report == dict(reply=mail, letters=all_mail, private=query("Private draft"))
    assert query("Private draft")["total"] == 0 and hidden not in repr(report)
    assert run("query", "--ask", "private", "Private draft", *args, at="library")["private"]["total"] > 0
    assert run("query", "--ask", "private", "Private draft", *args, at="editor")["private"]["total"] == 0
    assert {r["label"] for r in query("type:card")["results"]} == {f"{p}:T-1" for p in ("compiler", "editor", "library")}
    assert records(organization) == before


def test_missing_markdown_is_disclosed_only_for_heading_search(organization, reader_command, monkeypatch):
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-paper.md").write_text("# Paper\n\n## Linen\n")
    monkeypatch.setitem(sys.modules, "agenda.markdown", None)
    reader_command("mail", "init")
    assert reader_command("query", "heading:Linen")["unavailable"] == ["decision headings"]
    assert reader_command("query", "body:Linen")["unavailable"] == []
    report = reader_command("query", "--ask", "sections", "heading:Linen", "--ask", "text", "body:Linen")
    assert report["sections"]["unavailable"] == ["decision headings"] and not report["text"]["unavailable"]


def test_query_errors_and_leading_minus(organization, capsys, monkeypatch):
    monkeypatch.chdir(organization["compiler"])
    for args, problem in [
        (["priorty:high"], "Try priority:"), (["@missing"], "--saved"),
        (["blockr:T-1"], "Try blocker:"), (["outside:0001"], "literal:"),
        (["--saved", "--limit", "1"], "--limit"), (["T-1", "--limit", "0"], "--limit"),
        (["   "], "Enter a query"), (["waiting:us"], "Standalone mail"),
        (["T-1", "--office", "missing"], "Office has not been initialized")
    ]:
        assert cli.main(["query", "--format", "json", *args]) == 2
        out, err = capsys.readouterr()
        assert not out and problem in err
    assert cli.main(["query", "--format", "json", "--", "-status:done"]) == 0
    assert json.loads(capsys.readouterr().out)["total"] == 1


def test_negative_first_term_and_real_options(organization, capsys, monkeypatch):
    monkeypatch.chdir(organization["compiler"])
    for expression in ("-has:size", "-status:done", "-has:size status:open"):
        for fmt in ("table", "json"):
            options = ["--format", fmt, "--limit", "1"]
            outputs = []
            for args in ([expression, *options], [*options, "--", expression], [*options, "query: " + expression]):
                assert cli.main(["query", *args]) == 0
                outputs.append(capsys.readouterr().out)
            assert "T-1" in outputs[0] and len(set(outputs)) == 1
    for term in ("-has:", "-has:missing", "-statuz:open"):
        assert cli.main(["query", term]) == 2
        assert capsys.readouterr().err
    for option in ("-h", "--help", "-hello", "--missing"):
        with pytest.raises(SystemExit) as exc:
            cli.main(["query", option])
        assert exc.value.code == (0 if option in ("-h", "--help") else 2)
        capsys.readouterr()
    assert cli.main(["query", "--", "-hello"]) == 0
    assert "0 matches" in capsys.readouterr().out


def test_coverage_counts_cards_before_filtering_even_for_empty_saved_results(organization, reader_command):
    run = reader_command
    root = organization["compiler"] / "todo"
    run("mail", "init")
    reader = Reader(root)
    reader.threads()
    saved = SavedSearches(Resolver(reader))
    saved.change("parallel", query="ready:yes conflicts:0 unscoped:0")
    first = run("query", "@parallel")
    assert not first["results"]
    assert first["coverage"] == [dict(project="compiler", available=True, ongoing=0, active=0, claimed=0,
                                      active_unclaimed=0, scoped=0, unscoped=0)]
    for path in ("paper", "ink", "loose", "other"):
        run("new", "T", "Print " + path, "--files", path, output=False)
    # One active card with no claims, one active with two, one claimed in a different checkout.
    run("edit", "T-1", "--status", "active", output=False)
    run("brief", "T-1", "--finish", output=False)
    run("brief", "T-2", "--as", "title", "--writes", "paper", output=False)
    run("brief", "T-2", "--as", "binding", "--writes", "paper", output=False)
    cli.claim(cli.Backlog(root), "T-3", writes=["ink"])
    expected = dict(project="compiler", available=True, ongoing=3, active=2, claimed=2,
                    active_unclaimed=1, scoped=2, unscoped=1)
    blocked = run("query", "@parallel")
    assert not blocked["results"] and blocked["coverage"] == [expected]
    full = run("query", "ready:yes sort:conflicts,id")
    limited = run("query", "ready:yes sort:conflicts,id", "--limit", "1")
    assert limited["coverage"] == full["coverage"] == [expected]
    assert limited["total"] == 2 and limited["results"] == full["results"][:1]
    assert run("query", "-has:overlaps")["coverage"] == [expected]
    assert run("query", "shares-files:T-2")["coverage"] == [expected]
    assert "coverage" not in run("query", "literal: conflicts:0")


def test_coverage_keeps_tables_clean_and_distinguishes_unclaimed_work(organization, capsys, monkeypatch):
    monkeypatch.chdir(organization["compiler"])
    assert cli.main(["query", "conflicts:0"]) == 0
    out, err = capsys.readouterr()
    assert out.strip() == "0 matches" and "No ongoing cards" in err and "No live claims" in err
    assert "Work outside Agenda" in err
    assert cli.main(["edit", "T-1", "--status", "active"]) == 0
    assert cli.main(["brief", "T-1", "--finish"]) == 0
    capsys.readouterr()
    for fmt in ("wide", "markdown"):
        assert cli.main(["query", "sort:-unscoped", "--format", fmt]) == 0
        out, err = capsys.readouterr()
        assert "T-1" in out and "Coverage" not in out
        assert "1 incomplete" in err and "No live claims" in err and "1 active without claims" in err
    assert cli.main(["query", "has:shares-path", "--format", "json"]) == 0
    out, err = capsys.readouterr()
    assert not err and json.loads(out)["coverage"][0]["active_unclaimed"] == 1


def test_coverage_includes_unavailable_and_filtered_projects_without_exposing_paths(organization, reader_command):
    from pathlib import Path

    run = reader_command
    run("office", "init", "studio")
    for name in ("library", "compiler", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    run("brief", "T-1", "--writes", "page", "--branch", "missing", "--base", "main", output=False)
    organization["editor"].rename(organization["editor"].with_name("offline"))
    claims = Path(cli._record(cli.Backlog(organization["library"] / "todo"), "claims")[0])
    claims.parent.mkdir(parents=True, exist_ok=True)
    claims.write_text("Invalid claim")
    data = run("query", "project:compiler conflicts:0", "--office", "studio")
    assert not data["results"]
    here, offline, broken = data["coverage"]
    assert here["project"] == "compiler" and here["available"] and here["unscoped"] == 1
    assert offline["project"] == "editor" and broken["project"] == "library"
    for row in (offline, broken):
        assert not row["available"] and row["ongoing"] is None and row["claimed"] is None
    assert str(organization["compiler"].parent) not in repr(data)
    assert "Invalid claim" not in repr(data)


def test_show_fields_with_mixed_rows_limit_literal_and_markdown(reader_command, organization):
    run = reader_command
    run("new", "T", "Fold", "--files", "a|b", "src/page", "--depends", "T-1", output=False)
    run("annotate", "T-2", "--title", "Finish", "--note", "Gold leaf", output=False)
    query = "type:card OR type:annotation sort:-id"
    args = ("--show", "size,needs,blocker,blocked,file,created,age,overlaps,mail")
    before = run("query", query)
    after = run("query", query, *args)
    a, b, note = [row.pop("fields") for row in after["results"]]
    assert after == before
    assert a["blocker"] == ["compiler:T-1"] and a["blocked"] is True
    assert a["file"] == ["a|b", "src/page"] and a["overlaps"] == 0
    assert a["created"].endswith("+00:00") and isinstance(a["age"], (float, int))
    assert b["blocker"] == [] and b["size"] is b["mail"] is None
    assert note["blocked"] is note["file"] is None
    literal = run("query", "Fold", *args, "--limit", "1")
    assert literal["results"][0]["fields"]["overlaps"] == 0
    for fmt in ("table", "wide", "markdown"):
        text = run("query", query, *args, "--format", fmt, "--limit", "1", output=False)
        assert text.index("size") < text.index("needs") < text.index("blocker")
        assert "1 of 3 matches" in text and "compiler:T-1" in text
        if fmt == "markdown":
            assert r"a\|b" in text


def test_show_rejects_invalid_fields_and_modes(capsys):
    for args in (["--fields"], ["--saved"], ["fold", "--groups"]):
        assert cli.main(["query", *args, "--show", "size"]) == 2
        assert "--show" in capsys.readouterr().err
    for names in ("", ",", "size,Size", "size,", "not-a-field", "shares-files", "body"):
        assert cli.main(["query", "fold", "--show", names]) == 2
        assert "show" in capsys.readouterr().err


def test_named_queries_share_one_snapshot_and_match_individual_results(reader_command, organization, monkeypatch):
    from agenda import query_cli

    run = reader_command
    run("new", "T", "Print preview", "--priority", "1", "--files", "paper", output=False)
    opts = ("--limit", "1", "--show", "priority,overlaps")
    pairs = {"Ready": "@unblock sort:priority", "no_size": "-has:size", "busy": "conflicts:0",
             "check-1": "@checks", "literal": "literal: Print preview"}
    expected = {name: run("query", expr, *opts) for name, expr in pairs.items()}
    command = [s for name, expr in pairs.items() for s in ("--ask", name, expr)]
    times = []
    calls = []

    def count(checks, owner, attr):
        original = getattr(owner, attr)

        def wrapped(*args, **kwargs):
            calls.append(attr)
            if attr == "run":
                times.append(args[2])
            return original(*args, **kwargs)

        checks.setattr(owner, attr, wrapped)

    before = records(organization)
    with monkeypatch.context() as checks:
        protect(checks)
        count(checks, query_cli, "Reader")
        count(checks, Reader, "threads")
        count(checks, SavedSearches, "definitions")
        count(checks, query_cli.SearchIndex, "run")
        count(checks, query_cli, "SearchIndex")
        report = run("query", *command, *opts)
    assert list(report) == list(expected) and report == expected
    assert report["Ready"]["total"] == 2 and len(report["Ready"]["results"]) == 1
    assert "coverage" in report["busy"] and "coverage" not in report["check-1"]
    assert calls == ["Reader", "threads", "definitions", "SearchIndex", *(["run"] * len(pairs))]
    assert len(set(times)) == 1 and times[0] is not None
    assert records(organization) == before
    run("edit", "T-2", "--title", "Corrected proof", output=False)
    fresh = run("query", *command, *opts)
    assert fresh["literal"]["total"] == 0
    assert fresh["Ready"]["results"][0]["title"] == "Corrected proof"


def test_named_queries_label_each_section_and_its_warnings(organization, capsys, monkeypatch):
    monkeypatch.chdir(organization["compiler"])
    for fmt in ("table", "wide", "markdown"):
        assert cli.main(["query", "--format", fmt, "--ask", "First", "T-1", "--ask", "Second", "conflicts:0"]) == 0
        out, err = capsys.readouterr()
        prefix = "## " if fmt == "markdown" else ""
        assert out.index(prefix + "First") < out.index("1 match") < out.index(prefix + "Second") < out.index("0 matches")
        assert err.index("[First]") < err.index("Unavailable") < err.index("[Second]") < err.index("Coverage")
        assert "Coverage" not in out and "Unavailable" not in out


def test_named_queries_reject_invalid_requests_without_partial_reports(organization, capsys, monkeypatch):
    monkeypatch.chdir(organization["compiler"])
    command = ["query", "--ask", "one", "conflicts:0"]
    for fmt in ("json", "table", "markdown"):
        for args, problem in [
            (["--ask", "One", "T-1"], "Duplicate"), (["--ask", "two words", "T-1"], "--ask"),
            (["--ask", "a" * 49, "T-1"], "--ask"), (["--ask", "two", "  "], "--ask two"),
            (["--ask", "two", "@missing"], "--ask two"), (["--ask", "two", "shares-files:T-404"], "--ask two"),
            (["--ask", "two", "waiting:us"], "--ask two"), (["--groups"], "--groups"),
        ]:
            assert cli.main([*command, "--format", fmt, *args]) == 2
            out, err = capsys.readouterr()
            assert not out and problem in err and "Coverage" not in err
    for mode in ("T-1", "--fields", "--saved", "--ask"):
        with pytest.raises(SystemExit) as exc:
            cli.main([*command, mode])
        assert exc.value.code == 2 and not capsys.readouterr().out
