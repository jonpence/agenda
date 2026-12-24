"""agenda on a throwaway backlog: init, new, pick (priority, then oldest; blocked and person-only kinds left out),
next with annotations, show with related cards both ways, done unblocking, edit, check, finding the backlog, import
of a Markdown backlog keeping its text, move and brief; and what a host program supplies (KeyHost: keys that name
backlogs, its own documents, its own way to find a backlog)."""
import json
import os
import re
import sys
import textwrap

import pytest

from agenda import cli as T


def run(capsys, *argv):
    rc = T.main(list(argv))
    return rc, capsys.readouterr().out


@pytest.fixture
def backlog(tmp_path, capsys):
    d = str(tmp_path / "todo")
    assert T.main(["init", "--dir", d, "--name", "test", "--kind", "T=engineering", "--kind", "U=needs the user",
                   "--user-kind", "U"]) == 0
    capsys.readouterr()
    return d


def test_new_pick_and_order(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "later work", "--priority", "4", "--date", "2026-01-01")
    run(capsys, "new", "--dir", d, "T", "urgent but new", "--priority", "2", "--date", "2026-03-01")
    run(capsys, "new", "--dir", d, "T", "urgent and old", "--priority", "2", "--date", "2026-02-01")
    run(capsys, "new", "--dir", d, "U", "a person decides", "--priority", "1", "--date", "2026-01-01")
    rc, out = run(capsys, "pick", "--dir", d)
    assert rc == 0 and out.startswith("T-3  urgent and old")        # P2 before P4; oldest of the P2s; U left out
    assert "1 for a person" in out
    rc, out = run(capsys, "pick", "--dir", d, "--any-kind")
    assert out.startswith("U-1")
    assert T.main(["new", "--dir", d, "X", "no such kind"]) == 2


def test_needs_says_what_a_card_asks_of_whoever_does_it(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a choice to make", "--priority", "1", "--needs", "design")
    run(capsys, "new", "--dir", d, "T", "says nothing", "--priority", "2")
    run(capsys, "new", "--dir", d, "T", "follows the pattern", "--priority", "3", "--needs", "routine")
    cards = T.Backlog(d).cards
    assert [cards[i].needs for i in ("T-1", "T-2", "T-3")] == ["design", "", "routine"]
    assert "needs" not in open(cards["T-2"].path, encoding="utf-8").read()     # unset is not written

    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-1") and "needs design" in out                       # without --routine, as before
    rc, out = run(capsys, "pick", "--dir", d, "--routine")
    assert out.startswith("T-3") and "needs routine" in out
    assert "2 not marked routine (1 need design, 1 do not say; --routine left them out)" in out
    rc, out = run(capsys, "pick", "--dir", d, "--routine", "--format", "json")
    assert [c["id"] for c in json.loads(out)] == ["T-3"]

    # It can be set and changed afterwards, and only the two words are taken.
    run(capsys, "edit", "--dir", d, "T-2", "--set", "needs=routine")
    rc, out = run(capsys, "pick", "--dir", d, "--routine")
    assert out.startswith("T-2")
    with pytest.raises(SystemExit):
        T.main(["new", "--dir", d, "T", "no such need", "--needs", "hard"])
    capsys.readouterr()
    run(capsys, "edit", "--dir", d, "T-2", "--set", "needs=hard")
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "needs 'hard' is not one of routine, design" in out


def test_a_name_is_shown_beside_the_id(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "export rows as CSV with headers", "--priority", "1", "--name", "export-csv",
        "--date", "2026-01-01")
    run(capsys, "new", "--dir", d, "T", "no name here", "--priority", "2", "--date", "2026-01-02")
    run(capsys, "new", "--dir", d, "T", "a third", "--priority", "3", "--name", "pass-2", "--relates", "T-1",
        "--date", "2026-01-03")
    cards = T.Backlog(d).cards
    assert [cards[i].name for i in ("T-1", "T-2", "T-3")] == ["export-csv", "", "pass-2"]
    assert 'name = "export-csv"' in open(cards["T-1"].path, encoding="utf-8").read()
    assert "name" not in cards["T-2"].meta                                    # unset is not written
    assert os.path.basename(cards["T-1"].path) == "T-1.md"                    # never in the file's name

    # list: the id column widens to the longest id and name, and every column after it stays lined up
    rc, out = run(capsys, "list", "--dir", d)
    lines = out.splitlines()
    assert lines[1].startswith("T-1 export-csv    P1  2026-01-01")
    assert lines[2].startswith("T-2            ") and lines[3].startswith("T-3 pass-2     ")
    assert len({ln.index("P", 4) for ln in lines[1:4]}) == 1 and lines[0].index("P") == lines[1].index("P1")
    rc, out = run(capsys, "pick", "--dir", d, "-n", "3")
    assert [ln[:15] for ln in out.splitlines()[:3]] == ["T-1 export-csv ", "T-2            ", "T-3 pass-2     "]

    # pick, next and show print it beside the id; the JSON has the field
    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-1 export-csv  export rows as CSV") and "  T-3 pass-2  " in out
    rc, out = run(capsys, "edit", "--dir", d, "T-1", "--next")
    rc, out = run(capsys, "next", "--dir", d)
    assert "\nT-1 export-csv  export rows as CSV" in out
    rc, out = run(capsys, "show", "--dir", d, "T-3")
    assert out.startswith("T-3 pass-2  a third") and "  T-1 export-csv *" in out          # related cards too
    rc, out = run(capsys, "show", "--dir", d, "T-2")
    assert out.startswith("T-2  no name here")                                           # as before
    rc, out = run(capsys, "show", "--dir", d, "T-1", "--format", "json")
    assert json.loads(out)[0]["name"] == "export-csv"
    rc, out = run(capsys, "show", "--dir", d, "T-1", "--format", "markdown")
    assert out.startswith("### T-1 export-csv: export rows as CSV")

    # ids stay what cards are referred to by: a name is not an id
    assert T.main(["show", "--dir", d, "export-csv"]) == 2
    capsys.readouterr()
    assert run(capsys, "check", "--dir", d)[0] == 0

    # new refuses a name of the wrong form, and one an open card has
    for bad in ("Export-Csv", "export", "a-b-c-d-e", "export_csv", "export--csv", "export-csv-"):
        assert T.main(["new", "--dir", d, "T", "x", "--name", bad]) == 2
        assert "is not two to four words" in capsys.readouterr().err
    assert T.main(["new", "--dir", d, "T", "x", "--name", "export-csv"]) == 2
    assert "is open card T-1's" in capsys.readouterr().err
    assert sorted(T.Backlog(d).cards) == ["T-1", "T-2", "T-3"]

    # edit --set sets, changes and clears it; check holds its form and that no two open cards share one
    run(capsys, "edit", "--dir", d, "T-2", "--set", "name=no-name-yet")
    assert T.Backlog(d).cards["T-2"].name == "no-name-yet"
    run(capsys, "edit", "--dir", d, "T-2", "--set", "name=Bad Name")
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "T-2.md: name 'Bad Name' is not two to four words" in out
    run(capsys, "edit", "--dir", d, "T-2", "--set", "name=export-csv")
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "name 'export-csv' is had by 2 open cards: T-1, T-2" in out
    run(capsys, "done", "--dir", d, "T-1", "--note", "x")          # a closed card's name is free to take again
    assert run(capsys, "check", "--dir", d)[0] == 0
    run(capsys, "edit", "--dir", d, "T-2", "T-3", "--set", "name=")
    assert "name" not in T.Backlog(d).cards["T-2"].meta
    rc, out = run(capsys, "list", "--dir", d)
    assert out.splitlines()[1].startswith("T-2       P2")    # no name left in the list: the columns are as before


def test_a_card_file_may_name_its_cards(backlog, tmp_path, capsys):
    f = tmp_path / "cards.toml"
    f.write_text('[[card]]\nkind = "T"\ntitle = "x"\nname = "first-one"\n[[card]]\nkind = "T"\ntitle = "y"\n',
                 encoding="utf-8")
    assert run(capsys, "new", "--dir", backlog, "--from-file", str(f))[0] == 0
    cards = T.Backlog(backlog).cards
    assert cards["T-1"].name == "first-one" and cards["T-2"].name == ""


@pytest.mark.parametrize("text, says", [
    ('[[card]]\nkind = "T"\ntitle = "x"\nname = "One"\n', "name 'One' is not two to four words"),
    ('[[card]]\nkind = "T"\ntitle = "x"\nname = 3\n', "name must be a text"),
    ('[[card]]\nkind = "T"\ntitle = "x"\nname = "same-name"\n[[card]]\nkind = "T"\ntitle = "y"\nname = "same-name"\n',
     "name 'same-name' is also card 1's in this file"),
    ('[defaults]\nname = "for-all"\n[[card]]\nkind = "T"\ntitle = "x"\n', "unknown key 'name'"),
])
def test_a_card_file_with_a_bad_name_writes_nothing(backlog, tmp_path, capsys, text, says):
    f = tmp_path / "bad.toml"
    f.write_text(text, encoding="utf-8")
    assert T.main(["new", "--dir", backlog, "--from-file", str(f)]) == 2
    assert says in capsys.readouterr().err
    assert T.Backlog(backlog).cards == {}


def test_blocked_done_unblocks(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "first", "--priority", "3")
    run(capsys, "new", "--dir", d, "T", "second", "--priority", "1", "--depends", "T-1")
    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-1") and "1 blocked" in out               # T-2 is more urgent but blocked
    rc, out = run(capsys, "done", "--dir", d, "T-1", "--note", "tested by hand")
    assert "now unblocked: T-2" in out
    c = T.Backlog(d).cards["T-1"]
    assert c.status == "done" and c.done and "Done" in c.section("Notes") and "tested by hand" in c.section("Notes")
    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-2")


def test_show_related_and_annotations(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "base")
    run(capsys, "new", "--dir", d, "T", "builds on it", "--depends", "T-1", "--next", "--accept", "it works")
    run(capsys, "annotate", "--dir", d, "T-1", "T-2", "--title", "Do T-1 first", "--note", "T-2 reuses its parser.")
    run(capsys, "annotate", "--dir", d, "--title", "Focus: the parser", "--pin")
    rc, out = run(capsys, "show", "--dir", d, "T-1")
    assert "T-2" in out and "(depends on it)" in out and "Do T-1 first" in out and "T-2 reuses its parser." in out
    rc, out = run(capsys, "next", "--dir", d)
    assert out.startswith("no handoff yet") and "T-2  builds on it" in out
    assert "Focus: the parser" in out and "it works" in out
    rc, out = run(capsys, "notes", "--dir", d)
    assert out.index("Focus: the parser") < out.index("Do T-1 first")    # pinned first


HANDOFF = "## Done this session\n- built the parser\n\n## State\n- verified: tests\n\n## Next\n- T-2\n"


def test_handoff_is_what_next_shows_first(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "one", "--next")
    run(capsys, "new", "--dir", d, "T", "two")
    run(capsys, "annotate", "--dir", d, "--title", "Long-lived focus", "--pin")
    rc, out = run(capsys, "handoff", "--template")
    assert "## Done this session" in out and "## Watch out" in out
    assert T.main(["handoff", "--dir", d, "--note", "just a line"]) == 2          # sections missing
    rc, out = run(capsys, "handoff", "--dir", d, "--note", HANDOFF, "--next", "T-2", "--author", "a model")
    assert rc == 0 and "marked next: T-2" in out
    B = T.Backlog(d)
    assert not B.cards["T-1"].next and B.cards["T-2"].next                      # --next sets exactly these
    rc, out = run(capsys, "next", "--dir", d)
    assert out.startswith("HANDOFF from the last session") and "built the parser" in out
    assert out.index("built the parser") < out.index("T-2  two") and "Long-lived focus" in out
    rc, out = run(capsys, "handoff", "--dir", d, "--note", HANDOFF.replace("parser", "lexer"))
    assert "unpinned the previous handoff: N-2" in out
    B = T.Backlog(d)
    assert not B.notes["N-2"].pinned and B.notes["N-3"].pinned and B.notes["N-1"].pinned   # focus note untouched
    rc, out = run(capsys, "next", "--dir", d)
    assert "built the lexer" in out and "built the parser" not in out
    rc, out = run(capsys, "handoff", "--dir", d, "--last")
    assert "built the lexer" in out
    assert B.check() == []


def test_edit_and_check(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a card")
    assert T.main(["edit", "--dir", d, "T-1", "--priority", "1", "--add", "files=src/x.py", "--next",
                   "--section", "Acceptance criteria", "- passes", "--section", "Description", "new text",
                   "--append-note", "seen"]) == 0
    c = T.Backlog(d).cards["T-1"]
    assert c.priority == 1 and c.files == ["src/x.py"] and c.next and c.section("Acceptance criteria") == "- passes"
    assert c.section("Description") == "new text"
    assert "seen" in c.section("Notes")
    assert T.main(["edit", "--dir", d, "T-1", "--add", "relates=T-9"]) == 2           # no such card
    assert T.main(["edit", "--dir", d, "T-1"]) == 2                                   # nothing to change
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 0
    card = os.path.join(d, "T-1.md")
    with open(card, encoding="utf-8") as f:
        text = f.read().replace('priority = 1', 'priority = 9')
    with open(card, "w", encoding="utf-8") as f:
        f.write(text.replace('kind = "T"', 'kind = "Q"'))
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "priority 9" in out and "kind 'Q'" in out


CARDS = textwrap.dedent('''\
    [defaults]
    kind = "T"
    date = "2026-10-01"

    [[card]]
    key = "use"
    title = "Use the parser"
    depends = ["parser"]                # a card further down the file
    relates = ["T-1"]                   # an existing card

    [[card]]
    key = "parser"
    title = "Write the parser"
    priority = 2
    size = "M"
    description = """Parse it."""
    accept = "it parses"
    files = ["src/p.py"]
    next = true

    [[card]]
    title = "Ask the user"
    kind = "U"
    relates = ["use", "parser"]
    ''')


def test_edit_many_and_every_edit_prints(backlog, capsys, monkeypatch):
    import io
    d = backlog
    for i in range(7):
        run(capsys, "new", "--dir", d, "T", f"card {i}", "--next")
    rc, out = run(capsys, "next", "--dir", d)
    assert "7 cards are marked next" in out and "--no-next" in out
    rc, out = run(capsys, "edit", "--dir", d, "T-2", "T-3", "T-4", "T-5", "T-6", "T-7", "--no-next")
    assert rc == 0 and [ln.split(":")[0] for ln in out.splitlines()] == ["T-2", "T-3", "T-4", "T-5", "T-6", "T-7"]
    rc, out = run(capsys, "next", "--dir", d)
    assert "marked next" not in out and "T-1" in out
    rc, _ = run(capsys, "edit", "--dir", d, "T-1", "T-99", "--no-next")   # one unknown id: nothing written
    assert rc == 2 and T.Backlog(d).cards["T-1"].next
    monkeypatch.setattr("sys.stdin", io.StringIO("from stdin"))
    rc, out = run(capsys, "edit", "--dir", d, "T-1", "T-2", "--append-note", "-")        # stdin read once, for both
    B = T.Backlog(d)
    assert rc == 0 and out.count("notes updated") == 2
    assert all("from stdin" in B.cards[i].section("Notes") for i in ("T-1", "T-2"))
    rc, _ = run(capsys, "edit", "--dir", d, "T-1", "T-2", "--title", "one title")
    assert rc == 2
    # every successful edit prints its line, also chained as agents do (a report of a missing line: not reproduced in a pipe)
    lines = []
    for args in (("edit", "T-3", "--add", "relates=T-4", "--append-note", "x"), ("edit", "T-4", "--priority", "2"),
                 ("done", "T-5"), ("edit", "T-6", "--set", "size=S")):
        rc, out = run(capsys, args[0], "--dir", d, *args[1:])
        assert rc == 0
        lines += out.splitlines()[:1]
    assert [ln.split(" ")[0].rstrip(":") for ln in lines] == ["T-3", "T-4", "T-5", "T-6"]


def test_new_from_file_resolves_keys(backlog, tmp_path, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "existing")
    f = tmp_path / "cards.toml"
    f.write_text(CARDS, encoding="utf-8")
    rc, out = run(capsys, "new", "--dir", d, "--from-file", str(f), "--dry-run")
    assert rc == 0 and "use    -> T-2" in out and "parser -> T-3" in out and "-      -> U-1" in out
    assert "dry run" in out and sorted(T.Backlog(d).cards) == ["T-1"]           # nothing written
    rc, out = run(capsys, "new", "--dir", d, "--from-file", str(f))
    assert rc == 0 and "3 card(s) written" in out
    B = T.Backlog(d)
    use, parser, ask = B.cards["T-2"], B.cards["T-3"], B.cards["U-1"]
    assert use.depends == ["T-3"] and use.relates == ["T-1"] and use.created == "2026-10-01"
    assert parser.priority == 2 and parser.size == "M" and parser.next and parser.files == ["src/p.py"]
    assert parser.section("Description") == "Parse it." and parser.section("Acceptance criteria") == "- it parses"
    assert ask.relates == ["T-2", "T-3"] and ask.priority == 3
    assert B.check() == []
    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-3")                     # T-2 is blocked by T-3; U is a person's


def test_new_from_stdin(backlog, monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO('[[card]]\nkey = "a"\nkind = "T"\ntitle = "From stdin"\n'))
    rc, out = run(capsys, "new", "--dir", backlog, "--from-file", "-")
    assert rc == 0 and "a -> T-1" in out and T.Backlog(backlog).cards["T-1"].title == "From stdin"


@pytest.mark.parametrize("text, says", [
    ('[[card]]\nkey = "a"\nkind = "T"\ntitle = "x"\ndepends = ["b"]\n'
     '[[card]]\nkey = "b"\nkind = "T"\ntitle = "y"\ndepends = ["a"]\n', "cycle: a -> b -> a"),
    ('[[card]]\nkind = "T"\ntitle = "x"\ndepends = ["nowhere"]\n', "'nowhere', which is neither"),
    ('[[card]]\nkind = "T"\ntitle = "x"\ncolour = "red"\n', "unknown key 'colour'"),
    ('[[card]]\nkind = "Q"\ntitle = "x"\n', "kind 'Q' is not in"),
    ('[[card]]\ntitle = "x"\n', "no kind"),
    ('[[card]]\nkind = "T"\n', "no title"),
    ('[[card]]\nkind = "T"\ntitle = "x"\npriority = 9\n', "priority 9"),
    ('[[card]]\nkey = "T-7"\nkind = "T"\ntitle = "x"\n', "looks like a card id"),
    ('[[card]]\nkey = "a"\nkind = "T"\ntitle = "x"\n[[card]]\nkey = "a"\nkind = "T"\ntitle = "y"\n', "key 'a' is also"),
    ('[[card]]\nkind = "T"\ntitle = "x"\nnext = "yes"\n', "next must be true or false"),
    ('[[card]]\nkind = "T"\ntitle = "x"\ndate = "21/10/2026"\n', "not YYYY-MM-DD"),
    ('cards = 1\n', "unknown top-level key 'cards'"),
    ('[[card]\n', "not valid TOML"),
])
def test_new_from_file_writes_nothing_on_a_problem(backlog, tmp_path, capsys, text, says):
    f = tmp_path / "bad.toml"
    f.write_text(text + '[[card]]\nkey = "fine"\nkind = "T"\ntitle = "a sound card"\n', encoding="utf-8")
    assert T.main(["new", "--dir", backlog, "--from-file", str(f)]) == 2
    assert says in capsys.readouterr().err
    assert T.Backlog(backlog).cards == {}


def test_new_from_file_takes_no_card_options(backlog, tmp_path, capsys):
    f = tmp_path / "c.toml"
    f.write_text('[[card]]\nkind = "T"\ntitle = "x"\n', encoding="utf-8")
    assert T.main(["new", "--dir", backlog, "--from-file", str(f), "--priority", "1"]) == 2
    assert T.main(["new", "--dir", backlog, "T", "x", "--from-file", str(f)]) == 2
    assert T.main(["new", "--dir", backlog, "T"]) == 2                          # no title
    assert "--priority" in capsys.readouterr().err


def test_list_filters(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "parser work", "--files", "src/parse.py")
    run(capsys, "new", "--dir", d, "T", "docs work", "--priority", "5")
    run(capsys, "done", "--dir", d, "T-2")
    rc, out = run(capsys, "list", "--dir", d)
    assert "T-1" in out and "T-2" not in out
    rc, out = run(capsys, "list", "--dir", d, "--all")
    assert "T-2" in out
    rc, out = run(capsys, "list", "--dir", d, "--file", "*.py")
    assert "T-1" in out
    rc, out = run(capsys, "list", "--dir", d, "--grep", "DOCS", "--all")
    assert "T-2" in out and "T-1" not in out


def test_finding_the_backlog(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    (repo / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(repo / "src" / "deep")
    assert T.main(["list"]) == 2                                           # no backlog at or above here
    assert "give --dir, or make one (`agenda init`)" in capsys.readouterr().err
    assert T.main(["init", "--dir", str(repo / "todo"), "--kind", "T=engineering"]) == 0
    assert T.main(["new", "T", "found from a subfolder"]) == 0             # walking up to todo/todo.toml
    assert os.path.isfile(repo / "todo" / "T-1.md")
    monkeypatch.chdir(tmp_path)
    assert T.main(["list"]) == 2
    monkeypatch.setenv("AGENDA_BACKLOG", str(repo / "todo"))               # the environment names it
    rc, out = run(capsys, "list")
    assert "found from a subfolder" in out
    other = tmp_path / "other" / "todo"
    assert T.main(["init", "--dir", str(other), "--kind", "T=engineering"]) == 0   # --dir wins over the environment
    assert "found from a subfolder" not in run(capsys, "list", "--dir", str(other))[1]


def test_a_host_finds_backlogs_its_own_way(tmp_path, monkeypatch, capsys):
    """A host's configuration file names the backlog on the walk up (before todo/todo.toml), and its own option names
    one from anywhere; its exceptions are usage errors."""
    class Refused(Exception):
        pass

    class H(T.Host):
        prog, name, errors, named = "host cards", "cards", (Refused,), None

        def backlog_in(self, folder):
            if os.path.isfile(os.path.join(folder, "host.cfg")):
                return os.path.join(folder, "tasks")

        def named_backlog(self):
            if self.named == "bad":
                raise Refused("no such project")
            return self.named
    h = H()
    monkeypatch.setattr(T, "HOST", h)
    proj = tmp_path / "proj"
    (proj / "sub").mkdir(parents=True)
    (proj / "host.cfg").write_text("", encoding="utf-8")
    monkeypatch.chdir(proj / "sub")
    assert T.main(["list"]) == 2                                           # the project has no backlog yet
    assert "`host cards init` makes one" in capsys.readouterr().err
    assert T.main(["init", "--kind", "T=engineering"]) == 0
    assert os.path.isfile(proj / "tasks" / "todo.toml")
    assert T.main(["new", "T", "in the host's folder"]) == 0
    monkeypatch.chdir(tmp_path)
    assert T.main(["list"]) == 2
    h.named = str(proj / "tasks")
    assert "in the host's folder" in run(capsys, "list")[1]
    h.named = "bad"
    assert T.main(["list"]) == 2 and "host cards: no such project" in capsys.readouterr().err
    assert "`cards handoff` writes one" in run(capsys, "next", "--dir", str(proj / "tasks"))[1]   # hints use the host's name


OLD = textwrap.dedent("""\
    # A backlog

    Every task.

    ## Status (2026-02-01)

    Next: do T-2.

    ## Quick index

    | ID | Title |
    |---|---|
    | ~~T-1~~ | ~~Old~~ |

    ## T: engineering and verification

    ### T-1 An old task (2026-01-05)
    - **Size:** S. **Depends on:** nothing; T-2 would help.
    - **What:** fix the `src/a.py` parser.
    - **Start here:** `src/a.py`.
    - **Done when:** it parses
      every file.

    ### T-2 A new task (asked 2026-02-01)
    - **Size:** M. **Depends on:** T-1.
    - **What:** use it.

    ## U: needs the user

    ### U-1 Decide something
    - **What:** the user's call.
    """)


def test_import_keeps_text_and_structure(backlog, tmp_path, capsys):
    src = tmp_path / "TODO.md"
    src.write_text(OLD, encoding="utf-8")
    with open(os.path.join(backlog, "todo.toml"), "a", encoding="utf8") as config:
        config.write('\n[vocabulary.retired]\nterms = ["red ink", {text="ink", match="prefix"}]\n')
    before = T.Backlog(backlog).vocabularies
    rc, out = run(capsys, "import", "--dir", backlog, str(src), "--date", "2026-01-01")
    assert rc == 0
    B = T.Backlog(backlog)
    assert B.vocabularies == before
    t1, t2, u1 = B.cards["T-1"], B.cards["T-2"], B.cards["U-1"]
    assert t1.status == "done" and t1.title == "An old task" and t1.created == "2026-01-05"
    assert t1.depends == [] and "T-2" in t1.relates                 # "nothing; T-2 would help" is not a dependency
    assert t1.section("Acceptance criteria") == "it parses\nevery file." and t1.files == ["src/a.py"]
    assert "fix the `src/a.py` parser" in t1.section("Description") and t1.size == "S"
    assert t2.depends == ["T-1"] and t2.created == "2026-02-01" and t2.size == "M"
    assert not B.agent_kind("U") and u1.open
    pinned = [n for n in B.notes.values() if n.pinned]
    assert len(pinned) == 1 and "do T-2" in pinned[0].body
    assert B.check() == []
    assert T.main(["import", "--dir", backlog, str(src)]) == 2       # the cards exist now
    assert T.main(["import", "--dir", backlog, str(src), "--replace"]) == 0


@pytest.fixture
def shown(backlog, capsys):
    """A backlog to print: an urgent card marked next with a long title, one blocked on it, one done, an annotation."""
    d = backlog
    run(capsys, "new", "--dir", d, "T", "urgent " + "and long " * 14, "--priority", "1", "--next")
    run(capsys, "new", "--dir", d, "T", "waits | on T-1", "--depends", "T-1", "--size", "S")
    run(capsys, "new", "--dir", d, "T", "finished")
    run(capsys, "done", "--dir", d, "T-3")
    run(capsys, "annotate", "--dir", d, "T-1", "--title", "Start here", "--note", "## Why\n\nIt is urgent.", "--pin")
    return d


VIEWS = [("list", "--all"), ("next",), ("next", "--show"), ("show", "T-1", "T-2", "N-1"), ("notes",),
         ("notes", "--full"), ("pick",), ("pick", "-n", "3")]


def test_color_only_when_asked_or_on_a_terminal(shown, capsys, monkeypatch):
    """auto is plain when captured (a pipe, an agent), and so is NO_COLOR; never and auto print the same bytes;
    always paints, and only the escapes differ."""
    import re
    monkeypatch.delenv("NO_COLOR", raising=False)
    def words(text):       # the text without escapes, separator lines and the rules drawn around headings
        lines = re.sub(r"\x1b\[[0-9;]*m", "", text).split("\n")
        lines = [re.sub(r"^(#+) [═─]{3} (.*?) [═─]+$", r"\1 \2", ln) for ln in lines]
        lines = ["Acceptance criteria:" if ln == "## Acceptance criteria" else ln for ln in lines]   # --brief
        return [ln for ln in lines if not (ln.strip() and set(ln.strip()) <= T.RULES)]
    for view in VIEWS:
        _, plain = run(capsys, *view, "--dir", shown)
        assert "\x1b[" not in plain and "─" not in plain, view
        assert run(capsys, *view, "--dir", shown, "--color", "never")[1] == plain, view
        _, painted = run(capsys, *view, "--dir", shown, "--color", "always")
        assert "\x1b[" in painted and words(painted) == words(plain), view
    assert T.color_wanted("auto", type("Tty", (), {"isatty": lambda self: True})())
    monkeypatch.setenv("NO_COLOR", "1")
    assert not T.color_wanted("auto", type("Tty", (), {"isatty": lambda self: True})())
    assert T.color_wanted("always") and not T.color_wanted("never")
    monkeypatch.setenv("AGENDA_COLOR", "always")
    assert "\x1b[" in run(capsys, "list", "--dir", shown)[1]                   # the machine default
    assert "\x1b[" not in run(capsys, "list", "--dir", shown, "--color", "never")[1]
    assert "\x1b[" not in run(capsys, "list", "--dir", shown, "--format", "json")[1]   # json and markdown: never
    monkeypatch.setenv("AGENDA_COLOR", "sometimes")
    with pytest.raises(SystemExit):
        T.main(["list", "--dir", shown])


def test_what_colour_picks_out(backlog, capsys, monkeypatch):
    """In colour: `code` orange, fenced blocks white, dates underlined, **bold**, the backlog's ids cyan (not any
    WORD-1 such as UTF-8), and headings drawn `## ═══ Title ═══...` across the text width (no rule lines)."""
    d = backlog
    run(capsys, "new", "--dir", d, "T", "first")
    body = ("Run `todo next` on 2026-10-21; **only** after T-1, never UTF-8.\n\n```\n`not code` 2026-01-01\n```")
    run(capsys, "new", "--dir", d, "T", "second, see `T-1`", "--description", body, "--accept", "it works")
    monkeypatch.setenv("COLUMNS", "50")
    _, out = run(capsys, "show", "T-2", "--dir", d, "--color", "always")
    esc = "\x1b["
    assert f"{esc}38;5;208m`todo next`{esc}0m" in out                     # inline code: orange
    assert f"{esc}4m2026-10-21{esc}0m" in out                              # a date: underlined
    assert f"{esc}1monly{esc}0m" in out                                    # **bold**
    assert f"{esc}36mT-1{esc}0m" in out and f"{esc}36mUTF-8" not in out    # a real id only
    assert f"{esc}97m`not code` 2026-01-01{esc}0m" in out                  # inside a fence: white, nothing else
    assert f"{esc}97m```{esc}0m" in out
    import re
    plain = [re.sub(r"\x1b\[[0-9;]*m", "", ln) for ln in out.split("\n")]
    heads = [ln for ln in plain if ln.startswith("## ")]
    assert heads[0] == "## ═══ Description " + "═" * (50 - len("## ═══ Description ")) and all(len(h) == 50 for h in heads)
    assert [h.split()[2] for h in heads] == ["Description", "Acceptance", "Notes"]
    assert not any(ln.strip() and set(ln.strip()) <= T.RULES for ln in plain)   # no bare rule lines
    monkeypatch.setenv("COLUMNS", "300")
    out = run(capsys, "show", "T-2", "--dir", d, "--color", "always")[1]
    assert max(len(re.sub(r"\x1b\[[0-9;]*m", "", ln)) for ln in out.split("\n") if "═" in ln) == T.WIDTH
    assert f"{esc}1msecond, see {esc}0m{esc}38;5;208m`T-1`{esc}0m" in out  # the title stays bold around the code


def test_formats(shown, capsys, monkeypatch):
    import json
    _, table = run(capsys, "list", "--dir", shown)
    _, wide = run(capsys, "list", "--dir", shown, "--format", "wide")
    assert "..." in table and "..." not in wide and "and long " * 14 in wide
    _, md = run(capsys, "list", "--dir", shown, "--all", "--format", "markdown")
    rows = md.splitlines()
    assert rows[0] == "| id | marks | P | created | size | title |" and len(rows) == 5
    assert any(r.startswith("| T-1 | `*` | P1 |") for r in rows) and r"waits \| on T-1" in md
    assert any(r.startswith("| T-2 | `b` |") for r in rows) and any(r.startswith("| T-3 | `x` |") for r in rows)
    cards = json.loads(run(capsys, "list", "--dir", shown, "--all", "--format", "json")[1])
    t2 = next(c for c in cards if c["id"] == "T-2")
    assert t2["depends"] == ["T-1"] and t2["blocked_by"] == ["T-1"] and t2["size"] == "S" and "## Description" in t2["body"]
    nxt = json.loads(run(capsys, "next", "--dir", shown, "--format", "json")[1])
    assert [c["id"] for c in nxt["next"]] == ["T-1"] and nxt["handoff"] is None
    assert [n["id"] for n in nxt["annotations"]] == []                       # N-1 names T-1, shown with it
    picked = json.loads(run(capsys, "pick", "--dir", shown, "-n", "2", "--format", "json")[1])
    assert [c["id"] for c in picked] == ["T-1"]                              # T-2 is blocked, T-3 done
    shown_md = run(capsys, "show", "T-1", "N-1", "--dir", shown, "--format", "markdown")[1]
    assert shown_md.startswith("### T-1: urgent") and "#### Description" in shown_md and "### N-1: Start here" in shown_md
    assert "#### Why" in shown_md                                             # its own headings nested under it
    notes = json.loads(run(capsys, "notes", "--dir", shown, "--format", "json")[1])
    assert notes[0]["id"] == "N-1" and notes[0]["pinned"] is True and notes[0]["cards"] == ["T-1"]
    monkeypatch.setenv("AGENDA_FORMAT", "markdown")
    assert run(capsys, "notes", "--dir", shown)[1].startswith("| id | pinned |")


def test_done_says_where_next_starts_after_the_last_marked_card(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "marked", "--next")
    run(capsys, "new", "--dir", d, "T", "also marked", "--next")
    run(capsys, "new", "--dir", d, "T", "unmarked")
    run(capsys, "new", "--dir", d, "T", "unmarked too")
    assert "marked next" not in run(capsys, "done", "--dir", d, "T-1")[1]      # T-2 is still marked
    assert "marked next" not in run(capsys, "done", "--dir", d, "T-3")[1]      # T-3 was not marked
    out = run(capsys, "done", "--dir", d, "T-2")[1]
    assert "T-2 was the last card marked next" in out and "the most urgent card, T-4" in out
    assert "warning" not in out
    out = run(capsys, "done", "--dir", d, "T-4")[1]                            # not marked: nothing to say
    assert "marked next" not in out


def test_next_starts_from_the_most_urgent_card_when_none_is_marked(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "later", "--priority", "4")
    run(capsys, "new", "--dir", d, "T", "urgent", "--priority", "1")
    rc, out = run(capsys, "next", "--dir", d)
    assert rc == 0 and "no card is marked next, so the most urgent one" in out
    assert "T-2  urgent" in out and "T-1  later" not in out
    out = json.loads(run(capsys, "next", "--dir", d, "--format", "json")[1])
    assert out["next"] == [] and out["suggested"]["id"] == "T-2"
    assert "most urgent one" in run(capsys, "next", "--dir", d, "--format", "markdown")[1]
    run(capsys, "edit", "--dir", d, "T-1", "--next")                           # a mark wins over urgency
    out = run(capsys, "next", "--dir", d)[1]
    assert "T-1  later" in out and "most urgent" not in out
    run(capsys, "done", "--dir", d, "T-1")
    run(capsys, "done", "--dir", d, "T-2")
    assert "no open card is free to pick" in run(capsys, "next", "--dir", d)[1]


def test_edit_note_is_append_note(backlog, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a card")
    assert run(capsys, "edit", "--dir", d, "T-1", "--note", "seen by --note")[0] == 0
    assert "seen by --note" in run(capsys, "show", "--dir", d, "T-1")[1]


class KeyHost(T.Host):
    """A host whose projects are the folders of one root, each named by a key; it has documents of its own."""
    keys = {"src": "source", "dst": "dest", "art": "art"}
    brief_skip = ("<!-- host:",)
    docs_cmd = re.compile(r"host docs [a-z]+(?: \d+)?")
    read_hint = "Read the sections named: `host docs TOPIC` lists them."
    skip_dirs = T.Host.skip_dirs | {"scratch"}

    def __init__(self, root):
        self.root = root

    def owner(self, root):
        for key, name in self.keys.items():
            if os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.join(self.root, name, "todo")):
                return key, os.path.join(self.root, name)

    def move_target(self, to):
        if to in self.keys:
            print(f"move: --to {to}: a project's backlog", file=sys.stderr)
            return os.path.join(self.root, self.keys[to], "todo")

    def show_cmd(self, key, root, ident):
        return f"host --key {key} show {ident}" if key else super().show_cmd(key, root, ident)

    def doc_ref(self, name, section):
        if name == "CONFIG.md":
            return "host docs config" + (f" {section}" if section else "")


def _project(folder, kinds=("T=engineering",)):
    d = os.path.join(folder, "todo")
    assert T.main(["init", "--dir", d, *[x for k in kinds for x in ("--kind", k)]]) == 0
    return d


@pytest.fixture
def two(tmp_path, monkeypatch, capsys):
    """Projects src and dst of a KeyHost. src: T-1 done; T-2 (depends T-1, relates T-3); T-3 (its text names T-2, T-1, N-1 and dst's
    own dst:T-1); T-4 relates T-3 and stays; N-1 over T-2 T-3 (pinned), N-2 over T-3 T-4, a handoff over T-3.
    dst: T-1 and T-2 of its own, and N-1."""
    root = tmp_path / "projects"
    monkeypatch.setattr(T, "HOST", KeyHost(str(root)))
    s, d = _project(str(root / "source")), _project(str(root / "dest"))
    for argv in (["new", "T", "base"], ["done", "T-1"],
                 ["new", "T", "use it", "--depends", "T-1", "--next"],
                 ["new", "T", "the main one", "--description", "After T-2; T-1 is done; see N-1 and dst:T-1. UTF-8."],
                 ["new", "T", "stays", "--relates", "T-3"],
                 ["edit", "T-2", "--add", "relates=T-3"],
                 ["annotate", "T-2", "T-3", "--title", "How they fit", "--note", "T-2 before T-3.", "--pin"],
                 ["annotate", "T-3", "T-4", "--title", "Mixed", "--note", "T-4 waits on T-3."],
                 ["handoff", "T-3", "--note", HANDOFF, "--force"]):
        assert T.main(argv[:1] + ["--dir", s] + argv[1:]) == 0, argv
    for argv in (["new", "T", "theirs"], ["new", "T", "theirs too"], ["annotate", "--title", "Their note"]):
        assert T.main(argv[:1] + ["--dir", d] + argv[1:]) == 0, argv
    capsys.readouterr()
    return s, d


def test_move_renumbers_waiting_exceptions_and_removes_cut_links(two, capsys):
    s, d = two
    assert T.main(["edit", "--dir", s, "T-2", "--add", "accept_waiting=T-1"]) == 0
    assert T.main(["edit", "--dir", s, "T-3", "--add", "depends=T-2", "--add", "accept_waiting=T-2"]) == 0
    assert T.main(["move", "--dir", s, "T-2", "T-3", "--to", "dst", "--renumber"]) == 0
    dest = T.Backlog(d)
    assert not dest.check()
    assert dest.cards["T-3"].accept_waiting == dest.cards["T-3"].depends == []
    assert dest.cards["T-4"].accept_waiting == dest.cards["T-4"].depends == ["T-3"]


def test_move_carries_cards_links_and_annotations(two, capsys):
    s, d = two
    rc, out = run(capsys, "move", "--dir", s, "T-3", "T-2", "--to", "dst", "--date", "2026-10-22", "--renumber")
    assert rc == 0, out
    assert "T-2     -> T-3" in out and "T-3     -> T-4" in out                 # id order, next free ids in dst
    assert "N-1     -> N-2" in out and "N-2     -> N-3" in out and "handoffs stay where they were written: N-3" in out
    S, D = T.Backlog(s), T.Backlog(d)
    assert S.check() == [] and D.check() == []
    use, main = D.cards["T-3"], D.cards["T-4"]
    assert use.depends == [] and use.relates == ["T-4"] and use.next              # T-1 stayed: the link became a note
    assert "Moved from src:T-2 on 2026-10-22" in use.section("Notes") and "depends src:T-1" in use.section("Notes")
    assert "After T-3; src:T-1 is done; see N-2 and T-1. UTF-8." in main.section("Description")   # ids rewritten
    assert D.cards["T-1"].title == "theirs"
    for old, new in (("T-2", "T-3"), ("T-3", "T-4")):
        stub = S.cards[old]
        assert stub.status == "moved" and stub.done == "2026-10-22" and not stub.next
        assert f"dst:{new}" in stub.body and f"host --key dst show {new}" in stub.body
    stays = S.cards["T-4"]
    assert stays.relates == [] and "relates dst:T-4 (was T-3)" in stays.section("Notes")
    n2, n3 = D.notes["N-2"], D.notes["N-3"]
    assert n2.cards == ["T-3", "T-4"] and n2.pinned and n2.body.startswith("T-3 before T-4.")
    assert n3.cards == ["T-4"] and "names cards that stayed there: src:T-4" in n3.body
    assert not S.notes["N-1"].pinned and "Copied to dst:N-2" in S.notes["N-1"].body   # kept there, as history
    assert S.notes["N-2"].cards == ["T-3", "T-4"] and S.notes["N-3"].pinned          # mixed and handoff stay
    assert set(D.notes) == {"N-1", "N-2", "N-3"}
    _, listed = run(capsys, "list", "--dir", s, "--all")
    assert "T-3    >  P3" in listed and "> moved" in listed
    assert "> moved" not in run(capsys, "list", "--dir", s)[1]                      # the legend only when shown
    assert "warning: no card in src is marked next" in out                           # T-2 was src's only next card
    assert T.main(["move", "--dir", s, "T-3", "--to", "dst"]) == 2                   # already moved
    assert "already moved" in capsys.readouterr().err


def test_move_keeps_ids_that_are_free(two, capsys):
    """By default a card keeps its id where nobody has it (old references in commits and docs stay true); only a
    clash gets a new one, numbered above every id taken or kept."""
    s, d = two
    rc, out = run(capsys, "move", "--dir", s, "T-2", "T-3", "--to", "dst")
    assert rc == 0 and "T-2     -> T-4" in out and "T-3     -> T-3" in out     # dst has T-1, T-2
    assert "N-1     -> N-3" in out and "N-2     -> N-2" in out                  # dst has N-1
    D = T.Backlog(d)
    assert D.cards["T-4"].relates == ["T-3"] and D.cards["T-3"].title == "the main one"
    assert "After T-4;" in D.cards["T-3"].section("Description") and D.check() == [] and T.Backlog(s).check() == []


def test_move_checks_everything_first(two, tmp_path, capsys):
    s, d = two
    before = {p: open(os.path.join(s, p), encoding="utf-8").read() for p in os.listdir(s) if p.endswith(".md")}
    rc, out = run(capsys, "move", "--dir", s, "T-3", "--to", "dst", "--dry-run")
    assert rc == 0 and "dry run: nothing written" in out and sorted(T.Backlog(d).cards) == ["T-1", "T-2"]
    for argv, says in ((["T-3", "--to", "src"], "is the backlog the cards are in"),
                       (["N-1", "--to", "dst"], "annotations move with the cards"),
                       (["T-9", "--to", "dst"], "no card T-9"),
                       (["T-3", "--to", "nosuch"], "--to nosuch: no backlog there (no todo.toml)")):
        assert T.main(["move", "--dir", s, *argv]) == 2, argv
        assert says in capsys.readouterr().err, argv
    other = _project(str(tmp_path / "projects" / "art"), kinds=("A=art",))
    assert T.main(["move", "--dir", s, "T-3", "--to", "art"]) == 2
    err = capsys.readouterr().err
    assert f'agenda init --dir "{other}" --kind T="engineering"' in err              # how to add the kind
    assert T.Backlog(other).cards == {}
    after = {p: open(os.path.join(s, p), encoding="utf-8").read() for p in os.listdir(s) if p.endswith(".md")}
    assert after == before                                                           # nothing written on any problem


def test_move_by_path_and_without_keys(two, tmp_path, monkeypatch, capsys):
    s, d = two
    plain = str(tmp_path / "elsewhere" / "todo")                     # a backlog no key names: refs give its folder
    assert T.main(["init", "--dir", plain, "--kind", "T=engineering"]) == 0
    assert T.main(["move", "--dir", s, "T-2", "--to", plain]) == 0
    assert f"T-2 in {os.path.abspath(plain)}" in T.Backlog(s).cards["T-2"].body
    assert f'agenda show T-2 --dir "{os.path.abspath(plain)}"' in T.Backlog(s).cards["T-2"].body
    assert "src:T-2" in T.Backlog(plain).cards["T-2"].section("Notes")
    monkeypatch.setattr(T, "HOST", T.Host())                         # standalone: no keys at all, only folders
    assert T.main(["move", "--dir", s, "T-4", "--to", "dst"]) == 2
    assert "--to dst: no backlog there" in capsys.readouterr().err
    assert T.main(["move", "--dir", s, "T-4", "--to", d]) == 0
    assert f"T-4 in {os.path.abspath(s)}" in T.Backlog(d).cards["T-4"].section("Notes")
    assert T.Backlog(s).check() == [] and T.Backlog(plain).check() == [] and T.Backlog(d).check() == []


BRIEF = """<!-- host:note Managed in part by the host. -->
# Src: brief for agents

Hand this file to every agent you start.

<!-- host:begin brief -->
## Paths

- The project: here.

## Your final report

- the files you changed.
<!-- host:end brief -->

## This project

Call x_api, never re-implement it.
"""


def test_brief_is_the_prompt_for_an_agent(two, capsys):
    """The write set, what to read (the host's documents as it names them, the project's documents found by name,
    the card's files, each once), the card with its headings nested and without the handoff, then the agent brief."""
    s, d = two
    mod = os.path.dirname(s)
    os.makedirs(os.path.join(mod, "tools", "design"))
    with open(os.path.join(mod, "tools", "AGENT_BRIEF.md"), "w", encoding="utf-8") as f:
        f.write(BRIEF)
    open(os.path.join(mod, "tools", "design", "PLAN.md"), "w").close()
    assert T.main(["edit", "--dir", s, "T-3", "--section", "Description",
                   "Build it per PLAN.md 4.2, CONFIG.md 9 and NOWHERE.md; see `tools/design/` too.",
                   "--add", "files=tools/design/PLAN.md"]) == 0
    capsys.readouterr()
    rc, out = run(capsys, "brief", "--dir", s, "T-3", "--writes", "events/x_a/", "common/x.txt", "--read",
                  "host docs kb 3")
    assert rc == 0
    assert out.startswith("# Task: T-3 the main one") and "one card of src's backlog" in out
    assert "- `events/x_a/`\n- `common/x.txt`" in out
    read = out.split("## Read first")[1].split("## The card")[0]
    assert read.index("`host docs kb 3`") < read.index("`tools/design/PLAN.md` section 4.2")
    assert "`host docs config 9`" in read and "`tools/design/`" in read and "`host docs TOPIC` lists them" in read
    assert "`NOWHERE.md` (the card names it; not found under" in read
    assert read.count("PLAN.md") == 1                                     # the card's files: already listed
    card = out.split("## The card")[1].split("## The agent brief")[0]
    assert "### Description" in card and "\n## " not in card               # nested under the prompt's heading
    assert "How they fit" in card and "built the parser" not in card      # annotations yes, the handoff no
    brief = out.split("## The agent brief (tools/AGENT_BRIEF.md)")[1]
    assert brief.lstrip().startswith("### Paths") and "### This project" in brief and "Call x_api" in brief
    assert "Hand this file" not in brief and "host:" not in brief         # the coordinator's opening, the markers
    assert T.main(["brief", "--dir", d, "T-1"]) == 0                      # no brief there, no --writes
    out = capsys.readouterr()
    assert "No agent brief was found" in out.out and "None given yet" in out.out and "nothing recorded" in out.err


def test_brief_warns_when_write_sets_overlap(two, capsys):
    s, _ = two
    def brief(card, *writes):
        T.main(["brief", "--dir", s, card, "--writes", *writes])
        return capsys.readouterr().err
    assert "warning" not in brief("T-3", "events/x_a/")
    err = brief("T-4", "events/x_a/one.txt", "common/x.txt")
    assert "events/x_a/one.txt overlaps events/x_a/, in the write set briefed for T-3" in err
    assert "warning" not in brief("T-4", "common/x.txt")                 # T-4 briefed again: replaced, disjoint
    assert "warning" not in brief("T-3", "events/x_a/")                  # its own earlier brief does not count
    T.main(["done", "--dir", s, "T-3"])
    assert "warning" not in brief("T-2", "events/x_a/*.txt")             # T-3 is closed: its agent is done
    assert "warning" in brief("T-4", "events/x_a/two.txt")               # a glob overlaps too
    assert T.paths_overlap("a/b", "a/b/") and not T.paths_overlap("a/bc", "a/b")


def test_show_points_to_a_handoff_instead_of_repeating_it(backlog, capsys):
    # a handoff names every card of its session; shown in full under each card it repeated per card
    d = backlog
    run(capsys, "new", "--dir", d, "T", "one")
    run(capsys, "new", "--dir", d, "T", "two")
    run(capsys, "annotate", "--dir", d, "T-1", "--title", "How they meet", "--note", "T-1 feeds T-2.")
    run(capsys, "handoff", "--dir", d, "--note", HANDOFF, "--next", "T-1", "T-2")
    rc, out = run(capsys, "show", "--dir", d, "T-1", "T-2")
    assert rc == 0 and "built the parser" not in out                        # the handoff's text: not repeated
    assert out.count("handoff: N-2") == 2 and "`agenda show N-2` prints it" in out
    assert "T-1 feeds T-2." in out                                          # other annotations still in full
    rc, out = run(capsys, "show", "--dir", d, "N-2")
    assert "built the parser" in out                                        # the pointer's command prints it


def _stdin(monkeypatch, data):
    """stdin holding these bytes behind a reader in a legacy code page, as a Windows console gives it."""
    import io
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="cp1252"))


MUTA = "mut\u02bfa"                              # U+02BF: two bytes in UTF-8, mojibake in cp1252


def test_a_dash_reads_stdin_as_utf8_everywhere(backlog, monkeypatch, capsys):
    """Every TEXT option takes `-`: stdin's bytes as UTF-8 whatever the reader's code page, a byte-order mark and
    CRLF line ends dropped (the three reports: mojibake, a literal dash from new --description, PowerShell's mark)."""
    d = backlog
    piped = b"\xef\xbb\xbf" * 2 + f"{MUTA} one\r\ntwo\r\n".encode()      # Windows PowerShell 5.1 can send two marks
    want = f"{MUTA} one\ntwo"
    _stdin(monkeypatch, piped)
    assert T.main(["new", "--dir", d, "T", "a card", "--description", "-", "--note", "-"]) == 0   # read once, for both
    c = T.Backlog(d).cards["T-1"]
    assert c.section("Description") == want and c.section("Notes") == want
    for argv in (["edit", "T-1", "--section", "Plan", "-"], ["edit", "T-1", "--append-note", "-"],
                 ["done", "T-1", "--note", "-"], ["annotate", "T-1", "--title", "t", "--note", "-"],
                 ["handoff", "--force", "--note", "-"]):
        _stdin(monkeypatch, piped)
        assert T.main(argv[:1] + ["--dir", d] + argv[1:]) == 0, argv
    B = T.Backlog(d)
    c = B.cards["T-1"]
    assert c.section("Plan") == want and c.section("Notes").count(want) == 3 and f"Done {T.today()}: {want}" in c.body
    assert B.notes["N-1"].body == want and B.notes["N-2"].body == want
    assert "\ufeff" not in open(c.path, encoding="utf-8").read() and "\r" not in open(c.path, newline="").read()
    _stdin(monkeypatch, b"\xef\xbb\xbf" + f'[[card]]\r\nkind = "T"\r\ntitle = "{MUTA}"\r\n'.encode())
    assert T.main(["new", "--dir", d, "--from-file", "-"]) == 0
    assert T.Backlog(d).cards["T-2"].title == MUTA
    _stdin(monkeypatch, b"caf\xe9")                                              # not UTF-8: said, nothing written
    assert T.main(["edit", "--dir", d, "T-2", "--append-note", "-"]) == 2
    assert "stdin: not UTF-8" in capsys.readouterr().err and T.Backlog(d).cards["T-2"].section("Notes") == ""


def test_a_file_path_is_read_where_a_dash_is(backlog, tmp_path, capsys):
    d = backlog
    f = tmp_path / "plan.md"
    f.write_bytes(b"\xef\xbb\xbf" + f"## Plan\r\n\r\n{MUTA}\r\n".encode())
    assert T.main(["new", "--dir", d, "T", "a card", "--description", str(f)]) == 0
    assert f"--description: the text is read from the file {f}" in capsys.readouterr().err   # never silent
    assert T.main(["edit", "--dir", d, "T-1", "--section", "Notes", str(f), "--append-note", str(f)]) == 0
    assert T.main(["annotate", "--dir", d, "--title", "t", "--note", str(f)]) == 0
    B = T.Backlog(d)
    assert B.cards["T-1"].section("Description") == "" and f"## Plan\n\n{MUTA}" in B.cards["T-1"].body
    assert B.notes["N-1"].body == f"## Plan\n\n{MUTA}"
    capsys.readouterr()
    assert T.main(["edit", "--dir", d, "T-1", "--append-note", "plan.md is where it lives"]) == 0   # text stays text
    assert T.main(["edit", "--dir", d, "T-1", "--append-note", str(tmp_path / "nowhere.md")]) == 0  # no such file: text
    assert "read from the file" not in capsys.readouterr().err
    assert "nowhere.md" in T.Backlog(d).cards["T-1"].section("Notes")


def test_a_real_pipe_keeps_utf8(backlog):
    """The same through a process's real stdin, where the console's code page would apply."""
    import subprocess
    r = subprocess.run([sys.executable, "-m", "agenda", "new", "--dir", backlog, "T", "piped", "--description", "-"],
                       input=b"\xef\xbb\xbf" + MUTA.encode(), capture_output=True,
                       env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert r.returncode == 0, r.stderr
    assert T.Backlog(backlog).cards["T-1"].section("Description") == MUTA


def test_the_agent_brief_is_where_the_backlog_says(backlog, tmp_path, capsys):
    """todo.toml's [brief] file names the agent brief (default tools/AGENT_BRIEF.md); `init --kind` keeps it."""
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a card")
    os.makedirs(tmp_path / "tools")
    os.makedirs(tmp_path / "docs")
    (tmp_path / "tools" / "AGENT_BRIEF.md").write_text("# Brief\n\n## Rules of the default\n\n- one\n", encoding="utf-8")
    (tmp_path / "docs" / "AGENTS.md").write_text("# Brief\n\n## Rules of ours\n\n- two\n", encoding="utf-8")
    out = run(capsys, "brief", "--dir", d, "T-1")[1]
    assert "## The agent brief (tools/AGENT_BRIEF.md)" in out and "### Rules of the default" in out
    with open(os.path.join(d, "todo.toml"), "a", encoding="utf-8") as f:
        f.write('\n[brief]\nfile = "docs/AGENTS.md"\n')
    out = run(capsys, "brief", "--dir", d, "T-1")[1]
    assert "## The agent brief (docs/AGENTS.md)" in out and "### Rules of ours" in out and "of the default" not in out
    assert T.main(["init", "--dir", d, "--kind", "Q=questions"]) == 0            # rewrites todo.toml
    assert T.Backlog(d).brief_file == "docs/AGENTS.md" and "Q" in T.Backlog(d).kinds
    os.remove(tmp_path / "docs" / "AGENTS.md")
    assert "No agent brief was found" in run(capsys, "brief", "--dir", d, "T-1")[1]   # named but missing: said
    with open(os.path.join(d, "todo.toml"), encoding="utf-8") as f:
        text = f.read().replace('file = "docs/AGENTS.md"', "file = 3")
    with open(os.path.join(d, "todo.toml"), "w", encoding="utf-8") as f:
        f.write(text)
    assert T.main(["brief", "--dir", d, "T-1"]) == 2 and "[brief] file must be a path" in capsys.readouterr().err


def test_a_host_adds_options_write_sets_and_text_to_a_brief(two, capsys):
    """What makes a host's own grant buildable (a `--generators` option, say): an option of its own on `brief`, whose
    paths join the recorded write set (so overlaps see them) and whose text ends the prompt."""
    s, _ = two

    class Granting(KeyHost):
        def brief_arguments(self, parser):
            parser.add_argument("--tools", nargs="+", default=[], metavar="NAME")

        def brief_extra(self, a, B, card, owner_dir):
            if not a.tools:
                return {}
            return {"writes": [f"tools/{t}.py" for t in a.tools],
                    "text": "## Tools you may change\n\n" + "\n".join(f"- `{t}`" for t in a.tools)}
    T.set_host(Granting(T.HOST.root))
    rc, out = run(capsys, "brief", "--dir", s, "T-3", "--writes", "src/", "--tools", "gen_a", "gen_b")
    assert rc == 0 and "- `src/`\n- `tools/gen_a.py`\n- `tools/gen_b.py`" in out
    assert out.rstrip().endswith("## Tools you may change\n\n- `gen_a`\n- `gen_b`")
    assert "Tools you may change" not in run(capsys, "brief", "--dir", s, "T-3", "--writes", "src/")[1]
    T.main(["brief", "--dir", s, "T-3", "--tools", "gen_a"])                      # the host's paths alone are a write set
    capsys.readouterr()
    T.main(["brief", "--dir", s, "T-4", "--writes", "tools/"])
    assert "tools/ overlaps tools/gen_a.py, in the write set briefed for T-3" in capsys.readouterr().err


# --- claims: who is working on what -----------------------------------------------------------------------------------

def test_pick_claim_takes_a_card_and_the_next_pick_leaves_it(backlog, capsys):
    """--claim marks the card active in its file and records a claim here; pick then leaves it out and says whose it
    is; list marks it ~; an active card still blocks what depends on it; done ends the claim."""
    import json
    d = backlog
    run(capsys, "new", "--dir", d, "T", "first", "--priority", "1")
    run(capsys, "new", "--dir", d, "T", "second")
    run(capsys, "new", "--dir", d, "T", "needs the first", "--priority", "1", "--depends", "T-1")
    assert "~" not in run(capsys, "list", "--dir", d)[1]                      # nothing active: no mark, no legend
    rc, out = run(capsys, "pick", "--dir", d, "--claim", "--who", "agent a")
    assert rc == 0 and out.startswith("T-1  first") and "claimed: T-1 is active" in out
    c = T.Backlog(d).cards["T-1"]
    assert c.status == "active" and c.started == T.today() and c.open
    rc, out = run(capsys, "pick", "--dir", d)
    assert out.startswith("T-2  second")                                      # T-3 is blocked by the active T-1
    assert "1 active (T-1 here, by agent a, under 1 h ago; --active includes them)" in out and "1 blocked" in out
    assert run(capsys, "pick", "--dir", d, "--active")[1].startswith("T-1")
    rc, out = run(capsys, "list", "--dir", d)
    assert "T-1    ~  P1" in out and "(* next, ~ active, b blocked" in out
    rc, out = run(capsys, "show", "--dir", d, "T-1")
    assert f"active · created {T.today()} · started {T.today()}" in out and "claimed: here, by agent a" in out
    card = json.loads(run(capsys, "show", "--dir", d, "T-1", "--format", "json")[1])[0]
    assert card["status"] == "active" and card["started"] == T.today() and card["claims"][0]["who"] == "agent a"
    assert T.main(["pick", "--dir", d, "--claim", "-n", "2"]) == 2
    assert T.Backlog(d).check() == []
    rc, out = run(capsys, "pick", "--dir", d, "--claim")
    assert out.startswith("T-2") and run(capsys, "pick", "--dir", d)[1].startswith("nothing to pick")
    assert "now unblocked: T-3" in run(capsys, "done", "--dir", d, "T-1")[1]
    assert T.live_claims(T.Backlog(d)) == [e for e in T.live_claims(T.Backlog(d)) if e["card"] == "T-2"]
    assert T.Backlog(d).cards["T-1"].started == T.today()                     # kept: when work on it began
    rc, out = run(capsys, "edit", "--dir", d, "T-2", "--status", "open")      # given back
    B = T.Backlog(d)
    assert B.cards["T-2"].status == "open" and not B.cards["T-2"].started and T.live_claims(B) == []
    assert run(capsys, "edit", "--dir", d, "T-2", "--status", "active")[0] == 0
    B = T.Backlog(d)
    assert T.taken(B, B.cards["T-2"]) and [e["card"] for e in T.live_claims(B)] == ["T-2"]


def test_claims_lapse_and_check_knows_active(backlog, monkeypatch, capsys):
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a card")
    B = T.Backlog(d)
    assert T.claim(B, "T-1") == [] and T.taken(B, B.cards["T-1"])            # a claim alone, the file still open
    assert "T-1    ~" in run(capsys, "list", "--dir", d)[1]
    monkeypatch.setattr(T, "CLAIM_HOURS", -1)                                 # a day later
    B = T.Backlog(d)
    assert not T.taken(B, B.cards["T-1"]) and "~" not in run(capsys, "list", "--dir", d)[1]
    monkeypatch.setattr(T, "CLAIM_HOURS", 24)
    with open(T._claims_file(), "w", encoding="utf-8") as f:
        f.write("not json")                                                   # a damaged file is no claims, not a crash
    assert T.live_claims(T.Backlog(d)) == []
    lock = T._claims_file() + ".lock"
    open(lock, "w").close()
    os.utime(lock, (0, 0))                                                    # a lock left by a run that died
    assert run(capsys, "pick", "--dir", d, "--claim")[0] == 0 and not os.path.exists(lock)
    card = os.path.join(d, "T-1.md")
    with open(card, encoding="utf-8") as f:
        text = f.read()
    with open(card, "w", encoding="utf-8") as f:
        f.write(text.replace(f'started = "{T.today()}"\n', ""))
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "active but no started date" in out


def test_two_agents_picking_at_once_get_different_cards(backlog, capsys):
    """Four processes run pick --claim together on four cards: the lock gives each its own."""
    import json
    import subprocess
    d = backlog
    for i in range(4):
        run(capsys, "new", "--dir", d, "T", f"card {i}")
    cmd = [sys.executable, "-m", "agenda", "pick", "--dir", d, "--claim", "--format", "json"]
    procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(4)]
    got = []
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
        got += [c["id"] for c in json.loads(out)]
    assert sorted(got) == ["T-1", "T-2", "T-3", "T-4"]
    assert run(capsys, "pick", "--dir", d)[1].startswith("nothing to pick")


def test_a_claim_is_seen_from_another_worktree(tmp_path, capsys):
    """Claims are keyed by the repository, not the folder: a card claimed in one git worktree is left out by pick in
    another, whose copy of the card file still says open."""
    import shutil
    import subprocess
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    main, wt = str(tmp_path / "main"), str(tmp_path / "wt")

    def git(*args, cwd=main):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True,
                       capture_output=True)
    os.makedirs(main)
    git("init", "-q")
    assert T.main(["init", "--dir", os.path.join(main, "todo"), "--kind", "T=engineering"]) == 0
    assert T.main(["new", "--dir", os.path.join(main, "todo"), "T", "one card"]) == 0
    git("add", "-A")
    git("commit", "-q", "-m", "a backlog")
    git("worktree", "add", "-q", wt)
    capsys.readouterr()
    assert T.checkout_of(T.Backlog(os.path.join(main, "todo")))[0] == T.checkout_of(T.Backlog(os.path.join(wt, "todo")))[0]
    assert run(capsys, "pick", "--dir", os.path.join(main, "todo"), "--claim")[1].startswith("T-1")
    rc, out = run(capsys, "pick", "--dir", os.path.join(wt, "todo"))
    assert out.startswith("nothing to pick") and f"1 active (T-1 in {os.path.realpath(main)}, under 1 h ago" in out
    B = T.Backlog(os.path.join(wt, "todo"))
    assert B.cards["T-1"].status == "open" and T.taken(B, B.cards["T-1"])     # the file there is not merged yet
    assert "T-1    ~" in run(capsys, "list", "--dir", os.path.join(wt, "todo"))[1]
    T.main(["brief", "--dir", os.path.join(main, "todo"), "T-1", "--writes", "src/"])
    capsys.readouterr()
    assert T.main(["new", "--dir", os.path.join(wt, "todo"), "T", "another"]) == 0
    T.main(["brief", "--dir", os.path.join(wt, "todo"), "T-2", "--writes", "src/a.py"])
    assert "src/a.py overlaps src/, in the write set briefed for T-1 (in " in capsys.readouterr().err
    other = str(tmp_path / "unrelated" / "todo")                              # another backlog: its T-1 is its own
    assert T.main(["init", "--dir", other, "--kind", "T=engineering"]) == 0
    assert T.main(["new", "--dir", other, "T", "theirs"]) == 0
    capsys.readouterr()
    assert run(capsys, "pick", "--dir", other)[1].startswith("T-1")


def test_work_packages_of_one_card_are_compared_and_finished(backlog, capsys):
    """brief --as names a work package: two of one card are two claims and warn of each other; --finish ends them,
    and a finished one no longer warns. The card becomes active with its first recorded brief."""
    d = backlog
    run(capsys, "new", "--dir", d, "T", "a big card")
    run(capsys, "new", "--dir", d, "T", "another")

    def brief(*argv):
        rc = T.main(["brief", "--dir", d, *argv])
        return rc, capsys.readouterr()
    rc, io = brief("T-1", "--writes", "loc/humours*", "--no-record")
    assert T.Backlog(d).cards["T-1"].status == "open" and "active" not in io.err         # nothing recorded or changed
    rc, io = brief("T-1", "--writes", "loc/humours*", "--as", "wp-b", "--who", "agent b")
    assert "T-1 is now active" in io.err and "warning" not in io.err and T.Backlog(d).cards["T-1"].status == "active"
    rc, io = brief("T-1", "--writes", "loc/humours_testing.yml", "--as", "wp-c")
    assert ("loc/humours_testing.yml overlaps loc/humours*, in the write set briefed for T-1 (as wp-b, here, by agent b, "
            "under 1 h ago)") in io.err and "is now active" not in io.err
    rc, io = brief("T-1", "--writes", "loc/humours*", "--as", "wp-b", "--who", "agent b")  # wp-b again: replaced,
    assert io.err.count("warning") == 1 and "briefed for T-1 (as wp-c, here" in io.err     # and wp-c warns it back
    rc, io = brief("T-2", "--writes", "loc/")
    assert io.err.count("warning") == 2 and "(as wp-c, here" in io.err
    out = run(capsys, "show", "--dir", d, "T-1")[1]
    assert "claimed: as wp-b, here, by agent b, under 1 h ago; writes: loc/humours*" in out and "claimed: as wp-c" in out
    assert T.main(["brief", "--dir", d, "T-1", "--finish", "nosuch"]) == 2
    assert "no live claim named nosuch (it has: wp-b, wp-c)" in capsys.readouterr().err
    rc, io = brief("T-1", "--finish", "wp-b")
    assert rc == 0 and "T-1: finished 1 claim(s) (wp-b); the card is still active" in io.out
    rc, io = brief("T-2", "--writes", "loc/humours_a.yml")
    assert "warning" not in io.err                                                        # wp-b is finished
    rc, io = brief("T-1", "--finish")
    assert "finished 1 claim(s) (wp-c)" in io.out
    assert "warning" not in brief("T-2", "--writes", "loc/")[1].err
    B = T.Backlog(d)
    assert B.cards["T-1"].status == "active" and [e["card"] for e in T.live_claims(B)] == ["T-2"]
    assert T.main(["brief", "--dir", d, "T-1", "--finish"]) == 2                           # none left to finish


# --- decision records: todo.toml [decisions], a card's decisions, show, check, list --decision, decisions, brief, move

RECORDS = {
    "0039-csv-files-use-utf-8.md": textwrap.dedent("""\
        # 0039: CSV files use UTF-8

        Date: 2026-12-12.

        ## Decision

        Encode exported rows as UTF-8.

        ## Not settled

        - the numbers: maximum rows per file
        - which column comes first

        ### A detail under it

        still part of what is open

        ```
        ## not a heading: inside a fence
        ```

        ## Consequences

        After the section: not part of it.
        """),
    "0043-exports-use-a-queue.md": "# 0043: Exports use a queue\n\n## Decision\n\nQueue each export.\n",
    "0044-nothing-open.md": "# A title without its number\n\n## Not settled\n\n## Consequences\n\nNone.\n",
    "README.md": "# Decision records\n\nOne file per decision.\n",
    "template-0001.md": "# not a record: its name does not begin with an id\n",
}


def _records(folder, records=RECORDS):
    os.makedirs(folder, exist_ok=True)
    for name, text in records.items():
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def _decisions_table(backlog, path="../docs/decisions", extra=""):
    with open(os.path.join(backlog, "todo.toml"), "a", encoding="utf-8", newline="\n") as f:
        f.write(f'\n[decisions]\npath = "{path}"\n{extra}')


@pytest.fixture
def decided(backlog, capsys):
    """The backlog with records in ../docs/decisions: 0039 left two things open (a section with text), 0043 has no
    Not settled section, 0044 an empty one. T-1 names 0039 and 0043; T-2 names none; T-3 (done) names 0039."""
    d = backlog
    _records(os.path.join(os.path.dirname(d), "docs", "decisions"))
    _decisions_table(d)
    run(capsys, "new", "--dir", d, "T", "build the CSV exporter", "--decisions", "0039,0043", "--date", "2026-01-01")
    run(capsys, "new", "--dir", d, "T", "names none", "--date", "2026-01-02")
    run(capsys, "new", "--dir", d, "T", "done long ago", "--decisions", "0039", "--date", "2026-01-03")
    run(capsys, "done", "--dir", d, "T-3", "--note", "x")
    return d


def test_a_record_is_read_for_its_id_title_and_what_it_left_open(decided):
    recs = T.Backlog(decided).records()
    assert sorted(recs) == ["0039", "0043", "0044"]                         # the README and the template are not
    r = recs["0039"]
    assert r.title == "CSV files use UTF-8"                          # "0039: " taken off
    assert r.unsettled == ("- the numbers: maximum rows per file\n- which column comes first\n\n"
                           "### A detail under it\n\nstill part of what is open\n\n```\n## not a heading: inside a "
                           "fence\n```")                                     # to the next ## heading, trimmed
    assert recs["0043"].unsettled is None and recs["0043"].title == "Exports use a queue"
    assert recs["0044"].unsettled == "" and recs["0044"].title == "A title without its number"


def test_new_and_edit_set_decisions_and_an_empty_field_is_not_written(decided, tmp_path, capsys):
    d = decided
    B = T.Backlog(d)
    assert B.cards["T-1"].decisions == ["0039", "0043"]
    assert 'decisions = ["0039", "0043"]' in open(B.cards["T-1"].path, encoding="utf-8").read()
    assert "decisions" not in open(B.cards["T-2"].path, encoding="utf-8").read()   # empty: not written
    run(capsys, "new", "--dir", d, "T", "spaces too", "--decisions", "0043", "0039")
    assert T.Backlog(d).cards["T-4"].decisions == ["0043", "0039"]
    assert T.main(["new", "--dir", d, "T", "no such record", "--decisions", "0039,0099"]) == 2
    assert "--decisions names 0099, which is not a record in" in capsys.readouterr().err
    assert sorted(T.Backlog(d).cards) == ["T-1", "T-2", "T-3", "T-4"]

    # edit: --add and --remove as for relates; --set takes a list; a record that is not there is refused
    run(capsys, "edit", "--dir", d, "T-2", "--add", "decisions=0044")
    run(capsys, "edit", "--dir", d, "T-2", "--add", "decisions=0039,0044")
    assert T.Backlog(d).cards["T-2"].decisions == ["0044", "0039"]
    assert T.main(["edit", "--dir", d, "T-2", "--add", "decisions=0098"]) == 2
    assert "T-2: decisions names 0098, which is not a record" in capsys.readouterr().err
    assert T.Backlog(d).cards["T-2"].decisions == ["0044", "0039"]                # nothing written
    run(capsys, "edit", "--dir", d, "T-2", "--remove", "decisions=0044", "--remove", "decisions=0039")
    assert "decisions" not in open(T.Backlog(d).cards["T-2"].path, encoding="utf-8").read()
    run(capsys, "edit", "--dir", d, "T-2", "--set", 'decisions=["0043"]')
    assert T.Backlog(d).cards["T-2"].decisions == ["0043"]
    run(capsys, "edit", "--dir", d, "T-2", "--set", "decisions=")
    assert "decisions" not in T.Backlog(d).cards["T-2"].meta

    # --from-file takes them, and checks them before writing anything
    f = tmp_path / "cards.toml"
    f.write_text('[[card]]\nkind = "T"\ntitle = "x"\ndecisions = ["0043"]\n', encoding="utf-8")
    assert run(capsys, "new", "--dir", d, "--from-file", str(f))[0] == 0
    assert T.Backlog(d).cards["T-5"].decisions == ["0043"]
    f.write_text('[[card]]\nkind = "T"\ntitle = "x"\ndecisions = ["0097"]\n', encoding="utf-8")
    assert T.main(["new", "--dir", d, "--from-file", str(f)]) == 2
    assert "card 1: decisions names 0097" in capsys.readouterr().err and "T-6" not in T.Backlog(d).cards
    assert run(capsys, "check", "--dir", d)[0] == 0


def test_without_a_decisions_table_the_field_is_refused_and_nothing_else_changes(backlog, capsys):
    d = backlog
    assert T.main(["new", "--dir", d, "T", "x", "--decisions", "0039"]) == 2
    assert "has no [decisions] table" in capsys.readouterr().err
    run(capsys, "new", "--dir", d, "T", "x")
    assert T.main(["edit", "--dir", d, "T-1", "--add", "decisions=0039"]) == 2
    assert T.main(["list", "--dir", d, "--decision", "0039"]) == 2
    assert T.main(["decisions", "--dir", d]) == 2
    assert "no [decisions] table" in capsys.readouterr().err
    rc, out = run(capsys, "show", "--dir", d, "T-1")
    assert "decisions:" not in out and "decision records" not in out
    assert run(capsys, "check", "--dir", d)[0] == 0


def test_show_prints_each_record_with_what_it_left_open(decided, capsys):
    d = decided
    rc, out = run(capsys, "show", "--dir", d, "T-1")
    assert "decisions: 0039, 0043" in out
    block = out.split("decision records:\n")[1]
    assert block == textwrap.dedent("""\
        ..0039  CSV files use UTF-8
                docs/decisions/0039-csv-files-use-utf-8.md
                not settled:
                  - the numbers: maximum rows per file
                  - which column comes first

                  ### A detail under it

                  still part of what is open

                  ```
                  ## not a heading: inside a fence
                  ```
          0043  Exports use a queue
                docs/decisions/0043-exports-use-a-queue.md
                not settled: (not written: the record has no "Not settled" section)
        """).replace("..", "  ", 1)
    assert run(capsys, "show", "--dir", d, "T-1", "--format", "wide")[1] == out
    assert "decision records:" in run(capsys, "show", "--dir", d, "T-1", "--brief")[1]
    assert "decision records:" not in run(capsys, "show", "--dir", d, "T-2")[1]
    run(capsys, "edit", "--dir", d, "T-2", "--add", "decisions=0044", "--next")
    out = run(capsys, "next", "--dir", d)[1]                               # next and pick print it with the card
    assert "0044  A title without its number" in out and "not settled: (nothing was left open)" in out

    md = run(capsys, "show", "--dir", d, "T-1", "--format", "markdown")[1]
    assert "- decisions: 0039, 0043" in md
    assert ("#### Decision records\n\n##### 0039: CSV files use UTF-8\n\n"
            "`docs/decisions/0039-csv-files-use-utf-8.md`. Not settled:\n\n- the numbers") in md
    assert "######" in md and "##### 0043: Exports use a queue" in md            # its own heading nested
    assert 'Not settled: (not written: the record has no "Not settled" section)' in md

    js = json.loads(run(capsys, "show", "--dir", d, "T-1", "--format", "json")[1])[0]
    assert js["decisions"] == ["0039", "0043"]
    r39, r43 = js["records"]
    assert r39["id"] == "0039" and r39["found"] and r39["unsettled"].startswith("- the numbers")
    assert r39["path"].endswith("0039-csv-files-use-utf-8.md") and os.path.isabs(r39["path"])
    assert r43["unsettled"] is None
    assert json.loads(run(capsys, "show", "--dir", d, "T-2", "--format", "json")[1])[0]["records"][0]["unsettled"] == ""


def test_check_fails_for_a_record_that_is_not_there(decided, capsys):
    d = decided
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 0                                                           # 0044, named by no card, is fine
    folder = os.path.join(os.path.dirname(d), "docs", "decisions")
    os.remove(os.path.join(folder, "0043-exports-use-a-queue.md"))
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "T-1.md: decisions names 0043, which is not a record in" in out
    out = run(capsys, "show", "--dir", d, "T-1")[1]
    assert "  0043  (no such record in" in out                              # show says so too
    _records(folder, {"0039-a-second-one.md": "# 0039: Twice\n"})
    rc, out = run(capsys, "check", "--dir", d)
    assert "decision records 0039-a-second-one.md and 0039-csv-files-use-utf-8.md have one id, 0039" in out
    with open(os.path.join(d, "T-2.md"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join(d, "T-2.md"), "w", encoding="utf-8") as f:
        f.write(text.replace('kind = "T"', 'kind = "T"\ndecisions = [39]'))
    assert "T-2.md: decisions must be a list of decision record ids (texts), not [39]" in run(capsys, "check", "--dir", d)[1]


def test_check_fails_for_decisions_in_a_backlog_with_no_table(decided, capsys):
    d = decided
    with open(os.path.join(d, "todo.toml"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join(d, "todo.toml"), "w", encoding="utf-8") as f:
        f.write(text.split("\n[decisions]")[0] + "\n")
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "T-1.md: decisions names 0039, 0043, but todo.toml has no [decisions] table" in out
    assert "T-3.md: decisions names 0039" in out                                       # a closed card too
    out = run(capsys, "show", "--dir", d, "T-1")[1]
    assert "0039  (no [decisions] table in todo.toml says where records are)" in out


@pytest.mark.parametrize("table, says", [
    ('[decisions]\nunsettled = "Open"\n', "[decisions] takes path"),
    ('[decisions]\npath = "../docs"\nfolder = "x"\n', "not folder"),
    ('decisions = "../docs"\n', "[decisions] takes path"),
])
def test_a_bad_decisions_table_is_an_error(backlog, capsys, table, says):
    with open(os.path.join(backlog, "todo.toml"), "a", encoding="utf-8") as f:
        f.write("\n" + table if table.startswith("[") else "")
    if not table.startswith("["):                        # a top-level key must come before the tables
        with open(os.path.join(backlog, "todo.toml"), encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(backlog, "todo.toml"), "w", encoding="utf-8") as f:
            f.write(table + text)
    assert T.main(["list", "--dir", backlog]) == 2
    assert says in capsys.readouterr().err


def test_a_missing_folder_and_another_heading(backlog, tmp_path, capsys):
    d = backlog
    _decisions_table(d, "../adr", 'unsettled = "Open questions"\n')
    rc, out = run(capsys, "check", "--dir", d)
    assert rc == 1 and "[decisions] path '../adr':" in out and "is not a folder" in out
    _records(str(tmp_path / "adr"), {"7-x.md": "# 7: Seven\n\n## Open questions\n\nwhich way\n\n# Appendix\n\nno\n"})
    assert run(capsys, "check", "--dir", d)[0] == 0
    r = T.Backlog(d).records()["7"]
    assert r.unsettled == "which way" and r.title == "Seven"
    run(capsys, "new", "--dir", d, "T", "x", "--decisions", "7")
    out = run(capsys, "show", "--dir", d, "T-1")[1]
    assert "        open questions:\n          which way" in out
    run(capsys, "init", "--dir", d, "--kind", "D=decision")                 # rewriting todo.toml keeps the table
    B = T.Backlog(d)
    assert B.decisions_path == "../adr" and B.unsettled == "Open questions" and "D" in B.kinds


def test_list_by_decision_and_every_record_from_its_side(decided, capsys):
    d = decided
    rc, out = run(capsys, "list", "--dir", d, "--decision", "0039")
    assert "T-1" in out and "T-3" not in out and "T-2" not in out           # open cards, as list always is
    assert "T-3" in run(capsys, "list", "--dir", d, "--decision", "0039", "--all")[1]
    assert "1 card(s)" in run(capsys, "list", "--dir", d, "--decision", "0043")[1]
    assert T.main(["list", "--dir", d, "--decision", "0099"]) == 2
    assert "no such record" in capsys.readouterr().err

    rc, out = run(capsys, "decisions", "--dir", d)
    assert rc == 0
    lines = out.splitlines()
    assert lines[0] == "  0039    1 open card(s)  CSV files use UTF-8"           # T-3 is done: not counted
    assert " " * 28 + "- which column comes first" in lines
    assert "  0043    1 open card(s)  Exports use a queue" in lines
    assert "  0044    0 open card(s)  A title without its number" in lines              # named by none: listed
    assert " " * 26 + 'not settled: (not written: the record has no "Not settled" section)' in lines
    assert " " * 26 + "not settled: (nothing was left open)" in lines
    assert "3 record(s) shown of 3 in" in out and "1 with something not settled, 1 with no" in out
    rc, out = run(capsys, "decisions", "--dir", d, "--open")
    assert "0039" in out and "0043" not in out and "0044" not in out and "1 record(s) shown of 3" in out
    js = json.loads(run(capsys, "decisions", "--dir", d, "--format", "json")[1])
    assert [(r["id"], r["cards"], r["unsettled"] is None) for r in js] == [("0039", ["T-1"], False),
                                                                          ("0043", ["T-1"], True),
                                                                          ("0044", [], False)]
    md = run(capsys, "decisions", "--dir", d, "--open", "--format", "markdown")[1]
    assert md.startswith("### 0039: CSV files use UTF-8\n\n`docs/decisions/0039-csv-files-use-utf-8.md`; "
                         "1 open card(s) name it. Not settled:\n\n- the numbers")


def test_brief_lists_the_records_to_read(decided, capsys):
    d = decided
    run(capsys, "edit", "--dir", d, "T-1", "--section", "Description",
        "As 0039-csv-files-use-utf-8.md says, and PLAN.md.")
    rc, out = run(capsys, "brief", "--dir", d, "T-1", "--no-record")
    read = out.split("## Read first")[1].split("## The card")[0]
    assert ("- `docs/decisions/0039-csv-files-use-utf-8.md` (a decision record the card names)\n"
            "- `docs/decisions/0043-exports-use-a-queue.md` (a decision record the card names)\n") in read
    assert read.count("0039") == 1                                          # named in the text too: listed once
    assert "which column comes first" in out.split("## The card")[1]      # the card's own block has the text


def test_move_keeps_records_both_backlogs_read_and_notes_the_others(decided, tmp_path, capsys):
    d = decided
    same = str(tmp_path / "same" / "todo")                                  # reads the same folder of records
    assert T.main(["init", "--dir", same, "--kind", "T=engineering"]) == 0
    _decisions_table(same, os.path.join(os.path.dirname(d), "docs", "decisions").replace("\\", "/"))
    other = str(tmp_path / "other" / "todo")                                # has its own records, another 0039
    assert T.main(["init", "--dir", other, "--kind", "T=engineering"]) == 0
    _records(str(tmp_path / "other" / "docs" / "decisions"), {"0039-something-else.md": "# 0039: Something else\n"})
    _decisions_table(other)
    plain = str(tmp_path / "plain" / "todo")                                # no [decisions] table at all
    assert T.main(["init", "--dir", plain, "--kind", "T=engineering"]) == 0
    run(capsys, "new", "--dir", d, "T", "second", "--decisions", "0039")
    run(capsys, "new", "--dir", d, "T", "third", "--decisions", "0044")
    capsys.readouterr()

    rc, out = run(capsys, "move", "--dir", d, "T-1", "--to", same)
    assert rc == 0 and "warning" not in out
    assert T.Backlog(same).cards["T-1"].decisions == ["0039", "0043"] and T.Backlog(same).check() == []

    rc, out = run(capsys, "move", "--dir", d, "T-4", "--to", other, "--date", "2026-02-01")
    assert rc == 0 and "warning: decision records" in out and "T-4 -> T-4" in out and "0039" in out
    moved = T.Backlog(other).cards["T-4"]
    assert moved.decisions == [] and "\ndecisions = " not in open(moved.path, encoding="utf-8").read()
    assert ("The decision records it named are " in moved.section("Notes")
            and "0039 (CSV files use UTF-8, docs/decisions/0039-csv-files-use-utf-8.md)" in moved.section("Notes"))
    rc, out = run(capsys, "move", "--dir", d, "T-5", "--to", plain)
    assert rc == 0 and "warning: decision records" in out
    for b in (d, same, other, plain):
        assert T.Backlog(b).check() == [], b


@pytest.mark.parametrize("body, left", [("Nothing.", ""), ("none", ""), ("NOTHING", ""), ("", ""),
                                        ("Nothing is certain.", "Nothing is certain."), ("- the numbers", "- the numbers")])
def test_a_record_that_says_nothing_in_a_word_left_nothing_open(tmp_path, body, left):
    p = tmp_path / "0001-a-record.md"
    p.write_text(f"# 0001: A record\n\nWhat was decided.\n\n## Not settled\n\n{body}\n", encoding="utf-8")
    assert T.Record.load(str(p), "0001").unsettled == left


SETTLED_BODY = ("- Compressed exports have their own card (T-8).\n  Settled by record 0036.\n"
                "- File limits. Rows per file: settled by card T-9.\n"
                "- **Who exports.** Settled by card D-5: only editors can export (record 0038).\n"
                "- Column order. Settled by record 0040. But not for custom columns.\n\n"
                "A paragraph in no item. Settled by record 0041.\n\nAnother, still open.")


def test_a_line_whose_last_sentence_says_what_settled_it_is_not_still_open(tmp_path):
    p = tmp_path / "0001-a-record.md"
    p.write_text(f"# 0001: A record\n\n## Not settled\n\n{SETTLED_BODY}\n", encoding="utf-8")
    r = T.Record.load(str(p), "0001")
    assert r.unsettled == SETTLED_BODY                                       # what the record says is not changed
    assert r.closed == 3
    assert r.open == ("- File limits. Rows per file: settled by card T-9.\n"      # a part only: open
                      "- Column order. Settled by record 0040. But not for custom columns.\n\n"    # not its last sentence
                      "Another, still open.")
    assert T.Record.load(str(p), "0001", settled="Decided in").closed == 0   # the words are the backlog's to name
    p.write_text("# 0001: A record\n\n## Not settled\n\n- one. Settled by card T-1.\n", encoding="utf-8")
    r = T.Record.load(str(p), "0001")
    assert r.open == "" and r.closed == 1 and r.unsettled                    # every line settled: nothing is open
    for body in ("", "- a\n- b\n\n### Under it\n\ntext"):                 # nothing settled: open is the text itself
        r = T.Record("0001", str(p), "t", body)
        assert r.open == body and r.closed == 0
    assert T.Record("0001", str(p), "t", None).open is None


def test_decisions_open_leaves_out_what_was_since_settled_and_show_does_not(decided, capsys):
    d = decided
    folder = os.path.join(os.path.dirname(d), "docs", "decisions")
    with open(os.path.join(folder, "0045-all-settled.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# 0045: All settled\n\n## Not settled\n\n- one. Settled by card T-1.\n")
    with open(os.path.join(folder, "0046-part-settled.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# 0046: Part settled\n\n## Not settled\n\n- one. Settled by card T-1.\n- two, still open\n")
    run(capsys, "edit", "--dir", d, "T-2", "--add", "decisions=0045", "--add", "decisions=0046")
    rc, out = run(capsys, "decisions", "--dir", d)
    assert "- one. Settled by card T-1." in out and "2 with something not settled" in out   # 0039 and 0046
    rc, out = run(capsys, "decisions", "--dir", d, "--open")
    assert "0045" not in out and "0046" in out and "- two, still open" in out
    assert "- one. Settled by card T-1." not in out and "(1 more since settled, not shown)" in out
    assert "2 record(s) shown of 5" in out
    js = json.loads(run(capsys, "decisions", "--dir", d, "--open", "--format", "json")[1])
    assert [(r["id"], r["open"]) for r in js if r["id"] != "0039"] == [("0046", "- two, still open")]
    md = run(capsys, "decisions", "--dir", d, "--open", "--format", "markdown")[1]
    assert md.endswith("- two, still open\n\n(1 more since settled, not shown)\n") and "0045" not in md
    rc, out = run(capsys, "show", "--dir", d, "T-2")                         # whoever opens the card sees all of it
    assert out.count("- one. Settled by card T-1.") == 2 and "- two, still open" in out


def test_the_words_for_settled_are_the_backlogs_to_name(backlog, capsys):
    d = backlog
    _records(os.path.join(os.path.dirname(d), "docs", "decisions"))
    with open(os.path.join(os.path.dirname(d), "docs", "decisions", "0045-x.md"), "w", encoding="utf-8") as f:
        f.write("# 0045: X\n\n## Not settled\n\n- one. Decided in record 0039.\n")
    _decisions_table(d, extra='settled = "Decided in"\n')
    recs = T.Backlog(d).records()
    assert recs["0045"].open == "" and recs["0045"].closed == 1
    T.Backlog(d).save_settings()                                             # written back, it is still named
    with open(os.path.join(d, "todo.toml"), encoding="utf-8") as f:
        assert 'settled = "Decided in"' in f.read()
    assert T.Backlog(d).records()["0045"].closed == 1


def test_check_names_a_record_an_open_cards_text_names_and_its_decisions_do_not(decided, capsys):
    d = decided
    run(capsys, "new", "--dir", d, "T", "rests on 0043 in its text", "--description",
        "As record 0039 says, and see 0043-x.md. Not 2026-01-03, not 39, not 10039, not v0039.")
    rc, out = run(capsys, "check", "--dir", d)
    ident = max(T.Backlog(d).cards, key=lambda i: int(i.split("-")[1]))
    assert rc == 1 and (f"{ident}.md: its text names decision records 0043, 0039, which its decisions field does "
                        f"not: `agenda edit {ident} --add decisions=0043,0039`") in out
    run(capsys, "edit", "--dir", d, ident, "--add", "decisions=0043,0039")
    assert run(capsys, "check", "--dir", d)[0] == 0
    run(capsys, "edit", "--dir", d, ident, "--remove", "decisions=0039", "--note", "per record 0039")
    assert run(capsys, "check", "--dir", d)[0] == 1                           # Notes count: they say what it rests on
    run(capsys, "done", "--dir", d, ident)
    assert run(capsys, "check", "--dir", d)[0] == 0                           # a closed card is history
