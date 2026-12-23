"""The desktop overview must agree with the CLI without widening the mail scope."""
import json
from pathlib import Path

from agenda import cli
from agenda.reader import Reader


def test_office_and_project_counts_and_turns_follow_each_round(organization, reader_command, capsys):
    run = reader_command
    run("office", "init", "studio")
    for alias in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", alias, at=alias)
    run("wait-for-check", "T-1", "--steps", "Verify", at="library", output=False)
    send = ("mail", "send", "T-1", "--to", "library:main", "--office", "studio")
    first = run(*send, "--body", "First")["id"]
    second = run(*send, "--body", "Second", "--thread", first)["id"]

    def command(name, *extra):
        assert cli.main(["office", name, "studio", "--format", "json", *extra]) == 0
        return json.loads(capsys.readouterr().out)

    def compare():
        reader = Reader(organization["compiler"] / "todo", office="studio")
        for expected in command("overview"):
            if expected["kind"] == "inbox":
                continue
            project = expected.get("project")
            view = reader.overview(project)
            for key in ("conversations", "requests", "incoming", "outgoing", "clarifications", "human_checks"):
                if key in expected:
                    assert view.counts[key] == expected[key] == len(view.rows[key])
            if project is None:
                assert view.counts["human_checks"] == expected["known_human_checks"] == 1
            args = ["--project", project] if project else []
            queue = command("next", *args)
            assert view.counts["turns"] == queue["total"]
            for actual, top in zip(view.rows["turns"], queue["actions"]):
                assert all(actual[k] == v for k, v in top.items() if k != "thread")
        return reader.overview()

    original = compare()
    assert original.counts["conversations"] == 1 and original.counts["requests"] == 2
    assert original.rows["turns"][0]["action"] == "verify"
    question = run("mail", "say", first, "--body", "Which?", "--office", "studio", at="library")
    turn = compare().rows["turns"][0]
    assert turn["latest"] == question["id"] and turn["action"] == "clarify"
    run("mail", "say", first, "--body", "Both", "--office", "studio")
    assert compare().rows["clarifications"][0]["inbox"] == "library:main"
    run("mail", "reply", first, "--body", "Done", "--office", "studio", at="library")
    assert [r["latest"] for r in compare().rows["requests"]] == [second]
    run("mail", "reply", second, "--body", "Done", "--office", "studio", at="library")
    assert compare().counts["conversations"] == 0


def test_totals_preserve_private_turn_rank_and_unavailable_checkouts(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for alias in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", alias, at=alias)
    send = ("mail", "send", "T-1", "--office", "studio")
    hidden = run(*send, "--to", "editor:main", "--body", "Private round", at="library")["id"]
    last = run("mail", "say", hidden, "--body", "Private follow-up", "--office", "studio", at="editor")["id"]
    visible = run(*send, "--to", "compiler:main", "--body", "Visible round", "--thread", hidden, at="library")["id"]
    run("office", "link", "studio", "T-1", "editor:T-1", "--depends")
    organization["editor"].rename(organization["editor"].with_name("offline"))
    reader = Reader(organization["compiler"] / "todo", office="studio")
    result = reader.overview()
    assert result.counts["requests"] == 2 and result.counts["conversations"] == 1
    assert result.rows["conversations"][0]["latest"] == visible
    assert result.rows["turns"][0] == dict(action="private")
    assert result.rows["blocked"][0]["blockers"][0]["state"] == "unknown"
    assert result.warnings == ["editor checkout unavailable"]
    offline = reader.overview("editor")
    assert offline.counts["human_checks"] is None and offline.counts["turns"] is None
    assert offline.counts["requests"] == 1 and not offline.rows["requests"]
    for view in (result, offline, reader.overview("library")):
        assert all(secret not in repr(view) for secret in ("Private", hidden, last))


def test_standalone_pick_claim_blockers_and_mail(organization, reader_command):
    run = reader_command
    root = organization["compiler"] / "todo"
    run("new", "T", "Ready", output=False)
    run("new", "T", "Blocked", "--depends", "T-2", output=False)
    cli.claim(cli.Backlog(root), "T-1")
    view = Reader(root).overview()
    assert view.counts["requests"] is None
    assert view.rows["turns"][0]["card"] == run("pick")[0]["id"] == "T-2"
    assert view.rows["active"] == [dict(card="T-1")]
    assert view.rows["blocked"][0]["blockers"][0]["target"] == "T-2"
    run("mail", "init")
    ask = run("mail", "send", "T-1", "--to", "reader", "--body", "Check")
    available = Reader(root).overview()
    assert available.counts["requests"] == available.counts["conversations"] == 1
    assert available.rows["requests"][0]["latest"] == ask["id"]


def test_unverified_claims_do_not_look_like_an_empty_project(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    run("office", "join", "studio", "--as", "compiler")
    root = organization["compiler"] / "todo"
    claims = Path(cli._record(cli.Backlog(root), "claims")[0])
    claims.parent.mkdir(parents=True, exist_ok=True)
    claims.write_text("Invalid claim")
    report = Reader(root, office="studio").overview("compiler")
    assert report.counts["active"] is None and report.counts["turns"] is None
    assert report.counts["human_checks"] == 0
    assert report.warnings and "Invalid claim" not in repr(report)
