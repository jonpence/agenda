"""An office in a disposable directory, with no remote or real correspondence."""
from uuid import uuid4

import pytest

from agenda.office_store import OfficeError, validate


def project(name):
    return dict(alias=name, id=uuid4().hex)


def test_graph_rejects_clock_independent_forks_cycles_and_activity_after_resolution():
    p = project("compiler")
    box = dict(id=uuid4().hex, project=p["id"], name="main")
    ident = uuid4().hex
    question = dict(id=ident, kind="request", source=box["id"], target=box["id"], card="T-1",
                    thread=ident, previous="", request="", body="review", who="", base="", head="",
                    time="2026-01-01T00:00:00+00:00")
    note = dict(question, id=uuid4().hex, kind="say", request=ident, previous=ident)
    answer = dict(note, id=uuid4().hex, kind="reply", previous=note["id"])

    def check(*messages):
        validate({p["id"]: p}, {box["id"]: box}, {m["id"]: m for m in messages})

    check(answer, note, question)
    for invalid in [dict(answer, previous=ident), dict(answer, kind="say", previous=answer["id"]),
                    dict(answer, base="missing"), dict(answer, source=uuid4().hex)]:
        with pytest.raises(OfficeError):
            check(question, note, invalid)
    with pytest.raises(OfficeError):
        check(question, note, answer, dict(note, id=uuid4().hex, previous=answer["id"]))
