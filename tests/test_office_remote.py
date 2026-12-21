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
    answers.extend([(0, b"example\n"), metadata()])
    assert remote.destination(**args) == config
    assert [args for args in calls if args[0] != "api"] == [["repo", "create", "example/letters", "--private"]]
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
