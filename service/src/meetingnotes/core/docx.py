"""A Word file from the Markdown the app exports, written with the standard library only.

Covers what summaries and notes hold: headings, paragraphs, bullet and numbered lists (nested),
task boxes, tables, lines across the page, bold, italic, code and links.
Anything else comes through as plain text.
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

from meetingnotes.core.summary_lines import fence_after, heading

_ITEM = re.compile(r"^([ \t]*)(?:[-*+]|(\d+)[.)])\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\]\s+")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_INLINE = re.compile(
    r"(\*\*(?P<bold>.+?)\*\*|__(?P<bold2>.+?)__|(?<![\w*])\*(?P<italic>[^*\s][^*]*?)\*(?![\w*])"
    r"|`(?P<code>[^`]+)`|\[(?P<text>[^\]]+)\]\((?P<url>[^)\s]+)\))",
    re.DOTALL,
)
# A line across the page: three or more of the same mark and nothing else.
_RULE = re.compile(r"^ {0,3}([-*_])[ \t]*(?:\1[ \t]*){2,}$")
# XML 1.0 has no place for these, and Word refuses a file that holds one.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")
_MAX_LEVEL = 8
_BULLET, _NUMBERED = 1, 2
_TIGHT = '<w:spacing w:after="40"/>'
_RULE_BORDER = '<w:pBdr><w:bottom w:val="single" w:sz="4" w:space="1" w:color="BFBFBF"/></w:pBdr>'
# Word keeps list numbers in 32 bits; a longer number is no list anyone counts in.
_MAX_START = 2**31 - 1
# The A4 page less its margins, in twentieths of a point.
_TEXT_WIDTH = 11906 - 2 * 1440

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/numbering.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
    "</Types>"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type='
    '"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
    ' Target="word/document.xml"/>'
    "</Relationships>"
)
_DOCUMENT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type='
    '"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '<Relationship Id="rId2" Type='
    '"http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"'
    ' Target="numbering.xml"/>'
    "</Relationships>"
)
# (size in half points, space before in twentieths of a point) per heading level.
_HEADINGS = ((40, 0), (30, 320), (26, 260), (24, 220), (22, 200), (22, 200))


def _styles() -> str:
    headings = "".join(
        f'<w:style w:type="paragraph" w:styleId="Heading{level}">'
        f'<w:name w:val="heading {level}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
        f'<w:pPr><w:keepNext/><w:spacing w:before="{before}" w:after="80"/>'
        f'<w:outlineLvl w:val="{level - 1}"/></w:pPr>'
        f'<w:rPr><w:b/><w:sz w:val="{size}"/></w:rPr></w:style>'
        for level, (size, before) in enumerate(_HEADINGS, start=1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{_W}">'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/>'
        "</w:rPr></w:rPrDefault>"
        '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr>'
        "</w:pPrDefault></w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        f"{headings}</w:styles>"
    )


def _numbering(numbered_lists: list[tuple[int, int]]) -> str:
    """One entry per numbered list: its level and the number it starts at."""

    def levels(numbered: bool) -> str:
        out = []
        for level in range(_MAX_LEVEL + 1):
            indent = 720 * (level + 1)
            kind = (
                f'<w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%{level + 1}."/>'
                if numbered
                else '<w:numFmt w:val="bullet"/><w:lvlText w:val="•"/>'
            )
            out.append(
                f'<w:lvl w:ilvl="{level}">{kind}<w:lvlJc w:val="left"/>'
                f'<w:pPr><w:ind w:left="{indent}" w:hanging="360"/></w:pPr></w:lvl>'
            )
        return "".join(out)

    # Every numbered list gets its own, so it starts where it says instead of going on from the last.
    restarts = "".join(
        f'<w:num w:numId="{_NUMBERED + n}"><w:abstractNumId w:val="{_NUMBERED}"/>'
        + "".join(
            f'<w:lvlOverride w:ilvl="{level}"><w:startOverride w:val="{start if level == own else 1}"/>'
            "</w:lvlOverride>"
            for level in range(_MAX_LEVEL + 1)
        )
        + "</w:num>"
        for n, (own, start) in enumerate(numbered_lists)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{_W}">'
        f'<w:abstractNum w:abstractNumId="{_BULLET}">{levels(False)}</w:abstractNum>'
        f'<w:abstractNum w:abstractNumId="{_NUMBERED}">{levels(True)}</w:abstractNum>'
        f'<w:num w:numId="{_BULLET}"><w:abstractNumId w:val="{_BULLET}"/></w:num>'
        f"{restarts}</w:numbering>"
    )


def _run(text: str, *, bold: bool = False, italic: bool = False, code: bool = False) -> str:
    text = _CONTROL.sub("", text)
    if not text:
        return ""
    # Word wants the schema's order: fonts before bold and italic.
    props = (
        ('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>' if code else "")
        + ("<w:b/>" if bold else "")
        + ("<w:i/>" if italic else "")
    )
    shown = "<w:br/>".join(
        f'<w:t xml:space="preserve">{escape(line)}</w:t>' if line else "" for line in text.split("\n")
    )
    return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{shown}</w:r>"


def _runs(text: str, *, bold: bool = False) -> str:
    out = []
    at = 0
    for match in _INLINE.finditer(text):
        out.append(_run(text[at : match.start()], bold=bold))
        if strong := match["bold"] or match["bold2"]:
            out.append(_run(strong, bold=True))
        elif match["italic"]:
            out.append(_run(match["italic"], bold=bold, italic=True))
        elif match["code"]:
            out.append(_run(match["code"], bold=bold, code=True))
        else:
            # The address stays readable on paper, and no link needs its own part in the file.
            shown = match["text"] if match["text"] == match["url"] else f"{match['text']} ({match['url']})"
            out.append(_run(shown, bold=bold))
        at = match.end()
    out.append(_run(text[at:], bold=bold))
    return "".join(out)


def _paragraph(text: str, props: str = "", *, bold: bool = False) -> str:
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{_runs(text, bold=bold)}</w:p>"


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table(rows: list[list[str]]) -> str:
    width = max(len(row) for row in rows)
    border = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="BFBFBF"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    out = [
        f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders>'
        '<w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
        "</w:tblPr>",
        "<w:tblGrid>" + f'<w:gridCol w:w="{_TEXT_WIDTH // width}"/>' * width + "</w:tblGrid>",
    ]
    for number, row in enumerate(rows):
        cells = "".join(
            f"<w:tc>{_paragraph(cell, _TIGHT, bold=number == 0)}</w:tc>"
            for cell in row + [""] * (width - len(row))
        )
        out.append(f"<w:tr>{cells}</w:tr>")
    out.append("</w:tbl>")
    # Word needs a paragraph after a table that ends a cell or the document.
    out.append("<w:p/>")
    return "".join(out)


def _joined(lines: list[str]) -> str:
    """The lines of one paragraph, which run on unless a line ends in two spaces, as in Markdown."""
    return "".join(
        line.strip() + ("" if last else "\n" if line.endswith("  ") else " ")
        for line, last in zip(lines, [False] * (len(lines) - 1) + [True], strict=True)
    )


def _width(space: str) -> int:
    return len(space.expandtabs(4))


def _body(markdown: str) -> tuple[str, list[tuple[int, int]]]:
    lines = markdown.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    # The paragraph or list item being read, and its properties.
    text: list[str] = []
    props = ""
    numbered_lists: list[tuple[int, int]] = []
    # The number each open numbered list uses, by its indent; gone at the first text outside the list.
    open_lists: dict[int, int] = {}
    # The level of each list item that text further in can belong to, by its indent.
    items: dict[int, int] = {}

    def flush() -> None:
        nonlocal props
        if text:
            out.append(_paragraph(_joined(text), props))
            text.clear()
        props = ""

    def leave_lists() -> None:
        open_lists.clear()
        items.clear()

    def outside_item(line: str) -> None:
        """Text after an empty line, and a code block, belong to an item only when further in than it."""
        nonlocal props
        indent = _width(line[: len(line) - len(line.lstrip())])
        over = [level for i, level in items.items() if i < indent]
        if over:
            props = f'<w:ind w:left="{720 * (max(over) + 1)}"/>'
        else:
            leave_lists()

    index = 0
    while index < len(lines):
        line = lines[index]
        item = _ITEM.match(line)
        if not item and (fence := fence_after(line, "")):
            flush()
            outside_item(line)
            # After the mark stands the language; more words than one are somebody's text.
            first = line.strip().lstrip(fence[0]).strip()
            code = [first] if " " in first else []
            index += 1
            while index < len(lines) and (fence := fence_after(lines[index], fence)):
                code.append(lines[index].expandtabs(4))
                index += 1
            index += 1
            margin = min((len(c) - len(c.lstrip()) for c in code if c.strip()), default=0)
            shown = _run("\n".join(c[margin:] for c in code), code=True)
            out.append(f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{shown}</w:p>")
            props = ""
            continue
        if not line.strip():
            flush()
            index += 1
            continue
        if found := heading(line):
            flush()
            leave_lists()
            level, name = found
            out.append(_paragraph(name, f'<w:pStyle w:val="Heading{level}"/>'))
        elif (
            _TABLE_ROW.match(line) and index + 1 < len(lines) and _TABLE_RULE.match(lines[index + 1])
        ):
            flush()
            leave_lists()
            rows = [_cells(line)]
            index += 2
            while index < len(lines) and _TABLE_ROW.match(lines[index]):
                rows.append(_cells(lines[index]))
                index += 1
            out.append(_table(rows))
            continue
        elif _RULE.match(line):
            flush()
            leave_lists()
            out.append(_paragraph("", _RULE_BORDER))
        elif item:
            flush()
            indent = _width(item[1])
            level = min(indent // 2, _MAX_LEVEL)
            body = item[3]
            if task := _TASK.match(body):
                body = ("☑ " if task[1].strip() else "☐ ") + body[task.end() :]
            if item[2]:
                if indent not in open_lists:
                    open_lists[indent] = _NUMBERED + len(numbered_lists)
                    numbered_lists.append((level, min(int(item[2][:10]), _MAX_START)))
                number = open_lists[indent]
            else:
                number = _BULLET
            for of in (open_lists, items):
                for deeper in [i for i in of if i > indent]:
                    del of[deeper]
            items[indent] = level
            text.append(body)
            props = f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{number}"/></w:numPr>{_TIGHT}'
            if fence_after(body, ""):
                # A code block that begins on the item's own line is read next, as text under the item.
                text[:] = [""]
                flush()
                lines[index] = " " * (indent + 2) + body
                continue
        else:
            if not text:
                outside_item(line)
            text.append(line)
        index += 1
    flush()
    return "".join(out), numbered_lists


def render_docx(markdown: str) -> bytes:
    """The same bytes for the same text: a re-export is recognised by its hash."""
    body, numbered_lists = _body(markdown)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W}"><w:body>{body}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708"'
        ' w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>'
    )
    parts = {
        "[Content_Types].xml": _CONTENT_TYPES,
        "_rels/.rels": _RELS,
        "word/document.xml": document,
        "word/_rels/document.xml.rels": _DOCUMENT_RELS,
        "word/styles.xml": _styles(),
        "word/numbering.xml": _numbering(numbered_lists),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, xml in parts.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, xml.encode("utf-8"))
    return buffer.getvalue()
