#!/bin/bash
# One command that regenerates every number and figure of the paper from the three public sources.
# Needs Linux (tested on Ubuntu 24.04), Python 3.11+, root for apt (postgresql-client-16, pigz, mawk),
# about 250 GB free disk under $P18_DATA (default /data) and 32 GB RAM. Takes several hours.
set -euo pipefail
cd "$(dirname "$0")/code"
[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt matplotlib; }
bash run_pilot.sh        # downloads S0, S1, S2 and extracts them to Parquet; load-only counts
bash run_analysis.sh     # every analysis configuration, reproduction check, audit, results/results.json
.venv/bin/python figures.py out results/results.json ../figures
diff <(.venv/bin/python -c "import json;print(json.dumps(json.load(open('results/results.json')),sort_keys=True,indent=0))") \
     <(.venv/bin/python -c "import json;print(json.dumps(json.load(open('../results/results.json')),sort_keys=True,indent=0))") \
  > ../reproduce-diff.txt && echo "results.json identical to the published one" || echo "differences listed in reproduce-diff.txt"
