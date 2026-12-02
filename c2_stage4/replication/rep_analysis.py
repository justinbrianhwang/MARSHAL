"""Replication analysis as pre-specified in ANALYSIS_PLAN.md.

    python c2_stage4/replication/rep_analysis.py -> REP_EPISODES.csv, REP_PAIRS.csv, REP_STATS.csv (+ printed summary)
"""
import csv
import glob
import sys
from pathlib import Path

import numpy as np
from scipy import stats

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
sys.path.insert(0, str(ROOT / "pilots"))
from pilot_summary import summarise  # noqa: E402

STOP_SC = ("gs_stop", "gs_occlusion", "gs_stop_proceed")
ARMS = ("S3", "C4", "D4", "N4")
f = lambda x: None if x in ("", None) else float(x)  # noqa: E731


def episodes():
    rows = []
    for arm in ARMS:
        for ep in sorted(glob.glob(str(ROOT / "e4/rep" / arm / "s[34]_*_s30[0-9]"))):
            if not _valid(ep):
                continue
            r = summarise(ep)
            r["arm"] = arm
            rows.append(r)
    return rows


def paired_stats(d, label, outcome, n_boot=10000, seed=0):
    d = np.asarray([x for x in d if x is not None], float)
    n = len(d)
    if n == 0:
        return dict(comparison=label, outcome=outcome, n_pairs=0)
    rng = np.random.default_rng(seed)
    bm = rng.choice(d, (n_boot, n), replace=True)
    pos, neg = int((d > 0).sum()), int((d < 0).sum())
    sign_p = stats.binomtest(pos, pos + neg, 0.5).pvalue if pos + neg else None
    nz = d[d != 0]
    if len(nz):
        w = stats.wilcoxon(nz)
        r = stats.rankdata(np.abs(nz))
        rb = (r[nz > 0].sum() - r[nz < 0].sum()) / r.sum()
    else:
        w, rb = None, None
    return dict(comparison=label, outcome=outcome, n_pairs=n, mean=round(d.mean(), 3), median=round(float(np.median(d)), 3),
                mean_ci_lo=round(float(np.percentile(bm.mean(1), 2.5)), 3),
                mean_ci_hi=round(float(np.percentile(bm.mean(1), 97.5)), 3),
                n_pos=pos, n_neg=neg, n_zero=int((d == 0).sum()),
                sign_test_p=None if sign_p is None else round(sign_p, 4),
                wilcoxon_p=None if w is None else round(float(w.pvalue), 4),
                rank_biserial=None if rb is None else round(float(rb), 3))


def mcnemar(a_bad, b_bad):
    b = sum(x and not y for x, y in zip(a_bad, b_bad))
    c = sum(y and not x for x, y in zip(a_bad, b_bad))
    p = stats.binomtest(b, b + c, 0.5).pvalue if b + c else 1.0
    return b, c, round(p, 4)


def main():
    rows = episodes()
    with open(HERE / "REP_EPISODES.csv", "w", newline="", encoding="utf-8") as fh:
        keys = sorted({k for r in rows for k in r}, key=lambda k: (k != "arm", k))
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    by = {(r["arm"], r["system"], r["scenario"], r["seed"]): r for r in rows}
    seeds = sorted({r["seed"] for r in rows})
    print("episodes per arm:", {a: sum(r["arm"] == a for r in rows) for a in ARMS}, "seeds:", seeds)

    def line(r):
        return f(r["min_line_before_release_m"])

    def bad(r):
        m = line(r)
        return m is None or m < 0 or not r["stop_t"]

    out, pairs = [], []
    for a, b in (("D4", "S3"), ("D4", "N4"), ("S3", "N4"), ("D4", "C4"), ("C4", "N4")):
        keys = sorted(k[1:] for k in by if k[0] == a and k[2] in STOP_SC and (b,) + k[1:] in by)
        for k in keys:
            ra, rb = by[(a,) + k], by[(b,) + k]
            pairs.append(dict(comparison=f"{a}-{b}", system=k[0], scenario=k[1], seed=k[2],
                              line_a=line(ra), line_b=line(rb),
                              d_line=None if line(ra) is None or line(rb) is None else round(line(ra) - line(rb), 3),
                              stop_t_a=ra["stop_t"], stop_t_b=rb["stop_t"], bad_a=bad(ra), bad_b=bad(rb),
                              sustained_a=ra.get("sustained_stop_t"), sustained_b=rb.get("sustained_stop_t")))
        P = [p for p in pairs if p["comparison"] == f"{a}-{b}"]
        out.append(paired_stats([p["d_line"] for p in P], f"{a}-{b}", "min_line_before_release_m (stop scenarios)"))
        dt = [f(p["stop_t_a"]) - f(p["stop_t_b"]) for p in P if f(p["stop_t_a"]) is not None and f(p["stop_t_b"]) is not None]
        out.append(paired_stats(dt, f"{a}-{b}", "STOP acceptance time (s), both accepted"))
        ds = [f(p["sustained_a"]) - f(p["sustained_b"]) for p in P
              if f(p["sustained_a"]) is not None and f(p["sustained_b"]) is not None]
        out.append(paired_stats(ds, f"{a}-{b}", "sustained-stop time (s), both stopped"))
        bb, cc, p = mcnemar([p["bad_a"] for p in P], [p["bad_b"] for p in P])
        out.append(dict(comparison=f"{a}-{b}", outcome="crossed line or no STOP (McNemar exact)", n_pairs=len(P),
                        n_pos=bb, n_neg=cc, sign_test_p=p,
                        mean=f"{sum(x['bad_a'] for x in P)} vs {sum(x['bad_b'] for x in P)} cells"))
    for arm in ARMS:
        R = [r for r in rows if r["arm"] == arm and r["scenario"] == "gs_proceed"]
        out.append(dict(comparison=arm, outcome="gs_proceed strict v2 PASS", n_pairs=len(R),
                        n_pos=sum(r["strict_v2_verdict"] == "PASS" for r in R),
                        n_neg=sum(bool(r["stop_t"]) for r in R), mean="n_neg = cells with any STOP acceptance"))
        S = [r for r in rows if r["arm"] == arm and r["scenario"] in STOP_SC]
        out.append(dict(comparison=arm, outcome="stop scenarios: crossed line or no STOP", n_pairs=len(S),
                        n_pos=sum(bad(r) for r in S), n_neg=sum(int(r["collisions"] or 0) > 0 for r in S),
                        mean="n_neg = cells with a collision"))
    for name, data in (("REP_PAIRS.csv", pairs), ("REP_STATS.csv", out)):
        keys = list(dict.fromkeys(k for r in data for k in r))
        with open(HERE / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(data)
    for r in out:
        print(r)


if __name__ == "__main__":
    main()
