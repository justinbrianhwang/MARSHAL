#!/bin/sh
# Re-analysis from the included episode logs (no simulator): snapshot the shipped tables, regenerate every
# replication table and figure from c2_stage4/e4/rep (and pilots 2-4 for association), then compare.
# Output: c2_stage4/handoff/out/reference_tables/ (snapshot), regenerated tables in place, comparison on stdout.
set -u
cd "$(dirname "$0")/../.."
. c2_stage4/handoff/env.local.sh
REF=c2_stage4/handoff/out/reference_tables
[ -e "$REF" ] && { echo "snapshot exists, refusing to overwrite: $REF"; exit 2; }
mkdir -p $REF/replication $REF/assoc
for f in REP_STATS REP_PAIRS REP_EPISODES EVAL_FROZEN EVAL_FROZEN_COUNTS RECOG_BANDS RECOG_EPISODES RECOG_S3DEF \
         REP_LATENCY R9_EPISODES R9_SELECTOR_CHECK STAGE_COMPARISON CLUSTER_SENSITIVITY; do
  cp c2_stage4/replication/$f.csv $REF/replication/
done
cp c2_stage4/assoc/ASSOC_OBS.csv c2_stage4/assoc/ASSOC_EPISODES.csv c2_stage4/assoc/ASSOC_SUMMARY.csv $REF/assoc/
start=$(date +%s)
PY="$PY" sh c2_stage4/replication/run_all_analyses.sh || { echo "analysis pipeline failed"; exit 3; }
echo "pipeline seconds: $(( $(date +%s) - start ))"
"$PY" c2_stage4/handoff/compare_outputs.py $REF
