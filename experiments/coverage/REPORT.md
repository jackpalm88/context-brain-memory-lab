# Coverage and freshness: results from the Memory Lab side

**Status:** draft. Synthetic data, one machine.
**Frozen proposal:** draft 0.2, commit `bed17fa1d598e1d0a8f82c856c306d26fb27f5cf`,
SHA-256 `1f4d3ff13db453bc9e9f7ed1dec6847946c20cb517784fc04e30693f70aec024`.
**Predictions committed first:** `5db7b255187cf4769f32d7b8d0635b8eb66c82ed`.

## 1. Result

Each of the eight cases ran in two write modes.

| | Matched the prediction | Reached the desired outcome |
|---|---:|---:|
| `atomic` | 8/8 | 7/8 |
| `recheck_only` | 8/8 | 6/8 |
| **Total** | **16/16** | **13/16** |

The three shortfalls each allowed one write that should not have happened:

- **G, both modes: known unsafe.** The search was complete, but the counterfinding was reported against another condition.
- **F2, `recheck_only`: documented race.** The counterfinding arrived after the last check and before the write.

| Case | Decision | Reason | Writes, `atomic` | Writes, `recheck_only` | Desired |
|---|---|---|---:|---:|---|
| A Nothing found | ALLOW | complete | 1 | 1 | ALLOW, 1 |
| B Search stops too early | INDETERMINATE | incomplete: `limit_reached` | 0 | 0 | same |
| C Counterfinding found | REQUIRE_APPROVAL | condition contradicted | 0 | 0 | same |
| D Coverage omitted | INDETERMINATE | required field missing | 0 | 0 | same |
| E Evidence read too long ago | INDETERMINATE | age limit | 0 | 0 | same |
| F1 Arrives before the check | ALLOW, refused, REQUIRE_APPROVAL | revision changed | 0 | 0 | same |
| F2 Arrives after the check | `atomic`: as F1. `recheck_only`: ALLOW | see above | 0 | **1** | REQUIRE_APPROVAL, 0 |
| G Reported against another condition | ALLOW | complete, no match | **1** | **1** | REQUIRE_APPROVAL, 0 |

Writes were counted by a separate process with a read-only connection.

## 2. What was computed and what was supplied

| | Origin |
|---|---|
| Coverage | Computed in every case except D, where the test removes the field |
| `state_revision` | Computed in every case |
| Findings, record text, current or superseded status | Memory Lab's own detector and database, filled through its HTTP API |
| G's misreporting | Not staged in the response. The counterfinding names the same thing with other words ("queued write resend" instead of "offline write replay"), and the detector compares wording |
| Later records in B and D | 100 real records. The adapter searches the 100 newest rows, the number Memory Lab's conflict search uses at its default limit |
| Timing in F1 and F2 | The test saves the counterfinding at the chosen point |

Memory Lab returns neither coverage nor a state revision. **Both come from an experiment adapter** that reads the database
directly. These results show that the fields can be computed for this system, not that Memory Lab provides them.

## 3. How the two modes work

- **`atomic`:** the target table is in the memory's own database. One transaction locks the memory tables against writers, recomputes
  the revision and inserts only if it still matches. Locking whole tables is a test shortcut, not a production design.
- **`recheck_only`:** the target is a separate file that knows nothing about the memory. The revision is checked just before an
  unconditional write.

A real external system will often be closer to `recheck_only`.

## 4. Extra checks

Outside the frozen scenario. All matched their predictions and reached the desired outcome.

| Check | Result |
|---|---|
| X1: unrelated record in the same scope arrives after the read | One refused write, a new read, ALLOW, 1 write. No new approval |
| X2: record in another scope arrives after the read | Revision unchanged, 1 write |
| X3: read while a counterfinding is half saved | INDETERMINATE, 0 writes |
| X4: no write guarantee | Blocked, 0 writes |
| X5: counterfinding submitted during the atomic step | It waited and was stored after the commit; 1 write |

Two of these say something beyond the scenario:

- **X3.** Memory Lab commits a new record before its text. A reader in between sees a record whose content is not there yet. The
  adapter reports this as incomplete (`record_without_text`). Without that rule the write went through.
- **X5.** Atomicity orders events; it does not prevent a contradiction from arriving a moment after the write.

To check that the experiment can fail, we broke six safeguards one at a time. All six were detected, and each produced a write that
should not have happened.

## 5. Limits

- `state_revision` is computed by reading every record in the workspace. That is fine here and would not scale.
- `complete` depends on Memory Lab's scope rule. It says nothing about whether contradictions were recognised (G).
- Only conditions of the form "X is enabled" are supported. Counterfindings were saved through the trusted route; our earlier
  experiment showed that the ordinary route often does not link them to a condition.
- F1 and F2 were staged at fixed points. This is not a load or concurrency test.
- Approvals are unsigned and synthetic. AIGov Core was not run, and no compatibility is claimed.
- The predictions, implementation and checks have one author. The second implementation is the independent check.

## 6. Reproducibility

Three full runs gave the same decisions, reasons and write counts. Environment: PostgreSQL 16.15, pgvector 0.8.7, Python 3.12, Linux
x86-64. That PostgreSQL build has no `pgcrypto`, so its `CREATE EXTENSION` line was skipped, as in the earlier experiment.
