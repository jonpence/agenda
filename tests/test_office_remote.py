"""No network, account or provider executable. Model the GitHub CLI boundary with canned responses."""
import json
import subprocess

import pytest

from agenda import office_remote as remote
from agenda.office_store import OfficeError


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    calls = []
    answers = []

    def run(argv, **kwargs):
        assert argv[0] == "gh"
        assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["capture_output"]
        assert kwargs["env"]["GH_HOST"] == "github.com"
        calls.append(argv[1:])
        code, output = answers.pop(0)
        return subprocess.CompletedProcess(argv, code, output, b"private diagnostics")

    monkeypatch.setattr(remote.subprocess, "run", run)
    return calls, answers


def metadata(**changes):
    fields = dict(id=123, full_name="example/letters", private=True, visibility="private")
    return 0, b"HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + json.dumps(fields | changes).encode()


def test_provision_private_once_and_pin_existing_identity(provider):
    calls, answers = provider
    args = dict(github="letters", create=True, backup=True)
    answers.extend([(0, b"example\n"), (1, b"HTTP/2 404 Not Found\n\n{}"), (0, b"created"), metadata()])
    config = remote.destination(**args)
    assert config == dict(provider="github", url="https://github.com/example/letters.git",
                          identity="123", trust=False, backup=True)
    answers.extend([(0, b"example\n"), metadata(), metadata()])
    assert remote.destination(**args) == config
    assert remote.verify(config, publishing=True) == config["url"]
    assert [args for args in calls if args[0] != "api"] == [["repo", "create", "example/letters", "--private"]]
    answers.append(metadata(id=456))
    with pytest.raises(OfficeError, match="changed"):
        remote.verify(config, publishing=True)


def test_existing_backup_requires_live_private_visibility_before_every_push(provider):
    _, answers = provider
    answers.extend([metadata(), metadata(visibility="public", private=False), metadata(visibility="internal"),
                    (1, b"HTTP/2 403 Denied\n\n{}"), metadata(full_name="other/letters")])
    config = remote.destination(github="example/letters", backup=True)
    for _ in range(4):
        with pytest.raises(OfficeError):
            remote.verify(config, publishing=True)


@pytest.mark.parametrize("url", [
    "https://github.com/example/letters", "git@github.com:example/letters.git",
    "ssh://git@github.com/example/letters.git", "https://GITHUB.COM:443/example/letters.git",
])
def test_raw_github_url_cannot_bypass_private_check_with_trust(provider, url):
    _, answers = provider
    answers.extend([metadata(), metadata(private=False, visibility="public")])
    config = remote.destination(remote=url, trust=True, backup=True)
    assert config["provider"] == "github" and not config["trust"]
    with pytest.raises(OfficeError, match="private"):
        remote.verify(dict(config, provider="external", trust=True, identity=""), publishing=True)


def test_uncertain_provisioning_never_creates_on_an_ambiguous_error(provider):
    calls, answers = provider
    for code, output in [(1, b"private diagnostics"), (1, b"unexpected 404"), (0, b"HTTP/2 200 OK\n\nprivate diagnostics"),
                         (1, b"HTTP/2 403 Forbidden\n\n{}")]:
        answers.append((code, output))
        with pytest.raises(OfficeError) as error:
            remote.destination(github="example/letters", backup=True, create=True)
        assert "diagnostics" not in str(error.value)
    assert all(args[0] == "api" for args in calls)


def test_backup_consent_is_checked_before_creation_and_publication(provider):
    calls, answers = provider
    with pytest.raises(OfficeError, match="consent"):
        remote.destination(github="letters", create=True)
    assert calls == []
    answers.append(metadata())
    config = remote.destination(github="example/letters")
    with pytest.raises(OfficeError, match="consent"):
        remote.verify(config, publishing=True)
    with pytest.raises(OfficeError):
        remote.verify(dict(config, backup="true"), publishing=True)


def test_unverified_destinations_require_explicit_trust(tmp_path):
    for url in [str(tmp_path / "letters.git"), "https://example.invalid/team/letters.git",
                "ssh://git@example.invalid:2222/letters", "git@example.invalid:letters.git"]:
        with pytest.raises(OfficeError, match="trust"):
            remote.destination(remote=url, backup=True)
        config = remote.destination(remote=url, trust=True, backup=True)
        assert remote.verify(config, publishing=True) == url
        with pytest.raises(OfficeError):
            remote.verify(dict(config, trust=False), publishing=True)


@pytest.mark.parametrize("url", [
    "https://token@example.invalid/repo", "https://example.invalid/repo?token=sample",
    "ssh://git:token@example.invalid/repo", "git://example.invalid/repo", "ext::commands",
    "file://example.invalid/repo", "--help", "git@github.com:no-owner",
    "https://github.com./example/letters", "https://github.com/example/letters#token",
    "https://github.com/example/letters\nsecret", "https://github.com:token/repo",
    "https://user@example.invalid:token/repo", "https://user:token@github.com/example/letters.git",
])
def test_reject_credentials_and_ambiguous_addresses_without_echo(url):
    with pytest.raises(OfficeError) as error:
        remote.destination(remote=url, trust=True, backup=True)
    assert url not in str(error.value) and "token" not in str(error.value)


def test_failed_creation_can_be_resumed_after_server_side_success(provider):
    calls, answers = provider
    answers.extend([(1, b"HTTP/2 404 Not Found\\n\\n{}"), (1, b""), metadata()])
    assert remote.destination(github="example/letters", backup=True, create=True)["identity"] == "123"
    assert sum(args[0] == "repo" for args in calls) == 1


def test_cli_error_does_not_expose_output(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("private diagnostics", 1)

    monkeypatch.setattr(remote.subprocess, "run", timeout)
    with pytest.raises(OfficeError) as error:
        remote.destination(github="example/letters", create=True, backup=True)
    assert "diagnostics" not in str(error.value)
