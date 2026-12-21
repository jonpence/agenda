"""A restored office has project IDs but no paths or listener state from the old machine."""
import subprocess

import pytest

from agenda import cli, office
from agenda.office_projects import recover, roots
from agenda.office_store import OfficeError


def git(repo, *args):
    return subprocess.check_output(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                    *args], cwd=repo, text=True).strip()


@pytest.fixture
def restored(organization, monkeypatch, tmp_path):
    store = office.open_store("studio", create=True)
    B = cli.Backlog(organization["compiler"] / "todo")
    project = office.join(store, B, "compiler")
    assert project["roots"] == roots(B) == [git(B.root, "rev-parse", "HEAD")]
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "fresh"))
    assert not office._connections(store)
    return store


def test_find_by_history_and_refuse_ambiguous_copies(restored, organization, tmp_path):
    folder = tmp_path / "repos"
    folder.mkdir()
    git(folder, "clone", "--no-hardlinks", str(organization["library"]), "compiler")
    assert recover(restored, folder) == [dict(project="compiler", status="missing")]
    git(folder, "clone", "--no-hardlinks", str(organization["compiler"]), "renamed")
    git(folder, "clone", "--no-hardlinks", str(organization["compiler"]), "duplicate")
    assert recover(restored, folder) == [dict(project="compiler", status="ambiguous")]
    assert not office._connections(restored)
    (folder / "duplicate").rename(tmp_path / "duplicate")
    assert recover(restored, folder) == [dict(project="compiler", status="connected")]
    linked, = office._connections(restored).values()
    assert linked["backlog"] == str(folder / "renamed" / "todo")
    assert not git(folder / "renamed", "status", "--porcelain")


def test_clone_only_the_requested_source_and_keep_every_edit(restored, organization, tmp_path):
    folder = tmp_path / "workspace"
    dest = folder / "compiler"
    correct = ["compiler=" + str(organization["compiler"])]
    wrong = ["compiler=" + str(organization["library"])]
    before = git(restored.root, "rev-parse", "HEAD")
    assert recover(restored, folder, wrong) == [dict(project="compiler", status="wrong-history")]
    assert not dest.exists()
    assert recover(restored, folder, correct) == [dict(project="compiler", status="connected")]
    assert not git(dest, "status", "--porcelain")
    assert git(dest, "symbolic-ref", "--short", "HEAD") == "main"
    card = dest / "todo" / "T-1.md"
    card.write_text(card.read_text() + "\nLocal change\n")
    assert recover(restored, folder, wrong) == [dict(project="compiler", status="connected")]
    assert card.read_text().endswith("Local change\n")
    assert git(restored.root, "rev-parse", "HEAD") == before


def test_untrusted_inputs_cannot_create_or_replace_destinations(restored, organization, tmp_path):
    folder = tmp_path / "recover"
    for source in ("../outside=private-input", "unknown=private-input", "compiler=../repo", "compiler=ext::sample",
                   "compiler=https://token@example.invalid/repo", "compiler=ssh://example.invalid/repo?secret"):
        with pytest.raises(OfficeError) as error:
            recover(restored, folder, [source])
        assert source.split("=")[1] not in str(error.value)
        assert not folder.exists()
    dest = folder / "compiler"
    dest.mkdir(parents=True)
    file = dest / "local"
    file.write_text("unchanged")
    explicit = ["compiler=" + str(organization["compiler"])]
    assert recover(restored, folder, explicit) == [dict(project="compiler", status="occupied")]
    assert file.read_text() == "unchanged" and not (dest / ".git").exists()
    assert not office._connections(restored)


def test_multiple_backlogs_in_one_project_require_a_choice(restored, organization, tmp_path):
    folder = tmp_path / "workspace"
    folder.mkdir()
    git(folder, "clone", "--no-hardlinks", str(organization["compiler"]), "compiler")
    repo = folder / "compiler"
    (repo / "todo.toml").write_bytes((repo / "todo" / "todo.toml").read_bytes())
    git(repo, "add", "todo.toml")
    git(repo, "commit", "-m", "Another backlog")
    assert recover(restored, folder) == [dict(project="compiler", status="ambiguous")]
    assert not office._connections(restored)
