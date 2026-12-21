"""Exercise real old and new commands against one throwaway standalone mailbox."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from agenda import cli


BASELINE = "7da773b58697fdafbd2daa9f35a335642cef4cf7"
CHECKOUT = Path(cli.__file__).resolve().parents[1]


def test_isolated_environment(tmp_path):
    assert Path.cwd() == tmp_path
    assert Path(os.environ["AGENDA_HOME"]).parent == tmp_path
    assert "AGENDA_BACKLOG" not in os.environ and "GIT_DIR" not in os.environ
    assert os.environ["GIT_ALLOW_PROTOCOL"] == "file"


def test_repositories_have_independent_cards_and_a_disposable_remote(organization):
    for key in ("compiler", "library", "editor"):
        assert (organization[key] / "todo/T-1.md").is_file()
    repo = organization["compiler"]
    remote = organization["remote"]
    subprocess.run(["git", "push", str(remote), "main"], cwd=repo, check=True)
    assert (remote / "refs/heads/main").exists()


def test_standalone_compatibility_both_directions(organization, tmp_path):
    # Shallow source distributions can run the other tests. The release gate requires the real snapshot.
    if not os.getenv("REQUIRE_AGENDA_BASELINE") and subprocess.run(
            ["git", "cat-file", "-e", BASELINE], cwd=CHECKOUT, capture_output=True).returncode:
        pytest.skip("The compatibility check requires the baseline Git object")
    archive = subprocess.check_output(["git", "archive", "--format=zip", BASELINE, "agenda"], cwd=CHECKOUT)
    old = tmp_path / "baseline"
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        source.extractall(old)

    project = organization["compiler"]

    def mail(version, *args):
        cmd = [sys.executable, "-m", "agenda", "mail", *args, "--format", "json"]
        data = subprocess.check_output(cmd, cwd=project, env=dict(os.environ, PYTHONPATH=str(version)), timeout=30)
        return json.loads(data)

    office = mail(old, "init")
    assert Path(office["path"]).resolve().is_relative_to((project / ".git").resolve())
    for sender, recipient in ((old, CHECKOUT), (CHECKOUT, old)):
        assert mail(recipient, "where") == office
        request = mail(sender, "send", "T-1", "--to", "main", "--body", "Review this change")
        assert mail(recipient, "inbox", "main") == [request]
        answer = mail(recipient, "reply", request["id"], "--body", "Reviewed")
        assert mail(sender, "wait", request["id"], "--timeout", "0") == answer
        assert mail(sender, "inbox", "main") == []
