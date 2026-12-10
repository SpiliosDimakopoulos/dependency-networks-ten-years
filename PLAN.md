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

## Amendment R1, 2026-12-10 (POST HOC, AFTER REVIEW; tag `plan-R1-2026-12-10`)
Written after a strict referee report of 2026-12-10 (13 findings; `REVISION-PLAN.md`) and after the frozen RQ1-RQ3 results had
been seen; revised the same day after a second-model review of the draft (`checks/codex-r1-answer.txt`, dispositions in
`checks/codex-r1-applied.md`). Everything below is post hoc and is labelled "added after review" in the paper. A tag records
when the rules were written; it does not make thresholds chosen after seeing the frozen outcomes confirmatory, and the paper
does not call any R1 result confirmatory. Nothing above this heading changes: the frozen verdicts stay in the paper as the
planned analysis, and no R1 result replaces them. Committed and tagged before any R1 computation on S1 or S2 (all R1 computation
runs in one server session, stage 2). If a rule below turns out not to be computable, the paper says so and reports the rule as
written; no rule is re-tuned after the run.
Seen before writing R1, in addition to the list at the top: every frozen output in `results/results.json` (incl. the S2 jumps:
RubyGems 2024-04/05, npm months; CRAN 2025 share of versions with dependency rows 0.623 against 0.838 in 2024; Cargo median
transitive dependencies 919 and median top-level depth 21 at 2025-06); the forecast check scored 33 of 35 series.

### R1.0 Corrections of fact and conventions
- The original notebooks ran on Python 3.5.3 (notebook kernel metadata and the warning paths in the saved outputs; the package
  pins IPython 6.2.1, which needs Python 3), not Python 2. The manuscript's "Python 2" is corrected in stage 3.
- deps.dev v3 returns resolved dependency graphs (`:dependencies`) for npm and Cargo among the seven ecosystems; NuGet,
  RubyGems and Packagist return "dependencies not found" (checked 2026-12-10 on Newtonsoft.Json 13.0.3, Serilog 3.1.1,
  rails 7.1.3.4, symfony/console v6.4.0), and CRAN and CPAN are not covered. The resolved comparison (R1.B) is therefore npm and
  Cargo only; no claim about resolved trees is made for the other five ecosystems.
- Public record of the bursts (researcher check, 2026-12-10, sources opened unless marked): npm "everything"
  (@everything-registry chunks depending on every npm package), published around 2023-12-30 / 2024-01 (Socket, 4 Jan 2024);
  tea.xyz token-farming spam on npm from February 2024, peak 8 April 2024 (Phylum/Veracode; Sonatype, 16 Apr 2024; Socket,
  27 Apr 2024), packages that list one another and the same author's packages as dependencies; tea.xyz spam on RubyGems by
  late February to early March 2024 (about 1,800 gems from one user, Phylum), announced by RubyGems on 14 April 2024; npm
  phishing-link spam of more than 15,000 packages in February 2023 (Checkmarx, 21 Feb 2023); a December 2022 wave of about
  144,000 packages was mostly NuGet (about 136,000) and PyPI, only about 200 npm (Checkmarx; search snippet, unverified);
  the 2016 npm "dependency squatter" packages that depended on every package were removed on 30 March 2016 (npm blog); the
  "IndonesianFoods" npm flood (tens of thousands to 150,000 packages, 2025; unverified pages). No public source was found for
  a 2024-04/05 RubyGems event with many dependencies per gem. These sources are used only to name what the uniform rule finds
  (R1.A, last item); no rule uses a name, a date or a source.
- Conventions for every R1 rule. Month m = calendar month; the snapshot "at m" is the frozen snapshot at the first instant of m
  (releases with time <= m-01 00:00:00, as in `p18lib.Snapshots`). Seeds: every random draw uses numpy `default_rng(18)` on a
  list sorted by package name (byte order), drawn once per (rule, ecosystem). "Dependent" = out-degree > 0 in the snapshot;
  "required" = in-degree > 0 from another package (self-loops ignored). All shares are reported with numerator and denominator.

### R1.A Mass-dependency packages (uniform rule; finding 4)
Population: every S2 package of the ecosystem with a dated release <= 2025-06-30 after Preprocessing items 1-2 (the frozen npm
prefix filter stays in every variant except the validation below). Releases, dependency rows and kinds as in the frozen
loader (`p18lib.Source.load`).
- f(p) = time of p's first release; m(p) = its calendar month. d(p) = largest number of distinct dependency targets (kept
  packages, self excluded) declared by one release of p dated in [f(p), f(p) + 30 days] (time-aligned: what p declared when
  it appeared, not later growth).
- Reference threshold T(e, m) = 99.9th percentile (numpy `percentile`, method "linear") of d over the packages of e with m(q)
  in the 12 calendar months before m. If fewer than 1,000 such packages exist, the reference set is every package of e with
  f(q) before m; if that is still fewer than 1,000, T(e, m) is undefined and no package of month m is a candidate.
- Candidate: T(e, m(p)) defined, d(p) > T(e, m(p)) and d(p) >= 10.
- Outside in-degree: number of distinct non-candidate packages with a release dated <= 2025-06-30 that declares p. Required: 0.
- Group condition: at least 19 other packages q meeting the two conditions above with |f(q) - f(p)| <= 31 days.
  Singleton condition (replaces the group condition): d(p) >= 1,000 (a single package declaring a thousand or more distinct
  packages at its first appearance; the 2016 squatters and "everything" chunks are of this kind).
- MDP (mass-dependency package) = candidate with outside in-degree 0 that meets the group or the singleton condition. MDPs are
  removed with all their releases (as the original removed its npm families), in every window, every ecosystem.
- Reported for every MDP: d(p), f(p), in-degree from candidates and from all packages, the condition that flagged it, family.
- Family key (deterministic): npm scope if the name is scoped; otherwise the name lower-cased, split at the first `-`, `_` or
  `.`, digits removed from the first token; a key with fewer than 3 characters falls back to the full name. Every family is
  listed (no truncation) with its packages and rows.
- Validation (reported, never used to tune; the rule is applied to data loaded WITHOUT the npm prefix filter): on S0 npm and
  on S2 npm restricted to releases dated <= 2016-03-30. For each of the four prefixes of the original (all-packages-, cool-,
  neat-, wowdude-): n packages and the share the rule flags. A prefix is "recovered" if the share is >= 0.90; the rule passes
  the historical check if all four prefixes are recovered in S0 npm. Also reported: the number of flagged packages outside
  those prefixes. The outcome is reported either way; the rule is not changed.
- Burst months: months m in 2012-02..2025-06 with E(m-1) > 0 and E(m) / E(m-1) > 1.15, where E is the frozen S2 snapshot
  dependency-row count (`ecount`, rows with multiplicity, `s2x`). Increase I(m) = E(m) - E(m-1). Baseline B(m) = median of
  I over the up to 12 months before m inside 2012-02..; at least 6 are required, else B(m) = 0. Excess X(m) = I(m) - B(m).
  Row attribution (exact): R(m) = rows of snapshot m whose source or target is an MDP (= E(m) minus the `ecount` of `s2xu` at m);
  assigned A(m) = R(m) - R(m-1); split by family of the source package (of the target when the source is not an MDP), so the
  family rows sum to A(m) exactly. Coverage C(m) = A(m) / X(m), reported unclipped (it can be < 0 or > 1); undefined when
  X(m) <= 0 (the month is listed with its numbers and is not part of the gate). Also reported per burst month: the share of
  I(m) contributed by the single largest and the ten largest packages by rows added (any package, flagged or not).
- Closed when C(m) >= 0.95 in every burst month with X(m) > 0. Otherwise the paper reports C(m) per month and the
  unexplained rows; no further rule is added after the run.
- Naming: a family is named only when a source of R1.0 describes packages that match it by scope, name pattern or publisher
  account and by month; rows of unnamed families are reported as "unknown". Names never enter the gate.
- Diagnostic per burst month (`diag_bursts.py`, thresholds of the 2026-12-09 amendment, unchanged): reported as written.
- Variants of every RQ-C number: frozen (`s2x`, all records); uniform rule (`s2xu`); uniform rule plus status filter
  (`s2xus`: also every package with a non-null S2 package status removed, all ecosystems).

### R1.B Declared-name graph against resolved trees (finding 5)
- Strongly connected components (igraph `connected_components(mode="strong")`, self-loops ignored) per snapshot on the
  transitive-month grid: size of the largest SCC, its share of packages, the number and share of dependent packages that reach
  it, the number of SCCs with >= 2 packages.
- Depth of top-level packages (frozen definition: out-eccentricity) on the original graph and on its SCC condensation (each SCC
  one node), at the detail months (every January and the last month): median and share >= 3, both graphs.
- No-optional variant `s2xo`: S2 rows with `optional` in ('t', 'true') removed (null counts as not optional); every measure
  recomputed and reported for all F-findings next to the frozen values. (S0 has no optional field; S1 is not used here.)
- Resolved sample (npm and Cargo, R1.0). Frame: packages dependent in the frozen 2025-06 snapshot (out-degree > 0), sorted by
  name; draw 200 without replacement (or all, if fewer). Release = the package's current release in that snapshot (the release
  the snapshot uses; its version string is sent to deps.dev). Query `GET /v3/systems/{NPM|CARGO}/packages/<name>/versions/
  <version>:dependencies` once, from the server, in stage 2; the query date is recorded; deps.dev resolves with its own
  resolver as of its crawl, which is stated. Outcomes: resolved (node list), not found, error (one retry after 10 s). For each
  resolved package: N_res = resolved nodes minus the package itself; D_res = maximum shortest-path distance from the root in
  the resolved graph; the set of resolved names. Declared side, same release, frozen snapshot: N_dec = tr-out, D_dec =
  out-eccentricity, and the set of names in the declared closure; N_dec without optional rows from `s2xo` for the same names.
  Reported: counts of each outcome; median and quartiles of N_dec - N_res, of (N_dec + 1) / (N_res + 1) and of D_dec - D_res;
  share of resolved names that are in the declared closure (name recall) and share of declared-closure names that are resolved
  (name precision); packages with N_res = 0 are counted and kept (the +1 ratio is defined for them).
- What these numbers can and cannot show: deps.dev resolves old versions with today's registry, so no resolved value is
  available for 2017-01. The resolved sample calibrates the 2025-06 level only. Rule for the claim "dependency trees became
  larger and deeper" per ecosystem: kept only if median tr-out (F10) and median top-level depth rise from 2017-01 to 2025-06 in
  each of `s2x`, `s2xo`, `s2xu` and (depth) the condensation graph; otherwise withdrawn for that ecosystem. Level statements:
  for npm and Cargo the declared levels (e.g. Cargo 919, depth 21) are printed only next to the resolved medians and the name
  precision; for the other five ecosystems declared levels are called "reach in the declared-name graph", not dependency
  counts. No threshold on the declared/resolved ratio is used.

### R1.C Validity of S2 in the later window (findings 6, 7)
- Overlap 2017-01..2020-01: configurations `s1l` (S1) and `s2l` (S2), both cut at 2020-01-12 23:59:59 (the S1 snapshot day),
  monthly snapshots 2017-01..2020-01, transitive measures at the frozen grid (every 3 months from 2017-01, and 2020-01),
  activity years 2017-2019. Compared with the RQ-B comparison as implemented and with signed differences (R1.G) at 2018-01,
  2019-01 and 2020-01.
- Survivorship, on S1 against S2, per ecosystem (NuGet ids lower-cased on both sides): (i) packages: S1 packages with a release
  <= 2020-01-12 that have no S2 package record; (ii) releases: S1 (package, version) pairs dated 2017-01-01..2019-12-31 absent
  from S2; (iii) rows: S1 runtime dependency rows (package, version, dependency name) of the S1 2020-01 snapshot releases, and
  the share of those rows whose (package, version, dependency name) is absent in S2 for the matched release (edge loss among
  survivors), and separately the rows whose source package is absent (edge loss by deletion). Each as count and share.
- Late-2025 monthly coverage: per ecosystem and publication month 2024-01..2025-12, share of S2 versions with >= 1 runtime
  dependency row (denominator = dated versions published that month). Reference = median of the 2024 monthly shares (months
  with zero versions excluded). A month 2025-01..2025-06 passes if it has >= 1 version and share >= 0.9 x reference. R1 cutoff
  c_e = the last day of the last month M in 2025-01..2025-06 such that every month 2025-01..M passes; if 2025-01 fails,
  c_e = 2024-12-31. Precedence: c_e applies only to the R1 classifications (R1.E) and to F14 in R1.G; it moves the post
  snapshot to the month start after c_e (2025-07-01 is not used: if c_e = 2025-06-30 the post snapshot stays 2025-06), the
  post window of the growth fits to month(c_e), and F14 censoring to c_e. Year-based findings use 2024 in every case. The
  frozen cutoff stays for the frozen verdicts. The yearly screen below covers 2012-2024 only, so no 2025 data can override c_e.
- Coverage screen with simulated power. Data: per ecosystem and publication year 2012-2024, the runtime row count n_v of every
  dated S2 version. Screen statistics per year: S = share of versions with n_v >= 1; Q = mean n_v. Frozen screen: as frozen.
  Tightened screen with factor k: year y is flagged if S_y < k x median of S over the ecosystem's other years 2012-2024, or the
  same for Q. Reference years of known quality = 2012-2016 (the years whose S2 records were compared with S0 and S1 in RQ-B).
  Deletion mechanisms, each at q in {0.05, 0.10, 0.20}: (row) every row deleted independently with probability q; (version)
  every version loses all its rows with probability q. For each ecosystem, year y in 2017-2024, mechanism and q: 200
  simulated thinnings of year y (other years unthinned), detection probability = share of simulations in which y is flagged.
  False alarms = observed (unthinned) reference years 2012-2016 flagged. k is chosen from {0.95, 0.90, 0.85, 0.80, 0.75} as
  the largest k with zero false alarms in that ecosystem; if none qualifies, the tightened screen is not used for that
  ecosystem and only the frozen screen applies (reported). Power target: detection probability >= 0.80 for the version
  mechanism at q = 0.20; the achieved detection probabilities are reported for every cell, and the paper states the smallest
  deletion each ecosystem's screen detects with probability >= 0.80 (or that none does). Years 2017-2024 flagged by the
  tightened screen make the R1 classifications of that ecosystem's time-dependent findings "undetermined".
- NuGet dates. (a) S0 NuGet releases <= 2016 matched to S2 (lower-cased id, exact version) with |date difference| > 1 day,
  classed: S2 date before 1980 (incl. 1900-01-01); S2 later by 1-30 days; S2 later by > 30 days; S2 earlier by > 1 day.
  (b) The same for S1 NuGet releases 2017-01-01..2019-12-31 matched to S2. Date rule: S2 NuGet versions dated before 1980 are
  already dropped by the frozen 1980 floor; R1 additionally drops S2 NuGet versions whose `status` is unlisted if the unlisted
  versions account for >= 80% of the mismatches in (a). After the rule, residual mismatch = share of matched releases with
  |date difference| > 1 day, in (a) and in (b). Gate: NuGet is assessable for date-based measures (F3, F4, F5, F6, F14 and the
  activity part of R1.H) only if both residual shares are <= 0.05; otherwise those NuGet cells are "undetermined" in R1.E.

### R1.D Reproduction finished (finding 8, RQ1)
- Original code. The two original notebooks run unchanged from the Zenodo package in a Docker `python:3.5` container with the
  package's pinned `requirements.txt` (pandas 0.21.0, numpy 1.13.3, python-igraph 0.7.1.post6, lifelines 0.9.2, statsmodels
  0.8.0), cells executed in order with `jupyter nbconvert --execute` (no cell timeout, 8 h for the run). Each code cell's text
  output is compared with the saved output (`sources/original/nb_*.txt`): identical / differs / error. Where the executed dump
  has the same line layout as the saved one, `build_targets.py` parses it and every one of the 805 RQ1 fields is compared with
  the saved value. If the environment cannot be built, the paper says so with the build log.
- Tie sensitivity: configuration `s0lo` = S0 with ties in release time broken by version string DESCENDING (the frozen run uses
  ascending). This is a sensitivity check only; two global orders do not bound every admissible tie choice.
- Accounting, one class per field for all 805: (1) port matches the saved value (frozen tolerance); (2) port deviates, the
  rerun original code reproduces the saved value, and the port with the descending order matches it -> "tie order"; (3) port
  deviates and the rerun original code also deviates from the saved value -> "not reproducible with the original code today";
  (4) port deviates, the rerun reproduces the saved value, and `s0lo` does not match -> "unexplained", listed one by one with
  the affected package count from `rq1_ties.py`; (5) the rerun failed -> classes (2)-(4) collapse to "deviates; cause not
  verified", listed. The paper reports the five counts.

### R1.E Classification against the original claims (findings 1, 2)
Added next to (never instead of) the frozen verdicts, per component and ecosystem, on S2. Pre = window 2012-01..2017-01 (or
snapshot 2017-01, or year 2016, or S2 at the S0 to_date for F6); post = window 2017-01..month(c_e) (or the post snapshot of
R1.C, or year 2024, or c_e for F6). Every component is mapped to the original's own words (`checks/original-paper-findings.md`):
| component | original claim | type | units |
|---|---|---|---|
| F1 packages | "grow over time, in size" | growth | rate, see below |
| F2 dependency rows | same | growth | rate |
| F3 monthly updates | "grow ... in number of package updates" | growth | rate |
| F12 5-impact count | "high and increasing" fragility | growth | rate |
| F13 x-index (reusability) | grows | growth | rate |
| F8 trend | Gini "continuously increases" | growth (absolute slope) | Gini per year |
| F10 tr_out_median | "high and increasing number of transitive dependencies" | growth (absolute slope) | packages per year |
| F10 tr_ratio | "increasing" for cargo, npm, nuget; "stable" for cpan, cran, packagist, rubygems | growth or stable by ecosystem | per year |
| F9 dependent | "proportion of dependent packages increases" | growth (absolute slope) | share per year |
| F9 required | "proportion of required packages decreases" | decline (absolute slope) | share per year |
| F4 | "a minority of active packages is responsible for most updates" | level, threshold < 0.5 ("minority"), lower = stronger | share |
| F7 | "only a small proportion of packages accounts for most of the reverse dependencies" | level, threshold < 0.5, lower = stronger | share |
| F9 connected | "the majority of packages depend on other packages" (Sect. 6: connected share) | level, threshold > 0.5, higher = stronger | share |
| F11 depth share | "more than half of the top-level packages have a depth of at least 3" | level, threshold > 0.5, higher = stronger | share |
| F8 level | Gini "high" (0.77-0.87) | directional level, no threshold, higher = stronger | Gini |
| F5, F6 (each share), F9 top-level | ranges reported, no direction claimed | descriptive | share |
| F14 | "required packages receive updates more often" | effect, see R1.G | hazard ratio, days |
The 0.5 thresholds are the literal meaning of "minority", "majority" and "more than half"; "small proportion" (F7) is read at
its weakest literal level (a minority). Threshold sensitivity: 0.4 and 0.6 in place of 0.5 (all four level components).
Status of a claim in one window: holds / fails / missing.
- Growth: holds if the lin-lin OLS slope of the window's monthly series is > 0 (decline claims: < 0); fails otherwise.
  Rate: original's better form (S0, RQ1) linear or tie -> absolute slope per year; exponential -> relative rate = slope per year
  of ln y over the window's months with y > 0, defined only if y > 0 in every month of the window from the series' first
  positive month on; where undefined, the absolute slope is used for both windows of that cell (stated per cell). F8 trend, F9
  and F10 always use the absolute slope.
- Stable (F10 tr_ratio in four ecosystems): holds if |ln(y_end / y_start)| <= ln(1 + m_r) over the window, with y_start, y_end
  the window's first and last values (both > 0, else missing).
- Level with threshold: holds if the value is on the claimed side of the threshold; fails otherwise.
- Effect (F14): R1.G defines holds / opposite / no difference; "opposite" and "no difference" count as fails below.
Decision table (exhaustive; one class per cell):
| pre | post | class |
|---|---|---|
| missing, or the cell is undetermined by R1.C | any | undetermined |
| any | missing, or undetermined by R1.C | undetermined |
| fails | fails | not supported in either window |
| fails | holds | emerged |
| holds | fails | reversed |
| holds | holds | size comparison: growth -> ratio r = rate_post / rate_pre (both > 0 for growth, both < 0 for decline, so r > 0): strengthened if r > 1 + m_r, weakened if r < 1 / (1 + m_r), confirmed otherwise; level -> confirmed if abs(post - pre) <= m_a, else strengthened or weakened by the sign of the change in the claim's direction; stable and F14 -> confirmed |
Directional level without threshold (F8 level): confirmed if abs(post - pre) <= m_a, else strengthened / weakened by sign;
missing -> undetermined. Descriptive components: unchanged if abs(post - pre) <= m_a, else "changed up" / "changed down"; these
are a separate family in every table and total and are never counted as weakened or strengthened.
Margins (post hoc conventions, not calibrated): m_a = 0.05 in share or Gini units (the frozen margin); m_r = 0.20 on rate
ratios, i.e. a confirmed band r in [1/1.2, 1.2] = [0.833, 1.20], symmetric on the log scale. Joint grid: m_a in {0.01, 0.02,
..., 0.15} x m_r in {0.05, 0.10, ..., 0.50} (150 pairs), crossed with the three level thresholds (0.4, 0.5, 0.6): 450
variants. For each cell: its class under every variant; "stable" if one class under all 450. Reported: number of cells whose
class differs from the main one at each grid point (heat map), and all stable cells. The abstract and conclusion lead with
stable cells; cells that are not stable are reported as such.
Both size measures are shown for every cell: absolute difference and log ratio. Appendix table: every pre and post value,
14 findings x 7 ecosystems, all F9 and F10 components. Computed on `s2x`, `s2xu` and `s2xus`, all three in one table.

### R1.F Growth (finding 3)
- Replication parts keep the original R2-on-transformed-scale convention, stated as such.
- Series and grids: monthly series from the series' first positive month in the window; F10 and F12 (transitive) on the
  quarterly grid (January, April, July, October) in both windows; all five R1.F analyses use the same observations for every
  model compared.
- Forms by one likelihood. Mean functions mu_lin = a + b t and mu_exp = a exp(b t) (t in years from the window start, a > 0
  for exp), errors stationary Gaussian AR(1) (parameters sigma > 0, |rho| < 1). Both fitted by exact maximum likelihood
  (Prais-Winsten form, first observation with variance sigma^2 / (1 - rho^2)): for fixed rho the GLS problem is solved (linear:
  closed form; exponential: nonlinear least squares on the transformed data, scipy `least_squares`, starts from the OLS fit of
  ln y), and rho is profiled by bounded scalar optimisation on (-0.99, 0.99) (scipy `minimize_scalar`, method "bounded").
  AICc = -2 logL + 2k + 2k(k+1)/(n - k - 1), k = 4, same n and same response y for both forms, so the two AICc are comparable.
  Better form = lower AICc; a difference < 2 is a tie. Reported per series and window next to the frozen R2 form.
- Annual growth: counts (F1 packages at 1 January, F2 rows at January snapshots): g_Y = ln(y(Y+1-01) / y(Y-01)); flows (F3):
  g_Y = ln(U_Y / U_{Y-1}) with U_Y the year's updates; indices (F12, F13): y(Y+1-01) - y(Y-01). Undefined when an argument is
  <= 0 (reported as missing).
- Changepoint. Response z = ln y for F1, F2, F3 (months with y > 0 from the first positive month; a later zero makes the
  series ineligible and it is listed) and z = y for F12, F13. Null: z = a + b t + AR(1) error; alternative: continuous
  piecewise linear with one break tau, tau over the grid points inside the middle 70% of the series' span. Statistic
  LR = max over tau of 2 (logL_1(tau) - logL_0), both by the exact AR(1) likelihood above. p-value: parametric bootstrap, 999
  replicates simulated from the fitted null (stationary AR(1) start, seed 18), each refitted under the null and under every tau;
  p = (1 + #{LR* >= LR}) / 1000. Multiplicity: Holm over the 35 series at 0.05; raw and Holm-adjusted p reported. A break is a
  description of the series; no cause is attributed.
- Forecasts. Frozen check fixed: each pre window starts at the series' first positive month (>= 13 months still required), so
  Cargo packages and NuGet 5-impact are scored. Rolling origins o = January 2017, ..., January 2024: fit lin and exp (frozen
  scales: OLS on y and on log10 y) on all grid points from the first positive month to the last point before o; forecast the
  grid points in [o, o + 12 months) up to month(c_e). Loss = sum |prediction - y| / sum |y| over the horizon (zero-safe;
  undefined only if all y are 0, then the origin is skipped and counted). Naive drift = last value + mean change per month over
  the 12 months before o. Wins: lowest loss; ties (equal within 1e-12) split the win equally. Reported per series: wins of each
  method, mean loss, skipped origins; all 35 series are listed with a score or with the reason it is missing.
- Transitive measures (F10, F12): the frozen fits recomputed on the quarterly grid in both windows; reported whether any frozen
  verdict or R1 class changes.

### R1.G Remaining statistics (findings 10, 11, minor)
- RQ-B: for every compared field, the signed difference (other - S0; relative for counts, absolute for proportions, R2 and
  indices), grouped by family (root counts: packages, releases, dependencies, snapshot dependencies; graph shares;
  concentration; transitive; growth-form R2; activity), with median, quartiles, minimum and maximum. Zero denominators:
  S0 = 0 and other = 0 -> 0; S0 = 0 and other != 0 -> "undefined", counted per family. Disagreement counts under the rules as
  implemented next to the literal frozen rule (absolute 0.05 for every proportion, R2 and index, incl. Gini, x-index and
  changeability; relative 10% for counts; slope signs for impact5 and x-index). Missing fields on either side are counted.
  S2 is called "a later, related provider".
- F14. Units: intervals between consecutive releases of one package, releases ordered by (time, version with the frozen tie
  rule). Interval i of package p starts at s_i (release time) and ends at the next release; duration in days (seconds / 86,400).
  Two releases with identical timestamps give a zero-length interval, which is dropped and counted. Windows: post = intervals
  with s_i in [2017-01-01, c_e], censored at c_e; pre = s_i in [2012-01-01, 2016-12-31], censored at 2017-01-01. Required(i) =
  p is required (in-degree > 0 from another package) in the snapshot at month(s_i) (that snapshot holds releases up to the
  first instant of the month, so the status is known at s_i). Sample per ecosystem and window: eligible = packages with >= 1
  interval; n = min(eligible, 50,000) packages drawn (R1.0 seed rule); all intervals of the drawn packages; the same sample
  serves every F14 statistic (interval-weighted estimand: each interval counts once). Model: Cox proportional hazards with the
  single binary covariate required, Efron ties, fitted by Newton-Raphson on the exact Efron partial likelihood (own code,
  checked against lifelines `CoxPHFitter` on test data); HR = exp(beta). Kaplan-Meier median delay per group; a median not
  reached is set to the largest observed duration and flagged. Uncertainty: package-level bootstrap (resample the drawn
  packages with replacement, all their intervals), 999 replicates, 95% percentile intervals for HR and for the median
  difference (not required minus required, days). Status: holds if the HR interval is above 1 and the median-difference
  interval lies above 7 days; opposite if the HR interval is below 1 and the median-difference interval lies below -7 days; no
  difference otherwise. Frozen log-rank result kept next to it.
- Rank stability (impact5 share, Gini, median tr-out): Spearman rho; exact permutation p over 5,040 permutations; 95% interval
  by Fisher z with the Bonett-Wright standard error sqrt((1 + rho^2 / 2) / (n - 3)), n = 7 (assumes a bivariate-normal-like
  population and is wide by construction); leave-one-ecosystem-out range. No threshold verdict.
- Sensitivities over all 18 verdict components per ecosystem: npm status filter (`s2xs`: packages with a non-null S2 status
  removed, all measures, all ecosystems) and December 2025 (`s2xd`: cutoff 2025-12-31, snapshots to 2025-12, post window to
  2025-12, years to 2025, every verdict recomputed with the frozen rules).
- Determinism: in the same server session, `s2x` is recomputed with the frozen code path and a different number of worker
  processes (small ecosystems 2 instead of 3, npm 3 instead of 4); every `out/s2x/<eco>.json` must be byte-identical to the
  stored file of the frozen run (SHA-256 compared); the stored copies are uploaded to the server for this. Any difference is
  reported with the first differing key.

### R1.H Age-cohort decomposition (contribution)
- F5. Population of year Y = packages with first release <= Y-12-31 (the frozen denominator). Age a = whole years from first
  release to Y-12-31; classes [0,1), [1,2), [2,3), [3,5), [5,8), [8, inf). Updated = >= 1 non-first release dated in Y.
  w_a = class share of the population, s_a = share updated in class a. Kitagawa between Y = 2016 and Y = 2024: composition =
  sum_a (w_a24 - w_a16)(s_a24 + s_a16)/2, rate = sum_a (s_a24 - s_a16)(w_a24 + w_a16)/2; they sum to the change. Empty cell
  (w_a = 0 in one year): s_a of that year is set to s_a of the other year (the cell then adds only composition); a class empty
  in both years is dropped. Bin sensitivity: classes [0,1), [1,3), [3, inf).
- F6 "no later release" (share with 0 updates) at date D, D = S0 to_date and D = c_e, population = packages with first release
  <= D, age at D in the same classes, same decomposition and empty-cell rule. Common follow-up measure (removes time available):
  share of packages without a second release within 24 months of the first, by year of first release 2012-2022 (all have 24
  months of follow-up before c_e >= 2024-12-31).
- Reported for all ecosystems, on `s2x` and `s2xu` data. Descriptive.

### R1 execution
One server session (stage 2): download S0, S1, S2 again; SHA-256 of every downloaded file recorded (S0 checked against the
published hash); order: extract -> MDP rule -> configurations -> extras -> deps.dev -> original notebooks -> R1 results ->
frozen results; results pulled and verified against a SHA-256 manifest before the server is deleted; partial results pulled
during the run.
