"""Run-to-run variability of the unmodified systems: stage-2 re-runs of condition A vs the frozen stage-1 E3 A
episodes (same system, scenario, seed). Measures how much a closed-loop outcome changes with no intervention at all,
which bounds what any between-condition difference in E4 can mean.

    python c2_stage2/e3p/arep_vs_e3.py   -> c2_stage2/e3p/results/S2_AREP_VS_E3.csv (+ summary on stdout)
"""
import csv
import statistics as st
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
key = lambda r: (r["system"], r["scenario"], r["seed"])  # noqa: E731
e3 = {key(r): r for r in csv.DictReader(open(WS / "c2/e3/results/E3_EPISODES.csv", encoding="utf-8"))
      if r["condition"] == "A"}
s2 = list(csv.DictReader(open(WS / "c2_stage2/e3p/results/S2_AREP_EPISODES.csv", encoding="utf-8")))
CAT = ["strict_verdict", "collision", "invalid_episode", "stop_events_ge_1s"]
NUM = ["max_speed_kmh", "final_speed_kmh", "min_speed_after_cruise_kmh", "first_stop_s", "held_stop_s"]


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


rows = []
for r in s2:
    o = e3.get(key(r))
    if o is None:
        continue
    row = dict(system=r["system"], scenario=r["scenario"], seed=r["seed"])
    for c in CAT:
        row[f"{c}_e3"], row[f"{c}_rerun"], row[f"{c}_same"] = o[c], r[c], o[c] == r[c]
    for c in NUM:
        a, b = f(o[c]), f(r[c])
        row[f"{c}_e3"], row[f"{c}_rerun"] = o[c], r[c]
        row[f"{c}_absdiff"] = round(abs(a - b), 3) if a is not None and b is not None else ("both_none" if a is
                                                                                              None and b is None else "one_none")
    rows.append(row)
out = WS / "c2_stage2/e3p/results/S2_AREP_VS_E3.csv"
with open(out, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print(len(rows), "paired episodes ->", out)
for c in CAT:
    print(f"{c}: same {sum(r[c + '_same'] for r in rows)}/{len(rows)}")
for c in NUM:
    d = [r[c + "_absdiff"] for r in rows if isinstance(r[c + "_absdiff"], float)]
    one = sum(r[c + "_absdiff"] == "one_none" for r in rows)
    print(f"{c}: n={len(d)} median |diff| {st.median(d) if d else None} max {max(d) if d else None}; defined in only one run: {one}")
for r in rows:
    if not r["strict_verdict_same"] or not r["collision_same"] or r["stop_events_ge_1s_same"] is False:
        print("  differs:", r["system"], r["scenario"], "s" + r["seed"], "verdict", r["strict_verdict_e3"], "->",
              r["strict_verdict_rerun"], "| collision", r["collision_e3"], "->", r["collision_rerun"], "| stops",
              r["stop_events_ge_1s_e3"], "->", r["stop_events_ge_1s_rerun"])
