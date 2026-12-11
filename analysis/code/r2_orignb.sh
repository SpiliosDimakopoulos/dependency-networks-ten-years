#!/bin/bash
# Amendment R2.E, container steps of the reproduction, modelled on r1_orignb.sh (same image python:3.5, same pinned
# requirements.txt of the Zenodo package, same build toolchain fixes, same notebooks and nbconvert call).
#   E1 tie sensitivity: the original notebooks on the S0 data with the release table's rows (packages.csv.gz of every
#      ecosystem) in a random order, seeds 1-20 (SEEDS="1 2 .." overrides); per seed the two notebooks are executed and
#      dumped (r1_nbcompare.py format) to out/r2/shuffle/seed_NN/nb_graphs.txt, nb_activity.txt. The graph cache of the
#      package (graphs/) is not copied, so every graph is rebuilt from the shuffled rows. Afterwards:
#      python r2_repro.py shuffle-runs collect out/r2/shuffle out/r2/shuffle_ranges.json
#   E4 wording test: one graph built with the original helpers, written to GraphML (write_graphmlz) and read back with the
#      pinned python-igraph 0.7.1; the original gini() (as called in the graphs notebook: gini of the in-degrees of nodes
#      with in > 0, normalised) is run on both; -> out/r2/e4_graphml_gini.json
# usage: bash r2_orignb.sh e1|e4|all        (needs $P18_DATA/s0.zip; run on the server; PY=python3 interpreter with pandas)
# Never fails the caller: always exits 0 and writes out/r2/orignb_status.json.
set -u
MODE=${1:-all}
D=${P18_DATA:-/data}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${PY:-python3}
OUT=$(pwd)/${P18_OUT:-out}/r2
SHUF=$OUT/shuffle
W=$D/orignb_work_r2
SEEDS=${SEEDS:-$(seq 1 20)}
RUN_LIMIT=${RUN_LIMIT:-$((8 * 3600))}   # per run (per seed, both notebooks); R2-AMBIGUOUS: the plan gives no time limit for E1
mkdir -p "$OUT" "$SHUF"
LOG=$OUT/orignb_r2.log
status() { printf '{"stage": "%s", "result": "%s", "message": "%s", "finished_utc": "%s"}\n' "$1" "$2" "$3" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$OUT/orignb_status.json"; }
status start running ""
(
  set -e
  [ -s "$D/s0.zip" ] || { echo "no $D/s0.zip"; exit 11; }
  sha256sum "$D/s0.zip"
  command -v docker >/dev/null || { echo "no docker"; exit 13; }
  docker --version
  rm -rf "$W"; mkdir -p "$W"
  (cd "$W" && python3 -m zipfile -e "$D/s0.zip" .)
  NB=$(dirname "$(find "$W" -name 'Graphs metrics.ipynb' | head -1)")
  PKG=$(dirname "$NB")
  echo "package dir: $PKG"
  docker pull -q python:3.5
  docker image inspect --format '{{index .RepoDigests 0}}' python:3.5
  # environment: the image of the R1 run if present, else built the same way as r1_orignb.sh (build toolchain only)
  if ! docker image inspect p18nb:env >/dev/null 2>&1; then
    docker rm -f p18nb_env >/dev/null 2>&1 || true
    docker run --name p18nb_env -v "$PKG":/pkg:ro python:3.5 bash -c '
      set -e; python --version
      echo "deb http://archive.debian.org/debian buster main" > /etc/apt/sources.list
      apt-get -o Acquire::Check-Valid-Until=false -qq update >&2
      apt-get install -y -qq libigraph0-dev pkg-config >/dev/null; echo "igraph C core $(pkg-config --modversion igraph)" >&2
      pip install -q "setuptools<46" >&2
      pip install -q --no-cache-dir -r /pkg/requirements.txt; pip freeze' > "$OUT/pip_freeze.txt"
    docker commit p18nb_env p18nb:env >/dev/null
    docker rm p18nb_env >/dev/null
  fi
  echo "environment ready $(date -u +%H:%M:%S)"
  set +e
  nfail=0
  if [ "$MODE" = e1 ] || [ "$MODE" = all ]; then
    # R2.1: the seeds are independent and each runs on one core, so E1_JOBS seeds run at once (own work copy, own container
    # name, own log $SD/seed.log); the outputs per seed are the same as in a sequential run. Default 3 (one seed's container
    # peaked at 6.9 GB on the S0 data in the server probe of 2026-12-11; 30.6 GB usable on cpx62).
    case "${E1_JOBS:-3}" in [1-9]|1[0-6]) J=${E1_JOBS:-3} ;; *) J=3 ;; esac      # 1-16, else 3
    run_seed() {  # run_seed <seed>: shuffle a hard-linked copy of the package, run both notebooks, dump; prints to $SD/seed.log
      local s=$1 SD T f e START LEFT nb r
      SD=$SHUF/seed_$(printf %02d "$s"); mkdir -p "$SD"
      if [ -s "$SD/nb_graphs.txt" ] && [ -s "$SD/nb_activity.txt" ]; then echo "seed $s done already"; return 0; fi
      rm -f "$SD"/nb_*.txt "$SD/status.txt"          # never mix a dump of an earlier attempt with this one
      T=$W/shuf_$s
      rm -rf "$T"
      cp -al "$PKG" "$T" && rm -rf "$T/graphs" && mkdir "$T/graphs"         || { echo "seed $s: setup failed" | tee -a "$SD/status.txt"; rm -rf "$T"; return 1; }   # hard links: no data copy
      # (R2.1 fix: the empty graphs/ must exist, helpers.load_graph saves each rebuilt graph with a parent-less mkdir)
      for e in cargo cpan cran npm nuget packagist rubygems; do
        f=$T/data/$e/packages.csv.gz
        [ -f "$f" ] || { echo "seed $s: no $f"; continue; }
        rm -f "$f.new"; $PY "$HERE/r2_repro.py" shuffle-runs shuffle "$PKG/data/$e/packages.csv.gz" "$f.new" --seed "$s"           && rm -f "$f" && mv "$f.new" "$f"           || { echo "seed $s: shuffle of $e failed, notebooks not run" | tee -a "$SD/status.txt"; rm -rf "$T"; return 1; }
          # rm first: the hard link to the original is never written; an unshuffled table never reaches the notebooks
      done
      START=$(date +%s)
      for nb in "Graphs metrics" "Ecosystem activity"; do
        LEFT=$(( RUN_LIMIT - ($(date +%s) - START) ))
        [ $LEFT -le 0 ] && { echo "seed $s $nb: not started, limit used" >> "$SD/status.txt"; continue; }
        docker rm -f "p18nb_run_$s" >/dev/null 2>&1
        timeout -k 60 "${LEFT}s" docker run --name "p18nb_run_$s" -v "$T":/pkg -v "$SD":/out -w /pkg/notebooks p18nb:env           jupyter nbconvert --to notebook --execute --allow-errors --ExecutePreprocessor.timeout=-1             --ExecutePreprocessor.kernel_name=python3 --output-dir /out --output "$nb.executed" "$nb.ipynb"
        r=$?
        { [ $r -eq 124 ] || [ $r -eq 137 ]; } && docker kill "p18nb_run_$s" >/dev/null 2>&1
        docker rm -f "p18nb_run_$s" >/dev/null 2>&1
        echo "$nb|$r" >> "$SD/status.txt"
      done
      # dump in the saved-dump format (r1_nbcompare.py also writes its compare files into $SD; harmless), drop the notebooks
      $PY "$HERE/r1_nbcompare.py" "$SD" "$HERE/../../sources/original" "$SD" > "$SD/nbcompare.log" 2>&1
      rm -f "$SD"/*.executed.ipynb
      rm -rf "$T"
      echo "seed $s finished $(date -u +%H:%M:%S)"
    }
    echo "E1: seeds $(echo $SEEDS), $J at a time, start $(date -u +%H:%M:%S)"
    pids=""
    for s in $SEEDS; do
      while [ "$(jobs -rp | wc -l)" -ge "$J" ]; do sleep 5; done
      mkdir -p "$SHUF/seed_$(printf %02d "$s")"
      run_seed "$s" > "$SHUF/seed_$(printf %02d "$s")/seed.log" 2>&1 &
      pids="$pids $!"
    done
    for p in $pids; do wait "$p"; done          # explicit pids (a bare wait can hang on other children)
    for s in $SEEDS; do
      SD=$SHUF/seed_$(printf %02d "$s"); tail -1 "$SD/seed.log"
      [ -s "$SD/nb_graphs.txt" ] && [ -s "$SD/nb_activity.txt" ] || nfail=$((nfail + 1))
    done
    echo "E1 seeds with a missing dump: $nfail"
  fi
  if [ "$MODE" = e4 ] || [ "$MODE" = all ]; then
    cat > "$OUT/e4_graphml_gini.py" <<'PYEOF'
import json, sys, traceback
sys.path.insert(0, "/pkg")
import numpy, pandas, igraph
import helpers
res = {"numpy": numpy.__version__, "pandas": pandas.__version__, "igraph": igraph.__version__}
def gini_of(graph):
    """As in the graphs notebook: gini of the 'in' values of the nodes with in > 0, normalised."""
    nodes_in = numpy.asarray(graph.vs.select(in_gt=0)['in'])
    return {"dtype": str(nodes_in.dtype), "n": int(len(nodes_in)),
            "gini_normalised": helpers.gini(nodes_in) / (1 - (1 / len(nodes_in)))}
try:
    pk, dp = helpers.load_data("cran")
    pk, dp = helpers.create_snapshot(pk, dp, "2016-01-01")
    g = helpers.create_graph(pk, dp)
    res["in_attr_type_built"] = type(g.vs[0]["in"]).__name__
    res["built"] = gini_of(g)
    g.write_graphmlz("/out/e4_test.graphml.gz")
    g2 = igraph.read("/out/e4_test.graphml.gz", format="graphmlz")
    res["in_attr_type_read"] = type(g2.vs[0]["in"]).__name__
    res["same_in_values"] = [int(x) for x in g.vs["in"]] == [int(x) for x in g2.vs["in"]]
    try:
        res["read"] = gini_of(g2)
    except Exception:
        res["read"] = {"error": traceback.format_exc()[-1500:]}
except Exception:
    res["error"] = traceback.format_exc()[-3000:]
json.dump(res, open("/out/e4_graphml_gini.json", "w"), indent=1, default=str)
print(json.dumps(res, default=str)[:1500])
PYEOF
    docker rm -f p18nb_e4 >/dev/null 2>&1
    timeout 3600s docker run --name p18nb_e4 -v "$PKG":/pkg:ro -v "$OUT":/out p18nb:env python /out/e4_graphml_gini.py
    echo "E4 rc=$?"
    docker rm -f p18nb_e4 >/dev/null 2>&1
  fi
  exit 0
) > "$LOG" 2>&1
rc=$?
if [ $rc -eq 0 ]; then status "$MODE" ok ""; else status "$MODE" failed "exit $rc, see orignb_r2.log"; fi
exit 0
