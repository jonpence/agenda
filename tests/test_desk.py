"""Compare the personal desk with each project's own list and kind definitions."""
from agenda.reader import Reader


def human_kind(root, key="Q"):
    path = root / "todo/todo.toml"
    kind = f'{key} = {{ name = "Editorial choice", agent = false }}'
    path.write_text(path.read_text().replace("[kinds]", "[kinds]\n" + kind))


def test_combined_desk_matches_backlogs_and_counts_distinct_cards(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for alias in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", alias, at=alias)
    human_kind(organization["compiler"])
    human_kind(organization["editor"], "R")
    run("new", "Q", "Pick a page size", output=False)
    run("new", "Q", "Proof", output=False)
    run("new", "Q", "Resolved", output=False)
    run("new", "Q", "Retired", output=False)
    run("new", "R", "Choose a format", at="editor", output=False)
    run("edit", "Q-1", "--status", "active", output=False)
    run("done", "Q-3", "--note", "Confirmed", output=False)
    run("done", "Q-4", "--drop", "--note", "Retired", output=False)
    for alias, card in (("compiler", "T-1"), ("library", "T-1"), ("compiler", "Q-2")):
        run("wait-for-check", card, "--steps", f"Verify {alias}", at=alias, output=False)
    reader = Reader(organization["compiler"] / "todo", office="studio")
    combined = reader.desk()
    assert not combined.unavailable
    assert len(combined.cards) == 5
    assert [r["qualified_id"] for r in combined.matches("editor:R-1")] == ["editor:R-1"]
    assert len(combined.matches("editorial choice")) == 3
    for alias in ("compiler", "library", "editor"):
        direct = reader.desk(alias)
        assert direct.cards == [r for r in combined.cards if r["project"] == alias]
        unfinished = run("list", at=alias)
        kinds = reader.project(alias)["kinds"]
        for group, expected in [
            ("decisions", {r["id"] for r in unfinished if not kinds[r["kind"]].get("agent", True)}),
            ("ready to try", {r["id"] for r in unfinished if r["status"] == "waiting"}),
        ]:
            assert {r["id"] for r in direct.cards if group in r["groups"]} == expected
    overlap, = combined.matches("proof")
    assert overlap["groups"] == ("ready to try", "decisions")
    overlap["groups"] = ()
    assert len(reader.desk().matches("proof")[0]["groups"]) == 2


def test_desk_does_not_require_mail_or_a_decision_kind(organization, reader_command):
    root = organization["library"] / "todo"
    assert not Reader(root).desk().cards
    reader_command("wait-for-check", "T-1", "--steps", "Preview a sheet. Expect one page.", at="library", output=False)
    desk = Reader(root).desk()
    check, = desk.cards
    assert check["groups"] == ("ready to try",)
    assert check["qualified_id"] == "T-1" and "Expect one page." in check["body"]
    assert not desk.unavailable


def test_unavailable_checkout_does_not_make_the_desk_empty(organization, reader_command):
    run = reader_command
    run("office", "init", "studio")
    for alias in ("compiler", "library"):
        run("office", "join", "studio", "--as", alias, at=alias)
    run("wait-for-check", "T-1", "--steps", "Try this", output=False)
    organization["library"].rename(organization["library"].with_name("away"))
    reader = Reader(organization["compiler"] / "todo", office="studio")
    whole = reader.desk()
    assert whole.unavailable == ["library"] and len(whole.cards) == 1
    assert not reader.desk("compiler").unavailable
    offline = reader.desk("library")
    assert offline.unavailable == ["library"] and not offline.cards
