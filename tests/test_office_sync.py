"""No hosted accounts. Exercise real local Git transport with disposable remotes."""
import json
import subprocess
from uuid import uuid4

import pytest

from agenda import cli, office, office_mail, office_remote, office_sync
from agenda.office_store import OfficeError


def git(path, *args):
    return subprocess.check_output(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                    *args], cwd=path, text=True).strip()


@pytest.fixture
def backup(tmp_path):
    remote = tmp_path / "archive.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    local = office.open_store("desk", create=True)
    with local.transaction():
        for name in ("client", "server"):
            ident = uuid4().hex
            local.add("projects", dict(id=ident, alias=name))
            local.add("inboxes", dict(id=uuid4().hex, project=ident, name="main"))
    cfg = office_remote.destination(remote=remote, trust=True, backup=True)
    return local, remote, cfg


def send(store, body="Test"):
    a, b = sorted(store.inboxes)
    return office_mail.send(store, a, b, "T-1", "test", body)


def test_snapshot_ignores_unrelated_git_history_and_preserves_offline_work(backup, monkeypatch):
    local, remote, config = backup
    (local.root / "scratch").write_text("must stay local")
    git(local.root, "add", "scratch")
    git(local.root, "commit", "-qm", "unrelated")
    first = office_sync.configure(local, config)
    assert first["backup"] == "current"
    assert "scratch" not in git(remote, "log", "--all", "--name-only")
    assert git(remote, "rev-list", "--count", "main") == "2"
    assert office_sync.sync(local) == first
    parked = remote.with_suffix(".offline")
    remote.rename(parked)
    record = send(local)
    office_sync.automatic(local)
    assert office_sync.status(local.reload())["pending_backup"] == 1
    assert office_sync.health(local)["backup"] == "unavailable"
    parked.rename(remote)
    assert office_sync.sync(local)["backup"] == "current"
    assert record["id"] in git(remote, "ls-tree", "-r", "main")
    assert office_sync.disconnect(local) == {"backup": "local only"}
    assert office_sync.status(local)["backup"] == "local only"
    with pytest.raises(OfficeError):
        office_sync.sync(local)


def test_manual_and_auto_two_way_union(backup, monkeypatch, tmp_path):
    local, remote, config = backup
    office_sync.configure(local, config, auto=False)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "other"))
    other = office_sync.restore("desk", config)
    one = send(local)
    office_sync.automatic(local)
    assert one["id"] not in git(remote, "ls-tree", "-r", "main")
    two = send(other)
    office_sync.automatic(other)
    assert two["id"] in git(remote, "ls-tree", "-r", "main")
    office_sync.sync(local)
    assert office_sync.health(other)["backup"] == "pending"
    office_sync.sync(other)
    assert other.messages == local.messages == {m["id"]: m for m in (one, two)}


def test_divergent_answers_never_overwrite_each_other(backup, monkeypatch, tmp_path):
    local, remote, config = backup
    req = send(local)
    office_sync.configure(local, config)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "other"))
    other = office_sync.restore("desk", config)
    a, b = [office_mail.respond(s, req["target"], req["id"], "", text, final=True)
            for s, text in ((local, "first verdict"), (other, "other verdict"))]
    office_sync.sync(local)
    head = git(remote, "rev-parse", "HEAD")
    with pytest.raises(office_sync.Conflict) as error:
        office_sync.sync(other)
    assert a["id"] in str(error.value) and b["id"] in str(error.value)
    assert "verdict" not in str(error.value)
    assert office_sync.status(other)["backup"] == "conflict"
    assert git(remote, "rev-parse", "HEAD") == head
    assert office_mail.activity(other.reload(), req["id"]) == b
    assert office_mail.activity(local.reload(), req["id"]) == a
    with pytest.raises(office_sync.Conflict):
        office_sync.sync(other, [(req["id"], b["id"])])
    office_sync.sync(other, [(a["id"], b["id"])])
    office_sync.sync(local)
    for copy in (local, other):
        assert office_mail.activity(copy, req["id"], final=True) == a
        assert office_mail.history(copy, req["id"]) == [req, a, dict(b, superseded_by=a["id"])]
        assert copy.messages[b["id"]] == b
    assert git(remote, "merge-base", "--is-ancestor", head, "main") == ""


def test_recheck_immediately_before_publication(backup, monkeypatch):
    local, remote, config = backup
    verify = office_remote.verify
    calls = []

    def check(cfg, publishing=False):
        calls.append(publishing)
        if publishing:
            raise OfficeError("Destination no longer private")
        return verify(cfg)

    monkeypatch.setattr(office_remote, "verify", check)
    with pytest.raises(OfficeError, match="private"):
        office_sync.configure(local, config)
    assert calls == [False, True]
    assert not git(remote, "branch", "--list")
    assert office_sync.status(local)["backup"] == "unavailable"


def test_wrong_office_invalid_tree_and_stale_local_state(backup, monkeypatch, tmp_path):
    local, remote, config = backup
    office_sync.configure(local, config)
    other = office.open_store("other", create=True)
    with pytest.raises(office_sync.Conflict):
        office_sync.configure(other, config)
    with pytest.raises(OfficeError, match="already"):
        office_sync.restore("copy", config)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "clean"))
    work = tmp_path / "edit"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    (work / "unexpected").write_text("unrelated")
    git(work, "add", ".")
    git(work, "commit", "-qm", "unexpected file")
    git(work, "push", "-q", "origin", "main")
    with pytest.raises(OfficeError, match="Unexpected"):
        office_sync.restore("desk", config)
    assert not (office.home() / "desk").exists()


def test_rewritten_push_destination_is_blocked(backup, tmp_path, monkeypatch):
    local, remote, config = backup
    settings = tmp_path / "redirect"
    git(tmp_path, "config", "--file", str(settings), "url.https://example.invalid/x.pushInsteadOf", str(remote))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    with pytest.raises(OfficeError, match="redirect"):
        office_sync.configure(local, config)
    assert not git(remote, "branch", "--list")


def test_no_implicit_consent_or_credentials(tmp_path, capsys):
    bad = "https://name:private-value@example.invalid/archive"
    for args in (["--github", "example/office"], ["--remote", str(tmp_path), "--backup"],
                 ["--remote", bad, "--trust-remote", "--backup"]):
        assert cli.main(["office", "init", "desk", *args]) == 2
        out, err = capsys.readouterr()
        assert "private-value" not in out + err
    assert not (office.home() / "desk").exists()


def test_cli_setup_manual_disconnect_and_status(backup, capsys):
    _, remote, _ = backup
    assert cli.main(["office", "init", "desk", "--remote", str(remote), "--backup", "--trust-remote",
                     "--manual", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["automatic"] is False
    assert cli.main(["office", "sync", "desk", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["backup"] == "current"
    assert cli.main(["office", "disconnect-backup", "desk"]) == 0
    assert cli.main(["office", "sync", "desk"]) == 2


def test_retry_after_lost_push_confirmation_does_not_repeat_a_commit(backup, monkeypatch):
    local, remote, cfg = backup
    original = office_sync._git

    def interrupt(root, *args, **kwargs):
        result = original(root, *args, **kwargs)
        if args[0] == "push":
            raise OfficeError("connection lost")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(office_sync, "_git", interrupt)
        with pytest.raises(OfficeError, match="connection lost"):
            office_sync.configure(local, cfg)
    prior = git(remote, "rev-parse", "main")
    assert office_sync.sync(local)["last_backup"] == prior
    assert git(remote, "rev-parse", "main") == prior


def test_remote_rewrite_cannot_erase_existing_history(backup, tmp_path):
    local, remote, cfg = backup
    question = send(local)
    office_sync.configure(local, cfg)
    work = tmp_path / "rewrite"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(work, "rm", "messages/" + question["id"] + ".json")
    git(work, "commit", "-qm", "remove record")
    git(work, "push", "-q", "origin", "main")
    assert office_sync.health(local)["backup"] == "conflict"
    with pytest.raises(office_sync.Conflict):
        office_sync.sync(local)
    assert local.reload().messages[question["id"]] == question
