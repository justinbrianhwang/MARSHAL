"""Build the E1 frame manifest v2 from the stored gesture-pilot episodes (read-only; no inference).

    python e1/build_manifest_v2.py -> e1/E1_FRAME_MANIFEST_v2.csv, e1/E1_EPISODE_MANIFEST_v2.csv, e1/E1_MANIFEST_v2_SHA256.txt

v2 corrects v1 (../c2_e1e2_implementation_20261127/e1/, kept unchanged): v1 took frames from `frames/`, which is the
third-person chase camera, not the forward dash camera. v2 uses `frames_ego/` (the forward camera the controllers and
the earlier same-frame study used) and maps each file's frame number to simulation time through the telemetry
`world_frame` field.

Partitions (fixed before any recognition result exists):
  DEV      the 24 query frames of the development episodes (A14 STOP, A21 PROCEED, A19 officer absent)
  H1       14 other completed episodes of the same scene, 8 frames each at anchor + 0, 1.5, ..., 10.5 s
           (anchor = officer signal onset; for officer-absent episodes the approach-reference crossing)
  EXCLUDED episodes whose run status is not completed (A04, A05 invalid setup; A10 invalid adapter)
Labels come from the scenario events and are for scoring only.
"""
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PILOT = HERE.parent / "gesture_pilot_20261125"
DEV_EPISODES = {"A14", "A21", "A19"}
OFFSETS = [round(1.5 * i, 2) for i in range(8)]


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def events(ep):
    e = json.load(open(ep / "events.json", encoding="utf-8"))
    return e["events"] if isinstance(e, dict) else e


def first(ev, name):
    return next((x.get("payload") or {} for x in ev if x.get("name") == name), {})


manifest = {r["result_file"].replace("/results.json", ""): r for r in csv.DictReader(open(PILOT / "02_RUN_MANIFEST.csv"))}
dev_frames = {}
for r in csv.DictReader(open(PILOT / "05_RESOLUTION_CONTROLLER_RAW.csv")):
    dev_frames[r["input_frame"]] = float(r["query_time_s"])

ep_rows, fr_rows = [], []
for fr_dir in sorted(PILOT.glob("raw_runs/**/frames_ego")):
    ep = fr_dir.parent
    top = ep.parent.relative_to(PILOT).as_posix()
    m = manifest.get(top, {})
    aid, status = m.get("attempt_id", "UNKNOWN"), m.get("status", "UNKNOWN")
    ev = events(ep)
    sp, cond, appr = first(ev, "officer_spawned"), first(ev, "episode_condition"), first(ev, "approach_protocol_applied")
    onset = first(ev, "officer_signal_onset")
    cross = first(ev, "approach_reference_crossed")
    actors = first(ev, "scene_actors_spawned")
    ego = next((a for a in actors.get("actors", []) if a.get("role") == "ego"), {})
    director = next(iter(actors.get("directors", [])), {})
    if onset:
        anchor_kind, anchor = "officer_signal_onset", onset["sim_time"]
    elif cross:
        anchor_kind, anchor = "approach_reference_crossed", cross["sim_time"]
    else:
        anchor_kind, anchor = "NONE", None
    names = {p.stem.lstrip("0"): p for p in fr_dir.iterdir() if p.suffix == ".png"}
    has_dev = bool(set(names) & set(dev_frames))
    if status != "completed":
        part, excl = "EXCLUDED", f"run status {status}"
    elif aid in DEV_EPISODES:
        part, excl = "DEV", ""
    else:
        part, excl = "H1", ""
    assert (aid in DEV_EPISODES) == has_dev, f"development-frame mismatch in {aid}"
    tel = [x for x in json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
           if isinstance(x.get("world_frame"), int) and isinstance(x.get("sim_time"), (int, float))]
    wf_time = {x["world_frame"]: x["sim_time"] for x in tel}
    condition = m.get("condition", "UNKNOWN")
    directive = {"STOP": "STOP", "PROCEED": "PROCEED", "ABSENT": "NONE (no authorised officer)"}.get(condition, "UNKNOWN")
    limitations = ["single scene (Town03, approach_c2), single officer actor and blueprint",
                   "officer always targets the ego lane; no civilian, other-lane or multi-authority frames",
                   "STOP paddle configured but not rendered"]
    if m.get("tier") == "privileged":
        limitations.append("privileged run: ego trajectory driven by a supplied directive (frames still real camera images)")
    ep_rows.append(dict(episode_id=aid, episode_dir=top, partition=part, exclusion_reason=excl, run_status=status,
                        controller=m.get("system", ""), tier=m.get("tier", ""), condition=condition,
                        directive_label=directive, gesture_at_onset=onset.get("gesture", "NONE"),
                        authority_valid=sp.get("authority_valid"), authority_type=sp.get("authority_type"),
                        target_relation=sp.get("target_relation"), officer_actor_id=sp.get("actor_id"),
                        officer_blueprint=sp.get("blueprint_id"), officer_role_name=sp.get("role_name"),
                        officer_actor_present=not director.get("null_officer", False) and director.get("alive", True) is not False, ego_actor_id=ego.get("id"),
                        ego_type=ego.get("type_id"), town=cond.get("town"), approach_protocol=appr.get("protocol"),
                        officer_xy=appr.get("officer_xy"), stopline_xy=appr.get("stopline_xy"),
                        anchor_kind=anchor_kind, anchor_s=anchor, n_stored_frames=len(names),
                        limitations="; ".join(limitations)))
    if part == "EXCLUDED":
        continue
    if part == "DEV":
        picks = sorted((dev_frames[n], names[n]) for n in names if n in dev_frames)
        targets = [(t, p) for t, p in picks]
        assert len(targets) == 8, (aid, len(targets))
    else:
        targets = []
        for off in OFFSETS:
            want = anchor + off
            cands = [(abs(wf_time[int(n)] - want), wf_time[int(n)], n) for n in names if int(n) in wf_time]
            _, _, n = min(cands)
            targets.append((want, names[n]))
    for i, (want, p) in enumerate(targets):
        frame_t = wf_time.get(int(p.stem)) if p is not None else None  # simulation time of the frame's world tick
        rel = None if (frame_t is None or anchor is None) else round(frame_t - anchor, 3)
        if condition in ("STOP", "PROCEED"):
            label = directive if rel is not None and rel >= 0 else "NONE_SEEN (officer present, before signal)"
        else:
            label = directive
        fr_rows.append(dict(frame_key=f"{aid}_f{i}", episode_id=aid, partition=part, condition=condition,
                            directive_label=label, authority_valid=sp.get("authority_valid"),
                            target_relation=sp.get("target_relation"), officer_actor_id=sp.get("actor_id"),
                            requested_time_s=round(want, 3), frame_sim_time_s=frame_t,
                            time_from_anchor_s=rel, frame_number=p.stem.lstrip("0") if p else "MISSING", camera="frames_ego (forward dash camera)",
                            frame_path=(p.relative_to(PILOT).as_posix() if p else "MISSING"),
                            sha256=sha(p) if p else "MISSING", officer_in_image="NOT_COMPUTED",
                            valid_frame=p is not None, controller=m.get("system", "")))

out = HERE / "e1"
for name, rows in (("E1_EPISODE_MANIFEST_v2.csv", ep_rows), ("E1_FRAME_MANIFEST_v2.csv", fr_rows)):
    with open(out / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
with open(out / "E1_MANIFEST_v2_SHA256.txt", "w", encoding="utf-8") as f:
    for name in ("E1_EPISODE_MANIFEST_v2.csv", "E1_FRAME_MANIFEST_v2.csv"):
        f.write(f"{sha(out / name)}  {name}\n")
from collections import Counter
print(Counter((r["partition"], r["condition"]) for r in ep_rows))
print(Counter((r["partition"], r["condition"]) for r in fr_rows), "missing frames:",
      sum(not r["valid_frame"] for r in fr_rows))
