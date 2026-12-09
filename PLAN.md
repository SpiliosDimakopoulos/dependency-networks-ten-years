# Analysis plan (method step 6) — frozen BEFORE any new estimate

Status: FROZEN 2026-12-09 (`git tag plan-frozen-2026-12-09`); later changes only as dated amendments at the end

Paper: "Which findings about package dependency networks survive a change of snapshot, of data provider, and nine years?
A replication and extension of Decan, Mens and Grosjean (2019)". Target: Software Quality Journal (Original Paper).

## Already seen before freezing (honest list; nothing here is confirmatory)
- The saved outputs of the original notebooks (`sources/original/nb_*.txt`), parsed into `orig_targets.json` (the RQ1 targets).
- RQ1 port runs on S0 for cargo, cran, cpan (2026-12-09, PC): all 115 compared fields within tolerance except cargo
  `toplevel.max` (1002/1964 vs 1001/1964 packages in 2015-05; six cargo packages have two releases at the same second, and the
  original's unstable sort picks either). No S1 or S2 estimate of any finding has been computed or looked at.
- Pilot (counts only, see section Pilot): row counts, date ranges, dependency-kind values, version statuses, N per month, release
  and dependency-metadata coverage of S0 in S1/S2.

## Sources
- S0: original package, Zenodo 1109685 (Libraries.io export, data to April 2017), CC BY-NC-SA 4.0. Used to reproduce.
- S1: Libraries.io open data 1.6.0 (Zenodo 3626071, 2020-01-12), CC BY-SA 4.0. Same provider, later snapshot.
- S2: Ecosyste.ms packages dump 2026-02-05 (data.ecosyste.ms), CC BY-SA 4.0. Different provider (same maintainer lineage as
  Libraries.io: stated as a threat; S2 is "a later, separately collected database", not "independent").
- Ecosystems: cargo, cpan, cran, npm, nuget, packagist, rubygems (design constant: 7).

## Preprocessing (identical for all sources; frozen)
1. Releases: drop rows with missing package/version/time, time < 1980-01-01, and names/versions equal to a pandas-0.21 NA string
   (the original's read_csv turned them into NaN; e.g. the npm package "null"). npm: drop names starting with all-packages-,
   cool-, neat-, wowdude-.
2. Dependencies: keep runtime-equivalent kinds only (S0/S1: the original's Libraries.io kinds; S2: the mapping in section Pilot);
   keep rows whose (package, version) is a kept release and whose target name is a kept package of the same ecosystem; names are
   compared exactly (no case folding, no normalisation), as in the original. Constraints are not resolved (edge = package ->
   dependency name). A (package, version) listed k times multiplies its rows by k (original merge semantics).
3. Snapshot at month start D: each package's latest release by time with time <= D; its dependency rows; targets must exist at D.
4. Release-time ties: broken by version string order (the original's sort was unstable; documented, not corrected).
5. S1/S2 dates: S1 `Published Timestamp`; S2 `versions.published_at`. Versions without a date are dropped (share reported).

## Research questions and analyses
- RQ1 (reproduction): port run on S0 versus the saved outputs. Tolerance fixed now: counts exact; every other number within
  0.0005 absolute or 1e-5 relative (the printed precision); values printed with six significant digits (e.g. 1.07812e+06) within
  5e-6 relative. "Reproduced" = all fields within tolerance, or the deviation traced to a documented cause (ties above).
- RQ2 (same window, other data): S1 and S2 truncated at each ecosystem's S0 `to_date` (activity) and the same 61 monthly
  snapshots 2012-01..2017-01 (graphs), all summaries of RQ1 recomputed. Two variants: full population, and matched records
  (only releases whose (package, version) is in S0; snapshot 2017-01-01). Comparison per field: absolute difference for
  proportions/R2/indices, relative difference for counts. A conclusion-level disagreement is: (a) a proportion differs by more than
  0.05, (b) a count differs by more than 10%, (c) the better of lin-lin/lin-log flips with dR2 >= 0.01, (d) a trend changes sign.
- Coverage audit (precedes RQ2/RQ3 interpretation): per ecosystem x release year: share of S0 releases (<= 2016) matched in S1/S2
  by exact (package, version), share with same-day dates, share of S0 releases with dependency rows whose match also has rows; in
  S2, per ecosystem x year 2012-2025: share of versions with >= 1 dependency row and with a date. Stratified hand-check: per
  ecosystem up to 20 S0 releases with dependencies whose S2 match is missing or has none, checked against the live registry API
  (classes: registry still lists dependencies = provider miss; version gone = deletion; registry lists none = S0 artefact).
  An ecosystem-year is UNASSESSABLE for RQ3 when its share of versions with dependency rows is below half the median of that
  ecosystem's 2012-2016 years, or its share of dated versions is below 0.9.
- RQ3 (persistence, S2 only, fitted and evaluated within S2): pre window 2012-01..2017-01 (the original's), post window
  2017-01..2025-06 (main cutoff 2025-06-30; 2025-12-31 as sensitivity). Findings and decision rules below.

## RQ3 findings and decision rules (per ecosystem; frozen)
Growth form = the better of lin-lin and lin-log (exponential) by R2 on monthly values; a difference below 0.01 is a TIE.
| id | finding of the original | measure | persists if |
|---|---|---|---|
| F1 | packages grow, form per ecosystem | cumulative packages at month starts | same best form pre and post (tie = indeterminate) |
| F2 | dependencies grow | ecount per monthly snapshot | same best form; post slope > 0 |
| F3 | updates grow | monthly updates | same best form; post slope > 0 |
| F4 | a minority of packages makes most updates | share of updated packages making 80% of the year's updates, 2016 vs 2024 | abs. difference <= 0.05 |
| F5 | share of packages updated in a year | 2016 vs 2024 | abs. difference <= 0.05 |
| F6 | updates per package (0 / 1-4 / 5+) | shares at cutoff vs S2 at S0 to_date | each share within 0.05 |
| F7 | few packages hold most reverse dependencies | share of required packages holding 80% of reverse deps, 2017-01 vs 2025-06 | abs. difference <= 0.05 |
| F8 | concentration (Gini of in-degree) high and rising | Gini 2017-01 vs 2025-06; slope sign pre vs post | level within 0.05 AND same slope sign |
| F9 | connected/required/dependent/top-level shares | each share, 2017-01 vs 2025-06 | abs. difference <= 0.05 |
| F10 | transitive dependencies grow faster than direct | ratio sum(tr-out)/edges and median tr-out; slope sign | same (positive) slope sign post |
| F11 | top-level packages have deep chains | share of top-level packages with depth >= 3; median depth | share within 0.05 |
| F12 | fragility: number of 5-impact packages grows | count of packages with tr-in >= 5% of packages; form and slope | post slope > 0 AND same best form |
| F13 | reusability index grows linearly | x-index of in-degree; form, slope | same best form AND post slope > 0 |
| F14 | required packages are updated sooner | log-rank p < 0.01 and median delay required < not required, releases 2017-01..cutoff | both hold |

Forecast check (F1, F2, F3, F12, F13): fit lin-lin and lin-log on the pre window, forecast the post window on the response scale;
score mean absolute percentage error at horizons 12, 36, 60 months and over the full post window, against a naive drift baseline
(mean monthly change over the last 12 pre-window months). Reported, not a persistence criterion.

Cross-ecosystem rankings (impact5 share of packages, Gini, median tr-out): Spearman rho between 2017-01 and 2025-06 rankings;
rho >= 0.6 = ranking persists (seven ecosystems; descriptive, no p-value claimed).

Break-date sensitivity: post window starting 2017-01, 2019-01, 2021-01 for F1-F3, F8, F10, F12, F13; a finding is "robust" if the
verdict is the same for all three starts. No attribution of any change to any cause (no AI-era claim; DECISIONS 2026-12-09).

Sensitivity (pre-declared): cutoff 2025-12-31 for the cheap measures; npm with S2 packages of non-active status excluded (if the
pilot shows such statuses); both reported next to the main verdicts, never replacing them.

## Engineering choices that do not change semantics
- All monthly snapshots from release validity intervals (integer ids, DuckDB); identical output to the original's per-month
  filtering on cargo/cran/cpan (RQ1 above).
- Transitive measures (tr-in, tr-out, depth, 5-impact): monthly to 2017-01, then every P18_TR_STEP months (value in section Pilot)
  and the last month; cheap measures monthly throughout.

## Multiplicity rule
No hypothesis tests drive conclusions except F14's log-rank (alpha 0.01 per ecosystem, as in the original). Persistence verdicts
are decision rules with equivalence margins, reported per ecosystem without pooling; counts of persisting findings are descriptive.

## Results file
Every number the text reports is a key in `results/results.json`, written by `results.py`. Design constants quoted in the text are
keys under `design.`.

## Pilot (step 5): loading and N only — no estimates
Source: `analysis/pilot/pilot.json`, `analysis/pilot/monthly_n.csv` (pilot_counts.py, 2026-12-09).
- Parsing: S1 17,248,741 versions and 180,200,124 dependency rows (7 platforms), every line parsed. S2 7,081,372 packages,
  85,419,560 versions, 1,128,537,987 dependency rows, every line parsed; 1,117,330,916 dependency rows join a selected version.
- Kinds: S2 uses the Libraries.io vocabulary unchanged (npm/rubygems/packagist: runtime, Development, Optional; cpan: runtime,
  develop, test, build, configure, x_*; cran: imports, suggests, depends, enhances; cargo: normal, dev, build; nuget: runtime).
  `kinds_s2.json` = the original's runtime kinds per ecosystem (identical to S0/S1): npm, rubygems, packagist, cpan, nuget
  `runtime`; cran `imports`+`depends`; cargo `normal`+`runtime`.
- NuGet identity (decided here, before any estimate): S2 stores every NuGet id lower-cased (770,713 of 770,713 packages), while
  about 10% of S2 NuGet dependency names keep upper case; exact matching would drop those edges and match only 4.0% of S0 NuGet
  releases (99.7% case-insensitively). NuGet ids are case-insensitive by registry rule, so: in S2, NuGet dependency names are
  lower-cased; S0-S2 identity matching for NuGet (matched-record variant, coverage audit) compares lower-cased ids. All other
  ecosystems and sources keep exact names (case-insensitive matching changes S1/S2 coverage by < 0.01 elsewhere).
- Statuses: S2 versions: cargo yanked 95,963; nuget deprecated 647,534 and unlisted 1,385,382; others none. S2 packages: npm
  unpublished 1,420,645, removed 383,290, deprecated 97,919 of 5,325,736; removed/abandoned/deprecated shares elsewhere <= 0.2.
  Main analysis keeps all (as the original kept every Libraries.io record); the pre-declared npm sensitivity `s2xa` excludes npm
  packages with any status (cheap measures monthly, transitive at 2017-01 and 2025-06).
- Dates: S2 packagist has dates from year 0202 to 2036 (dropped by the 1980 floor and the cutoff); no undated versions except npm
  5,864 and packagist 6,155 (dropped; share < 0.002).
- N (packages with a dated release, S0 / S1 / S2): 2017-01 npm 409,435 / 409,895 / 381,018; nuget 75,886 / 76,510 / 60,591;
  cran 11,071 / 10,063 / 8,215; 2025-06 (S2) npm 5,003,458, nuget 451,571, packagist 350,659, rubygems 198,025, cargo 191,764,
  cpan 40,966, cran 25,645.
- Coverage of S0 releases dated <= 2016 (exact identity; NuGet case-insensitive): S1 0.925 (cran) to 1.000; S2 cargo 0.998,
  npm 0.935, rubygems 0.955, cpan 0.958, nuget 0.997, cran 0.822, packagist 0.784. Same-day dates among matches >= 0.975 except
  S2 nuget 0.743. S0 releases with dependency rows whose match also has rows: S1 0.912 (cran) to 1.000; S2 0.805 (cran), 0.791
  (packagist), 0.946 (npm), >= 0.96 elsewhere (nuget recomputed case-insensitively in audit.py).
- TR_STEP = 3. Measured on the analysis server (Hetzner cpx62, 16 shared vCPU, 32 GB) with the `s2s npm` smoke run: the
  largest npm transitive month (2025-12: 5,243,261 packages, 31,579,798 dependency rows) took 338 s in one process, below the
  10-minute bound of the rule. npm runs with 4 worker processes instead of 8 (8 workers ran out of memory; engineering only,
  outputs do not depend on the number of processes).
- Unassessable rule added: if any unassessable S2 ecosystem-year is >= 2017, all RQ3 verdicts of that ecosystem are unassessable
  (implemented in results.py).

## Amendment 2026-12-09 (after the main RQ3 run was partly seen; EXPLORATORY, does not change any main verdict)
Seen before writing this: the S2 RubyGems series jumps in April-May 2024 (dependency rows of the snapshot from about 0.28 to
3.1 million, normalised Gini of in-degree from 0.87 to 0.97). Added, labelled exploratory in the paper:
- `diag_bursts.py`: per ecosystem, months where the dependency rows declared by the first releases of that month's new packages
  exceed 10 x the ecosystem's median month (2017-01..2025-06) and 100,000 rows; burst packages = new packages of those months whose
  first release declares >= 50 runtime dependencies. Thresholds fixed here, before the script ran.
- Config `s2xb` = `s2x` without the burst packages; results.py reports its verdicts as `expl_no_burst`, next to the main
  verdicts, never replacing them. No cause is attributed to any burst (the data hold no evidence of intent).
- RQ1 deviations outside tolerance in npm, Packagist and RubyGems are traced with `rq1_ties.py` (packages whose latest release
  time is shared by two or more releases), the cause already documented in Preprocessing item 4.
