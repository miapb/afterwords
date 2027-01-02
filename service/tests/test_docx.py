import io
import re
import zipfile
from xml.dom import minidom

from meetingnotes.core.docx import render_docx

SAMPLE = """# Weekly sync

Intro with **bold**, *italic*, `code` and a [link](https://example.com/page).

## Decisions
- First point
  - Nested point
- [x] Done task
- [ ] Open task

1. Step one
2. Step two

Between the lists.

1. Another list

| Who | What |
| --- | --- |
| Team | Ship <it> & rest |
"""


def parts(markdown):
    with zipfile.ZipFile(io.BytesIO(render_docx(markdown))) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def text_of(document):
    return re.findall(r"<w:t[^>]*>([^<]*)</w:t>", document)


def test_the_file_is_a_zip_word_can_open_with_well_formed_parts():
    files = parts(SAMPLE)
    assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"} <= set(files)
    for content in files.values():
        minidom.parseString(content)
    assert render_docx(SAMPLE) == render_docx(SAMPLE)


def test_headings_lists_tasks_and_tables_are_kept():
    document = parts(SAMPLE)["word/document.xml"]
    words = "".join(text_of(document))
    assert 'w:val="Heading1"' in document and 'w:val="Heading2"' in document
    for kept in ("Weekly sync", "First point", "Nested point", "Step two", "Between the lists."):
        assert kept in words
    assert "☑" in words and "☐" in words and "[x]" not in words
    assert "link (https://example.com/page)" in words
    assert document.count("<w:tbl>") == 1 and document.count("<w:tr>") == 2
    assert document.count("<w:gridCol ") == 2
    assert "Ship &lt;it&gt; &amp; rest" in document
    assert '<w:ilvl w:val="1"/>' in document
    assert "<w:b/>" in document and "<w:i/>" in document
    assert "**" not in words and "`" not in words and "|" not in words


def test_each_numbered_list_starts_again_at_one():
    document = parts(SAMPLE)["word/document.xml"]
    numbered = re.findall(r'<w:numId w:val="(\d+)"/>', document)
    assert len(set(numbered)) == 3


def paragraphs(markdown):
    """(list level, number of the list, text) of each paragraph; a line break is a slash."""
    found = []
    for paragraph in re.findall(r"<w:p>.*?</w:p>", parts(markdown)["word/document.xml"]):
        item = re.search(r'<w:ilvl w:val="(\d+)"/><w:numId w:val="(\d+)"/>', paragraph)
        text = "".join(text_of(paragraph.replace("<w:br/>", "<w:t>/</w:t>")))
        found.append((int(item[1]), int(item[2]), text) if item else (None, None, text))
    return found


def starts(markdown):
    """The number each numbered list starts at, by list."""
    numbering = parts(markdown)["word/numbering.xml"]
    return {
        int(number): [int(n) for n in re.findall(r'<w:startOverride w:val="(\d+)"/>', levels)]
        for number, levels in re.findall(r'<w:num w:numId="(\d+)">(.*?)</w:num>', numbering)
    }


def test_text_under_a_numbered_item_does_not_restart_the_list():
    markdown = "1. First\n   goes on\n\n   More on it\n2. Second\n   - Detail\n3. Third"
    assert paragraphs(markdown) == [
        (0, 2, "First goes on"),
        (None, None, "More on it"),
        (0, 2, "Second"),
        (1, 1, "Detail"),
        (0, 2, "Third"),
    ]
    assert '<w:ind w:left="720"/>' in parts(markdown)["word/document.xml"]


def test_a_numbered_list_starts_at_its_own_number():
    markdown = "1. First\n\nText between\n\n2. Second\n3. Third\n   7. Inside"
    lists = [(level, n) for level, n, _ in paragraphs(markdown)]
    assert lists == [(0, 2), (None, None), (0, 3), (0, 3), (1, 4)]
    found = starts(markdown)
    assert (found[2][0], found[3][0], found[4][:2]) == (1, 2, [1, 7])
    minidom.parseString(parts("99999999999999999999. Long")["word/numbering.xml"])


def test_two_spaces_at_the_end_of_a_line_break_it():
    assert paragraphs("One  \ntwo\nthree") == [(None, None, "One/two three")]
    assert paragraphs("- **One  \ntwo**  \nthree  ") == [(0, 1, "One/two/three")]


def test_a_rule_is_a_line_and_not_dashes():
    for rule in ("---", "* * *", "___"):
        document = parts(f"Above\n\n{rule}\n\nBelow")["word/document.xml"]
        assert text_of(document) == ["Above", "Below"] and document.count("<w:pBdr>") == 1


def test_a_code_block_keeps_its_lines():
    markdown = "1. Run\n   ```yaml\n   a: 1\n   ---\n     - b\n   ```\n2. Done\n\n```\n# open"
    assert paragraphs(markdown) == [
        (0, 2, "Run"),
        (None, None, "a: 1/---/  - b"),
        (0, 2, "Done"),
        (None, None, "# open"),
    ]
    markdown = "1. ```bash\n   run\n   ```\n2. Next\n\n## Actions\n\n- a\n\t```\n\tb\n\t```\n- c"
    assert paragraphs(markdown) == [
        (0, 2, ""),
        (None, None, "run"),
        (0, 2, "Next"),
        (None, None, "Actions"),
        (0, 1, "a"),
        (None, None, "b"),
        (0, 1, "c"),
    ]
    assert paragraphs("``` call Kari\nOla") == [(None, None, "call Kari/Ola")]
    assert len(paragraphs("```x``` is text\n\nmore")) == 2


def test_control_characters_and_empty_text_do_not_break_the_file():
    for markdown in ("", "\n\n", "a\x00b\x0bc", "a￾b\ud800c", "#", "- ", "| only | one row |"):
        minidom.parseString(parts(markdown)["word/document.xml"])
    assert "ab" in "".join(text_of(parts("a\x00b")["word/document.xml"]))
