"""Disposable planning scenarios shared by the public command and the reader."""
from itertools import combinations
import json

from agenda import cli, planning
from test_reader import protect, records


def chain(run):
    for title, path in (("Typeset", "layout/"), ("Header", "Layout/header"), ("Footer", "layout/footer"),
                        ("Jacket", "cover"), ("Spine", "cover/spine"), ("Trim", "trim")):
        run("new", "T", title, "--files", path, output=False)


def test_components_with_partial_paths_and_project_boundaries(reader_command, organization, monkeypatch):
    run = reader_command
    chain(run)
    run("office", "init", "studio")
    for project in ("compiler", "editor", "library"):
        run("office", "join", "studio", "--as", project, at=project)
    run("edit", "T-1", "--add", "files=layout/", at="editor", output=False)
    run("edit", "T-5", "--add", "files=*.pdf", output=False)
    organization["library"].rename(organization["library"].with_name("away"))
    before = records(organization)
    protect(monkeypatch)
    args = ["--groups", "--office", "studio"]
    data = run("query", "type:card", *args)
    assert data == run("query", "type:card sort:-created", *args)
    a, b = data["groups"]
    assert a["members"] == ["compiler:T-2", "compiler:T-3", "compiler:T-4"]
    assert a["edges"] == [
        dict(left="compiler:T-2", right="compiler:T-3", paths=[["layout", "layout/header"]]),
        dict(left="compiler:T-2", right="compiler:T-4", paths=[["layout", "layout/footer"]])]
    assert b["members"] == ["compiler:T-5", "compiler:T-6"]
    assert data["isolated"] == ["compiler:T-7", "editor:T-1"]
    assert data["incomplete"] == ["compiler:T-1", "compiler:T-5"]
    assert "library" in data["unavailable"]
    text = run("query", "type:card", *args, output=False)
    assert "layout/header" in text and "Incomplete paths" in text and "library" in text
    assert records(organization) == before


def test_ranked_throughput_inclusion_limit_and_ties(reader_command, organization, monkeypatch, capsys):
    run = reader_command
    chain(run)
    run("edit", "T-7", "--priority", "1", output=False)
    before = records(organization)
    protect(monkeypatch)
    args = ["batch", "type:card"]
    ranked = run(*args)
    assert ranked["selected"] == ["compiler:T-7", "compiler:T-2", "compiler:T-5"]
    assert "complete paths" in ranked["excluded"]["compiler:T-1"][0]
    assert "compiler:T-2" in ranked["excluded"]["compiler:T-3"][0]
    assert run("batch", "type:card sort:-priority", "--limit", "1")["selected"] == ["compiler:T-2"]
    assert run(*args, "--limit", "1", "--include", "T-3")["selected"] == ["compiler:T-3"]
    assert run(*args, "--exclude", "T-2")["selected"] == [
        "compiler:T-7", "compiler:T-3", "compiler:T-4", "compiler:T-5"]
    best = run(*args, "--strategy", "throughput")
    assert best["optimal"] and best["selected"] == [
        "compiler:T-7", "compiler:T-3", "compiler:T-4", "compiler:T-5"]
    assert "cannot guarantee" in run(*args, output=False)
    assert cli.main([*args, "--include", "T-2", "--include", "compiler:T-3", "--dir",
                     str(organization["compiler"] / "todo"), "--format", "json"]) == 2
    impossible = json.loads(capsys.readouterr().out)
    assert not impossible["selected"] and len(impossible["errors"]) == 2
    assert "compiler:T-3" in impossible["excluded"]["compiler:T-2"][0]
    for forced in (["T-2", "T-7"], ["editor:T-2"]):
        assert cli.main([*args, "--limit", "1", "--dir", str(organization["compiler"] / "todo"),
                         "--format", "json", *(v for n in forced for v in ("--include", n))]) == 2
        assert json.loads(capsys.readouterr().out)["errors"]
    assert records(organization) == before


def test_batch_ongoing_outside_filter_and_unknown_scope(reader_command, organization):
    run = reader_command
    chain(run)
    run("office", "init", "studio")
    for project in ("compiler", "editor", "library"):
        run("office", "join", "studio", "--as", project, at=project)
    run("edit", "T-1", "--add", "files=layout/header", at="editor", output=False)
    run("brief", "T-2", "--writes", "layout/", output=False)
    organization["library"].rename(organization["library"].with_name("away"))
    args = ["batch", "ready:yes", "--office", "studio"]
    data = run(*args)
    assert "library" in data["unavailable"]
    assert "compiler:T-2" in data["excluded"]["compiler:T-4"][0]
    assert data["selected"] == ["compiler:T-5", "compiler:T-7", "editor:T-1"]
    run("edit", "T-1", "--status", "active", output=False)
    data = run(*args)
    assert data["selected"] == ["editor:T-1"]
    assert "Incomplete ongoing paths on compiler:T-1" in data["excluded"]["compiler:T-7"]


def test_throughput_matches_exhaustive_search_in_every_five_card_graph(monkeypatch):
    order = list("ABCDE")
    edges = list(combinations(order, 2))
    candidates = [set(group) for k in range(5, -1, -1) for group in combinations(order, k)]
    for mask in range(1 << len(edges)):
        graph = {n: set() for n in reversed(order)}
        for i, (a, b) in enumerate(edges):
            if mask & (1 << i):
                graph[a].add(b)
                graph[b].add(a)
        expected = next(s for s in candidates if all(graph[n].isdisjoint(s) for n in s))
        assert planning.select(order, graph, 5, "throughput") == (expected, True)
    monkeypatch.setattr(planning, "MAX_STATES", 1)
    assert planning.select(order, graph, 5, "throughput") == ({"A"}, None)
