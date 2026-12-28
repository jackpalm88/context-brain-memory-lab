"""Checks the gate against the JSON examples and rules in the frozen proposal. No database needed."""
import copy
import json
import re
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent))
from gate import decide  # noqa: E402

DOC = (Path(__file__).parents[1] / "reauthorization" / "PROPOSAL.md").read_text()
APPROVAL, STATE, _ = (json.loads(x) for x in re.findall(r"```json\n(.*?)```", DOC, re.S))
STATE["search"].update(coverage="complete", incomplete_reason=None)  # the document shows an incomplete search
NOW, LATE, EARLY = "2026-12-28T12:00:10Z", "2026-12-28T12:05:00Z", "2026-12-28T11:59:00Z"
C1 = {"record_id": "test-7", "revision": "r1", "condition_id": "c1", "relation": "contradicts"}
STOPPED = {"coverage": "incomplete", "incomplete_reason": "limit_reached"}


def state(search=None, findings=(), evidence=None):
    s = copy.deepcopy(STATE)
    s["search"].update(search or {})
    s["findings"] = [dict(f) for f in findings]
    s["evidence"][0].update(evidence or {})
    return s


def ask(s, approval=APPROVAL, action=APPROVAL["action_sha256"], now=NOW):
    return decide(approval, s, action, now)[0]


@pytest.mark.parametrize("s, options, expected", [
    (state(), {}, "ALLOW"),
    (state(), {"action": "other"}, "DENY"),
    (state(evidence={"status": "superseded"}), {}, "DENY"),
    (state(evidence={"revision": "sha256:bbb"}), {}, "DENY"),
    (state(evidence={"status": "unknown"}), {}, "INDETERMINATE"),
    (state(findings=[C1]), {}, "REQUIRE_APPROVAL"),
    (state(findings=[{**C1, "condition_id": None, "relation": "unclassified"}]), {}, "REQUIRE_APPROVAL"),
    (state(findings=[{**C1, "condition_id": "other"}]), {}, "ALLOW"),
    (state(findings=[{**C1, "condition_id": None}]), {}, "INDETERMINATE"),
    (state(findings=[{**C1, "relation": "weakens"}]), {}, "INDETERMINATE"),
    (state(STOPPED, [C1]), {}, "REQUIRE_APPROVAL"),
    (state({"coverage": "unknown"}, [C1]), {}, "INDETERMINATE"),
    (state({"coverage": "incomplete"}, [C1]), {}, "INDETERMINATE"),
    (state(STOPPED), {}, "INDETERMINATE"),
    (state({"scope": "elsewhere"}), {}, "INDETERMINATE"),
    (state({"conditions": []}), {}, "INDETERMINATE"),
    (state(), {"now": LATE}, "INDETERMINATE"),
    (state(), {"now": EARLY}, "INDETERMINATE"),
    (state(findings=[C1]), {"approval": {**APPROVAL, "acknowledged_findings": [{"record_id": "test-7", "revision": "r1"}]}}, "ALLOW"),
    (state(findings=[C1]), {"approval": {**APPROVAL, "acknowledged_findings": [{"record_id": "test-7", "revision": "r0"}]}}, "REQUIRE_APPROVAL"),
    (state(STOPPED), {"approval": {**APPROVAL, "accepted_gaps": [{"scope": "demo-sync", "reason": "limit_reached"}]}}, "INDETERMINATE"),
])
def test_rules(s, options, expected):
    assert ask(s, **options) == expected


def paths(node, prefix=()):
    for key, value in node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ():
        yield prefix + (key,)
        yield from paths(value, prefix + (key,))


def without(document, path):
    broken = copy.deepcopy(document)
    target = broken
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return broken


@pytest.mark.parametrize("path", [p for p in paths(STATE) if p != ("search", "incomplete_reason")], ids=str)
def test_no_missing_response_field_is_ever_allowed(path):
    assert ask(without(STATE, path)) == "INDETERMINATE"


@pytest.mark.parametrize("path", list(paths(APPROVAL)), ids=str)
def test_no_missing_approval_field_is_ever_allowed(path):
    assert ask(STATE, approval=without(APPROVAL, path)) in ("INDETERMINATE", "DENY")
