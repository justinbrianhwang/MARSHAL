"""Consolidated PDF and Excel workbook of reports/gesture_intervention.

    python scripts/gi_report.py pdf        documents 00-23 and their figures -> MARSHAL_Gesture_Intervention_v1.pdf
    python scripts/gi_report.py xlsx       every CSV under data/ -> MARSHAL_Gesture_Intervention_v1.xlsx (one sheet per file)
"""
import csv, glob, os, sys

R = "reports/gesture_intervention"

def pdf():
    sys.argv = [sys.argv[0], R, "tmp/_gi/_pdf"]
    sys.path.insert(0, "scripts")
    import scenegen_report_pdf as P          # the existing builder; only its document pattern is widened
    g = glob.glob
    P.glob.glob = lambda p: g(p.replace("[01][0-9]_", "[0-2][0-9]_"))
    try:
        P.main()
    finally:
        P.glob.glob = g

def xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Font
    num = lambda v: float(v) if v.replace(".", "", 1).replace("-", "", 1).isdigit() and len(v) < 16 else v
    wb = Workbook(); idx = wb.active; idx.title = "README"
    idx.append(["MARSHAL gesture intervention: result tables"]); idx["A1"].font = Font(bold=True, size=13)
    idx.append(["Each sheet is one CSV file under data/. The CSV files are authoritative."]); idx.append([]); idx.append(["Sheet", "CSV", "Rows"])
    used = set()
    for p in sorted(glob.glob(os.path.join(R, "data", "**", "*.csv"), recursive=True)):
        rel = os.path.relpath(p, os.path.join(R, "data")).replace("\\", "/")
        name = rel[:-4].replace("/", "_")[-31:]
        while name in used:
            name = "x" + name[1:]            # ponytail: crude de-duplication of truncated sheet names
        used.add(name)
        ws = wb.create_sheet(name); n = 0
        for n, row in enumerate(csv.reader(open(p, newline="", encoding="utf-8"))):
            ws.append([num(v) for v in row])
        for c in ws[1]:
            c.font = Font(bold=True)
        ws.freeze_panes = "A2"; idx.append([name, rel, n])
    idx.column_dimensions["A"].width = 34; idx.column_dimensions["B"].width = 70
    out = os.path.join(R, "MARSHAL_Gesture_Intervention_v1.xlsx"); wb.save(out); print("wrote", out, len(used), "sheets")

if __name__ == "__main__":
    {"pdf": pdf, "xlsx": xlsx}[sys.argv[1]]()
