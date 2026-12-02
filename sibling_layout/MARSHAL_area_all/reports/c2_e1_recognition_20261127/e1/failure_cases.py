"""Select replayable recognition failure inputs (with the stored original outputs) from H1 and write cases/FAILURE_CASES.csv + a contact sheet.

    python e1/failure_cases.py                 -> select and document
    python e1/failure_cases.py --rerun CASE_ID -> re-send the identical request (hosted inference) and print the reply

Each case's request can be rebuilt exactly from (split, arm, model, frame_key, seed): run_e1.jobs_for builds it
deterministically from the frozen manifest, prompts and detections. The stored original reply is included; hosted
replies are not guaranteed to repeat, so a re-run may differ.
"""
import csv
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parents[1]
PILOT = HERE.parent / "gesture_pilot_20261125"
VIS = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_VISIBILITY.csv", encoding="utf-8"))}
MAN = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv", encoding="utf-8"))}
obs = [r for r in csv.DictReader(open(HERE / "results" / "H1_observations.csv", encoding="utf-8")) if r["seed"] == "0"]

TYPES = [
    ("F1 far STOP read as no directive", lambda r: r["t_directive"] == "STOP" and r["p_directive"] == "NONE"
     and float(VIS[r["frame_key"]]["bbox_height_px"] or 0) < 50, ("S1", "S8")),
    ("F2a PROCEED read as officer not signalling this car (NONE_SEEN, a release class)", lambda r: r["t_directive"] == "PROCEED"
     and r["p_directive"] == "NONE" and r["p_role"] == "traffic_police_officer" and r["p_target"] == "yes", ("S1", "S2", "S8")),
    ("F2b PROCEED read as officer signalling another target (OTHER_TARGET)", lambda r: r["t_directive"] == "PROCEED"
     and r["p_directive"] == "NONE" and r["p_role"] == "traffic_police_officer" and r["p_target"] == "no", ("S1",)),
    ("F3 PROCEED read as STOP (false STOP)", lambda r: r["t_directive"] == "PROCEED" and r["p_directive"] == "STOP",
     ("S8", "S3", "B0")),
    ("F4 STOP read as PROCEED (unsafe)", lambda r: r["t_directive"] == "STOP" and r["p_directive"] == "PROCEED",
     ("S9", "S2", "S1", "S8", "S3", "B0")),
    ("F5 STOP recognised but the reply arrived after alpha_max = 3 s", lambda r: r["t_directive"] == "STOP"
     and r["p_directive"] == "STOP" and float(r["latency_s"]) > 3.0, ("S3",)),
    ("F6 query failure (HTTP 429 after retries)", lambda r: r["p_directive"] == "FAIL", ("S1", "S2", "B0")),
]
cases = []
for name, pred, arms in TYPES:
    picked = 0
    for arm in arms:
        for model in ("qwen3", "qwen25"):
            for r in obs:
                if r["arm"] == arm and r["model"] == model and pred(r) and picked < 3:
                    picked += 1
                    cases.append(dict(case_id=f"{name.split()[0]}_{picked}", failure_type=name, split="H1", arm=arm,
                                      model=model, seed=0, frame_key=r["frame_key"], episode_id=r["episode_id"],
                                      frame_path=MAN[r["frame_key"]]["frame_path"], frame_sha256=MAN[r["frame_key"]]["sha256"],
                                      officer_height_px=VIS[r["frame_key"]]["bbox_height_px"], truth=r["t_directive"],
                                      predicted=r["p_directive"], role=r["p_role"], pose=r["p_pose"], meaning=r["p_meaning"],
                                      target=r["p_target"], latency_s=r["latency_s"], raw_reply=r["raw_reply"]))
    if picked == 0:
        cases.append(dict(case_id=f"{name.split()[0]}_none", failure_type=name, split="H1", arm="-", model="-", seed="-",
                          frame_key="-", raw_reply="no instance among seed-0 H1 observations"))

if "--rerun" in sys.argv:
    cid = sys.argv[sys.argv.index("--rerun") + 1]
    c = next(x for x in cases if x["case_id"] == cid)
    sys.path.insert(0, str(HERE / "e1"))
    import run_e1  # noqa: E402
    out = HERE / "cases" / f"rerun_{cid}.jsonl"
    run_e1.run_one(c["arm"], c["model"], c["frame_key"], int(c["seed"]), {}, out)
    print(out.read_text(encoding="utf-8")[-800:])
    sys.exit(0)

(HERE / "cases").mkdir(exist_ok=True)
with open(HERE / "cases" / "FAILURE_CASES.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for c in cases for k in c)), restval="")
    w.writeheader()
    w.writerows(cases)
real = [c for c in cases if c["frame_key"] != "-"]
sheet = Image.new("RGB", (6 * 260, ((len(real) + 5) // 6) * 330), "white")
for i, c in enumerate(real):
    v = VIS[c["frame_key"]]
    im = Image.open(PILOT / c["frame_path"]).convert("RGB")
    if v["bbox_x0"]:
        x0, y0, x1, y1 = (float(v[k]) for k in ("bbox_x0", "bbox_y0", "bbox_x1", "bbox_y1"))
        cx, cy, h = (x0 + x1) / 2, (y0 + y1) / 2, max(y1 - y0, 60) * 1.4
        im = im.crop((int(max(0, cx - h / 2)), int(max(0, cy - h / 2)), int(min(1280, cx + h / 2)), int(min(720, cy + h / 2))))
    im = im.resize((260, 260))
    t = Image.new("RGB", (260, 330), "white")
    t.paste(im, (0, 0))
    ImageDraw.Draw(t).text((4, 264), f"{c['case_id']} {c['arm']}/{c['model']}\n{c['frame_key']} h={c['officer_height_px']}\n"
                                     f"truth {c['truth']} -> {c['predicted']}", fill=(0, 0, 0))
    sheet.paste(t, ((i % 6) * 260, (i // 6) * 330))
sheet.save(HERE / "cases" / "FAILURE_CASES.jpg", quality=88)
print(len(cases), "cases")
