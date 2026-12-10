#!/bin/bash
# Code-path test of every R1 step on the make_fixture.py data (CRAN and Cargo, small; run on C:, not on the server).
# usage: [KEEP=1] bash r1_fixture_test.sh <repo root> <work dir on C:> <fixture P18_DATA>
# KEEP=1: fresh code copy, but earlier analyze.py outputs of the frozen configurations (s0 s1w s2w s2x) are kept
# Checks: every step exits 0; the injected CRAN family spamfam-* (30 packages) and megapkg are flagged as MDP; results_r1.py
# writes r1.json with R1.E cells for s2x, s2xu, s2xus.
set -u
REPO=$1 W=$2 DATA=$3
mkdir -p "$W"; rm -rf "$W/keep"
if [ "${KEEP:-0}" = 1 ] && [ -d "$W/code/out" ]; then
  mkdir -p "$W/keep"; for c in s0 s1w s2w s2x; do [ -d "$W/code/out/$c" ] && mv "$W/code/out/$c" "$W/keep/"; done
fi
rm -rf "$W/code"; cp -r "$REPO/analysis/code" "$W/code"
cd "$W/code"; rm -rf out logs; mkdir -p out/r1 logs; [ -d "$W/keep" ] && mv "$W/keep"/* out/ 2>/dev/null
export P18_DATA=$DATA P18_OUT=out P18_PROCS=1 P18_MEM=4GB P18_ECOS=cran,cargo
fail=0
step() { local n=$1; shift; if python -W ignore "$@" > "logs/$n.txt" 2>&1; then echo "ok   $n"; else fail=1; echo "FAIL $n"; tail -5 "logs/$n.txt"; fi; }
for e in cran cargo; do step mdp_$e r1_mdp.py $e; done
step coverage r1_extra.py coverage
for c in s0 s0lo s1w s2w s2x s2xe s2xu s2xus s2xs s2xo s2xd s1l s2l; do
  for e in cran cargo; do [ -s out/$c/$e.json ] && { echo "kept ${c}_$e"; continue; }; step ${c}_$e analyze.py $c $e; done
done
step extra r1_extra.py screen survivorship
python - <<'EOF' || fail=1
import csv, sys
fl = {r["package"] for r in csv.DictReader(open("out/r1/mdp_cran.csv"))}
spam = sum(1 for p in fl if p.startswith("spamfam-"))
print("MDP cran:", len(fl), "flagged; spamfam", spam, "/30; megapkg", "megapkg" in fl)
sys.exit(0 if spam == 30 and "megapkg" in fl else 1)
EOF
step results_r1 results_r1.py out out/r1.json --quick
python - <<'EOF' || fail=1
import json, sys
R = json.load(open("out/r1.json"))
c = R["r1e"]["cells"]
print("cells", {k: sum(len(v) for v in c[k].values()) for k in c}, "| tree", {e: v["kept"] for e, v in R["r1b"]["tree_claim"].items()})
print("F14", {k: v.get("status") for k, v in R["r1g"]["f14"].items() if "cran" in k or "cargo" in k})
sys.exit(0 if all(k in c for k in ("s2x", "s2xu", "s2xus")) else 1)
EOF
echo "fail=$fail"; exit $fail
