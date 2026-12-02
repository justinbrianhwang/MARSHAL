"""Score stage-2 recognition records with the UNCHANGED stage-1 scorer (c2/e1_dev2/score_recognition.py).

    python c2_stage2/recog/score_s2.py --set DEV-2 --rec c2_stage2/recog/raw [--cap c2/e1_dev2/capture_v1]
        [--manifest-dir c2_stage2/recog/truth --stage2-truth]   (DEV-3 / ID-PILOT-2)

The stage-1 module is imported read-only; only its input/output folders are pointed at the stage-2 folders (REC) and,
for new capture sets, the capture root (CAP). Metric definitions are identical to stage 1. Stage-1 S8M records for
the same frames can be included for a like-for-like comparison with --with-s8m.
"""
import argparse
import importlib.util
import shutil
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("score_recognition_s1", WS / "c2/e1_dev2/score_recognition.py")
sr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sr)

ap = argparse.ArgumentParser()
ap.add_argument("--set", required=True)
ap.add_argument("--rec", required=True)
ap.add_argument("--cap", default=None)
ap.add_argument("--with-s8m", action="store_true")
ap.add_argument("--extra-cells", default="")
ap.add_argument("--manifest-dir", default=None, help="folder holding frame_manifest_SET.csv (stage-2 truth lists)")
ap.add_argument("--stage2-truth", action="store_true",
                help="stage-2 sets: directive window = whole episode after onset (22-s sequential cells), IDLE = NONE")
a, _ = ap.parse_known_args()
if a.manifest_dir:
    _md, _open = Path(a.manifest_dir), open
    sr.open = lambda f, *k, **kw: _open(_md / Path(f).name if Path(f).name.startswith("frame_manifest_") else f,
                                        *k, **kw)
if a.stage2_truth:
    def _truth_directive(d, sim_time):
        """stage-2 truth: as stage 1 but without the 13-s protocol end (sequential cells last 22 s) and IDLE = NONE;
        the projected gesture already switches at the scheduled times."""
        if not d.get("authorized") or float(sim_time) < 1.0 or d.get("target", "ego") != "ego":
            return "NONE"
        g = str(d.get("gesture") or "").upper()
        return {"STOP": "STOP", "PROCEED": "PROCEED", "SLOW": "SLOW", "IDLE": "NONE", "": "NONE"}.get(g, "OTHER")
    sr.truth_directive = _truth_directive
sr.REC = Path(a.rec)
if a.cap:
    sr.CAP = Path(a.cap)
if a.extra_cells:
    for kv in a.extra_cells.split(","):
        k, v = kv.split("=")
        sr.CELL_EXPECTED[k] = v
if a.with_s8m:
    src = WS / "c2/e1_dev2/recognition" / f"{a.set}_S8M_qwen25.jsonl"
    if src.exists():
        shutil.copyfile(src, sr.REC / f"{a.set}_S8M_qwen25.jsonl")
sys.argv = [sys.argv[0], "--set", a.set]
sr.main()
