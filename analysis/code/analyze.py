"""Computes every measure of the original two notebooks for one (source, ecosystem, configuration).

usage: python analyze.py <config> <eco>      (configs in CONFIGS below; output in out/<config>/<eco>.json)

Activity measures follow notebook "activity" (CODE[4]-CODE[30]); graph measures follow notebook "graphs" (CODE[4]-CODE[47]).
Only the engineering differs (DuckDB + integer arrays instead of pandas re-filtering per month); semantics are documented in
p18lib.py and analysis/ORIGINAL-SPEC.md. No decision rule is applied here (results.py does that).
"""
import json, os, sys, time
import numpy as np
import pandas as pd
import igraph
import p18lib as L
import r1x
import r2x

D = os.environ.get("P18_DATA", "/data")
PQ = f"{D}/pq"
OUT = os.environ.get("P18_OUT", "out")

# to_date of the original data per ecosystem (notebook activity CODER[4], saved output): RQ2 truncates S1/S2 here.
S0_TO = {"cargo": "2017-04-05 11:51:32", "cpan": "2017-04-05 11:19:02", "cran": "2017-04-12 00:54:15",
         "npm": "2017-04-05 00:38:39", "nuget": "2017-04-05 10:17:32", "packagist": "2017-04-05 08:43:17",
         "rubygems": "2017-04-04 17:26:30"}
ORIG_MONTHS = ("2012-01-01", "2017-01-01")
EXT_END = "2025-06-30 23:59:59"        # main extension cutoff (DECISIONS 2026-12-09)
SENS_END = "2025-12-31 23:59:59"       # sensitivity cutoff
TR_STEP = int(os.environ.get("P18_TR_STEP", "3"))  # months between transitive snapshots after 2017-01 (set from the pilot)

# config -> (source, cutoff or callable(eco), graph months (start, end), transitive-month rule, activity years, restrict)
CONFIGS = {
    "s0":    ("s0", None, ORIG_MONTHS, "all", [2016], None),
    "s1w":   ("s1", lambda e: S0_TO[e], ORIG_MONTHS, "all", [2016], None),
    "s2w":   ("s2", lambda e: S0_TO[e], ORIG_MONTHS, "all", [2016], None),
    "s1m":   ("s1", lambda e: S0_TO[e], ("2017-01-01", "2017-01-01"), "all", [], "s0"),   # matched-record variant
    "s2m":   ("s2", lambda e: S0_TO[e], ("2017-01-01", "2017-01-01"), "all", [], "s0"),
    "s2x":   ("s2", lambda e: EXT_END, ("2012-01-01", "2025-06-01"), "step", list(range(2016, 2025)), None),
    "s2s":   ("s2", lambda e: SENS_END, ("2025-01-01", "2025-12-01"), "last", [2025], None),
    # pre-declared sensitivity (npm): packages with any S2 status (removed, unpublished, deprecated) excluded
    "s2xa":  ("s2", lambda e: EXT_END, ("2012-01-01", "2025-06-01"), "ends", [2016, 2024], None),
    # exploratory (PLAN amendment 2026-12-09, after the main run): s2x without the burst packages of diag_bursts.py
    "s2xb":  ("s2", lambda e: EXT_END, ("2012-01-01", "2025-06-01"), "step", list(range(2016, 2025)), None),
}
# Amendment R1 (PLAN.md, tag plan-R1-2026-12-10): post hoc configurations, added after review
S1_DAY = "2020-01-12 23:59:59"
_X = CONFIGS["s2x"]
CONFIGS.update({
    "s0lo":  ("s0", None, ORIG_MONTHS, "all", [2016], None),          # R1.D tie sensitivity (descending version order)
    "s2xe":  _X,   # s2x + R1 extras (SCC, condensation depth, F14 intervals, cohorts, MDP rows, resolved frame)
    "s2xu":  _X,   # R1.A: mass-dependency packages removed
    "s2xus": _X,   # R1.A: MDP and every package with an S2 status removed
    "s2xs":  _X,   # R1.G: every package with an S2 status removed (all ecosystems)
    "s2xo":  _X,   # R1.B: optional dependency rows removed
    "s2xd":  ("s2", lambda e: SENS_END, ("2012-01-01", "2025-12-01"), "step", list(range(2016, 2026)), None),  # R1.G
    "s1l":   ("s1", lambda e: S1_DAY, ("2017-01-01", "2020-01-01"), "step", [2017, 2018, 2019], None),     # R1.C overlap
    "s2l":   ("s2", lambda e: S1_DAY, ("2017-01-01", "2020-01-01"), "step", [2017, 2018, 2019], None),
})
# Amendment R2 (PLAN.md, Amendment R2; keys of the "r2" block: see r2x.py).  Both are full runs like s2xo (key "r2" in the output).
#   s2xro: s2xo without the packages whose S2 package status is removed or unpublished (R2.0, sensitivity to taken-down packages)
#   rgx:   registry rebuild (source rg: out parquet rg_releases/rg_deps, same layout as S1) for cargo and cran, cutoff c_e,
#          months 2012-01 to the R1.C post snapshot, same rules as s2xo (R2.C3)
CONFIGS.update({
    "s2xro": _X,
    "rgx":   ("rg", lambda e: r1_cutoff(e), ("2012-01-01", lambda e: post_snapshot(e)), "step", list(range(2016, 2025)), None),
})
R2FULL = {"s2xro", "rgx"}                                     # full runs with an "r2" block in the main output
R2OLD = {"s0", "s1l", "s2l", "s2x", "s2xo"}                   # existing configurations: P18_R2=1 -> only the key "r2" is added
R2HASH = {"s2x", "s2xo", "s2xro"}                             # snapshot hashes (R2.G rebuild test)
R1X = {"s2xe", "s2xu", "s2xus", "s2xo"}                       # configurations with R1 extras (stored under "r1")
SURV17 = {"s2x", "s2xb", "s2xe", "s2xu", "s2xus", "s2xs", "s2xo", "s2xd"}
_MDP = "package IN (SELECT package FROM read_csv('{o}/r1/mdp_{e}.csv', header=true, all_varchar=true))"
EXCLUDE = {"s2xa": "pstatus IS NOT NULL", "s2xs": "pstatus IS NOT NULL", "s2xu": _MDP,
           "s2xus": "(" + _MDP + ") OR pstatus IS NOT NULL",
           "s2xro": "lower(coalesce(CAST(pstatus AS VARCHAR), '')) IN ('removed', 'unpublished')",
           "s2xb": "package IN (SELECT package FROM read_csv('out/diag/burst_{e}.csv', header=true, all_varchar=true))"}


def r1_cutoff(eco):
    """R1.C cutoff c_e from out/r1/cutoff.json (written by r1_extra.py coverage); the frozen cutoff if absent."""
    p = f"{OUT}/r1/cutoff.json"
    if os.path.exists(p):
        return json.load(open(p))["cutoff"][eco]
    log("WARNING no", p, "- R1 cutoff = frozen cutoff")
    return EXT_END

def post_snapshot(eco):
    """R1.C post snapshot (R2.0): month start after c_e, at most 2025-06-01."""
    return min(pd.Timestamp(str(r1_cutoff(eco))[:10]) + pd.offsets.MonthBegin(1), pd.Timestamp("2025-06-01")).strftime("%Y-%m-%d")


def load_r2(out_dir, config, eco):
    """The r2 block of (config, eco): key "r2" of the main output."""
    return json.load(open(f"{out_dir}/{config}/{eco}.json")).get("r2")


if os.environ.get("P18_FAKE"):  # code-path test only: run every configuration on S0 data
    CONFIGS = {k: ("s0",) + v[1:] for k, v in CONFIGS.items()}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def describe(a):
    s = pd.Series(np.asarray(a, dtype=float)).describe()
    return {k: (None if pd.isna(v) else float(v)) for k, v in s.items()}


def r2_table(series):
    df = series.dropna().to_frame("v").astype(float)
    if len(df) < 3:
        return None
    raw = L.evolution_linlog_regressions(df, return_raw=True)
    return {form: {"r2": float(raw.loc[form, "v"].rsquared), "slope": float(raw.loc[form, "v"].params.iloc[0]),
                   "intercept": float(raw.loc[form, "v"].params.iloc[1])} for form in raw.index}


def activity(c, years, first_month, last_month):
    A = {}
    A["packages"] = c.execute("SELECT count(DISTINCT pid) FROM rel").fetchone()[0]
    A["releases"] = c.execute("SELECT count(*) FROM rel").fetchone()[0]
    # the self-join multiplies rows of a k-times listed version by k per rid: divide back to rows x k
    A["dependencies"] = c.execute("""SELECT coalesce(sum(1.0 / kk.k), 0) FROM dep JOIN rel r ON r.rid = dep.rid
        JOIN (SELECT pid, version, count(*) k FROM rel GROUP BY ALL) kk ON kk.pid = r.pid AND kk.version = r.version""").fetchone()[0]
    A["dependencies"] = int(round(A["dependencies"]))
    lo, hi = c.execute("SELECT min(t), max(t) FROM rel").fetchone()
    A["from_date"], A["to_date"] = str(lo), str(hi)
    # dependencies in the snapshot at to_date (CODE[4] sn_dependencies): rows of each package's latest release
    A["sn_dependencies"] = c.execute("""SELECT count(*) FROM dep JOIN (SELECT pid, arg_max(rid, (t, rid)) r FROM rel GROUP BY pid) l
        ON l.r = dep.rid""").fetchone()[0]
    c.execute("CREATE OR REPLACE TEMP TABLE fr AS SELECT pid, min(t) fst FROM rel GROUP BY pid")
    c.execute("CREATE OR REPLACE TEMP TABLE upd AS SELECT rel.pid, rel.t, fr.fst FROM rel JOIN fr USING (pid) WHERE rel.t <> fr.fst")

    # cumulative packages by first-release date (daily, as CODE[8])
    f = c.execute("SELECT CAST(fst AS DATE) d, count(*) n FROM fr GROUP BY 1 ORDER BY 1").df()
    s = pd.Series(f["n"].values, index=pd.to_datetime(f["d"])).cumsum()
    A["cum_packages_r2"] = r2_table(s)
    # monthly updates, resample('1M') from first to last update month incl. empty months (CODE[10])
    u = c.execute("SELECT date_trunc('month', t) m, count(*) n FROM upd GROUP BY 1 ORDER BY 1").df()
    if len(u):
        idx = pd.date_range(u["m"].min(), u["m"].max(), freq="MS")
        us = pd.Series(u["n"].values, index=pd.to_datetime(u["m"])).reindex(idx, fill_value=0)
        us.index = us.index + pd.offsets.MonthEnd(0)
        A["monthly_updates_r2"] = r2_table(us)
        A["monthly_updates"] = {k.strftime("%Y-%m"): int(v) for k, v in us.items()}
    # monthly cumulative packages at month starts (for the persistence fits on a common monthly grid)
    A["packages_at_month"] = {d.strftime("%Y-%m"): int(c.execute(
        f"SELECT count(*) FROM fr WHERE fst <= TIMESTAMP '{d:%Y-%m-%d}'").fetchone()[0])
        for d in pd.date_range(first_month, last_month, freq="MS")}
    # updates per package: 0, 1-4, 5+ (CODE[17])
    b = c.execute("""SELECT sum((n=0)::INT), sum((n BETWEEN 1 AND 4)::INT), sum((n>=5)::INT), count(*) FROM
        (SELECT pid, count(*) - 1 n FROM rel GROUP BY pid)""").fetchone()
    A["updates_per_package_share"] = {"0": b[0] / b[3], "1-4": b[1] / b[3], "5+": b[2] / b[3]}
    # Kaplan-Meier / log-rank of the delay to the next release, required vs not (CODE[14])
    A["survival"] = survival(c)
    # changeability index per month (CODE[24]): x_index of updates per package within the month
    ch = c.execute("""SELECT date_trunc('month', t) m, pid, count(*) n FROM upd GROUP BY ALL""").df()
    chi = ch.groupby("m")["n"].apply(lambda v: L.x_index(v.values))
    chi.index = pd.to_datetime(chi.index)
    A["changeability"] = {k.strftime("%Y-%m"): int(v) for k, v in chi.items()}
    # per calendar year Y (2016 in the original): share updated, Lorenz 80%, updates by package age (CODE[20], [28], [30])
    A["years"] = {}
    for Y in years:
        y = {}
        n_all = c.execute(f"SELECT count(*) FROM fr WHERE fst <= TIMESTAMP '{Y}-12-31'").fetchone()[0]
        cnt = c.execute(f"SELECT pid, count(*) n FROM upd WHERE year(t) = {Y} GROUP BY pid").df()
        y["packages_existing"], y["packages_updated"] = int(n_all), len(cnt)
        y["share_updated"] = len(cnt) / n_all if n_all else None
        y["lorenz80_updated"] = L.lorenz_share_80(cnt["n"].values) if len(cnt) else None
        ages = c.execute(f"""SELECT floor(date_diff('second', fst, t) / 86400)::BIGINT / 30.0 age FROM upd
            WHERE year(t) = {Y}""").df()["age"]
        cats = pd.cut(ages, bins=[0, 3, 6, 12, 24, 48, np.inf], labels=["3", "6", "12", "24", "48", "+"], right=False,
                      include_lowest=True)
        y["updates_by_age_share"] = {k: float(v) for k, v in cats.value_counts(normalize=True).sort_index().items()}
        y["updates"] = int(len(ages))
        A["years"][str(Y)] = y
    return A


def survival(c, since=None):
    from lifelines.statistics import logrank_test
    w = f"WHERE t >= TIMESTAMP '{since}'" if since else ""
    df = c.execute(f"""SELECT pid, t, lead(t) OVER (PARTITION BY pid ORDER BY t, rid) nxt FROM rel {w}""").df()
    tmax = df["t"].max()
    obs = df["nxt"].notna().values
    dur = ((df["nxt"].fillna(tmax) - df["t"]).dt.days / 30).values
    req_ids = c.execute("SELECT DISTINCT dst FROM dep").fetchnumpy()["dst"]
    req = np.isin(df["pid"].values, req_ids)
    if req.sum() == 0 or (~req).sum() == 0:
        return None
    t = logrank_test(dur[~req], dur[req], obs[~req], obs[req])
    from lifelines import KaplanMeierFitter
    out = {"logrank_p": float(t.p_value), "logrank_stat": float(t.test_statistic), "n_required": int(req.sum()),
           "n_not_required": int((~req).sum())}
    for name, m in (("not_required", ~req), ("required", req)):
        k = KaplanMeierFitter().fit(dur[m], obs[m])
        out[f"median_months_{name}"] = float(k.median_survival_time_)
        out[f"surv_at_6m_{name}"] = float(k.predict(6.0))
    return out


def graph_month(g, ecount, with_tr, snapshot_detail, keep=None):
    G = {"vcount": g.vcount(), "ecount": ecount}
    if g.vcount() == 0:
        return G
    n_in, n_out = L.degrees(g)
    deg_in, deg_out = np.asarray(g.indegree()), np.asarray(g.outdegree())
    V = g.vcount()
    if keep is not None:  # R2: hand the arrays to r2x (no effect on the returned frozen fields)
        keep["n_in"], keep["n_out"] = n_in, n_out
    G["connected"] = float(((deg_in + deg_out) > 0).sum() / V)
    G["required"] = float((deg_in > 0).sum() / V)
    G["dependent"] = float((deg_out > 0).sum() / V)
    G["n_required_in"] = int((n_in > 0).sum())
    G["toplevel"] = float(((n_in == 0) & (n_out > 0)).sum() / V)
    req_in = n_in[n_in > 0]
    if len(req_in):
        G["gini_in"] = float(L.gini(req_in) / (1 - 1 / len(req_in)))
        G["lorenz80_in"] = float(L.lorenz_share_80(req_in))
    G["x_index_in"] = int(L.x_index(n_in))
    if with_tr:
        tr_in, tr_out = L.transitive(g, n_in, n_out)
        if keep is not None:
            keep["tr_out"] = tr_out
        G["tr_ratio"] = float(tr_out[tr_out > 0].sum() / ecount) if ecount else None
        G["tr_out_median"] = float(np.median(tr_out[n_out > 0])) if (n_out > 0).any() else None
        G["impact5"] = int((tr_in >= V * 5 / 100).sum())
        G["tr_out_sum"] = int(tr_out.sum())
        if snapshot_detail:
            dep, req = n_out > 0, n_in > 0
            G["describe"] = {"out": describe(n_out[dep]), "tr_out": describe(tr_out[dep]), "in": describe(n_in[req]),
                             "tr_in": describe(tr_in[req])}
            top = np.flatnonzero((n_in == 0) & (n_out > 0))
            ecc = np.asarray(g.eccentricity(vertices=top.tolist(), mode="out")) if len(top) else np.array([])
            if keep is not None:
                keep["ecc"] = ecc
            cats = pd.cut(ecc, bins=[1, 2, 3, 4, 5, 6, np.inf], labels=["1", "2", "3", "4", "5", "6+"], right=False,
                          include_lowest=True)
            G["toplevel_depth_share"] = {k: float(v) for k, v in
                                         pd.Series(cats).value_counts(normalize=True).sort_index().items()}
            G["toplevel_depth_median"] = float(np.median(ecc)) if len(ecc) else None
    return G


def tr_months(rule, dates):
    if rule == "all":
        return set(range(len(dates)))
    if rule == "last":
        return {len(dates) - 1}
    if rule == "ends":
        return {m for m, d in enumerate(dates) if d == pd.Timestamp("2017-01-01")} | {len(dates) - 1}
    keep = set()
    for m, d in enumerate(dates):
        if d <= pd.Timestamp("2017-01-01") or (d.year * 12 + d.month - 2017 * 12 - 1) % TR_STEP == 0 or m == len(dates) - 1:
            keep.add(m)
    return keep


def detail_months(dates):
    return {m for m, d in enumerate(dates) if d.month == 1} | {len(dates) - 1}


_S = None


_R1 = False
_R2 = None            # None | "full" (s2xro, rgx) | "only" (P18_R2=1 on an existing configuration)
_R2_HASH = set()      # month indexes whose snapshot hash is stored
_R2_FRAME = None      # month index of the resolver sample frame (s2xo, post snapshot), else None


def _work(job):
    m, with_tr, detail = job
    t = time.time()
    g, ec = _S.graph(m)
    keep = {} if _R2 == "full" else None
    r = None if _R2 == "only" else graph_month(g, ec, with_tr, detail, keep)
    x = r1x.graph_extra(g, with_tr, detail) if _R1 else None
    x2 = (r2x.graph_measures(g, with_tr, detail, m in _R2_HASH, m == _R2_FRAME, keep) if _R2 else None)
    if with_tr:
        log("month", m, "V", g.vcount(), "E", ec, "tr", round(time.time() - t), "s")
    return m, (r, x, x2)


def run(config, eco):
    src, cut, (m0, m1), trule, years, restrict = CONFIGS[config]
    cutoff = cut(eco) if callable(cut) else cut
    if callable(m1):
        m1 = m1(eco)
    r2mode = "full" if config in R2FULL else ("only" if (os.environ.get("P18_R2") == "1" and config in R2OLD) else None)
    kinds = json.load(open("kinds_s2.json")) if src == "s2" else None
    ex = EXCLUDE.get(config)
    if ex and src == "s2":
        ex = ex.format(o=OUT, e=eco)
        if eco == "nuget" and config in ("s2xu", "s2xus"):  # R1.C date rule: unlisted NuGet versions, if the rule fired
            nd = json.load(open(f"{OUT}/r1/nuget_dates.json"))  # run_r1.sh computes it before the configurations
            if nd["unlisted_rule_fired"]:
                ex = f"({ex}) OR coalesce(CAST(vstatus AS VARCHAR), '') = 'unlisted'"
    elif config != "s2xb":  # s2xb keeps its frozen form (the burst list also applies under P18_FAKE)
        ex = None
    else:
        ex = ex.format(e=eco)
    s = L.Source(src, PQ, kinds=kinds, cutoff=cutoff, exclude_sql=ex, tie_desc=(config == "s0lo"),
                 no_optional=(config in ("s2xo", "s2xro") and src == "s2"))
    if restrict == "s0":
        s.restrict_s0 = True
    c = s.load(eco)
    out = {"config": config, "source": src, "eco": eco, "cutoff": cutoff, "kinds": s.kinds[eco]}
    t0 = time.time()
    if r2mode == "only":
        pass  # R2-only run: the frozen/R1 parts of the output are stored already and are not recomputed
    elif years is not None and config not in ("s1m", "s2m"):
        out["activity"] = activity(c, years, m0 if config != "s2s" else "2012-01-01", m1)
        if config in SURV17:
            out["activity"]["survival_since_2017"] = survival(c, since="2017-01-01")
    log(config, eco, "activity", round(time.time() - t0), "s")
    dates = L.month_starts(m0, m1)
    S = L.Snapshots(c, dates)
    trm, det = tr_months(trule, dates), detail_months(dates)
    global _R2, _R2_HASH, _R2_FRAME
    _R2, _R2_HASH, _R2_FRAME = r2mode, set(), None
    if r2mode:
        os.makedirs(f"{OUT}/{config}", exist_ok=True)
        ce = r1_cutoff(eco)
        ps = min(pd.Timestamp(str(ce)[:10]) + pd.offsets.MonthBegin(1), dates[-1])
        pre = pd.Timestamp("2017-01-01")
        snap = {m for m, d in enumerate(dates) if d in (pre, ps, dates[-1])}
        if r2mode == "only":  # transitive work and depth only at the snapshot months; every month still gets the cheap ones
            trm = det = snap
        else:
            trm |= {m for m, d in enumerate(dates) if d == ps}
            det |= {m for m, d in enumerate(dates) if d == ps}
        if config in R2HASH:
            r2x.prepare_names(c)
            _R2_HASH = set(range(0, len(dates), 12)) | snap
        R2 = {"version": 1, "config": config, "eco": eco, "source": src, "cutoff": cutoff, "c_e": ce,
              "snapshots": {"pre": "2017-01" if pre in dates else None, "post": ps.strftime("%Y-%m")},
              }
        ya = r2x.activity_extra(c, years or [])
        R2["share_above_80_updates"] = {y: v["share_above_80_updates"] for y, v in ya.items()}
        R2["updates_by_age_lt12"] = {y: v["updates_lt12_share"] for y, v in ya.items()}
        R2["updates_by_age_lt3"] = {y: v["updates_lt3_share"] for y, v in ya.items()}  # F15n
        R2["updates_by_age_gt2y"] = {y: v["updates_gt2y_share"] for y, v in ya.items()}  # F15o
        R2["years"] = {y: {"n_active": v["n_active"], "n_updates": v["n_updates"]} for y, v in ya.items()}
        if config == "s2xo" and eco in r2x.FRAME_ECOS and r2mode == "only":
            _R2_FRAME = int([m for m, d in enumerate(dates) if d == ps][0])
            day = dates[_R2_FRAME].strftime("%Y-%m-%d")
            R2_LATEST = f"{OUT}/{config}/{eco}.latest.tmp.parquet"
            r2x.dump_latest(c, day, R2_LATEST)
        if r2mode == "full" or config in ("s0", "s2xo"):  # F14/F16 intervals (s0: the pre window only, R2.A6 S0 column)
            w = {"pre": ("2012-01-01", "2017-01-01", "2017-01-01", False),
                 "post": ("2017-01-01", ce, ce, True)}
            if config == "s0":
                w = {"pre": w["pre"]}
            R2["f14"] = r2x.intervals_file(c, S, w, f"{OUT}/{config}/{eco}")
            R2["intervals_file"] = f"{eco}.intervals.parquet"
    if config in R1X and r2mode != "only":  # R1.C: the post snapshot (month start after c_e, at most the last month) gets every measure
        ps = min(pd.Timestamp(str(r1_cutoff(eco))[:10]) + pd.offsets.MonthBegin(1), dates[-1])
        trm |= {m for m, d in enumerate(dates) if d == ps}
        det |= {m for m, d in enumerate(dates) if d == ps}
    out["months"] = {}
    global _S, _R1
    _S = S
    _R1 = config in R1X and r2mode != "only"
    if _R1:
        os.makedirs(f"{OUT}/{config}", exist_ok=True)
        r1 = r1x.before_close(c, S, config, eco, years, f"{OUT}/{config}", r1_cutoff(eco), S0_TO[eco])
        r1["months"] = {}
    # the snapshots are plain arrays now: free DuckDB's buffers before forking, or every worker inherits them (npm: ~14 GB
    # per process, OOM on a 32 GB server)
    c.close()
    s.con = c = None
    import gc
    gc.collect()
    if sys.platform.startswith("linux"):
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    jobs = [(m, m in trm, m in det) for m in range(len(dates))]
    procs = int(os.environ.get("P18_PROCS", "1"))
    if procs > 1 and os.name != "nt":
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor
        jobs.sort(key=lambda j: (not j[1], -j[0]))  # transitive months (slowest, latest first) first
        # ProcessPoolExecutor raises BrokenProcessPool when a worker dies (OOM); multiprocessing.Pool hangs forever
        with ProcessPoolExecutor(procs, mp_context=mp.get_context("fork")) as ex:
            res = dict(ex.map(_work, jobs))
    else:
        res = dict(map(_work, jobs))
    for m, d in enumerate(dates):
        out["months"][d.strftime("%Y-%m")] = res[m][0]
        if _R1 and res[m][1]:
            r1["months"][d.strftime("%Y-%m")] = res[m][1]
    if _R1:
        out["r1"] = r1
    os.makedirs(f"{OUT}/{config}", exist_ok=True)
    if r2mode:
        for k in ("share_above_80_in", "n_required_in", "n_dependent", "n_toplevel", "snapshot_hash",
                  "n_connected", "wcc_largest_share_connected"):
            R2[k] = {d.strftime("%Y-%m"): res[m][2][k] for m, d in enumerate(dates) if k in res[m][2]}
        R2["tr_out_share_ge"] = {d.strftime("%Y-%m"): res[m][2]["tr_out_share_ge"]
                                 for m, d in enumerate(dates) if "tr_out_share_ge" in res[m][2]}
        R2["depth_ge"] = {str(k): {d.strftime("%Y-%m"): res[m][2]["depth_ge"][str(k)]
                                   for m, d in enumerate(dates) if "depth_ge" in res[m][2]} for k in r2x.DEPTH_K}
        if _R2_FRAME is not None:
            R2["sample_frame"] = r2x.build_frame(res[_R2_FRAME][2]["frame"], R2_LATEST,
                                                 f"{OUT}/{config}/{eco}.frame.parquet", dates[_R2_FRAME].strftime("%Y-%m-%d"))
            os.remove(R2_LATEST)
        if r2mode == "only":  # the stored output is loaded, "r2" added, written back in the same format
            out = json.load(open(f"{OUT}/{config}/{eco}.json"))
        out["r2"] = R2
    json.dump(out, open(f"{OUT}/{config}/{eco}.json", "w"), indent=0, default=str)
    log(config, eco, "done", round(time.time() - t0), "s")


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2])
