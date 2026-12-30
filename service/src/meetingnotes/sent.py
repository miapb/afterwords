"""Where the text of a meeting has really been: read from what the engines answered, not from the settings,
which say only where the next text goes."""
import sqlite3
from dataclasses import dataclass

from meetingnotes.engines.claude_api import API_HOST
from meetingnotes.engines.ollama import is_loopback_host

ON_THIS_PC = "this PC"
CLAUDE = f"Anthropic ({API_HOST})"

# An answer that no text was kept of, such as one that was cut off or a deleted question, is found by its
# usage. What a person wrote or edited has no destination and an engine name no service has.
_ANSWERS = """
SELECT engine, destination, created_at AS at FROM summaries WHERE meeting_id = :id
UNION ALL SELECT engine, destination, created_at FROM comparisons WHERE meeting_id = :id
UNION ALL SELECT engine, destination, answered_at FROM questions WHERE meeting_id = :id
    AND engine IS NOT NULL
UNION ALL SELECT engine, destination, created_at FROM engine_usage WHERE meeting_id = :id
ORDER BY at
"""


@dataclass(frozen=True)
class Service:
    destination: str
    host: str


def of_meeting(conn: sqlite3.Connection, meeting_id: int) -> list[Service]:
    """The services outside this PC that answered with text of the meeting, the first one first."""
    services: dict[str, Service] = {}
    for row in conn.execute(_ANSWERS, {"id": meeting_id}):
        where = row["destination"] or _by_engine(row["engine"])
        if where is None or where == ON_THIS_PC:
            continue
        host = _host(where)
        if not is_loopback_host(host):
            # The latest name of a service that was renamed.
            services[host] = Service(where, host)
    return list(services.values())


def _by_engine(engine: str) -> str | None:
    """Older versions kept no destination; these engines have only ever had one."""
    return {"ollama": ON_THIS_PC, "local": ON_THIS_PC, "claude_api": CLAUDE, "claude": CLAUDE}.get(engine)


def _host(destination: str) -> str:
    """The host in what engines.status.destination() says: "Name (host)", or the host alone."""
    return destination.rpartition(" (")[2].removesuffix(")") if destination.endswith(")") else destination
