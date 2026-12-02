"""Run the existing local person detector over a frame manifest."""
from __future__ import annotations

import argparse
import csv
import importlib.util
from pathlib import Path
import sys
from typing import Sequence

from PIL import Image


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DETECTOR_SOURCE = ROOT / "c2" / "recognition" / "s8.py"
FIELDS = ["frame_path", "score", "x0", "y0", "x1", "y1"]


def _detector_class():
    spec = importlib.util.spec_from_file_location("capture_person_detector", DETECTOR_SOURCE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load detector source: {DETECTOR_SOURCE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Detector


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame_manifest")
    parser.add_argument("output_csv")
    parser.add_argument("--capture-root", default=str(HERE / "capture_v1"))
    parser.add_argument("--device")
    args = parser.parse_args(argv)
    capture_root = Path(args.capture_root).resolve()
    with Path(args.frame_manifest).open(newline="", encoding="utf-8") as handle:
        frames = list(csv.DictReader(handle))
    detector = _detector_class()(device=args.device)
    output = Path(args.output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for index, row in enumerate(frames, 1):
            with Image.open(capture_root / row["frame_path"]) as image:
                detections, _latency = detector.persons(image.convert("RGB"), min_score=0.3)
            for score, box in detections:
                writer.writerow(dict(zip(FIELDS, [row["frame_path"], score, *box])))
            if index % 25 == 0:
                print(f"processed {index}/{len(frames)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

