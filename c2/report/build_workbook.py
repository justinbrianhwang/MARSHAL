"""Comparative workbook: one sheet per result table, plus a README sheet.

    <python with openpyxl> c2/report/build_workbook.py   -> c2/report/C2_EXPERIMENT_RESULTS.xlsx

Every sheet is a verbatim copy of a CSV produced by the analysis scripts (no numbers are typed in here).
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

C2 = Path(__file__).resolve().parents[1]
SHEETS = [
    ("README", None),
    ("E3_mechanism", C2 / "e3/results/E3_MECHANISM.csv"),
    ("E3_cells", C2 / "e3/results/E3_CELL_SUMMARY.csv"),
    ("E3_paired", C2 / "e3/results/E3_PAIRED.csv"),
    ("E3_episodes", C2 / "e3/results/E3_EPISODES.csv"),
    ("E1_DEV2_metrics", C2 / "e1_dev2/recognition/DEV-2_METRICS.csv"),
    ("E1_DEV2_by_height", C2 / "e1_dev2/recognition/DEV-2_BY_HEIGHT.csv"),
    ("E1_IDPILOT_metrics", C2 / "e1_dev2/recognition/ID-PILOT_METRICS.csv"),
    ("E1_tracking", C2 / "e1_dev2/tracking_eval/tracking_episode_metrics.csv"),
    ("E1_capture_validity", C2 / "e1_dev2/CAPTURE_VALIDITY.csv"),
    ("E2_round2_cells", C2 / "e2_round2/results/round2_cells.csv"),
    ("E2_round2_S13", C2 / "e2_round2/results/s13_regression.csv"),
    ("E2_dev2_cells", C2 / "e2_round2/results_dev2/cells.csv"),
    ("E2_dev2_S13", C2 / "e2_round2/results_dev2/s13.csv"),
    ("E2_dev2_period_check", C2 / "e2_round2/results_dev2/period_check.csv"),
    ("E2_dev2_obs_shift", C2 / "e2_round2/results_dev2/observation_shift.csv"),
    ("Render_legibility", C2 / "rendering/out/LEGIBILITY_SUMMARY.csv"),
    ("Render_temporal", C2 / "rendering/out/TEMPORAL_SUMMARY.csv"),
]
README = [
    ["Contribution-2 experiment workbook (development results; not a validation)"],
    ["Every sheet is copied verbatim from the CSV named in column B; regenerate with c2/report/build_workbook.py."],
    ["Conditions B, C, D and CD in E3 use a PRIVILEGED controlled directive (simulator director state through the "
     "frozen round-1 state manager). Condition A is the unmodified model."],
    [],
    ["sheet", "source CSV"],
]
wb = Workbook()
ws0 = wb.active
ws0.title = "README"
for name, path in SHEETS[1:]:
    README.append([name, str(path.relative_to(C2)) if path.exists() else f"{path.relative_to(C2)} (not produced)"])
for r in README:
    ws0.append(r)
ws0["A1"].font = Font(bold=True, size=12)
ws0.column_dimensions["A"].width = 24
ws0.column_dimensions["B"].width = 70
for name, path in SHEETS[1:]:
    if not path.exists():
        continue
    ws = wb.create_sheet(name[:31])
    rows = list(csv.reader(open(path, encoding="utf-8")))
    for r in rows:
        out = []
        for v in r:
            try:
                out.append(float(v) if v not in ("",) and not v.isalpha() and "/" not in v else v)
            except ValueError:
                out.append(v)
        ws.append(out)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDDDDD")
    ws.freeze_panes = "A2"
    for i, col in enumerate(zip(*rows) if rows else [], 1):
        ws.column_dimensions[get_column_letter(i)].width = min(40, max(8, max(len(str(x)) for x in col) + 1))
wb.properties.creator = "MARSHAL C2"
out = Path(__file__).resolve().parent / "C2_EXPERIMENT_RESULTS.xlsx"
wb.save(out)
print("written", out, "sheets:", wb.sheetnames)
