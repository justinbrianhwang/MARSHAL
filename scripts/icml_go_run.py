"""Intervention scenes with a versioned proceed gesture. Same command line as scripts/gi_run.py.

    GO_VERSION=GO-revised-A python scripts/icml_go_run.py run --manifest <m> --out-root <runs> --controller <c> ...

GO_VERSION unset or GO-original leaves the scene exactly as scripts/gi2_local.py runs it. Results of different gesture
versions must go to different --out-root directories; the version is written to <out-root>/GO_VERSION.txt.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
V = os.environ.get("GO_VERSION", "GO-original")

import gi2_local  # noqa: E402  (installs the second-round hooks, then exposes gi_run)
from marshal_bench import gestures_go as GG  # noqa: E402

if V != "GO-original":
    GG.install(V)

if __name__ == "__main__":
    if "--out-root" in sys.argv:
        out = Path(sys.argv[sys.argv.index("--out-root") + 1])
        out.mkdir(parents=True, exist_ok=True)
        f = out / "GO_VERSION.txt"
        if f.exists() and f.read_text().strip() != V:
            sys.exit(f"{out} holds runs of {f.read_text().strip()}, not {V}")
        f.write_text(V + "\n")
    gi2_local.gi_run.main()
