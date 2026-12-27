"""A heading with very many spaces, as a small model that got stuck can write, does not hold up the app."""

import random
import re
import time
from datetime import date, datetime

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items, docx, export
from meetingnotes.core.summary_lines import heading, plain_text
from meetingnotes.db.connection import connect

MANY = 100_000
LINES = {
    "spaces inside": "## Action" + " " * MANY + "items x",
    "tabs inside": "## Action" + " \t" * (MANY // 2) + "items x",
    "spaces first": "##" + " " * MANY + "Action items",
    "spaces last": "## Action items" + " " * MANY,
    "signs inside": "## Action " + "#" * MANY + "x",
    "both": "## Action " + "# " * (MANY // 2) + "x",
    "bold": "**Action items**" + " " * MANY + "x",
    "name over items": "## Action items\n### Kari" + " " * MANY + "x",
    "name and signs over items": "## Action items\n### Kari " + "#" * MANY + "x",
    "bold name over items": "## Action items\n**Kari**" + " " * MANY + "x",
}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.mark.parametrize("line", LINES.values(), ids=LINES)
def test_a_heading_with_very_many_spaces_is_read_at_once(conn, line):
    summary = f"## Topics\n- Prices\n\n{line}\n- Send it - Kari - Friday\n\n## Decisions\n- Yes"
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    exported = export.MeetingExport("Sync", datetime(2026, 12, 17, 12), None, (), summary, "", ())
    started = time.perf_counter()
    store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=summary
    )
    export.first_section(summary)
    export.render_markdown(exported)
    export.render_logseq_page(exported, "Sync")
    docx.render_docx(summary)
    assert time.perf_counter() - started < 1


# What read a heading before, right for every heading but slow with many spaces.
BEFORE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def test_headings_are_read_as_before():
    chance = random.Random(296)
    for _ in range(20_000):
        line = "".join(chance.choice("### \t\r\x1f\x85\u00a0\u2028a.") for _ in range(chance.randrange(12)))
        match = BEFORE.match(line)
        assert heading(line) == (match and (len(match[1]), match[2])), repr(line)


def test_a_name_over_items_is_read_as_before():
    hashes = re.compile(r"^\s*#+\s*|\s*#+\s*$")
    chance = random.Random(296)
    for _ in range(20_000):
        line = "".join(chance.choice("### \t\u00a0a.:") for _ in range(chance.randrange(12)))
        name = plain_text(hashes.sub("", line.strip())).strip().rstrip(":").strip()
        assert action_items._label_text(line) == name, repr(line)


@pytest.mark.parametrize("line, level", [
    ("## Action items", 2), ("# Action items #", 1), ("   ### **Action items:** ###", 3),
    ("## 2. Action items", 2), ("    ## Action items", None), ("####### Action items", None),
    ("##Action items", None),
])
def test_a_section_is_found_as_before(line, level):
    found = action_items.extract(f"{line}\n- Send it - Kari - Friday", date(2026, 12, 17)).items
    assert len(found) == (0 if level is None else 1)
