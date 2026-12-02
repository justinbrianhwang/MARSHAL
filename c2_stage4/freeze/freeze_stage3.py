"""Verify the frozen Stage-3 package and record audit-input hashes."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "c2_stage3" / "PACKAGE_MANIFEST.csv"
INVALID = ROOT / "c2_stage3" / "results" / "INVALID_ATTEMPTS.csv"
OUTPUT = Path(__file__).with_name("STAGE3_FREEZE_CHECK.csv")
SUMMARY = Path(__file__).with_name("STAGE3_FREEZE_SUMMARY.txt")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    with MANIFEST.open(newline="", encoding="utf-8") as handle:
        manifest_rows = list(csv.DictReader(handle))

    rows = []
    for item in manifest_rows:
        relative = item["relative_path"].replace("\\", "/")
        path = ROOT / Path(relative)
        now = sha256(path) if path.is_file() else "MISSING"
        expected = item["sha256"].lower()
        rows.append(
            {
                "record_type": "package_manifest",
                "path": relative,
                "sha256_manifest": expected,
                "sha256_now": now,
                "match": str(now == expected),
            }
        )

    audit_paths = [ROOT / "c2_stage3" / "results" / "MAIN_EPISODES.csv"]
    with INVALID.open(newline="", encoding="utf-8") as handle:
        invalid_rows = list(csv.DictReader(handle))
    for item in invalid_rows:
        audit_paths.append(
            ROOT
            / "c2_stage3"
            / "e4"
            / Path(item["location"])
            / item["episode_id"]
            / "c2_row.json"
        )
    assert len(invalid_rows) == 21

    for path in audit_paths:
        relative = path.relative_to(ROOT).as_posix()
        rows.append(
            {
                "record_type": "audit_input",
                "path": relative,
                "sha256_manifest": "",
                "sha256_now": sha256(path) if path.is_file() else "MISSING",
                "match": "",
            }
        )

    with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    matched = sum(row["match"] == "True" for row in rows)
    mismatched = sum(row["match"] == "False" for row in rows)
    summary = (
        f"Stage-3 freeze: {matched}/{len(manifest_rows)} manifest files match; "
        f"{mismatched} mismatch; {len(audit_paths)} audit-input hashes recorded."
    )
    SUMMARY.write_text(summary + "\n", encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
