"""Local evidence is scoped to the owning checkout and revision."""
import os
import subprocess

import pytest

from agenda import evidence, reviews
from agenda.reader import Reader, SourceUnavailable


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                          cwd=root, check=True, capture_output=True, encoding="utf8").stdout.strip()


def test_literal_local_objects_in_the_selected_checkout(organization, reader_command, monkeypatch):
    root = organization["library"]
    path = "a file [1].txt"
    (root / path).write_text("first\nsecond\n", encoding="utf8")
    git(root, "add", ".")
    git(root, "commit", "-m", "Original version")
    revision = git(root, "rev-parse", "HEAD")
    (root / path).write_text("third\n", encoding="utf8")
    (organization["compiler"] / path).write_text("local\n", encoding="utf8")
    reader_command("office", "init", "studio")
    for alias in ("compiler", "library"):
        reader_command("office", "join", "studio", "--as", alias, at=alias)
    reader = Reader(organization["compiler"] / "todo", office="studio")
    assert reader.file_text(path) == "local\n"
    assert reader.file_text(path, "library") == "third\n"
    execute = subprocess.run
    calls = []

    def inspect(cmd, **kwargs):
        if "cat-file" in cmd or "ls-tree" in cmd or "diff-tree" in cmd:
            assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
            assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
            assert not kwargs.get("shell") and "--filters" not in cmd
            calls.append(cmd)
        return execute(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", inspect)
    assert reader.file_text(path, "library", revision=revision) == "first\nsecond\n"
    assert reader.revision(revision, "library")["paths"] == [path]
    assert calls
    with pytest.raises(SourceUnavailable):
        reader.revision(revision)
    for value in ("--help", "HEAD", revision + ":file", "a"*40):
        with pytest.raises(SourceUnavailable):
            reader.file_text(path, "library", revision=value)
    assert (root / path).read_text() == "third\n"


def test_reject_unsafe_or_oversized_files(organization):
    root = organization["compiler"]
    (root / "large").write_bytes(b"x"*(evidence.MAX_BYTES+1))
    (root / "binary").write_bytes(b"abc\0")
    (root / "other").write_bytes(b"\xff")
    reader = Reader(root / "todo")
    for name in ("../library/todo/T-1.md", r"..\library\todo\T-1.md", str(root / "todo/T-1.md"),
                 "//server/share", "file:///test", "C:local", "name:stream", "NUL", ".git/config",
                 "todo", "large", "binary", "other"):
        with pytest.raises(SourceUnavailable):
            reader.file_text(name)
    with pytest.raises(SourceUnavailable):
        reader.revision("HEAD")


def test_directory_link_cannot_escape_through_files_decisions_or_reviews(organization):
    root = organization["compiler"]
    outside = organization["library"] / "todo"
    link = root / "todo/reviews"
    if os.name == "nt":
        # The isolated runner deliberately excludes the user's PATH.
        shell = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command",
                        "New-Item -ItemType Junction -Path $env:LINK_PATH -Target $env:LINK_TARGET"],
                       env=dict(os.environ, LINK_PATH=str(link), LINK_TARGET=str(outside)),
                       capture_output=True, check=True)
    else:
        link.symlink_to(outside, target_is_directory=True)
    with (root / "todo/todo.toml").open("a", encoding="utf8") as config:
        config.write('\n[decisions]\npath = "reviews"\n')
    reader = Reader(root / "todo")
    with pytest.raises(SourceUnavailable):
        reader.file_text("todo/reviews/T-1.md")
    with pytest.raises(SourceUnavailable):
        reader.decision_texts()
    with pytest.raises(SourceUnavailable):
        reader.review_events("T-1")


def test_link_in_a_commit_is_never_read_as_a_source_file(organization):
    root = organization["compiler"]
    obj = git(root, "hash-object", "-w", "todo/T-1.md")
    git(root, "update-index", "--add", "--cacheinfo", f"120000,{obj},pointer")
    git(root, "commit", "-m", "Add link")
    with pytest.raises(SourceUnavailable):
        Reader(root / "todo").file_text("pointer", revision=reviews.resolve(root, "HEAD"))
