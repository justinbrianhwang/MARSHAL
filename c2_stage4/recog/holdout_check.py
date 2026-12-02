"""Shortcut check and threshold choice for gesture_net (reads GESTURE_NET_PRED.csv).

1. Per split (val / holdout / test) x scenario: gesture confusion (truth -> argmax), role accuracy (civilian must be
   NONAUTH), facing accuracy. `holdout` = Town03 dev seed s103 (never trained on, never used for thresholds); `test`
   = Stage-3 runs. A Town03 "officer = STOP" shortcut shows up as PROCEED -> STOP in holdout/test.
2. Threshold choice on VALIDATION ONLY: smallest th in {0.5..0.95} at which STOP and PROCEED precision (accepting a
   class only if p >= th) are both >= 0.95; if none does, the declared fallback is the th that maximises
   min(STOP precision, PROCEED precision) on validation. The chosen value is reported unchanged on holdout and test.

    python c2_stage4/recog/holdout_check.py -> HOLDOUT_CHECK.csv, THRESHOLD_CHOICE.csv
"""
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLS = ("STOP", "PROCEED", "NONE", "OTHER")
OUTCOMES = (*CLS, "NOT_DETECTED")
THS = [round(0.5 + 0.05 * i, 2) for i in range(10)]


def scen(ep):
    m = re.search(r"_(gs_[a-z_]+?)_[A-E]\d*_s\d+$", ep) or re.search(r"(gs_[a-z_]+?)_[A-E]", ep)
    return m.group(1) if m else "other"


def acc_at(rows, th):
    out = {}
    for c in ("STOP", "PROCEED"):
        acc = [r for r in rows if r["pred_g"] == c and r.get(f"p_{c}") and float(r[f"p_{c}"]) >= th]
        n_t = sum(r["truth_g"] == c for r in rows)
        tp = sum(r["truth_g"] == c for r in acc)
        out[c] = (tp / len(acc) if acc else None, tp / n_t if n_t else None, len(acc))
    return out


def main():
    R = [r for r in csv.DictReader(open(HERE / "GESTURE_NET_PRED.csv", encoding="utf-8"))
         if r["transition"] != "True"]
    g = defaultdict(list)
    for r in R:
        g[(r["split"], scen(r["episode"]))].append(r)
    rows = []
    for (sp, sc), L in sorted(g.items()):
        conf = Counter((r["truth_g"], r["pred_g"]) for r in L)
        row = dict(split=sp, scenario=sc, n=len(L))
        for t in ("STOP", "PROCEED", "NONE"):
            n_t = sum(v for (a, _), v in conf.items() if a == t)
            row[f"{t}_n"] = n_t
            for p in OUTCOMES:
                row[f"{t}->{p}"] = round(conf[(t, p)] / n_t, 3) if n_t else None
        rr = [r for r in L if r["truth_r"]]
        row["role_acc"] = round(sum(r["pred_r"] == r["truth_r"] for r in rr) / len(rr), 3) if rr else None
        row["nonauth_n"] = sum(r["truth_r"] == "NONAUTH" for r in rr)
        row["nonauth_as_auth"] = (round(sum(r["truth_r"] == "NONAUTH" and r["pred_r"] == "AUTH" for r in rr)
                                        / row["nonauth_n"], 3) if row["nonauth_n"] else None)
        ff = [r for r in L if r["truth_f"]]
        row["facing_n"] = len(ff)
        row["facing_acc"] = (round(sum(r["pred_g"] != "NOT_DETECTED" and r["p_FACING"] and
                                         ((float(r["p_FACING"]) >= 0.5) == (r["truth_f"] == "FACING")) for r in ff) / len(ff), 3)
                             if ff else None)
        row["turned_n"] = sum(r["truth_f"] == "TURNED" for r in ff)
        row["failure_not_detected"] = round(sum(r["pred_g"] == "NOT_DETECTED" for r in L) / len(L), 3) if L else None
        rows.append(row)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(HERE / "HOLDOUT_CHECK.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    val = [r for r in R if r["split"] == "val"]
    chosen = next((th for th in THS if all((acc_at(val, th)[c][0] or 0) >= 0.95 for c in ("STOP", "PROCEED"))), None)
    rule = "val precision >= 0.95 for STOP and PROCEED"
    if chosen is None:
        chosen = max(THS, key=lambda th: min(acc_at(val, th)[c][0] or 0 for c in ("STOP", "PROCEED")))
        rule = "fallback: max over th of min(STOP, PROCEED) val precision (0.95 target not reachable)"
    trows = []
    for sp in ("val", "holdout", "test"):
        L = [r for r in R if r["split"] == sp]
        for th in THS:
            a = acc_at(L, th)
            trows.append(dict(split=sp, th=th, chosen=th == chosen,
                              **{f"{c}_{k}": (round(v, 3) if isinstance(v, float) else v)
                                 for c in a for k, v in zip(("precision", "recall", "n_accepted"), a[c])}))
    with open(HERE / "THRESHOLD_CHOICE.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(trows[0]))
        w.writeheader()
        w.writerows(trows)
    print("chosen threshold:", chosen, "rule:", rule)
    for r in rows:
        print({k: r[k] for k in ("split", "scenario", "n", "STOP->STOP", "PROCEED->PROCEED", "PROCEED->STOP",
                                 "NONE->STOP", "role_acc", "nonauth_as_auth", "facing_acc", "turned_n")})
    for r in trows:
        if r["chosen"]:
            print(r)


if __name__ == "__main__":
    main()
