# Synthetic re-authorization experiment

An action is approved on the basis of a memory record. Then the memory changes. Is the approval still good?

This directory runs that question against the real Memory Lab API with synthetic data. It is an experiment, not a
Memory Lab feature: nothing under `memory_lab/` or `migrations/` is changed. Findings are in [REPORT.md](REPORT.md).

| Measure | Result |
|---|---|
| Predicted outcomes matched (what we wrote down before the run) | 17/17 |
| Desired outcomes achieved (what a gate should have decided) | **13/17** |

By group, desired outcomes were 5/5 for the matrix, 5/5 for the controls and 3/7 for the probes. Of the four misses, one asked for
approval needlessly (P2) and three allowed a write that should have been stopped (P4, P6, P7).
These are the final run's numbers. In the first run, 15 of 16 predictions matched; see REPORT.md, section 5.

Memory Lab does control access to its own API (keys, roles, permissions). It does not authorize actions in external systems. Here
that decision, for a synthetic action, is made only by the experiment's stand-in gate.

| File | What it is |
|---|---|
| `fixtures.json` | Records, the approved action, the scenarios and their expected results |
| `standin_gate.py` | **Experiment stand-in** for an authorization gate. Not part of OpenCB or AIGov Core |
| `target.py` | Synthetic write target (a separate SQLite file) |
| `readback.py` | Independent readback: own process, read-only connection, never sees the decision |
| `environment.py` | Disposable database, the repository's migrations, the real API on a loopback port |
| `run_experiment.py` | Runs everything and writes `results/` |
| `results/first_run/` | The first run, including the case that did not match, and its fixtures |

## Run it

Needs Python 3.12+, `git`, `bash`, `psql`, and PostgreSQL 16 with pgvector. No provider key or network access is used.

```bash
python -m venv .venv && .venv/bin/pip install -e .

# Either let the runner start its own temporary cluster ...
.venv/bin/python experiments/reauthorization/run_experiment.py --pg-bin /usr/lib/postgresql/16/bin

# ... or point it at a server where it may create and drop one temporary database.
# UNTESTED: this docker command has not been run. The --admin-dsn option was tested with a non-Docker server.
docker run -d --rm --name reauth-pg -e POSTGRES_PASSWORD=local -p 127.0.0.1:55432:5432 pgvector/pgvector:pg16
.venv/bin/python experiments/reauthorization/run_experiment.py \
  --admin-dsn postgresql://postgres:local@127.0.0.1:55432/postgres
```

The exit code is 0 only if every decision, reason and write count equals the prediction in `fixtures.json`. It does not mean that
every desired outcome was achieved. Record IDs and timestamps are
replaced by aliases, so repeated runs on the same setup should give identical files; compare from the repository root with
`git diff -- experiments/reauthorization/results/`.
`--raw-out FILE` also saves the raw API observations. A run takes a few minutes, mostly for the 500-record probe.
