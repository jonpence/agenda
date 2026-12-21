"""Immutable office records. Git keeps history, a private journal covers interrupted commits."""
import re
from datetime import UTC, datetime


class OfficeError(Exception):
    pass


_ID = re.compile("[0-9a-f]{32}")
_NAME = re.compile("[a-z][a-z0-9_-]{0,47}")
_GROUPS = ("projects", "inboxes", "messages")
_RECORD = re.compile(r"(projects|inboxes|messages)/([0-9a-f]{32})\.json")
_FIELDS = "id thread request kind card source target who body base head time previous"


def _require(ok, problem):
    if not ok:
        raise OfficeError(problem)


def _fields(records, keys):
    fields = set(keys.split())
    for key, item in records.items():
        _require(isinstance(item, dict) and item.keys() == fields
                 and all(isinstance(v, str) for v in item.values())
                 and item["id"] == key and _ID.fullmatch(key), "Invalid office record fields or identity")


def validate(projects, inboxes, messages):
    """Validate the entire proposed graph independently of file order or clock order."""
    _fields(projects, "id alias")
    _fields(inboxes, "id project name")
    _fields(messages, _FIELDS)
    aliases = set()
    for p in projects.values():
        _require(_NAME.fullmatch(p["alias"]) and p["alias"] not in aliases, "Invalid or duplicate project alias")
        aliases.add(p["alias"])
    names = set()
    for b in inboxes.values():
        key = b["project"], b["name"]
        _require(b["project"] in projects and _NAME.fullmatch(b["name"]) and key not in names,
                 "Invalid or duplicate inbox")
        names.add(key)
    for m in messages.values():
        try:
            utc = datetime.fromisoformat(m["time"]).tzinfo == UTC
        except ValueError:
            utc = False
        _require(utc and m["body"].strip() and re.fullmatch(r"[A-Z][A-Za-z]*-\d+", m["card"])
                 and bool(m["base"]) == bool(m["head"]) and m["source"] in inboxes and m["target"] in inboxes,
                 "Invalid office message")
    following = {}
    for m in messages.values():
        root = messages.get(m["thread"])
        _require(root and root["kind"] == "request" and root["thread"] == root["id"] and m["card"] == root["card"],
                 "Missing or mismatched thread root")
        if m["kind"] == "request":
            _require(not m["request"] and not m["previous"]
                     and inboxes[m["source"]]["project"] == inboxes[root["source"]]["project"],
                     "Invalid request or source project")
            continue
        request = messages.get(m["request"])
        _require(request and request["kind"] == "request"
                 and all(request[k] == m[k] for k in ("thread", "card", "base", "head")),
                 "Message does not match request")
        endpoints = m["source"], m["target"]
        forward = request["source"], request["target"]
        _require(m["kind"] in ("say", "reply") and (endpoints == forward[::-1]
                 or (m["kind"] == "say" and endpoints == forward)), "Invalid message direction")
        previous = messages.get(m["previous"])
        _require(previous and previous["id"] not in following and
                 (previous == request or (previous["kind"] == "say" and previous["request"] == request["id"])),
                 "Broken, forked or closed conversation")
        following[previous["id"]] = m["id"]
    # A disconnected cycle can have valid predecessors but no path from a request.
    for m in messages.values():
        if m["kind"] == "request":
            current = m["id"]
            while current in following:
                current = following.pop(current)
    _require(not following, "Cycle in conversation")
