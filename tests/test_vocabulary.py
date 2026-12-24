"""Vocabulary searches use disposable projects and only the passages visible to the reader."""
import pytest

from agenda import cli, vocabulary
from agenda.conversations import Conversations
from agenda.query import Query, QueryError
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.saved_searches import SavedSearches
from agenda.search import SearchIndex


def configure(repos, text, project="compiler"):
    root = repos[project] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as f:
        f.write("\n" + text + "\n")
    return root


def test_soft_wraps_keep_exact_coordinates_and_do_not_bridge_blocks():
    text = "🖋  red   ink and red\n  ink"
    folded, positions = vocabulary.flexible(text)
    assert folded == "🖋 red ink and red ink"
    assert text[positions[folded.rindex("red")]:positions[-1]] == "red\n  ink"
    for gap in ("\n\n", "  \n", "\n- ", "\n## ", "\n1. ", "\n> "):
        assert "red ink" not in vocabulary.flexible("red" + gap + "ink")[0]
    assert "red ink" not in vocabulary.flexible("# red\nink")[0]


@pytest.mark.parametrize("text, mode, sensitive, source, expected", [
    ("ink", "word", False, "pink inkjet INK blue-ink ink_1 ink\u0301", ["INK"]),
    ("T-1", "word", False, "T-11 T-1-a press:T-1", ["T-1"]),
    ("Été", "word", False, "été étés", ["été"]),
    ("ink", "prefix", False, "pink inkjet INK", ["ink", "INK"]),
    ("ink", "substring", True, "pink inkjet INK", ["ink", "ink"]),
    ("PDF", "exact", True, "pdf", []),
    ("PDF", "exact", True, "PDF", ["PDF"]),
    ("PDF", "exact", True, "PDF here", []),
    ("a a", "word", False, "ba a a", ["a a"]),
    ("a.*", "substring", False, "a.* and abc", ["a.*"]),
])
def test_match_modes(text, mode, sensitive, source, expected):
    entry = vocabulary.Entry(text, mode, sensitive, "exact")
    assert [source[a:b] for a, b in entry.spans(source)] == expected


@pytest.mark.parametrize("config", [
    'vocabulary = 1', '[vocabulary.Bad]\nterms = ["ink"]', '[vocabulary.bad]\nterms = []',
    '[vocabulary.bad]\nterms = ["  "]', '[vocabulary.bad]\nterms = [7]',
    '[vocabulary.bad]\nterms = ["red ink", "RED  ink"]', '[vocabulary.bad]\nterms = "ink"',
    '[vocabulary.bad]\nterms = [{text="ink", case_sensitive=1}]',
    '[vocabulary.bad]\nterms = [{text="ink", match="regex"}]',
    '[vocabulary.bad]\nterms = ["ink"]\nwhitespace = "maybe"',
    '[vocabulary.bad]\nterms = ["ink"]\nprivate = "alias"',
])
def test_bad_lists_fail_reads_and_checks(config, tmp_path, capsys):
    (tmp_path / "todo.toml").write_text(config)
    for cmd in ("check", "list", "query"):
        assert cli.main([cmd, *(["vocab:bad"] if cmd == "query" else []), "--dir", str(tmp_path)]) == 2
        assert "vocabulary" in capsys.readouterr().err


def test_field_scopes_evidence_and_configuration_round_trip(reader_command, organization, capsys):
    run = reader_command
    root = configure(organization, """
[vocabulary.retired]
description = "Watch old names."
terms = ["red ink", {text="PDF", case_sensitive=true}]
[vocabulary.literal]
whitespace = "exact"
terms = ["red ink"]
""")
    before = cli.Backlog(root).vocabularies
    run("init", "--kind", "D=choice", output=False)
    assert cli.Backlog(root).vocabularies == before
    raw = "Red\nink and red  ink, pdf"
    run("new", "T", "PDF", "--description", raw, "--accept", "Use PDF", "--note", "red ink", output=False)
    run("new", "D", "Red Ink", output=False)
    run("annotate", "T-1", "--title", "Ink", "--note", "Use red ink", output=False)
    run("wait-for-check", "T-2", "--steps", "Inspect PDF", output=False)
    reader = Reader(root)
    index = SearchIndex(Resolver(reader), Conversations())
    assert index.suggestions("vocab") == ["literal", "retired"]
    assert not index.find("vocab.description:literal")
    hit, = index.find("kind:T vocab.description:retired")
    assert hit.evidence() == [dict(vocabulary="retired", term="red ink", field="description", count=2)]
    assert hit.span == (0, 7)
    later = hit.occurrence(1)
    assert index.preview(later).span == later.span
    assert later.original[slice(*later.span)] == "red  ink"
    assert later.identity == hit.identity
    assert len(index.find("type:annotation vocab:retired")) == 1
    assert not index.find("id:T-1 vocab:retired")
    assert not index.find("type:annotation -vocab.notes:retired")
    assert not index.find("vocab.body:retired kind:D")
    assert index.find("vocab.title:retired kind:D")[0].label.endswith(":D-1")
    assert len(index.find("vocab.check:retired")) == 1
    assert index.find("vocab.notes:retired")[0].evidence()[0]["field"] == "notes"
    expr = "kind:T (vocab.criteria:retired OR vocab.title:literal)"
    row, = run("query", expr)["results"]
    assert row["matches"] == [dict(vocabulary="retired", term="PDF", field="criteria", count=1)]
    assert "PDF" in run("query", expr, "--format", "wide", output=False)
    row, = run("query", "kind:T vocab:retired vocab.criteria:retired")["results"]
    assert sum(m["count"] for m in row["matches"]) == 6
    assert "matches" not in run("query", "id:T-1")["results"][0]
    SavedSearches(index.resolver).change("audit", query=expr)
    assert index.find("@audit") == index.find(expr)
    assert cli.main(["query", "type:card -vocab:typo", "--dir", str(root)]) == 2
    assert "Vocabulary typo unavailable" in capsys.readouterr().err
    for bad in ("vocab:", "sort:vocab", "has:vocab", "vocab:missing.name", "vocab.unknown:x"):
        with pytest.raises(QueryError):
            Query(bad)
    with pytest.raises(QueryError, match="typo"):
        index.find("-vocab:typo")


def test_decision_and_request_titles_keep_their_source_offsets(reader_command, organization):
    root = configure(organization, '[decisions]\npath = "records"\n[vocabulary.ink]\nterms = ["red ink"]')
    (root / "records").mkdir()
    text = "```\n# Red ink\n```\n# 0001: Red ink\n\nRed ink"
    (root / "records/0001-ink.md").write_text(text, encoding="utf8")
    reader_command("mail", "init")
    reader_command("mail", "send", "T-1", "--to", "press", "--body", "Use red ink?\nRed ink")
    reader = Reader(root)
    index = SearchIndex(Resolver(reader), Conversations(reader.threads()))
    hit, = index.find("type:decision vocab.title:ink")
    assert hit.span == (text.index("0001") + 6, text.index("0001") + 13)
    assert index.preview(hit).span == hit.span
    hit, = index.find("type:request vocab.title:ink")
    assert hit.span == (4, 11)
    assert index.preview(hit).span == hit.span
    assert len(index.find("type:request vocab:ink")[0].occurrences) == 2


def test_partial_office_never_negates_an_unknown_vocabulary(reader_command, organization, capsys):
    run = reader_command
    configure(organization, '[vocabulary.watch]\nterms = ["release"]')
    configure(organization, '[vocabulary.watch]\nterms = ["paper"]', "library")
    run("office", "init", "studio")
    for project in ("compiler", "editor", "library"):
        run("office", "join", "studio", "--as", project, at=project)

    def search(expr):
        return run("query", expr, "--office", "studio")

    positive = search("kind:T vocab:watch")
    assert [r["label"] for r in positive["results"]] == ["compiler:T-1"]
    assert "editor vocabulary watch" in positive["unavailable"]
    assert [r["label"] for r in search("kind:T -vocab:watch")["results"]] == ["library:T-1"]
    scoped = search("(project:compiler OR project:library) vocab:watch")
    assert "editor vocabulary watch" not in scoped["unavailable"]
    assert scoped["results"] == positive["results"]
    for command in (["query", "--groups"], ["batch"]):
        assert cli.main([*command, "kind:T vocab:watch", "--office", "studio",
                         "--dir", str(organization["compiler"] / "todo")]) == 2
        assert "incomplete vocabulary" in capsys.readouterr().err

    # An answer uses the request's project vocabulary, even when read from the other side.
    first = run("mail", "send", "T-1", "--to", "library:main", "--body", "Paper?", "--office", "studio")["id"]
    run("mail", "reply", first, "--body", "Release it", "--office", "studio", at="library")
    run("mail", "send", "T-1", "--to", "editor:main", "--body", "Private release", "--office", "studio")
    answer = run("query", "type:message vocab:watch", "--office", "studio", at="library")
    row, = answer["results"]
    assert row["snippet"] == "Release it"
    assert row["matches"] == [dict(vocabulary="watch", term="release", field="body", count=1)]
