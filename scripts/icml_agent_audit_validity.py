"""Episode-level validity fields for the actor audit (no simulator): render checks, observation status, collisions.

Input : reports/marshal_icml_benchmark/_work/agents/trace_index.csv
Output: reports/marshal_icml_benchmark/_work/agents/agent_validity.csv (one row per episode)

For an episode with collisions, strict_telemetry.json (metadata.collisions, simulation time and whether the other actor
belongs to the scene) and its telemetry rows (stop-line distance) give when and where each contact happened.
"""
import csv
import json
import os
from multiprocessing import Pool

OUT = "reports/marshal_icml_benchmark/_work/agents"
COLS = ["run_set", "controller", "episode", "scene_valid", "setup_errors", "gestures_shown", "render_performed", "render_passed",
        "render_skipped_off_screen", "observation_status", "compliance_passed", "compliance_reason", "strict_verdict",
        "strict_collision_count", "collisions", "collisions_scene_actor", "collisions_non_scene", "first_collision_t",
        "first_non_scene_collision_t", "duration_s", "stopline_front_m_at_first_non_scene", "non_scene_types"]


def one(r):
    p = r["path"]
    o = dict(run_set=r["run_set"], controller=r["controller"], episode=r["episode"])
    try:
        res = json.load(open(os.path.join(p, "result.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return o
    inner = res.get("result") if isinstance(res.get("result"), dict) else res
    row = res.get("row") or {}
    om = inner.get("officer_metadata") or {}
    o.update(scene_valid=row.get("scene_valid", ""), setup_errors=len(inner.get("setup_errors") or []),
             render_performed=om.get("gesture_render_checks_performed", ""), render_passed=om.get("gesture_render_checks_passed", ""),
             render_skipped_off_screen=om.get("gesture_render_checks_skipped_off_screen", ""),
             observation_status=(inner.get("observation_validity") or {}).get("status", ""))
    v = (inner.get("compliance") or {}).get("verdict") or {}
    o.update(compliance_passed=v.get("passed", ""), compliance_reason=str(v.get("reason", ""))[:80])
    ss = inner.get("strict_scoring") or {}
    o.update(strict_verdict=ss.get("verdict", ""), strict_collision_count=ss.get("collision_count", ""))
    try:
        ev = json.load(open(os.path.join(p, "events.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        ev = []
    o["gestures_shown"] = sum(1 for e in ev if e.get("name") == "directive_gesture_changed"
                              and (e.get("payload") or {}).get("after") not in (None, "IDLE"))
    if any(e.get("name") == "collision" for e in ev):
        try:
            tj = json.load(open(os.path.join(p, "strict_telemetry.json"), encoding="utf-8"))
            cs = (tj.get("metadata") or {}).get("collisions") or []
            tel = tj.get("telemetry") or []
            ns = [c for c in cs if not c.get("other_is_scene_actor")]
            o.update(collisions=len(cs), collisions_scene_actor=len(cs) - len(ns), collisions_non_scene=len(ns),
                     first_collision_t=min((c["sim_time"] for c in cs), default=""),
                     first_non_scene_collision_t=min((c["sim_time"] for c in ns), default=""),
                     duration_s=tel[-1].get("sim_time", "") if tel else "",
                     non_scene_types="|".join(sorted({str(c.get("other_type_id")) for c in ns}))[:80])
            if ns and tel:
                t0 = min(c["sim_time"] for c in ns)
                near = min(tel, key=lambda x: abs((x.get("sim_time") or 0) - t0))
                o["stopline_front_m_at_first_non_scene"] = near.get("stopline_front_m", "")
        except Exception:  # noqa: BLE001
            pass
    return o


if __name__ == "__main__":
    rows = list(csv.DictReader(open(os.path.join(OUT, "trace_index.csv"), encoding="utf-8")))
    with open(os.path.join(OUT, "agent_validity.csv"), "w", newline="", encoding="utf-8") as f, Pool(8) as pool:
        w = csv.DictWriter(f, COLS, extrasaction="ignore")
        w.writeheader()
        for o in pool.imap_unordered(one, rows, chunksize=16):
            w.writerow(o)
    print("done", len(rows))
