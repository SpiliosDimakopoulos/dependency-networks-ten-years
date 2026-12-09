#!/bin/bash
# Paper 18 full analysis on a burst server (after run_pilot.sh has written /data/pq). One command reproduces everything:
#   bash run_analysis.sh            -> out/<config>/<eco>.json, audit.json, results/results.json, logs in run_out/
set -euo pipefail
export P18_DATA=${P18_DATA:-/data} P18_OUT=out
mkdir -p run_out out
PY=.venv/bin/python; [ -x $PY ] || PY=python3
SMALL="cargo cpan cran nuget packagist rubygems"
CONFIGS="s0 s1w s2w s1m s2m s2s s2x"
# small ecosystems: 4 jobs at a time, 3 processes each
for c in $CONFIGS; do for e in $SMALL; do echo "$c $e"; done; done |
  P18_PROCS=3 P18_MEM=5GB xargs -P 4 -L 1 bash -c '[ -s out/$0/$1.json ] || '"$PY"' -W ignore analyze.py $0 $1 > run_out/$0_$1.log 2>&1 || echo "FAILED $0 $1"'
# npm: one configuration at a time, many processes
for c in $CONFIGS; do
  [ -s out/$c/npm.json ] || P18_PROCS=${NPM_PROCS:-8} P18_MEM=14GB $PY -W ignore analyze.py $c npm > run_out/${c}_npm.log 2>&1 || echo "FAILED $c npm"
done
[ -s out/s2xa/npm.json ] || P18_PROCS=${NPM_PROCS:-8} P18_MEM=14GB $PY -W ignore analyze.py s2xa npm > run_out/s2xa_npm.log 2>&1 || echo "FAILED s2xa npm"
ls out/*/ | head -60
$PY -W ignore repro_check.py > run_out/repro_check.txt 2>&1 || true
[ -s rq1_ties.json ] || $PY -W ignore rq1_ties.py $P18_DATA/s0 rq1_ties.json > run_out/rq1_ties.log 2>&1 || echo "FAILED rq1_ties"
[ -s audit.json ] || $PY -W ignore audit.py > run_out/audit.log 2>&1 || echo "FAILED audit"
cp -f pilot_out/pilot.json pilot.json 2>/dev/null || true
$PY -W ignore results.py out results/results.json > run_out/results.log 2>&1 || echo "FAILED results"
tail -3 run_out/results.log; tail -14 run_out/repro_check.txt
mkdir -p pull && cp -r out results audit.json run_out pull/ 2>/dev/null || true
