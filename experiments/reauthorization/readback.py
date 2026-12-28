"""Independent readback. Runs as its own process, opens the target read-only,
imports nothing from the gate or the runner, and never sees the decision."""
import json
import sqlite3
import sys
from pathlib import Path

db = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
rows = db.execute("SELECT tool, args_json FROM effects ORDER BY rowid").fetchall()
print(json.dumps({"writes": len(rows), "effects": [{"tool": t, "args": json.loads(a)} for t, a in rows]}))
