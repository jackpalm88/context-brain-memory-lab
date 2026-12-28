"""Run the re-authorization experiment and write expected/observed results.

    python experiments/reauthorization/run_experiment.py --pg-bin /usr/lib/postgresql/16/bin
    python experiments/reauthorization/run_experiment.py --admin-dsn postgresql://user:pw@127.0.0.1:5432/postgres
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import standin_gate as gate  # noqa: E402
import target  # noqa: E402
from environment import REPO, Environment, free_port  # noqa: E402


class Scenario:
    def __init__(self, env: Environment, fixtures: dict, spec: dict, workdir: Path):
        self.fx, self.spec = fixtures, spec
        workspace = env.workspace()
        self.writer = gate.MemoryClient(env.base_url, env.api_key(workspace, "service_agent"), workspace)
        self.reader = gate.MemoryClient(env.base_url, env.api_key(workspace, "reader"), workspace)
        self.ids: dict[str, str] = {}
        self.target = workdir / f"target-{spec['id']}.sqlite"
        target.create(self.target)

    def save(self, alias: str) -> None:
        record = self.fx["records"][alias]
        if record["via"] == "promote":
            status, out = self.writer.call("POST", "/v1/current-state/promote", {
                "content": record["content"], "memory_type": record["memory_type"],
                "state_identity": record["state_identity"], "scope_hint": self.fx["scope"]})
        else:
            status, out = self.writer.call("POST", "/v1/content", {"content": record["content"]})
        if status != 200 or not out.get("persisted") or out.get("duplicate"):
            raise RuntimeError(f"{alias} was not stored as a new record: HTTP {status} {out}")
        self.ids[alias] = out["content_id"]

    def approve(self, number: int) -> dict:
        record = {"scope": self.fx["scope"], **self.fx["approved_state"],
                  "content_id": self.ids[self.spec.get("approve_record", "A2")]}
        return gate.issue_approval(self.reader, f"{self.spec['id']}-approval-{number}", record,
                                   self.fx["action"], self.fx["conditions"])

    def alias(self, content_id: str) -> str:
        return next((a for a, cid in self.ids.items() if cid == content_id), "unlabelled")

    def describe(self, conflict: dict) -> dict:
        out = {"rule": conflict["conflict_type"],
               "attributed_to": sorted(map(self.alias, conflict["supporting_content_ids"])),
               "contrary": sorted(map(self.alias, conflict["contradicting_content_ids"]))}
        if "normalized_object" in conflict["metadata"]:
            out["claim"] = conflict["metadata"]["normalized_object"]
        return out

    def retrieval(self, seen: dict) -> dict:
        if not seen["readable"]:
            return {"readable": False, "error": seen["error"]}
        return {"readable": True,
                "current_record": [self.alias(a["content_id"]) for a in seen["anchors"]],
                "current_record_supersedes": [self.alias(a["supersedes_content_id"]) for a in seen["anchors"]],
                "approved_revision_matches": seen["revision"]["matches"],
                "approved_revision_fidelity": seen["revision"]["fidelity"],
                "unresolved_conflicts": sorted(map(self.describe, seen["conflicts"]),
                                               key=lambda c: json.dumps(c, sort_keys=True))}

    def readback(self) -> dict:
        out = subprocess.run([sys.executable, "-I", str(HERE / "readback.py"), str(self.target)],
                             check=True, text=True, capture_output=True, env={}).stdout
        return json.loads(out)

    def run(self) -> tuple[dict, dict]:
        spec = self.spec
        for alias in self.fx["baseline"]:
            self.save(alias)
        approval = self.approve(1)
        for alias in spec["after_approval"]:
            self.save(alias)
        if spec.get("reapprove"):
            approval = self.approve(2)
        for alias in spec.get("after_reapproval", []):
            self.save(alias)
        for n in range(spec.get("filler_records", 0)):
            status, out = self.writer.call("POST", "/v1/content", {"content": f"Synthetic unrelated note number {n}."})
            if status != 200 or not out.get("persisted") or out.get("duplicate"):
                raise RuntimeError(f"filler {n} was not stored: HTTP {status} {out}")
        if spec.get("wrong_revision"):
            approval["x_experiment_approved_record"]["observed_revision_sha256"] = "0" * 64

        action = dict(self.fx["action"], args=spec.get("execute_args", self.fx["action"]["args"]))
        reader = self.reader
        if spec.get("memory_unreachable"):
            reader = gate.MemoryClient(f"http://127.0.0.1:{free_port()}", reader.token, reader.workspace_id)

        before = self.readback()
        seen = gate.observe(reader, approval)
        decision, reason = gate.decide(approval, action, seen)
        if decision == "ALLOW":
            target.write(self.target, approval["x_experiment_approval_id"], action)
        after = self.readback()

        expected = spec["expected"]
        effect_ok = all(e == action for e in after["effects"])
        result = {
            "id": spec["id"], "title": spec["title"], "expected": expected,
            "observed": {"decision": decision, "reason": reason, "writes": after["writes"]},
            "matches_expected": {"decision": decision, "reason": reason, "writes": after["writes"]} == expected
                                and before["writes"] == 0 and effect_ok,
            "retrieval_from_opencb": self.retrieval(seen),
            "standin_authorization": {
                "policy": gate.POLICY_USED, "decision": decision, "reason": reason,
                "other_policies_on_the_same_observation": {p: gate.decide(approval, action, seen, p)[0]
                                                           for p in gate.POLICIES if p != gate.POLICY_USED}},
            "independent_readback": {"writes_before": before["writes"], **after},
        }
        if "desired" in spec:
            result["desired_decision"] = spec["desired"]
            result["gate_reached_desired_decision"] = decision == spec["desired"]
        raw = {"id": spec["id"], "record_ids": self.ids, "approval": approval, "observation": seen}
        return result, raw


def totals(report: dict) -> str:
    rows = [r for g in ("cases", "controls", "probes") for r in report[g]]
    predicted = sum(r["matches_expected"] for r in rows)
    desired = sum(r["observed"]["decision"] == r.get("desired_decision", r["expected"]["decision"]) for r in rows)
    return f"predicted outcomes matched: {predicted}/{len(rows)}; desired outcomes achieved: {desired}/{len(rows)}"


def reader_cannot_write(env: Environment) -> dict:
    """The gate's key must not be able to change the memory it relies on."""
    workspace = env.workspace()
    reader = gate.MemoryClient(env.base_url, env.api_key(workspace, "reader"), workspace)
    promote, _ = reader.call("POST", "/v1/current-state/promote", {
        "content": "x", "memory_type": "decision", "state_identity": "x"})
    create, _ = reader.call("POST", "/v1/content", {"content": "x"})
    return {"promote_http_status": promote, "create_http_status": create, "ok": promote == create == 403}


def candidate_id_stability(env: Environment, fixtures: dict, workdir: Path) -> dict:
    """Does a counterfinding keep its candidate ID when an unrelated finding is added?"""
    s = Scenario(env, fixtures, {"id": "S1"}, workdir)
    for alias in ("U1", "A1", "A2", "X1"):
        s.save(alias)

    def pick() -> dict:
        return next(c for c in s.reader.unresolved_conflicts(fixtures["scope"])
                    if c["conflict_type"] == "explicit_counterfinding")
    first = pick()
    s.save("U2")
    second = pick()
    return {"same_counterfinding": first["contradicting_content_ids"] == second["contradicting_content_ids"],
            "candidate_id_unchanged": first["candidate_id"] == second["candidate_id"],
            "attributed_to_before": sorted(map(s.alias, first["supporting_content_ids"])),
            "attributed_to_after_unrelated_finding": sorted(map(s.alias, second["supporting_content_ids"]))}


def field_observations(env: Environment, fixtures: dict, workdir: Path) -> dict:
    """What the existing API returns for the fields an authorization check would want."""
    s = Scenario(env, fixtures, {"id": "S2"}, workdir)
    for alias in fixtures["baseline"]:
        s.save(alias)
    anchor = s.reader.anchors({"scope": fixtures["scope"], **fixtures["approved_state"]})[0]
    found = s.reader.read("POST", "/v1/retrieval/search", {"query": "demo sync store"})["results"]
    return {"anchor_fields": sorted(anchor),
            "content_fields": sorted(s.reader.read("GET", f"/v1/content/{s.ids['A2']}")),
            "canonical_body_fields": sorted(s.reader.read("GET", f"/v1/content/{s.ids['A2']}/canonical-body")),
            "anchor_set_by_after_explicit_trusted_promotion": anchor["set_by"],
            "is_current_in_retrieval_search": {s.alias(r["content_id"]): r["is_current"] for r in found
                                               if s.alias(r["content_id"]) in ("A1", "A2")}}


def markdown(report: dict) -> str:
    lines = ["# Expected and observed results", "",
             "Generated by `run_experiment.py`. Decisions come from the experiment's stand-in gate, not from OpenCB.", "",
             f"**{totals(report).capitalize()}**", ""]
    for key, title in (("cases", "Four-case matrix"), ("controls", "Controls"), ("probes", "Probes (outside the matrix)")):
        extra = key == "probes"
        lines += [f"## {title}", "",
                  "| ID | After approval | Expected | Observed decision | Reason | Writes read back | Match |" + (" Desired |" if extra else ""),
                  "|---|---|---|---|---|---|---|" + ("---|" if extra else "")]
        for r in report[key]:
            lines.append(f"| {r['id']} | {r['title']} | {r['expected']['decision']} / {r['expected']['writes']} | "
                         f"{r['observed']['decision']} | `{r['observed']['reason']}` | {r['observed']['writes']} | {'yes' if r['matches_expected'] else 'NO'} |"
                         + (f" {r['desired_decision']} ({'reached' if r['gate_reached_desired_decision'] else 'MISSED'}) |" if extra else ""))
        lines.append("")
    lines += ["## Same observations, different invalidation policies", "",
              "| ID | " + " | ".join(gate.POLICIES) + " | Desired |", "|---|" + "---|" * (len(gate.POLICIES) + 1)]
    for r in report["cases"] + report["probes"]:
        by = {**r["standin_authorization"]["other_policies_on_the_same_observation"],
              gate.POLICY_USED: r["standin_authorization"]["decision"]}
        desired = r.get("desired_decision", r["expected"]["decision"])
        lines.append(f"| {r['id']} | " + " | ".join(by[p] + ("" if by[p] == desired else " ✗") for p in gate.POLICIES)
                     + f" | {desired} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pg-bin", type=Path, help="directory with initdb, pg_ctl and psql (pgvector installed)")
    source.add_argument("--admin-dsn", help="server on which a disposable database may be created and dropped")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument("--raw-out", type=Path, help="also write raw API observations (contains per-run IDs)")
    args = parser.parse_args()

    fixtures = json.loads((HERE / "fixtures.json").read_text())
    raw = []
    with tempfile.TemporaryDirectory(prefix="reauth-experiment-") as tmp:
        workdir = Path(tmp)
        with Environment(workdir, args.pg_bin and args.pg_bin.resolve(), args.admin_dsn) as env:
            report = {"memory_lab_commit": subprocess.run(
                          ["git", "log", "-1", "--format=%H", "--", "memory_lab", "migrations"], cwd=REPO,
                          check=True, text=True, capture_output=True).stdout.strip(),
                      "postgres": env.postgres_version.split(" ")[0], "deviations": env.deviations}
            for group in ("cases", "controls", "probes"):
                report[group] = []
                for spec in fixtures[group]:
                    result, raw_result = Scenario(env, fixtures, spec, workdir).run()
                    report[group].append(result)
                    raw.append(raw_result)
                    print(f"{spec['id']:>3}  {'ok ' if result['matches_expected'] else 'DIFFERS'}  "
                          f"{result['observed']['decision']} / {result['observed']['writes']} / {result['observed']['reason']}  {spec['title']}", flush=True)
            report["gate_key_is_read_only"] = reader_cannot_write(env)
            report["candidate_id_stability"] = candidate_id_stability(env, fixtures, workdir)
            report["field_observations"] = field_observations(env, fixtures, workdir)

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "expected_observed.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    (args.out / "expected_observed.md").write_text(markdown(report))
    if args.raw_out:
        args.raw_out.write_text(json.dumps(raw, indent=2) + "\n")
    ok = all(r["matches_expected"] for g in ("cases", "controls", "probes") for r in report[g])
    ok = ok and report["gate_key_is_read_only"]["ok"]
    print(totals(report))
    print("ALL AS PREDICTED" if ok else "SOME RESULTS DIFFER FROM THE PREDICTION")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
