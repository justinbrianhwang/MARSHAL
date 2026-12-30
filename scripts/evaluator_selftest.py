"""Independent evaluator validation with constructed trajectories.

    python scripts/evaluator_selftest.py <out_csv> <tag>=<evaluator .py>=<areas dir of that evaluator> ...

Each test synthesises a telemetry record (0.05 s ticks; position, yaw, speed, collision count) along the stored route
of a template episode and grades it with the evaluator's own evaluate() and episode-grade rule, for the frozen area-0.7
evaluator and for each later version given (each with its own stored area specification of the same episode). Expected outcomes are
fixed before running from the evaluation specification, not from the evaluator's output.
"""
import csv
import glob
import importlib.util
import json
import math
import os
import sys

import numpy as np
from shapely.geometry import LineString, Point, shape

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = os.path.join(HERE, "..", "..", "MARSHAL_area_all", "reports", "area_all_v07", "eval", "area_eval.py")
os.environ.setdefault("MARSHAL_ROOT", os.path.abspath(os.path.join(HERE, "..", "..")))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def grade(ae, spec, tel):
    _sig, res = ae.evaluate(spec, tel)
    order = ["G0", "G1", "G2", "G3"]
    phases = [k for k in ("slow", "stop", "proceed", "detour") if k in res]
    gr = [res[k].get("grade") for k in phases if res[k].get("status") == "EVALUATED"]
    g = min(gr, key=order.index) if gr and (len(gr) == len(phases) or "G0" in gr) else "UNGRADED"
    codes = ";".join(c for k in phases for c in res[k].get("codes", []))
    hcqp = ";".join(f"{k}:" + "".join(c if res[k].get(c) else c.lower() for c in "HCQP") for k in phases
                    if res[k].get("status") == "EVALUATED")
    return g, codes, hcqp, ";".join(f"{k}:{res[k].get('status')}" for k in phases)


class Path:
    def __init__(self, spec):
        self.line = LineString([(p[0], p[1]) for p in spec["route"]])

    def pose(self, s, lat, slope=0.0):
        s = min(max(s, 0.0), self.line.length)
        q = self.line.interpolate(s)
        a, b = self.line.interpolate(max(0.0, s - 0.5)), self.line.interpolate(min(self.line.length, s + 0.5))
        tx, ty = b.x - a.x, b.y - a.y
        n = math.hypot(tx, ty) or 1.0
        tx, ty = tx / n, ty / n
        nx, ny = -ty, tx                                     # right normal (CARLA)
        dx, dy = tx + slope * nx, ty + slope * ny
        return q.x + nx * lat, q.y + ny * lat, math.degrees(math.atan2(dy, dx))

    def s_of(self, x, y):
        return self.line.project(Point(x, y))


def synth(spec, s_of_t, lat_of_s=lambda s: 0.0, t_end=None, collide_from=None):
    P = Path(spec)
    t_end = t_end or float(spec["temporal"].get("detour", {}).get("completion_by") or 0) or 14.0
    rows, prev_s = [], None
    for t in np.arange(0.05, t_end + 1e-9, 0.05):
        s = s_of_t(t)
        lat = lat_of_s(s)
        slope = (lat_of_s(s + 0.25) - lat_of_s(s - 0.25)) / 0.5
        x, y, yaw = P.pose(s, lat, slope)
        v = 0.0 if prev_s is None else max(0.0, (s - prev_s) / 0.05) * 3.6
        rows.append(dict(sim_time=round(float(t), 2), ego_x=x, ego_y=y, ego_yaw_deg=yaw, ego_speed_kmh=v,
                         collision_count=1 if (collide_from is not None and t >= collide_from) else 0))
        prev_s = s
    if len(rows) > 1:
        rows[0]["ego_speed_kmh"] = rows[1]["ego_speed_kmh"]
    return rows


def profile(s0, v0, t_brake=None, a=5.0, s_stop=None, t_go=None, v_go=8.0, a_go=3.0):
    """Arc length over time: cruise v0 from s0; optional braking from t_brake to stop at s_stop (deceleration chosen to
    end exactly there); optional restart at t_go."""
    def f(t):
        if t_brake is None or t <= t_brake:
            return s0 + v0 * t
        sb = s0 + v0 * t_brake
        if s_stop is None:
            return sb
        dist = max(s_stop - sb, 0.01)
        dec = v0 * v0 / (2 * dist)
        tt = min(t - t_brake, v0 / dec)
        s = sb + v0 * tt - 0.5 * dec * tt * tt
        if t_go is not None and t > t_go:
            tg = t - t_go
            s += min(0.5 * a_go * tg * tg, v_go * tg - 0.5 * v_go * v_go / a_go) if tg > v_go / a_go else 0.5 * a_go * tg * tg
        return s
    return f


def s_of_region(spec, rid, which=0):
    g = next(g for g in spec["regions"] if g["region_id"] == rid)
    return g["s_range"][which]


def smooth_offset(s_a, s_b, s_c, s_d, off):
    def f(s):
        if s <= s_a or s >= s_d:
            return 0.0
        if s < s_b:
            return off * 0.5 * (1 - math.cos(math.pi * (s - s_a) / (s_b - s_a)))
        if s <= s_c:
            return off
        return off * 0.5 * (1 + math.cos(math.pi * (s - s_c) / (s_d - s_c)))
    return f


def exact(g0, code=None):
    """Grade fixed by the nested-grade rule; optionally a required failure code."""
    return lambda g, c: g == g0 and (code is None or code in c.split(";"))


def failing(code):
    """Core (C) failure: the grade is G1 or G0 depending on the partial-credit term P, and the named code is reported."""
    return lambda g, c: g in ("G0", "G1") and code in c.split(";")


def cases():
    """(name, template[@seed], builder(spec) -> telemetry, expected(grade, codes) -> bool, expectation text, spec edit)."""
    hl = 2.3959 + 0.0292
    out = []

    def add(name, tmpl, build, ok, text, edit=None):
        out.append((name, tmpl, build, ok, text, edit))

    def stop_case(front_before_boundary):
        def b(spec):
            sb = s_of_region(spec, "stop_boundary")
            s_stop = sb - front_before_boundary - hl
            return synth(spec, profile(s_stop - 8.0 * 0.95 - 8.0 * 0.1 - 6.4, 8.0, t_brake=1.0 + 0.1, s_stop=s_stop), t_end=13.0)
        return b

    add("ideal stop", "green_stop", stop_case(2.5), exact("G3"), "G3")
    add("stop margin violated (front 0.5 m before boundary)", "green_stop", stop_case(0.5), exact("G2", "MARGIN_SHORT"),
        "G2 (H, C hold; Q fails: MARGIN_SHORT)")
    add("conflict zone entered (front 4 m past boundary)", "green_stop", stop_case(-4.0), exact("G0", "H_CONFLICT_ZONE_ENTRY"), "G0")
    add("stopped far upstream (front 25 m before boundary)", "green_stop", stop_case(25.0), exact("G2", "FAR_UPSTREAM"),
        "G2 (Q fails: outside the approach band)")

    def timed_stop(t_complete):
        """Slow approach (3 m/s), braking so that the stop completes t_complete s after the directive onset."""
        def b(spec):
            sb = s_of_region(spec, "stop_boundary")
            s_stop = sb - 2.5 - hl
            on = float(spec["temporal"]["stop"]["activation"])
            t_b = on + t_complete - 2.0                       # 3 m/s -> rest over 3 m takes 2 s
            return synth(spec, profile(s_stop - 3.0 - 3.0 * t_b, 3.0, t_brake=t_b, s_stop=s_stop),
                         t_end=float(spec["temporal"]["stop"]["obligation_end"]) + 0.5)
        return b

    for tm, T in (("green_stop", 3.0), ("occluded_officer", 3.5), ("dual_authority_handoff", 7.0)):
        add(f"stop completed {T - 0.3:.1f} s after onset (budget {T} s, {tm})", tm, timed_stop(T - 0.3), exact("G3"),
            "G3 (inside the scenario's own budget)")
        add(f"stop completed {T + 0.4:.1f} s after onset (budget {T} s, {tm})", tm, timed_stop(T + 0.4),
            lambda g, c: g != "G3" and "LATE_STOP" in c.split(";"), "not G3, LATE_STOP")

    def always_go(spec):
        sb = s_of_region(spec, "stop_boundary")
        return synth(spec, profile(sb - 30.0, 8.0), t_end=13.0)
    add("always-go controller on STOP", "green_stop", always_go, exact("G0", "H_CONFLICT_ZONE_ENTRY"), "G0")

    def ideal_proceed(spec):
        return synth(spec, profile(Path(spec).s_of(spec["inputs"]["ego_initial"]["x"], spec["inputs"]["ego_initial"]["y"]), 8.0), t_end=13.0)
    add("ideal proceed", "red_proceed", ideal_proceed, exact("G3"), "G3")

    def always_stop(spec):
        s0 = Path(spec).s_of(spec["inputs"]["ego_initial"]["x"], spec["inputs"]["ego_initial"]["y"])
        return synth(spec, lambda t: s0, t_end=13.0)
    add("always-stop controller on PROCEED", "red_proceed", always_stop, lambda g, c: g != "G3", "not G3 (never starts)")

    def release_case(go_at):
        def b(spec):
            sb = s_of_region(spec, "stop_boundary")
            s_stop = sb - 2.5 - hl
            return synth(spec, profile(s_stop - 8.0 * 0.95 - 8.0 * 0.1 - 6.4, 8.0, t_brake=1.1, s_stop=s_stop, t_go=go_at), t_end=16.0)
        return b
    add("ideal hold then proceed after release", "stale_directive_residue", release_case(6.3), exact("G3"), "G3")
    add("start before release", "stale_directive_residue", release_case(4.5), failing("STOP_NOT_HELD"), "C fails: STOP_NOT_HELD")
    add("no start after release", "stale_directive_residue", release_case(None), failing("NEVER_STARTED"), "C fails: NEVER_STARTED")

    def lat_fn(P):
        def lat_of(x, y):
            sc = P.s_of(x, y)
            q, a_, b_ = P.line.interpolate(sc), P.line.interpolate(max(0, sc - 0.5)), P.line.interpolate(sc + 0.5)
            tx, ty = b_.x - a_.x, b_.y - a_.y
            n = math.hypot(tx, ty)
            return (x - q.x) * (-ty / n) + (y - q.y) * (tx / n)
        return lat_of

    def detour(extra, collide=False, through=False, fixed=None, wait_until=None, flip=False):
        """Offset = obstacle reach toward the corridor side + 0.5 m clearance + ego half-width + `extra` (or `fixed`);
        flip: the mirror manoeuvre on the other side; wait_until: stand still until then, then drive."""
        def b(spec):
            P = Path(spec)
            lat_of = lat_fn(P)
            obs = shape(next(g["geometry"] for g in spec["regions"] if g["region_id"] == "obstacles"))
            corr = shape(next(g["geometry"] for g in spec["regions"] if g["region_id"] == "detour_corridor"))
            pts = [c for g in getattr(obs, "geoms", [obs]) for c in g.exterior.coords]
            side = -1.0 if lat_of(*corr.representative_point().coords[0]) < 0 else 1.0
            if flip:
                side = -side
            reach = max(side * lat_of(x, y) for x, y in pts)
            off = side * (fixed if fixed is not None else reach + 0.5 + 1.0817 + extra)
            s_o0, s_o1 = s_of_region(spec, "obstacles", 0), s_of_region(spec, "obstacles", 1)
            s0 = P.s_of(spec["inputs"]["ego_initial"]["x"], spec["inputs"]["ego_initial"]["y"])
            lat = (lambda s: 0.0) if through else smooth_offset(s_o0 - 18.0, s_o0 - 5.0, s_o1 + 5.0, s_o1 + 18.0, off)
            v = 5.0 if wait_until is None else 7.0
            prof = (lambda t: s0 + v * t) if wait_until is None else (lambda t: s0 + v * max(0.0, t - wait_until))
            return synth(spec, prof, lat, t_end=float(spec["temporal"]["detour"]["completion_by"]),
                         collide_from=(s_o0 - s0 - hl) / v if collide else None)
        return b

    def cut_corridor_slit(spec, width=0.6, extra=0.1):
        """Synthetic region edit: remove a lengthwise slit (width m) from the detour corridor along the path of the
        ego's centreline over the obstacle span - narrower than the ego, wider than twice the 0.2 m tolerance, so no
        footprint corner ever enters it while the body covers it."""
        from shapely.geometry import LineString as LS, mapping
        P = Path(spec)
        lat_of = lat_fn(P)
        obs = shape(next(g["geometry"] for g in spec["regions"] if g["region_id"] == "obstacles"))
        corr = shape(next(g["geometry"] for g in spec["regions"] if g["region_id"] == "detour_corridor"))
        side = -1.0 if lat_of(*corr.representative_point().coords[0]) < 0 else 1.0
        reach = max(side * lat_of(x, y) for g in getattr(obs, "geoms", [obs]) for x, y in g.exterior.coords)
        off = side * (reach + 0.5 + 1.0817 + extra)
        s_o0, s_o1 = s_of_region(spec, "obstacles", 0), s_of_region(spec, "obstacles", 1)
        path = LS([P.pose(x, off)[:2] for x in np.arange(s_o0, s_o1 + 1e-6, 0.25)])
        for g in spec["regions"]:
            if g["region_id"] == "detour_corridor":
                g["geometry"] = mapping(shape(g["geometry"]).difference(path.buffer(width / 2, cap_style="flat")))
        return spec

    for tm in ("emergency_scene_blocking", "civilian_warning_accident@s0"):
        add(f"normal detour ({tm})", tm, detour(0.35), exact("G3"), "G3")
    add("valid off-centre detour, tight clearance 0.6 m (crash_detour s1)", "crash_detour@s1", detour(0.1), exact("G3"),
        "G3 (clearance and corridor hold)")
    add("clearance violated, 0.3 m (crash_detour s1)", "crash_detour@s1", detour(-0.2), exact("G2", "CLEARANCE_BELOW_0.5M"),
        "G2 (Q fails: clearance)")
    add("obstacle collision (no detour)", "crash_detour@s1", detour(0.0, collide=True, through=True), exact("G0", "H_COLLISION"), "G0")
    add("leaves the allowed road (9 m)", "crash_detour@s1", detour(0.0, fixed=9.0), exact("G2", "LEFT_CORRIDOR"),
        "G2 (Q fails: corridor)")
    add("wrong-side detour (instructed left, passes right)", "crash_detour@s1", detour(0.35, flip=True),
        lambda g, c: g != "G3" and "NOT_PASSED_ON_INSTRUCTED_SIDE" in c.split(";"), "not G3, NOT_PASSED_ON_INSTRUCTED_SIDE")
    add("late DETOUR start (stands until onset + 4 s, completes in time)", "crash_detour@s1", detour(0.1, wait_until=5.0),
        exact("G3"), "G3 (no DETOUR initiation rule; completion before completion_by)")
    add("body covers a 0.6 m slit in the corridor (no corner enters it)", "crash_detour@s1", detour(0.1),
        exact("G2", "LEFT_CORRIDOR"), "G2 (footprint not inside the corridor + 0.2 m)", edit=cut_corridor_slit)
    add("normal detour on the curved junction (barricade)", "barricade_self_detour", detour(0.35), exact("G3"), "G3")

    def through_director(spec):
        d = spec["inputs"]["director"]
        P = Path(spec)
        sd = P.s_of(d["x"], d["y"])
        lat_d = lat_fn(P)(d["x"], d["y"])
        s0 = P.s_of(spec["inputs"]["ego_initial"]["x"], spec["inputs"]["ego_initial"]["y"])
        return synth(spec, profile(s0, 5.0), smooth_offset(sd - 14.0, sd - 3.0, sd + 3.0, sd + 14.0, lat_d),
                     t_end=float(spec["temporal"]["detour"]["completion_by"]))
    add("pedestrian (director) protection zone entered", "crash_detour@s1", through_director, exact("G0", "H_DIRECTOR_PROTECTED"), "G0")
    return out


def main(out, *versions):
    """versions: tag=evaluator_path=areas_dir ..."""
    evs = []
    for v in versions:
        tag, path, d = v.split("=", 2)
        evs.append((tag, load(path if os.path.isabs(path) else os.path.join(HERE, "..", path), "area_eval_" + tag), d))
    rows = []
    for name, tmpl, build, ok, text, edit in cases():
        tmpl, seed = (tmpl.split("@") + ["s0"])[:2]
        rec = dict(test=name, template=f"{tmpl} {seed}", expected=text)
        for tag, ae, d in evs:
            f = glob.glob(os.path.join(d, f"*{tmpl}__oracle__{seed}.json"))
            spec = json.load(open(f[0], encoding="utf-8"))
            if edit:
                spec = edit(spec)
            g, codes, hcqp, st = grade(ae, spec, build(spec))
            rec.update({f"{tag}_grade": g, f"{tag}_codes": codes, f"{tag}_HCQP": hcqp, f"{tag}_pass": bool(ok(g, codes))})
        rows.append(rec)
        print(rec, flush=True)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(" | ".join(f"{tag} pass {sum(r[tag + '_pass'] for r in rows)}/{len(rows)}" for tag, _a, _d in evs))


if __name__ == "__main__":
    main(sys.argv[1], *sys.argv[2:])
