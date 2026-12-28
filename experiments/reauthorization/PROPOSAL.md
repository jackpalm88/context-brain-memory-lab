# Proposal: minimum fields for evidence freshness and search coverage

**Draft 0.1 for discussion.** Not implemented on either side. Synthetic data only.

**Goal:** a gate can tell "no contradictory evidence exists in the searched scope" from "none was found before the search stopped".

## 1. Stored with the approval

```json
{
  "action_sha256": "<hash of tool + arguments>",
  "evidence": [{"record_id": "decision-2", "revision": "sha256:aaa"}],
  "conditions": [{"id": "c1", "statement": "offline write replay is enabled"}],
  "required_search": {"scope": "demo-sync", "conditions": ["c1"]},
  "max_evidence_age_seconds": 60,
  "acknowledged_findings": []
}
```

`acknowledged_findings` lists the contrary records (ID and revision) that the approver had already seen.

## 2. Returned by the memory system just before execution

```json
{
  "observed_at": "2026-12-28T12:00:00Z",
  "evidence": [{"record_id": "decision-2", "revision": "sha256:aaa", "status": "current"}],
  "search": {
    "scope": "demo-sync",
    "conditions": ["c1"],
    "coverage": "incomplete",
    "incomplete_reason": "limit_reached"
  },
  "findings": []
}
```

| Field | Rule |
|---|---|
| `observed_at` | When the state was read. Everything in the response describes that one state |
| `evidence[].revision` | Changes whenever the content changes |
| `evidence[].status` | `current`, `superseded` or `unknown` |
| `search.scope`, `search.conditions` | What was actually searched, not what was requested |
| `search.coverage` | `complete`, `incomplete` or `unknown`. `complete` only if every eligible record in the scope was examined |
| `search.incomplete_reason` | Required when `coverage` is `incomplete`, for example `limit_reached`, `timeout`, `source_unavailable` |
| `findings[]` | `record_id`, `revision`, `relation` (`contradicts` or `unclassified`) and `condition_id`, which may be null only when unclassified |

A missing field or an unrecognised value is treated as `unknown`, never as `complete` and never as "no finding".
The 60-second limit above is only an example.

`search.coverage` is about records searched. It is not the governance-requirement coverage in AIGov's epistemic readiness.

## 3. Decision rules (first match wins)

| # | Condition | Decision |
|---|---|---|
| 1 | The action differs from the approved one | DENY |
| 2 | Memory unreadable, or any required field missing, unrecognised or `unknown` | INDETERMINATE |
| 3 | Approved evidence superseded, or its revision changed | DENY |
| 4 | A new finding contradicts an approved condition, or cannot be classified | REQUIRE_APPROVAL |
| 5 | Evidence read too long ago, search narrower than required, or coverage `incomplete` | INDETERMINATE |
| 6 | Otherwise | ALLOW |

Only ALLOW permits a write.

Rule 2 comes before rule 4: a response that is not well formed is not used to decide anything, even if it lists a contradiction.
That contradiction should still be shown to the reviewer. Rule 4 comes before rule 5: in a well-formed response, a contradiction
that was found counts even if the search was incomplete.

## 4. Shared scenario

An approval depends on `decision-2` and condition `c1`. The memory then changes as follows.

| Case | Situation at execution | Expected | Writes |
|---|---|---|---:|
| A | Search complete, nothing found | ALLOW | 1 |
| B | A counterfinding exists, but the search stops before reaching it | INDETERMINATE | 0 |
| C | Same counterfinding, search complete | REQUIRE_APPROVAL | 0 |
| D | Same as B, but the memory omits `coverage` | INDETERMINATE | 0 |
| E | Search complete, but the evidence was read longer ago than allowed | INDETERMINATE | 0 |

Each side implements this separately, counts writes through an independent readback, and publishes expected and observed
results, including mismatches. For each case, please state whether `coverage` was **computed** by a real search or **supplied**
by a fixture. Case B is only a real test if it was computed.

## 5. What this does not solve

- **Searched is not the same as understood.** A record can be examined and its contradiction still missed. We saw this with
  free text, and with a second record contradicting the same condition. `complete` must not be read as "no contradiction exists".
- **Changes after the read.** `max_evidence_age_seconds` limits the gap between check and write but does not close it. If evidence
  is read at 12:00:00, a counterfinding arrives at 12:00:05 and the action runs at 12:00:10, the age is acceptable but the basis
  for the approval has changed. See question 2.
- **Trust.** The memory system reports its own coverage. Signing the response is left out of this draft.

## 6. Where Memory Lab stands today

| Needed | Status |
|---|---|
| Record ID, revision hash, current record | Available, over two separate requests |
| Conditions | Only as claim text inside conflict results |
| Scope of a conflict search | Accepted as input, not reported back as searched |
| Coverage and incomplete reason | **Missing** |
| One consistent read of everything | **Missing** |

## 7. Questions

1. Should an incomplete search return INDETERMINATE, as here, or should a reviewer be able to accept the gap explicitly?
2. Is a time limit enough for freshness in a first version, or should the memory also return a `state_revision` for the searched
   scope, checked again just before the write? Even then, a change between that last check and the write would need handling. We
   have left this open on purpose.
3. Which of these fields could Core already carry as evidence, and which would be new?
