"""Collect the scenario-generation CSV outputs into one Excel workbook (one sheet per table).

    python scripts/scenegen_workbook.py [data_dir] [out.xlsx]
"""
import csv
import json
import os
import sys

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

HERE = os.path.dirname(os.path.abspath(__file__))
D = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "reports", "scenario_generation", "data")
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(D, "..", "MARSHAL_Scenario_Generation_Results.xlsx")

SHEETS = [  # (sheet, csv path relative to the data dir)
    ("Funnel_seed0", "seed_0/tables/funnel.csv"),
    ("Funnel_seed1", "seed_1/tables/funnel.csv"),
    ("Funnel_seed2", "seed_2/tables/funnel.csv"),
    ("Funnel_layoutx", "seed_0_layoutx/tables/funnel.csv"),
    ("Status_by_cell", "seed_0/tables/status_by_cell.csv"),
    ("Reasons_by_cell", "seed_0/tables/reason_labels_by_cell.csv"),
    ("Coverage_motif_set", "seed_0/tables/coverage_cell_motif_set.csv"),
    ("Coverage_DSC", "seed_0/tables/coverage_cell_DSC.csv"),
    ("Coverage_axis_level", "seed_0/tables/coverage_cell_axis_level.csv"),
    ("Duplicates", "seed_0/tables/duplicates.csv"),
    ("Signature_multiplicity", "seed_0/tables/semantic_signature_multiplicity.csv"),
    ("Legacy_mapping", "seed_0/tables/legacy_mapping.csv"),
    ("Accepted_seed0", "seed_0/accepted.csv"),
    ("Rejected_seed0", "seed_0/rejected.csv"),
    ("Executor_dryrun", "seed_0/executor_dryrun.csv"),
    ("Stage4_sample_first_pass", "stage4/sample.csv"),
    ("Stage4_sample_postfix", "stage4/sample_postfix.csv"),
    ("Stage4_episodes", "stage4/eval.csv"),
    ("Stage4_episodes_first_pass", "stage4/eval_first_pass.csv"),
    ("Stage4_oracle_failures_1st", "stage4/oracle_failures.csv"),
    ("Stage4_oracle_nonG3_postfix", "stage4/oracle_nonG3_postfix.csv"),
    ("Stage4_render_check", "stage4/render_check.csv"),
    ("Stage4_render_check_1st", "stage4/render_check_first_pass.csv"),
    ("Stage4_weather_check", "stage4/weather_check.csv"),
    ("Scalability", "stage5/scalability.csv"),
    ("Scalability_per_system", "stage5/per_system.csv"),
]


if os.path.exists(os.path.join(D, "workbook_sheets.json")):     # a report's own sheet list overrides the v1 list
    SHEETS = [tuple(x) for x in json.load(open(os.path.join(D, "workbook_sheets.json"), encoding="utf-8"))]


def add(wb, name, path):
    ws = wb.create_sheet(name[:31])
    with open(path, newline="", encoding="utf-8") as fh:
        for i, row in enumerate(csv.reader(fh)):
            ws.append([_num(v) for v in row])
            if i == 0:
                for c in ws[1]:
                    c.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for k, col in enumerate(ws.iter_cols(max_row=min(ws.max_row, 200)), 1):
        ws.column_dimensions[get_column_letter(k)].width = min(60, max(8, *(len(str(c.value or "")) for c in col)) + 1)


def _num(v):
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


wb = Workbook()
ws = wb.active
ws.title = "README"
ws.append(["MARSHAL scenario generation: result tables"])
ws["A1"].font = Font(bold=True, size=13)
ws.append(["Source", os.path.basename(os.path.dirname(os.path.abspath(D))) + "/data (each sheet is one CSV; numbers are stored as Excel numbers, about "
                     "15 significant digits, so the CSV files are authoritative for full precision)"])
nums = os.path.join(D, "doc_numbers.json")
if os.path.exists(nums):
    ws.append(["Counts"] + [""])
    for k, v in json.load(open(nums, encoding="utf-8")).items():
        if "funnel" in v:
            ws.append([k] + [f"{s}: {n}" for s, n in v["funnel"].items()])
ws.append([])
ws.append(["Sheet", "CSV"])
for name, rel in SHEETS:
    p = os.path.join(D, rel)
    if os.path.exists(p):
        add(wb, name, p)
        ws.append([name, rel])
ws.column_dimensions["A"].width = 26
ws.column_dimensions["B"].width = 60
wb.save(OUT)
print("wrote", os.path.abspath(OUT))
