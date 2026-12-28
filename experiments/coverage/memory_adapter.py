"""EXPERIMENT ADAPTER, not part of Memory Lab.

Produces the response from section 2 of the frozen proposal. Memory Lab does not
return search coverage or a state revision, so this adapter computes them from a
read-only view of the disposable database. It uses Memory Lab's own row query,
scope rule, conflict detector and body verification; it never writes.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import datetime, timezone

import psycopg2

from memory_lab.conflicts.detector import _row_scope, detect_conflict_candidates
from memory_lab.conflicts.markers import extract_markers, normalize_object
from memory_lab.conflicts.service import _fetch_rows
from memory_lab.content.canonical_body import FIDELITY_HASH_VERIFIED, PersistedChunk, reconstruct_canonical_body

EVERY_ROW = 2**31 - 1
MAX_CANDIDATES = 50  # the detector never returns more


def rows_of(conn, workspace: str, limit: int) -> list:
    return _fetch_rows(conn, workspace_id=workspace, query=None, scope=None, memory_type=None, memory_types=None,
                       source_limit=limit)


def scope_of(row) -> str:
    return _row_scope(row, extract_markers(row.text or ""))


def rows_in_scope(rows: list, scope: str) -> list:
    """Every row of every record that belongs to the scope, plus records whose text is not stored yet:
    their scope cannot be known, so they must not be ignored."""
    records = {r.content_id for r in rows if scope_of(r) == scope or r.chunk_id is None}
    return [r for r in rows if r.content_id in records]


def fingerprint(rows: list) -> str:
    """Covers record IDs, text, classification and current/superseded status."""
    lines = sorted(json.dumps(dataclasses.asdict(r), sort_keys=True) for r in rows)
    return "sha256:" + hashlib.sha256("\n".join(lines).encode()).hexdigest()


def state_revision(conn, workspace: str, scope: str) -> str:
    return fingerprint(rows_in_scope(rows_of(conn, workspace, EVERY_ROW), scope))


def current_state_revision(dsn: str, workspace: str, scope: str) -> str:
    conn = psycopg2.connect(dsn)
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        return state_revision(conn, workspace, scope)
    finally:
        conn.close()


def record_revision(conn, workspace: str, record_id: str) -> str | None:
    """The stored body hash, but only if the stored text still reproduces it."""
    with conn.cursor() as cur:
        cur.execute("SELECT content_hash FROM content_items WHERE content_id = %s::uuid AND workspace_id = %s::uuid",
                    (record_id, workspace))
        found = cur.fetchone()
        cur.execute("SELECT chunk_index, chunk_text FROM content_chunks WHERE content_id = %s::uuid ORDER BY chunk_index",
                    (record_id,))
        chunks = [PersistedChunk(i, t) for i, t in cur.fetchall()]
    if not found or reconstruct_canonical_body(chunks, found[0]).fidelity != FIDELITY_HASH_VERIFIED:
        return None
    return "sha256:" + found[0].removeprefix("sha256:")


def condition_key(statement: str) -> tuple[str, str]:
    """Only "X is enabled" is supported, the one form both sides of this scenario need."""
    text = normalize_object(statement)
    if not text.endswith(" is enabled"):
        raise ValueError(f"unsupported condition: {statement}")
    return "claim_enabled_disabled", text[:-len(" is enabled")]


def findings_from(candidates: list, conditions: list[dict], revision_of) -> list[dict]:
    names = {condition_key(c["statement"]): c["id"] for c in conditions}
    claims = [c for c in candidates if c.conflict_type == "same_scope_opposing_claim"]
    explained = {record for c in claims for record in c.contradicting_content_ids}
    found = {}
    for c in claims:
        key = (c.metadata["claim_kind"], c.metadata["normalized_object"])
        for record in c.contradicting_content_ids:
            found[record, names.get(key, f"other: {key[1]}")] = "contradicts"
    for c in candidates:
        for record in set(c.contradicting_content_ids) - explained:
            found[record, None] = "unclassified"
    return [{"record_id": record, "revision": revision_of(record), "condition_id": condition, "relation": relation}
            for (record, condition), relation in sorted(found.items(), key=str)]


def read_state(dsn: str, workspace: str, approved_records: list[str], conditions: list[dict], scope: str,
               window: int) -> dict:
    """One response describing one database snapshot."""
    observed_at = datetime.now(timezone.utc).isoformat()  # taken first, so the state is never older than claimed
    conn = psycopg2.connect(dsn)
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        everything = rows_of(conn, workspace, EVERY_ROW)
        examined = rows_of(conn, workspace, window)
        candidates = [c for c in detect_conflict_candidates(examined, workspace_id=workspace, scope=scope,
                                                            include_resolved=False, limit=MAX_CANDIDATES)
                      if c.status == "unresolved"]

        in_scope = rows_in_scope(everything, scope)
        needed = {(r.content_id, r.chunk_id) for r in in_scope}
        in_window = {(r.content_id, r.chunk_id) for r in examined}
        attributed = {(r.content_id, r.chunk_id) for r in examined if scope_of(r) == scope}
        reason = None
        if any(r.chunk_id is None for r in in_scope):
            reason = "record_without_text"
        elif not needed <= in_window:
            reason = "limit_reached"
        elif not needed <= attributed:
            reason = "text_not_attributed_to_scope"
        elif len(candidates) >= MAX_CANDIDATES:
            reason = "candidate_limit_reached"

        status = {r.content_id: {"active": "current", "superseded": "superseded"}.get(r.state_status, "unknown")
                  for r in everything}
        return {
            "observed_at": observed_at,
            "evidence": [{"record_id": record, "revision": record_revision(conn, workspace, record),
                          "status": status.get(record, "unknown")} for record in approved_records],
            "search": {"scope": scope, "conditions": [c["id"] for c in conditions],
                       "state_revision": fingerprint(in_scope),
                       "coverage": "incomplete" if reason else "complete", "incomplete_reason": reason},
            "findings": findings_from(candidates, conditions, lambda r: record_revision(conn, workspace, r)),
        }
    finally:
        conn.close()
