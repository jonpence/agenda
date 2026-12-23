"""The next turn is advice, never a claim, a reply or a notification acknowledgement."""
import json
from pathlib import Path

import pytest

from agenda import cli, office
from agenda.office_next import recommend


@pytest.fixture
def run(organization, capsys):
    def invoke(*args, at=None, rc=0):
        argv = list(args)
        if at:
            argv.extend(["--dir", str(organization[at] / "todo")])
        if args[0] == "mail":
            argv.extend(["--office", "studio", "--format", "json"])
        actual = cli.main(argv)
        out, err = capsys.readouterr()
        assert actual == rc, (out, err)
        if rc:
            return err
        if args[:2] == ("office", "next"):
            for secret in ("Private details", "Private claim", str(organization["library"].parent)):
                assert secret not in out
        return json.loads(out) if "json" in argv else out

    invoke("office", "init", "studio")
    for alias in ("compiler", "library", "editor"):
        invoke("office", "join", "studio", "--as", alias, at=alias)
    return invoke


NEXT = ("office", "next", "studio")
JSON = (*NEXT, "--format", "json")
SEND = ("mail", "send", "T-1", "--body", "Private details")


def test_local_acceptance_never_weakens_an_office_link(run):
    run("new", "T", "Export", "--depends", "T-1", "--accept-waiting", "T-1", at="library")
    run("office", "link", "studio", "T-1", "library:T-1", "--depends", at="compiler")
    run("wait-for-check", "T-1", "--steps", "Try portrait", at="library")
    turns = run(*JSON, "--all")
    actions = {a["card"]: a for a in turns["actions"]}
    assert actions["library:T-2"]["action"] == "work"
    assert actions["library:T-1"]["needed_by"] == ["compiler:T-1"]
    assert "compiler:T-1" not in actions
    run("reopen", "T-1", "--note", "Clipped", at="library")
    assert "library:T-2" not in {a["card"] for a in run(*JSON, "--all")["actions"]}


def test_latest_recipient_owns_only_their_turn_and_each_round_is_independent(run):
    root = run(*SEND, "--to", "library:main", at="compiler")["id"]
    more = run(*SEND, "--thread", root, "--to", "editor:main", at="compiler")["id"]
    assert run(*JSON)["actions"][0]["action"] == "respond"
    run("office", "bind", "studio", "main", "--subscriber", "watch", at="compiler")
    question = run("mail", "say", root, "--body", "Private details", at="library")["id"]
    pending = ("office", "pending", "studio", "--subscriber", "watch", "--format", "json")
    notices = run(*pending, at="compiler")
    assert notices and notices[0]["id"] == question
    store = office.open_store("studio")
    before = store._git("rev-parse", "HEAD")
    first, = run(*JSON)["actions"]
    assert first["action"] == "clarify" and first["inbox"] == "compiler:main"
    assert first["final_responder"] == "library:main" and first["latest"] == question
    turns = run(*JSON, "--all")["actions"]
    assert [a["request"] for a in turns if "request" in a] == [root, more]
    assert run(*JSON, "--project", "editor")["actions"][0]["request"] == more
    assert "final answer from library:main" in run(*NEXT)
    assert run(*pending, at="compiler") == notices
    assert store._git("rev-parse", "HEAD") == before

    # Pointing to a predecessor wins even with the opposite timestamp order.
    store.messages[question]["time"] = "2000-01-01T00:00:00+00:00"
    assert recommend(store)["actions"] == [first]
    run("mail", "say", root, "--body", "More context", at="compiler")
    other = run(*JSON, "--project", "library")["actions"][0]
    assert other["inbox"] == "library:main" and other["action"] == "respond"
    run("mail", "reply", root, "--body", "Checked", at="library")
    remaining = run(*JSON, "--all")["actions"]
    assert [a["request"] for a in remaining if "request" in a] == [more]


def test_human_checks_and_prerequisites_take_precedence_and_claims_are_respected(run, organization):
    for alias in ("compiler", "editor"):
        run("office", "link", "studio", "T-1", "library:T-1", "--depends", at=alias)
    run("new", "T", "Private details", "--priority", "1", "--next", at="compiler")
    paths = [p for project in ("compiler", "editor", "library") for p in organization[project].glob("todo/*.md")]
    before = {p: p.read_bytes() for p in paths}
    result = run(*JSON)
    assert result == run(*JSON)
    top, = result["actions"]
    assert top["card"] == "library:T-1" and top["needed_by"] == ["compiler:T-1", "editor:T-1"]
    assert result["total"] == 2 and not result["issues"]
    assert "Needed by compiler:T-1, editor:T-1" in run(*NEXT, "--format", "markdown")
    assert run(*JSON, "--project", "compiler")["actions"][0]["card"] == "compiler:T-2"
    assert {p: p.read_bytes() for p in paths} == before
    backlog = cli.Backlog(organization["library"] / "todo")
    assert not cli.live_claims(backlog)
    cli.claim(backlog, "T-1", who="Private claim")
    assert run(*JSON)["actions"][0]["card"] == "compiler:T-2"
    run("edit", "T-2", "--status", "active", at="compiler")
    assert "No available turn" in run(*NEXT)
    run("wait-for-check", "T-1", "--steps", "Private details", at="library")
    run(*SEND, "--to", "editor:main", at="compiler")
    check = run(*JSON)["actions"][0]
    assert check["action"] == "verify" and check["needed_by"] == top["needed_by"]
    run("done", "T-1", "--note", "Passed", at="library")
    assert run(*JSON, "--project", "compiler")["actions"][0]["card"] == "compiler:T-1"


def test_unknown_dependencies_and_cycles_never_become_recommendations(run, organization):
    run("new", "T", "Prerequisite", at="library")
    run("office", "link", "studio", "T-1", "library:T-1", "--depends", at="compiler")
    run("office", "link", "studio", "T-2", "compiler:T-1", "--depends", at="library")
    run("edit", "T-1", "--add", "depends=T-2", at="library")
    cycle = run(*JSON, "--all")
    assert [a["card"] for a in cycle["actions"]] == ["editor:T-1"]
    assert len(cycle["blocked"]) == 3 and any("cycle" in i for i in cycle["issues"])
    run(*SEND, "--to", "library:main", at="compiler")
    organization["library"].rename(organization["library"].with_name("offline"))
    result = run(*JSON, "--all")
    assert [a["card"] for a in result["actions"]] == ["editor:T-1"]
    assert result["blocked"][0]["blockers"][0]["state"] == "unknown"
    assert any("library:main" in issue and "unavailable" in issue for issue in result["issues"])
    assert "Unknown" in run(*JSON, "--project", "missing", rc=2)


def test_human_only_kind_and_broken_claims_are_not_agent_work(run, organization):
    root = organization["library"] / "todo"
    settings = root / "todo.toml"
    settings.write_text(settings.read_text().replace('[kinds]', '[kinds]\nD = { name = "choice", agent = false }'))
    run("new", "D", "Choice", "--priority", "1", at="library")
    assert run(*JSON)["actions"][0]["action"] == "decide"
    claims = Path(cli._record(cli.Backlog(root), "claims")[0])
    claims.parent.mkdir(parents=True, exist_ok=True)
    claims.write_text("Private claim")
    result = run(*JSON, "--all")
    assert all(row["project"] != "library" for row in result["actions"])
    assert any("claims" in issue for issue in result["issues"])
