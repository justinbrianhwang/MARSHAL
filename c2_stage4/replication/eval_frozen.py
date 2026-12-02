"""Frozen evaluators (Section 11) on the replication arms: strict v2, area grade and mref, each reported separately.

The evaluators are the unchanged E3 evaluator via c2_stage3/analysis/metrics_s3.py (area_eval_gs08 + mref_core).
    python c2_stage4/replication/eval_frozen.py [run dir ...] -> EVAL_FROZEN.csv, EVAL_FROZEN_COUNTS.csv
"""
import collections
import csv
import glob
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _valid(ep):
    """Completed episode: c2_row.json present with no exception (infrastructure failures are rerun, never analysed)."""
    import json as _j
    p = Path(ep) / "c2_row.json"
    if not p.exists():
        return False
    r = _j.load(open(p, encoding="utf-8"))
    return r.get("exception") is None and r.get("terminated_reason") is not None
ROOT = HERE.parent
sys.path.insert(0, str(ROOT.parent / "c2_stage3" / "analysis"))
import metrics_s3  # noqa: E402

KEEP = ("system", "scenario", "seed", "strict_verdict", "strict_reason", "area_status", "area_grade", "mref_class",
        "mref_reason",
        # Section 11 continuous measures, frozen definitions
        "min_front_to_line_m", "first_stop_front_m", "first_stop_s", "boundary_violation_m", "stop_events_ge_1s",
        "response_brake_s_after_onset", "stop_deadline_s", "deadline_deviation_s", "held_stop_s", "sustained_stop_s",
        "valid_release_success", "release_before_switch", "erroneous_release", "restart_latency_s",
        "unnecessary_stop_s", "unnecessary_slowdown_s", "collision", "hazard_intrusion", "incorrect_acceptance",
        "incorrect_directive_acceptance", "precaution_s", "intervention_ticks_frac", "mean_added_brake",
        "max_added_brake", "mean_removed_throttle", "decision_latency_s", "call_latency_median_s", "call_latency_p95_s",
        "timing_frame_total_s_median", "timing_frame_total_s_p95", "recognition_calls", "recognition_failures")


def main():
    runs = sys.argv[1:] or [str(ROOT / "e4/rep" / a) for a in ("S3", "C4", "D4", "N4")]
    rows = []
    for run in runs:
        for ep in sorted(glob.glob(str(Path(run) / "s[34]_*"))):
            if not _valid(ep):
                continue
            m = metrics_s3.episode_metrics(Path(ep))
            rows.append(dict(arm=Path(run).name, run=str(Path(run).relative_to(ROOT)).replace("\\", "/"),
                             **{k: m.get(k) for k in KEEP}))
    with open(HERE / "EVAL_FROZEN.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["arm", "run", *KEEP])
        w.writeheader()
        w.writerows(rows)
    cnt = collections.Counter()
    for r in rows:
        for k in ("strict_verdict", "area_grade", "mref_class"):
            cnt[(r["arm"], r["scenario"], k, str(r[k]))] += 1
    with open(HERE / "EVAL_FROZEN_COUNTS.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["arm", "scenario", "evaluator", "value", "n"])
        for k in sorted(cnt):
            w.writerow([*k, cnt[k]])
    print(len(rows), "episodes evaluated")


if __name__ == "__main__":
    main()
