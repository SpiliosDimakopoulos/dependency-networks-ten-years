"""Amendment R2 extras computed inside analyze.py (PLAN.md, Amendment R2: R2.0, R2.A A2-A3, R2.B, R2.C3, R2.D, R2.G).

Nothing here changes a frozen or R1 field: the block is stored under the new key "r2" of out/<config>/<eco>.json.
  * new configurations s2xro and rgx: full runs (every frozen measure as in s2xo) with the r2 block;
  * existing configurations s0, s1l, s2l, s2x, s2xo: run with P18_R2=1 ("R2-only" run: nothing of the frozen/R1 output is
    recomputed; the stored out/<config>/<eco>.json is loaded, the key "r2" is added and the file is written back in the same
    format, so every other byte is unchanged; the repository's stored copy is never touched, run_r2.sh works on the server copy).
  Reader: analyze.load_r2(out_dir, config, eco).  Interval files: out/<config>/<eco>.intervals.parquet (see intervals_file).

Keys of the r2 block (every series is {"YYYY-MM": value} or {"YYYY": value}; None = empty denominator = `missing` before any
comparison; read these names, P2):
  version                    1
  config, eco, source        names of the run
  cutoff                     cutoff of the graph (timestamp string, or null for s0)
  c_e                        the R1.C cutoff of the ecosystem (out/r1/cutoff.json; frozen cutoff if the file is absent)
  snapshots                  {"pre": "2017-01", "post": "YYYY-MM"}: R1.C post snapshot = month start after c_e, at most the
                             last month of the run (2025-06 for the s2 configurations, the last month for s0, s1l, s2l)
  share_above_80_in          F7, every month: smallest share of required packages (distinct in-neighbours > 0) whose
                             cumulative in-degree total is STRICTLY above 0.8 of the total (exact integer test)
  n_required_in              number of required packages of that month (denominator of the share above)
  tr_out_share_ge            F10m, snapshot months only (pre, post; also the last month): {month: {"21": share, "27": share,
                             "41": share}} = share of dependent packages (out-degree > 0) with transitive out-reach >= N
  n_dependent                {month: number of dependent packages} (denominator of tr_out_share_ge)
  depth_ge                   F11, detail months at snapshots: {"3": {month: share}, "5": .., "6": ..} = share of top-level
                             packages (in = 0, out > 0) with out-eccentricity (depth) >= k, on the frozen graph
  n_toplevel                 {month: number of top-level packages} (denominator of depth_ge)
  share_above_80_updates     F4, {"YYYY": value}: smallest share of ACTIVE packages (>= 1 update in the year) whose cumulative
                             update count is strictly above 0.8 of the year's updates
  updates_by_age_lt12        F15, {"YYYY": value}: share of the year's updates made by packages younger than 12 months of
                             30 days (same age definition as the frozen updates_by_age_share: floor(days)/30 < 12)
  updates_by_age_lt3         F15n, {"YYYY": share of the year's updates by packages younger than 3 months of 30 days}
  updates_by_age_gt2y        F15o, {"YYYY": share of the year's updates by packages older than 730 days}
  wcc_largest_share_connected F18, detail months: {month: largest weakly connected component / connected packages}
  n_connected                {month: packages with in- or out-degree > 0} (denominator of F18)
  years                      {"YYYY": {"n_active": active packages, "n_updates": updates of the year}} (denominators)
  intervals_file             F14/F16 intervals (s2xo, s2xro, rgx; s0 pre window only): file name relative to out/<config>/,
                             parquet with columns eco, package, window ("pre"|"post"), start (timestamp of the release),
                             duration_days (to the next release, or censored at the window end), event (1 = a next release
                             inside the window, else 0), required (the package has an in-edge from another package in the
                             month of the interval start).  Same package sample as R1's f14 npz (seed 18, at most 50,000
                             packages per window); windows pre = starts 2012-01-01 to 2017-01-01 (exclusive) censored at
                             2017-01-01, post = starts 2017-01-01 to c_e (inclusive) censored at c_e.
  snapshot_hash              s2x, s2xo, s2xro only: {month: {"sha256", "vcount", "ecount"}} at every 12th month of the run
                             (index 0, 12, ...) and at the pre and post snapshot months.  sha256 = r2_export.snapshot_hash of
                             the snapshot (distinct vertex names incl. isolated packages, distinct edges src -> dst incl.
                             self-loops; code-point order; 8-byte length prefixes); ecount = number of distinct edges (not the
                             dependency-row count of the frozen months[m].ecount).
  f14                        counts per window of the interval file (eligible and sampled packages, intervals, events, ...)
  sample_frame               s2xo, ecosystems npm, cargo, rubygems, packagist: resolver sample frame at the post snapshot:
                             {"snapshot": "YYYY-MM-01", "n_dependent", "strata": {"1": N_h, "2-10": .., "11-100": ..,
                             "101-1000": .., ">1000": ..}, "file": "<eco>.frame.parquet"}; the file (same folder) has columns
                             package, version, released, n_out, tr_out for every dependent package of the post snapshot
                             (declared closure size = tr_out = reachable packages minus the package itself; latest release =
                             release with the latest time <= the snapshot date, ties by release id as in the frozen code).
"""
import hashlib
import os
import numpy as np
import pandas as pd
import p18lib as L

TR_N = (21, 27, 41)                      # F10m thresholds (Cargo 41, npm 21, NuGet 27), computed for every ecosystem
DEPTH_K = (3, 5, 6)                      # F11 thresholds
FRAME_ECOS = {"npm", "cargo", "rubygems", "packagist"}
STRATA = [("1", 1, 1), ("2-10", 2, 10), ("11-100", 11, 100), ("101-1000", 101, 1000), (">1000", 1001, None)]

NAMES = None                              # package names by pid, sorted by code point (pid order); set by prepare_names()
RANK = None                               # pid -> rank in the code-point order of the names


def share_above(counts, frac=0.8):
    """Smallest share of units (largest first) whose cumulative total is strictly above frac of the total; integer-exact
    for frac = 0.8 (cum * 5 > total * 4).  None for an empty or all-zero input."""
    v = np.sort(np.asarray(counts, dtype=np.int64))[::-1]
    if len(v) == 0 or v.sum() == 0:
        return None
    cum = np.cumsum(v)
    num, den = (4, 5) if abs(frac - 0.8) < 1e-12 else (None, None)
    if num is None:
        k = int(np.argmax(cum > frac * cum[-1]))
    else:
        k = int(np.argmax(cum * den > cum[-1] * num))
    return (k + 1) / len(v)


def prepare_names(c):
    """Load package names by pid before the DuckDB connection is closed (needed for the snapshot hashes)."""
    global NAMES, RANK
    names = c.execute("SELECT package FROM pk ORDER BY pid").fetchnumpy()["package"]
    names = np.asarray(names, dtype=object)
    order = np.argsort(names, kind="stable")          # Python str comparison = code point order
    RANK = np.empty(len(names), dtype=np.int64)
    RANK[order] = np.arange(len(names))
    NAMES = names[order]


def _put(h, names):
    """Length-prefixed (8 bytes big endian) UTF-8 names, as r2_export.snapshot_hash."""
    buf = []
    for x in names:
        b = x.encode("utf-8", "surrogatepass")
        buf.append(len(b).to_bytes(8, "big"))
        buf.append(b)
    h.update(b"".join(buf))


def snapshot_hash(g):
    """Same digest as r2_export.snapshot_hash(vertices, edges) (the R2.G rebuild test compares them), streamed: distinct
    vertex names and distinct (source, target) edges sorted by code point, 8-byte length prefixes."""
    pid = np.asarray(g.vs["pid"], dtype=np.int64)
    r = RANK[pid]
    h = hashlib.sha256()
    vr = np.sort(r)
    h.update(b"V")
    h.update(len(vr).to_bytes(8, "big"))
    for i in range(0, len(vr), 200_000):
        _put(h, NAMES[vr[i:i + 200_000]].tolist())
    el = np.asarray(g.get_edgelist(), dtype=np.int64).reshape(-1, 2)
    e = np.unique(np.column_stack([r[el[:, 0]], r[el[:, 1]]]), axis=0) if len(el) else np.zeros((0, 2), dtype=np.int64)
    h.update(b"E")
    h.update(len(e).to_bytes(8, "big"))
    for i in range(0, len(e), 200_000):
        a = NAMES[e[i:i + 200_000, 0]].tolist()
        b = NAMES[e[i:i + 200_000, 1]].tolist()
        _put(h, [x for ab in zip(a, b) for x in ab])
    return {"sha256": h.hexdigest(), "vcount": int(len(pid)), "ecount": int(len(e))}


def graph_measures(g, with_tr, detail, want_hash=False, want_frame=False, keep=None):
    """R2 measures of one snapshot graph.  keep = the arrays graph_month already computed (full runs), else recomputed."""
    X = {}
    if g.vcount() == 0:
        return X
    keep = keep or {}
    V = g.vcount()
    n_in, n_out = (keep["n_in"], keep["n_out"]) if "n_in" in keep else L.degrees(g)
    req = n_in[n_in > 0]
    X["n_required_in"] = int(len(req))
    X["share_above_80_in"] = share_above(req) if len(req) else None
    dep = n_out > 0
    if with_tr:
        if "tr_out" in keep:
            tr_out = keep["tr_out"]
        else:
            tr_out = np.zeros(V, dtype=np.int64)
            vo = np.flatnonzero(dep).tolist()
            if vo:
                tr_out[vo] = np.asarray(g.neighborhood_size(vertices=vo, order=V, mode="out")) - 1
        X["n_dependent"] = int(dep.sum())
        X["tr_out_share_ge"] = {str(n): (float((tr_out[dep] >= n).mean()) if dep.any() else None) for n in TR_N}
        if want_frame:
            X["frame"] = (np.asarray(g.vs["pid"], dtype=np.int64)[dep], n_out[dep].astype(np.int64), tr_out[dep])
        if detail:
            top = np.flatnonzero((n_in == 0) & dep)
            if "ecc" in keep:
                ecc = keep["ecc"]
            else:
                ecc = np.asarray(g.eccentricity(vertices=top.tolist(), mode="out")) if len(top) else np.array([])
            X["n_toplevel"] = int(len(top))
            X["depth_ge"] = {str(k): (float((ecc >= k).mean()) if len(ecc) else None) for k in DEPTH_K}
    if detail:  # F18: share of connected packages (in- or out-degree > 0) in the largest weakly connected component
        conn = (n_in > 0) | (n_out > 0)
        X["n_connected"] = int(conn.sum())
        if conn.any():
            sizes = g.connected_components(mode="weak").sizes()
            X["wcc_largest_share_connected"] = float(max(sizes) / conn.sum())  # isolated vertices are size-1 components
        else:
            X["wcc_largest_share_connected"] = None
    if want_hash:
        X["snapshot_hash"] = snapshot_hash(g)
    return X


def activity_extra(c, years):
    """F4 and F15 inputs per year from the DuckDB tables (own copies of the frozen fr/upd definitions)."""
    c.execute("CREATE OR REPLACE TEMP TABLE fr AS SELECT pid, min(t) fst FROM rel GROUP BY pid")
    c.execute("CREATE OR REPLACE TEMP TABLE upd AS SELECT rel.pid, rel.t, fr.fst FROM rel JOIN fr USING (pid) "
              "WHERE rel.t <> fr.fst")
    out = {}
    for Y in years:
        cnt = c.execute(f"SELECT pid, count(*) n FROM upd WHERE year(t) = {Y} GROUP BY pid").df()
        days = c.execute(f"""SELECT date_diff('second', fst, t) / 86400.0 d FROM upd
            WHERE year(t) = {Y}""").df()["d"]
        ages = np.floor(days.to_numpy()) / 30.0  # frozen age rule: floor(days) / 30 (months of 30 days)
        out[str(Y)] = {"share_above_80_updates": share_above(cnt["n"].values) if len(cnt) else None,
                       "n_active": int(len(cnt)),
                       "updates_lt12_share": float((ages < 12).mean()) if len(ages) else None,
                       "updates_lt3_share": float((ages < 3).mean()) if len(ages) else None,  # F15n
                       "updates_gt2y_share": float((days.to_numpy() > 730).mean()) if len(ages) else None,  # F15o
                       "n_updates": int(len(ages))}
    return out


def intervals_file(c, S, windows, path):
    """R1.G sampling (same rules and seed as r1x.f14_intervals) -> <path>.intervals.parquet; returns the counts per window.
    windows: {name: (start, end, censor, end_inclusive)}."""
    import r1x
    d0 = S.dates[0]
    df = c.execute("""SELECT pid, epoch(t) s, epoch(lead(t) OVER (PARTITION BY pid ORDER BY t, rid)) e, t FROM rel""").df()
    req_at = r1x.required_lookup(S)
    out, parts = {}, []
    for name, (w0, w1, censor, incl) in windows.items():
        s0, s1, cz = (pd.Timestamp(x).timestamp() for x in (w0, w1, censor))
        w = df[(df["s"] >= s0) & ((df["s"] <= s1) if incl else (df["s"] < s1))]
        zero = w["e"].notna() & (w["e"] == w["s"])
        w = w[~zero]
        elig = np.unique(w["pid"].to_numpy())
        n = min(len(elig), r1x.F14_MAX_PACKAGES)
        pick = np.sort(np.random.default_rng(r1x.SEED).choice(elig, size=n, replace=False)) if n else elig[:0]
        w = w[np.isin(w["pid"].to_numpy(), pick)]
        e = w["e"].to_numpy(dtype=float)
        event = ~np.isnan(e) & (e <= cz)
        dur = (np.where(event, e, cz) - w["s"].to_numpy(dtype=float)) / 86400.0
        months = r1x._month_index(w["t"].to_numpy(), d0)
        req = req_at(w["pid"].to_numpy(), months) & (months >= 0) & (months < len(S.dates))
        nm = r1x._names(c, pick)
        parts.append(pd.DataFrame({"package": [nm[int(p)] for p in w["pid"].to_numpy()], "window": name,
                                   "start": w["t"].to_numpy(), "duration_days": dur, "event": event.astype(np.int8),
                                   "required": req}))
        out[name] = {"window": [w0, w1], "censor": censor, "eligible_packages": int(len(elig)), "sampled_packages": int(n),
                     "intervals": int(len(w)), "zero_length_dropped": int(zero.sum()),
                     "required_intervals": int(req.sum()), "events": int(event.sum())}
    t = pd.concat(parts, ignore_index=True)
    t.insert(0, "eco", os.path.basename(path))   # path = out/<config>/<eco>
    t.to_parquet(f"{path}.intervals.parquet", index=False)
    return out


def dump_latest(c, day, path):
    """Latest release (time <= day, ties by release id) of every package, to a temporary parquet (before c is closed)."""
    c.execute(f"""COPY (SELECT pk.pid pid, pk.package package, arg_max(rel.version, (rel.t, rel.rid)) AS "version",
        max(rel.t) AS released FROM rel JOIN pk USING (pid) WHERE rel.t <= TIMESTAMP '{day}' GROUP BY pk.pid, pk.package)
        TO '{path}' (FORMAT PARQUET)""")


def build_frame(frame, latest_path, out_path, day):
    """frame = (pid, n_out, tr_out) of the dependent packages at the post snapshot -> <eco>.frame.parquet + strata counts."""
    import duckdb
    pid, n_out, tr_out = frame
    con = duckdb.connect()
    con.register("fr", pd.DataFrame({"pid": pid, "n_out": n_out, "tr_out": tr_out}))
    con.execute(f"""COPY (SELECT l.package, l.version, l.released, f.n_out, f.tr_out FROM fr f
        JOIN '{latest_path}' l ON l.pid = f.pid ORDER BY l.package) TO '{out_path}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
    con.close()
    strata = {}
    for name, lo, hi in STRATA:
        strata[name] = int(((tr_out >= lo) & ((tr_out <= hi) if hi else True)).sum())
    return {"snapshot": day, "n_dependent": int(len(pid)), "strata": strata, "file": os.path.basename(out_path)}
