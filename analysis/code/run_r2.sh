#!/bin/bash
# Amendment R2 (PLAN.md, Amendment R2, "R2 execution"): the whole Stage 2 computation in one server session.
#   cd analysis/code && bash run_r2.sh        (Ubuntu server, /data on the big disk; the repo is pushed with analysis/out; the
#   server must be x86_64 for the resolvers (R2.D "platform linux x86_64"); on ARM the tool containers run under qemu)
# Order (PLAN "R2 execution"): download (S0, S1, S2, crates.io dump, crandb; SHA-256 recorded) -> s2xro, rgx, S1 overlap grids
# (+ the R2 additions to s0, s1l, s2l, s2x, s2xo) -> registry comparison -> calibration gate (all grids now exist) -> resolver
# pilot and sample -> container runs (E1, E4) -> E2/E3 -> R2 results -> export and rebuild test -> manifest.
# Never deletes anything it did not write; never shuts the server down; never self-deletes.  Every step writes its own log in
# run_out/r2_<DATE>/ and a marker run_out/R2_STAGE_<n> when done (partial pulls: pull run_out/r2_<DATE>, out/r2, out/s2xro,
# out/rgx, out/*/*.json, ../../results/r2*.json at any time).  A failing step is logged as "FAILED <step>" and the run goes on,
# except extraction (nothing after it can work without data).  Run the script again to resume: finished outputs are skipped.
# Cost rule (PLAN): after the resolver pilot and the first timed ecosystem the script logs a projection (PROJECTION lines);
# when it passes R2_MAX_HOURS (12) or, with R2_EUR_PER_HOUR set, R2_MAX_EUR (10), it cuts in the plan's order, one step at a
# time: Packagist resolver, RubyGems resolver, break-test replicates 9,999 -> 1,999 (R2_BREAK_B; said in the paper).
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive P18_DATA=${P18_DATA:-/data} P18_OUT=out
cd "$(dirname "$0")"
DATE=${R2_DATE:-$(date -u +%Y%m%d)}
RO=run_out/r2_$DATE                      # per-step logs of this run, one dated folder (partial pulls)
mkdir -p run_out "$RO" out/r1 out/r2 "$P18_DATA" "$P18_DATA/pq" ../../results
rm -f run_out/R2_DONE run_out/R2_FAILURES
( while sleep 60; do echo "$(date -u +%H:%M:%S) $(free -m | awk '/Mem:/{print "used_mb="$3, "avail_mb="$7}')"; done ) \
  >> "$RO/mem.log" 2>&1 & MEMPID=$!
PY=.venv/bin/python; [ -x $PY ] || PY=python3
NP=$(nproc)
SMALL="cargo cpan cran nuget packagist rubygems"
ALL="$SMALL npm"
START=$SECONDS
log() { echo "$(date -u +%H:%M:%S) $*" | tee -a "$RO/progress.log"; }
fail() { log "FAILED $*"; echo "$*" >> run_out/R2_FAILURES; }
run() { local n=$1; shift; log "start $n"; if "$@" > "$RO/$n.log" 2>&1; then log "ok $n"; return 0; else fail "$n"; return 1; fi; }
mark() { date -u +%Y-%m-%dT%H:%M:%SZ > "run_out/R2_STAGE_$1"; log "stage $1"; }

# ---- pinned tool versions (R2.D: written in Stage 1, recorded in the run manifest). Chosen as current stable releases known at
# ---- Stage 1; each runs in its pinned official container image, the digest of every image is recorded in $RO/tool_versions.txt.
NODE_IMAGE=node:22.14.0-bookworm-slim            # Node 22.14.0 with its bundled npm 10.9.2
RUST_IMAGE=rust:1.85.0-slim-bookworm             # rustup toolchain 1.85.0 (cargo 1.85.0)
RUBY_IMAGE=ruby:3.3.7-slim-bookworm              # Ruby 3.3.7 with its bundled Bundler (2.5.22)
COMPOSER_IMAGE=composer:2.8.5                    # Composer 2.8.5 (PHP 8.3.x of that image)
PHP_NOTE="PHP of the composer:2.8.5 image"
PLATFORM=linux/amd64                             # R2.D: platform linux x86_64
# the four image tags exist on Docker Hub with a linux/amd64 build (checked 2026-12-10, helper B); the server must be x86_64

# ---- 0. stored outputs (pushed with the repo) are the reference: copy them in, never overwrite them
for d in ../out/*/; do c=$(basename "$d"); mkdir -p "out/$c"; cp -n "$d"*.json "out/$c/" 2>/dev/null || true; done
cp -n ../out/r1/*.json ../out/r1/*.csv ../out/r1/*.sha256 out/r1/ 2>/dev/null || true
cp -n ../pilot/pilot.json pilot.json 2>/dev/null || true
mark 0

# ---- 1. tools, download, extract; SHA-256 of every download in out/r2/downloads_r2.sha256
if ! command -v pg_restore >/dev/null || ! command -v pigz >/dev/null || ! command -v mawk >/dev/null || ! command -v curl >/dev/null; then
  apt-get -qq update && apt-get -qq install -y postgresql-client-16 pigz mawk curl >/dev/null
fi
df -h "$P18_DATA" | tail -1 > "$RO/disk.txt"; free -g >> "$RO/disk.txt"; uname -m >> "$RO/disk.txt"
$PY extract.py s0 > "$RO/extract_s0.log" 2>&1 || { log "FAILED extract s0"; exit 1; }
$PY extract.py s1 > "$RO/extract_s1.log" 2>&1 & p1=$!
$PY extract.py s2 > "$RO/extract_s2.log" 2>&1 & p2=$!
rc=0; wait $p1 || rc=1; wait $p2 || rc=2       # explicit pids (a bare wait can hang, memory hetzner-burst-pitfalls)
[ $rc -eq 0 ] || { log "FAILED extract rc=$rc"; exit 1; }
# crates.io database dump and crandb (R2.C1); the file timestamps are recorded with the hashes
[ -s "$P18_DATA/db-dump.tar.gz" ] || run dl_cratesio curl -fsSL -o "$P18_DATA/db-dump.tar.gz" https://static.crates.io/db-dump.tar.gz
[ -s "$P18_DATA/crandb_allall.json" ] || run dl_crandb curl -fsSL --compressed -o "$P18_DATA/crandb_allall.json" https://crandb.r-pkg.org/-/allall
{ echo "# $(date -u +%Y-%m-%dT%H:%M:%SZ) downloads of the R2 run (sha256  name)"
  echo "$(sha256sum "$P18_DATA/s0.zip" | cut -d' ' -f1)  s0.zip"
  echo "$(cut -d' ' -f1 "$P18_DATA/sha256_s1.txt" 2>/dev/null)  s1 archive"
  echo "$(cut -d' ' -f1 "$P18_DATA/sha256_s2.txt" 2>/dev/null)  s2 archive"
  for f in db-dump.tar.gz crandb_allall.json; do [ -s "$P18_DATA/$f" ] && echo "$(sha256sum "$P18_DATA/$f" | cut -d' ' -f1)  $f  mtime=$(date -u -r "$P18_DATA/$f" +%Y-%m-%dT%H:%M:%SZ)"; done
  ( cd "$P18_DATA/pq" && sha256sum s0_*.parquet s1_*.parquet s2_*.parquet ); } > out/r2/downloads_r2.sha256
# R2-PLACEHOLDER CLI (P4): registry rebuilds -> $P18_DATA/pq/rg_releases.parquet, rg_deps.parquet (source "rg")
[ -s "$P18_DATA/db-dump.tar.gz" ] && run build_cargo $PY -W ignore r2_registry.py build-cargo "$P18_DATA/db-dump.tar.gz" "$P18_DATA/pq"
[ -s "$P18_DATA/crandb_allall.json" ] && run build_cran $PY -W ignore r2_registry.py build-cran "$P18_DATA/crandb_allall.json" "$P18_DATA/pq"
[ -s out/r1/cutoff.json ] || run coverage $PY -W ignore r1_extra.py coverage
[ -s out/r1/cutoff.json ] || { log "FAILED no cutoff.json: R2 configurations would use the frozen cutoff"; exit 1; }
mark 1

# resume safety: an output cut short by a killed run is not valid JSON; it is removed so `[ -s ]` cannot keep it
$PY - <<'EOF' | tee -a "$RO/progress.log"
import glob, json, os
for p in glob.glob("out/*/*.json"):
    try:
        json.load(open(p))
    except ValueError:
        os.remove(p); print("removed invalid partial output", p)
    except OSError as ex:
        print("could not read (kept)", p, ex)
EOF

# ---- 2. graphs: s2xro (7 ecosystems), rgx (cargo, cran), S1 overlap grids (s1l, s2l from R1 if absent), then the R2 additions
#         (P18_R2=1: key "r2" added to the stored outputs of s0, s1l, s2l, s2x, s2xo; s2xo also writes the resolver frames)
has_r2() { $PY -c "import json,sys; sys.exit(0 if 'r2' in json.load(open(sys.argv[1])) else 1)" "$1" 2>/dev/null; }
cfg_one() {  # cfg_one <config> <eco> <procs> <mem>   (skips a finished output; R2-only runs need the stored main output)
  local c=$1 e=$2
  case "$c" in
    s2xro|rgx) [ -s out/$c/$e.json ] && has_r2 out/$c/$e.json && return 0 ;;
    *) [ -s out/$c/$e.json ] || { P18_PROCS=$3 P18_MEM=$4 $PY -W ignore analyze.py $c $e > "$RO/${c}_$e.log" 2>&1 || { fail "$c $e"; return 1; }; }
       has_r2 out/$c/$e.json && return 0 ;;
  esac
  local r2=0; case "$c" in s2xro|rgx) ;; *) r2=1 ;; esac
  P18_R2=$r2 P18_PROCS=$3 P18_MEM=$4 $PY -W ignore analyze.py $c $e > "$RO/${c}_$e.r2.log" 2>&1 || fail "$c $e (r2)"
}
export -f cfg_one has_r2 fail log
export PY RO
cfg_small() {  # cfg_small "<configs>" "<ecos>"
  for c in $1; do for e in $2; do echo "$c $e"; done; done | xargs -P 4 -L 1 bash -c 'cfg_one $0 $1 3 5GB'
}
cfg_npm() { for c in $1; do cfg_one $c npm ${NPM_PROCS:-8} 14GB; done; }
# rgx exists for cargo and cran only; s2xo before the others of the R2-only group (its frames feed the resolver)
cfg_small "s2xro" "$SMALL"; cfg_npm "s2xro"
for c in rgx; do for e in cargo cran; do cfg_one $c $e 3 5GB; done; done
cfg_small "s1l s2l s0 s2x s2xo" "$SMALL"; cfg_npm "s1l s2l s0 s2x s2xo"
mark 2

# ---- 3. registry: matching, comparison (rgx against s2xo), totals, screen power
for e in cargo cran; do
  run reg_match_$e $PY -W ignore r2_registry.py match $e
  run reg_compare_$e $PY -W ignore r2_registry.py compare $e
done
run reg_totals $PY -W ignore r2_registry.py totals
for e in $ALL; do run reg_screen_$e $PY -W ignore r2_registry.py screen-scenarios $e; done
mark 3

# ---- 4. calibration gate: every grid exists now (s2xo, s2xro, rgx, S1 overlap). results_r2.py computes the gate when the gate
#         file lacks a (family, grid, n) and stores it; the final results step reads it with --no-gate-run.
# R2-PLACEHOLDER CLI (P1/P2): there is no `r2_stats gate` command; the gate runs inside results_r2.py (first pass)
run gate $PY -W ignore results_r2.py out ../../results/r2_prelim.json --gate ../../results/r2_gate.json --break-b 0
cp -f ../../results/r2_gate.json "$RO/" 2>/dev/null || true
mark 4

# ---- 5. resolver pilot and sample (R2.D)
projection() {  # projection <label> <seconds spent> <items done> <items to do>
  awk -v l="$1" -v s="$2" -v d="$3" -v t="$4" -v e="$((SECONDS - START))" -v r="${R2_EUR_PER_HOUR:-0}" 'BEGIN{
    if (d > 0) { p = e + s / d * t; printf "PROJECTION %s: elapsed %.2f h, projected total %.2f h, %.2f EUR (rate %s EUR/h)\n", l, e/3600, p/3600, p/3600*r, r } }' |
    tee -a "$RO/progress.log"
}
. ./r2_cost.sh      # over_budget, cost_plan (tested by tests/r2_cost_test.sh)
RES=out/r2/resolve; mkdir -p "$RES"
RESOLVER_OK=1
[ "$(uname -m)" = x86_64 ] || log "NOTE: server is $(uname -m); resolver tools run as $PLATFORM under qemu (slow)"
if ! command -v docker >/dev/null; then
  apt-get -qq update && apt-get -qq install -y docker.io qemu-user-static >/dev/null && { systemctl start docker 2>/dev/null || service docker start || true; }
fi
TB="$P18_DATA/r2tools/bin"; mkdir -p "$TB" "$P18_DATA/r2tools/cargo_home" "$P18_DATA/r2tools/npm_cache" "$P18_DATA/r2tools/gem_home"
wrap() {  # wrap <tool> <image> [extra docker args]: a host command that runs the pinned container in the caller's directory
  local t=$1 img=$2; shift 2
  printf '#!/bin/bash\nexec docker run --rm --platform %s -v "$PWD":"$PWD" -w "$PWD" -u "$(id -u):$(id -g)" -e HOME=/tmp %s %s %s "$@"\n' \
    "$PLATFORM" "$*" "$img" "$t" > "$TB/$t"; chmod +x "$TB/$t"
}
wrap npm "$NODE_IMAGE" "-v $P18_DATA/r2tools/npm_cache:/tmp/.npm"
wrap cargo "$RUST_IMAGE" "-v $P18_DATA/r2tools/cargo_home:/cargo_home -e CARGO_HOME=/cargo_home -e RUSTUP_HOME=/usr/local/rustup"
wrap bundle "$RUBY_IMAGE" "-e GEM_HOME=/tmp/gems"
wrap composer "$COMPOSER_IMAGE" ""
export PATH="$TB:$PATH"
{ for i in "$NODE_IMAGE" "$RUST_IMAGE" "$RUBY_IMAGE" "$COMPOSER_IMAGE"; do
    docker pull -q --platform $PLATFORM "$i" >/dev/null 2>&1; echo "image $i $(docker image inspect --format '{{index .RepoDigests 0}}' "$i" 2>&1)"; done
  echo "$PHP_NOTE"; npm --version 2>&1 | sed 's/^/npm /'; node --version 2>&1 | sed 's/^/node /' ; cargo --version 2>&1 | sed 's/^/cargo /'
  bundle --version 2>&1 | sed 's/^/bundler /'; composer --version 2>&1 | sed 's/^/composer /'; } > out/r2/tool_versions.txt 2>&1
cp out/r2/tool_versions.txt "$RO/"
CE_DATE=$($PY - <<'EOF'
import json
print(json.dumps({e: v[:10] for e, v in json.load(open("out/r1/cutoff.json"))["cutoff"].items()}))
EOF
)
echo "$CE_DATE" > "$RO/c_e_dates.json"
# frame.csv (eco, package, version, declared) from the s2xo frames written in stage 2
$PY - <<'EOF' > "$RO/frame_csv.log" 2>&1 || fail "frame csv"
import duckdb, os
con = duckdb.connect()
parts = []
for e in ("npm", "cargo", "rubygems", "packagist"):
    f = f"out/s2xo/{e}.frame.parquet"
    if os.path.exists(f):
        parts.append(f"SELECT '{e}' AS eco, package, \"version\", tr_out AS declared FROM '{f}'")
assert parts, "no frames"
con.execute(f"COPY ({' UNION ALL '.join(parts)}) TO 'out/r2/resolve/frame.csv' (HEADER, DELIMITER ',')")
print("frame.csv written from", len(parts), "ecosystems")
EOF
# R2-PLACEHOLDER CLI (P5): sample / pilot / resolve / summarise as in the r2_resolve.py docstring
run resolve_sample $PY -W ignore r2_resolve.py sample "$RES/frame.csv" "$RES/sample.csv"
cedate() { $PY -c "import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])" "$CE_DATE" "$1"; }
ECOS_RES="npm cargo"
for e in rubygems packagist; do
  t0=$SECONDS
  run pilot_$e $PY -W ignore r2_resolve.py pilot $e --sample "$RES/sample.csv" --out "$RES/pilot_$e.json" --cutoff "$(cedate $e)"
  projection "pilot $e (20 packages; resolver on the full 1,000 sample)" $((SECONDS - t0)) 20 1000
  ok=$($PY -c "import json,sys; print(1 if json.load(open(sys.argv[1])).get('passes_80') else 0)" "$RES/pilot_$e.json" 2>/dev/null || echo 0)
  [ "$ok" = 1 ] && ECOS_RES="$ECOS_RES $e" || log "pilot $e below 80% or failed: $e is not resolved (R2.D)"
done
SECONDS_RES=0; NRES=0; SKIP_RES=""; first=1
for e in $ECOS_RES; do
  case " $SKIP_RES " in *" $e "*) log "COST CUT: $e resolver skipped"; continue ;; esac
  t0=$SECONDS
  run resolve_$e $PY -W ignore r2_resolve.py resolve $e "$RES/sample.csv" "$RES" --cutoff "$(cedate $e)"
  d=$((SECONDS - t0)); SECONDS_RES=$((SECONDS_RES + d)); NRES=$(( ${NRES:-0} + 1000 ))
  projection "after resolver $e" "$d" 1000 1000
  if [ $first = 1 ]; then    # cost rule: the first timed ecosystem (npm) decides, once, in the plan's order
    first=0
    left=$(echo " $ECOS_RES " | sed "s/ $e / /")
    while read -r w a b; do
      log "COST RULE: $w $a $b"
      case "$w" in CUT) if [ "$a" = break-b ]; then export R2_BREAK_B=$b; else SKIP_RES="$SKIP_RES $a"; fi ;; esac
      case "$w" in OVER) fail "cost rule: OVER BUDGET after all cuts (see the COST RULE line above; the run goes on)" ;; esac
    done < <(cost_plan "$((SECONDS - START))" "$d" "$left" "$(later_stages)" "$(break_saving)")
  fi
done
run resolve_summary $PY -W ignore r2_resolve.py summarise "$RES"
mark 5

# ---- 5b. registry check E6 (R2-PLACEHOLDER CLI, P5): frame of 100 S0 releases per ecosystem 2012-2016, endpoints, check
$PY - <<'EOF' > "$RO/regcheck_releases.log" 2>&1 || fail "regcheck releases csv"
import duckdb, os
pq = os.environ.get("P18_DATA", "/data") + "/pq"
duckdb.connect().execute(f"""COPY (SELECT eco, package, version, substr(time, 1, 10) t FROM '{pq}/s0_releases.parquet'
  WHERE time >= '2012-01-01' AND time < '2017-01-01') TO 'out/r2/regcheck_releases.csv' (HEADER, DELIMITER ',')""")
EOF
run regcheck_frame $PY -W ignore r2_regcheck.py frame out/r2/regcheck_releases.csv out/r2/regcheck_frame.csv
run regcheck_endpoints $PY -W ignore r2_regcheck.py verify-endpoints --out out/r2/regcheck_endpoints.json
run regcheck_check $PY -W ignore r2_regcheck.py check out/r2/regcheck_frame.csv out/r2/regcheck.json --endpoints out/r2/regcheck_endpoints.json

# ---- 6. container runs: E1 tie sensitivity (20 shuffles), E4 GraphML/Gini wording test (r2_orignb.sh, container python:3.5)
run orignb_r2 bash r2_orignb.sh all
run shuffle_collect $PY -W ignore r2_repro.py shuffle-runs collect out/r2/shuffle out/r2/shuffle_ranges.json
mark 6

# ---- 6b. E2/E3 (R2-PLACEHOLDER CLI, P6): parse the rerun, classify, tie search for the deviating fields, classify again
# E2 is driven by the FROZEN R1 deviating fields (results/r1.json r1d.lists['5'], 75), not by the preliminary classification:
# `e2-plan` lists them, searches the ones whose rerun class is `cause not verified` or `not printed` (identical/rounding have a
# known cause), and fails when a frozen field is not a field of the targets or is missing from the classification. tie-search
# runs the field-local evaluator of r2_tiefast.py in a supervised worker; a hit is replayed through the original path (analyze.run)
# in a child killed at the deadline. R2_E2_BUDGET_S is the monotonic wall-clock budget per field, covering construction, evaluations
# and replay (PLAN deviation, said in the paper): exhausted -> `cause not verified (budget: k orderings tried)`, during a replay
# `budget during replay` (witness unverified); R2_E2_INIT_BUDGET_S bounds the initialization of an ecosystem (recorded result).
# Concurrency: the six small ecosystems run side by side, at most R2_E2_JOBS at a time (default 3), then npm alone (memory: the
# month cache is bounded by R2_E2_CACHE_GB per worker, DuckDB by P18_MEM; the workers record their peak RSS in the outputs).
# Explicit pids: a bare wait can hang. Stale outputs of an earlier attempt are removed first; each worker's exit status is checked;
# classification needs exactly one terminal result per planned field and fails on missing or partial outputs.
# every E2 input and output starts fresh (nothing of an earlier attempt can be read); the plan needs a successful parse AND a
# successful preliminary classification; R2_E2_JOBS must be a positive integer (e2_jobs, r2_cost.sh).
rm -f out/r2/parsed_rerun.json out/r2/e2_plan.json out/r2/classify_noties.json out/r2/classify.json out/r2/tie_search_*.json
E2_JOBS=$(e2_jobs)
[ "$E2_JOBS" = "${R2_E2_JOBS:-3}" ] || log "NOTE: R2_E2_JOBS='${R2_E2_JOBS:-}' is not a positive integer; using $E2_JOBS"
if run parse_rerun $PY -W ignore r2_repro.py parse-rerun out/r1/orignb out/r2/parsed_rerun.json &&
   run classify_noties $PY -W ignore r2_repro.py classify out/r2/parsed_rerun.json out/r2/classify_noties.json &&
   run e2_plan $PY -W ignore r2_repro.py e2-plan ../../results/r1.json out/r2/classify_noties.json out/r2/e2_plan.json \
     --parsed out/r2/parsed_rerun.json; then
  E2_BAD=0; live=""
  tie_start() {  # tie_start <ecosystem> <P18_MEM>: one worker per ecosystem, its pid appended to $live
    run tie_$1 env P18_MEM=$2 $PY -W ignore r2_repro.py tie-search "$P18_DATA/pq" $1 out/r2/e2_plan.json out/r2/tie_search_$1.json \
        --seed 18 --budget-s "${R2_E2_BUDGET_S:-180}" --init-budget-s "${R2_E2_INIT_BUDGET_S:-1800}" --grace-s "${R2_E2_GRACE_S:-60}" &
    live="$live $!"
  }
  for e in $SMALL; do
    while [ "$(echo $live | wc -w)" -ge "$E2_JOBS" ]; do
      read -r first rest <<< "$live"; wait "$first" || E2_BAD=1; live="$rest"
    done
    tie_start $e "${R2_E2_SMALL_MEM:-4GB}"
  done
  for p in $live; do wait "$p" || E2_BAD=1; done
  live=""
  tie_start npm "${R2_E2_NPM_MEM:-14GB}"; for p in $live; do wait "$p" || E2_BAD=1; done
  if [ $E2_BAD = 0 ]; then
    run classify_ties $PY -W ignore r2_repro.py classify out/r2/parsed_rerun.json out/r2/classify.json --plan out/r2/e2_plan.json \
        --ties $(for e in $ALL; do echo out/r2/tie_search_$e.json; done)
  else
    fail "E2: a tie-search worker exited nonzero; classification (classify.json) not produced"
  fi
else
  fail "E2 not run: parse, preliminary classification or plan from the frozen deviating fields failed (see the FAILED lines above); no classify.json"
fi
mark 6b

# ---- 7. R2 results (the gate is read from the stored gate file). R2_BREAK_B is the break-test replicate count the cost rule may
#         cut (9,999 -> 1,999); results_r2.py takes it as --break-b (writes the `breaks` block of results/r2.json)
export R2_BREAK_B=${R2_BREAK_B:-9999}
run results_r2 $PY -W ignore results_r2.py out ../../results/r2.json --gate ../../results/r2_gate.json --no-gate-run --break-b "$R2_BREAK_B"
# C3 again, now with the cells whose single-window status differs between rgx and s2xo (results/r2.json comparisons.registry)
for e in cargo cran; do
  run reg_compare_final_$e $PY -W ignore r2_registry.py compare $e --results ../../results/r2.json
done
mark 7

# ---- 8. export (R2.G) and rebuild test: hashes of s2x, s2xo, s2xro at every 12th month and the pre and post dates, written
#         from the r2 blocks; the rebuild runs on the deposit files only (a fresh container is the caller's wrapper of this line)
run export $PY -W ignore r2_export.py export out/r2/deposit
$PY - <<'EOF' > "$RO/server_hashes.log" 2>&1 || fail "server hashes"
import json
H, V = {}, {}
for cfg in ("s2x", "s2xo", "s2xro"):
    for e in ("cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"):
        try:
            d = json.load(open(f"out/{cfg}/{e}.json"))
        except OSError:
            continue
        sh = (d.get("r2") or {}).get("snapshot_hash") or {}
        for m, x in sh.items():
            H.setdefault(cfg, {}).setdefault(e, {})[m + "-01"] = x["sha256"]
            V.setdefault(cfg, {}).setdefault(e, {})[m + "-01"] = {"vcount": x["vcount"], "ecount": d["months"][m]["ecount"], "edges": x["ecount"]}
json.dump({"hashes": H, "values": V}, open("out/r2/server_hashes.json", "w"), indent=1)
print({c: {e: len(v) for e, v in p.items()} for c, p in H.items()})
EOF
# R2.G test (2): the S2-only R2 numbers of this run (server side), then the same recomputed from the deposit alone; the rebuild
# FAILS when anything required is missing (all three configurations of all seven ecosystems, the dates, test (2))
run s2_values $PY -W ignore r2_export.py s2-values ../../results/r2.json out out/r2/s2_values_server.json
$PY - <<'EOF' > "$RO/server_values_merge.log" 2>&1 || fail "server values merge"
import json
H = json.load(open("out/r2/server_hashes.json"))
H["recomputed"] = json.load(open("out/r2/s2_values_server.json"))
json.dump(H, open("out/r2/server_hashes.json", "w"), indent=1)
print("recomputed labels:", len(H["recomputed"]))
EOF
# The recomputation runs from a FRESH copy of the committed code (git archive of HEAD:analysis/code into an empty folder), in an
# empty work dir, with a minimal explicit environment (r2_export.clean_env: PATH and P18_* only) and exactly these frozen inputs:
# the deposit, out/r1/cutoff.json, results/r1.json, results/r2_gate.json (see the recompute docstring). The same break-test B as
# step 7 (R2_BREAK_B). The archive is the commit this run executes: no git, or a working tree under analysis/code that differs from
# HEAD, FAILS the step (never a silent fallback to the working tree). The rebuilt-values file and the report of an earlier run are
# removed first, and `rebuild` runs only when `recompute` exited 0. A true clean-machine rebuild (fresh container, only the
# deposit and the tagged code) is Stage 4 acceptance item 4, not this step (this step runs under the host Python).
rm -f out/r2/s2_values_rebuilt.json out/r2/rebuild_report.json
rm -rf "$RO/code_archive"; mkdir -p "$RO/code_archive"
if git diff --quiet HEAD -- . 2>/dev/null && git archive --format=tar HEAD:analysis/code 2>/dev/null | tar -x -C "$RO/code_archive"    && [ -f "$RO/code_archive/r2_export.py" ]; then
  git rev-parse HEAD > "$RO/code_revision.txt"
  if run recompute $PY -W ignore "$RO/code_archive/r2_export.py" recompute out/r2/deposit out/r2/rebuild_work --out out/r2/s2_values_rebuilt.json       --r1-out out/r1 --r1-json ../../results/r1.json --gate ../../results/r2_gate.json --break-b "$R2_BREAK_B"; then
    run rebuild $PY -W ignore r2_export.py rebuild out/r2/deposit out/r2/server_hashes.json --report out/r2/rebuild_report.json         --recomputed out/r2/s2_values_rebuilt.json --cutoff out/r1/cutoff.json
  else
    fail "rebuild not run: recompute failed"
  fi
else
  fail "recompute not run: no git archive of HEAD, or analysis/code differs from HEAD"
fi
mark 8

# ---- 9. manifest of everything to pull: written after the last log line; R2_DONE (written last) is not in it
kill $MEMPID 2>/dev/null
nf=$( [ -f run_out/R2_FAILURES ] && wc -l < run_out/R2_FAILURES || echo 0 )
log "R2 finished, failures: $nf"
find out ../../results run_out -type f ! -name MANIFEST_R2.sha256 ! -name R2_DONE -print0 | sort -z | xargs -0 sha256sum > MANIFEST_R2.sha256
cp MANIFEST_R2.sha256 "$RO/"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) failures=$nf" > run_out/R2_DONE
