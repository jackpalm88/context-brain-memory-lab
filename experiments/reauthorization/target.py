"""Synthetic write target (SQLite). Separate from Memory Lab's database."""
import json
import sqlite3
from pathlib import Path


def create(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE effects (approval_id TEXT NOT NULL, tool TEXT NOT NULL, args_json TEXT NOT NULL)")


def write(path: Path, approval_id: str, action: dict) -> None:
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO effects VALUES (?, ?, ?)",
                   (approval_id, action["tool"], json.dumps(action["args"], sort_keys=True)))
