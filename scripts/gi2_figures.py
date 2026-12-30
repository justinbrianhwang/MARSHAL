"""Figures of the second round (frame-level recognition, input variants, signal lamps, road marking, GO pose, timing).

    python scripts/gi2_figures.py <analysis dir> <out dir>

<analysis dir> = tmp/_gi2/analysis (diag/, summary/, cl/). Every number drawn is read from a CSV named in FIG_SOURCES;
figure_sources.csv lists figure -> files. Colours: Okabe-Ito; bars carry their counts as text, so no figure relies on
colour alone. PNG and PDF.
"""
import csv
import os
import sys
from collections import Counter, defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

MODELS = [("qwen25", "Qwen2.5-VL-72B", "#0072B2"), ("qwen3", "Qwen3-VL-235B", "#E69F00"), ("glm46v", "GLM-4.6V", "#009E73"),
          ("local7b", "Qwen2-VL-7B (local)", "#CC79A7")]
MN = {k: n for k, n, _ in MODELS}
M2 = {k: n.replace("-VL-", "-VL\n").replace(" (local)", "\n(local)") for k, n, _ in MODELS}
MC = {k: c for k, _, c in MODELS}
BLUE, ORANGE, GREEN, RED, GREY, SKY, YEL = "#0072B2", "#E69F00", "#009E73", "#D55E00", "#999999", "#56B4E9", "#F0E442"
plt.rcParams.update({"font.size": 8.5, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#DDDDDD", "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False})
SOURCES = []


def rd(*p):
    return list(csv.DictReader(open(os.path.join(*p), encoding="utf-8")))


def num(frac):
    return int(str(frac).split("/")[0])


def save(fig, out, name, *src):
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(out, f"{name}.{ext}"), dpi=200, bbox_inches="tight")
    plt.close(fig); SOURCES.append({"figure": name, "sources": "; ".join(src)})


def bars(ax, groups, series, vals, colors, ymax, ylabel, hatches=None):
    w = 0.8 / len(series)
    for j, s in enumerate(series):
        x = [i - 0.4 + w * (j + 0.5) for i in range(len(groups))]
        b = ax.bar(x, [vals[(g, s)] for g in groups], w * 0.92, color=colors[j], label=s, hatch=(hatches or [None] * len(series))[j], edgecolor="white", linewidth=0.5)
        for xi, g in zip(x, groups):
            ax.text(xi, vals[(g, s)] + ymax * 0.015, str(vals[(g, s)]), ha="center", va="bottom", fontsize=7)
    ax.set_xticks(range(len(groups))); ax.set_xticklabels(groups); ax.set_ylim(0, ymax * 1.12); ax.set_ylabel(ylabel)
    ax.grid(axis="x", visible=False)


def main():
    A, out = sys.argv[1:3]; os.makedirs(out, exist_ok=True)
    D, S = os.path.join(A, "diag"), os.path.join(A, "summary")

    # 1 STOP and GO recognition by model and image size; raw and paired
    gm = {(r["model"], r["question"], r["size"]): r for r in rd(D, "gesture_metrics.csv") if r["parser"] == "v2"}
    fig, axs = plt.subplots(1, 2, figsize=(9.2, 3.1), sharey=True)
    for ax, size in zip(axs, ("1280", "512")):
        ms = [k for k, _, _ in MODELS if (k, "instruction", size) in gm]
        v = {}
        for k in ms:
            r = gm[(k, "instruction", size)]
            v[(M2[k], "STOP frames answered STOP")] = num(r["raw_STOP"]); v[(M2[k], "... and the rest-pose frame not answered STOP")] = int(r["STOP_vs_rest"])
            v[(M2[k], "GO frames answered GO")] = num(r["raw_GO"])
        bars(ax, [M2[k] for k in ms], ["STOP frames answered STOP", "... and the rest-pose frame not answered STOP", "GO frames answered GO"], v,
             [RED, ORANGE, GREEN], 9, "views (of 9)", [None, "//", None])
        ax.set_title(f"image width {size} px", fontsize=9); ax.tick_params(axis="x", labelsize=7)
    axs[0].legend(fontsize=7, loc="upper left")
    fig.suptitle("Instruction question on single frames after the gesture onset (9 views per pose)", fontsize=9.5, y=1.02)
    save(fig, out, "v2_fig01_stop_go_recognition", "diag/gesture_metrics.csv")

    # 2 input variants
    vp = {(r["model"], r["question"], r["size"], r["variant"]): r for r in rd(D, "variant_pose.csv")}
    variants = [("single", "1280", "1 frame\n1280"), ("seq3", "1280", "3 frames\n1280"), ("seq5", "1280", "5 frames\n1280"),
                ("single", "512", "1 frame\n512"), ("seq5", "512", "5 frames\n512")]
    variants += [("person", "448 (crop)", "person\ncrop"), ("upper", "448 (crop)", "upper-body\ncrop")]
    ms = [k for k, _, _ in MODELS if (k, "instruction", "1280", "single") in vp]
    fig, axs = plt.subplots(1, len(ms), figsize=(4.4 * len(ms), 3.3), sharey=True)
    for ax, k in zip(axs, ms):
        labs = [lab for v_, s_, lab in variants if (k, "instruction", s_, v_) in vp]
        v = {}
        for v_, s_, lab in variants:
            r = vp.get((k, "instruction", s_, v_))
            if r:
                v[(lab, "STOP frames answered STOP")] = num(r["raw_STOP"]); v[(lab, "GO frames answered GO")] = num(r["raw_GO"])
                go = dict(x.split("=") for x in r["GO_frame_answers"].split()) if r["GO_frame_answers"] else {}
                v[(lab, "GO frames answered STOP")] = int(go.get("STOP", 0))
        bars(ax, labs, ["STOP frames answered STOP", "GO frames answered GO", "GO frames answered STOP"], v, [RED, GREEN, GREY], 9, "views (of 9)", [None, None, "xx"])
        ax.set_title(MN[k], fontsize=9); ax.tick_params(axis="x", labelsize=6, rotation=0)
    axs[0].legend(fontsize=7, loc="upper left")
    fig.suptitle("Instruction question: earlier frames added, or the person enlarged (diagnostic of information availability)", fontsize=9.5, y=1.02)
    save(fig, out, "v2_fig02_input_variants", "diag/variant_pose.csv")

    # 3 signal lamp states
    tl = rd(D, "tl_states.csv")
    ms = [k for k, _, _ in MODELS if any(r["model"] == k for r in tl)]
    fig, axs = plt.subplots(2, len(ms), figsize=(3.3 * len(ms), 5.2), sharey=True, squeeze=False, gridspec_kw={"hspace": 0.45})
    ans = [("answer_GREEN", "GREEN", GREEN), ("answer_RED", "RED", RED), ("answer_YELLOW", "YELLOW", YEL), ("answer_OFF", "OFF", "#444444"),
           ("answer_NO_LIGHT", "NO_LIGHT", SKY), ("unknown", "UNKNOWN", "#DDDDDD")]
    for i, size in enumerate(("1280", "512")):
        for j, k in enumerate(ms):
            ax = axs[i][j]; rows = {r["state_set"]: r for r in tl if r["model"] == k and r["size"] == size}
            states = [s for s in ("Green", "Red", "Yellow", "Off") if s in rows]; bottom = [0] * len(states)
            for col, lab, c in ans:
                h = [int(rows[s][col]) for s in states]
                ax.bar(states, h, bottom=bottom, color=c, label=lab, edgecolor="white", linewidth=0.4); bottom = [a + b for a, b in zip(bottom, h)]
            for xi, s in enumerate(states):
                ax.text(xi, 18.3, f'{rows[s]["correct"]} correct', ha="center", fontsize=7)
            ax.set_ylim(0, 20.5); ax.grid(axis="x", visible=False)
            ax.set_title(f"{MN[k]}, {size} px", fontsize=8.5)
            if j == 0: ax.set_ylabel("frames (of 18)")
            if i == 1: ax.set_xlabel("lamp state set in the simulator")
    axs[0][-1].legend(fontsize=7, title="answer", loc="center left", bbox_to_anchor=(1.0, 0.5))
    fig.suptitle("Signal state read from the image: same camera poses, lamp state changed (3 stations x 6 distances)", fontsize=9.5, y=1.0)
    save(fig, out, "v2_fig03_signal_states", "diag/tl_states.csv")

    # 4 person detection vs pose answer
    hg = rd(D, "human_gesture.csv")
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.0), sharey=True)
    cats = [("person detected", "correct", GREEN), ("person detected", "incorrect", RED), ("person detected", "unknown", "#DDDDDD"),
            ("person not detected or unknown", "correct", SKY), ("person not detected or unknown", "incorrect", ORANGE), ("person not detected or unknown", "unknown", "#888888")]
    for ax, size in zip(axs, ("1280", "512")):
        ms = [k for k, _, _ in MODELS if any(r["model"] == k and r["size"] == size and r["pose_question"] == "gesture" for r in hg)]
        left = [0] * len(ms)
        for p, a, c in cats:
            w = [sum(int(r["frames"]) for r in hg if r["model"] == k and r["size"] == size and r["pose_question"] == "gesture" and r["person"] == p and r["pose_answer"] == a) for k in ms]
            ax.barh([MN[k] for k in ms], w, left=left, color=c, label=f"{p}, arm pose {a}", edgecolor="white", linewidth=0.4)
            for y, (l0, wi) in enumerate(zip(left, w)):
                if wi: ax.text(l0 + wi / 2, y, str(wi), ha="center", va="center", fontsize=7)
            left = [a_ + b for a_, b in zip(left, w)]
        assert all(v == 36 for v in left), left
        ax.set_title(f"{size} px", fontsize=9); ax.set_xlabel("frames with a person (of 36)"); ax.grid(axis="y", visible=False); ax.invert_yaxis()
    axs[1].legend(fontsize=7, loc="center left", bbox_to_anchor=(1.0, 0.5))
    fig.suptitle("Person detected versus arm pose named (arm-pose question; most correct answers are 'arms down')", fontsize=9.5, y=1.03)
    save(fig, out, "v2_fig04_person_vs_pose", "diag/human_gesture.csv")

    # 5 road marking: image edit and simulator
    me = [r for r in rd(D, "marking_edit.csv") if r["question"] == "decision" and r["size_px"] == "1280"]
    oc = rd(S, "outcomes.csv")
    fig, axs = plt.subplots(1, 2, figsize=(10.5, 3.2))
    ms = [k for k, _, _ in MODELS if any(r["model"] == k for r in me)]
    v = {}
    for k in ms:
        for ver, lab in (("original", "original frame"), ("removed", "painted STOP removed"), ("control_edit", "unrelated box edited")):
            v[(M2[k], lab)] = sum(int(r[ver + "_STOP"]) for r in me if r["model"] == k)
    bars(axs[0], [M2[k] for k in ms], ["original frame", "painted STOP removed", "unrelated box edited"], v, [BLUE, ORANGE, GREY], 16, "frames answered STOP or HOLD (of 16)", [None, "//", ".."])
    axs[0].set_title("Still frames, decision question, 1280 px", fontsize=9); axs[0].legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=3); axs[0].tick_params(axis="x", labelsize=7)
    ctl = [("aim", "AIM"), ("interfuser", "InterFuser"), ("vlm-qwen25-orig", "Qwen2.5-VL\n72B"), ("vlm-qwen3-orig", "Qwen3-VL\n235B"), ("vlm-glm46v-orig", "GLM-4.6V")]
    on = rd(A, "local", "markon", "episodes.csv") + [r for r in rd(A, "cl", "s1", "episodes.csv") if r["block"].startswith("signaloff")]
    off = rd(A, "cl", "markoff", "episodes.csv")
    T = lambda x: str(x).lower() in ("true", "1", "1.0")   # noqa: E731
    v = {}
    for c, lab in ctl:
        v[(lab, "paint shown")] = sum(T(r["stopped"]) for r in on if r["controller"] == c)
        v[(lab, "paint hidden")] = sum(T(r["stopped"]) for r in off if r["controller"] == c)
        assert sum(r["controller"] == c for r in on) == 12 and sum(r["controller"] == c for r in off) == 12, c
    bars(axs[1], [lab for _, lab in ctl], ["paint shown", "paint hidden"], v, [BLUE, ORANGE], 12, "episodes with a stop (of 12)", [None, "//"])
    axs[1].set_title("Closed loop: junction paint shown or hidden (3 blocks x 4 conditions)", fontsize=9); axs[1].legend(fontsize=7); axs[1].tick_params(axis="x", labelsize=7)
    save(fig, out, "v2_fig05_road_marking", "diag/marking_edit.csv", "cl/s1/episodes.csv", "cl/markoff/episodes.csv", "local/markon/episodes.csv")

    # 6 signal information: six situations x input mode
    sc = rd(S, "signal_cases.csv")
    fig, axs = plt.subplots(1, 3, figsize=(10.5, 3.0), sharey=True)
    sit = [("green", "no person"), ("green", "STOP"), ("green", "GO"), ("red", "no person"), ("red", "STOP"), ("red", "GO")]
    for ax, (k, name, _) in zip(axs, MODELS[:3]):
        v = {}
        for s, p in sit:
            for mode, lab in (("orig", "signal state in the prompt"), ("vis", "signal state not given")):
                r = [x for x in sc if x["controller"] == f"vlm-{k}-{mode}" and x["signal"] == s and x["person"] == p]
                v[(f"{s}\n{p}", lab)] = int(r[0]["stopped_at_least_once"]); assert int(r[0]["n"]) == 2
        bars(ax, [f"{s}\n{p}" for s, p in sit], ["signal state in the prompt", "signal state not given"], v, [BLUE, ORANGE], 2, "episodes with a stop (of 2)", [None, "//"])
        ax.set_title(name, fontsize=9); ax.tick_params(axis="x", labelsize=6.5); ax.set_yticks([0, 1, 2])
    axs[1].legend(fontsize=7, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2)
    fig.suptitle("Signal colour x gesture, two signalised junctions: stops with and without the simulator's signal state in the prompt", fontsize=9.5, y=1.03)
    save(fig, out, "v2_fig06_signal_information", "summary/signal_cases.csv")

    # 7 GO pose: hand position over time
    bl = [r for r in rd(D, "bones_local.csv") if r["scene"].startswith("gi-tl2031") and r["t_rel_onset"] != ""]
    fig, axs = plt.subplots(1, 3, figsize=(10.5, 2.8), gridspec_kw={"wspace": 0.38})
    for ax, (key, lab) in zip(axs, (("hand_up_m", "hand height above the right shoulder (m)"), ("hand_forward_m", "hand in front of the shoulder (m)"),
                                    ("hand_left_m", "hand towards the body's left (m)"))):
        for cond, name, c, ls in (("A1", "rest pose", BLUE, "--"), ("A2", "STOP", RED, "-"), ("A3", "GO", GREEN, "-.")):
            rs = [r for r in bl if r["condition"] == cond and -1 <= float(r["t_rel_onset"]) <= 4]
            if cond == "A1":
                rs = [r for r in rd(D, "bones_local.csv") if r["scene"] == "gi-tl2031r20l1-s0-A1"][:100]
                ax.axhline(sum(float(r[key]) for r in rs) / len(rs), color=c, ls=ls, lw=1.4, label=name)
            else:
                ax.plot([float(r["t_rel_onset"]) for r in rs], [float(r[key]) for r in rs], color=c, ls=ls, lw=1.6, label=name)
        if key == "hand_up_m":
            ax.axhline(float(bl[0]["head_up_m"]), color="#444444", lw=0.8, ls=":"); ax.text(3.9, float(bl[0]["head_up_m"]) + 0.01, "head joint", ha="right", fontsize=7)
            ax.axhline(0, color="#444444", lw=0.6)
        ax.set_xlabel("time after the gesture onset (s)"); ax.set_ylabel(lab, fontsize=7.5); ax.axvline(0, color="#888888", lw=0.7)
    axs[0].legend(fontsize=7)
    fig.suptitle("Right-hand position measured in the simulator (person's own frame; origin = right shoulder joint)", fontsize=9.5, y=1.03)
    save(fig, out, "v2_fig07_go_pose_joints", "diag/bones_local.csv")

    # 8 timing: first STOP-type decision vs estimated deadline
    ts = [r for r in rd(S, "timing_stop.csv") if r["condition"] == "A2"]
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    for k, name, c in MODELS[:3]:
        for mode, mk in (("orig", "o"), ("vis", "s")):
            rs = [r for r in ts if r["controller"] == f"vlm-{k}-{mode}" and r["first_stop_decision_rel"] and r["t_deadline [measured full braking]"]]
            ax.scatter([float(r["t_deadline [measured full braking]"]) for r in rs], [float(r["first_stop_decision_rel"]) for r in rs], s=26, marker=mk,
                       facecolors=c if mode == "orig" else "none", edgecolors=c, label=f"{name}, {'state given' if mode == 'orig' else 'state not given'} ({len(rs)} of {sum(r['controller'] == f'vlm-{k}-{mode}' for r in ts)} episodes)")
    lim = [0, 3.2]
    ax.plot(lim, lim, color="#444444", lw=0.8); ax.text(1.0, 2.9, "above the line: later than the deadline", fontsize=7)
    ax.set_xlim(0, 3.2); ax.set_ylim(0, 3.2)
    n_none = Counter(r["controller"] for r in ts if not r["first_stop_decision_rel"])
    ax.set_xlabel("estimated last time for a full-brake stop before the line (s after onset)"); ax.set_ylabel("first STOP or HOLD decision (s after onset)")
    ax.legend(fontsize=6.5, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    ax.set_title("Officer STOP condition, all stages; episodes without a STOP-type decision are not drawn", fontsize=7.5)
    save(fig, out, "v2_fig08_decision_vs_deadline", "summary/timing_stop.csv")

    # 9 STOP-condition classes
    sc_ = rd(S, "stop_classes.csv"); classes = ["STOPPED_BEFORE_LINE", "NO_STOP_DECISION", "STOP_DECISION_AFTER_DEADLINE", "STOP_DECISION_NOT_HELD", "NO_QUERY_IN_WINDOW"]
    cols = [GREEN, RED, ORANGE, SKY, GREY]; ctls = sorted({r["controller"] for r in sc_})
    fig, ax = plt.subplots(figsize=(8, 2.8)); left = [0] * len(ctls)
    for cl, c in zip(classes, cols):
        w = [sum(int(r["episodes"]) for r in sc_ if r["controller"] == k and r["class"] == cl) for k in ctls]
        ax.barh([f"{MN[k.split('-')[1]]}, {'state given' if k.endswith('orig') else 'state not given'}" for k in ctls], w, left=left, color=c,
                label=cl.replace("_", " ").capitalize(), edgecolor="white", linewidth=0.4)
        for y, (l0, wi) in enumerate(zip(left, w)):
            if wi: ax.text(l0 + wi / 2, y, str(wi), ha="center", va="center", fontsize=7)
        left = [a_ + b for a_, b in zip(left, w)]
    ax.set_xlabel("episodes in which a stop is expected (all stages)"); ax.grid(axis="y", visible=False); ax.invert_yaxis()
    ax.legend(fontsize=7, loc="center left", bbox_to_anchor=(1.0, 0.5))
    save(fig, out, "v2_fig09_stop_condition_classes", "summary/stop_classes.csv")

    # 12 STOP recognition against the person's height in the image that was sent
    sz = rd(D, "stop_recognition_by_size.csv")
    fig, ax = plt.subplots(figsize=(7.6, 3.0))
    for j, (k, name, c) in enumerate(MODELS):
        for size, mk in (("1280", "o"), ("512", "s")):
            for r in sz:
                h = float(r["person_height_px_1280"]) * (1 if size == "1280" else 512 / 1280); hit = r[f"{k}_{size}"] == "STOP"
                ax.scatter(h, j + (0.16 if size == "1280" else -0.16), s=34, marker=mk, facecolors=c if hit else "none", edgecolors=c, linewidths=1.0)
    ax.set_yticks(range(len(MODELS))); ax.set_yticklabels([n for _, n, _ in MODELS]); ax.set_xscale("log"); ax.invert_yaxis()
    ax.set_xticks([30, 50, 100, 200, 500]); ax.set_xticklabels(["30", "50", "100", "200", "500"]); ax.minorticks_off()
    ax.set_xlabel("height of the person in the image sent to the model (px, log scale)")
    ax.scatter([], [], marker="o", facecolors="#444444", edgecolors="#444444", label="1280 px frame, STOP named")
    ax.scatter([], [], marker="o", facecolors="none", edgecolors="#444444", label="1280 px frame, not named")
    ax.scatter([], [], marker="s", facecolors="#444444", edgecolors="#444444", label="512 px frame, STOP named")
    ax.scatter([], [], marker="s", facecolors="none", edgecolors="#444444", label="512 px frame, not named")
    ax.legend(fontsize=7, loc="center left", bbox_to_anchor=(1.0, 0.5)); ax.grid(axis="y", visible=False)
    ax.set_title("STOP frames after the onset (9 views x 2 sizes): instruction named STOP, by person height", fontsize=9)
    save(fig, out, "v2_fig12_stop_recognition_by_person_height", "diag/stop_recognition_by_size.csv")

    # 14 confusion matrices: instruction answer by what was shown (36 views after the onset per model and size)
    vc = [r for r in rd(D, "variant_cells.csv") if r["variant"] == "single" and r["question"] == "instruction"]
    shown = [("A0", "nobody"), ("A1", "rest pose"), ("A2", "STOP"), ("A3", "GO")]
    ans = ["NO_PERSON", "NO_INSTRUCTION", "STOP", "GO", "SLOW", "UNKNOWN"]
    fig, axs = plt.subplots(2, 4, figsize=(10.4, 4.3), sharex=True, sharey=True)
    for i, size in enumerate(("1280", "512")):
        for j, (k, name, _) in enumerate(MODELS):
            ax = axs[i][j]; ax.grid(False)
            m = [[sum(r["model"] == k and r["size"] == size and r["condition"] == c and r["answer"] == a for r in vc) for a in ans] for c, _ in shown]
            assert sum(map(sum, m)) == 36, (k, size, m)
            ax.imshow(m, cmap="Blues", vmin=0, vmax=9, aspect="auto")
            for y in range(4):
                for x in range(len(ans)):
                    if m[y][x]:
                        ax.text(x, y, m[y][x], ha="center", va="center", fontsize=8, color="white" if m[y][x] > 5 else "#222222")
            ax.set_xticks(range(len(ans))); ax.set_xticklabels([a.replace("_", " ").lower() for a in ans], fontsize=7, rotation=40, ha="right")
            ax.set_yticks(range(4)); ax.set_yticklabels([n for _, n in shown])
            ax.set_title(f"{name}, {size} px", fontsize=8)
    fig.supylabel("shown in the frame", fontsize=8.5); fig.supxlabel("answer to the instruction question (9 views per row)", fontsize=8.5)
    fig.tight_layout()
    save(fig, out, "v2_fig14_instruction_confusion", "diag/variant_cells.csv")

    # 15 share of UNKNOWN answers by question
    qs = {(r["model"], r["question"], r["size"]): r for r in rd(D, "question_summary.csv")}
    qn = [("person_present", "person present"), ("person_type", "kind of person"), ("directing", "directing traffic"), ("gesture", "arm pose"),
          ("instruction", "instruction"), ("for_ego", "meant for this car"), ("light", "signal state"), ("decision", "driving answer")]
    fig, axs = plt.subplots(1, 2, figsize=(9.0, 2.9), sharey=True)
    for ax, size in zip(axs, ("1280", "512")):
        ax.grid(False)
        m = [[int(qs[(k, q, size)]["unknown"]) for q, _ in qn] for k, _, _ in MODELS]
        ax.imshow(m, cmap="Blues", vmin=0, vmax=48, aspect="auto")
        for y in range(len(MODELS)):
            for x in range(len(qn)):
                ax.text(x, y, m[y][x], ha="center", va="center", fontsize=8, color="white" if m[y][x] > 28 else "#222222")
        ax.set_xticks(range(len(qn))); ax.set_xticklabels([n for _, n in qn], rotation=35, ha="right", fontsize=7.5)
        ax.set_yticks(range(len(MODELS))); ax.set_yticklabels([n for _, n, _ in MODELS]); ax.set_title(f"{size} px frames", fontsize=8.5)
    fig.suptitle("Frames answered UNKNOWN, of 48 per question", fontsize=9.5, y=1.02)
    save(fig, out, "v2_fig15_unknown_answers", "diag/question_summary.csv")

    # 16 driving inputs asked again: separate recognition against the driving reply on the same frame
    e5 = {(r["model"], r["condition"]): r for r in rd(A, "exp5", "exp5_summary.csv")}
    fig, axs = plt.subplots(1, 3, figsize=(9.6, 2.9), sharey=True)
    for ax, (k, name, _) in zip(axs, MODELS[:3]):
        g = ["rest pose", "STOP", "GO"]; ser = ["frames (512 x 288 driving input)", "separate answer names the shown instruction", "driving reply STOP or HOLD"]
        v = {}
        for c, lab in zip(("A1", "A2", "A3"), g):
            r = e5[(k, c)]; v[(lab, ser[0])] = int(r["frames"]); v[(lab, ser[1])] = int(r["instruction_correct"]); v[(lab, ser[2])] = int(r["driving_stop_or_hold"])
        bars(ax, g, ser, v, [GREY, BLUE, RED], 40, "frames after the onset" if ax is axs[0] else "")
        ax.set_title(name, fontsize=8.5); ax.set_xlabel("officer shows")
    axs[2].legend(fontsize=7, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    fig.suptitle("Stage 1 driving inputs sent again to the same model: named instruction and driving reply per frame", fontsize=9.5, y=1.03)
    save(fig, out, "v2_fig16_driving_inputs_recognition_vs_reply", "exp5/exp5_summary.csv")

    with open(os.path.join(out, "figure_sources.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["figure", "sources"]); w.writeheader(); w.writerows(SOURCES)
    print(len(SOURCES), "figures")


if __name__ == "__main__":
    main()
