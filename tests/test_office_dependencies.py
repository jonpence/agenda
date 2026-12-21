"""Exercise graph semantics independently of storage, CLI formatting and worktree selection."""
from types import SimpleNamespace

import pytest

from agenda.office_dependencies import Dependencies
from agenda.office_store import OfficeError


A = "compiler", "T-1"
B = "library", "T-1"
C = "editor", "T-1"


class Snapshot:
    def __init__(self):
        self.projects = {}
        self.edges = []
        for node in (A, B, C):
            self.card(node)

    def card(self, node, status="open", *depends):
        root = self.projects.setdefault(node[0], SimpleNamespace(cards={}))
        root.cards[node[1]] = SimpleNamespace(status=status, depends=list(depends))

    def edge(self, source, target):
        self.edges.append(dict(project=source[0], card=source[1], peer=target[0], other=target[1]))

    def active(self, kind):
        assert kind == "depends"
        return iter(self.edges)

    def label(self, node):
        return ":".join(node)

    def backlog(self, project):
        if project not in self.projects:
            raise OfficeError("private diagnostic")
        return self.projects[project]


@pytest.mark.parametrize(("status", "state"), [
    ("done", "satisfied"), ("active", "blocked"), ("waiting", "blocked"), ("open", "blocked"),
    ("moved", "unknown"), ("dropped", "unknown"), ("missing", "unknown"), ("unavailable", "unknown"),
])
def test_only_done_satisfies_a_private_dependency(status, state):
    snap = Snapshot()
    snap.edge(A, B)
    if status == "unavailable":
        del snap.projects[B[0]]
    elif status == "missing":
        snap.projects[B[0]].cards.clear()
    else:
        snap.card(B, status)
    graph = Dependencies(snap)
    assert graph.states(A) == [dict(target="library:T-1", state=state, reason=status)]
    assert graph.states(B) == []
    issues = graph.problems(A[0])
    if state == "unknown":
        assert len(issues) == 1 and "library:T-1" in issues[0] and status in issues[0]
        assert "private diagnostic" not in issues[0]
        with pytest.raises(OfficeError):
            graph.check_add(C, B)
    else:
        assert issues == []
        graph.check_add(C, B)


@pytest.mark.parametrize("status", ["dropped", "moved", "missing"])
def test_private_source_must_still_exist(status):
    snap = Snapshot()
    snap.edge(A, B)
    if status == "missing":
        snap.projects[A[0]].cards.clear()
    else:
        snap.card(A, status)
    graph = Dependencies(snap)
    assert "compiler:T-1" in graph.problems("compiler")[0]
    with pytest.raises(OfficeError):
        graph.check_add(A, C)


def test_a_cycle_through_both_local_and_private_edges_blocks_done_cards():
    snap = Snapshot()
    local = ("library", "T-2")
    snap.card(A, "done")
    snap.card(B, "done", "T-2")
    snap.card(local, "done")
    snap.edge(A, B)
    with pytest.raises(OfficeError, match="cycle"):
        Dependencies(snap).check_add(local, A)
    snap.edge(local, A)
    snap.edge(C, B)
    graph = Dependencies(snap)
    for node in (A, local, C):
        row, = graph.states(node)
        assert row["state"] == "blocked" and "cycle" in row["reason"]
    issue, = graph.problems("editor")
    assert all(name in issue for name in ("cycle", "compiler:T-1", "library:T-1", "library:T-2"))
    with pytest.raises(OfficeError, match="cycle"):
        graph.check_add(C, local)


def test_transitive_unknowns_prevent_new_edges_and_invalidate_done_targets():
    snap = Snapshot()
    snap.edge(B, C)
    del snap.projects[C[0]]
    with pytest.raises(OfficeError, match="unavailable"):
        Dependencies(snap).check_add(A, B)
    snap.edge(A, B)
    assert Dependencies(snap).states(A)[0]["state"] == "blocked"
    snap.card(B, "done")
    graph = Dependencies(snap)
    assert graph.states(A)[0]["state"] == "unknown"
    assert "editor:T-1" in graph.problems("compiler")[0]


def test_local_cycles_and_malformed_links_are_scoped_to_reachable_work():
    snap = Snapshot()
    snap.card(B, "done", "T-2")
    snap.card(("library", "T-2"), "open", "T-1")
    snap.card(C, "done", "invalid link")
    graph = Dependencies(snap)
    assert graph.problems("compiler") == []
    assert "cycle" in graph.problems("library")[0]
    with pytest.raises(OfficeError, match="cycle"):
        graph.check_add(A, A)
    with pytest.raises(OfficeError, match="invalid dependencies"):
        graph.check_add(A, C)


def test_a_long_diamond_is_not_a_cycle_and_shared_nodes_are_reusable():
    snap = Snapshot()
    for n in range(1, 2000):
        snap.card(("library", f"T-{n}"), "done", f"T-{n + 1}")
    snap.card(("library", "T-2000"), "done")
    snap.card(C, "done")
    snap.edge(A, B)
    snap.edge(A, C)
    snap.edge(C, ("library", "T-1500"))
    graph = Dependencies(snap)
    assert [r["state"] for r in graph.states(A)] == ["satisfied", "satisfied"]
    assert graph.problems("compiler") == []
    graph.check_add(("library", "T-2"), ("library", "T-1999"))
    with pytest.raises(OfficeError, match="cycle"):
        graph.check_add(("library", "T-2000"), A)
