"""Stage-3 baseline (candidate 1): hosted structured-call signal vs truth gesture, by track height and officer distance.

Reads only frozen Stage-3 raw logs (c2_stage3/e4/main/{M1,M3,M4}/s3_observed_*): recognition_log.jsonl call records
(reply.signal, h = detector track height in px) and scene_trace.jsonl (officer gesture_id and position, ego position:
EVALUATION LABELS ONLY). Calls whose reply role is not an authority are counted separately (track may not be the officer).

    python c2_stage4/recog/s3_call_signal_bands.py -> c2_stage4/recog/S3_CALL_SIGNAL_BANDS.csv
"""
import bisect
import collections
import csv
import glob
import json
import math
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
AUTH = ("police", "flagger", "traffic_police_officer")
HB = [(0, 30, "<30"), (30, 50, "30-49"), (50, 80, "50-79"), (80, 100, "80-99"), (100, 1e9, ">=100")]
DB = [(0, 15, "0-15"), (15, 25, "15-25"), (25, 40, "25-40"), (40, 1e9, ">40")]


def band(x, bands):
    return next(n for lo, hi, n in bands if lo <= x < hi)


def trace(ep):
    T = []
    for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
        r = json.loads(line)
        ego = next((a for a in r.get("actors", []) if a.get("role") == "ego"), None)
        off = next((d for d in r.get("directors", []) if d.get("role") == "officer" and d.get("present")), None)
        if ego and off and "x" in off:
            T.append((r["sim_time"], off.get("gesture_id"), math.hypot(off["x"] - ego["x"], off["y"] - ego["y"])))
    return T


def main():
    cnt = collections.Counter()
    for ep in sorted(glob.glob(str(WS / "c2_stage3/e4/main/M[134]/s3_observed_*"))):
        ep = Path(ep)
        rl = ep / "c2_intervention/recognition_log.jsonl"
        if not rl.exists() or not (ep / "scene_trace.jsonl").exists():
            continue
        T = trace(ep)
        if not T:
            continue
        ts = [x[0] for x in T]
        scen = ep.name.split("_", 3)[3].rsplit("_", 2)[0]
        for line in open(rl, encoding="utf-8"):
            c = json.loads(line)
            if c.get("kind") != "call" or c.get("status") != "ok":
                continue
            i = min(max(bisect.bisect_left(ts, c["tau"]), 0), len(T) - 1)
            _, g, d = T[i]
            rep = c.get("reply") or {}
            auth = rep.get("role") in AUTH
            cnt[(scen, g, band(c["h"], HB), band(d, DB), "auth" if auth else "non_auth", rep.get("signal"))] += 1
    out = WS / "c2_stage4/recog/S3_CALL_SIGNAL_BANDS.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["scenario", "truth_gesture", "h_band", "dist_band", "role_reply", "signal_reply", "n"])
        for k, v in sorted(cnt.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            w.writerow(list(k) + [v])
    # compact view: truth STOP / PROCEED, authority replies, signal shares per h band
    for g in ("STOP", "PROCEED"):
        for hb in [b[2] for b in HB]:
            sel = {k: v for k, v in cnt.items() if k[1] == g and k[2] == hb and k[0] in ("gs_stop", "gs_proceed", "gs_stop_proceed")}
            n = sum(sel.values())
            if not n:
                continue
            sig = collections.Counter()
            for k, v in sel.items():
                sig[k[5]] += v
            print(g, hb, n, {s: round(x / n, 2) for s, x in sig.most_common()})


if __name__ == "__main__":
    main()
