"""Explain eligibility using the same snapshot as the search results."""
from dataclasses import dataclass

from .overlap import file_pairs


def barriers(row, overlaps):
    card, values = row.record.source, row.values
    if values["status"] != "open":
        yield "Status is " + values["status"]
    if values["claimed"] == "yes":
        yield "Already claimed"
    if values["blocker"]:
        yield "Waiting on " + ", ".join(v for v in values["blocker"] if ":" in v)
    if (values["ready"] != "yes" and values["status"] == "open"
            and values["claimed"] == "no" and not values["blocker"]):
        yield "Requires a person"
    if card not in overlaps.complete:
        yield "This card needs complete paths"


@dataclass(frozen=True)
class Edge:
    left: str
    right: str
    paths: tuple[tuple[str, str], ...]

    def evidence(self):
        return ", ".join(a if a == b else f"{a} ↔ {b}" for a, b in self.paths)


@dataclass(frozen=True)
class Group:
    members: tuple[str, ...]
    edges: tuple[Edge, ...]


@dataclass(frozen=True)
class Groups:
    groups: list[Group]
    isolated: list[str]
    incomplete: list[str]
    unavailable: list[str]

    def lines(self):
        if not (self.groups or self.isolated or self.incomplete):
            yield "No matching cards", ""
        for i, group in enumerate(self.groups, 1):
            yield f"Group {i}", ", ".join(group.members)
            for edge in group.edges:
                yield f"  {edge.left} + {edge.right}", edge.evidence()
        for title, cards in (("Isolated", self.isolated), ("Incomplete paths", self.incomplete),
                             ("Unavailable", self.unavailable)):
            for card in cards:
                yield title, card


class Plan:
    """Only build the induced graph on demand. Identity stays internal, labels travel."""

    def __init__(self, index, hits):
        self.paths = index.overlaps
        self.rows = {row.record.label: row for row in index.card_rows.values()}
        self.names = {card: row.record.label for card, row in index.card_rows.items()}
        self.cards = {hit.label: hit.source for hit in hits if hit.kind == "Card" and hit.source in self.paths.paths}
        self.unavailable = sorted(index.unavailable)
        selected = set(self.cards.values())
        self.adjacent = {name: {self.names[c] for c in self.paths.neighbors(card) & selected}
                         for name, card in self.cards.items()}

    def groups(self):
        components, isolated, incomplete = [], [], []
        seen = set()
        for name in sorted(self.cards):
            if self.cards[name] not in self.paths.complete:
                incomplete.append(name)
            elif not self.adjacent[name]:
                isolated.append(name)
            if name in seen or not self.adjacent[name]:
                continue
            pending, members = {name}, set()
            while pending:
                current = pending.pop()
                members.add(current)
                pending.update(self.adjacent[current] - members)
            seen.update(members)
            ordered = tuple(sorted(members))
            paths = {n: {str(p) for p, _ in self.paths.paths[self.cards[n]]} for n in ordered}
            edges = tuple(Edge(a, b, tuple(sorted(file_pairs(paths[a], paths[b]))))
                          for a in ordered for b in sorted(self.adjacent[a]) if a < b)
            components.append(Group(ordered, edges))
        return Groups(components, isolated, incomplete, self.unavailable)

    def reasons(self, name):
        card = self.cards[name]
        yield from barriers(self.rows[name], self.paths)
        conflicts = self.paths.neighbors(card) & self.paths.busy
        unknown = self.paths.unscoped[card.project] - {card}
        if conflicts:
            yield "Shares files with ongoing work " + ", ".join(sorted(self.names[c] for c in conflicts))
        if unknown:
            yield "Incomplete ongoing paths on " + ", ".join(sorted(self.names[c] for c in unknown))

    def batch(self, *, limit=None, strategy="priority", ordered=False, include=(), exclude=()):
        """Fixed cards are constraints. Never silently discard an impossible choice."""
        order = list(self.cards)
        if not ordered:
            order.sort(key=lambda n: (self.rows[n].values["priority"], n))
        fixed, skipped = set(include), set(exclude)
        reasons = {name: list(self.reasons(name)) for name in order}
        for name in sorted(skipped | fixed):
            if name not in reasons:
                reasons[name] = ["Outside the results or unavailable"]
            if name in skipped:
                reasons[name].append("Excluded by choice")
            if name in fixed and (others := self.adjacent.get(name, set()) & fixed):
                reasons[name].append("Conflicts with fixed " + ", ".join(sorted(others)))
        errors = [f"{name}  ·  " + ", ".join(reasons[name]) for name in sorted(fixed) if reasons[name]]
        if limit is not None and len(fixed) > limit:
            errors.append(f"{len(fixed)} fixed choices exceed the limit of {limit}")
        selected = set()
        optimal = None
        if not errors:
            selected.update(fixed)
            available = [n for n in order if n not in fixed and not reasons[n] and not self.adjacent[n] & fixed]
            room = len(available) if limit is None else limit - len(fixed)
            choices, optimal = select(available, self.adjacent, room, strategy)
            selected.update(choices)
        for name in order:
            if name in selected or reasons[name]:
                continue
            if errors:
                reasons[name].append("Resolve fixed choices first")
            elif common := self.adjacent[name] & selected:
                reasons[name].append("Shares files with " + ", ".join(sorted(common)))
            else:
                reasons[name].append("Limit reached")
        return Batch(strategy, limit, [n for n in order if n in selected], sorted(fixed),
                     {n: r for n, r in reasons.items() if r}, errors, optimal, self.unavailable)


MAX_STATES = 10_000
CAUTION = "Declared paths cannot guarantee independence. Work outside Agenda is invisible."


@dataclass(frozen=True)
class Batch:
    strategy: str
    limit: int | None
    selected: list[str]
    fixed: list[str]
    excluded: dict[str, list[str]]
    errors: list[str]
    optimal: bool | None
    unavailable: list[str]
    caution: str = CAUTION

    def summary(self):
        if self.errors:
            return "Cannot satisfy fixed choices"
        count = str(len(self.selected)) + " selected"
        if self.strategy == "throughput":
            return count + ("  ·  Maximum for known candidates" if self.optimal else "  ·  Maximum unknown")
        return count + "  ·  Ranked order"

    def lines(self):
        yield self.summary(), ""
        for error in self.errors:
            yield "Cannot include", error
        for name in self.selected:
            yield "Fixed" if name in self.fixed else "Selected", name
        for name, reasons in self.excluded.items():
            yield "Skipped " + name, " / ".join(reasons)
        if self.unavailable:
            yield "Unavailable", ", ".join(self.unavailable)
        yield "Note", self.caution


def select(order, adjacent, limit, strategy):
    """Seed with ranked greedy selection, then branch in the same order.

    Each bit represents a candidate. The first maximum wins ties. Prune
    when even taking every remaining card cannot improve the incumbent.
    """
    best = set()
    for name in order:
        if len(best) == limit:
            break
        if best.isdisjoint(adjacent[name]):
            best.add(name)
    if strategy == "priority":
        return best, None
    if len(best) == limit or len(best) == len(order):
        return best, True
    bits = {name: 1 << i for i, name in enumerate(order)}
    masks = [sum(bits.get(other, 0) for other in adjacent[name]) for name in order]
    pending = [((1 << len(order)) - 1, 0)]
    for _ in range(MAX_STATES):
        if not pending:
            break
        remaining, chosen = pending.pop()
        if chosen.bit_count() + remaining.bit_count() <= len(best):
            continue
        bit = remaining & -remaining
        rest = remaining ^ bit
        pending.append((rest, chosen))
        chosen |= bit
        if chosen.bit_count() > len(best):
            best = {name for name, b in bits.items() if b & chosen}
            if len(best) == limit:
                return best, True
        pending.append((rest & ~masks[bit.bit_length() - 1], chosen))
    return best, True if not pending else None
