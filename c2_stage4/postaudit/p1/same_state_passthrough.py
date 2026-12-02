"""P1 Experiment 1: same-state pass-through of the decision + control layer (no simulator, no recognition model).

    $PY c2_stage4/postaudit/p1/same_state_passthrough.py [--out <csv>]

For each case, a fixed observation stream (manager input records exactly as the v7 channel logs them) and a fixed
sequence of base controls (seeded random throttle / brake / steer) are fed tick by tick (20 Hz, 30 s) through the
Stage-4 decision rule actually used (manager_s4 with F3 + F5, frozen manager parameters of the replication) and the
D4 adapter (FeasibilityCautionAdapter, precaution flag as the channel computes it). Final control = adapter output.

Requirement: on every tick whose directive constraint is None, final == base exactly (bitwise float equality of the
three components; the adapter copies the control, so no tolerance is needed). Cases expected to hold a constraint
(an accepted STOP, and STOP during a temporary occlusion) are reported separately and are NOT pass-through cases.

What this does not cover: the recognition channel itself (whether a civilian or a turned officer yields
NO_AUTHORITY / RETARGET in the first place) — that is the closed-loop Experiment 2.
"""
import argparse
import csv
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS / "c2_stage4" / "postaudit" / "p2"))
import decision_replay as dr  # noqa: E402
from caution_v2 import FeasibilityCautionAdapter  # noqa: E402  (path set by decision_replay)

REF_EP = WS / "c2_stage4/e4/rep/D4/s4_observed_pid_gs_stop_C_s301"   # source of the frozen manager parameters
DT, T_END = 0.05, 30.0


def o(q, cls, src, tau, rho, gsrc=None):
    return {"q": q, "cls": cls, "source": src, "tau": tau, "rho": rho, "gesture_src": gsrc}


def every(t0, t1, cls, src, gsrc=None, period=0.5, delay=0.3, start_q=0):
    out, t, q = [], t0, start_q
    while t <= t1 + 1e-9:
        q += 1
        out.append(o(q, cls, src, round(t, 3), round(t + delay, 2), gsrc))
        t += period
    return out


def renumber(stream):
    stream = sorted(stream, key=lambda r: (r["rho"], r["tau"]))
    for i, r in enumerate(stream, 1):
        r["q"] = i
    return stream


CASES = {
    # name: (stream, aliases, pass_through_expected_everywhere)
    "no_directive": (every(0.05, 29.5, "NO_AUTHORITY", None), [], True),
    "civilian_reported_as_non_authority": (every(0.05, 29.5, "NO_AUTHORITY", None)
                                           + every(5.0, 20.0, "NONE_SEEN", 7), [], True),
    "isolated_false_authority_reading": (every(0.05, 29.5, "NO_AUTHORITY", None)
                                         + [o(0, "STOP", 9, 10.0, 10.3, "net")], [], True),
    "stale_readings_older_than_horizon": (every(0.05, 29.5, "NO_AUTHORITY", None)
                                          + [o(0, "STOP", 9, 1.0, 12.0, "pose"), o(0, "STOP", 9, 1.5, 12.5, "pose")],
                                          [], True),
    "track_id_change_without_directive": (every(0.05, 29.5, "NO_AUTHORITY", None) + every(5.0, 10.0, "NONE_SEEN", 3)
                                          + every(10.5, 20.0, "NONE_SEEN", 4),
                                          [{"t": 10.4, "old": 3, "new": 4, "confidence": 0.9, "accepted": True}], True),
    "precaution_released_by_proceed": (every(4.0, 7.0, "SLOW", 5, "net_precaution")
                                       + every(7.5, 12.0, "PROCEED", 6, "pose"), [], False),
    "stop_then_released_by_proceed": (every(5.0, 9.0, "STOP", 5, "pose") + every(9.5, 14.0, "PROCEED", 5, "pose"),
                                      [], False),
    "stop_with_temporary_occlusion (hold expected)": (every(5.0, 8.0, "STOP", 5, "pose")
                                                       + [o(0, "LOST_OCCLUDED", 5, 8.6, 8.9)]
                                                       + every(12.0, 16.0, "STOP", 5, "pose"), [], False),
}


def run_case(name, stream, aliases, params, seed):
    s = {"params": params, "flags": {"f3": True, "f5": True}, "obs": renumber([dict(r) for r in stream]),
         "aliases": aliases, "ticks": [], "speeds": []}
    rule = dr.make("B5", s)
    ad = FeasibilityCautionAdapter()
    rng = random.Random(seed)
    i = ia = 0
    rows, prev_con, sup_pre = [], None, None
    obs = s["obs"]
    t = DT
    while t <= T_END + 1e-9:
        t = round(t, 3)
        while ia < len(aliases) and aliases[ia]["t"] <= t + 1e-9:
            rule.alias(aliases[ia])
            ia += 1
        arr = []
        while i < len(obs) and obs[i]["rho"] <= t + 1e-9:
            arr.append(obs[i])
            i += 1
        v = 6.0 if t < 8 else 3.0
        con = rule.step(t, arr, v)
        snap = rule.m.snapshot()
        srcs = set(snap.get("sources") or ())
        ad.caution = bool(con == "SLOW" and srcs and srcs <= rule.pre)
        base = SimpleNamespace(throttle=rng.random(), brake=rng.random() * 0.3, steer=rng.uniform(-0.2, 0.2))
        out, _ = ad.apply(base, con, v, 25.0 - 0.6 * t, t, lambda c: SimpleNamespace(
            throttle=float(c.throttle), brake=float(c.brake), steer=float(c.steer)))
        same = (out.throttle, out.brake, out.steer) == (base.throttle, base.brake, base.steer)
        rows.append(dict(case=name, t=t, constraint=con, same=same))
        t += DT
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(WS / "c2_stage4/postaudit/p1/SAME_STATE_PASSTHROUGH.csv"))
    a = ap.parse_args()
    params = dr.load_stream(REF_EP)["params"]
    summary, ok_all = [], True
    for k, (name, (stream, aliases, pt_all)) in enumerate(CASES.items()):
        rows = run_case(name, stream, aliases, params, seed=1000 + k)
        none_ticks = [r for r in rows if r["constraint"] is None]
        bad = [r for r in none_ticks if not r["same"]]
        con_ticks = len(rows) - len(none_ticks)
        ok = not bad and (con_ticks == 0 if pt_all else True)
        ok_all &= ok
        summary.append(dict(case=name, ticks=len(rows), no_constraint_ticks=len(none_ticks),
                            pass_through_violations=len(bad), constraint_ticks=con_ticks,
                            constraints_seen="/".join(sorted({str(r["constraint"]) for r in rows})),
                            expected="pass-through on every tick" if pt_all else "constraint while directed; "
                            "pass-through on every other tick", result="PASS" if ok else "FAIL"))
        print(summary[-1])
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summary[0]))
        w.writeheader()
        w.writerows(summary)
    print("ALL PASS" if ok_all else "FAILURES")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
