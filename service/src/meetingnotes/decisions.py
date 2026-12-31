"""The decision log in the database: meeting series, decisions and their versions."""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Literal

from meetingnotes import meeting_types, store
from meetingnotes.core import decisions as text
from meetingnotes.core.action_items import meeting_date
from meetingnotes.core.decisions import Kind
from meetingnotes.core.language import names_another_language, normalize_language
from meetingnotes.core.text_size import text_size
from meetingnotes.db.connection import rollback
from meetingnotes.engines.status import went_to
from meetingnotes.models import Meeting
from meetingnotes.ports import SummaryEngine

Outcome = Literal["recorded", "same", "ignored"]


class DecisionError(ValueError):
    """The message is safe to show."""


SeriesKind = Literal["other", "standup"]


@dataclass(frozen=True)
class Series:
    id: int
    name: str
    meetings: int
    decisions: int
    kind: SeriesKind = "other"
    # The meeting type its meetings get; None is the general one.
    type_id: int | None = None


@dataclass(frozen=True)
class Version:
    id: int
    decision_id: int
    meeting_id: int | None
    kind: Kind
    text: str
    person: str | None
    decided_on: str
    # Of its decision, which may be in another series than the meeting is in now.
    number: int
    series_id: int
    meeting_title: str | None = None
    meeting_language: str | None = None


@dataclass(frozen=True)
class Decision:
    id: int
    series_id: int
    number: int
    title: str
    status: Kind
    # Newest first.
    versions: list[Version] = field(default_factory=list)


@dataclass(frozen=True)
class Found:
    """A decision found in the meeting's text, with what was said about it so far."""

    key: str
    text: str
    suggestion: text.Suggestion | None
    outcome: Outcome | None
    # The engine has not compared it with every earlier decision, and no suggestion says more.
    unchecked: bool = False


@dataclass(frozen=True)
class Pending:
    """A meeting with found decisions nobody has said anything about yet."""

    meeting_id: int
    title: str
    language: str | None
    started_at: str
    series_id: int | None
    count: int


# Of the meetings before one in its series, only the newest are looked through; older ones would nag for ever.
EARLIER_TO_DECIDE = 30


@dataclass(frozen=True)
class EarlierMeeting:
    """A meeting held before another one in the same series."""

    meeting_id: int
    title: str
    started_at: str
    # Found decisions nobody has said anything about yet.
    to_decide: int


@dataclass(frozen=True)
class MeetingDecisions:
    series_id: int | None
    found: list[Found]
    # What this meeting added to the log, oldest first.
    recorded: list[Version]


_SERIES = (
    "SELECT s.id, s.name,"
    " (SELECT COUNT(*) FROM meetings m WHERE m.series_id = s.id) AS meetings,"
    " (SELECT COUNT(*) FROM decisions d WHERE d.series_id = s.id) AS decisions, s.kind, s.type_id"
    " FROM series s"
)
_VERSION = (
    "SELECT v.id, v.decision_id, v.meeting_id, v.kind, v.text, v.person, v.decided_on, d.number, d.series_id,"
    " m.title AS meeting_title, m.text_language AS meeting_language"
    " FROM decision_versions v JOIN decisions d ON d.id = v.decision_id"
    " LEFT JOIN meetings m ON m.id = v.meeting_id"
)


def list_series(conn: sqlite3.Connection) -> list[Series]:
    return [Series(**dict(r)) for r in conn.execute(f"{_SERIES} ORDER BY s.name COLLATE NOCASE")]


def get_series(conn: sqlite3.Connection, series_id: int) -> Series:
    row = conn.execute(f"{_SERIES} WHERE s.id = ?", (series_id,)).fetchone()
    if row is None:
        raise KeyError(f"series {series_id}")
    return Series(**dict(row))


def _kind(conn: sqlite3.Connection, type_id: int | None) -> SeriesKind:
    return "standup" if type_id is not None and meeting_types.is_standup(conn, type_id) else "other"


def series_made(conn: sqlite3.Connection, series_id: int) -> str:
    return conn.execute("SELECT created_at FROM series WHERE id = ?", (series_id,)).fetchone()[0]


def create_series(conn: sqlite3.Connection, name: str, type_id: int | None = None) -> Series:
    if type_id is not None:
        meeting_types.check(conn, type_id)
    try:
        cur = conn.execute(
            "INSERT INTO series (name, created_at, kind, type_id) VALUES (?, ?, ?, ?)",
            (name, store.now_iso(), _kind(conn, type_id), type_id),
        )
    except sqlite3.IntegrityError:
        raise DecisionError("a series with that name exists already") from None
    return get_series(conn, cur.lastrowid)


def rename_series(conn: sqlite3.Connection, series_id: int, name: str) -> Series:
    get_series(conn, series_id)
    try:
        conn.execute("UPDATE series SET name = ? WHERE id = ?", (name, series_id))
    except sqlite3.IntegrityError:
        raise DecisionError("a series with that name exists already") from None
    return get_series(conn, series_id)


def set_series_type(conn: sqlite3.Connection, series_id: int, type_id: int) -> Series:
    """For its coming meetings; the ones with a summary keep their type. What its meetings found or
    logged stays, and the standup log shows only standup series."""
    get_series(conn, series_id)
    meeting_types.check(conn, type_id)
    conn.execute(
        "UPDATE series SET type_id = ?, kind = ? WHERE id = ?", (type_id, _kind(conn, type_id), series_id)
    )
    return get_series(conn, series_id)


def delete_series(conn: sqlite3.Connection, series_id: int, *, with_decisions: bool = False) -> None:
    """Its meetings stay, without a series. Its decision log goes with it, so a series that has one is
    only deleted when that is asked for."""
    if get_series(conn, series_id).decisions and not with_decisions:
        raise DecisionError("this series has decisions in its log, which would be deleted with it")
    conn.execute("DELETE FROM series WHERE id = ?", (series_id,))


def set_meeting_series(conn: sqlite3.Connection, meeting_id: int, series_id: int | None) -> None:
    """What the meeting already added to another series' log stays there."""
    if series_id is not None:
        get_series(conn, series_id)
    store.update_meeting(conn, meeting_id, series_id=series_id)


def _versions(conn: sqlite3.Connection, where: str, args: tuple, order: str) -> list[Version]:
    """With the speakers' names put in, each from the version's own meeting."""
    found = [Version(**dict(r)) for r in conn.execute(f"{_VERSION} WHERE {where} ORDER BY {order}", args)]
    names = {i: store.speaker_names(conn, i) for i in {v.meeting_id for v in found} if i is not None}

    def named(v: Version) -> Version:
        if v.meeting_id is None:
            return v
        n = names[v.meeting_id]
        return replace(v, text=n.in_text(v.text), person=n.person(v.person) if v.person else v.person)

    return [named(v) for v in found]


def _named_title(conn: sqlite3.Connection, title: str, first: Version | None) -> str:
    """A decision is named after its first version, so that meeting's speakers are the ones in it."""
    if first is None:
        return title
    if title.endswith("…"):
        # Titles from before 0.6.0 can be cut in the middle of a speaker's label.
        body = conn.execute("SELECT text FROM decision_versions WHERE id = ?", (first.id,)).fetchone()[0]
        if text.is_cut_from(title, body):
            title = min(title, text.title_of(body), key=len)
    return title if first.meeting_id is None else store.speaker_names(conn, first.meeting_id).in_text(title)


def series_decisions(conn: sqlite3.Connection, series_id: int) -> list[Decision]:
    """Every decision of the series by number, each with its versions newest first."""
    get_series(conn, series_id)
    versions: dict[int, list[Version]] = {}
    for version in _versions(
        conn,
        "d.series_id = ?",
        (series_id,),
        "v.decided_on DESC, v.id DESC",
    ):
        versions.setdefault(version.decision_id, []).append(version)
    rows = conn.execute(
        "SELECT id, series_id, number, title, status FROM decisions WHERE series_id = ? ORDER BY number",
        (series_id,),
    )
    found = []
    for r in rows:
        its = versions.get(r["id"], [])
        title = _named_title(conn, r["title"], its[-1] if its else None)
        found.append(Decision(**dict(r) | {"title": title}, versions=its))
    return found


def _lines(
    conn: sqlite3.Connection, meeting_id: int, known: Iterable[str] = ()
) -> list[text.Candidate]:
    """The decision lines in the meeting's text, with the speakers' names put in. A line whose key is in
    known but for a speaker named since, or a name edited in, gets that key, so it is the same line."""
    names = store.speaker_names(conn, meeting_id)
    stored = {names.key(k): k for k in known}
    return [
        text.Candidate(stored.get(names.key(c.key), c.key), names.in_text(c.text))
        for c in text.extract(_source_text(conn, meeting_id))
    ]


def _source_text(conn: sqlite3.Connection, meeting_id: int) -> str:
    """Where a meeting's decisions are read from: its summary, or the combined notes without one."""
    summary = store.latest_summary(conn, meeting_id)
    if summary is not None:
        return summary.body_markdown
    comparison = store.latest_comparison(conn, meeting_id)
    return comparison.body_markdown if comparison is not None else ""


def meeting_decisions(conn: sqlite3.Connection, meeting_id: int) -> MeetingDecisions:
    meeting = store.get_meeting(conn, meeting_id)
    recorded = _versions(conn, "v.meeting_id = ?", (meeting_id,), "v.id")
    outcomes = _outcomes(conn, meeting_id)
    lines = _lines(conn, meeting_id, outcomes)
    if meeting.series_id is None:
        # Shown so they are not forgotten; they go in a log once the meeting has a series.
        found = [
            Found(c.key, c.text, None, outcomes.get(c.key))
            for c in lines
        ]
        return MeetingDecisions(None, found, recorded)
    standing = _standing(conn, meeting)
    names = store.speaker_names(conn, meeting_id)
    judged = {names.key(k): v for k, v in _judgements(conn, meeting_id).items()}
    still = {decision_id for decision_id, _, _ in standing}
    pairs = [(decision_id, body) for decision_id, body, _ in standing]

    def suggestion(c: text.Candidate) -> text.Suggestion | None:
        if c.key in outcomes:
            return None
        kind, about = judged.get(names.key(c.key), (None, None))
        if kind == "new":
            return None
        if kind is not None and about in still:
            return text.Suggestion(about, kind)
        return text.suggest(c.text, pairs)

    def found_line(c: text.Candidate) -> Found:
        about, outcome = suggestion(c), outcomes.get(c.key)
        waits = about is None and outcome is None
        unchecked = bool(standing) and waits and names.key(c.key) not in judged
        return Found(c.key, c.text, about, outcome, unchecked)

    return MeetingDecisions(meeting.series_id, [found_line(c) for c in lines], recorded)


def _standing(conn: sqlite3.Connection, meeting: Meeting) -> list[tuple[int, str, list[Version]]]:
    """What stood when the meeting was held (id, newest text, its versions until then): later meetings
    and its own versions do not count."""
    if meeting.series_id is None:
        return []
    day = meeting_date(meeting.started_at).isoformat()
    return [
        (d.id, earlier[0].text, earlier)
        for d in series_decisions(conn, meeting.series_id)
        if (earlier := [v for v in d.versions if v.meeting_id != meeting.id and v.decided_on <= day])
        and earlier[0].kind != "dropped"
    ]


def _judgements(conn: sqlite3.Connection, meeting_id: int) -> dict[str, tuple[text.Judged, int | None]]:
    rows = conn.execute(
        "SELECT match_key, kind, decision_id FROM decision_judgements WHERE meeting_id = ?", (meeting_id,)
    )
    return {r["match_key"]: (r["kind"], r["decision_id"]) for r in rows}


def _was_read_at(conn: sqlite3.Connection, meeting_id: int, host: str) -> bool:
    """Whether the service at this host was sent the meeting. A summary always sends the transcript. A
    comparison leaves out one that is too long, and an update with the person's choices sends only the
    draft; for a meeting without a transcript the compared notes are the meeting."""
    summaries = conn.execute("SELECT destination FROM summaries WHERE meeting_id = ?", (meeting_id,))
    if any(went_to(r["destination"], host) for r in summaries):
        return True
    comparisons = conn.execute(
        "SELECT destination, json_extract(result_json, '$.transcript_used') AS with_transcript"
        " FROM comparisons WHERE meeting_id = ? AND updated_from_id IS NULL",
        (meeting_id,),
    )
    sent = [r["with_transcript"] for r in comparisons if went_to(r["destination"], host)]
    return any(sent) or (bool(sent) and not store.has_transcript(conn, meeting_id))


def _asked_by(conn: sqlite3.Connection, meeting: Meeting) -> list[int | str | None]:
    """For each summary of the meeting, newest first: None when it is in the meeting's language, or else the
    meeting type whose instructions ask for another one: the instructions of today, for an earlier summary.
    The app does not know which language that is. A summary that it can't tell this of is like no other
    meeting's."""
    unknown = f"unknown in meeting {meeting.id}"
    rows = conn.execute(
        "SELECT s.template_id, t.prompt, EXISTS (SELECT 1 FROM jobs j WHERE j.meeting_id = s.meeting_id"
        " AND j.language IS NOT NULL AND j.step != 'transcribe' AND j.created_at > s.created_at)"
        " AS before_the_change"
        " FROM summaries s LEFT JOIN templates t ON t.id = s.template_id"
        " WHERE s.meeting_id = ? AND s.engine != ? ORDER BY s.id DESC",
        (meeting.id, store.EDITED_ENGINE),
    ).fetchall()
    found: list[int | str | None] = []
    for row in rows:
        if row["before_the_change"]:
            # Written when the meeting was taken to be in another language. While the job transcribes, or when
            # that failed, the meeting has the language it had.
            found.append(unknown)
            continue
        asks = None if found else meeting.other_language
        if asks is None and row["prompt"] is not None:
            asks = names_another_language(row["prompt"], meeting.language or "")
        found.append(None if asks is not None and not asks else row["template_id"] or unknown)
    return found or [None]


def _may_be_in_another_language(conn: sqlite3.Connection, meeting: Meeting, others: Iterable[int]) -> bool:
    """Whether a decision from the summaries of the other meetings may be in another language than those from
    this meeting's latest one."""
    mine, my_language = _asked_by(conn, meeting)[0], normalize_language(meeting.language or "")
    for other in (store.get_meeting(conn, i) for i in others):
        language = normalize_language(other.language or "")
        if my_language and language and my_language != language:
            return True
        # It can be from an earlier summary: what is in the log stays when the summary is written again.
        if any(asked != mine for asked in _asked_by(conn, other)):
            return True
    return False


def _most_likely(
    lines: list[str], standing: list[tuple[int, str, list[Version]]]
) -> list[tuple[int, str, list[Version]]]:
    """The standing decisions the engine is shown, by number: all of them when there are not too many."""
    if len(standing) <= text.MAX_JUDGED:
        return standing
    by_age = sorted(standing, key=lambda s: (s[2][0].decided_on, s[2][0].id))
    picked = text.most_likely(lines, [body for _, body, _ in by_age], text.MAX_JUDGED)
    ids = {by_age[i][0] for i in picked}
    return [s for s in standing if s[0] in ids]


def judge(conn: sqlite3.Connection, meeting_id: int, engine: SummaryEngine) -> int:
    """Asks the engine what each found line is against the standing decisions, and keeps the answers
    as suggestions. A service outside this PC only sees decisions from meetings that the same service
    already read. In a long series the engine sees the ones the lines are most likely about. Without any to
    show, it is not asked. Returns how many lines got an answer."""
    meeting = store.get_meeting(conn, meeting_id)
    lines = _lines(conn, meeting_id)[: text.MAX_JUDGED]
    bodies = [c.text for c in lines]
    standing = _standing(conn, meeting)

    def allowed(versions: list[Version]) -> bool:
        meetings = {v.meeting_id for v in versions}
        return all(m is not None and _was_read_at(conn, m, engine.host) for m in meetings)

    may_see = [s for s in standing if engine.is_local or allowed(s[2])]
    may_see_ids = {decision_id for decision_id, _, _ in may_see}
    shown = _most_likely(bodies, may_see)
    shown_ids = {decision_id for decision_id, _, _ in shown}
    # What the engine is not shown is compared here, by words: a line that shares one with it waits. Words
    # say nothing across languages, so every line waits when the engine may not see a decision that may be in
    # another. Earlier versions count too: a later one often only says what changed, not about what.
    not_shown = [v for decision_id, _, versions in standing if decision_id not in shown_ids for v in versions]
    surely_new = text.about_none(bodies, [v.text for v in not_shown])
    unseen = {v.meeting_id for v in not_shown if v.decision_id not in may_see_ids}
    if _may_be_in_another_language(conn, meeting, unseen - {None}):
        surely_new = set()
    answers: dict[int, tuple[text.Judged, int | None]] = {}
    if lines and shown:
        user = text.judge_message(bodies, [body for _, body, _ in shown])
        # No cap on the answer when the input fits: a thinking model spends it before it writes.
        fits = text_size(text.JUDGE_SYSTEM, user) <= engine.input_limit()
        reply = engine.complete(
            system=text.JUDGE_SYSTEM,
            user=user,
            max_output_tokens=None if fits else text.MAX_JUDGED * 12,
        )
        answers = text.parse_judgement(reply, len(lines), len(shown))
    elif standing:
        answers = {index: ("new", None) for index in surely_new}
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM decision_judgements WHERE meeting_id = ?", (meeting_id,))
        for index, (kind, about) in answers.items():
            if kind == "new" and index not in surely_new:
                continue
            conn.execute(
                "INSERT INTO decision_judgements (meeting_id, match_key, kind, decision_id)"
                " VALUES (?, ?, ?, ?)",
                (meeting_id, lines[index].key, kind, None if about is None else shown[about][0]),
            )
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return len(answers)


def _outcomes(conn: sqlite3.Connection, meeting_id: int) -> dict[str, Outcome]:
    return dict(
        conn.execute("SELECT match_key, outcome FROM decision_candidates WHERE meeting_id = ?", (meeting_id,))
    )


def pending(conn: sqlite3.Connection) -> list[Pending]:
    """The meetings that still have found decisions to say something about, newest first. Every meeting is
    looked through: until someone answers, the log says that an older decision still stands."""
    rows = conn.execute(
        "SELECT id, title, text_language, started_at, series_id FROM meetings WHERE archived_at IS NULL"
        " ORDER BY started_at DESC, id DESC"
    ).fetchall()
    found: list[Pending] = []
    for row in rows:
        count = _to_decide(conn, row["id"])
        if count:
            found.append(Pending(*row, count))
    return found


def _to_decide(conn: sqlite3.Connection, meeting_id: int) -> int:
    outcomes = _outcomes(conn, meeting_id)
    return sum(1 for c in _lines(conn, meeting_id, outcomes) if c.key not in outcomes)


def earlier_meetings(conn: sqlite3.Connection, meeting_id: int) -> list[EarlierMeeting]:
    """The meetings held before this one in its series, newest first; none without a series. Only
    the newest are looked through for decisions."""
    rows = conn.execute(
        "SELECT e.id, e.title, e.started_at FROM meetings e JOIN meetings m ON m.series_id = e.series_id"
        " WHERE m.id = ? AND e.archived_at IS NULL AND (e.started_at, e.id) < (m.started_at, m.id)"
        " ORDER BY e.started_at DESC, e.id DESC",
        (meeting_id,),
    ).fetchall()
    return [
        EarlierMeeting(*row, _to_decide(conn, row["id"]) if index < EARLIER_TO_DECIDE else 0)
        for index, row in enumerate(rows)
    ]


def record(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    kind: Kind,
    body: str,
    person: str | None = None,
    decision_id: int | None = None,
    candidate_key: str | None = None,
) -> Version:
    """Adds a version to the log of the meeting's series: a new decision when decision_id is None
    (kind must be agreed), else the next version of that decision."""
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.series_id is None:
        raise DecisionError("choose a meeting series first")
    return _add(
        conn,
        meeting.series_id,
        meeting_date(meeting.started_at).isoformat(),
        kind=kind,
        body=body,
        person=person,
        decision_id=decision_id,
        meeting_id=meeting_id,
        candidate_key=candidate_key,
    )


def record_by_hand(
    conn: sqlite3.Connection,
    series_id: int,
    decided_on: str,
    *,
    kind: Kind,
    body: str,
    person: str | None = None,
    decision_id: int | None = None,
) -> Version:
    """Adds a version that no meeting stands behind, such as a requirement agreed in a chat."""
    get_series(conn, series_id)
    return _add(conn, series_id, decided_on, kind=kind, body=body, person=person, decision_id=decision_id)


def _add(
    conn: sqlite3.Connection,
    series_id: int,
    decided_on: str,
    *,
    kind: Kind,
    body: str,
    person: str | None,
    decision_id: int | None,
    meeting_id: int | None = None,
    candidate_key: str | None = None,
) -> Version:
    if decision_id is None and kind != "agreed":
        raise DecisionError("say which decision was changed or dropped")
    conn.execute("BEGIN IMMEDIATE")
    try:
        done = conn.execute(
            "SELECT 1 FROM decision_candidates"
            " WHERE meeting_id = ? AND match_key = ? AND outcome = 'recorded'",
            (meeting_id, candidate_key),
        ).fetchone()
        if done is not None:
            raise DecisionError("this line is in the log already")
        version_id = _insert(
            conn, series_id, decided_on, kind, body, person, decision_id, meeting_id, candidate_key
        )
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return _versions(conn, "v.id = ?", (version_id,), "v.id")[0]


def _insert(
    conn: sqlite3.Connection,
    series_id: int,
    decided_on: str,
    kind: Kind,
    body: str,
    person: str | None,
    decision_id: int | None,
    meeting_id: int | None,
    candidate_key: str | None,
) -> int:
    now = store.now_iso()
    if decision_id is None:
        number = conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 FROM decisions WHERE series_id = ?", (series_id,)
        ).fetchone()[0]
        decision_id = conn.execute(
            "INSERT INTO decisions (series_id, number, title, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (series_id, number, text.title_of(body), kind, now, now),
        ).lastrowid
    else:
        row = conn.execute("SELECT series_id FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if row is None or row["series_id"] != series_id:
            raise DecisionError("that decision is not in this series")
    version_id = conn.execute(
        "INSERT INTO decision_versions"
        " (decision_id, meeting_id, kind, text, person, decided_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (decision_id, meeting_id, kind, body, person, decided_on, now),
    ).lastrowid
    _refresh(conn, decision_id, now)
    if candidate_key and meeting_id is not None:
        _mark(conn, meeting_id, candidate_key, "recorded", version_id)
    return version_id


def log_found_if_new(conn: sqlite3.Connection, meeting_id: int) -> int:
    """Logs the meeting's new decisions and marks the ones said before, when nobody has said anything
    about its lines yet, so a redo keeps the person's choices. Changed and dropped stay for the person
    to confirm. Returns how many lines were settled."""
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.series_id is None:
        return 0
    decided_on = meeting_date(meeting.started_at).isoformat()
    settled = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Read inside the write lock, so a choice or decision saved meanwhile is never overwritten.
        touched = conn.execute(
            "SELECT 1 FROM decision_candidates WHERE meeting_id = ?"
            " UNION ALL SELECT 1 FROM decision_versions WHERE meeting_id = ?",
            (meeting_id, meeting_id),
        ).fetchone()
        if touched is None:
            lines = text.extract(_source_text(conn, meeting_id))[: text.MAX_JUDGED]
            standing = {decision_id for decision_id, _, _ in _standing(conn, meeting)}
            judged = _judgements(conn, meeting_id)
            for line in lines:
                kind, about = judged.get(line.key, (None, None))
                # With nothing in the log yet, every line is new without asking the engine.
                if kind == "new" or (kind is None and not standing):
                    _insert(
                        conn,
                        meeting.series_id,
                        decided_on,
                        "agreed",
                        line.text,
                        None,
                        None,
                        meeting_id,
                        line.key,
                    )
                    settled += 1
                elif kind == "same" and about in standing:
                    _mark(conn, meeting_id, line.key, "same", None)
                    settled += 1
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return settled


def redate(conn: sqlite3.Connection, meeting: store.Meeting) -> None:
    """The meeting's day was corrected, and what it put in the log was decided on that day. Runs inside
    the caller's transaction."""
    day = meeting_date(meeting.started_at).isoformat()
    moved = conn.execute(
        "SELECT DISTINCT decision_id FROM decision_versions WHERE meeting_id = ? AND decided_on != ?",
        (meeting.id, day),
    ).fetchall()
    conn.execute("UPDATE decision_versions SET decided_on = ? WHERE meeting_id = ?", (day, meeting.id))
    now = store.now_iso()
    for row in moved:
        # Another version may be the newest now.
        _refresh(conn, row["decision_id"], now)


def keep_names(conn: sqlite3.Connection, meeting_id: int) -> None:
    """Write the speakers' names into what the meeting put in a log: they go when the meeting does."""
    versions = _versions(conn, "v.meeting_id = ?", (meeting_id,), "v.id")
    if not versions:
        return
    names = store.speaker_names(conn, meeting_id)
    # "Meg" can be a colleague, whom the user typed: what was typed is kept then.
    typed = dict(conn.execute("SELECT id, person FROM decision_versions WHERE meeting_id = ?", (meeting_id,)))
    for version in versions:
        # A decision is named after its first version, so its title is this meeting's only then.
        row = conn.execute(
            "SELECT id, title FROM decisions WHERE id = ? AND ? = (SELECT v.id FROM decision_versions v"
            " WHERE v.decision_id = decisions.id ORDER BY v.decided_on, v.id LIMIT 1)",
            (version.decision_id, version.id),
        ).fetchone()
        if row is not None:
            title = _named_title(conn, row["title"], version)
            conn.execute("UPDATE decisions SET title = ? WHERE id = ?", (title, row["id"]))
    conn.executemany(
        "UPDATE decision_versions SET text = ?, person = ? WHERE id = ?",
        [
            (v.text, typed[v.id] if names.may_be_me_or_a_name(typed[v.id] or "") else v.person, v.id)
            for v in versions
        ],
    )


def _refresh(conn: sqlite3.Connection, decision_id: int, now: str) -> None:
    """The decision's status follows its newest version; a decision without versions is gone."""
    newest = conn.execute(
        "SELECT kind FROM decision_versions WHERE decision_id = ? ORDER BY decided_on DESC, id DESC LIMIT 1",
        (decision_id,),
    ).fetchone()
    if newest is None:
        conn.execute("DELETE FROM decisions WHERE id = ?", (decision_id,))
    else:
        conn.execute(
            "UPDATE decisions SET status = ?, updated_at = ? WHERE id = ?", (newest["kind"], now, decision_id)
        )


def _mark(
    conn: sqlite3.Connection, meeting_id: int, key: str, outcome: Outcome, version_id: int | None
) -> None:
    conn.execute(
        "INSERT INTO decision_candidates (meeting_id, match_key, outcome, version_id) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (meeting_id, match_key) DO UPDATE SET outcome = excluded.outcome,"
        " version_id = excluded.version_id",
        (meeting_id, key, outcome, version_id),
    )


def set_aside(conn: sqlite3.Connection, meeting_id: int, key: str, outcome: Outcome | None) -> None:
    """Same as before, or not a decision; None asks about the line again. A recorded line is undone
    by removing its version."""
    store.get_meeting(conn, meeting_id)
    current = conn.execute(
        "SELECT outcome FROM decision_candidates WHERE meeting_id = ? AND match_key = ?", (meeting_id, key)
    ).fetchone()
    if current is not None and current["outcome"] == "recorded":
        raise DecisionError("this line is in the log; remove it from the log first")
    if outcome is None:
        conn.execute(
            "DELETE FROM decision_candidates WHERE meeting_id = ? AND match_key = ?", (meeting_id, key)
        )
    elif outcome == "recorded":
        raise DecisionError("a line is recorded by adding it to the log")
    else:
        _mark(conn, meeting_id, key, outcome, None)


def remove_version(conn: sqlite3.Connection, version_id: int) -> None:
    """Takes one version out of the log again; the line it came from is asked about again."""
    row = conn.execute("SELECT decision_id FROM decision_versions WHERE id = ?", (version_id,)).fetchone()
    if row is None:
        raise KeyError(f"decision version {version_id}")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM decision_versions WHERE id = ?", (version_id,))
        _refresh(conn, row["decision_id"], store.now_iso())
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise


def correct_version(
    conn: sqlite3.Connection, version_id: int, *, kind: Kind | None = None, body: str | None = None
) -> None:
    """Corrects what a version says happened to its decision, or its wording. A decision starts as
    agreed, and is named after its first version."""
    row = conn.execute("SELECT decision_id FROM decision_versions WHERE id = ?", (version_id,)).fetchone()
    if row is None:
        raise KeyError(f"decision version {version_id}")
    conn.execute("BEGIN IMMEDIATE")
    try:
        first = conn.execute(
            "SELECT id FROM decision_versions WHERE decision_id = ? ORDER BY decided_on, id LIMIT 1",
            (row["decision_id"],),
        ).fetchone()
        if kind is not None:
            if first["id"] == version_id and kind != "agreed":
                raise DecisionError("the first version of a decision is where it was agreed")
            conn.execute("UPDATE decision_versions SET kind = ? WHERE id = ?", (kind, version_id))
        if body is not None:
            conn.execute("UPDATE decision_versions SET text = ? WHERE id = ?", (body, version_id))
            if first["id"] == version_id:
                conn.execute(
                    "UPDATE decisions SET title = ? WHERE id = ?", (text.title_of(body), row["decision_id"])
                )
        _refresh(conn, row["decision_id"], store.now_iso())
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise


def remove_decision(conn: sqlite3.Connection, decision_id: int) -> None:
    """Takes a whole decision out of the log; the lines it came from are asked about again."""
    if conn.execute("DELETE FROM decisions WHERE id = ?", (decision_id,)).rowcount == 0:
        raise KeyError(f"decision {decision_id}")
