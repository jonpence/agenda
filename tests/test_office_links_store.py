"""Card edges and thread references stay in the private office, including their removal history."""
import subprocess
from uuid import uuid4

import pytest

from agenda import office, office_doctor, office_mail, office_remote, office_sync
from agenda.office_store import OfficeError, validate


@pytest.fixture
def desk():
    store = office.open_store("desk", create=True)
    projects, inboxes = [], []
    with store.transaction():
        for alias in ("compiler", "library", "editor"):
            projects.append(uuid4().hex)
            inboxes.append(uuid4().hex)
            store.add("projects", dict(id=projects[-1], alias=alias))
            store.add("inboxes", dict(id=inboxes[-1], project=projects[-1], name="main"))
    return store, projects, inboxes


def edge(project, peer, kind="relates", other="T-2"):
    return dict(id=uuid4().hex, kind=kind, project=project, card="T-1", peer=peer, other=other)


def test_only_valid_cross_project_links_and_matching_removals_are_published(desk):
    store, (local, peer, _), _ = desk
    validate(store.projects, store.inboxes, store.messages)
    valid = edge(local, peer)
    for change in [dict(project=uuid4().hex), dict(peer=uuid4().hex), dict(peer=local), dict(card="other:T-1"),
                   dict(other="unknown"), dict(other=None), dict(kind="unexpected"), dict(body="unexpected")]:
        with pytest.raises(OfficeError), store.transaction():
            store.add("links", valid | change)
    with pytest.raises(OfficeError), store.transaction():
        store.add("removals", dict(id=valid["id"]))
    assert not store.links and not store.removals
    assert not (store.root / "links").exists()


def test_thread_links_require_root_origin_and_participation_in_any_round(desk):
    store, (a, b, c), (source, target, another) = desk
    root = office_mail.send(store, source, target, "T-1", "", "Question")["id"]
    participant = edge(c, a, "thread", root)
    with pytest.raises(OfficeError), store.transaction():
        store.add("links", participant)
    later = office_mail.send(store, source, another, "T-1", "", "More", thread=root)["id"]
    for invalid in [dict(participant, peer=b), dict(participant, other=later), dict(participant, other=uuid4().hex)]:
        with pytest.raises(OfficeError), store.transaction():
            store.add("links", invalid)
    with store.transaction():
        store.add("links", participant)
        store.add("links", edge(b, a, "thread", root))
    assert len(store.reload().links) == 2


def test_union_retains_removed_links_and_relinks_as_distinct_records(desk, monkeypatch, tmp_path):
    store, (a, b, _), (source, target, _) = desk
    remote = tmp_path / "archive.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    config = office_remote.destination(remote=remote, trust=True, backup=True)
    root = office_mail.send(store, source, target, "T-1", "", "Check")["id"]
    original = edge(a, b)
    with store.transaction():
        store.add("links", original)
    office_sync.configure(store, config)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "other"))
    other = office_sync.restore("office", config)
    relink = edge(a, b)
    with store.transaction():
        store.add("removals", dict(id=original["id"]))
        store.add("links", relink)
    with other.transaction():
        other.add("links", edge(b, a, "depends"))
        other.add("links", edge(b, a, "thread", root))
    office_sync.sync(other)
    office_sync.sync(store)
    office_sync.sync(other)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "fresh"))
    restored = office_sync.restore("copy", config)
    assert restored.links == store.links == other.links
    assert restored.removals == store.removals == other.removals == {original["id"]: dict(id=original["id"])}
    assert sorted(record["kind"] for k, record in restored.links.items() if k not in restored.removals) == [
        "depends", "relates", "thread"]
    assert restored.links[relink["id"]] == relink


def test_doctor_rejects_edits_to_valid_link_history(desk):
    store, (a, b, _), _ = desk
    link = edge(a, b)
    with store.transaction():
        store.add("links", link)
    path = store.root / "links" / (link["id"] + ".json")
    path.write_text(path.read_text().replace("T-2", "T-3"), newline="\n")
    store._git("commit", "-qam", "unexpected edit")
    assert office_doctor.diagnose("desk")[0]["status"] == "problem"
