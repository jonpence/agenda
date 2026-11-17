"""Every test runs as the standalone command (the default Host), with no AGENDA_* variable of the machine's and its
machine state (the write sets `brief` records) in the test's own folder."""
import os

import pytest

from agenda import cli


@pytest.fixture(autouse=True)
def standalone(monkeypatch, tmp_path):
    for k in [k for k in os.environ if k.startswith("AGENDA_") and k != "AGENDA_UPDATE_GOLDEN"]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("AGENDA_HOME", str(tmp_path / "agenda_home"))
    monkeypatch.setattr(cli, "HOST", cli.Host())
