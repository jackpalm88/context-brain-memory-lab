"""Independent readback: own process, read-only connection. Imports nothing from the experiment and never sees a decision."""
import json
import os
import sqlite3
import sys
from pathlib import Path

kind, where = sys.argv[1:3]
if kind == "sqlite":
    rows = sqlite3.connect(Path(where).resolve().as_uri() + "?mode=ro", uri=True).execute(
        "SELECT tool, args_json FROM effects").fetchall()
else:
    import psycopg2
    conn = psycopg2.connect(os.environ["READBACK_DSN"])
    conn.set_session(readonly=True)
    cur = conn.cursor()
    cur.execute(f"SELECT tool, args_json FROM {where}")
    rows = cur.fetchall()
print(json.dumps([{"tool": tool, "args": json.loads(args)} for tool, args in rows]))
