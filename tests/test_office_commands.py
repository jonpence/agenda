"""Office CLI exercised from three independent checkouts with overlapping local card numbers."""
import json
import subprocess

import pytest

from agenda import cli
from agenda.reader import Reader
from agenda.references import Resolver


@pytest.fixture
def mail(organization, capsys):
    assert cli.main(["office", "init", "studio"]) == 0
    for alias in ("compiler", "library", "editor"):
        assert cli.main(["office", "join", "studio", "--as", alias,
                         "--dir", str(organization[alias] / "todo")]) == 0
    capsys.readouterr()

    def run(project, *args, rc=0, fmt="json"):
        actual = cli.main(["mail", *args, "--office", "studio", "--dir", str(organization[project] / "todo"),
                           "--format", fmt])
        out, err = capsys.readouterr()
        assert actual == rc, (out, err)
        if actual == 2:
            assert not out
            return err
        return json.loads(out) if fmt == "json" else out

    return run


def test_requests_activity_and_final_answers_keep_the_originating_card(mail, organization, tmp_path):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=organization["compiler"], text=True).strip()
    first = mail("compiler", "send", "T-1", "--from", "main", "--to", "library:main", "--body", "Check\nSee details",
                 "--base", "HEAD", "--head", "HEAD")
    ident = first["id"]
    assert (first["source"], first["target"], first["card"]) == ("compiler:main", "library:main", "compiler:T-1")
    assert mail("library", "inbox", "main") == mail("compiler", "outbox") == [first]
    assert mail("library", "inbox", "--skip", ident, "--wait", "--timeout", "0", rc=1) == []
    note = mail("library", "say", ident, "--body", "Which input?")
    assert mail("compiler", "wait", ident, "--activity", "--timeout", "0") == note
    assert mail("compiler", "wait", ident, "--timeout", "0", rc=1) is None
    assert mail("compiler", "wait", ident, "--activity", "--after", note["id"], "--timeout", "0", rc=1) is None
    detail = mail("compiler", "say", ident, "--body", "Unicode")
    assert mail("library", "wait", ident, "--activity", "--after", note["id"], "--timeout", "0") == detail
    assert mail("library", "inbox", "--card", "compiler:T-1") == [first]
    follow = mail("compiler", "send", "T-1", "--thread", ident, "--to", "library:main", "--body", "More")
    second = mail("library", "reply", follow["id"], "--body", "Next")
    assert mail("library", "inbox") == [first]
    path = tmp_path / "answer.txt"
    path.write_text("Checked", encoding="utf8")
    reply = mail("library", "reply", ident, "--body-file", str(path))
    assert reply["base"] == reply["head"] == revision
    assert reply["card"] == "compiler:T-1" and reply["target"] == "compiler:main"
    assert mail("compiler", "wait", ident, "--timeout", "0") == reply
    assert mail("compiler", "wait", follow["id"], "--timeout", "0") == second
    assert mail("library", "inbox") == []
    assert mail("compiler", "thread", reply["id"]) == [first, note, detail, reply, follow, second]
    threads = mail("compiler", "threads", "T-1")
    assert [m["answer"] for m in threads] == [reply["id"], second["id"]]
    assert threads[0]["body"] == "Check"
    assert "compiler:T-1" in mail("library", "thread", ident, fmt="markdown")
    assert "already answered" in mail("library", "say", ident, "--body", "Again", rc=2)


def test_projects_only_see_their_own_rounds_and_cannot_speak_for_others(mail, organization):
    first = mail("compiler", "send", "T-1", "--to", "library:main", "--body", "Only for the library")
    ident = first["id"]
    assert mail("editor", "inbox") == mail("editor", "outbox") == []
    assert mail("editor", "threads", "compiler:T-1") == []
    for args in [("thread", ident), ("wait", ident, "--timeout", "0"), ("inbox", "library:main"),
                 ("outbox", "compiler:main"), ("reply", ident, "--body", "No"),
                 ("say", ident, "--from", "library:main", "--body", "No"),
                 ("send", "T-1", "--from", "compiler:main", "--to", "library:main", "--body", "No"),
                 ("send", "T-9", "--to", "library:main", "--body", "No")]:
        assert mail("editor", *args, rc=2)
    assert mail("compiler", "reply", ident, "--body", "No", rc=2)
    follow = mail("compiler", "send", "T-1", "--thread", ident, "--to", "editor:main", "--body", "For the editor")
    assert mail("editor", "thread", follow["id"]) == [follow]
    sender = Resolver(Reader(organization["compiler"] / "todo", office="studio"))
    assert mail("editor", "thread", sender.message_link(follow["id"])) == [follow]
    hidden = sender.message_link(ident)
    error = mail("editor", "thread", hidden, rc=2)
    assert error == mail("editor", "thread", sender.message_link(follow["id"]).replace(follow["id"], "0" * 32), rc=2)
    assert ident not in error and "library" not in error
    assert mail("library", "thread", ident) == [first]
    assert mail("compiler", "thread", ident) == [first, follow]
    assert mail("editor", "threads", "T-1") == []
    assert mail("library", "inbox", "--skip", follow["id"], rc=2)
    assert mail("library", "inbox", "--timeout", "0", rc=2)
    assert mail("library", "wait", ident, "--after", ident, "--timeout", "0", rc=2)
