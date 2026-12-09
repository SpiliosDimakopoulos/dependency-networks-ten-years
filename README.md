# Dependency networks ten years on

Code, frozen analysis plan and results for the paper *Which findings about package dependency networks survive a change of
snapshot, of data provider, and nine years? A replication and extension of Decan, Mens and Grosjean (2019)* (submitted).

The study (1) reproduces the published numbers of Decan, Mens and Grosjean (2019, Empirical Software Engineering 24:381-416)
from their replication package, (2) recomputes every summary for the same 2012-2016 window from Libraries.io open data 1.6.0
and from the Ecosyste.ms packages dump of 5 February 2026, and (3) extends the measures to June 2025 with persistence rules
fixed before any new estimate.

## Reproduce

```bash
bash reproduce.sh
```

This needs Linux, Python 3.11+, root for `apt` (postgresql-client-16, pigz, mawk), about 250 GB free disk under `/data`
and 32 GB RAM; it takes several hours. The script downloads the three sources, extracts them, runs all
analysis configurations, writes `code/results/results.json` and the figures, then diffs the new results file against the
published one.

## Files

| Path | What |
|---|---|
| `PLAN-frozen.md`, `FREEZE.md` | The plan exactly as frozen, with the commit identifier, date and SHA-256 of the freeze and the list of later plan commits |
| `PLAN.md` | Analysis plan, frozen at git tag `plan-frozen-2026-12-09` of the paper repository before any S1/S2 estimate; one dated, labelled exploratory amendment at the end |
| `code/extract.py` | Download and extraction of S0 (Zenodo 1109685), S1 (Zenodo 3626071) and S2 (data.ecosyste.ms) to Parquet |
| `code/p18lib.py`, `code/analyze.py` | Port of the original Python 2 notebooks and helpers to current Python and DuckDB; one analysis per source configuration and ecosystem |
| `code/repro_check.py`, `code/orig_targets.json`, `code/build_targets.py` | RQ-A: comparison with the 805 numbers printed in the original notebooks |
| `code/rq1_ties.py` | Release-time ties that explain the RQ-A deviations |
| `code/audit.py` | RQ-B coverage audit |
| `code/results.py` | Builds `results/results.json`; every number in the paper is a key of this file |
| `code/tables.py`, `code/figures.py` | Tables 3-4 and Figures 1-3 |
| `code/diag_bursts.py` | Exploratory burst diagnostic (plan amendment) |
| `results/` | Published `results.json`, `audit.json`, `rq1_ties.json` |
| `outputs/` | Per-configuration, per-ecosystem analysis outputs (monthly series and summaries) |
| `pilot/` | Load-only pilot counts seen before the plan was frozen |

Source data are not redistributed. S0 is CC BY-NC-SA 4.0; S1 and S2 are CC BY-SA 4.0.

## Licence

Code: MIT. Derived results and figures: CC BY-NC-SA 4.0 (see `LICENSE`).

AI use: Claude Opus 5.5 (Anthropic) was used for brainstorming, writing and debugging code, and technical writing; OpenAI GPT was used for review.
