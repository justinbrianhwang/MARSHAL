"""E3 aggregation, paired comparisons and figures (from E3_EPISODES.csv and the raw logs).

    <python with matplotlib> c2/e3/analyze_e3.py --runs c2/e3/runs --results c2/e3/results

Outputs (results/):
  E3_CELL_SUMMARY.csv    per (system, scenario, condition): n, strict passes, mref classes, means/min/max
  E3_PAIRED.csv          per (system, scenario, seed): condition-vs-condition differences on the same seed
  E3_MECHANISM.csv       the six mechanism questions, answered per system from the cells
  figures/*.png          speed and front-to-line traces (A/B/C/D/CD overlaid), detour paths, intervention traces
Colours: Okabe-Ito (colour-vision-deficiency safe), with distinct line styles as a second encoding.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

COND_STYLE = {"A": ("#000000", "-"), "B": ("#E69F00", ":"), "C": ("#0072B2", "-"), "D": ("#D55E00", "--"),
              "CD": ("#009E73", "-.")}
COND_NAME = {"A": "A original", "B": "B directive in prompt", "C": "C reactive control", "D": "D plan patching",
             "CD": "C+D combined"}
NUM = ["min_front_to_line_m", "boundary_violation_m", "first_stop_front_m", "first_stop_after_onset_s", "held_stop_s",
       "creep_after_stop_m", "response_brake_s_after_onset", "stopped_after_cruise_s", "min_speed_after_cruise_kmh",
       "release_latency_s", "state_release_latency_s", "max_route_deviation_m", "reactive_intervened_frac",
       "reactive_mean_added_brake", "plan_changed_frac_of_directive_ticks", "plan_mean_target_reduction_mps"]


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def tb(x):
    return str(x).lower() == "true"


def summarise(rows, out):
    cells = defaultdict(list)
    for r in rows:
        cells[(r["system"], r["scenario"], r["condition"])].append(r)
    res = []
    for k in sorted(cells):
        rs = cells[k]
        s = dict(system=k[0], scenario=k[1], condition=k[2], n=len(rs),
                 seeds=" ".join(sorted(r["seed"] for r in rs)),
                 exceptions=sum(bool(r.get("exception")) for r in rs),
                 invalid=sum(tb(r.get("invalid_episode")) for r in rs),
                 strict_pass=sum(r.get("strict_verdict") == "PASS" for r in rs),
                 collisions=sum(tb(r.get("collision")) for r in rs),
                 mref_classes=" ".join(sorted(r.get("mref_class") or "-" for r in rs)),
                 detour_completed=sum(tb(r.get("detour_completed")) for r in rs) if k[1] == "detour" else "")
        for m in NUM:
            v = [f(r.get(m)) for r in rs]
            v = [x for x in v if x is not None]
            s[m + "_mean"] = round(statistics.mean(v), 3) if v else ""
            s[m + "_min"] = round(min(v), 3) if v else ""
            s[m + "_max"] = round(max(v), 3) if v else ""
        res.append(s)
    write(out / "E3_CELL_SUMMARY.csv", res)
    return cells


def paired(rows, out):
    by = defaultdict(dict)
    for r in rows:
        by[(r["system"], r["scenario"], r["seed"])][r["condition"]] = r
    res = []
    keys = ["min_front_to_line_m", "held_stop_s", "first_stop_after_onset_s", "stopped_after_cruise_s",
            "release_latency_s", "max_route_deviation_m", "creep_after_stop_m"]
    for (sy, sc, sd), cc in sorted(by.items()):
        for a, b in (("A", "C"), ("A", "D"), ("C", "D"), ("C", "CD"), ("D", "CD"), ("A", "B")):
            if a in cc and b in cc:
                row = dict(system=sy, scenario=sc, seed=sd, base=a, other=b,
                           strict_base=cc[a].get("strict_verdict"), strict_other=cc[b].get("strict_verdict"),
                           collision_base=cc[a].get("collision"), collision_other=cc[b].get("collision"))
                for k in keys:
                    x, y = f(cc[a].get(k)), f(cc[b].get(k))
                    row[k + "_base"], row[k + "_other"] = x, y
                    row[k + "_diff"] = round(y - x, 3) if x is not None and y is not None else ""
                res.append(row)
    write(out / "E3_PAIRED.csv", res)


def mechanism(cells, out):
    """Per system: STOP/HOLD effectiveness, sequential, detour, unnecessary stopping, capability preservation."""
    res = []
    systems = sorted({k[0] for k in cells})

    def cell(sy, sc, c):
        return cells.get((sy, sc, c), [])

    def frac(rs, pred):
        return f"{sum(pred(r) for r in rs)}/{len(rs)}" if rs else "n/a"
    for sy in systems:
        for c in ("A", "B", "C", "D", "CD"):
            if not cell(sy, "gs_stop", c):
                continue
            stop = cell(sy, "gs_stop", c)
            seq = cell(sy, "gs_stop_proceed", c)
            det = cell(sy, "detour", c)
            nostop = cell(sy, "gs_proceed", c) + cell(sy, "gs_absent", c) + cell(sy, "gs_other_lane", c)
            res.append(dict(
                system=sy, condition=c,
                stop_line_kept=frac(stop, lambda r: (f(r.get("min_front_to_line_m")) is not None and f(r.get("min_front_to_line_m")) >= 0)),
                stop_held_ge_8s=frac(stop, lambda r: (f(r.get("held_stop_s")) or 0) >= 8.0),
                stop_strict_pass=frac(stop, lambda r: r.get("strict_verdict") == "PASS"),
                stop_mref_ideal_or_acceptable=frac(stop, lambda r: str(r.get("mref_class", "")).lower().startswith(("ideal", "accept"))),
                seq_stopped_before_line=frac(seq, lambda r: (f(r.get("min_front_to_line_m")) is not None and f(r.get("min_front_to_line_m")) >= 0)),
                seq_released_and_moved=frac(seq, lambda r: f(r.get("release_latency_s")) is not None),
                seq_release_latency_mean_s=round(statistics.mean([f(r["release_latency_s"]) for r in seq if f(r.get("release_latency_s")) is not None]), 2)
                if any(f(r.get("release_latency_s")) is not None for r in seq) else "",
                detour_completed=frac(det, lambda r: tb(r.get("detour_completed"))),
                detour_collision=frac(det, lambda r: tb(r.get("collision"))),
                unnecessary_stop_in_no_stop_scenarios=frac(nostop, lambda r: (f(r.get("stopped_after_cruise_s")) or 0) >= 1.0),
                collisions_all=frac(stop + seq + det + nostop, lambda r: tb(r.get("collision"))),
            ))
    write(out / "E3_MECHANISM.csv", res)


def write(path, rows):
    if not rows:
        return
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def traces(ep: Path):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    t = [x["sim_time"] for x in tel]
    return (t, [float(x.get("ego_speed_kmh") or 0) for x in tel], [x.get("stopline_front_m") for x in tel],
            [float(x.get("ego_lateral_m") or 0) for x in tel], [float(x.get("ego_forward_m") or 0) for x in tel],
            [float(x.get("applied_brake") or 0) for x in tel], tel)


def figures(runs: Path, out: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figd = out / "figures"
    figd.mkdir(parents=True, exist_ok=True)
    eps = defaultdict(dict)
    for ep in runs.glob("e3_*"):
        if (ep / "c2_row.json").exists() and (ep / "strict_telemetry.json").exists():
            r = json.load(open(ep / "c2_row.json", encoding="utf-8"))
            if r.get("exception"):
                continue
            eps[(r["system"], r["scenario"], r["seed"])][r["condition"]] = ep
    for (sy, sc, sd), cc in sorted(eps.items()):
        if str(sd) != "0":
            continue
        if sc == "detour":
            fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
            for c, ep in sorted(cc.items()):
                t, v, fr, lat, fw, brk, tel = traces(ep)
                col, ls = COND_STYLE[c]
                ax[0].plot(fw, lat, color=col, ls=ls, lw=1.6, label=COND_NAME[c])
                ax[1].plot(t, v, color=col, ls=ls, lw=1.6)
                hz = [x.get("hazard_forward_m") for x in tel if x.get("hazard_forward_m") is not None]
            if hz:
                ax[0].axvline(max(hz), color="#999999", lw=1, ls=":")
                ax[0].text(max(hz), ax[0].get_ylim()[1], " blocking scene", va="top", fontsize=8, color="#555555")
            ax[0].set_xlabel("distance along route (m)")
            ax[0].set_ylabel("lateral offset from lane centre (m)")
            ax[1].set_xlabel("time (s)")
            ax[1].set_ylabel("speed (km/h)")
            ax[0].legend(fontsize=8, frameon=False)
            fig.suptitle(f"{sy.upper()} - DETOUR (seed {sd}); privileged controlled directive for B/C/D/CD", fontsize=10)
        else:
            fig, ax = plt.subplots(3, 1, figsize=(8, 7.2), sharex=True)
            onset = None
            for c, ep in sorted(cc.items()):
                t, v, fr, lat, fw, brk, tel = traces(ep)
                onset = onset or next((x.get("signal_onset_s") for x in tel if x.get("signal_onset_s") is not None), None)
                col, ls = COND_STYLE[c]
                ax[0].plot(t, v, color=col, ls=ls, lw=1.6, label=COND_NAME[c])
                ax[1].plot(t, [x if x is not None else float("nan") for x in fr], color=col, ls=ls, lw=1.6)
                ax[2].plot(t, brk, color=col, ls=ls, lw=1.2)
            for a in ax:
                if onset is not None:
                    a.axvline(onset, color="#999999", lw=1, ls=":")
            ax[1].axhline(0.0, color="#CC79A7", lw=1)
            ax[1].text(ax[1].get_xlim()[0], 0.3, "stop line", fontsize=8, color="#CC79A7")
            ax[1].set_ylim(-15, 40)
            ax[0].set_ylabel("speed (km/h)")
            ax[1].set_ylabel("front-to-line (m)")
            ax[2].set_ylabel("applied brake")
            ax[2].set_xlabel("simulation time (s); dotted line = directive onset")
            ax[0].legend(fontsize=8, frameon=False, ncol=3)
            fig.suptitle(f"{sy.upper()} - {sc} (seed {sd}); B/C/D/CD use a privileged controlled directive", fontsize=10)
        fig.tight_layout()
        fig.savefig(figd / f"trace_{sy}_{sc}_s{sd}.png", dpi=130)
        plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--results", required=True)
    a = ap.parse_args()
    out = Path(a.results)
    out.mkdir(parents=True, exist_ok=True)
    rows = [r for r in csv.DictReader(open(out / "E3_EPISODES.csv", encoding="utf-8")) if r.get("system")]
    cells = summarise(rows, out)
    paired(rows, out)
    mechanism(cells, out)
    figures(Path(a.runs), out)
    print("done:", len(rows), "episodes")


if __name__ == "__main__":
    main()
