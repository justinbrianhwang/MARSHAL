"""Stage-4 results workbook (one sheet per result table; source path in the first row of each sheet).

    python c2_stage4/report/build_workbook_s4.py   -> c2_stage4/report/C2_STAGE4_RESULTS.xlsx
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

WS = Path(__file__).resolve().parents[2]
S3 = WS / "c2_stage4"
SHEETS = [
    ("Stage_comparison", "replication/STAGE_COMPARISON.csv", "Section 12: Stage-3 reference vs replication arms (matched S3 column)"),
    ("Rep_stats", "replication/REP_STATS.csv", "pre-specified paired statistics (H1 + secondary)"),
    ("Rep_pairs", "replication/REP_PAIRS.csv", "every replication pair (system, scenario, seed)"),
    ("Rep_episodes", "replication/REP_EPISODES.csv", "every valid replication episode, continuous measures"),
    ("Eval_frozen", "replication/EVAL_FROZEN.csv", "frozen evaluators: strict v2, area grade, mref + Section-11 measures"),
    ("Eval_counts", "replication/EVAL_FROZEN_COUNTS.csv", "evaluator outcome counts per arm and scenario"),
    ("Recog_bands", "replication/RECOG_BANDS.csv", "STOP/PROCEED by pixel and distance band, rendered-arm truth"),
    ("Recog_episodes", "replication/RECOG_EPISODES.csv", "earliest / stable correct STOP per episode"),
    ("Recog_stage3_def", "replication/RECOG_S3DEF.csv", "recognition with the frozen Stage-3 definition"),
    ("Rep_latency", "replication/REP_LATENCY.csv", "reaction-time chain per replication episode"),
    ("R9_mechanisms", "replication/R9_EPISODES.csv", "Section 9: identical replayed streams into C / D / E"),
    ("R9_selector", "replication/R9_SELECTOR_CHECK.csv", "selector E vs Reactive Control, per-tick check"),
    ("Assoc_summary", "assoc/ASSOC_SUMMARY.csv", "target association: incorrect acceptance, precaution, per arm"),
    ("Assoc_episodes", "assoc/ASSOC_EPISODES.csv", "target association per episode"),
    ("Standoff_stops", "feasibility/STANDOFF_STOPS.csv", "STANDOFF sensitivity, every past-boundary STOP"),
    ("Standoff_slow", "feasibility/STANDOFF_SENS.csv", "STANDOFF sensitivity, precaution SLOW ticks"),
    ("Latency_pilots", "latency/REACTION_CHAIN_pilot34.csv", "reaction-time chain, pilots 3-4"),
    ("Pilot_summary", "pilots/PILOT_SUMMARY.csv", "development pilots 1-4, per episode"),
    ("Pilot_compare", "pilots/p4_scratch/P4_COMPARE.csv", "pilots 2-4 transition metrics"),
    ("Mgr_audit", "pilots/p4_scratch/MGR_AUDIT.csv", "F5 attribution from manager records (pilot 4)"),
    ("F5_replay", "pilots/p3_scratch/F5_REPLAY.csv", "F5 offline replay on 144 logged streams"),
    ("Persistence_stage4", "persistence/stage4/STREAM_EVAL_SUMMARY.csv", "persistence on Stage-4 recognition streams"),
    ("Recog_dev_compare", "recog/RECOG_COMPARISON.csv", "development recognition candidates by band"),
    ("Erratum_grades", "erratum/GRADE_CONSISTENCY.csv", "Stage-3 erratum: outcome families per episode"),
    ("Provenance", "provenance/PROVENANCE.csv", "Stage-3 input-provenance audit"),
    ("Verification", "verify/VERIFY_S4.csv", "independent recomputation of report numbers (see verify/RESOLUTION.md)"),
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
        ix.append([name, desc, "c2_stage4/" + rel, "not produced"])
        continue
    rows = list(csv.reader(open(path, encoding="utf-8")))
    ws = wb.create_sheet(name[:31])
    ws.append([f"source: c2_stage4/{rel}  |  {desc}"])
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
    ix.append([name, desc, "c2_stage4/" + rel, len(rows) - 1])
for col, w in zip("ABCD", (26, 80, 50, 8)):
    ix.column_dimensions[col].width = w
out = S3 / "report" / "C2_STAGE4_RESULTS.xlsx"
wb.save(out)
print("workbook ->", out)
