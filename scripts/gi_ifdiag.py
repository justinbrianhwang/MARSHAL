"""Summarise the InterFuser per-tick diagnostic traces (exploratory).

Usage: python scripts/gi_ifdiag.py <debug_root> <episodes.csv of the diagnostic runs> <out_dir>

For every episode folder <debug_root>/gi-<block>-<condition>/interfuser_verbose.jsonl (the runner writes these
under <runs>/interfuser/_model_inputs/ when MARSHAL_INTERFUSER_VERBOSE=1) this writes one row per window with
the network's signal, stop-sign, junction and object-map outputs, the controller's safe distances (now and for
the object positions forecast 2 s ahead), its target speed and selected threshold states, in two windows
around the instruction onset t0 (taken from the graded episodes.csv): [t0-3 s, t0) and [t0, t0+15 s).
The trace clock is the episode's simulation time, the same clock as t0; "speed_at_t0" is printed next to the
graded v0 so that the alignment can be checked.
"""
import csv, json, os, re, sys


def target_speed(r):
    m = re.search(r"target_speed:\s*(-?[\d.]+)", r["meta_infos"][0] if r.get("meta_infos") else "")
    return float(m.group(1)) if m else None


def longest_run_s(w, f, dt=0.05):
    best = cur = 0
    for r in w:
        cur = cur + 1 if f(r) else 0
        best = max(best, cur)
    return round(best * dt, 2)


def window(rows, a, b):
    w = [r for r in rows if a <= r["t"] < b]
    if not w:
        return {}
    n = len(w)
    share = lambda f: round(sum(1 for r in w if f(r)) / n, 3)
    return {
        "ticks": n,
        "red_p_mean": round(sum(r["red_light_p"] for r in w) / n, 3),
        "red_p_max": round(max(r["red_light_p"] for r in w), 3),
        "red_p_gt_0_3_share": share(lambda r: r["red_light_p"] > 0.3),
        "junction_p_mean": round(sum(r["junction_p"] for r in w) / n, 3),
        "not_stop_sign_p_min": round(min(r["not_stop_sign_p"] for r in w), 3),
        "object_cells_max": max(r["obj_smooth_n_gt_0_4"] for r in w),
        "safe_distance_now_min_m": round(min(r["d_0"] for r in w), 2),
        "safe_distance_2s_ahead_min_m": round(min(r["d_2"] for r in w), 2),
        # object-map cells ahead of the car and within 5 m to either side (x lateral, y forward, metres)
        "object_cells_ahead_max": max(sum(1 for x, y, _ in r["obj_cells"] if y > 0 and abs(x) <= 5) for r in w),
        "t_first_2s_distance_below_3m_rel": next((round(r["t"] - a, 2) for r in w if r["d_2"] < 3), ""),
        "reason_safe_distance_share": share(lambda r: "safe_distance" in r["brake_reasons"]),
        "reason_red_light_share": share(lambda r: "red_light" in r["brake_reasons"]),
        "reason_stop_sign_share": share(lambda r: "stop_sign" in r["brake_reasons"]),
        # at the first tick with the 2 s forecast distance below 3 m: nearest occupied cell ahead (lateral, forward) and target speed
        "nearest_cell_ahead_then": next((str(min(([x, y] for x, y, _ in r["obj_cells"] if y > 0 and abs(x) <= 5), key=lambda c: c[1], default=""))
                                         for r in w if r["d_2"] < 3), ""),
        "target_speed_then": next((target_speed(r) for r in w if r["d_2"] < 3), ""),
        "target_speed_min": min((t for t in map(target_speed, w) if t is not None), default=""),
        "longest_red_above_0_3_s": longest_run_s(w, lambda r: r["red_light_p"] > 0.3),
        "times_come_to_rest": sum(1 for p, q in zip(w, w[1:]) if p["speed"] >= 0.1 > q["speed"]),
        "brake_share": share(lambda r: r["requested"]["brake"] > 0.1),
        "speed_min": round(min(r["speed"] for r in w), 2),
    }


def main(debug_root, episodes_csv, out_dir):
    eps = {"gi-" + r["block"] + "-" + r["condition"]: r for r in csv.DictReader(open(episodes_csv, encoding="utf-8"))}
    out = []
    for name in sorted(os.listdir(debug_root)):
        p = os.path.join(debug_root, name, "interfuser_verbose.jsonl")
        if not os.path.isfile(p) or name not in eps:
            continue
        rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
        e = eps[name]
        t0 = float(e["t0"])
        near = min(rows, key=lambda r: abs(r["t"] - t0))
        print(name, "v0 graded", e["v0"], "trace speed at t0", near["speed"])
        for label, a, b in (("before_onset", t0 - 3, t0), ("after_onset", t0, t0 + 15)):
            out.append({"block": e["block"], "station": e["station"], "condition": e["condition"],
                        "outcome": e["outcome"], "t0": t0, "window": label, **window(rows, a, b)})
    os.makedirs(out_dir, exist_ok=True)
    keys = list(dict.fromkeys(k for r in out for k in r))
    with open(os.path.join(out_dir, "interfuser_trace_summary.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(out)
    print(len(out), "rows")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--selfcheck":
        rows = [{"t": i / 20, "red_light_p": 0.5 if i >= 20 else 0.0, "junction_p": 1, "not_stop_sign_p": 1,
                 "obj_smooth_n_gt_0_4": 0, "d_0": 10, "d_2": 2 if i == 30 else 10, "obj_cells": [[3, 4, 0.8], [8, 4, 0.8]], "brake_reasons": ["red_light"] if i >= 20 else [],
                 "requested": {"brake": 0}, "speed": 5, "meta_infos": ["speed: 5.00, target_speed: 0.00"]} for i in range(40)]
        assert window(rows, 0, 1)["red_p_gt_0_3_share"] == 0 and window(rows, 1, 2)["reason_red_light_share"] == 1
        w = window(rows, 1, 2)
        assert w["t_first_2s_distance_below_3m_rel"] == 0.5 and w["object_cells_ahead_max"] == 1
        assert w["target_speed_then"] == 0.0 and w["nearest_cell_ahead_then"] == "[3, 4]" and w["longest_red_above_0_3_s"] == 1.0
        assert window(rows, 5, 6) == {}
        print("selfcheck ok")
    else:
        main(*sys.argv[1:4])
