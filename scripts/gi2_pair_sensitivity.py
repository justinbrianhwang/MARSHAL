"""Sensitivity of the Stage 1 paired contrasts to what happened before the instruction onset.

    python scripts/gi2_pair_sensitivity.py <analysis/cl dir> <out.csv>

For every pair of the first-round paired analysis (pairs.csv, unchanged) this adds, from the decision record:
  same_first_state   the signal word of the first query (0.05 s, before the scene's light is settled) is the same in both episodes
  no_early_stop      neither episode had a STOP or HOLD reply before the onset
  (set "same first query": same first signal word and no STOP or HOLD in the first reply of either episode)
and counts the discordant pairs on 'came to rest after the onset' for: all pairs, same first query, pairs with both properties ("clean approach"),
and clean pairs that the first-round analysis also classed as matched (gesture contrasts only; presence pairs have no such class).
"""
import csv, os, sys
from collections import defaultdict
from math import comb


def p_sign(a, b):
    n = a + b
    return "" if not n else round(min(1.0, 2 * sum(comb(n, k) for k in range(0, min(a, b) + 1)) / 2 ** n), 4)


def main():
    cl, out = sys.argv[1:3]
    dec = defaultdict(list)
    for r in csv.DictReader(open(os.path.join(cl, "timing", "vlm_decisions.csv"), encoding="utf-8")):
        dec[(r["controller"], r["scenario_id"])].append(r)
    info = {}
    for k, d in dec.items():
        d.sort(key=lambda r: float(r["t"]))
        info[k] = (d[0]["signal_state"], any(r["action"] in ("STOP", "HOLD") for r in d if float(r["t_rel"]) < 0), d[0]["action"] in ("STOP", "HOLD"))
    rows, per = [], []
    cnt = defaultdict(lambda: [0, 0, 0, 0])
    for r in csv.DictReader(open(os.path.join(cl, "s1", "pairs.csv"), encoding="utf-8")):
        a, b = (info[(r["controller"], f"gi-{r['block']}-{r[x]}")] for x in ("treated", "control"))
        same, noearly = a[0] == b[0], not (a[1] or b[1])
        st, sc = (float(r[k]) > 0 for k in ("stopped_treated", "stopped_control"))
        cell = 0 if st and not sc else 1 if sc and not st else 2 if st else 3
        per.append(dict(controller=r["controller"], block=r["block"], contrast=r["contrast"], pair_class=r["pair_class"], same_first_state=same,
                        no_early_stop=noearly, stopped_treated=st, stopped_control=sc))
        firstgo = not (a[2] or b[2])
        sets = ["all pairs"] + (["same first query"] if same and firstgo else []) + (["clean approach"] if same and noearly else []) + (["clean approach and matched"] if same and noearly and r["pair_class"] in ("MATCH_WITHIN_TOLERANCE", "EXACT_MATCH") else [])
        for s in sets:
            cnt[(r["controller"], r["contrast"], s)][cell] += 1
    for (c, k, s), v in sorted(cnt.items()):
        rows.append(dict(controller=c, contrast=k, pair_set=s, pairs=sum(v), treated_only=v[0], control_only=v[1], both=v[2], neither=v[3], p_exact=p_sign(v[0], v[1])))
    for p, rr in ((out, rows), (out.replace(".csv", "_pairs.csv"), per)):
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rr[0])); w.writeheader(); w.writerows(rr)
    assert p_sign(7, 0) == 0.0156 and p_sign(1, 1) == 1.0
    for r in rows:
        if r["contrast"] == "presence" or r["pair_set"] != "all pairs":
            print(r["controller"][4:], r["contrast"], r["pair_set"], r["pairs"], r["treated_only"], r["control_only"], r["both"], r["neither"], r["p_exact"])


if __name__ == "__main__":
    main()
