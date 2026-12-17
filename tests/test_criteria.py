"""done asks a verdict of every acceptance criterion (met, not met with why, not checked with why) and writes it into
the card as a task box, never changing a criterion's text; show numbers the criteria so a verdict can name one."""
import json

import pytest

from agenda import cli as T


def run(capsys, *argv):
    rc = T.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out, out.err


@pytest.fixture
def backlog(tmp_path, capsys):
    d = str(tmp_path / "todo")
    assert T.main(["init", "--dir", d, "--name", "test", "--kind", "T=engineering"]) == 0
    assert T.main(["new", "--dir", d, "T", "three criteria", "--accept", "tests: the wall is built",
                   "--accept", "the benchmark on both maps", "--accept", "tried in the window"]) == 0
    assert T.main(["new", "--dir", d, "T", "no criteria"]) == 0
    capsys.readouterr()
    return d


def criteria_of(d, ident):
    return T.Backlog(d).cards[ident].section("Acceptance criteria")


def test_done_is_refused_until_every_criterion_has_a_verdict(backlog, capsys):
    d = backlog
    before = open(T.Backlog(d).cards["T-1"].path, encoding="utf-8").read()
    rc, out, err = run(capsys, "done", "--dir", d, "T-1", "--note", "tests pass")
    assert rc == 2
    assert "T-1 has 3 acceptance criteria; say of each whether it was met (criteria 1, 2, 3 not yet)" in err
    assert "  1. tests: the wall is built\n  2. the benchmark on both maps\n  3. tried in the window" in err
    assert '`agenda done T-1 --met 1 2 3 --note "how it was verified"`' in err
    rc, out, err = run(capsys, "done", "--dir", d, "T-1", "--met", "1", "2")
    assert rc == 2 and "(criterion 3 not yet)" in err and "  1. tests: the wall is built   (met)" in err
    assert open(T.Backlog(d).cards["T-1"].path, encoding="utf-8").read() == before      # nothing written


def test_each_verdict_is_written_as_a_task_box_and_counted_in_the_note(backlog, capsys):
    d = backlog
    rc, out, _ = run(capsys, "done", "--dir", d, "T-1", "--met", "1", "--unmet", "2: the cave map is 3% slower",
                     "--unchecked", "3: needs the window", "--note", "tests pass", "--date", "2026-02-01")
    assert rc == 0
    assert criteria_of(d, "T-1") == ("- [x] tests: the wall is built\n"
                                     "- [ ] the benchmark on both maps\n  - not met: the cave map is 3% slower\n"
                                     "- [ ] tried in the window\n  - not checked: needs the window")
    notes = T.Backlog(d).cards["T-1"].section("Notes")
    assert "Done 2026-02-01 (criteria: 1 met, 1 not met, 1 not checked): tests pass" in notes
    js = json.loads(run(capsys, "list", "--dir", d, "--all", "--format", "json")[1])[0]
    assert [(c["n"], c["verdict"], c["reason"]) for c in js["criteria"]] == [
        (1, "met", ""), (2, "not met", "the cave map is 3% slower"), (3, "not checked", "needs the window")]


def test_met_all_and_a_card_with_no_criteria(backlog, capsys):
    d = backlog
    assert run(capsys, "done", "--dir", d, "T-1", "--met", "all")[0] == 0
    assert criteria_of(d, "T-1").count("- [x] ") == 3
    assert run(capsys, "done", "--dir", d, "T-2", "--note", "nothing to judge")[0] == 0    # as before
    rc, _, err = run(capsys, "edit", "--dir", d, "T-2", "--status", "open")
    rc, _, err = run(capsys, "done", "--dir", d, "T-2", "--met", "all")
    assert rc == 2 and "T-2 has no acceptance criteria to give verdicts on" in err


def test_a_verdict_is_a_number_once_with_a_reason(backlog, capsys):
    d = backlog
    for argv, words in ((["--unmet", "2"], 'give the criterion\'s number and why, as "3: needs the window"'),
                        (["--unchecked", "two: why"], "give the criterion's number and why"),
                        (["--met", "1", "4"], "no criterion 4: the card has 3"),
                        (["--met", "1", "--unmet", "1: no"], "criterion 1 is given twice (met, not met)"),
                        (["--met", "first"], "--met 'first': criterion numbers (1 2 4), or all")):
        rc, _, err = run(capsys, "done", "--dir", d, "T-1", *argv)
        assert rc == 2 and words in err, (argv, err)
    rc, _, err = run(capsys, "done", "--dir", d, "T-1", "--met", "all", "--unchecked", "3: by hand")
    assert rc == 0                                                    # all: every one not otherwise given
    assert "- [ ] tried in the window\n  - not checked: by hand" in criteria_of(d, "T-1")


def test_a_dropped_card_needs_no_verdict(backlog, capsys):
    d = backlog
    assert run(capsys, "done", "--dir", d, "T-1", "--drop", "--note", "not wanted")[0] == 0
    assert "[" not in criteria_of(d, "T-1")                        # nothing judged, nothing written


def test_verdicts_written_by_hand_count_and_judging_again_replaces_them(backlog, capsys):
    d = backlog
    run(capsys, "edit", "--dir", d, "T-1", "--section", "Acceptance criteria",
        "Lead-in text.\n\n- [x] one\n- [ ] two\n  - not checked: later\n- three,\n  over two lines\n\n- four")
    rc, _, err = run(capsys, "done", "--dir", d, "T-1")
    assert rc == 2 and "(criteria 3, 4 not yet)" in err
    assert run(capsys, "done", "--dir", d, "T-1", "--met", "3", "4")[0] == 0
    assert criteria_of(d, "T-1") == ("Lead-in text.\n\n- [x] one\n- [ ] two\n  - not checked: later\n"
                                     "- [x] three,\n  over two lines\n\n- [x] four")
    run(capsys, "edit", "--dir", d, "T-1", "--status", "open")
    assert run(capsys, "done", "--dir", d, "T-1", "--met", "2")[0] == 0
    assert "- [x] two\n- [x] three" in criteria_of(d, "T-1")    # the old reason goes with the old verdict


def test_criteria_in_prose_are_one_criterion(backlog, capsys):
    d = backlog
    run(capsys, "edit", "--dir", d, "T-1", "--section", "Acceptance criteria", "It builds,\nand it runs.")
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "1. It builds,\n  and it runs." in out
    assert run(capsys, "done", "--dir", d, "T-1", "--met", "1")[0] == 0
    assert criteria_of(d, "T-1") == "- [x] It builds,\n  and it runs."


def test_show_numbers_the_criteria_and_markdown_leaves_them_as_written(backlog, capsys):
    d = backlog
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "1. tests: the wall is built\n2. the benchmark on both maps\n3. tried in the window" in out
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1", "--brief")
    assert "1. tests: the wall is built" in out
    md = run(capsys, "show", "--dir", d, "T-1", "--format", "markdown")[1]
    assert "- tests: the wall is built" in md
    run(capsys, "done", "--dir", d, "T-1", "--met", "1", "2", "--unchecked", "3: by hand")
    rc, out, _ = run(capsys, "show", "--dir", d, "T-1")
    assert "1. [x] tests: the wall is built" in out and "3. [ ] tried in the window\n  - not checked: by hand" in out
