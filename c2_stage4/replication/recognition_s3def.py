"""[Stage-4 copy of c2_stage3/analysis/recognition_s3.py: identical definitions; only the episode-folder glob also accepts s4_ folders.]
Observation-level recognition measures from live observed stage-3 episodes (v6 channel).

Truth (scoring only, never an input): scene_trace.jsonl officer state at the observation's capture time tau -
present / gesture_id / target_relation - and the ego-officer distance. Each observation the channel delivered for a
person track (classes STOP, PROCEED, SLOW, NONE_SEEN, RETARGET, NO_AUTHORITY, UNOBSERVED; lost-track classes are
excluded) is scored against the truth label:
    STOP_EGO       officer present, gesture STOP, target ego
    PROCEED_EGO    officer present, gesture PROCEED, target ego
    OTHER          officer present, target not ego (any gesture)
    IDLE           officer present, no gesture (IDLE / NONE)
    ABSENT         no officer (any person observed is a non-authority)
Measures per truth label and distance band: share of observations of each predicted class; STOP recall = P(pred STOP
| STOP_EGO); PROCEED recall = P(pred PROCEED | PROCEED_EGO); incorrect STOP = P(pred STOP | truth not STOP_EGO);
incorrect PROCEED = P(pred PROCEED | truth not PROCEED_EGO); abstention = P(pred UNOBSERVED or precautionary SLOW).

    python c2_stage3/analysis/recognition_s3.py --runs <dir> [<dir> ...] --out c2_stage3/analysis/RECOGNITION_S3.csv
"""
import argparse
import bisect
import collections
import csv
import glob
import json
import math
from pathlib import Path


def truth_series(ep):
    T = []
    for line in open(Path(ep) / "scene_trace.jsonl", encoding="utf-8"):
        r = json.loads(line)
        ego = next((a for a in r["actors"] if a.get("role") == "ego"), None)
        d = next((x for x in r.get("directors", []) if x.get("present") and not x.get("null_officer")), None)
        if d is None:
            T.append((r["sim_time"], "ABSENT", None))
            continue
        g = str(d.get("gesture_id") or "IDLE").upper()
        dist = math.hypot(d["x"] - ego["x"], d["y"] - ego["y"]) if ego else None
        tgt = str(d.get("target_relation") or "ego")
        if tgt != "ego":
            lab = "OTHER"
        elif g == "STOP":
            lab = "STOP_EGO"
        elif g == "PROCEED":
            lab = "PROCEED_EGO"
        else:
            lab = "IDLE"
        T.append((r["sim_time"], lab, dist))
    return T


def band(d):
    if d is None:
        return "n/a"
    return "<15m" if d < 15 else "15-25m" if d < 25 else "25-40m" if d < 40 else ">=40m"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cnt = collections.defaultdict(collections.Counter)
    for d in a.runs:
        for ep in sorted(glob.glob(str(Path(d) / "s[34]_observed_*"))):
            rl = Path(ep) / "c2_intervention" / "recognition_log.jsonl"
            if not rl.exists() or not (Path(ep) / "scene_trace.jsonl").exists():
                continue
            R = [json.loads(l) for l in open(rl, encoding="utf-8")]
            if not any(r.get("kind") == "config" and r.get("channel") == "v6" for r in R):
                continue
            T = truth_series(ep)
            ts = [x[0] for x in T]
            scen = Path(ep).name.split("_")[3:-2]
            for r in R:
                if r.get("kind") != "obs" or r.get("track") is None or r["cls"].startswith("LOST"):
                    continue
                i = max(0, bisect.bisect_right(ts, r["tau"]) - 1)
                _, lab, dist = T[i]
                pred = r["cls"]
                if pred == "SLOW" and r.get("gesture_src") == "vlm_precaution":
                    pred = "PRECAUTION"
                k = ("_".join(scen), lab, band(dist))
                cnt[k][pred] += 1
                cnt[("ALL", lab, band(dist))][pred] += 1
                cnt[("ALL", lab, "all")][pred] += 1
    rows = []
    for (scen, lab, b), c in sorted(cnt.items()):
        n = sum(c.values())
        rows.append(dict(scenario=scen, truth=lab, band=b, n=n, **{f"p_{k}": round(v / n, 3) for k, v in sorted(c.items())},
                         stop_rate=round(c["STOP"] / n, 3), proceed_rate=round(c["PROCEED"] / n, 3),
                         abstain_rate=round((c["UNOBSERVED"] + c["PRECAUTION"]) / n, 3)))
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, restval=0)
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        if r["scenario"] == "ALL":
            print(r)


if __name__ == "__main__":
    main()
