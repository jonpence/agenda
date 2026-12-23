"""Default to disposable backlogs, homes and repositories in every test."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from agenda import cli


@pytest.fixture(autouse=True)
def standalone(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith(("AGENDA_", "GIT_")) and key != "AGENDA_UPDATE_GOLDEN":
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "agenda_home"))
    monkeypatch.setenv("PYTHONPATH", str(Path(cli.__file__).resolve().parents[1]))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setattr(cli, "HOST", cli.Host())


@pytest.fixture
def organization(tmp_path, capsys):
    """Independent Git projects, all with T-1, and an empty bare remote for the office."""
    def git(repo, *args):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                       cwd=repo, check=True, capture_output=True)

    projects = {}
    for name in ("compiler", "library", "editor"):
        root = tmp_path / name
        git(tmp_path, "init", "-b", "main", name)
        backlog = str(root / "todo")
        assert cli.main(["init", "--dir", backlog, "--name", name, "--kind", "T=work"]) == 0
        assert cli.main(["new", "--dir", backlog, "T", "Check release"]) == 0
        git(root, "add", "todo")
        git(root, "commit", "-m", "Initial backlog")
        projects[name] = root
    git(tmp_path, "init", "--bare", "-b", "main", "remote.git")
    capsys.readouterr()
    return {**projects, "remote": tmp_path / "remote.git"}


@pytest.fixture
def reader_command(organization, capsys):
    def invoke(*args, at="compiler", output=True):
        command = [*args, "--dir", str(organization[at] / "todo")]
        if output:
            command.extend(["--format", "json"])
        code = cli.main(command)
        out, err = capsys.readouterr()
        assert code == 0, (out, err)
        return json.loads(out) if output else out

    return invoke
