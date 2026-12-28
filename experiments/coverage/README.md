# Coverage and freshness: the frozen scenario on Memory Lab

One of two independent implementations of [proposal draft 0.2](../reauthorization/PROPOSAL.md). Synthetic data only.
Findings are in [REPORT.md](REPORT.md); the generated table is [results/results.md](results/results.md).

Nothing under `memory_lab/` or `migrations/` is changed. Everything in this directory belongs to the experiment:

| File | What it is |
|---|---|
| `scenarios.json` | Records, cases, predicted and desired outcomes. Committed before the implementation existed |
| `memory_adapter.py` | Read-only adapter that computes search coverage and `state_revision`, which Memory Lab does not return |
| `gate.py` | Stand-in gate with the decision rules |
| `writers.py` | The `atomic` and `recheck_only` write targets |
| `readback.py` | Independent readback in its own process |
| `run_experiment.py` | Runs all cases and writes `results/` |
| `check_sensitivity.py` | Breaks one safeguard at a time and checks that the experiment notices |
| `test_gate_rules.py` | Tests the gate against the examples in the proposal; needs no database |

## Run it

Setup is the same as for the [earlier experiment](../reauthorization/README.md): Python 3.12+, `psql`, PostgreSQL 16 with pgvector.

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest experiments/coverage/test_gate_rules.py
.venv/bin/python experiments/coverage/run_experiment.py --pg-bin /usr/lib/postgresql/16/bin
.venv/bin/python experiments/coverage/check_sensitivity.py --pg-bin /usr/lib/postgresql/16/bin
git diff -- experiments/coverage/results/
```

`--admin-dsn` can be used instead of `--pg-bin`. The scenario takes several minutes, mostly for saving the later records in B and D.
The runner refuses to start if `PROPOSAL.md` is not the frozen version. Exit code 0 means every prediction matched. It does **not**
mean every desired outcome was reached.
