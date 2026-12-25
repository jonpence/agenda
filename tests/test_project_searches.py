"""Use independent disposable repositories, including colliding local card numbers."""
from pathlib import Path

import pytest

from agenda import cli, state
from agenda.conversations import Conversations
from agenda.query import QueryError
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.saved_searches import SavedSearches, resolve, resolve_pin
from agenda.search import SearchIndex


def configure(repos, text, project="compiler"):
    root = repos[project] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write("\n" + text + "\n")
    return root


def snapshot(root, office=None):
    return SearchIndex(Resolver(Reader(root, office=office)), Conversations())


BASE = """
[collections.proofs]
type = "card"
ids = ["T-1"]
[searches]
proofs = "id:$proofs sort:-id"
audit = "@project.proofs OR depends:$proofs"
"""


def test_typed_collections_and_search_round_trip(reader_command, organization):
    run = reader_command
    root = configure(organization, BASE + """
[decisions]
path = "records"
[collections.rules]
type = "decision"
ids = ["0001"]
""")
    (root / "records").mkdir()
    (root / "records/0001-proof.md").write_text("# Proof\n\nSee T-1.\n")
    run("new", "T", "Finish", "--depends", "T-1", "--decisions", "0001", output=False)
    run("new", "T", "T-10", output=False)
    run("init", "--kind", "D=choice", output=False)
    assert not cli.Backlog(root).check()
    index = snapshot(root)
    for expr, ids in [
        ("id:$rules", ["0001"]), ("decision:$rules", ["T-2"]), ("links-to:$rules", ["T-2"]),
        ("linking-decision:$rules", ["T-1"]), ("type:decision mentions:$proofs", ["0001"]),
        ("type:card mentions:$proofs", []), ("title:T-1", ["T-3"]), ("depends:$proofs", ["T-2"]),
        ("-id:$proofs", ["T-2", "T-3"]), ("@project.audit", ["T-1", "T-2"]),
    ]:
        assert sorted(hit.source.id for hit in index.find(expr)) == ids, expr
    for expr in ("-decision:$proofs", "depends:$rules", "id:$missing", "mentions:$bad.name"):
        with pytest.raises(QueryError):
            index.find(expr)
    assert "collection" in run("query", "--fields")["depends"]["description"]
    assert run("query", "--collections")["rules"] == {"type": "decision", "ids": ["0001"]}
    assert "$proofs" in run("query", "--collections", output=False)
    assert run("query", "--saved")["project.proofs"] == "id:$proofs sort:-id"
    assert len(run("query", "@project.audit id:T-1")["results"]) == 1
    answers = run("query", "--ask", "one", "@project.proofs", "--ask", "two", "@project.audit")
    assert (answers["one"]["total"], answers["two"]["total"]) == (1, 2)
    assert resolve("@project.proofs", index.resolver).sort == ["-id"]
    assert resolve("@project.audit", index.resolver).sort == []


@pytest.mark.parametrize("value", ["bad:T-1:2", ":T-1", "Bad:T-1", "T-1 ", "0001", "T-1\", \"T-1"])
def test_collection_schema(value, tmp_path):
    (tmp_path / "todo.toml").write_text(BASE.replace("T-1", value))
    with pytest.raises(cli.TodoError, match="collections"):
        cli.Backlog(tmp_path)


def test_no_unknown_targets_even_under_negation(organization):
    root = configure(organization, BASE.replace('"T-1"', '"T-1", "T-9"'))
    assert any("missing card T-9" in message for message in cli.Backlog(root).check())
    for expr in ("@project.audit", "-depends:$proofs", "id:T-1 OR -id:$proofs"):
        with pytest.raises(QueryError, match="T-9"):
            snapshot(root).find(expr)


def test_office_uses_one_namespace_and_resolved_targets(organization, reader_command, capsys):
    run = reader_command
    root = configure(organization, BASE + """
[collections.remote]
type = "card"
ids = ["editor:T-1"]
[collections.absent]
type = "card"
ids = ["unjoined:T-1"]
""")
    other = configure(organization, BASE.replace("id:$proofs sort:-id", "id:$proofs"), "editor")
    run("office", "init", "studio")
    for project in ("compiler", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
        run("new", "T", "Local", "--depends", "T-1", "--description", "T-1", at=project, output=False)
    run("new", "T", "External", "--description", "compiler:T-1", at="editor", output=False)
    assert not cli.Backlog(root).check()
    assert cli.main(["check", "--dir", str(root), "--office", "studio"]) == 1
    report = capsys.readouterr().out
    assert "unavailable target unjoined:T-1" in report and "editor:T-1" not in report
    index = snapshot(root, "studio")
    assert [h.label for h in index.find("@project.proofs")] == ["compiler:T-1"]
    assert [h.label for h in snapshot(other, "studio").find("@project.proofs")] == ["editor:T-1"]
    assert [h.label for h in index.find("depends:$remote")] == ["editor:T-2"]
    assert sorted(h.label for h in index.find("mentions:$proofs")) == ["compiler:T-2", "editor:T-3"]
    assert [h.label for h in index.find("mentions:$remote")] == ["editor:T-2"]
    with pytest.raises(QueryError, match="office"):
        snapshot(root).find("-id:$remote")
    with pytest.raises(QueryError, match="unavailable"):
        index.find("-id:$absent")


@pytest.mark.parametrize("body, reason", [
    ('a = "@morning"', "private"), ('a = "@selection"', "temporary"),
    ('a = "id:@selection"', "temporary"), ('a = "decision:$proofs"', "cannot use"),
    ('a = "@project.b"\nb = "@project.a"', "cycle"), ('a = "@project.gone"', "gone"),
    ('a = "' + " OR ".join(["@project.audit"] * 80) + '"', "too large"),
])
def test_check_validates_tracked_definitions_without_private_state(organization, body, reason):
    root = configure(organization, BASE + body)
    assert any(reason in message for message in cli.Backlog(root).check())
    with pytest.raises(QueryError, match=reason):
        snapshot(root).find("@project.a")


def test_private_edits_and_checkout_changes(organization, reader_command):
    root = configure(organization, BASE)
    index = snapshot(root)
    store = SavedSearches(index.resolver)
    store.change("proofs", query="id:T-1")
    store.change("mine", query="(@project.proofs OR @proofs) kind:T sort:id")
    frozen = resolve("@mine", index.resolver).pin_text
    assert "@project.proofs" in frozen and "@proofs" not in frozen
    store.change("proofs", query="id:T-3", previous=("proofs", "id:T-1"))
    with pytest.raises(QueryError, match="read-only"):
        store.change(None, previous=("project.proofs", store.read()["project.proofs"]))
    with pytest.raises(QueryError, match="gone"):
        store.change("wrong", query="@project.gone")
    with pytest.raises(QueryError, match="cannot use"):
        store.change("wrong", query="decision:$proofs")
    path = Path(store.path)
    original = path.read_bytes()
    assert set(state.read(store.path, "queries", dict)) == {"mine", "proofs"}
    reader_command("new", "T", "Next", output=False)
    config = root / "todo.toml"
    config.write_text(config.read_text().replace("id:$proofs sort:-id", "id:T-2"))
    fresh = snapshot(root)
    assert [h.source.id for h in fresh.run(resolve_pin(frozen, fresh.resolver))] == ["T-1", "T-2"]
    assert [h.source.id for h in fresh.find("@mine")] == ["T-2"]
    config.write_text(config.read_text().split("[searches]")[0])
    missing = snapshot(root)
    with pytest.raises(QueryError, match="project.proofs"):
        missing.find("@mine")
    assert resolve("@proofs", missing.resolver).text == "id:T-3"
    assert path.read_bytes() == original


def test_collection_sees_only_visible_letters(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    args = ("--office", "studio")
    hidden = run("mail", "send", "T-1", "--to", "library:main", "--body", "Check editor:T-1", *args)["id"]
    visible = run("mail", "send", "T-1", "--to", "editor:main", "--thread", hidden, "--body", "Proof", *args)["id"]
    configure(organization, BASE + """
[collections.origin]
type = "card"
ids = ["compiler:T-1"]
""", "editor")
    result = run("query", "type:request card:$origin", *args, at="editor")
    assert [row["id"] for row in result["results"]] == [visible]
    assert hidden not in repr(result)
    assert not run("query", "type:message mentions:$proofs", *args, at="editor")["total"]


def test_legacy_literal_tokens_stay_literal_across_saves(organization):
    store = SavedSearches(snapshot(configure(organization, BASE)).resolver)
    old = {"old": "id:$proofs", "mixed": "compose:v1 @old OR @project.proofs", "plain": "see @project.proofs"}
    with state.locked(store.path):
        state.write(store.path, {"queries": old})
    store.change("new", query="id:$proofs")
    defs = store.definitions()
    assert defs.named("plain")[0].literal == "see @project.proofs"
    assert not defs.named("old")[0].terms[0].collection
    assert [t.value for t in defs.named("mixed")[0].terms] == ["$proofs", "@project.proofs"]
    assert defs.named("new")[0].terms[0].collection
