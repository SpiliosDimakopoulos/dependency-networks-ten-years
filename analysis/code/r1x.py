"""Amendment R1 extras computed inside analyze.py for the R1 configurations (s2xe, s2xu, s2xus, s2xo).

Nothing here changes a frozen field: analyze.py stores these results under the key "r1" (and in side files), so the frozen
part of an output is the same as without them. Rules: PLAN.md, Amendment R1 (sections B, A, G, H).
- graph_extra: per snapshot, strongly connected components (R1.B) and, at detail months, top-level depth on the SCC
  condensation.
- before_close: work that needs the DuckDB tables (release dates, names): F14 intervals with the required status at the
  interval start (R1.G), age-cohort counts (R1.H), exact MDP row attribution and burst-month package shares (R1.A, s2xe), and
  the resolved-sample frame (R1.B, s2xe; the deps.dev comparison itself is r1_depsdev.py).
"""
import csv, json, os
import numpy as np
import pandas as pd
import p18lib as L

SEED = 18
F14_MAX_PACKAGES = 50_000
SAMPLE_N = 200
JUMP = 1.15
AGE_MAX = 40  # ages are capped here; the R1.H classes stop at 8+


def graph_extra(g, with_tr, detail):
    """SCC statistics on transitive months; condensation depth of top-level packages on detail months."""
    X = {}
    V = g.vcount()
    if not with_tr or V == 0:
        return X
    cc = g.connected_components(mode="strong")
    sizes = np.asarray(cc.sizes())
    big = int(sizes.argmax())  # ties among equally large SCCs: the first in igraph's component order (lowest index)
    n_in, n_out = L.degrees(g)
    dep = n_out > 0
    X["scc_largest"] = int(sizes[big])
    X["scc_largest_share"] = float(sizes[big] / V)
    X["scc_n2"] = int((sizes >= 2).sum())
    X["scc_in_scc2_share"] = float(sizes[sizes >= 2].sum() / V)
    X["dependent"] = int(dep.sum())
    X["scc_largest_tied"] = int((sizes == sizes[big]).sum())
    if True:  # reach is reported for a singleton largest SCC too
        v0 = int(np.flatnonzero(np.asarray(cc.membership) == big)[0])
        reach = np.zeros(V, dtype=bool)
        reach[g.subcomponent(v0, mode="in")] = True
        X["reach_largest_dependent"] = int((reach & dep).sum())
        X["reach_largest_dependent_share"] = float((reach & dep).sum() / dep.sum()) if dep.any() else None
    if detail:
        top = np.flatnonzero((n_in == 0) & (n_out > 0))
        if len(top):
            memb = np.asarray(cc.membership)
            cg = cc.cluster_graph(combine_edges=False)
            cg.simplify(multiple=True, loops=True)
            comps = np.unique(memb[top])
            ecc = np.asarray(cg.eccentricity(vertices=comps.tolist(), mode="out"))
            e_of = dict(zip(comps.tolist(), ecc.tolist()))
            d = np.asarray([e_of[c] for c in memb[top]], dtype=float)
            X["cond_depth_median"] = float(np.median(d))
            X["cond_depth_share3"] = float((d >= 3).mean())
            X["cond_depth_max"] = float(d.max())
            X["cond_top_level"] = int(len(d))
            X["cond_depth_ge3"] = int((d >= 3).sum())
    return X


def _month_index(ts, d0):
    """Calendar-month index of timestamps (numpy datetime64) relative to the month start d0."""
    t = pd.DatetimeIndex(ts)
    return ((t.year - d0.year) * 12 + (t.month - d0.month)).to_numpy()


def required_lookup(S):
    """Merged month islands in which each package has an in-edge from another package (self-loops excluded).
    Returns f(pids, months) -> bool array."""
    k = S.src != S.dst
    dst, lo, hi = S.dst[k].astype(np.int64), S.lo[k].astype(np.int64), S.hi[k].astype(np.int64)
    o = np.lexsort((lo, dst))
    dst, lo, hi = dst[o], lo[o], hi[o]
    B = 1 << 16
    if len(dst):
        cmax = np.maximum.accumulate(dst * B + hi) - dst * B  # running max of hi inside each dst group (keys rise with dst)
        prev = np.r_[-10, cmax[:-1]]
        new = np.r_[True, dst[1:] != dst[:-1]] | (lo > prev + 1)
        start = np.flatnonzero(new)
        end = np.r_[start[1:], len(dst)] - 1
        idst, ilo, ihi = dst[start], lo[start], cmax[end]
    else:
        idst = ilo = ihi = np.zeros(0, dtype=np.int64)
    key = idst * B + ilo

    def f(pids, months):
        pids, months = np.asarray(pids, dtype=np.int64), np.asarray(months, dtype=np.int64)
        pos = np.searchsorted(key, pids * B + months, side="right") - 1
        ok = pos >= 0
        pos = np.where(ok, pos, 0)
        return ok & (idst[pos] == pids) & (ihi[pos] >= months) if len(key) else np.zeros(len(pids), dtype=bool)
    return f


def f14_intervals(c, S, windows, path):
    """R1.G: intervals between consecutive releases, required status at the interval start, one package sample per window.
    windows: {name: (start, end_inclusive_or_exclusive, censor, inclusive_end)}; saves <path>.<name>.npz, returns counts."""
    d0 = S.dates[0]
    df = c.execute("""SELECT pid, epoch(t) s, epoch(lead(t) OVER (PARTITION BY pid ORDER BY t, rid)) e, t
        FROM rel""").df()
    req_at = required_lookup(S)
    out = {"required_check": {}}
    # the lookup must agree with in-degree > 0 (self-loops excluded) in the frozen snapshot graph S.graph(m)
    for m in sorted({len(S.dates) // 2, len(S.dates) - 1}):
        g, _ = S.graph(m)
        n_in, _ = L.degrees(g)
        pid = np.asarray(g.vs["pid"], dtype=np.int64)
        agree = req_at(pid, np.full(len(pid), m)) == (n_in > 0)
        out["required_check"][S.dates[m].strftime("%Y-%m")] = {"packages": int(len(pid)),
                                                              "disagree": int((~agree).sum())}
    for name, (w0, w1, censor, incl) in windows.items():
        s0, s1, cz = (pd.Timestamp(x).timestamp() for x in (w0, w1, censor))
        w = df[(df["s"] >= s0) & ((df["s"] <= s1) if incl else (df["s"] < s1))]
        zero = w["e"].notna() & (w["e"] == w["s"])
        w = w[~zero]
        elig = np.unique(w["pid"].to_numpy())
        n = min(len(elig), F14_MAX_PACKAGES)
        pick = np.sort(np.random.default_rng(SEED).choice(elig, size=n, replace=False)) if n else elig[:0]
        w = w[np.isin(w["pid"].to_numpy(), pick)]
        e = w["e"].to_numpy(dtype=float)
        event = ~np.isnan(e) & (e <= cz)
        dur = (np.where(event, e, cz) - w["s"].to_numpy(dtype=float)) / 86400.0
        months = _month_index(w["t"].to_numpy(), d0)
        req = req_at(w["pid"].to_numpy(), months) & (months >= 0) & (months < len(S.dates))
        grp = np.searchsorted(pick, w["pid"].to_numpy())
        np.savez_compressed(f"{path}.{name}.npz", dur=dur, event=event, req=req, grp=grp.astype(np.int32))
        out[name] = {"window": [w0, w1], "censor": censor, "eligible_packages": int(len(elig)), "sampled_packages": int(n),
                     "intervals": int(len(w)), "zero_length_dropped": int(zero.sum()),
                     "required_intervals": int(req.sum()), "events": int(event.sum())}
    return out


def cohorts(c, years, dates_f6):
    """R1.H counts by whole years of age (complete years, date_sub; capped at AGE_MAX). Updated / later release = a release
    at a time other than the first release time."""
    c.execute("CREATE OR REPLACE TEMP TABLE fr1 AS SELECT pid, min(t) fst FROM rel GROUP BY pid")
    H = {"f5": {}, "f6": {}, "followup24": {}}
    for Y in years:
        end = f"TIMESTAMP '{Y}-12-31 23:59:59'"
        r = c.execute(f"""SELECT least({AGE_MAX}, date_sub('year', fr1.fst, {end}))::INT age, count(*) n,
            count(u.pid) upd FROM fr1 LEFT JOIN (SELECT DISTINCT rel.pid FROM rel JOIN fr1 USING (pid)
            WHERE year(rel.t) = {Y} AND rel.t <> fr1.fst) u USING (pid) WHERE fr1.fst <= {end} GROUP BY 1 ORDER BY 1""").fetchall()
        H["f5"][str(Y)] = {str(a): [int(n), int(u)] for a, n, u in r}
    for label, D in dates_f6.items():
        d = f"TIMESTAMP '{D}'"
        r = c.execute(f"""SELECT least({AGE_MAX}, date_sub('year', fr1.fst, {d}))::INT age, count(*) n,
            sum((k.n = 0)::INT) n_none, sum((k.n BETWEEN 1 AND 4)::INT) n14, sum((k.n >= 5)::INT) n5 FROM fr1
            JOIN (SELECT rel.pid, count(*) - 1 n FROM rel WHERE rel.t <= {d} GROUP BY rel.pid) k USING (pid)
            WHERE fr1.fst <= {d} GROUP BY 1 ORDER BY 1""").fetchall()
        # F6 buckets as frozen (CODE[17]: releases - 1 per package, so tied releases count), cut at D: [n, 0, 1-4, 5+]
        H["f6"][label] = {"date": D, "by_age": {str(a): [int(n), int(z), int(b), int(f)] for a, n, z, b, f in r}}
    r = c.execute("""SELECT year(fst) y, count(*) n, sum((nx IS NULL OR nx > fst + INTERVAL 24 MONTH)::INT) none24 FROM
        (SELECT fr1.pid, fr1.fst, min(rel.t) FILTER (WHERE rel.t <> fr1.fst) nx FROM fr1 JOIN rel USING (pid) GROUP BY ALL)
        WHERE year(fst) BETWEEN 2012 AND 2022 GROUP BY 1 ORDER BY 1""").fetchall()
    H["followup24"] = {str(y): [int(n), int(z)] for y, n, z in r}
    return H


def mdp_rows(c, S, mdp_csv, path):
    """R1.A exact attribution: rows per month whose source or target is an MDP, by family (of the source, else of the target).
    Writes <path>.mdp_rows.csv (family, month, rows) for nonzero cells; returns monthly totals."""
    if not os.path.exists(mdp_csv):
        return None
    m = c.execute(f"""SELECT pk.pid, f.family FROM read_csv('{mdp_csv}', header=true, all_varchar=true) f
        JOIN pk ON pk.package = f.package""").df()
    M = len(S.dates)
    fams = sorted(m["family"].unique().tolist())
    fam = np.full(S.npk, -1, dtype=np.int64)
    fam[m["pid"].to_numpy()] = np.searchsorted(fams, m["family"].to_numpy())
    fs, fd = fam[S.src], fam[S.dst]
    k = (fs >= 0) | (fd >= 0)
    f = np.where(fs[k] >= 0, fs[k], fd[k])
    diff = np.zeros((max(1, len(fams)), M + 1), dtype=np.int64)
    np.add.at(diff, (f, S.lo[k].astype(np.int64)), S.mult[k])
    np.add.at(diff, (f, S.hi[k].astype(np.int64) + 1), -S.mult[k].astype(np.int64))
    rows = np.cumsum(diff, axis=1)[:, :M]
    labels = [d.strftime("%Y-%m") for d in S.dates]
    with open(f"{path}.mdp_rows.csv", "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(["family", "month", "rows"])
        for i, name in enumerate(fams):
            for j in np.flatnonzero(rows[i]):
                wr.writerow([name, labels[j], int(rows[i, j])])
    return {"mdp_packages": int(len(m)), "families": len(fams),
            "rows_by_month": {labels[j]: int(rows[:, j].sum()) for j in range(M)}}


def burst_package_shares(S):
    """R1.A: for each burst month (E(m-1) > 0, E(m)/E(m-1) > 1.15), share of the increase I(m) added by the largest and the
    ten largest source packages (rows of the snapshot at m minus at m-1, any package)."""
    M = len(S.dates)
    tot = np.zeros(M + 1, dtype=np.int64)
    np.add.at(tot, S.lo.astype(np.int64), S.mult)
    np.add.at(tot, S.hi.astype(np.int64) + 1, -S.mult.astype(np.int64))
    E = np.cumsum(tot)[:M]
    res = {}
    for m in range(1, M):
        if E[m - 1] > 0 and E[m] / E[m - 1] > JUMP:
            a = (S.lo <= m) & (S.hi >= m)
            b = (S.lo <= m - 1) & (S.hi >= m - 1)
            add = np.zeros(S.npk, dtype=np.int64)
            np.add.at(add, S.src[a], S.mult[a])
            np.add.at(add, S.src[b], -S.mult[b].astype(np.int64))
            top = np.sort(add)[::-1]
            inc = int(E[m] - E[m - 1])
            res[S.dates[m].strftime("%Y-%m")] = {"increase": inc, "top1_share": float(top[0] / inc),
                                                 "top10_share": float(top[:10].sum() / inc), "top1_rows": int(top[0])}
    return res


def _names(c, pids):
    """pid -> package name for the given pids."""
    if len(pids) == 0:
        return {}
    c.register("r1pn", pd.DataFrame({"pid": np.asarray(pids, dtype=np.int64)}))
    r = dict(c.execute("SELECT pk.pid, pk.package FROM r1pn JOIN pk USING (pid)").fetchall())
    c.unregister("r1pn")
    return {int(k): v for k, v in r.items()}


def resolved_frame(c, S, path, names=None):
    """R1.B: declared side of the resolved comparison at the last snapshot (vertex order = pid order = name order).
    s2xe (names None): draw SAMPLE_N dependent packages and record the release the snapshot uses, declared tr-out (n_dec),
    out-eccentricity (d_dec) and the declared-closure names. s2xo (names = the s2xe sample): the same names measured on the
    no-optional graph (a name absent from that graph gets n_dec 0, d_dec 0, empty closure, "in_graph": false).
    Writes <path>.sample.json; the deps.dev side is r1_depsdev.py, recall/precision/medians are computed in results_r1.py."""
    m = len(S.dates) - 1
    g, _ = S.graph(m)
    n_in, n_out = L.degrees(g)
    pid = np.asarray(g.vs["pid"], dtype=np.int64)
    day = S.dates[m].strftime("%Y-%m-%d")
    cand = np.flatnonzero(n_out > 0)
    if names is None:
        vs = np.sort(np.random.default_rng(SEED).choice(cand, size=min(SAMPLE_N, len(cand)), replace=False)).tolist()
        want = None
    else:
        nm = c.execute("SELECT package, pid FROM pk").df()
        byname = dict(zip(nm["package"], nm["pid"].astype(np.int64)))
        vof = {int(p): i for i, p in enumerate(pid)}
        want = [(n, vof.get(int(byname[n])) if n in byname else None) for n in names]
        vs = [v for _, v in want if v is not None]
    hood = g.neighborhood(vertices=vs, order=g.vcount(), mode="out") if vs else []
    ecc = g.eccentricity(vertices=vs, mode="out") if vs else []
    clos = [[int(pid[u]) for u in h if u != v] for v, h in zip(vs, hood)]
    nmap = _names(c, np.unique(np.concatenate([pid[vs]] + [np.asarray(x, dtype=np.int64) for x in clos])) if vs else [])
    c.register("r1pids", pd.DataFrame({"pid": pid[vs].astype(np.int64)}))
    rows = c.execute(f"""SELECT pk.pid, arg_max(rel.version, (rel.t, rel.rid)) FROM r1pids JOIN pk USING (pid)
        JOIN rel USING (pid) WHERE rel.t <= TIMESTAMP '{day}' GROUP BY ALL""").fetchall()
    c.unregister("r1pids")
    ver = {int(p): v for p, v in rows}
    rec = {v: {"name": nmap[int(pid[v])], "version": ver.get(int(pid[v])), "n_dec": len(cl), "d_dec": int(e),
               "closure": sorted(nmap[p] for p in cl), "in_graph": True}
           for v, cl, e in zip(vs, clos, ecc)}
    if want is None:
        out = [rec[v] for v in vs]
    else:
        out = [rec[v] if v is not None else {"name": n, "version": None, "n_dec": 0, "d_dec": 0, "closure": [],
                                             "in_graph": False} for n, v in want]
    json.dump({"snapshot": day, "n_dependent": int(len(cand)), "sample": out}, open(f"{path}.sample.json", "w"), indent=0)
    return {"snapshot": day, "n": len(out), "n_dependent": int(len(cand)),
            "not_in_graph": int(sum(1 for r in out if not r["in_graph"]))}


def before_close(c, S, config, eco, years, out_dir, cutoff_r1, s0_to):
    """Everything of R1 that needs the DuckDB tables; returns the dict stored under out['r1']."""
    path = f"{out_dir}/{eco}"
    R = {"cutoff_r1": cutoff_r1}
    R["f14"] = f14_intervals(c, S, {"pre": ("2012-01-01", "2017-01-01", "2017-01-01", False),
                                    "post": ("2017-01-01", cutoff_r1, cutoff_r1, True)}, path)
    R["cohorts"] = cohorts(c, sorted(set(years) | {2016, 2024}), {"s0_to": s0_to, "cutoff_r1": cutoff_r1})
    if config == "s2xe":
        base = os.path.dirname(out_dir)
        R["mdp_rows"] = mdp_rows(c, S, f"{base}/r1/mdp_{eco}.csv", path)
        R["burst_package_shares"] = burst_package_shares(S)
    if eco in ("npm", "cargo") and config == "s2xe":
        R["resolved_frame"] = resolved_frame(c, S, path)
    if eco in ("npm", "cargo") and config == "s2xo":
        src = f"{os.path.dirname(out_dir)}/s2xe/{eco}.sample.json"  # run s2xe before s2xo
        if os.path.exists(src):
            R["resolved_frame"] = resolved_frame(c, S, path, [r["name"] for r in json.load(open(src))["sample"]])
        else:
            R["resolved_frame"] = {"missing": src}
    return R
