#!/bin/sh
# Every replication analysis, in dependency order (run after run_rep.sh and rerun_rep_failed.sh have finished).
cd "$(dirname "$0")/../.."
P=${PY:?set PY to the runner python (see c2_stage4/handoff/env.example.sh)}
D=c2_stage4/replication
set -e
"$P" $D/check_complete.py
"$P" $D/rep_analysis.py > $D/REP_STATS_stdout.txt
"$P" $D/cluster_sensitivity.py > /dev/null
"$P" $D/eval_frozen.py
"$P" $D/recog_bands.py c2_stage4/e4/rep/S3 c2_stage4/e4/rep/C4 c2_stage4/e4/rep/D4 c2_stage4/e4/rep/N4
for A in S3 C4 D4 N4; do "$P" $D/recognition_s3def.py --runs c2_stage4/e4/rep/$A --out $D/_rs3_$A.csv > /dev/null; done
"$P" - <<'PY'
import csv
rows = []
for a in ("S3", "C4", "D4", "N4"):
    for r in csv.DictReader(open(f"c2_stage4/replication/_rs3_{a}.csv", encoding="utf-8")):
        rows.append({"arm": a, **r})
keys = list(dict.fromkeys(k for r in rows for k in r))
w = csv.DictWriter(open("c2_stage4/replication/RECOG_S3DEF.csv", "w", newline="", encoding="utf-8"), fieldnames=keys)
w.writeheader(); w.writerows(rows)
PY
rm -f $D/_rs3_*.csv
"$P" c2_stage4/latency/reaction_chain.py 'c2_stage4/e4/rep/*/s4_observed_*' > /dev/null
mv c2_stage4/latency/REACTION_CHAIN.csv $D/REP_LATENCY.csv
cp c2_stage4/latency/REACTION_CHAIN_pilot34.csv c2_stage4/latency/REACTION_CHAIN.csv
"$P" $D/r9_analysis.py > $D/R9_stdout.txt
"$P" c2_stage4/assoc/assoc_results.py > c2_stage4/assoc/ASSOC_stdout.txt
"$P" $D/stage_table.py > $D/STAGE_COMPARISON_stdout.txt
"$P" c2_stage4/report/build_figures_s4.py
echo all analyses done
