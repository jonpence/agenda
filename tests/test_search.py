"""Search must see the same project identities and mail audience as the reader."""
from agenda.conversations import Conversations
from agenda.reader import Reader
from agenda.references import Resolver
from agenda.search import SearchIndex


def test_sources_keep_separate_passages_and_declared_edges(organization, reader_command):
    run = reader_command
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as file:
        file.write('\n[decisions]\npath = "records"\n')
    (root / "records").mkdir()
    (root / "records/0001-format.md").write_text("# File format\n\nKeep the delimiter for T-1.")
    run("new", "T", "Report", "--depends", "T-1", "--decisions", "0001",
        "--description", "See T-1 and T-1 again.", "--accept", "Validate T-1", output=False)
    run("new", "T", "Footer", "--relates", "T-1", output=False)
    run("annotate", "T-2", "--title", "Check", "--note", "Sample T-1", output=False)
    run("review", "T-2", "report", "--event", "proof", "--head", "HEAD", "--who", "builder",
        "--body", "Compared T-1")
    run("mail", "init")
    request = run("mail", "send", "T-1", "--to", "review", "--body", "Inspect proof")
    reply = run("mail", "reply", request["id"], "--body", "Confirmed T-1")
    resolver = Resolver(Reader(root))
    threads = Conversations(resolver.reader.threads())
    index = SearchIndex(resolver, threads)
    assert not index.unavailable
    target = resolver.card("T-1")
    edges = index.backlinks(target)
    assert SearchIndex(resolver, threads).backlinks(target) == edges
    assert list(edges) == ["Mentions", "Required by", "Related cards", "Conversations started here"]
    assert len(edges["Mentions"]) == len(set(edges["Mentions"])) == 7
    repeated = [h for h in edges["Mentions"] if h.snippet.startswith("See T-1 and")]
    assert [h.emphasis for h in repeated] == [(4, 7), (12, 15)]
    first, second = map(index.preview, repeated)
    assert first.text == second.text == "See T-1 and T-1 again."
    assert (second.caption, second.span) == ("Mention 2 of 2", (12, 15))
    dependency = index.preview(edges["Required by"][0])
    assert dependency.text == "Depends on T-1\n\n" + first.text
    assert dependency.text[slice(*dependency.span)] == "T-1"
    assert all(h.original[slice(*h.span)] == "T-1" and h.target == target for h in repeated)
    assert all(h.snippet[slice(*h.emphasis)] == "T-1" for h in edges["Mentions"])
    assert edges["Related cards"][0].source == resolver.card("T-3")
    assert edges["Required by"][0].field == "depends:T-1"
    assert edges["Conversations started here"][0].source.id == request["id"]
    assert index.find("0001")[0].source == index.find("delimiter")[0].source == resolver.decision("0001")
    assert index.find("compiler:T-1")[0].source == target
    assert index.find("T-1")[0].source == target
    assert index.find("compared")[0].field == "review:proof"
    assert index.find("sample")[0].source.id == "T-2"
    assert index.preview(index.find("sample")[0]).text == "Sample T-1"
    assert index.preview(index.find("compared")[0]).text == "Compared T-1"
    assert {h.kind for h in index.find("inspect proof")} == {"Thread", "Message"}
    assert {h.kind for h in index.find(request["id"])} == {"Thread", "Message"}
    assert index.find(reply["id"])[0].source == index.find("confirmed")[0].source == resolver.message(reply["id"])


def test_visibility_applies_before_indexing_including_the_root_id(organization, reader_command, tmp_path):
    run = reader_command
    run("office", "init", "studio")
    for name in ("compiler", "library", "editor"):
        run("office", "join", "studio", "--as", name, at=name)
    args = ("--office", "studio")
    hidden = run("mail", "send", "T-1", "--to", "library:main", "--body", "Secret T-1", *args)["id"]
    request = run("mail", "send", "T-1", "--to", "editor:main", "--thread", hidden, "--body", "Check", *args)["id"]
    run("mail", "associate", request, "T-1", *args, at="editor")
    reply = run("mail", "reply", request, "--body", "Unique reply about T-1", *args, at="editor")["id"]

    def snapshot():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and ".git" not in p.parts}

    before = snapshot()
    reader = Reader(organization["editor"] / "todo", office="studio")
    resolver = Resolver(reader)
    index = SearchIndex(resolver, Conversations(reader.threads()))
    assert not index.find("secret") and not index.find(hidden)
    assert not index.find("type:card live-backlinks:>0 OR decision-backlinks:>0")
    assert hidden not in repr(index.records) and hidden not in repr(index.links)
    assert {h.label for h in index.find("check release")} == {"compiler:T-1", "editor:T-1", "library:T-1"}
    assert index.find("library:T-1")[0].source == resolver.card("library:T-1")
    assert index.find("unique reply")[0].source.id == reply
    copied = Resolver(Reader(organization["compiler"] / "todo", office="studio"))
    other_view = SearchIndex(copied, Conversations(copied.reader.threads()))
    hidden_hits = other_view.find("secret")
    assert {h.kind for h in hidden_hits} == {"Thread", "Message"}
    for hit in hidden_hits:
        assert index.preview(hit) is None
    thread = next(h for h in index.find(request) if h.kind == "Thread")
    assert index.preview(thread).text == "Check"
    assert "1 round" in index.preview(thread).title
    for ident in (request, reply):
        hit, = index.find(copied.message_link(ident))
        assert hit.kind == "Message" and hit.source == resolver.message(ident) and not hit.field
        assert index.preview(hit).text == ("Check" if ident == request else "Unique reply about T-1")
    assert not index.find(copied.message_link(hidden))
    assert index.backlinks(resolver.card("editor:T-1"))["Mentions"][0].source.id == reply
    assert index.backlinks(resolver.card("editor:T-1"))["Associated conversations"][0].source.id == request
    assert list(index.backlinks(resolver.card("compiler:T-1"))) == ["Conversations started here"]
    assert snapshot() == before


def test_message_link_never_falls_back_to_text_search_or_a_migrated_copy(organization, reader_command):
    run = reader_command
    run("mail", "init")
    question = run("mail", "send", "T-1", "--to", "review", "--body", "Check")["id"]
    root = organization["compiler"] / "todo"
    original = Resolver(Reader(root))
    link = original.message_link(question)
    run("office", "init", "studio")
    run("office", "join", "studio", "--as", "agenda")
    run("office", "migrate", "studio")
    run("new", "T", "Handoff", "--description", f"See {link} for details.", output=False)
    migrated = Resolver(Reader(root, office="studio"))
    index = SearchIndex(migrated, Conversations(migrated.reader.threads()))
    office_link = migrated.message_link(question)
    assert index.find("agenda:T-1")[0].source == migrated.card("T-1")
    assert index.find(office_link)[0].source == migrated.message(question)
    assert not index.find(link)
    assert not index.find(office_link[:-1])
    assert not index.find(office_link + " " + link)
    assert not index.find(office_link.replace(migrated.office, "0" * 32))
    assert not index.find(office_link.replace("/office/", "/local/"))
    assert not index.find(office_link + "?open=anything")
    assert not index.find(office_link + "\n" + office_link)
    mention, = migrated.mentions(migrated.card("T-1"), link)
    assert mention.problem and not mention.target
    text = f"T-1 ({office_link}) then T-2."
    links = list(migrated.mentions(migrated.card("T-1"), text))
    assert [item.target for item in links] == [migrated.card("T-1"), migrated.message(question), migrated.card("T-2")]
    assert all(text[slice(*item.span)] == item.text for item in links)
    assert not list(migrated.mentions(migrated.card("T-1"), f"https://example.invalid/{office_link} {office_link}/more"))


def test_outside_decision_text_is_not_indexed(organization):
    root = organization["compiler"] / "todo"
    with (root / "todo.toml").open("a", encoding="utf8") as file:
        file.write('\n[decisions]\npath = "../../outside"\n')
    folder = root.parent.parent / "outside"
    folder.mkdir()
    (folder / "0001-private.md").write_text("# Classified\nSee T-1")
    index = SearchIndex(Resolver(Reader(root)), Conversations())
    assert index.unavailable and index.find("check release")
    assert not index.find("classified") and not index.find("0001")
