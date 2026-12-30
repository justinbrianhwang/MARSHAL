"""scripts/scenegen_full_run_summary.py: config-hash matching on parsed JSON, later-pair precedence, duplicate rejection."""
import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "scenegen_full_run_summary.py"
COLS = ["scenario_id", "controller", "family", "ext_final_grade", "ext_final_status", "ext_primary_failure_code",
        "ext_global_H", "collisions", "ext_stop_d_stop_m", "ext_stop_min_front_to_boundary_m", "ext_stop_max_decel_mps2"]


def _episode(root, ctl, sid, h, compact=False):
    d = root / ctl / f"gen_{sid}"
    d.mkdir(parents=True)
    rec = {"scene": {"scenario_id": sid, "config_hash": h}}
    (d / "result.json").write_text(json.dumps(rec, separators=(",", ":")) if compact else json.dumps(rec), encoding="utf-8")


def _eval(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for sid, ctl, g in rows:
            w.writerow(dict(scenario_id=sid, controller=ctl, family="STOP_HOLD", ext_final_grade=g, ext_final_status="EVALUATED",
                            ext_primary_failure_code="", ext_global_H="True", collisions="0", ext_stop_d_stop_m="6.0",
                            ext_stop_min_front_to_boundary_m="6.0", ext_stop_max_decel_mps2="2.0"))


def _run(tmp, *pairs):
    out = tmp / "out"
    args = [sys.executable, str(SCRIPT), str(tmp / "manifest.jsonl")]
    for p in pairs:
        args += [str(p[0]), str(p[1])]
    r = subprocess.run(args + [str(out)], capture_output=True, text=True, cwd=ROOT)
    return r, out


def test_matching_precedence_and_duplicates(tmp_path):
    (tmp_path / "manifest.jsonl").write_text("\n".join(json.dumps(dict(scenario_id=s, config_hash=h, status="VALID"))
                                                       for s, h in (("a", "h1"), ("b", "h2"))) + "\n", encoding="utf-8")
    r1, r2 = tmp_path / "runs", tmp_path / "rerun"
    _episode(r1, "oracle_exp", "a", "h1", compact=True)      # compact JSON still matches
    _episode(r1, "oracle_exp", "b", "stale")                  # old manifest: superseded
    _episode(r2, "oracle_exp", "a", "h1")                     # later pair replaces the earlier match
    _episode(r2, "oracle_exp", "b", "h2")
    _eval(tmp_path / "e1.csv", [("a", "oracle_exp", "G2"), ("b", "oracle_exp", "")])
    _eval(tmp_path / "e2.csv", [("a", "oracle_exp", "G3"), ("b", "oracle_exp", "G3")])
    r, out = _run(tmp_path, (r1, tmp_path / "e1.csv"), (r2, tmp_path / "e2.csv"))
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert s["per_controller"]["oracle_exp"]["grades"] == {"G3": 2}
    sup = list(csv.DictReader(open(out / "superseded.csv", encoding="utf-8")))
    assert sorted((x["scenario_id"], x["superseded_reason"].split(" ")[0]) for x in sup) == [("a", "replaced"), ("b", "config_hash")]

    _eval(tmp_path / "dup.csv", [("a", "oracle_exp", "G3"), ("a", "oracle_exp", "G3")])
    r, _ = _run(tmp_path, (r2, tmp_path / "dup.csv"))
    assert r.returncode != 0 and "duplicate" in (r.stderr + r.stdout)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
