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
    assert run("query", "@morning", at="editor")["total"] == 0
    assert "@morning" in run("query", "--saved", output=False)
    assert "reply" not in run("query", "--saved")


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
    assert not mail["unavailable"]
    request, = mail["results"]
    assert request["id"] == entry and request["label"] == "compiler:T-1"
    data = query("type:thread binding")
    thread, = data["results"]
    assert thread["id"] == entry and thread["source_id"] == follow
    assert "binding" in thread["snippet"]
    all_mail = query("type:message OR type:thread OR type:request")
    assert all_mail["total"] == 4
    assert hidden not in repr(all_mail) and "Private draft" not in repr(all_mail)
    assert query("Private draft")["total"] == 0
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
