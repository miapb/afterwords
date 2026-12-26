import io
import json
import zipfile
from pathlib import Path

from fetch_ami import convert

NITE = 'xmlns:nite="http://nite.sourceforge.net/"'


def corpus(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return zipfile.ZipFile(data)


def words(letter, *texts):
    rows = "".join(
        f'<w nite:id="M.{letter}.{i}" {"punc=" + chr(34) + "true" + chr(34) if t in ".,?" else ""}>{t}</w>'
        for i, t in enumerate(texts)
    )
    return f"<root {NITE}>{rows}</root>"


def segment(letter, start, last):
    return (
        f'<root {NITE}><segment transcriber_start="{start}">'
        f'<nite:child href="M.{letter}.words.xml#id(M.{letter}.0)..id(M.{letter}.{last})"/></segment></root>'
    )


def test_a_meeting_gets_its_lines_in_order_and_its_answers():
    archive = corpus(
        {
            "corpusResources/meetings.xml": '<root><meeting observation="M">'
            '<speaker nxt_agent="A" role="ID"/><speaker nxt_agent="B" role="PM"/></meeting></root>',
            "words/M.A.words.xml": words("A", "Fine", "."),
            "words/M.B.words.xml": words("B", "We", "sell", "it", "."),
            "segments/M.A.segments.xml": segment("A", 9.5, 1),
            "segments/M.B.segments.xml": segment("B", 1.0, 3),
            "abstractive/M.abssumm.xml": f"<root {NITE}><actions>"
            '<sentence nite:id="M.rdhillon.s.7">The designer will design.</sentence></actions>'
            '<decisions><sentence nite:id="M.rdhillon.s.8">It is sold.</sentence></decisions></root>',
        }
    )
    answers = {"decisions": {"8": ["sold"]}, "tasks": {"7": ["design"]}}
    transcript, facts = convert(archive, "M", answers)
    assert transcript == "me: We sell it.\nSpeaker 1: Fine.\n"
    assert facts["decisions"] == [{"what": "It is sold.", "match": ["sold"]}]
    assert facts["tasks"] == [{"what": "The designer will design.", "match": ["design"]}]


def test_every_meeting_has_answers_to_look_for():
    chosen = json.loads((Path(__file__).parent / "ami.json").read_text(encoding="utf-8"))
    assert len(chosen) == 8
    assert all(entry["decisions"] and entry["tasks"] for entry in chosen.values())
