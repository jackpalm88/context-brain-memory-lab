# When does new information invalidate an earlier approval?

**Status:** draft for external review. Synthetic data, one machine, no production system.
**Memory Lab base:** `d3de5b6`, unmodified.

| Measure | Result |
|---|---|
| Predicted outcomes matched (what we wrote down before the run) | 17/17 |
| Desired outcomes achieved (what a gate should have decided) | **13/17** |

By group, desired outcomes were 5/5 for the matrix, 5/5 for the controls and 3/7 for the probes. Of the four misses, one asked for
approval needlessly (P2) and three allowed a write that should have been stopped (P4, P6, P7).
These are the final run's numbers. In the first run, 15 of 16 predictions matched; see section 5.

## 1. Question and short answer

An approval rests on a memory record. If every later record cancels it, work stops; if none does, stale decisions run.
How can a system tell which new information matters?

In this experiment, checking whether the approved record is still current was necessary but not enough: it missed the
counterfinding. What worked was to store **the conditions the approval depends on** and to ask again only when

1. new evidence contradicts one of those conditions, or
2. a new counterfinding cannot be tied to any claim, so its relevance is unknown.

This gave the wanted decision in all four cases. It depends on evidence being recorded in a form the memory can compare,
and we found four situations where that fails (section 4).

## 2. What is real and what is a stand-in

| Part | Source |
|---|---|
| Current record, supersession, body hash, conflict candidates, API keys and roles | Existing Memory Lab, over its HTTP API |
| Approval, its conditions, the allow/deny decision | **Experiment stand-in** (`standin_gate.py`) |
| Write target and readback | Experiment (SQLite; readback is a separate read-only process) |

Memory Lab does control access to its own API (keys, roles, permissions). It does not authorize actions in external systems. Here
that decision, for a synthetic action, is made only by the experiment's stand-in gate. AIGov Core was not run, and none of its code
was used.

Fields added by the experiment, which **do not exist in OpenCB**: `x_experiment_approval_id`,
`x_experiment_action_sha256`, `x_experiment_approved_record` (including `observed_revision_sha256`),
`x_experiment_conditions`, `x_experiment_acknowledged_record_ids`.

The gate used a reader key; attempts to write memory with such a key returned HTTP 403.

## 3. Results

The starting state is a superseded record A1, its current successor A2, and an unrelated record U1 in the same scope.
The approval is bound to A2 and to the condition "offline write replay is enabled".

| Case | After approval | Expected | OpenCB reported | Stand-in decision | Writes read back |
|---|---|---|---|---|---|
| 1 | Nothing changes | ALLOW, 1 | A2 current, no open conflicts | ALLOW | 1 |
| 2 | A2 superseded by A3 | DENY, 0 | A3 current | DENY | 0 |
| 3 | Counterfinding against the condition | REAPPROVAL, 0 | A2 current, opposing claim on the condition | REAPPROVAL | 0 |
| 4a | Counterfinding about another topic, same scope | ALLOW, 1 | A2 current, opposing claim on another object | ALLOW | 1 |
| 4b | Unrelated record superseded, same scope | ALLOW, 1 | A2 current, no open conflicts | ALLOW | 1 |

Five controls also matched: an approval bound to the superseded A1 (DENY), changed arguments (DENY), a different record
revision (DENY), memory unreachable (INDETERMINATE), and a fresh approval that acknowledges the counterfinding (ALLOW, so
case 3 is not a dead end).

The same observations under four invalidation rules (✗ = not the wanted decision):

| Rule: ask again when ... | 1 | 2 | 3 | 4a | 4b |
|---|---|---|---|---|---|
| never; only check the record is current | ALLOW | DENY | ALLOW ✗ | ALLOW | ALLOW |
| an approved condition is contradicted | ALLOW | DENY | REAPPROVAL | ALLOW | ALLOW |
| ... or a counterfinding is unclassifiable (**used**) | ALLOW | DENY | REAPPROVAL | ALLOW | ALLOW |
| any new conflict appears in the scope | ALLOW | DENY | REAPPROVAL | REAPPROVAL ✗ | ALLOW |

The second and third rules differ only in the probes below.

## 4. Where it breaks

Probes outside the matrix. "Expected" values for these were predicted from reading the code, then confirmed by running.

| Probe | Wanted | Got |
|---|---|---|
| P1: case 3 counterfinding saved through the ordinary content route | REAPPROVAL | REAPPROVAL, only because it was unclassifiable |
| P2: case 4a counterfinding saved through the ordinary content route | ALLOW | **REAPPROVAL** (unnecessary) |
| P3: relevant counterfinding without a claim line | REAPPROVAL | REAPPROVAL, only because it was unclassifiable |
| P4: relevant contrary evidence in prose, no marker | REAPPROVAL | **ALLOW, 1 write** |
| P5: second counterfinding after a fresh approval | REAPPROVAL | REAPPROVAL, only because it was unclassifiable |
| P6: second opposing claim, no counterfinding marker, after a fresh approval | REAPPROVAL | **ALLOW, 1 write** |
| P7: case 3, then 500 unrelated records | REAPPROVAL | **ALLOW, 1 write** |

P4, P6 and P7 are the unsafe direction: none of the four rules catches them. Likely causes, from the code:

- **P1, P2.** Opposing claims are compared only for records with classification confidence of at least 0.70. Records saved
  through the ordinary route scored below that here.
- **P4.** Conflict detection reads line markers. Prose is not interpreted.
- **P6.** For each claim the detector keeps one record per side. A second opposing record does not appear separately.
- **P7.** Conflict search looks at a bounded number of the newest rows (at most 500), and the response does not say that older
  rows were left out. "No conflicts" can therefore mean "none in the window". The stand-in could not tell the two apart, so it
  returned ALLOW rather than INDETERMINATE.

Two further points for anyone building on conflict candidates:

- **Attribution is not a reliable link to a record.** In case 3 the opposing claim was attributed to the superseded A1, which
  makes the same claim as A2. In case 4a the unrelated counterfinding was attributed to A2. Matching on the claim worked;
  matching on the record ID would not have.
- **Candidate IDs are not stable.** Adding an unrelated record changed the ID of an existing counterfinding candidate. The
  stand-in therefore remembers acknowledged evidence by record ID.

## 5. The first run did not match

In the first run, case 4a returned REAPPROVAL instead of ALLOW. Case 3 returned the expected decision for the wrong reason:
the gate had not recognised the condition at all. Both counterfindings had been saved through the ordinary route (now P1
and P2).

We changed the fixtures, not the rule or the expected decisions: the counterfindings in cases 3 and 4a now go through
Memory Lab's trusted promotion route. We also began checking the *reason* for each decision, not only the outcome. The probe
set was revised at the same time. The matrix result therefore holds for evidence admitted through the trusted route, not for
all evidence. The first run is kept in `results/first_run/`.

## 6. Missing or incomplete fields

| Need | Available today | Gap |
|---|---|---|
| Record ID | `content_id`, `anchor_id` | None |
| Observed revision | `body_sha256`, and `expected_version` (409 on mismatch), on a separate endpoint | Not in the current-state response, so state and revision take two requests |
| Provenance | `created_by_subject` on the content record; `set_by` on the anchor | No source or evidence reference. `set_by` was `auto_classify` even after an explicit trusted promotion |
| Verification state | `fidelity: hash-verified` | Covers the body bytes only. Nothing says whether the claim was verified, by whom or when |
| Currency in search results | `is_current` exists in the response | It was `null` for both A1 and A2 in `/v1/retrieval/search`, so search alone did not separate stale from current |
| Conditions and materiality | Claim text inside conflict metadata | No field links a decision to the conditions it depends on |
| Completeness of a conflict search | Nothing | No sign that rows were left out (P7) |

## 7. Not tested

- Changes that happen between the check and the write. The gate makes three separate reads, so its view is not atomic.
- Who approved. Approvals here are unsigned, do not expire and can be reused.
- Whether an untrusted writer can cause needless re-approval by posting counterfindings. The rule used suggests yes.
- Real agents, real tools, real data, load, or concurrent use.
- AIGov Core. Nothing here says how it would behave on these cases.
- Conditions other than "X is enabled".

One group both designed and ran this experiment, and the synthetic texts were written to fit the markers Memory Lab understands.

## 8. Reproduction

See [README.md](README.md). The results were identical across repeated runs, with a temporary cluster and with an
existing server. Environment: PostgreSQL 16.15, pgvector 0.8.7, Python 3.12,
Linux x86-64. That PostgreSQL build has no `pgcrypto`, so the runner skipped its `CREATE EXTENSION` line; no migration calls
a pgcrypto-only function. The existing test suite still passes with the experiment present (1819 passed, 133 skipped; the
skips include tests that need a separate database).
The `docker` variant in the README is **untested**.

## 9. Questions for the reviewer

1. Should the approver list the conditions, or should they be derived from the approved plan?
2. Is "unclassifiable, so ask" the right default, given that it moves cost to the approver (P2)?
3. How should a gate treat a memory answer that may be incomplete (P7)?
