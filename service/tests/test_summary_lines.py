from meetingnotes.core.summary_lines import summary_lines


def sections(summary):
    return {line.text: line.section for line in summary_lines(summary)}


def test_each_line_gets_its_section_in_english_and_norwegian():
    found = sections(
        "Text first\n## Decisions\n- Pay monthly\n**Action items**\n- Call Kari\n"
        "## Åpne spørsmål\n- Hvem ringer?\n## Beslutninger\n- Vi venter"
    )
    assert found["Text first"] == "topic"
    assert found["- Pay monthly"] == "decision"
    assert found["- Call Kari"] == "action"
    assert found["- Hvem ringer?"] == "question"
    assert found["- Vi venter"] == "decision"


def test_a_sub_heading_starts_a_section_of_its_own():
    found = sections(
        "## Decisions\n### Billing\n- Rework the invoice\n## Action items\n### Speaker 1\n- Fix it"
    )
    assert (found["- Rework the invoice"], found["- Fix it"]) == ("topic", "topic")


def test_a_note_in_brackets_is_part_of_the_name():
    assert sections("## Summary\n- Short")["- Short"] is None
    assert sections("## Summary (short)\n- Short")["- Short"] == "topic"


def test_a_code_block_holds_no_headings():
    lines = summary_lines("## Decisions\n```\n# Action items\n```\n- Pay monthly")
    assert [line.fenced for line in lines] == [False, True, True, True, False]
    assert lines[2].heading is None and lines[4].section == "decision"
