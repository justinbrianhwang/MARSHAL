"""Derived tables for the actor audit, from agent_flags.csv / agent_episodes.csv (scripts/icml_agent_audit.py).

Output (reports/marshal_icml_benchmark/_work/agents/):
  agent_overlap_pairs.csv   box overlaps per (group, category pair, at spawn / later)
  agent_top_examples.csv    the three largest examples per (group, category, flag, intent)
"""
import csv
import heapq
import os
from collections import defaultdict

OUT = "reports/marshal_icml_benchmark/_work/agents"

if __name__ == "__main__":
    pairs = defaultdict(lambda: [0, set(), set(), 0.0, "", 0])
    top = defaultdict(list)
    n = 0
    for r in csv.DictReader(open(os.path.join(OUT, "agent_flags.csv"), encoding="utf-8")):
        n += 1
        ep = f'{r["run_set"]}/{r["controller"]}/{r["episode"]}'
        m = float(r["magnitude"] or 0.0)
        if r["flag"] == "box_overlap_actor_actor":
            oa, oc = r["other"].split(":")[:2]
            if (r["category"], r["actor"]) > (oc, oa):       # each pair is written twice; keep one
                continue
            v = pairs[(r["group"], r["category"], oc, "at_spawn" if r["t_first"] == "0.05" else "later")]
            v[0] += 1
            v[1].add(ep)
            v[2].add(r["episode"])
            v[5] = max(v[5], int(r["n_ticks"]))
            if m > v[3]:
                v[3], v[4] = m, f'{ep}@{r["t_first"]}s'
        k = (r["group"], r["category"], r["flag"], r["intent"])
        item = (m, n, ep, r["t_first"], r["entity"], r["other"])
        (heapq.heappush if len(top[k]) < 3 else heapq.heappushpop)(top[k], item)
    with open(os.path.join(OUT, "agent_overlap_pairs.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "category_a", "category_b", "when", "pairs", "episodes", "scenes", "max_penetration_m", "max_example",
                    "max_ticks"])
        for k, v in sorted(pairs.items(), key=lambda x: (x[0][0], -len(x[1][1]))):
            w.writerow(list(k) + [v[0], len(v[1]), len(v[2]), v[3], v[4], v[5]])
    with open(os.path.join(OUT, "agent_top_examples.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "category", "flag", "intent", "rank", "episode", "t_first_s", "magnitude", "entity", "other"])
        for k in sorted(top):
            for i, (m, _, ep, t, ent, other) in enumerate(sorted(top[k], reverse=True)):
                w.writerow(list(k) + [i + 1, ep, t, m, ent, other])
    print("rows", n)
