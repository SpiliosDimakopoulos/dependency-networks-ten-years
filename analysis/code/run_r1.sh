#!/bin/bash
# Amendment R1 (PLAN.md, tag plan-R1-2026-12-10): the whole R1 computation in one server session (stage 2).
#   cd analysis/code && bash run_r1.sh      (Ubuntu server, /data on the big disk; the repo is pushed with analysis/out)
# Order (PLAN "R1 execution"): download + extract S0/S1/S2 with SHA-256 of every download -> MDP rule (7 ecosystems + npm
# validation) -> coverage (cutoff.json, before any R1 configuration) -> configurations -> determinism -> extras -> deps.dev
# -> original notebooks -> R1 results -> frozen results (+ r1) -> SHA-256 manifest.
# Never deletes anything it did not write, never shuts the server down. Writes run_out/STAGE_<n> markers as it goes (for
# partial pulls) and run_out/R1_DONE at the end. A failing step is logged as "FAILED <step>" and the run goes on, except
# extraction (nothing after it can work without data).
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive P18_DATA=${P18_DATA:-/data} P18_OUT=out
cd "$(dirname "$0")"
mkdir -p run_out out/r1 "$P18_DATA" ../../results
rm -f run_out/R1_DONE run_out/FAILURES   # markers of an earlier attempt in this tree (written by this script)
# memory observability (R1 adds per-month SCC/F14 work to the frozen parallelism): one line a minute, stopped at the end
( while sleep 60; do echo "$(date -u +%H:%M:%S) $(free -m | awk '/Mem:/{print "used_mb="$3, "avail_mb="$7}')"; done ) \
  >> run_out/mem.log 2>&1 & MEMPID=$!
PY=.venv/bin/python; [ -x $PY ] || PY=python3
NP=$(nproc)
SMALL="cargo cpan cran nuget packagist rubygems"
ALL="$SMALL npm"
log() { echo "$(date -u +%H:%M:%S) $*" | tee -a run_out/r1_progress.log; }
# every failure is also appended to run_out/FAILURES (R1_DONE reports their number; the run goes on, as documented above)
fail() { log "FAILED $*"; echo "$*" >> run_out/FAILURES; }
run() { local n=$1; shift; log "start $n"; if "$@" > "run_out/$n.log" 2>&1; then log "ok $n"; return 0; else fail "$n"; return 1; fi; }
mark() { date -u +%Y-%m-%dT%H:%M:%SZ > "run_out/STAGE_$1"; log "stage $1"; }

# 0. stored frozen outputs (pushed with the repo) are the reference: copy them in, never overwrite them
for d in ../out/*/; do c=$(basename "$d"); mkdir -p "out/$c"; cp -n "$d"*.json "out/$c/" 2>/dev/null || true; done
cp -n ../../results/audit.json ../../results/rq1_ties.json . 2>/dev/null || true
cp -n ../pilot/pilot.json pilot.json 2>/dev/null || true
sha256sum out/s2x/*.json > run_out/stored_s2x.sha256
mark 0

# 1. tools, download, extract (S0 hash checked inside extract.py; S1/S2 archive hashes recorded by extract.py)
if ! command -v pg_restore >/dev/null || ! command -v pigz >/dev/null || ! command -v mawk >/dev/null; then
  apt-get -qq update && apt-get -qq install -y postgresql-client-16 pigz mawk >/dev/null
fi
df -h "$P18_DATA" | tail -1 > run_out/disk.txt; free -g >> run_out/disk.txt
$PY extract.py s0 > run_out/extract_s0.log 2>&1 || { log "FAILED extract s0"; exit 1; }
$PY extract.py s1 > run_out/extract_s1.log 2>&1 & p1=$!
$PY extract.py s2 > run_out/extract_s2.log 2>&1 & p2=$!
rc=0; wait $p1 || rc=1; wait $p2 || rc=2       # explicit pids (a bare wait can hang, memory hetzner-burst-pitfalls)
[ $rc -eq 0 ] || { log "FAILED extract rc=$rc"; exit 1; }
for f in sha256_s1.txt sha256_s2.txt; do grep -qE '^[0-9a-f]{64} ' "$P18_DATA/$f" 2>/dev/null || fail "download hash $f missing or malformed"; done
{ echo "s0.zip $(sha256sum "$P18_DATA/s0.zip" | cut -d' ' -f1)"
  echo "s1 archive $(cut -d' ' -f1 "$P18_DATA/sha256_s1.txt" 2>/dev/null)"
  echo "s2 archive $(cut -d' ' -f1 "$P18_DATA/sha256_s2.txt" 2>/dev/null)"
  sha256sum "$P18_DATA"/pq/*.parquet; } > out/r1/downloads.sha256
mark 1

# 2. MDP rule, npm validation, coverage + cutoff (cutoff.json must exist before the R1 configurations)
for e in $ALL; do run mdp_$e $PY -W ignore r1_mdp.py $e; done
run mdp_valid_s0 $PY -W ignore r1_mdp.py npm --validate s0
run mdp_valid_s2 $PY -W ignore r1_mdp.py npm --validate s2
run coverage $PY -W ignore r1_extra.py coverage
run extra_nuget_dates $PY -W ignore r1_extra.py nuget_dates   # R1.C unlisted rule: before the configurations that apply it
[ -s out/r1/nuget_dates.json ] || { fail "no nuget_dates.json: s2xu/s2xus nuget cannot apply the R1.C date rule"; }
[ -s out/r1/cutoff.json ] || { log "FAILED no cutoff.json: R1 configurations would use the frozen cutoff"; exit 1; }
run diag_bursts $PY -W ignore diag_bursts.py $ALL
mark 2

# resume safety: a configuration output cut short by a killed run is not valid JSON; it is removed so `[ -s ]` cannot keep it
$PY - <<'EOF' | tee -a run_out/r1_progress.log
import glob, json, os
for p in glob.glob("out/*/*.json") + glob.glob("det/*/*.json"):
    try:
        json.load(open(p))
    except ValueError:  # JSON/encoding error = a cut-short file; an I/O error is reported and the file kept
        os.remove(p); print("removed invalid partial output", p)
    except OSError as ex:
        print("could not read (kept)", p, ex)
EOF

# 3. configurations; s2xe before s2xo (s2xo measures the s2xe resolved sample)
cfg_small() {  # cfg_small "<configs>" "<ecos>"
  for c in $1; do for e in $2; do echo "$c $e"; done; done |
    P18_PROCS=3 P18_MEM=5GB xargs -P 4 -L 1 bash -c '[ -s out/$0/$1.json ] || '"$PY"' -W ignore analyze.py $0 $1 \
      > run_out/$0_$1.log 2>&1 || { echo "$(date -u +%H:%M:%S) FAILED $0 $1" | tee -a run_out/r1_progress.log; echo "$0 $1" >> run_out/FAILURES; }'
}
cfg_npm() {
  for c in $1; do
    [ -s out/$c/npm.json ] || P18_PROCS=${NPM_PROCS:-8} P18_MEM=14GB $PY -W ignore analyze.py $c npm \
      > run_out/${c}_npm.log 2>&1 || fail "$c npm"
  done
}
WAVE1="s2xe s0lo s2xu s2xus s2xs s2xd s1l s2l s2xb"
cfg_small "$WAVE1" "$SMALL"; cfg_npm "$WAVE1"
cfg_small "s2xo" "$SMALL"; cfg_npm "s2xo"
mark 3

# 4. determinism: frozen s2x recomputed with other process counts, compared with the stored files in results_r1.py
for e in $SMALL; do echo "$e"; done | P18_OUT=det P18_PROCS=2 P18_MEM=5GB xargs -P 4 -L 1 bash -c \
  '[ -s det/s2x/$0.json ] || '"$PY"' -W ignore analyze.py s2x $0 > run_out/det_s2x_$0.log 2>&1 || { echo "FAILED det $0" | tee -a run_out/r1_progress.log; echo "det $0" >> run_out/FAILURES; }'
[ -s det/s2x/npm.json ] || P18_OUT=det P18_PROCS=3 P18_MEM=14GB $PY -W ignore analyze.py s2x npm > run_out/det_s2x_npm.log 2>&1 \
  || fail "det npm"
mark 4

# 5. extras, deps.dev, original notebooks
for x in screen survivorship; do run extra_$x $PY -W ignore r1_extra.py $x; done   # independent: one failure
run depsdev $PY -W ignore r1_depsdev.py npm cargo
run orignb bash r1_orignb.sh
run nbcompare $PY -W ignore r1_nbcompare.py out/r1/orignb ../../sources/original out/r1
mark 5

# 6. R1 results; then the frozen aggregate regenerated into a separate file (results/results.json is never rewritten):
#    results.regen.json must equal the stored results.json byte for byte; results_with_r1.json = the same plus "r1"
rm -f ../../results/r1.json                       # this script's own output; never merge a stale one
run results_r1 env P18_PROCS=$NP P18_DET=det $PY -W ignore results_r1.py out ../../results/r1.json
run results $PY -W ignore results.py out ../../results/results.regen.json
if cmp -s ../../results/results.json ../../results/results.regen.json; then log "frozen results.json regenerated byte-identical"
else fail "frozen results.json NOT byte-identical on regeneration (see run_out/frozen_results_check.txt)"
  $PY - > run_out/frozen_results_check.txt 2>&1 <<'PYEOF'
import json
a = json.load(open("../../results/results.json")); b = json.load(open("../../results/results.regen.json"))
d = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
print("top-level keys whose parsed values differ:", d or "none (serialization-only difference)")
PYEOF
fi
mark 6

# 7. manifest of everything to pull: written after the last log line; R1_DONE (written last) is not in it
kill $MEMPID 2>/dev/null
nf=$( [ -f run_out/FAILURES ] && wc -l < run_out/FAILURES || echo 0 )
log "R1 finished, failures: $nf"
find out det ../../results run_out -type f ! -name MANIFEST.sha256 ! -name R1_DONE -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256
cp MANIFEST.sha256 run_out/
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) failures=$nf" > run_out/R1_DONE
