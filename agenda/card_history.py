"""Read card revisions in bulk. Local changes never advance a committed baseline."""
from functools import cached_property
from pathlib import Path
import re

from . import reviews


class History:
    def __init__(self, top, prefix):
        self.top = top
        self.prefix = prefix

    @cached_property
    def revisions(self):
        if not self.top:
            return {}
        log = reviews._git(self.top, "--literal-pathspecs", "log", "--format=%x01%H %cI", "--name-only",
                           "--no-renames", "-z", "--", self.prefix or ".")
        result = {}
        revision = None
        for entry in (log or "").split("\0"):
            if header := re.fullmatch(r"\x01([a-f0-9]{40,64}) (\S+)", entry):
                revision = header.groups()
            elif entry and revision:
                result.setdefault(entry.removeprefix("\n"), revision)
        return result

    @cached_property
    def complete(self):
        # A shallow boundary can look like a commit that rewrote the entire backlog.
        return bool(self.top and reviews._git(self.top, "rev-parse", "--is-shallow-repository") == "false\n")

    @cached_property
    def changes(self):
        if not self.top:
            return None
        status = reviews._git(self.top, "-c", "core.fsmonitor=false", "--literal-pathspecs", "status",
                              "--porcelain=v1", "-z", "--ignore-submodules=all", "--untracked-files=all",
                              "--no-renames", "--", self.prefix or ".")
        if status is not None:
            return {row[3:]: row[:2] for row in status.split("\0") if row}

    def path(self, card):
        return self.prefix + Path(card.path).name

    def edit(self, card):
        path = self.path(card)
        status = self.changes.get(path, "") if self.changes is not None else None
        if status == "??" or (status and status.startswith("A") and status != "AA"):
            return None, "uncommitted"
        revision = self.revisions.get(path) if self.complete else None
        if not revision:
            return None, "unknown"
        return revision[1], ("unknown" if status is None else "modified" if status else "clean")
