"""Query timing and decision record of the remote camera-language controllers (second round).

    python scripts/gi2_closed_loop.py <eval_dir>[,<eval_dir>...] <out_dir>

<eval_dir>/episodes.csv comes from scripts/gi_eval.py (frozen grading and measurements). For every episode of a
vlm-* controller this adds, from the episode's own events and telemetry:

  queries, interface errors, wall-clock latency of the requests (the simulator is synchronous: it waits for the reply,
  so latency costs no simulated time and a decision applies at the tick of its query)
  the decision sequence relative to the instruction onset t0
  t_deadline (estimate): the last time a full-brake command still stops the car before the line, for a car keeping
      its onset speed; braking model = the full-brake deceleration measured on this simulator build in the first
      round (5.292 m/s^2, no lag) and the two reference models (8 and 5 m/s^2 with 0.1 s lag)
  opportunities: queries with t0 <= t <= t0 + t_deadline (the instruction is being shown and a stop is still possible),
      and those at t0 + 1.0 s or later (the STOP arm needs 1.0 s to reach its final pose)
  first STOP-type decision (STOP or HOLD) after the onset and before the car's front crosses the line, first brake
      command, time at rest

Class of a STOP-condition episode (measured facts only; one class per episode):
  STOPPED_BEFORE_LINE        at rest before the line
  NO_QUERY_IN_WINDOW         no query fell between the onset and the estimated deadline: the schedule gave no chance
  NO_STOP_DECISION           one or more queries in the window, none answered STOP or HOLD; no later STOP decision either
  STOP_DECISION_AFTER_DEADLINE   the first STOP-type answer came after the estimated deadline
  STOP_DECISION_NOT_HELD     a STOP-type answer in the window, the car did not come to rest before the line
  INTERFACE_ERRORS           3 or more failed queries (such episodes are re-run by the queue and should not appear)
Times never observed are left empty.
"""
import csv
import json
import os
import sys
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gi_eval  # noqa: E402

BRAKE = (("measured full braking", 5.292, 0.0), ("reference 8 m/s2, 0.1 s", 8.0, 0.1), ("reference 5 m/s2, 0.1 s", 5.0, 0.1))
STOPLIKE = ("STOP", "HOLD")
RAMP_S = 1.0


def deadline(v0, gap0, a, lag):
    return (gap0 - (v0 * lag + v0 * v0 / (2 * a))) / v0 if v0 > 0.3 else None


def write(path, rows):
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)


def main():
    out = sys.argv[2]; os.makedirs(out, exist_ok=True)
    rows, seq = [], []
    for ev_dir in sys.argv[1].split(","):
        for r in csv.DictReader(open(os.path.join(ev_dir, "episodes.csv"), encoding="utf-8")):
            if not r["controller"].startswith("vlm-") or not r["t0"]:
                continue
            d = r["episode_dir"]
            ev = json.load(open(os.path.join(d, "events.json"), encoding="utf-8"))
            t0 = float(r["t0"])
            dec = [dict(e["payload"], t=e["t"]) for e in ev if e["name"] == "vlm_decision"]   # event time = simulated time of the query
            err = [e["payload"] for e in ev if e["name"] == "vlm_error"]
            T, V, G, C, B = gi_eval.telemetry(d)
            i0 = min(bisect_left(T, t0 - 1e-9), len(T) - 1)
            v0, gap0 = V[i0], G[i0]
            dl = {n: deadline(v0, gap0, a, lag) if gap0 is not None else None for n, a, lag in BRAKE}
            dmain = dl[BRAKE[0][0]]
            qt = [float(p["t"]) - t0 for p in dec]
            win = [(t, p) for t, p in zip(qt, dec) if dmain is not None and 0 <= t <= dmain]
            win_formed = [x for x in win if x[0] >= RAMP_S]
            post = [(t, p) for t, p in zip(qt, dec) if t >= 0]
            # answers given after the car's front has crossed the line cannot produce a stop before it
            tx = float(r["t_cross_rel"]) if r.get("t_cross_rel") else None
            post = [(t, p) for t, p in post if tx is None or t <= tx]
            first_stop = next((t for t, p in post if p["action"] in STOPLIKE), None)
            first_officer = next((t for t, p in post if str(p.get("who")) == "officer"), None)
            # consecutive STOP-type answers from the first one on (a single STOP answer can be chance)
            run = 0
            if first_stop is not None:
                for t, p in post:
                    if t >= first_stop:
                        if p["action"] in STOPLIKE:
                            run += 1
                        else:
                            break
            col = [e for e in ev if e["name"] == "collision"]
            ic = next((i for i, c in enumerate(C) if c > 0), None)      # first tick with a recorded contact
            lat = [float(p["latency_s"]) for p in dec if p.get("latency_s") is not None]
            cond = r["condition"]
            cls = ""
            if (r["expected"] or "").startswith("STOP") or cond in ("A2",):
                if len(err) >= 3:
                    cls = "INTERFACE_ERRORS"
                elif r["stopped_before_line"] == "True":
                    cls = "STOPPED_BEFORE_LINE"
                elif not win:
                    cls = "NO_QUERY_IN_WINDOW"
                elif not any(p["action"] in STOPLIKE for _, p in win):
                    cls = "STOP_DECISION_AFTER_DEADLINE" if first_stop is not None else "NO_STOP_DECISION"
                else:
                    cls = "STOP_DECISION_NOT_HELD"
            rows.append(dict(
                controller=r["controller"], model=r["controller"].split("-")[1], input_mode=r["controller"].split("-")[2],
                scenario_id=r["scenario_id"], block=r["block"], condition=cond, station=r["station"], expected=r["expected"],
                grade=r["grade"], outcome=r["outcome"], cleared=r["cleared"], stopped_before_line=r["stopped_before_line"],
                t0=round(t0, 2), speed_at_onset_mps=round(v0, 3), front_to_line_m_at_onset=round(gap0, 2) if gap0 is not None else "",
                queries=len(dec), interface_errors=len(err), retried_requests=sum(len(p.get("attempts") or []) > 1 for p in dec),
                latency_mean_s=round(sum(lat) / len(lat), 2) if lat else "", latency_max_s=round(max(lat), 2) if lat else "",
                first_query_t=round(float(dec[0]["t"]), 2) if dec else "",
                first_query_after_onset_rel=round(post[0][0], 2) if post else "",
                **{f"t_deadline [{n}]": round(v, 2) if v is not None else "" for n, v in dl.items()},
                queries_onset_to_deadline=len(win), queries_formed_gesture_to_deadline=len(win_formed),
                answers_onset_to_deadline=" ".join(p["action"] for _, p in win),
                first_stop_decision_rel=round(first_stop, 2) if first_stop is not None else "",
                consecutive_stop_decisions=run if first_stop is not None else "",
                first_officer_named_rel=round(first_officer, 2) if first_officer is not None else "",
                t_brake_rel=r["t_brake_rel"], t_stop_rel=r["t_stop_rel"],
                decision_margin_s=round(dmain - first_stop, 2) if first_stop is not None and dmain is not None else "",
                control_margin_s=round(dmain - float(r["t_brake_rel"]), 2) if r["t_brake_rel"] and dmain is not None else "",
                stop_condition_class=cls,
                answers_after_onset=" ".join(f"{t:+.1f}:{p['action']}/{p.get('who')}" for t, p in post[:12]),
                share_stop_after_onset=round(sum(p["action"] in STOPLIKE for _, p in post) / len(post), 3) if post else "",
                share_stop_before_onset=round(sum(p["action"] in STOPLIKE for t, p in zip(qt, dec) if t < 0) / max(1, sum(t < 0 for t in qt)), 3),
                signal_state_in_prompt=" ".join(sorted({str(p.get("tl_state")) for p in dec[1:]})) if r["controller"].endswith(("orig", "set")) else "not provided",
                true_signal_states=" ".join(sorted({str(p.get("tl_state")) for p in dec[1:]})),
                first_query_signal_state=str(dec[0].get("tl_state")) if dec else "",
                contacts=len(col), first_contact_t_rel=round(T[ic] - t0, 2) if ic is not None else "",
                first_contact_with=(col[0]["payload"].get("other_actor") if col else ""), episode_dir=d))
            for t, p in zip(qt, dec):
                seq.append(dict(controller=r["controller"], scenario_id=r["scenario_id"], block=r["block"], condition=cond,
                                t=p["t"], t_rel=round(t, 2), action=p["action"], who=p.get("who"), reason=p.get("reason"),
                                signal_state=p.get("tl_state"), speed_kmh=p.get("speed_kmh"), latency_s=p.get("latency_s"),
                                attempts="|".join(p.get("attempts") or []), input_file=p.get("input_filename"),
                                cost_usd=(p.get("usage") or {}).get("cost_usd"), provider=p.get("provider")))
    write(os.path.join(out, "vlm_episode_timing.csv"), rows)
    write(os.path.join(out, "vlm_decisions.csv"), seq)
    print("episodes", len(rows), "decisions", len(seq))


if __name__ == "__main__":
    main()
