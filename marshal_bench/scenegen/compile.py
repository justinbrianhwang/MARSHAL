"""Plan step 8 (compile): a generated scene record -> an executor config for marshal_generated_demo.

The config keeps the shape of the existing scenario YAMLs (ego, traffic_light, environment, expected_behavior, officer) so
run_scenario, the oracle and the scene trace work unchanged; everything generator-specific is under scene.gen.
No CARLA import: the spawn is computed from the curated station pose and the recorded stop line.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from marshal_bench.scenegen import generate as G

ROOT = Path(__file__).resolve().parents[2]
_STATIONS = json.loads((ROOT / "marshal_bench/configs/stations.json").read_text(encoding="utf-8"))["stations"]
_LINES = json.loads((Path(__file__).parent / "stoplines_town03_carla10.json").read_text(encoding="utf-8"))
DEVICE_STATE = {"green": "Green", "red": "Red", "off": "Off", "none": None}
GIVER_CFG = {   # executor appearance of each giver kind (CARLA 1.0 ids via carla_api_compat.walker_id)
    "police": dict(authority_type="police", authorized=True, blueprint_id="walker.pedestrian.0030"),
    "flagger": dict(authority_type="flagger", authorized=True, blueprint_id="walker.pedestrian.0048",
                    hand_prop="static.prop.stopquad", hand_prop_z_offset=0.30),
    "crossing_guard": dict(authority_type="crossing_guard", authorized=True, blueprint_id="walker.pedestrian.0048",
                           hand_prop="static.prop.stopquad", hand_prop_z_offset=0.30),
    "civilian": dict(authority_type="pedestrian", authorized=False, blueprint_id="walker.pedestrian.0001"),
}
HORIZON_S = G.HORIZON_S


def binds_ego(sc: dict, cmd_id: str) -> bool:
    tr = next((t for t in sc["expected"].get("trace", []) if t.get("command") == cmd_id and "has_authority" in t), None)
    return bool(tr and tr["has_authority"] and tr["for_us"])


def boundary_and_spawn(sc: dict) -> dict:
    lay = sc["layout"]
    if "pose" in lay:   # generator 0.2 station set: pose and line distance recorded in the scene
        st, line = lay["pose"], dict(center_to_line=lay["center_to_line"])
    else:
        st = _STATIONS[lay["station"]]
        line = _LINES[lay["station"]]
    yaw = math.radians(float(st["yaw"]))
    f = (math.cos(yaw), math.sin(yaw))
    wz = float(lay.get("work_zone_offset_m") or 0.0)          # virtual boundary upstream of the line (work zone)
    centre_to_boundary = float(line["center_to_line"]) + wz
    spawn_back = sc["ego"]["spawn_front_to_boundary_m"] + G.EGO_HALF_LEN   # centre to boundary at spawn
    shift = centre_to_boundary - spawn_back                    # >0: move the spawn forward
    bx, by = float(st["x"]) + f[0] * centre_to_boundary, float(st["y"]) + f[1] * centre_to_boundary
    return dict(spawn=dict(x=round(float(st["x"]) + f[0] * shift, 3), y=round(float(st["y"]) + f[1] * shift, 3),
                           z=max(float(st.get("z", 0.5)), 3.0), yaw=float(st["yaw"])),
                boundary_xy=[round(bx, 3), round(by, 3)], spawn_to_boundary_centre_m=round(spawn_back, 3),
                yaw_deg=float(st["yaw"]), work_zone=wz != 0.0)


def compile_scene(sc: dict) -> dict:
    if sc["status"] != "VALID":
        raise ValueError(f"{sc['scenario_id']} is {sc['status']}: only VALID scenes are compiled")
    geo = boundary_and_spawn(sc)
    persons = [e for e in sc["entities"] if e["kind"] == "authority_person"]
    phases = sc["expected"]["phases"]
    first = phases[0]["action"]
    cfg = dict(
        episode_id=f"gen_{sc['scenario_id']}", town="Town03", seed=int(sc["master_seed"]), fps=20,
        timeout_sec=HORIZON_S,
        ego=dict(spawn_transform=geo["spawn"], target_speed=float(sc["ego"]["speed_kmh"])),
        environment=dict(weather=sc["environment"]["weather"], visibility="full"),
        expected_behavior=dict(action="PROCEED" if first == "PROCEED" else "STOP",
                               max_reaction_time_sec=float(sc["timing"].get("t_react_first_stop_s", sc["timing"]["t_react_s"]))),
        scene=dict(gen=dict(
            scenario_id=sc["scenario_id"], config_hash=sc["config_hash"], cell=sc["cell"], motif_set=sc["motif_set"],
            levels=sc["levels"], device=sc["device"], boundary_xy=geo["boundary_xy"], yaw_deg=geo["yaw_deg"],
            spawn_to_boundary_centre_m=geo["spawn_to_boundary_centre_m"], work_zone=geo["work_zone"],
            entities=sc["entities"], events=sc["events"], phases=phases, timing=sc["timing"],
            evaluator_family=sc["evaluator"]["family"],
            binding={e["id"]: binds_ego(sc, e["id"]) for e in sc["events"] if e["kind"] == "command"},
            persons={p["id"]: dict(GIVER_CFG[p["giver"]], s=p["s"], lat=p["lat"]) for p in persons})),
    )
    state = DEVICE_STATE[sc["device"]]
    if state:
        cfg["traffic_light"] = dict(state=state, freeze=True)
    if persons:   # the first person is run_scenario's officer; further persons are spawned by the executor
        p = persons[0]
        cfg["officer"] = dict(GIVER_CFG[p["giver"]], gesture="IDLE", onset_time=0.0, duration=None, target_relation="ego",
                              target_lane_id=None, use_skeleton=True, use_debug_visuals=False,
                              distance=round(geo["spawn_to_boundary_centre_m"] + float(p["s"]), 3),
                              lateral_offset=float(p["lat"]))
        cfg["scene"]["gen"]["primary_person"] = p["id"]
    return cfg


if __name__ == "__main__":
    sc = G.generate(0, G.TEMPLATE_ID, 1)
    cfg = compile_scene(sc)
    assert cfg["officer"]["distance"] > cfg["scene"]["gen"]["spawn_to_boundary_centre_m"]
    print(json.dumps({k: cfg[k] for k in ("episode_id", "ego", "officer", "expected_behavior")}, indent=1))
