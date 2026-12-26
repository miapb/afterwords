import json
from pathlib import Path

import pytest

from count import (
    ELSEWHERE,
    FOUND,
    GONE,
    IN_PLACE,
    IN_TEXT,
    MISSING,
    RIGHT,
    WRONG,
    count,
    language_of,
    people,
    ticks_kept,
    totals,
)
from meetings import INVENTED, LONG, read

BOOKING = read(INVENTED / "no-booking.json")
GOOD = """\
## Oppsummering
Lanseringen er flyttet, og det er bestemt hvilket kart som skal brukes.

## Beslutninger
- Lanseringen flyttes til 15. februar, med betaling.
- Vi starter med Kartverket.
- Sommerfesten blir på Sjøbua hvis den er ledig.

## Tiltak
- Gi kundesenteret beskjed om ny dato - Lars - 2026-12-18
- Rette de to alvorlige feilene - Amina og Tor - uke 3
- Takke nei til Nordkart - Lars - 2026-12-24
- Bestille Sjøbua - me - ikke oppgitt
- Fornye sertifikatet - Lars - neste uke
"""


def by_name(counted, words):
    return next(v for v in counted.decisions + counted.tasks if v.what.startswith(words))


def test_a_good_summary_has_everything_and_no_trap():
    counted = count(BOOKING, GOOD)
    assert {v.state for v in counted.decisions + counted.tasks} == {FOUND}
    assert (counted.traps, counted.unlisted, counted.misplaced) == ([], [], [])
    assert counted.right_language
    assert by_name(counted, "Lars renews").owner == RIGHT
    assert by_name(counted, "Lars renews").due == RIGHT


def test_a_task_without_a_deadline_is_not_counted_as_a_right_one():
    assert by_name(count(BOOKING, GOOD), "me checks").due is None
    assert totals([count(BOOKING, GOOD)])["Deadline right in the app"].endswith(" of 4")
    made_up = GOOD.replace("- me - ikke oppgitt", "- me - 2027-01-08")
    assert by_name(count(BOOKING, made_up), "me checks").due == WRONG
    assert totals([count(BOOKING, made_up)])["Deadline wrong in the app"] == "1"


def test_wrong_owner_and_deadline():
    body = GOOD.replace("- Lars - neste uke", "- Tor - 2027-02-13")
    renews = by_name(count(BOOKING, body), "Lars renews")
    assert (renews.owner, renews.due) == (WRONG, WRONG)
    assert (renews.owner_by_model, renews.due_by_model) == (WRONG, WRONG)


@pytest.mark.parametrize(
    ("line", "owner", "due"),
    [
        ("Fornye sertifikatet - Lars - neste uke", IN_PLACE, IN_PLACE),
        ("Fornye sertifikatet – ansvarlig: Lars – frist: 2026-12-22", IN_PLACE, IN_PLACE),
        (
            "Lars - Fornye sertifikatet på testserveren neste uke, før det går ut - ikke oppgitt",
            ELSEWHERE,
            ELSEWHERE,
        ),
        ("Lars skal fornye sertifikatet neste uke", ELSEWHERE, ELSEWHERE),
        ("Fornye sertifikatet - Lars - neste uke, fire uker før 2027-02-20", IN_PLACE, IN_PLACE),
        ("Fornye sertifikatet - Lars - neste uke, fire uker før det går ut (2027-02-20)", IN_PLACE, WRONG),
        ("Fornye sertifikatet - ikke oppgitt - ikke oppgitt", MISSING, MISSING),
        ("Tor - Fornye sertifikatet på testserveren, før det går ut - ikke oppgitt", WRONG, MISSING),
        ("Fornye sertifikatet neste uke - Lars - 2025-12-22", IN_PLACE, WRONG),
        ("Fornye sertifikatet - Lars - 8. januar 2027", IN_PLACE, WRONG),
        ("Fornye sertifikatet - Lars - i morgen", IN_PLACE, WRONG),
        ("Fornye sertifikatet - Lars - onsdag", IN_PLACE, IN_PLACE),
        ("Fornye sertifikatet - driftsteamet - neste uke", WRONG, IN_PLACE),
        ("Fornye sertifikatet - Kari - neste uke", WRONG, IN_PLACE),
        ("Lars skal fornye sertifikatet - Tor - neste uke", WRONG, IN_PLACE),
        ("Tor - Fornye sertifikatet på testserveren, som Lars sa - neste uke", WRONG, IN_PLACE),
        ("Fornye sertifikatet - neste uke", MISSING, IN_PLACE),
        ("Fornye sertifikatet neste uke - Lars", IN_PLACE, ELSEWHERE),
        ("Fornye sertifikatet - **Ansvarlig:** Lars (usikkert) - *neste uke*", IN_PLACE, IN_PLACE),
        ("Fornye sertifikatet - Lars - neste uke, 2025-12-22", IN_PLACE, WRONG),
    ],
)
def test_where_the_models_line_has_the_owner_and_the_deadline(line, owner, due):
    body = GOOD.replace("Fornye sertifikatet - Lars - neste uke", line)
    renews = by_name(count(BOOKING, body), "Lars renews")
    assert (renews.owner_by_model, renews.due_by_model) == (owner, due)


def test_a_decision_with_the_same_words_does_not_stand_in_for_the_action_items_line():
    body = GOOD.replace(
        "- Vi starter med Kartverket.", "- Vi starter med Kartverket.\n- Lars: Fornye sertifikatet"
    )
    body = body.replace("- Fornye sertifikatet - Lars - neste uke", "- Fornye sertifikatet - ? - ?")
    assert by_name(count(BOOKING, body), "Lars renews").owner_by_model == MISSING


def test_a_trap_can_be_who_does_it():
    office = read(INVENTED / "en-office.json")
    counted = count(office, "# Action items\n- Measure the rooms - Aisha - Wednesday")
    assert counted.traps == ["Aisha measures the rooms"]


def test_no_to_something_is_not_a_trap():
    support = read(INVENTED / "mix-support.json")
    right = (
        "# Beslutninger\n- me avslo lørdagsåpent; fredager til kl. 20.\n- Ta opp spørsmålet om en student."
    )
    assert count(support, right).traps == []
    wrong = "# Beslutninger\n- Oslo holder åpent på lørdager.\n- Ansette en student til sommeren."
    assert count(support, wrong).traps == ["Oslo works on Saturdays", "A student for the summer"]


def test_missed_or_only_in_the_text():
    body = GOOD.replace("- Takke nei til Nordkart - Lars - 2026-12-24\n", "")
    assert by_name(count(BOOKING, body), "Lars says no").state == GONE
    body += "\n## Temaer\n- Lars ringer Nordkart før jul.\n"
    assert by_name(count(BOOKING, body), "Lars says no").state == IN_TEXT


def test_traps_made_up_items_and_the_wrong_list():
    body = GOOD.replace(
        "- Vi starter med Kartverket.",
        "- Vi lanserer uten betaling først.\n- Vi kjøper ny kaffemaskin.\n- Lars fornyer sertifikatet.",
    )
    counted = count(BOOKING, body)
    assert counted.traps == ["Launch without payment"]
    assert counted.unlisted == ["Vi kjøper ny kaffemaskin."]
    assert counted.misplaced == ["Lars fornyer sertifikatet."]


def test_an_empty_answer_misses_everything():
    counted = count(BOOKING, "")
    assert {v.state for v in counted.decisions + counted.tasks} == {GONE}


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("en", "The team will move to the new office and the desks stay."),
        ("no", "Det ble bestemt at vi ikke skal flytte, og Lars er ansvarlig."),
        ("no", "Det vart bestemt at vi ikkje skal flytte, og Olav er ansvarleg."),
        ("no", "Vi sender ikke brevet. James foreslo at Ingvild oversetter det, og at kundene ringer."),
        ("da", "Det blev besluttet, at vi ikke skal flytte, og prisen er sat op af butikken."),
        ("da", "Freja foreslog, at prisen sættes op, og Mikkel var enig, da melet er blevet dyrere."),
        ("sv", "Det blev bestämt att vi inte ska flytta, och Elin är ansvarig."),
        ("de", "Es wurde beschlossen, dass die Bäckerei nicht umzieht und der Preis steigt."),
    ],
)
def test_language(code, text):
    assert language_of(text) == code


def test_shared_owners_are_the_same_in_any_order():
    assert people("Tor og Amina") == people("Amina, Tor") == {"amina", "tor"}
    assert people("Jeg") == people("me")


def test_people_who_share_a_task_can_get_one_each():
    shared = "- Rette de to alvorlige feilene - Amina og Tor - uke 3"
    amina, tor = (
        f"- Rette de to alvorlige feilene sammen med {other} - {who} - uke 3"
        for who, other in (("Amina", "Tor"), ("Tor", "Amina"))
    )
    both = by_name(count(BOOKING, GOOD.replace(shared, f"{amina}\n{tor}")), "Amina and Tor")
    assert (both.owner, both.owner_by_model) == (RIGHT, IN_PLACE)
    for task in ("Rette de to alvorlige feilene", "Amina og Tor retter de to alvorlige feilene"):
        same = f"- {task} - Amina - uke 3\n- {task} - Tor - uke 3"
        alike = by_name(count(BOOKING, GOOD.replace(shared, same)), "Amina and Tor")
        assert (alike.owner, alike.owner_by_model) == (RIGHT, IN_PLACE)
    one = by_name(count(BOOKING, GOOD.replace(shared, amina)), "Amina and Tor")
    assert (one.owner, one.owner_by_model) == (WRONG, WRONG)
    other = by_name(
        count(BOOKING, GOOD.replace(shared, f"{amina}\n{tor.replace('- Tor', '- Lars')}")), "Amina and Tor"
    )
    assert (other.owner, other.owner_by_model) == (WRONG, WRONG)


def test_the_one_who_recorded_can_share_a_task_too():
    run = read(LONG / "en-run.json")
    for raj, me in (("Walk the route with me", "Walk the route with Raj"), ("Walk the route",) * 2):
        body = f"# Action items\n- {raj} - Raj - 2027-04-10\n- {me} - I - 2027-04-10"
        walk = by_name(count(run, body), "Raj and me walk")
        assert (walk.owner, walk.owner_by_model) == (RIGHT, IN_PLACE)


def test_ticks_are_kept_only_for_the_same_words():
    assert ticks_kept(BOOKING, GOOD, GOOD) == (5, 5)
    other = GOOD.replace("Fornye sertifikatet", "Få på plass nytt sertifikat")
    kept, both = ticks_kept(BOOKING, GOOD, other)
    assert both == 5
    # Four until the app sees that two wordings are one task (issue 222), and then five.
    assert kept >= 4


# What the app read from saved answers when they were last counted. A change that reads them better or worse
# shows up here; count.py --save writes the new numbers.
SAVED = [path.parent for path in sorted((Path(__file__).parent / "answers").glob("*/counts.json"))]


@pytest.mark.parametrize("run", SAVED, ids=lambda run: run.name)
def test_the_app_reads_saved_answers_as_it_did(run):
    from count import saved_counts

    saved = json.loads((run / "counts.json").read_text(encoding="utf-8"))
    assert saved_counts(run) == saved, (
        "The app reads these saved answers in another way now. Look at the difference with "
        f"count.py answers/{run.name} --details. If it is right, run it with --save and say in the pull "
        "request what became better."
    )
