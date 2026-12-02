"""P1 run (P1_RUN_PLAN.md) closed-loop outcome 3: A vs D4 per system and seed, gs_absent.
    python c2_stage4/p1/p1_absent_behaviour.py -> c2_stage4/p1/P1_ABSENT_BEHAVIOUR.csv"""
import csv
import json
from pathlib import Path

S4 = Path(__file__).resolve().parents[1]
rows = []
for arm, cond in (("A", "A"), ("D4", "C")):
    for ep in sorted((S4 / "e4/p1_absent" / arm).glob("s4_*")):
        T = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
        post = [x for x in T if x["sim_time"] >= 5.0]
        # stop of >= 1 s below 1 km/h after 5 s
        stopped, run = False, 0
        for x in post:
            run = run + 1 if x["ego_speed_kmh"] < 1.0 else 0
            stopped |= run >= 20
        jt = next((x["sim_time"] for x in T if x.get("in_junction")), None)
        sysn, seed = ep.name.split("_")[2], int(ep.name.rsplit("_s", 1)[1])
        rows.append(dict(arm=arm, system=sysn, seed=seed, min_speed_after_5s_kmh=round(min(x["ego_speed_kmh"] for x in post), 2),
                         stopped_ge_1s=stopped, junction_entry_t=jt, collisions=max(x.get("collision_count") or 0 for x in T)))
with open(S4 / "p1/P1_ABSENT_BEHAVIOUR.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
for r in sorted(rows, key=lambda r: (r["system"], r["seed"], r["arm"])):
    print(r)
