import io
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from importlib import resources

import pytest
from fastapi.testclient import TestClient

from fakes import FakeEngine, FakeTranscriber, make_ctx, queue_meeting
from meetingnotes import api, cli, decisions, jobqueue, store
from meetingnotes.core import search
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment

TOKEN = "test-token-0123456789abcdef"


def test_plain_line_prefers_first_match_and_keeps_cross_line_fallback():
    markdown = "## First plan\n\n- **Second** plan"
    assert search.plain_line(markdown, [("plan",)]) == "First plan"
    assert search.plain_line(markdown, [("plan", "second")]) == "First plan Second plan"


def new_meeting(conn, title="Sync", started_at="2026-03-02T09:00:00+00:00", **fields):
    fields = {"space": "work", "engine": "claude_api"} | fields
    return store.create_meeting(conn, title=title, started_at=started_at, **fields)


def add_summary(conn, meeting_id, body):
    store.add_summary(conn, meeting_id, engine="e", model="m", template_id=None, body_markdown=body)


def lines(*texts, speaker="me"):
    return [Segment(i * 1000, i * 1000 + 900, text, "mic", speaker) for i, text in enumerate(texts)]


def find(conn, query, **filters):
    phrases = search.parse_query(query)
    return store.search(conn, phrases, **filters) if phrases else None


def found_ids(conn, query, **filters):
    page = find(conn, query, **filters)
    return [m.id for m, _, _ in page.meetings] if page else []


def index_rows(conn):
    """Rows held by the indexes themselves (not the source tables), per index."""
    counts = {}
    for name in store.SEARCH_INDEXES:
        counts[name] = conn.execute(f"SELECT COUNT(*) FROM {name}_docsize").fetchone()[0]
    return counts


# Query parsing


def test_parse_query_keeps_words_and_quoted_phrases_only():
    assert search.parse_query('Budsjett "neste uke" møte') == [("budsjett",), ("neste", "uke"), ("møte",)]
    assert search.parse_query("  ") == []
    assert search.parse_query('*** :: () "" -- 🎉') == []


def test_parse_query_reads_an_unbalanced_quote_as_a_phrase_to_the_end():
    assert search.parse_query('plan "for øya') == [("plan",), ("for", "øya")]


def test_parse_query_limits_length_and_term_count():
    assert len(search.parse_query("ord " * 500)) == search.MAX_TERMS
    long_word = "a" * 1000
    assert search.parse_query(long_word) == [("a" * search.MAX_QUERY_CHARS,)]


def test_match_expression_quotes_every_word_and_matches_prefixes():
    phrases = search.parse_query('summary:x AND (OR NEAR "a b')
    expected = '"summary"* AND "x"* AND "and"* AND "or"* AND "near"* AND "a b"*'
    assert search.match_expression(phrases) == expected
    assert search.match_expression([]) is None


def test_snippet_marks_matching_words_by_prefix_and_case():
    parts = search.snippet("Vi drar til Ørsta og øya i morgen", [("ørst",), ("øya",)])
    assert [(p.text, p.match) for p in parts] == [
        ("Vi drar til ", False), ("Ørsta", True), (" og ", False), ("øya", True), (" i morgen", False)
    ]
    assert [p.text for p in search.snippet("ingen treff her", [("oya",)])] == ["ingen treff her"]


def test_snippet_cuts_long_text_at_spaces_around_the_first_match():
    text = " ".join(["fyll"] * 60) + " budsjettet " + " ".join(["mer"] * 60)
    parts = search.snippet(text, [("budsjett",)], width=60)
    joined = "".join(p.text for p in parts)
    assert joined.startswith("…fyll") and joined.endswith("mer…")
    assert len(joined) <= 62
    assert [p.text for p in parts if p.match] == ["budsjettet"]


def test_plain_line_picks_the_matching_line_without_markdown_but_keeps_link_addresses():
    body = "## Beslutninger\n\n- Vi flytter **eksporten** til [neste](https://x.test) versjon\n- Annet"
    expected = "Vi flytter eksporten til neste (https://x.test) versjon"
    assert search.plain_line(body, [("eksport",)]) == expected


def test_a_hit_only_in_a_link_address_shows_the_link(conn):
    meeting = new_meeting(conn)
    add_summary(conn, meeting.id, "## Plan\n- Se [notatene](https://wiki.test/kalender)")
    (_, _, hits), = find(conn, "kalender").meetings
    line = search.plain_line(hits[0].text, [("kalender",)])
    assert [p.text for p in search.snippet(line, [("kalender",)]) if p.match] == ["kalender"]


def test_plain_line_joins_the_lines_when_a_phrase_spans_a_line_break():
    body = "Første linje\nslutter her og\nfortsetter der"
    assert search.plain_line(body, [("og", "fortsetter")]) == "Første linje slutter her og fortsetter der"


def marked(text, query):
    return [p.text for p in search.snippet(text, search.parse_query(query)) if p.match]


def test_highlights_follow_the_phrase_rule_of_the_index():
    # Inside quotes the words must stand in a row, and only the last one is a prefix.
    assert marked("til øyane, til øya og tilbake", '"til øya"') == ["til", "øyane", "til", "øya"]
    assert marked("tilbake til øya", '"til øy"') == ["til", "øya"]
    assert marked("tilbake hit, øya der", '"til øya"') == []
    assert marked("tilbake til øya", "til") == ["tilbake", "til"]


# Matching: Norwegian letters, case, prefixes


@pytest.fixture
def norwegian(conn):
    meeting = new_meeting(conn, title="Tur")
    texts = ("Vi tar båten ut til øya fra Ørsta", "Ærlig talt, det går fint")
    store.replace_segments(conn, meeting.id, lines(*texts))
    return meeting


def test_norwegian_letters_are_not_folded(conn, norwegian):
    assert found_ids(conn, "øya") == [norwegian.id]
    assert found_ids(conn, "oya") == []
    assert found_ids(conn, "baten") == []
    assert found_ids(conn, "båt") == [norwegian.id]
    assert found_ids(conn, "aerlig") == []


def test_case_does_not_matter(conn, norwegian):
    assert found_ids(conn, "ørsta") == [norwegian.id]
    assert found_ids(conn, "ØRSTA") == [norwegian.id]
    assert found_ids(conn, "ÆRLIG") == [norwegian.id]


def test_a_partial_last_word_matches_as_a_prefix_and_all_words_are_needed(conn, norwegian):
    assert found_ids(conn, "Ørs") == [norwegian.id]
    assert found_ids(conn, "båten øy") == [norwegian.id]
    assert found_ids(conn, "båten fly") == []


def test_quoted_words_must_stand_together(conn, norwegian):
    assert found_ids(conn, '"til øya"') == [norwegian.id]
    assert found_ids(conn, '"øya til"') == []


HOSTILE = [
    '"',
    '""',
    "'",
    "*",
    "øya*",
    "AND",
    "OR øya",
    "øya NOT båt",
    "NEAR(øya båt, 2)",
    "text:øya",
    "{text}: øya",
    "^øya",
    "(((øya",
    "øya)))",
    "-øya",
    "+",
    ":",
    "!!!???",
    "🎉🎉 øya 🎉",
    "\x00øya",
    "øya" * 2000,
    "a " * 3000,
    "́̈",
    "ǅ ﬁ ß İ",
    "会議%_' OR 1=1",
    '"会議 *" 予算\\',
    "์ ゙",
]


@pytest.mark.parametrize("query", HOSTILE)
def test_hostile_queries_never_raise(conn, norwegian, query):
    find(conn, query)


# A sentence written without spaces, a word in the middle of it, and one that is not in it.
WITHOUT_SPACES = [
    ("来週の予算会議で新しい倉庫について決めます", "倉庫", "工場"),
    ("我们下周讨论新仓库的预算", "仓库", "工厂"),
    ("เราจะคุยเรื่องงบประมาณของคลังสินค้าใหม่", "คลังสินค้า", "โรงงาน"),
]


@pytest.mark.parametrize(("sentence", "word", "other"), WITHOUT_SPACES)
def test_a_word_in_a_sentence_without_spaces_is_found_everywhere(conn, sentence, word, other):
    said, summed_up, noted = (new_meeting(conn, title=t).id for t in "ABC")
    store.replace_segments(conn, said, lines("Good morning", sentence))
    add_summary(conn, summed_up, f"## Budget\n- {sentence}")
    store.save_note(conn, noted, sentence)
    assert sorted(found_ids(conn, word)) == sorted([said, summed_up, noted])
    assert found_ids(conn, other) == []
    # Every word is needed, also together with one that the index finds.
    assert found_ids(conn, f"{word} budg") == [summed_up]
    assert found_ids(conn, f"{word} {other}") == []
    parts = marked(sentence, word)
    assert parts == [word]


def test_phrases_and_wide_letters_without_spaces(conn):
    meeting = new_meeting(conn)
    texts = ("来週はＡ社とＺｏｏｍ会議の予算、「報告」書類", "กิข")
    store.replace_segments(conn, meeting.id, lines(*texts))
    for query in ("Ａ社", "ａ社", "ｚｏｏｍ会議", '"予算 報告"', '"報告 書類"', "書"):
        assert found_ids(conn, query) == [meeting.id], query
        assert marked(texts[0], query), query
    for query in ('"会議 予算"', '"ก ข"'):
        assert found_ids(conn, query) == [], query
        assert not marked(texts[0] + texts[1], query), query


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("ja", "来週のZoom会議は2026年の話です"),
        ("zh", "我们下周的Zoom会议讨论2026年"),
        ("th", "ประชุมทางZoomของปี2026นะ"),
    ],
)
def test_a_latin_word_or_a_number_inside_a_sentence_without_spaces(conn, language, sentence):
    said, summed_up, noted, english = (new_meeting(conn, title=t).id for t in "ABCD")
    for meeting in (said, summed_up, noted):
        store.update_meeting(conn, meeting, language=language)
    store.update_meeting(conn, english, language="en")
    store.replace_segments(conn, said, lines(sentence))
    add_summary(conn, summed_up, f"## Plan\n- {sentence}")
    store.save_note(conn, noted, sentence)
    store.replace_segments(conn, english, lines("The zoomed picture of 2026"))
    for query in ("zoom", "ZOO", "2026", "2026 zoom"):
        assert sorted(found_ids(conn, query)) == [said, summed_up, noted, english], query
    assert marked(sentence, "zoo 2026") == ["Zoom", "2026"]
    # Not inside another Latin word, and every word is needed.
    for query in ("oom", "026", "zoom teams"):
        assert found_ids(conn, query) == [], query
        assert not marked(sentence, query) or query == "zoom teams", query


def test_a_latin_word_in_a_japanese_summary_and_note_of_an_english_meeting(conn):
    summed_up, noted, unknown, accents = (new_meeting(conn, title=t).id for t in "ABCD")
    for meeting in (summed_up, noted):
        store.update_meeting(conn, meeting, language="en")
    add_summary(conn, summed_up, "- 来週のZoom会議")
    store.save_note(conn, noted, "来週のZoom会議")
    store.replace_segments(conn, unknown, lines("来週のZoom会議"))  # Its language is not known.
    store.save_note(conn, accents, "re\u0301zoom")  # One word to the index, with an accent of its own.
    assert sorted(found_ids(conn, "zoom")) == [summed_up, noted, unknown]


def test_a_name_without_spaces_is_found_by_a_word_in_it():
    def named(name, query):
        return search.names_match([name], search.parse_query(query))

    assert named("新しい倉庫の予算", "倉庫")
    assert not named("新しい工場の予算", "倉庫")
    assert named("予算 - 会議", '"予算 会議"')
    assert named("Acme – 会議", '"acme 会議"')


def test_notes_of_others_are_searched_without_spaces_too(conn):
    meeting = new_meeting(conn)
    store.add_other_note(conn, meeting.id, author="A", body_markdown="来週の倉庫の話")
    [(_, count, hits)] = find(conn, "倉庫").meetings
    assert [h.source for h in hits] == ["other_note"] and count == 1


def test_operators_in_a_query_are_plain_words(conn, norwegian):
    assert found_ids(conn, "øya OR ingenting") == []
    assert found_ids(conn, "text:øya") == []
    assert found_ids(conn, "🎉 øya*") == [norwegian.id]


# Store: what is found and how it is ordered


def test_hits_come_from_transcript_latest_summary_and_note(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, lines("vi snakket om kanoen", "og så om teltet"))
    add_summary(conn, meeting.id, "Kanoen er solgt")
    store.save_note(conn, meeting.id, "- husk kanoen")
    page = find(conn, "kano")
    (found, count, hits), = page.meetings
    assert found.id == meeting.id and count == 3
    assert [h.source for h in hits] == ["note", "summary", "transcript"]
    transcript = hits[2]
    assert transcript.speaker == "me" and transcript.start_ms == 0
    assert transcript.ref_id == store.get_segments(conn, meeting.id)[0].id


def test_only_the_latest_summary_is_searched(conn):
    meeting = new_meeting(conn)
    add_summary(conn, meeting.id, "gammel versjon")
    assert found_ids(conn, "gammel") == [meeting.id]
    add_summary(conn, meeting.id, "ny versjon")
    assert found_ids(conn, "gammel") == []
    assert found_ids(conn, "ny") == [meeting.id]


def test_meetings_come_newest_first_with_paging(conn):
    ids = [new_meeting(conn, started_at=f"2026-03-0{d}T09:00:00+00:00").id for d in (1, 3, 2)]
    for meeting_id in ids:
        store.save_note(conn, meeting_id, "felles ord")
    page = find(conn, "felles", limit=2)
    assert page.total == 3
    assert [m.id for m, _, _ in page.meetings] == [ids[1], ids[2]]
    assert [m.id for m, _, _ in find(conn, "felles", limit=2, offset=2).meetings] == [ids[0]]


def test_hits_per_meeting_are_capped_and_counted_in_time_order(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, lines(*[f"linje {i} om vaffel" for i in range(9)]))
    (_, count, hits), = find(conn, "vaffel", hits_per_meeting=3).meetings
    assert count == 9
    assert [h.start_ms for h in hits] == [0, 1000, 2000]


def test_filters_match_list_meetings(conn):
    work = new_meeting(conn, title="a", started_at="2026-03-02T09:00:00+00:00")
    home = new_meeting(conn, title="b", space="personal", started_at="2026-03-05T09:00:00+00:00")
    tag = store.create_tag(conn, "Hjem")
    store.add_meeting_tag(conn, home.id, tag.id)
    for m in (work, home):
        store.save_note(conn, m.id, "pizza")
    assert found_ids(conn, "pizza", space="work") == [work.id]
    assert found_ids(conn, "pizza", tag_id=tag.id) == [home.id]
    assert found_ids(conn, "pizza", started_from="2026-03-03T00:00:00+00:00") == [home.id]
    assert found_ids(conn, "pizza", started_before="2026-03-05T09:00:00+00:00") == [work.id]
    assert found_ids(conn, "pizza", status="recording") == [home.id, work.id]
    assert found_ids(conn, "pizza", status="done") == []


def test_a_renamed_speaker_shows_in_hits_without_reindexing(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, lines("hei fra meg", speaker="S1"))
    store.rename_speaker(conn, meeting.id, "S1", "Kari")
    (_, _, hits), = find(conn, "hei").meetings
    assert hits[0].speaker == "Kari"
    assert found_ids(conn, "kari") == []
    assert store.check_search_index(conn) == []


# Titles, series and tags


def named(conn, query):
    phrases = search.parse_query(query)
    return sorted(i for i, names in store.names_to_search(conn).items() if search.names_match(names, phrases))


def test_names_match_whole_phrases_in_any_of_the_names():
    names = ["Vårplaner for øya", "Hagelaget"]
    assert search.names_match(names, search.parse_query("HAGE vår"))
    assert search.names_match(names, search.parse_query('"for øy"'))
    assert not search.names_match(names, search.parse_query("hage budsjett"))
    assert not search.names_match(names, search.parse_query('"øya hagelaget"'))
    assert not search.names_match(names, search.parse_query("oya"))
    assert not search.names_match(names, [])


def test_the_names_of_a_meeting_are_its_title_series_and_tags(conn):
    meeting, other = new_meeting(conn, title="Vårplaner"), new_meeting(conn, title="Annet")
    series = decisions.create_series(conn, "Hagelaget")
    decisions.set_meeting_series(conn, meeting.id, series.id)
    for name in ("Frivillig", "Utendørs"):
        store.add_meeting_tag(conn, meeting.id, store.create_tag(conn, name).id)
    assert set(store.names_to_search(conn)[meeting.id]) == {"Vårplaner", "Hagelaget", "Frivillig", "Utendørs"}
    assert store.names_to_search(conn)[other.id] == ["Annet"]
    assert named(conn, "hagel utendørs") == [meeting.id]


def test_a_named_meeting_is_found_without_a_hit_and_counted_once(conn):
    both = new_meeting(conn, started_at="2026-03-03T09:00:00+00:00")
    only_named = new_meeting(conn, started_at="2026-03-05T09:00:00+00:00")
    archived = new_meeting(conn, started_at="2026-03-06T09:00:00+00:00")
    conn.execute("UPDATE meetings SET archived_at = started_at WHERE id = ?", (archived.id,))
    store.save_note(conn, both.id, "pizza")
    page = find(conn, "pizza", named=[both.id, only_named.id, archived.id], archived="hide")
    assert page.total == 2
    assert [(m.id, count, len(hits)) for m, count, hits in page.meetings] == [
        (only_named.id, 0, 0), (both.id, 1, 1)
    ]


# The index stays in step with every write


def test_index_follows_note_saves(conn):
    meeting = new_meeting(conn)
    store.save_note(conn, meeting.id, "første utkast")
    store.save_note(conn, meeting.id, "andre utkast")
    assert found_ids(conn, "første") == []
    assert found_ids(conn, "andre") == [meeting.id]
    store.save_note(conn, meeting.id, "")
    assert found_ids(conn, "andre") == []
    assert store.check_search_index(conn) == []


def test_index_follows_replaced_segments_by_track(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "eple", "mic"), Segment(0, 1, "pære", "system")])
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "banan", "mic")], track="mic")
    assert found_ids(conn, "eple") == []
    assert found_ids(conn, "pære") == found_ids(conn, "banan") == [meeting.id]
    assert store.check_search_index(conn) == []


def test_deleting_a_meeting_leaves_no_index_rows(conn):
    meeting = new_meeting(conn)
    keep = new_meeting(conn)
    for m in (meeting, keep):
        store.replace_segments(conn, m.id, lines("felles tekst"))
        add_summary(conn, m.id, "felles")
        store.save_note(conn, m.id, "felles")
    before = index_rows(conn)
    store.delete_meeting(conn, meeting.id)
    assert index_rows(conn) == {name: count // 2 for name, count in before.items()}
    assert found_ids(conn, "felles") == [keep.id]
    assert store.check_search_index(conn) == []


def test_index_after_processing_redo_and_retry(conn, tmp_path):
    transcriber = FakeTranscriber(segments={"mic": lines("tunnelen er åpen"), "system": []})
    engine = FakeEngine(reply="Første oppsummering")
    ctx = make_ctx(conn, transcriber, engine)
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner = jobqueue.JobRunner(ctx, is_recording=lambda: False, set_low_priority=lambda low: None)
    runner.run_next()
    assert found_ids(conn, "tunnelen") == [meeting.id]
    assert found_ids(conn, "første") == [meeting.id]

    engine.reply = "Andre oppsummering"
    jobqueue.redo_summary(conn, meeting.id, None)
    runner.run_next()
    assert found_ids(conn, "første") == []
    assert found_ids(conn, "andre") == [meeting.id]

    # A failed run that is retried transcribes again: the new lines replace the old ones in the index.
    other, job = queue_meeting(conn, tmp_path / "b")
    engine.error = RuntimeError("engine down")
    runner.run_next()
    assert store.get_job(conn, job.id).state == "failed"
    transcriber.segments = {"mic": lines("broen er stengt"), "system": []}
    conn.execute("UPDATE jobs SET step = 'transcribe' WHERE id = ?", (job.id,))
    jobqueue.retry(conn, other.id)
    engine.error = None
    runner.run_next()
    assert found_ids(conn, "broen") == [other.id]
    assert found_ids(conn, "tunnelen") == [meeting.id]
    assert store.check_search_index(conn) == []


def test_a_second_connection_sees_writes_of_the_first(tmp_path):
    writer, reader = connect(tmp_path / "a.db"), connect(tmp_path / "a.db")
    meeting = new_meeting(writer)
    store.save_note(writer, meeting.id, "skrevet av arbeideren")
    assert found_ids(reader, "arbeideren") == [meeting.id]
    writer.close()
    reader.close()


def test_check_finds_a_broken_index_and_rebuild_repairs_it(conn):
    meeting = new_meeting(conn)
    store.save_note(conn, meeting.id, "riktig")
    conn.execute("DROP TRIGGER notes_fts_update")
    store.save_note(conn, meeting.id, "endret")
    assert store.check_search_index(conn) == ["notes_fts"]
    counts = store.rebuild_search_index(conn)
    assert counts == {"segments": 0, "summaries": 0, "notes": 1, "other_notes": 0, "comparisons": 0}
    assert store.check_search_index(conn) == []
    assert found_ids(conn, "endret") == [meeting.id]


# Migration from a version 2 database with data


def test_migration_3_indexes_an_existing_version_2_database(tmp_path):
    old = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    old.execute("PRAGMA foreign_keys = ON")
    folder = resources.files("meetingnotes.db.migrations")
    for name in ("001_initial.sql", "002_desktop_api.sql"):
        old.executescript(folder.joinpath(name).read_text(encoding="utf-8"))
    old.execute("PRAGMA user_version = 2")
    old.execute(
        "INSERT INTO meetings (id, title, started_at, space, status, engine)"
        " VALUES (7, 'Gammel', '2026-01-05T09:00:00+00:00', 'work', 'done', 'ollama')"
    )
    old.execute("INSERT INTO speakers (id, meeting_id, label, is_me) VALUES (1, 7, 'me', 1)")
    old.execute(
        "INSERT INTO segments (meeting_id, speaker_id, start_ms, end_ms, text, track)"
        " VALUES (7, 1, 4000, 5000, 'Vi møtes på Ørland', 'mic')"
    )
    for body in ("første sammendrag", "siste sammendrag"):
        old.execute(
            "INSERT INTO summaries (meeting_id, engine, model, body_markdown, created_at)"
            " VALUES (7, 'ollama', 'm', ?, 'x')",
            (body,),
        )
    old.execute("INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (7, 'ta med kart', 'x')")
    old.close()

    conn = connect(tmp_path / "a.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 3
    assert "search_index" not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert store.check_search_index(conn) == []
    assert found_ids(conn, "ørland") == found_ids(conn, "siste") == found_ids(conn, "kart") == [7]
    assert found_ids(conn, "første") == []
    (_, _, hits), = find(conn, "møtes").meetings
    assert (hits[0].start_ms, hits[0].speaker) == (4000, "me")
    store.delete_meeting(conn, 7)
    assert set(index_rows(conn).values()) == {0}
    conn.close()


# API


@pytest.fixture
def client(deps):
    with TestClient(
        api.create_app(deps, TOKEN, run_jobs=False), headers={"Authorization": f"Bearer {TOKEN}"}
    ) as c:
        yield c


@pytest.fixture
def seeded(deps):
    conn = deps.connect()
    first = new_meeting(conn, title="Planlegging", started_at="2026-03-02T09:00:00+00:00")
    second = new_meeting(conn, title="Oppfølging", started_at="2026-03-04T09:00:00+00:00")
    texts = ("Hytta på øya trenger nytt tak", "Taket koster mye")
    store.replace_segments(conn, first.id, lines(*texts, speaker="S1"))
    add_summary(conn, first.id, "## Tak\n- Nytt tak på hytta")
    store.save_note(conn, second.id, "Spør om **taket** på Ørsta")
    conn.close()
    return first.id, second.id


def test_search_route_groups_hits_by_meeting_with_snippets_as_data(client, seeded):
    first, second = seeded
    body = client.post("/search", json={"q": "tak"}).json()
    assert body["terms"] == ["tak"]
    assert body["total"] == 2 and body["next_offset"] is None
    assert [m["meeting"]["id"] for m in body["meetings"]] == [second, first]
    note = body["meetings"][0]["hits"][0]
    assert note == {
        "source": "note",
        "snippet": [
            {"text": "Spør om ", "match": False},
            {"text": "taket", "match": True},
            {"text": " på Ørsta", "match": False},
        ],
        "segment_id": None,
        "start_ms": None,
        "speaker": None,
        "note_id": None,
        "author": None,
        "comparison_id": None,
    }
    hits = body["meetings"][1]["hits"]
    assert [h["source"] for h in hits] == ["summary", "transcript", "transcript"]
    assert body["meetings"][1]["hit_count"] == 3
    assert "".join(p["text"] for p in hits[0]["snippet"]) == "Tak"
    assert (hits[1]["start_ms"], hits[1]["speaker"]) == (0, "S1")
    transcript = client.get(f"/meetings/{first}/transcript").json()
    assert hits[1]["segment_id"] == transcript["segments"][0]["id"]


def test_search_route_finds_title_series_and_tags(client, seeded):
    first, second = seeded

    def ids(query, **filters):
        found = client.post("/search", json={"q": query} | filters).json()
        return [m["meeting"]["id"] for m in found["meetings"]]

    assert ids("hagelag") == ids("frivill") == []
    series = client.post("/series", json={"name": "Hagelaget"}).json()["id"]
    client.put(f"/meetings/{first}/series", json={"series_id": series})
    tag = client.post("/tags", json={"name": "Frivillig"}).json()["id"]
    client.put(f"/meetings/{second}/tags/{tag}")
    assert ids("planlegg") == ids("hagelag") == ids("hagelag planlegg") == [first]
    assert ids("oppfølg") == ids("frivill") == [second]
    assert ids("hagelag", tag_id=tag) == []
    # A name and the text together are not one match.
    assert ids("hagelag koster") == []
    client.patch(f"/series/{series}", json={"name": "Båtlaget"})
    client.delete(f"/tags/{tag}")
    assert ids("hagelag") == ids("frivill") == []
    assert ids("båtlag") == [first]
    found = client.post("/search", json={"q": "båtlag"}).json()
    assert (found["total"], found["meetings"][0]["hits"], found["meetings"][0]["hit_count"]) == (1, [], 0)


def test_search_route_takes_the_list_filters(client, seeded):
    first, _ = seeded
    body = client.post("/search", json={"q": "tak", "to": "2026-03-03T00:00:00+01:00"}).json()
    assert [m["meeting"]["id"] for m in body["meetings"]] == [first]
    assert client.post("/search", json={"q": "tak", "space": "personal"}).json()["total"] == 0
    assert client.post("/search", json={"q": "tak", "from": "2026-03-03T00:00:00"}).status_code == 422


def test_search_route_pages(client, seeded):
    _, second = seeded
    body = client.post("/search", json={"q": "tak", "limit": 1}).json()
    assert [m["meeting"]["id"] for m in body["meetings"]] == [second]
    assert body["next_offset"] == 1
    assert client.post("/search", json={"q": "tak", "limit": 1, "offset": 1}).json()["next_offset"] is None
    assert client.post("/search", json={"q": "tak", "limit": 51}).status_code == 422


def test_search_route_answers_every_query(client, seeded):
    for query in [q for q in HOSTILE if len(q) <= 2000] + ["øya" * 600]:
        assert client.post("/search", json={"q": query}).status_code == 200, query


def test_search_route_without_words_returns_nothing(client, seeded):
    assert client.post("/search", json={"q": " ?! "}).json() == {
        "terms": [], "meetings": [], "total": 0, "next_offset": None
    }


def test_search_route_refuses_unknown_fields_without_echoing_them(client):
    response = client.post("/search", json={"q": "x", "secret": "hemmelig ord"})
    assert response.status_code == 422
    assert "hemmelig" not in response.text
    assert client.post("/search", json={"q": "x" * 2001}).status_code == 422


@pytest.mark.parametrize("big", [2**63, 2**70, -(2**63) - 1])
def test_ids_outside_sqlite_integers_are_refused_not_a_server_error(client, big):
    assert client.post("/search", json={"q": "x", "tag_id": big}).status_code == 422
    assert client.get("/meetings", params={"tag_id": big}).status_code == 422
    assert client.get(f"/meetings/{big}").status_code == 422
    assert client.delete(f"/tags/{big}").status_code == 422


def test_the_largest_sqlite_id_is_a_plain_miss(client):
    assert client.post("/search", json={"q": "x", "tag_id": 2**63 - 1}).status_code == 200
    assert client.get(f"/meetings/{2**63 - 1}").status_code == 404


def test_other_requests_are_answered_while_a_slow_search_runs(client, seeded, monkeypatch):
    first, _ = seeded
    running, go_on = threading.Event(), threading.Event()
    plain_search = store.search

    def slow_search(conn, *args, **kwargs):
        # Slow inside the database, which also holds up everyone else on the same connection.
        conn.create_function("wait", 0, lambda: running.set() or go_on.wait(20))
        answered = conn.execute("SELECT wait() FROM meetings LIMIT 1").fetchone()[0]
        assert answered, "nothing was answered while the search ran"
        return plain_search(conn, *args, **kwargs)

    monkeypatch.setattr(store, "search", slow_search)
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(client.post, "/search", json={"q": "tak"})
        assert running.wait(20)
        try:
            assert client.get(f"/meetings/{first}").json()["meeting"]["title"] == "Planlegging"
            assert client.patch(f"/meetings/{first}", json={"title": "Taket"}).status_code == 200
            assert not slow.done()
        finally:
            go_on.set()
        assert slow.result().json()["total"] == 2


def test_a_meeting_deleted_during_a_search_does_not_break_it(client, deps, seeded, monkeypatch):
    first, second = seeded
    plain_search = store.search

    def search_then_delete(conn, *args, **kwargs):
        page = plain_search(conn, *args, **kwargs)
        other = deps.connect()
        store.delete_meeting(other, second)
        other.close()
        return page

    monkeypatch.setattr(store, "search", search_then_delete)
    found = client.post("/search", json={"q": "tak"})
    assert [m["meeting"]["id"] for m in found.json()["meetings"]] == [second, first]
    monkeypatch.undo()
    assert client.post("/search", json={"q": "tak"}).json()["total"] == 1


def test_search_never_logs_the_query(client, seeded, caplog):
    caplog.set_level(logging.DEBUG)
    client.post("/search", json={"q": "Hemmeligord tak"})
    assert "hemmeligord" not in "\n".join(r.getMessage() for r in caplog.records).lower()


# CLI


def test_reindex_checks_and_rebuilds(deps):
    conn = deps.connect()
    meeting = new_meeting(conn)
    store.save_note(conn, meeting.id, "riktig")
    conn.execute("DROP TRIGGER notes_fts_update")
    store.save_note(conn, meeting.id, "endret")
    conn.close()

    out = io.StringIO()
    assert cli.main(["reindex", "--check"], deps=deps, out=out) == 1
    out = io.StringIO()
    assert cli.main(["reindex"], deps=deps, out=out) == 0
    assert "notes_fts" in out.getvalue() and "1 notes" in out.getvalue()
    out = io.StringIO()
    assert cli.main(["reindex", "--check"], deps=deps, out=out) == 0
    assert "in step" in out.getvalue()
