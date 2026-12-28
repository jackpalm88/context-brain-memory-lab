"""Can the experiment fail? Break one safeguard at a time and require that the affected case no longer matches.

    python experiments/coverage/check_sensitivity.py --pg-bin /usr/lib/postgresql/16/bin
"""
from __future__ import annotations

import argparse
import json
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import run_experiment as experiment  # first: it sets up the import path
import gate
import memory_adapter
import writers
from environment import Environment

real_read, real_decide, real_scope = experiment.read_state, gate.decide, memory_adapter.rows_in_scope


class EqualsAnything(str):
    __hash__ = str.__hash__

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False


def always_complete(*args):
    state = real_read(*args)
    state["search"].update(coverage="complete", incomplete_reason=None)
    return state


def no_contradictions(approval, state, *rest):
    return real_decide(approval, {**state, "findings": []}, *rest)


def no_age_limit(approval, *rest):
    return real_decide({**approval, "max_evidence_age_seconds": 10**9}, *rest)


def ignore_missing_text(rows, scope):
    return real_scope([r for r in rows if r.chunk_id is not None], scope)


SABOTAGE = [
    ("coverage is always reported as complete", "B", "recheck_only", [(experiment, "read_state", always_complete)]),
    ("contradictions are ignored", "C", "recheck_only", [(experiment, "decide", no_contradictions)]),
    ("the age limit is ignored", "E", "recheck_only", [(experiment, "decide", no_age_limit)]),
    ("the revision check always passes", "F1", "recheck_only", [(experiment, "revision_still_matches", lambda *a: True)]),
    ("the atomic write ignores the revision", "F2", "atomic", [(writers, "state_revision", lambda *a: EqualsAnything("any"))]),
    ("records without text are ignored", "X3", "recheck_only", [(memory_adapter, "rows_in_scope", ignore_missing_text)]),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pg-bin", type=Path)
    source.add_argument("--admin-dsn")
    args = parser.parse_args()
    spec = json.loads((experiment.HERE / "scenarios.json").read_text())
    cases = {c["id"]: c for c in spec["cases"] + spec["extras"]}
    undetected = 0
    with tempfile.TemporaryDirectory(prefix="coverage-sensitivity-") as tmp:
        with Environment(Path(tmp), args.pg_bin and args.pg_bin.resolve(), args.admin_dsn) as env:
            for what, case, mode, changes in SABOTAGE:
                with ExitStack() as stack:
                    for module, name, replacement in changes:
                        stack.enter_context(patch.object(module, name, replacement))
                    result = experiment.Scenario(env, spec, cases[case], mode, Path(tmp)).run()
                caught = not result["matches_prediction"]
                undetected += not caught
                print(f"{'detected  ' if caught else 'UNDETECTED'} {case} {mode}: {what} -> "
                      f"{' -> '.join(result['observed']['decisions'])} / {result['observed']['writes']}", flush=True)
    print(f"{len(SABOTAGE) - undetected}/{len(SABOTAGE)} broken safeguards detected")
    return int(undetected > 0)


if __name__ == "__main__":
    raise SystemExit(main())
