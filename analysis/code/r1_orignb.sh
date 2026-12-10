#!/bin/bash
# Amendment R1.D: run the two original notebooks unchanged, from the Zenodo package (S0 zip), in a Docker python:3.5
# container with the package's pinned requirements.txt; cells executed in order with nbconvert, no cell timeout, 8 h for the run (environment build not counted).
# usage: bash r1_orignb.sh          (needs $P18_DATA/s0.zip from extract.py s0; writes out/r1/orignb/)
# Never fails the caller: always exits 0 and writes out/r1/orignb/status.json. Compare with r1_nbcompare.py afterwards.
set -u
D=${P18_DATA:-/data}
OUT=$(pwd)/${P18_OUT:-out}/r1/orignb
W=$D/orignb_work
mkdir -p "$OUT"
LOG=$OUT/build.log
status() {  # status <stage> <ok|failed> <message>
  printf '{"stage": "%s", "result": "%s", "message": "%s", "finished_utc": "%s"}\n' "$1" "$2" "$3" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$OUT/status.json"
}
rm -f "$OUT"/*.executed.ipynb "$OUT/nb_status.txt" "$OUT/pip_freeze.txt"  # nothing stale survives a failed rerun
status start running ""
(
  set -e
  [ -s "$D/s0.zip" ] || { echo "no $D/s0.zip"; exit 11; }
  sha256sum "$D/s0.zip"
  if ! command -v docker >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get -qq update && apt-get -qq install -y docker.io >/dev/null
    systemctl start docker 2>/dev/null || service docker start || true
  fi
  docker --version
  rm -rf "$W"; mkdir -p "$W"
  (cd "$W" && python3 -m zipfile -e "$D/s0.zip" .)
  NB=$(dirname "$(find "$W" -name 'Graphs metrics.ipynb' | head -1)")
  PKG=$(dirname "$NB")
  echo "package dir: $PKG"
  ls "$PKG"
  # pinned environment; the image digest is logged so the run can be repeated
  docker pull -q python:3.5
  docker image inspect --format '{{index .RepoDigests 0}}' python:3.5
  # environment built first (outside the 8 h): pinned requirements installed into a committed image
  docker rm -f p18nb_env >/dev/null 2>&1 || true
  # build toolchain only (stage 2, 2026-12-10; the requirements file and the notebooks are untouched):
  # - python-igraph 0.7.1.post6 compiles against a system igraph C core 0.7.1; its setup.py fallback downloads the core from
  #   igraph.org nightlies, which no longer exist -> Debian buster's libigraph0-dev 0.7.1 (archive.debian.org) via pkg-config
  # - MarkupSafe 1.0's setup.py imports setuptools.Feature, removed in setuptools 46 -> setuptools<46 before the install
  docker run --name p18nb_env -v "$PKG":/pkg:ro python:3.5 bash -c '
    set -e; python --version
    echo "deb http://archive.debian.org/debian buster main" > /etc/apt/sources.list
    apt-get -o Acquire::Check-Valid-Until=false -qq update >&2
    apt-get install -y -qq libigraph0-dev pkg-config >/dev/null; echo "igraph C core $(pkg-config --modversion igraph)" >&2
    pip install -q "setuptools<46" >&2
    pip install -q --no-cache-dir -r /pkg/requirements.txt; pip freeze' > "$OUT/pip_freeze.txt"
  docker commit p18nb_env p18nb:env >/dev/null
  docker rm p18nb_env >/dev/null
  echo "environment built $(date -u +%H:%M:%S)"
  set +e
  # the run: both notebooks, 8 h in all; the container is killed (not only the client) at the limit
  : > "$OUT/nb_status.txt"
  START=$(date +%s)
  for nb in "Graphs metrics" "Ecosystem activity"; do
    LEFT=$(( 8 * 3600 - ($(date +%s) - START) ))
    if [ $LEFT -le 0 ]; then echo "$nb|124|not started: 8 h used" >> "$OUT/nb_status.txt"; continue; fi
    echo "== $nb $(date -u +%H:%M:%S), ${LEFT}s left"
    docker rm -f p18nb_run >/dev/null 2>&1 || true
    timeout "${LEFT}s" docker run --name p18nb_run -v "$PKG":/pkg -v "$OUT":/out -w /pkg/notebooks p18nb:env       jupyter nbconvert --to notebook --execute --allow-errors --ExecutePreprocessor.timeout=-1         --ExecutePreprocessor.kernel_name=python3 --output-dir /out --output "$nb.executed" "$nb.ipynb"
    r=$?
    [ $r -eq 124 ] && docker kill p18nb_run >/dev/null 2>&1
    docker rm -f p18nb_run >/dev/null 2>&1
    # --allow-errors: a cell error does not fail nbconvert; cell errors are classed per cell by r1_nbcompare.py
    echo "$nb|$r|$([ -s "$OUT/$nb.executed.ipynb" ] && echo executed || echo 'no output')" >> "$OUT/nb_status.txt"
    echo "$nb rc=$r"
  done
  rc=0; grep -qv '|0|executed$' "$OUT/nb_status.txt" && rc=12
  grep -q '|124|' "$OUT/nb_status.txt" && rc=124
  echo "docker rc=$rc"
  exit $rc
) > "$LOG" 2>&1
rc=$?
if [ $rc -eq 0 ]; then status run ok ""; elif [ $rc -eq 124 ]; then status run failed "8 h timeout"
else status run failed "exit $rc, see build.log"; fi
exit 0
