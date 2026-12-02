"""Build E1_METHOD_COMPARISON.xlsx from the result CSVs (values only; every sheet cites its source CSV).

    python e1/build_workbook.py
"""
import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

HERE = Path(__file__).resolve().parents[1]
RES = HERE / "results"
METHODS = [
    ("B0", "original controller prompt (includes simulator traffic-light text; privileged), 512 px", "1", "run"),
    ("B0maj", "B0 majority over seeds 0-2", "3", "derived"),
    ("S1", "structured authority / arm pose / meaning / target / confidence schema, 1280 px", "1", "run"),
    ("S2", "S1 schema on three frames 0.5 s apart", "1 (3 images)", "run"),
    ("S2maj", "S2 majority over seeds 0-2", "3", "derived"),
    ("S3", "same VLM localises the person, then S1 schema on full 512 px + 768 px crop", "2 (1 if no person)", "run"),
    ("S3maj", "S3 majority over seeds 0-2", "up to 6", "derived"),
    ("S4", "majority of 5 S1 samples (repeated sampling)", "5", "derived"),
    ("S4c", "S1 with >= 4 of 5 agreement, else abstain (decision consistency)", "5", "derived"),
    ("S5", "S1 seed 0 with abstention below confidence 0.9 (explicit uncertainty)", "1", "derived"),
    ("S7", "pose-based recognition", "-", "BLOCKED: no pose/keypoint weights locally; download not authorised"),
    ("S8", "local COCO RetinaNet person detector (cached weights) -> crop -> S1 schema", "1 (0 if no detection)", "run"),
    ("S8maj", "S8 majority over seeds 0-2", "up to 3", "derived"),
    ("S9", "detector crop + four temporal crops 0.3 s apart (developed on DEV)", "1 (0 if no detection)", "run"),
    ("S9maj", "S9 majority over seeds 0-2", "up to 3", "derived"),
]
SHEETS = [("DEV_metrics", "DEV_metrics.csv"), ("H1_metrics", "H1_metrics.csv"), ("H1_episode", "H1_episode.csv"),
          ("H1_confusion", "H1_confusion.csv"), ("DEV_confusion", "DEV_confusion.csv"), ("H1_by_height", "H1_by_height.csv"),
          ("H1_temporal", "H1_temporal.csv"), ("H1_empirical_replay", "H1_empirical_replay.csv"),
          ("DEV_episode", "DEV_episode.csv")]

def _num(x):
    try:
        return float(x)
    except ValueError:
        return x


wb = Workbook()
ws = wb.active
ws.title = "README"
for row in [["E1 recognition method comparison (stored frames; within-scene screening; not a final validation)"],
            ["Every sheet is a copy of the CSV named in its first row, produced by e1/score_e1.py, e1/analysis_e1.py "
             "or e1/empirical_stream_replay.py."],
            ["Unit: one observation per frame (seed 0, or the aggregate for derived arms). Frames within an episode are "
             "correlated; episode-level results are in *_episode."],
            ["DEV = 3 episodes / 24 frames (development). H1 = 14 episodes / 112 frames, same scene and officer as DEV."]]:
    ws.append(row)
ws["A1"].font = Font(bold=True)
m = wb.create_sheet("Methods")
m.append(["arm", "description", "VLM calls per decision", "status"])
for r in METHODS:
    m.append(list(r))
for name, src in SHEETS:
    p = RES / src
    if not p.exists():
        continue
    s = wb.create_sheet(name)
    s.append([f"source: results/{src}"])
    rows = list(csv.reader(open(p, encoding="utf-8")))
    for i, r in enumerate(rows):
        s.append([_num(x) for x in r])
        if i == 0:
            for c in s[s.max_row]:
                c.font = Font(bold=True)
                c.fill = PatternFill("solid", fgColor="DDEBF7")
    s.freeze_panes = "A3"
    for j in range(1, len(rows[0]) + 1):
        s.column_dimensions[get_column_letter(j)].width = 14
for s in (m,):
    for j, w in enumerate((8, 90, 22, 60), 1):
        s.column_dimensions[get_column_letter(j)].width = w
wb.save(HERE / "E1_METHOD_COMPARISON.xlsx")
print("sheets:", wb.sheetnames)
