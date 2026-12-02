"""Architecture diagram of the implemented stage-2 framework (as coded in c2_stage2/framework/).

    <python with matplotlib> c2_stage2/report/build_architecture.py  -> figures/arch_stage2.png
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)
C = {"obs": "#56B4E9", "rec": "#0072B2", "vlm": "#CC79A7", "state": "#E69F00", "sel": "#009E73", "mech": "#F0E442",
     "car": "#999999", "priv": "#D55E00"}

fig, ax = plt.subplots(figsize=(15, 8.2))
ax.set_xlim(0, 15)
ax.set_ylim(0, 8.2)
ax.axis("off")


def box(x, y, w, h, text, col, fs=8.5, ls="-"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04,rounding_size=0.08", fc=col, ec="#333333",
                                lw=1.0, alpha=0.9, ls=ls))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, wrap=True)


def arrow(x0, y0, x1, y1, text="", style="-|>", col="#333333", ls="-"):
    ax.add_patch(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle=style, mutation_scale=12, color=col, lw=1.1, ls=ls))
    if text:
        ax.text((x0 + x1) / 2, (y0 + y1) / 2 + 0.12, text, ha="center", fontsize=7, color=col)


ax.text(0.1, 7.95, "Stage-2 intervention framework as frozen for the E4 pilot (recogniser v5 runtime, deviation D8)", fontsize=12, weight="bold")
# observation path
box(0.2, 5.9, 1.7, 0.9, "Dash camera\n1280x720, 90 deg\n(observation['image'])", C["obs"])
box(2.3, 6.4, 1.9, 0.75, "Person detector\n(RetinaNet), 1 worker,\n1-slot queue", C["rec"], fs=7.5)
box(2.3, 5.45, 1.9, 0.75, "Image-only tracker\n3 largest persons", C["rec"], fs=8)
box(4.6, 6.4, 2.0, 0.75, "Pose per track\nMediaPipe (sidecar process)", C["rec"], fs=8)
box(4.6, 5.45, 2.0, 0.75, "1-s pose window ->\nlearned gesture\n(height >= 80 px)", C["rec"], fs=7.5)
box(4.6, 4.05, 2.0, 1.15, "Role / target per track,\nevery 3 s, 8 workers,\nstarts after the frame:\nsingle-frame + 1.5-s strip\nVLM in parallel; track\nmajority, expiry 9 s", C["vlm"], fs=7.5)
box(7.0, 5.2, 1.9, 1.3, "Fusion ->\nobservation class\n(source = track)\ndelivered at frame\noffer + measured\nlatency", C["rec"])
box(9.3, 5.2, 1.9, 1.3, "Directive-state\nmanager C7I\n(theta 2, identity-aware)\nacceptance,\npersistence, release", C["state"])
arrow(1.9, 6.35, 2.3, 6.75)
arrow(3.25, 6.4, 3.25, 6.2)
arrow(4.2, 6.75, 4.6, 6.75)
arrow(5.6, 6.4, 5.6, 6.2)
arrow(4.2, 5.8, 4.6, 5.8)
arrow(4.2, 5.6, 4.6, 4.9, "every 3 s / track")
arrow(6.6, 5.8, 7.0, 5.9)
arrow(6.6, 4.8, 7.0, 5.4, "async")
arrow(8.9, 5.85, 9.3, 5.85)
ax.text(0.2, 7.6, "OBSERVED source (E4): never waits for inference; simulation never faster than wall clock;\n"
        "NO_AUTHORITY before any person is processed; no output once every track is > 1 s old",
        fontsize=8, color=C["rec"], va="center")
# privileged path
box(8.3, 6.85, 3.9, 0.55, "PRIVILEGED source (labelled):\nsimulator state -> perfect observations",
    C["priv"], fs=7.5, ls="--")
arrow(10.25, 6.85, 10.25, 6.5, col=C["priv"], ls="--")
# selector + mechanisms
box(11.6, 5.2, 1.6, 1.3, "Selector (E)\nper directive\nphase", C["sel"])
arrow(11.2, 5.85, 11.6, 5.85)
ax.text(11.4, 5.0, "constraint, mode", fontsize=7, ha="center")
box(9.0, 2.7, 2.2, 1.2, "Reactive Control\nSTOP / HOLD / SLOW\nthrottle cap + brake\n(steer untouched)", C["mech"])
box(11.5, 2.7, 2.2, 1.2, "Plan Patching\nDETOUR (PID route,\nVLM global plan)\npersists across replans", C["mech"])
box(13.9, 2.7, 1.0, 1.2, "RELEASE\n(PROCEED,\nnone)", C["mech"], fs=7.5)
box(6.6, 2.7, 2.1, 1.2, "FALLBACK_STOP\ndetour not supported\n(NEAT): stop & hold", C["mech"], fs=7.5)
arrow(12.0, 5.2, 10.1, 3.9)
arrow(12.4, 5.2, 12.6, 3.9)
arrow(12.9, 5.2, 14.4, 3.9)
arrow(11.8, 5.2, 7.7, 3.9)
# driving system
box(0.2, 0.5, 5.6, 1.4, "Original driving system (unmodified inner model)\nPID lane follower | NEAT waypoint model | "
    "Qwen2.5-VL + local planner\nreceives the normal non-privileged observation only", C["car"])
box(7.0, 0.6, 3.2, 1.0, "brake_out = max(model, adapter)\nthrottle_out <= model throttle", "#FFFFFF", fs=8)
box(11.0, 0.6, 2.4, 1.0, "carla apply_control", "#FFFFFF")
arrow(5.8, 1.2, 7.0, 1.1, "model control")
arrow(9.9, 2.7, 8.8, 1.6)
arrow(12.6, 2.7, 3.5, 1.9, "patched plan / target speed", col="#555555")
arrow(10.2, 1.1, 11.0, 1.1)
arrow(7.65, 2.7, 8.2, 1.6)
arrow(14.4, 2.7, 12.6, 1.6)
ax.text(0.2, 0.15, "Logs per tick: directive state, selected mechanism, model control, reference, modified control, "
                   "original vs patched plan; recognition_log.jsonl: every recogniser output with capture/delivery time.",
        fontsize=7.5)
fig.savefig(OUT / "arch_stage2.png", dpi=150, bbox_inches="tight")
print("written", OUT / "arch_stage2.png")
