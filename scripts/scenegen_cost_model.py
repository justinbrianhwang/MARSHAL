"""Cost and storage model for generated-scene campaigns, from measured inputs only.

python scripts/scenegen_cost_model.py <out_dir>

Inputs (measured): v1 per-system wall time per episode (reports/scenario_generation/data/stage5/per_system.csv), the
oracle timing probe (full / no_write / no_camera, same scene), the per-episode storage probe, and the v1 batch logs
(inter-episode overhead). Model: wall_no_frames(system) = wall_full(system) - png_write_s, with png_write_s the measured
oracle difference (frame writing is the same work for every system: two 1280x720 cameras at 20 Hz)."""
import csv, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
probe = json.load(open(ROOT / "reports/scenario_generation_v2/data/provenance/timing_probe.json"))   # scenegen_provenance.py
store = json.load(open(ROOT / "reports/scenario_generation_v2/data/cost/storage_probe/storage_probe.json"))
systems = list(csv.DictReader(open(ROOT / "reports/scenario_generation/data/stage5/per_system.csv")))
png_write_s = probe["full"]["wall_s"] - probe["no_write"]["wall_s"]
INTER_EP_S, CARLA_START_S, ENCODE_S_PER_VIEW = 0.05, 40.0, 12.8   # measured: v1 batch logs, carla_ctl start, CRF23 encode
logs = store["numeric_logs_bytes"]
v = lambda k: store["frames_ego"][k] + store["frames"][k]
fail_png_ego = store["frames_ego"]["png_bytes"]
STORAGE = {   # bytes per episode, both views unless stated
    "S1 full PNG frames (current)": v("png_bytes") + logs,
    "S2 lossless video (x264 CRF0)": v("mp4_crf0_bytes") + logs,
    "S3 video CRF18": v("mp4_crf18_bytes") + logs,
    "S4 video CRF23": v("mp4_crf23_bytes") + logs,
    "S5 numeric logs only": logs,
    "S6 logs + CRF23 + ego PNG for non-G3 episodes (fail rate f)": None,
    "S7 logs for all + CRF23 for 1 in 20 (representative)": logs + v("mp4_crf23_bytes") / 20,
}
rows = []
for name, b in STORAGE.items():
    for f in (0.1, 0.5, 0.9) if b is None else (None,):
        bb = b if b is not None else logs + v("mp4_crf23_bytes") + f * fail_png_ego
        rows.append(dict(option=name if f is None else f"{name}, f={f}", bytes_per_episode=round(bb),
                         tb_1k=round(bb * 1e3 / 1e12, 4), tb_14k=round(bb * 14e3 / 1e12, 3), tb_42k=round(bb * 42e3 / 1e12, 3)))
with open(out / "storage_options.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

trows = []
for s in systems:
    full = float(s["wall_s_per_episode"]); nof = max(full - png_write_s, probe["no_write"]["wall_s"])
    trows.append(dict(system=s["system"], wall_full_s=full, wall_source=s["wall_source"], wall_no_frames_s=round(nof, 1),
                      wall_no_frames_plus_crf23_s=round(nof + 2 * ENCODE_S_PER_VIEW, 1),
                      no_frames_source="measured" if s["system"] == "oracle" else "estimate: full - measured PNG write time"))
with open(out / "per_system_time.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(trows[0])); w.writeheader(); w.writerows(trows)

def plan(eps_per_sys, nsys, col):
    sel = trows[:1] if nsys == 1 else trows
    s = sum(float(r[col]) for r in sel) * eps_per_sys
    return round((s + eps_per_sys * len(sel) * INTER_EP_S + CARLA_START_S * len(sel)) / 86400, 2)
prow = []
for label, n, nsys in [("1k x 1 (oracle)", 1000, 1), ("1k x 3 seeds (oracle)", 3000, 1), ("1k x 14 systems", 1000, 14),
                       ("1k x 14 systems x 3 seeds", 3000, 14)]:
    prow.append(dict(plan=label, episodes=n * nsys, days_full_png=plan(n, nsys, "wall_full_s"),
                     days_no_frames=plan(n, nsys, "wall_no_frames_s"),
                     days_no_frames_plus_crf23=plan(n, nsys, "wall_no_frames_plus_crf23_s")))
with open(out / "campaign_time.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(prow[0])); w.writeheader(); w.writerows(prow)
json.dump(dict(png_write_s=round(png_write_s, 2), probe=probe, inter_episode_overhead_s=INTER_EP_S, carla_start_s=CARLA_START_S,
               encode_s_per_view_crf23=ENCODE_S_PER_VIEW, png_write_share=round(png_write_s / probe["full"]["wall_s"], 3)),
          open(out / "cost_inputs.json", "w"), indent=1)
for r in prow: print(r)
for r in rows: print(r["option"], r["bytes_per_episode"] / 1e6, "MB", r["tb_42k"], "TB@42k")
