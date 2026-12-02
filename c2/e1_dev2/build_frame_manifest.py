"""Build 25-frame recognition manifests from capture scoring records."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Sequence

from capture import ALLOWED_SETS, DEFAULT_OUT, verify_hashes


FIELDS = [
    "frame_path", "set", "cell_id", "episode_id", "sim_time",
    "truth_primary_gesture", "truth_primary_authority", "truth_primary_authorized",
    "truth_primary_target", "truth_primary_in_image", "truth_primary_pixel_height",
    "truth_secondary_gesture", "truth_secondary_authority", "truth_secondary_authorized",
    "truth_secondary_target", "truth_secondary_in_image", "truth_secondary_pixel_height",
]


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _truth(obj: dict[str, Any] | None) -> list[Any]:
    if obj is None:
        return ["", "", "", "", "", ""]
    return [
        obj.get("gesture", ""), obj.get("authority", ""), obj.get("authorized", ""),
        obj.get("target", ""), obj.get("in_image", False), obj.get("pixel_height", 0.0),
    ]


def build_set(capture_root: Path, set_name: str) -> list[dict[str, Any]]:
    manifest_path = capture_root / f"manifest_{set_name}.csv"
    with manifest_path.open(newline="", encoding="utf-8") as handle:
        episodes = list(csv.DictReader(handle))
    output: list[dict[str, Any]] = []
    sample_times = [1.0 + 0.5 * index for index in range(25)]
    for episode in episodes:
        episode_dir = capture_root / set_name / episode["cell_id"] / episode["episode_id"]
        projections_path = episode_dir / "projections.jsonl"
        validity_path = episode_dir / "validity.json"
        if not projections_path.exists() or not validity_path.exists():
            continue
        validity = json.loads(validity_path.read_text(encoding="utf-8"))
        if not validity.get("valid") or not verify_hashes(episode_dir):
            continue
        records = _jsonl(projections_path)
        chosen: set[int] = set()
        for target_time in sample_times:
            candidates = [(abs(float(item["sim_time"]) - target_time), index, item)
                          for index, item in enumerate(records) if index not in chosen]
            if not candidates:
                raise RuntimeError(f"not enough projection frames in {episode_dir}")
            _distance, index, record = min(candidates, key=lambda item: (item[0], item[1]))
            chosen.add(index)
            directors = [obj for obj in record["objects"] if obj["kind"] == "director"]
            primary = next((obj for obj in directors if obj["role"] == "officer"), None)
            secondary = next((obj for obj in directors if obj["role"] != "officer"), None)
            p, s = _truth(primary), _truth(secondary)
            output.append(dict(zip(FIELDS, [
                (Path(set_name) / episode["cell_id"] / episode["episode_id"] / record["frame_path"]).as_posix(),
                set_name, episode["cell_id"], episode["episode_id"], record["sim_time"],
                *p, *s,
            ])))
    return output


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-root", default=str(DEFAULT_OUT))
    parser.add_argument("--sets", nargs="+", choices=ALLOWED_SETS, default=list(ALLOWED_SETS))
    args = parser.parse_args(argv)
    root = Path(args.capture_root).resolve()
    for set_name in args.sets:
        rows = build_set(root, set_name)
        path = root / f"frame_manifest_{set_name}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        recognition_path = root / f"recognition_frames_{set_name}.csv"
        with recognition_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["frame_path"], lineterminator="\n")
            writer.writeheader()
            writer.writerows({"frame_path": row["frame_path"]} for row in rows)
        print(f"{path}: {len(rows)} frames; recognition input: {recognition_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

