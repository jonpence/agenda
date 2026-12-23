"""A view of the launching participant's correspondence, independent of the card filter."""
from collections import defaultdict
from dataclasses import dataclass

from .reader import MissingRecord


def request_id(message):
    return message.get("request") or message.get("reply_to") or message["id"]


@dataclass(frozen=True)
class Letter:
    number: int
    request: dict
    message: dict

    @property
    def role(self):
        if self.message.get("superseded_by"):
            return "Superseded answer"
        if self.message["id"] == self.request["id"]:
            return "Request"
        if self.message["id"] == self.request["answer"]:
            return "Final answer"
        return "Follow-up"

    @property
    def parties(self):
        m = self.message
        if "source" in m:
            sender = m["source"]
            if m["who"]:
                sender += f" ({m['who']})"
            return sender, m["target"]
        if m["reply_to"]:
            return m["who"] or self.request["to"], self.request["who"]
        return m["who"] or "Sender unspecified", m["to"]

    @property
    def caption(self):
        sender, _ = self.parties
        line = self.message["body"].strip().splitlines()[0]
        return f"R{self.number}  ·  {self.role}  ·  {sender}  —  {line[:90]}"


class Conversations:
    """Group only visible summaries. The real thread root may be private.

    Use the first visible request as the entry point. Card associations stay
    on the rounds that included those projects. Load bodies only on demand.
    """

    def __init__(self, summaries=()):
        self.rounds = {}
        self.by_card = defaultdict(dict)
        self.entries = {}
        roots = {}
        for row in summaries:
            entry = roots.setdefault(row["thread"], row["id"])
            self.entries[row["id"]] = entry
            self.rounds.setdefault(entry, []).append(row)
            for ref in (row["card"], *row.get("associated", [])):
                self.by_card[ref].setdefault(entry, row["id"])

    def rows(self, query, *, waiting=None, inboxes=()):
        """Filter whole threads by the original parties to visible, unanswered requests."""
        side = {"us": "target_id", "them": "source_id"}.get(waiting)

        def latest(item):
            return max(r["time"] for r in item[1])

        for entry, rounds in sorted(self.rounds.items(), key=latest, reverse=True):
            unanswered = [r for r in rounds if not r["answer"]]
            if side and not any(r.get(side) in inboxes for r in unanswered):
                continue
            if query and not any(query in value.casefold() for r in rounds for value in (
                r["body"], r["card"], *r.get("associated", []), r["who"], r.get("source", ""),
                r.get("target") or r.get("to", ""))):
                continue
            count = len(rounds)
            yield dict(id=entry, title=rounds[0]["body"].strip() or "Untitled request",
                       status="open" if unanswered else "answered",
                       caption=f"{rounds[0]['card']}  ·  {count} round" + ("s" if count != 1 else ""))

    def locate(self, resolver, ident):
        """Check this exact message, even if another round in the thread is visible."""
        for row in resolver.conversation(ident):
            if row["id"] == ident and request_id(row) in self.entries:
                return self.entries[request_id(row)]
        raise MissingRecord(ident)

    def letters(self, resolver, entry):
        rounds = {r["id"]: (n, r) for n, r in enumerate(self.rounds[entry], 1)}
        return [Letter(*rounds[request_id(m)], m) for m in resolver.conversation(entry)
                if request_id(m) in rounds]
