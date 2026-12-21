"""Office diagnosis never reports user-controlled details or takes over a subscriber."""
import json
from pathlib import Path
from uuid import uuid4

import pytest

from agenda import cli, office, office_doctor as doctor, office_mail, state
from agenda.office_notices import Notices
from agenda.office_store import OfficeError


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setattr(doctor, "_health", lambda store: dict(backup="local only", pending_backup=0))


@pytest.fixture
def connected(organization):
    store = office.open_store("sample", create=True)
    backlog = cli.Backlog(organization["compiler"] / "todo")
    office.join(store, backlog, "sensitive")
    return store, backlog


def result(repair=False):
    rows = doctor.diagnose("sample", repair=repair)
    assert rows and all(set(r) == {"check", "status", "advice"} and r["advice"] for r in rows)
    assert "sensitive" not in json.dumps(rows)
    assert str(office.home()) not in str(rows)
    return {r["check"]: r["status"] for r in rows}


def test_missing_binding_is_reported_without_arming_anyone(connected):
    store, _ = connected
    notices = Notices(store, office.home() / ".local")
    assert result(True)["bindings"] == "problem"
    assert not Path(notices.path).exists()
    notices.bind(next(iter(store.inboxes)), "sensitive")
    assert set(result().values()) == {"ok"}


def test_only_verified_local_locations_can_be_repaired(connected):
    store, backlog = connected
    before = store._git("rev-parse", "HEAD")
    links = office._connections(store)
    link = links[next(iter(store.projects))]
    link["location"] = "sensitive"
    state.write(office._links(store), {"projects": links})
    assert result()["projects"] == "problem"
    assert office._connections(store) == links
    assert result(True)["projects"] == "ok"
    assert office.connected(backlog, "sample").store.id == store.id
    # Even a valid checkout may belong to another project.
    state.write(str(office._marker(backlog, store)), {"project": uuid4().hex})
    state.write(office._links(store), {"projects": links})
    assert result(True)["projects"] == "problem"
    assert office._connections(store) == links
    assert store._git("rev-parse", "HEAD") == before


def test_changed_project_history_is_never_reconnected(connected, monkeypatch):
    store, _ = connected
    monkeypatch.setattr(doctor.office_projects, "roots", lambda backlog: ["0" * 40])
    before = office._connections(store)
    assert result(True)["projects"] == "problem"
    assert office._connections(store) == before


def test_missing_project_and_unknown_links(connected):
    store, backlog = connected
    office.leave(store, backlog)
    assert result(True)["projects"] == "problem"
    assert office._connections(store) == {}
    office.join(store, backlog, "sensitive")
    links = office._connections(store)
    links[uuid4().hex] = {"backlog": "sensitive"}
    state.write(office._links(store), {"projects": links})
    assert result(True)["projects"] == "problem"
    assert office._connections(store) == links


@pytest.mark.parametrize("field", ["bindings", "routes", "seen"])
def test_stale_notifications_are_detected_but_preserved(field):
    store = office.open_store("sample", create=True)
    path = Notices(store, office.home() / ".local").path
    local = dict(office=store.id, bindings={}, routes={}, seen={})
    local[field][uuid4().hex] = "sensitive"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    state.write(path, {"notices": local}, shared=True)
    assert result(True)["notices"] == "problem"
    assert state.read(path, "notices", dict, shared=True) == local


def test_missing_or_changed_history_is_not_rewritten(connected):
    store, _ = connected
    inbox = next(iter(store.inboxes))
    msg = office_mail.send(store, inbox, inbox, "T-1", "sensitive", "sensitive")
    path = store.root / "messages" / (msg["id"] + ".json")
    path.write_text("sensitive")
    assert result(True) == {"office": "problem"}
    assert path.read_text() == "sensitive"
    store._git("rm", "-f", "--", path.relative_to(store.root).as_posix())
    store._git("commit", "-qm", "Drop record")
    assert result(True) == {"office": "problem"}
    assert not path.exists()


def test_recover_a_pending_commit_only_on_request(monkeypatch):
    store = office.open_store("sample", create=True)
    git = store._git

    def interrupt(*args, **kwargs):
        if args[0] == "commit":
            raise OfficeError("sensitive")
        return git(*args, **kwargs)

    monkeypatch.setattr(store, "_git", interrupt)
    with pytest.raises(OfficeError), store.transaction():
        store.add("projects", {"alias": "sensitive", "id": uuid4().hex})
    assert result()["commits"] == "problem"
    assert git("rev-list", "--count", "HEAD").strip() == b"1"
    assert result(True)["commits"] == "ok"
    assert result(True)["commits"] == "ok"
    assert git("rev-list", "--count", "HEAD").strip() == b"2"


def test_backup_checks_and_corrupt_identity(monkeypatch):
    office.open_store("sample", create=True)
    status = dict(backup="current", pending_backup=0)
    monkeypatch.setattr(doctor, "_health", lambda store: status)
    assert result()["backup"] == "ok"
    status["pending_backup"] = 2
    assert result()["backup"] == "problem"
    for value in ("pending", "unavailable", "conflict"):
        status.update(backup=value, pending_backup=0)
        assert result(True)["backup"] == "problem"

    def failure(store):
        raise OfficeError("sensitive")

    monkeypatch.setattr(doctor, "_health", failure)
    assert result()["backup"] == "problem"
    (office.home() / "sample.identity").write_text("sensitive")
    assert result(True) == {"office": "problem"}
