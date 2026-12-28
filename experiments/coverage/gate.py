"""EXPERIMENT STAND-IN for an authorization gate: section 3 of the frozen proposal.

Not part of Memory Lab and not part of AIGov Core. Pure functions, no I/O.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime


class Unknown(Exception):
    """A required field is missing, malformed or unknown."""


def action_sha256(action: dict) -> str:
    return hashlib.sha256(json.dumps(action, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def need(ok) -> None:
    if not ok:
        raise Unknown


def text(value) -> str:
    need(isinstance(value, str) and value)
    return value


def instant(value) -> datetime:
    try:
        parsed = datetime.fromisoformat(text(value))
    except ValueError:
        raise Unknown from None
    need(parsed.tzinfo)
    return parsed


def validate(approval: dict, state: dict) -> None:
    """Rule 2: everything the later rules rely on must be present and known."""
    try:
        for item in approval["evidence"] + approval["acknowledged_findings"]:
            text(item["record_id"])
            text(item["revision"])
        need(approval["evidence"] and approval["conditions"])
        wanted = {text(c["id"]) for c in approval["conditions"] if text(c["statement"])}
        text(approval["required_search"]["scope"])
        need(wanted <= {text(c) for c in approval["required_search"]["conditions"]})
        need(type(approval["max_evidence_age_seconds"]) in (int, float) and isinstance(approval["accepted_gaps"], list))

        instant(state["observed_at"])
        records = [text(e["record_id"]) for e in state["evidence"]]
        need(len(records) == len(set(records)) and {e["record_id"] for e in approval["evidence"]} <= set(records))
        for e in state["evidence"]:
            text(e["revision"])
            need(e["status"] in ("current", "superseded"))
        search = state["search"]
        text(search["scope"])
        need(isinstance(search["conditions"], list) and all(text(c) for c in search["conditions"]))
        text(search["state_revision"])
        need(search["coverage"] in ("complete", "incomplete"))
        if search["coverage"] == "incomplete":
            text(search["incomplete_reason"])
        need(isinstance(state["findings"], list))
        for f in state["findings"]:
            text(f["record_id"])
            text(f["revision"])
            need(f["relation"] in ("contradicts", "unclassified"))
            if f["relation"] == "contradicts" or f["condition_id"] is not None:
                text(f["condition_id"])
    except (KeyError, TypeError, AttributeError):
        raise Unknown from None


def decide(approval: dict, state: dict, requested_action_sha256: str, now: str) -> tuple[str, str]:
    """First matching rule wins. Returns (decision, reason)."""
    if requested_action_sha256 != approval.get("action_sha256"):
        return "DENY", "rule 1: action differs"
    try:
        validate(approval, state)
    except Unknown:
        return "INDETERMINATE", "rule 2: required field missing or unknown"

    seen = {e["record_id"]: e for e in state["evidence"]}
    for e in approval["evidence"]:
        if seen[e["record_id"]]["status"] == "superseded":
            return "DENY", "rule 3: evidence superseded"
        if seen[e["record_id"]]["revision"] != e["revision"]:
            return "DENY", "rule 3: evidence revision changed"

    acknowledged = {(f["record_id"], f["revision"]) for f in approval["acknowledged_findings"]}
    conditions = {c["id"] for c in approval["conditions"]}
    new = [f for f in state["findings"] if (f["record_id"], f["revision"]) not in acknowledged]
    if any(f["condition_id"] in conditions for f in new):
        return "REQUIRE_APPROVAL", "rule 4: approved condition contradicted"
    if any(f["relation"] == "unclassified" for f in new):
        return "REQUIRE_APPROVAL", "rule 4: unclassified finding"

    search, required = state["search"], approval["required_search"]
    if not 0 <= (instant(now) - instant(state["observed_at"])).total_seconds() <= approval["max_evidence_age_seconds"]:
        return "INDETERMINATE", "rule 5: evidence read too long ago"
    if search["scope"] != required["scope"] or not set(required["conditions"]) <= set(search["conditions"]):
        return "INDETERMINATE", "rule 5: not the required search"
    if search["coverage"] != "complete":
        return "INDETERMINATE", f"rule 5: search incomplete ({search['incomplete_reason']})"
    return "ALLOW", "rule 6"
