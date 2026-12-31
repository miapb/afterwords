import pytest

from fakes import FakeEngine, make_ctx, make_meeting
from meetingnotes import pipeline, store
from meetingnotes.core.prompts import DEFAULT_SUMMARY_TEMPLATE, MEETING_TYPES, for_this_pc
from meetingnotes.core.summary_words import CODES, every, not_stated
from meetingnotes.models import ENGINE_NAMES


def asked(conn, tmp_path, engine_name, prompt, language="no"):
    """The instructions that an engine gets for a meeting."""
    engine = FakeEngine()
    engine.name = engine_name
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn, engine=engine)
    for step in ("transcribe", "label", "merge"):
        pipeline.STEP_FUNCTIONS[step](ctx, meeting.id, lambda p: None)
    store.update_meeting(conn, meeting.id, language=language)
    store.seed_templates(conn)
    conn.execute("UPDATE templates SET prompt = ? WHERE kind = 'summary'", (prompt,))
    store.enqueue_job(conn, meeting.id)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    return engine.calls[0][0]


@pytest.mark.parametrize("name", [name for name in ENGINE_NAMES if name != "local"])
def test_other_engines_get_the_instructions_as_they_are(conn, tmp_path, name):
    assert asked(conn, tmp_path, name, DEFAULT_SUMMARY_TEMPLATE) == DEFAULT_SUMMARY_TEMPLATE


def test_the_model_on_this_pc_gets_its_own(conn, tmp_path):
    system = asked(conn, tmp_path, "local", DEFAULT_SUMMARY_TEMPLATE)
    assert system == for_this_pc(DEFAULT_SUMMARY_TEMPLATE, "no", speaks=True)
    assert 'using "ikke oppgitt" where missing' in system


def test_me_is_named_only_when_me_speaks(conn, tmp_path):
    assert 'What "me" says' in asked(conn, tmp_path, "local", DEFAULT_SUMMARY_TEMPLATE)
    conn.execute("UPDATE speakers SET display_name = 'Kari' WHERE is_me = 1")
    system = asked(conn, tmp_path / "named", "local", DEFAULT_SUMMARY_TEMPLATE)
    assert 'What "me" says' not in system and "Do not work out the date yourself.\n" in system


def test_instructions_in_another_language_keep_the_english_words(conn, tmp_path):
    system = asked(conn, tmp_path, "local", DEFAULT_SUMMARY_TEMPLATE + "\nWrite in English.")
    assert 'using "not stated" where missing' in system


@pytest.mark.parametrize("prompt", [pytest.param(prompt, id=label) for _, label, prompt in MEETING_TYPES])
def test_every_type_of_the_app_is_changed(prompt):
    system = for_this_pc(prompt, "sv", speaks=True)
    assert 'as in "## Decisions".' in system
    assert "Do not work out the date yourself." in system and "2026-03-27" not in system
    assert 'What "me" says they will do is an action item too' in system
    assert 'using "ej angivet" where missing' in system


def test_what_a_person_wrote_stays():
    own = "Write three lines. Deadlines as dates."
    assert for_this_pc(own, "de", speaks=True) == own


def test_the_words_for_nothing_said_are_known_when_the_summary_is_read():
    assert all(not_stated(code) in every("not_stated") for code in CODES)
    assert {not_stated(code) for code in ("en", None, "pl")} == {"not stated"}


@pytest.mark.parametrize("prompt", [pytest.param(prompt, id=label) for _, label, prompt in MEETING_TYPES])
def test_a_misheard_word_gets_a_short_mark(prompt):
    assert 'with "(?)" after it' in prompt and "(unclear)" not in prompt
