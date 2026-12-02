"""Validation-only choice of th_auth (role head) and th_face (facing head) for the v7 far branch.

Rule (declared before looking at test/holdout): smallest th in 0.50..0.95 with validation precision >= 0.95 for
AUTH (p_AUTH >= th) and, for facing (th >= 0.55, so (1 - th, th) stays an uncertain band), precision >= 0.95 for both FACING (p_FACING >= th) and TURNED (p_FACING <= 1 - th);
if none reaches it, the th maximising the worse of the two precisions. Runtime misses (NOT_DETECTED) are excluded here
(they never reach the heads). Input: the runtime-view predictions of the frozen dev model.

    python c2_stage4/recog/role_face_threshold.py <pred.csv> -> ROLE_FACE_THRESHOLD.csv
"""
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def prec(rows, pred, truth):
    a = [r for r in rows if pred(r)]
    return (sum(truth(r) for r in a) / len(a) if a else float("nan")), len(a)


def main(path):
    R = [r for r in csv.DictReader(open(path, encoding="utf-8")) if r["pred_g"] != "NOT_DETECTED" and r["p_AUTH"]]
    out = []
    for split in ("val", "holdout", "test"):
        S = [r for r in R if r["split"] == split]
        F = [r for r in S if r["truth_f"] in ("FACING", "TURNED")]
        for th in [round(0.5 + 0.05 * k, 2) for k in range(10)]:
            pa, na = prec(S, lambda r: float(r["p_AUTH"]) >= th, lambda r: r["truth_r"] == "AUTH")
            ra = sum(float(r["p_AUTH"]) >= th for r in S if r["truth_r"] == "AUTH") / max(1, sum(r["truth_r"] == "AUTH" for r in S))
            pf, nf = prec(F, lambda r: float(r["p_FACING"]) >= th, lambda r: r["truth_f"] == "FACING")
            pt, nt = prec(F, lambda r: float(r["p_FACING"]) <= 1 - th, lambda r: r["truth_f"] == "TURNED")
            out.append(dict(split=split, th=th, AUTH_precision=round(pa, 3), AUTH_recall=round(ra, 3), AUTH_n=na,
                            FACING_precision=round(pf, 3), FACING_n=nf, TURNED_precision=round(pt, 3), TURNED_n=nt))
    val = [o for o in out if o["split"] == "val"]
    ok_a = [o["th"] for o in val if o["AUTH_precision"] >= 0.95]
    valf = [o for o in val if o["th"] >= 0.55]           # REV2-2: th 0.5 leaves no uncertain-orientation band
    ok_f = [o["th"] for o in valf if o["FACING_precision"] >= 0.95 and o["TURNED_precision"] >= 0.95]
    th_a = min(ok_a) if ok_a else max(val, key=lambda o: o["AUTH_precision"])["th"]
    th_f = min(ok_f) if ok_f else max(valf, key=lambda o: min(o["FACING_precision"], o["TURNED_precision"]))["th"]
    for o in out:
        o["chosen_auth"], o["chosen_face"] = o["th"] == th_a, o["th"] == th_f
    with open(HERE / "ROLE_FACE_THRESHOLD.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print("th_auth", th_a, "(rule met)" if ok_a else "(fallback)", "th_face", th_f, "(rule met)" if ok_f else "(fallback)")
    for o in out:
        if o["chosen_auth"] or o["chosen_face"]:
            print(o)


if __name__ == "__main__":
    main(sys.argv[1])
