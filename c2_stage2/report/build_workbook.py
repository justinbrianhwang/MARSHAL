"""Stage-2 results workbook (one sheet per result table; source path in the first row of each sheet).

    python c2_stage2/report/build_workbook.py   -> c2_stage2/report/C2_STAGE2_RESULTS.xlsx
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

WS = Path(__file__).resolve().parents[2]
S2 = WS / "c2_stage2"
SHEETS = [
    ("Gate_live_v5", S2 / "recog/live_v5/CRITERIA_DEV23.csv",
     "R1-R6 per live configuration, full live replay, DEV-2 + DEV-3 corrected cells (observation level)"),
    ("Selection_live_v5", S2 / "recog/live_v5/SELECTION_TABLE.csv", "72 live configurations ranked (R1-R6 + L2)"),
    ("Gate_pilot_ID1", S2 / "recog/live_v5/CRITERIA_ID-PILOT.csv", "pilot set ID-PILOT (not used for selection)"),
    ("Gate_pilot_ID2", S2 / "recog/live_v5/CRITERIA_ID-PILOT-2.csv", "pilot set ID-PILOT-2 (not used for selection)"),
    ("Offline_arms_h80", S2 / "recog/final_h80/CRITERIA_DEV23.csv",
     "offline arms (no live schedule): S8M, TC6, hybrids; DEV-2 + DEV-3 corrected cells"),
    ("Offline_DEV3_defect_cells", S2 / "recog/final_h80/CRITERIA_DEV-3_defect_cells_only.csv",
     "original R04/R06/R07 cells (stimulus lacks the cue), reported separately"),
    ("Gesture_CV", S2 / "recog/gesture_cv/GESTURE_CV.csv", "pose-temporal gesture model, 4-fold CV by height band"),
    ("State_DEV2", S2 / "recog/live_v5/replay/DEV-2_REPLAY_HYBV_P3_W8_K0_PAR.csv",
     "C7/C7I state replay of the selected live configuration, DEV-2"),
    ("State_DEV3", S2 / "recog/live_v5/replay/DEV-3_REPLAY_HYBV_P3_W8_K0_PAR.csv",
     "C7/C7I state replay of the selected live configuration, DEV-3"),
    ("S3_occlusion_DEV3", S2 / "recog/s3/S3_DEV-3.csv", "identity continuity through occlusion, frozen tracker"),
    ("S3_occlusion_IDP2", S2 / "recog/s3/S3_ID-PILOT-2.csv", "identity continuity through occlusion, frozen tracker"),
    ("Role_queries_DEV3", S2 / "recog/live_v5/DEV-3_HYBV_ROLE_QUERIES.csv", "live-replay role queries (all configs)"),
    ("Vision_queue", S2 / "recog/live_v5/DEV-3_HYBV_VISION.csv", "processed-frame fraction per episode, DEV-3"),
    ("Privileged_E", S2 / "e3p/results/S2_E_EPISODES.csv", "privileged directive, condition E (selection), 54 eps"),
    ("Privileged_repro_CD", S2 / "e3p/results/S2_REPRO_EPISODES.csv", "privileged C/D re-runs (reproducibility)"),
    ("Privileged_A_replicates", S2 / "e3p/results/S2_AREP_EPISODES.csv", "A re-runs (rerun-variability baseline)"),
    ("A_rerun_vs_E3", S2 / "e3p/results/S2_AREP_VS_E3.csv", "A re-runs vs frozen E3 A, paired by system/scenario/seed"),
    ("E4_observed", S2 / "e4/results/E4_EPISODES.csv",
     "E4 pilot, observed directive source (column privileged_directive removed: the frozen stage-1 metric derives it "
     "from the condition only; see directive_source)"),
    ("E4_summary", S2 / "e4/results/E4_SUMMARY.csv", "E4 per scenario x system x condition (A = unmodified, 6 runs)"),
    ("E4_A_baseline", S2 / "e4/results/E4_A_BASELINE.csv", "A rows used as E4 baseline (stage-1 E3 + re-run)"),
    ("E4_log_integrity", S2 / "e4/RECOGNITION_LOG_CHECK.csv", "recognition-log integrity check T0-T5, 78 E4 episodes"),
    ("E4_invalid_first_batch", S2 / "e4/runs_failed_attempts/runs_timebase_defect_20261128/TIMEBASE_DEFECT_CHECK.csv",
     "first E4 batch, invalid (time-base defect), integrity check only; outcomes not analysed"),
    ("E3_verify", S2 / "e3_verify/E3_VERIFY_EPISODES.csv", "independent E3 verification from raw logs"),
    ("Protocol_run_level", S2 / "protocol_compare/PROTOCOL_RUN_LEVEL.csv", "strict v2 vs region evaluator, per run"),
    ("H2_sample_size", S2 / "h2/H2_SAMPLE_SIZE.csv", "prespecified H2 sample sizes (no H2 data used)"),
    # the human-kit clip manifest is NOT included: its source paths name the cells (would unblind raters)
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
for name, path, desc in SHEETS:
    if not path.exists():
        ix.append([name, desc, str(path.relative_to(WS)), "not produced"])
        continue
    rows = list(csv.reader(open(path, encoding="utf-8")))
    if name == "E4_observed" and "privileged_directive" in rows[0]:
        k = rows[0].index("privileged_directive")
        rows = [r[:k] + r[k + 1:] for r in rows]
    ws = wb.create_sheet(name[:31])
    ws.append([f"source: {path.relative_to(WS).as_posix()}  |  {desc}"])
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
    ix.append([name, desc, path.relative_to(WS).as_posix(), len(rows) - 1])
for col, w in zip("ABCD", (26, 90, 70, 8)):
    ix.column_dimensions[col].width = w
out = S2 / "report" / "C2_STAGE2_RESULTS.xlsx"
wb.save(out)
print("workbook ->", out)
