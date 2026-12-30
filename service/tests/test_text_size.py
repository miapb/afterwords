from itertools import pairwise

import pytest

from fakes import FakeEngine
from meetingnotes.core import ask, compare
from meetingnotes.core.summarize import SummarizeError, split_transcript, summarize_text
from meetingnotes.core.text_size import cut, text_size
from meetingnotes.core.titles import title_message
from meetingnotes.engines import EngineError
from meetingnotes.engines.claude_api import ClaudeApiEngine
from meetingnotes.engines.local import LocalEngine
from meetingnotes.engines.ollama import OllamaEngine
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine
from meetingnotes.models import Segment

NOT_WIDE = [
    "[00:12] me: Then we move the server on Monday – “before lunch” → done…",
    "[00:12] me: Då flyttar vi servern på måndag, før København",
    "[00:12] me: Większość zadań zrobiła Łucja, İstanbul, Đà Nẵng, Việt Nam",
    "[00:12] me: В понедельник мы перенесём сервер, її",
]
JAPANESE = "月曜日にサーバーを移します。サラさんは昼食の前にバックアップを確認してください。"


@pytest.mark.parametrize("text", NOT_WIDE)
def test_latin_and_cyrillic_text_counts_as_its_length(text):
    assert text_size(text) == len(text)


@pytest.mark.parametrize(
    "text", [JAPANESE, "我们星期一迁移服务器", "서버를", "सर्वर", "เซิร์ฟเวอร์", "διακομιστή", "השרת", "الخادم"]
)
def test_other_scripts_count_three_for_each_character(text):
    assert text_size(text) == 3 * len(text)


def test_more_texts_count_together():
    assert text_size("abc", "移す") == 9


def test_a_text_is_cut_where_the_room_ends():
    assert cut("abcdef", 4) == "abcd"
    assert cut("ab移す", 7) == "ab移"
    assert cut("移す", 6) == "移す"
    assert cut("移す", 2) == ""


def test_parts_of_a_japanese_transcript_fit_and_hold_all_of_it():
    line = f"[00:00:12] me: {JAPANESE}\n"
    transcript = line * 40 + JAPANESE * 20
    parts = split_transcript(transcript, 1_000)
    assert "".join(parts) == transcript
    assert all(text_size(part) <= 1_000 for part in parts)
    # As much as fits, no more parts than needed.
    for part, following in pairwise(parts):
        assert text_size(part + following.splitlines(keepends=True)[0]) > 1_000
    with pytest.raises(SummarizeError):
        split_transcript(transcript, 0)


def test_a_long_japanese_meeting_is_summarized_in_parts_that_fit():
    transcript = "".join(f"[00:{i // 60:02}:{i % 60:02}] me: {JAPANESE}\n" for i in range(200))
    # Fits when every character counts as one, which is how it went wrong.
    limit = len(transcript) + 2_000
    engine = FakeEngine(
        max_input_chars=limit, reply=lambda system, user: "要点" if "part" in system else "要約"
    )
    assert summarize_text(engine, "Summarize it.", transcript, language="ja") == "要約"
    assert len(engine.calls) > 2
    assert all(text_size(system, user) <= limit for system, user in engine.calls)
    sent = "".join(user for _, user in engine.calls[:-1])
    assert all(line in sent for line in transcript.splitlines())


def test_the_summary_sent_for_a_title_fits_in_japanese():
    limit = 2_000
    assert text_size(title_message(JAPANESE * 50, limit, "ja")) <= limit


@pytest.mark.parametrize("name", ["ollama", "openai", "claude", "local"])
def test_every_engine_refuses_japanese_text_that_would_not_fit(name, tmp_path):
    engine = {
        "ollama": lambda: OllamaEngine("http://127.0.0.1:9", "m"),
        "openai": lambda: OpenAICompatibleEngine("http://127.0.0.1:9/v1", "m", None),
        "claude": lambda: ClaudeApiEngine("not-a-real-key", "m"),
        "local": lambda: LocalEngine(tmp_path),
    }[name]()
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "移" * (engine.max_input_chars // 3))


def test_a_question_about_a_long_japanese_meeting_gets_the_lines_it_is_about():
    chat = "資料はもう共有してあります。気になる点があれば書き込んでください。"
    lines = [chat] * 300
    lines[200] = "倉庫の引っ越しは八月十五日までに終わらせることに決めました。"
    segments = [Segment(i * 1000, i * 1000 + 900, text, "mic", id=i + 1) for i, text in enumerate(lines)]
    built = ask.build_request(
        "T", "倉庫の引っ越しはいつですか。", segments, notes="", summary="", history=(), max_input_chars=9_000
    )
    assert built.partial and 201 in built.segment_ids
    assert text_size(built.system, built.user) <= 9_000


def test_a_question_in_a_script_with_spaces_is_not_ranked_by_pairs():
    assert ask.rank_by_pairs("When do we move?", [(1, "We move on Monday")]) == []


def test_japanese_notes_are_compared_only_when_they_fit():
    notes = compare.label_notes(JAPANESE * 20, [(4, "A", JAPANESE * 20)])
    limit = text_size(compare.system_prompt("t"), compare.build_user_message(notes))
    assert compare.build_request("t", notes, [], lambda room: limit).notes == tuple(notes)
    with pytest.raises(compare.CompareError, match=r"^the notes are too long for this engine\. Shorten"):
        compare.build_request("t", notes, [], lambda room: limit - 1)
