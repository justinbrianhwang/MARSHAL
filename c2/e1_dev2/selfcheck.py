"""Simulator-free assertions for the capture and tracking utilities."""
from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from c2.e1_dev2.capture import build_manifest_rows, project_point
from c2.e1_dev2.scripted_controller import target_speed_mps
from c2.e1_dev2.tracker import MultiPersonTracker


def check_speed_profile() -> None:
    expected = {
        0.0: 0.0, 0.5: 1.5, 1.0: 3.0, 6.999: 3.0,
        7.0: 3.0, 8.5: 1.5, 10.0: 0.0, 14.0: 0.0,
    }
    for timestamp, speed in expected.items():
        assert math.isclose(target_speed_mps(timestamp), speed, abs_tol=1e-9)


def check_manifest() -> None:
    first, second = build_manifest_rows(), build_manifest_rows()
    assert first == second
    assert len(first) == 52
    assert sum(row["set"] == "DEV-2" for row in first) == 28
    assert sum(row["set"] == "ID-PILOT" for row in first) == 24
    assert not any(row["set"] == "H2" for row in first)
    assert len({row["episode_key"] for row in first}) == len(first)


def check_projection() -> None:
    projected = project_point((10.0, 0.0, 0.0), (0.0, 0.0, 0.0), np.eye(3))
    assert projected is not None
    assert math.isclose(projected[0], 640.0, abs_tol=1e-9)
    assert math.isclose(projected[1], 360.0, abs_tol=1e-9)


def _frame(red_box, blue_box) -> Image.Image:
    image = Image.new("RGB", (120, 80), "black")
    draw = ImageDraw.Draw(image)
    if red_box:
        draw.rectangle(red_box, fill=(230, 20, 20))
    if blue_box:
        draw.rectangle(blue_box, fill=(20, 20, 230))
    return image


def check_tracker() -> None:
    red = [(10, 10, 26, 58), (25, 10, 41, 58), (40, 10, 56, 58), None, None, (85, 10, 101, 58)]
    blue = [(90, 10, 106, 58), (75, 10, 91, 58), (60, 10, 76, 58),
            (45, 10, 61, 58), (30, 10, 46, 58), (15, 10, 31, 58)]
    tracker = MultiPersonTracker(t_lost=4, iou_threshold=0.1, centroid_threshold=1.2, reid_threshold=0.8)
    red_ids, blue_ids, aliases = [], [], []
    for red_box, blue_box in zip(red, blue):
        boxes = [box for box in (red_box, blue_box) if box]
        output, events = tracker.update(boxes, _frame(red_box, blue_box))
        aliases.extend(events)
        mapping = {tuple(item["box"]): item["track_id"] for item in output}
        if red_box:
            red_ids.append(mapping[tuple(float(value) for value in red_box)])
        blue_ids.append(mapping[tuple(float(value) for value in blue_box)])
    assert len(set(red_ids[:3])) == 1
    assert len(set(blue_ids)) == 1
    assert aliases and aliases[-1]["old"] == red_ids[0] and aliases[-1]["new"] == red_ids[-1]
    assert aliases[-1]["confidence"] >= 0.8


def main() -> None:
    checks = [check_speed_profile, check_manifest, check_projection, check_tracker]
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"PASS all ({len(checks)} checks)")


if __name__ == "__main__":
    main()

