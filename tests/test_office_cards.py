"""Private card views with colliding numbers in different Git projects."""
import json
import subprocess

import pytest

from agenda import cli


@pytest.fixture
def run(organization, capsys):
    def invoke(*args, at="compiler", rc=0):
        actual = cli.main([*args, "--dir", str(organization[at] / "todo")])
        out, err = capsys.readouterr()
        assert actual == rc, (out, err)
        if rc == 2:
            assert not out
            return err
        return json.loads(out) if "json" in args else out

    invoke("office", "init", "studio")
    for project in ("compiler", "library", "editor"):
        invoke("office", "join", "studio", "--as", project, at=project)
    invoke("edit", "T-1", "--title", "Foreign work", at="library")
    return invoke


JSON = ("--office", "studio", "--format", "json")


def test_foreign_cards_are_explicit_and_read_only(run, organization):
    original = run("show", "T-1", "--format", "json")
    path = organization["library"] / "todo/T-1.md"
    before = path.read_bytes()
    local, foreign = run("show", "T-1", "library:T-1", *JSON)
    assert [local["qualified_id"], foreign["qualified_id"]] == ["compiler:T-1", "library:T-1"]
    assert local["title"] != foreign["title"] == "Foreign work"
    assert "qualified_id" not in original[0]
    assert run("show", "T-1", "--format", "json") == original
    assert "library:T-1" in run("show", "library:T-1", "--office", "studio", "--format", "markdown")
    rows = run("list", "--project", "library", "--grep", "Foreign", *JSON)
    assert rows[0]["project"] == "library" and rows[0]["qualified_id"] == "library:T-1"
    assert "Project library" in run("list", "--project", "library", "--office", "studio")
    assert path.read_bytes() == before


def test_never_substitute_a_local_card_or_an_unverified_checkout(run, organization):
    assert "--office" in run("show", "library:T-1", rc=2)
    assert "--office" in run("list", "--project", "library", rc=2)
    assert "Unknown" in run("show", "T-1", "unknown:T-1", *JSON, rc=2)
    root = organization["library"]
    subprocess.run(["git", "checkout", "--orphan", "unrelated"], cwd=root, check=True, capture_output=True)
    assert "unavailable" in run("list", "--project", "library", *JSON, rc=2)
    root.rename(root.with_name("relocated"))
    assert "unavailable" in run("show", "T-1", "library:T-1", *JSON, rc=2)


def test_private_links_resolve_in_both_directions_and_survive_relocation(run, organization, tmp_path):
    paths = [organization[key] / "todo/T-1.md" for key in ("compiler", "library")]
    before = [p.read_bytes() for p in paths]
    args = ("office", "link", "studio", "T-1")
    assert "changed=True" in run(*args, "library:T-1")
    assert "changed=False" in run(*args, "compiler:T-1", at="library")
    assert "compiler:T-1 (open)" in run("show", "T-1", "--office", "studio", at="library")
    assert "library" not in run("show", "T-1")
    assert [p.read_bytes() for p in paths] == before
    moved = organization["library"].rename(tmp_path / "other")
    assert "unavailable" in run("show", "T-1", "--office", "studio")
    run("office", "discover", "studio", str(moved))
    assert run("show", "T-1", *JSON)[0]["office_links"] == [dict(card="library:T-1", status="open")]

    # Display names are resolved on read, never stored as endpoints.
    from agenda import office
    from agenda.office_cards import Reader
    store = office.open_store("studio")
    reader = Reader(store)
    node = reader.project("compiler"), "T-1"
    store.projects[reader.project("library")]["alias"] = "renamed"
    assert Reader(store).relations(node) == [dict(card="renamed:T-1", status="open")]

    moved.rename(organization["library"])
    run("office", "unlink", "studio", "T-1", "library:T-1")
    assert not run("show", "T-1", *JSON)[0]["office_links"]


def test_links_require_two_real_cards_in_distinct_projects(run):
    args = ("office", "link", "studio", "T-1")
    for ref in ("compiler:T-1", "library:T-2", "T-1", "library:N-1"):
        run(*args, ref, rc=2)
    assert not run("show", "T-1", *JSON)[0]["office_links"]


def test_associations_preserve_origin_and_per_request_visibility(run, organization):
    run("new", "T", "Second task", at="library")
    private = "Details for review"
    send = ("mail", "send", "T-1", "--body", private)
    first = run(*send, "--to", "library:main", *JSON)["id"]
    second = run(*send, "--to", "editor:main", "--thread", first, *JSON)["id"]
    args = ("mail", "associate", first)
    run(*args, "T-1", rc=2)
    run(*args, "T-1", *JSON, at="editor", rc=2)
    run(*args, "T-1", "--remove", *JSON, rc=2)
    run(*args, "T-9", *JSON, at="library", rc=2)
    for card in ("T-1", "T-2"):
        assert run(*args, card, *JSON, at="library")["changed"]
        assert not run(*args, card, *JSON, at="library")["changed"]
    run("mail", "associate", second, "T-1", *JSON, at="editor")
    assert run("mail", "inbox", "--card", "T-2", *JSON, at="library")[0]["id"] == first
    reply = run("mail", "reply", first, "--body", "Ready", *JSON, at="library")
    assert reply["card"] == "compiler:T-1"
    origin = run("show", "T-1", *JSON)[0]["correspondence"]
    assert [r["associated"] for r in origin] == [["library:T-1", "library:T-2"], ["editor:T-1"]]
    assert origin[0]["answer"] == reply["id"] and not origin[1]["answer"]
    assert not run("show", "library:T-1", *JSON, at="editor")[0]["correspondence"]
    text = run("show", "T-2", "--office", "studio", at="library")
    assert first in text and second not in text and private not in text and "answered" in text
    for path in organization["library"].glob("todo/*.md"):
        assert private not in path.read_text() and first not in path.read_text()
    (organization["library"] / "todo/T-2.md").unlink()
    history = run("mail", "threads", "T-2", *JSON, at="library")
    assert [row["id"] for row in history] == [first]
    run(*args, "T-2", "--remove", *JSON, at="library")
    assert run("mail", "threads", "T-2", *JSON, at="library") == []
    assert run("mail", "threads", "T-1", *JSON, at="library")[0]["associated"] == ["library:T-1"]
