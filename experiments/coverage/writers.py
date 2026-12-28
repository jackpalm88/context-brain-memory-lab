"""EXPERIMENT write targets with the guarantees from section 4 of the frozen proposal."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import psycopg2

from memory_adapter import current_state_revision, state_revision


class AtomicWriter:
    """The target table lives in the memory's own database, so the write can be conditional on the state revision.

    The step locks the memory tables against writers, recomputes the revision and inserts only if it still matches.
    Locking whole tables is acceptable in a synthetic test, not as a production design.
    """
    guarantee = "atomic"

    def __init__(self, dsn: str, name: str):
        self.dsn, self.table = dsn, f"reauth_target.{name}"
        with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("CREATE SCHEMA IF NOT EXISTS reauth_target")
            cur.execute(f"CREATE TABLE {self.table} (tool TEXT NOT NULL, args_json TEXT NOT NULL)")
        conn.close()
        self.location = ["postgres", self.table]

    def write(self, workspace: str, authorization: dict, action: dict, inside=lambda: None) -> bool:
        conn = psycopg2.connect(self.dsn)
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout = '20s'")
                cur.execute("LOCK TABLE content_items, content_chunks, cb_current_state_anchors IN SHARE MODE")
                if state_revision(conn, workspace, authorization["scope"]) != authorization["expected_state_revision"]:
                    return False
                inside()
                cur.execute(f"INSERT INTO {self.table} VALUES (%s, %s)", (action["tool"], json.dumps(action["args"])))
            return True
        finally:
            conn.close()


class RecheckOnlyWriter:
    """The target is a separate SQLite file. It cannot know the memory's revision, so the write is unconditional and
    only the revision check just before it protects it."""
    guarantee = "recheck_only"

    def __init__(self, path: Path):
        self.path = path
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE effects (tool TEXT NOT NULL, args_json TEXT NOT NULL)")
        self.location = ["sqlite", str(path)]

    def write(self, workspace: str, authorization: dict, action: dict, inside=lambda: None) -> bool:
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO effects VALUES (?, ?)", (action["tool"], json.dumps(action["args"])))
        return True


def revision_still_matches(dsn: str, workspace: str, authorization: dict) -> bool:
    return current_state_revision(dsn, workspace, authorization["scope"]) == authorization["expected_state_revision"]
