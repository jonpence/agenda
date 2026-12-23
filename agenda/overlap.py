"""Declared and observed paths in one snapshot. No checkout access or cross-project edges."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath


COVERAGE_NOTE = "Work outside Agenda is invisible to these checks."


@dataclass(frozen=True)
class Coverage:
    """Card counts before query filters. An unavailable project has no known counts."""
    project: str
    available: bool
    ongoing: int | None = None
    active: int | None = None
    claimed: int | None = None
    active_unclaimed: int | None = None
    scoped: int | None = None
    unscoped: int | None = None

    def summary(self, separator="  ·  "):
        if not self.available:
            return "Cards or claims unavailable"
        if not self.ongoing:
            return "No ongoing cards" + separator + "No live claims"
        noun = "card" if self.ongoing == 1 else "cards"
        parts = [f"{self.scoped}/{self.ongoing} ongoing {noun} with complete paths"]
        if self.unscoped:
            parts.append(f"{self.unscoped} incomplete")
        parts.append(f"{self.claimed} claimed" if self.claimed else "No live claims")
        if self.active_unclaimed:
            parts.append(f"{self.active_unclaimed} active without claims")
        return separator.join(parts)


class Overlaps:
    """Index paths, not pairs. Even a file shared by every card takes linear space."""

    def __init__(self):
        self.paths = {}
        self.complete = set()
        self.unfinished = set()
        self.busy = set()
        self.active = set()
        self.claimed = set()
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
                if status == "active":
                    self.active.add(card)
                if claimed:
                    self.claimed.add(card)
                if card not in self.complete:
                    self.unscoped[card.project].add(card)
        for path, directory in paths:
            self.exact[card.project, path].add(card)
            for parent in path.parents:
                if parent.parts:
                    self.below[card.project, parent].add(card)
            if not directory and path.parent.parts:
                self.siblings[card.project, path.parent].add(card)

    def coverage(self, projects, unavailable):
        """Group by internal identity, expose only the display name."""
        groups = defaultdict(set)
        for card in self.busy:
            groups[card.project].add(card)
        for label, key in projects:
            if key in unavailable:
                yield Coverage(label, available=False)
                continue
            ongoing = groups[key]
            active = ongoing & self.active
            missing = len(self.unscoped[key])
            yield Coverage(label, available=True, ongoing=len(ongoing), active=len(active),
                           claimed=len(ongoing & self.claimed), active_unclaimed=len(active - self.claimed),
                           scoped=len(ongoing) - missing, unscoped=missing)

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


def file_pairs(left, right):
    """Find collisions between literal Git paths without a product of the two diffs.

    A file can replace a directory on the other branch. Check ancestors in both
    directions, keeping exact matches on the first pass only.
    """
    def contained(paths, candidates, exact):
        index = defaultdict(list)
        for name in candidates:
            index[name.casefold()].append(name)
        for name in paths:
            key = name.casefold()
            if exact:
                for match in index.get(key, ()):
                    yield name, match
            while "/" in key:
                key = key.rpartition("/")[0]
                for match in index.get(key, ()):
                    yield name, match

    yield from contained(left, right, True)
    yield from ((a, b) for b, a in contained(right, left, False))
