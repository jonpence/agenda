"""todo's output, byte for byte, against the files in tests/golden/: agents read the plain output, so a change to
it (colour, a format, a refactor) must be deliberate. After a deliberate change, look at the difference, then
regenerate with `AGENDA_UPDATE_GOLDEN=1 python -m pytest tests/test_golden.py` and say so in the commit."""
import os

import pytest

from agenda import cli as T

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")

VIEWS = {
    "list": ["list"],
    "list_all": ["list", "--all"],
    "list_wide": ["list", "--format", "wide"],
    "list_markdown": ["list", "--all", "--format", "markdown"],
    "list_json": ["list", "--all", "--format", "json"],
    "next": ["next"],
    "next_show": ["next", "--show"],
    "next_show_brief": ["next", "--show", "--brief"],
    "next_markdown": ["next", "--format", "markdown"],
    "next_json": ["next", "--format", "json"],
    "show": ["show", "T-1", "T-2", "N-1"],
    "show_brief": ["show", "T-2", "--brief"],
    "show_markdown": ["show", "T-2", "N-2", "--format", "markdown"],
    "notes": ["notes"],
    "notes_full": ["notes", "--full"],
    "notes_card": ["notes", "T-1"],
    "pick": ["pick"],
    "pick_n": ["pick", "-n", "3"],
    "pick_brief": ["pick", "--brief"],
}


@pytest.fixture(scope="module")
def backlog(tmp_path_factory):
    """A fixed backlog: every date given, so the output never depends on the day it runs."""
    d = str(tmp_path_factory.mktemp("golden") / "todo")
    calls = [
        ["init", "--dir", d, "--name", "golden", "--kind", "T=engineering", "--kind", "U=needs the user",
         "--user-kind", "U"],
        ["new", "--dir", d, "T", "Parse the `myproject.toml` key " + "and much more " * 8, "--priority", "1",
         "--size", "S", "--next", "--date", "2026-01-02", "--files", "myproject/todo.py",
         "--description", "What: read the key on 2026-01-02.\n\n```\nkey = \"x\"\n```\n\nThen **check** it.",
         "--accept", "the key is read", "--accept", "a bad key is an error"],
        ["new", "--dir", d, "U", "Decide the default", "--priority", "2", "--date", "2026-01-01"],
        ["new", "--dir", d, "T", "Use the key | everywhere", "--depends", "T-1", "--relates", "U-1",
         "--date", "2026-01-03", "--description", "Builds on T-1."],
        ["new", "--dir", d, "T", "Old work", "--priority", "4", "--date", "2025-12-01"],
        ["done", "--dir", d, "T-3", "--note", "tested by hand", "--date", "2026-01-04"],
        ["annotate", "--dir", d, "T-1", "T-2", "--title", "Do T-1 first", "--note", "## Why\n\nT-2 reads its key.",
         "--author", "a test", "--date", "2026-01-05"],
        ["handoff", "--dir", d, "--note", "## Done this session\n- T-3\n\n## State\n- tests pass\n\n## Next\n- T-1",
         "--next", "T-1", "--author", "a test", "--date", "2026-01-06"],
    ]
    for argv in calls:
        assert T.main(argv) == 0, argv
    return d


def _normal(text, root):
    """The output with the backlog's folder (it differs per run and per machine) as <backlog>, / separators."""
    for form in (root.replace("\\", "\\\\"), root):
        text = text.replace(form, "<backlog>")
    return text.replace("<backlog>\\\\", "<backlog>/").replace("<backlog>\\", "<backlog>/")


@pytest.mark.parametrize("name", list(VIEWS))
def test_plain_output_is_unchanged(backlog, name, capsys, monkeypatch):
    monkeypatch.delenv("AGENDA_COLOR", raising=False)
    monkeypatch.delenv("AGENDA_FORMAT", raising=False)
    capsys.readouterr()
    assert T.main(VIEWS[name] + ["--dir", backlog]) == 0
    out = _normal(capsys.readouterr().out, backlog)
    path = os.path.join(GOLDEN, f"{name}.txt")
    if os.environ.get("AGENDA_UPDATE_GOLDEN"):
        os.makedirs(GOLDEN, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(out)
    with open(path, encoding="utf-8", newline="") as f:
        assert out == f.read(), (f"todo {' '.join(VIEWS[name])} changed: compare with {path}; regenerate only for a "
                                 "deliberate change (AGENDA_UPDATE_GOLDEN=1, see this file's docstring)")


# Decision records (todo.toml [decisions]): a backlog of its own, so the views above are unchanged by them.
RECORD_VIEWS = {
    "decisions_show": ["show", "T-2"],
    "decisions_show_brief": ["show", "T-2", "--brief"],
    "decisions_show_markdown": ["show", "T-2", "--format", "markdown"],
    "decisions_show_json": ["show", "T-2", "--format", "json"],
    "decisions": ["decisions"],
    "decisions_open_markdown": ["decisions", "--open", "--format", "markdown"],
    "decisions_json": ["decisions", "--format", "json"],
}
RECORDS = {
    "0001-the-first.md": "# 0001: The first\n\n## Decision\n\nThis.\n\n## Not settled\n\n- how many\n- **when**, after 2026-01-02\n- where it is kept, which was for a later record.\n  Settled by record 0002.\n\n## Consequences\n\nNo.\n",
    "0002-the-second.md": "# 0002: The second\n\n## Decision\n\nThat.\n",
    "0003-the-third.md": "# The third\n\n## Not settled\n\n## Consequences\n",
    "0004-the-fourth.md": "# 0004: The fourth\n\n## Not settled\n\n- who does it. Settled by card T-1.\n",
    "README.md": "# Records\n",
}


@pytest.fixture(scope="module")
def decided(tmp_path_factory):
    owner = tmp_path_factory.mktemp("golden_decisions")
    d = str(owner / "todo")
    os.makedirs(owner / "docs" / "decisions")
    for name, text in RECORDS.items():
        (owner / "docs" / "decisions" / name).write_text(text, encoding="utf-8", newline="\n")
    assert T.main(["init", "--dir", d, "--name", "golden", "--kind", "T=engineering"]) == 0
    with open(os.path.join(d, "todo.toml"), "a", encoding="utf-8", newline="\n") as f:
        f.write('\n[decisions]\npath = "../docs/decisions"\n')
    for argv in (["new", "T", "Another", "--decisions", "0001", "--date", "2026-01-03"],
                 ["new", "T", "Build on two decisions", "--decisions", "0001,0002", "--relates", "T-1",
                  "--date", "2026-01-02", "--description", "Per the first.", "--accept", "it is built"]):
        assert T.main(argv[:1] + ["--dir", d] + argv[1:]) == 0, argv
    return d


@pytest.mark.parametrize("name", list(RECORD_VIEWS))
def test_decision_record_output_is_unchanged(decided, name, capsys, monkeypatch):
    monkeypatch.delenv("AGENDA_COLOR", raising=False)
    monkeypatch.delenv("AGENDA_FORMAT", raising=False)
    capsys.readouterr()
    assert T.main(RECORD_VIEWS[name] + ["--dir", decided]) == 0
    out = _normal(capsys.readouterr().out, decided)
    owner = os.path.dirname(decided)
    for form in (owner.replace("\\", "\\\\"), owner):
        out = out.replace(form, "<owner>")
    out = out.replace("<owner>\\\\", "<owner>/").replace("\\\\", "/").replace("<owner>\\", "<owner>/")
    out = out.replace("<owner>/docs\\decisions", "<owner>/docs/decisions")
    path = os.path.join(GOLDEN, f"{name}.txt")
    if os.environ.get("AGENDA_UPDATE_GOLDEN"):
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(out)
    with open(path, encoding="utf-8", newline="") as f:
        assert out == f.read(), f"agenda {' '.join(RECORD_VIEWS[name])} changed: compare with {path}"
