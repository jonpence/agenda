"""One dependency graph per reader snapshot. Nodes are (permanent project ID, local card ID)."""
from collections import defaultdict

from .cli import ID_RE, exception_problem
from .office_store import OfficeError


class Dependencies:
    def __init__(self, reader):
        self.reader = reader
        self._edges = defaultdict(set)
        for edge in reader.active("depends"):
            self._edges[edge["project"], edge["card"]].add((edge["peer"], edge["other"]))
        self._nodes = {}
        self._resolved = {}

    def _node(self, node):
        if node not in self._nodes:
            self._nodes[node] = self._read(node)
        return self._nodes[node]

    @staticmethod
    def valid_references(card):
        return (not exception_problem(card.depends, getattr(card, "accept_waiting", []))
                and all(ID_RE.fullmatch(dep) for dep in card.depends))

    def _read(self, node):
        project, ident = node
        targets = self._edges.get(node, set()).copy()
        try:
            card = self.reader.backlog(project).cards.get(ident)
        except OfficeError:
            return "unavailable", targets
        if card is None:
            return "missing", targets
        if not self.valid_references(card):
            return "invalid dependencies", targets
        targets.update((project, dep) for dep in card.depends)
        if card.status not in ("done", "open", "active", "waiting", "moved", "dropped"):
            return "invalid status", targets
        return card.status, targets

    def _walk(self, roots, resolved):
        """Iterative DFS. Cache whether each node reaches a cycle or an unverifiable dependency."""
        problems = []
        path = {}
        stack = []

        def enter(node):
            status, children = self._node(node)
            unknown = status not in ("done", "open", "active", "waiting")
            if unknown:
                problems.append(f"{self.reader.label(node)}: unknown dependency ({status})")
            path[node] = len(stack)
            stack.append((node, iter(sorted(children))))
            resolved[node] = (False, unknown)

        for root in roots:
            if root in resolved:
                continue
            enter(root)
            while stack:
                current, children = stack[-1]
                other = next(children, None)
                if other is None:
                    stack.pop()
                    del path[current]
                    if not stack:
                        break
                    # Propagate a completed subtree just as for an already resolved child below.
                    other, current = current, stack[-1][0]
                elif other in path:
                    chain = [node for node, _ in stack[path[other]:]] + [other]
                    problems.append("dependency cycle: " + " -> ".join(map(self.reader.label, chain)))
                    resolved[current] = (True, resolved[current][1])
                    continue
                elif other not in resolved:
                    enter(other)
                    continue
                cycle, unknown = resolved[current]
                resolved[current] = (cycle or resolved[other][0], unknown or resolved[other][1])
        return problems

    def states(self, node, *, include_local=False):
        """Private edges by default. A known cycle blocks even a target already marked done."""
        edges = self._node(node)[1] if include_local else self._edges.get(node, ())
        targets = sorted(edges, key=self.reader.label)
        self._walk(targets, self._resolved)
        rows = []
        for target in targets:
            cycle, unknown = self._resolved[target]
            status, _ = self._node(target)
            if cycle:
                state, reason = "blocked", "dependency cycle"
            elif (status == "waiting" and not unknown and node[0] == target[0]
                  and self._accepted(node, target)):
                state, reason = "satisfied", "waiting"
            elif status in ("open", "active", "waiting"):
                state, reason = "blocked", status
            elif unknown:
                state, reason = "unknown", "unknown downstream dependency" if status == "done" else status
            else:
                state, reason = "satisfied", "done"
            rows.append(dict(target=self.reader.label(target), state=state, reason=reason))
        return rows

    def _accepted(self, node, target):
        backlog = self.reader.backlog(node[0])
        card = backlog.cards[node[1]]
        return getattr(card, "accept_waiting", []) and backlog.accepts_implementation(card, backlog.cards[target[1]])

    def problems(self, project):
        """Include stale edge sources even if their card disappeared from the checkout."""
        roots = {node for node in self._edges if node[0] == project}
        try:
            cards = self.reader.backlog(project).cards
        except OfficeError:
            return ["Project backlog unavailable"]
        roots.update((project, ident) for ident, card in cards.items()
                     if card.depends and card.status not in ("moved", "dropped"))
        return self._walk(sorted(roots), {})

    def check_add(self, source, target):
        if source == target:
            raise OfficeError("A dependency on the same card creates a cycle")
        status, _ = self._node(source)
        if status not in ("done", "open", "active", "waiting"):
            raise OfficeError(f"Cannot verify dependency source ({status})")
        reached = {}
        problems = self._walk([target], reached)
        if source in reached:
            raise OfficeError("Adding this dependency would create a cycle")
        if problems:
            raise OfficeError("Cannot verify dependency chain: " + problems[0])
