"""Card filters shared by the short list and structured searches, without loading a search index."""
from collections import defaultdict


WORKABLE = ("open", "active")
UNFINISHED = (*WORKABLE, "waiting")
STATUSES = (*UNFINISHED, "done", "dropped", "moved")


def unfinished(status):
    return status in UNFINISHED


def one_of(choices, *, ignore_case=False):
    """List preserves the spelling of local identifiers. Search compares folded field values."""
    if ignore_case:
        folded = tuple(str(choice).casefold() for choice in choices)
        return lambda value: str(value).casefold() in folded
    return lambda value: value in choices


def comparison(op, limit):
    """Compare priorities and other ordered values after the caller has parsed the limit."""
    return {"<=": lambda value: value <= limit, ">=": lambda value: value >= limit,
            "<": lambda value: value < limit, ">": lambda value: value > limit,
            "=": lambda value: value == limit}[op]


def related_cards(cards, focus=None):
    """Map each visible card to its direct neighbours. List and show need only one card's results."""
    fields = (("depends", "it depends on", "depends on it"),
              ("found", "found while working on it", "found during it"),
              ("relates", "relates", "relates"))
    result = {key: {} for key in (cards if focus is None else (focus,))}
    incoming = defaultdict(dict)
    for source, data in cards.items():
        for field, forward, reverse in fields:
            for target in data.get(field, ()):
                if source == target or target not in cards:
                    continue
                if source in result:
                    result[source].setdefault(target, forward)
                if target in result:
                    incoming[target].setdefault(source, reverse)
    # Show the card's own reasons first, even if another card names it for a different reason.
    for target, peers in incoming.items():
        for source, reason in peers.items():
            result[target].setdefault(source, reason)
    return result
