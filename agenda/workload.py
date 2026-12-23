"""Work behind the reader's totals. Never export a nonparticipant's message or its identifiers."""
from dataclasses import dataclass, field

from . import cli, office, office_next, office_overview, state

WORK = ("turns", "active", "blocked", "human_checks")
MAIL = ("conversations", "requests", "incoming", "outgoing", "clarifications")
DESK = ("ready to try", "decisions")


def desk_groups(backlog, card):
    """Membership is independent of who is reading or claiming the card."""
    if not card.open:
        return ()
    groups = []
    if card.status == "waiting":
        groups.append("ready to try")
    if not backlog.agent_kind(card.kind):
        groups.append("decisions")
    return tuple(groups)


@dataclass
class Desk:
    """One row per card, even when a decision also needs a check."""
    cards: list = field(default_factory=list)
    unavailable: list = field(default_factory=list)

    def include(self, backlog, alias):
        for card in backlog.cards.values():
            groups = desk_groups(backlog, card)
            if not groups:
                continue
            ref = f"{alias}:{card.id}" if alias else card.id
            kind = backlog.kinds.get(card.kind, {}).get("name", card.kind)
            self.cards.append(dict(id=card.id, qualified_id=ref, project=alias, groups=groups,
                                   kind=card.kind, kind_name=kind, title=card.title, status=card.status,
                                   priority=card.priority, priorities=backlog.priorities, order=backlog.sort_key(card),
                                   body=card.body, decisions=card.decisions, files=card.files))

    def matches(self, query):
        query = query.strip().casefold()
        return [row for row in self.cards if any(query in row[field].casefold()
                for field in ("qualified_id", "title", "kind", "kind_name"))]


@dataclass
class Overview:
    counts: dict = field(default_factory=dict)
    rows: dict = field(default_factory=lambda: {key: [] for key in WORK + MAIL})
    warnings: list = field(default_factory=list)

    def count_work(self):
        for key in WORK:
            self.counts.setdefault(key, len(self.rows[key]))


def standalone(backlog, requests):
    """Use pick's eligibility and priority order. Standalone mail has no office turn routing."""
    result = Overview()
    rows = result.rows
    for card in sorted((c for c in backlog.cards.values() if c.open), key=backlog.sort_key):
        item = dict(card=card.id)
        blockers = backlog.blocked(card)
        if blockers:
            reasons = [dict(target=ref, reason=backlog.cards[ref].status if ref in backlog.cards else "missing")
                       for ref in blockers]
            rows["blocked"].append(dict(item, blockers=reasons))
        if card.status == "waiting":
            rows["human_checks"].append(item)
        elif cli.taken(backlog, card):
            rows["active"].append(item)
        elif not blockers and backlog.agent_kind(card.kind):
            rows["turns"].append(dict(item, action="work", priority=card.priority))
    result.count_work()
    if requests is None:
        result.warnings.append("Standalone mail unavailable")
        result.counts.update(requests=None, conversations=None)
        return result
    threads = {}
    for row in requests:
        if not row["answer"]:
            entry = dict(card=row["card"], latest=row["id"], subject=row["body"], inbox=row["to"])
            rows["requests"].append(entry)
            threads.setdefault(row["thread"], entry)
    rows["conversations"] = list(threads.values())
    result.counts.update(requests=len(rows["requests"]), conversations=len(threads))
    return result


def connected(reader, project):
    scope = ("project", reader.project(project)) if project is not None else ("office", None)
    totals, rounds = office_overview.workload(reader, scope=scope)
    summary = next(row for row in totals if row.get("project") == project)
    result = Overview()
    for key in MAIL:
        if key in summary:
            result.counts[key] = summary[key]
    result.counts["human_checks"] = summary.get("human_checks", summary.get("known_human_checks"))

    # Collect only rounds the launching participant can open. An earlier
    # request in the same conversation may belong to someone else.
    visible = {r["id"]: r for r in reader.correspondence.for_card(None)}
    addresses = office.Connection(reader.store, reader.local)
    threads = {}
    for request, last, fields in rounds:
        if request["id"] not in visible:
            continue
        row = visible[request["id"]]
        entry = dict(card=row["card"], latest=last["id"], subject=last["body"].splitlines()[0],
                     inbox=addresses.label(last["target"]), final_responder=row["target"])
        threads.setdefault(request["thread"], entry)
        for key in fields:
            if key in result.counts:
                result.rows[key].append(entry)
    result.rows["conversations"] = list(threads.values())

    queue, unverified = office_next.turns(reader, project=project, show_all=True)
    for turn in queue["actions"]:
        if "request" in turn:
            if turn["request"] not in visible:
                # Keep the ranking without revealing even a hidden root ID.
                turn = dict(action="private")
            else:
                turn.pop("thread")
                turn["subject"] = reader.store.messages[turn["latest"]]["body"].splitlines()[0]
        result.rows["turns"].append(turn)
    result.rows["blocked"] = queue["blocked"]
    for row in totals:
        if row["kind"] != "project" or (project is not None and row["project"] != project):
            continue
        alias = row["project"]
        if row["checkout"] == "unavailable":
            result.warnings.append(f"{alias} checkout unavailable")
            if project is not None:
                result.counts.update(active=None, turns=None, blocked=None)
            continue
        backlog = reader.backlog(reader.project(alias))
        for card in backlog.cards.values():
            if card.status == "waiting":
                result.rows["human_checks"].append(dict(card=f"{alias}:{card.id}"))
        if alias in unverified:
            result.warnings.append(f"{alias} cards or claims could not be verified")
            if project is not None:
                result.counts.update(active=None, turns=None, blocked=None)
            continue
        try:
            active = [dict(card=f"{alias}:{card.id}") for card in backlog.cards.values() if cli.taken(backlog, card)]
        except (cli.TodoError, state.StateError, OSError):
            result.counts["active"] = None
            result.warnings.append(f"{alias} claims unavailable")
        else:
            result.rows["active"].extend(active)
    result.count_work()
    return result
