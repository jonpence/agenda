"""Use disposable homes and the installed bundle for every skill operation."""
import json
from pathlib import Path
import shutil

import pytest

from agenda import cli, skill


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    home = tmp_path / "empty home"
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    assert Path.home() == home

    def invoke(operation, *args, rc=0):
        code = cli.main(["skill", operation, *map(str, args), "--format", "json"])
        out, err = capsys.readouterr()
        assert code == rc, (out, err)
        return err if rc == 2 else json.loads(out)

    return invoke


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
            for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("agent,folder", [("codex", ".agents"), ("claude", ".claude")])
def test_agent_install_requires_a_choice_and_preview_leaves_no_state(run, agent, folder):
    with pytest.raises(SystemExit):
        cli.main(["skill", "install"])
    with pytest.raises(SystemExit):
        cli.main(["skill", "install", "--dest", "copy", "--agent", agent])
    args = ("--agent", agent)
    root = Path.home() / folder / "skills/agenda"
    assert run("status", *args)["status"] == "missing"
    assert run("update", *args, rc=1)["blocked"]
    preview = run("install", *args, "--dry-run")
    assert preview["destination"] == str(root)
    assert not Path.home().exists()
    result = run("install", *args)
    assert result["applied"] == preview["changes"]
    assert result["installed"] == result["bundled"]
    for name in skill.FILES:
        assert (root / name).read_bytes() == (skill.BUNDLE / name).read_bytes()
    before = snapshot(root)
    for op in ("install", "status", "update"):
        current = run(op, *args)
        assert current["status"] == "current" and not current["changes"] and not current["applied"]
    assert snapshot(root) == before


def test_interrupted_first_install_resumes_before_publishing_the_entry(run, tmp_path, monkeypatch):
    root = tmp_path / "new copy"
    args = ("--dest", root)
    publish = skill.state.publish

    def interrupt(path, writer):
        if path.name == "office.md":
            raise OSError("interrupted")
        return publish(path, writer)

    with monkeypatch.context() as patch:
        patch.setattr(skill.state, "publish", interrupt)
        assert "interrupted" in run("install", *args, rc=2)
    assert (root / "references/cards.md").exists()
    assert not (root / "SKILL.md").exists()
    assert not (root / skill.RECEIPT).exists()
    result = run("install", *args)
    assert result["status"] == "current"
    assert "references/cards.md" not in result["applied"]


def test_keep_unrelated_files_and_only_adopt_exact_matches(run, tmp_path):
    root = tmp_path / "custom destination"
    root.mkdir()
    args = ("--dest", root)
    entry = root / "SKILL.md"
    entry.write_text("My own instructions")
    (root / "extra.md").write_text("Local notes")
    before = snapshot(root)
    assert run("install", *args, rc=1)["edited"] == ["SKILL.md"]
    assert snapshot(root) == before
    shutil.copytree(skill.BUNDLE, root, dirs_exist_ok=True)
    assert run("install", *args)["applied"] == [skill.RECEIPT]
    assert (root / "extra.md").read_text() == "Local notes"


@pytest.fixture
def older_copy(run, tmp_path, monkeypatch):
    older = tmp_path / "older bundle"
    shutil.copytree(skill.BUNDLE, older)
    for name in ("SKILL.md", "references/cards.md"):
        (older / name).write_text("Old instructions")
    root = tmp_path / "chosen copy"
    with monkeypatch.context() as patch:
        patch.setattr(skill, "BUNDLE", older)
        run("install", "--dest", root)
    (root / "references/extra.md").write_text("Local notes")
    return root


def test_upgrade_only_changes_outdated_files_even_when_cli_version_matches(run, older_copy):
    args = ("--dest", older_copy)
    before = snapshot(older_copy)
    preview = run("update", *args, "--dry-run")
    assert preview["status"] == "outdated"
    assert preview["installed"]["agenda"] == preview["bundled"]["agenda"]
    assert preview["installed"]["revision"] != preview["bundled"]["revision"]
    assert snapshot(older_copy) == before
    updated = run("update", *args)
    assert updated["status"] == "current"
    changed = {p.as_posix() for p, record in snapshot(older_copy).items() if record != before[p]}
    assert changed == set(preview["changes"]) == {"SKILL.md", "references/cards.md", skill.RECEIPT}


@pytest.mark.parametrize("delete", [True, False])
def test_local_changes_block_the_whole_transaction(run, older_copy, delete):
    path = older_copy / "references/office.md"
    if delete:
        path.unlink()
    else:
        path.write_text("Local instructions")
    before = snapshot(older_copy)
    args = ("--dest", older_copy)
    assert run("status", *args)["status"] == "edited"
    assert run("update", *args, "--dry-run", rc=1)["edited"] == ["references/office.md"]
    assert run("install", *args, rc=1)["blocked"]
    assert snapshot(older_copy) == before


@pytest.mark.parametrize("stop_at", ["SKILL.md", skill.RECEIPT])
def test_resume_after_interruption_without_overwriting_intervening_edits(run, older_copy, monkeypatch, stop_at):
    args = ("--dest", older_copy)
    replace = skill.os.replace

    def interrupt(source, dest):
        if Path(dest) == older_copy / stop_at:
            raise OSError("simulated interruption")
        return replace(source, dest)

    with monkeypatch.context() as patch:
        patch.setattr(skill.os, "replace", interrupt)
        assert "simulated interruption" in run("update", *args, rc=2)
    updated = older_copy / "references/cards.md"
    assert updated.read_bytes() == (skill.BUNDLE / "references/cards.md").read_bytes()
    assert run("status", *args)["status"] == "outdated"
    updated.write_text("Edited after interruption")
    assert run("update", *args, rc=1)["edited"] == ["references/cards.md"]
    assert updated.read_text() == "Edited after interruption"
    shutil.copyfile(skill.BUNDLE / "references/cards.md", updated)
    assert run("update", *args)["status"] == "current"
    assert (older_copy / "references/extra.md").read_text() == "Local notes"


def test_damaged_receipt_cannot_expand_the_set_of_managed_files(run, older_copy):
    path = older_copy / skill.RECEIPT
    record = json.loads(path.read_text())
    record["files"]["../outside"] = "0" * 64
    path.write_text(json.dumps(record))
    before = snapshot(older_copy)
    assert "receipt" in run("install", "--dest", older_copy, rc=2)
    assert snapshot(older_copy) == before


def test_cannot_install_into_the_bundle_or_through_a_linked_guide_folder(run, tmp_path):
    assert "outside" in run("install", "--dest", skill.BUNDLE, rc=2)
    root = tmp_path / "copy"
    root.mkdir()
    other = tmp_path / "elsewhere"
    other.mkdir()
    try:
        (root / "references").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("This account cannot create symbolic links")
    assert "without links" in run("install", "--dest", root, rc=2)
    assert not list(other.iterdir())
