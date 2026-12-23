"""Suggest the next turn without taking it. Only identifiers and scheduling facts leave the reader."""
from collections import defaultdict
from datetime import datetime

from . import cli, office, office_mail, state
from .office_cards import Reader
from .office_store import OfficeError


_CLARIFICATION, _HUMAN_CHECK, _RESPONSE, _PREREQUISITE, _OTHER = range(5)


def _mail(store, available, selected, issues):
    addresses = office.Connection(store, None)
    for request, last in office_mail.pending_rounds(store):
        owner = store.inboxes[last["target"]]["project"]
        project = addresses.alias(owner)
        if selected is not None and project != selected:
            continue
        inbox = addresses.label(last["target"])
        if owner not in available:
            issues.add(f"{inbox} has pending request {request['id']} (checkout unavailable)")
            continue
        source = store.inboxes[request["source"]]["project"]
        origin = f"{addresses.alias(source)}:{request['card']}"
        clarify = last["target"] != request["target"]
        row = dict(action="clarify" if clarify else "respond", project=project, inbox=inbox,
                   final_responder=addresses.label(request["target"]), card=origin, request=request["id"],
                   thread=request["thread"], latest=last["id"])
        # Timestamps break ties between turns. They never determine who spoke last.
        yield (_CLARIFICATION if clarify else _RESPONSE, datetime.fromisoformat(last["time"]), request["id"]), row


def _cards(reader, project, backlog):
    """Collect a project's work before publishing any recommendations from it."""
    alias = reader.alias(project)
    ready, blocked = [], {}
    for card in backlog.cards.values():
        if (not cli.ID_RE.fullmatch(card.id) or card.status not in cli.STATUSES
                or not isinstance(card.priority, int) or card.kind not in backlog.kinds
                or not reader.dependencies.valid_references(card)):
            raise OfficeError("Invalid card or dependency")
        if not card.open:
            continue
        node = project, card.id
        label = reader.label(node)
        blockers = [s for s in reader.dependencies.states(node, include_local=True) if s["state"] != "satisfied"]
        if blockers:
            blocked[label] = blockers
            continue
        if cli.taken(backlog, card):
            continue
        if card.status == "waiting":
            action = "verify"
        elif not backlog.agent_kind(card.kind):
            action = "decide"
        else:
            action = "work"
        row = dict(action=action, project=alias, card=label, priority=card.priority, marked_next=bool(card.next))
        ready.append((backlog.sort_key(card), row))
    return ready, blocked


def recommend(store, *, project=None, show_all=False):
    result, _ = turns(Reader(store), project=project, show_all=show_all)
    return result


def turns(reader, *, project=None, show_all=False):
    """Return recommendations and the projects omitted because their work could not be verified."""
    store = reader.store
    if project is not None:
        reader.project(project)  # Reject an unknown filter before reading any checkout.
    available, issues = set(), set()
    unverified = set()
    needed_by = defaultdict(set)
    ready, blocked = [], {}
    for ident in sorted(store.projects, key=reader.alias):
        alias = reader.alias(ident)
        try:
            backlog = reader.backlog(ident)
        except OfficeError:
            issues.add(f"{alias} checkout unavailable")
            continue
        available.add(ident)
        try:
            choices, waiting = _cards(reader, ident, backlog)
            ready.extend(choices)
            blocked.update(waiting)
        except (OfficeError, cli.TodoError, state.StateError, OSError, TypeError, ValueError, AttributeError):
            unverified.add(alias)
            issues.add(f"{alias} cards or claims could not be verified")

    # A project filter limits who can take a turn, not whose work benefits from it.
    for label, edges in blocked.items():
        for edge in edges:
            if edge["state"] == "blocked" and edge["reason"] != "dependency cycle":
                needed_by[edge["target"]].add(label)
    queue = list(_mail(store, available, project, issues))
    for key, row in ready:
        if project is not None and row["project"] != project:
            continue
        row["needed_by"] = sorted(needed_by[row["card"]])
        tier = _PREREQUISITE if row["needed_by"] else _OTHER
        if row["action"] == "verify":
            tier = _HUMAN_CHECK
        queue.append(((tier, not row["marked_next"], key, row["project"]), row))
    queue.sort(key=lambda pair: pair[0])
    waiting = []
    for label, edges in sorted(blocked.items()):
        if project is not None and label.partition(":")[0] != project:
            continue
        waiting.append(dict(card=label, blockers=edges))
        for edge in edges:
            if edge["state"] == "unknown" or edge["reason"] == "dependency cycle":
                issues.add(f"{label} requires {edge['target']} ({edge['reason']})")
    result = dict(actions=[row for _, row in (queue if show_all else queue[:1])], total=len(queue),
                  blocked=waiting if show_all or not queue else [], issues=sorted(issues))
    return result, unverified


def render(result, markdown=False):
    lines = []
    for row in result["actions"]:
        if "request" in row:
            verb = "Clarify" if row["action"] == "clarify" else "Respond to"
            text = f"{row['inbox']}  {verb} request {row['request']} on {row['card']}"
            if row["action"] == "clarify":
                text += f" (final answer from {row['final_responder']})"
        else:
            verb = {"verify": "Human check", "decide": "Human decision", "work": "Ready for work"}[row["action"]]
            text = f"{row['card']}  {verb} (P{row['priority']})"
            if row["needed_by"]:
                text += "  Needed by " + ", ".join(row["needed_by"])
        lines.append(text)
    if not lines:
        lines.append("No available turn.")
    elif result["total"] > len(lines):
        lines.append(f"{result['total'] - len(lines)} more available. Use --all to see them.")
    for row in result["blocked"]:
        targets = ", ".join(f"{e['target']} ({e['reason']})" for e in row["blockers"])
        lines.append(f"{row['card']}  Waiting on {targets}")
    lines.extend(f"Warning: {issue}" for issue in result["issues"])
    return "\n".join(("- " if markdown else "") + line for line in lines)
