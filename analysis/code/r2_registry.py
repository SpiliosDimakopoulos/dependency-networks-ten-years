"""Amendment R2.C registry anchor (PLAN.md, Amendment R2; tag plan-R2-2026-12-10).

usage (run in analysis/code; P18_DATA = data dir, P18_OUT = output dir, default out):
  python r2_registry.py build-cargo <db-dump.tar.gz> <outdir>   C1  crates.io dump -> <outdir>/rg_*_cargo.parquet (+ combined)
  python r2_registry.py build-cran  <allall.json[.gz]> <outdir> C1  crandb allall   -> <outdir>/rg_*_cran.parquet  (+ combined)
  python r2_registry.py match <eco>                             C2  S2 (s2xo rules) against rg -> out/r2/registry_match_<eco>.json
  python r2_registry.py compare <eco> [--differing-cells f.json | --results results/r2.json] C3  rgx against s2xo -> out/r2/registry_compare_<eco>.json
  python r2_registry.py totals                                  C4  registry totals for the seven (network, run time only)
  python r2_registry.py screen-scenarios <eco>                  C5  L1/L2 screen power -> out/r2/screen_scenarios_<eco>.json

Output layout of the rebuilds (what source "rg" in p18lib reads; same shape as S1; <outdir> = P18_DATA/pq in the run):
  rg_releases.parquet  eco, package, version, published (VARCHAR 'YYYY-MM-DD HH:MM:SS UTC' or NULL), yanked (BOOLEAN, Cargo
                       only, else NULL), date_field (VARCHAR: which field gave `published`: 'created_at' | 'Date/Publication' |
                       'crandb_file_date' | 'date' | 'none')
  rg_deps.parquet      eco, package, version, dependency, kind     (cargo kind 'normal'; cran 'depends' | 'imports')
  rg_manifest_<eco>.json  source, sha256, dump timestamp, counts (also per date field for CRAN)
  Per-ecosystem files rg_releases_<eco>.parquet / rg_deps_<eco>.parquet are written first; the combined files are the UNION
  of the per-ecosystem files present in <outdir>.
crandb streaming: ijson (kvitems) if importable, else a stdlib json.JSONDecoder.raw_decode member streamer (memory = one
package document). The crates.io dump is a tar.gz read as a stream; the three CSVs are copied to a scratch folder on disk
and joined by DuckDB (no CSV is loaded into Python memory).
"""
import collections, gzip, hashlib, io, json, math, os, re, shutil, sys, tarfile, time
import numpy as np
import pandas as pd
import duckdb

D = os.environ.get("P18_DATA", "/data")
OUT = os.environ.get("P18_OUT", "out")
ECOSYSTEMS = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
CARGO_KINDS = ("normal", "runtime")
CRAN_DATE_CHAIN = ("Date/Publication", "crandb_file_date", "date")
S1_DAY = "2020-01-12 23:59:59"
SNAP_2020 = "2020-01-01"
UA = "p18-registry-check/1.0"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sha256_file(path, chunk=1 << 24):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- C1 Cargo
def build_cargo(dump, outdir):
    """crates.io db-dump.tar.gz -> rg_releases_cargo.parquet / rg_deps_cargo.parquet. Returns the manifest dict.
    releases = versions (crate name, num, created_at; yanked kept, flag stored); rows = dependencies with kind 0 (normal) and
    optional = false, target = crate name (crates.csv id -> name)."""
    os.makedirs(outdir, exist_ok=True)
    tmp = os.path.join(outdir, "_cargo_csv")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    want = {"crates.csv", "versions.csv", "dependencies.csv"}
    meta = {}
    with tarfile.open(dump, "r|gz") as tf:  # sequential stream: no member is held in memory
        for m in tf:
            if not m.isfile():
                continue
            base = os.path.basename(m.name)
            if base in want and "/data/" in "/" + m.name.replace("\\", "/"):
                with open(os.path.join(tmp, base), "wb") as o:
                    shutil.copyfileobj(tf.extractfile(m), o, 1 << 22)
            elif base == "metadata.json":
                try:
                    meta = json.load(tf.extractfile(m))
                except Exception:
                    meta = {}
    missing = [w for w in want if not os.path.exists(os.path.join(tmp, w))]
    if missing:
        raise RuntimeError(f"crates.io dump lacks {missing}")
    con = duckdb.connect()
    opt = "header=true, all_varchar=true, quote='\"', escape='\"', max_line_size=10000000, ignore_errors=false"
    # created_at is a Postgres timestamp in UTC ('2014-11-20 23:46:22.226277+00'): the first 19 characters are the UTC time
    con.execute(f"""CREATE TABLE crates AS SELECT id, name FROM read_csv('{tmp}/crates.csv', {opt})""")
    con.execute(f"""CREATE TABLE rel AS SELECT 'cargo' AS eco, c.name AS package, v.num AS "version",
        strftime(TRY_CAST(substr(v.created_at, 1, 19) AS TIMESTAMP), '%Y-%m-%d %H:%M:%S') || ' UTC' published,
        (v.yanked = 't') yanked, 'created_at' date_field, v.id vid
        FROM read_csv('{tmp}/versions.csv', {opt}) v JOIN crates c ON c.id = v.crate_id""")
    con.execute(f"""CREATE TABLE dep AS SELECT 'cargo' AS eco, r.package, r."version", c.name AS dependency, 'normal' AS kind
        FROM read_csv('{tmp}/dependencies.csv', {opt}) d JOIN rel r ON r.vid = d.version_id
        JOIN crates c ON c.id = d.crate_id WHERE d.kind = '0' AND d.optional = 'f'""")
    rp, dp = f"{outdir}/rg_releases_cargo.parquet", f"{outdir}/rg_deps_cargo.parquet"
    con.execute(f"COPY (SELECT eco, package, version, published, yanked, date_field FROM rel) TO '{rp}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY (SELECT * FROM dep) TO '{dp}' (FORMAT parquet, COMPRESSION zstd)")
    man = {"eco": "cargo", "source": os.path.abspath(dump), "sha256": sha256_file(dump), "dump_timestamp": meta.get("timestamp"),
           "dump_meta": meta,
           "n_releases": con.execute("SELECT count(*) FROM rel").fetchone()[0],
           "n_yanked": con.execute("SELECT count(*) FROM rel WHERE yanked").fetchone()[0],
           "n_dep_rows": con.execute("SELECT count(*) FROM dep").fetchone()[0],
           "n_packages": con.execute("SELECT count(DISTINCT package) FROM rel").fetchone()[0],
           "rule": "kind 0 (normal), optional = false; target = crate name; yanked versions kept"}
    json.dump(man, open(f"{outdir}/rg_manifest_cargo.json", "w"), indent=1)
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    combine(outdir)
    return man


# ---------------------------------------------------------------- C1 CRAN
def iter_top_level(fobj, chunk=1 << 20):
    """Yield (key, value) of the members of a top-level JSON object read from a text file object, one member at a time.
    ijson.kvitems if importable; else a raw_decode streamer. Returns through a generator; module attribute JSON_STREAMER names
    the implementation used."""
    global JSON_STREAMER
    try:
        import ijson  # noqa
        JSON_STREAMER = "ijson"
        data = fobj.buffer if hasattr(fobj, "buffer") else fobj
        yield from ijson.kvitems(data, "")
        return
    except ImportError:
        pass
    JSON_STREAMER = "json.raw_decode"
    dec = json.JSONDecoder()
    buf, pos, eof = "", 0, False

    def more():
        nonlocal buf, pos, eof
        s = fobj.read(chunk)
        if not s:
            eof = True
            return False
        buf = buf[pos:] + s
        pos = 0
        return True

    def skip_ws(chars=" \t\r\n"):
        nonlocal pos
        while True:
            while pos < len(buf) and buf[pos] in chars:
                pos += 1
            if pos < len(buf):
                return True
            if not more():
                return False

    if not skip_ws() or buf[pos] != "{":
        raise ValueError("top-level JSON object expected")
    pos += 1
    while True:
        if not skip_ws(" \t\r\n,"):
            raise ValueError("unterminated top-level object")
        if buf[pos] == "}":
            return
        while True:  # key
            try:
                key, e = dec.raw_decode(buf, pos)
                break
            except json.JSONDecodeError:
                if not more():
                    raise
        pos = e
        if not skip_ws(" \t\r\n:"):
            raise ValueError("truncated after key")
        while True:  # value (a package document: always an object, so a truncated buffer always raises)
            try:
                val, e = dec.raw_decode(buf, pos)
                break
            except json.JSONDecodeError:
                if not more():
                    raise
        pos = e
        yield key, val


JSON_STREAMER = None


def parse_date(s):
    """A crandb date string -> 'YYYY-MM-DD HH:MM:SS UTC' (UTC) or None. Date-only strings get 00:00:00."""
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        t = pd.Timestamp(s.strip().replace(" UTC", "+00:00") if s.strip().endswith(" UTC") else s.strip())
    except Exception:
        return None
    if pd.isna(t):
        return None
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.strftime("%Y-%m-%d %H:%M:%S") + " UTC"


def release_date(vdoc):
    """Date/Publication, else crandb_file_date, else date; returns (published or None, field name or 'none')."""
    for f in CRAN_DATE_CHAIN:
        p = parse_date(vdoc.get(f))
        if p:
            return p, f
    return None, "none"


def _dep_names(x):
    if isinstance(x, dict):
        return list(x.keys())
    if isinstance(x, list):
        return [str(i) for i in x]
    if isinstance(x, str):
        return [x]
    return []


def cran_rows(pkg, vnum, vdoc):
    """Dependency rows of one CRAN release: Depends -> 'depends', Imports -> 'imports'; the pseudo-dependency R dropped."""
    out = []
    for field, kind in (("Depends", "depends"), ("Imports", "imports")):
        for d in _dep_names(vdoc.get(field)):
            if d != "R":
                out.append(("cran", pkg, vnum, d, kind))
    return out


def build_cran(allall, outdir, batch=200_000):
    """crandb allall.json (or .gz) -> rg_releases_cran.parquet / rg_deps_cran.parquet. Returns the manifest dict."""
    import pyarrow as pa, pyarrow.parquet as pq
    os.makedirs(outdir, exist_ok=True)
    op = gzip.open if str(allall).endswith(".gz") else open
    rsch = pa.schema([("eco", pa.string()), ("package", pa.string()), ("version", pa.string()), ("published", pa.string()),
                      ("yanked", pa.bool_()), ("date_field", pa.string())])
    dsch = pa.schema([("eco", pa.string()), ("package", pa.string()), ("version", pa.string()), ("dependency", pa.string()),
                      ("kind", pa.string())])
    rp, dp = f"{outdir}/rg_releases_cran.parquet", f"{outdir}/rg_deps_cran.parquet"
    rw, dw = pq.ParquetWriter(rp, rsch, compression="zstd"), pq.ParquetWriter(dp, dsch, compression="zstd")
    R, Dd = [], []
    fields = collections.Counter()
    n_pkg = n_rel = n_dep = 0

    def flush(force=False):
        nonlocal R, Dd
        if R and (force or len(R) >= batch):
            rw.write_table(pa.Table.from_pylist(R, schema=rsch))
            R = []
        if Dd and (force or len(Dd) >= batch):
            dw.write_table(pa.Table.from_pylist([dict(zip(("eco", "package", "version", "dependency", "kind"), r)) for r in Dd],
                                                schema=dsch))
            Dd = []

    with op(allall, "rt", encoding="utf-8") as f:
        for name, doc in iter_top_level(f):
            if not isinstance(doc, dict):
                continue
            n_pkg += 1
            for vnum, vdoc in (doc.get("versions") or {}).items():
                if not isinstance(vdoc, dict):
                    continue
                pub, fld = release_date(vdoc)
                fields[fld] += 1
                R.append({"eco": "cran", "package": name, "version": vnum, "published": pub, "yanked": None, "date_field": fld})
                rows = cran_rows(name, vnum, vdoc)
                Dd.extend(rows)
                n_rel += 1
                n_dep += len(rows)
            flush()
    flush(True)
    rw.close()
    dw.close()
    man = {"eco": "cran", "source": os.path.abspath(allall), "sha256": sha256_file(allall), "json_streamer": JSON_STREAMER,
           "n_packages": n_pkg, "n_releases": n_rel, "n_dep_rows": n_dep, "date_field_counts": dict(fields),
           "rule": "date: Date/Publication, else crandb_file_date, else date; rows Depends+Imports, R dropped"}
    json.dump(man, open(f"{outdir}/rg_manifest_cran.json", "w"), indent=1)
    combine(outdir)
    return man


def combine(outdir):
    """rg_releases.parquet / rg_deps.parquet = union of the per-ecosystem files present."""
    con = duckdb.connect()
    for kind in ("releases", "deps"):
        parts = [f"SELECT * FROM '{outdir}/rg_{kind}_{e}.parquet'" for e in ECOSYSTEMS
                 if os.path.exists(f"{outdir}/rg_{kind}_{e}.parquet")]
        if parts:
            con.execute(f"COPY ({' UNION ALL BY NAME '.join(parts)}) TO '{outdir}/rg_{kind}.parquet' (FORMAT parquet, COMPRESSION zstd)")
    con.close()


# ---------------------------------------------------------------- C2 matching
def match_core(con, edge_from="2017-01-01"):
    """C2 on four tables of `con`: s2_rel, rg_rel (package, version, t TIMESTAMP) and s2_dep, rg_dep (package, version,
    dependency, kind), already restricted to the same cutoff and cleaned. A (package, version) listed twice on one side is one
    release with its earliest date (R2-AMBIGUOUS); rows are a multiset per (package, version, dependency, kind).
    Returns the C2 dict: counts of the three splits by year, date differences, and the edge agreement of C3."""
    c = con
    c.execute("""CREATE OR REPLACE TEMP TABLE a_rel AS SELECT package, version, min(t) t FROM s2_rel GROUP BY ALL""")
    c.execute("""CREATE OR REPLACE TEMP TABLE b_rel AS SELECT package, version, min(t) t FROM rg_rel GROUP BY ALL""")
    c.execute("CREATE OR REPLACE TEMP TABLE a_pk AS SELECT DISTINCT package FROM a_rel")
    c.execute("CREATE OR REPLACE TEMP TABLE b_pk AS SELECT DISTINCT package FROM b_rel")
    one = lambda q: c.execute(q).fetchone()[0]
    R = {"n_packages": {"s2": one("SELECT count(*) FROM a_pk"), "rg": one("SELECT count(*) FROM b_pk"),
                        "both": one("SELECT count(*) FROM a_pk JOIN b_pk USING (package)")},
         "n_releases": {"s2": one("SELECT count(*) FROM a_rel"), "rg": one("SELECT count(*) FROM b_rel")}}
    R["n_packages"]["s2_only"] = R["n_packages"]["s2"] - R["n_packages"]["both"]
    R["n_packages"]["rg_only"] = R["n_packages"]["rg"] - R["n_packages"]["both"]

    def by_year(q):
        return {str(int(y)): int(n) for y, n in c.execute(q).fetchall() if y is not None and n}

    def tot(d):
        return int(sum(d.values()))

    # (i) packages missing on either side: their releases by year of release
    i_s2 = by_year("SELECT year(t), count(*) FROM a_rel WHERE package NOT IN (SELECT package FROM b_pk) GROUP BY 1 ORDER BY 1")
    i_rg = by_year("SELECT year(t), count(*) FROM b_rel WHERE package NOT IN (SELECT package FROM a_pk) GROUP BY 1 ORDER BY 1")
    # (ii) releases missing within matched packages
    ii_s2 = by_year("""SELECT year(r.t), count(*) FROM a_rel r JOIN b_pk USING (package) LEFT JOIN b_rel b
        ON b.package = r.package AND b.version = r.version WHERE b.version IS NULL GROUP BY 1 ORDER BY 1""")
    ii_rg = by_year("""SELECT year(r.t), count(*) FROM b_rel r JOIN a_pk USING (package) LEFT JOIN a_rel a
        ON a.package = r.package AND a.version = r.version WHERE a.version IS NULL GROUP BY 1 ORDER BY 1""")
    c.execute("""CREATE OR REPLACE TEMP TABLE m_rel AS SELECT a.package, a.version, a.t ta, b.t tb
        FROM a_rel a JOIN b_rel b USING (package, version)""")
    R["n_releases"]["matched"] = one("SELECT count(*) FROM m_rel")
    R["missing_packages"] = {"s2_only_releases_by_year": i_s2, "rg_only_releases_by_year": i_rg,
                             "s2_only_releases": tot(i_s2), "rg_only_releases": tot(i_rg)}
    R["missing_releases"] = {"in_rg_by_year": ii_s2, "in_s2_by_year": ii_rg, "in_rg": tot(ii_s2), "in_s2": tot(ii_rg)}
    # (iii) rows within matched releases: multiset of (dependency, kind) per matched release
    c.execute("""CREATE OR REPLACE TEMP TABLE a_n AS SELECT d.package, d.version, d.dependency, d.kind, count(*) n
        FROM s2_dep d JOIN m_rel m USING (package, version) GROUP BY ALL""")
    c.execute("""CREATE OR REPLACE TEMP TABLE b_n AS SELECT d.package, d.version, d.dependency, d.kind, count(*) n
        FROM rg_dep d JOIN m_rel m USING (package, version) GROUP BY ALL""")
    c.execute("""CREATE OR REPLACE TEMP TABLE ab_n AS SELECT package, "version", dependency, kind,
        coalesce(a.n, 0) na, coalesce(b.n, 0) nb FROM a_n a FULL JOIN b_n b USING (package, "version", dependency, kind)""")
    c.execute("""CREATE OR REPLACE TEMP TABLE ab_y AS SELECT year(m.ta) y, m.ta, x.na, x.nb
        FROM ab_n x JOIN m_rel m USING (package, version)""")
    iii_rg = by_year("SELECT y, sum(greatest(na - nb, 0)) FROM ab_y GROUP BY 1 ORDER BY 1")  # rows S2 has, rg lacks
    iii_s2 = by_year("SELECT y, sum(greatest(nb - na, 0)) FROM ab_y GROUP BY 1 ORDER BY 1")
    rows_a, rows_b = one("SELECT coalesce(sum(na), 0) FROM ab_n"), one("SELECT coalesce(sum(nb), 0) FROM ab_n")
    R["missing_rows"] = {"in_rg_by_year": iii_rg, "in_s2_by_year": iii_s2, "in_rg": tot(iii_rg), "in_s2": tot(iii_s2),
                         "rows_s2_matched": int(rows_a), "rows_rg_matched": int(rows_b),
                         "share_missing_in_rg": (tot(iii_rg) / rows_a if rows_a else None),
                         "share_missing_in_s2": (tot(iii_s2) / rows_b if rows_b else None)}
    # shares of releases by year
    ya = by_year("SELECT year(t), count(*) FROM a_rel GROUP BY 1 ORDER BY 1")
    yb = by_year("SELECT year(t), count(*) FROM b_rel GROUP BY 1 ORDER BY 1")
    R["releases_by_year"] = {"s2": ya, "rg": yb}
    R["shares_by_year"] = {
        "s2_releases_missing_in_rg": {y: (i_s2.get(y, 0) + ii_s2.get(y, 0)) / n for y, n in ya.items() if n},
        "rg_releases_missing_in_s2": {y: (i_rg.get(y, 0) + ii_rg.get(y, 0)) / n for y, n in yb.items() if n}}
    # date differences S2 published - registry date, days, matched releases
    d = c.execute("""SELECT epoch(ta - tb) / 86400.0 FROM m_rel""").fetchnumpy()
    d = np.asarray(list(d.values())[0], dtype=float)
    R["date_diff_days"] = ({"n": int(len(d)), "median": float(np.median(d)), "share_within_1d": float(np.mean(np.abs(d) <= 1.0)),
                            "mean": float(d.mean()), "p05": float(np.quantile(d, 0.05)), "p95": float(np.quantile(d, 0.95))}
                           if len(d) else {"n": 0, "median": None, "share_within_1d": None})
    # C3 edge agreement: matched releases released edge_from .. cutoff (S2 date), key (matched release, dependency, kind)
    inter = c.execute(f"""SELECT coalesce(sum(least(na, nb)), 0), coalesce(sum(greatest(na, nb)), 0)
        FROM ab_y WHERE ta >= TIMESTAMP '{edge_from}'""").fetchone()
    R["edge_agreement"] = {"from": edge_from, "intersection": int(inter[0]), "union": int(inter[1]),
                           "jaccard": (1.0 if inter[1] == 0 else float(inter[0]) / float(inter[1]))}
    n_m = one(f"SELECT count(*) FROM m_rel WHERE ta >= TIMESTAMP '{edge_from}'")
    R["edge_agreement"]["matched_releases"] = n_m
    return R


def multiset_jaccard(a, b):
    """Jaccard agreement of two multisets of keys (Counters or iterables); an empty union is 1."""
    a, b = collections.Counter(a), collections.Counter(b)
    keys = set(a) | set(b)
    union = sum(max(a[k], b[k]) for k in keys)
    return 1.0 if union == 0 else sum(min(a[k], b[k]) for k in keys) / union


def edge_keys(rows):
    """Keys (matched release, dependency, kind) from rows (package, version, dependency, kind): the release is part of the key,
    so swapped or offsetting errors between releases cannot cancel."""
    return collections.Counter((p, v, d, k) for p, v, d, k in rows)


def _clean_sql(table_sql, eco):
    from p18lib import NA_SQL
    return (f"SELECT package, version, t FROM ({table_sql}) WHERE package IS NOT NULL AND version IS NOT NULL AND t IS NOT NULL "
            f"AND t >= TIMESTAMP '1980-01-01' AND package NOT IN {NA_SQL} AND version NOT IN {NA_SQL}")


def _cutoff(eco, override=None):
    if override:
        return override
    p = f"{OUT}/r1/cutoff.json"
    if not os.path.exists(p):
        raise RuntimeError(f"{p} missing: the R1.C cutoff c_e is required (CRAN 2025-03-31)")
    return json.load(open(p))["cutoff"][eco]


def match(eco, pq_dir=None, cutoff=None, rg_dir=None):
    """C2 for one ecosystem from the S2 parquet (s2xo rules: loader filters, cutoff c_e, runtime kinds, Cargo optional rows
    removed) and the rg parquet. Returns the dict of match_core plus the inputs."""
    import p18lib as L
    pq_dir, rg_dir, ce = pq_dir or f"{D}/pq", rg_dir or pq_dir or f"{D}/pq", _cutoff(eco, cutoff)
    kinds = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kinds_s2.json")))
    s = L.Source("s2", pq_dir, kinds=kinds, cutoff=ce, no_optional=(eco == "cargo"))
    c = s.con
    c.execute(f"CREATE TEMP TABLE s2_rel AS {_clean_sql(s._rel_sql(eco), eco)}")
    k = ", ".join(f"'{x}'" for x in kinds[eco])
    opt = " AND coalesce(lower(d.optional), 'f') NOT IN ('t', 'true')" if eco == "cargo" else ""
    c.execute(f"""CREATE TEMP TABLE s2_dep AS SELECT p.name AS package, v.number AS "version", d.package_name AS dependency,
        CASE WHEN d.kind IN ('runtime', 'normal') AND '{eco}' = 'cargo' THEN 'normal' ELSE d.kind END AS kind
        FROM '{pq_dir}/s2_deps.parquet' d JOIN '{pq_dir}/s2_versions.parquet' v ON d.version_id = v.id
        JOIN '{pq_dir}/s2_packages.parquet' p ON v.package_id = p.id
        WHERE v.eco='{eco}' AND d.kind IN ({k}){opt} AND d.package_name <> 'R'""")
    c.execute(f"""CREATE TEMP TABLE rg_rel AS SELECT * FROM ({_clean_sql(
        f"SELECT package, version, {L.TS.format(c='published')} t FROM '{rg_dir}/rg_releases.parquet' WHERE eco='{eco}'", eco)}
        ) WHERE t <= TIMESTAMP '{ce}'""")
    c.execute(f"""CREATE TEMP TABLE rg_dep AS SELECT package, "version", dependency, kind
        FROM '{rg_dir}/rg_deps.parquet' WHERE eco='{eco}'""")
    c.execute("DELETE FROM s2_dep WHERE (package, version) NOT IN (SELECT package, version FROM s2_rel)")
    R = match_core(c)
    R.update({"eco": eco, "cutoff": ce, "rule": "C2; S2 = s2xo rules, rows before the target-name filter, kind-normalised"})
    return R


# ---------------------------------------------------------------- C3 tolerances, evaluability, flags
REL_TOL, ABS_TOL, GINI_TOL = 0.05, 0.02, 0.02
EVAL_SHARE = 0.90
EDGE_MIN = 0.95
RMST_TOL_DAYS, P60_TOL = 7.0, 0.02
# measures whose tolerance is relative to the registry value (counts and medians); every other ledger measure is a share, a
# ratio or the Gini (absolute). R2-AMBIGUOUS: `ecount/vcount` and `tr_ratio` are ratios -> absolute 0.02 as written, which is
# strict for a ratio of tens; `x_index_in` and `impact5` are counts of packages/degree -> relative.
COUNT_MEASURES = {"packages", "packages_at_month", "ecount", "impact5", "monthly_updates", "x_index_in", "tr_out_median",
                  "dependency_rows", "vcount"}
GINI_MEASURES = {"gini_in"}
SCHEDULE_OF_KIND = {"series": None, "cumulative": None, "level": "snapshot"}


def tolerance_class(measure):
    base = measure.split("[")[0]
    if base in GINI_MEASURES:
        return "gini"
    if base in COUNT_MEASURES:
        return "relative"
    return "absolute"


def within_tolerance(reg, s2, measure):
    """True if the two values agree for this measure. Values None/NaN are not comparable (caller handles). Relative: denominator
    = the registry value; both zero agree, one zero disagree."""
    cls = tolerance_class(measure)
    if cls == "relative":
        if reg == 0 and s2 == 0:
            return True
        if reg == 0 or s2 == 0:
            return False
        return abs(s2 - reg) / abs(reg) <= REL_TOL + 1e-12
    return abs(s2 - reg) <= (GINI_TOL if cls == "gini" else ABS_TOL) + 1e-12


def _num(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _month(d):
    return pd.Timestamp(d).strftime("%Y-%m-%d")


def scheduled_dates(schedule, cutoff, post_start="2017-01-01", pre_snapshot="2017-01-01", post_snapshot=None):
    """Scheduled post-window observation keys of a measure: monthly -> month starts post_start..month(cutoff); quarterly ->
    quarter starts (Jan, Apr, Jul, Oct) in that range; year -> the post year (2024) as the single key 'year'; snapshot -> the
    two snapshot dates pre and post (the post snapshot = the month start after c_e, at most 2025-06-01).
    R2-AMBIGUOUS: the post year is fixed at 2024 (R2.0: "Year measures: pre = 2016, post = 2024"); the key of a year
    observation is '2024'."""
    ce = pd.Timestamp(cutoff)
    last = ce.to_period("M").to_timestamp()
    ms = pd.date_range(post_start, last, freq="MS")
    if schedule == "monthly":
        return [d.strftime("%Y-%m-%d") for d in ms]
    if schedule == "quarterly":
        return [d.strftime("%Y-%m-%d") for d in ms if d.month in (1, 4, 7, 10)]
    if post_snapshot is None:
        post_snapshot = min((ce.to_period("M") + 1).to_timestamp(), pd.Timestamp("2025-06-01")).strftime("%Y-%m-%d")
    if schedule == "year":
        return ["2024"]
    if schedule == "snapshot":
        return [_month(pre_snapshot), _month(post_snapshot)]
    raise ValueError(schedule)


def evaluable(reg_obs, s2_obs, scheduled):
    """A measure is evaluable if both sources have a value at >= 90% of its scheduled observations. reg_obs, s2_obs: dict
    key -> value. Returns (bool, n_both, n_scheduled)."""
    both = sum(1 for k in scheduled if _num(reg_obs.get(k)) is not None and _num(s2_obs.get(k)) is not None)
    n = len(scheduled)
    return (n > 0 and both >= EVAL_SHARE * n - 1e-12), both, n


def compare_measure(measure, schedule, reg_obs, s2_obs, scheduled):
    """One measure: evaluability on its schedule, and every common observation (both sources have a value) checked against its
    tolerance. Returns {'evaluable', 'n_both', 'n_scheduled', 'n_common', 'disagreements': [(key, reg, s2)]}."""
    ev, nb, ns = evaluable(reg_obs, s2_obs, scheduled)
    dis, common = [], 0
    for k in sorted(set(reg_obs) & set(s2_obs)):
        r, s = _num(reg_obs[k]), _num(s2_obs[k])
        if r is None or s is None:
            continue
        common += 1
        if not within_tolerance(r, s, measure):
            dis.append((k, r, s))
    return {"measure": measure, "tolerance": tolerance_class(measure), "schedule": schedule, "evaluable": ev,
            "n_both": nb, "n_scheduled": ns, "n_common": common, "disagreements": dis}


def compare_survival(reg, s2):
    """F14 / F16 per ecosystem, post window: rmst365_diff (days, tolerance 7) and p60_required / p60_not_required (1 - S(60 d),
    tolerance 0.02). reg, s2: dicts with those keys (None = not estimable). Returns {key: {evaluable, agree, reg, s2}}."""
    res = {}
    for k, tol in (("rmst365_diff", RMST_TOL_DAYS), ("p60_required", P60_TOL), ("p60_not_required", P60_TOL)):
        r, s = _num(reg.get(k)), _num(s2.get(k))
        res[k] = {"evaluable": r is not None and s is not None, "reg": r, "s2": s,
                  "agree": (None if r is None or s is None else abs(s - r) <= tol + 1e-12)}
    return res


def combine_flags(rebuild_ok, measures_evaluable, measure_disagreements, edge_jaccard, differing_cells, survival=None):
    """C3 flags and outcome. disagreement_observed = any measure outside tolerance, edge agreement below 0.95, any survival
    quantity outside tolerance, or any eligible cell whose single-window status differs (`differing_cells`, the list P2
    returns). evidence_unavailable = rebuild failed, a measure not evaluable, edge agreement not computable or a survival
    quantity not evaluable. Outcome: disagreement wins over unavailable (an observed discrepancy is never erased by missing
    evidence)."""
    dis_reasons, una_reasons = [], []
    if measure_disagreements:
        dis_reasons.append(f"{len(measure_disagreements)} measure observation(s) outside tolerance")
    if edge_jaccard is not None and edge_jaccard < EDGE_MIN:
        dis_reasons.append(f"edge agreement {edge_jaccard:.4f} < {EDGE_MIN}")
    if differing_cells:
        dis_reasons.append(f"{len(differing_cells)} cell(s) with a differing single-window status")
    for k, v in (survival or {}).items():
        if v.get("agree") is False:
            dis_reasons.append(f"{k} outside tolerance")
        if not v.get("evaluable"):
            una_reasons.append(f"{k} not evaluable")
    if not rebuild_ok:
        una_reasons.append("rebuild failed")
    if not measures_evaluable:
        una_reasons.append("a measure is not evaluable")
    if edge_jaccard is None:
        una_reasons.append("edge agreement not computable")
    dis, una = bool(dis_reasons), bool(una_reasons)
    outcome = ("disagreement observed" if dis else
               "validated against a registry source" if not una else "validation unavailable")
    return {"disagreement_observed": dis, "evidence_unavailable": una, "outcome": outcome,
            "disagreement_reasons": dis_reasons, "unavailable_reasons": una_reasons,
            "source_sensitive_registry_cells": sorted(differing_cells or [])}


def observations(block):
    """Normalise one measure of an out/<config>/<eco>.json "r2" block (P3's layout) to {key: value}: a list of [date, value]
    pairs, a dict key -> value, or a scalar (key 'value'). R2-AMBIGUOUS: the exact keys of P3's block are read by name from the
    ledger measures; a missing key is an unavailable measure."""
    if block is None:
        return {}
    if isinstance(block, dict):
        return {str(_month(k) if re.match(r"^\d{4}-\d{2}", str(k)) and len(str(k)) > 4 else k): v for k, v in block.items()}
    if isinstance(block, (list, tuple)):
        return {_month(p[0]) if re.match(r"^\d{4}-\d{2}", str(p[0])) else str(p[0]): p[1] for p in block}
    return {"value": block}


def cell_key(cell):
    """Observation key of a ledger cell: the measure name, plus @N for the tr_out_share_ge family (one cell per N)."""
    return cell["measure"] + (f"@{cell['n_min']}" if cell.get("n_min") is not None else "")


def level_args(sched, key, post_snapshot=None):
    """(snapshot month "YYYY-MM", year "YYYY") passed to results_r2.level_of for one scheduled key, the mapping results_r2.specs
    uses for its post window: snapshot schedule -> the key is the snapshot date, its year is the key's year; year schedule ->
    the key IS the year (post: 2024) and the snapshot is the post snapshot; monthly / quarterly keys -> that month and year."""
    if sched == "year":
        return (post_snapshot or key)[:7], key[:4]
    return key[:7], key[:4]


def cell_observations(d, cell, sched, cutoff, post_snapshot=None):
    """{scheduled key: value} of one ledger cell read from one config output `d` through the SAME adapters results_r2 uses
    (series_of for series and cumulative cells, level_of for level cells). Keys are those of scheduled_dates()."""
    import results_r2 as R
    if d is None:
        return {}
    if cell.get("kind", "series") in ("series", "cumulative"):
        s = R.series_of(d, cell["measure"])
        return {} if s is None else {_month(k): v for k, v in zip(*s)}
    keys = scheduled_dates(sched, cutoff, post_snapshot=post_snapshot)
    out = {}
    for k in keys:
        v = R.level_of(d, cell, *level_args(sched, k, post_snapshot))
        if v is not None:
            out[k] = v
    return out


def survival_estimates(out_dir, cfg, eco, ce_month):
    """Post-window per-ecosystem estimates from the config's interval file: rmst365_diff (RMST not required - required, days,
    point estimate of r2_stats.f14_pooled for this ecosystem alone) and p60_required / p60_not_required (1 - S(60 d), point
    estimate of r2_stats.f16). None when the file is missing or a group is not estimable."""
    import results_r2 as R
    import r2_stats as S
    df = R.Data(out_dir).intervals(cfg, eco)
    if df is None:
        return {}
    w = R.window_intervals(df, "2017-01", ce_month)
    if not len(w):
        return {}
    f14 = S.f14_pooled(w, B=1, seed=18)
    f16 = S.f16(w, B=1, seed=18).get(eco, {})
    return {"rmst365_diff": ((f14.get("per_eco") or {}).get(eco) or {}).get("diff"),
            "p60_required": (f16.get("required") or {}).get("p60"),
            "p60_not_required": (f16.get("not_required") or {}).get("p60")}


def differing_cells_from(results_path, eco):
    """Cells of `eco` whose single-window status differs between rgx and s2xo, from results/r2.json (comparisons.registry,
    written by results_r2.py)."""
    r = json.load(open(results_path, encoding="utf8"))
    reg = (r.get("comparisons") or {}).get("registry") or {}
    return sorted(k for k, v in reg.items() if k.split(":")[-1] == eco and v.get("available") and v.get("differs"))


def compare(eco, ledger_path="r2_claims.json", rgx_path=None, s2_path=None, match_path=None, differing_cells=None,
            cutoff=None, out_dir=None):
    """C3 for one ecosystem: every ledger measure of `eco` (eligible or not) read from out/rgx/<eco>.json and
    out/s2xo/<eco>.json through the results_r2 adapters, survival estimates from the interval files, plus the C2 edge agreement
    and the cells with a differing single-window status (`differing_cells`; run_r2.sh passes them from results/r2.json)."""
    led = json.load(open(ledger_path, encoding="utf8"))
    out_dir = out_dir or OUT
    rgx_path = rgx_path or f"{out_dir}/rgx/{eco}.json"
    s2_path = s2_path or f"{out_dir}/s2xo/{eco}.json"
    match_path = match_path or f"{out_dir}/r2/registry_match_{eco}.json"
    ce = _cutoff(eco, cutoff)
    rebuild_ok = os.path.exists(rgx_path) and os.path.exists(s2_path)
    meas = {}
    for cell in led["cells"]:
        if cell["ecosystem"] != eco or cell["measure"].startswith(("rmst", "p_next")):
            continue
        sched = {"monthly": "monthly", "quarterly": "quarterly"}.get(cell.get("grid")) or (
            "year" if cell.get("period") == "year" else "snapshot")
        meas.setdefault(cell_key(cell), (cell, sched))
    for m in ("packages_at_month", "ecount"):
        meas.setdefault(m, ({"kind": "series", "measure": m}, "monthly"))
    out = {"eco": eco, "cutoff": ce, "measures": {}, "rebuild_ok": rebuild_ok}
    dis_all, all_ev = [], True
    if rebuild_ok:
        reg = json.load(open(rgx_path, encoding="utf8"))
        s2 = json.load(open(s2_path, encoding="utf8"))
        ps = ((s2.get("r2") or {}).get("snapshots") or {}).get("post")
        ps = ps + "-01" if ps else None
        for m, (cell, sched) in sorted(meas.items()):
            ro = cell_observations(reg, cell, sched, ce, ps)
            so = cell_observations(s2, cell, sched, ce, ps)
            r = compare_measure(m, sched, ro, so, scheduled_dates(sched, ce, post_snapshot=ps))
            out["measures"][m] = r
            all_ev &= r["evaluable"]
            dis_all += [(m,) + d for d in r["disagreements"]]
        cm = pd.Timestamp(ce).strftime("%Y-%m")
        out["survival"] = compare_survival(survival_estimates(out_dir, "rgx", eco, cm), survival_estimates(out_dir, "s2xo", eco, cm))
    edge = None
    if os.path.exists(match_path):
        ea = json.load(open(match_path))["edge_agreement"]
        edge = ea["jaccard"] if ea["matched_releases"] else None
    out["edge_jaccard"] = edge
    out["flags"] = combine_flags(rebuild_ok, all_ev, dis_all, edge, differing_cells or [], out.get("survival"))
    return out


# ---------------------------------------------------------------- C4 totals
TOTALS_QUERIES = {
    # (url, what it counts); R2-AMBIGUOUS: the endpoints are the documented public ones, not verified offline
    "cargo": [("https://crates.io/api/v1/summary", "packages", "num_crates")],
    "npm": [("https://replicate.npmjs.com/_all_docs?limit=0", "packages", "total_rows")],
    "nuget": [("https://azuresearch-usnc.nuget.org/query?take=0&prerelease=true&semVerLevel=2.0.0", "packages", "totalHits")],
    "packagist": [("https://packagist.org/statistics.json", "packages", "totals.packages"),
                  ("https://packagist.org/statistics.json", "releases", "totals.versions")],
    "rubygems": [("https://index.rubygems.org/names", "packages", "lines"), ("https://index.rubygems.org/versions", "releases", "versions")],
    "cpan": [("https://fastapi.metacpan.org/v1/distribution/_search?size=0", "packages", "hits.total"),
             ("https://fastapi.metacpan.org/v1/release/_search?size=0", "releases", "hits.total")],
    "cran": [],  # from the crandb rebuild manifest (rg_manifest_cran.json)
}


def dig(obj, path):
    for p in path.split("."):
        obj = obj[p]
    if isinstance(obj, dict) and "value" in obj:  # Elasticsearch 7: hits.total = {"value": n}
        obj = obj["value"]
    return obj


def _http(url, timeout=120):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def run_query(url, what, path):
    """One recorded query: {url, what, date (UTC ISO), value | error}."""
    rec = {"url": url, "what": what, "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        with _http(url) as r:
            rec["status"] = r.status
            if path == "lines":
                rec["value"] = sum(1 for l in r if l.strip() and l.strip() != b"---")
            elif path == "versions":  # index.rubygems.org/versions: 'name v1,v2,-v3 md5' (a leading - marks a yank): count tokens
                n = 0
                for l in r:
                    p = l.split()
                    if len(p) >= 2 and not l.startswith(b"created_at") and l.strip() != b"---":
                        n += len(p[1].split(b","))
                rec["value"] = n
            else:
                rec["value"] = dig(json.load(r), path)
    except Exception as e:  # recorded, never raised: a registry that is down is a missing total, not a crash
        rec["error"] = f"{type(e).__name__}: {e}"
    return rec


def totals(pq_dir=None, rg_dir=None):
    """C4: per registry the recorded queries, and S2's own totals at the dump date (no cutoff) beside them."""
    pq_dir = pq_dir or f"{D}/pq"
    R = {"date": time.strftime("%Y-%m-%d", time.gmtime()), "registries": {}}
    for e in ECOSYSTEMS:
        qs = [run_query(*q) for q in TOTALS_QUERIES[e]]
        entry = {"queries": qs}
        for q in qs:
            if "value" in q:
                entry[q["what"]] = q["value"]
        mf = os.path.join(rg_dir or pq_dir, f"rg_manifest_{e}.json")
        if e in ("cargo", "cran") and os.path.exists(mf):
            m = json.load(open(mf))
            entry.setdefault("packages", m["n_packages"])
            entry["releases"] = m["n_releases"]
            entry["from_dump"] = {"source": m.get("source"), "sha256": m.get("sha256"), "timestamp": m.get("dump_timestamp")}
        try:
            entry["s2"] = s2_totals(e, pq_dir)
        except Exception as ex:
            entry["s2"] = {"error": f"{type(ex).__name__}: {ex}"}
        R["registries"][e] = entry
    return R


def s2_totals(eco, pq_dir):
    import p18lib as L
    kinds = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kinds_s2.json")))
    s = L.Source("s2", pq_dir, kinds=kinds)
    q = _clean_sql(s._rel_sql(eco), eco)
    n, p = s.con.execute(f"SELECT count(*), count(DISTINCT package) FROM ({q})").fetchone()
    return {"packages": p, "releases": n, "note": "after the loader filters, no cutoff"}


# ---------------------------------------------------------------- C5 screen power
def thin_rows(n, rate, rng):
    """L2: independent Bernoulli thinning of every dependency row with probability `rate` (per version, the number of kept rows
    is Binomial(n, 1 - rate), the same law as row-wise draws). Returns (kept counts, achieved rate = removed / total)."""
    n = np.asarray(n, dtype=np.int64)
    kept = rng.binomial(n, 1.0 - rate)
    tot = int(n.sum())
    return kept, (float(1.0 - kept.sum() / tot) if tot else 0.0)


def remove_packages(pkg, exists, rate, rng):
    """L1: remove round(rate * N) whole packages drawn uniformly without replacement from the packages that exist at 2020-01
    (`exists`: bool per package index). Returns bool array `removed` per package index. Their versions go (history-wide); the
    row counts of surviving versions are untouched (incoming rows of survivors stay)."""
    ids = np.flatnonzero(exists)
    k = int(round(rate * len(ids)))
    rm = np.zeros(len(exists), dtype=bool)
    if k:
        rm[rng.choice(ids, size=k, replace=False)] = True
    return rm


def hist_by_year(year, n, years=range(2012, 2025)):
    """{year: {n_rows: versions}} for the screen (2012-2024)."""
    h = {}
    year, n = np.asarray(year), np.asarray(n)
    for y in years:
        m = year == y
        if m.any():
            u, c = np.unique(n[m], return_counts=True)
            h[y] = {int(a): int(b) for a, b in zip(u, c)}
    return h


def screen_flag(hist, k, years=range(2017, 2025)):
    """The R1.C screen on one history (r1_stats._stats and _flag, reused): flagged if any year 2017-2024 is flagged with the
    tightened k. k None (no tightened k qualified): the frozen screen applies; its histogram form (share of versions with rows
    below half of the 2012-2016 median) is used, since only this is recomputable from a row-count histogram
    (R2-AMBIGUOUS: the frozen screen's dated-share test cannot change under the perturbations and is not recomputed)."""
    import r1_stats as R1
    S, Q = {}, {}
    for y, h in hist.items():
        S[y], Q[y] = R1._stats(h)
    if k is not None:
        return [int(y) for y in years if y in S and R1._flag(y, S, Q, k)]
    base = sorted(S[y] for y in range(2012, 2017) if y in S and S[y] is not None)
    med = base[len(base) // 2] if base else 0
    return [int(y) for y in years if y in S and S[y] is not None and S[y] < med / 2]


def clopper_pearson(x, n, alpha=0.05):
    from scipy.stats import beta
    if n == 0:
        return (None, None)
    lo = 0.0 if x == 0 else float(beta.ppf(alpha / 2, x, n - x + 1))
    hi = 1.0 if x == n else float(beta.ppf(1 - alpha / 2, x + 1, n - x))
    return (lo, hi)


def screen_scenarios(pkg, year, n, exists, loss_rate, k, sims=200, seed0=18):
    """C5 for one ecosystem. Per dated S2 version: package index `pkg`, calendar year `year`, runtime row count `n`; `exists`:
    bool per package index (package exists in the S2 snapshot at 2020-01); `loss_rate` from s1l vs s2l; `k`: the R1.C tightened k
    (None = frozen screen). Seeds seed0 + simulation index. Power = share of simulated histories flagged, with the exact
    binomial 95% interval, beside the unperturbed outcome; an ecosystem flagged unperturbed has power 'not interpretable'."""
    pkg, year, n = np.asarray(pkg), np.asarray(year), np.asarray(n)
    base = screen_flag(hist_by_year(year, n), k)
    res = {"loss_rate": float(loss_rate), "k": k, "unperturbed_flagged_years": base, "unperturbed_flagged": bool(base),
           "sims": sims, "scenarios": {}}
    for sc in ("L1", "L2"):
        hit, ach = 0, []
        for i in range(sims):
            rng = np.random.default_rng(seed0 + i)
            if sc == "L1":
                rm = remove_packages(pkg, exists, loss_rate, rng)
                keep = ~rm[pkg]
                h = hist_by_year(year[keep], n[keep])
                ach.append(float(rm[exists].sum() / max(1, exists.sum())))
            else:
                kept, a = thin_rows(n, loss_rate, rng)
                h = hist_by_year(year, kept)
                ach.append(a)
            hit += bool(screen_flag(h, k))
        lo, hi = clopper_pearson(hit, sims)
        res["scenarios"][sc] = {"flagged": hit, "power": hit / sims, "ci95": [lo, hi],
                                "achieved_rate_mean": float(np.mean(ach)),
                                "achieved_rate_min": float(np.min(ach)), "achieved_rate_max": float(np.max(ach)),
                                "power_status": "not interpretable" if base else "interpretable"}
    return res


def loss_rate_2020(c, eco, pq_dir, s1_day=S1_DAY):
    """Denominator = packages of the s1l snapshot at 2020-01 (first release <= 2020-01-01 within the s1l cutoff), numerator =
    those absent from the s2l snapshot at 2020-01 (NuGet compared case-folded, as S2 lower-cases ids)."""
    import p18lib as L
    kinds = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kinds_s2.json")))
    snap = f"t <= TIMESTAMP '{SNAP_2020}'"
    s1 = L.Source("s1", pq_dir, con=c, cutoff=s1_day)
    s2 = L.Source("s2", pq_dir, con=c, kinds=kinds, cutoff=s1_day)
    f = (lambda x: f"lower({x})") if eco == "nuget" else (lambda x: x)
    c.execute(f"CREATE OR REPLACE TEMP TABLE l1 AS SELECT DISTINCT {f('package')} p FROM ({_clean_sql(s1._rel_sql(eco), eco)}) WHERE {snap}")
    c.execute(f"CREATE OR REPLACE TEMP TABLE l2 AS SELECT DISTINCT {f('package')} p FROM ({_clean_sql(s2._rel_sql(eco), eco)}) WHERE {snap}")
    den = c.execute("SELECT count(*) FROM l1").fetchone()[0]
    miss = c.execute("SELECT count(*) FROM l1 WHERE p NOT IN (SELECT p FROM l2)").fetchone()[0]
    return {"denominator": den, "absent_from_s2": miss, "rate": (miss / den if den else None)}


def screen_scenarios_eco(eco, pq_dir=None, screen_json=None, sims=200):
    """C5 CLI body: loads S2 versions (loader filters), the R1.C screen result (k) and the loss rate, then screen_scenarios."""
    import p18lib as L
    pq_dir = pq_dir or f"{D}/pq"
    sj = json.load(open(screen_json or f"{OUT}/r1/screen.json"))
    k = ((sj.get("tightened") or {}).get(eco) or {}).get("k")
    kinds = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kinds_s2.json")))
    s = L.Source("s2", pq_dir, kinds=kinds)
    c = s.con
    lr = loss_rate_2020(c, eco, pq_dir)
    kk = ", ".join(f"'{x}'" for x in kinds[eco])
    c.execute(f"""CREATE OR REPLACE TEMP TABLE v2 AS SELECT r.package, r.t, coalesce(n.n, 0)::BIGINT n
        FROM ({s._rel_sql(eco)}) r LEFT JOIN (SELECT version_id, count(*) n FROM '{pq_dir}/s2_deps.parquet'
          WHERE kind IN ({kk}) GROUP BY version_id) n ON n.version_id = r.vid
        WHERE r.package IS NOT NULL AND r.version IS NOT NULL AND r.t IS NOT NULL AND r.t >= TIMESTAMP '1980-01-01'
          AND r.package NOT IN {L.NA_SQL} AND r.version NOT IN {L.NA_SQL}""")
    df = c.execute(f"""SELECT dense_rank() OVER (ORDER BY package) - 1 pid, year(t) y, n,
        min(t) OVER (PARTITION BY package) <= TIMESTAMP '{SNAP_2020}' ex FROM v2 WHERE year(t) BETWEEN 2012 AND 2024""").df()
    npk = int(df["pid"].max()) + 1 if len(df) else 0
    exists = np.zeros(npk, dtype=bool)
    exists[df["pid"].to_numpy()[df["ex"].to_numpy()]] = True
    R = screen_scenarios(df["pid"].to_numpy(), df["y"].to_numpy(), df["n"].to_numpy(), exists, lr["rate"] or 0.0, k, sims=sims)
    R.update({"eco": eco, "loss": lr, "r1_screen_k": k,
              "rule": "C5; R1.C screen = r1_stats._stats/_flag; L1 whole packages, L2 Bernoulli row thinning; seeds 18+i"})
    return R


# ---------------------------------------------------------------- CLI
def _dump(obj, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    json.dump(obj, open(path, "w"), indent=1, default=str)
    log("wrote", path)


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, a = argv[1], argv[2:]
    if cmd == "build-cargo":
        log(json.dumps(build_cargo(a[0], a[1])))
    elif cmd == "build-cran":
        log(json.dumps(build_cran(a[0], a[1])))
    elif cmd == "match":
        _dump(match(a[0]), f"{OUT}/r2/registry_match_{a[0]}.json")
    elif cmd == "compare":
        dc = None
        if "--differing-cells" in a:
            dc = json.load(open(a[a.index("--differing-cells") + 1]))
        elif "--results" in a:
            dc = differing_cells_from(a[a.index("--results") + 1], a[0])
        _dump(compare(a[0], differing_cells=dc), f"{OUT}/r2/registry_compare_{a[0]}.json")
    elif cmd == "totals":
        _dump(totals(), f"{OUT}/r2/registry_totals.json")
    elif cmd == "screen-scenarios":
        _dump(screen_scenarios_eco(a[0]), f"{OUT}/r2/screen_scenarios_{a[0]}.json")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
