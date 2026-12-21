"""Count open requests once, independent of the number of messages or cards."""
import json

from agenda import cli


def test_overview_counts_outstanding_rounds_and_flags_missing_projects(organization, capsys):
    def run(*args, at=None, table=False):
        options = ["--dir", str(organization[at] / "todo")] if at else []
        fmt = [] if table or args[0] == "wait-for-check" else ["--format", "json"]
        status = cli.main([*args, *options, *fmt])
        out, err = capsys.readouterr()
        assert status == 0, err
        assert "Private details" not in out or args[0] == "mail"
        return json.loads(out) if fmt else out

    view = ("office", "overview", "studio")
    office = ("--office", "studio")
    run("office", "init", "studio")
    assert run(*view)[0]["backup"] == "local only"
    for project in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
    run("office", "init", "studio", "--remote", str(organization["remote"]), "--backup",
        "--manual", "--trust-remote")
    assert run(*view)[0]["backup"] == "current"
    run("wait-for-check", "T-1", "--steps", "Private details", at="library")
    send = ("mail", "send", "T-1", *office, "--body", "Private details", "--to", "library:main")
    root = run(*send, at="compiler")["id"]
    more = run(*send, "--thread", root, at="compiler")["id"]
    run("mail", "associate", root, "T-1", *office, at="library")
    run("mail", "say", root, "--body", "Which?", *office, at="library")
    organization["editor"].rename(organization["editor"].with_name("away"))
    rows = run(*view)
    total = rows[0]
    assert total["backup"] == "pending" and total["pending_backup"] > 0
    assert total["known_human_checks"] == total["unavailable"] == 1
    assert total["conversations"] == 1 and total["requests"] == 2 and total["clarifications"] == 1
    compiler, editor, library = rows[1:4]
    assert compiler["outgoing"] == library["incoming"] == 2
    assert editor["checkout"] == "unavailable" and editor["human_checks"] is None
    assert compiler["clarifications"] == library["human_checks"] == 1
    assert rows[4]["inbox"] == "compiler:main" and rows[4]["clarifications"] == 1
    run("mail", "say", root, "--body", "First", *office, at="compiler")
    run("mail", "reply", more, "--body", "Done", *office, at="library")
    rows = run(*view)
    assert rows[0]["requests"] == rows[3]["clarifications"] == 1 and not rows[1]["clarifications"]
    run("mail", "reply", root, "--body", "Done", *office, at="library")
    text = run(*view, table=True)
    assert "conversations=0" in text and "human_checks=1" in text and "checkout=unavailable" in text
