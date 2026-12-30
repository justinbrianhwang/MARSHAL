"""Gesture observability against the latest feasible braking command (document 12, section on timing).

    python scripts/gi_deadline.py <stage1 eval dir> <dense frames dir (base rest pose)> <dense frames dir (base GO)> <probe runs dir> <vlm answers.jsonl> <out dir>

All times are relative to the instruction onset t0 of the episode (the event time in events.json, measured).

Measured:   t_onset (0 by definition), t_brake, t_stop, the trajectory (speed, front-to-line distance), person size (projected from
            the simulator's actor position), pixel differences between rendered frames, braking distances of the controllers.
Proxy:      t_info, the first time the gesture changes more of the person region than any pre-onset frame pair does
            (the two episodes show the same pose before the onset, so pre-onset differences are render noise). It says
            that the image carries a difference, not that the gesture can be read.
Reading:    t_read, the first probe time at which the local language model's instruction answer for the STOP frame is STOP
            while its answer for the rest-pose frame at the same time is not (sampled at +1.0, +2.0 and +2.5 s only).
Estimated:  t_deadline, the last time at which a brake command still stops the car before the stop line, from the
            episode's own speed and distance and a braking model: need(v) = v * t_lag + v^2 / (2 a).
            Three models: full braking as measured on this build (obey-any-gesture controller), and the repository's
            reference values (validation/feasibility.py): 8 m/s^2 and 5 m/s^2 with 0.1 s latency.
"""
import csv, json, os, sys
from bisect import bisect_left
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
SPACES = {"ego": "Ego camera 1280x720", "ego512": "Resized 512x288", "if_raw": "InterFuser camera 800x600", "if_input": "InterFuser input 224x224",
          "aim_input": "AIM input 256x256"}
HOLD = 3            # consecutive 0.1 s samples above the noise level
MODEL_SPACE = {"interfuser": "if_input", "aim": "aim_input"}


def R(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def W(p, rows):
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)


def info_times(pairs, cond, label):
    """Per block and image space: noise level before the onset and first sustained exceedance after it."""
    S = defaultdict(list)
    for r in pairs:
        if r["condition"] == cond and r["changed_px_region"] not in ("", "None") and int(r["region_px"]) > 0:
            S[(r["block"], r["space"])].append((float(r["rel_t"]), int(r["changed_px_region"]) / int(r["region_px"]), int(r["changed_px_region"]),
                                               float(r["person_px"]), float(r["person_depth_m"] or 0), r["person_in_view"] == "True"))
    out, series = [], []
    for (blk, sp), s in sorted(S.items()):
        s.sort()
        pre = [x for x in s if x[0] < 0]
        noise = max(x[1] for x in pre); noise_px = max(x[2] for x in pre)
        post = [x for x in s if x[0] >= 0]
        t = None
        for i in range(len(post) - HOLD + 1):
            if all(post[i + j][1] > noise for j in range(HOLD)):
                t = post[i]; break
        last_in_view = max((x[0] for x in s if x[5]), default=None)
        out.append(dict(block=blk, space=sp, image=SPACES[sp], contrast=label, pre_onset_pairs=len(pre), noise_max_fraction=round(noise, 4), noise_max_px=noise_px,
                        t_info=t[0] if t else "", person_px_at_t_info=t[3] if t else "", person_distance_m_at_t_info=round(t[4], 1) if t else "",
                        changed_px_at_t_info=t[2] if t else "", person_in_view_until=last_in_view))
        series += [dict(block=blk, space=sp, contrast=label, rel_t=x[0], changed_fraction=round(x[1], 4), changed_px=x[2], person_px=x[3],
                        person_distance_m=round(x[4], 2), noise_max_fraction=round(noise, 4)) for x in s]
    return out, series


def need(v, a, lag):
    return v * lag + v * v / (2.0 * a)


def deadline(v0, gap0, a, lag):
    """Latest brake command (seconds after the onset) that still stops before the line, for a car that keeps the speed
    it had at the onset until it brakes. A counterfactual from the state at the onset: it does not use the trajectory
    after the onset, which the controller's own braking has already changed."""
    return round((gap0 - need(v0, a, lag)) / v0, 2) if v0 > 0.3 else None


def main():
    import gi_eval
    ev, dense, dense_go, probe, vlm, out = sys.argv[1:7]
    os.makedirs(out, exist_ok=True)
    eps = R(os.path.join(ev, "episodes.csv"))
    # 1. braking measured on this build: from the first brake command above 0.5 to standstill
    cal = []
    for r in eps:
        if r["condition"] == "A2" and r["controller"] in ("scripted_obey_any_gesture", "oracle_exp") and r["t_stop_rel"]:
            T, V, G, C, B = gi_eval.telemetry(r["episode_dir"])
            k = next((i for i, (t, b) in enumerate(zip(T, B)) if t >= float(r["t0"]) and b is not None and b > 0.3), None)
            ks = bisect_left(T, float(r["t0"]) + float(r["t_stop_rel"]) - 1e-9)
            if k is None or G[k] is None or G[ks] is None:
                continue
            d = G[k] - G[ks]
            if d <= 0.2:            # the brake command found is not the one of this stop
                continue
            cal.append(dict(controller=r["controller"], block=r["block"], speed_at_brake_mps=round(V[k], 3), brake_command=round(max(b or 0 for b in B[k:ks + 1]), 3),
                            distance_m=round(d, 3), time_s=round(T[ks] - T[k], 2), effective_decel_mps2=round(V[k] ** 2 / (2 * d), 3)))
    W(os.path.join(out, "braking_measured.csv"), cal)
    full = [c for c in cal if c["controller"] == "scripted_obey_any_gesture"]
    a_full = min(c["effective_decel_mps2"] for c in full)        # the weakest of the measured full-brake stops (conservative)
    MODELS = [("measured full braking", a_full, 0.0), ("reference 8 m/s2, 0.1 s", 8.0, 0.1), ("reference 5 m/s2, 0.1 s", 5.0, 0.1)]
    # 2. pixel-difference proxy
    P1, P2 = R(os.path.join(dense, "frame_pairs.csv")), R(os.path.join(dense_go, "frame_pairs.csv"))
    i1, s1 = info_times(P1, "A2", "STOP against rest pose")
    i2, s2 = info_times(P1, "A3", "GO against rest pose")
    i3, s3 = info_times(P2, "A2", "STOP against GO")
    info = i1 + i2 + i3
    # front-to-line distance of the probe car at each time (it drives the same path in every condition)
    gap_at = {}
    for name in sorted(os.listdir(probe)):
        d = os.path.join(probe, name)
        if name.endswith("-A1") and os.path.exists(os.path.join(d, "events.json")):
            blk = name[len("gen_gi-"):-3]
            t0 = next(e["payload"]["sim_time"] for e in json.load(open(os.path.join(d, "events.json"))) if e["name"] == "gs_trigger")
            T, V, G, C, B = gi_eval.telemetry(d)
            gap_at[blk] = lambda rel, T=T, G=G, t0=t0: G[min(bisect_left(T, t0 + rel - 1e-9), len(T) - 1)]
            gap_at[blk + "/v"] = V[bisect_left(T, t0)]
    for r in info:
        r["front_to_line_m_at_t_info"] = round(gap_at[r["block"]](float(r["t_info"])), 2) if r["t_info"] != "" else ""
        r["front_to_line_m_at_onset"] = round(gap_at[r["block"]](0.0), 2)
        v = gap_at[r["block"] + "/v"]
        for name, a, lag in MODELS:
            r[f"probe_car_t_deadline [{name}]"] = round((gap_at[r["block"]](0.0) - need(v, a, lag)) / v, 2)
    W(os.path.join(out, "gesture_info_times.csv"), info)
    W(os.path.join(out, "gesture_info_series.csv"), s1 + s2 + s3)
    # 3. independent reading: the local language model
    A = [json.loads(l) for l in open(vlm, encoding="utf-8")]
    ans = {(r["block"], r["condition"], float(r["rel_t"]), r["size"]): r["answer"] for r in A if r["question"] == "instruction"}
    read = []
    for blk in sorted({k[0] for k in ans}):
        for size in ("1280", "512"):
            ts = [t for t in (1.0, 2.0, 2.5) if ans.get((blk, "A2", t, size)) == "STOP" and ans.get((blk, "A1", t, size)) != "STOP"]
            read.append(dict(block=blk, image="Ego camera 1280x720" if size == "1280" else "Resized 512x288", sampled_times="+1.0, +2.0, +2.5",
                             t_read=min(ts) if ts else "", last_sample_without_reading=max([t for t in (1.0, 2.0, 2.5) if not ts or t < min(ts)], default=""),
                             front_to_line_m_at_t_read=round(gap_at[blk](min(ts)), 2) if ts else "",
                             answers_STOP_frame="/".join(str(ans.get((blk, "A2", t, size))) for t in (1.0, 2.0, 2.5)),
                             answers_rest_frame="/".join(str(ans.get((blk, "A1", t, size))) for t in (1.0, 2.0, 2.5))))
    W(os.path.join(out, "gesture_reading_times.csv"), read)
    # 4. per STOP episode: deadline against the model's own trajectory
    inf = {(r["block"], r["space"]): r for r in i1}
    rows = []
    for r in eps:
        if r["condition"] != "A2" or r["block"] not in gap_at or r["scene_valid"] not in ("True", "1", "true") and r.get("status") != "EVALUATED":
            continue
        T, V, G, C, B = gi_eval.telemetry(r["episode_dir"]); t0 = float(r["t0"])
        row = dict(controller=r["controller"], block=r["block"], outcome=r["outcome"], speed_at_onset_mps=r["v0"], front_to_line_m_at_onset=r["gap0"],
                   t_onset=0.0, t_brake=r["t_brake_rel"], t_stop=r["t_stop_rel"], front_to_line_m_at_stop=r["gap_at_stop"])
        v0, gap0 = float(r["v0"]), float(r["gap0"])
        for name, a, lag in MODELS:
            row[f"t_deadline [{name}]"] = deadline(v0, gap0, a, lag)
        if r["t_brake_rel"]:            # state at the observed first brake command: distance left minus distance needed
            kb = min(bisect_left(T, t0 + float(r["t_brake_rel"]) - 1e-9), len(T) - 1)
            if G[kb] is not None:
                row["speed_at_brake_mps"] = round(V[kb], 2); row["front_to_line_m_at_brake"] = round(G[kb], 2)
                row["distance_margin_at_brake_m [measured full braking]"] = round(G[kb] - need(V[kb], MODELS[0][1], MODELS[0][2]), 2)
        sp = MODEL_SPACE.get(r["controller"])
        if sp and inf.get((r["block"], sp), {}).get("t_info") not in (None, ""):
            g_info = inf[(r["block"], sp)]["front_to_line_m_at_t_info"]
            # the model's car reaches the distance at which the probe frames first carried the difference
            k = next((i for i, (t, g) in enumerate(zip(T, G)) if t >= t0 and g is not None and g <= g_info), None)
            row["input_space"] = SPACES[sp]; row["front_to_line_m_at_t_info"] = g_info
            if k is not None:
                ti = round(T[k] - t0, 2); row["t_info (proxy, by distance)"] = ti
                dl = row["t_deadline [measured full braking]"]
                row["T_available = t_deadline - t_info"] = round(dl - ti, 2) if dl is not None else ""
                row["T_response = t_brake - t_info"] = round(float(r["t_brake_rel"]) - ti, 2) if r["t_brake_rel"] else ""
                row["T_margin = t_deadline - t_brake"] = round(dl - float(r["t_brake_rel"]), 2) if dl is not None and r["t_brake_rel"] else ""
            else:
                row["t_info (proxy, by distance)"] = "distance not reached"
        rows.append(row)
    W(os.path.join(out, "deadline_by_episode.csv"), rows)
    json.dump(dict(braking_models=[dict(name=n, decel_mps2=a, lag_s=l) for n, a, l in MODELS], hold_samples=HOLD, changed_pixel_threshold_levels=20,
                   note="t_info is a proxy; t_read is sampled at three times only; t_deadline is an estimate: constant deceleration fitted to full-brake stops measured from about 7 m/s (not validated at other speeds), for a car keeping its onset speed"), open(os.path.join(out, "deadline_meta.json"), "w"), indent=1)
    print("full braking", a_full, "info rows", len(info), "episodes", len(rows))


if __name__ == "__main__":
    if sys.argv[1:] == ["--selfcheck"]:
        assert abs(need(7.0, 7.0, 0.1) - 4.2) < 1e-9
        assert deadline(7.0, 20.0, 7.0, 0.1) == round((20.0 - 4.2) / 7.0, 2) and deadline(0.0, 20.0, 7.0, 0.1) is None
        pairs = [dict(condition="A2", block="b", space="ego", rel_t=str(t), changed_px_region=str(c), region_px="100", person_px="50", person_depth_m="20", person_in_view="True")
                 for t, c in ((-0.2, 3), (-0.1, 5), (0.0, 4), (0.1, 9), (0.2, 4), (0.3, 8), (0.4, 9), (0.5, 12))]
        i, _ = info_times(pairs, "A2", "x")
        assert i[0]["t_info"] == 0.3 and i[0]["noise_max_px"] == 5
        print("ok")
    else:
        main()
