"""Create, next to a GitHub clone, the sibling folders the runtime and the evaluators expect.

    python c2_stage4/handoff/setup_sibling_layout.py [--carla-root <CARLA 0.9.16 install>]

The Stage-4 code resolves several inputs relative to the parent of the repository (`REPRODUCE.md` §2):
  <PARENT>/MARSHAL_c2_exp_wt/                  this repository (the folder name must be MARSHAL_c2_exp_wt)
  <PARENT>/MARSHAL_area_all/reports/...        frozen evaluators (area-0.7, area-0.8-gs-cl, mref-1.1), the hosted
                                               recognition client (E1) and the directive-state reference code (E2)
  <PARENT>/MARSHAL_pilot_wt/marshal_bench/     benchmark package imported by the hosted-call client
  <PARENT>/CARLA_0.9.16/.../Town03.xodr        road map read by the region evaluator
The hand-off package on Drive already has this layout. In a GitHub clone, this script builds it:
  - MARSHAL_area_all/reports/...  copied from sibling_layout/MARSHAL_area_all/ (code only; the evaluation data of those
                                  folders is not needed by any reproduction path);
  - MARSHAL_pilot_wt/marshal_bench  = this repository's marshal_bench, with the two files that differed in the
                                  experiment's copy (sibling_layout/MARSHAL_pilot_wt/marshal_bench/...);
  - CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr copied from --carla-root, if given and missing.
Every created file is checked against sibling_layout/SIBLING_MANIFEST.csv (SHA-256, line endings normalised) and,
for MARSHAL_pilot_wt, against the repository's own files. Existing files are never overwritten; a differing existing
file is reported and the script exits 1.
"""
import argparse
import csv
import hashlib
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PARENT = REPO.parent
LAYOUT = REPO / "sibling_layout"
XODR = "CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr"


def h_lf(b):
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


def place(src_bytes, dst, want_lf, problems, made):
    if dst.exists():
        if h_lf(dst.read_bytes()) != want_lf:
            problems.append(f"exists and differs, not overwritten: {dst}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src_bytes)
    if h_lf(dst.read_bytes()) != want_lf:
        problems.append(f"hash mismatch after writing: {dst}")
    made.append(dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--carla-root", help="CARLA 0.9.16 install (to copy Town03.xodr into the layout)")
    a = ap.parse_args()
    if REPO.name != "MARSHAL_c2_exp_wt":
        print(f"WARNING: the repository folder is '{REPO.name}'. Several scripts expect 'MARSHAL_c2_exp_wt'; "
              f"clone into <PARENT>/MARSHAL_c2_exp_wt.")
    problems, made = [], []
    rows = list(csv.DictReader(open(LAYOUT / "SIBLING_MANIFEST.csv", encoding="utf-8")))
    overlay = {}
    for r in rows:
        src = LAYOUT / r["relative_path"]
        if not src.is_file() or h_lf(src.read_bytes()) != r["sha256_lf"]:
            problems.append(f"sibling_layout file missing or modified: {r['relative_path']}")
            continue
        if r["relative_path"].startswith("MARSHAL_pilot_wt/"):
            overlay[r["relative_path"]] = r
            continue
        # keep the experiment's exact bytes (CRLF) where the manifest records them; the area-0.8 evaluator checks the
        # byte hash of area_eval.py at import
        data = src.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") \
            if hashlib.sha256(src.read_bytes()).hexdigest() != r["sha256"] else src.read_bytes()
        place(data, PARENT / r["relative_path"], r["sha256_lf"], problems, made)
    pilot = PARENT / "MARSHAL_pilot_wt" / "marshal_bench"
    for f in sorted((REPO / "marshal_bench").rglob("*")):
        if not f.is_file() or "__pycache__" in f.parts:
            continue
        rel = "MARSHAL_pilot_wt/marshal_bench/" + f.relative_to(REPO / "marshal_bench").as_posix()
        src = LAYOUT / rel if rel in overlay else f
        place(src.read_bytes(), PARENT / rel, h_lf(src.read_bytes()), problems, made)
    if a.carla_root:
        x = Path(a.carla_root) / XODR.split("/", 1)[1]
        if x.is_file():
            place(x.read_bytes(), PARENT / XODR, h_lf(x.read_bytes()), problems, made)
        else:
            problems.append(f"Town03.xodr not found under {a.carla_root}")
    elif not (PARENT / XODR).exists():
        print(f"NOTE: {PARENT / XODR} is missing; pass --carla-root (needed by the region evaluator, path A)")
    print(f"created {len(made)} file(s) under {PARENT}; problems: {len(problems)}")
    for p in problems[:30]:
        print("  ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
