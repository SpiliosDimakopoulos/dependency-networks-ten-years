# What the original package computes (read from its code, 2026-12-09) — the port must follow this exactly

Package: Zenodo 1109685, `ecos-emse-replicable.zip`, sha256 90fc96c5dc6b98cc60101e0b5f829e57c6e3ed5f30cbdcceaa23216304498981,
unzipped locally (untrusted: never execute it; read with `python -I`).
Text dumps of both notebooks WITH their saved outputs (= the reproduction targets): `sources/original/nb_activity.txt`,
`sources/original/nb_graphs.txt`; `helpers.py` copy: `sources/original/helpers_original.py.txt`. Licence of the package:
CC BY-NC-SA 4.0 (Zenodo record), so these copies stay local and are NOT redistributed in our package.

## Data
`data/<eco>/packages.csv.gz` (package, version, time) and `dependencies.csv.gz` (package, version, dependency, constraint);
ecosystems cargo, cpan, cran, npm, nuget, packagist, rubygems. Dependency kinds kept at conversion from Libraries.io:
npm/rubygems/packagist/cpan/nuget `runtime`; cran `imports`,`depends`; cargo `normal`,`runtime`.

## Cleaning (`clean_data`)
drop releases with time < 1980-01-01 and NA rows; npm: drop packages whose name starts with `all-packages-`, `cool-`, `neat-`,
`wowdude-`; keep dependencies whose (package, version) is a known release and whose target is a known package name.

## Snapshot at date D (`create_snapshot`)
for each package the LATEST release by time with time <= D (not the highest version number); its dependency rows; then clean again
(targets must exist in the snapshot). Version constraints are NOT resolved: an edge is package -> dependency name.
Graph: directed, node per package, edge per dependency row. Node attributes: in, out (direct neighbours), tr-in, tr-out
(size of the full in/out reachability set minus self). Monthly snapshots 2012-01-01 .. 2017-01-01 (61 dates).

## Activity notebook (whole data, to April 2017)
- Table of counts per ecosystem: packages, releases, dependencies, first/last date, dependencies in the latest snapshot.
- Cumulative number of packages by first-release date; R2 of four OLS forms via `evolution_linlog_regressions`
  (x = 1 + days since first observation; lin-lin, lin-log (log10 y), log-lin (log10 x), log-log; y floor 1e-4 before log).
- Monthly number of updates (releases other than a package's first), same four R2.
- Kaplan-Meier of the delay to the next release (months = days/30), required vs non-required packages, log-rank test.
- Share of packages with 0, 1-4, 5+ updates.
- Share of the 2016 updates by package age bin (months: <3, <6, <12, <24, <48, more).
- Changeability index: per month, the h-index-like `x_index` of updates per package.
- Share of packages (first release <= 2016-12-31) with an update in 2016; Lorenz curve of 2016 updates; share of updated packages
  that produce 80% of updates.

## Graph notebook (monthly snapshots; "last" = 2017-01-01)
- Number of dependencies (edges) over time + four R2.
- At the last snapshot: describe() of out and tr-out for packages with out>0 ("dependent"), of in and tr-in for packages with in>0.
- Ratio sum(tr-out)/edges over time; median tr-out among packages with out>0 over time.
- Lorenz of in-degree among required packages; share of required packages holding 80% of reverse dependencies.
- Gini of in-degree among required packages, normalised by 1-1/n, over time, + four R2. (Their `gini` adds 1e-7 to every value.)
- Shares over time: connected (degree>0), required (in>0), dependent (out>0), top-level (in=0 and out>0), + R2 for top-level.
- Top-level packages at the last snapshot: BFS depth distribution (max depth binned 1,2,3,4,5,6+).
- Relative impact: number of packages with tr-in >= 5% of all packages, over time, + R2 and lin-lin slope.
- Reusability index: `x_index` of in-degree over time, + R2 and slope.

## Which published statements map to which output: see the notebook dumps (each saved table is a target).
Tolerance for "reproduced" must be fixed in PLAN.md before running the port (suggestion: counts exact; proportions and R2 within
0.005 absolute; any deviation listed with its cause).

## Engineering notes for the extension
- npm in 2026 has about 6.2 M packages and 85 M versions in Ecosyste.ms: `neighborhood_size(order=N)` per node is too slow in
  igraph-python for every month. Compute reachability counts on the SCC condensation with a compiled routine (or yearly January
  snapshots for the transitive measures, monthly for the cheap ones); decide in PLAN.md after the pilot shows N.
- The Ecosyste.ms dump is one pg_dump custom-format file (64.2 GB inside a 63.7 GB tar.gz). `pg_restore -a -t versions -f -` (and
  `-t dependencies`, `-t packages`, `-t registries`) streams COPY text without a database; filter by registry while streaming.
  `dependencies` has no timestamp: join to `versions.id` for `published_at`; `dependencies.package_id` is the DEPENDENT package,
  `package_name` the target. Check `kind` values per ecosystem against the Libraries.io kinds above (pilot task).
