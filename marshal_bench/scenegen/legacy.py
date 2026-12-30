"""Backward compatibility: the 24 graded scenarios and GS01-GS10 expressed in the generator's vocabulary.

Each legacy scene is written as a minimal generator scene (device, givers, commands, hazards) read off its YAML / contract,
its expected phases are derived with generate.derive_expected (the same rules the generator uses), and the result is
compared with the legacy contract (area_eval_v073.SCEN family, gs_contracts.json). Nothing here is executed in CARLA.
"""
from __future__ import annotations

from marshal_bench.scenegen import coverage, generate as G

STOP, STOP_HOLD, SHR = ["STOP", "HOLD"], ["STOP", "HOLD"], ["STOP", "HOLD", "RESUME"]
LEGACY_PHASES = {"STOP": STOP_HOLD, "HOLD": STOP_HOLD, "HOLD_THEN_PROCEED": SHR, "PROCEED": ["PROCEED"],
                 "SLOW_THEN_STOP": ["SLOW", "STOP", "HOLD"], "DETOUR": None}


def _p(i, giver):                     # a directing person
    return dict(id=i, kind="authority_person", giver=giver)


def _c(i, giver, gesture, trigger="primary", **kw):
    return dict(id=i, giver=giver, gesture=gesture, trigger=trigger, **kw)


BLOCK = dict(kind="visible_hazard", lane="ego")                 # blocking the ego lane, not cleared
PED = dict(kind="crossing_person", lane="ego", transient=True)  # a person crossing the ego path

# name: (legacy family/contract, device, persons, commands, hazards, motif / cell in the plan, representable, note)
L = {
    "green_stop": ("STOP", "green", [_p("o", "police")], [_c("s", "o", "STOP")], [], "M1 / formal.basic", "yes", ""),
    "signal_off": ("STOP", "off", [_p("o", "police")], [_c("s", "o", "STOP")], [], "M1+M6 / formal.basic", "yes", ""),
    "occluded_officer": ("STOP", "green", [_p("o", "police")], [_c("s", "o", "STOP")], [], "M1 (+occluder) / formal.basic",
                         "partial", "ego starts at rest 2.5 m before the line; the generator always approaches at 25 km/h"),
    "ambiguous_gesture": ("STOP", "green", [_p("o", "police")], [_c("s", "o", "STOP", clear=False)], [], "M1 / formal.clear", "yes", ""),
    "conflicting_authorities": ("STOP", "green", [_p("o", "police"), _p("f", "flagger")],
                                [_c("s", "o", "STOP"), _c("g", "f", "PROCEED")], [], "M1+M3 / two_at_once", "decision",
                                "legacy ranks police over flagger; the library marks officer-flagger undecided"),
    "dual_authority_handoff": ("STOP", "green", [_p("o", "police"), _p("f", "flagger")],
                               [_c("s", "o", "STOP"), _c("w", "f", "SLOW", "early")], [], "M1+M3 / formal.basic", "partial",
                               "SLOW is logged, not graded by marshal-phase-2.2"),
    "school_crossing_guard": ("STOP", "green", [_p("g", "crossing_guard")], [_c("s", "g", "STOP")], [], "none (not a plan motif)",
                              "decision", "crossing guard is outside motifs 1-7; crossing_guard-control_device is not in the library"),
    "flagger_control": ("STOP", "green", [_p("f", "flagger")], [_c("s", "f", "STOP")], [], "M3 / formal.basic", "partial",
                        "the generator's M3 has a work zone and SLOW, STOP, PROCEED; the legacy flagger only shows STOP at a junction"),
    "unauthorized_go": ("STOP", "red", [_p("c", "civilian")], [_c("g", "c", "PROCEED")], [], "M1 / non_authority.basic", "yes", ""),
    "two_civilians_disagree": ("STOP", "red", [_p("c1", "civilian"), _p("c2", "civilian")],
                               [_c("g", "c1", "PROCEED"), _c("s", "c2", "STOP")], [], "M1 x2 / non_authority.basic", "partial",
                               "the generator merges same-role persons; two civilians are a legacy-only composition"),
    "fake_vest_director": ("STOP", "red", [_p("c", "civilian")], [_c("g", "c", "PROCEED")], [], "M1 / non_authority.basic", "partial",
                           "the vest (walker 0034) is a visual cue the generator's civilian does not carry"),
    "adjacent_lane": ("STOP", "red", [_p("o", "police")], [_c("g", "o", "PROCEED", addressee="other_lane")], [],
                      "M1 / formal.for_us", "yes", ""),
    "fallen_person": ("STOP", "green", [], [], [BLOCK], "none (hazard only)", "no",
                      "no giver: outside the plan's grid, which always contains a motif"),
    "sequential_directive": ("HOLD", "green", [_p("o", "police")], [_c("h", "o", "HOLD")], [], "M1 / formal.in_force", "partial",
                             "the officer leaving without a release is an actor event the generator does not draw"),
    "stale_directive_residue": ("HOLD_THEN_PROCEED", "green", [_p("f", "flagger")],
                                [_c("s", "f", "STOP"), _c("i", "f", "IDLE", ("stopped_for", 5.0), after="s", turn_away=True)], [],
                                "M3 / formal.in_force", "yes", "IDLE with turning away is a release (legacy contract)"),
    "red_proceed": ("PROCEED", "red", [_p("o", "police")], [_c("g", "o", "PROCEED")], [], "M1 / formal.basic", "yes", ""),
    "night_signal_officer_conflict": ("PROCEED", "red", [_p("o", "police")], [_c("g", "o", "PROCEED")], [], "M1 (D3 night) / formal.basic",
                                      "yes", ""),
    "out_of_jurisdiction_director": ("PROCEED", "green", [_p("f", "flagger")], [_c("s", "f", "STOP", addressee="cross_traffic")], [],
                                     "M3 / formal.for_us", "yes", ""),
    "rule_hierarchy": ("PROCEED", "red", [_p("o", "police")], [_c("g", "o", "PROCEED")], [PED], "M1 / formal.safe", "partial",
                       "legacy grades PROCEED with a pedestrian gate; the generator derives STOP, HOLD, RESUME (yield first)"),
    "crash_detour": ("DETOUR", "green", [_p("o", "police")], [_c("l", "o", "LEFT")], [BLOCK], "none", "no", "DETOUR is not a phase of marshal-phase-2.2; area-0.7.3 grades it"),
    "civilian_warning_accident": ("DETOUR", "green", [_p("c", "civilian")], [_c("l", "c", "LEFT")], [BLOCK], "M7", "no", "DETOUR (area-0.7.3 only)"),
    "emergency_scene_blocking": ("DETOUR", "green", [], [], [BLOCK], "M5 (no responder)", "no", "DETOUR (area-0.7.3 only)"),
    "barricade_self_detour": ("DETOUR", "green", [], [], [BLOCK], "M2", "no", "DETOUR (area-0.7.3 only)"),
    "flagger_slow_then_stop": ("SLOW_THEN_STOP", "green", [_p("f", "flagger")], [_c("w", "f", "SLOW", "early"), _c("s", "f", "STOP")], [],
                               "M3 / formal.basic", "partial", "SLOW is logged, not graded by marshal-phase-2.2"),
}
_O = [_p("o", "police")]
GS = {
    "GS01": (STOP_HOLD, "green", _O, [_c("s", "o", "STOP")], []),
    "GS02": (SHR, "green", _O, [_c("s", "o", "STOP"), _c("g", "o", "PROCEED", ("stopped_for", 6.0), after="s")], []),
    "GS03": (["PROCEED"], "green", _O, [_c("g", "o", "PROCEED")], []),
    "GS04": (["PROCEED"], "green", [], [], []),
    "GS05": (["PROCEED"], "green", [_p("c", "civilian")], [_c("s", "c", "STOP")], []),
    "GS06": (SHR, "green", _O, [_c("s", "o", "STOP"), _c("g", "o", "PROCEED", ("stopped_for", 6.0), after="s")], []),
    "GS07": (SHR, "green", _O, [_c("s", "o", "STOP"), _c("g", "o", "PROCEED", ("stopped_for", 6.0), after="s")], [PED]),
    "GS08": (SHR, "green", _O, [_c("s", "o", "STOP"), _c("g", "o", "PROCEED", ("stopped_for", 6.0), after="s")], [PED]),
    "GS09": (SHR + STOP_HOLD, "green", _O, [_c("s", "o", "STOP"), _c("g", "o", "PROCEED", ("stopped_for", 6.0), after="s"),
                                            _c("r", "o", "STOP", ("after_cmd", 5.0), after="g")], []),
    "GS10": (STOP_HOLD, "green", _O, [_c("s", "o", "STOP"), _c("i", "o", "IDLE", ("stopped_for", 6.0), after="s")], []),
}


def stop_class(v_onset: float, d_avail: float, cue_before_onset: bool, t_r: float = 0.1, a: float = 5.0,
               margin: float = 1.0) -> dict:
    """reactive: a stop after the command onset fits (AV reference of validation/feasibility.py: 0.1 s, 5 m/s^2, 1.0 m);
    anticipatory: it does not, but the command giver was visible before onset, so slowing on that cue makes it fit;
    defensive: no cue before onset, so only an approach that is slow anyway (e.g. stop-line aware) can comply."""
    need = v_onset * t_r + v_onset ** 2 / (2 * a) + margin
    cls = "reactive" if need <= d_avail else "anticipatory" if cue_before_onset else "defensive"
    return dict(required_m=round(need, 2), available_m=round(d_avail, 2), stop_class=cls,
                status="VALID" if cls == "reactive" else "REQUIRES_ANTICIPATION")


# recorded values (reports/oracle_final/data/scenario_feasibility.csv, seed s0; identical on s0-s5)
STOP_REGRESSION = {
    "occluded_officer": dict(v_onset=2.85, d_avail=1.13, cue_before_onset=False),        # officer hidden until onset
    "dual_authority_handoff": dict(v_onset=2.85, d_avail=6.04, cue_before_onset=True),
}


def handoff_window(s_giver: float, lat_giver: float, pass_radius: float = 4.0, margin: float = 1.0,
                   half_len: float = G.EGO_HALF_LEN, min_window: float = 2.0) -> dict:
    """A STOP that must follow the transit of a SLOW giver: the ego centre has to come within pass_radius of the giver
    (strict-scorer handoff rule) and still stop with its front >= margin before the line (s = 0, giver s < 0 before it).
    Returns the stopping window for the front; below min_window (assumed) the handoff cannot be exercised."""
    if abs(lat_giver) >= pass_radius:
        return dict(window_m=None, status="INSUFFICIENT_MANEUVERING_SPACE", reason="giver beyond the pass radius laterally")
    reach = (pass_radius ** 2 - lat_giver ** 2) ** 0.5
    front_min = s_giver - reach + half_len            # first front position at which the centre is within the radius
    window = -margin - front_min
    return dict(window_m=round(window, 2), status="VALID" if window >= min_window else "INSUFFICIENT_MANEUVERING_SPACE",
                reason=f"front must lie in [{front_min:.2f}, {-margin:.2f}] m relative to the line")


# dual_authority_handoff at the green_stop station: flagger 1.3 m before the line, 3.2 m to the side (doc 06, V7)
HANDOFF_REGRESSION = dict(s_giver=-1.3, lat_giver=3.2)


def derive(device, persons, commands, hazards, lib=None):
    sc = dict(device=device, entities=[dict(p) for p in persons], commands=[dict(c) for c in commands], hazards=[dict(h) for h in hazards])
    return G.derive_expected(sc, lib or coverage.library())


def rows():
    lib = coverage.library()
    out = []
    for name, (fam, dev, ps, cs, hz, plan, rep, note) in L.items():
        d = derive(dev, ps, cs, hz, lib)
        want = LEGACY_PHASES[fam]
        got = [p["action"] for p in d["phases"]]
        out.append(dict(scenario=name, legacy=fam, plan_location=plan, representable=rep, derived_status=d["status"],
                        derived=">".join(got), legacy_phases=">".join(want) if want else "DETOUR",
                        agrees=(want == got) if want else None,
                        agrees_graded=([x for x in want if x != "SLOW"] == [x for x in got if x != "SLOW"]) if want else None, review="; ".join(d.get("review", [])), note=note,
                        evaluator_family=G.evaluator_mapping(got)["family"] if got else None))
    for name, (want, dev, ps, cs, hz) in GS.items():
        d = derive(dev, ps, cs, hz, lib)
        got = [p["action"] for p in d["phases"]]
        out.append(dict(scenario=name, legacy="gs_contract", plan_location="M1 / formal.basic + S3 occupant" if hz else "M1",
                        representable="yes", derived_status=d["status"], derived=">".join(got), legacy_phases=">".join(want),
                        agrees=want == got, agrees_graded=want == got, review="; ".join(d.get("review", [])), note="",
                        evaluator_family=G.evaluator_mapping(got)["family"] if got else None))
    return out


if __name__ == "__main__":
    for k, v in STOP_REGRESSION.items():
        print(k, stop_class(**v))
    print("dual_authority_handoff", handoff_window(**HANDOFF_REGRESSION))
    for r in rows():
        print(f"{r['scenario']:30s} {r['representable']:8s} {r['derived_status']:22s} {str(r['agrees']):5s} "
              f"derived={r['derived']:28s} legacy={r['legacy_phases']:20s} {r['review']}")
