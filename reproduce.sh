#!/bin/bash
# Regenerates every number and figure of the paper from the three public sources, then compares them with the
# published files. Linux (tested on Ubuntu 24.04), Python 3.11+, root for apt (postgresql-client-16, pigz, mawk),
# Docker (to rerun the original notebooks), internet access (downloads, deps.dev), ~250 GB free under /data, 32 GB RAM.
# Takes most of a day on 16 cores.
#   bash reproduce.sh             fresh run: every earlier output of this script is removed first
#   RESUME=1 bash reproduce.sh    continue an interrupted run (keeps the outputs this script already computed)
# Exit status: 0 only when no step failed and every compared output equals the published one (values that come from the
# live deps.dev service are reported separately and do not count as a difference).
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(pwd -P)
export P18_DATA=/data            # run_pilot.sh writes the downloads and Parquet files there
C="$ROOT/analysis/code"
PY="$C/.venv/bin/python"

# 0. the published outputs are moved aside once, to published/; nothing below can read them
#    (published/.complete marks a finished move; an interrupted move is resumed path by path)
if [ ! -f published/.complete ]; then
  mkdir -p published/analysis
  for d in results figures analysis/out; do [ -e "published/$d" ] || mv "$d" "published/$d"; done
  touch published/.complete
fi
if [ "${RESUME:-0}" != 1 ]; then
  rm -rf results figures analysis/out sources reproduce-diff.txt \
         "$C"/{out,det,results,run_out,pilot_out,MANIFEST.sha256,audit.json,rq1_ties.json,pilot.json}
fi
: > reproduce-steps.log         # this invocation's log; FAILED lines of an earlier attempt do not count
mkdir -p results figures analysis/out
cd "$C"
[ -f .venv/.installed ] || { rm -rf .venv; python3 -m venv .venv \
  && .venv/bin/pip install -q -r requirements.txt matplotlib && touch .venv/.installed; }

# 1. planned analysis (plan frozen at tag plan-frozen-2026-12-09): download, extract, all planned configurations.
#    run_analysis.sh writes analysis/code/results/results.json, audit.json and rq1_ties.json; they become results/.
bash run_pilot.sh 2>&1 | tee -a "$ROOT/reproduce-steps.log"
bash run_analysis.sh 2>&1 | tee -a "$ROOT/reproduce-steps.log"
for f in results/results.json audit.json rq1_ties.json; do
  [ -s "$f" ] || { echo "planned analysis did not write $f" | tee -a "$ROOT/reproduce-steps.log"; exit 1; }
done
cp results/results.json audit.json rq1_ties.json "$ROOT/results/"

# 2. text dumps of the original notebooks with their saved outputs, read from the S0 package (not redistributed here)
mkdir -p "$ROOT/sources/original"
"$PY" - "$P18_DATA/s0.zip" "$ROOT/sources/original" <<'EOF'
import json, sys, zipfile
from r1_nbcompare import NB, dump
z = zipfile.ZipFile(sys.argv[1])
for key, name in NB.items():
    member = next(n for n in z.namelist() if n.endswith("notebooks/%s.ipynb" % name))
    with open("%s/nb_%s.txt" % (sys.argv[2], key), "w", encoding="utf-8") as f:
        f.write(dump(json.loads(z.read(member)))[0])
EOF

# 3. amendment R1 (tag plan-R1-2026-12-10): R1 configurations, extras, deps.dev, original notebooks, results/r1.json,
#    the planned results file regenerated from the configuration outputs (results/results.regen.json, which run_r1.sh
#    compares byte for byte with the fresh results/results.json) and results/results_with_r1.json (the same plus "r1",
#    written only from the fresh r1.json). Its failures are listed in run_out/FAILURES.
rm -f "$ROOT"/results/{r1.json,results.regen.json,results_with_r1.json}   # never reuse these from an earlier attempt
rc=0; bash run_r1.sh 2>&1 | tee -a "$ROOT/reproduce-steps.log" || rc=$?
[ $rc -eq 0 ] || echo "FAILED run_r1.sh exit status $rc" >> "$ROOT/reproduce-steps.log"
for f in r1.json results.regen.json results_with_r1.json; do
  [ -s "$ROOT/results/$f" ] || { echo "R1 did not write results/$f" | tee -a "$ROOT/reproduce-steps.log"; exit 1; }
done

# 4. derived counts quoted in the text, appendix table, figures
"$PY" -X utf8 results_paper.py "$ROOT/results/results_with_r1.json" "$ROOT/results/results_paper.json" out/r1/appendix_r1e.md
"$PY" -X utf8 figures.py out "$ROOT/results/results_paper.json" "$ROOT/figures"
cp -r out/. "$ROOT/analysis/out/"

# 5. compare with the published files; failures of any step count as a difference
cd "$ROOT"
nfail=$(( $(grep -c '^FAILED\| FAILED ' reproduce-steps.log || true) + $(cat analysis/code/run_out/FAILURES 2>/dev/null | wc -l) ))
"$PY" - "$nfail" <<'EOF'
import glob, json, os, re, sys
LIVE = re.compile(r"depsdev|/r1b/resolved(/|\[|$)")   # values from the live deps.dev service (file names, key paths)
out, bad, drift = [], 0, 0
ABSENT = object()
def leaves(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items(): yield from leaves(v, f"{p}/{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o): yield from leaves(v, f"{p}[{i}]")
    if isinstance(o, (dict, list)):
        if not o: yield p, (type(o).__name__, None)      # keep empty containers
    else: yield p, (type(o).__name__, o)                 # true and 1 are different values
def compare(fresh, pub, label):
    global bad, drift
    try: a, b = json.load(open(fresh, encoding="utf-8")), json.load(open(pub, encoding="utf-8"))
    except (OSError, ValueError) as ex: out.append(f"MISSING OR UNREADABLE {label}: {ex}"); bad += 1; return
    if json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True): return
    la, lb = dict(leaves(a)), dict(leaves(b))
    diff = sorted(k for k in set(la) | set(lb) if la.get(k, ABSENT) != lb.get(k, ABSENT))
    live = [k for k in diff if LIVE.search(label) or LIVE.search(k)]
    other = [k for k in diff if k not in live]
    if live: drift += 1; out.append(f"LIVE-SERVICE DRIFT {label}: {len(live)} values, e.g. {live[:3]}")
    if other: bad += 1; out.append(f"DIFFERENT {label}: {len(other)} values, e.g. {other[:5]}")
for f in ("results.json", "results.regen.json"):   # the planned aggregate must match byte for byte
    try: same = open(f"results/{f}", "rb").read() == open("published/results/results.json", "rb").read()
    except OSError: same = False
    if not same: bad += 1
    out.append(f"{'identical' if same else 'DIFFERENT'} (bytes) results/{f} vs published results/results.json")
for f in ("audit.json", "rq1_ties.json", "r1.json", "results_with_r1.json", "results_paper.json"):
    compare(f"results/{f}", f"published/results/{f}", f"results/{f}")
pub = sorted(glob.glob("published/analysis/out/**/*.json", recursive=True))
if len(pub) < 549: bad += 1; out.append(f"DIFFERENT published/analysis/out holds {len(pub)} JSON files, 549 were shipped")
for p in pub:
    rel = os.path.relpath(p, "published/analysis/out")
    compare(os.path.join("analysis/out", rel), p, f"analysis/out/{rel}")
nfail = int(sys.argv[1])
head = [f"step failures logged: {nfail} (reproduce-steps.log, analysis/code/run_out/FAILURES)",
        f"compared: 7 results files, {len(pub)} per-configuration and R1 output files; differences: {bad}; "
        f"live deps.dev drift (not counted as a difference): {drift}",
        "figures are rebuilt from results/results_paper.json and not compared byte for byte (PDF/PNG metadata differ)"]
open("reproduce-diff.txt", "w", encoding="utf-8").write("\n".join(head + [""] + out) + "\n")
print("\n".join(head)); sys.exit(0 if bad == 0 and nfail == 0 else 1)
EOF
