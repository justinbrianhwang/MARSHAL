"""Long-range recognition comparison on the Stage-3 test runs (S3E4: officer, ego-addressed scenarios gs_stop,
gs_proceed, gs_stop_proceed; corrected rendering), by officer pixel band and distance band.

Unit = one sampled frame of the officer (devset row). Pixel band = projected officer height (scoring geometry; the
same band for every candidate, so candidates are compared on identical samples). A sample whose officer the detector
did not find is a recognition FAILURE for every camera-based candidate (`not_detected`), not an exclusion.
Per candidate and band: STOP recall, PROCEED recall, STOP precision / PROCEED precision (within the band, over
STOP / PROCEED / NONE truths), STOP->PROCEED, PROCEED->STOP, abstention, failure.

  NET       gesture_net argmax (no thresholds); NET_T = net with the validation-chosen rule (p >= TH_NET, else abstain;
            THRESHOLD_CHOICE.csv)
  HYBRID    the v7 operating role: POSE80 where it yields a class, otherwise NET_T (per-sample approximation of the
            run-time fusion, which also applies a 2-of-3 consistency vote)
  POSE80    frozen pose-window model with its 80 px gate (Stage-3 near-range path; below the gate = abstain)
  POSE_ALL  same model without the gate (candidate 6)
  VLM_*     hosted structured call (S3STRIP / NATIVE crops), from VLM_CAND_CALLS.jsonl (sampled subset, own n)

    python c2_stage4/recog/compare_candidates.py -> RECOG_COMPARISON.csv
"""
import csv
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
HB = [(0, 30, "<30"), (30, 50, "30-49"), (50, 80, "50-79"), (80, 100, "80-99"), (100, 1e9, ">=100")]
DB = [(0, 15, "0-15"), (15, 25, "15-25"), (25, 40, "25-40"), (40, 1e9, ">40")]
SCEN = ("gs_stop_E", "gs_proceed_", "gs_stop_proceed_", "gs_stop_C", "gs_stop_B")


def band(x, B):
    return next(n for lo, hi, n in B if lo <= x < hi)


def truth(g):
    return g if g in ("STOP", "PROCEED") else ("NONE" if g in ("IDLE", "NONE", "") else "OTHER")


def norm(p):
    p = (p or "").upper()
    if p in ("STOP", "PROCEED"):
        return p
    if p in ("NOT_DETECTED",):
        return "FAIL"
    if p in ("UNRELIABLE", "INCONSISTENT", "ABSTAIN", "NO_POSE", "UNSURE", ""):
        return "ABSTAIN"
    return "NONE" if p in ("NONE", "IDLE") else "OTHER"


def metrics(pairs):
    out = {}
    for c in ("STOP", "PROCEED"):
        tp = sum(1 for t, p in pairs if t == c and p == c)
        n_t = sum(1 for t, p in pairs if t == c)
        n_p = sum(1 for t, p in pairs if p == c)
        out[f"{c}_n"] = n_t
        out[f"{c}_recall"] = round(tp / n_t, 3) if n_t else None
        out[f"{c}_precision"] = round(tp / n_p, 3) if n_p else None
    n_s = sum(1 for t, _ in pairs if t == "STOP")
    n_pr = sum(1 for t, _ in pairs if t == "PROCEED")
    out["STOP_as_PROCEED"] = round(sum(1 for t, p in pairs if t == "STOP" and p == "PROCEED") / n_s, 3) if n_s else None
    out["PROCEED_as_STOP"] = round(sum(1 for t, p in pairs if t == "PROCEED" and p == "STOP") / n_pr, 3) if n_pr else None
    n = len(pairs)
    out["abstain"] = round(sum(p == "ABSTAIN" for _, p in pairs) / n, 3) if n else None
    out["failure_not_detected"] = round(sum(p == "FAIL" for _, p in pairs) / n, 3) if n else None
    out["n"] = n
    return out


def chosen_threshold():
    rows = list(csv.DictReader(open(HERE / "THRESHOLD_CHOICE.csv", encoding="utf-8")))
    chosen = [float(r["th"]) for r in rows if r["split"] == "val" and r["chosen"] == "True"]
    if len(chosen) != 1:
        raise ValueError(f"expected one validation-chosen threshold, got {chosen}")
    return chosen[0]


def main():
    all_net = list(csv.DictReader(open(HERE / "GESTURE_NET_PRED.csv", encoding="utf-8")))
    th_net = chosen_threshold()
    runtime_by_time = {(r["episode"], round(float(r["sim_time"]), 3), r["role"]): r["rt_detected"] == "True"
                       for r in all_net}
    net = [r for r in all_net
           if r["split"] == "test" and r["source"] == "S3E4" and r["role"] == "officer"
           and any(s in r["episode"] for s in SCEN)]
    pose = {(r["episode"], r["frame"] if "frame" in r else "", r["role"]): r
            for r in csv.DictReader(open(HERE / "POSE_CAND_PRED.csv", encoding="utf-8"))} \
        if (HERE / "POSE_CAND_PRED.csv").exists() else {}
    pose_t = {(r["episode"], round(float(r["sim_time"]), 3), r["role"]): r for r in pose.values()}
    groups = defaultdict(list)
    for r in net:
        t = truth(r["gesture"])
        if t == "OTHER" or r["transition"] == "True":
            continue
        hb, db = band(float(r["proj_h_px"]), HB), band(float(r["dist_m"]), DB)
        pn = r["pred_g"]
        pt = ("ABSTAIN" if pn not in ("NOT_DETECTED",) and max(float(r[f"p_{c}"]) for c in ("STOP", "PROCEED", "NONE", "OTHER")) < th_net
              else pn)
        pr = pose_t.get((r["episode"], round(float(r["sim_time"]), 3), r["role"]))
        pa = pr["pred_pose_model"] if pr and r["rt_detected"] == "True" else "NOT_DETECTED"
        det_h = float(pr["det_h"]) if pr and pr["det_h"] else 0.0
        p80 = pa if (pa not in ("NOT_DETECTED",) and det_h >= 80) else ("NOT_DETECTED" if pa == "NOT_DETECTED" else "ABSTAIN")
        hy = p80 if norm(p80) in ("STOP", "PROCEED", "NONE") else pt
        for cand, p in (("NET", pn), ("NET_T", pt), ("POSE80", p80), ("POSE_ALL", pa), ("HYBRID", hy)):
            for kind, b in (("px", hb), ("dist", db)):
                groups[(cand, kind, b)].append((t, norm(p)))
    vf = HERE / "VLM_CAND_CALLS.jsonl"
    if vf.exists():
        # band VLM samples by the same projected height as the other candidates (d["h"] is the detector box height)
        geo = {(r["episode"], round(float(r["sim_time"]), 3)): r
               for r in csv.DictReader(open(HERE / "devset/SAMPLES_S3E4.csv", encoding="utf-8"))
               if r["source"] == "S3E4" and r["role"] == "officer"}
        for d in map(json.loads, open(vf, encoding="utf-8")):
            d["h"] = geo[(d["episode"], round(float(d["t"]), 3))]["proj_h_px"]
            rep = d.get("reply") or {}
            p = rep.get("signal") if d.get("status") == "ok" else "FAILCALL"
            p = {"stop": "STOP", "proceed": "PROCEED", "none": "NONE", "FAILCALL": "ABSTAIN"}.get(p, "ABSTAIN" if p in (None, "unsure") else "OTHER")
            if not runtime_by_time.get((d["episode"], round(float(d["t"]), 3), "officer"), False):
                p = "FAIL"
            groups[(f"VLM_{d['variant']}", "px", band(float(d["h"]), HB))].append((d["truth"], p))
            groups[(f"VLM_{d['variant']}", "dist", band(float(d["dist_m"]), DB))].append((d["truth"], p))
    rows = []
    for (cand, kind, b), pairs in sorted(groups.items()):
        rows.append(dict(candidate=cand, band_kind=kind, band=b, **metrics(pairs)))
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(HERE / "RECOG_COMPARISON.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print("validation-chosen threshold:", th_net)
    for r in rows:
        print({k: r[k] for k in ("candidate", "band_kind", "band", "n", "STOP_recall", "STOP_precision", "PROCEED_recall",
                                 "PROCEED_precision", "PROCEED_as_STOP", "STOP_as_PROCEED", "abstain", "failure_not_detected")})


if __name__ == "__main__":
    main()
