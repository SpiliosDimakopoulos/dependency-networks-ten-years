"""Port of helpers.py (Decan, Mens & Grosjean 2019 package, Zenodo 1109685) to current Python, for three data sources.

Semantics kept from the original (see analysis/ORIGINAL-SPEC.md):
- clean_data: drop releases dated before 1980-01-01 or with missing fields; npm: drop packages whose name starts with
  all-packages-, cool-, neat-, wowdude-; keep dependency rows whose (package, version) is a known release and whose target is
  a known package name.
- snapshot at D: each package's latest release (by time) with time <= D; its dependency rows; targets must exist in the
  snapshot. Edge = package -> dependency name (constraints not resolved). Duplicate rows give parallel edges (as in igraph).
- in/out = number of distinct direct neighbours; tr-in/tr-out = size of the reachability set minus the node itself.

Engineering change only: snapshots are computed for all months at once from release validity intervals with integer ids,
instead of re-filtering the full table per month; graphs are built from integer arrays.
"""
import collections
import numpy as np
import pandas as pd
import duckdb
import igraph
import statsmodels.api as sm

ECOSYSTEMS = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
LIBRARIES_IO_KIND = {  # helpers.py, verbatim
    "npm": ["runtime"], "rubygems": ["runtime"], "cran": ["imports", "depends"], "packagist": ["runtime"],
    "cpan": ["runtime"], "nuget": ["runtime"], "cargo": ["normal", "runtime"],
}
NPM_FILTER = ("all-packages-", "cool-", "neat-", "wowdude-")
TS = "TRY_CAST(replace(CAST({c} AS VARCHAR), ' UTC', '') AS TIMESTAMP)"
# pandas (0.21, used by the original) default na_values: these names/versions became NaN at read_csv and were dropped by
# clean_data (e.g. the npm package "null" and its 11,823 incoming dependency rows). Applied identically to every source.
PANDAS_NA = ['', '#N/A', '#N/A N/A', '#NA', '-1.#IND', '-1.#QNAN', '-NaN', '-nan', '1.#IND', '1.#QNAN', 'N/A', 'NA', 'NULL',
             'NaN', 'n/a', 'nan', 'null']
NA_SQL = "(" + ", ".join("'" + x + "'" for x in PANDAS_NA) + ")"


class Source:
    """One data source; returns per-ecosystem releases (package, version, t) and dependency rows (package, version, dependency)."""

    def __init__(self, name, pq, con=None, kinds=None, cutoff=None, exclude_sql=None, tie_desc=False, no_optional=False,
                 npm_filter=True):
        self.name, self.pq, self.cutoff = name, pq, cutoff
        self.kinds = kinds or LIBRARIES_IO_KIND
        self.exclude_sql = exclude_sql  # optional extra WHERE on releases (sensitivity analyses)
        # Amendment R1 switches; the defaults give the frozen behaviour
        self.tie_desc = tie_desc        # R1.D s0lo: ties in release time broken by version string descending
        self.no_optional = no_optional  # R1.B s2xo: S2 rows with optional in ('t', 'true') dropped
        self.npm_filter = npm_filter    # R1.A validation only: False loads npm without the four-prefix filter
        if con is None:
            import os
            d = os.environ.get("P18_DATA", "/data")
            con = duckdb.connect()
            con.execute(f"SET temp_directory='{d}/tmp'; SET preserve_insertion_order=false; "
                        f"SET memory_limit='{os.environ.get('P18_MEM', '8GB')}'")
        self.con = con
        self.restrict_s0 = False  # matched-record variant: keep only releases whose (package, version) is in S0

    def _rel_sql(self, eco):
        pq = self.pq
        if self.name == "s0":
            s = f"SELECT package, version, {TS.format(c='time')} t FROM '{pq}/s0_releases.parquet' WHERE eco='{eco}'"
        elif self.name in ("s1", "rg"):  # rg (Amendment R2.C1: registry rebuild) has the S1 layout: rg_releases/rg_deps.parquet
            s = (f"SELECT package, version, {TS.format(c='published')} t FROM '{pq}/{self.name}_releases.parquet' "
                 f"WHERE eco='{eco}'")
        else:
            s = (f"SELECT p.name AS package, v.number AS version, {TS.format(c='v.published_at')} t, v.id vid, "
                 f"v.status vstatus, p.status pstatus FROM '{pq}/s2_versions.parquet' v "
                 f"JOIN '{pq}/s2_packages.parquet' p ON v.package_id = p.id WHERE v.eco='{eco}'")
        w = []
        if self.restrict_s0:
            # S2 stores NuGet ids lower-cased (pilot: all 770,713); NuGet ids are case-insensitive, so match S0 case-folded
            p0 = "lower(package)" if (self.name == "s2" and eco == "nuget") else "package"
            w.append(f"(package, version) IN (SELECT ({p0}, version) FROM '{pq}/s0_releases.parquet' WHERE eco='{eco}')")
        if self.cutoff is not None:
            w.append(f"t <= TIMESTAMP '{self.cutoff}'")
        if self.exclude_sql:
            w.append(f"NOT ({self.exclude_sql})")
        return f"SELECT * FROM ({s}) r" + (" WHERE " + " AND ".join(w) if w else "")

    def _dep_sql(self, eco):
        pq, k = self.pq, ", ".join(f"'{x}'" for x in self.kinds[eco])
        if self.name == "s0":
            return f"SELECT package, version, dependency FROM '{pq}/s0_deps.parquet' WHERE eco='{eco}'"
        if self.name in ("s1", "rg"):
            return (f"SELECT package, version, dependency FROM '{pq}/{self.name}_deps.parquet' "
                    f"WHERE eco='{eco}' AND kind IN ({k})")
        dn = "lower(d.package_name)" if eco == "nuget" else "d.package_name"  # see restrict_s0 note (NuGet case)
        return (f"SELECT p.name AS package, v.number AS version, {dn} AS dependency FROM '{pq}/s2_deps.parquet' d "
                f"JOIN '{pq}/s2_versions.parquet' v ON d.version_id = v.id JOIN '{pq}/s2_packages.parquet' p "
                f"ON v.package_id = p.id WHERE v.eco='{eco}' AND d.kind IN ({k})"
                + (" AND coalesce(lower(d.optional), 'f') NOT IN ('t', 'true')" if self.no_optional else ""))

    def load(self, eco):
        """Return (rel, dep) as DuckDB tables rel_<eco>, dep_<eco> after clean_data (integer ids attached)."""
        c = self.con
        npm = ""
        if eco == "npm" and self.npm_filter:
            npm = " AND NOT (" + " OR ".join(f"starts_with(package, '{p}')" for p in NPM_FILTER) + ")"
        c.execute(f"""CREATE OR REPLACE TEMP TABLE r0 AS SELECT package, version, t FROM ({self._rel_sql(eco)})
            WHERE package IS NOT NULL AND version IS NOT NULL AND t IS NOT NULL AND t >= TIMESTAMP '1980-01-01'
            AND package NOT IN {NA_SQL} AND version NOT IN {NA_SQL}{npm}""")
        c.execute("""CREATE OR REPLACE TEMP TABLE pk AS SELECT package, (row_number() OVER (ORDER BY package))::INTEGER - 1 pid
            FROM (SELECT DISTINCT package FROM r0)""")
        # release ids; ties in time broken by row order of version string (the original used an unstable sort)
        tie = " DESC" if self.tie_desc else ""
        c.execute(f"""CREATE OR REPLACE TEMP TABLE rel AS SELECT pk.pid, r0.version, r0.t,
            (row_number() OVER (ORDER BY pk.pid, r0.t, r0.version{tie}))::BIGINT - 1 rid FROM r0 JOIN pk USING (package)""")
        # A (package, version) listed k times among releases multiplies its dependency rows by k in the original (merge in
        # clean_data before the snapshot); the self-join on rel2 reproduces that, so ecount() matches.
        c.execute(f"""CREATE OR REPLACE TEMP TABLE dep AS SELECT rel.rid, rel.pid, pk2.pid dst FROM ({self._dep_sql(eco)}) d
            JOIN pk ON pk.package = d.package JOIN rel ON rel.pid = pk.pid AND rel.version = d.version
            JOIN rel rel2 ON rel2.pid = rel.pid AND rel2.version = rel.version
            JOIN pk pk2 ON pk2.package = d.dependency
            WHERE d.dependency NOT IN {NA_SQL}""")
        return c


def month_starts(start, end):
    return pd.date_range(start, end, freq="MS")


class Snapshots:
    """All monthly snapshots of one ecosystem from one cleaned load, as integer arrays."""

    def __init__(self, con, dates):
        self.dates = pd.DatetimeIndex(dates)
        c = con
        d0 = self.dates[0]
        assert (self.dates == pd.date_range(d0, periods=len(self.dates), freq="MS")).all(), "dates must be contiguous month starts"
        M, D0 = len(self.dates), f"TIMESTAMP '{d0:%Y-%m-%d}'"
        # validity interval of each release: [t, tn); the release is the package's latest at month start d iff t <= d < tn
        c.execute("""CREATE OR REPLACE TEMP TABLE iv AS SELECT rid, pid, t,
              lead(t) OVER (PARTITION BY pid ORDER BY t, rid) tn FROM rel""")
        # mlo = first month index m with d_m >= t ; mhi = last m with d_m < tn (M-1 when there is no next release)
        c.execute(f"""CREATE OR REPLACE TEMP TABLE cur AS SELECT rid, pid,
              greatest(0, date_diff('month', {D0}, t) + CASE WHEN t = date_trunc('month', t) THEN 0 ELSE 1 END)::INTEGER mlo,
              CASE WHEN tn IS NULL THEN {M - 1} ELSE least({M - 1}, date_diff('month', {D0}, tn)
                   - CASE WHEN tn = date_trunc('month', tn) THEN 1 ELSE 0 END) END::INTEGER mhi
              FROM iv WHERE t <= {D0} + INTERVAL {M - 1} MONTH""")
        c.execute("DELETE FROM cur WHERE mlo IS NULL OR mhi < mlo")
        # first month in which each package exists (= has a release <= d)
        c.execute("""CREATE OR REPLACE TEMP TABLE pf AS SELECT pid, min(mlo) fm FROM cur GROUP BY pid""")
        self.npk = c.execute("SELECT count(*) FROM pk").fetchone()[0]
        fm = c.execute("SELECT pid, fm FROM pf").fetchnumpy()
        self.first_m = np.full(self.npk, np.iinfo(np.int32).max, dtype=np.int32)
        self.first_m[fm["pid"]] = fm["fm"]
        # edge rows per (current release, target) with multiplicity, then collapsed into islands of consecutive months with
        # the same (src, dst, mult): releases of one package are contiguous in time, so unchanged dependencies merge.
        c.execute("""CREATE OR REPLACE TEMP TABLE e1 AS SELECT cur.pid src, dep.dst, count(*)::INTEGER mult,
              greatest(cur.mlo, pf.fm) lo, cur.mhi hi
              FROM cur JOIN dep ON dep.rid = cur.rid JOIN pf ON pf.pid = dep.dst
              WHERE greatest(cur.mlo, pf.fm) <= cur.mhi GROUP BY cur.rid, cur.pid, dep.dst, cur.mlo, pf.fm, cur.mhi""")
        e = c.execute("""SELECT src, dst, mult, min(lo)::SMALLINT lo, max(hi)::SMALLINT hi FROM (
              SELECT *, sum(brk) OVER (PARTITION BY src, dst, mult ORDER BY lo) isl FROM (
                SELECT *, CASE WHEN lo = lag(hi) OVER (PARTITION BY src, dst, mult ORDER BY lo) + 1 THEN 0 ELSE 1 END brk
                FROM e1))
              GROUP BY src, dst, mult, isl""").fetchnumpy()
        c.execute("DROP TABLE e1")
        self.src = e["src"].astype(np.int32)
        self.dst = e["dst"].astype(np.int32)
        self.mult = e["mult"].astype(np.int32)
        self.lo = e["lo"].astype(np.int16)
        self.hi = e["hi"].astype(np.int16)

    def graph(self, m):
        """(igraph of snapshot m with unique edges incl. self-loops, number of dependency rows = original ecount()).
        Vertices = packages existing at dates[m]; vertex attribute 'pid'."""
        nodes = np.flatnonzero(self.first_m <= m)
        idx = np.full(self.npk, -1, dtype=np.int64)
        idx[nodes] = np.arange(len(nodes))
        sel = (self.lo <= m) & (self.hi >= m)
        ed = np.column_stack([idx[self.src[sel]], idx[self.dst[sel]]])
        g = igraph.Graph(n=len(nodes), edges=ed, directed=True)
        g.vs["pid"] = nodes
        return g, int(self.mult[sel].sum())


def degrees(g):
    """in/out as number of distinct neighbours (neighborhood_size order 1 minus self), as in create_graph."""
    n_in = np.asarray(g.neighborhood_size(order=1, mode="in")) - 1
    n_out = np.asarray(g.neighborhood_size(order=1, mode="out")) - 1
    return n_in, n_out


def transitive(g, n_in, n_out):
    """tr-in / tr-out (reachability set size minus self); only computed where the direct degree is positive (else 0)."""
    n = g.vcount()
    tr_in = np.zeros(n, dtype=np.int64)
    tr_out = np.zeros(n, dtype=np.int64)
    vi = np.flatnonzero(n_in > 0).tolist()
    vo = np.flatnonzero(n_out > 0).tolist()
    if vi:
        tr_in[vi] = np.asarray(g.neighborhood_size(vertices=vi, order=n, mode="in")) - 1
    if vo:
        tr_out[vo] = np.asarray(g.neighborhood_size(vertices=vo, order=n, mode="out")) - 1
    return tr_in, tr_out


# statistics, same semantics as the original notebooks
def evolution_regression(df, xlog=False, ylog=False, return_raw=False):
    results = collections.OrderedDict()
    for column in df.columns:
        s = df[column].dropna()
        time = pd.Series(s.index)
        X = 1 + (time - time.min()).dt.days
        X = np.log10(X) if xlog else X
        X = sm.add_constant(X.astype(float), prepend=False)
        y = s if not ylog else np.log10(s.apply(lambda v: max(v, 10e-5)))
        y = y.reset_index(drop=True).astype(float)
        result = sm.OLS(y, X).fit()
        results[column] = result if return_raw else result.rsquared
    return results


def evolution_linlog_regressions(df, return_raw=False):
    df = df.sort_index()
    rows = collections.OrderedDict()
    rows["lin-lin"] = evolution_regression(df, return_raw=return_raw)
    rows["lin-log"] = evolution_regression(df, ylog=True, return_raw=return_raw)
    rows["log-lin"] = evolution_regression(df, xlog=True, return_raw=return_raw)
    rows["log-log"] = evolution_regression(df, xlog=True, ylog=True, return_raw=return_raw)
    return pd.DataFrame(rows).T


def x_index(values):
    for i, d in enumerate(sorted(values, reverse=True)):
        if (i + 1) >= d:
            return d
    return 0


def gini(array):
    """helpers.gini, verbatim (adds 1e-7 to every value)."""
    array = np.asarray(array, dtype=float).flatten()
    if np.amin(array) < 0:
        array -= np.amin(array)
    array += 0.0000001
    array = np.sort(array)
    index = np.arange(1, array.shape[0] + 1)
    n = array.shape[0]
    return (np.sum((2 * index - n - 1) * array)) / (n * np.sum(array))


def lorenz_share_80(counts):
    """Share of units (sorted by count desc) needed to reach 80% of the total (first n with cum share >= 0.8)."""
    v = np.sort(np.asarray(counts, dtype=float))[::-1]
    cum = np.cumsum(v / v.sum())
    k = int(np.argmax(cum >= 0.8))
    return (k + 1) / len(v)
