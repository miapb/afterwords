"""The trial of Apple's model on a real iPhone (issue 744). In quality/:

uv run python summaries/apple_trial.py make         writes what the phone asks
uv run python summaries/apple_trial.py read <file>  puts the answers in out/apple-<way>, for count.py"""

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

from meetingnotes import pipeline
from meetingnotes.config import Settings
from meetingnotes.core.prompts import DEFAULT_SUMMARY_TEMPLATE, for_this_pc
from meetingnotes.core.summarize import describe_meeting, format_transcript
from meetingnotes.core.summary_words import not_stated
from meetingnotes.models import Segment

from meetings import HERE, INVENTED, LONG, add_to_app, all_in

ASKED = HERE.parents[1] / "phone/engine/app/phone_apple_trial.json"
LANGUAGES = ("no", "nn", "en")
# Written for a small model that reads little at once.
SHORT = """\
You write the notes of a meeting from its transcript, for somebody who was not there.
Use only what was said. Each line starts with who spoke. "me" is the person who recorded the meeting.
Write these sections, each under its heading, and leave out a section that has nothing in it.

## Summary
What came out of the meeting, in 1 to 4 sentences.

## Decisions
One bullet for each thing that was settled. Not an idea that nobody agreed to, and only the last word when
somebody changed their mind.

## Action items
One bullet for each task that somebody took on or was given, as "<what is to be done> - <who> - <when>".
Who is a name alone. When is in the words that were said. Write "{not_stated}" for what was not said.
What "me" says they will do is a task too, with "me" as the name.

## Open questions
What was raised and not settled."""


class Asked(Exception):
    pass


def as_the_app_asks(meeting) -> dict:
    """What the app would give the summary of the meeting, with the instructions for the model on this PC."""
    asked = {}

    def keep(_engine, prompt, segments, _notes, about, language):
        asked.update(prompt=prompt, text=format_transcript(segments), about=about, language=language)
        raise Asked

    class Engine:
        name = "local"

    real, pipeline.summarize_segments = pipeline.summarize_segments, keep
    with tempfile.TemporaryDirectory() as scratch:
        conn, meeting_id = add_to_app(meeting, Path(scratch) / "meetingnotes.db")
        context = pipeline.PipelineContext(
            conn=conn, settings=Settings(), transcriber=None, engine_for=lambda _: Engine()
        )
        try:
            pipeline.summarize(context, meeting_id, lambda share: None)
        except Asked:
            pass
        finally:
            pipeline.summarize_segments = real
            conn.close()
    return asked


def hour(language: str) -> dict:
    """The invented hour of e2e/scenes, with its twenty shops."""
    sys.path.insert(0, str(HERE.parents[1] / "e2e/scenes"))
    from hour import meeting

    segments, at = [], 0
    for person, text, *_ in meeting(language, 20):
        end = at + len(text) * 65
        who = person if person == "me" else person.title()
        segments.append(Segment(at, end, text, "mic" if who == "me" else "system", speaker=who))
        at = end + 1000
    return {
        "prompt": for_this_pc(DEFAULT_SUMMARY_TEMPLATE, language, speaks=True),
        "text": format_transcript(segments),
        "about": describe_meeting(None, date(2027, 2, 1), at),
        "language": language,
    }


def make() -> None:
    found = [m for folder in (INVENTED, LONG) for m in all_in(folder) if m.languages[0] in LANGUAGES]
    meetings = [(m.name, as_the_app_asks(m)) for m in found]
    meetings.append(("hour-no", hour("no")))
    asked = []
    for name, app in meetings:
        short = SHORT.format(not_stated=not_stated(app["language"]))
        # The hour takes as long as all the others.
        for way, prompt in (("short", short), ("app", app["prompt"]))[: 1 if name == "hour-no" else 2]:
            asked.append({"name": name, "way": way} | app | {"prompt": prompt})
    ASKED.write_text(json.dumps(asked, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(len(asked), "summaries,", sum(len(a["text"]) for a in asked), "characters")


def read(file: Path) -> None:
    phone, *rows = [json.loads(row) for row in file.read_text(encoding="utf-8").splitlines()]
    print(phone)
    for row in rows:
        if "name" not in row:
            print(row)
            continue
        folder = HERE / "out" / f"apple-{row['way']}"
        folder.mkdir(parents=True, exist_ok=True)
        answers = row["answers"]
        faults = [a["error"] for a in answers if a.get("error")]
        heat = max((a["heat"] for a in answers), default=0)
        battery = answers[-1]["battery"] if answers else "?"
        spent = {"seconds": row["seconds"], "answers": len(answers)}
        print(
            row["name"], row["way"], spent, f"heat {heat}, battery {battery}, {faults}", row.get("error", "")
        )
        facts = {"model": "apple", "phone": phone, "spent": spent}
        facts |= {"error": row["error"]} if "error" in row else {}
        (folder / f"{row['name']}.json").write_text(json.dumps(facts, indent=1) + "\n", encoding="utf-8")
        if "summary" in row:
            (folder / f"{row['name']}.md").write_text(row["summary"] + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:2] == ["make"]:
        make()
    elif len(sys.argv) == 3 and sys.argv[1] == "read":
        read(Path(sys.argv[2]))
    else:
        raise SystemExit(__doc__)
