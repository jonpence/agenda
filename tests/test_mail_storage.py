"""Mailbox races and failures, using independent readers and writers on the same directory."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import pytest

from agenda import mail
from agenda.mail import Mailbox, MailError


@pytest.fixture
def box(tmp_path):
    mailbox = Mailbox(tmp_path, "repo")
    mailbox.init()
    return mailbox


def race(write):
    # Force every writer past any existence check before any one of them can publish.
    gate = Barrier(8, timeout=10)
    publish = mail._publish

    def together(path, record):
        gate.wait()
        return publish(path, record)

    with patch.object(mail, "_publish", together), ThreadPoolExecutor(gate.parties) as pool:
        return list(pool.map(write, range(gate.parties)))


def test_racing_initializers_agree_on_one_mailbox(tmp_path):
    ids = race(lambda _: Mailbox(tmp_path, "repo").init())
    assert set(ids) == {Mailbox(tmp_path, "repo").init()}
    with pytest.raises(MailError):
        Mailbox(tmp_path, "other").init()


def test_only_the_winning_reply_is_delivered(box, tmp_path):
    request = box.send("T-1", "review", "", "Please check")

    def answer(i):
        try:
            return Mailbox(tmp_path, "repo").reply(request["id"], str(i), "Checked")
        except MailError as e:
            assert "already answered" in str(e)
            return None

    winner, = filter(None, race(answer))
    assert [m for m in box.read() if m["reply_to"]] == [winner]


def test_interrupted_write_publishes_nothing_and_does_not_block_retry(box, tmp_path):
    request = box.send("T-1", "review", "", "Please check")

    def interrupt(record, f, **kwargs):
        f.write("{")
        f.flush()
        assert Mailbox(tmp_path, "repo").read() == [request]
        raise OSError("out of space")

    with patch.object(json, "dump", interrupt), pytest.raises(MailError, match="out of space"):
        box.reply(request["id"], "", "Checked")
    assert box.read() == [request]
    box.reply(request["id"], "", "Checked")


def test_reader_remembers_identity_and_init_cannot_adopt_orphaned_messages(box, tmp_path):
    box.send("T-1", "review", "", "Please check")
    manifest = tmp_path / "manifest.json"
    manifest.unlink()
    with pytest.raises(MailError):
        box.read()
    with pytest.raises(MailError):
        Mailbox(tmp_path, "repo").init()
    manifest.write_text(json.dumps(dict(schema=1, key="repo", id="0"*32)), encoding="utf-8")
    with pytest.raises(MailError, match="identity changed"):
        box.read()
    with pytest.raises(MailError, match="wrong mailbox"):
        Mailbox(tmp_path, "repo").read()


@pytest.mark.parametrize("damage", [None, {"id": "../bad"}, {"card": "T-2"}, {"body": []}, {"time": "bad"}])
def test_damaged_reply_is_reported_on_each_poll(box, tmp_path, damage):
    request = box.send("T-1", "review", "", "Please check")
    box.reply(request["id"], "", "Checked")
    path = next(tmp_path.glob("reply-*.json"))
    record = json.loads(path.read_text(encoding="utf-8"))
    path.write_text("{" if damage is None else json.dumps(record | damage), encoding="utf-8")
    for _ in range(2):
        with pytest.raises(MailError):
            box.read()


def test_poll_can_see_reply_first_and_only_reads_each_message_once(box, tmp_path):
    writer = Mailbox(tmp_path, "repo")
    root = writer.send("T-1", "review", "", "Please check")
    request = writer.send("T-1", "review", "", "Check again", thread=root["id"])
    reply = writer.reply(request["id"], "", "Checked")
    with patch.object(mail.os, "listdir", return_value=[next(tmp_path.glob("reply-*.json")).name]):
        assert {m["id"] for m in box.read()} == {root["id"], request["id"], reply["id"]}
    with patch.object(mail, "_load", wraps=mail._load) as load:
        assert len(box.read()) == 3
        assert all(call.args[0].name == "manifest.json" for call in load.call_args_list)
