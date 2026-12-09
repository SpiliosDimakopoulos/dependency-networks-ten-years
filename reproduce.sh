#!/bin/bash
# Regenerates the numbers and figures of the paper from the three public sources.
# Linux (tested on Ubuntu 24.04), Python 3.11+, root for apt (postgresql-client-16, pigz, mawk),
# ~250 GB free under /data, 32 GB RAM. Several hours.
set -euo pipefail
cd "$(dirname "$0")/code"
[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt matplotlib; }
bash run_pilot.sh        # download S0, S1, S2, extract to Parquet, load-only counts
bash run_analysis.sh     # all configurations, reproduction check, audit, results.json
.venv/bin/python figures.py out results/results.json ../figures
diff <(.venv/bin/python -c "import json;print(json.dumps(json.load(open('results/results.json')),sort_keys=True,indent=0))") \
     <(.venv/bin/python -c "import json;print(json.dumps(json.load(open('../results/results.json')),sort_keys=True,indent=0))") \
  > ../reproduce-diff.txt && echo "results.json identical to the published one" || echo "differences listed in reproduce-diff.txt"
