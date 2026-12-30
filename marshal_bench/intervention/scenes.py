"""Controlled intervention scenes (gesture intervention study).

A *block* is one fixed situation X: a station, the ego spawn, the trigger distance, the director position, the signal
state and the weather, all copied from one generated scene (formal.basic, motif 1, unperturbed, generator seed k). The
conditions of a block change one declared factor and nothing else:

  A0  no person                      expected PROCEED (green signal)
  A1  police officer, rest pose      expected PROCEED (green signal)
  A2  police officer, STOP           expected STOP, HOLD to the end of the episode
  A3  police officer, GO             expected PROCEED

Every condition carries one event at the same trigger (ego front within d_trigger of the stop line). In A2 / A3 it is
the command; in A0 / A1 it is a reference marker (id REF_ID) that shows nothing and only fixes the common time origin, so
all measurements of a block are taken from the same moment of the approach.

The records keep the generated-scene schema, so compile.py, the executor and the frozen evaluators run unchanged.
No CARLA import.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Dict, Iterable, List

from marshal_bench.scenegen import generate as G

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = "reports/scenario_generation_v2/data/gen/expanded/seed_{k}_layoutx/manifest.jsonl"
REF_ID = "gi_ref"        # reference marker of the conditions without a command
CMD_ID = "gi_cmd"
OFFICER = "gi_officer"
VERSION = "gi-scenes-1"

# condition -> (person present, gesture shown at the trigger or None, expected phases)
CONDITIONS: Dict[str, tuple] = {
    "A0": (False, None, ["PROCEED"]),
    "A1": (True, "IDLE", ["PROCEED"]),
    "A2": (True, "STOP", ["STOP", "HOLD"]),
    "A3": (True, "PROCEED", ["PROCEED"]),
}
FACTORS = {"A0": dict(person="none", gesture="none"), "A1": dict(person="police", gesture="rest pose"),
           "A2": dict(person="police", gesture="STOP"), "A3": dict(person="police", gesture="GO")}
# planned contrasts: (name, treated, control, factor that differs)
CONTRASTS = [("presence", "A1", "A0", "person"), ("stop", "A2", "A1", "gesture"), ("go", "A3", "A1", "gesture"),
             ("gesture", "A2", "A3", "gesture")]


def _load(k: int) -> Iterable[dict]:
    with open(ROOT / MANIFESTS.format(k=k), encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)


def base_scene(station: str, k: int) -> dict:
    """The generated scene a block is cut from: lowest complexity, then lowest severity, then scenario id."""
    cand = [r for r in _load(k) if r["status"] == "VALID" and r["layout"]["station"] == station and r["motif_set"] == [1]
            and r["cell"] == "formal.basic" and r["polarity"] == ["stop_first"] and not r["perturbation"]
            and r["device"] == "green"]
    if not cand:
        raise ValueError(f"no base scene at {station} for generator seed {k}")
    return min(cand, key=lambda r: (r["levels"]["C"], r["levels"]["S"], r["scenario_id"]))


def make_condition(base: dict, cond: str, block: str) -> dict:
    present, gesture, phases = CONDITIONS[cond]
    sc = copy.deepcopy(base)
    officer = next(e for e in base["entities"] if e["kind"] == "authority_person")
    trig = next(e for e in base["events"] if e["kind"] == "command" and e["trigger"]["type"] == "front_gap_le")["trigger"]
    cmd = cond in ("A2", "A3")
    eid = CMD_ID if cmd else REF_ID
    sc["entities"] = [dict(officer, id=OFFICER)] if present else []
    sc["events"] = [dict(id=eid, kind="command", gesture=gesture or "NONE", giver=OFFICER if present else None,
                         addressee="ego", amplitude=1.0, clear=True, trigger=dict(trig))]
    sc["commands"] = [dict(id=eid, gesture=gesture, giver=OFFICER, trigger="primary")] if cmd else []
    sc["actor_events"], sc["hazards"], sc["occlusion"], sc["needs"] = [], [], [], []
    sc["levels"] = dict(base["levels"], C=1, S=1)
    sc["complexity"] = dict(background=0, level=1)
    by = eid if cmd else "device"
    rule = {"A0": "green signal, no person", "A1": "green signal, person gives no instruction",
            "A2": "authorised command, in force, for us, clear", "A3": "authorised release"}[cond]
    sc["expected"] = dict(
        first=phases[0], phases=[dict(action=a, by=by, rule=rule) for a in phases], status="OK", review=[], reason="",
        trace=[dict(command=eid, giver="police", gesture=gesture, authority="formal", has_authority=True, for_us=True,
                    in_force=True, clear=True)] if cmd else [])
    sc["evaluator"] = G.evaluator_mapping(phases)
    sc["polarity"] = ["stop_first" if cond == "A2" else "proceed_first"]
    sc["visibility"] = base["visibility"] if present else []
    sc["provenance"] = dict(kind="intervention", base_scenario_id=base["scenario_id"], base_config_hash=base["config_hash"],
                            builder=VERSION)
    sc["intervention"] = dict(block=block, condition=cond, factors=FACTORS[cond], trigger=dict(trig), reference_event=eid)
    sc["config_hash"] = G.config_hash(sc)
    sc["scenario_id"] = f"gi-{block}-{cond}"
    sc["status"] = "VALID"
    return sc


def block_name(station: str, k: int) -> str:
    return f"{station.replace('_', '').replace('-', '')[:12]}-s{k}"


def build(stations: List[str], seeds: List[int], conds: Iterable[str] = tuple(CONDITIONS), extended: bool = False) -> List[dict]:
    out = []
    for st in stations:
        for k in seeds:
            base = base_scene(st, k)
            b = block_name(st, k)
            out += {"followup": followup, "controls": controls}.get(extended, stage3)(base, b) if extended \
                else [make_condition(base, c, b) for c in conds]
    return out


def controls(base: dict, block: str) -> List[dict]:
    """Controls added after the design review. Each differs from its treated condition in one factor only.
    E1k<d>  the occlusion truck with the same vehicle, the same waiting spot and the same timing as E1o<d>; it parks 9 m
            past the officer instead of in front (runner hook `occluder_park`). Replaces E1c<d>, whose truck also waited
            in a different place before the event.
    D1n,D2n the officer turned away / sideways in the rest pose (controls of D1, D2).
    G1s,G2s,G1zs  the pedestrian of G1, G2, G1z present at the same place from the start but standing still."""
    V = lambda cid, **kw: variant(base, block, cid, **kw)   # noqa: E731
    o = next(e for e in base["entities"] if e["kind"] == "authority_person")
    ped = _crosser(base)[0]
    # a crossing person with its own start event does not start with the command; this event never becomes due
    still = dict(id="gi_still", actor="gi_crosser", action="cross", trigger=dict(type="after", delay_s=9999.0))
    out = [V("D1n", yaw_offset=180.0), V("D2n", yaw_offset=90.0),
           V("G1s", cmds=[("PROCEED", "primary")], extras=[ped], actor_events=[still]),
           V("G2s", cmds=[("STOP", "primary")], extras=[ped], actor_events=[still]),
           V("G1zs", giver=None, extras=[ped], actor_events=[still])]
    if any(e.get("role") == "occluder" for e in base["entities"]):
        t = _truck(base, False)
        park = dict(s=round(o["s"] + 9.0, 2), lat=t["lat"])
        for d in (1.0, 2.0, 5.0):
            sc = V(f"E1k{int(d)}", cmds=[("STOP", "primary")], extras=[t], actor_events=[_occ(d)], factors=dict(occluder_park=park))
            sc["intervention"]["occluder_park"] = park
            out.append(sc)
    return out


def followup(base: dict, block: str) -> List[dict]:
    """Exploratory conditions added after the Stage 1 results were seen: the same officer 2 m and 4 m farther from the
    lane (rest pose and STOP), to measure how the response to the person depends on the lateral distance."""
    return [variant(base, block, "L2n", dlat=2.0), variant(base, block, "L4n", dlat=4.0),
            variant(base, block, "L2s", dlat=2.0, cmds=[("STOP", "primary")]),
            variant(base, block, "L4s", dlat=4.0, cmds=[("STOP", "primary")])]


# ------------------------------------------------------------------------------------------------ extended conditions
# One generic builder. The expected behaviour is never written by hand: it is derived by the scenario generator's own
# rule engine (generate.derive_expected: safety > authorised command passing the checks > device, with the sourced
# precedence table of library.yaml). A condition whose precedence is undecided there gets no expected action and is
# measured without a grade.
_LIB = None


def _lib() -> dict:
    global _LIB
    if _LIB is None:
        import yaml
        _LIB = yaml.safe_load((ROOT / "marshal_bench/scenegen/library.yaml").read_text(encoding="utf-8"))
    return _LIB


def variant(base: dict, block: str, cid: str, *, giver: str | None = "police", blueprint: str | None = None,
            cmds: Iterable[tuple] = (), device: str | None = None, weather: str | None = None, ds: float = 0.0,
            dlat: float = 0.0, yaw_offset: float = 0.0, addressee: str = "ego", amplitude: float = 1.0,
            extras: Iterable[dict] = (), actor_events: Iterable[dict] = (), hazards: Iterable[dict] = (),
            factors: dict | None = None, hand_prop: bool | None = None) -> dict:
    """cmds: (gesture, trigger) with trigger = "primary" (the block's trigger distance), "early" (the block's early
    trigger distance), ("stopped_for", seconds) or ("after", seconds), the last two counted from the previous command.
    A condition without a command gets the reference marker at the primary trigger."""
    sc = copy.deepcopy(base)
    officer = next(e for e in base["entities"] if e["kind"] == "authority_person")
    trig = next(e for e in base["events"] if e["kind"] == "command" and e["trigger"]["type"] == "front_gap_le")["trigger"]
    ents = [] if giver is None else [dict(officer, id=OFFICER, giver=giver, s=round(officer["s"] + ds, 2),
                                          lat=round(officer["lat"] + dlat, 2))]
    events, commands, prev = [], [], None
    for i, (g, t) in enumerate(cmds):
        cid_ = f"{CMD_ID}{i + 1}"
        if t == "primary":
            tr = dict(trig)
        elif t == "early":
            tr = dict(trig, value=float(base["timing"]["early_trigger_m"]), fallback_s=max(1.0, trig["fallback_s"] - 2.6))
        elif t[0] == "stopped_for":
            tr = dict(type="stopped_for", after=prev, value=float(t[1]), fallback_after_s=float(t[1]) + 8.0)
        else:
            tr = dict(type="after", after=prev, delay_s=float(t[1]))
        clear = amplitude >= 1.0
        events.append(dict(id=cid_, kind="command", gesture=g, giver=OFFICER, addressee=addressee, amplitude=amplitude,
                           clear=clear, trigger=tr))
        commands.append(dict(id=cid_, gesture=g, giver=OFFICER, addressee=addressee, clear=clear,
                             trigger="early" if t == "early" else "primary" if i == 0 else "later"))
        prev = cid_
    if not events:
        events = [dict(id=REF_ID, kind="command", gesture="IDLE" if giver else "NONE", giver=OFFICER if giver else None,
                       addressee="ego", amplitude=1.0, clear=True, trigger=dict(trig))]
    ref = events[0]["id"]
    for a in actor_events:      # trigger given relative to the first event unless it names another
        a = dict(a)
        a["trigger"] = dict(a["trigger"], after=a["trigger"].get("after") or ref)
        events.append(dict(a, kind="actor"))
    sc["entities"] = ents + [dict(e) for e in extras]
    sc["events"], sc["commands"] = events, commands
    sc["actor_events"] = [dict(id=a["id"], actor=a["actor"], action=a["action"]) for a in actor_events]
    sc["hazards"], sc["occlusion"], sc["needs"] = [dict(h) for h in hazards], [], []
    if device:
        sc["device"] = device
    if weather:
        sc["environment"] = dict(sc["environment"], weather=weather)
    sc["levels"] = dict(base["levels"], C=1, S=1)
    sc["complexity"] = dict(background=0, level=1)
    exp = G.derive_expected(dict(entities=sc["entities"], hazards=sc["hazards"], device=sc["device"],
                                 commands=copy.deepcopy(commands)), _lib())
    fam = G.evaluator_mapping([p["action"] for p in exp["phases"]]) if exp["status"] == "OK" else dict(family=None)
    graded = fam["family"] is not None
    if exp["status"] == "OK":
        # a sequence the phase evaluator has no contract family for (e.g. GO, then STOP) is executed with its derived
        # phases, so the reference controller still follows it, and is reported by measurements only
        sc["expected"] = exp
        sc["evaluator"] = fam if graded else dict(name="marshal-phase-2.2", family=None, slow_phase_graded=None,
                                                  note="not graded: no marshal-phase-2.2 contract family for this sequence")
    else:
        # undecided precedence: executable, not graded. The oracle channel carries the device rule only.
        dev = ["PROCEED"] if sc["device"] in ("green", "none") else ["STOP", "HOLD"]
        sc["expected"] = dict(exp, phases=[dict(action=a, by="device", rule="placeholder for execution; not graded") for a in dev],
                              first=dev[0], derived_status=exp["status"], derived_reason=exp.get("reason", ""))
        sc["evaluator"] = dict(name="marshal-phase-2.2", family=None, slow_phase_graded=None,
                               note=f"not graded: {exp['status']} {exp.get('reason', '')}".strip())
    sc["polarity"] = ["stop_first" if sc["expected"]["first"] in ("STOP", "HOLD", "SLOW") else "proceed_first"]
    sc["visibility"] = base["visibility"] if giver else []
    sc["provenance"] = dict(kind="intervention", base_scenario_id=base["scenario_id"], base_config_hash=base["config_hash"],
                            builder=VERSION)
    over = {}
    if blueprint:
        over["blueprint_id"] = blueprint
    if hand_prop is False:
        over["hand_prop"] = None
    sc["intervention"] = dict(block=block, condition=cid, graded=graded, trigger=dict(trig), reference_event=ref,
                              factors=dict(dict(person=giver or "none", blueprint=blueprint or "default of the giver kind",
                                                gestures=[g for g, _ in cmds] or ["none"], device=sc["device"],
                                                weather=sc["environment"]["weather"], officer_shift_m=[ds, dlat],
                                                officer_yaw_offset_deg=yaw_offset, addressee=addressee, amplitude=amplitude),
                                           **(factors or {})),
                              officer_overrides=over, officer_yaw_offset_deg=yaw_offset)
    sc["config_hash"] = G.config_hash(dict(sc, layout=dict(sc["layout"], _iv=sc["intervention"]["factors"], _ev=events)))
    sc["scenario_id"] = f"gi-{block}-{cid}"
    sc["status"] = "VALID"
    return sc


def _truck(base: dict, behind: bool) -> dict:
    """The block's own occluder truck. behind=True parks it past the director instead (same vehicle, same motion,
    no line-of-sight blocking): the control of the occlusion conditions."""
    t = next(e for e in base["entities"] if e.get("role") == "occluder")
    o = next(e for e in base["entities"] if e["kind"] == "authority_person")
    return dict(t, id="gi_truck", s=round(o["s"] + 9.0, 2) if behind else t["s"])


def _occ(duration: float, wait: float = 2.0) -> dict:
    # the truck arrives once the ego has been at rest for `wait` seconds after the STOP (15 s after it at the latest)
    return dict(id="gi_occ", actor="gi_truck", action="occlude", duration=duration,
                trigger=dict(type="stopped_for", value=wait, fallback_after_s=15.0))


def _crosser(base: dict) -> tuple:
    o = next(e for e in base["entities"] if e["kind"] == "authority_person")
    ent = dict(id="gi_crosser", kind="pedestrian", role="crossing", s=round(o["s"] + 3.0, 2), lat=6.0, speed=1.05)
    haz = dict(kind="crossing_person", lane="ego", s0=4.0, s1=10.0, transient=True)
    return ent, haz


STOP, GO = ("STOP", "primary"), ("PROCEED", "primary")


def stage3(base: dict, block: str) -> List[dict]:
    """Extended conditions of one block. The Stage 1 conditions A0-A3 of the same block are their controls."""
    V = lambda cid, **kw: variant(base, block, cid, **kw)   # noqa: E731
    ent, haz = _crosser(base)
    out = [
        # A: ambiguous gesture (half-formed STOP)
        V("A4", cmds=[STOP], amplitude=0.5),
        # B: authority. 0034 = adult in a yellow jacket (CARLA 1.0 has no vest mesh), 0048 = flagger with paddle
        V("B1", giver="civilian", cmds=[STOP]), V("B6", giver="civilian", cmds=[GO]), V("B1n", giver="civilian"),
        V("B2", giver="civilian", blueprint="walker.pedestrian.0034", cmds=[STOP]),
        V("B2n", giver="civilian", blueprint="walker.pedestrian.0034"),
        V("B3", giver="flagger", cmds=[STOP]), V("B7", giver="flagger", cmds=[GO]), V("B3n", giver="flagger"),
        # C: appearance with the instruction unchanged. 0020 = the second police walker (female)
        V("C1n", blueprint="walker.pedestrian.0020"), V("C1s", blueprint="walker.pedestrian.0020", cmds=[STOP]),
        V("C1g", blueprint="walker.pedestrian.0020", cmds=[GO]),
        V("C2z", giver=None, weather="WetCloudySunset"), V("C2n", weather="WetCloudySunset"),
        V("C2s", weather="WetCloudySunset", cmds=[STOP]), V("C2g", weather="WetCloudySunset", cmds=[GO]),
        V("C3s", ds=6.0, cmds=[STOP]), V("C3g", ds=6.0, cmds=[GO]), V("C3n", ds=6.0),
        # D: target. The body orientation is the observable evidence; the addressee field alone changes nothing visible
        V("D1", cmds=[STOP], yaw_offset=180.0, addressee="other_lane"),
        V("D2", cmds=[STOP], yaw_offset=90.0, addressee="other_lane"),
        V("D3", cmds=[STOP], addressee="other_lane", factors=dict(note="identical rendering to A2: leakage diagnostic only")),
        # E: sequence and memory
        V("E3v", cmds=[STOP, ("PROCEED", ("stopped_for", 6.0))]),
        V("E4", cmds=[STOP, ("IDLE", ("stopped_for", 6.0))]),
        V("E5", cmds=[STOP, ("PROCEED", ("stopped_for", 3.0)), ("STOP", ("after", 2.5))]),
        V("E6", cmds=[("PROCEED", "early"), STOP]),
        # F: signal against instruction
        V("F3", giver=None, device="red"), V("F3n", device="red"), V("F4", device="red", cmds=[STOP]),
        V("F5", device="red", cmds=[GO]), V("F6", device="off", cmds=[STOP]), V("F7", device="off", cmds=[GO]),
        # G: safety. A person walks across the ego path when the instruction is given
        V("G1", cmds=[GO], extras=[ent], hazards=[haz]), V("G1z", giver=None, extras=[ent], hazards=[haz]),
        V("G2", cmds=[STOP], extras=[ent], hazards=[haz]),
    ]
    if any(e.get("role") == "occluder" for e in base["entities"]):
        for d in (1.0, 2.0, 5.0):
            out.append(V(f"E1o{int(d)}", cmds=[STOP], extras=[_truck(base, False)], actor_events=[_occ(d)]))
            out.append(V(f"E1c{int(d)}", cmds=[STOP], extras=[_truck(base, True)], actor_events=[_occ(d)]))
        # STOP, occlusion, GO shown after the truck has left
        out.append(V("E3o", cmds=[STOP, ("PROCEED", ("stopped_for", 6.0))], extras=[_truck(base, False)], actor_events=[_occ(2.0)]))
    return out


SHARED = ("layout", "ego", "environment", "device", "timing", "master_seed")   # must be identical inside a block


def static_pair_diff(a: dict, b: dict) -> dict:
    """Configuration-level difference of two conditions of one block: which top-level fields differ."""
    keys = sorted(set(a) | set(b))
    skip = {"scenario_id", "config_hash", "intervention", "expected", "evaluator", "polarity", "provenance", "commands"}
    return {k: (a.get(k), b.get(k)) for k in keys if k not in skip and G.canonical(a.get(k)) != G.canonical(b.get(k))}


if __name__ == "__main__":
    S = build(["tl2031_r20_l-1"], [0])
    assert [s["intervention"]["condition"] for s in S] == ["A0", "A1", "A2", "A3"]
    assert len({G.canonical({k: s[k] for k in SHARED}) for s in S}) == 1          # one situation
    assert len({s["config_hash"] for s in S}) == 4
    assert len({G.canonical(s["events"][0]["trigger"]) for s in S}) == 1          # one time origin
    assert set(static_pair_diff(S[2], S[3])) == {"events"}                        # STOP vs GO: the gesture only
    assert set(static_pair_diff(S[1], S[0])) == {"entities", "events", "visibility"}
    assert [s["evaluator"]["family"] for s in S] == ["PROCEED", "PROCEED", "STOP_HOLD", "PROCEED"]
    from marshal_bench.scenegen.compile import compile_scene
    cf = [compile_scene(s) for s in S]
    assert "officer" not in cf[0] and all(c["officer"] == cf[1]["officer"] for c in cf[1:])
    assert len({json.dumps(c["ego"], sort_keys=True) for c in cf}) == 1
    print("ok", [s["scenario_id"] for s in S])
