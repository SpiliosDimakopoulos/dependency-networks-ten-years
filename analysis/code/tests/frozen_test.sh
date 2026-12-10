#!/bin/bash
# Frozen byte-identity test (R1 stage 1): the frozen configurations must give byte-identical outputs with the code at <ref>
# and with the working tree. Runs on the fixture of make_fixture.py (CRAN/Cargo size, on C:), all nine frozen configurations.
# usage: bash frozen_test.sh <repo root> <ref, e.g. plan-R1-2026-12-10> <work dir on C:> <fixture P18_DATA>
set -u
fail=0
REPO=$1 REF=$2 W=$3 DATA=$4
rm -rf "$W/old" "$W/new"; mkdir -p "$W/old" "$W/new"
git -C "$REPO" archive "$REF" analysis/code | tar -x -C "$W/old"
mkdir -p "$W/new/analysis" && cp -r "$REPO/analysis/code" "$W/new/analysis/"
# diag_bursts.py at the tag never ran (SQL alias `rows` is a DuckDB keyword); the old tree gets the alias-fixed copy, so s2xb
# is compared on identical burst inputs and tests analyze.py's s2xb path
cp "$REPO/analysis/code/diag_bursts.py" "$W/old/analysis/code/diag_bursts.py"
export P18_DATA=$DATA P18_OUT=out P18_PROCS=1 P18_MEM=4GB
CFGS="s0 s1w s2w s1m s2m s2x s2s s2xa s2xb"   # the nine frozen configurations
for v in old new; do
  cd "$W/$v/analysis/code"   # our own code: plain python (the script folder must be on sys.path); data are Parquet only
  # all nine frozen configurations; s2xb reads out/diag/burst_<eco>.csv, so diag_bursts.py runs first (frozen code too)
  python -W ignore diag_bursts.py cran cargo > log_diag.txt 2>&1 || { fail=1; echo "FAIL $v diag_bursts"; tail -5 log_diag.txt; }
  for cfg in $CFGS; do for e in cran cargo; do c="$cfg $e"
    python -W ignore analyze.py $c > "log_${c// /_}.txt" 2>&1 || { fail=1; echo "FAIL $v $c"; tail -5 "log_${c// /_}.txt"; }
  done; done
done
cd "$W"; rc=$fail
for f in $(for cfg in $CFGS; do echo $cfg/cran $cfg/cargo; done) diag/burst_cran.csv diag/burst_cargo.csv; do
  f=${f%.json}; case $f in diag/*) ;; *) f=$f.json;; esac
  a=old/analysis/code/out/$f b=new/analysis/code/out/$f
  if [ -s "$a" ] && [ -s "$b" ] && cmp -s "$a" "$b"; then echo "$f IDENTICAL"; else echo "$f DIFFERENT or MISSING"; rc=1; fi
done
exit $rc
