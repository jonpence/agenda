"""An office in a disposable directory, with no remote or real correspondence."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from agenda.office_store import OfficeError, Store, validate


def project(name):
    return dict(alias=name, id=uuid4().hex)


def test_initialization_and_writer_serialization(tmp_path):
    office = Store(tmp_path / "office", create=True)
    second = Store(office.root, create=True)
    assert office.id == second.id

    def append(store, name):
        with store.transaction():
            store.add("projects", project(name))

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(append, (office, second), ("compiler", "library")))
    assert sorted(p["alias"] for p in office.reload().projects.values()) == ["compiler", "library"]
    assert office._git("rev-list", "--count", "HEAD").strip() == b"3"


def test_unrelated_files_stay_out_of_commits_and_bad_batches_write_nothing(tmp_path):
    office = Store(tmp_path / "office", create=True)
    (office.root / "draft").write_text("unrelated")
    office._git("add", "draft")
    with pytest.raises(OfficeError):
        with office.transaction():
            office.add("projects", project("same"))
            office.add("projects", project("same"))
    assert office.projects == {}
    assert not (office.root / "projects").exists()
    with office.transaction():
        office.add("projects", project("compiler"))
    assert b"draft" not in office._git("ls-tree", "-r", "HEAD")
    assert office._git("diff", "--cached", "--name-only").strip() == b"draft"


def test_interrupted_commit_is_recovered_without_double_publication(tmp_path, monkeypatch):
    office = Store(tmp_path / "office", create=True)
    item = project("compiler")
    git = office._git

    def fail_commit(*args, **kwargs):
        if args[0] == "commit":
            raise OfficeError("interrupted")
        return git(*args, **kwargs)

    monkeypatch.setattr(office, "_git", fail_commit)
    with pytest.raises(OfficeError, match="interrupted"):
        with office.transaction():
            office.add("projects", item)
    recovered = Store(office.root)
    assert recovered.pending() == 1
    with recovered.transaction():
        assert recovered.projects == {item["id"]: item}
    assert Store(office.root).pending() == 0
    assert git("rev-list", "--count", "HEAD").strip() == b"2"


def test_tampered_or_missing_record_is_not_recreated(tmp_path):
    office = Store(tmp_path / "office", create=True)
    item = project("compiler")
    with office.transaction():
        office.add("projects", item)
    path = office.root / "projects" / (item["id"] + ".json")
    path.write_text(path.read_text().replace("compiler", "other"))
    with pytest.raises(OfficeError):
        Store(office.root, create=True)
    path.unlink()
    with pytest.raises(OfficeError):
        Store(office.root)


def test_graph_rejects_clock_independent_forks_cycles_and_activity_after_resolution():
    p = project("compiler")
    box = dict(id=uuid4().hex, project=p["id"], name="main")
    ident = uuid4().hex
    question = dict(id=ident, kind="request", source=box["id"], target=box["id"], card="T-1",
                    thread=ident, previous="", request="", body="review", who="", base="", head="",
                    time="2026-01-01T00:00:00+00:00")
    note = dict(question, id=uuid4().hex, kind="say", request=ident, previous=ident)
    answer = dict(note, id=uuid4().hex, kind="reply", previous=note["id"])

    def check(*messages):
        validate({p["id"]: p}, {box["id"]: box}, {m["id"]: m for m in messages})

    check(answer, note, question)
    for invalid in [dict(answer, previous=ident), dict(answer, kind="say", previous=answer["id"]),
                    dict(answer, base="missing"), dict(answer, source=uuid4().hex)]:
        with pytest.raises(OfficeError):
            check(question, note, invalid)
    with pytest.raises(OfficeError):
        check(question, note, answer, dict(note, id=uuid4().hex, previous=answer["id"]))


def test_interrupted_init_can_resume_but_cannot_adopt_an_unrelated_repository(tmp_path, monkeypatch):
    root = tmp_path / "office"

    def fail(*args):
        raise OfficeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_git", fail)
        with pytest.raises(OfficeError, match="interrupted"):
            Store(root, create=True)
    assert Store(root, create=True).id == Store(root).id
    with pytest.raises(OfficeError):
        Store(tmp_path, create=True)
