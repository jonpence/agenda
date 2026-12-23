"""The conversation model and its privacy boundary work without a graphical installation."""
import pytest

from agenda.conversations import Conversations, Letter
from agenda.reader import MissingRecord, Reader
from agenda.references import Resolver


def test_visible_entry_can_change_without_changing_the_thread(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "editor", "library"):
        run("office", "join", "studio", "--as", project, at=project)
    args = ("--office", "studio")
    root = run("mail", "send", "T-1", "--to", "library:main", "--body", "Private proof", *args)["id"]
    run("mail", "associate", root, "T-1", *args, at="library")
    second = run("mail", "send", "T-1", "--to", "editor:main", "--thread", root, "--body", "Index", *args)["id"]
    answer = run("mail", "reply", second, "--body", "Checked", *args, at="editor")["id"]
    editor = Resolver(Reader(organization["editor"] / "todo", office="studio"))
    view = Conversations(editor.reader.threads())
    assert view.locate(editor, answer) == second
    with pytest.raises(MissingRecord):
        view.locate(editor, root)
    assert not list(view.rows("private")) and not list(view.rows("library:t-1"))
    row, = view.rows("index")
    assert row["id"] == second and row["status"] == "answered"
    for side in ("us", "them"):
        assert not list(view.rows("", waiting=side, inboxes=editor.reader.local_inboxes))
    assert [letter.number for letter in view.letters(editor, second)] == [1, 1]

    compiler = Resolver(Reader(organization["compiler"] / "todo", office="studio"))
    view = Conversations(compiler.reader.threads())
    assert view.locate(compiler, answer) == root
    row, = view.rows("library:t-1")
    assert row["status"] == "open" and row["id"] == root
    assert [letter.number for letter in view.letters(compiler, root)] == [1, 2, 2]


def test_waiting_is_per_open_request_across_inboxes_and_changing_recipients(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for project in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", project, at=project)
    run("office", "inbox", "studio", "add", "review")
    args = ("--office", "studio")
    send = ("mail", "send", "T-1", *args)
    root = run(*send, "--to", "library:main", "--body", "First proof")["id"]
    internal = run(*send, "--to", "review", "--thread", root, "--body", "Local check")["id"]
    other = run(*send, "--from", "review", "--to", "editor:main", "--thread", root, "--body", "Index")["id"]

    def matches(project, side, query=""):
        reader = Reader(organization[project] / "todo", office="studio")
        view = Conversations(reader.threads())
        return [r["id"] for r in view.rows(query, waiting=side, inboxes=reader.local_inboxes)]

    assert matches("compiler", "us") == matches("compiler", "them") == [root]
    assert matches("library", "us") == [root]
    assert matches("editor", "us") == [other]
    assert not matches("editor", "us", "first proof")
    run("mail", "reply", internal, "--from", "review", "--body", "Checked", *args)
    assert not matches("compiler", "us")
    run("mail", "reply", root, "--body", "Ready", *args, at="library")
    assert not matches("library", "us")
    assert matches("compiler", "them", "first proof") == [root]
    run("mail", "reply", other, "--body", "Indexed", *args, at="editor")
    assert not matches("compiler", "them")


def test_superseded_answer_is_distinct_from_final_answer():
    request = {"id": "question", "answer": "accepted"}
    old = {"id": "other", "kind": "reply", "superseded_by": "accepted"}
    assert Letter(1, request, old).role == "Superseded answer"
    assert Letter(1, request, {"id": "accepted", "kind": "reply"}).role == "Final answer"
