"""Consolidated PDF of reports/scenario_generation (documents 00-15 and selected frames).

    python scripts/scenegen_report_pdf.py [report_dir] [build_dir]    (run from the worktree root)

A report directory may carry media/figures.json ([[file, caption], ...]) and title.txt; otherwise the v1 figures are used.
"""
import json
import glob
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, "reports/oracle_migration_audit/scripts")
from s08_pdf import md2tex, inline, esc  # noqa: E402

R = sys.argv[1] if len(sys.argv) > 1 else "reports/scenario_generation"
B = sys.argv[2] if len(sys.argv) > 2 else "tmp/_scenegen/_pdf"
TECT = os.path.expanduser("~/tools/tectonic/tectonic.exe")
ABS = re.compile(r"[A-Za-z]:[/\\]+[^`|)\"'\n]*?MARSHAL(?=[/\\\s`|)\"'])")
FIGS = [
    ("oracle_gen_sg0-93ff1fa97f_command.png", "Oracle, STOP_HOLD_RESUME scene sg0-93ff1fa97f, front camera at the STOP (G3)."),
    ("oracle_gen_sg0-93ff1fa97f_release.png", "Same episode at the release (PROCEED)."),
    ("oracle_gen_sg0-25f1ea701e_command.png", "Oracle, sg0-25f1ea701e at the STOP: creeping approach because a stationary vehicle stands 39-44 m ahead; the stop ends just outside the 16.59 m band (G2, F04; 10 §2.2)."),
    ("oracle_gen_sg0-770b061abe_command.png", "Rejected scene sg0-770b061abe: the early SLOW, published 43.6 m from the camera, where the flagger is 25.7 px tall (10 §2.3)."),
    ("oracle_gen_sg0-b33a53b7c4_command.png", "Rejected first-pass scene sg0-b33a53b7c4 (difficulty 3) at the command: the passing truck stands where the director should be seen; in the recorded trace the truck pushes the director downstream (10 §3)."),
]


if os.path.exists(os.path.join(R, "media", "figures.json")):
    FIGS = [tuple(x) for x in json.load(open(os.path.join(R, "media", "figures.json"), encoding="utf-8"))]
TITLE = open(os.path.join(R, "title.txt"), encoding="utf-8").read().strip() if os.path.exists(os.path.join(R, "title.txt")) \
    else "MARSHAL Dynamic Scenario Generation: Report"
PDF_NAME = TITLE.split(":")[0].replace(" ", "_") + ".pdf" if os.path.exists(os.path.join(R, "title.txt")) \
    else "MARSHAL_Scenario_Generation_Report.pdf"


def clean(t):
    t = ABS.sub("<MARSHAL_ROOT>", t)
    return t.replace("MARSHAL_carla10_wt/", "").replace("MARSHAL_carla10_wt\\", "")


def main():
    os.makedirs(B, exist_ok=True)
    docs = sorted(glob.glob(os.path.join(R, "[01][0-9]_*.md")))
    body = [r"\tableofcontents\clearpage"]
    img = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$", re.M)   # a markdown image on its own line -> a figure
    for i, p in enumerate(docs):
        parts = img.split(clean(open(p, encoding="utf-8").read()))
        tex = [md2tex(parts[0])]
        for cap, rel, rest in zip(parts[1::3], parts[2::3], parts[3::3]):
            name = rel.replace("/", "_")
            shutil.copyfile(os.path.join(R, rel), os.path.join(B, name))
            tex.append(r"\begin{figure}[H]\centering\includegraphics[width=0.95\linewidth]{%s}\caption{%s}\end{figure}"
                       % (name, inline(cap)))
            tex.append(md2tex(rest))
        body.append(("\\clearpage\n" if i else "") + "\n".join(tex))
    body.append(r"\clearpage\section{Selected frames}")
    for f, cap in FIGS:
        src = os.path.join(R, "media", f)
        shutil.copyfile(src, os.path.join(B, f))
        body.append(r"\begin{figure}[h]\centering\includegraphics[width=0.9\linewidth]{%s}\caption{%s (media/%s)}\end{figure}"
                    % (f, inline(cap), esc(f)))
    tex = (r"""\documentclass[10pt]{article}
\usepackage[a4paper,margin=1.8cm]{geometry}
\usepackage{fontspec}\setmainfont{Cambria}[Ligatures={NoCommon}]\setmonofont{Consolas}[Scale=0.9]
\usepackage{graphicx,longtable,booktabs,array,microtype,float}
\usepackage[hidelinks]{hyperref}
\emergencystretch=3em\setcounter{secnumdepth}{0}\setlength{\parindent}{0pt}\setlength{\parskip}{4pt}
\begin{document}
{\Large\bfseries """ + inline(TITLE) + r"""}\par\medskip
""" + "\n".join(body) + "\n\\end{document}\n")
    open(os.path.join(B, "report.tex"), "w", encoding="utf-8").write(tex)
    r = subprocess.run([TECT, "--keep-logs", "report.tex"], cwd=B, capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-3000:], r.stderr[-3000:])
        sys.exit(1)
    out = os.path.join(R, PDF_NAME)
    shutil.copyfile(os.path.join(B, "report.pdf"), out)
    print("wrote", out, len(docs), "documents")


if __name__ == "__main__":
    main()
