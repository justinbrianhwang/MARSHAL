"""Offline observation and event audit of executed generated-scene episodes (reads the saved logs only).

    python scripts/scenegen_observation_audit.py <out_dir> <run_root> [<run_root> ...] [--reference oracle]

Per episode and per gesture window it reconstructs, from scene_trace.jsonl at 20 Hz:
  expected visibility window (requested pose seen from the actual camera), actual visibility window (actual pose),
  expected / executed / passed / failed render checks, actor pose, displacement, distance, projected pixel height,
  field-of-view inclusion, occlusion (vehicle boxes on the sight line; declared occluders marked as intended),
and the observation status of marshal_bench.scenegen.observation. The reference controller's run of the same scene
decides whether an unobserved window is the scene's fault or the controller's.

Per-tick render-check results are not logged by the runner, only episode totals; per-window executed counts are
therefore taken from the reconstruction when it agrees with the recorded totals, and the window is UNVERIFIED when it
does not. Camera pitch and the vertical field of view are not reconstructed (horizontal test only). No frame is read.

Event audit per episode: every scene command fired, 'after' order respected, the person's traced gesture matches each
shown command, and the expected phases appear in the directive events.

Writes windows.csv, episodes.csv, events.csv, summary.json.
"""
from __future__ import annotations

import collections
import csv
import glob
import json
import math
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from marshal_bench.scenegen import observation as ob  # noqa: E402

CAM_FWD = 1.4
VERIFY_DELAY_S = 0.10


def load_events(ep):
    ev = json.load(open(os.path.join(ep, "events.json"), encoding="utf-8"))
    return ev if isinstance(ev, list) else ev["events"]


def audit_episode(ep):
    res = json.load(open(os.path.join(ep, "result.json"), encoding="utf-8"))
    sc, row, r = res["scene"], res["row"], res["result"]
    meta = r.get("officer_metadata") or {}
    ev = load_events(ep)
    occl_ids = {o["actor"] for o in sc.get("occlusion") or []} | {
        e["id"] for e in sc.get("entities") or [] if e.get("role") in ("occluder", "pre_command_occluder")}
    actor_id_of = {}
    for e in ev:
        if e["name"] == "gen_actor_event" and e["payload"].get("actor_id") is not None:
            actor_id_of[e["payload"]["actor"]] = e["payload"]["actor_id"]
    intended_ids = {actor_id_of[a] for a in occl_ids if a in actor_id_of}
    # ego contacts with actor ids (collision identity records of the strict telemetry); a collision whose other actor
    # is unknown makes contact attribution unknown
    try:
        cols = (json.load(open(os.path.join(ep, "strict_telemetry.json"), encoding="utf-8")).get("metadata") or {}).get(
            "collisions") or []
    except Exception:  # noqa: BLE001
        cols = None
    contact_ids = {c.get("other_actor_id") for c in cols or [] if c.get("other_actor_id") is not None}
    contact_t = {}
    for c in cols or []:
        if c.get("other_actor_id") is not None and c.get("sim_time") is not None:
            contact_t[c["other_actor_id"]] = min(contact_t.get(c["other_actor_id"], c["sim_time"]), c["sim_time"])
    contact_unknown = cols is None or any(c.get("other_actor_id") is None for c in cols) or (
        not cols and any(e["name"] == "collision" for e in ev))

    samples = collections.defaultdict(list)   # director id -> [Sample]
    onset, prev_g, first_xy, roles = {}, {}, {}, {}
    with open(os.path.join(ep, "scene_trace.jsonl"), encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            t = rec["sim_time"]
            ego = next(a for a in rec["actors"] if a["role"] == "ego")
            yaw = math.radians(ego["yaw"])
            cam = (ego["x"] + CAM_FWD * math.cos(yaw), ego["y"] + CAM_FWD * math.sin(yaw), ego["yaw"])
            boxes = [(f"{a['type_id'].split('.')[-1]}#{a['id']}", a["id"] in intended_ids,
                      ob.box(a["x"], a["y"], a["yaw"], *a["bb_extent"][:2], *(a.get("bb_offset") or (0, 0))[:2]))
                     for a in rec["actors"] if a["role"] != "ego" and a.get("alive", True)
                     and a.get("type_id", "").startswith("vehicle")]
            for d in rec.get("directors") or []:
                if d.get("null_officer") or not d.get("present") or d.get("id") is None:
                    continue
                k = d["id"]; roles[k] = d.get("role")
                g = d.get("gesture_id") or "IDLE"
                if g != prev_g.get(k):
                    onset[k] = t; prev_g[k] = g
                alive = d.get("alive", True) and d.get("x") is not None
                if alive and k not in first_xy:
                    first_xy[k] = (d["x"], d["y"])
                armed = g != "IDLE" and t >= onset[k] + VERIFY_DELAY_S - 1e-9
                samples[k].append(ob.Sample(t=t, gesture=g, armed=armed, cam=cam,
                                            actor=(d["x"], d["y"], d["yaw"]) if alive else None,
                                            requested=first_xy.get(k, (d.get("x"), d.get("y"))), boxes=boxes))
    wins = []
    for k, ss in samples.items():
        # the runner's check slots: one per period on in-view armed ticks; the period restarts at every new gesture
        # (TrafficOfficer.set_gesture resets it)
        slots = set()
        for w in ob.windows(ss):
            last = None
            for s in w:
                if s.armed and s.actor is not None and ob.project(s.cam, s.actor[:2])[2]:
                    if last is None or s.t - last >= ob.VERIFY_PERIOD_S - 1e-9:
                        slots.add(s.t); last = s.t
        for w in ob.windows(ss):
            for s in w:
                s.check = "pass" if s.t in slots else None
            m = ob.measure(w, ego_contact=k in contact_ids, ego_contact_t=contact_t.get(k))
            m.update(actor_id=k, role=roles.get(k), gesture=w[0].gesture, first_x=round(first_xy[k][0], 2) if k in first_xy else None,
                     first_y=round(first_xy[k][1], 2) if k in first_xy else None,
                     first_yaw=next((round(s.actor[2], 1) for s in ss if s.actor), None),
                     ego_contact=k in contact_ids, contact_unknown=contact_unknown)
            wins.append(m)
    # reconcile reconstructed slots with the recorded totals. The officer metadata covers the primary person only;
    # a second person's windows have no recorded total and stay unconfirmed.
    rec_perf = meta.get("gesture_render_checks_performed", 0)
    rec_pass = meta.get("gesture_render_checks_passed", 0)
    prim = meta.get("actor_id")
    pw = [w for w in wins if prim is None or w["actor_id"] == prim]
    recon = sum(w["executed_checks"] for w in pw)
    # A slot can fall on the other side of the runner's tick at a window start or at the episode end, so the totals
    # may differ by at most one per window. A recorded total of zero is never reconciled with reconstructed checks.
    consistent = (rec_perf == 0 and recon == 0) or (rec_perf > 0 and abs(recon - rec_perf) <= len(pw))
    for w in wins:
        w["executed_checks_source"] = "reconstructed per window; episode total recorded"
        if w not in pw:
            w["executed_checks"] = w["passed_checks"] = None
            w["checks_consistent"] = None
            continue
        if rec_perf == 0:
            w["executed_checks"] = w["passed_checks"] = 0     # nothing executed: no synthetic pass
        elif not consistent:
            w["executed_checks"] = w["passed_checks"] = None
        if rec_pass < rec_perf:
            # failures are recorded per episode only: a single window carries them, otherwise attribution is unknown
            w["failed_checks"] = (rec_perf - rec_pass) if len(pw) == 1 else None
            w["failed_checks_episode"] = rec_perf - rec_pass
        w["checks_consistent"] = consistent
    ep_info = dict(set=ep.replace("\\", "/").split("/")[-3], controller=row["controller"],
                   scenario_id=row["scenario_id"], recorded_checks=rec_perf, recorded_passed=rec_pass,
                   reconstructed_checks=recon, checks_consistent=consistent, windows=len(wins),
                   persons=len(samples), motif_set="+".join(map(str, sc.get("motif_set") or [])))
    return ep_info, wins, audit_events(sc, ev, samples)


def audit_events(sc, ev, samples):
    cmds = {c["id"]: c for c in sc.get("commands") or []}
    persons = {e["id"] for e in sc.get("entities") or [] if e.get("kind") == "authority_person"}
    fired = {e["payload"]["id"]: e["payload"] for e in ev if e["name"] == "gen_command_event"}
    phases = [e["payload"].get("phase") for e in ev if e["name"] == "gs_directive_event"]
    missing = sorted(set(cmds) - set(fired))
    order_err = []
    for cid, c in cmds.items():
        ref = c.get("after")
        if ref and cid in fired and ref in fired and fired[cid]["sim_time"] + 1e-6 < fired[ref]["sim_time"]:
            order_err.append(f"{cid}<{ref}")
    gesture_mismatch = []
    for cid, p in fired.items():
        if not p.get("shown") or p.get("giver") not in persons:
            continue
        # the traced director of this giver: with one person director it is that director; otherwise unattributable
        if len(samples) != 1:
            gesture_mismatch.append(f"{cid}:unattributed")
            continue
        tr = next(iter(samples.values()))
        after = [s for s in tr if s.t >= p["sim_time"] + 0.1]
        if after and after[0].gesture != p["gesture"]:
            gesture_mismatch.append(f"{cid}:{p['gesture']}->{after[0].gesture}")
    expected = [p["action"] for p in (sc.get("expected") or {}).get("phases") or []]
    need = [x for x in expected if x in ("STOP", "RESUME", "PROCEED", "DETOUR", "SLOW")]
    phase_missing = [x for x in need if x not in phases]
    return dict(commands=len(cmds), fired=len(fired), missing="|".join(missing), order_errors="|".join(order_err),
                gesture_mismatch="|".join(gesture_mismatch), expected="|".join(expected),
                directive_phases="|".join(p for p in phases if p), phase_missing="|".join(phase_missing))


def main():
    args = sys.argv[1:]
    ref_ctl = "oracle"
    if "--reference" in args:
        i = args.index("--reference"); ref_ctl = args[i + 1]; del args[i:i + 2]
    out, roots = args[0], args[1:]
    os.makedirs(out, exist_ok=True)
    eps = sorted(p for R in roots for p in glob.glob(os.path.join(R, "oracle*", "gen_*")) if os.path.exists(os.path.join(p, "result.json")))
    with Pool(8) as pool:
        res = pool.map(audit_episode, eps, chunksize=16)
    # reference observability per (scene, director role, gesture, occurrence of that gesture)
    def wkeys(wins):
        n, out = collections.Counter(), []
        for w in wins:
            k = (w.get("role"), w.get("gesture"))
            out.append(k + (n[k],)); n[k] += 1
        return out
    ref_obs = {}
    for info, wins, _ in res:
        if info["controller"] == ref_ctl:
            for k, w in zip(wkeys(wins), wins):
                ref_obs[(info["scenario_id"],) + k] = w["legible_ticks"] > 0
    wrows, erows, vrows = [], [], []
    for info, wins, evr in res:
        sts = []
        for i, (k, w) in enumerate(zip(wkeys(wins), wins)):
            ref = False if info["controller"] == ref_ctl else ref_obs.get((info["scenario_id"],) + k)
            st = ob.classify(w, ego_contact=w["ego_contact"], reference_observable=ref)
            if st == ob.VALID and (w["checks_consistent"] is not True or not w["executed_checks"]):
                st = ob.UNVERIFIED
            if w.get("contact_unknown") and st in ob.INVALID:
                st = ob.UNVERIFIED        # cannot tell a scene fault from a model-caused one
            w["status"] = st; sts.append(st)
            wrows.append(dict(info, window=i, **{k: (json.dumps(v) if isinstance(v, (list, tuple)) else v) for k, v in w.items()}))
        info["status"] = ob.episode_status(sts)
        info["scene_invalid_by_observation"] = info["status"] in ob.INVALID
        erows.append(dict(info, **evr))
    for name, rows in (("windows.csv", wrows), ("episodes.csv", erows)):
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)
    summ = dict(episodes=len(erows), windows=len(wrows),
                reconciliation_difference=collections.Counter(r["reconstructed_checks"] - r["recorded_checks"] for r in erows),
                episode_status=collections.Counter(r["status"] for r in erows),
                window_status=collections.Counter(r["status"] for r in wrows),
                checks_inconsistent=sum(not r["checks_consistent"] for r in erows),
                episodes_zero_checks_with_window=sum(r["recorded_checks"] == 0 and r["windows"] > 0 for r in erows),
                missing_commands=sum(bool(r["missing"]) for r in erows),
                order_errors=sum(bool(r["order_errors"]) for r in erows),
                gesture_mismatch=sum(bool(r["gesture_mismatch"]) for r in erows),
                phase_missing=sum(bool(r["phase_missing"]) for r in erows))
    json.dump(summ, open(os.path.join(out, "summary.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
