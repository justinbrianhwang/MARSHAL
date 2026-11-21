"""Draw the MARSHAL Score evaluation pipeline figure (assets/architecture/pipeline.png).

    python tools/make_pipeline_figure.py
"""
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "architecture", "pipeline.png")
INK, MUTED, LINE = "#14171C", "#5B626D", "#9AA1AB"
FILL, ACCENT, ACCENT_FILL, LEGACY = "#F3F5F8", "#B26E0C", "#F7EBD6", "#FFFFFF"

BOXES = {  # key: (x, y, w, h, title, body, style)
    "spec": (0.2, 4.1, 3.0, 1.9, "Scenario definition",
             "24 scored scenarios, Town03\ndirective: who, gesture, onset,\nend; scene actors", "n"),
    "episode": (3.7, 4.1, 3.0, 1.9, "CARLA closed-loop run",
                "25 s at 20 Hz, from rest\nauthority actor + gestures,\nsignals, hazards", "n"),
    "ctrl": (7.2, 4.1, 3.0, 1.9, "Controller under test",
             "A  privileged oracle\nB  driving stack (E2E)\nC  VLM-based controller", "a"),
    "tele": (10.7, 4.1, 3.0, 1.9, "Recorded telemetry",
             "ego pose, speed, controls,\ncollision events,\ndirective event log", "n"),
    "regions": (0.2, 1.0, 3.9, 2.3, "1  Build evaluation regions",
                "from map + directive definition +\nperson pose + initial ego state +\nscene actors only (never the\ntrajectory, model output or grade)", "n"),
    "judge": (4.6, 1.0, 3.0, 2.3, "2  Judge the telemetry",
              "swept ego footprint\nvs stored regions\nper tick", "n"),
    "req": (8.1, 1.0, 2.6, 2.3, "Requirements",
            "per phase:\nH  hard safety\nC  compliance\nQ  quality   P  progress", "n"),
    "grade": (11.2, 1.0, 2.5, 2.3, "MARSHAL Score",
              "ordinal grade\nG3 / G2 / G1 / G0\nor not graded;\ncounts + coverage", "a"),
}


def box(ax, x, y, w, h, title, body, style):
    face, edge, lw = (ACCENT_FILL, ACCENT, 2.0) if style == "a" else (FILL, LINE, 1.2)
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                fc=face, ec=edge, lw=lw))
    ax.text(x + w / 2, y + h - 0.36, title, ha="center", va="center", fontsize=12, weight="bold", color=INK)
    ax.text(x + w / 2, y + (h - 0.62) / 2, body, ha="center", va="center", fontsize=10, color=MUTED,
            linespacing=1.45)


def arrow(ax, p, q, rad=0.0, dashed=False, color=LINE):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=16, lw=1.6, color=color,
                                 linestyle=(0, (4, 3)) if dashed else "-",
                                 connectionstyle=f"arc3,rad={rad}", shrinkA=2, shrinkB=2))


def main():
    fig, ax = plt.subplots(figsize=(13.76, 7.68), dpi=100)
    ax.set_xlim(0, 14.2)
    ax.set_ylim(-0.6, 7.6)
    ax.axis("off")
    fig.patch.set_facecolor("white")
    ax.text(0.2, 7.25, "MARSHAL Score: region-based evaluation pipeline", fontsize=17, weight="bold", color=INK)
    ax.text(0.2, 6.85, "proposed framework; regions are built before the trajectory is judged",
            fontsize=11, color=MUTED, style="italic")
    for b in BOXES.values():
        box(ax, *b)
    B = {k: v[:4] for k, v in BOXES.items()}

    def right(k):
        x, y, w, h = B[k]
        return (x + w, y + h / 2)

    def left(k):
        x, y, w, h = B[k]
        return (x, y + h / 2)

    arrow(ax, right("spec"), left("episode"))
    arrow(ax, right("episode"), left("ctrl"))
    arrow(ax, (B["ctrl"][0] + 0.4, B["ctrl"][1] + B["ctrl"][3]), (B["episode"][0] + B["episode"][2] - 0.4,
          B["episode"][1] + B["episode"][3]), rad=0.55)          # control loop back into the simulator
    ax.text(6.95, 6.42, "VehicleControl every tick", ha="center", fontsize=9.5, color=MUTED)
    arrow(ax, right("ctrl"), left("tele"))
    arrow(ax, (1.7, 4.1), (1.7, 3.3))                              # spec -> regions
    ax.text(1.8, 3.62, "map, directive, poses", fontsize=9, color=MUTED)
    arrow(ax, right("regions"), left("judge"))
    ax.text(4.35, 2.35, "area file", ha="center", fontsize=9, color=MUTED)
    arrow(ax, (12.2, 4.1), (B["judge"][0] + B["judge"][2] - 0.5, B["judge"][1] + B["judge"][3]), rad=-0.12)
    arrow(ax, right("judge"), left("req"))
    arrow(ax, right("req"), left("grade"))
    # legacy criterion, reported separately
    ax.add_patch(FancyBboxPatch((7.3, -0.45), 6.4, 0.8, boxstyle="round,pad=0.02,rounding_size=0.1",
                                fc=LEGACY, ec=LINE, lw=1.1, linestyle=(0, (4, 3))))
    ax.text(10.5, -0.05, "Legacy Strict verdict (PASS / FAIL): reported separately, for comparison",
            ha="center", va="center", fontsize=9.5, color=MUTED)
    ax.plot([13.7, 13.95, 13.95], [5.05, 5.05, -0.05], color=LINE, lw=1.6, linestyle=(0, (4, 3)))
    arrow(ax, (13.95, -0.05), (13.72, -0.05), dashed=True)
    fig.savefig(OUT, dpi=100, facecolor="white")
    print(os.path.abspath(OUT))


if __name__ == "__main__":
    main()
