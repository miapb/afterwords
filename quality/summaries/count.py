"""Counts what the app finds in saved answers, against what each meeting is known to hold. Needs no model.

uv run python summaries/count.py answers/2026-12-25            a folder in summaries/, or any other
uv run python summaries/count.py answers/2026-12-25 out/new    two runs side by side
uv run python summaries/count.py out/new --details             each item, and what it was taken for
uv run python summaries/count.py answers/2026-12-25 --redo answers/2026-12-25-redo
"""

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from meetingnotes import decisions, store
from meetingnotes.core.action_items import is_action_heading, is_none_line, match_key, parse_due
from meetingnotes.core.summary_lines import plain_text

from meetings import AMI, APART, HERE, INVENTED, LONG, Known, Meeting, add_to_app, all_in

# Words that one of the languages has and the others write in another way or seldom.
_WORDS = {
    "en": "the and of to was will is with",
    "no": "og ikke av ble blei vart er på å at som skal ikkje ei opp blitt",
    "da": "og ikke af blev er på at som skal bliver op blevet",
    "sv": "och inte av blev är på att som ska",
    "de": "und nicht von wurde ist auf zu der die das",
    "fr": "et ne pas du est sur la le les des une",
    "nl": "en niet van werd is op het een zijn voor de",
}
_AND = re.compile(r"\s*(?:,|/|&|\+|\b(?:and|og|och|und|et|en)\b)\s*", re.IGNORECASE)
# Between the parts of "task - owner - deadline", and the deadlines that can only be read in one way.
_SEPARATOR = re.compile(r"\s+[-–—|]\s+")
_ISO_DAY = re.compile(r"\b20\d\d-\d\d-\d\d\b")
# The day that a deadline is counted back from: "four weeks before 2027-04-22".
_COUNTED_FROM = re.compile(r"\b(?:weeks?|uker?) (?:before|før)\b[^\d(,;:=]*20\d\d-\d\d-\d\d\b")
_LABEL = re.compile(r"^[^\W\d]+:\s*")
_NOTE = re.compile(r"\s*\([^)]*\)$")
_WORDS_IN_A_NAME = 3
_ME = frozenset("me i meg jeg eg mig jag ich mich je moi ik mij".split())

# The numbers of a run kept beside its answers.
SAVED = "counts.json"
RIGHT, WRONG, MISSING = "right", "wrong", "missing"
FOUND, IN_TEXT, GONE = "found", "in the text only", "not there"
# Where the model's own line has the owner or the deadline, besides WRONG and MISSING.
IN_PLACE, ELSEWHERE = "in its place", "elsewhere in the line"


@dataclass(frozen=True)
class Item:
    """A decision or an action item as the app shows it, with the model's own line it came from."""

    text: str
    line: str
    owner: str | None = None
    due: str | None = None


@dataclass(frozen=True)
class Verdict:
    """How one known answer came out."""

    what: str
    state: str
    owner: str | None = None
    due: str | None = None
    # What the model's own line says, whatever the app made of it.
    owner_by_model: str | None = None
    due_by_model: str | None = None
    # Whether there is a deadline to find.
    dated: bool = False


@dataclass
class Count:
    decisions: list[Verdict] = field(default_factory=list)
    tasks: list[Verdict] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    # Items that match nothing known, to be read by a person.
    unlisted: list[str] = field(default_factory=list)
    # A known decision shown as an action item, or the other way round.
    misplaced: list[str] = field(default_factory=list)
    right_language: bool = False
    # Each item with what it was taken for.
    items: list[tuple[str, str, str]] = field(default_factory=list)


def language_of(text: str) -> str:
    words = Counter(re.findall(r"\w+", text.lower()))
    return max(_WORDS, key=lambda code: sum(words[w] for w in _WORDS[code].split()))


def people(owner: str) -> frozenset[str]:
    names = (n.strip().casefold() for n in _AND.split(owner))
    return frozenset("me" if n in _ME else n for n in names if n)


def what_the_app_shows(meeting: Meeting, body: str) -> tuple[list[Item], list[Item]]:
    """The decisions and the action items after the app has stored and read the summary."""
    conn, meeting_id = add_to_app(meeting, ":memory:")
    try:
        store.add_summary(conn, meeting_id, engine="ollama", model="", template_id=None, body_markdown=body)
        found = [d.text for d in decisions.meeting_decisions(conn, meeting_id).found]
        tasks = store.list_action_items(conn, meeting_id=meeting_id)
    finally:
        conn.close()
    return (
        [Item(text, line_of(text, body)) for text in found],
        [Item(t.task, line_of(t.task, from_action_items(body), t.owner), t.owner, t.due_date) for t in tasks],
    )


def from_action_items(body: str) -> str:
    """The summary from its action items on, since a decision can have the same words."""
    lines = body.splitlines()
    starts = (
        i for i, t in enumerate(lines) if t.startswith("#") and is_action_heading(t.strip("# ").lower())
    )
    return "\n".join(lines[next(starts, 0) :])


def line_of(text: str, body: str, owner: str | None = None) -> str:
    """The line with these words. When there are more, the one that has the owner after the task."""
    key = match_key(text.rstrip("…"))
    lines = [line for line in body.splitlines() if key in match_key(line)]
    who = people(owner or "")
    theirs = (line for line in lines if any(people(part) == who for part in parts_of(line)[1:]))
    return next(theirs, (lines or [text])[0])


def judge_owner(entry: Known, items: list[Item]) -> str:
    wanted = frozenset(name.casefold() for name in entry.owner or ())
    given = [people(item.owner) for item in items if item.owner]
    if shared_out(entry, items):
        return RIGHT
    if any(g != wanted for g in given):
        return WRONG
    return RIGHT if given else MISSING


def shared_out(entry: Known, items: list[Item]) -> bool:
    """Whether people who share a task got one each: "with Tor - Amina" and "with Amina - Tor"."""
    wanted = {name.casefold() for name in entry.owner or ()}
    each = [people(item.owner or "") for item in items]
    return len(wanted) > 1 and all(len(e) == 1 for e in each) and frozenset().union(*each) == wanted


def day_fits(entry: Known, day: str | None) -> bool:
    return any(
        (first is None) == (day is None) and (day is None or str(first) <= day <= str(last))
        for first, last in entry.due or ()
    )


def judge_due(entry: Known, items: list[Item]) -> str | None:
    """None where nobody gave a deadline and the app shows none."""
    if any(item.due and not day_fits(entry, item.due) for item in items):
        return WRONG
    if not entry.dated:
        return None
    return RIGHT if any(item.due for item in items) else MISSING


def named_in(text: str, people_there: frozenset[str]) -> frozenset[str]:
    words = {"me" if w in _ME - {"i"} else w for w in re.findall(r"\w+", text.casefold())}
    return frozenset(name for name in people_there if set(re.findall(r"\w+", name)) <= words)


def parts_of(line: str) -> list[str]:
    """The parts of "- task - owner: Ola - deadline: Friday.", without what stands around them."""
    parts = _SEPARATOR.split(plain_text(line).strip().strip("|").strip().lstrip("*-+ "))
    return parts[:1] + [_LABEL.sub("", part).strip(" .") for part in parts[1:]]


def owner_by_model(entry: Known, line: str, people_there: frozenset[str]) -> str:
    wanted = frozenset(name.casefold() for name in entry.owner or ())
    first, *rest = parts_of(line)
    if rest and people(first) <= people_there:
        # The owner comes first, and what follows is the task.
        return ELSEWHERE if people(first) == wanted else WRONG
    place = _NOTE.sub("", rest[-2] if len(rest) > 1 else "".join(rest))
    if place and not is_none_line(place):
        if people(place) <= people_there:
            return IN_PLACE if people(place) == wanted else WRONG
        # Someone who was not there. In a line of two parts it can also be the deadline.
        if len(rest) > 1 and len(place.split()) <= _WORDS_IN_A_NAME:
            return WRONG
    return ELSEWHERE if wanted <= named_in(line, people_there) else MISSING


def due_by_model(entry: Known, line: str, day: date, people_there: frozenset[str]) -> str | None:
    first, *rest = parts_of(line)
    alone = len(rest) == 1 and people(first) <= people_there
    place = rest[-1] if rest and not alone else ""
    read = parse_due(place, day).date
    if any(not day_fits(entry, written) for written in _ISO_DAY.findall(_COUNTED_FROM.sub("", place))):
        return WRONG
    if entry.due_named_in(place) or (read and day_fits(entry, read.isoformat())):
        return IN_PLACE if entry.dated else None
    if read:
        return WRONG
    if not entry.dated:
        return None
    return ELSEWHERE if entry.due_named_in(line) else MISSING


def worst(states: list[str | None]) -> str | None:
    """One state for a task that is on more than one line: a wrong one counts, then the best."""
    return next((s for s in (WRONG, IN_PLACE, ELSEWHERE, MISSING) if s in states), None)


def judge(entry: Known, items: list[Item], body: str, day: date, people_there: frozenset[str]) -> Verdict:
    mine = [item for item in items if entry.fits(item.text)]
    if not mine:
        there = any(entry.fits(line) for line in body.splitlines())
        return Verdict(entry.what, IN_TEXT if there else GONE)
    # Each line is held against the owner it should have.
    apart = shared_out(entry, mine)
    lines = [(replace(entry, owner=people(item.owner or "")) if apart else entry, item.line) for item in mine]
    return Verdict(
        entry.what,
        FOUND,
        owner=judge_owner(entry, mine) if entry.owner else None,
        due=judge_due(entry, mine) if entry.due else None,
        owner_by_model=worst([owner_by_model(known, line, people_there) for known, line in lines])
        if entry.owner
        else None,
        due_by_model=worst([due_by_model(entry, item.line, day, people_there) for item in mine])
        if entry.due
        else None,
        dated=entry.dated,
    )


def count(meeting: Meeting, body: str) -> Count:
    shown_decisions, shown_tasks = what_the_app_shows(meeting, body)
    people_there = frozenset(who.casefold() for who, _ in meeting.lines)
    result = Count(
        decisions=[
            judge(entry, shown_decisions, body, meeting.day, people_there) for entry in meeting.decisions
        ],
        tasks=[judge(entry, shown_tasks, body, meeting.day, people_there) for entry in meeting.tasks],
        right_language=language_of(body) in meeting.languages,
    )
    for kind, items, here, other in (
        ("decision", shown_decisions, meeting.decisions, meeting.tasks),
        ("task", shown_tasks, meeting.tasks, meeting.decisions),
    ):
        for item in items:
            taken_for = [f"= {k.what}" for k in here if k.fits(item.text)]
            # With the owner, since a trap can be who does it.
            traps = [k.what for k in meeting.traps if k.fits(f"{item.text} {item.owner or ''}")]
            result.traps += traps
            taken_for += [f"TRAP: {what}" for what in traps]
            if not taken_for:
                elsewhere = [k.what for k in other if k.fits(item.text)]
                if elsewhere:
                    result.misplaced.append(item.text)
                    taken_for = [f"in the other list: {elsewhere[0]}"]
                elif known := [k.what for k in meeting.fine if k.fits(item.text)]:
                    taken_for = [f"fine: {known[0]}"]
                else:
                    result.unlisted.append(item.text)
                    taken_for = ["NOT ON THE LIST"]
            shown = item.text if kind == "decision" else f"{item.text} | {item.owner} | {item.due}"
            result.items.append((kind, shown, "; ".join(taken_for)))
    return result


def ticks_kept(meeting: Meeting, first: str, second: str) -> tuple[int, int]:
    """Of the known tasks in both answers, how many keep their tick when the second replaces the first."""
    conn, meeting_id = add_to_app(meeting, ":memory:")

    def show(body: str) -> list:
        store.add_summary(conn, meeting_id, engine="ollama", model="", template_id=None, body_markdown=body)
        return store.list_action_items(conn, meeting_id=meeting_id)

    try:
        before = show(first)
        for item in before:
            store.update_action_item(conn, meeting_id, item.id, done=True)
        after = [item for item in show(second) if item.in_summary]
    finally:
        conn.close()
    both = [
        [item for item in after if entry.fits(item.task)]
        for entry in meeting.tasks
        if any(entry.fits(item.task) for item in before)
    ]
    both = [items for items in both if items]
    return sum(all(item.done for item in items) for items in both), len(both)


def share(part: int, whole: int) -> str:
    return f"{part} of {whole}" if whole else "-"


def totals(counts: list[Count]) -> dict[str, str]:
    """The numbers of one run, by what they are called in the table."""
    decided = [v for c in counts for v in c.decisions]
    tasks = [v for c in counts for v in c.tasks]
    owners = [v for v in tasks if v.owner]
    dues = [v for v in tasks if v.dated and v.due]
    known = decided + tasks
    return {
        "Decisions found": share(sum(v.state == FOUND for v in decided), len(decided)),
        "Tasks found": share(sum(v.state == FOUND for v in tasks), len(tasks)),
        "Not in its list, but a word of it in the text": str(sum(v.state == IN_TEXT for v in known)),
        "Items not on the list": str(sum(len(c.unlisted) for c in counts)),
        "Items in the other list": str(sum(len(c.misplaced) for c in counts)),
        "Fell for a trap": str(sum(len(c.traps) for c in counts)),
        "Owner right in the app": share(sum(v.owner == RIGHT for v in owners), len(owners)),
        "Owner wrong in the app": str(sum(v.owner == WRONG for v in owners)),
        "Owner in its place in the model's line": str(sum(v.owner_by_model == IN_PLACE for v in owners)),
        "Owner elsewhere in the model's line": str(sum(v.owner_by_model == ELSEWHERE for v in owners)),
        "Owner wrong in the model's line": str(sum(v.owner_by_model == WRONG for v in owners)),
        "Deadline right in the app": share(sum(v.due == RIGHT for v in dues), len(dues)),
        "Deadline wrong in the app": str(sum(v.due == WRONG for v in tasks)),
        "Deadline in its place in the model's line": str(sum(v.due_by_model == IN_PLACE for v in dues)),
        "Deadline elsewhere in the model's line": str(sum(v.due_by_model == ELSEWHERE for v in dues)),
        "Deadline wrong in the model's line": str(sum(v.due_by_model == WRONG for v in tasks)),
        "In the meeting's language": share(sum(c.right_language for c in counts), len(counts)),
    }


def table(columns: dict[str, dict[str, str]]) -> str:
    rows = list(dict.fromkeys(row for column in columns.values() for row in column))
    head = f"| | {' | '.join(columns)} |\n|{' --- |' * (len(columns) + 1)}"
    body = (f"| {row} | {' | '.join(c.get(row, '') for c in columns.values())} |" for row in rows)
    return "\n".join([head, *body])


def known_meetings() -> dict[str, tuple[str, Meeting]]:
    return {
        meeting.name: (group, meeting)
        for group, folder in (("invented", INVENTED), ("long", LONG), ("kept apart", APART), ("AMI", AMI))
        for meeting in all_in(folder)
    }


def folder(text: str) -> Path:
    path = HERE / text if (HERE / text).is_dir() else Path(text)
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"no such folder: {text}")
    return path


def facts_of(run: Path) -> dict[str, dict]:
    """What measure.py noted down about each answer of a run."""
    return {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(run.glob("*.json"))
        if p.name != SAVED
    }


def answers_in(run: Path) -> dict[str, str]:
    """The run's summaries by meeting; one the model could not write is empty, so all in it is missed."""
    written = {p.stem: p.read_text(encoding="utf-8") for p in sorted(run.glob("*.md"))}
    return dict.fromkeys(facts_of(run), "") | written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("runs", nargs="+", type=folder, help="folders with a run's answers")
    parser.add_argument("--details", action="store_true", help="show each item and what it was taken for")
    parser.add_argument("--redo", type=folder, help="a second run, to see which ticks a redo would keep")
    parser.add_argument(
        "--save", action="store_true", help="keep the numbers beside the answers, for the test"
    )
    args = parser.parse_args()
    meetings = known_meetings()
    columns: dict[str, dict[str, str]] = {}
    for run in args.runs:
        groups: dict[str, list[Count]] = {}
        facts = facts_of(run)
        spent: dict[str, Counter] = {}
        for name, body in answers_in(run).items():
            if name not in meetings:
                print(f"{name}: not counted, its meeting is not here (see fetch_ami.py)")
                continue
            group, meeting = meetings[name]
            counted = count(meeting, body)
            groups.setdefault(group, []).append(counted)
            spent.setdefault(group, Counter()).update(facts.get(name, {}).get("spent", {}))
            if args.details:
                print_details(run, name, counted)
        if args.save:
            text = json.dumps(saved_counts(run), indent=1, ensure_ascii=False) + "\n"
            (run / SAVED).write_text(text, encoding="utf-8")
        for group, counts in groups.items():
            column = totals(counts)
            if spent[group]:
                column["Minutes for each"] = f"{spent[group]['seconds'] / 60 / len(counts):.0f}"
                column["Tokens in, out"] = f"{spent[group]['tokens_in']}, {spent[group]['tokens_out']}"
            if spent[group]["dollars"]:
                column["Dollars"] = f"{spent[group]['dollars']:.2f}"
            if args.redo:
                again = answers_in(args.redo)
                kept = [
                    ticks_kept(meetings[name][1], body, again[name])
                    for name, body in answers_in(run).items()
                    if name in again and name in meetings and meetings[name][0] == group
                ]
                column["Ticks kept after Redo summary"] = share(
                    sum(k for k, _ in kept), sum(n for _, n in kept)
                )
            columns[f"{run.name}, {group} ({len(counts)})"] = column
    print(table(columns))


def saved_counts(run: Path) -> dict[str, dict[str, str]]:
    """The numbers of each meeting of a run, to keep beside its answers."""
    meetings = known_meetings()
    return {
        name: totals([count(meetings[name][1], body)])
        for name, body in answers_in(run).items()
        if name in meetings
    }


def print_details(run: Path, name: str, counted: Count) -> None:
    print(f"\n### {run.name}, {name}\n")
    for kind, text, taken_for in counted.items:
        print(f"- {kind}: {text}\n  - {taken_for}")
    for verdict in counted.decisions + counted.tasks:
        if verdict.state != FOUND:
            print(f"- missed ({verdict.state}): {verdict.what}")
        for name, shown, by_model in (
            ("owner", verdict.owner, verdict.owner_by_model),
            ("deadline", verdict.due, verdict.due_by_model),
        ):
            if {shown, by_model} - {RIGHT, IN_PLACE, None}:
                print(
                    f"- {verdict.what}: {name} {shown or 'not asked for'} in the app, {by_model} by the model"
                )
    print("- language: " + ("right" if counted.right_language else "WRONG"))


if __name__ == "__main__":
    main()
