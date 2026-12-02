"""Independently verify the REV7 manifest sample and mandatory subsets.

The printed seed makes the random selection reproducible.  Files with a
forbidden basename are rejected before any stat, open, or hash operation.
"""
from __future__ import annotations

import csv
import hashlib
import random
import secrets
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "c2_stage2" / "e4" / "E4_RUNTIME_MANIFEST.csv"
FORBIDDEN = ("api", "key", "\ud0a4", ".env")
MANDATORY_GROUPS = {"frozen recogniser", "e1 prompt/client", "NEAT checkpoints"}
MANDATORY_MEDIA_SUFFIXES = {".tflite", ".binarypb"}


def safe(path: Path) -> bool:
    name = path.name.lower()
    return not any(term in name for term in FORBIDDEN)


def digest(path: Path) -> str:
    if not safe(path):
        raise RuntimeError(f"refusing forbidden basename: {path.name}")
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


with MANIFEST.open(newline="", encoding="utf-8-sig") as stream:
    rows = list(csv.DictReader(stream))

seed = secrets.randbits(64)
sample_indexes = set(random.Random(seed).sample(range(len(rows)), 50))
mandatory_indexes = {
    index
    for index, row in enumerate(rows)
    if row["group"] in MANDATORY_GROUPS
    or (
        row["group"] == "sidecar mediapipe"
        and Path(row["path"]).suffix.lower() in MANDATORY_MEDIA_SUFFIXES
    )
}
selected_indexes = sorted(sample_indexes | mandatory_indexes)
failures: list[str] = []

for index in selected_indexes:
    row = rows[index]
    path = Path(row["path"])
    if not safe(path):
        failures.append(f"row {index + 2}: forbidden basename {path.name}")
        continue
    if not path.is_file():
        failures.append(f"row {index + 2}: missing {path}")
        continue
    actual_size = path.stat().st_size
    if actual_size != int(row["bytes"]):
        failures.append(
            f"row {index + 2}: size {actual_size} != {row['bytes']} for {path}"
        )
        continue
    actual_digest = digest(path)
    if actual_digest != row["sha256"]:
        failures.append(
            f"row {index + 2}: sha256 {actual_digest} != {row['sha256']} for {path}"
        )

mandatory_counts: dict[str, int] = {}
for index in mandatory_indexes:
    row = rows[index]
    label = (
        "mediapipe model/graph"
        if row["group"] == "sidecar mediapipe"
        else row["group"]
    )
    mandatory_counts[label] = mandatory_counts.get(label, 0) + 1

print(f"seed={seed}")
print(f"manifest_rows={len(rows)}")
print(f"random_rows={len(sample_indexes)}")
print(f"mandatory_rows={len(mandatory_indexes)}")
print(f"unique_rows_hashed={len(selected_indexes)}")
for label in sorted(mandatory_counts):
    print(f"mandatory_{label.replace(' ', '_').replace('/', '_')}={mandatory_counts[label]}")
print(f"failures={len(failures)}")
for failure in failures:
    print(failure)

raise SystemExit(1 if failures else 0)
