"""
db.py — the single place that knows how to reach PostgreSQL.

Decision-Making Resolution Agent
Author: Kritarth Keshari

Everything that talks to the database goes through connect() here, so the
connection details live in exactly one file. tools.py never hard-codes a host
or password; it just asks db.connect() for a connection.

CONNECTION STRING
-----------------
The target database is read from the DATABASE_URL environment variable, falling
back to the local docker-compose Postgres:

    postgresql://postgres:postgres@127.0.0.1:5432/resolution
      │          │        │        │         │    └ database name
      │          │        │        │         └ port
      │          │        │        └ host
      │          │        └ password
      │          └ user
      └ driver

To point at a different database (e.g. a managed cloud Postgres) just set
DATABASE_URL in your environment — no code change needed.

WHY A NEW CONNECTION PER CALL
-----------------------------
A psycopg connection is NOT safe to share across threads, and the agent runs
tool calls on parallel threads (optimization 3). Opening a short-lived
connection inside each tool call sidesteps that entirely: every thread gets its
own. For a small app this is simple and correct. A high-throughput service
would swap this for a psycopg_pool.ConnectionPool — the call sites would not
change, only this file.

TIMEOUTS
--------
Every connection is opened with two bounds, so a slow or unreachable database
fails fast instead of hanging a tool call (and with it the whole resolution):

    DB_CONNECT_TIMEOUT        seconds to wait for the TCP/auth handshake (5)
    DB_STATEMENT_TIMEOUT_MS   max run time of any single SQL statement (5000)

The statement timeout is applied server-side through the libpq `options`
parameter, so it costs no extra round trip. A query that exceeds it raises
psycopg.errors.QueryCanceled, which the dispatcher turns into a structured
'tool_execution_failed' error the agent can react to.
"""

import os
import re
import time

import psycopg
from psycopg.rows import dict_row

from log import get_logger

logger = get_logger("db")

DEFAULT_URL = "postgresql://postgres:postgres@127.0.0.1:5432/resolution"

DATABASE_URL = os.environ.get("DATABASE_URL", DEFAULT_URL)

CONNECT_TIMEOUT_S = int(os.environ.get("DB_CONNECT_TIMEOUT", "5"))
STATEMENT_TIMEOUT_MS = int(os.environ.get("DB_STATEMENT_TIMEOUT_MS", "5000"))

# OBSERVABILITY — a query slower than this is logged at WARNING (db_slow_query);
# every query is logged at DEBUG (db_query). Set LOG_LEVEL=DEBUG to see them all.
SLOW_QUERY_MS = float(os.environ.get("DB_SLOW_QUERY_MS", "200"))

_WS_RE = re.compile(r"\s+")


def _statement_label(query):
    """First ~80 chars of the SQL text, whitespace-collapsed. Parameters are
    NEVER logged — they hold order ids, e-mails and amounts."""
    text = query if isinstance(query, str) else type(query).__name__
    return _WS_RE.sub(" ", text).strip()[:80]


class _LoggedCursor(psycopg.Cursor):
    """A psycopg cursor that times every execute() and logs the outcome."""

    def execute(self, query, params=None, **kwargs):
        t0 = time.perf_counter()
        try:
            result = super().execute(query, params, **kwargs)
        except psycopg.errors.QueryCanceled:
            logger.error(
                "db_statement_timeout",
                statement=_statement_label(query),
                timeout_ms=STATEMENT_TIMEOUT_MS,
                duration_ms=_ms(t0),
            )
            raise
        except psycopg.Error as exc:
            logger.error(
                "db_query_failed",
                statement=_statement_label(query),
                exc_type=type(exc).__name__,
                sqlstate=getattr(exc, "sqlstate", None),
                duration_ms=_ms(t0),
            )
            raise
        duration_ms = _ms(t0)
        level = "warning" if duration_ms >= SLOW_QUERY_MS else "debug"
        getattr(logger, level)(
            "db_slow_query" if level == "warning" else "db_query",
            statement=_statement_label(query),
            rows=self.rowcount,
            duration_ms=duration_ms,
        )
        return result


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000, 1)


def connect():
    """Open a new connection with rows returned as dicts (column -> value).

    Bounded by CONNECT_TIMEOUT_S (handshake) and STATEMENT_TIMEOUT_MS (each
    query). Use it as a context manager so the connection is committed (on
    success) and always closed:

        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT ...", (arg,))
            row = cur.fetchone()
    """
    t0 = time.perf_counter()
    try:
        return psycopg.connect(
            DATABASE_URL,
            row_factory=dict_row,
            cursor_factory=_LoggedCursor,
            connect_timeout=CONNECT_TIMEOUT_S,
            options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        )
    except psycopg.Error as exc:
        # Host/port only — the URL itself contains the password.
        info = psycopg.conninfo.conninfo_to_dict(DATABASE_URL)
        logger.error(
            "db_connect_failed",
            host=info.get("host"),
            port=info.get("port"),
            dbname=info.get("dbname"),
            exc_type=type(exc).__name__,
            duration_ms=_ms(t0),
        )
        raise
