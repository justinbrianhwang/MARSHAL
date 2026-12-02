"""Stage-3 figures (colour, Okabe-Ito, CVD-safe; identity also by line style). Reads run logs + results CSVs only.

    <python with matplotlib> c2_stage3/report/build_figures.py   -> c2_stage3/report/figures/fig_s3_*.png
"""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

WS = Path(__file__).resolve().parents[2]
S3 = WS / "c2_stage3"
MAIN = S3 / "e4" / "main"
OUT = S3 / "report" / "figures"
OUT.mkdir(parents=True, exist_ok=True)
OK = {"blue": "#0072B2", "orange": "#E69F00", "green": "#009E73", "pink": "#CC79A7", "sky": "#56B4E9",
      "verm": "#D55E00", "grey": "#999999", "black": "#000000"}
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
SYS = ["pid", "neat", "vlm"]
SYSL = {"pid": "PID", "neat": "NEAT", "vlm": "Qwen2.5-VL"}


def tel(ep):
    p = ep / "strict_telemetry.csv"
    if not p.exists():
        return None
    R = list(csv.DictReader(open(p, encoding="utf-8")))
    f = lambda k: [float(r[k]) if r[k] not in ("", "None") else float("nan") for r in R]  # noqa: E731
    return dict(t=f("sim_time"), v=[x / 3.6 for x in f("ego_speed_kmh")], d=f("stopline_front_m"),
                onset=next((float(r["officer_onset_time"]) for r in R if r["officer_active"] == "True"), None))


def constraint_spans(ep):
    """(t0, t1, constraint) spans of the directive constraint actually enforced, from the intervention log."""
    p = ep / "c2_intervention" / "intervention_log.jsonl"
    spans, cur, t0, t = [], None, None, None
    if not p.exists():
        return spans
    for line in open(p, encoding="utf-8"):
        r = json.loads(line)
        if "t" not in r:
            continue
        t = r["t"]
        c = (r.get("directive") or {}).get("constraint")
        if (r.get("directive") or {}).get("precaution") and c == "SLOW":
            c = "CAUTION"
        if c != cur:
            if cur:
                spans.append((t0, t, cur))
            cur, t0 = c, t
    if cur and t is not None:
        spans.append((t0, t, cur))
    return spans


CC = {"STOP": OK["verm"], "CAUTION": OK["orange"], "SLOW": OK["pink"],
      "PROCEED": OK["green"]}


def traces(scen, seeds=(0, 1), cond="E", fname=None, title=None):
    fig, axs = plt.subplots(2, 3, figsize=(13, 5.8), sharex="col")
    for j, s in enumerate(SYS):
        for k, seed in enumerate(seeds):
            for blk, c, col, ls in (("M2", "A", OK["grey"], "--"), ("M1", cond, OK["blue"], "-")):
                ep = MAIN / blk / f"s3_{'privileged' if c == 'A' else 'observed'}_{s}_{scen}_{c}_s{seed}"
                T = tel(ep)
                if T is None:
                    continue
                lab = f"{'A original' if c == 'A' else 'E selection'} s{seed}"
                lw = 1.6 if k == 0 else 1.0
                axs[0, j].plot(T["t"], T["v"], ls, color=col, lw=lw, label=lab, alpha=1 if k == 0 else 0.6)
                axs[1, j].plot(T["t"], T["d"], ls, color=col, lw=lw, alpha=1 if k == 0 else 0.6)
                if c == cond and k == 0:
                    for t0, t1, cn in constraint_spans(ep):
                        axs[0, j].axvspan(t0, t1, color=CC.get(cn, OK["pink"]), alpha=0.15, lw=0)
                    if T["onset"] is not None:
                        for a in axs[:, j]:
                            a.axvline(T["onset"], color=OK["black"], lw=0.8, ls=":")
        axs[1, j].axhline(0, color=OK["verm"], lw=1)
        axs[1, j].set_ylim(-20, 60)
        axs[0, j].set_title(SYSL[s])
        axs[1, j].set_xlabel("simulation time (s)")
    axs[0, 0].set_ylabel("speed (m/s)")
    axs[1, 0].set_ylabel("front bumper to painted line (m)\n(<0 = past the line)")
    h, l = axs[0, 0].get_legend_handles_labels()
    from matplotlib.patches import Patch
    h += [Patch(color=CC["CAUTION"], alpha=0.3), Patch(color=CC["STOP"], alpha=0.3)]
    l += ["E seed 0: CAUTION (precautionary SLOW) active", "E seed 0: STOP constraint active"]
    fig.legend(h, l, loc="lower center", ncol=4, fontsize=8, frameon=False)
    fig.suptitle(title + "  (dotted line = gesture onset)")
    fig.tight_layout(rect=(0.01, 0.1, 1, 0.95))
    fig.subplots_adjust(wspace=0.28)      # REV17-10: no tick/label collision between panels
    fig.savefig(OUT / fname, dpi=160)
    plt.close(fig)
    print("->", OUT / fname)


traces("gs_stop", fname="fig_s3_traces_gs_stop.png", title="GREEN STOP: original (A) vs selection (E), observed")
traces("gs_stop_proceed", fname="fig_s3_traces_gs_stop_proceed.png",
       title="STOP then PROCEED: original (A) vs selection (E), observed")
traces("gs_other_approach", fname="fig_s3_traces_gs_other_approach.png",
       title="Officer directs the crossing road: original (A) vs selection (E), observed")

# recognition by distance band (main runs)
rp = S3 / "results" / "RECOGNITION_MAIN.csv"
if rp.exists():
    R = [r for r in csv.DictReader(open(rp, encoding="utf-8")) if r["band"] not in ("all", "n/a")]
    bands = ["<15m", "15-25m", "25-40m", ">=40m"]
    rows = [("ALL", "STOP_EGO", "STOP to ego"), ("ALL", "PROCEED_EGO", "PROCEED to ego"),
            ("gs_other_lane", "OTHER", "other lane (pixel-equiv. to STOP)"),
            ("gs_other_approach", "OTHER", "crossing road (officer turned)")]
    # REV17-2: exhaustive, mutually exclusive classes, stacked (shares sum to 1 per band)
    CATS = [(("p_STOP",), OK["verm"], "STOP", None), (("p_PROCEED",), OK["green"], "PROCEED", None),
            (("p_RETARGET",), OK["blue"], "RETARGET (addressed elsewhere)", None),
            (("p_PRECAUTION",), OK["orange"], "precautionary SLOW", None),
            (("p_NO_AUTHORITY", "p_NONE_SEEN"), OK["sky"], "no authority / none seen", None),
            (("p_UNOBSERVED",), "#DDDDDD", "unobserved", "//")]
    fig, axs = plt.subplots(1, 4, figsize=(12.5, 3.6), sharey=True)
    for ax, (sc, tr, name) in zip(axs, rows):
        x = list(range(len(bands)))
        bottom = [0.0] * len(bands)
        ns = []
        for b in bands:
            r = next((r for r in R if r["scenario"] == sc and r["truth"] == tr and r["band"] == b), None)
            ns.append(int(r["n"]) if r else 0)
        for keys, col, lab, hatch in CATS:
            vals = []
            for b in bands:
                r = next((r for r in R if r["scenario"] == sc and r["truth"] == tr and r["band"] == b), None)
                vals.append(sum(float(r.get(k) or 0) for k in keys) if r else 0.0)
            ax.bar(x, vals, 0.6, bottom=bottom, color=col, label=lab, hatch=hatch, edgecolor="white", lw=0.6)
            bottom = [u + v for u, v in zip(bottom, vals)]
        for i, n in enumerate(ns):
            ax.text(i, 1.03, f"n={n}", ha="center", fontsize=7)
        ax.set_xticks(x)
        ax.set_xticklabels(bands, fontsize=8)
        ax.set_title(name, fontsize=9)
        ax.set_ylim(0, 1.1)
        ax.set_xlabel("ego-officer distance")
    axs[0].set_ylabel("share of delivered observations")
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=6, fontsize=7.5, frameon=False)
    fig.tight_layout(rect=(0, 0.1, 1, 1))
    fig.savefig(OUT / "fig_s3_recognition_by_distance.png", dpi=160)
    plt.close(fig)
    print("->", OUT / "fig_s3_recognition_by_distance.png")

# latency: stage-2 vs stage-3 call latency
lp = S3 / "latency" / "LATENCY_COMPONENTS.csv"
if lp.exists():
    L = {(r["source"], r["component"]): r for r in csv.DictReader(open(lp, encoding="utf-8"))}
    items = [(("stage2_v5", "role_call_wall_latency (S8 + temporal, parallel; enqueue -> both replies)"),
              "stage 2: role + temporal calls"),
             (("stage3_v6", "call.wall_latency_s"), "stage 3: one structured call"),
             (("stage3_v6", "call.service_s"), "stage 3: hosted service time"),
             (("stage3_v6", "vision.frame_total_s"), "stage 3: on-board vision per frame"),
             (("stage3_v6", "obs.age_at_delivery_s"), "stage 3: observation age at delivery")]
    items = [(k, n) for k, n in items if k in L]
    fig, ax = plt.subplots(figsize=(7.5, 3))
    y = range(len(items))
    ax.barh([i + 0.18 for i in y], [float(L[k]["median"]) for k, _ in items], 0.34, color=OK["sky"], label="median")
    ax.barh([i - 0.18 for i in y], [float(L[k]["p95"]) for k, _ in items], 0.34, color=OK["blue"], label="p95")
    for i, (k, _) in enumerate(items):
        ax.text(float(L[k]["p95"]) + 0.1, i - 0.18, f"{float(L[k]['p95']):.2f} s", va="center", fontsize=7)
        ax.text(float(L[k]["median"]) + 0.1, i + 0.18, f"{float(L[k]['median']):.2f} s", va="center", fontsize=7)
    ax.axvline(8.0, color=OK["verm"], lw=1, ls="--")
    ax.text(7.95, -0.75, "8-s gate", color=OK["verm"], fontsize=7, ha="right")
    ax.set_yticks(list(y))
    ax.set_yticklabels([n for _, n in items], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("seconds")
    ax.legend(fontsize=7, frameon=False, loc="center right")
    fig.tight_layout()
    fig.savefig(OUT / "fig_s3_latency.png", dpi=160)
    plt.close(fig)
    print("->", OUT / "fig_s3_latency.png")

# replay: one recorded live recognition stream into four mechanisms (C, D, E, F)
rpp = S3 / "results" / "REPLAY_COMPARISON.csv"
if rpp.exists():
    R = list(csv.DictReader(open(rpp, encoding="utf-8")))
    MK = {"C": ("o", OK["blue"]), "D": ("s", OK["orange"]), "E": ("^", OK["green"]), "F": ("D", OK["pink"])}
    ML = {"C": "C Reactive", "D": "D Plan Patching", "E": "E selection", "F": "F combined"}
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
    for ax, scen in zip(axs, ("gs_stop", "gs_stop_proceed")):
        keys = sorted({(r["system"], int(r["seed"])) for r in R if r["scenario"] == scen},
                      key=lambda k: (SYS.index(k[0]), k[1]))
        for i, (s, seed) in enumerate(keys):
            for j, c in enumerate("CDEF"):
                r = next((x for x in R if x["scenario"] == scen and x["system"] == s and int(x["seed"]) == seed
                          and x["mechanism"] == c), None)
                if r and r["min_front_to_line_m"] not in ("", "None"):
                    v = max(-20.0, float(r["min_front_to_line_m"]))
                    m, col = MK[c]
                    ax.scatter(i + (j - 1.5) * 0.12, v, marker=m, color=col, s=28, zorder=3,
                               label=ML[c] if i == 0 else None)
            r0 = next((x for x in R if x["scenario"] == scen and x["system"] == s and int(x["seed"]) == seed), None)
            if r0 and r0["first_STOP_t"] in ("", "None"):
                ax.text(i, 13, "no STOP\nin stream", ha="center", fontsize=6.5, color=OK["grey"])
        ax.axhline(0, color=OK["verm"], lw=1)
        ax.set_xticks(range(len(keys)))
        ax.set_xticklabels([f"{SYSL[s]}\ns{seed}" for s, seed in keys], fontsize=7.5)
        ax.set_title({"gs_stop": "GREEN STOP", "gs_stop_proceed": "STOP then PROCEED"}[scen])
        ax.set_ylim(-21, 16)
    axs[0].set_ylabel("min front-to-line in STOP phase (m)\n(<0 past the line; clipped at -20)")
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=4, fontsize=8, frameon=False)
    fig.suptitle("Same recorded recognition stream, four intervention mechanisms (block R)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.94))
    fig.savefig(OUT / "fig_s3_replay_mechanisms.png", dpi=160)
    plt.close(fig)
    print("->", OUT / "fig_s3_replay_mechanisms.png")
