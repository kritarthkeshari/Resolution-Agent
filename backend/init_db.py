"""
init_db.py — create the schema and load the demo data.

Decision-Making Resolution Agent
Author: Kritarth Keshari

Runs db/schema.sql (create tables) then db/seed.sql (upsert demo rows) against
DATABASE_URL. Both files are idempotent, so this is safe to run repeatedly — it
is how you reset the demo data to a known state.

    python init_db.py

Requires the Postgres server to be reachable (e.g. `docker compose up -d`).
Uses psycopg directly, so you do NOT need the psql command-line client.
"""

import os
import sys

import psycopg

from db import DATABASE_URL

HERE = os.path.dirname(__file__)
SCHEMA = os.path.join(HERE, "db", "schema.sql")
SEED = os.path.join(HERE, "db", "seed.sql")


def _run_file(cur, path):
    with open(path, "r", encoding="utf-8") as fh:
        sql = fh.read()
    cur.execute(sql)
    print(f"  applied {os.path.relpath(path, HERE)}")


def main():
    print(f"Connecting to {DATABASE_URL} ...")
    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                _run_file(cur, SCHEMA)
                _run_file(cur, SEED)
            conn.commit()

            # Quick confirmation so you can see it worked.
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM items;")
                items = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM orders;")
                orders = cur.fetchone()[0]
        print(f"Done. Database ready: {items} items, {orders} orders seeded.")
    except psycopg.OperationalError as exc:
        print(
            "\nCould not connect to Postgres. Is the server running?\n"
            "  Start it with:  docker compose up -d\n"
            f"\nDetails: {exc}",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
