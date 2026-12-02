"""Architecture diagram of the implemented Stage-4 framework (as coded in c2_stage4/framework/, frozen configuration
configs/RECOGNISER_V7_DEV_P4_FEASIBILITY.json; vermilion = new in Stage 4).

    <python with matplotlib> c2_stage4/report/build_architecture_s4.py  -> c2_stage4/report/figures/arch_stage4.png
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)
C = {"obs": "#56B4E9", "rec": "#0072B2", "vlm": "#CC79A7", "state": "#E69F00", "sel": "#009E73", "mech": "#F0E442",
     "car": "#999999", "priv": "#D55E00", "new": "#FFFFFF"}

fig, ax = plt.subplots(figsize=(16, 9.2))
ax.set_xlim(0, 16)
ax.set_ylim(0, 9.2)
ax.axis("off")


def box(x, y, w, h, text, col, fs=8, ls="-", tc="black"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04,rounding_size=0.08", fc=col, ec="#333333",
                                lw=1.0, alpha=0.92, ls=ls))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, color=tc)


def arrow(x0, y0, x1, y1, text="", col="#333333", ls="-", fs=7, dx=0.0, dy=0.12, ha="center"):
    ax.add_patch(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle="-|>", mutation_scale=12, color=col, lw=1.1, ls=ls))
    if text:
        ax.text((x0 + x1) / 2 + dx, (y0 + y1) / 2 + dy, text, ha=ha, fontsize=fs, color=col, zorder=5,
                bbox=dict(fc="white", ec="none", pad=0.8, alpha=0.9))


ax.text(0.1, 8.95, "Stage-4 observed directive pipeline as frozen for replication (channel v7, manager S4, feasibility "
        "policy; vermilion = new in Stage 4)",
        fontsize=12, weight="bold")
ax.text(0.1, 8.62, "Recognition never blocks the tick; every result is delivered at frame capture + measured wall latency; "
        "pacing sleeps <= 0.25 s per tick. Inputs: dash-camera frames, ego speed, ego pose and box, road map, hosted-call "
        "replies.", fontsize=8.0, color=C["rec"])
# vision worker
box(0.2, 6.85, 1.7, 1.1, "Dash camera\n1280x720, 90 deg\nlatest frame only\n(unstarted frame\nreplaced)", C["obs"], fs=7)
box(2.1, 7.35, 1.9, 0.6, "Person detector (RetinaNet)\n+ 2x central region\n(detection only)", C["priv"], fs=6.5, tc="white")
box(2.1, 6.55, 1.9, 0.65, "Tracker v4 = v3 + ACTIVE\ntracks claim detections\nbefore LOST re-acquisition", C["priv"], fs=6.8, tc="white")
box(4.3, 7.35, 2.4, 0.6, "Pose (MediaPipe sidecar),\n3 largest persons", C["rec"], fs=7, tc="white")
box(4.3, 6.3, 2.4, 0.9, ">= 80 px: 1-s pose gesture;\nPROCEED needs net agreement (F1);\nclose STOP + call 'none' -> NONE (F2c)",
    C["priv"], fs=6.3, tc="white")
box(4.3, 8.0, 2.4, 0.5, "Temporal gesture net: 4 native-res.\ncrops per track, every size (local)", C["priv"], fs=6.5,
    tc="white")
arrow(4.0, 7.85, 4.3, 8.15)
arrow(6.7, 8.25, 7.3, 7.9, "net outputs", dx=0.35, dy=0.12)
arrow(1.8, 7.4, 2.1, 7.6)
arrow(3.05, 7.35, 3.05, 7.2)
arrow(4.0, 7.65, 4.3, 7.65)
arrow(5.4, 7.35, 5.4, 7.2)
# hosted call
box(2.1, 4.35, 4.6, 1.8, "ONE structured hosted VLM call per request\n(Qwen2.5-VL-72B, strip of 6 crops; enum reply:\n"
    "role / signal / addressee / facing, 64 tokens);\nnew track at once; unknown / authority every 0.5 s;\n"
    "non-authority (>= 80 px) every 2 s; tracks >= 30 px;\none queued request per track (newer replaces);\n"
    "queue <= 4, 4 workers; 429 retry ~0.5 s (max 3);\nresult dropped if > 6 s after capture", C["vlm"], fs=6.8)
arrow(3.05, 6.55, 3.05, 6.15, "crops + box", dx=0.08, dy=-0.05, ha="left")
# fusion
box(7.0, 5.3, 2.6, 2.6, "Fusion per live track (0.5 s)\n\n< 80 px: net STOP only with a hosted-\ncall authority majority; "
    "net PROCEED\nnever emitted; uncertain authority,\ngesture or facing -> precautionary SLOW\n"
    ">= 80 px: pose path (v6 rules)\nturned away -> RETARGET(src)\nmonocular range (trusted boxes)\n-> authority_range_m\n"
    "lost track -> LOST_EXIT / OCCLUDED", C["priv"], fs=6.7, tc="white")
arrow(6.7, 7.0, 7.0, 7.0)
arrow(6.7, 5.4, 7.0, 6.0, "replies", dx=-0.05, dy=-0.55, ha="right")
box(10.0, 5.9, 2.4, 1.7, "Manager S4 = frozen v3\n+ F3: precaution SLOW released\nby PROCEED (A2P)\n+ F5: candidate handover (C7)\n"
    "with a frozen-v3 shadow; the\nmore restrictive governs\nno timeout release", C["priv"], fs=6.8, tc="white")
arrow(9.6, 6.75, 10.0, 6.75, "observations", dy=0.75)
box(10.0, 4.6, 2.4, 0.95, "Replay channel (Section 9 runs):\nrecorded pilot-4 stream ->\nfrozen v3 manager, C / D / E",
    C["new"], fs=7, ls="--")
arrow(11.2, 5.55, 11.2, 5.9, ls="--")
box(12.8, 5.9, 1.6, 1.7, "Selector E (frozen)\nSection-9 replays\nonly; live arms\nrun Reactive\nControl (C)", C["sel"], fs=6.8)
arrow(12.4, 6.75, 12.8, 6.75, "constraint,\nprecaution flag", dy=0.75)
# mechanisms
box(9.2, 2.6, 3.0, 1.5, "Reactive Control, feasibility policy\nprecaution: v <= v_feasible(range - 6 m),\nT 1.3 s, a_ref 3.4, "
    "m 1 m; creep floor\nSTOP past the boundary: stop 1 m\nbefore range - 6 m, braking at once;\nelse frozen STOP envelope",
    C["priv"], fs=6.6, tc="white")
box(12.5, 2.6, 2.0, 1.5, "Plan Patching (frozen)\nreplay comparison\nonly; DETOUR not\nexecutable on the\nobserved path", C["mech"], fs=7)
box(14.7, 2.6, 1.1, 1.5, "RELEASE\n(model's own\ncontrol)", C["mech"], fs=7)
arrow(13.3, 5.9, 10.7, 4.1)
arrow(13.6, 5.9, 13.5, 4.1)
arrow(13.9, 5.9, 15.2, 4.1)
# driving system
box(0.2, 0.5, 6.2, 1.5, "Original driving system (unmodified):\nPID | NEAT | Qwen2.5-VL + local planner (Stage-4 runs);\n"
    "receives its normal non-privileged observation only;\n"
    "arm N4: no precaution; an accepted STOP still brakes (Stage-3 adapter)", C["car"], fs=7.2)
box(7.2, 0.6, 3.3, 1.0, "brake_out = max(model, adapter)\nthrottle_out <= model throttle; steer unchanged", C["new"], fs=7.5)
box(11.0, 0.6, 2.2, 1.0, "carla apply_control", C["new"], fs=8)
arrow(6.4, 1.2, 7.2, 1.1, "model control")
arrow(10.7, 2.6, 9.6, 1.6)
arrow(13.5, 2.6, 4.5, 2.0, "patched plan (replay only)", col="#555555")
arrow(15.2, 2.6, 12.4, 1.6)
arrow(10.5, 1.1, 11.0, 1.1)
box(0.2, 2.6, 6.4, 1.6, "Observed stopping boundary: first junction entry on the road map (no scenario truth); in the\n"
    "Town03 GREEN STOP station about 9.7 m before the painted line.\nPrivileged source (simulator truth, labelled) "
    "is kept only as the stage-1/2 controlled reference.\nLogged per tick / call: directive state, precaution flag, "
    "model and\noutput control (mechanism only under E); vision stage timings; call queue / service / retries; observation age.",
    C["new"], fs=7)
fig.savefig(OUT / "arch_stage4.png", dpi=150, bbox_inches="tight")
print("written", OUT / "arch_stage4.png")
