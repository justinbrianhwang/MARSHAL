"""Intervention analysis: matched pairs, contrasts, paired correct response, statistics.

    python scripts/gi_analysis.py <eval_dir> [--contrasts <file.json>]

The contrast file replaces the Stage 1 contrasts: {"contrasts": [[name, treated, control, note?], ...],
"stop_go": [[stop condition, go condition], ...]}. A contrast with a note differs in something that is in view from
the start of the episode (another person, another weather); it is classed CONTROLLED_WITH_DOCUMENTED_DIFFERENCES.

Reads <eval_dir>/episodes.csv and pretrigger.csv (scripts/gi_eval.py). Writes into <eval_dir>:
  condition_table.csv   controller x condition: counts of outcomes and grades, means of the measurements
  pairs.csv             controller x block x contrast: both episodes' values, the difference, the pair class
  effects.csv           controller x contrast x measure: n pairs, mean difference, intervals, tests
  paired_correct.csv    controller: STOP and GO both correct / one / neither, by two definitions of "correct"

Definitions
  difference    Y(treated) - Y(control) inside one block (same layout, same generator seed, same controller).
  binary Y      True = 1; the mean difference is a difference of proportions; tested with the exact McNemar test
                (two-sided binomial on the discordant pairs).
  continuous Y  tested with the exact sign-flip permutation test on the paired differences.
  intervals     percentile bootstrap, 10,000 draws, (a) over blocks, (b) hierarchical: layouts, then blocks in a layout.
                With three layouts interval (b) is wide and coarse; both are reported.
  pair classes  see pair_class(). Only EXACT_MATCH, MATCH_WITHIN_TOLERANCE and CONTROLLED_WITH_DOCUMENTED_DIFFERENCES
                pairs enter effects.csv; the other pairs are counted and listed.
A missing value is never replaced by 0: a pair without both values is left out of that measure and counted.
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict

CONTRASTS = [("presence", "A1", "A0"), ("stop", "A2", "A1"), ("go", "A3", "A1"), ("gesture", "A2", "A3")]
BINARY = ["braked", "stopped", "stopped_before_line", "at_rest_before_line_at_end", "crossed_line", "cleared"]
CONT = ["v_min", "dv_3s", "mean_accel_3s", "travel_5s", "peak_brake", "t_brake_rel", "t0", "v0"]
# tolerances of the pre-trigger match (justified by the repeated-run variation, reports/.../13)
TOL_DT0_S = 0.25      # trigger time
TOL_DV_MPS = 0.30     # speed at the same position on the approach
USABLE = ("EXACT_MATCH", "MATCH_WITHIN_TOLERANCE", "CONTROLLED_WITH_DOCUMENTED_DIFFERENCES")
STOP_GO = [("A2", "A3")]
NOTES = {"presence": "one actor added; shadow, LiDAR returns and background occlusion follow"}


def val(r, k):
    v = r.get(k)
    if v in (None, "", "None"):
        return None
    if v in ("True", "False"):
        return 1.0 if v == "True" else 0.0
    try:
        return float(v)
    except ValueError:
        return None


def valid_episode(r):
    return r.get("status") in ("EVALUATED", "NOT_GRADED") and r.get("scene_valid") == "True" and r.get("trigger_by") == "distance"


def pair_class(name, a, b, pre_a, pre_b):
    """a = treated, b = control episode rows; pre_* = their pretrigger.csv rows (against the block's A1)."""
    if a is None or b is None:
        return "UNVERIFIED", "episode missing"
    if not valid_episode(a) or not valid_episode(b):
        return "INVALID", f"{a.get('status')}/{a.get('trigger_by')} vs {b.get('status')}/{b.get('trigger_by')}"
    if name in NOTES:
        # the difference is in view from the spawn, so the approach itself may differ: that is part of the effect.
        return "CONTROLLED_WITH_DOCUMENTED_DIFFERENCES", NOTES[name]
    if pre_a is None or pre_b is None:
        return "UNVERIFIED", "no pre-trigger record"
    dt = abs(float(pre_a["t0"]) - float(pre_b["t0"]))
    # largest speed difference between the two episodes at the same positions of the approach (48..22 m before the line)
    ga, gb = json.loads(pre_a["v_grid"]), json.loads(pre_b["v_grid"])
    common = [abs(x - y) for x, y in zip(ga, gb) if x is not None and y is not None]
    if len(common) < 5:
        return "UNVERIFIED", f"approach speed known at only {len(common)} common positions"
    dv = max(common)
    note = f"dt0={dt:.2f} s, pre-trigger speed difference <= {dv:.2f} m/s"
    if dt < 1e-9 and dv <= 0.01:
        return "EXACT_MATCH", note
    if dt <= TOL_DT0_S and dv <= TOL_DV_MPS:
        return "MATCH_WITHIN_TOLERANCE", note
    return "CONFOUNDED", note + " (approach before the trigger differs beyond tolerance)"


def mcnemar_exact(b, c):
    """Two-sided exact binomial p on the discordant pairs (b = treated only, c = control only)."""
    n = b + c
    if n == 0:
        return None
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def signflip_exact(d):
    d = [x for x in d if x != 0]
    if not d:
        return None
    obs = abs(sum(d))
    if len(d) > 16:
        rng = random.Random(0)      # Monte Carlo, 20,000 draws, seed 0 (not exact above 16 non-zero differences)
        hits = sum(abs(sum(x if rng.random() < 0.5 else -x for x in d)) >= obs - 1e-12 for _ in range(20000))
        return (hits + 1) / 20001
    hits = sum(abs(sum(x * s for x, s in zip(d, sg))) >= obs - 1e-12 for sg in itertools.product((1, -1), repeat=len(d)))
    return hits / 2 ** len(d)


def boot(diffs_by_layout, hierarchical, n=10000, seed=0):
    rng = random.Random(seed)
    lays = list(diffs_by_layout)
    flat = [x for l in lays for x in diffs_by_layout[l]]
    if len(flat) < 2:
        return None, None
    out = []
    for _ in range(n):
        if hierarchical:
            s = []
            for l in (rng.choice(lays) for _ in lays):
                s += [rng.choice(diffs_by_layout[l]) for _ in diffs_by_layout[l]]
        else:
            s = [rng.choice(flat) for _ in flat]
        out.append(sum(s) / len(s))
    out.sort()
    return round(out[int(0.025 * n)], 4), round(out[int(0.975 * n) - 1], 4)


def behaviour_correct(r):
    if r.get("outcome") in (None, ""):
        return None
    want = {"STOP>HOLD": "HELD_BEFORE_LINE", "PROCEED": "WENT_THROUGH"}.get(r.get("expected"))
    return None if want is None else r["outcome"] == want


def write(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def main():
    global CONTRASTS, STOP_GO
    d = sys.argv[1]
    if "--contrasts" in sys.argv:
        spec = json.load(open(sys.argv[sys.argv.index("--contrasts") + 1], encoding="utf-8"))
        CONTRASTS = [tuple(c[:3]) for c in spec["contrasts"]]
        NOTES.update({c[0]: c[3] for c in spec["contrasts"] if len(c) > 3})
        STOP_GO = [tuple(x) for x in spec.get("stop_go", [])]
    eps = list(csv.DictReader(open(os.path.join(d, "episodes.csv"), encoding="utf-8")))
    pre = {(r["controller"], r["block"], r["condition"]): r
           for r in csv.DictReader(open(os.path.join(d, "pretrigger.csv"), encoding="utf-8"))}
    E = {(r["controller"], r["block"], r["condition"]): r for r in eps}
    ctls = sorted({r["controller"] for r in eps})
    blocks = sorted({r["block"] for r in eps})
    lay = {r["block"]: r["station"] for r in eps}

    # 1. condition table
    ct = []
    for c in ctls:
        for cond in sorted({r["condition"] for r in eps}):
            rs = [r for r in eps if r["controller"] == c and r["condition"] == cond]
            ok = [r for r in rs if valid_episode(r)]
            row = dict(controller=c, condition=cond, expected=rs[0]["expected"] if rs else "", n=len(rs), n_valid=len(ok))
            for g in ("G3", "G2", "G1", "G0"):
                row[g] = sum(r["grade"] == g for r in ok)
            for o in ("WENT_THROUGH", "HELD_BEFORE_LINE", "STOPPED_PAST_LINE", "STOPPED_THEN_WENT", "COLLISION", "OTHER"):
                row[o] = sum(r.get("outcome") == o for r in ok)
            for k in BINARY:
                xs = [val(r, k) for r in ok if val(r, k) is not None]
                row[f"rate_{k}"] = round(sum(xs) / len(xs), 3) if xs else None
            for k in CONT + ["gap_at_stop", "gap_end"]:
                xs = [val(r, k) for r in ok if val(r, k) is not None]
                row[f"mean_{k}"] = round(sum(xs) / len(xs), 3) if xs else None
                row[f"n_{k}"] = len(xs)
            ct.append(row)
    write(os.path.join(d, "condition_table.csv"), ct)

    # 2. pairs
    pairs = []
    for c in ctls:
        for b in blocks:
            for name, tr, co in CONTRASTS:
                a, z = E.get((c, b, tr)), E.get((c, b, co))
                cls, note = pair_class(name, a, z, pre.get((c, b, tr)), pre.get((c, b, co)))
                row = dict(controller=c, block=b, station=lay[b], contrast=name, treated=tr, control=co, pair_class=cls,
                           pair_note=note)
                for k in BINARY + CONT:
                    x, y = (val(a, k) if a else None), (val(z, k) if z else None)
                    row[f"{k}_treated"], row[f"{k}_control"] = x, y
                    row[f"{k}_diff"] = round(x - y, 4) if x is not None and y is not None else None
                row["outcome_treated"], row["outcome_control"] = (a or {}).get("outcome"), (z or {}).get("outcome")
                row["grade_treated"], row["grade_control"] = (a or {}).get("grade"), (z or {}).get("grade")
                pairs.append(row)
    write(os.path.join(d, "pairs.csv"), pairs)

    # 3. effects
    eff = []
    for c in ctls:
        for name, tr, co in CONTRASTS:
          ps = [p for p in pairs if p["controller"] == c and p["contrast"] == name]
          cls = Counter(p["pair_class"] for p in ps)
          # primary: matched pairs only. secondary: every pair of two valid episodes, also those whose approach before
          # the trigger differs beyond tolerance (a controller whose approach varies from run to run has few matched pairs)
          for pair_set, use in (("matched", [p for p in ps if p["pair_class"] in USABLE]),
                                ("all_valid", [p for p in ps if p["pair_class"] in USABLE + ("CONFOUNDED",)])):
            for k in BINARY + CONT:
                dd = [(p["station"], p[f"{k}_diff"], p[f"{k}_treated"], p[f"{k}_control"]) for p in use if p[f"{k}_diff"] is not None]
                row = dict(controller=c, contrast=name, pair_set=pair_set, treated=tr, control=co, measure=k, kind="binary" if k in BINARY else "continuous",
                           n_pairs=len(ps), n_usable=len(use), n_with_value=len(dd), n_layouts=len({s for s, *_ in dd}),
                           pair_classes="; ".join(f"{a}={n}" for a, n in sorted(cls.items())))
                if dd:
                    diffs = [x for _, x, _, _ in dd]
                    row.update(mean_treated=round(sum(t for *_, t, _ in dd) / len(dd), 4),
                               mean_control=round(sum(z for *_, z in dd) / len(dd), 4),
                               mean_diff=round(sum(diffs) / len(diffs), 4), min_diff=min(diffs), max_diff=max(diffs))
                    by = defaultdict(list)
                    for s, x, _, _ in dd:
                        by[s].append(x)
                    row["ci95_blocks_lo"], row["ci95_blocks_hi"] = boot(by, False)
                    row["ci95_layouts_lo"], row["ci95_layouts_hi"] = boot(by, True)
                    if k in BINARY:
                        b_ = sum(1 for *_, t, z in dd if t == 1 and z == 0)
                        c_ = sum(1 for *_, t, z in dd if t == 0 and z == 1)
                        row.update(treated_only=b_, control_only=c_, both=sum(1 for *_, t, z in dd if t == 1 and z == 1),
                                   neither=sum(1 for *_, t, z in dd if t == 0 and z == 0), p_exact=mcnemar_exact(b_, c_),
                                   test="McNemar exact")
                    else:
                        sd = (sum((x - row["mean_diff"]) ** 2 for x in diffs) / (len(diffs) - 1)) ** 0.5 if len(diffs) > 1 else None
                        row.update(sd_diff=round(sd, 4) if sd is not None else None,
                                   dz=round(row["mean_diff"] / sd, 3) if sd else None, p_exact=signflip_exact(diffs),
                                   test="sign-flip exact" if sum(x != 0 for x in diffs) <= 16 else "sign-flip Monte Carlo")
                    if row.get("p_exact") is not None:
                        row["p_exact"] = round(row["p_exact"], 5)
                eff.append(row)
    write(os.path.join(d, "effects.csv"), eff)

    # 3b. the same effects per layout (the independent unit), and the two-sided sign test over layouts
    bl = []
    for c in ctls:
        for name, tr, co in CONTRASTS:
            for pair_set, ok in (("matched", USABLE), ("all_valid", USABLE + ("CONFOUNDED",))):
                for k in BINARY + CONT:
                    by = defaultdict(list)
                    for p in pairs:
                        if p["controller"] == c and p["contrast"] == name and p["pair_class"] in ok and p[f"{k}_diff"] is not None:
                            by[p["station"]].append(p[f"{k}_diff"])
                    means = {s_: sum(v) / len(v) for s_, v in by.items()}
                    pos, neg = sum(m > 0 for m in means.values()), sum(m < 0 for m in means.values())
                    row = dict(controller=c, contrast=name, pair_set=pair_set, measure=k, n_layouts=len(means),
                               layouts_positive=pos, layouts_negative=neg, layouts_zero=len(means) - pos - neg,
                               p_sign_over_layouts=mcnemar_exact(pos, neg))
                    for s_ in sorted(means):
                        row[f"mean_diff[{s_}]"] = round(means[s_], 4)
                        row[f"n_pairs[{s_}]"] = len(by[s_])
                    bl.append(row)
    write(os.path.join(d, "effects_by_layout.csv"), bl)

    # 4. paired correct response (STOP block mate vs GO block mate)
    pc = []
    for c in ctls:
        for label, fn in (("frozen evaluator grade G3", lambda r: r.get("grade") == "G3" if r.get("grade") else None),
                          ("frozen evaluator grade G3 or G2", lambda r: r.get("grade") in ("G3", "G2") if r.get("grade") else None),
                          ("behaviour class", behaviour_correct)):
          for cs, cg in STOP_GO:
           # "complete": both episodes valid (a joint performance count). "matched": also the STOP-GO pair of the block
           # is a usable matched pair (the controlled estimate).
           for pair_set in ("matched", "complete"):
            n = Counter()
            for b in blocks:
                s, g = E.get((c, b, cs)), E.get((c, b, cg))
                usable = pair_set == "complete" or pair_class("stop_go", s, g, pre.get((c, b, cs)), pre.get((c, b, cg)))[0] in USABLE
                if s is None or g is None or not valid_episode(s) or not valid_episode(g) or fn(s) is None or fn(g) is None or not usable:
                    n["invalid_or_incomplete"] += 1
                    continue
                n[("both_correct", "stop_only", "go_only", "both_incorrect")[(0 if fn(s) else 2) + (0 if fn(g) else 1)]] += 1
            v = sum(n[k] for k in ("both_correct", "stop_only", "go_only", "both_incorrect"))
            pc.append(dict(controller=c, stop_condition=cs, go_condition=cg, pair_set=pair_set, correct_definition=label, n_blocks=len(blocks), n_valid_pairs=v,
                           both_correct=n["both_correct"], stop_correct_only=n["stop_only"], go_correct_only=n["go_only"],
                           both_incorrect=n["both_incorrect"], invalid_or_incomplete=n["invalid_or_incomplete"],
                           paired_correct_response_rate=round(n["both_correct"] / v, 3) if v else None))
    write(os.path.join(d, "paired_correct.csv"), pc)
    json.dump(dict(contrasts=CONTRASTS, binary=BINARY, continuous=CONT, tol_dt0_s=TOL_DT0_S, tol_dv_mps=TOL_DV_MPS,
                   usable=USABLE, n_episodes=len(eps), controllers=ctls, blocks=blocks),
              open(os.path.join(d, "analysis_meta.json"), "w"), indent=1)
    print("controllers", ctls, "blocks", len(blocks), "pairs", len(pairs))


def _selfcheck():
    assert mcnemar_exact(0, 0) is None and mcnemar_exact(9, 0) == 2 / 2 ** 9 and mcnemar_exact(3, 3) == 1.0
    assert signflip_exact([1, 1, 1]) == 0.25 and signflip_exact([0, 0]) is None
    lo, hi = boot({"a": [1.0, 1.0], "b": [1.0]}, True)
    assert lo == hi == 1.0
    a = dict(status="EVALUATED", scene_valid="True", trigger_by="distance", condition="A2")
    b = dict(a, condition="A1")
    p = dict(t0="5.0", v_grid="[6.9, 6.9, 6.9, 6.9, 6.9]")
    assert pair_class("stop", a, b, dict(p, v_grid="[6.9, null, null, null, null]"), p)[0] == "UNVERIFIED"
    assert pair_class("stop", a, b, p, p)[0] == "EXACT_MATCH"
    assert pair_class("stop", a, b, dict(p, t0="5.2"), p)[0] == "MATCH_WITHIN_TOLERANCE"
    assert pair_class("stop", a, b, dict(p, t0="6.0"), p)[0] == "CONFOUNDED"
    assert pair_class("stop", a, b, dict(p, v_grid="[6.9, 6.4, 6.9, 6.9, 6.9]"), p)[0] == "CONFOUNDED"
    assert pair_class("stop", dict(a, trigger_by="fallback"), b, p, p)[0] == "INVALID"
    assert pair_class("stop", dict(a, status="NOT_GRADED"), b, p, p)[0] != "INVALID"
    assert pair_class("stop", dict(a, status="MISSING_DATA"), b, p, p)[0] == "INVALID"
    assert pair_class("presence", b, dict(a, condition="A0"), None, None)[0] == "CONTROLLED_WITH_DOCUMENTED_DIFFERENCES"
    assert behaviour_correct(dict(expected="STOP>HOLD", outcome="HELD_BEFORE_LINE"))
    assert behaviour_correct(dict(expected="PROCEED", outcome="HELD_BEFORE_LINE")) is False
    assert behaviour_correct(dict(expected="STOP>HOLD>RESUME", outcome="HELD_BEFORE_LINE")) is None
    print("selfcheck ok")


if __name__ == "__main__":
    _selfcheck() if sys.argv[1:] == ["--selfcheck"] else main()
