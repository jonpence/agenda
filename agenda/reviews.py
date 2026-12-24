"""A card's append-only review history. Only coverage needs Git objects."""
import json
import os
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from . import state


class ReviewError(Exception):
    pass


# Required fields per event. The body holds the supporting evidence or reason.
FIELDS = {
    "report": ("head",),
    "round": ("base", "head", "scope", "checks", "omitted"),
    "finding": ("round", "severity", "file", "line", "expected"),
    "fix": ("finding", "head"),
    "recheck": ("finding", "head", "result"),
    "dismiss": ("finding",),
    "correct": ("target",),
    "merge": ("round", "base", "head", "checks", "omitted"),
}
COMMON = {"id", "card", "kind", "who", "after", "body"}
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
CARD = re.compile(r"[A-Z][A-Za-z]*-\d+")
LINKS = ("round", "finding", "target")


def _require(ok, message):
    if not ok:
        raise ReviewError(message)


def _valid(event):
    kind = event.get("kind")
    _require(isinstance(kind, str) and kind in FIELDS, f"unknown event kind {kind!r}")
    fields = COMMON.union(FIELDS[kind])
    extra = set(event) - fields - {"time", "mail"}
    _require(not extra, f"unexpected fields for {kind}: {', '.join(sorted(extra))}")
    for key in sorted(fields.union(event) - {"line", "after"}):
        value = event.get(key)
        _require(isinstance(value, str) and value.strip(), f"{kind} needs nonempty {key}")
    _require(SLUG.fullmatch(event["id"]), "use a lowercase event id of up to 64 letters, digits, - or _")
    _require(not re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", event["id"]), "reserved event filename")
    _require(CARD.fullmatch(event["card"]), "invalid original card id")
    after = event.get("after")
    _require(isinstance(after, list) and all(isinstance(x, str) for x in after)
             and len(set(after)) == len(after), "after must list distinct event ids")
    for key in ("base", "head"):
        if key in event:
            _require(OID.fullmatch(event[key]), f"{key} must be a full commit id")
    if "mail" in event:
        _require(re.fullmatch(r"[0-9a-f]{32}", event["mail"]), "mail must be a message id")
    if kind == "finding":
        _require(type(event.get("line")) is int and event["line"] > 0, "line must be positive")
        _require(event["severity"] in ("low", "medium", "high", "critical"), "invalid severity")
        path = event["file"].replace("\\", "/")
        _require(not re.match(r"^/|^[A-Za-z]:", path) and ".." not in path.split("/"),
                 "file must be relative to the repository")
    if kind == "recheck":
        _require(event["result"] in ("pass", "fail"), "recheck result must be pass or fail")


def _parents(event):
    return set(event["after"]).union(event[k] for k in LINKS if k in event)


def ordered(events):
    """Causal ordering, with ID as the tie breaker for concurrent siblings."""
    by_id = {}
    for event in events:
        _valid(event)
        ident = event["id"]
        _require(ident not in by_id, f"duplicate event id {ident}")
        by_id[ident] = event
    pending = {}
    for ident, event in by_id.items():
        pending[ident] = _parents(event)
        for ref in pending[ident]:
            _require(ref in by_id, f"{ident} links to missing event {ref}")
        for field in ("round", "finding"):
            if field in event:
                _require(by_id[event[field]]["kind"] == field, f"{ident} needs a {field} reference")
    result = []
    while pending:
        ready = sorted(i for i, links in pending.items() if not links)
        if not ready:
            raise ReviewError(f"cycle in review links involving {', '.join(sorted(pending))}")
        for ident in ready:
            result.append(by_id[ident])
            del pending[ident]
        for links in pending.values():
            links.difference_update(ready)
    return result


def _read(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
        _require(text.startswith("+++\n"), "missing TOML front matter")
        header, sep, body = text[4:].partition("\n+++\n")
        _require(sep, "missing closing +++")
        event = tomllib.loads(header)
        _require("body" not in event, "write evidence below the closing +++")
        event["body"] = body.strip()
        _valid(event)
        _require(event["id"] == path.stem, "event id must match the file name")
        return event
    except (ValueError, ReviewError) as exc:
        raise ReviewError(f"{path}: {exc}") from exc


def load(root, card):
    folder = Path(root, "reviews", card)
    if not folder.exists():
        return []
    return ordered(_read(p) for p in sorted(folder.iterdir()) if p.suffix == ".md")


def problems(root, cards):
    folder = Path(root, "reviews")
    if not folder.exists():
        return
    seen = {}
    for directory in sorted(folder.iterdir()):
        if not directory.is_dir():
            if directory.suffix == ".md":
                yield f"{directory}: expected a card directory"
            continue
        card = directory.name
        if card not in cards:
            yield f"{directory}: unknown card"
            continue
        try:
            for event in load(root, card):
                ident = event["id"]
                if ident in seen:
                    yield f"duplicate review id {ident} on {seen[ident]} and {card}"
                seen[ident] = card
        except (ReviewError, OSError) as exc:
            yield f"{card}: {exc}"


def git_bytes(root, *args, data=None):
    """Use only objects available locally, including in partial clones."""
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1",
               GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    try:
        p = subprocess.run(["git", "-C", root, *args], timeout=20, capture_output=True, env=env,
                           input=data, stdin=subprocess.DEVNULL if data is None else None)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def _git(root, *args):
    raw = git_bytes(root, *args)
    return raw.decode("utf8", "replace") if raw is not None else None


def resolve(root, ref):
    value = _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    _require(value and OID.fullmatch(value.strip()), f"cannot resolve commit {ref!r}")
    return value.strip()


def compare(root, reviewed, candidate):
    """Classify snapshots without treating ancestry as proof of review."""
    out = {"reviewed": reviewed, "candidate": candidate, "result": "unknown"}
    if not candidate:
        return out
    trees = _git(root, "rev-parse", "--end-of-options", reviewed + "^{tree}", candidate + "^{tree}")
    if trees is None:
        return out
    ids = [s for s in trees.splitlines() if OID.fullmatch(s)]
    if len(ids) != 2:
        return out
    if reviewed == candidate:
        out["result"] = "exact"
    elif ids[0] == ids[1]:
        out["result"] = "identical tree"
    else:
        paths = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", reviewed, candidate, "--")
        if paths is not None:
            out.update(result="changed", paths=paths.rstrip("\0").split("\0"),
                       diff=f"git diff {reviewed} {candidate} --")
    return out


def _tips(events):
    return sorted({e["id"] for e in events} - {ref for e in events for ref in _parents(e)})


def findings(events):
    """Keep independent dispositions visible when two worktrees disagree."""
    ancestors = {}
    current = {}
    for e in events:
        parents = _parents(e)
        prior = ancestors[e["id"]] = parents.union(*(ancestors[p] for p in parents))
        if e["kind"] == "finding":
            current[e["id"]] = [e]
        elif "finding" in e:
            old = current[e["finding"]]
            current[e["finding"]] = [x for x in old if x["id"] not in prior] + [e]
    for item, tips in current.items():
        status = "conflicting outcomes"
        if len(tips) == 1:
            last = tips[0]
            status = {"finding": "open", "dismiss": "dismissed", "fix": "awaiting recheck",
                      "recheck": "verified" if last.get("result") == "pass" else "failed"}[last["kind"]]
        yield {"id": item, "status": status, "events": [x["id"] for x in tips]}


def summary(events):
    rounds = [e for e in events if e["kind"] == "round"]
    items = list(findings(events))
    return {"rounds": len(rounds), "latest_head": rounds[-1]["head"] if rounds else None,
            "findings": items, "open": [f["id"] for f in items if f["status"] not in ("verified", "dismissed")]}


def history(root, card, events, candidate=None, base=None):
    merges = [e for e in events if e["kind"] == "merge"]
    if candidate:
        head = resolve(root, candidate)
        target = resolve(root, base) if base else None
    elif merges:
        head, target = merges[-1]["head"], merges[-1]["base"]
    else:
        head = (_git(root, "rev-parse", "--verify", "HEAD") or "").strip() or None
        target = None
    # Two independent reviews of the same revision need only one Git comparison.
    cached = lru_cache(maxsize=None)(compare)
    coverage = []
    for e in events:
        if e["kind"] == "round":
            coverage.append({"round": e["id"], **cached(root, e["head"], head),
                             "base": cached(root, e["base"], target)})
    return {"card": card, "events": events, "coverage": coverage, **summary(events)}


def brief(data):
    ids = ", ".join(data["open"]) or "none"
    return f"Reviews: {data['rounds']} round(s), latest head {data['latest_head'] or 'unknown'}, open findings: {ids}"


def render(data, markdown=False):
    lines = [("# " if markdown else "") + f"Review history for {data['card']}", brief(data)]
    statuses = {f["id"]: f["status"] for f in data["findings"]}
    corrections = {}
    for e in data["events"]:
        if e["kind"] == "correct":
            corrections.setdefault(e["target"], []).append(e["id"])
    for e in data["events"]:
        ident = e["id"]
        title = f"{ident}  {e['kind']} by {e['who']}"
        if ident in statuses:
            title += f" [{statuses[ident]}]"
        if ident in corrections:
            title += " (corrected by " + ", ".join(corrections[ident]) + ")"
        lines.extend(["", ("## " if markdown else "") + title])
        for key in ("card", "time", *FIELDS[e["kind"]], "mail"):
            if key in e:
                lines.append(f"- {key}: {e[key]}")
        lines.extend(["", e["body"]])
    for c in data["coverage"]:
        lines.extend(["", ("## " if markdown else "") + f"Coverage of {c['round']}"])
        for label, pair in (("head", c), ("base", c["base"])):
            lines.append(f"- {label}: {pair['result']} ({pair['reviewed']} vs {pair['candidate'] or 'unknown'})")
            if "diff" in pair:
                lines.append("  " + pair["diff"])
                lines.extend("  - " + p for p in pair["paths"])
    return "\n".join(lines)



OPTIONS = {
    "event": "unique event id (generated if omitted)",
    "who": "public role or alias, never inferred from Git or mail",
    "base": "review base, integration parent or comparison base",
    "head": "commit examined, fixed or integrated",
    "scope": "what the reviewer examined",
    "checks": "checks run and results",
    "omitted": "checks skipped or unknown",
    "round": "round id for this finding or integration",
    "severity": "low, medium, high or critical",
    "file": "repository-relative file at the reviewed revision",
    "line": "positive line number",
    "expected": "expected behaviour",
    "finding": "finding id being addressed",
    "result": "pass or fail",
    "target": "event id whose evidence is corrected",
    "mail": "optional local message id (no messages are imported)",
}


def _available(root, ident):
    existing = Path(root, "reviews").glob(f"*/{ident}.md")
    _require(not any(existing), f"duplicate review id {ident}")


def append(root, card, events, kind, fields, body, policy=None):
    """Resolve references before publishing. Never update a file already in the history."""
    event = dict(fields)
    ident = event.pop("event", uuid4().hex)
    event.update(id=ident, kind=kind, card=card, after=_tips(events), body=(body or "").strip(),
                 time=datetime.now(UTC).isoformat())
    for key in ("base", "head"):
        if key in event:
            event[key] = resolve(root, event[key])
    ordered([*events, event])
    if kind == "merge":
        parent = resolve(root, event["head"] + "^1")
        _require(parent == event["base"], "--base must be the integration commit's first parent")
    _available(root, ident)
    folder = Path(root, "reviews", card)
    fields = "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in event.items() if k != "body")
    text = f"+++\n{fields}\n+++\n\n{event['body']}\n"
    if policy:
        policy.require(card + ".md", text)
    folder.mkdir(parents=True, exist_ok=True)
    _require(state.publish(folder / f"{ident}.md", lambda f: f.write(text)), f"duplicate event {ident}")
    return event


def plan_copy(source, destination, pairs):
    copies = []
    for old, new in pairs:
        events = load(source, old)
        if not events:
            continue
        target = Path(destination, "reviews", new)
        _require(not target.exists(), f"review destination already exists: {target}")
        for e in events:
            _available(destination, e["id"])
            name = e["id"] + ".md"
            copies.append((Path(source, "reviews", old, name).read_text(encoding="utf8"), target / name))
    return copies


def copy_events(copies):
    for text, target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        _require(state.publish(target, lambda f, content=text: f.write(content)), f"review already exists: {target}")
