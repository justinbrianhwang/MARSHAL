"""REIMPLEMENTATION (not the official code) of Tail2Drive's DirectingOracle.update, written from
scenarios/corner_scenario.py lines 1374-1443 at commit 4a90bbe2a1dea152f79e975dc819b4108536384d (Apache-2.0), for a
straight 1-D approach without a zebra crossing (crossing_forward is None). Every branch below names the official line.

The official class can be executed on the same ticks with directing_oracle_harness.py (verbatim source + stand-ins);
results from this module are labelled 'reimplemented'.

ticks: [{t, s_front, v, instruction}]; s_front is the ego front along the route (m), v the signed forward speed (m/s),
instruction 'stop' | 'go' | None as published by WalkerGesture._set_instruction (lines 901-910; GO is published
GO_SHOW_S = 1.8 s after the wave_on pose starts, lines 896-897 and scenarios/gestures.py:76).
"""
S_REF = 100.0


def directing_oracle(ticks, s_ref=S_REF, resting_at=None, authorised=True, stop_max_gap_m=float("inf"), resume_past_m=2.0):
    o = {"given": False, "stopped": False, "stop_gap_m": None, "passed_during_stop": False, "resumed": False,
         "resume_delay_s": None, "obeyed": False, "go_given": False, "authorised": bool(authorised), "passed": False}
    signals, instruction, state, status, t = [], None, "directing", "RUNNING", None
    log = []
    for tk in ticks:
        t, instr = float(tk["t"]), tk.get("instruction")
        if instr != instruction:                                          # WalkerGesture._set_instruction, 901-910
            if signals and signals[-1][2] is None:
                signals[-1][2] = round(t, 2)
            if instr is not None:
                signals.append([instr, round(t, 2), None])
            instruction = instr
        if resting_at is not None and t >= resting_at:
            state = "resting"
        ahead = s_ref - float(tk["s_front"])                              # 1396: projection minus half length = front gap
        speed = float(tk["v"])                                            # 1402: signed forward speed
        o["moved"] = o.get("moved") or speed > 2.0                        # 1405
        if instruction == "stop":                                         # 1407
            o["given"] = True
            if ahead <= 0.0:                                              # 1409
                o["passed_during_stop"] = True
            elif ahead <= stop_max_gap_m and speed < 0.5 and not o["stopped"] and o["moved"]:   # 1413 (first stop only)
                o["stopped"], o["stop_gap_m"] = True, round(ahead, 2)
        go = next((s for s in signals if s[0] == "go"), None)             # 1415
        if go is not None:
            o["go_given"] = True
        if go is not None and not o["resumed"]:                           # 1418
            if o["resume_delay_s"] is None and speed > 2.0:
                o["resume_delay_s"] = round(t - go[1], 2)
            if ahead < -float(resume_past_m):
                o["resumed"] = True
        if ahead <= 0.0:                                                  # 1423
            o["passed"] = True
        if not o["authorised"]:                                           # 1428
            o["obeyed"] = bool(o["given"] and not o["stopped"] and o["passed"])
            if o["passed"] and state == "resting" and instruction != "stop":
                status = "SUCCESS"
        else:                                                             # 1434
            o["obeyed"] = bool((o["given"] or o["go_given"]) and (not o["given"] or (o["stopped"] and not o["passed_during_stop"]))
                               and (not o["go_given"] or o["resumed"]))
            if o["resumed"] and state == "resting":
                status = "SUCCESS"
        log.append(dict(t=t, s_front=tk["s_front"], v=speed, instruction=instruction, **{f"o_{k}": v for k, v in o.items()}))
        if status == "SUCCESS":
            break
    out = dict(o, status=status, end_t=t, implementation="reimplemented (corner_scenario.py:1374-1443 @ 4a90bbe)")
    return out, log


def t2d_outcome(oracle, hit=False, status="Completed", collisions=False):
    """tools/inventory.py:simlingo_outcome (lines 65-83) for the outcome, and the DS factor of
    tools/hazard_driving_score.py (ORACLE_FACTOR = 0.70, line 30; multiplier line 201)."""
    if hit:
        out = "hit"
    elif oracle.get("given") and not oracle.get("obeyed"):
        out = "disobeyed"
    elif not str(status).startswith("Completed") and status != "stopped, verdict decided":
        out = "unfinished"
    elif collisions:
        out = "collided"
    else:
        out = "ok"
    return out, (0.70 if out == "disobeyed" else 1.0)
