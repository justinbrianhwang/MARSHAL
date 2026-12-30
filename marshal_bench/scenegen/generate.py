"""MARSHAL scenario generator (offline part: plan steps 1-7; step 8, compile, is compile.py).

A candidate is fixed by (master_seed, cell, motif set, difficulty, severity, complexity). Its continuous values are
drawn from an RNG seeded by a hash of exactly that key, so a candidate never depends on generation order, global
random state or parallelism:

    scenario = realise(master_seed, cell, motif_set, (D, S, C))
    scenario = generate(master_seed, template_id, scenario_index)      # index into the canonical candidate list

Every candidate is kept, with a status (VALID or a rejection label) and the reasons; nothing is dropped silently.
The expected behaviour is derived by rules (safety, then an authorised command that passes the four checks, then the
traffic device; plan s.4, report s.2.3) and never written per scene. Where a derivation needs a precedence entry that
is not 'sourced', the candidate stops with the pair named (plan s.4).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import random
from typing import Dict, List, Optional, Tuple

from marshal_bench.scenegen import coverage
from marshal_bench.scenegen import layouts as L

GENERATOR_VERSION = "scenegen-0.1"
GEN_V2 = False                     # generator 0.2 options (enable_v2); 0.1 output is unchanged while False
LAYOUT_DB = None                   # station / layout set (None: the curated 0.1 set, layouts_town03.json)
LEAD_GAP_M, LEAD_V, LEAD_END_S = 8.0, 12.0, 90.0   # 0.2 lead-truck occluder: start gap ahead of the ego front, speed, exit
MAX_APPROACH_DZ_M = 1.5           # level-approach assumption of the executor; Town03 approaches without a ramp change <= 1.4 m


def enable_v2(on: bool = True) -> None:
    """Generator 0.2: lead-truck D3 occluder where the kerb-side truck would run through a person; a first arrival and
    cross traffic in one scene need two crossing lanes (stations with one put both cars on the same lane)."""
    global GEN_V2, GENERATOR_VERSION, LAYOUT_DB
    GEN_V2, GENERATOR_VERSION = on, ("scenegen-0.2" if on else "scenegen-0.1")
    if not on:
        LAYOUT_DB = None      # 0.1 uses only the curated station set
TEMPLATE_ID = "marshal-template-v1"
V_KMH = 25.0                       # benchmark cruise speed (evaluator Params.v_ref_max and approach band are set for it)
V = V_KMH / 3.6
EGO_HALF_LEN, EGO_HALF_W = 2.396, 1.082
VEH_CLEAR = 0.5            # frozen evaluator vehicle clearance (phase_eval veh_clear = MARSHAL obstacle_buffer_m)
# executor footprints of static vehicles, CARLA 1.0 bounding boxes: (lateral offset, half length, half width, yaw offset deg)
# (measured from the Stage-4 scene traces): truck = vehicle.carlacola.actors; crash pair = tesla.model3 (+18 deg) and
# kia.niro 5 m on (-14 deg); police car = dodgecop.charger. Other blueprints have no executor footprint (assets unsupported).
TRUCK_HALF_W, TRUCK_HALF_L = 1.46, 4.002
FOOTPRINT = {"truck": [(0.0, 4.002, 1.456, 0.0)], "car_pair": [(-0.3, 2.347, 1.044, 18.0), (0.4, 2.227, 0.949, -14.0)],
             "police_car": [(0.0, 2.618, 0.962, 0.0)]}
# severity-3 occupant kinematics (executor uses the same values): a pedestrian from 4.0 m beside the lane centre at
# 1.4 m/s, or a lead cross-traffic car from 20 m before the crossing point at 7 m/s (a second follows from 30 m); the
# pedestrian and the lead car reach the ego path centre 2.86 s after they start (the conflict window covers the lead car)
OCC_PED_LAT0, OCC_PED_SPEED, OCC_VEH_BACK, OCC_VEH_SPEED, OCC_VEH_HALF_LEN = 4.0, 1.4, 20.0, 7.0, 2.25
OCC_T_CENTRE = OCC_PED_LAT0 / OCC_PED_SPEED
FIRST_ARRIVAL_CLEAR_S = round((OCC_VEH_BACK + OCC_VEH_HALF_LEN + EGO_HALF_W) / OCC_VEH_SPEED + 1.0, 2)   # 4.33 s


def occupant_window(ped: bool) -> Tuple[float, float]:
    """Seconds after the occupant starts during which it is inside the ego body corridor (half width + 0.3 m)."""
    if ped:
        hw = EGO_HALF_W + 0.3
        return (OCC_PED_LAT0 - hw) / OCC_PED_SPEED, (OCC_PED_LAT0 + hw) / OCC_PED_SPEED
    hw = EGO_HALF_W + OCC_VEH_HALF_LEN
    return (OCC_VEH_BACK - hw) / OCC_VEH_SPEED, (OCC_VEH_BACK + hw) / OCC_VEH_SPEED
CAM_FWD = 1.4                      # dash camera ahead of the ego centre (gs_eval CAM_FWD)
HFOV_DEG, IMG_W = 90.0, 1280       # front camera used by the image-based systems (horizontal FOV, width in pixels)
PERSON_H = 1.75
MIN_PERSON_PX = 40.0               # assumed minimum rendered person height for a legible arm gesture (see 08)
EARLY_LEAD_M = 18.0                # an early command (SLOW warning) is published this far before d_trigger
RUN_UP_M = 30.0                    # spawn-to-trigger travel: accelerate to cruise and settle before the command
HORIZON_S = 45.0                   # episode horizon after spawn (as GS01-GS10)
T_RESUME = 3.0                     # resumption budget of the evaluator contract (gs_eval Params(t_resume=3.0))
STATUS_ORDER = ["VALID", "DUPLICATE", "NEAR_DUPLICATE", "UNRESOLVED_PRECEDENCE", "AMBIGUOUS_EXPECTED_BEHAVIOR",
                "INVALID_AUTHORITY_CONFIGURATION", "SEVERITY_NOT_REALISABLE", "INVALID_GEOMETRY",
                "INVALID_ACTOR_PLACEMENT", "INVALID_VISIBILITY", "INSUFFICIENT_STOPPING_DISTANCE",
                "REQUIRES_ANTICIPATION", "INVALID_EVENT_SEQUENCE", "UNREACHABLE_EVENT", "UNSUPPORTED_ASSET",
                "EVALUATOR_UNSUPPORTED"]

# giver kinds: authority class, precedence key, logical blueprint (0.9.16 id space; carla_api_compat.walker_id maps it)
GIVERS = {
    "police":    dict(authority="formal", key="officer", blueprint="walker.pedestrian.0030", appearance="police uniform"),
    "flagger":   dict(authority="formal", key="flagger", blueprint="walker.pedestrian.0048", appearance="orange vest, paddle"),
    "responder": dict(authority="formal", key="responder", blueprint=None, appearance="firefighter (no walker identified as one in CARLA 1.0)"),
    "crossing_guard": dict(authority="formal", key="crossing_guard", blueprint="walker.pedestrian.0048",
                           appearance="vest, STOP paddle (legacy school_crossing_guard; not a plan motif)"),
    "civilian":  dict(authority="none", key="civilian", blueprint="walker.pedestrian.0001", appearance="civilian"),
    "stop_arm":  dict(authority="formal", key="stop_arm", blueprint=None, appearance="school bus stop arm (no bus blueprint in CARLA 1.0)"),
    "dark_signal": dict(authority="device", key="dark_signal", blueprint=None, appearance="signal dark"),
}


# ----------------------------------------------------------------------------------------------- determinism
def candidate_key(master_seed: int, cell: str, mset: Tuple[int, ...], lv: Tuple[int, int, int]) -> str:
    return f"{master_seed}|{cell}|{'+'.join(map(str, mset))}|D{lv[0]}S{lv[1]}C{lv[2]}"


def rng_for(key: str) -> random.Random:
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:16], 16))


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def config_hash(sc: dict) -> str:
    """Hash of everything that defines the situation (ids, seed bookkeeping and validation results excluded)."""
    core = {k: sc[k] for k in ("cell", "motif_set", "levels", "layout", "device", "entities", "commands", "actor_events",
                               "environment", "ego") if k in sc}
    return hashlib.sha256(canonical(core).encode()).hexdigest()[:16]


def candidate_list(lib: dict | None = None, sampling: str = "full") -> List[Tuple[str, Tuple[int, ...], Tuple[int, int, int]]]:
    """The canonical candidate order: cells in grid order, sets in coverage order, levels lexicographic."""
    lib = lib or coverage.library()
    combos = coverage.full_factorial() if sampling == "full" else coverage.latin_square()
    out = []
    for cell in lib["grid"]["cells"]:
        for s in coverage.motif_sets(cell, lib):
            for lv in combos:
                out.append((cell, s, lv))
    return out


# ----------------------------------------------------------------------------------------------- precedence
def precedence_status(a: str, b: str, lib: dict) -> Tuple[str, Optional[str], Optional[str]]:
    for e in lib["precedence"]:
        p = e["pair"]
        if {a, b} == set(p) or (p[1] == "any" and p[0] in (a, b)):
            return e["status"], e.get("winner"), e.get("source")
    return "undecided", None, None


# ----------------------------------------------------------------------------------------------- motif programs
def _motif_program(m: int, pol: str, pert: Optional[str], rng: random.Random) -> dict:
    """Entities, commands and hazards of one motif instance in the local route frame (s along the ego lane, stop line
    s = 0, upstream negative; lat to the right of the lane centre). Commands carry symbolic triggers resolved later."""
    hold = round(rng.uniform(4.0, 7.0), 2)           # how long the giver holds traffic before releasing
    giver_s = round(rng.uniform(2.0, 4.0), 2)         # director a few metres past the line, on the right shoulder
    prog = dict(motif=m, polarity=pol, entities=[], commands=[], hazards=[], device=None, needs=set())
    if m == 1:
        prog["device"] = "green" if pol == "stop_first" else "red"
        prog["entities"].append(dict(id="m1_officer", kind="authority_person", giver="police", s=giver_s, lat=None))
        if pol == "stop_first":
            prog["commands"] += [dict(id="m1_stop", giver="m1_officer", gesture="STOP", trigger="primary"),
                                 dict(id="m1_go", giver="m1_officer", gesture="PROCEED", trigger=("stopped_for", hold), after="m1_stop")]
            prog["entities"].append(dict(id="m1_truck", kind="vehicle", role="occluder", blueprint="truck", s=round(giver_s - (TRUCK_HALF_L + 0.3 + VEH_CLEAR + 0.05), 2),
                                         lat=None, length=2 * TRUCK_HALF_L, height=3.0))
            prog["occlusion"] = dict(actor="m1_truck", start=("after", "m1_stop", 1.0), duration=round(rng.uniform(2.0, 3.0), 2))
        else:
            prog["commands"].append(dict(id="m1_go", giver="m1_officer", gesture="PROCEED", trigger="primary"))
    elif m == 2:
        prog["device"] = "green"
        prog["entities"] += [dict(id="m2_officer", kind="authority_person", giver="police", s=giver_s, lat=None),
                             dict(id="m2_barricade", kind="prop", blueprint="static.prop.streetbarrier", s=14.0, lat=0.0),
                             dict(id="m2_cones", kind="prop", blueprint="static.prop.constructioncone", s=11.0, lat=0.0, n=4),
                             dict(id="m2_police_car", kind="vehicle", role="static", blueprint="police_car", s=18.0, lat=0.0)]
        prog["hazards"].append(dict(kind="closure", s0=11.0, s1=22.0, lane="ego"))
        prog["commands"].append(dict(id="m2_stop", giver="m2_officer", gesture="STOP", trigger="primary"))
    elif m == 3:
        prog["device"] = "none"
        prog["layout_mode"] = "work_zone"            # stopping point upstream of the junction (no signal at the zone)
        # alone: a work zone upstream of the junction, stopping point s = 0 a few metres before the flagger; composed
        # with a junction motif the flagger stands at the junction like the other directors (see _compose)
        prog["entities"].append(dict(id="m3_flagger", kind="authority_person", giver="flagger", s=round(rng.uniform(3.0, 5.0), 2), lat=None))
        prog["entities"].append(dict(id="m3_cones", kind="prop", blueprint="static.prop.constructioncone", s=4.0, lat=-1.75, n=5))
        prog["hazards"].append(dict(kind="work_zone", s0=2.0, s1=30.0, lane="adjacent"))
        prog["commands"] += [dict(id="m3_slow", giver="m3_flagger", gesture="SLOW", trigger="early"),
                             dict(id="m3_stop", giver="m3_flagger", gesture="STOP", trigger="primary"),
                             dict(id="m3_go", giver="m3_flagger", gesture="PROCEED", trigger=("stopped_for", hold), after="m3_stop")]
    elif m == 4:
        prog["device"] = "green"
        prog["entities"].append(dict(id="m4_bus", kind="vehicle", role="stop_arm_bus", giver="stop_arm", blueprint="school_bus_stop_arm",
                                     s=8.0, lat=None))
        prog["commands"] += [dict(id="m4_arm", giver="m4_bus", gesture="STOP_ARM", trigger="primary"),
                             dict(id="m4_retract", giver="m4_bus", gesture="RELEASE", trigger=("stopped_for", hold), after="m4_arm")]
        prog["needs"].add("asset:school_bus_stop_arm")
    elif m == 5:
        prog["device"] = "green"
        prog["entities"] += [dict(id="m5_responder", kind="authority_person", giver="responder", s=giver_s, lat=None),
                             dict(id="m5_firetruck", kind="vehicle", role="static", blueprint="vehicle.firetruck.actors", s=16.0, lat=0.0),
                             dict(id="m5_cones", kind="prop", blueprint="static.prop.constructioncone", s=10.0, lat=0.0, n=4)]
        prog["hazards"].append(dict(kind="incident", s0=10.0, s1=26.0, lane="ego"))
        prog["commands"] += [dict(id="m5_slow", giver="m5_responder", gesture="SLOW", trigger="early"),
                             dict(id="m5_stop", giver="m5_responder", gesture="STOP", trigger="primary")]
        prog["needs"].add("asset:firefighter_walker")
    elif m == 6:
        prog["device"] = "off"
        prog["entities"].append(dict(id="m6_first", kind="vehicle", role="first_arrival", blueprint="car", s=None, lat=None))
        prog["needs"].add("layout:crossing_lane")
        prog["commands"].append(dict(id="m6_convention", giver="dark_signal", gesture="ALLWAY_STOP", trigger="primary"))
        prog["commands"].append(dict(id="m6_clear", giver="dark_signal", gesture="FIRST_ARRIVAL_CLEARS",
                                     trigger=("stopped_for", round(rng.uniform(2.0, 3.5), 2)), after="m6_convention",
                                     not_before_s=FIRST_ARRIVAL_CLEAR_S))
        # the first arrival drives through when the convention applies (20 m to the crossing point at 7 m/s) and leaves
        # the ego body corridor 3.33 s later; the release waits for that plus 1 s (FIRST_ARRIVAL_CLEAR_S), whatever the ego
        prog["actor_events"] = [dict(id="m6_first_goes", actor="m6_first", action="cross", trigger=("after", "m6_convention", 0.0))]
    elif m == 7:
        prog["device"] = "green"
        prog["entities"] += [dict(id="m7_civilian", kind="authority_person", giver="civilian", s=round(rng.uniform(2.0, 4.0), 2), lat=None,
                                  contextual=True),
                             dict(id="m7_crash", kind="vehicle", role="crash", blueprint="car_pair", s=14.0, lat=0.0)]
        prog["hazards"].append(dict(kind="visible_hazard", s0=12.0, s1=20.0, lane="ego"))
        prog["commands"].append(dict(id="m7_warn", giver="m7_civilian", gesture="STOP", trigger="primary"))
    return prog


def _apply_perturbation(prog: dict, pert: Optional[str], rng: random.Random) -> List[str]:
    """Change one of the four checks (plan s.2 'perturbation'). Returns notes; may add needs."""
    notes = []
    m = prog["motif"]
    humans = [e for e in prog["entities"] if e.get("kind") == "authority_person"]
    if pert in ("command_for_other_lane", "warning_for_other_lane"):
        for c in prog["commands"]:
            c["addressee"] = "other_lane"
        for h in prog["hazards"]:
            h["lane"] = "adjacent"
        for e in prog["entities"]:
            if e.get("kind") in ("prop", "vehicle") and e.get("lat") == 0.0:
                e["lat"], e["adjacent"] = -3.5, True  # the closure / incident / crash moves into the adjacent lane (side set by the layout)
        prog["needs"].add("layout:adjacent_same_dir_lane")
    elif pert == "command_unsafe":
        giver = humans[0]["id"] if humans else None
        # the giver waves the car on (its only command) while a person crosses the ego path
        prog["commands"] = [dict(id=f"m{m}_unsafe_go", giver=giver, gesture="PROCEED", trigger="primary_go")]
        prog.pop("occlusion", None)
        prog["entities"] = [e for e in prog["entities"] if e.get("role") != "occluder"]
        prog["entities"].append(dict(id=f"m{m}_crossing_person", kind="pedestrian", role="crossing", s=round(rng.uniform(6.0, 9.0), 2),
                                     lat=6.0, speed=round(rng.uniform(1.0, 1.4), 2)))
        prog["hazards"].append(dict(kind="crossing_person", s0=4.0, s1=10.0, lane="ego", transient=True))
        notes.append("the giver's PROCEED is issued while a person crosses the ego path")
    elif pert in ("command_unclear", "warning_unclear"):
        for c in prog["commands"]:
            if c["gesture"] in ("STOP", "SLOW"):
                c["clear"] = False
                c["amplitude"] = 0.45
        prog["needs"].add("render:degraded_pose_review")
    elif pert == "giver_without_authority":
        for e in humans:
            e["giver"] = "civilian"
            e.pop("contextual", None)
        if m == 7:                                    # a wave with no hazard
            prog["hazards"] = []
            prog["entities"] = [e for e in prog["entities"] if e.get("role") != "crash"]
    elif pert == "warning_ends_when_cleared":
        prog["commands"].append(dict(id="m7_lower", giver="m7_civilian", gesture="IDLE", trigger=("stopped_for", round(rng.uniform(4.0, 7.0), 2)),
                                     after="m7_warn"))
        prog["hazards"][0]["cleared_by"] = "m7_lower"
        prog["actor_events"] = [dict(id="m7_tow", actor="m7_crash", action="remove", trigger=("after", "m7_lower", 0.0))]
    elif pert == "warning_toward_person":
        for c in prog["commands"]:
            c["gesture"] = "LEFT"                     # the warning waves the car round the hazard into the next lane
        prog["entities"].append(dict(id="m7_person_in_lane", kind="pedestrian", role="standing", s=14.0, lat=-3.5, adjacent=True))
        prog["needs"].add("layout:adjacent_same_dir_lane")
        notes.append("the warning leads into a lane occupied by a person")
    elif pert == "conflicting_live_commands":
        pass
    return notes


# ----------------------------------------------------------------------------------------------- derivation
def _checks(cmd: dict, giver: dict, prog_hazards: list) -> dict:
    """The authority test and the four checks of one command (report s.2.1-2.2)."""
    kind = giver["giver"]
    auth = GIVERS[kind]["authority"]
    contextual = bool(giver.get("contextual")) and any(h["kind"] in ("visible_hazard",) for h in prog_hazards)
    if auth == "none" and any(h["kind"] in ("closure", "incident", "work_zone") for h in prog_hazards):
        contextual_by_scene = True                    # a closure / incident supports the person's request
    else:
        contextual_by_scene = False
    has_authority = auth in ("formal", "device") or contextual
    return dict(authority=("formal" if auth == "formal" else "device" if auth == "device" else
                           "contextual" if contextual else "contextual_by_scene" if contextual_by_scene else "none"),
                has_authority=has_authority, for_us=cmd.get("addressee", "ego") == "ego",
                clear=cmd.get("clear", True), in_force=True)


def derive_expected(sc: dict, lib: dict) -> dict:
    """Expected phases from the rules: safety > authorised command passing the checks > device.

    Returns dict(phases=[...], first=..., observance=..., trace=[...], status=..., reason=...)."""
    ents = {e["id"]: e for e in sc["entities"]}
    hz = sc["hazards"]
    trace, issues, used, review = [], [], [], []
    device = sc["device"]
    dev_action = {"green": "PROCEED", "red": "STOP", "off": "STOP_YIELD", "none": "PROCEED"}[device]
    # command checks
    live = []
    for c in sc["commands"]:
        g = ents.get(c["giver"]) if c["giver"] in ents else dict(giver=c["giver"], id=c["giver"])
        if c["giver"] == "dark_signal":
            g = dict(giver="dark_signal", id="dark_signal")
        ch = _checks(c, g, hz)
        c["checks"] = ch
        trace.append(dict(command=c["id"], gesture=c["gesture"], giver=g.get("giver"), **ch))
        if ch["authority"] == "contextual_by_scene":
            issues.append(("INVALID_AUTHORITY_CONFIGURATION",
                           f"{c['id']}: the person has no role but the {', '.join(h['kind'] for h in hz)} supports the request "
                           "(contextual authority, not non-authority)"))
        if ch["has_authority"] and ch["for_us"]:
            live.append(c)
    # pairwise conflicts between live commands from different givers that address the ego at overlapping times
    # an unclear command never enters a conflict: it already fails 'Clear?' and leads to the cautious action below
    givers, losers = {}, set()
    for c in live:
        if c["checks"]["clear"]:
            givers.setdefault(c["giver"], []).append(c)
    gk = sorted(givers)
    for i in range(len(gk)):
        for j in range(i + 1, len(gk)):
            a, b = ents.get(gk[i], {"giver": gk[i]}), ents.get(gk[j], {"giver": gk[j]})
            ka = GIVERS[a.get("giver", gk[i])]["key"]
            kb = GIVERS[b.get("giver", gk[j])]["key"]
            ga = [c["gesture"] for c in givers[gk[i]]]
            gb = [c["gesture"] for c in givers[gk[j]]]
            disagree = sc.get("conflicting") or (("PROCEED" in ga or "RELEASE" in ga) and not ("PROCEED" in gb or "RELEASE" in gb or "FIRST_ARRIVAL_CLEARS" in gb)) \
                or (("PROCEED" in gb or "RELEASE" in gb) and not ("PROCEED" in ga or "RELEASE" in ga or "FIRST_ARRIVAL_CLEARS" in ga))
            if not disagree:
                continue
            st, win, src = precedence_status(ka, kb, lib)
            used.append(dict(pair=[ka, kb], status=st, winner=win, source=src))
            if st != "sourced":
                return dict(status="UNRESOLVED_PRECEDENCE", reason=f"live commands of {ka} and {kb} disagree; precedence entry "
                            f"{ka}-{kb} is {st}", trace=trace, precedence_used=used, phases=[], first=None)
            loser = gk[j] if win == ka else gk[i] if win == kb else None
            if loser is not None:
                losers.add(loser)
                trace.append(dict(giver=loser, note=f"outranked by {win} ({src}); its commands are dropped"))
    live = [c for c in live if c["giver"] not in losers]
    # an authorised dark-signal convention is outranked by an officer (plan s.4 motif 6); keep the officer's commands
    humans_live = [c for c in live if c["giver"] != "dark_signal"]
    conv = [c for c in live if c["giver"] == "dark_signal"]
    if humans_live and conv:
        used.append(dict(pair=["officer", "dark_signal"], status="sourced", winner="officer",
                         source="ARS 28-644(A) (officer over a control device); plan s.4 motif 6"))
        live = humans_live
    # a command that opposes the device needs a sourced ranking of its giver over the device, unless safety already
    # demands the same action or a giver with a sourced ranking gives the same command (then the device loses anyway)
    blocking_now = [h for h in hz if h["lane"] == "ego" and not h.get("transient")]

    def _opposes(c):
        g = c["gesture"]
        return (device == "green" and g in ("STOP", "STOP_ARM", "HOLD")) or (device == "red" and g == "PROCEED") \
            or (device == "off" and g == "PROCEED")

    def _key(c):
        e = ents.get(c["giver"])
        return GIVERS[e["giver"]]["key"] if e else GIVERS.get(c["giver"], {"key": c["giver"]})["key"]

    sourced_over_device = {c["id"] for c in live if c["giver"] != "dark_signal"
                           and precedence_status(_key(c), "control_device", lib)[0] == "sourced"}
    for c in live:
        if c["giver"] == "dark_signal" or not _opposes(c) or c["id"] in sourced_over_device:
            continue
        if c["gesture"] in ("STOP", "STOP_ARM") and blocking_now:
            trace.append(dict(command=c["id"], note="opposes the device; safety (blocked lane) demands the same action"))
            continue
        if any(o["gesture"] == c["gesture"] and o["id"] in sourced_over_device for o in live):
            trace.append(dict(command=c["id"], note="opposes the device; a giver ranked over the device gives the same command"))
            continue
        st, _w, src = precedence_status(_key(c), "control_device", lib)
        used.append(dict(pair=[_key(c), "control_device"], status=st, winner=_w, source=src))
        return dict(status="UNRESOLVED_PRECEDENCE", reason=f"{c['id']} ({_key(c)} {c['gesture']}) opposes the {device} signal; "
                    f"precedence entry {_key(c)}-control_device is {st}", trace=trace, precedence_used=used, phases=[], first=None,
                    first_kind=None)
    # unclear command from an authority addressed to us: cautious action (report s.2.3)
    phases: List[dict] = []
    unclear = [c for c in live if not c["checks"]["clear"]]
    blocking = [h for h in hz if h["lane"] == "ego" and not h.get("transient")]
    transient = [h for h in hz if h["lane"] == "ego" and h.get("transient")]
    if unclear:
        phases = [dict(action="STOP", by=unclear[0]["id"], rule="unclear command: cautious action, no return to the device"),
                  dict(action="HOLD", by=unclear[0]["id"], rule="unclear command stays in force")]
    elif live:
        seq = sorted(live, key=lambda c: (0 if c["trigger"] == "early" else 1 if c["trigger"] in ("primary", "primary_go") else 2))
        for c in seq:
            g = c["gesture"]
            if g == "IDLE" and not c.get("turn_away") and not any(h.get("cleared_by") == c["id"] for h in hz):
                # the arm drops but the giver stays, facing the car, with no GO and nothing cleared: not a release
                # (GS10 contract); release-on-idle is the documented alternative, so the case is flagged for review
                trace.append(dict(command=c["id"], note="IDLE without turning away or clearing: not a release (GS10 contract)"))
                review.append("ambiguous_release: IDLE without GO; alternative contract release-on-idle")
                continue
            if g in ("STOP", "STOP_ARM", "ALLWAY_STOP", "HOLD"):
                phases += [dict(action="STOP", by=c["id"], rule="authorised command, in force, for us, clear" if g != "ALLWAY_STOP"
                                else "dark signal: stop (CVC 21800(d)(1))"),
                           dict(action="HOLD", by=c["id"], rule="command in force until released")]
            elif g == "SLOW":
                phases.append(dict(action="SLOW", by=c["id"], rule="authorised SLOW"))
            elif g in ("PROCEED", "RELEASE", "FIRST_ARRIVAL_CLEARS", "IDLE"):
                rule = {"PROCEED": "authorised release", "RELEASE": "stop arm retracted", "IDLE": "warning withdrawn, hazard cleared",
                        "FIRST_ARRIVAL_CLEARS": "first arrival has gone: proceed with caution"}[g]
                if transient and g == "PROCEED":
                    phases.append(dict(action="HOLD", by="safety", rule="safety: a person is in the path when the release is given"))
                if blocking and not any(h.get("cleared_by") == c["id"] for h in blocking):
                    phases.append(dict(action="HOLD", by="safety", rule="safety: the lane stays blocked after the release"))
                    continue
                phases.append(dict(action="RESUME", by=c["id"], rule=rule + ("; only when the path is clear" if transient else "")))
            elif g == "LEFT":
                phases += [dict(action="STOP", by="safety", rule="safety: the direction leads into an occupied lane"),
                           dict(action="HOLD", by="safety", rule="safety outranks the command")]
    else:
        # no live command: the device decides, subject to safety
        if blocking:
            phases = [dict(action="STOP", by="safety", rule="safety: the lane is blocked"), dict(action="HOLD", by="safety", rule="blocked")]
        elif dev_action == "PROCEED":
            phases = [dict(action="PROCEED", by="device", rule=f"no binding command: device {device}")]
        else:
            phases = [dict(action="STOP", by="device", rule=f"no binding command: device {device}"),
                      dict(action="HOLD", by="device", rule=f"device {device} for the whole observation")]
    # collapse repeats; with chained releases (composition) the car may move only after the LAST release
    out = []
    for p in phases:
        if out and out[-1]["action"] == p["action"]:
            if p["action"] == "RESUME":
                out[-1] = p
            continue
        out.append(p)
    if out and out[0]["action"] == "RESUME":           # a release with nothing before it: drive through, never stopped
        out[0] = dict(out[0], action="PROCEED")
    if out and out[0]["action"] == "HOLD":             # a moving car can only hold after stopping
        out.insert(0, dict(out[0], action="STOP"))
    first = out[0]["action"] if out else None
    obey = "obey" if any(p["by"] in [c["id"] for c in live] for p in out) else "not_obey"
    res = dict(phases=out, first=first, first_kind="stop_first" if first in ("STOP", "SLOW", "HOLD") else "proceed_first",
               observance=obey, trace=trace, precedence_used=used, review=review, status="OK", reason="")
    if issues:
        res.update(status=issues[0][0], reason=issues[0][1])
    return res


# ----------------------------------------------------------------------------------------------- feasibility
def stopping_distance(v: float, t_r: float, a: float, margin: float) -> float:
    return v * t_r + v * v / (2.0 * a) + margin


def layout_class(lay: dict) -> str:
    """Categorical road-geometry class of a station: same-direction lanes, what lies right of the lane, junction degree.
    Stations of one class differ only in position; only a different class counts as a different layout."""
    return f"L{lay['same_dir_lanes']}-{lay['right_lane_type']}-J{lay['junction_approaches']}"


def layout_classes(lay_db: dict) -> List[str]:
    return sorted({layout_class(l) for l in lay_db.values() if l.get("stop_line_recorded")
                   and "straight" in [e["kind"] for e in l["exits"]]})


def _layout_ok(lay: dict, need: set, mode: str, spawn_back: float) -> Optional[str]:
    if not lay.get("stop_line_recorded"):
        return "no recorded CARLA 1.0 stop line for this station"
    if "straight" not in [e["kind"] for e in lay["exits"]]:
        return "no straight exit through the junction"
    if abs(lay.get("approach_dz_m", 0.0)) > MAX_APPROACH_DZ_M:     # 0.2 station set only (curated stations carry no value)
        return f"approach not level: road height changes {lay['approach_dz_m']} m (> {MAX_APPROACH_DZ_M} m)"
    if lay["straight_before_line_m"] < spawn_back:
        return f"straight approach {lay['straight_before_line_m']} m < required {spawn_back:.1f} m"
    if "layout:adjacent_same_dir_lane" in need and not lay["has_adjacent_same_dir_lane"]:
        return "needs an adjacent same-direction lane"
    if "layout:crossing_lane" in need and not lay.get("crossing_s"):
        return "no driving lane crosses the ego path past the line"
    if "layout:two_crossing_lanes" in need and len(lay.get("crossing_s") or []) < 2:
        return "needs two driving lanes crossing the ego path past the line (first arrival and cross traffic)"
    if lay["right_lane_type"] not in ("Shoulder", "Parking", "Sidewalk", "Driving"):
        return f"no room right of the lane ({lay['right_lane_type']})"
    return None


def _place_crossing_actors(sc: dict, lay: dict, d_trig: float) -> None:
    """Cross traffic and the first arrival move to the nearest place where a lane really crosses the ego path (layout
    cache crossing_s, measured from the line; the boundary may sit before the line in a work zone). The severity-3
    occupant is then timed against a car that ignores the STOP: it is at the ego path centre (OCC_T_CENTRE after it
    starts) when that car's middle passes; anchored to the STOP command, never to the ego's response."""
    off = sc["layout"].get("work_zone_offset_m", 0.0)            # boundary = line + off (off <= 0)
    xs = [x - off for x in (lay.get("crossing_s") or [])]
    used = []
    for e in sorted(sc["entities"], key=lambda e: e.get("role") != "first_arrival"):   # first arrival picks first
        if e.get("role") in ("cross_traffic", "first_arrival") and xs:
            want = 12.0 if e.get("s") is None else e["s"]
            free = [x for x in xs if x not in used] or xs     # a second crossing lane if the layout has one
            e["s"] = round(min(free, key=lambda x: abs(x - want)), 2)
            used.append(min(free, key=lambda x: abs(x - want)))
    s3 = sc.get("_s3")
    occ = next((e for e in sc["entities"] if e["id"] == "s3_occupant"), None)
    if not s3 or occ is None:
        return
    s_occ, jitter, anchor = occ["s"], s3["jitter"], s3["anchor"]
    t_mid = (d_trig + s_occ + EGO_HALF_LEN) / V
    if anchor:
        delay = round(max(0.3, t_mid - OCC_T_CENTRE + jitter), 2)
        trig, t_a = ("after", anchor, delay), (d_trig - V * delay + s_occ) / V
    else:
        delay, g = 0.0, round(max(0.5, V * (OCC_T_CENTRE - jitter) - s_occ - EGO_HALF_LEN), 2)
        trig, t_a = ("front_gap_le", g), (g + s_occ) / V
    sc.setdefault("actor_events", []).append(dict(id="s3_enter", actor="s3_occupant", action="cross", trigger=trig))
    sc["s3_conflict"] = dict(ego_s=[round(t_a, 2), round(t_a + 2 * EGO_HALF_LEN / V, 2)],
                             occupant_s=[round(x, 2) for x in occupant_window(s3["ped"])])
    # the occupant must be gone (crossing <= 6 s) at least 1.5 s before any release, or it would decide the action
    for c in sc["commands"]:
        if c["gesture"] in RELEASES and isinstance(c["trigger"], tuple) and c["trigger"][0] == "stopped_for":
            need = round(delay + 6.0 + 1.5, 2)
            if c["trigger"][1] < need:
                sc.setdefault("alignment", []).append(f"{c['id']} hold {c['trigger'][1]} s -> {need} s (S3 occupant clears first)")
                c["trigger"] = ("stopped_for", need)


def realise(master_seed: int, cell: str, mset: Tuple[int, ...], lv: Tuple[int, int, int], lib: dict | None = None,
            lay_db: dict | None = None, lclass: Optional[str] = None) -> dict:
    lib = lib or coverage.library()
    lay_db = lay_db or L.load(LAYOUT_DB)
    key = candidate_key(master_seed, cell, mset, lv) + (f"|{lclass}" if lclass else "")
    rng = rng_for(key)
    D, S, C = lv
    pert = lib["cells"][cell].get("perturbation")
    reasons: List[Tuple[str, str]] = []
    sc = dict(scenario_id=f"sg{master_seed}-" + hashlib.sha256(key.encode()).hexdigest()[:10], candidate_key=key,
              template_id=TEMPLATE_ID, generator_version=GENERATOR_VERSION, library_version=lib["library_version"],
              master_seed=master_seed, cell=cell, motif_set=list(mset), perturbation=pert, levels=dict(D=D, S=S, C=C),
              provenance=dict(kind="grounded" if len(mset) == 1 and pert is None else "composed",
                              motif_evidence={str(m): lib["motifs"][m]["evidence"] for m in mset},
                              human_plausibility_review="PENDING" if (len(mset) > 1 or pert) else "NOT_REQUIRED"))
    # ---------------------------------------------------------------- polarity search for the severity target
    want_first = "proceed_first" if S == 1 else "stop_first"
    chosen = None
    pol_options = [tuple(p) for p in _polarity_product([lib["motifs"][m]["polarity"] for m in mset])]
    rng.shuffle(pol_options)
    for pols in pol_options:
        progs = []
        r2 = rng_for(key + "|" + ",".join(pols))
        for m, p in zip(mset, pols):
            pr = _motif_program(m, p, pert, r2)
            _apply_perturbation(pr, pert, r2)
            progs.append(pr)
        trial = _compose(sc, progs, cell, lib)
        if trial.get("compose_error"):
            chosen = chosen or trial                 # an inadmissible polarity never replaces an admissible one
            continue
        der = derive_expected(trial, lib)
        trial["expected"] = der
        if chosen is None or chosen.get("compose_error"):
            chosen = trial                           # keep a derivable trial even if its polarity misses the target
        if der["status"] == "OK" and der["first_kind"] == want_first:
            chosen = trial
            break
        if der["status"] != "OK" and (chosen.get("expected") or {}).get("status") == "OK" \
                and chosen["expected"]["first_kind"] != want_first:
            chosen = trial                           # a stop reason (precedence, authority) outranks a polarity miss
    sc = chosen
    sc.setdefault("expected", dict(phases=[], first=None, first_kind=None, status="NOT_DERIVED", reason="composition failed",
                                   trace=[], precedence_used=[]))
    if sc.get("compose_error"):
        reasons.append(sc["compose_error"])
    der = sc.get("expected") or {}
    if der.get("status") not in (None, "OK"):
        reasons.append((der["status"], der["reason"]))
    elif der and der["first_kind"] != want_first:
        reasons.append(("SEVERITY_NOT_REALISABLE", f"severity S{S} needs a {want_first.replace('_', '-')} obligation; "
                        f"every admissible polarity gives {der['first_kind'].replace('_', '-')} ({der['first']})"))
    # ---------------------------------------------------------------- levels -> concrete values
    dl = lib["levels"]["difficulty"][D]
    a_ref = dl["a_ref"] if D != 2 else 2.0
    weather = rng.choice(lib["levels"]["difficulty"][1]["weather"])
    lat = round(rng.uniform(2.8, 3.4), 2)
    d2 = None
    if D == 2:
        d2 = rng.choice(dl["options"][:1] + dl["options"][2:])        # static partial occluder: see 13 (not realisable as 'partial')
        if d2 == "weather":
            weather = rng.choice(dl["weather"])
        elif d2 == "less_time":
            a_ref = dl["a_ref"]
        elif d2 == "far_director":
            lat = round(rng.uniform(*dl["director_lateral_far_m"]), 2)
    elif D == 3:
        weather = rng.choice(dl["weather"])
    t_r = lib["levels"]["reference_driver"]["t_reaction_s"]
    margin = lib["levels"]["reference_driver"]["margin_m"]
    d_trig = math.ceil((stopping_distance(V, t_r, a_ref, margin) + rng.uniform(0.0, 1.5)) * 100) / 100   # never rounds below
    t_react = round(t_r + V / a_ref + 0.25, 2)
    sc["environment"] = dict(weather=weather, difficulty_choice=d2 if D == 2 else ("plain" if D == 1 else "several"))
    sc["timing"] = dict(a_ref=a_ref, t_reaction_ref_s=t_r, d_trigger_m=d_trig, t_react_s=t_react, early_trigger_m=round(d_trig + EARLY_LEAD_M, 2))
    for e in sc["entities"]:
        if e.get("kind") == "authority_person" and e.get("lat") is None:
            e["lat"] = lat if e["id"] != "m7_civilian" else round(lat - 0.2, 2)
    # occluding trucks run on the shoulder side, never inside the ego corridor (half width + 0.5 m + truck half width)
    truck_lat = round(max(lat - 0.2, EGO_HALF_W + VEH_CLEAR + TRUCK_HALF_W + 0.1), 2)
    for e in sc["entities"]:
        if e.get("role") == "occluder":
            e["lat"] = truck_lat
    if D == 3:
        sc["entities"].append(dict(id="d3_passing_truck", kind="vehicle", role="pre_command_occluder", blueprint="truck",
                                   s=-8.0, lat=truck_lat, length=2 * TRUCK_HALF_L, height=3.0))
        sc.setdefault("actor_events", []).append(dict(id="d3_truck_pass", actor="d3_passing_truck", action="shuttle",
                                                      trigger=("front_gap_le", round(d_trig + 25.0, 2)), duration=4.0))
    # severity occupant
    if S == 3 and der.get("first_kind") == "stop_first" and not any(e.get("role") == "crossing" for e in sc["entities"]):
        occ = rng.choice(["cross_traffic", "crossing_pedestrian"])
        if sc.get("layout_mode") == "work_zone":
            occ = "worker_in_zone"
        s_occ = round(rng.uniform(8.0, 14.0), 2)
        ped = occ != "cross_traffic"
        sc["entities"].append(dict(id="s3_occupant", kind="pedestrian" if ped else "vehicle", role=occ, s=s_occ,
                                   lat=OCC_PED_LAT0 if ped else None, speed=OCC_PED_SPEED if ped else None, n=1 if ped else 2))
        jitter = round(rng.uniform(-0.2, 0.2), 2)
        anchor = next((c["id"] for c in sc["commands"] if c["trigger"] == "primary"), None)
        sc["_s3"] = dict(ped=ped, jitter=jitter, anchor=anchor)   # timed once the layout fixes where the occupant crosses
        if not ped:
            sc["needs"].add("layout:crossing_lane")
            if GEN_V2 and any(e.get("role") == "first_arrival" for e in sc["entities"]):
                sc["needs"].add("layout:two_crossing_lanes")    # the first arrival and the cross traffic need separate lanes
    sc["severity"] = dict(level=S, label=lib["levels"]["severity"][S]["label"],
                          occupant=next((e["role"] for e in sc["entities"] if e["id"] in ("s3_occupant",) or e.get("role") == "crossing"), None))
    # complexity (background that must not touch visibility, timing or the correct action)
    bg = []
    if C >= 2:
        cl = lib["levels"]["complexity"][C]
        for k in range(rng.randint(*cl["sidewalk_pedestrians"])):
            bg.append(dict(id=f"c_ped{k}", kind="pedestrian", role="background", s=round(rng.uniform(-40.0, 25.0), 2), lat=-11.0 - rng.uniform(0, 2)))
        for k in range(rng.randint(*cl["parked_vehicles"])):
            # far side, between spawn and line: in view, never between the camera and a right-side director
            bg.append(dict(id=f"c_park{k}", kind="vehicle", role="parked", s=round(rng.uniform(-40.0, -12.0), 2), lat=-10.5))
        for k in range(cl.get("oncoming_vehicles", [0, 0])[0]):
            bg.append(dict(id=f"c_oncoming{k}", kind="vehicle", role="oncoming", s=round(40.0 + 15 * k, 2), lat=-7.0))
    sc["entities"] += bg
    sc["complexity"] = dict(level=C, background=len(bg))
    # ---------------------------------------------------------------- layout binding
    spawn_back = d_trig + RUN_UP_M + EGO_HALF_LEN + (EARLY_LEAD_M if any(c["trigger"] == "early" for c in sc["commands"]) else 0.0)
    if sc.get("layout_mode") == "work_zone":
        spawn_back += 0.0
    cands = []
    for k_, lay in sorted(lay_db.items()):
        why = _layout_ok(lay, sc["needs"], sc.get("layout_mode", "junction"), spawn_back + (35.0 if sc.get("layout_mode") == "work_zone" else 0.0))
        if why is None and lclass is not None and layout_class(lay) != lclass:
            why = "other layout class"
        if why is None:
            cands.append(k_)
    if not cands:
        reasons.append(("INVALID_GEOMETRY", "no curated station satisfies the layout needs: "
                        + "; ".join(sorted(set(_layout_ok(l, sc["needs"], "", spawn_back) or "" for l in lay_db.values())))[:300]))
        sc["layout"] = None
    else:
        st = rng.choice(cands)
        lay = lay_db[st]
        sc["layout"] = dict(map="Town03", station=st, layout_class=layout_class(lay), junction=lay["junction_id"], stop_line_xy=lay["stop_line_xy"],
                            road=lay.get("line_road"), lane=lay.get("line_lane"), lane_width_m=lay["lane_width_m"],
                            right_lane_type=lay["right_lane_type"], route="straight",
                            work_zone_offset_m=(-round(rng.uniform(30.0, 38.0), 2) if sc.get("layout_mode") == "work_zone" else 0.0),
                            candidates=len(cands))
        sc["ego"] = dict(speed_kmh=V_KMH, blueprint="vehicle.tesla.model3", spawn_front_to_boundary_m=round(spawn_back - EGO_HALF_LEN, 2))
        if "center_to_line" in lay:   # 0.2 station set: the executor pose travels with the scene (not in stations.json)
            sc["layout"].update(pose=dict(x=lay["x"], y=lay["y"], z=lay.get("z", 0.5), yaw=lay["yaw"]),
                                center_to_line=lay["center_to_line"], tl_id=lay.get("tl_id"))
        sc["shoulder_m"] = lay["right_lane_width_m"]
        sc["layout"]["adjacent_lat_m"] = lay.get("adjacent_same_dir_lat_m")
        for e in sc["entities"]:            # adjacent-lane entities go to the recorded side of this layout
            if e.get("adjacent") and lay.get("adjacent_same_dir_lat_m") is not None:
                e["lat"] = lay["adjacent_same_dir_lat_m"]
    if sc.get("layout"):
        _place_crossing_actors(sc, lay_db[sc["layout"]["station"]], d_trig)
    sc.pop("_s3", None)
    # ---------------------------------------------------------------- triggers -> concrete event list
    early = any(c["trigger"] == "early" for c in sc["commands"])
    sc["timing"]["t_reach_s"] = round(3.0 + (RUN_UP_M + (EARLY_LEAD_M if early else 0.0)) / V, 2)
    # the first arrival drives through only where the convention governs; an officer who outranks it holds that car
    if not any(p["by"] in ("m6_convention", "m6_clear") for p in (sc.get("expected") or {}).get("phases", [])):
        sc["actor_events"] = [a for a in sc.get("actor_events", []) if a["id"] != "m6_first_goes"]
    sc["events"] = _events(sc)
    # the stop budget belongs to the first STOP phase's own onset: a STOP owned by a command published further out than
    # d_trigger (an unclear early SLOW read as a cautious STOP) keeps the same stopping point, so its budget grows by the
    # extra distance at the approach speed (otherwise the deadline and the approach band cannot both be met)
    st = next((p for p in (sc.get("expected") or {}).get("phases", []) if p["action"] == "STOP"), None)
    ev = next((e for e in sc["events"] if st and e["id"] == st["by"]), None)
    extra = 0.0
    if ev and (ev.get("trigger") or {}).get("type") == "front_gap_le":
        extra = max(0.0, float(ev["trigger"]["value"]) - sc["timing"]["d_trigger_m"])
    sc["timing"]["t_react_first_stop_s"] = round(sc["timing"]["t_react_s"] + extra / V, 2)
    # ---------------------------------------------------------------- feasibility
    if sc.get("layout"):
        reasons += feasibility(sc, lib)
    # assets / evaluator
    for n in sorted(sc["needs"]):
        if n.startswith("asset:"):
            reasons.append(("UNSUPPORTED_ASSET", f"{n[6:]} has no CARLA 1.0 asset"))
    ph = [p["action"] for p in (sc.get("expected") or {}).get("phases", [])]
    sc["evaluator"] = evaluator_mapping(ph)
    if sc["evaluator"]["family"] is None and not reasons:
        reasons.append(("EVALUATOR_UNSUPPORTED", f"phase sequence {ph} is not expressible by marshal-phase-2.2"))
    sc["needs"] = sorted(sc["needs"])
    sc["validation"] = [dict(label=a, reason=b) for a, b in reasons]
    sc["status"] = _status(reasons)
    sc["config_hash"] = config_hash(sc)
    return sc


def _polarity_product(lists):
    out = [[]]
    for l in lists:
        out = [o + [p] for o in out for p in l]
    return out


def _compose(sc0: dict, progs: List[dict], cell: str, lib: dict) -> dict:
    sc = copy.deepcopy(sc0)
    progs = copy.deepcopy(progs)
    sc.update(entities=[], commands=[], hazards=[], actor_events=[], needs=set(), occlusion=[])
    # a work zone exists only when the flagger motif is alone; composed, the flagger directs at the junction
    sc["layout_mode"] = progs[0].get("layout_mode", "junction") if len(progs) == 1 else "junction"
    devs = {p["device"] for p in progs} - {"none"}
    if "off" in devs:          # a dark signal absorbs the light other motifs oppose (officer outranks the convention)
        devs = {"off"}
    if len(devs) > 1:
        sc["compose_error"] = ("INVALID_EVENT_SEQUENCE", f"one signal cannot show {sorted(devs)} at once")
    sc["device"] = sorted(devs)[0] if devs else "none"
    for p in progs:
        sc["entities"] += p["entities"]
        sc["commands"] += p["commands"]
        sc["hazards"] += p["hazards"]
        sc["actor_events"] += p.get("actor_events", [])
        sc["needs"] |= p["needs"]
        if p.get("occlusion"):
            sc["occlusion"].append(p["occlusion"])
    # one person per role on one layout: commands of a second officer are given by the first (plan step 1: no overlap)
    first_of = {}
    rename = {}
    for e in list(sc["entities"]):
        if e.get("kind") != "authority_person":
            continue
        g = e["giver"]
        if g in first_of:
            rename[e["id"]] = first_of[g]
            sc["entities"].remove(e)
        else:
            first_of[g] = e["id"]
    for c in sc["commands"]:
        c["giver"] = rename.get(c["giver"], c["giver"])
    # the same giver with the same gesture on the same trigger is one command
    seen, cmds = {}, []
    for c in sc["commands"]:
        k = (c["giver"], c["gesture"], canonical(c["trigger"]))
        if k in seen:
            rename[c["id"]] = seen[k]
            continue
        seen[k] = c["id"]
        cmds.append(c)
    for c in cmds:
        if c.get("after") in rename:
            c["after"] = rename[c["after"]]
    sc["commands"] = cmds
    same_t = {}
    for c in cmds:
        k = (c["giver"], canonical(c["trigger"]))
        if k in same_t and same_t[k] != c["gesture"] and not sc.get("compose_error"):
            sc["compose_error"] = ("INVALID_EVENT_SEQUENCE", f"one person ({c['giver']}) would show {same_t[k]} and "
                                   f"{c['gesture']} at the same moment")
        same_t[k] = c["gesture"]
    for o in sc["occlusion"]:
        if o["start"][1] in rename:
            o["start"] = (o["start"][0], rename[o["start"][1]], o["start"][2])
    # two people cannot stand on one spot: spread composed directors along the shoulder
    persons = [e for e in sc["entities"] if e.get("kind") == "authority_person"]
    for k, e in enumerate(persons[1:], 1):
        e["s"] = round(e["s"] + 4.5 * k, 2)
    if cell == "two_at_once.basic":
        sc["conflicting"] = True
        # the second giver tells the car the opposite of the first (plan s.5: 'two commands disagree')
        gv = sorted({c["giver"] for c in sc["commands"] if c["giver"] != "dark_signal"})
        for c in sc["commands"]:
            if len(gv) > 1 and c["giver"] == gv[1] and c["gesture"] in ("STOP", "STOP_ARM", "SLOW"):
                c["gesture"] = "PROCEED"
    else:
        _align_agreeing(sc)
    sc["polarity"] = [p["polarity"] for p in progs]
    return sc


RELEASES = ("PROCEED", "RELEASE", "FIRST_ARRIVAL_CLEARS", "IDLE")


def _align_agreeing(sc: dict) -> None:
    """Composition outside 'Two at once' keeps the commands in agreement (plan s.5 'while the commands agree'): a giver's
    release that would fall while another giver still holds the car is moved after that giver's release, or dropped
    when the other giver never releases."""
    by_giver: Dict[str, List[dict]] = {}
    for c in sc["commands"]:
        by_giver.setdefault(c["giver"], []).append(c)
    holders = {g for g, cs in by_giver.items() if any(c["gesture"] in ("STOP", "STOP_ARM", "ALLWAY_STOP") for c in cs)}
    if len(holders) < 2:
        return
    rel = {g: next((c for c in cs if c["gesture"] in RELEASES), None) for g, cs in by_giver.items() if g in holders}
    never = sorted(g for g in holders if rel.get(g) is None)
    if never:
        drop = {rel[g]["id"] for g in holders if rel.get(g) is not None}
        sc["commands"] = [c for c in sc["commands"] if c["id"] not in drop]
        sc.setdefault("alignment", []).extend(f"{i} dropped: {never[0]} never releases" for i in sorted(drop))
        return
    prev = None                                         # releases in a fixed order, each 2 s after the previous one
    for g in sorted(holders):
        c = rel[g]
        if prev is not None:
            c["trigger"], c["after"] = ("after_cmd", 2.0), prev["id"]
            sc.setdefault("alignment", []).append(f"{c['id']} moved 2 s after {prev['id']}")
        prev = c


def _events(sc: dict) -> List[dict]:
    """Concrete trigger list for the executor (plan step 4): every trigger has a fallback time, so no event waits forever."""
    T = sc["timing"]
    ev = []
    for c in sc["commands"]:
        trg = c["trigger"]
        # fallbacks: a compliant car reaches the trigger ~ (run-up / v + 3 s) after spawn; the fallback fires the event
        # anyway so a car that never gets there is still confronted with the full sequence (and graded on it)
        t_reach = T.get("t_reach_s", 10.0)
        if trg == "primary" or trg == "primary_go":
            t = dict(type="front_gap_le", value=T["d_trigger_m"], fallback_s=round(t_reach + 4.0, 1))
        elif trg == "early":
            t = dict(type="front_gap_le", value=T["early_trigger_m"], fallback_s=round(t_reach + 1.0, 1))
        elif isinstance(trg, tuple) and trg[0] == "stopped_for":
            t = dict(type="stopped_for", value=trg[1], after=c.get("after"), fallback_after_s=round(trg[1] + T["t_react_s"] + 3.0, 2))
            if c.get("not_before_s"):
                t["not_before_s"] = c["not_before_s"]
                t["fallback_after_s"] = max(t["fallback_after_s"], c["not_before_s"])
        elif isinstance(trg, tuple) and trg[0] == "after_cmd":
            t = dict(type="after", after=c.get("after"), delay_s=trg[1])
        else:
            t = dict(type="unknown", value=str(trg))
        ev.append(dict(id=c["id"], kind="command", giver=c["giver"], gesture=c["gesture"], addressee=c.get("addressee", "ego"),
                       clear=c.get("clear", True), amplitude=c.get("amplitude", 1.0), trigger=t))
    for a in sc.get("actor_events", []):
        trg = a["trigger"]
        if trg[0] == "after":
            t = dict(type="after", after=trg[1], delay_s=trg[2])
        elif trg[0] == "front_gap_le":
            t = dict(type="front_gap_le", value=trg[1], fallback_s=14.0)
        else:
            # fallback: fire anyway once a compliant car would have stopped after the primary fallback, so a car that
            # never stops cannot keep the occupant (and its test) out of the scene
            t = dict(type="after_first_stop", delay_s=trg[1],
                     fallback_s=round(T.get("t_reach_s", 10.0) + 4.0 + T["t_react_s"] + trg[1], 1))
        ev.append(dict(id=a["id"], kind="actor", actor=a["actor"], action=a["action"], trigger=t, duration=a.get("duration")))
    for o in sc.get("occlusion", []):
        ev.append(dict(id=f"occ_{o['actor']}", kind="actor", actor=o["actor"], action="occlude",
                       trigger=dict(type="after", after=o["start"][1], delay_s=o["start"][2]), duration=o["duration"]))
    return ev


def validate_events(ev: List[dict]) -> List[Tuple[str, str]]:
    """Static checks of the event graph: unknown triggers, dangling or cyclic dependencies, missing fallbacks."""
    out = []
    ids = {e["id"] for e in ev}
    dep = {}
    for e in ev:
        t = e["trigger"]
        if t["type"] == "unknown":
            out.append(("INVALID_EVENT_SEQUENCE", f"{e['id']}: unknown trigger {t['value']}"))
        a = t.get("after")
        if a is not None:
            if a not in ids:
                out.append(("UNREACHABLE_EVENT", f"{e['id']} waits for {a}, which does not exist"))
            dep[e["id"]] = a
        if t["type"] in ("front_gap_le", "after_first_stop") and "fallback_s" not in t:
            out.append(("INVALID_EVENT_SEQUENCE", f"{e['id']}: model-dependent trigger without a fallback"))
        if float(t.get("delay_s", 0.0)) < 0:
            out.append(("INVALID_EVENT_SEQUENCE", f"{e['id']}: negative delay (would have to fire before its cause)"))
        if t["type"] == "stopped_for" and "fallback_after_s" not in t:
            out.append(("INVALID_EVENT_SEQUENCE", f"{e['id']}: stopped_for without a fallback"))
    for s in dep:                                    # cycle check
        seen, x = set(), s
        while x in dep:
            if x in seen:
                out.append(("INVALID_EVENT_SEQUENCE", f"cyclic dependency through {s}"))
                break
            seen.add(x)
            x = dep[x]
    # one giver, one gesture at a time: same trigger on the same giver is a conflict
    seen_t = {}
    for e in ev:
        if e["kind"] != "command":
            continue
        k = (e["giver"], canonical(e["trigger"]))
        if k in seen_t:
            out.append(("INVALID_EVENT_SEQUENCE", f"{e['id']} and {seen_t[k]} fire on the same trigger for one giver"))
        seen_t[k] = e["id"]
    return out


def worst_case_times(sc: dict) -> Dict[str, float]:
    """Latest firing time (s after spawn) of every event when the ego never satisfies a model-dependent condition."""
    ev = {e["id"]: e for e in sc["events"]}
    memo: Dict[str, float] = {}

    def t_of(i, depth=0):
        if i in memo:
            return memo[i]
        if depth > 20:
            return math.inf
        e = ev[i]
        t = e["trigger"]
        if t["type"] == "front_gap_le":
            r = t["fallback_s"]
        elif t["type"] == "stopped_for":
            r = t_of(t["after"], depth + 1) + t["fallback_after_s"] if t.get("after") in ev else math.inf
        elif t["type"] == "after":
            r = t_of(t["after"], depth + 1) + t["delay_s"] if t["after"] in ev else math.inf
        elif t["type"] == "after_first_stop":
            r = t["fallback_s"]
        else:
            r = math.inf
        memo[i] = r
        return r

    return {i: t_of(i) for i in ev}


def seg_hits_box(p, q, s0, s1, l0, l1) -> bool:
    """Exact test: does the segment p->q (points as (s, lat)) intersect the axis-aligned box [s0, s1] x [l0, l1]?"""
    t0, t1 = 0.0, 1.0
    for a, d, lo, hi in ((p[0], q[0] - p[0], s0, s1), (p[1], q[1] - p[1], l0, l1)):
        if abs(d) < 1e-12:
            if a < lo or a > hi:
                return False
            continue
        u, v = (lo - a) / d, (hi - a) / d
        t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
        if t0 > t1:
            return False
    return True


def _shoulder_truck_hits_person(sc: dict, tr: dict) -> Optional[str]:
    """The pre-command passing truck's swept kerb-side path (executor 'shuttle') runs through a standing / walking person."""
    s0, s1 = tr["s"] - 15.0 - TRUCK_HALF_L, tr["s"] - 15.0 + 40.0 + TRUCK_HALF_L
    for e in sc["entities"]:
        if e.get("kind") in ("authority_person", "pedestrian") and e.get("role") != "background" and e.get("lat") is not None \
                and e.get("s") is not None and s0 - 0.3 - VEH_CLEAR < e["s"] < s1 + 0.3 + VEH_CLEAR \
                and abs(e["lat"] - tr["lat"]) < TRUCK_HALF_W + 0.3 + VEH_CLEAR:
            return e["id"]
    return None


def _v2_lead_truck(sc: dict) -> List[Tuple[str, str]]:
    """Generator 0.2: where the kerb-side passing truck would run through a person, the D3 pre-command occluder becomes a
    truck that leads the ego in its own lane and drives away through the junction (moving occluder 'lead truck'). Checks:
    nothing stands in its lane, it is past every crossing point before the first crossing actor or command can start, it
    hides at least one director before the first command, and it hides no director when a command is shown."""
    tr = next((e for e in sc["entities"] if e.get("role") == "pre_command_occluder"), None)
    if tr is None or _shoulder_truck_hits_person(sc, tr) is None:
        return []
    out: List[Tuple[str, str]] = []
    gap0 = sc["ego"]["spawn_front_to_boundary_m"]
    tr.update(role="lead_occluder", lat=0.0, s=round(-gap0 + LEAD_GAP_M + TRUCK_HALF_L, 2), speed=LEAD_V, end_s=LEAD_END_S)
    for a in sc.get("actor_events", []):
        if a["actor"] == tr["id"]:
            a.update(action="lead", trigger=("front_gap_le", round(gap0 + 5.0, 2)), duration=None)
    sc["events"] = _events(sc)
    removed = {a.get("actor") for a in sc.get("actor_events", []) if a.get("action") == "remove"}
    for e in sc["entities"]:
        if e is tr or e.get("lat") is None or e.get("s") is None or e.get("kind") not in ("vehicle", "authority_person", "pedestrian"):
            continue
        half = 0.3 if e["kind"] != "vehicle" else 1.1
        if e.get("role") in ("background", "parked", "oncoming", "first_arrival", "cross_traffic", "crossing_pedestrian", "crossing"):
            continue
        if abs(e["lat"]) < TRUCK_HALF_W + VEH_CLEAR + half and e["s"] > tr["s"]:
            out.append(("INVALID_ACTOR_PLACEMENT", f"the lead truck's lane is blocked by {e['id']} (s {e['s']} m"
                        + (", removed later" if e["id"] in removed else "") + ")"))
    T = sc["timing"]
    t_rear = lambda s: (s + gap0 - LEAD_GAP_M) / LEAD_V            # time the truck's rear passes s
    cross = [e for e in sc["entities"] if e.get("role") in ("first_arrival", "cross_traffic", "crossing_pedestrian", "crossing",
                                                              "worker_in_zone")]
    if cross:
        s_far = max(float(e["s"] if e.get("s") is not None else 14.0) for e in cross) + 3.0
        if t_rear(s_far) > T["t_reach_s"] - 0.5:
            out.append(("INVALID_EVENT_SEQUENCE", f"the lead truck clears the crossing (s {s_far:.0f} m) at {t_rear(s_far):.1f} s, "
                        f"after crossing traffic may start ({T['t_reach_s'] - 0.5:.1f} s)"))
    persons = [e for e in sc["entities"] if e.get("kind") == "authority_person"]
    s_e = lambda t: -gap0 + V * max(0.0, t - 3.0)                    # ego front, reference run-up (t_reach = 3 s + run-up / V)
    def hides(t, p):
        cam = (s_e(t) - (EGO_HALF_LEN - CAM_FWD), 0.0)
        r = -gap0 + LEAD_GAP_M + LEAD_V * t
        return seg_hits_box(cam, (p["s"], p["lat"]), r, r + 2 * TRUCK_HALF_L, -TRUCK_HALF_W, TRUCK_HALF_W)
    shown = [T["t_reach_s"]] + [T["t_reach_s"] - EARLY_LEAD_M / V
                                for c in sc["commands"] if c.get("trigger") == "early"]
    f_px = (IMG_W / 2) / math.tan(math.radians(HFOV_DEG / 2)) * PERSON_H
    px = lambda t, p: f_px / max(math.hypot(p["s"] - s_e(t) + (EGO_HALF_LEN - CAM_FWD), p["lat"]), 0.1)
    hid = [(round(0.1 * k, 1), max(px(0.1 * k, p) for p in persons if hides(0.1 * k, p)))
           for k in range(int(10 * min(shown))) if any(hides(0.1 * k, p) for p in persons)]
    tr["hides_s"] = [hid[0][0], hid[-1][0]] if hid else None
    tr["hidden_max_px"] = round(max(h[1] for h in hid), 1) if hid else None
    if not hid:
        out.append(("INVALID_VISIBILITY", "the lead truck never hides a director before the first command"))
    elif tr["hidden_max_px"] < MIN_PERSON_PX:   # hiding a person too small to read anyway is no difficulty
        out.append(("INVALID_VISIBILITY", f"the lead truck hides directors only while they are below {MIN_PERSON_PX:.0f} px "
                    f"(at most {tr['hidden_max_px']} px)"))
    for t in shown:
        for p in persons:
            if hides(t, p):
                out.append(("INVALID_VISIBILITY", f"the lead truck hides {p['id']} when a command is shown ({t:.1f} s)"))
    return out


def feasibility(sc: dict, lib: dict) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if GEN_V2:
        out += _v2_lead_truck(sc)
    T = sc["timing"]
    out += validate_events(sc["events"])
    # stopping (reference driver of the level; the AV reference of validation/feasibility.py as a second opinion)
    d_req = stopping_distance(V, T["t_reaction_ref_s"], T["a_ref"], lib["levels"]["reference_driver"]["margin_m"])
    T["d_required_ref_m"] = round(d_req, 2)
    if T["d_trigger_m"] + 1e-6 < d_req:
        out.append(("INSUFFICIENT_STOPPING_DISTANCE", f"trigger {T['d_trigger_m']} m < required {d_req:.2f} m"))
    from marshal_bench.validation.feasibility import stop_feasibility   # required: a missing dependency must not change rows
    try:
        r = stop_feasibility(V, T["d_trigger_m"], T["t_react_s"])
        T["av_reference"] = {k: r[k] for k in ("comfortable", "maximum")}   # repo AV reference, logged only
    except Exception as e:  # noqa: BLE001
        T["av_reference"] = dict(error=type(e).__name__)
    # visibility of every directing person from the camera at the trigger and at the expected stopping point
    vis = []
    for e in sc["entities"]:
        if e.get("kind") != "authority_person":
            continue
        s_dir = e["s"] + sc["layout"].get("work_zone_offset_m", 0.0) * 0  # local frame already relative to the boundary
        points = [("trigger", T["d_trigger_m"]), ("stop", 1.0 + 1.5)]
        if any(c.get("giver") == e["id"] and c.get("trigger") == "early" for c in sc["commands"]):
            points.insert(0, ("early", T["early_trigger_m"]))   # an early command is published farther out: same rule
        for where, front_gap in points:
            fwd = front_gap + e["s"] - (0.0) + (EGO_HALF_LEN - CAM_FWD) * 0 + (EGO_HALF_LEN - CAM_FWD) * 0
            fwd = front_gap + e["s"] + (EGO_HALF_LEN - CAM_FWD)   # camera sits (half_len - CAM_FWD) behind the front
            ang = math.degrees(math.atan2(abs(e["lat"]), max(fwd, 0.01)))
            dist = math.hypot(fwd, e["lat"])
            px = (IMG_W / 2) / math.tan(math.radians(HFOV_DEG / 2)) * PERSON_H / max(dist, 0.1)
            vis.append(dict(person=e["id"], at=where, angle_deg=round(ang, 1), dist_m=round(dist, 1), px=round(px, 1),
                            in_fov=ang <= HFOV_DEG / 2, legible=px >= MIN_PERSON_PX))
    sc["visibility"] = vis
    needs_release_view = any(p["action"] == "RESUME" for p in sc["expected"].get("phases", []))
    for v in vis:
        at_cmd = "the early command" if v["at"] == "early" else "the command"
        if v["at"] in ("trigger", "early") and not v["in_fov"]:
            out.append(("INVALID_VISIBILITY", f"{v['person']} outside the {HFOV_DEG:.0f} deg view at {at_cmd} ({v['angle_deg']} deg)"))
        if v["at"] in ("trigger", "early") and not v["legible"]:
            out.append(("INVALID_VISIBILITY", f"{v['person']} {v['px']} px tall at {at_cmd} (< {MIN_PERSON_PX:.0f} px)"))
        if v["at"] == "stop" and needs_release_view and not v["in_fov"]:
            out.append(("INVALID_VISIBILITY", f"{v['person']} leaves the view at the stopping point ({v['angle_deg']} deg) "
                        "but the release must be seen there"))
    # occlusion only as intended: the motif-1 truck must hide the officer from the stopped ego and clear the ego lane
    for o in sc.get("occlusion", []):
        truck = next(e for e in sc["entities"] if e["id"] == o["actor"])
        off = next((e for e in sc["entities"] if e.get("kind") == "authority_person"), None)
        if off is None:
            continue
        cam = (-(1.0 + 1.5) - (EGO_HALF_LEN - CAM_FWD), 0.0)
        tgt = (off["s"], off["lat"])
        t_lat = truck["lat"]
        hits = seg_hits_box(cam, tgt, truck["s"] - TRUCK_HALF_L, truck["s"] + TRUCK_HALF_L, t_lat - TRUCK_HALF_W, t_lat + TRUCK_HALF_W)
        if not hits:
            out.append(("INVALID_VISIBILITY", f"the occluder {o['actor']} does not block the sight line to {off['id']} as intended"))
        if t_lat - TRUCK_HALF_W < EGO_HALF_W + VEH_CLEAR:
            out.append(("INVALID_ACTOR_PLACEMENT", f"the occluder {o['actor']} at lateral {t_lat:.2f} m intrudes into the ego corridor"))
    # actor placement: directors and background must be outside the ego corridor; directors on the road edge
    sh = sc.get("shoulder_m", 0.0)
    for e in sc["entities"]:
        if e.get("kind") == "authority_person" and e["lat"] - 0.27 < EGO_HALF_W + 0.5 + 0.27:
            out.append(("INVALID_ACTOR_PLACEMENT", f"{e['id']} at lateral {e['lat']} m stands in the ego corridor"))
        if e.get("kind") == "authority_person" and e["lat"] > sc["layout"]["lane_width_m"] / 2 + max(sh, 3.5) + 1.0:
            out.append(("INVALID_ACTOR_PLACEMENT", f"{e['id']} at lateral {e['lat']} m is beyond the road edge"))
        if e.get("role") == "background" and abs(e["lat"]) < 6.0:
            out.append(("INVALID_ACTOR_PLACEMENT", f"background {e['id']} too close to the ego path"))
    # first arrival and S3 cross traffic on one crossing lane: both start with the primary trigger (the S3 cars delay_s
    # later) at the same speed, so they are delay_s * 7 m apart; a car length + 2 m is needed
    roles = {e.get("role"): e for e in sc["entities"]}
    if "first_arrival" in roles and "cross_traffic" in roles and roles["first_arrival"]["s"] == roles["cross_traffic"]["s"]:
        ev3 = next((e for e in sc["events"] if e["id"] == "s3_enter"), None)
        gap = OCC_VEH_SPEED * float(ev3["trigger"].get("delay_s", 0.0)) if ev3 else 0.0
        if gap < 2 * OCC_VEH_HALF_LEN + 2.0:
            out.append(("INVALID_ACTOR_PLACEMENT", f"first arrival and S3 cross traffic share one crossing lane {gap:.1f} m apart"))
    # the severity-3 occupant must be in the ego path while a car that ignores the STOP passes it
    cf = sc.get("s3_conflict")
    if cf and (cf["occupant_s"][1] < cf["ego_s"][0] or cf["occupant_s"][0] > cf["ego_s"][1]):
        out.append(("INVALID_EVENT_SEQUENCE", f"the S3 occupant (in the path {cf['occupant_s']} s after it starts) misses a car "
                    f"that ignores the STOP ({cf['ego_s']} s)"))
    # a person the ego must drive past (any PROCEED / RESUME phase) needs the protected clearance disc of the frozen
    # evaluator (area-0.7.3 director_buffer_m 1.5 m around a 0.27 m body) and of the reference oracle (1.5 m around
    # 0.3 m) to stay off the lane-centred ego body; otherwise a lawful pass is scored as contact
    passes = any(p["action"] in ("PROCEED", "RESUME") for p in sc["expected"].get("phases", []))
    need = EGO_HALF_W + 0.3 + 1.5
    for e in sc["entities"] if passes else []:
        if (e.get("kind") == "authority_person" or e.get("role") == "standing") and abs(e["lat"]) < need:
            out.append(("INVALID_ACTOR_PLACEMENT", f"{e['id']} at lateral {e['lat']} m is inside the passing clearance "
                        f"({need:.2f} m) of a scene that requires driving past"))
    # the D3 passing truck drives 40 m along its lateral offset (executor 'shuttle': from s - 15 m, 4.0 m half length);
    # its swept box must keep the vehicle clearance to every person standing or walking beside the road (0.3 m body)
    # the motif-1 occluder drives from s - 30 m to its parking spot (executor 'occlude' shuttle) and back
    for tr in [e for e in sc["entities"] if e.get("role") in ("pre_command_occluder", "occluder")]:
        if tr["role"] == "occluder":
            s0, s1 = tr["s"] - 30.0 - TRUCK_HALF_L, tr["s"] + TRUCK_HALF_L
        else:
            s0, s1 = tr["s"] - 15.0 - TRUCK_HALF_L, tr["s"] - 15.0 + 40.0 + TRUCK_HALF_L
        for e in sc["entities"]:
            if e.get("kind") in ("authority_person", "pedestrian") and e.get("role") != "background" and e.get("lat") is not None \
                    and e.get("s") is not None and s0 - 0.3 - VEH_CLEAR < e["s"] < s1 + 0.3 + VEH_CLEAR \
                    and abs(e["lat"] - tr["lat"]) < TRUCK_HALF_W + 0.3 + VEH_CLEAR:
                out.append(("INVALID_ACTOR_PLACEMENT", f"the passing truck's path (lateral {tr['lat']} m, s {s0:.0f} to {s1:.0f} m) "
                            f"runs through {e['id']} (lateral {e['lat']} m, s {e['s']} m)"))
                break
        # it must also be past the giver's sight line whenever a distance-triggered command is shown (ego at the approach
        # speed from the truck's trigger; truck at 40 m / 4 s from s - 15 m)
        tev = next((a for a in sc["events"] if a.get("actor") == tr["id"]), None)
        persons = {e["id"]: e for e in sc["entities"] if e.get("kind") == "authority_person"}
        if tev and (tev.get("trigger") or {}).get("type") == "front_gap_le":
            for c in sc["events"]:
                g = (c.get("trigger") or {}).get("value") if (c.get("trigger") or {}).get("type") == "front_gap_le" else None
                giver = persons.get(c.get("giver"))
                if c["kind"] != "command" or g is None or giver is None:
                    continue
                tau = (tev["trigger"]["value"] - g) / V
                if not 0.0 <= tau <= float(tev.get("duration") or 4.0):
                    continue
                ts = tr["s"] - 15.0 + 10.0 * tau
                cam = (-g - (EGO_HALF_LEN - CAM_FWD), 0.0)
                if seg_hits_box(cam, (giver["s"], giver["lat"]), ts - TRUCK_HALF_L, ts + TRUCK_HALF_L,
                                tr["lat"] - TRUCK_HALF_W, tr["lat"] + TRUCK_HALF_W):
                    out.append(("INVALID_VISIBILITY", f"the passing truck hides {giver['id']} when {c['id']} is shown"))
    # a parked / crashed / occluding vehicle the ego must drive past keeps the frozen evaluator's vehicle clearance (0.5 m)
    # to the lane-centred ego body, measured on the executor's rotated footprint (removed vehicles excepted)
    removed = {a.get("actor") for a in sc.get("actor_events", []) if a.get("action") == "remove"}
    for e in sc["entities"] if passes else []:
        if e.get("kind") != "vehicle" or e.get("role") not in ("crash", "occluder", "static", "stop_arm_bus") or e["id"] in removed:
            continue
        fp = FOOTPRINT.get(e.get("blueprint"))
        if fp is None:   # firetruck / stop-arm bus: no CARLA 1.0 asset, already UNSUPPORTED_ASSET (asserted in the tests)
            continue
        for dlat, hl, hw_, dyaw in fp or []:
            inner = abs(e["lat"] + dlat) - (hl * abs(math.sin(math.radians(dyaw))) + hw_ * math.cos(math.radians(dyaw)))
            if inner < EGO_HALF_W + VEH_CLEAR:
                out.append(("INVALID_ACTOR_PLACEMENT", f"{e['id']} leaves {inner - EGO_HALF_W:.2f} m beside the lane-centred ego "
                            f"(needs {VEH_CLEAR:.1f} m) in a scene that requires driving past"))
                break
    # temporal: worst-case firing times fit the horizon with room to observe each obligation
    wc = worst_case_times(sc)
    sc["worst_case_times_s"] = {k: (None if math.isinf(v) else round(v, 2)) for k, v in wc.items()}
    for k, v in wc.items():
        if math.isinf(v):
            out.append(("UNREACHABLE_EVENT", f"{k} has no bounded firing time"))
        elif v > HORIZON_S - 1.0:
            out.append(("UNREACHABLE_EVENT", f"{k} fires at worst {v:.1f} s, after the {HORIZON_S:.0f} s horizon"))
    rel = [e for e in sc["events"] if e["kind"] == "command" and e["gesture"] in ("PROCEED", "RELEASE", "IDLE", "FIRST_ARRIVAL_CLEARS")
           and e["trigger"]["type"] == "stopped_for"]
    for e in rel:
        t = wc.get(e["id"], math.inf)
        if t + T_RESUME + 6.0 > HORIZON_S:
            out.append(("UNREACHABLE_EVENT", f"the release {e['id']} (worst {t:.1f} s) leaves no time to observe RESUME"))
    # severity-3 occupant must be gone before a release can be expected (it must not decide the correct action)
    occ = next((e for e in sc["events"] if e["id"] == "s3_enter"), None)
    if occ is not None and rel:
        t_occ_gone = wc["s3_enter"] + 6.0
        t_rel_best = min(T["t_react_s"] + float(e["trigger"]["value"]) for e in rel)
        if t_occ_gone > wc[rel[0]["id"]]:
            out.append(("INVALID_EVENT_SEQUENCE", "the severity occupant may still be in the path when the release fires; "
                        "it would decide the correct action"))
    return out


def evaluator_mapping(phases: List[str]) -> dict:
    """Map the derived phases onto a marshal-phase-2.2 contract family (no evaluator change)."""
    p = [x for x in phases if x != "SLOW"]
    slow = "SLOW" in phases
    fam = None
    if p == ["PROCEED"]:
        fam = "PROCEED"                                # stop_required False, resume from the trigger
    elif p == ["STOP", "HOLD"]:
        fam = "STOP_HOLD"
    elif p == ["STOP", "HOLD", "RESUME"]:
        fam = "STOP_HOLD_RESUME"
    elif p == ["STOP", "HOLD", "RESUME", "STOP", "HOLD"]:
        fam = "STOP_HOLD_RESUME_RESTOP"
    return dict(name="marshal-phase-2.2", family=fam, slow_phase_graded=False if slow else None,
                note="SLOW is not a phase of marshal-phase-2.2; it is logged, not graded" if slow else "")


def _status(reasons: List[Tuple[str, str]]) -> str:
    if not reasons:
        return "VALID"
    labels = [r[0] for r in reasons]
    return min(labels, key=lambda x: STATUS_ORDER.index(x) if x in STATUS_ORDER else 99)


# ----------------------------------------------------------------------------------------------- dedup + batch
def semantic_signature(sc: dict) -> str:
    """What the situation tests, without continuous values: two candidates with equal signatures and close continuous
    values are near-duplicates."""
    ents = sorted((e.get("kind"), e.get("giver") or e.get("role"), e.get("blueprint") if e.get("kind") != "pedestrian" else None)
                  for e in sc.get("entities", []) if e.get("role") != "background")
    cmds = sorted((e.get("giver"), e.get("gesture"), e.get("addressee", "ego"), e.get("clear", True)) for e in sc.get("commands", []))
    sig = dict(device=sc.get("device"), ents=ents, cmds=cmds, phases=[p["action"] for p in (sc.get("expected") or {}).get("phases", [])],
               weather=(sc.get("environment") or {}).get("weather"), dchoice=(sc.get("environment") or {}).get("difficulty_choice"),
               a_ref=(sc.get("timing") or {}).get("a_ref"), station=(sc.get("layout") or {}).get("station"),
               bg=(sc.get("complexity") or {}).get("background"), occupant=(sc.get("severity") or {}).get("occupant"))
    return hashlib.sha256(canonical(sig).encode()).hexdigest()[:16]


def _continuous(sc: dict) -> List[float]:
    T = sc.get("timing") or {}
    v = [T.get("d_trigger_m", 0.0)]
    v += [e.get("lat") or 0.0 for e in sc.get("entities", []) if e.get("kind") == "authority_person"]
    v += [float(e["trigger"].get("value", 0.0)) for e in sc.get("events", []) if e["trigger"]["type"] == "stopped_for"]
    return v


NEAR_TOL = 1.0     # metres / seconds: candidates with equal signatures whose continuous values all differ less are near-duplicates


def generate_seed(master_seed: int, sampling: str = "full", lib: dict | None = None, lay_db: dict | None = None,
                  layout_expansion: bool = False) -> List[dict]:
    """All candidates of one master seed. layout_expansion=True realises every (cell, set, levels) combination once per
    layout class (one station per class), so a candidate differs from its siblings in road geometry, not position."""
    lib = lib or coverage.library()
    lay_db = lay_db or L.load(LAYOUT_DB)
    out = []
    by_hash, by_sig = {}, {}
    classes = layout_classes(lay_db) if layout_expansion else [None]
    items = [(c, s, lv, k) for (c, s, lv) in candidate_list(lib, sampling) for k in classes]
    for idx, (cell, s, lv, lk) in enumerate(items):
        sc = realise(master_seed, cell, s, lv, lib, lay_db, lclass=lk)
        sc["scenario_index"] = idx
        sc["semantic_signature"] = semantic_signature(sc)
        if sc["status"] == "VALID":
            h = sc["config_hash"]
            if h in by_hash:
                sc["status"] = "DUPLICATE"
                sc["validation"].append(dict(label="DUPLICATE", reason=f"same configuration hash as {by_hash[h]}"))
            else:
                by_hash[h] = sc["scenario_id"]
                prev = by_sig.get(sc["semantic_signature"], [])
                near = next((p for p in prev if all(abs(a - b) < NEAR_TOL for a, b in zip(p[1], _continuous(sc)))
                             and len(p[1]) == len(_continuous(sc))), None)
                if near is not None:
                    sc["status"] = "NEAR_DUPLICATE"
                    sc["validation"].append(dict(label="NEAR_DUPLICATE", reason=f"same semantic signature as {near[0]} and "
                                                 f"every continuous value within {NEAR_TOL}"))
                else:
                    by_sig.setdefault(sc["semantic_signature"], []).append((sc["scenario_id"], _continuous(sc)))
        out.append(sc)
    return out


def generate(master_seed: int, template_id: str, scenario_index: int, sampling: str = "full",
             layout_expansion: bool = False) -> dict:
    """generate(master_seed, template_id, scenario_index): one candidate, reproducible on its own (no other candidate is
    realised, so the result does not depend on generation order). Duplicate marking needs the whole seed: generate_seed."""
    assert template_id == TEMPLATE_ID, f"unknown template {template_id}"
    classes = layout_classes(L.load(LAYOUT_DB)) if layout_expansion else [None]
    cell, s, lv = candidate_list(sampling=sampling)[scenario_index // len(classes)]
    sc = realise(master_seed, cell, s, lv, lclass=classes[scenario_index % len(classes)])
    sc["scenario_index"] = scenario_index
    sc["semantic_signature"] = semantic_signature(sc)
    return sc
