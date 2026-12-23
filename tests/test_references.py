"""Scoped destinations, mentions, declared relationships and changes of audience."""
import pytest

from agenda import cli
from agenda.reader import AmbiguousRecord, MissingRecord, Reader, SourceUnavailable
from agenda.references import Resolver


@pytest.fixture
def connected(reader_command, organization):
    reader_command("office", "init", "studio")
    for alias in ("compiler", "editor", "library"):
        reader_command("office", "join", "studio", "--as", alias, at=alias)

    def read(alias="compiler"):
        return Resolver(Reader(organization[alias] / "todo", office="studio"))

    return read


def test_prose_and_declared_edges_have_distinct_sources(connected, reader_command, organization):
    reader_command("new", "T", "Deploy", "--depends", "T-1", at="library", output=False)
    links = connected()
    source = links.card("library:T-2")
    peer = links.card("library:T-1")
    local = links.card("T-1")
    assert peer != local
    text = "See T-1 and compiler:T-1. Missing:T-1 and T-9 are unknown."
    before = links.reader.card("library:T-2")
    mentions = list(links.mentions(source, text))
    assert [link.target for link in mentions] == [peer, local, None, None]
    assert all(link.source == source and link.relation == "mention" and text[slice(*link.span)] == link.text
               for link in mentions)
    assert mentions[-1].problem and mentions[-2].problem
    edge, = links.relationships(source)
    assert edge.relation == "dependency" and edge.target == peer and edge.span is None
    assert connected().reader.card("library:T-2") == before
    standalone = Resolver(Reader(organization["compiler"] / "todo"))
    with pytest.raises(MissingRecord):
        standalone.alias(local)
    with pytest.raises(MissingRecord):
        standalone.card("library:T-1")
    organization["library"].rename(organization["library"].with_name("away"))
    offline = connected()
    broken, = offline.mentions(local, "library:T-1")
    assert broken.problem == "source unavailable" and broken.target is None


def test_reply_uses_sender_and_origin_and_does_not_reveal_hidden_rounds(connected, reader_command):
    def send(*args, at="compiler"):
        return reader_command("mail", *args, "--office", "studio", at=at)["id"]

    hidden = send("send", "T-1", "--to", "library:main", "--body", "Private")
    visible = send("send", "T-1", "--to", "editor:main", "--body", "Please check", "--thread", hidden)
    reader_command("mail", "associate", visible, "T-1", "--office", "studio", at="editor")
    reply = send("reply", visible, "--body", "See T-1", at="editor")
    links = connected("editor")
    message = links.message(reply)
    thread = links.thread(visible)
    assert thread == links.thread(reply) and thread != message
    rows = links.messages(thread)
    assert [row["id"] for row in rows] == [visible, reply]
    mention, = links.mentions(message, rows[1]["body"])
    assert mention.target == links.card("editor:T-1")
    origin, associated = links.relationships(message)
    assert origin.relation == "origin" and origin.target == links.card("compiler:T-1")
    assert associated.relation == "association" and associated.target == mention.target
    sender = connected()
    assert next(sender.mentions(sender.message(reply), "T-1")).target == mention.target
    with pytest.raises(MissingRecord):
        links.message(hidden)
    with pytest.raises(MissingRecord):
        links.thread(hidden)
    with pytest.raises(MissingRecord):
        links.messages(sender.thread(hidden))
    with pytest.raises(MissingRecord):
        list(links.mentions(sender.message(hidden), "T-1"))
    with pytest.raises(AmbiguousRecord):
        list(links.mentions(thread, "T-1"))


def test_standalone_thread_and_reply(organization, reader_command):
    reader_command("mail", "init")
    question = reader_command("mail", "send", "T-1", "--to", "review", "--body", "Check")["id"]
    reply = reader_command("mail", "reply", question, "--body", "See T-1")["id"]
    links = Resolver(Reader(organization["compiler"] / "todo"))
    link = f"agenda:message/local/{reader_command('mail', 'where')['id']}/{reply}"
    assert links.message(link) == links.message(reply)
    assert links.message_link(reply) == link
    assert links.thread(reply) == links.thread(question) != links.message(question)
    message = links.message(reply)
    for delimiter in ("*", "**", "***", "_", "__"):
        mention, = links.mentions(message, f"{delimiter}{link}{delimiter}.")
        assert mention.target == message and mention.text == link
    assert not list(links.mentions(message, "see_T-1_here path/_T-1_"))
    assert not list(links.mentions(message, f"{link}*suffix {link}**/extra"))
    assert next(links.mentions(message, "T-1")).target == next(links.relationships(message)).target == links.card("T-1")


def test_decisions_and_review_events_keep_project_and_card(connected, organization, reader_command):
    root = organization["library"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    records = root / "records"
    records.mkdir()
    (records / "0001-build.md").write_text("# Build\n")
    reader_command("edit", "T-1", "--add", "decisions=0001", at="library", output=False)
    reader_command("new", "T", "Deploy", at="library", output=False)
    for project in ("compiler", "library"):
        reader_command("review", "T-1", "report", "--event", "proof", "--head", "HEAD", "--who", "builder",
                       "--body", "See T-1", at=project)
    links = connected()
    first, second = links.card("library:T-1"), links.card("library:T-2")
    decision = links.decision("0001", "library")
    assert next(links.relationships(first)).target == decision
    event = links.review("proof", first)
    assert event != links.review("proof", links.card("T-1"))
    for source in (event, decision):
        assert next(links.mentions(source, "T-1")).target == first
    with pytest.raises(AmbiguousRecord):
        links.review("proof", None)
    with pytest.raises(MissingRecord):
        links.decision("0001")
    with pytest.raises(MissingRecord):
        links.review("proof", second)
    (records / "0001-copy.md").write_text("# Different\n")
    with pytest.raises(SourceUnavailable):
        connected().decision("0001", "library")


def section_record(root, text):
    with (root / "todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "records"\n')
    records = root / "records"
    records.mkdir()
    path = records / "0001-print.md"
    path.write_text(text, encoding="utf8")
    return path


def test_section_identity_survives_clone_and_new_headings(organization, tmp_path):
    import subprocess

    pytest.importorskip("markdown_it")
    from agenda import markdown
    from agenda.references import SectionError

    original = organization["compiler"]
    text = "# Printing\n\n## First\n### Café & tea?!\n## Second\n### Café & tea?!\nPrivate body\n"
    section_record(original / "todo", text)
    subprocess.run(["git", "-C", original, "add", "todo"], check=True)
    subprocess.run(["git", "-C", original, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "commit", "-m", "Add decision"], capture_output=True, check=True)
    clone = original.with_name("clone")
    subprocess.run(["git", "clone", "--local", original, clone], capture_output=True, check=True)
    links = Resolver(Reader(original / "todo"))
    _, first, _, second = markdown.headings(text, markdown.parse(text))
    assert first.key != second.key
    link = links.section_link(links.decision("0001"), second.key)
    assert link.startswith("agenda:section/") and "/d0001/" in link
    assert all(s not in link for s in ("compiler", str(original), "Private", "Café", "Second"))
    # A loose copy without history has no durable project identity.
    loose = tmp_path / "loose"
    assert cli.main(["init", "--dir", str(loose), "--name", "compiler", "--kind", "T=work"]) == 0
    section_record(loose, text)
    unbound = Resolver(Reader(loose))
    with pytest.raises(SectionError, match="Git commit"):
        unbound.section(link)
    with pytest.raises(SectionError, match="Git commit"):
        unbound.section_link(unbound.decision("0001"), second.key)
    path = clone / "todo/records/0001-print.md"
    revised = text.replace("## First", "## Extra\n\n~~~\n## Second\n### Café & tea?!\n~~~\n## First")
    revised = revised.replace("é", "e\u0301")
    path.write_text(revised, encoding="utf8")
    other = Resolver(Reader(clone / "todo"))
    found = other.section(link)
    assert other.heading(found).span[0] == revised.rindex("Cafe")
    assert other.section_link(found.record, found.section) == link
    for change, problem in ((text.replace("Second", "Last"), "renamed"),
                            (text + "### Café & tea?!\n", "Ambiguous")):
        path.write_text(change, encoding="utf8")
        updated = Resolver(Reader(clone / "todo"))
        with pytest.raises(SectionError, match=problem):
            updated.section(link)
        with pytest.raises(SectionError, match=problem):
            updated.section_link(updated.decision("0001"), second.key)
    section_record(organization["library"] / "todo", text)
    with pytest.raises(SectionError, match="outside"):
        Resolver(Reader(organization["library"] / "todo")).section(link)


def test_section_link_resolves_only_the_named_project_in_visible_mail(connected, organization, reader_command):
    pytest.importorskip("markdown_it")
    from agenda import markdown
    from agenda.references import SectionError

    text = "# Print\n\n## Verification\n\nOne proof."
    for alias in ("compiler", "library"):
        section_record(organization[alias] / "todo", text)
    links = connected("library")
    heading, = markdown.headings(text, markdown.parse(text))
    link = links.section_link(links.decision("0001"), heading.key)
    ident = reader_command("mail", "send", "T-1", "--to", "compiler:main", "--office", "studio",
                           "--body", f"See [proof]({link}).", at="library")["id"]
    other = connected()
    message = other.message(ident)
    ref, = other.mentions(message, other.reader.message(ident)["body"])
    assert ref.target.record == other.decision("0001", "library") != other.decision("0001")
    assert ref.target == other.section(link) and "Verification" in other.preview(ref.target)
    for bad in (link + "?x", link + "/T-1", link.replace("d0001/", "d9999/"), "agenda:section/invalid",
                "agenda:section/"):
        broken, = other.mentions(message, bad)
        assert broken.problem and not broken.target
        with pytest.raises(SectionError):
            other.section(bad)
    assert not list(other.mentions(message, "https://example.invalid/" + link))
    standalone = Resolver(Reader(organization["library"] / "todo"))
    with pytest.raises(SectionError, match="outside"):
        standalone.section(link)
    organization["library"].rename(organization["library"].with_name("offline"))
    offline = connected()
    broken, = offline.mentions(offline.card("T-1"), link)
    assert not broken.target and broken.problem == "source unavailable"


def test_real_move_keeps_stub_and_resolves_only_known_folder(connected, reader_command, organization):
    reader_command("move", "T-1", "--to", str(organization["library"] / "todo"), output=False)
    reader_command("new", "T", "Same number locally", output=False)
    links = connected()
    stub = links.card("T-1")
    data = links.reader.card("T-1")
    assert data["status"] == "moved"
    text = dict(cli.split_sections(data["body"]))["Description"]
    onward, = links.mentions(stub, text)
    assert onward.source == stub and onward.relation == "moved"
    assert onward.target == links.card("library:T-2") != links.card("T-2")
    back, = links.mentions(onward.target, links.reader.card("library:T-2")["body"])
    assert back.target == stub
    keyed, = links.mentions(stub, "Moved to library:T-2 on 2026-01-01: show T-2")
    assert keyed.target == onward.target
    local = Resolver(Reader(organization["compiler"] / "todo"))
    unresolved, = local.mentions(local.card("T-1"), text)
    assert unresolved.problem and not unresolved.target
