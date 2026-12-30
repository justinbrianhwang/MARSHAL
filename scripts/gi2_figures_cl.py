"""Stage 1 closed-loop figures of the second round: the first-round figure code (scripts/gi_figures.py, unchanged) run on
the remote camera-language controllers.

    python scripts/gi2_figures_cl.py <eval_dir> <out_dir> orig|vis|set
"""
import sys

import gi_figures as F

NAMES = {"qwen25": "Qwen2.5-VL-72B", "qwen3": "Qwen3-VL-235B", "glm46v": "GLM-4.6V"}
mode = sys.argv[3]
note = {"orig": "signal state in the prompt", "vis": "signal state not given", "set": "signal state in the prompt,\nfirst request after the signal is set"}[mode]
F.NAME.update({f"vlm-{k}-{mode}": f"{v}\n({note})" for k, v in NAMES.items()})
F.ORDER[:] = list(F.NAME)
sys.argv = [sys.argv[0], sys.argv[1], sys.argv[2], "--controllers", ",".join(f"vlm-{k}-{mode}" for k in NAMES)]
F.main()
