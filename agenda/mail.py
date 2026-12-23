"""Local correspondence. The manifest and each message are published once, never edited."""
import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .state import publish


class MailError(Exception):
    """A mailbox cannot be used or a message cannot be delivered."""


_ID = re.compile("[0-9a-f]{32}")
MESSAGE_PREFIX = "agenda:message/"
MESSAGE_LINK = rf"{MESSAGE_PREFIX}(?:local|office)/{_ID.pattern}/{_ID.pattern}"
_FIELDS = {"id", "thread", "reply_to", "card", "to", "who", "body", "base", "head", "time"}


def message_link(kind, source, ident):
    """Only opaque identities travel. The receiving checkout supplies its own binding."""
    return f"{MESSAGE_PREFIX}{kind}/{source}/{ident}"


def message_id(value, kind, source):
    """Accept a bare ID or one complete link to the already selected mail source."""
    if _ID.fullmatch(value):
        return value
    if re.fullmatch(MESSAGE_LINK, value):
        ident = value.rsplit("/", 1)[1]
        if message_link(kind, source, ident) == value:
            return ident
    raise MailError("no such mail message in this view")


@contextmanager
def _access(directory):
    try:
        yield
    except OSError as e:
        raise MailError(f"cannot access mailbox {directory}: {e}") from e


def _load(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as e:
        raise MailError(f"invalid mailbox file {path}: {e}") from e
    if not isinstance(record, dict):
        raise MailError(f"invalid mailbox file {path}")
    return record


def _publish(path, record):
    return publish(path, lambda f: json.dump(record, f, ensure_ascii=False, indent=1))


def _filename(message):
    if message["reply_to"]:
        return f"reply-{message['reply_to']}.json"
    return f"request-{message['id']}.json"


def _validate(message, path):
    if message.keys() != _FIELDS or not all(isinstance(v, str) for v in message.values()):
        raise MailError(f"invalid message fields in {path}")
    if (bool(message["base"]) != bool(message["head"])
            or not _ID.fullmatch(message["id"]) or not _ID.fullmatch(message["thread"])
            or (message["reply_to"] and not _ID.fullmatch(message["reply_to"]))
            or not message["card"].strip() or not message["body"].strip()
            or bool(message["to"].strip()) == bool(message["reply_to"])
            or path.name != _filename(message)):
        raise MailError(f"invalid message in {path}")
    try:
        stamp = datetime.fromisoformat(message["time"])
    except ValueError as e:
        raise MailError(f"invalid message time in {path}") from e
    if stamp.tzinfo != UTC:
        raise MailError(f"expected UTC message time in {path}")


def _request(messages, ident):
    message = messages.get(ident)
    if not message or message["reply_to"]:
        raise MailError(f"no such request: {ident}")
    return message


def _root(messages, thread, card):
    root = _request(messages, thread)
    if root["thread"] != thread or root["card"] != card:
        raise MailError(f"{thread} is not a root request for {card}")


class Mailbox:
    def __init__(self, directory, key):
        self.directory = Path(directory)
        # A sandbox's temp directory can take most of MAX_PATH before the mailbox and ids.
        if os.name == "nt":
            path = os.path.abspath(directory)
            if not path.startswith("\\\\?\\"):
                path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
            self.directory = Path(path)
        self.key = key
        self._manifest = self.directory / "manifest.json"
        self._identity = None
        self._names = set()
        self._messages = {}

    def init(self):
        with _access(self.directory):
            if self._identity is None:
                self.directory.mkdir(parents=True, exist_ok=True)
                if all(name.endswith(".tmp") for name in os.listdir(self.directory)):
                    _publish(self._manifest, {"schema": 1, "key": self.key, "id": uuid4().hex})
            return self.identity()   # Also verifies the winner of a concurrent init.

    def identity(self):
        with _access(self.directory):
            try:
                manifest = _load(self._manifest)
            except FileNotFoundError as e:
                raise MailError(f"mailbox manifest missing at {self._manifest}, check the path and mail init") from e
        ident = manifest.get("id")
        if (type(manifest.get("schema")) is not int or manifest["schema"] != 1
                or not isinstance(ident, str) or not _ID.fullmatch(ident)):
            raise MailError(f"invalid mailbox manifest at {self._manifest}")
        if manifest.get("key") != self.key:
            raise MailError(f"mailbox {self.directory} belongs to another backlog")
        if self._identity is not None and ident != self._identity:
            raise MailError(f"mailbox identity changed at {self.directory}")
        self._identity = ident
        return ident

    def read(self):
        with _access(self.directory):
            ident = self.identity()
            names = {n for n in os.listdir(self.directory) if n.endswith(".json") and n != self._manifest.name}
            if self._names - names:
                raise MailError(f"messages disappeared from mailbox {self.directory}")
            pending = names - self._names
            if pending:
                self._read_new(pending, ident)
            return [m.copy() for m in self._messages.values()]

    def answer(self, request):
        """A long wait needs only the request and its one possible answer, regardless of mailbox size."""
        if not _ID.fullmatch(request):
            raise MailError(f"no such mail request: {request}")
        question = f"request-{request}.json"
        answer = f"reply-{request}.json"
        with _access(self.directory):
            ident = self.identity()
            try:
                (self.directory / question).stat()
            except FileNotFoundError:
                raise MailError(f"no such mail request: {request}") from None
            if question not in self._names:
                self._read_new({question}, ident)
            if answer not in self._names:
                try:
                    (self.directory / answer).stat()
                except FileNotFoundError:
                    return None
                self._read_new({answer}, ident)
            return next(m.copy() for m in self._messages.values() if m["reply_to"] == request)

    def _read_new(self, pending, ident):
        # A directory listing racing two publications can see a reply before the request.
        # Read any referenced requests directly too, and only cache a consistent batch.
        new = {}
        while pending:
            name = pending.pop()
            path = self.directory / name
            message = _load(path)
            if message.pop("mailbox", None) != ident:
                raise MailError(f"wrong mailbox for {path}")
            _validate(message, path)
            new[name] = message
            for parent in (message["thread"], message["reply_to"]):
                target = f"request-{parent}.json"
                if parent and target not in self._names and target not in new:
                    pending.add(target)
        messages = self._messages.copy()
        for m in new.values():
            if m["id"] in messages:
                raise MailError(f"duplicate message id {m['id']}")
            messages[m["id"]] = m
        for m in new.values():
            _root(messages, m["thread"], m["card"])
            if m["reply_to"]:
                request = _request(messages, m["reply_to"])
                if any(m[k] != request[k] for k in ("thread", "card", "base", "head")):
                    raise MailError(f"reply {m['id']} does not match its request")
        self.identity()
        self._names.update(new)
        self._messages = messages

    def _post(self, message):
        path = self.directory / _filename(message)
        _validate(message, path)
        with _access(self.directory):
            if not _publish(path, dict(message, mailbox=self.identity())):
                if message["reply_to"]:
                    raise MailError(f"request {message['reply_to']} already answered")
                raise MailError(f"duplicate request id {message['id']}")
            self.identity()
        return message

    def send(self, card, to, who, body, base="", head="", thread=""):
        if thread:
            self.read()
            _root(self._messages, thread, card)
        ident = uuid4().hex
        return self._post(dict(id=ident, thread=thread or ident, reply_to="", card=card, to=to, who=who,
                               body=body, base=base, head=head, time=datetime.now(UTC).isoformat()))

    def reply(self, request, who, body):
        self.read()
        original = _request(self._messages, request)
        return self._post(dict(original, id=uuid4().hex, reply_to=request, who=who, to="", body=body,
                               time=datetime.now(UTC).isoformat()))
