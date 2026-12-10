#!/bin/bash
export P18_DATA=/data P18_OUT=smoke
mkdir -p smoke_out smoke
PY=.venv/bin/python
( P18_PROCS=2 P18_MEM=5GB $PY -W ignore analyze.py s2w cargo > smoke_out/s2w_cargo.log 2>&1; echo "s2w cargo exit $?" ) &
( P18_PROCS=2 P18_MEM=5GB $PY -W ignore analyze.py s2m nuget > smoke_out/s2m_nuget.log 2>&1; echo "s2m nuget exit $?" ) &
( P18_PROCS=2 P18_MEM=4GB $PY -W ignore analyze.py s2xa cargo > smoke_out/s2xa_cargo.log 2>&1; echo "s2xa cargo exit $?" ) &
( P18_PROCS=4 P18_MEM=14GB $PY -W ignore analyze.py s2s npm > smoke_out/s2s_npm.log 2>&1; echo "s2s npm exit $?" ) &
wait $(jobs -p)
