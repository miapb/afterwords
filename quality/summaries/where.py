"""Asks a model on this computer where the tasks and decisions of saved summaries were said, as the app does
after a summary, and counts what the app's checks then mark.

  uv run python summaries/where.py answers/2026-12-25-claude-sonnet-5-6 --name new
  uv run python summaries/where.py answers/2026-12-25-claude-sonnet-5-6 no-booking --name new    only this one
  uv run python summaries/where.py --count new                       count again, without a model

Good summaries have few faults, so each is asked about twice: as it is, and with a wrong person or a wrong day
put in every task that is right. Needs Ollama, as measure.py does, and keeps its answers in
summaries/out/<name>/."""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta

from meetingnotes.core import said
from meetingnotes.core.said import Line, Note, People
from meetingnotes.models import ME_LABEL, Segment
from meetingnotes.ports import SummaryEngine

from count import answers_in, day_fits, folder, people, share, table
from measure import OUT, with_ollama
from meetings import INVENTED, LONG, Known, Meeting, all_in

AS_WRITTEN, MADE_WRONG = "as written", "made wrong"
# So that the next day, the same weekday and one far off all come up.
DAYS_OFF = (7, 1, 10, -2)


@dataclass(frozen=True)
class Asked:
    """A task or a decision as the model was asked about it, and what is known to be true of it."""

    note: Note
    # None where the known answers do not say.
    right_owner: bool | None = None
    right_day: bool | None = None


def notes_of(meeting: Meeting, body: str) -> list[Asked]:
    there = frozenset(who.casefold() for who, _ in meeting.lines)
    found = []
    for note in said.notes_in(body, meeting.day, there):
        known = [k for k in meeting.tasks if note.kind == "task" and k.fits(note.text)]
        found.append(Asked(note, _owner_is_right(note, known), _day_is_right(note, known)))
    return found


def _owner_is_right(note: Note, known: Sequence[Known]) -> bool | None:
    wanted = [{name.casefold() for name in k.owner} for k in known if k.owner]
    return any(people(note.owner) <= names for names in wanted) if wanted and note.owner else None


def _day_is_right(note: Note, known: Sequence[Known]) -> bool | None:
    dated = [k for k in known if k.due]
    return any(day_fits(k, note.due.isoformat()) for k in dated) if dated and note.due else None


def made_wrong(meeting: Meeting, asked: Sequence[Asked]) -> list[Asked]:
    """The same list with somebody else or another day in each task that is right, by turns."""
    names = list(dict.fromkeys(who for who, _ in meeting.lines))
    found = []
    for turn, one in enumerate(asked):
        known = [k for k in meeting.tasks if k.fits(one.note.text)]
        takers = {name.casefold() for k in known for name in k.owner or ()}
        others = [name for name in names if name.casefold() not in takers]
        day = one.note.due + timedelta(DAYS_OFF[turn % len(DAYS_OFF)]) if one.note.due else None
        day_is_free = day is not None and not any(day_fits(k, day.isoformat()) for k in known if k.due)
        if one.right_owner and others and (turn % 2 or not (one.right_day and day_is_free)):
            owner = others[turn % len(others)]
            found.append(Asked(replace(one.note, owner=owner), False, one.right_day))
        elif one.right_day and day_is_free:
            found.append(Asked(replace(one.note, due=day, due_text=day.isoformat()), one.right_owner, False))
        else:
            found.append(one)
    return found


def as_segments(meeting: Meeting) -> list[Segment]:
    return [
        Segment(i, i, text, "mic" if who == ME_LABEL else "system", who)
        for i, (who, text) in enumerate(meeting.lines)
    ]


def ask(engine: SummaryEngine, meeting: Meeting, asked: Sequence[Asked]) -> dict[int, list[int]]:
    notes, segments = [a.note for a in asked], as_segments(meeting)
    answers = [
        said.read_answer(engine.complete(r.system, r.user, room=said.ANSWER_ROOM), len(notes), r.lines)
        for r in said.requests(notes, segments, engine.input_limit(said.ANSWER_ROOM))
    ]
    return said.put_together(notes, answers, segments)


def count(
    meeting: Meeting, asked: Sequence[Asked], pointed: dict[int, list[int]]
) -> tuple[Counter, list[str]]:
    """How many of each kind there are, and how many of them the app marks."""
    lines = [Line(who, text) for who, text in meeting.lines]
    there = People.of(lines)
    counted: Counter = Counter()
    told = []
    for index, one in enumerate(asked):
        places = pointed.get(index)
        if places is None:
            counted["no answer"] += 1
            continue
        doubts = {d.kind: d.what for d in said.doubts(one.note, places, lines, meeting.day, there)}
        counted[one.note.kind] += 1
        counted[one.note.kind, "marked"] += "not_found" in doubts
        counted["amount marked"] += "amount" in doubts
        for kind, right in (("owner", one.right_owner), ("date", one.right_day)):
            if right is not None:
                counted[kind, right] += 1
                counted[kind, right, "marked"] += kind in doubts or "not_found" in doubts
        if doubts:
            shown = " - ".join(filter(None, (one.note.text, one.note.owner, one.note.due_text)))
            where = " / ".join(f"{lines[p].speaker}: {lines[p].text}" for p in places)
            told.append(f"{meeting.name}: {doubts}, {one.right_owner=}, {one.right_day=}: {shown} <= {where}")
    return counted, told


def totals(counted: dict[str, Counter]) -> dict[str, str]:
    written, wrong = counted[AS_WRITTEN], counted[MADE_WRONG]

    def marked(one: Counter, kind: str, right: bool) -> str:
        return share(one[kind, right, "marked"], one[kind, right])

    return {
        "Decisions that no line shows": share(written["decision", "marked"], written["decision"]),
        "Tasks that no line shows": share(written["task", "marked"], written["task"]),
        "Right owners marked by mistake": marked(written, "owner", True),
        "Wrong owners marked": marked(written, "owner", False),
        "Right days marked by mistake": marked(written, "date", True),
        "Wrong days marked": marked(written, "date", False),
        "Items with an amount marked": str(written["amount marked"]),
        "Without an answer": str(written["no answer"]),
        "Owners made wrong that were marked": marked(wrong, "owner", False),
        "Days made wrong that were marked": marked(wrong, "date", False),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("run", nargs="?", type=folder, help="a folder with a run's summaries")
    parser.add_argument("meetings", nargs="*", help="names; without any, all that are in the run")
    parser.add_argument("--name", help="what to call the answers")
    parser.add_argument("--count", nargs="+", metavar="NAME", help="only count answers that are there")
    parser.add_argument("--details", action="store_true", help="show what is marked, and the lines")
    parser.add_argument("--model", default="qwen3:14b", help="a model in Ollama")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if bool(args.count) == bool(args.run and args.name):
        parser.error("give a run and a --name, or --count")
    found = {m.name: m for group in (INVENTED, LONG) for m in all_in(group)}
    if args.run:
        _, engine, how = with_ollama(args.model, args.seed)
        out = OUT / args.name
        out.mkdir(parents=True, exist_ok=True)
        for name, body in answers_in(args.run).items():
            path = out / f"{name}.json"
            if name not in found or (args.meetings and name not in args.meetings) or path.exists():
                continue
            asked = notes_of(found[name], body)
            kept = how | {"summaries": args.run.name}
            for kind, notes in ((AS_WRITTEN, asked), (MADE_WRONG, made_wrong(found[name], asked))):
                kept[kind] = ask(engine, found[name], notes) if notes else {}
            path.write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8")
            print(f"{name}: {len(asked)} tasks and decisions", flush=True)
    columns = {}
    for run in args.count or [args.name]:
        together: dict[str, Counter] = {AS_WRITTEN: Counter(), MADE_WRONG: Counter()}
        for path in sorted(folder(str(OUT / run)).glob("*.json")):
            kept = json.loads(path.read_text(encoding="utf-8"))
            meeting = found[path.stem]
            body = answers_in(folder(f"answers/{kept['summaries']}"))[meeting.name]
            asked = notes_of(meeting, body)
            for kind, notes in ((AS_WRITTEN, asked), (MADE_WRONG, made_wrong(meeting, asked))):
                counted, told = count(meeting, notes, {int(k): v for k, v in kept[kind].items()})
                together[kind] += counted
                if args.details:
                    print(*(f"{kind}, {line}" for line in told), sep="\n")
        columns[run] = totals(together)
    print(table(columns))


if __name__ == "__main__":
    main()
