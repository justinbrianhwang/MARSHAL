"""Scoring-only tracker evaluation against projected director boxes."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from PIL import Image

from tracker import MultiPersonTracker, iou


ASSIGNMENT_FIELDS = [
    "set", "cell_id", "episode_id", "frame_path", "sim_time", "director_role",
    "director_actor_id", "track_id", "canonical_track_id", "iou", "occluder_overlap",
]
EPISODE_FIELDS = [
    "set", "cell_id", "episode_id", "frames", "directors", "id_switches", "fragmentation",
    "reidentification_applicable", "reidentification_success", "two_identity_preserved",
    "handoff_preserved", "alias_events",
]


class _Aliases:
    def __init__(self) -> None:
        self.parent: dict[int, int] = {}

    def add(self, old: int, new: int) -> None:
        a, b = self.find(old), self.find(new)
        if a != b:
            self.parent[max(a, b)] = min(a, b)

    def find(self, value: int) -> int:
        self.parent.setdefault(value, value)
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _match(
    tracks: Sequence[dict[str, Any]], directors: Sequence[dict[str, Any]], threshold: float,
) -> list[tuple[int, int, float]]:
    candidates = [
        (iou(track["box"], director["clipped_box"]), ti, di)
        for ti, track in enumerate(tracks)
        for di, director in enumerate(directors)
        if director.get("clipped_box")
    ]
    used_tracks: set[int] = set()
    used_directors: set[int] = set()
    result = []
    for overlap, ti, di in sorted(candidates, reverse=True):
        if overlap < threshold or ti in used_tracks or di in used_directors:
            continue
        used_tracks.add(ti)
        used_directors.add(di)
        result.append((ti, di, overlap))
    return result


def _segments(values: Sequence[int | None]) -> int:
    count, active = 0, False
    for value in values:
        if value is not None and not active:
            count += 1
            active = True
        elif value is None:
            active = False
    return count


def evaluate_episode(
    capture_root: Path, episode: dict[str, str], frames: Sequence[dict[str, str]],
    detections: dict[str, list[dict[str, str]]], args: argparse.Namespace,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    episode_dir = capture_root / episode["set"] / episode["cell_id"] / episode["episode_id"]
    projections = {item["frame_path"]: item for item in _read_jsonl(episode_dir / "projections.jsonl")}
    tracker = MultiPersonTracker(
        t_lost=args.t_lost, iou_threshold=args.track_iou,
        centroid_threshold=args.centroid_threshold, reid_threshold=args.reid_threshold,
    )
    aliases = _Aliases()
    raw_assignments: list[dict[str, Any]] = []
    frame_roles: dict[str, dict[str, int | None]] = {}
    overlap_by_frame: dict[str, dict[str, float]] = {}
    for frame in frames:
        relative = frame["frame_path"]
        record = projections.get(Path(relative).relative_to(
            Path(episode["set"]) / episode["cell_id"] / episode["episode_id"]
        ).as_posix())
        if record is None:
            continue
        det_rows = detections.get(relative, [])
        boxes = [[float(row[key]) for key in ("x0", "y0", "x1", "y1")] for row in det_rows]
        with Image.open(capture_root / relative) as image:
            tracked, events = tracker.update(boxes, image.convert("RGB"))
        for event in events:
            aliases.add(int(event["old"]), int(event["new"]))
        all_directors = [obj for obj in record["objects"] if obj["kind"] == "director"]
        directors = [obj for obj in all_directors if obj.get("in_image")]
        matches = _match(tracked, directors, args.gt_iou)
        frame_roles[relative] = {obj["role"]: None for obj in all_directors}
        overlap_by_frame[relative] = {
            obj["role"]: float(obj.get("occluder_over_director_area", 0.0))
            for obj in all_directors
        }
        matched_directors: set[int] = set()
        for track_index, director_index, overlap in matches:
            track, director = tracked[track_index], directors[director_index]
            matched_directors.add(director_index)
            frame_roles[relative][director["role"]] = int(track["track_id"])
            raw_assignments.append({
                "set": episode["set"], "cell_id": episode["cell_id"], "episode_id": episode["episode_id"],
                "frame_path": relative, "sim_time": record["sim_time"], "director_role": director["role"],
                "director_actor_id": director.get("actor_id"), "track_id": track["track_id"],
                "iou": round(overlap, 6), "occluder_overlap": director.get("occluder_over_director_area", 0.0),
            })
    for row in raw_assignments:
        row["canonical_track_id"] = aliases.find(int(row["track_id"]))
    ordered_paths = [frame["frame_path"] for frame in frames if frame["frame_path"] in frame_roles]
    role_names = sorted({role for mapping in frame_roles.values() for role in mapping})
    canonical_series: dict[str, list[int | None]] = {}
    for role in role_names:
        canonical_series[role] = [
            None if frame_roles[path].get(role) is None else aliases.find(int(frame_roles[path][role]))
            for path in ordered_paths
        ]
    switches = 0
    fragmentation = 0
    for series in canonical_series.values():
        observed = [value for value in series if value is not None]
        switches += sum(a != b for a, b in zip(observed, observed[1:]))
        fragmentation += max(0, _segments(series) - 1)

    reid_applicable = bool(episode["occlusion"])
    reid_success: bool | str = ""
    if reid_applicable:
        series = canonical_series.get("officer", [])
        overlaps = [overlap_by_frame[path].get("officer", 0.0) for path in ordered_paths]
        hidden = [index for index, value in enumerate(overlaps) if value >= 0.5]
        if hidden:
            first, last = min(hidden), max(hidden)
            before = next((value for value in reversed(series[:first]) if value is not None), None)
            after = next((value for value in series[last + 1:] if value is not None), None)
            reid_success = before is not None and before == after
        else:
            reid_success = False
    two_cell = episode["cell_id"] in {"D06_MULTI", "I03_TWO_ID_CONFLICT"}
    simultaneous_distinct = any(
        len({value for value in mapping.values() if value is not None}) >= 2
        for mapping in frame_roles.values()
    )
    two_preserved: bool | str = ""
    if two_cell:
        two_preserved = len(role_names) >= 2 and simultaneous_distinct and switches == 0 and fragmentation == 0
    handoff: bool | str = ""
    if episode["cell_id"] == "I02_HANDOFF":
        stable = all(len({value for value in series if value is not None}) <= 1 for series in canonical_series.values())
        handoff = len(role_names) >= 2 and simultaneous_distinct and stable
    metrics = {
        "set": episode["set"], "cell_id": episode["cell_id"], "episode_id": episode["episode_id"],
        "frames": len(ordered_paths), "directors": len(role_names), "id_switches": switches,
        "fragmentation": fragmentation, "reidentification_applicable": reid_applicable,
        "reidentification_success": reid_success, "two_identity_preserved": two_preserved,
        "handoff_preserved": handoff, "alias_events": len(tracker.aliases),
    }
    return metrics, raw_assignments


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame_manifest")
    parser.add_argument("detections_csv")
    parser.add_argument("--capture-root", default=str(Path(__file__).resolve().parent / "capture_v1"))
    parser.add_argument("--out", default="tracking_eval")
    parser.add_argument("--t-lost", type=int, default=8)
    parser.add_argument("--track-iou", type=float, default=0.15)
    parser.add_argument("--centroid-threshold", type=float, default=1.2)
    parser.add_argument("--reid-threshold", type=float, default=0.82)
    parser.add_argument("--gt-iou", type=float, default=0.1)
    args = parser.parse_args(argv)
    capture_root = Path(args.capture_root).resolve()
    with Path(args.frame_manifest).open(newline="", encoding="utf-8") as handle:
        frame_rows = list(csv.DictReader(handle))
    with Path(args.detections_csv).open(newline="", encoding="utf-8") as handle:
        detection_rows = list(csv.DictReader(handle))
    detections: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in detection_rows:
        detections[row["frame_path"]].append(row)
    frames_by_episode: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in frame_rows:
        frames_by_episode[row["episode_id"]].append(row)
    episodes: dict[str, dict[str, str]] = {}
    for set_name in sorted({row["set"] for row in frame_rows}):
        with (capture_root / f"manifest_{set_name}.csv").open(newline="", encoding="utf-8") as handle:
            episodes.update({row["episode_id"]: row for row in csv.DictReader(handle)})
    metrics, assignments = [], []
    for episode_id, frames in frames_by_episode.items():
        result, rows = evaluate_episode(capture_root, episodes[episode_id], frames, detections, args)
        metrics.append(result)
        assignments.extend(rows)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with (out / "tracking_episode_metrics.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EPISODE_FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(metrics)
    with (out / "tracking_assignments.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ASSIGNMENT_FIELDS, lineterminator="\n")
        writer.writeheader(); writer.writerows(assignments)
    summary = {
        "episodes": len(metrics), "id_switches": sum(int(row["id_switches"]) for row in metrics),
        "fragmentation": sum(int(row["fragmentation"]) for row in metrics),
        "reidentification": {
            "success": sum(row["reidentification_success"] is True for row in metrics),
            "applicable": sum(bool(row["reidentification_applicable"]) for row in metrics),
        },
        "two_identity_preserved": sum(row["two_identity_preserved"] is True for row in metrics),
        "handoff_preserved": sum(row["handoff_preserved"] is True for row in metrics),
    }
    (out / "tracking_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

