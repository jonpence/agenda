"""Project only reader-visible metadata into typed search rows. Never keep raw mail summaries."""
from collections import defaultdict
from dataclasses import replace
from pathlib import PureWindowsPath

from . import branch_claims, card_filters, cli, reviews
from .query import Row, timestamp
from .workload import DESK


def flag(value):
    return "yes" if value else "no"


def latest(*values):
    return max(filter(None, values), default=None)


def refs(project, ids):
    return list(dict.fromkeys(v for ident in ids for v in
                              (ident, ident if ":" in ident else f"{project}:{ident}")))


def relative(path):
    return path and not PureWindowsPath(path).anchor and ".." not in PureWindowsPath(path).parts


def make(record, project, data, *, kind=None, ident=None, body=None, title=(), group=""):
    kind = kind or record.kind.lower()
    ident = ident or record.source.id
    values = dict(type=kind, project=project, id=ident, **data)
    if not title:
        values["title"] = record.title
    values.setdefault("activity", values.get("created"))
    return Row(record, kind, values, {"title": title, "body": record.passages if body is None else body}, group)


def decision(record, project, data):
    body = record.passages[0]
    row = make(record, project, {})
    start = body.text.find("## " + data["heading"])
    for line in (data["open"] or "").splitlines():
        pos = body.text.find(line, max(0, start))
        if pos >= 0 and line.strip():
            row.values.setdefault("unsettled", []).append(line)
            row.spans.setdefault("unsettled", []).append((body, pos))
            start = pos + len(line)
    try:
        from .markdown import headings, parse
    except ImportError:
        row.unknown = ("heading",)
    else:
        text = data["body"]
        tokens = parse(text)
        if tokens is None:
            row.unknown = ("heading",)
        else:
            for h in headings(text, tokens):
                row.values.setdefault("heading", []).append(h.title)
                row.spans.setdefault("heading", []).append((body, h.span[0]))
    return row


def review(record, project, event, statuses):
    data = {k: event.get(k) for k in ("round", "finding", "severity", "line", "result")}
    data.update(card=refs(project, [event["card"]]), event=event["kind"], author=event["who"],
                created=timestamp(event.get("time")), revision=[event.get("head"), event.get("base")])
    if relative(event.get("file")):
        data["file"] = event["file"]
    if event["kind"] == "round":
        data["round"] = event["id"]
    if event["kind"] == "finding":
        status = statuses[event["id"]]
        data.update(disposition=status, unresolved=flag(status not in ("verified", "dismissed")), finding=event["id"])
    row = make(record, project, data)
    for p in record.passages[1:]:
        row.passages[p.field] = [p]
    return row


def statuses(events):
    return {f["id"]: f["status"] for f in reviews.findings(events)}


def card(record, project, data, groups, events, notes, agent):
    values = {k: data[k] for k in ("name", "kind", "status", "priority", "size", "needs")}
    dates = {k: timestamp(data[k]) for k in ("started", "done", "created")}
    activity = latest(*dates.values(), *(timestamp(e.get("time")) for e in events),
                      *(timestamp(n["created"]) for n in notes), *(timestamp(c["time"]) for c in data["claims"]))
    blockers = data["blocked_by"]
    declarations = tuple(f if relative(f) else None for f in data["files"])
    values.update(dates, activity=activity, desk=[flag(groups), *(("check", "decision")[DESK.index(g)] for g in groups)],
                  next=flag(data["next"]), claimant=[c["who"] for c in data["claims"]], claimed=flag(data["claims"]),
                  file=[f for f in declarations if f], blocker=refs(project, blockers), blocked=flag(blockers),
                  ready=flag(data["status"] == "open" and agent and not blockers and not data["claims"]),
                  depends=refs(project, data["depends"] + [d["target"] for d in data.get("office_dependencies", [])]),
                  relates=refs(project, data["relates"] + [r["card"] for r in data.get("office_links", [])]),
                  found=refs(project, data["found"]), decision=data["decisions"], review=[e["id"] for e in events],
                  verdict=[{"not checked": "unchecked", "not met": "unmet"}.get(c["verdict"], c["verdict"])
                           for c in data["criteria"]])
    for key in ("accept_waiting", "at_risk"):
        values[key.replace("_", "-")] = refs(project, data.get(key, []))
    parts = [p for p in record.passages[1:] if not p.field.startswith("N-")]
    row = make(record, project, values, title=record.passages[:1], body=parts)
    # Keep a marker for excluded paths so a partial list can never establish independence.
    writes = (path for claim in data["claims"] for path in branch_claims.paths(claim))
    row.declarations = declarations + tuple(p if isinstance(p, str) and relative(p) else None for p in writes)
    for p in parts:
        key = {cli.HUMAN_CHECK: "check", cli.CRITERIA: "criteria", "Description": "description",
               "Notes": "notes"}.get(p.heading)
        if p.field.startswith(("criteria:", "reason:")):
            key = "criteria"
        if key:
            row.passages.setdefault(key, []).append(p)
    return row


def annotation(record, project, note):
    ident = note["id"]
    title, body = [p for p in record.passages if p.field in (ident + ":title", ident)]
    data = dict(author=note["author"], card=refs(project, note["cards"]), created=timestamp(note["created"]),
                pinned=flag(note["pinned"]), handoff=flag(note["handoff"]))
    return make(replace(record, title=title.text, label=f"{project}:{ident}", passages=(body, title)),
                project, data, kind="annotation", ident=ident, body=(body,), title=(title,))


def correspondence(records, letters, entry, local, inboxes):
    rounds = defaultdict(list)
    for letter in letters:
        rounds[letter.request["id"]].append(letter)
    newest = latest(*(timestamp(letter.message["time"]) for letter in letters))
    for ident, items in rounds.items():
        request = items[0].request
        opening = records[ident]
        project = request["card"].split(":")[0] if ":" in request["card"] else local
        associated = request.get("associated", [])
        created = timestamp(request["time"])
        dates = {item.message["id"]: timestamp(item.message["time"]) for item in items}
        answer = dates.get(request["answer"])
        data = dict(origin=refs(project, [request["card"]]), associated=associated,
                    card=refs(project, [request["card"], *associated]), answered=flag(request["answer"]),
                    subject=opening.passages[0].text.splitlines()[0], messages=len(items))
        if answer and created and answer >= created:
            data["response-time"] = (answer - created).total_seconds()
        if not request["answer"] and inboxes:
            data["waiting"] = "us" if request["target_id"] in inboxes else "them"
        for letter in items:
            m = letter.message
            rec = records[m["id"]]
            sender = m.get("source") or (m["who"] or request["to"] if m["reply_to"] else m["who"])
            recipient = m.get("target") or (request["who"] if m["reply_to"] else m["to"])
            role = {"Request": "request", "Final answer": "answer", "Follow-up": "followup",
                    "Superseded answer": "superseded"}[letter.role]
            values = dict(data, author=m["who"], to=recipient, inbox=[sender, recipient],
                          role=role, created=dates[m["id"]])
            values["from"] = sender
            if inboxes:
                values["direction"] = "incoming" if m["target_id"] in inboxes else "outgoing"
            yield make(rec, project, values)
            if ident == m["id"]:
                route = f"{sender} → {recipient}"
                if len(items) > 1:
                    route += f"   ·   {len(items)} messages"
                summary = replace(rec, title=data["subject"], detail=route)
                ask = make(summary, project, dict(values, activity=latest(*dates.values())), kind="request")
                ask.spans["title"] = ask.spans["subject"] = [(opening.passages[0], 0)]
                yield ask
            yield make(rec, project, dict(values, rounds=len(rounds), messages=len(letters), activity=newest),
                       kind="thread", ident=entry, group=entry)


def link_rows(index):
    """Reverse edges are derived only after all visible records have been indexed."""
    cards = {row.record.label: row for row in index.rows if row.kind == "card"}
    live = {r.record.source: r.record.label for r in cards.values()
            if card_filters.unfinished(r.values["status"])}
    decisions = {r.record.source: r.record.label for r in index.rows if r.kind == "decision"}
    # A missing checkout can reference any project. Missing annotations also hide office links.
    incomplete = bool(index.unavailable_projects)
    missing_links = incomplete or any("relates" in r.unknown for r in cards.values())
    if missing_links:
        for row in cards.values():
            row.unknown += ("linked",)
    else:
        # Join on qualified labels. Only same-project links also match a bare ID.
        values = {label: row.values for label, row in cards.items()}
        for label, peers in card_filters.related_cards(values).items():
            project = values[label]["project"]
            ids = (values[peer]["id"] if values[peer]["project"] == project else peer for peer in sorted(peers))
            values[label]["linked"] = refs(project, ids)
    sources = (
        ("live-backlinks", "linking-card", live, missing_links),
        ("decision-backlinks", "linking-decision", decisions, incomplete or index.missing_decisions),
    )
    outgoing = defaultdict(list)
    counts = defaultdict(int)
    mentions = defaultdict(list)
    for target, groups in index.links.items():
        alias = index.resolver.alias(target) or index.local
        for hit in groups.get("Mentions", ()):
            mentions[hit.source, hit.field].extend(refs(alias, [target.id]))
        for hit in [*groups.get("Conversations started here", ()), *groups.get("Associated conversations", ())]:
            card = cards.get(f"{alias}:{target.id}")
            if card:
                card.values.setdefault("mail", []).append(hit.source.id)
    for row in cards.values():
        data = row.values
        if card_filters.unfinished(data["status"]):
            qualified = {ref for ref in data["blocker"] if ":" in ref}
            if len(qualified) == 1:
                counts[next(iter(qualified))] += 1
    for row in index.rows:
        source = row.record.source
        links = index.links.get(source, {})
        text = (*row.passages["title"], *row.passages["body"])
        row.values["mentions"] = [ref for p in text for ref in mentions.get((source, p.field), ())]
        if row.kind in ("card", "decision"):
            # Annotations share the parent card destination, but the author of the card
            # did not write those references. Count each other source just once.
            incoming = {h.source for hits in links.values() for h in hits
                        if h.source != source and not h.field.startswith("N-")}
            for origin in incoming:
                outgoing[origin].append(row.record.label)
            for count, name, labels, unknown in sources:
                if unknown:
                    row.unknown += (count, name)
                else:
                    row.values[name] = sorted(labels[ref] for ref in incoming if ref in labels)
                    row.values[count] = len(row.values[name])
        if row.kind != "annotation":
            row.values["backlinks"] = sum(len(hits) for hits in links.values())
        else:
            # A note opens on its parent card. Incoming links to that card don't cite the note.
            row.unknown += ("backlinks",)
        if row.kind == "card":
            row.values["unblocks"] = counts[row.record.label]
            if index.unavailable.intersection(index.resolver.projects):
                row.unknown += ("unblocks",)
        elif row.kind == "decision":
            row.values["cited-by"] = refs(row.values["project"], [h.source.id for h in links.get("Cards citing this decision", ())])

    # A target can follow its sources in the index. Collect every edge before
    # assigning the outgoing lists so the two directions agree in either order.
    for row in index.rows:
        if row.kind in ("card", "decision"):
            row.values["links-to"] = sorted(outgoing.get(row.record.source, ()))
            if "relates" in row.unknown:
                row.unknown += ("links-to",)
