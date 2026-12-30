"""Compare reruns of expanded scenes (newer runner) with their original runner-v3.0 episodes.

    python scripts/scenegen_runner_compat.py <out_dir> <label>=<new_root>[,<new_root>...] ... -- <old_root> [<old_root> ...]

Per scene and controller: grade, stop distance, trigger time, directive event times, ego trajectory difference over
matched simulation times, director displacement, observation status of the new run, decoration moves.
Writes <out_dir>/<label>_episodes.csv and merges the labels' results into summary.json.
"""
from __future__ import annotations

import collections
import csv
import glob
import json
import math
import os
import sys


def evals(roots):
    out = {}
    for r in roots:
        p = os.path.join(r, "eval.csv")
        if os.path.exists(p):
            for row in csv.DictReader(open(p, encoding="utf-8")):
                out[(row["scenario_id"], row["controller"])] = (row, r)
    return out


def directive_times(ep):
    try:
        ev = json.load(open(os.path.join(ep, "events.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return [], [], None
    d = [(e["payload"].get("gesture"), round(float(e["payload"]["onset_t"]), 2)) for e in ev if e["name"] == "gs_directive_event"]
    mv = [m["actor"] for e in ev if e["name"] == "gen_decoration_clearance" for m in e["payload"]["moved"]]
    ov = next((e["payload"].get("status") for e in ev if e["name"] == "observation_validity"), None)
    return d, mv, ov


def ego_track(ep):
    out = {}
    try:
        for line in open(os.path.join(ep, "scene_trace.jsonl"), encoding="utf-8"):
            r = json.loads(line)
            e = next((a for a in r["actors"] if a["role"] == "ego"), None)
            if e is not None:
                out[round(r["sim_time"], 2)] = (e["x"], e["y"])
    except Exception:  # noqa: BLE001
        pass
    return out


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main():
    i = sys.argv.index("--")
    out_dir, specs, old_roots = sys.argv[1], sys.argv[2:i], sys.argv[i + 1:]
    os.makedirs(out_dir, exist_ok=True)
    old = evals(old_roots)
    summary = {}
    for spec in specs:
        label, roots = spec.split("=", 1)
        new = evals(roots.split(","))
        rows = []
        for key, (nr, nroot) in sorted(new.items()):
            if key not in old:
                continue
            orow, oroot = old[key]
            sid, ctl = key
            nep, oep = os.path.join(nroot, ctl, f"gen_{sid}"), os.path.join(oroot, ctl, f"gen_{sid}")
            nd, mv, ov = directive_times(nep)
            od, _, _ = directive_times(oep)
            nt, ot = ego_track(nep), ego_track(oep)
            common = sorted(set(nt) & set(ot))
            dev = [math.hypot(nt[t][0] - ot[t][0], nt[t][1] - ot[t][1]) for t in common]
            dn, do = num(nr.get("ext_stop_d_stop_m")), num(orow.get("ext_stop_d_stop_m"))
            dt_ev = [abs(a[1] - b[1]) for a, b in zip(nd, od)] if [g for g, _ in nd] == [g for g, _ in od] else None
            rows.append(dict(scenario_id=sid, controller=ctl, grade_v30=orow["ext_final_grade"], grade_new=nr["ext_final_grade"],
                             same_grade=orow["ext_final_grade"] == nr["ext_final_grade"],
                             d_stop_v30=do, d_stop_new=dn, d_stop_diff=None if dn is None or do is None else round(dn - do, 3),
                             trigger_t_v30=num(orow.get("trigger_t")), trigger_t_new=num(nr.get("trigger_t")),
                             directive_sequence_same=dt_ev is not None, max_directive_time_diff_s=max(dt_ev) if dt_ev else (0.0 if dt_ev == [] else None),
                             ego_max_dev_m=round(max(dev), 3) if dev else None, ego_ticks_compared=len(common),
                             observation_new=ov, decoration_moved=";".join(mv)))
        if not rows:
            continue
        with open(os.path.join(out_dir, f"{label}_episodes.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        dd = [abs(r["d_stop_diff"]) for r in rows if r["d_stop_diff"] is not None]
        ed = [r["ego_max_dev_m"] for r in rows if r["ego_max_dev_m"] is not None]
        tdiff = [r["max_directive_time_diff_s"] for r in rows if r["max_directive_time_diff_s"] is not None]
        summary[label] = dict(
            episodes=len(rows), same_grade=sum(r["same_grade"] for r in rows),
            grade_changes=[(r["scenario_id"], r["controller"], r["grade_v30"], r["grade_new"]) for r in rows if not r["same_grade"]],
            directive_sequence_same=sum(r["directive_sequence_same"] for r in rows),
            max_directive_time_diff_s=max(tdiff) if tdiff else None,
            d_stop_abs_diff_max=max(dd) if dd else None, d_stop_abs_diff_median=sorted(dd)[len(dd) // 2] if dd else None,
            ego_max_dev_m_max=max(ed) if ed else None, ego_max_dev_m_median=sorted(ed)[len(ed) // 2] if ed else None,
            observation_new=dict(collections.Counter(str(r["observation_new"]) for r in rows)),
            decoration_moved=sum(bool(r["decoration_moved"]) for r in rows))
    sp = os.path.join(out_dir, "summary.json")
    merged = json.load(open(sp)) if os.path.exists(sp) else {}   # keep the other labels' summaries
    merged.update(summary)
    json.dump(merged, open(sp, "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
