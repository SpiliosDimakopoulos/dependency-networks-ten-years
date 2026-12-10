# Dependency networks ten years on

Code, analysis plan and results for the paper *What survives of a dependency-network study once data artefacts are
controlled? A replication and extension of Decan, Mens and Grosjean (2019) to 2025* (submitted to Empirical Software
Engineering).

The study (1) reproduces the published numbers of Decan, Mens and Grosjean (2019, Empirical Software Engineering
24:381-416) from their replication package (730 of the 805 numbers printed in the original notebooks match), (2) recomputes every summary for the same 2012-2016 window from
Libraries.io open data 1.6.0 and from the Ecosyste.ms packages dump of 5 February 2026, and (3) extends the measures to
June 2025. The rules of the planned analysis were committed and tagged in the author's repository before any new
estimate (`plan-frozen-2026-12-09`); the analyses added after review (Amendment R1) were committed and tagged before
they ran (`plan-R1-2026-12-10`). `FREEZE.md` records the commits, dates and hashes of these tags; the tags themselves are in the private paper
repository and are not published here.

## Reproduce

```bash
bash reproduce.sh
```

This needs Linux, Python 3.11+, root for `apt` (postgresql-client-16, pigz, mawk), Docker (the original notebooks are
rerun in a `python:3.5` container), internet access, about 250 GB free disk under `/data` and 32 GB RAM; it takes most of
a day on 16 cores. The script moves the published outputs to `published/`, downloads the three sources, runs the planned
analysis and Amendment R1 in a clean output tree, rebuilds the derived numbers and the figures, and writes
`reproduce-diff.txt`: the planned results file is compared byte for byte, the other results files and every published
per-configuration and R1 output file value by value, and step failures are counted. It exits with status 0 only when no
step failed and nothing differs. The resolved-tree calibration queries the live deps.dev service, so those values can
drift as the service changes; they are reported separately as drift. The figures are rebuilt from
`results/results_paper.json` and are not compared byte for byte. `RESUME=1 bash reproduce.sh` continues an interrupted
run.

## Layout

| Path | What |
|---|---|
| `PLAN.md` | Analysis plan: the frozen planned analysis, then the dated amendments (the last one is R1) |
| `PLAN-frozen.md`, `FREEZE.md` | The plan as frozen; records (commit, date, SHA-256) of the freeze tag and of the R1 tag, and the list of later plan commits |
| `analysis/code/extract.py` | Download and extraction of S0 (Zenodo 1109685), S1 (Zenodo 3626071) and S2 (data.ecosyste.ms) to Parquet |
| `analysis/code/p18lib.py`, `analyze.py` | Port of the original notebooks (Python 3.5) to current Python and DuckDB; one run per source configuration and ecosystem |
| `analysis/code/repro_check.py`, `orig_targets.json`, `build_targets.py`, `rq1_ties.py` | Reproduction check of the 805 numbers printed in the original notebooks (730 match), and the release-time ties behind the deviations |
| `analysis/code/audit.py` | Coverage audit of the later sources for the original window |
| `analysis/code/results.py` | Planned results, `results/results.json` |
| `analysis/code/run_pilot.sh`, `run_analysis.sh` | Planned analysis, in order |
| `analysis/code/run_r1.sh` | Amendment R1, in order: mass-dependency rule, coverage screen, added configurations, determinism check, extras, deps.dev, original notebooks |
| `analysis/code/r1_*.py`, `r1_orignb.sh`, `results_r1.py` | The R1 steps; `results_r1.py` writes `results/r1.json` |
| `analysis/code/results_paper.py` | Counts and shares quoted in the text, `results/results_paper.json`, and the appendix table |
| `analysis/code/tables.py`, `figures.py` | Tables and Figures 1-4 |
| `analysis/code/tests/` | Unit and fixture tests of the R1 code, and the byte test of the planned configurations |
| `results/` | `results.json` (planned), `r1.json` (R1), `results_with_r1.json` (both), `results_paper.json` (both plus the derived counts), `audit.json`, `rq1_ties.json` |
| `analysis/out/` | Per-configuration, per-ecosystem outputs (monthly series and summaries); `analysis/out/r1/` holds the R1 outputs |
| `analysis/pilot/` | Load-only pilot counts seen before the plan was frozen |
| `figures/` | Figures 1-4 of the paper |

Every number in the paper is a value of `results/results_paper.json`.

Source data are not redistributed: S0 is CC BY-NC-SA 4.0; S1 and S2 are CC BY-SA 4.0. The original notebooks are part of
S0; `reproduce.sh` reads them from the download.

## Licence

Code: MIT. Derived results and figures: CC BY-NC-SA 4.0 (see `LICENSE`).

AI use: Claude Opus 5.5 (Anthropic) was used for brainstorming, writing and debugging code, and technical writing; OpenAI GPT was used for review.
