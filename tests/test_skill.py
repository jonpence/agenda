"""Run the bundled guide examples against disposable projects without invoking a shell."""
import json
from pathlib import Path
import re
import shlex

import pytest

from agenda import cli
from test_review import git


@pytest.fixture
def skill(capsys):
    assert cli.main(["skill", "path"]) == 0
    return Path(capsys.readouterr().out.strip())


def test_skill_path_works_outside_a_repository(skill):
    assert skill.is_absolute()
    entry = (skill / "SKILL.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((references/[^)]+)\)", entry)
    assert sorted(links) == ["references/cards.md", "references/office.md", "references/reviews.md"]
    assert all((skill / link).is_file() for link in links)


def commands(skill, guide=None):
    path = skill / "references" / f"{guide}.md" if guide else skill / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    for block in re.findall(r"```sh\n(.*?)```", text, re.S):
        for line in block.splitlines():
            program, *args = shlex.split(line)
            assert program == "agenda"
            cli.build().parse_args(args)
            yield args


@pytest.fixture
def example(reader_command):
    def run(command, at="compiler", **ids):
        args = [ids.get(arg, arg) for arg in command]
        if "--wait" in args:
            args.extend(["--timeout", "0"])
        out = reader_command(*args, at=at, output=False)
        return json.loads(out) if "json" in args else out

    return run


def test_starting_commands_distinguish_intent_priority_turns_and_totals(skill, example, reader_command, capsys):
    resume, pick, turn, overview = commands(skill)
    run = reader_command
    assert example(resume)["suggested"]["id"] == example(pick)[0]["id"] == "T-1"
    note = "## Done\nPrepared release.\n## State\nBuild passed.\n## Next\nCheck release."
    run("handoff", "--note", note, "--next", "T-1", output=False)
    run("new", "T", "Fix parser", "--priority", "1", output=False)

    def check_local():
        result = example(resume)
        assert result["handoff"]["id"] == "N-1" and result["suggested"] is None
        assert [card["id"] for card in result["next"]] == ["T-1"]
        assert example(pick)[0]["id"] == "T-2"

    check_local()
    run("office", "init", "studio")
    for project in ("compiler", "library"):
        run("office", "join", "studio", "--as", project, at=project)
    request = run("mail", "send", "T-1", "--office", "studio", "--to", "library:main", "--body", "Check input")
    run("mail", "say", request["id"], "--office", "studio", "--body", "Which file?", at="library")
    check_local()

    # A coordinator can run both office commands outside any checkout.
    def outside(command):
        assert cli.main(command) == 0
        return json.loads(capsys.readouterr().out)

    action, = outside(turn)["actions"]
    assert (action["action"], action["inbox"], action["final_responder"]) == (
        "clarify", "compiler:main", "library:main")
    totals, compiler, library, *_ = outside(overview)
    assert totals["requests"] == compiler["clarifications"] == library["incoming"] == 1
    assert outside(turn)["actions"] == [action]
    assert not run("show", "T-2")[0]["claims"]


def test_card_examples_claim_wait_reopen_and_close(skill, example, reader_command):
    handoff, pick, show, query, new, claim, brief, finish, review, wait, reopen, done, check = commands(skill, "cards")
    for command in (handoff, pick, show, query, new):
        example(command)
    assert example(claim)[0]["id"] == "T-2"
    example(brief)
    assert reader_command("show", "T-1")[0]["claims"][0]["name"] == "parser"
    example(finish)
    assert not reader_command("show", "T-1")[0]["claims"]
    assert reader_command("show", "T-2")[0]["claims"][0]["who"] == "builder"
    example(review)
    example(wait)
    waiting, = reader_command("show", "T-2")
    assert waiting["status"] == "waiting" and not waiting["claims"]
    example(reopen)
    assert reader_command("show", "T-2")[0]["status"] == "open"
    example(wait)
    example(done)
    example(check)
    closed, = reader_command("show", "T-2")
    assert closed["status"] == "done"
    assert [c["verdict"] for c in closed["criteria"]] == ["met", "not checked"]


def test_review_examples_distinguish_a_fix_from_verification(skill, example, organization, reader_command):
    compare, start, finding, fix, recheck, history = commands(skill, "reviews")
    root = organization["compiler"]
    git(root, "switch", "-c", "topic")
    parser = root / "src/parser.py"
    parser.parent.mkdir()
    parser.write_text("limit = 20\n")
    git(root, "add", "src")
    git(root, "commit", "-m", "Parser")
    for command in (compare, start, finding):
        example(command)
    parser.write_text("limit = 32\n")
    git(root, "commit", "-am", "Raise the limit")
    example(fix)
    assert reader_command("review", "T-1")["findings"][0]["status"] == "awaiting recheck"
    example(recheck)
    assert example(history)["findings"][0]["status"] == "verified"


def test_office_examples_recover_without_resending_and_acknowledge_each_notice(skill, example, reader_command):
    threads, send, register, bind, wait, pending, thread, say, reply, seen = commands(skill, "office")
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "library"):
        run("office", "join", "studio", "--as", project, at=project)
    assert example(threads) == []
    example(send)
    recovered, = example(threads)
    request = recovered["id"]
    example(register, REQUEST_ID=request)
    example(bind, "library")
    first, = example(wait, "library")
    assert example(pending, "library") == [first]
    assert example(thread, "library", NOTICE_ID=first["id"])[0]["id"] == request
    example(say, "library", REQUEST_ID=request)
    follow = run("mail", "say", request, "--office", "studio", "--body", "Try 21 bytes.")
    example(seen, "library", NOTICE_ID=first["id"])
    second, = example(pending, "library")
    assert second["id"] == follow["id"] != second["request"]
    assert example(thread, "library", NOTICE_ID=second["id"])[-1] == follow
    example(reply, "library", REQUEST_ID=request)
    example(seen, "library", NOTICE_ID=second["id"])
    assert example(pending, "library") == []
    returns = run("office", "pending", "studio", "--subscriber", "builder")
    assert [notice["kind"] for notice in returns] == ["say", "reply"]
