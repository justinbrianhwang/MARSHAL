"""Collect the run-level evidence behind numbers quoted in reports/scenario_generation_v2 into its data/provenance/.

    python scripts/scenegen_provenance.py <out_dir> <runs_dir>...

<runs_dir> are scenegen run roots (one folder per controller, optional _invalid_setup/). Writes:
  run_logs.csv            every run_log.jsonl row (scene, controller, attempt, runtime, exception) with its root
  invalid_setups.csv      every archived invalid setup with its scene_setup errors
  timing_probe.json       the timing-probe walls plus the largest ego-position gap between the full and no-write runs
  legacy_setup.csv        scene_setup validity and errors of the legacy-scene runs
"""
import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "tmp" / "_scenegen_v2"


def _setup(ep: Path) -> dict:
    r = json.load(open(ep / "result.json", encoding="utf-8")) if (ep / "result.json").exists() else {}
    s = (r.get("result") or r).get("scene_setup") or {}
    return dict(scene_valid=s.get("valid"), errors="; ".join(s.get("errors") or [])[:400])


def _ego(trace: Path) -> dict:
    out = {}
    for line in open(trace, encoding="utf-8"):
        d = json.loads(line)
        e = next((a for a in d["actors"] if a.get("role") == "ego" and "x" in a), None)
        if e:
            out[round(d["sim_time"], 2)] = (e["x"], e["y"])
    return out


def _write(path: Path, rows: list) -> None:
    if rows:
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
            w.writeheader(); w.writerows(rows)


def main():
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    logs, inval = [], []
    for root in map(Path, sys.argv[2:]):
        if (root / "run_log.jsonl").exists():
            for line in open(root / "run_log.jsonl", encoding="utf-8"):
                r = json.loads(line)
                logs.append(dict(runs=root.name, scenario_id=r.get("scenario_id"), controller=r.get("controller"),
                                 attempt=r.get("attempt", 0), runtime_s=r.get("runtime_s"), skipped=r.get("skipped"),
                                 scene_valid=r.get("scene_valid"), exception=r.get("exception")))
        for ep in sorted((root / "_invalid_setup").rglob("result.json")):
            inval.append(dict(runs=root.name, episode=ep.parent.name, **_setup(ep.parent)))
    _write(out / "run_logs.csv", logs)
    _write(out / "invalid_setups.csv", inval)
    tp = json.load(open(V2 / "timing_probe" / "timing_probe.json", encoding="utf-8"))
    a = _ego(next((V2 / "timing_probe" / "full").rglob("scene_trace.jsonl")))
    b = _ego(next((V2 / "timing_probe" / "no_write").rglob("scene_trace.jsonl")))
    tp["max_ego_gap_full_vs_no_write_m"] = round(max(math.dist(a[t], b[t]) for t in a.keys() & b.keys()), 3)
    json.dump(tp, open(out / "timing_probe.json", "w"), indent=1)
    _write(out / "legacy_setup.csv", [dict(scene=ep.parent.name, run=ep.parent.relative_to(V2).as_posix(), **_setup(ep.parent))
                                      for root in ("runs_legacy", "runs_legacy_r2", "staging_diag/runs")
                                      for ep in sorted((V2 / root).rglob("result.json"))])
    print(len(logs), "run-log rows;", len(inval), "invalid setups;", tp["max_ego_gap_full_vs_no_write_m"], "m")


if __name__ == "__main__":
    main()
