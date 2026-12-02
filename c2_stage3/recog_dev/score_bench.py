"""Score the call-variant benchmark (development frames): latency (single and hedged-of-two), failure, and role /
signal / addressee accuracy by director height band. Truth from projections.jsonl (scoring only).
    python c2_stage3/recog_dev/score_bench.py -> c2_stage3/recog_dev/BENCH_SUMMARY.csv, BENCH_BY_BAND.csv"""
import collections, csv, json, re, sys
from pathlib import Path
B = Path(__file__).resolve().parent / "bench"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "framework"))


def parse(c):
    m = re.search(r"\{.*\}", c or "", re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
    except Exception:
        return None
    n = lambda v: str(v or "").strip().lower().replace(" ", "_")
    if "role" in j:
        return dict(role=n(j.get("role")), signal=n(j.get("signal")), target=n(j.get("to_this_car")), facing=n(j.get("facing")))
    rl = n(j.get("person_role"))
    rl = {"traffic_police_officer": "police"}.get(rl, rl)
    return dict(role=rl, signal=n(j.get("gesture_meaning")), target=n(j.get("directed_at_this_car")), facing="")


def band(h):
    return "<50" if h < 50 else "50-80" if h < 80 else "80-120" if h < 120 else ">=120"


def lowp95(x):
    x = sorted(x)
    return x[int(0.95 * (len(x) - 1))] if x else None


GMAP = {"STOP": "stop", "PROCEED": "proceed", "LEFT": "left", "RIGHT": "right", "IDLE": "none"}
rows_sum, rows_band = [], []
for f in sorted(B.glob("bench_*.jsonl")):
    v = f.stem.split("_", 1)[1]
    R = [json.loads(l) for l in open(f, encoding="utf-8")]
    by = collections.defaultdict(list)
    for r in R:
        by[(r["episode"], r["i"], r["track"])].append(r)
    lat = [r["latency_s"] for r in R if r["status"] == "ok"]
    hedge = [min(x["latency_s"] for x in g if x["status"] == "ok") for g in by.values()
             if len(g) == 2 and any(x["status"] == "ok" for x in g)]
    fail = sum(r["status"] != "ok" for r in R)
    n429 = sum(r.get("http_status") == 429 for r in R)
    rows_sum.append(dict(variant=v, calls=len(R), failed=fail, http_429=n429, lat_median=sorted(lat)[len(lat) // 2],
                         lat_p95=lowp95(lat), hedged_median=sorted(hedge)[len(hedge) // 2], hedged_p95=lowp95(hedge),
                         mean_payload_kb=round(sum(r["payload_bytes"] for r in R) / len(R) / 1024, 1)))
    acc = collections.defaultdict(lambda: collections.Counter())
    for r in R:
        p = parse(r["content"]) if r["status"] == "ok" else None
        if p is None:
            continue
        auth = r["authority"] in ("police", "flagger")
        k = (band(r["h"]), r["gesture"], "auth" if auth else "civ", r["target"])
        c = acc[k]
        c["n"] += 1
        c["role_ok"] += (p["role"] in ("police", "flagger")) == auth
        c["role_unsure"] += p["role"] in ("unsure", "uncertain")
        c["sig_ok"] += p["signal"] == GMAP.get(r["gesture"], "?")
        c["sig_stop"] += p["signal"] == "stop"
        c["sig_proceed"] += p["signal"] == "proceed"
        c["sig_unsure"] += p["signal"] in ("unsure", "uncertain")
        c["tgt_yes"] += p["target"] == "yes"
        c["tgt_no"] += p["target"] == "no"
        c["facing_turned"] += p["facing"] in ("sideways", "away")
    for k, c in sorted(acc.items()):
        rows_band.append(dict(variant=v, band=k[0], gesture=k[1], authority=k[2], target=k[3], **c))
for name, rows in (("BENCH_SUMMARY.csv", rows_sum), ("BENCH_BY_BAND.csv", rows_band)):
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(B.parent / name, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
for r in rows_sum:
    print(r)
