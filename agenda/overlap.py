"""File declarations in one snapshot. No checkout access or cross-project edges."""
from collections import defaultdict
from pathlib import PurePosixPath


class Overlaps:
    """Index paths, not pairs. Even a file shared by every card takes linear space."""

    def __init__(self):
        self.paths = {}
        self.complete = set()
        self.unfinished = set()
        self.busy = set()
        self.unscoped = defaultdict(set)
        self.exact = defaultdict(set)
        self.below = defaultdict(set)
        self.siblings = defaultdict(set)

    def add(self, card, declarations, status, claimed):
        paths = set()
        complete = True
        for raw in declarations:
            if not raw or "*" in raw or "?" in raw:
                complete = False
                continue
            name = raw.replace("\\", "/").casefold()
            path = PurePosixPath(name)
            if not path.parts:
                complete = False
                continue
            paths.add((path, name.endswith("/")))
        self.paths[card] = paths
        if paths and complete:
            self.complete.add(card)
        if status in ("open", "active", "waiting"):
            self.unfinished.add(card)
            if status == "active" or claimed:
                self.busy.add(card)
                if card not in self.complete:
                    self.unscoped[card.project].add(card)
        for path, directory in paths:
            self.exact[card.project, path].add(card)
            for parent in path.parents:
                if parent.parts:
                    self.below[card.project, parent].add(card)
            if not directory and path.parent.parts:
                self.siblings[card.project, path.parent].add(card)

    def neighbors(self, card, *, siblings=False):
        """Containment works in either direction, including folders without a final slash."""
        others = set()
        for path, directory in self.paths[card]:
            others.update(self.exact[card.project, path])
            others.update(self.below.get((card.project, path), ()))
            for parent in path.parents:
                others.update(self.exact.get((card.project, parent), ()))
            if siblings and not directory:
                others.update(self.siblings.get((card.project, path.parent), ()))
        others.discard(card)
        return others

    def counts(self, card):
        missing = self.unscoped[card.project]
        result = {"unscoped": len(missing) - (card in missing)}
        if card in self.complete:
            others = self.neighbors(card)
            result.update(overlaps=len(others & self.unfinished), conflicts=len(others & self.busy))
        return result
