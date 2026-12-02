"""Figure for the C1 worked example: PID, gs_stop, seed 901 (hand-off smoke runs). A = original system alone
(e4/handoff_smoke_A_recheck, valid rerun of the same cell); D4 = frozen Stage-4 framework (e4/handoff_smoke_901/D4).
Speed and front-to-line distance vs time since gesture onset; the C1 rest deadline t_c and the D4 directive states.
    python c2_stage4/p2/fig_worked_example.py -> c2_stage4/p2/figures/fig_worked_example.png
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

S4 = Path(__file__).resolve().parents[1]
EP = {"A (original PID)": S4 / "e4/handoff_smoke_A_recheck/s4_privileged_pid_gs_stop_A_s901",
      "D4 (Stage-4 framework)": S4 / "e4/handoff_smoke_901/D4/s4_observed_pid_gs_stop_C_s901"}
COL = {"A (original PID)": "#999999", "D4 (Stage-4 framework)": "#0072B2"}
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(2, 1, figsize=(7.0, 4.6), sharex=True)
for lab, ep in EP.items():
    T = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    on = next(x["sim_time"] for x in T if x.get("officer_active"))
    t = [x["sim_time"] - on for x in T]
    ax[0].plot(t, [x["ego_speed_kmh"] for x in T], color=COL[lab], lw=1.8, label=lab)
    ax[1].plot(t, [x["stopline_front_m"] for x in T], color=COL[lab], lw=1.8)
    if lab.startswith("D4"):
        v0 = next(x["ego_speed_kmh"] for x in T if x["sim_time"] >= on) / 3.6
        tc = 0.05 + 3.0 + v0 / 3.4 + 0.05
        st = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
        st = [s for s in st if s.get("kind") == "state"]
        slow = next(s["t"] for s in st if s.get("to") == "SLOW") - on
        stop = next(s["t"] for s in st if s.get("to") == "STOP") - on
for a in ax:
    a.axvline(tc, color="#D55E00", lw=1.0, ls="--")
    a.axvline(stop, color="#0072B2", lw=0.8, ls=":")
ax[0].text(tc + 0.1, 19.5, f"rest deadline t_c = onset + {tc:.2f} s", color="#D55E00", fontsize=8)
ax[0].text(stop + 0.1, 15, "D4 accepts STOP", color="#0072B2", fontsize=8)
ax[0].axvspan(slow, stop, color="#56B4E9", alpha=0.12, lw=0)
ax[0].text(-0.9, 6, "D4 directive state: precautionary SLOW\n(adapter limits speed; creep floor)", color="#0072B2",
           fontsize=7.5)
ax[0].set_ylabel("speed (km/h)")
ax[0].legend(frameon=False, fontsize=8, loc="center right")
ax[1].axhline(0, color="black", lw=0.8, ls="--")
ax[1].text(-0.8, 0.8, "stop line", fontsize=7.5)
ax[1].set_ylim(-15, 36)
ax[1].set_ylabel("front to stop line (m)")
ax[1].set_xlabel("time since gesture onset (s, simulated)")
ax[1].set_xlim(-1, 12.5)
fig.suptitle("C1 worked example, GREEN STOP, PID seed 901\nA drives through (G0); D4 stops 6.45 m before the line "
             "but moves after t_c (G2, partial_unacceptable)", fontsize=8.5)
fig.tight_layout()
out = S4 / "p2/figures/fig_worked_example.png"
fig.savefig(out, dpi=200)
print(out, "t_c", round(tc, 2), "slow", round(slow, 2), "stop", round(stop, 2))
