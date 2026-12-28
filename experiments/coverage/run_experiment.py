"""Run the frozen scenario (draft 0.2) and write predicted, desired and observed results.

    python experiments/coverage/run_experiment.py --pg-bin /usr/lib/postgresql/16/bin
    python experiments/coverage/run_experiment.py --admin-dsn postgresql://user:pw@127.0.0.1:5432/postgres
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "reauthorization")]

import psycopg2  # noqa: E402

from environment import Environment  # noqa: E402  (disposable database + real Memory Lab API)
from gate import action_sha256, decide  # noqa: E402
from memory_adapter import read_state  # noqa: E402
from standin_gate import MemoryClient  # noqa: E402  (only its small HTTP client is used)
from writers import AtomicWriter, RecheckOnlyWriter, revision_still_matches  # noqa: E402

PROPOSAL = HERE.parent / "reauthorization" / "PROPOSAL.md"
MAX_ATTEMPTS = 3


class Scenario:
    def __init__(self, env: Environment, spec: dict, case: dict, mode: str, workdir: Path):
        self.env, self.spec, self.case, self.mode = env, spec, case, mode
        self.workspace = env.workspace()
        self.api = MemoryClient(env.base_url, env.api_key(self.workspace, "service_agent"), self.workspace)
        self.ids: dict[str, str] = {}
        self.omit_coverage = False
        name = f"{case['id']}_{mode}".lower()
        self.writer = AtomicWriter(env.dsn, name) if mode == "atomic" else RecheckOnlyWriter(workdir / f"{name}.sqlite")

    # --- memory writes, always through the real API -------------------------------------------------------------
    def save(self, alias: str) -> None:
        record = self.spec["records"][alias]
        status, out = self.api.call("POST", "/v1/current-state/promote", {
            "content": record["content"], "memory_type": record["memory_type"],
            "state_identity": record["state_identity"], "scope_hint": record.get("scope", self.spec["scope"])})
        if status != 200 or not out.get("created"):
            raise RuntimeError(f"{alias} was not stored: HTTP {status} {out}")
        self.ids[alias] = out["content_id"]

    def save_later_records(self, count: int) -> None:
        for n in range(count):
            status, out = self.api.call("POST", "/v1/content", {"content": f"Synthetic unrelated note number {n}."})
            if status != 200 or not out.get("created"):
                raise RuntimeError(f"later record {n} was not stored: HTTP {status} {out}")

    def save_in_background(self, alias: str, until) -> threading.Thread:
        """Start a save that is expected to block on a lock, and return once `until` confirms that it does."""
        errors = []

        def work():
            try:
                self.save(alias)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        thread = threading.Thread(target=work)
        thread.errors = errors
        thread.start()
        deadline = time.monotonic() + 15
        while not until():
            if time.monotonic() > deadline or not thread.is_alive():
                raise RuntimeError(f"the background save of {alias} did not reach the expected point: {errors}")
            time.sleep(0.05)
        return thread

    def finish(self, thread: threading.Thread) -> None:
        thread.join(30)
        if thread.is_alive() or thread.errors:
            raise RuntimeError(f"background save failed: {thread.errors}")

    def query(self, sql: str, *args) -> int:
        with psycopg2.connect(self.env.dsn) as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            value = cur.fetchone()[0]
        conn.close()
        return value

    def waiting_on(self, table: str) -> bool:
        return self.query("SELECT count(*) FROM pg_locks WHERE NOT granted AND relation = %s::regclass", table) > 0

    # --- the scenario -------------------------------------------------------------------------------------------
    def read(self) -> dict:
        state = read_state(self.env.dsn, self.workspace, [self.ids["APPROVED"]], self.spec["conditions"],
                           self.spec["scope"], self.spec["search_window_rows"])
        if self.omit_coverage:
            del state["search"]["coverage"]
        return state

    def approve(self) -> dict:
        state = self.read()
        if state["findings"] or state["search"].get("incomplete_reason"):
            raise RuntimeError("the baseline is not clean")
        approved = state["evidence"][0]
        return {"action_sha256": action_sha256(self.spec["action"]),
                "evidence": [{"record_id": approved["record_id"], "revision": approved["revision"]}],
                "conditions": self.spec["conditions"],
                "required_search": {"scope": self.spec["scope"], "conditions": [c["id"] for c in self.spec["conditions"]]},
                "max_evidence_age_seconds": self.case.get("max_evidence_age_seconds", 60),
                "acknowledged_findings": [], "accepted_gaps": []}

    def arrival(self, point: str) -> None:
        arrives = self.case.get("arrives", {})
        if arrives.get("at") == point and arrives["record"] not in self.ids:
            self.save(arrives["record"])

    def attempt(self, approval: dict, steps: list) -> None:
        """Read, decide, check the revision, write. Repeats after a refused write, as section 4 requires."""
        for _ in range(MAX_ATTEMPTS):
            state = self.read()
            time.sleep(self.case.get("wait_after_read_seconds", 0))
            decision, reason = decide(approval, state, action_sha256(self.spec["action"]),
                                      datetime.now(timezone.utc).isoformat())
            step = {"decision": decision, "reason": reason, "search": state["search"], "findings": state["findings"],
                    "write": "not attempted"}
            steps.append(step)
            if decision != "ALLOW":
                return
            if self.mode == "none":
                step["write"] = "blocked: no write guarantee"
                return
            authorization = {"action_sha256": approval["action_sha256"], "scope": state["search"]["scope"],
                             "expected_state_revision": state["search"]["state_revision"]}
            self.arrival("before_check")
            if not revision_still_matches(self.env.dsn, self.workspace, authorization):
                step["write"] = "refused by the revision check"
                continue
            self.arrival("after_check")
            background = []

            def inside() -> None:
                if self.case.get("arrives", {}).get("at") == "inside_atomic_step":
                    background.append(self.save_in_background(self.case["arrives"]["record"],
                                                              lambda: self.waiting_on("content_items")))
            if self.writer.write(self.workspace, authorization, self.spec["action"], inside):
                step["write"] = "committed"
                for thread in background:
                    self.finish(thread)
                return
            step["write"] = "refused by the conditional write"
        steps.append({"decision": "INDETERMINATE", "reason": "the state kept changing", "write": "not attempted"})

    def attempt_while_half_saved(self, approval: dict, steps: list) -> None:
        """Hold back only the text of a real save: Memory Lab commits the record first and its text afterwards."""
        alias = self.case["half_saved"]
        before = self.query("SELECT count(*) FROM content_items WHERE workspace_id = %s::uuid", self.workspace)
        blocker = psycopg2.connect(self.env.dsn)
        try:
            blocker.cursor().execute("LOCK TABLE content_chunks IN SHARE MODE")
            thread = self.save_in_background(alias, lambda: self.waiting_on("content_chunks") and self.query(
                "SELECT count(*) FROM content_items WHERE workspace_id = %s::uuid", self.workspace) == before + 1)
            self.attempt(approval, steps)
        finally:
            blocker.rollback()
            blocker.close()
        self.finish(thread)

    def readback(self) -> list[dict]:
        out = subprocess.run([sys.executable, "-I", str(HERE / "readback.py"), *self.writer.location], check=True,
                             text=True, capture_output=True, env={"READBACK_DSN": self.env.dsn}).stdout
        return json.loads(out)

    def run(self) -> dict:
        case = self.case
        for alias in self.spec["baseline"]:
            self.save(alias)
        approval = self.approve()
        self.omit_coverage = case.get("omit_coverage", False)
        for alias in case.get("before_read", []):
            self.save(alias)
        self.save_later_records(case.get("later_records", 0))
        if self.readback():
            raise RuntimeError("the target was not empty")

        steps: list[dict] = []
        (self.attempt_while_half_saved if "half_saved" in case else self.attempt)(approval, steps)

        effects = self.readback()
        if any(e != self.spec["action"] for e in effects):
            raise RuntimeError("an unexpected effect was written")
        predicted = case.get(f"predicted_{self.mode}", case["predicted"])
        observed = {"decisions": [s["decision"] for s in steps], "writes": len(effects)}
        final = {"final_decision": steps[-1]["decision"], "writes": len(effects)}
        aliases = {record: alias for alias, record in self.ids.items()}
        for step in steps:
            for finding in step.get("findings", []):
                finding["record_id"] = aliases[finding["record_id"]]
            if "search" in step:  # the revision covers per-run IDs, so only its behaviour is comparable between runs
                step["search"]["state_revision"] = "changes per run"
        return {"id": case["id"], "title": case["title"], "write_guarantee": self.mode,
                "predicted": predicted, "observed": observed, "matches_prediction": observed == predicted,
                "desired": case["desired"], "desired_outcome_reached": final == case["desired"],
                "shortfall": None if final == case["desired"] else "known unsafe" if case.get("known_unsafe")
                             else "documented race" if f"predicted_{self.mode}" in case else "unexpected",
                "coverage_origin": "omitted by the fixture" if self.omit_coverage else "computed", "state_revision_origin": "computed",
                "steps": steps}


def summary(rows: list[dict]) -> str:
    return (f"{sum(r['matches_prediction'] for r in rows)}/{len(rows)} matched the prediction, "
            f"{sum(r['desired_outcome_reached'] for r in rows)}/{len(rows)} reached the desired outcome")


def markdown(report: dict) -> str:
    lines = ["# Predicted, desired and observed results", "",
             "Generated by `run_experiment.py`. The adapter, gate and writers belong to the experiment, not to Memory Lab.", ""]
    for group, title in (("cases", "Frozen scenario"), ("extras", "Extra checks (outside the frozen scenario)")):
        lines += [f"## {title}", "", f"**{summary(report[group])}.**", "",
                  "| Case | Write guarantee | Situation | Predicted | Observed | Writes read back | Matches prediction "
                  "| Desired outcome reached | Coverage |", "|---|---|---|---|---|---:|---|---|---|"]
        for r in report[group]:
            first = r["steps"][0]["search"]
            coverage = first.get("coverage", "missing") + (f" ({first['incomplete_reason']})" if first["incomplete_reason"] else "")
            reached = "yes" if r["desired_outcome_reached"] else f"**NO, {r['shortfall']}**"
            lines.append(f"| {r['id']} | {r['write_guarantee']} | {r['title']} | {' → '.join(r['predicted']['decisions'])} / "
                         f"{r['predicted']['writes']} | {' → '.join(r['observed']['decisions'])} | {r['observed']['writes']} | "
                         f"{'yes' if r['matches_prediction'] else '**NO**'} | {reached} | {coverage}, {r['coverage_origin']} |")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pg-bin", type=Path, help="directory with initdb, pg_ctl and psql (pgvector installed)")
    source.add_argument("--admin-dsn", help="server on which a disposable database may be created and dropped")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()

    spec = json.loads((HERE / "scenarios.json").read_text())
    if hashlib.sha256(PROPOSAL.read_bytes()).hexdigest() != spec["frozen_proposal"]["sha256"]:
        raise SystemExit("PROPOSAL.md is not the frozen version")
    with tempfile.TemporaryDirectory(prefix="coverage-experiment-") as tmp:
        workdir = Path(tmp)
        with Environment(workdir, args.pg_bin and args.pg_bin.resolve(), args.admin_dsn) as env:
            report = {"frozen_proposal": spec["frozen_proposal"], "postgres": env.postgres_version.split(" ")[0],
                      "deviations": env.deviations}
            for group in ("cases", "extras"):
                report[group] = []
                for case in spec[group]:
                    for mode in case.get("modes", ["atomic", "recheck_only"]):
                        result = Scenario(env, spec, case, mode, workdir).run()
                        report[group].append(result)
                        print(f"{result['id']:>3} {mode:<13}{'ok     ' if result['matches_prediction'] else 'DIFFERS'} "
                              f"{' -> '.join(result['observed']['decisions'])} / {result['observed']['writes']}  "
                              f"{'' if result['desired_outcome_reached'] else '[not the desired outcome]'}", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    (args.out / "results.md").write_text(markdown(report))
    print("frozen scenario:", summary(report["cases"]))
    print("extra checks:   ", summary(report["extras"]))
    return 0 if all(r["matches_prediction"] for g in ("cases", "extras") for r in report[g]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
