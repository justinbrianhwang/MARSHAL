"""Stage-2 S8M run: the frozen stage-1 runner (c2/e1_dev2/run_recognition.py) unchanged, with its capture root and
output folder redirected to stage-2 locations (the stage-1 folders are read-only and are not written).

    <python with torch> c2_stage2/recog/run_s8m_s2.py --cap c2_stage2/capture2/capture_v2 --out c2_stage2/recog/raw_s8m \
        --set DEV-3 --models qwen25 --arms S8M [--frames c2_stage2/recog/truth]
"""
import importlib.util
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
argv = sys.argv[1:]
cap = Path(argv[argv.index("--cap") + 1]).resolve()
out = Path(argv[argv.index("--out") + 1]).resolve()
frames = Path(argv[argv.index("--frames") + 1]).resolve() if "--frames" in argv else None
for k in ("--cap", "--out") + (("--frames",) if frames else ()):
    i = argv.index(k)
    del argv[i:i + 2]
spec = importlib.util.spec_from_file_location("run_recognition_s1", WS / "c2/e1_dev2/run_recognition.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.CAP, m.OUT = cap, out
if frames:   # recognition frame list from another folder (same file name); everything else unchanged
    _open = open
    m.open = lambda f, *k, **kw: _open(frames / Path(f).name if Path(f).name.startswith("recognition_frames_")
                                       else f, *k, **kw)
sys.argv = [sys.argv[0]] + argv
m.main()
