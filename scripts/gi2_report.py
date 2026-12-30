"""Second-round report: the first-round builders (scripts/gi_report.py, unchanged) pointed at the second-round folder.

    python scripts/gi2_report.py pdf     documents and figures -> consolidated PDF
    python scripts/gi2_report.py xlsx    every CSV under data/ -> MARSHAL_Gesture_Intervention_v2.xlsx
"""
import glob, os, sys
sys.path.insert(0, "scripts")
import gi_report as G

G.R = "reports/gesture_intervention_v2"

def pdf():
    sys.argv = [sys.argv[0], G.R, "tmp/_gi2/_pdf"]
    import scenegen_report_pdf as P
    g = glob.glob
    P.glob.glob = lambda p: g(p.replace("[01][0-9]_", "[0-2][0-9]_"))
    try:
        P.main()
    finally:
        P.glob.glob = g

def xlsx():
    G.xlsx()
    os.replace(os.path.join(G.R, "MARSHAL_Gesture_Intervention_v1.xlsx"), os.path.join(G.R, "MARSHAL_Gesture_Intervention_v2.xlsx"))

if __name__ == "__main__":
    {"pdf": pdf, "xlsx": xlsx}[sys.argv[1]]()
