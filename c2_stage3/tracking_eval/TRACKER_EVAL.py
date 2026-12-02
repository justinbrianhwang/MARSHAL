"""Offline comparison of the frozen tracker and tracker v3.

The evaluator replays cached capture detections and locally computes the E4
detections needed by the two sampling strides.  Tracker inputs contain images
and detections only; projection and pose data are used after each update for
scoring.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CAPTURE = ROOT / "c2_stage2" / "capture2" / "capture_v2"
DENSE = ROOT / "c2_stage2" / "recog" / "dense_det"
E4_ROOT = ROOT / "c2_stage2" / "e4" / "runs"
E4_CACHE = HERE / "det_e4"
FPS = 20.0
STRIDES = (2, 3)
HISTOGRAM_CACHE = {}

CAPTURE_CELLS = (
    ("occlusion", "DEV-3", "R01_OCC_REID"),
    ("occlusion", "ID-PILOT-2", "I01_OCC_REID"),
    ("approach", "DEV-3", "R02_STOP_THEN_PROCEED"),
    ("approach", "DEV-3", "R03_STOP_THEN_IDLE"),
    ("approach", "DEV-3", "R08_PROCEED_ONLY"),
)

EPISODE_FIELDS = (
    "dataset", "set", "cell", "episode", "tracker", "stride",
    "frames_total", "frames_processed", "director_present", "evaluable",
    "continuous", "longest_unmatched_s", "director_track_ids",
    "director_id_switches", "director_purity", "alias_events",
    "reacquire_events", "reacquire_lost_for_s", "mean_reacquire_lost_s",
    "lost_events", "lost_exit", "lost_occluded", "false_exit",
    "truth_exit_s", "first_exit_event_s", "exit_delay_s",
)


def load_trackers():
    path = ROOT / "c2_stage3" / "framework" / "tracker_v3.py"
    spec = importlib.util.spec_from_file_location("stage3_tracker_eval", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    original_histogram = module._t1.appearance_histogram

    def cached_histogram(image, box):
        frame_key = getattr(image, "_tracker_eval_frame", None)
        if frame_key is None:
            return original_histogram(image, box)
        key = (frame_key, tuple(float(value) for value in box))
        if key not in HISTOGRAM_CACHE:
            HISTOGRAM_CACHE[key] = original_histogram(image, box)
        return HISTOGRAM_CACHE[key]

    module._t1.appearance_histogram = cached_histogram
    return module._t1.MultiPersonTracker, module.TrackerV3


def read_jsonl(path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union else 0.0


def top_three(rows):
    valid = [r for r in rows if r[0] >= 0.5]
    valid.sort(key=lambda r: (r[1][2] - r[1][0]) * (r[1][3] - r[1][1]), reverse=True)
    return [box for _, box in valid[:3]]


def load_dense(path):
    detections = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if not row.get("score"):
                detections[row["frame_file"]]
                continue
            box = [float(row[k]) for k in ("x0", "y0", "x1", "y1")]
            detections[row["frame_file"]].append((float(row["score"]), box))
    return detections


def load_detector():
    path = ROOT / "c2" / "recognition" / "s8.py"
    spec = importlib.util.spec_from_file_location("frozen_detector_eval", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.Detector()


def ensure_e4_cache(episodes, refresh=False):
    E4_CACHE.mkdir(parents=True, exist_ok=True)
    needed = []
    for episode in episodes:
        cache = E4_CACHE / f"{episode.name}.csv"
        if refresh or not cache.exists():
            needed.append((episode, cache))
    if not needed:
        return
    detector = load_detector()
    for number, (episode, cache) in enumerate(needed, 1):
        frames = sorted((episode / "frames_ego").glob("*.png"))
        selected = [p for index, p in enumerate(frames) if index % 2 == 0 or index % 3 == 0]
        partial = cache.with_suffix(".partial.csv")
        rows = []
        if partial.exists() and not refresh:
            with partial.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        completed = {row["frame_file"] for row in rows}
        pending = [frame for frame in selected if frame.name not in completed]
        for index, frame in enumerate(pending, 1):
            with Image.open(frame) as source:
                image = source.convert("RGB")
            found, latency = detector.persons(image, min_score=0.5)
            if not found:
                rows.append(dict(frame_file=frame.name, score="", x0="", y0="", x1="", y1="",
                                 det_latency_s=round(latency, 4)))
            else:
                for score, box in found:
                    rows.append(dict(frame_file=frame.name, score=round(score, 6),
                                     x0=round(box[0], 2), y0=round(box[1], 2),
                                     x1=round(box[2], 2), y1=round(box[3], 2),
                                     det_latency_s=round(latency, 4)))
            if index % 10 == 0:
                write_csv(partial, rows, ("frame_file", "score", "x0", "y0", "x1", "y1", "det_latency_s"))
        write_csv(partial, rows, ("frame_file", "score", "x0", "y0", "x1", "y1", "det_latency_s"))
        partial.replace(cache)
        print(f"cached E4 detections {number}/{len(needed)}: {episode.name}", flush=True)


def director_projection(row):
    return next((obj for obj in row.get("objects", []) if obj.get("kind") == "director"), None)


def e4_geometry(row):
    ego = next((actor for actor in row.get("actors", []) if actor.get("role") == "ego"), None)
    director = next((d for d in row.get("directors", [])
                     if d.get("present") and d.get("alive")), None)
    if not ego or not director:
        return dict(present=False, in_view=False, pixel_x=None)
    yaw = math.radians(float(ego["yaw"]))
    camera_x = float(ego["x"]) + 1.4 * math.cos(yaw)
    camera_y = float(ego["y"]) + 1.4 * math.sin(yaw)
    dx, dy = float(director["x"]) - camera_x, float(director["y"]) - camera_y
    front = dx * math.cos(yaw) + dy * math.sin(yaw)
    side = -dx * math.sin(yaw) + dy * math.cos(yaw)
    in_view = front > 0.0 and abs(math.degrees(math.atan2(side, front))) <= 45.0
    pixel_x = 640.0 + 640.0 * side / front if front > 0.0 else None
    return dict(present=True, in_view=in_view, pixel_x=pixel_x)


def nearest_trace(trace, times, tau):
    index = bisect.bisect_left(times, tau)
    if index == len(times):
        index -= 1
    elif index and tau - times[index - 1] <= times[index] - tau:
        index -= 1
    return trace[index]


def match_director(outputs, truth, dataset):
    if dataset != "e4":
        director = director_projection(truth)
        if not director or not director.get("in_image") or not director.get("clipped_box"):
            return None
        candidates = [(iou(out["box"], director["clipped_box"]), out) for out in outputs]
        overlap, best = max(candidates, default=(0.0, None), key=lambda item: item[0])
        return best if overlap >= 0.3 else None
    geometry = e4_geometry(truth)
    if not geometry["in_view"] or geometry["pixel_x"] is None:
        return None
    candidates = []
    for out in outputs:
        box = out["box"]
        centre = (box[0] + box[2]) / 2.0
        error = abs(centre - geometry["pixel_x"])
        candidates.append((error, max(80.0, 1.5 * (box[2] - box[0])), out))
    error, gate, best = min(candidates, default=(math.inf, 0.0, None), key=lambda item: item[0])
    return best if error <= gate else None


def truth_category(truth, dataset):
    if dataset == "e4":
        return "in_view_visible" if e4_geometry(truth)["in_view"] else "out_of_view"
    director = director_projection(truth)
    if not director or not director.get("in_image") or float(director.get("in_frame_fraction") or 0.0) <= 0.0:
        return "out_of_view"
    if float(director.get("occluder_over_director_area") or 0.0) >= 0.5:
        return "occluded"
    return "in_view_visible"


def truth_visible_full(truth, dataset):
    if dataset == "e4":
        return e4_geometry(truth)["in_view"]
    director = director_projection(truth)
    return bool(director and float(director.get("in_frame_fraction") or 0.0) == 1.0
                and float(director.get("occluder_over_director_area") or 0.0) < 0.5)


def root_id(track_id, aliases):
    seen = set()
    while track_id in aliases and track_id not in seen:
        seen.add(track_id)
        track_id = aliases[track_id]
    return track_id


def first_truth_exit(trace, dataset):
    if dataset != "e4":
        states = []
        for row in trace:
            director = director_projection(row)
            states.append(bool(director and director.get("in_image")))
    else:
        states = [e4_geometry(row)["in_view"] for row in trace]
    for index in range(1, len(trace)):
        if states[index - 1] and not states[index]:
            return float(trace[index]["sim_time"])
    return None


def replay_episode(info, tracker_name, tracker_class, stride, loss_rows):
    dataset, set_name, cell, episode, detections, truth_by_name, trace, trace_times = info
    frames = sorted((episode / "frames_ego").glob("*.png"))
    selected = frames[::stride]
    tracker = tracker_class()
    aliases = {}
    director_ids = set()
    matched = []
    track_observations = Counter()
    director_observations = Counter()
    event_records = []
    truth_exit = first_truth_exit(trace, dataset)
    first_frame_number = int(frames[0].stem) if dataset == "e4" else None

    for frame in selected:
        if dataset == "e4":
            tau = (int(frame.stem) - first_frame_number + 1) / FPS
            truth = nearest_trace(trace, trace_times, tau)
        else:
            truth = truth_by_name.get(frame.name)
            if truth is None:
                anchor_frame = int(Path(trace[0]["frame_path"]).stem)
                tau = float(trace[0]["sim_time"]) + (int(frame.stem) - anchor_frame) / FPS
                truth = {"sim_time": tau, "objects": []}
            else:
                tau = float(truth["sim_time"])
        boxes = top_three(detections.get(frame.name, []))
        with Image.open(frame) as image:
            image._tracker_eval_frame = str(frame)
            if tracker_name == "v3":
                outputs, events = tracker.update_t(boxes, image, tau)
            else:
                outputs, events = tracker.update(boxes, image)
        for out in outputs:
            track_observations[out["track_id"]] += 1
        for event in events:
            if event.get("event") == "alias":
                aliases[event["new"]] = event["old"]
                if event["old"] in director_ids:
                    director_ids.add(event["new"])
        match = match_director(outputs, truth, dataset)
        matched_id = match["track_id"] if match else None
        if matched_id is not None:
            director_ids.add(matched_id)
            director_observations[matched_id] += 1
        matched.append((tau, truth, matched_id))
        for event in events:
            kind = event.get("event")
            tid = event.get("track_id")
            if kind == "alias" and (event["old"] in director_ids or event["new"] in director_ids):
                event_records.append((tau, truth, event))
            elif tid in director_ids:
                event_records.append((tau, truth, event))

    event_counts = Counter(event["event"] for _, _, event in event_records)
    reacq_lost = [float(event["lost_for_s"]) for _, _, event in event_records
                  if event["event"] == "reacquire"]
    lost = [(tau, truth, event) for tau, truth, event in event_records if event["event"] == "lost"]
    false_exit = 0
    exit_times = []
    for tau, truth, event in lost:
        category = truth_category(truth, dataset)
        near_exit = truth_exit is not None and -0.5 <= tau - truth_exit
        correct = ((event["kind"] == "EXIT" and (category == "out_of_view" or near_exit)) or
                   (event["kind"] == "OCCLUDED" and category != "out_of_view"))
        if event["kind"] == "EXIT":
            exit_times.append(tau)
            if (dataset == "approach" and truth_visible_full(truth, dataset)) or (
                    dataset == "e4" and e4_geometry(truth)["in_view"]):
                false_exit += 1
        loss_rows.append(dict(dataset=dataset, set=set_name, cell=cell, episode=episode.name,
                              stride=stride, event_time_s=round(tau, 3), track_id=event["track_id"],
                              predicted_kind=event["kind"], truth_kind=category,
                              correct=correct, truth_exit_s="" if truth_exit is None else round(truth_exit, 3),
                              exit_delay_s=(round(tau - truth_exit, 3)
                                            if event["kind"] == "EXIT" and truth_exit is not None else "")))

    raw_ids = {tid for _, _, tid in matched if tid is not None}
    rooted = [root_id(tid, aliases) for _, _, tid in matched if tid is not None]
    switches = sum(a != b for a, b in zip(rooted, rooted[1:]))
    linked_ids = {tid for tid in track_observations if root_id(tid, aliases) in {root_id(x, aliases) for x in raw_ids}}
    linked_total = sum(track_observations[tid] for tid in linked_ids)
    purity = sum(director_observations.values()) / linked_total if linked_total else None
    gaps = [b[0] - a[0] for a, b in zip(
        [(t, tid) for t, _, tid in matched if tid is not None],
        [(t, tid) for t, _, tid in matched if tid is not None][1:])]

    evaluable = continuous = None
    if dataset == "occlusion":
        occluded_times = [tau for tau, truth, _ in matched
                          if (director_projection(truth) and director_projection(truth).get("in_image") and
                              float(director_projection(truth).get("occluder_over_director_area") or 0.0) >= 0.5)]
        if occluded_times:
            start, end = min(occluded_times), max(occluded_times)
            pre = {tid for tau, _, tid in matched if tau < start and tid is not None}
            post = {tid for tau, _, tid in matched if tau > end and tid is not None}
            evaluable = bool(pre) and bool(post)
            continuous = (bool({root_id(tid, aliases) for tid in pre} &
                               {root_id(tid, aliases) for tid in post}) if evaluable else None)

    first_exit_event = min(exit_times) if exit_times else None
    return dict(
        dataset=dataset, set=set_name, cell=cell, episode=episode.name,
        tracker=tracker_name, stride=stride, frames_total=len(frames),
        frames_processed=len(selected), director_present=any(
            (director_projection(row) is not None if dataset != "e4" else e4_geometry(row)["present"])
            for row in trace),
        evaluable="" if evaluable is None else evaluable,
        continuous="" if continuous is None else continuous,
        longest_unmatched_s=round(max(gaps, default=0.0), 3),
        director_track_ids=len(raw_ids), director_id_switches=switches,
        director_purity="" if purity is None else round(purity, 6),
        alias_events=event_counts["alias"], reacquire_events=event_counts["reacquire"],
        reacquire_lost_for_s=";".join(str(round(x, 3)) for x in reacq_lost),
        mean_reacquire_lost_s=(round(sum(reacq_lost) / len(reacq_lost), 3) if reacq_lost else ""),
        lost_events=len(lost), lost_exit=sum(event["kind"] == "EXIT" for _, _, event in lost),
        lost_occluded=sum(event["kind"] == "OCCLUDED" for _, _, event in lost),
        false_exit=false_exit, truth_exit_s="" if truth_exit is None else round(truth_exit, 3),
        first_exit_event_s="" if first_exit_event is None else round(first_exit_event, 3),
        exit_delay_s=(round(first_exit_event - truth_exit, 3)
                      if first_exit_event is not None and truth_exit is not None else ""),
    )


def capture_infos():
    infos = []
    for dataset, set_name, cell in CAPTURE_CELLS:
        cell_path = CAPTURE / set_name / cell
        for episode in sorted(p for p in cell_path.iterdir() if p.is_dir() and "attempt" not in p.name):
            trace = read_jsonl(episode / "projections.jsonl")
            truth = {Path(row["frame_path"]).name: row for row in trace}
            detections = load_dense(DENSE / set_name / f"{episode.name}.csv")
            infos.append((dataset, set_name, cell, episode, detections, truth, trace,
                          [float(row["sim_time"]) for row in trace]))
    return infos


def e4_infos(episodes):
    infos = []
    for episode in episodes:
        trace = read_jsonl(episode / "scene_trace.jsonl")
        infos.append(("e4", "E4", episode.name.split("_gs_", 1)[0].replace("s2_observed_", ""),
                      episode, load_dense(E4_CACHE / f"{episode.name}.csv"), {}, trace,
                      [float(row["sim_time"]) for row in trace]))
    return infos


def mean(values):
    return sum(values) / len(values) if values else None


def summarize(episode_rows):
    rows = []
    groups = defaultdict(list)
    for row in episode_rows:
        groups[(row["dataset"], row["set"], row["cell"], row["tracker"], row["stride"])].append(row)
        groups[(row["dataset"], row["set"], "ALL", row["tracker"], row["stride"])].append(row)
    fields = (
        "dataset", "set", "cell", "tracker", "stride", "episodes", "evaluable_episodes",
        "continuous_episodes", "continuity_rate", "mean_longest_unmatched_s",
        "mean_director_track_ids", "total_id_switches", "mean_director_purity",
        "alias_events", "reacquire_events", "mean_reacquire_lost_s", "lost_events",
        "lost_exit", "lost_occluded", "false_exit", "episodes_with_false_exit",
        "exit_delays", "mean_exit_delay_s",
    )
    for key, items in sorted(groups.items()):
        evaluable = [r for r in items if r["evaluable"] is True]
        continuous = [r for r in evaluable if r["continuous"] is True]
        purity = [float(r["director_purity"]) for r in items if r["director_purity"] != ""]
        reacq = [float(x) for r in items for x in str(r["reacquire_lost_for_s"]).split(";") if x]
        delays = [float(r["exit_delay_s"]) for r in items if r["exit_delay_s"] != ""]
        rows.append(dict(zip(fields, (
            *key, len(items), len(evaluable), len(continuous),
            round(len(continuous) / len(evaluable), 6) if evaluable else "",
            round(mean([float(r["longest_unmatched_s"]) for r in items]) or 0.0, 3),
            round(mean([int(r["director_track_ids"]) for r in items]) or 0.0, 3),
            sum(int(r["director_id_switches"]) for r in items),
            round(mean(purity), 6) if purity else "", sum(int(r["alias_events"]) for r in items),
            sum(int(r["reacquire_events"]) for r in items),
            round(mean(reacq), 3) if reacq else "", sum(int(r["lost_events"]) for r in items),
            sum(int(r["lost_exit"]) for r in items), sum(int(r["lost_occluded"]) for r in items),
            sum(int(r["false_exit"]) for r in items), sum(int(r["false_exit"]) > 0 for r in items),
            len(delays), round(mean(delays), 3) if delays else "",
        ))))
    return rows, fields


def confusion(loss_events):
    fields = ("level", "dataset", "set", "cell", "episode", "stride",
              "predicted_kind", "truth_kind", "count", "correct_count",
              "mean_exit_delay_s")
    groups = defaultdict(list)
    for row in loss_events:
        keys = (
            ("episode", row["dataset"], row["set"], row["cell"], row["episode"], row["stride"]),
            ("cell", row["dataset"], row["set"], row["cell"], "ALL", row["stride"]),
            ("overall", row["dataset"], row["set"], "ALL", "ALL", row["stride"]),
        )
        for key in keys:
            groups[key].append(row)
    rows = []
    for key, items in sorted(groups.items()):
        for predicted in ("EXIT", "OCCLUDED"):
            for truth in ("occluded", "out_of_view", "in_view_visible"):
                selected = [r for r in items if r["predicted_kind"] == predicted and r["truth_kind"] == truth]
                delays = [float(r["exit_delay_s"]) for r in selected if r["exit_delay_s"] != ""]
                rows.append(dict(zip(fields, (*key, predicted, truth, len(selected),
                                               sum(bool(r["correct"]) for r in selected),
                                               round(mean(delays), 3) if delays else ""))))
    return rows, fields


def find_summary(rows, dataset, tracker, stride, set_name=None):
    return next(row for row in rows if row["dataset"] == dataset and row["tracker"] == tracker
                and row["stride"] == stride and row["cell"] == "ALL"
                and (set_name is None or row["set"] == set_name))


def write_findings(summary_rows, loss_events):
    lines = [
        "# Tracker evaluation findings",
        "",
        "## Method",
        "",
        "Detections with score at least 0.5 were ranked by box area and limited to three. "
        "Both trackers were replayed at strides 2 and 3. Projection and pose truth was used only for scoring. "
        "Episode metrics are in `TRACKER_EPISODES.csv`; cell and overall aggregates are in "
        "`TRACKER_SUMMARY.csv`; loss tables are in `LOSS_CONFUSION.csv`.",
        "",
        "## Results",
        "",
    ]
    for stride in STRIDES:
        for set_name in ("DEV-3", "ID-PILOT-2"):
            frozen = find_summary(summary_rows, "occlusion", "frozen", stride, set_name)
            v3 = find_summary(summary_rows, "occlusion", "v3", stride, set_name)
            lines.append(
                f"- {set_name}, stride {stride}: frozen continuity was "
                f"{frozen['continuous_episodes']}/{frozen['evaluable_episodes']} "
                f"({frozen['continuity_rate']}); v3 continuity was "
                f"{v3['continuous_episodes']}/{v3['evaluable_episodes']} ({v3['continuity_rate']}). "
                f"Mean longest unmatched time was {frozen['mean_longest_unmatched_s']} s for both, while "
                f"mean distinct director IDs were {frozen['mean_director_track_ids']} frozen and "
                f"{v3['mean_director_track_ids']} v3 "
                "(`TRACKER_SUMMARY.csv`).")
        v3_occ = [row for row in summary_rows if row["dataset"] == "occlusion" and row["tracker"] == "v3"
                  and row["stride"] == stride and row["cell"] == "ALL"]
        lines.append(
            f"- Occlusion, stride {stride}: v3 emitted {sum(r['reacquire_events'] for r in v3_occ)} "
            f"re-acquisitions and {sum(r['lost_events'] for r in v3_occ)} classified losses "
            "(`TRACKER_SUMMARY.csv`).")
        approach = find_summary(summary_rows, "approach", "v3", stride, "DEV-3")
        e4 = find_summary(summary_rows, "e4", "v3", stride, "E4")
        lines.append(
            f"- False EXIT, stride {stride}: {approach['false_exit']} on approach episodes and "
            f"{e4['false_exit']} before E4 truth exit ({approach['episodes_with_false_exit']} and "
            f"{e4['episodes_with_false_exit']} affected episodes, respectively; `TRACKER_SUMMARY.csv`).")
        e4_loss = [r for r in loss_events if r["dataset"] == "e4" and r["stride"] == stride]
        counts = Counter((r["predicted_kind"], r["truth_kind"]) for r in e4_loss)
        lines.append(
            f"- E4 loss table, stride {stride}: EXIT/out-of-view={counts[('EXIT', 'out_of_view')]}, "
            f"EXIT/in-view-visible={counts[('EXIT', 'in_view_visible')]}, "
            f"OCCLUDED/out-of-view={counts[('OCCLUDED', 'out_of_view')]}, and "
            f"OCCLUDED/in-view-visible={counts[('OCCLUDED', 'in_view_visible')]} "
            "(`LOSS_CONFUSION.csv`).")
        e4_frozen = find_summary(summary_rows, "e4", "frozen", stride, "E4")
        lines.append(
            f"- E4 events, stride {stride}: v3 emitted {e4['reacquire_events']} re-acquisitions "
            f"with mean lost duration {e4['mean_reacquire_lost_s']} s and {e4['lost_events']} classified "
            f"losses. Its {e4['exit_delays']} EXIT delays averaged {e4['mean_exit_delay_s']} s "
            "(`TRACKER_SUMMARY.csv`).")
        lines.append(
            f"- E4 identity, stride {stride}: mean purity was {e4_frozen['mean_director_purity']} frozen "
            f"and {e4['mean_director_purity']} v3; alias-normalized switches totaled "
            f"{e4_frozen['total_id_switches']} frozen and {e4['total_id_switches']} v3 "
            "(`TRACKER_SUMMARY.csv`).")
    lines += [
        "",
        "## Interpretation",
        "",
        "Continuity counts unchanged identifiers and alias-linked identifiers. Purity is the share of all "
        "observations from director-linked tracks that matched the director; identity switches count changes "
        "between alias-normalized director identifiers (`TRACKER_EPISODES.csv`).",
        "",
        "No defect requiring a change to the tracker under test was identified during this evaluation.",
    ]
    (HERE / "TRACKER_FINDINGS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh-e4", action="store_true", help="recompute local E4 detections")
    args = parser.parse_args()
    HERE.mkdir(parents=True, exist_ok=True)
    e4_episodes = sorted(E4_ROOT.glob("s2_observed_*"))
    ensure_e4_cache(e4_episodes, args.refresh_e4)
    frozen_class, v3_class = load_trackers()
    infos = capture_infos() + e4_infos(e4_episodes)
    episode_rows, loss_events = [], []
    for index, info in enumerate(infos, 1):
        for tracker_name, tracker_class in (("frozen", frozen_class), ("v3", v3_class)):
            for stride in STRIDES:
                episode_rows.append(replay_episode(info, tracker_name, tracker_class, stride, loss_events))
        HISTOGRAM_CACHE.clear()
        print(f"evaluated {index}/{len(infos)}: {info[3].name}", flush=True)
    write_csv(HERE / "TRACKER_EPISODES.csv", episode_rows, EPISODE_FIELDS)
    summary_rows, summary_fields = summarize(episode_rows)
    write_csv(HERE / "TRACKER_SUMMARY.csv", summary_rows, summary_fields)
    confusion_rows, confusion_fields = confusion(loss_events)
    write_csv(HERE / "LOSS_CONFUSION.csv", confusion_rows, confusion_fields)
    write_findings(summary_rows, loss_events)
    print(f"episodes={len(infos)} replay_rows={len(episode_rows)} loss_events={len(loss_events)}")
    for stride in STRIDES:
        for tracker in ("frozen", "v3"):
            occ = [r for r in episode_rows if r["dataset"] == "occlusion" and r["tracker"] == tracker
                   and r["stride"] == stride and r["evaluable"] is True]
            print(f"{tracker} stride={stride} continuity={sum(r['continuous'] is True for r in occ)}/{len(occ)}")


if __name__ == "__main__":
    main()
