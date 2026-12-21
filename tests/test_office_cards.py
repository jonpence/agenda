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
