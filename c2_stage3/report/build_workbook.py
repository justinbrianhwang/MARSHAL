"""Stage-3 results workbook (one sheet per result table; source path in the first row of each sheet).

    python c2_stage3/report/build_workbook.py   -> c2_stage3/report/C2_STAGE3_RESULTS.xlsx
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

WS = Path(__file__).resolve().parents[2]
S3 = WS / "c2_stage3"
SHEETS = [
    ("Main_episodes", "results/MAIN_EPISODES.csv", "every main episode: frozen + stage-3 metrics, validity"),
    ("Cell_summary", "results/CELL_SUMMARY.csv", "per block x system x scenario x condition (valid episodes)"),
    ("Paired_vs_A", "results/PAIRED_VS_A.csv", "M1/M3/M4 vs fresh M2 A, paired by system/scenario/seed"),
    ("Secondary_pairs", "results/SECONDARY_PAIRS.csv", "M5 within-block A vs E; M6 legacy vs corrected rendering"),
    ("Sign_tests", "results/SIGN_TESTS.csv", "exact sign tests; the prespecified row is the six M1-E vs M2-A pairs"),
    ("Pilot_decision", "results/PILOT_DECISION.csv", "positive-pilot expansion rule"),
    ("Replay_mechanisms", "results/REPLAY_COMPARISON.csv", "identical recognition stream replayed into C/D/E/F"),
    ("Invalid_attempts", "results/INVALID_ATTEMPTS.csv", "every excluded attempt with its outcomes (not in comparisons)"),
    ("Verification", "verify/VERIFY_CLAIMS.csv", "independent recomputation of every report number from raw logs"),
    ("Recognition_main", "results/RECOGNITION_MAIN.csv", "observation-level confusion by truth label and distance"),
    ("Latency_components", "latency/LATENCY_COMPONENTS.csv", "per-stage latency, stage-2 v5 vs stage-3 v6"),
    ("Latency_episodes", "latency/LATENCY_EPISODES.csv", "per-episode latency and time-base check"),
    ("FalseAccept_episodes", "forensics/FALSE_ACCEPT_EPISODES.csv", "stage-2 false acceptances, per episode"),
    ("FalseAccept_categories", "forensics/FALSE_ACCEPT_CATEGORIES.csv", "five-category attribution"),
    ("Stimulus_equivalence", "forensics/STIMULUS_EQUIVALENCE.csv", "gs_other_lane vs gs_stop rendered pixels"),
    ("Tracker_summary", "tracking_eval/TRACKER_SUMMARY.csv", "tracker v3 loss / exit / reacquisition"),
    ("Tracker_loss_confusion", "tracking_eval/LOSS_CONFUSION.csv", "OCCLUDED vs EXIT classification vs truth"),
    ("Bench_calls", "recog_dev/BENCH_SUMMARY.csv", "structured-call variants, development bench"),
    ("Bench_by_band", "recog_dev/BENCH_BY_BAND.csv", "development bench by officer pixel height"),
    ("Facing_dev", "recog_dev/FACING_DEV.csv", "orientation cue development"),
    ("Variability_pairs", "variability/PAIR_DIVERGENCE.csv", "stage-2 strict-verdict flips, paired divergence"),
    ("Nondeterminism", "variability/NONDETERMINISM_SOURCES.csv", "sources of run-to-run variation"),
    ("Regression_tests", "tests/TEST_RESULTS.csv", "regression / targeted test results"),
]


def num(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() and "." not in v else f
    except (TypeError, ValueError):
        return v


wb = Workbook()
ix = wb.active
ix.title = "README"
ix.append(["sheet", "content", "source file", "rows"])
for c in ix[1]:
    c.font = Font(bold=True)
for name, rel, desc in SHEETS:
    path = S3 / rel
    if not path.exists():
        ix.append([name, desc, "c2_stage3/" + rel, "not produced"])
        continue
    rows = list(csv.reader(open(path, encoding="utf-8")))
    ws = wb.create_sheet(name[:31])
    ws.append([f"source: c2_stage3/{rel}  |  {desc}"])
    ws["A1"].font = Font(italic=True)
    ws.append(rows[0])
    for c in ws[2]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0072B2")
        c.alignment = Alignment(wrap_text=True)
    for r in rows[1:]:
        ws.append([num(v) for v in r])
    ws.freeze_panes = "A3"
    for i, h in enumerate(rows[0], 1):
        width = min(40, max(8, len(h) + 2, *(len(str(r[i - 1])) + 1 for r in rows[1:60] if len(r) >= i)))
        ws.column_dimensions[get_column_letter(i)].width = width
    ix.append([name, desc, "c2_stage3/" + rel, len(rows) - 1])
for col, w in zip("ABCD", (26, 80, 50, 8)):
    ix.column_dimensions[col].width = w
out = S3 / "report" / "C2_STAGE3_RESULTS.xlsx"
wb.save(out)
print("workbook ->", out)
