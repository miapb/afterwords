import io
import json
from pathlib import Path

from meetingnotes import cli
from meetingnotes.core import summary_words
from meetingnotes.core.action_items import is_action_heading
from meetingnotes.core.summary_lines import section_kind

NAMES_FILE = Path(__file__).resolve().parents[1] / "section-names.json"


def test_the_names_for_the_interface_are_up_to_date():
    # When this fails, run `uv run meetingnotes section-names --out section-names.json` in service/, commit it
    # and run the tests of the interface, which check that the page of meeting types knows them all.
    assert NAMES_FILE.read_bytes().decode("utf-8") == summary_words.section_names_json()


def test_the_names_are_those_that_a_summary_is_read_by():
    names = json.loads(NAMES_FILE.read_text(encoding="utf-8"))
    assert all(is_action_heading(name) for name in names["action_items"])
    assert {section_kind(name) for name in names["decisions"]} == {"decision"}


def test_the_command_writes_the_names(tmp_path):
    target = tmp_path / "names.json"
    assert cli.main(["section-names", "--out", str(target)], out=io.StringIO()) == 0
    out = io.StringIO()
    assert cli.main(["section-names"], out=out) == 0
    assert target.read_bytes().decode("utf-8") == out.getvalue() == summary_words.section_names_json()
