"""Architecture diagrams of the implemented Contribution-2 pipeline (matplotlib, CVD-safe Okabe-Ito colours).

    <python with matplotlib> c2/report/build_diagrams.py   -> c2/report/figures/arch_*.png

Every box names the file that implements it, so the figure can be checked against the code.
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

OUT = Path(__file__).resolve().parent / "figures"
OUT.mkdir(parents=True, exist_ok=True)
C = dict(model="#E8E8E8", rec="#56B4E9", state="#F0E442", react="#0072B2", plan="#D55E00", priv="#CC79A7",
         sim="#FFFFFF")
TXT = dict(react="white", plan="white", rec="black", state="black", model="black", priv="white", sim="black")


def box(ax, x, y, w, h, kind, title, sub=""):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02", fc=C[kind], ec="#333333", lw=1.2))
    ax.text(x + w / 2, y + h * 0.62, title, ha="center", va="center", fontsize=9.5, weight="bold", color=TXT[kind])
    if sub:
        ax.text(x + w / 2, y + h * 0.28, sub, ha="center", va="center", fontsize=7.2, color=TXT[kind])


def arrow(ax, a, b, text="", ls="-", col="#333333"):
    ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=12, lw=1.3, color=col, linestyle=ls))
    if text:
        ax.text((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 0.12, text, ha="center", fontsize=7, color=col)


# ---------------------------------------------------------------- figure 1: end-to-end pipeline
fig, ax = plt.subplots(figsize=(13, 6.2))
ax.set_xlim(0, 13)
ax.set_ylim(0, 6.2)
ax.axis("off")
box(ax, 0.2, 4.6, 2.2, 1.1, "sim", "CARLA scene", "officer gesture (c2v1 poses,\npaddle option), ego dash camera")
box(ax, 2.9, 4.6, 2.4, 1.1, "rec", "Recogniser S8 / S8M", "detector crop + structured schema\nc2/recognition/s8.py")
box(ax, 5.8, 4.6, 2.3, 1.1, "rec", "Person tracker", "IoU + colour re-ID, LOST state\nc2/e1_dev2/tracker.py")
box(ax, 0.2, 2.8, 2.2, 1.1, "priv", "Controlled source (E3)", "live director truth, 1.5 s period\nc2/adapters/directive.py")
box(ax, 5.8, 2.8, 2.3, 1.1, "state", "Directive-state manager", "round-1 C2 (E3); round-2 C4-C6\nmanager.py / manager_v2.py")
box(ax, 8.6, 3.75, 2.0, 1.0, "plan", "Plan Patching", "target speed / waypoints /\nroute  plan_patch.py")
box(ax, 8.6, 1.9, 2.0, 1.0, "react", "Reactive Control", "brake/throttle envelope\nreactive.py")
box(ax, 11.0, 3.75, 1.85, 1.0, "model", "Model planner", "PID route+speed / NEAT\nwaypoints / VLM+BasicAgent")
box(ax, 11.0, 1.9, 1.85, 1.0, "model", "apply_control", "_common.py\n(unchanged)")
arrow(ax, (2.4, 5.15), (2.9, 5.15), "frames")
arrow(ax, (5.3, 5.15), (5.8, 5.15))
ax.text(5.55, 5.85, "boxes + classes", ha="center", fontsize=7)
arrow(ax, (6.95, 4.6), (6.95, 3.9), "per-track observations", ls="--")
arrow(ax, (2.4, 3.35), (5.8, 3.35), "perfect observations (privileged)", col=C["priv"])
arrow(ax, (8.1, 3.55), (8.6, 4.2), "constraint")
arrow(ax, (8.1, 3.15), (8.6, 2.45), "constraint")
arrow(ax, (10.6, 4.25), (11.0, 4.25), "patched plan")
arrow(ax, (11.3, 3.75), (10.3, 2.9), "model control (C, CD)")
arrow(ax, (12.3, 3.75), (12.3, 2.9), "model control (A, B, D)")
arrow(ax, (10.6, 2.4), (11.0, 2.4), "")
ax.text(9.6, 1.55, "modifies throttle/brake only; steering\nand model braking never reduced", ha="center", fontsize=7)
ax.text(0.2, 1.0, "E3 (this report): the controlled source replaces the recogniser so recognition cannot confound the "
        "Reactive vs Plan comparison.\nE1: S8/S8M + tracker evaluated offline on DEV-2 / ID-PILOT frames. E2: manager "
        "round 2 on development streams.\nWrapper: c2/adapters/controller.py (InterventionController) — the inner model "
        "receives the same non-privileged inputs in every condition.", fontsize=8, va="top")
fig.savefig(OUT / "arch_pipeline.png", dpi=150, bbox_inches="tight")
plt.close(fig)

# ---------------------------------------------------------------- figure 2: per-model hook points
fig, axs = plt.subplots(1, 3, figsize=(14, 5.2))
models = [
    ("PID lane follower", [("route (map transforms)", "plan", "RoutePatch shift into adjacent\ndriving lane; re-applied after\nevery _refresh_route"),
                           ("target_speed_mps", "plan", "envelope v_ref(d) to the stop line;\n15 km/h during detour"),
                           ("speed + lateral PID", "model", "classical.py (unchanged)"),
                           ("VehicleControl", "react", "Reactive: cap throttle, add brake,\nhold at stop")]),
    ("NEAT (learned waypoints)", [("route -> target point", "plan", "RoutePatch moves the route target\npoint (route-level constraint)"),
                                  ("net.plan -> 4 waypoints / tick", "plan", "wrapped net.plan: every new waypoint\nset shortened to v_ref and the line"),
                                  ("control_pid", "model", "NEAT's own controller (unchanged)"),
                                  ("VehicleControl", "react", "Reactive: same envelope")]),
    ("Qwen2.5-VL controller", [("prompt assist slot", "priv", "B: verified directive text\n(existing input interface)"),
                               ("BasicAgent plan + target speed", "plan", "set_target_speed(v_ref) + controller\n_target_kmh; global plan detour"),
                               ("VLM action GO/STOP/SLOW", "model", "vlm_model.py _apply_action (unchanged)"),
                               ("VehicleControl", "react", "Reactive: same envelope")]),
]
for ax, (name, rows) in zip(axs, models):
    ax.set_xlim(0, 4)
    ax.set_ylim(0, 5.2)
    ax.axis("off")
    ax.set_title(name, fontsize=11, weight="bold")
    for i, (lab, kind, sub) in enumerate(rows):
        y = 4.0 - i * 1.25
        box(ax, 0.3, y, 3.4, 0.95, kind, lab, sub)
        if i:
            arrow(ax, (2.0, y + 1.25), (2.0, y + 0.95))
leg = [("plan", "Plan Patching hook"), ("react", "Reactive Control hook"), ("model", "unchanged model code"),
       ("priv", "privileged directive input (condition B)")]
from matplotlib.patches import Patch  # noqa: E402
fig.legend(handles=[Patch(fc=C[k], ec="#333333", label=t) for k, t in leg], loc="lower center", ncol=4,
           frameon=False, fontsize=9, bbox_to_anchor=(0.5, -0.04))
fig.savefig(OUT / "arch_model_hooks.png", dpi=150, bbox_inches="tight")
plt.close(fig)
print("written", sorted(p.name for p in OUT.glob("arch_*.png")))
