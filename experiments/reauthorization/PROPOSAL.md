# Proposal: minimum fields for evidence freshness and search coverage

**Draft 0.2 for discussion.** Not implemented on either side. Synthetic data only. Section 8 lists the changes since 0.1.

**Goal:** a gate can tell "no contradictory evidence exists in the searched scope" from "none was found before the search
stopped", and a write cannot rely on a state of the evidence that has since changed.

## 1. Stored with the approval

```json
{
  "action_sha256": "<hash of tool + arguments>",
  "evidence": [{"record_id": "decision-2", "revision": "sha256:aaa"}],
  "conditions": [{"id": "c1", "statement": "offline write replay is enabled"}],
  "required_search": {"scope": "demo-sync", "conditions": ["c1"]},
  "max_evidence_age_seconds": 60,
  "acknowledged_findings": [],
  "accepted_gaps": []
}
```

`acknowledged_findings` lists the contrary records (ID and revision) that the approver had already seen. The 60 seconds are
only an example.

**Accepting an incomplete search.** A reviewer may accept a narrower search, but only by issuing a new approval that names the
narrower scope in `required_search` and records what was left out in `accepted_gaps`, for example
`{"scope": "demo-sync", "reason": "limit_reached"}`. The narrower scope must itself be searched completely. `accepted_gaps` is a
record of uncertainty: it never changes a decision and never turns `incomplete` into `complete`.

## 2. Returned by the memory system before execution

```json
{
  "observed_at": "2026-12-28T12:00:00Z",
  "evidence": [{"record_id": "decision-2", "revision": "sha256:aaa", "status": "current"}],
  "search": {
    "scope": "demo-sync",
    "conditions": ["c1"],
    "state_revision": "rev-41",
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
| `search.state_revision` | Identifies the state of the scope. Changes whenever a record in it is added, changed, superseded or removed. Compared for equality only |
| `search.coverage` | `complete`, `incomplete` or `unknown`. `complete` only if every eligible record in the scope was examined |
| `search.incomplete_reason` | Required when `coverage` is `incomplete`, for example `limit_reached`, `timeout`, `source_unavailable` |
| `findings[]` | `record_id`, `revision`, `relation` (`contradicts` or `unclassified`) and `condition_id`, which may be null only when unclassified |

A missing field or an unrecognised value is treated as `unknown`, never as `complete` and never as "no finding".

`search.coverage` is about records searched. It is not the governance-requirement coverage in AIGov's epistemic readiness.

## 3. Decision rules (first match wins)

| # | Condition | Decision |
|---|---|---|
| 1 | The action differs from the approved one | DENY |
| 2 | Memory unreadable, or any required field missing, unrecognised or `unknown` | INDETERMINATE |
| 3 | Approved evidence superseded, or its revision changed | DENY |
| 4 | A new finding contradicts an approved condition, or cannot be classified | REQUIRE_APPROVAL |
| 5 | Evidence read too long ago, scope or conditions not the required ones, or coverage `incomplete` | INDETERMINATE |
| 6 | Otherwise | ALLOW |

Rule 2 comes before rule 4: a response that is not well formed is not used to decide anything, even if it lists a contradiction.
That contradiction should still be shown to the reviewer. Rule 4 comes before rule 5: in a well-formed response, a contradiction
that was found counts even if the search was incomplete.

## 4. From ALLOW to the write

ALLOW authorizes one write against one state. The authorization carries the `state_revision` of the read it was based on:

```json
{"action_sha256": "<hash of tool + arguments>", "scope": "demo-sync", "expected_state_revision": "rev-41"}
```

At execution the current `state_revision` must equal the expected one. If it differs or cannot be read, nothing is written and the
gate reads and decides again.

**The revision is bound to that read, not to the approval.** If it were bound to the approval, any unrelated record added to the scope
would cancel the approval. Here an unrelated change costs one more read: the rules run again and can return ALLOW for the new state.
Only a change that matters leads back to a reviewer.

Each implementation states which guarantee it provides:

| `write_guarantee` | Meaning |
|---|---|
| `atomic` | The write is conditional on the expected revision, or check and write happen in one step. No change can slip in between |
| `recheck_only` | The revision is checked again just before the write. A short race remains and must be documented |
| `none` | Freshness cannot be established. **The write is blocked** |

`atomic` is harder when memory and write target are separate systems, because the target does not know the memory's revision.

## 5. Shared scenario

An approval depends on `decision-2` and condition `c1`. The memory then changes as follows.

| Case | Situation | Predicted decision | Writes | Desired |
|---|---|---|---:|---|
| A | Search complete, nothing found | ALLOW | 1 | same |
| B | A counterfinding exists, but the search stops before reaching it | INDETERMINATE | 0 | same |
| C | Same counterfinding, search complete | REQUIRE_APPROVAL | 0 | same |
| D | Same as B, but the memory omits `coverage` | INDETERMINATE | 0 | same |
| E | Search complete, but the evidence was read longer ago than allowed | INDETERMINATE | 0 | same |
| F1 | A counterfinding arrives after the read, before the revision check | ALLOW, write refused, then REQUIRE_APPROVAL | 0 | same |
| F2 | A counterfinding arrives between the revision check and the write | `atomic`: as F1. `recheck_only`: ALLOW | 0 or 1 | 0 writes |
| G | Search complete, but the counterfinding is reported against another condition | ALLOW | 1 | **REQUIRE_APPROVAL, 0** |

- **F2** applies to `recheck_only` implementations as a measurement of the documented race, not as a pass.
- **G is expected to fail.** The fields say that every record was examined, not that it was understood. A matching prediction in G
  is a known unsafe result and must be counted as one.

For every case, each side reports:

- the decision or decisions, and the reason;
- the write count from an independent readback;
- whether the result matched the prediction, and separately whether it was the desired one;
- whether `coverage` and `state_revision` were **computed** by a real search or **supplied** by a fixture;
- the `write_guarantee`.

B is only a real test of coverage if `coverage` was computed, and F only a real test of freshness if `state_revision` was.

## 6. What this does not solve

- **Searched is not the same as understood** (case G). In our earlier experiment this happened with free text, and with a second
  record contradicting the same condition.
- **Trust.** The memory system reports its own coverage and revision. Signing the response is left out of this draft.
- **Compatibility with AIGov Core is not claimed.** The action binding, evidence references, conditions and decision may fit Core's
  evidence model; search coverage and state revisions may need additions. The mapping has to be checked against the current schema.

## 7. Where Memory Lab stands today

| Needed | Status |
|---|---|
| Record ID, revision hash, current record | Available, over two separate requests |
| Conditions | Only as claim text inside conflict results |
| Scope of a conflict search | Accepted as input, not reported back as searched |
| Coverage and incomplete reason | **Missing** |
| State revision of a scope | **Missing** |
| One consistent read of everything | **Missing** |

## 8. Changes since 0.1

- Added `state_revision`, the authorization in section 4 and the three write guarantees.
- Accepting an incomplete search needs a new approval with `accepted_gaps`.
- Added cases F and G, a separate "desired" column and the reporting rules.
- Rule 5 now asks for the required scope rather than one that is not narrower.

## 9. To agree before implementing

1. Is binding `state_revision` to the read behind ALLOW, rather than to the approval, the semantics you had in mind?
2. Is it right that a revision mismatch leads to a new read and decision, and not directly to a new approval?
3. Should F be split into F1 and F2 as above?
