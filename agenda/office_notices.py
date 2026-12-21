"""Pull-only, machine-local office notices. A subscriber name is a route, never a credential."""
import re
import time
from contextlib import contextmanager
from pathlib import Path

from . import state
from .office_mail import _chain, _order
from .office_store import OfficeError


def _subscriber(name):
    return isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name)


def _recipient(message, messages, local):
    if message["request"]:
        request = messages[message["request"]]
        if message["target"] == request["source"] and request["id"] in local["routes"]:
            return local["routes"][request["id"]]
    return local["bindings"].get(message["target"])


class Notices:
    """Derive recipients at read time. Unseen events follow a new binding or a late registration.
    Once handled, an event never reappears even if responsibility changes or clocks disagree.
    """

    def __init__(self, store, home):
        self.store = store
        path = Path(home, "notices", store.id + ".json").resolve()
        if path.is_relative_to(store.root.resolve()):
            raise OfficeError("Keep local notices outside the office repository")
        self.path = str(path)

    @contextmanager
    def _local(self, occupant, write):
        if not _subscriber(occupant):
            raise OfficeError("Expected a lowercase subscriber name of up to 64 letters, digits, - or _")
        try:
            with state.locked(self.path):
                local = state.read(self.path, "notices", dict, shared=True)
                if local is None:
                    local = dict(office=self.store.id, bindings={}, routes={}, seen={})
                if (local.get("office") != self.store.id
                        or any(not isinstance(local.get(key), dict)
                               or not all(re.fullmatch("[0-9a-f]{32}", k) and _subscriber(v)
                                          for k, v in local[key].items())
                               for key in ("bindings", "routes", "seen"))):
                    raise OfficeError("Invalid local notice state")
                yield local
                if write:
                    state.write(self.path, {"notices": local}, shared=True)
        except (state.StateError, OSError) as exc:
            raise OfficeError("Cannot access local notice state") from exc

    @contextmanager
    def _state(self, occupant, write=True):
        with self._local(occupant, write) as local:
            self.store.reload()
            yield local

    def bind(self, inbox_id, occupant, replace=False):
        with self._state(occupant) as local:
            if inbox_id not in self.store.inboxes:
                raise OfficeError("Unknown inbox")
            if not replace and local["bindings"].get(inbox_id, occupant) != occupant:
                raise OfficeError("Inbox already bound. Explicitly replace its subscriber to take over")
            local["bindings"][inbox_id] = occupant

    def unbind(self, inbox_id, occupant):
        with self._state(occupant) as local:
            if local["bindings"].get(inbox_id) != occupant:
                raise OfficeError("Inbox is not bound to this subscriber")
            del local["bindings"][inbox_id]

    def register(self, request_id, occupant):
        with self._state(occupant) as local:
            if self.store.messages.get(request_id, {}).get("kind") != "request":
                raise OfficeError("Expected a request ID")
            if local["routes"].setdefault(request_id, occupant) != occupant:
                raise OfficeError("Request already registered to another subscriber")

    def pending(self, occupant, project=None):
        with self._state(occupant, write=False) as local:
            return self._pending(occupant, project, local, waiting=False)

    def waiter(self, occupant, project):
        """One wait can reuse only its own validated empty result. Never sleep under either lock."""
        quiet = None
        recheck = 0

        def read():
            nonlocal quiet, recheck
            with self._local(occupant, write=False) as local:
                # Take the hint before reloading. A concurrent commit can cause an
                # extra refresh but cannot be mistaken for one we already read.
                revision = self.store.poll_revision()
                now = time.monotonic()
                if revision and now < recheck and quiet == (revision, local):
                    return []
                self.store.reload()
                result = self._pending(occupant, project, local, waiting=True)
                quiet = None if result else (revision, local)
                # Also catch out-of-band edits that did not advance Git history.
                recheck = now + 30
                return result

        return read

    def _pending(self, occupant, project, local, *, waiting):
        def here(inbox):
            box = self.store.inboxes.get(inbox)
            return box and (project is None or box["project"] == project)

        records = self.store.messages
        requests = sorted((m for m in records.values() if m["kind"] == "request"), key=_order)
        successors = {m["previous"]: m for m in records.values() if m["previous"] and m["id"] not in self.store.resolutions}
        answered = {m["request"] for m in records.values() if m["kind"] == "reply"}
        notices = []
        for request in requests:
            for event in _chain(request, successors):
                ident = event["id"]
                if ident in answered or ident in local["seen"]:
                    continue
                if here(event["target"]) and _recipient(event, records, local) == occupant:
                    notices.append(dict(id=ident, request=request["id"], kind=event["kind"]))
        if waiting and not notices:
            bound = any(user == occupant and here(box) for box, user in local["bindings"].items())
            registered = any(r["id"] not in answered and local["routes"].get(r["id"]) == occupant
                             and here(r["source"]) for r in requests)
            if not bound and not registered:
                raise OfficeError("Cannot wait: subscriber has no bound inbox or open request registered in this project")
        return notices

    def seen(self, occupant, ids, *, project=None):
        """Check the entire set before acknowledging, even if the recipient just answered the request."""
        handled = dict.fromkeys(ids, occupant)
        if not handled:
            raise OfficeError("Expected notice IDs")
        with self._state(occupant) as local:
            records = self.store.messages
            for ident in handled:
                event = records.get(ident)
                if not event:
                    raise OfficeError("Unknown notice for this subscriber")
                here = project is None or self.store.inboxes[event["target"]]["project"] == project
                if here and local["seen"].get(ident, _recipient(event, records, local)) == occupant:
                    continue
                if event["kind"] == "request":
                    pending = self._pending(occupant, project, local, waiting=False)
                    matches = [f"{n['id']} ({n['kind']})" for n in pending if n["request"] == ident]
                    if matches:
                        raise OfficeError(f"{ident} is a request ID. Use the id of each handled notice "
                                          f"from office pending. Pending for this request: {', '.join(matches)}")
                raise OfficeError("Unknown notice for this subscriber")
            local["seen"].update(handled)
