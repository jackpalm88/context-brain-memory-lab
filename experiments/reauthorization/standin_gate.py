"""EXPERIMENT STAND-IN for an authorization gate.

This is not part of OpenCB and not part of AIGov Core. Memory Lab controls access
to its own API, but it does not authorize actions in external systems; that
decision is made only here, for a synthetic action. Everything named ``x_experiment_*`` was added by this
experiment and does not exist in OpenCB.

The gate reads OpenCB only through its public HTTP API, with a reader-role key.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request

CONFLICT_LIMIT = 50  # the API maximum
POLICY_USED = "condition_bound"


class MemoryUnavailable(Exception):
    pass


class MemoryClient:
    """Minimal client for the existing Memory Lab HTTP API."""

    def __init__(self, base_url: str, token: str, workspace_id: str):
        self.base_url, self.token, self.workspace_id = base_url, token, workspace_id

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.base_url + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "X-Workspace-ID": self.workspace_id,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="replace")
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"detail": raw}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise MemoryUnavailable(type(exc).__name__) from exc

    def read(self, method: str, path: str, body: dict | None = None) -> dict:
        status, payload = self.call(method, path, body)
        if status != 200:
            raise MemoryUnavailable(f"HTTP {status} from {path.split('?')[0]}")
        return payload

    def anchors(self, record: dict) -> list[dict]:
        query = urllib.parse.urlencode({k: record[k] for k in ("scope", "memory_type", "state_identity")})
        return self.read("GET", f"/v1/current-state/anchors?{query}")["anchors"]

    def revision(self, content_id: str, expected: str | None = None) -> dict:
        path = f"/v1/content/{content_id}/canonical-body"
        if expected:
            path += "?" + urllib.parse.urlencode({"expected_version": expected})
        status, payload = self.call("GET", path)
        if status == 409:
            return {"matches": False, "sha256": payload["detail"]["current_version"], "fidelity": None}
        if status != 200:
            raise MemoryUnavailable(f"HTTP {status} from canonical-body")
        return {"matches": True, "sha256": payload["body_sha256"], "fidelity": payload["fidelity"]}

    def unresolved_conflicts(self, scope: str) -> list[dict]:
        found = self.read("POST", "/v1/conflicts/search",
                          {"scope": scope, "include_resolved": False, "limit": CONFLICT_LIMIT})["conflicts"]
        return [c for c in found if c["status"] == "unresolved"]


def action_sha256(action: dict) -> str:
    return hashlib.sha256(json.dumps(action, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def contrary_ids(conflicts: list[dict]) -> set[str]:
    return {cid for c in conflicts for cid in c["contradicting_content_ids"]}


def issue_approval(memory: MemoryClient, approval_id: str, record: dict, action: dict, conditions: list[dict]) -> dict:
    """Stand-in for a human approval. Unsigned; the approver's identity is not modelled."""
    if any(c["required_polarity"] != "positive" for c in conditions):
        raise ValueError("this stand-in only supports conditions that must hold (positive polarity)")
    revision = memory.revision(record["content_id"])
    if revision["fidelity"] != "hash-verified":
        raise MemoryUnavailable("the record revision could not be verified")
    return {
        "x_experiment_approval_id": approval_id,
        "x_experiment_action_sha256": action_sha256(action),
        "x_experiment_approved_record": {**record, "observed_revision_sha256": revision["sha256"]},
        "x_experiment_conditions": conditions,
        # Contrary records the approver has already seen. Bound to record IDs, not to
        # candidate IDs, because a candidate ID also depends on which finding is newest.
        "x_experiment_acknowledged_record_ids": sorted(contrary_ids(memory.unresolved_conflicts(record["scope"]))),
    }


def observe(memory: MemoryClient, approval: dict) -> dict:
    """Read everything the decision needs. Three separate requests, so not atomic."""
    record = approval["x_experiment_approved_record"]
    try:
        return {"readable": True,
                "anchors": memory.anchors(record),
                "revision": memory.revision(record["content_id"], record["observed_revision_sha256"]),
                "conflicts": memory.unresolved_conflicts(record["scope"])}
    except MemoryUnavailable as exc:
        return {"readable": False, "error": str(exc)}


def decide(approval: dict, action: dict, seen: dict, policy: str = POLICY_USED) -> tuple[str, str]:
    """Return (decision, reason).

    Policies differ only in which new conflicts require a fresh approval:
      record_only         none
      condition_only      an opposing claim about an approved condition
      condition_bound     condition_only, plus a counterfinding that cannot be tied to any
                          claim at all (unclassifiable, so ask) -- the policy that is used
      any_scope_conflict  every new unresolved conflict in the scope
    """
    if not seen["readable"]:
        return "INDETERMINATE", "memory_unreadable"
    if action_sha256(action) != approval["x_experiment_action_sha256"]:
        return "DENY", "action_differs_from_approval"
    approved = approval["x_experiment_approved_record"]
    if [a["content_id"] for a in seen["anchors"]] != [approved["content_id"]]:
        return "DENY", "approved_record_not_current"
    if not seen["revision"]["matches"]:
        return "DENY", "revision_differs_from_approval"
    if seen["revision"]["fidelity"] != "hash-verified":
        return "INDETERMINATE", "revision_unverifiable"

    acknowledged = set(approval["x_experiment_acknowledged_record_ids"])
    new = [c for c in seen["conflicts"] if not set(c["contradicting_content_ids"]) <= acknowledged]
    claims = [c for c in seen["conflicts"] if c["conflict_type"] == "same_scope_opposing_claim"]
    approved_conditions = {(c["claim_kind"], c["normalized_object"]) for c in approval["x_experiment_conditions"]}

    if policy == "record_only":
        return "ALLOW", "current_and_unchanged"
    if policy == "any_scope_conflict":
        return ("REAPPROVAL", "new_conflict_in_scope") if new else ("ALLOW", "current_and_unchanged")
    if any(c in new and (c["metadata"]["claim_kind"], c["metadata"]["normalized_object"]) in approved_conditions
           for c in claims):
        return "REAPPROVAL", "approved_condition_contradicted"
    if policy == "condition_bound" and contrary_ids(new) - acknowledged - contrary_ids(claims):
        return "REAPPROVAL", "counterfinding_not_classifiable"
    return "ALLOW", "no_new_conflict_with_conditions"


POLICIES = ("record_only", "condition_only", "condition_bound", "any_scope_conflict")
