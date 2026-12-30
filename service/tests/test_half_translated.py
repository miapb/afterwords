"""Free models translate half of "not stated", or its words one by one: "ikke stated" and "nicht gestellt"."""

from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.action_items import extract
from meetingnotes.db.connection import connect
from test_deleted_items import edit, shown
from test_first_me import listed, meeting_as_left_by
from test_summary_words import read_by_0_3_1

DAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Kari", "Lena Berg"})

# The language, what the task says, and what models write, or can write, for "not stated" in it.
WRITTEN = [
    ("en", "Call the electrician", ["not oppgitt", "not provided", "not defined"]),
    ("nb", "Ringe elektrikeren", ["ikke stated", "**Ikke specified.**", "ikke stilt", "ikke oppgis"]),
    ("nn", "Ringje elektrikaren", ["ikkje stated", "ikkje sagt"]),
    ("sv", "Ringa elektrikern", ["inte stated", "ej stated", "inte tilldelat"]),
    ("da", "Ringe til elektrikeren", ["ikke mentioned", "ikke udtalt"]),
    ("de", "Den Elektriker anrufen", ["nicht stated", "nicht gestellt", "nicht vergeben"]),
    ("fr", "Appeler l'électricien", ["non stated", "non déclaré", "pas dit"]),
    ("nl", "De elektricien bellen", ["niet stated", "niet gesteld", "niet gezegd"]),
]
ONE_BY_ONE = [(task, missing) for _, task, said in WRITTEN for missing in said]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


def read(line: str) -> tuple[str, str | None, str | None]:
    (item,) = extract(f"## Action items\n{line}", DAY, KNOWN).items
    return item.task, item.owner, item.due_text


@pytest.mark.parametrize("task, missing", ONE_BY_ONE)
def test_half_translated_words_are_no_owner_and_no_deadline(task, missing):
    assert read(f"- {task} - {missing} - {missing}") == (task, None, None)
    assert read(f"- {task} - Kari - {missing}") == (task, "Kari", None)
    assert read(f"- {task} - {missing} - 18.12.2026") == (task, None, "18.12.2026")
    table = "| Task | Owner | Deadline |\n|---|---|---|\n"
    assert read(f"{table}| {task} | {missing} | {missing} |") == (task, None, None)


@pytest.mark.parametrize(
    "due",
    [
        *("week 3 (date not stated)", "last Friday in May (date not stated)", "Wednesday (not stated)"),
        *("uke 3 (dato ikke stated)", "Freitag (nicht stated)", "vrijdag (niet gesteld)", "neste uke"),
        *("not before Friday", "ikke før fredag", "nicht dringend", "niet voor vrijdag", "pas avant jeudi"),
    ],
)
def test_a_real_deadline_stays_as_it_is(due):
    assert read(f"- Call the electrician - Kari - {due}") == ("Call the electrician", "Kari", due)


@pytest.mark.parametrize(
    "missing",
    ["ikke stated", "ikkje sagt", "inte stated", "nicht stated", "non stated", "niet gezegd", "not oppgitt"],
)
def test_lines_that_say_so_are_action_items_under_any_heading(missing):
    # A name that only the lines tell about: an earlier version did not see that these are tasks.
    summary = f"## Weather\n- Rain\n\n## Loose ends\n- Bake the cake - Oskar - {missing}\n"
    found = extract(summary, DAY, KNOWN).items
    assert [(i.task, i.owner, i.due_text) for i in found] == [("Bake the cake", "Oskar", None)]
    assert extract(summary, DAY, KNOWN, version=5).items == []


# With a deadline that none of the versions before knew as nothing.
TWO = "## Action items\n- Call the electrician - Kari - ikke stated\n- Order the cake - Kari - ikke stated"


@pytest.mark.parametrize("version", [3, 4, 5])
@pytest.mark.parametrize("missing", ["ikke stated", "nicht gestellt", "niet gesteld", "inte stated"])
def test_an_older_meeting_gets_this_and_keeps_what_the_person_did(conn, version, missing):
    lines = [
        f"Call the electrician - Kari - {missing}", f"Order the cake - Lena Berg - {missing}",
        f"Send the invoice - Kari - {missing}", f"Book the room - Kari - {missing}",
        "Write the invitation - Kari - Friday",
    ]
    body = "## Action items\n" + "\n".join(f"- {line}" for line in lines)
    meeting = meeting_as_left_by(version, conn, body)
    call, cake, invoice, room, invitation = listed(conn, meeting)
    assert call.due_text == missing
    store.update_action_item(conn, meeting, call.id, done=True)
    store.update_action_item(conn, meeting, cake.id, task="Order two cakes", due_text="Thursday")
    store.delete_action_item(conn, meeting, room.id)
    typed = store.add_action_item(conn, meeting, task="Buy candles", owner="Kari")
    ticked_at = listed(conn, meeting)[0].done_at

    assert store.backfill_action_items(conn) == 1 and store.backfill_action_items(conn) == 0
    now = {item.id: item for item in listed(conn, meeting)}
    assert set(now) == {call.id, cake.id, invoice.id, invitation.id, typed.id}
    assert (now[call.id].done, now[call.id].done_at, now[call.id].due_text) == (True, ticked_at, None)
    assert (now[cake.id].task, now[cake.id].due_text) == ("Order two cakes", "Thursday")
    assert (now[invoice.id].owner, now[invoice.id].due_text, now[invoice.id].done) == ("Kari", None, False)
    assert (now[invitation.id].due_text, now[typed.id].owner) == ("Friday", "Kari")


def test_the_tick_stays_when_the_next_summary_says_it_in_full(conn):
    meeting = meeting_as_left_by(5, conn, TWO)
    store.update_action_item(conn, meeting, listed(conn, meeting)[0].id, done=True)
    # The meeting gets a new summary before the app has read the older one again.
    store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None,
        body_markdown=TWO.replace("ikke stated", "ikke oppgitt"),
    )
    assert shown(conn, meeting) == ["Call the electrician - Kari [x]", "Order the cake - Kari"]


def test_what_the_person_deleted_stays_away_after_an_edit(conn):
    meeting = meeting_as_left_by(5, conn, TWO)
    store.delete_action_item(conn, meeting, listed(conn, meeting)[0].id)
    assert store.backfill_action_items(conn) == 1
    edit(conn, meeting, f"{TWO}\n- Buy candles")
    assert shown(conn, meeting) == ["Order the cake - Kari", "Buy candles"]


@pytest.mark.parametrize("version", [3, 4, 5])
def test_an_older_meeting_gets_the_items_it_missed(conn, version):
    body = "## Weather\n- Rain\n\n## Loose ends\n- Den Elektriker anrufen - Oskar - nicht stated"
    meeting = meeting_as_left_by(version, conn, body)
    assert listed(conn, meeting) == []
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Den Elektriker anrufen - Oskar"]


@pytest.mark.parametrize("is_ticked", [False, True])
def test_an_item_that_only_says_so_goes_unless_the_person_ticked_it(conn, is_ticked):
    meeting = meeting_as_left_by(5, conn, "## Action items\n- Ikke stated\n- Order the cake - Kari - Friday")
    assert shown(conn, meeting) == ["Ikke stated", "Order the cake - Kari - Friday"]
    if is_ticked:
        store.update_action_item(conn, meeting, listed(conn, meeting)[0].id, done=True)
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Ikke stated [x]"] * is_ticked + ["Order the cake - Kari - Friday"]


def test_a_request_that_nobody_made_is_no_action_item():
    # "Nicht gestellt" is written for "not stated" too, but alone it does not tell what the lines are.
    summary = "## Zusammenfassung\n- Text\n\n## Anträge im Überblick\n- Antrag - Keller - nicht gestellt"
    assert extract(summary, DAY, KNOWN).items == []


@pytest.mark.parametrize("version", [3, 4, 5])
@pytest.mark.parametrize(
    "line, now",
    [
        ("Send the offer (Kari, nicht gestellt)", "Send the offer - Kari"),
        ("Send the offer (ikke stated, Friday)", "Send the offer - Friday"),
    ],
)
def test_an_older_meeting_gets_a_line_that_was_a_sentence_then(conn, version, line, now):
    body = f"## Action items\n- Order the cake - Kari - Friday\n\n{line}"
    meeting = meeting_as_left_by(version, conn, body)
    assert shown(conn, meeting) == ["Order the cake - Kari - Friday"]
    store.add_speaker(conn, meeting, "Kari")
    store.update_action_item(conn, meeting, listed(conn, meeting)[0].id, done=True)
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Order the cake - Kari - Friday [x]", now]


@pytest.mark.parametrize("version", [3, 4, 5])
def test_a_name_that_was_the_deadline_is_the_owner_now(conn, version):
    meeting = meeting_as_left_by(version, conn, "## Action items\n- Send the offer - ikke stated - Kari")
    store.add_speaker(conn, meeting, "Kari")
    (item,) = listed(conn, meeting)
    assert (item.owner, item.due_text) == (None, "Kari")
    store.update_action_item(conn, meeting, item.id, done=True)
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Send the offer - Kari [x]"]


@pytest.mark.parametrize("words", ["ikke stated", "nicht gestellt", "non précisé", "niet gesteld"])
def test_a_tick_from_0_3_1_stays_on_its_own_line(conn, words):
    # 0.3.1 kept only "Kari" of each line. The last one was deleted.
    body = (
        "## Action items\n- Kari - Order the chairs - ikke oppgitt\n"
        f"- Kari - Call the baker - {words}\n- Kari - Send the list - Friday"
    )
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    store.add_speaker(conn, meeting, "Kari")
    read_by_0_3_1(conn, meeting, body, ("Kari", None, None, 1), ("Kari", None, words, 0))
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Order the chairs - Kari [x]", "Call the baker - Kari"]


def test_a_tick_from_0_3_1_stays_on_its_own_line_when_two_say_the_same_now(conn):
    lines = ["Call the baker - ikke stated - ikke stated", "Call the baker - ikke oppgitt - nicht gestellt"]
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    body = "## Action items\n" + "\n".join(f"- {line}" for line in lines)
    # The first was deleted and the second ticked.
    read_by_0_3_1(conn, meeting, body, ("Call the baker", None, "nicht gestellt", 1))
    assert store.backfill_action_items(conn) == 1
    assert shown(conn, meeting) == ["Call the baker [x]"]
    rows = conn.execute("SELECT read_from FROM action_items WHERE meeting_id = ?", (meeting,)).fetchall()
    assert [row["read_from"].strip() for row in rows] == lines[1:]
