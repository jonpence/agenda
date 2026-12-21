"""Check a private office without disclosing names, paths, messages or exception details."""
from pathlib import Path
from subprocess import SubprocessError

from . import cli, office, office_projects, state
from .office_notices import Notices
from .office_store import OfficeError
from .publication import PublicationError


_ERRORS = (OfficeError, state.StateError, cli.TodoError, PublicationError, OSError,
           SubprocessError, ValueError, RecursionError)


def _row(check, ok, advice):
    return dict(check=check, status="ok" if ok else "problem", advice=advice)


def _projects(store, repair):
    """Repair a cached location only when its known checkout still proves the project identity."""
    with state.locked(office._links(store)):
        store.reload()
        links = office._connections(store)
        unknown = links.keys() - store.projects.keys()
        broken = 0
        changed = False
        for ident in store.projects:
            link = links.get(ident)
            root = link.get("backlog") if isinstance(link, dict) else None
            try:
                if not isinstance(root, str) or not Path(root).is_absolute():
                    raise OfficeError("Missing checkout")
                backlog = cli.Backlog(root)
                marker = office._marker(backlog, store)
                if state.read(str(marker), "project", str) != ident:
                    raise OfficeError("Missing project marker")
                roots = store.projects[ident].get("roots")
                if roots and office_projects.roots(backlog) != roots:
                    raise OfficeError("Mismatched project history")
                location = office._location(backlog)
                if link.get("location") != location:
                    if not repair:
                        raise OfficeError("Stale connection")
                    link["location"] = location
                    changed = True
            except _ERRORS:
                broken += 1
        if changed:
            state.write(office._links(store), {"projects": links})
    if unknown:
        return _row("projects", False, "Unknown project links. Verify the office and restore matching local links.")
    if broken:
        return _row("projects", False, f"{broken} missing or stale project links. Use office discover for moved "
                    "projects or office join --reconnect for a verified new checkout. "
                    "Use doctor --repair for stale locations with intact markers.")
    return _row("projects", True, "Verified checkout locations and project markers.")


def _notices(store):
    notices = Notices(store, office.home() / ".local")
    # Validate the actual persisted schema under the same lock as ordinary readers. No acknowledgements.
    with notices._state("doctor", write=False) as local:
        stale = (local["bindings"].keys() - store.inboxes.keys()
                 or local["seen"].keys() - store.messages.keys()
                 or any(store.messages.get(ident, {}).get("kind") != "request" for ident in local["routes"]))
        missing = len(store.inboxes.keys() - local["bindings"].keys())
    notices_row = _row("notices", not stale, "Stale notification references. Restore matching local notice state "
                       "from backup before resuming listeners." if stale else "Local notification IDs are valid.")
    advice = (f"{missing} unbound inboxes. Use office bind if notifications are wanted, or read mail manually."
              if missing else "Inbox bindings reference known inboxes.")
    return [notices_row, _row("bindings", not missing, advice + " Subscriber activity cannot be verified.")]


def _health(store):
    from .office_sync import health
    return health(store)


def _backup(store):
    try:
        result = _health(store)
        backup = result["backup"]
        if backup == "local only":
            return _row("backup", True, "Local only. Configure a private remote for off-machine recovery.")
        if backup == "conflict":
            return _row("backup", False, "Divergent histories. Preserve both copies and reconcile before syncing.")
        if backup == "pending" or (backup == "current" and result.get("pending_backup")):
            return _row("backup", False, "Backup pending. Run office sync and verify the result.")
        if backup == "current":
            return _row("backup", True, "Remote backup is current.")
    except _ERRORS:
        pass
    return _row("backup", False, "Backup unavailable. Check connectivity, access and remote privacy before syncing.")


def diagnose(name, repair=False):
    """Inspect history first. Never reconstruct missing messages or change notification ownership."""
    try:
        store = office.open_store(name)
        # Validate append-only history as well as the current records checked by open_store.
        if store._git("log", "--format=", "--name-only", "--diff-filter=MDRT", "-m", "HEAD", "--",
                      "office.json", "projects", "inboxes", "messages", "resolutions").strip():
            raise OfficeError("Changed historical records")
    except _ERRORS:
        return [_row("office", False, "Cannot verify office identity or history. Check the office name and access. "
                     "Preserve the original files and restore a trusted backup separately if damaged.")]

    rows = [_row("office", True, "Office identity and records verified.")]
    if store.pending() and repair:
        try:
            with store.transaction():
                pass  # Resume the validated append-only journal through the normal writer.
        except _ERRORS:
            return rows + [_row("commits", False, "Recovery failed. Preserve the journal and check Git access.")]
    rows.append(_row("commits", not store.pending(), "Uncommitted records. Use doctor --repair to retry the journal."
                     if store.pending() else "No outstanding office commits."))
    try:
        rows.append(_projects(store, repair))
    except _ERRORS:
        rows.append(_row("projects", False, "Cannot verify local links. Check permissions or restore matching links."))
    try:
        rows.extend(_notices(store))
    except _ERRORS:
        rows.append(_row("notices", False, "Cannot verify local notice state. Check access or restore it from backup."))
    rows.append(_backup(store))
    return rows
