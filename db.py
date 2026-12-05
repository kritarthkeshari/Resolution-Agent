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
"""

import os

import psycopg
from psycopg.rows import dict_row

DEFAULT_URL = "postgresql://postgres:postgres@127.0.0.1:5432/resolution"

DATABASE_URL = os.environ.get("DATABASE_URL", DEFAULT_URL)


def connect():
    """Open a new connection with rows returned as dicts (column -> value).

    Use it as a context manager so the connection is committed (on success) and
    always closed:

        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT ...", (arg,))
            row = cur.fetchone()
    """
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)
