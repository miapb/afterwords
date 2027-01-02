from types import SimpleNamespace

from meetings import INVENTED, read
from where import AS_WRITTEN, MADE_WRONG, as_segments, ask, count, made_wrong, notes_of, totals

BOOKING = read(INVENTED / "no-booking.json")
SUMMARY = """## Beslutninger
- Lansering 15. februar med betaling.

## Oppgaver
- Gi kundesenteret ny dato - Lars - 2026-12-18
- Fornye sertifikatet på testserveren - Lars - neste uke
- Si nei til Nordkart - Tor - 2026-12-24
- Vaske kaffemaskinen - Tor - ikke oppgitt
"""


def line(words):
    return next(i for i, (_, text) in enumerate(BOOKING.lines) if words in text)


def test_the_known_answers_say_which_owners_and_days_are_right():
    _, centre, certificate, nordkart, coffee = notes_of(BOOKING, SUMMARY)
    assert (centre.right_owner, centre.right_day) == (True, True)
    assert (certificate.right_owner, certificate.right_day) == (True, True)
    assert (nordkart.right_owner, nordkart.right_day) == (False, True)
    assert (coffee.right_owner, coffee.right_day) == (None, None)


def test_every_right_task_gets_one_wrong_part():
    asked = notes_of(BOOKING, SUMMARY)
    wrong = made_wrong(BOOKING, asked)
    assert [(a.right_owner, a.right_day).count(False) for a in wrong] == [0, 1, 1, 1, 0]
    for before, after in zip(asked, wrong, strict=True):
        assert after.note.text == before.note.text
        assert (after.right_owner is not False) or after.note.owner != "Lars"


def test_the_model_is_asked_as_by_the_app_and_its_lines_are_counted():
    sent = []

    def complete(system, user, room):
        sent.append(user)
        said = ("da sier vi 15.", "Det kan jeg gjøre", "i løpet av neste uke", "jeg ringer dem før jul")
        rows = [*map(line, said), None]
        return "\n".join(f"{i}: {0 if at is None else at + 1}" for i, at in enumerate(rows, 1))

    engine = SimpleNamespace(complete=complete, input_limit=lambda room: 100_000)
    asked = notes_of(BOOKING, SUMMARY)
    counted = {}
    for kind, notes in ((AS_WRITTEN, asked), (MADE_WRONG, made_wrong(BOOKING, asked))):
        counted[kind], _ = count(BOOKING, notes, ask(engine, BOOKING, notes))
    assert "2: Task: Gi kundesenteret ny dato - Lars - 2026-12-18" in sent[0]
    assert sent[0].count("\n") > len(as_segments(BOOKING))
    shown = totals(counted)
    assert shown["Tasks that no line shows"] == "1 of 4"
    assert shown["Right owners marked by mistake"] == "0 of 2"
    assert shown["Wrong owners marked"] == "1 of 1"
    assert shown["Right days marked by mistake"] == "0 of 3"
    assert shown["Without an answer"] == "0"
    counted[AS_WRITTEN], _ = count(BOOKING, asked, {})
    assert totals(counted)["Without an answer"] == "5"
