"""Amendment R2.G lossless derived dataset of S2 and its rebuild test.

  python r2_export.py export <outdir> [--pq DIR] [--ecos cran,cargo] [--split-rows N] [--record-bytes N]
      reads <pq>/s2_packages|s2_versions|s2_deps.parquet (P18_DATA/pq by default), applies the frozen cleaning rules of
      p18lib.Source.load, writes per ecosystem <outdir>/<eco>/packages.parquet, releases.parquet, deps.parquet (zstd;
      deps/releases split into parts <name>.part-NNN.parquet when above --split-rows rows) and <outdir>/manifest.json
      (files, rows, bytes, SHA-256, grouping of the files into Zenodo records of at most --record-bytes).
        packages.parquet  package_id, name, status, created_at, has_optional_deps (any dependency row of the package's
                          releases is optional); every package with a cleaned release, isolated ones included
        releases.parquet  release_id (the S2 version id), package_id, version, published (TIMESTAMP), status, tie_order
                          (0-based position within (package, published) by (version string, release id): the order the
                          frozen code uses; the last of a tied group is the 'latest')
        deps.parquet      release_id, dependency (target name), kind, optional (BOOLEAN); only the runtime kinds of
                          kinds_s2.json; the rows exactly as p18lib's dependency join (a (package, version) listed k times
                          gives each of its releases every dependency row k times)
  python r2_export.py rebuild <deposit_dir> <server_hashes.json> [--report out.json] [--recomputed values.json]
                              [--ecos cran,cargo,...] [--lenient]
      rebuilds the snapshots listed in server_hashes.json from the deposit only and compares; exit 0 only if every hash and
      every value matches AND nothing required is missing (all three configurations for every ecosystem of --ecos, the
      required dates, the server's and the rebuilt recomputed S2-only numbers). --lenient: the old check (tests only).
  python r2_export.py s2-values <results/r2.json> <out dir> <values.json> [--ecos ...]   flat S2-only numbers of a run
  python r2_export.py recompute <deposit_dir> <work_dir> --out values.json [--r1-out out/r1 --r1-json r1.json --gate g.json]
      R2.G test (2): reconstruct the S2 inputs from the deposit, rerun analyze.py (s2xo, s2xro) and results_r2.py, write the
      flat S2-only numbers; the server's file is `recomputed` in server_hashes.json.

server_hashes.json = {"hashes": {config: {eco: {"YYYY-MM-DD": sha256}}},
                      "values": {config: {eco: {"YYYY-MM-DD": {"vcount": n, "ecount": n, "edges": n}}}}   (optional),
                      "recomputed": {label: number}}   (optional: the server's S2-only R2 numbers, flat)
config in {s2x, s2xo, s2xro}. --recomputed = the same flat labels recomputed by the code at the tag from the deposit
(reconstruct-pq below gives it the S2-shaped inputs); counts compare exactly, floats to 1e-12.

snapshot_hash(vertices, edges) is THE snapshot hash (the server side, P3, imports it from here).
"""
import argparse
import hashlib
import json
import math
import os
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIGS = ("s2x", "s2xo", "s2xro")
TAKEN_DOWN = ("removed", "unpublished")
FLOAT_TOL = 1e-12


# ----------------------------------------------------------------------------------------------------- snapshot hash
def snapshot_hash(vertices, edges):
    """SHA-256 (hex) of a snapshot: the sorted distinct vertex names (isolated packages included) and the sorted distinct
    edge list (source name, target name). Names are compared as Python str (code point order) and hashed UTF-8 with an
    8-byte length prefix, so no separator ambiguity. Parallel edges collapse (a multiplicity is a number, not an edge)."""
    h = hashlib.sha256()
    V = sorted(set(map(str, vertices)))
    E = sorted(set((str(a), str(b)) for a, b in edges))

    def put(s):
        b = s.encode("utf-8", "surrogatepass")
        h.update(len(b).to_bytes(8, "big"))
        h.update(b)
    h.update(b"V")
    h.update(len(V).to_bytes(8, "big"))
    for v in V:
        put(v)
    h.update(b"E")
    h.update(len(E).to_bytes(8, "big"))
    for a, b in E:
        put(a)
        put(b)
    return h.hexdigest()


GRID = ("2012-01-01", "2025-06-01")   # analyze.py CONFIGS s2x/s2xo/s2xro: month grid of every hashed run (m0, m1)
PRE_SNAPSHOT = "2017-01-01"           # analyze.py: pre = Timestamp("2017-01-01")
HASH_STEP = 12                        # analyze.py: _R2_HASH = range(0, len(dates), 12) | {pre, post, last}
COUNT_KEYS = ("vcount", "ecount", "edges")


def post_snapshot_of(c_e, last=GRID[1]):
    """analyze.py rule: the post snapshot = the month start after c_e, at most the last grid month."""
    import pandas as pd
    return min(pd.Timestamp(str(c_e)[:10]) + pd.offsets.MonthBegin(1), pd.Timestamp(last)).strftime("%Y-%m-%d")


def post_dates_from_cutoff(cutoff_json):
    """{eco: post snapshot date} from the frozen R1.C cutoff file (out/r1/cutoff.json, key "cutoff" = c_e per ecosystem)."""
    c = json.load(open(cutoff_json, encoding="utf8"))["cutoff"]
    return {e: post_snapshot_of(v) for e, v in c.items()}


def required_dates(first_date, post, grid=GRID, pre=PRE_SNAPSHOT, step=HASH_STEP):
    """The snapshot dates the server hashed, derived WITHOUT looking at the submitted hashes: every `step`-th month of the grid
    (index 0, 12, ... from the grid start), the pre date, the post date and the last grid month, from the first month in which the
    ecosystem has a snapshot (an empty graph has no hash). `first_date` comes from the deposit, `post` from the frozen cutoff."""
    import pandas as pd
    ds = pd.date_range(grid[0], grid[1], freq="MS")
    need = set(ds[::step]) | {pd.Timestamp(pre), ds[-1], pd.Timestamp(post)}
    return sorted(d.strftime("%Y-%m-%d") for d in need if d >= pd.Timestamp(first_date))


def hash_dates(first="2012-01-01", last="2025-06-01", extra=("2017-01-01",), step=12):
    """The snapshot dates of the rebuild test: every `step`-th month from `first` to `last`, plus the pre and post dates."""
    import pandas as pd
    ds = [d.strftime("%Y-%m-%d") for d in pd.date_range(first, last, freq="MS")[::step]]
    return sorted(set(ds) | set(extra))


# ------------------------------------------------------------------------------------------------------------ export
def _connect(tmp=None):
    con = duckdb.connect()
    if tmp:
        con.execute(f"SET temp_directory='{tmp}'")
    return con


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _copy(con, sql, path):
    con.execute(f"COPY ({sql}) TO '{path}' (FORMAT PARQUET, COMPRESSION ZSTD)")


def _parts(con, table, order, outdir, name, split_rows):
    """Write `table` ordered by `order`; one file, or <name>.part-NNN.parquet files of at most split_rows rows."""
    n = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    files = []
    if split_rows is None or n <= split_rows:
        p = os.path.join(outdir, f"{name}.parquet")
        _copy(con, f"SELECT * FROM {table} ORDER BY {order}", p)
        return [(p, n)]
    con.execute(f"CREATE OR REPLACE TEMP TABLE _srt AS SELECT *, (row_number() OVER (ORDER BY {order}))::BIGINT rn_ "
                f"FROM {table}")
    for i, a in enumerate(range(0, n, split_rows)):
        p = os.path.join(outdir, f"{name}.part-{i:03d}.parquet")
        cols = ", ".join(c[0] for c in con.execute(f"DESCRIBE {table}").fetchall())
        _copy(con, f"SELECT {cols} FROM _srt WHERE rn_ > {a} AND rn_ <= {a + split_rows} ORDER BY rn_", p)
        files.append((p, min(split_rows, n - a)))
    con.execute("DROP TABLE _srt")
    return files


def export(outdir, pq=None, ecos=None, split_rows=None, record_bytes=45_000_000_000, kinds=None, tmp=None):
    """Write the derived dataset; returns the manifest dict (also written to <outdir>/manifest.json)."""
    sys.path.insert(0, HERE)
    import p18lib as L
    pq = pq or os.path.join(os.environ.get("P18_DATA", "/data"), "pq")
    kinds = kinds or json.load(open(os.path.join(HERE, "kinds_s2.json")))
    ecos = ecos or L.ECOSYSTEMS
    os.makedirs(outdir, exist_ok=True)
    con = _connect(tmp)
    src = L.Source("s2", pq, con=con, kinds=kinds)  # only for its release query and the kinds
    manifest = {"format": "r2-derived-1", "pq": "s2_packages|s2_versions|s2_deps.parquet", "kinds": kinds, "ecosystems": {}}
    for eco in ecos:
        if eco not in kinds:
            continue
        d = os.path.join(outdir, eco)
        os.makedirs(d, exist_ok=True)
        # the cleaning of p18lib.Source.load, verbatim in effect: missing fields, < 1980, pandas NA names, npm prefixes
        npm = ""
        if eco == "npm":
            npm = " AND NOT (" + " OR ".join(f"starts_with(package, '{p}')" for p in L.NPM_FILTER) + ")"
        con.execute(f"""CREATE OR REPLACE TEMP TABLE r0 AS SELECT package, version, t, vid, vstatus FROM ({src._rel_sql(eco)})
            WHERE package IS NOT NULL AND version IS NOT NULL AND t IS NOT NULL AND t >= TIMESTAMP '1980-01-01'
            AND package NOT IN {L.NA_SQL} AND version NOT IN {L.NA_SQL}{npm}""")
        dn = "lower(d.package_name)" if eco == "nuget" else "d.package_name"
        k = ", ".join(f"'{x}'" for x in kinds[eco])
        con.execute(f"""CREATE OR REPLACE TEMP TABLE deps_t AS SELECT rel.vid release_id, d.dependency dependency, d.kind kind,
              d.opt optional FROM (SELECT p.name AS package, v.number AS version, {dn} AS dependency, d.kind AS kind,
                coalesce(lower(CAST(d.optional AS VARCHAR)), 'f') IN ('t', 'true') AS opt
                FROM '{pq}/s2_deps.parquet' d JOIN '{pq}/s2_versions.parquet' v ON d.version_id = v.id
                JOIN '{pq}/s2_packages.parquet' p ON v.package_id = p.id WHERE v.eco='{eco}' AND d.kind IN ({k})) d
              JOIN r0 rel ON rel.package = d.package AND rel.version = d.version
              JOIN r0 rel2 ON rel2.package = d.package AND rel2.version = d.version
              WHERE d.dependency IN (SELECT package FROM r0) AND d.dependency NOT IN {L.NA_SQL}""")
        con.execute(f"""CREATE OR REPLACE TEMP TABLE rel_t AS SELECT r0.vid release_id, v.package_id, r0.version,
              r0.t published, CAST(r0.vstatus AS VARCHAR) status,
              (row_number() OVER (PARTITION BY r0.package, r0.t ORDER BY r0.version, r0.vid))::INTEGER - 1 tie_order
              FROM r0 JOIN '{pq}/s2_versions.parquet' v ON v.id = r0.vid AND v.eco='{eco}'""")
        con.execute(f"""CREATE OR REPLACE TEMP TABLE pk_t AS SELECT p.id package_id, p.name, CAST(p.status AS VARCHAR) status,
              CAST(p.created_at AS VARCHAR) created_at,
              p.id IN (SELECT rt.package_id FROM rel_t rt JOIN deps_t dt USING (release_id) WHERE dt.optional) has_optional_deps
              FROM '{pq}/s2_packages.parquet' p WHERE p.eco='{eco}' AND p.name IN (SELECT package FROM r0)""")
        files = {"packages": _parts(con, "pk_t", "name, package_id", d, "packages", None),
                 "releases": _parts(con, "rel_t", "package_id, published, tie_order, release_id", d, "releases", split_rows),
                 "deps": _parts(con, "deps_t", "release_id, dependency, kind, optional", d, "deps", split_rows)}
        m = {"files": []}
        for kind, fl in files.items():
            for p, n in fl:
                m["files"].append({"path": os.path.relpath(p, outdir).replace(os.sep, "/"), "table": kind, "rows": n,
                                   "bytes": os.path.getsize(p), "sha256": _sha256(p)})
        # group the files into Zenodo records of at most record_bytes (npm: several records)
        recs, cur, size = [], [], 0
        for f in m["files"]:
            if cur and size + f["bytes"] > record_bytes:
                recs.append(cur)
                cur, size = [], 0
            cur.append(f["path"])
            size += f["bytes"]
        recs.append(cur)
        m["records"] = recs
        manifest["ecosystems"][eco] = m
    json.dump(manifest, open(os.path.join(outdir, "manifest.json"), "w"), indent=1)
    return manifest


# ----------------------------------------------------------------------------------------------------------- rebuild
class Deposit:
    """Views over the deposit parquet files of one ecosystem (parts globbed)."""

    def __init__(self, root, eco, con=None):
        self.con = con or duckdb.connect()
        self.eco = eco
        d = os.path.join(root, eco)
        for t in ("packages", "releases", "deps"):
            g = [os.path.join(d, f).replace("\\", "/") for f in sorted(os.listdir(d))
                 if f == f"{t}.parquet" or f.startswith(f"{t}.part-")]
            lst = ", ".join(f"'{x}'" for x in g)
            self.con.execute(f"CREATE OR REPLACE TEMP VIEW dep_{t} AS SELECT * FROM read_parquet([{lst}])")

    def snapshot(self, config, date):
        """(sorted vertex names, sorted distinct edges, dependency rows 'ecount') of `config` at month start `date`:
        every package with a release published <= date; per package the latest release by (published, tie_order); its
        dependency rows whose target is a vertex; s2xo drops optional rows; s2xro also drops packages whose status is
        removed or unpublished (as vertices and as targets)."""
        assert config in CONFIGS, config
        c = self.con
        drop = " AND coalesce(p.status, '') NOT IN ('removed', 'unpublished')" if config == "s2xro" else ""
        opt = " AND NOT dp.optional" if config in ("s2xo", "s2xro") else ""
        c.execute(f"""CREATE OR REPLACE TEMP TABLE sn_rel AS SELECT p.name pkg, r.release_id, r.published, r.tie_order
              FROM dep_releases r JOIN dep_packages p ON p.package_id = r.package_id
              WHERE r.published <= TIMESTAMP '{date}'{drop}""")
        c.execute("""CREATE OR REPLACE TEMP TABLE sn_latest AS SELECT pkg, release_id FROM (
              SELECT *, row_number() OVER (PARTITION BY pkg ORDER BY published DESC, tie_order DESC, release_id DESC) rk
              FROM sn_rel) WHERE rk = 1""")
        V = [r[0] for r in c.execute("SELECT DISTINCT pkg FROM sn_rel ORDER BY pkg").fetchall()]
        c.execute(f"""CREATE OR REPLACE TEMP TABLE sn_e AS SELECT l.pkg src, dp.dependency dst FROM sn_latest l
              JOIN dep_deps dp ON dp.release_id = l.release_id
              WHERE dp.dependency IN (SELECT pkg FROM sn_rel){opt}""")
        E = [tuple(r) for r in c.execute("SELECT DISTINCT src, dst FROM sn_e").fetchall()]
        n = c.execute("SELECT count(*) FROM sn_e").fetchone()[0]
        return sorted(V), sorted(E), n

    def first_date(self, config, grid_start=GRID[0]):
        """First grid month start at which `config` has a snapshot (a release published <= that date), from the deposit alone;
        None if the deposit holds no release for the configuration."""
        import pandas as pd
        drop = " AND coalesce(p.status, '') NOT IN ('removed', 'unpublished')" if config == "s2xro" else ""
        t = self.con.execute(f"""SELECT min(r.published) FROM dep_releases r JOIN dep_packages p ON p.package_id = r.package_id
                                WHERE true{drop}""").fetchone()[0]
        if t is None:
            return None
        t = pd.Timestamp(t).tz_localize(None) if getattr(t, "tzinfo", None) else pd.Timestamp(t)
        d = t.normalize().replace(day=1)
        if t > d:
            d = d + pd.offsets.MonthBegin(1)
        return max(d, pd.Timestamp(grid_start)).strftime("%Y-%m-%d")

    def numbers(self, config, date):
        V, E, n = self.snapshot(config, date)
        return {"vcount": len(V), "ecount": n, "edges": len(E)}, snapshot_hash(V, E)


def _equal(a, b):
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a is b
        return (math.isnan(a) and math.isnan(b)) or abs(float(a) - float(b)) <= FLOAT_TOL * max(1.0, abs(float(a)))
    return a == b


def compare_values(server, rebuilt):
    """Flat {label: number}: exact for ints/strings, 1e-12 for floats. -> list of mismatch dicts."""
    bad = []
    for k in sorted(set(server) | set(rebuilt)):
        if k not in server or k not in rebuilt:
            bad.append({"label": k, "server": server.get(k, "<missing>"), "rebuilt": rebuilt.get(k, "<missing>")})
        elif not _equal(server[k], rebuilt[k]):
            bad.append({"label": k, "server": server[k], "rebuilt": rebuilt[k]})
    return bad


def rebuild(deposit_dir, server_hashes, report=None, recomputed=None, require=None):
    """server_hashes: path of a JSON file or the dict itself. Returns the report dict; report['passed'] is the verdict.
    require = None (lenient: only what the server file lists is checked; unit tests) or {"ecos": [...]}: the release test of
    PLAN R2.G. Then the check FAILS (entries in rep['missing']) when any required result is absent: a hash for any of the
    three configurations of a required ecosystem, a required snapshot date (the pre date and every 12th month up to the last
    date hashed), the values of a hashed snapshot, the server's recomputed S2-only numbers, or the rebuilt recomputed
    numbers (test (2) must have been run)."""
    S = json.load(open(server_hashes)) if isinstance(server_hashes, str) else server_hashes
    rep = {"hash_mismatches": [], "value_mismatches": [], "checked_hashes": 0, "checked_values": 0, "missing": []}
    con = duckdb.connect()
    for cfg, per_eco in S.get("hashes", {}).items():
        for eco, per_date in per_eco.items():
            if not os.path.isdir(os.path.join(deposit_dir, eco)):
                rep["missing"].append(f"{cfg}/{eco}: no deposit directory")
                continue
            dep = Deposit(deposit_dir, eco, con)
            for date, hx in sorted(per_date.items()):
                nums, h = dep.numbers(cfg, date)
                rep["checked_hashes"] += 1
                if h != hx:
                    rep["hash_mismatches"].append({"config": cfg, "eco": eco, "date": date, "server": hx, "rebuilt": h})
                want = S.get("values", {}).get(cfg, {}).get(eco, {}).get(date)
                if want:
                    for key, v in want.items():
                        rep["checked_values"] += 1
                        if not _equal(v, nums.get(key)):
                            rep["value_mismatches"].append({"label": f"{cfg}.{eco}.{date}.{key}", "server": v,
                                                            "rebuilt": nums.get(key)})
    if require is not None:
        ecos = list(require.get("ecos", []))
        post = require.get("post")
        grid = (require.get("grid_start", GRID[0]), require.get("grid_end", GRID[1]))
        if not post:
            rep["missing"].append("post snapshot dates not supplied (--cutoff out/r1/cutoff.json): required dates undefined")
        for eco in ecos:
            if not os.path.isdir(os.path.join(deposit_dir, eco)):
                rep["missing"].append(f"required deposit directory absent: {eco}")
                continue
            if post and eco not in post:
                rep["missing"].append(f"no post snapshot date for {eco} in the cutoff file")
                continue
            dep = Deposit(deposit_dir, eco, con)
            for cfg in CONFIGS:
                per = S.get("hashes", {}).get(cfg, {}).get(eco)
                if not per:
                    rep["missing"].append(f"required hashes absent: {cfg}/{eco}")
                    continue
                first = dep.first_date(cfg, grid[0])
                if first is None or not post:
                    rep["missing"].append(f"required dates undefined (no releases or no post date): {cfg}/{eco}")
                    continue
                # required = independent of what was submitted: grid dates from the deposit's first snapshot, pre, post, last
                need = required_dates(first, post[eco], grid)
                gone = [d for d in need if d not in per]
                if gone:
                    rep["missing"].append(f"required snapshot dates absent: {cfg}/{eco}: {gone[:3]} ({len(gone)} of {len(need)})")
                vals = S.get("values", {}).get(cfg, {}).get(eco) or {}
                bad = [d for d in need if not all(vals.get(d, {}).get(k) is not None for k in COUNT_KEYS)]
                if bad:
                    rep["missing"].append(f"values (vcount, ecount, edges) absent: {cfg}/{eco}: {bad[:3]} ({len(bad)} of {len(need)})")
        if not S.get("recomputed"):
            rep["missing"].append("the server file lists no recomputed S2-only numbers (R2.G test (2) not prepared)")
        elif recomputed is None:
            rep["missing"].append("test (2) not run: no rebuilt recomputed numbers (r2_export.py recompute)")
        if require.get("s2_contract", True):
            for name, flat in (("server", S.get("recomputed")), ("rebuilt", (json.load(open(recomputed)) if isinstance(recomputed, str)
                                                                               else recomputed))):
                if flat:
                    miss = contract_missing(flat, ecos)
                    if miss:
                        rep["missing"].append(f"{name} S2-only numbers lack required labels: {miss[:3]} ({len(miss)})")
    if S.get("recomputed") is not None:
        if recomputed is None:
            rep["missing"].append("server lists recomputed numbers but no --recomputed values were given")
        else:
            rec = json.load(open(recomputed)) if isinstance(recomputed, str) else recomputed
            bad = compare_values(S["recomputed"], rec)
            rep["checked_values"] += len(S["recomputed"])
            rep["value_mismatches"] += bad
    rep["passed"] = not (rep["hash_mismatches"] or rep["value_mismatches"] or rep["missing"]) and rep["checked_hashes"] > 0
    rep["strict"] = require is not None
    if report:
        json.dump(rep, open(report, "w"), indent=1)
    return rep


def reconstruct_pq(deposit_dir, outdir):
    """S2-shaped inputs (s2_packages, s2_versions, s2_deps parquet; the columns p18lib.Source reads) from the deposit, so the
    code at the tag (analyze.py and the R2 results code) can recompute every S2-only number from the deposit alone.
    # R2-AMBIGUOUS: version and dependency ids are the deposit's release ids / row numbers; created_at is kept as text."""
    os.makedirs(outdir, exist_ok=True)
    con = duckdb.connect()
    man = json.load(open(os.path.join(deposit_dir, "manifest.json")))

    def files(eco, t):
        d = os.path.join(deposit_dir, eco)
        return "[" + ", ".join("'" + os.path.join(d, f).replace("\\", "/") + "'" for f in sorted(os.listdir(d))
                               if f == f"{t}.parquet" or f.startswith(f"{t}.part-")) + "]"
    P, V, D = [], [], []
    for eco in man["ecosystems"]:
        P.append(f"SELECT package_id id, '{eco}' registry_id, name, '{eco}' ecosystem, status, created_at, "
                 f"NULL::VARCHAR versions_count, '{eco}' eco FROM read_parquet({files(eco, 'packages')})")
        V.append(f"SELECT release_id id, package_id, version number, strftime(published, '%Y-%m-%d %H:%M:%S') || ' UTC' "
                 f"published_at, status, NULL::VARCHAR created_at, '{eco}' eco FROM read_parquet({files(eco, 'releases')})")
        # undo the k-fold multiplication of a (package, version) listed k times: the source rows go to its first release
        D.append(f"""SELECT NULL::VARCHAR id, NULL::VARCHAR package_id, g.rep version_id, g.dependency package_name,
                '{eco}' ecosystem, g.kind, CASE WHEN g.optional THEN 't' ELSE 'f' END optional, NULL::VARCHAR requirements
                FROM (SELECT k.rep, d.dependency, d.kind, d.optional, unnest(range((count(*) // any_value(k.k))::BIGINT)) n
                  FROM read_parquet({files(eco, 'deps')}) d JOIN (SELECT release_id, min(release_id) OVER w rep,
                       count(*) OVER w k FROM read_parquet({files(eco, 'releases')})
                       WINDOW w AS (PARTITION BY package_id, version)) k ON k.release_id = d.release_id
                  WHERE k.release_id = k.rep GROUP BY k.rep, d.dependency, d.kind, d.optional) g""")
    for parts, name in ((P, "packages"), (V, "versions"), (D, "deps")):
        con.execute(f"COPY ({' UNION ALL '.join(parts)}) TO '{outdir}/s2_{name}.parquet' (FORMAT PARQUET)")
    return outdir


# ------------------------------------------------------------------------------------- S2-only numbers (R2.G test (2))
MONTH_KEYS = ("vcount", "ecount", "connected", "required", "dependent", "toplevel", "gini_in", "x_index_in", "tr_ratio",
              "tr_out_median", "impact5")
SKIP_R2 = ("snapshot_hash", "intervals_file", "c_e", "cutoff", "config", "source", "version", "eco", "snapshots")


def _leaves(x, label, out):
    if isinstance(x, dict):
        for k in sorted(x, key=str):
            _leaves(x[k], f"{label}.{k}", out)
    elif isinstance(x, (list, tuple)):
        for i, v in enumerate(x):
            _leaves(v, f"{label}[{i}]", out)
    elif isinstance(x, bool) or x is None or isinstance(x, (int, float, str)):
        out[label] = x
    return out


R2_REQUIRED = ("share_above_80_in", "n_required_in", "tr_out_share_ge", "depth_ge", "share_above_80_updates",
               "updates_by_age_lt12", "years")
MONTH_ALWAYS = ("vcount", "ecount")                                         # every grid month, also an empty graph
MONTH_NONEMPTY = ("x_index_in", "connected", "required", "dependent", "toplevel")   # graph_month, every non-empty month
MONTH_TR = ("tr_ratio", "tr_out_median", "impact5")                         # transitive months: the pre and the last month always
S2_CFGS = ("s2xo", "s2xro")
WINDOWS = ("pre", "post")
BREAK_KEYS = ("p", "p_holm", "holm_rejected")


def contract_missing(flat, ecos, grid=GRID):
    """The contract of the S2-only numbers, defined from the frozen design and NOT from either side's outputs: for every
    required ecosystem (CPAN, a flagged ecosystem, included: it is computed and only excluded from counts) and configuration
    s2xo, s2xro: the monthly vcount and ecount at EVERY month of the grid, the per-month measures of every non-empty month, the
    transitive measures at the pre and the last month, the documented r2-block keys; for every ledger cell of a required
    ecosystem its s2xo windows (and s2xro for the eligible ones), class and mode; the break block with a result for every
    (ecosystem, series) of the non-flagged ecosystems. `flat` = the dict of s2_only_values. -> list of missing labels."""
    import pandas as pd
    miss = []
    months = [d.strftime("%Y-%m") for d in pd.date_range(grid[0], grid[1], freq="MS")]
    tr_months = {PRE_SNAPSHOT[:7], months[-1]}
    for cfg in S2_CFGS:
        for eco in ecos:
            pre = f"{cfg}.{eco}"
            for m in months:
                for k in MONTH_ALWAYS:
                    if flat.get(f"{pre}.months.{m}.{k}") is None:      # absent or null count
                        miss.append(f"{pre}.months.{m}.{k}")
                if (flat.get(f"{pre}.months.{m}.vcount") or 0) > 0:
                    for k in MONTH_NONEMPTY + (MONTH_TR if m in tr_months else ()):
                        if f"{pre}.months.{m}.{k}" not in flat:
                            miss.append(f"{pre}.months.{m}.{k}")
            for k in R2_REQUIRED:
                if not any(l.startswith((f"{pre}.r2.{k}.", f"{pre}.r2.{k}[")) for l in flat):
                    miss.append(f"{pre}.r2.{k}")
    ledger = json.load(open(os.path.join(HERE, "r2_claims.json"), encoding="utf8"))
    for c in ledger["cells"]:
        if c["ecosystem"] not in ecos:
            continue
        k = c["cell"]
        for need in ("class", "mode"):
            if f"cell.{k}.{need}" not in flat:
                miss.append(f"cell.{k}.{need}")
        for cfg in S2_CFGS if c["eligible"] else ("s2xo",):
            for w in WINDOWS:                                           # results_r2 writes pre and post for every cell and config
                if f"cell.{k}.{cfg}.{w}.kind" not in flat:
                    miss.append(f"cell.{k}.{cfg}.{w}")
    import results_r2 as R
    if not (flat.get("breaks.B") or 0) > 0:
        miss.append("breaks.B (break test not run: no --break-b)")
    flagged = {v for l, v in flat.items() if l.startswith("flagged_ecosystems[")}
    for eco in ecos:
        if eco in flagged:
            continue
        for meas, _, _ in R.BREAK_SERIES:
            for k in BREAK_KEYS:                                        # results_r2.breaks writes all three for every series
                if f"breaks.series.{eco}|{meas}.{k}" not in flat:
                    miss.append(f"breaks.series.{eco}|{meas}.{k}")
    import r2x
    for eco in ecos:                                                    # resolver sample frame: counts and the package-id hash
        if eco in r2x.FRAME_ECOS:
            for k in ("n_dependent", "snapshot"):
                if f"s2xo.{eco}.r2.sample_frame.{k}" not in flat:
                    miss.append(f"s2xo.{eco}.r2.sample_frame.{k}")
            if not flat.get(f"s2xo.{eco}.frame_sha256"):
                miss.append(f"s2xo.{eco}.frame_sha256")
    return miss


def frame_hash(path):
    """SHA-256 of the sorted package names of a sample frame file (the identity of the resolver sample frame)."""
    import duckdb
    names = [r[0] for r in duckdb.connect().execute(f"SELECT package FROM '{path}' ORDER BY package").fetchall()]
    return hashlib.sha256("\n".join(names).encode("utf-8", "surrogatepass")).hexdigest()


def s2_only_values(results, out_dir, ecos=None, strict=False):
    """Flat {label: value} of every R2 number computed from S2 alone: per ledger cell the windows of `s2xo` (primary) and
    `s2xro` (taken-down), its class and mode (results/r2.json); the S2-only blocks of results/r2.json: `breaks` (S2 break
    statistics and Holm decisions), `comparisons.taken_down` and `comparisons.scale` (both sides S2) and the flagged ecosystems
    (comparisons that read S0, S1 or the registry source, and the family tables whose flags depend on them, are outside the
    test); per ecosystem and configuration (s2xo, s2xro) the monthly measures and the whole r2 block of out/<cfg>/<eco>.json
    (shares, depth, F14 counts, F4/F15, sample frame). The server and the rebuild (r2_export.py recompute) call this on their own
    outputs and the two flat dicts must be equal. strict=True (the CLI, both sides): a missing required file, month or block
    (contract_missing) raises ValueError instead of being skipped."""
    R = json.load(open(results, encoding="utf8")) if isinstance(results, str) else results
    out = {}
    for k, c in sorted((R.get("cells") or {}).items()):
        for cfg in ("s2xo", "s2xro"):
            _leaves((c.get("windows") or {}).get(cfg), f"cell.{k}.{cfg}", out)
        out[f"cell.{k}.class"], out[f"cell.{k}.mode"] = c.get("class"), c.get("mode")
    comps = R.get("comparisons") or {}
    for name in ("taken_down", "scale"):
        _leaves(comps.get(name), f"comparisons.{name}", out)
    _leaves(R.get("breaks"), "breaks", out)
    _leaves(R.get("flagged_ecosystems"), "flagged_ecosystems", out)
    for cfg in ("s2xo", "s2xro"):
        for eco in ecos or ECOS_ALL:
            p = os.path.join(out_dir, cfg, f"{eco}.json")
            if not os.path.exists(p):
                continue
            d = json.load(open(p, encoding="utf8"))
            for m, g in (d.get("months") or {}).items():
                for kk in MONTH_KEYS:
                    if kk in g:
                        out[f"{cfg}.{eco}.months.{m}.{kk}"] = g[kk]
            _leaves({k: v for k, v in (d.get("r2") or {}).items() if k not in SKIP_R2}, f"{cfg}.{eco}.r2", out)
            fr = ((d.get("r2") or {}).get("sample_frame") or {}).get("file")
            if cfg == "s2xo" and fr and os.path.exists(os.path.join(out_dir, cfg, fr)):
                out[f"{cfg}.{eco}.frame_sha256"] = frame_hash(os.path.join(out_dir, cfg, fr).replace("\\", "/"))
    if strict:
        miss = contract_missing(out, list(ecos or ECOS_ALL))
        if miss:
            raise ValueError(f"S2-only numbers lack {len(miss)} required labels, first: {miss[:5]}")
    return out


ECOS_ALL = ("cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems")


R1_INPUTS = ("cutoff.json",)       # the only file of out/r1 that analyze.py (r1_cutoff) reads for s2xo / s2xro
ENV_PASS = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "P18_MEM", "P18_TR_STEP",
            "APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME")   # OS plumbing + the two P18_ settings of the run
WORK_MARK = ".r2_rebuild_work"


def clean_env(wd, procs=None):
    """Minimal explicit environment of the recomputation: PATH (and the OS plumbing Windows needs), P18_MEM and P18_TR_STEP when
    set (TR_STEP changes which months get the transitive measures), and P18_DATA / P18_OUT / P18_PROCS of the work dir. Nothing
    else is inherited (no P18_R2, P18_FAKE, PYTHONPATH, R2_*)."""
    env = {k: os.environ[k] for k in ENV_PASS if k in os.environ}
    env.update(P18_DATA=os.path.join(wd, "data"), P18_OUT=os.path.join(wd, "out"),
               P18_PROCS=str(procs or os.environ.get("P18_PROCS", "1")))
    return env


def recompute(deposit_dir, work_dir, out_json, r1_out, r1_json, gate, ecos=None, procs=None, break_b=0):
    """R2.G test (2): the S2-only R2 numbers recomputed from the deposit alone. Isolated as far as a script can make it:
    * an EMPTY work dir (<work_dir>/code = a fresh copy of this code directory without tests, outputs and logs; run it from a
      `git archive` of tag `code-R2-<date>` so that the copy is the tagged code), never the server's checkout or its out/;
    * a minimal explicit environment (clean_env), not the inherited one;
    * the frozen inputs, listed (everything else of the server's tree is invisible to the run):
        - the deposit (deposit_dir) -> S2-shaped parquet files (reconstruct_pq);
        - <r1_out>/cutoff.json -> out/r1/cutoff.json : c_e per ecosystem (analyze.r1_cutoff; the ONLY file of out/r1 read by
          analyze.py for s2xo and s2xro: mdp_*.csv, nuget_dates.json and the S0/S1 side files are not used);
        - r1_json (results/r1.json) -> results/r1.json : keys `cutoff` (month_c_e, post_snapshot) and `undetermined.ecosystems`
          (results_r2.specs, flagged_ecos);
        - gate (results/r2_gate.json) -> results/r2_gate.json : the stored calibration, never run again (--no-gate-run);
        - kinds_s2.json and r2_claims.json, which are part of the code directory.
    It runs analyze.py (s2xo, then its R2 pass; s2xro) for `ecos`, results_r2.py with --break-b `break_b` (the break statistics are
    part of the compared numbers: both sides must use the same B), and writes the flat labels of s2_only_values (strict) to
    out_json. NOT done here: a true clean-machine rebuild (fresh container, only the deposit and the tagged code) is Stage 4
    acceptance item 4."""
    import shutil
    import subprocess
    ecos = ecos or ECOS_ALL
    wd = os.path.abspath(work_dir)
    if os.path.isdir(wd) and os.listdir(wd):
        if not os.path.exists(os.path.join(wd, WORK_MARK)):
            raise RuntimeError(f"work dir {wd} is not empty and not a previous rebuild work dir")
        shutil.rmtree(wd)
    os.makedirs(wd, exist_ok=True)
    open(os.path.join(wd, WORK_MARK), "w").write("r2_export.py recompute work dir (safe to delete)\n")
    code = os.path.join(wd, "code")
    shutil.copytree(HERE, code, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc", "out", "logs", "run_out", ".venv",
                                                            "data", "pilot.json", "*.log"))
    pq = os.path.join(wd, "data", "pq")
    reconstruct_pq(deposit_dir, pq)
    os.makedirs(os.path.join(wd, "out", "r1"))
    for f in R1_INPUTS:
        shutil.copy(os.path.join(r1_out, f), os.path.join(wd, "out", "r1", f))
    os.makedirs(os.path.join(wd, "results"), exist_ok=True)
    shutil.copy(r1_json, os.path.join(wd, "results", "r1.json"))
    shutil.copy(gate, os.path.join(wd, "results", "r2_gate.json"))
    env = clean_env(wd, procs)

    def run(args, **extra):
        r = subprocess.run([sys.executable, "-W", "ignore"] + args, cwd=code, env=dict(env, **extra), capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{' '.join(args)} failed:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    for eco in ecos:
        run(["analyze.py", "s2xo", eco])
        run(["analyze.py", "s2xo", eco], P18_R2="1")
        run(["analyze.py", "s2xro", eco])
    res = os.path.join(wd, "results", "r2_rebuild.json")
    run(["results_r2.py", os.path.join(wd, "out"), res, "--gate", os.path.join(wd, "results", "r2_gate.json"), "--no-gate-run",
         "--break-b", str(int(break_b))])
    vals = s2_only_values(res, os.path.join(wd, "out"), ecos, strict=True)
    json.dump(vals, open(out_json, "w"), allow_nan=True)
    return vals


# ------------------------------------------------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("outdir")
    e.add_argument("--pq", default=None)
    e.add_argument("--ecos", default=None)
    e.add_argument("--split-rows", type=int, default=None)
    e.add_argument("--record-bytes", type=int, default=45_000_000_000)
    r = sub.add_parser("rebuild")
    r.add_argument("deposit_dir")
    r.add_argument("server_hashes")
    r.add_argument("--report", default=None)
    r.add_argument("--recomputed", default=None)
    r.add_argument("--ecos", default=",".join(ECOS_ALL), help="ecosystems whose results are required (default: all seven)")
    r.add_argument("--cutoff", default=None, help="out/r1/cutoff.json: c_e per ecosystem, gives the post snapshot dates (required)")
    r.add_argument("--lenient", action="store_true", help="check only what the server file lists (unit tests, never the release)")
    c = sub.add_parser("recompute")
    c.add_argument("deposit_dir")
    c.add_argument("work_dir")
    c.add_argument("--out", required=True)
    c.add_argument("--r1-out", default="out/r1")
    c.add_argument("--r1-json", default="../../results/r1.json")
    c.add_argument("--gate", default="../../results/r2_gate.json")
    c.add_argument("--ecos", default=",".join(ECOS_ALL))
    c.add_argument("--break-b", type=int, default=0, help="break-test replicates (the server's R2_BREAK_B; both sides must agree)")
    v = sub.add_parser("s2-values", help="write the flat S2-only numbers of this run (server side of test (2))")
    v.add_argument("results")
    v.add_argument("out_dir")
    v.add_argument("out")
    v.add_argument("--ecos", default=",".join(ECOS_ALL))
    q = sub.add_parser("reconstruct-pq")
    q.add_argument("deposit_dir")
    q.add_argument("outdir")
    A = ap.parse_args(argv)
    if A.cmd == "export":
        m = export(A.outdir, A.pq, A.ecos.split(",") if A.ecos else None, A.split_rows, A.record_bytes)
        print({e_: sum(f["rows"] for f in v["files"]) for e_, v in m["ecosystems"].items()})
    elif A.cmd == "rebuild":
        rep = rebuild(A.deposit_dir, A.server_hashes, A.report, A.recomputed,
                      None if A.lenient else {"ecos": [e_ for e_ in A.ecos.split(",") if e_],
                                              "post": post_dates_from_cutoff(A.cutoff) if A.cutoff else None})
        print("passed" if rep["passed"] else "FAILED", rep["checked_hashes"], "hashes,", rep["checked_values"], "values;",
              len(rep["hash_mismatches"]), "hash and", len(rep["value_mismatches"]), "value mismatches", rep["missing"])
        sys.exit(0 if rep["passed"] else 1)
    elif A.cmd == "recompute":
        v_ = recompute(A.deposit_dir, A.work_dir, A.out, A.r1_out, A.r1_json, A.gate, [e_ for e_ in A.ecos.split(",") if e_],
                      break_b=A.break_b)
        print(len(v_), "S2-only numbers recomputed from the deposit")
    elif A.cmd == "s2-values":
        v_ = s2_only_values(A.results, A.out_dir, [e_ for e_ in A.ecos.split(",") if e_], strict=True)
        json.dump(v_, open(A.out, "w"), allow_nan=True)
        print(len(v_), "S2-only numbers")
    elif A.cmd == "reconstruct-pq":
        print(reconstruct_pq(A.deposit_dir, A.outdir))


if __name__ == "__main__":
    main()
