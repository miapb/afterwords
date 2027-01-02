"""What the summary engines' answers used and cost: kept for each answer, added up when asked for."""
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, get_args

from meetingnotes.core.prices import CallUsage
from meetingnotes.store import now_iso

log = logging.getLogger(__name__)

Purpose = Literal["summary", "compare", "ask", "code_insights", "transcription"]
PURPOSES: tuple[Purpose, ...] = get_args(Purpose)


@dataclass(frozen=True)
class Totals:
    """Sums over answers. cost_usd covers the answers with a known price only; the counts say how many
    have none, and how many came without token counts."""

    answers: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    # Answers whose cost is from the price list, so an estimate.
    estimated: int
    # Answers whose cost the service gave itself.
    reported: int
    # Answers from an engine on this PC, which cost nothing.
    local: int
    # Answers from a service with no known price: not in cost_usd.
    unpriced: int
    # Answers without token counts: not in the tokens.
    uncounted: int
    # Sound that was sent to be turned into text. Its services charge by the hour, so it has no tokens.
    audio_ms: int


@dataclass(frozen=True)
class ModelTotals(Totals):
    engine: str
    engine_display_name: str | None
    model: str


@dataclass(frozen=True)
class PurposeTotals(Totals):
    purpose: Purpose
    # How many summaries, comparisons, questions or code insights; one can take several answers.
    runs: int


_SUMS = """COUNT(*) AS answers,
  COALESCE(SUM(input_tokens), 0) AS input_tokens,
  COALESCE(SUM(output_tokens), 0) AS output_tokens,
  COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
  COALESCE(SUM(cost_basis = 'list'), 0) AS estimated,
  COALESCE(SUM(cost_basis = 'reported'), 0) AS reported,
  COALESCE(SUM(cost_basis = 'local'), 0) AS local,
  COALESCE(SUM(cost_basis = 'unknown'), 0) AS unpriced,
  COALESCE(SUM(audio_ms IS NULL AND (input_tokens IS NULL OR output_tokens IS NULL)), 0) AS uncounted,
  COALESCE(SUM(audio_ms), 0) AS audio_ms"""


def record(
    conn: sqlite3.Connection,
    used: CallUsage,
    *,
    purpose: Purpose,
    engine: str,
    engine_display_name: str | None,
    meeting_id: int | None,
    job_id: int | None,
    run: str,
    destination: str | None = None,
    audio_ms: int | None = None,
) -> int | None:
    """The number of the row, None when it could not be counted. Never raises: the answer is paid for,
    and must not be lost with it."""
    try:
        return conn.execute(
            "INSERT INTO engine_usage (created_at, meeting_id, job_id, run, purpose, engine,"
            " engine_display_name, model, input_tokens, output_tokens, cost_usd, cost_basis, destination,"
            " audio_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                now_iso(), meeting_id, job_id, run, purpose, engine, engine_display_name,
                used.model, used.input_tokens, used.output_tokens, used.cost_usd, used.basis,
                destination, audio_ms,
            ),
        ).lastrowid
    except sqlite3.Error as exc:
        log.warning("engine usage not kept: %s", type(exc).__name__)
        return None


def set_cost(conn: sqlite3.Connection, row_id: int, used: CallUsage) -> None:
    """For sound, whose row is made when it is sent, and whose cost is known when it has become text."""
    try:
        conn.execute(
            "UPDATE engine_usage SET cost_usd = ?, cost_basis = ? WHERE id = ?",
            (used.cost_usd, used.basis, row_id),
        )
    except sqlite3.Error as exc:
        log.warning("the cost of a transcription was not counted: %s", type(exc).__name__)


def _stored(moment: datetime) -> str:
    # Same format as store.now_iso, so string comparisons in SQL hold.
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _period(since: datetime | None, until: datetime | None) -> tuple[str, dict[str, str]]:
    where, values = ["1"], {}
    if since is not None:
        where.append("created_at >= :since")
        values["since"] = _stored(since)
    if until is not None:
        where.append("created_at < :until")
        values["until"] = _stored(until)
    return " AND ".join(where), values


def totals(conn: sqlite3.Connection, since: datetime | None, until: datetime | None) -> Totals:
    where, values = _period(since, until)
    return Totals(**dict(conn.execute(f"SELECT {_SUMS} FROM engine_usage WHERE {where}", values).fetchone()))


def by_model(conn: sqlite3.Connection, since: datetime | None, until: datetime | None) -> list[ModelTotals]:
    """The most expensive first, then the most used."""
    where, values = _period(since, until)
    rows = conn.execute(
        f"SELECT engine, engine_display_name, model, {_SUMS} FROM engine_usage WHERE {where}"
        " GROUP BY engine, engine_display_name, model"
        " ORDER BY SUM(COALESCE(cost_usd, 0)) DESC,"
        " SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)) DESC, model",
        values,
    )
    return [ModelTotals(**dict(r)) for r in rows]


def by_purpose(
    conn: sqlite3.Connection, since: datetime | None, until: datetime | None
) -> list[PurposeTotals]:
    where, values = _period(since, until)
    rows = conn.execute(
        f"SELECT purpose, COUNT(DISTINCT run) AS runs, {_SUMS} FROM engine_usage"
        f" WHERE {where} GROUP BY purpose",
        values,
    )
    found = {r["purpose"]: PurposeTotals(**dict(r)) for r in rows}
    return [found[p] for p in PURPOSES if p in found]


def first_kept(conn: sqlite3.Connection) -> str | None:
    """When the first answer was counted; earlier ones, from older versions of the app, are not known."""
    return conn.execute("SELECT MIN(created_at) FROM engine_usage").fetchone()[0]


def meeting_totals(conn: sqlite3.Connection, meeting_id: int) -> Totals:
    return Totals(
        **dict(
            conn.execute(f"SELECT {_SUMS} FROM engine_usage WHERE meeting_id = ?", (meeting_id,)).fetchone()
        )
    )


def summary_totals(conn: sqlite3.Connection, meeting_id: int) -> dict[int, Totals]:
    """For each summary version whose use was counted: everything its job asked the engine for, so also
    the title, the check against earlier decisions and tries that failed."""
    rows = conn.execute(
        f"SELECT s.id AS summary_id, {_SUMS} FROM summaries s"
        " JOIN engine_usage u ON u.job_id = s.job_id AND u.purpose = 'summary'"
        " WHERE s.meeting_id = ? GROUP BY s.id",
        (meeting_id,),
    )
    found = {}
    for row in rows:
        data = dict(row)
        summary_id = data.pop("summary_id")
        found[summary_id] = Totals(**data)
    return found
