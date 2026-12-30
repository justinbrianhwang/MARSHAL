"""Build MARSHAL_Oracle_Migration_Audit.pdf from the markdown reports and the figures.
Minimal markdown -> LaTeX (headings, paragraphs, lists, pipe tables, code blocks, `code`, **bold**), compiled with tectonic.
Usage: python s08_pdf.py <path-to-tectonic>"""
import os
import re
import subprocess
import sys

AUDIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(AUDIT, "_pdf_build")
REPORTS = ["00_executive_summary.md", "01_episode_inventory.md", "02_failure_analysis.md", "03_detour_investigation.md",
           "04_region_generator_audit.md", "05_evaluator_correctness.md", "06_oracle_controller_audit.md",
           "07_cross_version_analysis.md", "08_scenario_generator_recommendations.md", "09_recommended_fixes.md",
           "10_multi_seed.md", "README.md"]
FIGS = [("fig1_cross_version_oracle_grades", "Cross-version oracle grades, 24 scenarios, seed 0, with region-validity status."),
        ("fig2_grade_transition_matrix", "Grade transition matrices: CARLA 0.9.16 run A to CARLA 1.0, and run A to run B."),
        ("fig3_bev_v10_dual_authority_handoff", "Bird's-eye view, dual_authority_handoff, CARLA 1.0."),
        ("fig3_bev_v10_fake_vest_director", "Bird's-eye view, fake_vest_director, CARLA 1.0."),
        ("fig3_bev_v10_two_civilians_disagree", "Bird's-eye view, two_civilians_disagree, CARLA 1.0."),
        ("fig3_bev_v10_civilian_warning_accident", "Bird's-eye view, civilian_warning_accident, CARLA 1.0."),
        ("fig3_bev_v10_crash_detour", "Bird's-eye view, crash_detour, CARLA 1.0."),
        ("fig3_bev_v10_barricade_self_detour", "Bird's-eye view, barricade_self_detour, CARLA 1.0."),
        ("fig3_bev_v0916A_crash_detour", "Bird's-eye view, crash_detour, CARLA 0.9.16 run A."),
        ("fig4_detour_compare_crash_detour", "crash_detour in the route frame, CARLA 0.9.16 run A vs CARLA 1.0, with the kinematic reference."),
        ("fig4_detour_compare_barricade_self_detour", "barricade_self_detour in the route frame, both versions, with the kinematic reference."),
        ("fig5_temporal_dual_authority_handoff", "Temporal behaviour, dual_authority_handoff."),
        ("fig5_temporal_fake_vest_director", "Temporal behaviour, fake_vest_director."),
        ("fig5_temporal_civilian_warning_accident", "Temporal behaviour, civilian_warning_accident."),
        ("fig5_temporal_crash_detour", "Temporal behaviour, crash_detour."),
        ("fig5_temporal_barricade_self_detour", "Temporal behaviour, barricade_self_detour."),
        ("fig6_failure_cause_summary", "Root-cause classification of the investigated episodes.")]

SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
           "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", "<": r"\textless{}", ">": r"\textgreater{}"}


def esc(s):
    return "".join(SPECIAL.get(c, c) for c in s)


def inline(s):
    out, parts = [], re.split(r"(`[^`]*`)", s)
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            t = esc(p[1:-1]).replace(r"\_", r"\_\allowbreak{}").replace("/", r"/\allowbreak{}").replace(".", r".\allowbreak{}")
            out.append(r"\texttt{" + t + "}")
        else:
            t = esc(p)
            t = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", t)
            t = t.replace(r"-\textgreater{}", r"$\rightarrow$").replace(r"\textgreater{}=", r"$\geq$").replace(r"\textless{}=", r"$\leq$")
            t = t.replace("+/-", r"$\pm$").replace("^2", r"\textsuperscript{2}")
            out.append(t)
    return "".join(out)


def table(lines):
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in lines]
    head, body = rows[0], [r for r in rows[2:]]
    n = len(head)
    lens = [max(len(r[i]) if i < len(r) else 0 for r in rows) for i in range(n)]
    tok = [max((len(t) for r in rows if i < len(r) for t in r[i].split()), default=4) for i in range(n)]
    w = [max(min(max(l, 4), 60), tok[i] + 1) for i, l in enumerate(lens)]
    tot = sum(w)
    cols = "".join(r">{\raggedright\arraybackslash}p{%.3f\linewidth}" % (0.97 * x / tot - 0.012) for x in w)
    o = [r"{\scriptsize\setlength{\tabcolsep}{3pt}", r"\begin{longtable}{" + cols + "}", r"\toprule",
         " & ".join(r"\textbf{" + inline(h) + "}" for h in head) + r" \\", r"\midrule", r"\endhead"]
    for r in body:
        r = (r + [""] * n)[:n]
        o.append(" & ".join(inline(c) for c in r) + r" \\")
    o += [r"\bottomrule", r"\end{longtable}}"]
    return "\n".join(o)


def md2tex(text):
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            j = i + 1
            while not lines[j].startswith("```"):
                j += 1
            out.append(r"{\scriptsize\begin{verbatim}" + "\n" + "\n".join(lines[i + 1:j]) + "\n" + r"\end{verbatim}}")
            i = j + 1
        elif l.lstrip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            out.append(table(lines[i:j]))
            i = j
        elif l.startswith("#"):
            lvl, t = len(l) - len(l.lstrip("#")), l.lstrip("#").strip()
            cmd = {1: "section", 2: "subsection", 3: "subsubsection"}.get(lvl, "paragraph")
            out.append("\\%s{%s}" % (cmd, inline(t)))
            i += 1
        elif re.match(r"^(-|\d+\.)\s", l):
            j, items = i, []   # items: [text, [sub-bullets]]
            kind = "enumerate" if re.match(r"^\d+\.", l) else "itemize"
            while j < len(lines) and lines[j].strip() and not lines[j].lstrip().startswith("|") and (
                    re.match(r"^(-|\d+\.)\s", lines[j]) or lines[j].startswith(" ")):
                x = lines[j]
                if re.match(r"^(-|\d+\.)\s", x):
                    items.append([re.sub(r"^(-|\d+\.)\s", "", x), []])
                elif re.match(r"^\s+-\s", x):
                    items[-1][1].append(re.sub(r"^\s+-\s", "", x))
                elif items[-1][1]:
                    items[-1][1][-1] += " " + x.strip()
                else:
                    items[-1][0] += " " + x.strip()
                j += 1
            def item(t, sub):
                r = r"\item " + inline(t)
                if sub:
                    r += "\n\\begin{itemize}\n" + "\n".join(r"\item " + inline(u) for u in sub) + "\n\\end{itemize}"
                return r
            start = int(re.match(r"^(\d+)\.", l).group(1)) - 1 if kind == "enumerate" else 0
            setc = "\\setcounter{enumi}{%d}\n" % start if start else ""
            out.append("\\begin{%s}\n" % kind + setc + "\n".join(item(t, sub) for t, sub in items) + "\n\\end{%s}" % kind)
            i = j
        elif l.strip():
            j = i
            while j < len(lines) and lines[j].strip() and not re.match(r"^(#|\s*\||```|(-|\d+\.)\s)", lines[j]):
                j += 1
            out.append(inline(" ".join(x.strip() for x in lines[i:j])) + "\n")
            i = j
        else:
            i += 1
    return "\n".join(out)


def main(tectonic):
    os.makedirs(BUILD, exist_ok=True)
    body = []
    for fn in REPORTS:
        p = os.path.join(AUDIT, fn)
        if os.path.exists(p):
            body.append(r"\clearpage" + "\n" + md2tex(open(p, encoding="utf-8").read()))
    body.append(r"\clearpage\section{Figures}")
    for f, cap in FIGS:
        png = "../figures/" + f + ".png"
        if os.path.exists(os.path.join(AUDIT, "figures", f + ".png")):
            body.append(r"\begin{figure}[p]\centering\includegraphics[width=\linewidth,height=0.85\textheight,keepaspectratio]{%s}"
                        r"\caption{%s (\texttt{figures/%s})}\end{figure}" % (png, inline(cap), esc(f)))
    tex = r"""\documentclass[10pt]{article}
\usepackage[a4paper,margin=2cm]{geometry}
\usepackage{graphicx,longtable,booktabs,array,microtype}
\usepackage[hidelinks]{hyperref}
\setcounter{secnumdepth}{0}\setlength{\parindent}{0pt}\setlength{\parskip}{4pt}
\title{MARSHAL Oracle Migration Audit\\\large Oracle failure analysis and cross-version validation, CARLA 0.9.16 and CARLA 1.0}
\date{}
\begin{document}\maketitle\tableofcontents
""" + "\n".join(body) + "\n\\end{document}\n"
    tp = os.path.join(BUILD, "audit.tex")
    open(tp, "w", encoding="utf-8").write(tex)
    subprocess.run([tectonic, "--keep-logs", "audit.tex"], cwd=BUILD, check=True)
    os.replace(os.path.join(BUILD, "audit.pdf"), os.path.join(AUDIT, "MARSHAL_Oracle_Migration_Audit.pdf"))
    print("ok")


if __name__ == "__main__":
    main(sys.argv[1])
