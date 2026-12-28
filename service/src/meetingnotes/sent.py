"""Where the text of a meeting has really been: read from what the engines answered, not from the settings,
which say only where the next text goes."""
import sqlite3
from dataclasses import dataclass, field

from meetingnotes.engines.claude_api import API_HOST
from meetingnotes.engines.ollama import is_loopback_host

ON_THIS_PC = "this PC"
CLAUDE = f"Anthropic ({API_HOST})"

# An answer that no text was kept of, such as one that was cut off or a deleted question, is found by its
# usage. What a person wrote or edited has no destination and an engine name no service has.
_ANSWERS = """
SELECT engine, destination, created_at AS at, 0 AS outside FROM summaries WHERE meeting_id = :id
UNION ALL SELECT engine, destination, created_at, 0 FROM comparisons WHERE meeting_id = :id
UNION ALL SELECT engine, destination, answered_at, 0 FROM questions WHERE meeting_id = :id
    AND engine IS NOT NULL
UNION ALL SELECT engine, destination, created_at, cost_basis != 'local' FROM engine_usage
    WHERE meeting_id = :id
ORDER BY at
"""


@dataclass(frozen=True)
class Service:
    destination: str
    host: str


@dataclass(frozen=True)
class Sent:
    # The services outside this PC, the first one first.
    services: list[Service] = field(default_factory=list)
    # The engines that read the meeting on this PC, as long as no service outside it has.
    kept_engines: list[str] = field(default_factory=list)


def of_meeting(conn: sqlite3.Connection, meeting_id: int) -> Sent:
    services: dict[str, Service] = {}
    here: dict[str, None] = {}
    unnamed = False
    for row in conn.execute(_ANSWERS, {"id": meeting_id}):
        where = row["destination"] or _by_engine(row["engine"])
        if where is None:
            # Usage from before its destination was kept: outside this PC, but not known where.
            unnamed = unnamed or bool(row["outside"])
            continue
        host = _host(where)
        if where == ON_THIS_PC or is_loopback_host(host):
            here[row["engine"]] = None
        else:
            # The latest name of a service that was renamed.
            services[host] = Service(where, host)
    return Sent(list(services.values()), [] if services or unnamed else list(here))


def _by_engine(engine: str) -> str | None:
    """Older versions kept no destination; these two engines have only ever had one."""
    return {"ollama": ON_THIS_PC, "claude_api": CLAUDE, "claude": CLAUDE}.get(engine)


def _host(destination: str) -> str:
    """The host in what engines.status.destination() says: "Name (host)", or the host alone."""
    return destination.rpartition(" (")[2].removesuffix(")") if destination.endswith(")") else destination
