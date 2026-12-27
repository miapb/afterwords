import time
from datetime import date

import pytest

from meetingnotes.core.action_items import is_action_heading, parse_due
from meetingnotes.core.markdown_links import replace_links
from meetingnotes.core.search import plain_line
from meetingnotes.core.summary_lines import plain_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("see [the plan](https://example.com/a) now", "see <the plan|https://example.com/a> now"),
        ("[a](1)[b](2)", "<a|1><b|2>"),
        ("[](x) and [y]()", "<|x> and <y|>"),
        ("[open [inner](x)", "<open [inner|x>"),
        ("[x] done, [link](y)", "[x] done, <link|y>"),
        ("[a] (b)", "[a] (b)"),
        ("[a](b", "[a](b"),
        ("[a](b [c](d)", "<a|b [c](d>"),
        ("no links", "no links"),
        ("", ""),
    ],
)
def test_replaces_only_whole_links(text, expected):
    assert replace_links(text, lambda label, target: f"<{label}|{target}>") == expected


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("action items (task - owner - deadline)", True),
        ("action items ((nested)", True),
        ("action items )", False),
        ("action items (a) (b)", False),
    ],
)
def test_a_note_at_the_end_of_a_heading_is_left_out(heading, expected):
    assert is_action_heading(heading) is expected


@pytest.mark.parametrize("odd", ["[", "[a](", "(", "a ("])
def test_a_long_line_of_brackets_stays_fast(odd):
    text = odd * 100_000
    started = time.perf_counter()
    plain_text(text)
    plain_line(text, [])
    parse_due(text, date(2026, 1, 1))
    # Took minutes when these were regexes.
    assert time.perf_counter() - started < 5
