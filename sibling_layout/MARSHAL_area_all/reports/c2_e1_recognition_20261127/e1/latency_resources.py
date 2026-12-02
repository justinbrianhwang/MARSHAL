"""Latency, cost, query-failure and resource table per arm and model (H1 and DEV raw calls).

    python e1/latency_resources.py  -> results/LATENCY_RESOURCES.csv, results/figures/stop_recall_by_height.png
"""
import csv
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
RES = HERE / "results"
rows = []
for split in ("DEV", "H1"):
    met = {(m["arm"], m["model"]): m for m in csv.DictReader(open(RES / f"{split}_metrics.csv", encoding="utf-8"))}
    for f in sorted((HERE / "raw").glob(f"{split}_*.jsonl")):
        _, arm, model = f.stem.split("_", 2)
        L = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        ok = sorted(x["latency_s"] for x in L if x["status"] == "ok")
        tok = [((x.get("usage") or {}).get("prompt_tokens") or 0) for x in L if x["status"] == "ok"]
        m = met.get((arm, model), {})
        rows.append(dict(split=split, arm=arm, model=model, calls=len(L), failed_calls=sum(x["status"] != "ok" for x in L),
                         failed_call_rate=round(sum(x["status"] != "ok" for x in L) / len(L), 4),
                         http_codes=json.dumps(sorted({x["http_status"] for x in L if x["status"] != "ok"})),
                         call_latency_median_s=ok[len(ok) // 2], call_latency_p95_s=ok[int(0.95 * len(ok))],
                         call_latency_max_s=ok[-1], decision_latency_median_s=m.get("latency_median_s"),
                         decision_latency_p95_s=m.get("latency_p95_s"), calls_per_decision=m.get("calls_per_decision"),
                         prompt_tokens_mean=round(sum(tok) / len(tok)) if tok else None,
                         cost_usd_total=round(sum(((x.get("usage") or {}).get("cost") or 0) for x in L), 4),
                         cost_usd_per_decision=m.get("cost_usd_per_decision"),
                         providers=";".join(sorted({str(x.get("provider")) for x in L if x.get("provider")})),
                         local_compute=("COCO RetinaNet on GPU, median 0.026 s per frame" if arm in ("S8", "S9") else "none")))
with open(RES / "LATENCY_RESOURCES.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print("total cost USD", round(sum(r["cost_usd_total"] for r in rows), 3), "calls", sum(r["calls"] for r in rows))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
bh = list(csv.DictReader(open(RES / "H1_by_height.csv", encoding="utf-8")))
bins = ["0-50", "50-100", "100-200", "200-10000"]
labels = ["<50", "50-100", "100-200", ">=200"]
colors = {"B0": "#999999", "S1": "#0072B2", "S8": "#E69F00", "S9": "#CC79A7"}
fig, axs = plt.subplots(1, 2, figsize=(10, 3.8), sharey=True)
for ax, model, title in zip(axs, ("qwen25", "qwen3"), ("Qwen2.5-VL-72B", "Qwen3-VL-235B")):
    for i, arm in enumerate(("B0", "S1", "S8", "S9")):
        ys, ns = [], []
        for b in bins:
            r = next((x for x in bh if x["arm"] == arm and x["model"] == model and x["truth"] == "STOP" and x["height_px"] == b), None)
            ys.append(float(r["recall"]) if r else float("nan"))
            ns.append(r["frames"] if r else "0")
        xs = [j + (i - 1.5) * 0.2 for j in range(4)]
        ax.bar(xs, ys, width=0.2, color=colors[arm], label=arm, edgecolor="black", linewidth=0.4)
        for x, y in zip(xs, ys):
            if y == 0:
                ax.text(x, 0.01, "0", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(range(4))
    ax.set_xticklabels([f"{l} px\n(n={n})" for l, n in zip(labels, ns)])
    ax.set_title(f"{title}: STOP recall by officer height (H1)", fontsize=10)
    ax.set_ylim(0, 1.05)
    ax.grid(axis="y", alpha=0.3)
axs[0].set_ylabel("STOP recall (frames, seed 0)")
axs[1].legend(title="arm", fontsize=8)
fig.text(0.5, -0.04, "n = H1 STOP frames per bin (7 episodes, correlated within episode). Officer height from the "
         "scene-trace projection (scoring only).", ha="center", fontsize=8)
(RES / "figures").mkdir(exist_ok=True)
fig.savefig(RES / "figures" / "stop_recall_by_height.png", dpi=180, bbox_inches="tight")
