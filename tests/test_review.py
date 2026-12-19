"""Review history is portable. Reconstruct it without the author's session or a mailbox."""
import json
import subprocess

import pytest

from agenda import cli


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           "-c", "core.autocrlf=false", *args], cwd=root, check=True,
                          capture_output=True, encoding="utf8").stdout.strip()


@pytest.fixture
def run(tmp_path, capsys):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")

    def invoke(cmd, *args, at=root, rc=0):
        status = cli.main([cmd, "--dir", str(at / "todo"), *args])
        output = capsys.readouterr()
        assert status == rc, (output.out, output.err)
        return output.err if rc == 2 else output.out

    invoke.root = root
    invoke("init", "--name", "example", "--kind", "T=work")
    invoke("new", "T", "Parse large files")
    git(root, "add", "todo")
    git(root, "commit", "-m", "base")
    (root / "parser.py").write_text("limit = 20\n")
    git(root, "add", "parser.py")
    git(root, "commit", "-m", "parser")
    return invoke


def test_handwritten_review_can_be_read_without_git_objects(run):
    folder = run.root / "todo/reviews/T-1"
    folder.mkdir(parents=True)
    events = [
        ('report', 'author', 'head = "' + 'a' * 40 + '"', 'Reported 8 ms per file.'),
        ('round', 'reviewer', 'base = "' + 'b' * 40 + '"\nhead = "' + 'a' * 40 +
         '"\nscope = "Parser"\nchecks = "Small files passed"\nomitted = "Large test on another branch"',
         'Large files unverified.'),
        ('correct', 'author', 'target = "e1"', 'Correction: 18 ms per file.'),
    ]
    for index, (kind, who, fields, body) in enumerate(events, 1):
        after = [f"e{index - 1}"] if index > 1 else []
        (folder / f"e{index}.md").write_text(
            f'+++\nid = "e{index}"\ncard = "T-1"\nkind = "{kind}"\nwho = "{who}"\n'
            f'after = {json.dumps(after)}\n{fields}\n+++\n\n{body}\n')
    run("check")
    result = json.loads(run("review", "T-1", "--format", "json"))
    assert result["coverage"][0]["result"] == "unknown"
    assert [e["id"] for e in result["events"]] == ["e1", "e2", "e3"]
    text = run("review", "T-1")
    assert all(phrase in text for phrase in ("8 ms", "18 ms", "another branch", "author", "reviewer", "e1"))



def event(run, kind, ident, body, *fields, who="reviewer", rc=0):
    return run("review", "T-1", kind, "--event", ident, "--body", body, "--who", who, *fields, rc=rc)


def review(run, ident="round1", who="reviewer", head="HEAD", base="HEAD^"):
    event(run, "round", ident, "Boundary case needs checking.", "--head", head, "--base", base,
          "--scope", "Parser limits", "--checks", "Small files passed", "--omitted", "Long run", who=who)


def finding(run, ident="limit"):
    event(run, "finding", ident, "Input of 21 bytes fails", "--round", "round1", "--file", "parser.py",
          "--line", "1", "--severity", "high", "--expected", "Accept up to 32 bytes")


def history(run, *flags, **kwargs):
    return json.loads(run("review", "T-1", "--format", "json", *flags, **kwargs))


def test_a_fresh_clone_can_recover_reports_rounds_fix_rechecks_and_integration(run, tmp_path):
    root = run.root
    first = git(root, "rev-parse", "HEAD")
    base = git(root, "rev-parse", "HEAD^")
    event(run, "report", "metrics", "8 ms", "--head", "HEAD", who="builder")
    review(run)
    finding(run)
    finding(run, "scope")
    event(run, "dismiss", "dismissal", "Outside the specification", "--finding", "scope")
    event(run, "correct", "timing", "18 ms after warmup", "--target", "metrics", who="builder")
    assert history(run)["coverage"][0]["result"] == "exact"
    (root / "parser.py").write_text("limit = 32\n")
    git(root, "commit", "-am", "raise limit")
    fixed = git(root, "rev-parse", "HEAD")
    event(run, "fix", "fix1", "Changed limit", "--finding", "limit", "--head", fixed, who="builder")
    assert history(run)["findings"][0]["status"] == "awaiting recheck"
    assert history(run)["coverage"][0]["paths"] == ["parser.py"]
    event(run, "recheck", "failed", "Boundary still fails", "--finding", "limit", "--head", fixed, "--result", "fail")
    review(run, "round2", "second-reviewer", base=base)
    summary = json.loads(run("show", "T-1", "--format", "json"))[0]["review"]
    assert summary["open"] == ["limit"] and summary["latest_head"] == fixed
    assert "open findings: limit" in run("show", "T-1", "--brief")
    event(run, "recheck", "pass", "Retested correct fixture", "--finding", "limit", "--head", fixed,
          "--result", "pass", who="second-reviewer")
    event(run, "merge", "landed", "Integrated", "--round", "round2", "--head", fixed, "--base", first,
          "--checks", "Suite passed", "--omitted", "Load test", who="integrator")
    git(root, "add", "todo/reviews")
    git(root, "commit", "-m", "record reviews")
    clone = tmp_path / "fresh"
    git(tmp_path, "clone", "--no-hardlinks", str(root), str(clone))
    assert not (clone / ".git/agenda").exists()
    run("check", at=clone)
    result = history(run, at=clone)
    assert result["rounds"] == 2 and not result["open"]
    assert [e["status"] for e in result["findings"]] == ["verified", "dismissed"]
    assert result["coverage"][1]["result"] == "exact"
    assert result["coverage"][1]["base"]["result"] == "changed"
    assert result["events"][0]["head"] == first
    text = run("review", "T-1", "--format", "markdown", at=clone)
    for phrase in ("corrected by timing", "18 ms", "Boundary still fails", "Outside the specification",
                   "second-reviewer", "Long run", "Load test", fixed, first):
        assert phrase in text
    changed = history(run, "--candidate", "HEAD", at=clone)["coverage"][1]
    assert changed["result"] == "changed" and "git diff" in changed["diff"]
    assert all(path.startswith("todo/reviews/") for path in changed["paths"])


def test_squash_and_merge_resolution_are_compared_by_contents(run):
    root = run.root
    git(root, "checkout", "-b", "topic")
    (root / "parser.py").write_text("limit = 40\n")
    git(root, "commit", "-am", "raise")
    review(run)
    git(root, "checkout", "main")
    git(root, "merge", "--squash", "topic")
    git(root, "commit", "-m", "squash parser changes")
    compare = history(run, "--candidate", "HEAD", "--base", "HEAD^")["coverage"][0]
    assert compare["result"] == "identical tree" and compare["base"]["result"] == "exact"
    git(root, "merge", "--no-ff", "--no-commit", "topic")
    (root / "parser.py").write_text("limit = 30\n")
    git(root, "commit", "-am", "resolve differently")
    event(run, "merge", "merge1", "Integrated", "--round", "round1", "--base", "HEAD^", "--head", "HEAD",
          "--checks", "Build passed", "--omitted", "Boundary")
    assert history(run)["coverage"][0]["paths"] == ["parser.py"]


def test_bad_events_are_refused_before_publication_and_hand_edits_are_checked(run):
    review(run)
    finding(run)
    folder = run.root / "todo/reviews/T-1"
    original = (folder / "round1.md").read_bytes()
    event(run, "report", "round1", "duplicate", "--head", "HEAD", rc=2)
    event(run, "fix", "unknown", "No such finding", "--finding", "missing", "--head", "HEAD", rc=2)
    event(run, "dismiss", "empty", " ", "--finding", "limit", rc=2)
    event(run, "fix", "bad", "Wrong kind", "--finding", "round1", "--head", "HEAD", rc=2)
    event(run, "fix", "bad", "Missing revision", "--finding", "limit", "--head", "not-a-ref", rc=2)
    event(run, "merge", "bad", "Wrong parent", "--round", "round1", "--base", "HEAD", "--head", "HEAD",
          "--checks", "Build", "--omitted", "None", rc=2)
    assert (folder / "round1.md").read_bytes() == original and len(list(folder.glob("*.md"))) == 2
    path = folder / "round1.md"
    path.write_text(path.read_text().replace("after = []", 'after = ["limit"]'))
    assert "cycle" in run("check", rc=1)
    path.write_bytes(original)
    path.unlink()
    assert "missing event" in run("check", rc=1)


def test_move_copies_reviews_with_original_ids_and_preserves_the_stub(run, tmp_path):
    review(run)
    finding(run)
    target = tmp_path / "destination"
    run("init", "--name", "target", "--kind", "T=work", at=target)
    run("new", "T", "existing", at=target)
    args = ("move", "T-1", "--to", str(target / "todo"))
    assert "2 review event" in run(*args, "--dry-run")
    assert not (target / "todo/reviews").exists()
    run(*args)
    result = json.loads(run("review", "T-2", "--format", "json", at=target))
    assert result["events"][0]["card"] == "T-1" and result["open"] == ["limit"]
    assert "Moved to T-2" in run("show", "T-1")
    assert history(run)["open"] == ["limit"]
    run("check")
    run("check", at=target)


def test_concurrent_conflicting_dispositions_remain_open(run):
    review(run)
    finding(run)
    event(run, "dismiss", "left", "Spec changed", "--finding", "limit")
    event(run, "fix", "right", "Change landed", "--finding", "limit", "--head", "HEAD")
    path = run.root / "todo/reviews/T-1/right.md"
    path.write_text(path.read_text().replace('after = ["left"]', 'after = ["limit"]'))
    assert history(run)["findings"][0]["status"] == "conflicting outcomes"
    event(run, "recheck", "last", "Verified both", "--finding", "limit", "--head", "HEAD", "--result", "pass")
    assert history(run)["open"] == []



def test_no_implicit_author_or_file_import_and_existing_cards_stay_unchanged(run, monkeypatch):
    root = run.root
    before = (root / "todo/T-1.md").read_bytes()
    assert "review" not in json.loads(run("show", "T-1", "--format", "json"))[0]
    monkeypatch.setenv("AGENDA_WHO", "local-only")
    monkeypatch.chdir(root)
    args = ("review", "T-1", "report", "--head", "HEAD", "--body", "parser.py")
    assert "who" in run(*args, rc=2)
    result = json.loads(run(*args, "--who", "builder", "--format", "json"))
    assert result["body"] == "parser.py" and result["who"] == "builder"
    assert (root / "todo/T-1.md").read_bytes() == before
    assert "local-only" not in run("review", "T-1")
    run("new", "T", "Other")
    path = root / "todo/reviews/T-2"
    path.mkdir()
    name = result["id"] + ".md"
    (path / name).write_bytes((root / "todo/reviews/T-1" / name).read_bytes())
    assert "duplicate review id" in run("check", rc=1)


def test_independent_worktrees_can_add_rounds_without_editing_the_same_file(run, tmp_path):
    root = run.root
    other = tmp_path / "independent"
    git(root, "worktree", "add", "-b", "second", str(other))
    review(run)
    run("review", "T-1", "round", "--event", "round2", "--who", "other-reviewer", "--head", "HEAD",
        "--base", "HEAD^", "--scope", "Parser", "--checks", "Unit tests", "--omitted", "Load test",
        "--body", "Small samples passed", at=other)
    for checkout in (root, other):
        git(checkout, "add", "todo/reviews")
        git(checkout, "commit", "-m", "review")
    git(root, "merge", "--no-edit", "second")
    run("check")
    assert [r["id"] for r in history(run)["events"]] == ["round1", "round2"]


def test_handwritten_dismissal_needs_a_reason(run):
    review(run)
    finding(run)
    event(run, "dismiss", "out", "Covered elsewhere", "--finding", "limit")
    path = run.root / "todo/reviews/T-1/out.md"
    path.write_text(path.read_text().replace("Covered elsewhere", " "))
    assert "nonempty body" in run("check", rc=1)
