"""Check a hand-off copy against its manifest.

    python c2_stage4/handoff/verify_manifest.py <package root> [--ignore-generated]

Exit 1 if any listed file is missing or differs in size or SHA-256, or if any file is present that the manifest does
not list (an unlisted file is not authenticated). Always allowed: the package-control files HANDOFF_MANIFEST.csv,
HANDOFF_EXCLUDED.csv and HANDOFF_NOTE.md at the root, and reviewer scratch folders `_review_scratch*` at the root.
--ignore-generated also allows what running the package creates: __pycache__, c2_stage4/handoff/out/,
c2_stage4/handoff/local_configs/, env.local.sh and the restored compatibility module. New run folders under e4/ are
still reported as unlisted, and a re-run that rewrites a listed file still shows as "differs".
"""
import csv
import hashlib
import sys
from pathlib import Path

CONTROL = {"HANDOFF_MANIFEST.csv", "HANDOFF_EXCLUDED.csv", "HANDOFF_NOTE.md"}
GENERATED = ("/__pycache__/", "/c2_stage4/handoff/out/", "/c2_stage4/handoff/local_configs/",
             "/c2_stage4/handoff/env.local.sh", "/marshal_bench/utils/carla_api_compat.py")


def main():
    root = Path(sys.argv[1])
    ignore_gen = "--ignore-generated" in sys.argv[2:]
    rows = list(csv.DictReader(open(root / "HANDOFF_MANIFEST.csv", encoding="utf-8")))
    listed = {r["relative_path"] for r in rows}
    bad = []
    for r in rows:
        p = root / r["relative_path"]
        if not p.is_file():
            bad.append(("missing", r["relative_path"]))
            continue
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        if p.stat().st_size != int(r["bytes"]) or h != r["sha256"]:
            bad.append(("differs", r["relative_path"]))
    unlisted, ignored = [], 0
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel in listed or rel in CONTROL or rel.split("/")[0].startswith("_review_scratch"):
            continue
        if ignore_gen and any(g in "/" + rel for g in GENERATED):
            ignored += 1
            continue
        unlisted.append(("unlisted", rel))
    print(f"{len(rows) - len(bad)}/{len(rows)} listed files match; {len(unlisted)} unlisted file(s)"
          + (f"; {ignored} generated file(s) ignored" if ignore_gen else ""))
    for b in (bad + unlisted)[:50]:
        print("  ", *b)
    return 1 if bad or unlisted else 0


if __name__ == "__main__":
    sys.exit(main())
