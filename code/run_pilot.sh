#!/bin/bash
# Paper 18 pilot on a burst server: tools, extraction of the three sources, counts only.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive P18_DATA=/data
mkdir -p /data pilot_out
if ! command -v pg_restore >/dev/null || ! command -v pigz >/dev/null || ! command -v mawk >/dev/null; then
  apt-get -qq update && apt-get -qq install -y postgresql-client-16 pigz mawk >/dev/null
fi
pg_restore --version; df -h /data | tail -1; nproc; free -g | head -2
PY=.venv/bin/python; [ -x $PY ] || PY=python3
$PY extract.py s0 > pilot_out/extract_s0.log 2>&1
$PY extract.py s1 > pilot_out/extract_s1.log 2>&1 & p1=$!
$PY extract.py s2 > pilot_out/extract_s2.log 2>&1 & p2=$!
rc=0; wait $p1 || rc=1; wait $p2 || rc=2
tail -3 pilot_out/extract_s1.log pilot_out/extract_s2.log
[ $rc -eq 0 ] || { echo "extract failed rc=$rc"; exit 1; }
ls -la /data/pq; df -h /data | tail -1
$PY pilot_counts.py > pilot_out/pilot_counts.log 2>&1 || { tail -30 pilot_out/pilot_counts.log; exit 1; }
tail -40 pilot_out/pilot_counts.log
