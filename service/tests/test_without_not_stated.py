"""The words for an owner or a deadline nobody said are left out of what is copied and exported (#708)."""
from datetime import date

import pytest

from meetingnotes.core.action_items import without_not_stated
from meetingnotes.core.summary_words import CODES, not_stated

DAY = date(2027, 1, 4)


def cleaned(lines: str) -> str:
    text = without_not_stated(f"## Action items\n{lines}", DAY, frozenset({"Kari"}))
    return text.removeprefix("## Action items\n")


@pytest.mark.parametrize("code", sorted(CODES))
def test_it_goes_in_every_language(code):
    said = not_stated(code)
    assert cleaned(f"- Order paint - Kari - {said}") == "- Order paint - Kari"
    assert cleaned(f"- Order paint - {said} - 2027-01-08") == "- Order paint - 2027-01-08"
    assert cleaned(f"- Order paint - {said} - {said}") == "- Order paint"


@pytest.mark.parametrize("line, left", [
    ("- Order paint – owner: Kari – deadline: not stated.", "- Order paint – owner: Kari"),
    ("1. **Order paint** - Kari - *not stated*", "1. **Order paint** - Kari"),
    ("- Order paint - Berit (?) - not stated", "- Order paint - Berit (?)"),
    ("- Order paint - inside - Kari - not stated\r\n- Call", "- Order paint - inside - Kari\r\n- Call"),
    ("- Order paint (Kari - not stated)", "- Order paint (Kari)"),
    ("- Order paint (owner: Kari, deadline: not stated)", "- Order paint (owner: Kari)"),
    ("- Order paint (not stated - Friday)", "- Order paint (Friday)"),
    ("- Order paint - Kari (deadline: not stated)", "- Order paint - Kari"),
    ("- Order paint (white) - Kari - not stated", "- Order paint (white) - Kari"),
    ("- **Order paint - Kari - not stated**", "- **Order paint - Kari**"),
    ("- Order paint - not stated", "- Order paint"),
    ("- Order paint - **Owner:** Kari - **Deadline:** not stated", "- Order paint - **Owner:** Kari"),
    ("| Task | Owner | Deadline |\n|---|---|---|\n| Order paint | Kari | not stated |",
     "| Task | Owner | Deadline |\n|---|---|---|\n| Order paint | Kari | |"),
])
def test_the_rest_of_the_line_stays(line, left):
    assert cleaned(line) == left


@pytest.mark.parametrize("line", [
    "- Order paint - Kari - Friday", "- Ask why the price was not stated - Kari - Friday",
    "- Order paint - unclear - Friday", "- not stated", "- Order paint - **not stated - Friday**",
    "- Order paint (Kari - not stated) - Friday", "- Order paint (Kari - not stated)!",
    "- Ask what the contract says - not stated - Kari - Friday", "- Order paint (the price was not stated)",
])
def test_other_lines_stay_as_they_are(line):
    assert cleaned(line) == line


def test_other_sections_stay_as_they_are():
    text = "## Decisions\n- Paint the roof - not stated\n\n## Topics\n- The price - not stated"
    assert without_not_stated(text, DAY) == text
