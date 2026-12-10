"""Field-local evaluator for the E2 tie search (PLAN R2.E, "E2 Tie explanation"; helper B, fifth R2 chat).

r2_repro.analyze_evaluator re-runs analyze.run('s0', eco) for every candidate ordering (hours per evaluation on npm,
Packagist, RubyGems; 10,000 orderings x 75 fields is infeasible).  FieldLocal gives the SAME value without the full run:

  * the S0 tables are loaded once through p18lib.Source/Snapshots (default ordering = the frozen one);
  * for every involved tied (package, timestamp) group it precomputes the alternative dependency rows of each tied release
    and the months in which the group's latest release is the package's latest (the group's validity range);
  * an ordering is applied as deltas only: a group whose chosen latest differs from the frozen one AND has other dependency
    rows changes the graph of its months by those rows; groups without such a difference cannot move any field and are
    skipped ("effective" groups);
  * per affected month the graph measures are recomputed from degree arrays updated by the delta (degree measures: connected,
    required, dependent, toplevel, gini_in, x_index_in, describe out/in) and, for transitive measures (tr_ratio, impact5,
    describe tr_out/tr_in), from the baseline reachability sizes recomputed only for the vertices whose reachability set can
    change (ancestors of the changed packages for tr_out; descendants of the heads of removed/added rows for tr_in);
  * the field is then derived from the month values as summarize.py does (same helpers); the activity field sn_dependencies
    from the latest release of each package at the end of the data.

Semantics are those of the PLAN (one ordering per tied group for the whole field, a chosen latest persists until superseded).
Fields this evaluator does not support (toplevel depth, other activity fields) raise Unsupported; the caller then uses the
full path.  tests/test_r2_tiefast.py checks the evaluator against the full path on synthetic S0 data with random orderings.
"""
import collections
import os
import time

import numpy as np
import pandas as pd

import p18lib as L
import r2_repro as R

D0 = pd.Timestamp("2012-01-01")
SERIES_TR = ("tr_ratio", "tr_out_median", "impact5")
SERIES_DEG = ("ecount", "gini_in", "connected", "required", "dependent", "toplevel", "x_index_in")
FORMS = ("lin-lin", "lin-log", "log-lin", "log-log")


class Unsupported(Exception):
    pass


def _dd(t):
    return (t.year - D0.year) * 12 + (t.month - D0.month)


def _aligned(t):
    return t == t.normalize() and t.day == 1


def x_index_np(values):
    """L.x_index on an array, vectorised (same value: the first sorted-descending d with rank >= d)."""
    a = np.sort(np.asarray(values))[::-1]
    if not len(a):
        return 0
    hit = np.flatnonzero(np.arange(1, len(a) + 1) >= a)
    return int(a[hit[0]]) if len(hit) else 0


def _describe(a):
    s = pd.Series(np.asarray(a, dtype=float)).describe()
    return {k: (None if pd.isna(v) else float(v)) for k, v in s.items()}


def _reach(src, dst, n, seeds, forward):
    """Boolean mask of the vertices reachable from `seeds` (incl. the seeds) following edges forward or backward."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import breadth_first_order
    a, b = (src, dst) if forward else (dst, src)
    seeds = np.asarray(sorted(set(int(x) for x in seeds)), dtype=np.int64)
    rows = np.concatenate([a.astype(np.int64), np.full(len(seeds), n, dtype=np.int64)])
    cols = np.concatenate([b.astype(np.int64), seeds])
    csr = sp.csr_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)), shape=(n + 1, n + 1))
    order = breadth_first_order(csr, n, directed=True, return_predecessors=False)
    m = np.zeros(n + 1, dtype=bool)
    m[order] = True
    return m[:n]


class FieldLocal:
    def __init__(self, pq_dir, eco, cache_max=500_000, cache_bytes=None):
        import duckdb
        self.eco = eco
        con = duckdb.connect()
        con.execute(f"SET preserve_insertion_order=false; SET memory_limit='{os.environ.get('P18_MEM', '8GB')}'")
        c = L.Source("s0", pq_dir, con=con).load(eco)
        self.dates = L.month_starts("2012-01-01", "2017-01-01")
        self.M = len(self.dates)
        self.S = L.Snapshots(c, self.dates)
        self.npk = self.S.npk
        self._tied_from_db(c)       # only the tied (package, t) groups are materialised (a Python dict over every release of
        d = c.execute("SELECT rid, dst, count(*)::INTEGER m FROM dep GROUP BY rid, dst ORDER BY rid").fetchnumpy()   # npm is not)
        self._drid, self._ddst, self._dmult = d["rid"], d["dst"].astype(np.int64), d["m"].astype(np.int64)
        self.sn0 = int(c.execute("""SELECT count(*) FROM dep JOIN (SELECT pid, arg_max(rid, (t, rid)) r FROM rel GROUP BY pid) l
            ON l.r = dep.rid""").fetchone()[0])
        self._build_groups()
        self._base, self._gcache = collections.OrderedDict(), collections.OrderedDict()
        self._base_bytes = 0
        self._cache_max = cache_max
        if cache_bytes is None:                  # bound of the per-month base arrays (LRU), env R2_E2_CACHE_GB, default 3 GiB
            cache_bytes = float(os.environ.get("R2_E2_CACHE_GB", "3")) * 2 ** 30
        self._cache_bytes = int(cache_bytes)
        c.close()

    def _tied_from_db(self, c):
        """Tied (package, t) groups, their next release time, and the rows of their releases, straight from DuckDB."""
        self.to_date = pd.Timestamp(c.execute("SELECT max(t) FROM rel").fetchone()[0])
        y = "(SELECT pid, t FROM rel GROUP BY pid, t HAVING count(DISTINCT version) > 1)"
        self._tied = c.execute(f"""SELECT pk.package, x.pid, x.t, x.tn FROM (SELECT pid, t, lead(t) OVER (PARTITION BY pid ORDER BY t) tn
            FROM (SELECT DISTINCT pid, t FROM rel)) x JOIN {y} y ON x.pid = y.pid AND x.t = y.t JOIN pk ON pk.pid = x.pid""").df()
        self._trows = c.execute(f"""SELECT pk.package, rel.pid, rel.version, rel.t, rel.rid FROM rel JOIN {y} y ON rel.pid = y.pid
            AND rel.t = y.t JOIN pk ON pk.pid = rel.pid""").df()

    # ------------------------------------------------------------------------------------------ groups
    def edges_of(self, rid):
        i, j = np.searchsorted(self._drid, rid, side="left"), np.searchsorted(self._drid, rid, side="right")
        return self._ddst[i:j], self._dmult[i:j]

    def _build_groups(self):
        rel = self._trows
        tied = self._tied
        rep = {k: int(v) for k, v in rel.groupby(["package", "version", "t"]).rid.max().items()}
        vers = collections.defaultdict(set)
        for (p_, v_, t_) in rep:
            vers[(p_, t_)].add(v_)
        vers = {k: tuple(sorted(v)) for k, v in vers.items()}
        self.pid_of = dict(zip(rel["package"], rel["pid"]))                     # tied packages only
        tn = tied[["package", "t", "tn"]]
        self.months_groups = R.involved_groups(tn, vers, self.dates)             # involved at a month start of the window
        self.sn_groups = R.involved_groups(tn, vers, [self.to_date])             # involved at the end of the data (sn_dependencies)
        tnx = {(p, t): n for p, t, n in zip(tied.package, tied.t, tied.tn)}
        self.info = {}                                                          # (package, t) -> dict
        for key in set(self.months_groups) | set(self.sn_groups):
            p, t = key
            vs = vers[key]
            n = tnx[key]
            mlo = max(0, _dd(t) + (0 if _aligned(t) else 1))
            mhi = self.M - 1 if pd.isna(n) else min(self.M - 1, _dd(n) - (1 if _aligned(n) else 0))
            reps = {v: rep[(p, v, t)] for v in vs}
            default = vs[-1]
            od, om = self.edges_of(reps[default])
            eff = any(not self._same(self.edges_of(reps[v]), (od, om)) for v in vs[:-1])
            self.info[key] = {"pid": int(self.pid_of[p]), "mlo": mlo, "mhi": mhi, "reps": reps, "default": default,
                              "effective": eff}
        for key, v in self.info.items():
            v["in_months"] = key in self.months_groups and v["mlo"] <= v["mhi"]
        self._tied = self._trows = None                                         # not needed after this

    @staticmethod
    def _same(a, b):
        return len(a[0]) == len(b[0]) and np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])

    def groups_for(self, key):
        """Involved tied groups of a field: those at the month starts of the window, or at the end of the data."""
        return self.sn_groups if self.spec(key)["kind"] == "sn" else self.months_groups

    def effective_groups_for(self, key):
        """The involved groups of a field whose alternatives change the graph. The search ranges over these only; a group that
        is left out keeps the frozen (version-ascending) order, which is also what a replay through the original path gives."""
        return {k: v for k, v in self.groups_for(key).items() if self.info[k]["effective"]}

    def n_effective(self, key):
        return sum(1 for k in self.groups_for(key) if self.info[k]["effective"])

    # ------------------------------------------------------------------------------------------ field specs
    def spec(self, key):
        part = key.split(".")[0]
        mk = ".".join(x for x in key.split(".")[1:] if x != self.eco)
        if part == "activity":
            if mk == "table.sn_dependencies":
                return {"kind": "sn"}
            raise Unsupported(key)
        if part != "graphs":
            raise Unsupported(key)
        p = mk.split(".")
        if p[0] == "describe" and len(p) == 3:
            return {"kind": "describe", "grp": p[1], "stat": p[2], "tr": p[1].startswith("tr_")}
        if len(p) == 2 and p[1] in ("min", "max", "last") and p[0] in SERIES_DEG + SERIES_TR:
            return {"kind": "mml", "name": p[0], "stat": p[1], "tr": p[0] in SERIES_TR}
        if len(p) == 2 and p[0].endswith("_r2") and p[1] in FORMS and p[0][:-3] in SERIES_DEG + SERIES_TR:
            return {"kind": "r2", "name": p[0][:-3], "form": p[1], "tr": p[0][:-3] in SERIES_TR}
        if len(p) == 1 and p[0].endswith("_slope") and p[0][:-6] in SERIES_DEG + SERIES_TR:
            return {"kind": "slope", "name": p[0][:-6], "tr": p[0][:-6] in SERIES_TR}
        raise Unsupported(key)

    # ------------------------------------------------------------------------------------------ baseline per month
    def _edges(self, m):
        S = self.S
        sel = (S.lo <= m) & (S.hi >= m)
        return S.src[sel].astype(np.int64), S.dst[sel].astype(np.int64), S.mult[sel].astype(np.int64)

    def base(self, m):
        b = self._base.get(m)
        if b is None:
            s, d, mu = self._edges(m)
            din = np.bincount(d, minlength=self.npk).astype(np.int64)
            dout = np.bincount(s, minlength=self.npk).astype(np.int64)
            sl = np.bincount(s[s == d], minlength=self.npk).astype(np.int64)
            V = int((self.S.first_m <= m).sum())
            b = {"din": din, "dout": dout, "sl": sl, "V": V, "ec": int(mu.sum()), "tr": None}
            self._base[m] = b
            self._base_bytes += self._nbytes(b)
            self._evict(keep=m)
        else:
            self._base.move_to_end(m)
        return b

    @staticmethod
    def _nbytes(b):
        return b["din"].nbytes + b["dout"].nbytes + b["sl"].nbytes + (sum(a.nbytes for a in b["tr"]) if b["tr"] is not None else 0)

    def _evict(self, keep=None):
        """Least recently used month arrays go first while the cache is over its byte bound (the newest entry is kept)."""
        while self._base_bytes > self._cache_bytes and len(self._base) > 1:
            k = next(iter(self._base))
            if k == keep:
                self._base.move_to_end(k)
                continue
            self._base_bytes -= self._nbytes(self._base.pop(k))

    def cache_state(self):
        return {"months": len(self._base), "bytes": self._base_bytes, "bound": self._cache_bytes}

    def _tr0(self, m):
        b = self.base(m)
        if b["tr"] is None:
            import igraph
            s, d, _ = self._edges(m)
            g = igraph.Graph(n=self.npk, edges=np.column_stack([s, d]), directed=True)
            n_in, n_out = b["din"] - b["sl"], b["dout"] - b["sl"]
            b["tr"] = L.transitive(g, n_in, n_out)
            self._base_bytes += sum(a.nbytes for a in b["tr"])
            self._evict(keep=m)
        return b["tr"]

    # ------------------------------------------------------------------------------------------ one month
    def _delta(self, m, ch):
        """Removed and added (src, dst, mult) rows of the changed groups at month m (rows to targets existing at m)."""
        ex = self.S.first_m <= m
        rs, rd, rm, as_, ad, am = [], [], [], [], [], []
        pids = []
        for gkey, rid_new in ch:
            inf = self.info[gkey]
            od, om = self.edges_of(inf["reps"][inf["default"]])
            nd, nm = self.edges_of(rid_new)
            k = ex[od]
            rs.append(np.full(int(k.sum()), inf["pid"])); rd.append(od[k]); rm.append(om[k])
            k = ex[nd]
            as_.append(np.full(int(k.sum()), inf["pid"])); ad.append(nd[k]); am.append(nm[k])
            pids.append(inf["pid"])
        cat = lambda x: np.concatenate(x).astype(np.int64) if x else np.zeros(0, dtype=np.int64)
        return cat(rs), cat(rd), cat(rm), cat(as_), cat(ad), cat(am), pids

    def month_G(self, m, ch, tr, detail):
        """G of month m (the keys graph_month would give) for the ordering's changes ch = ((group key, new rid), ...)."""
        ck = (m, ch, tr, detail)
        G = self._gcache.get(ck)
        if G is not None:
            self._gcache.move_to_end(ck)
            return G
        b = self.base(m)
        din, dout, sl, ec = b["din"], b["dout"], b["sl"], b["ec"]
        if ch:
            rs, rd, rm, as_, ad, am, pids = self._delta(m, ch)
            din, dout, sl = din.copy(), dout.copy(), sl.copy()
            np.subtract.at(dout, rs, 1); np.subtract.at(din, rd, 1); np.subtract.at(sl, rs[rs == rd], 1)
            np.add.at(dout, as_, 1); np.add.at(din, ad, 1); np.add.at(sl, as_[as_ == ad], 1)
            ec = ec - int(rm.sum()) + int(am.sum())
        trin = trout = None
        if tr:
            tin0, tout0 = self._tr0(m)
            if ch:
                trin, trout = self._tr_changed(m, tin0, tout0, din - sl, dout - sl, rs, rd, as_, ad, pids)
            else:
                trin, trout = tin0, tout0
        G = self._G(din, dout, sl, b["V"], ec, trin, trout, detail)
        self._gcache[ck] = G
        if len(self._gcache) > self._cache_max:
            self._gcache.popitem(last=False)
        return G

    def _tr_changed(self, m, tin0, tout0, n_in, n_out, rs, rd, as_, ad, pids):
        import igraph
        s0, d0, _ = self._edges(m)
        keep = ~np.isin(s0, np.asarray(pids))
        s1, d1 = np.concatenate([s0[keep], as_]), np.concatenate([d0[keep], ad])
        g1 = igraph.Graph(n=self.npk, edges=np.column_stack([s1, d1]), directed=True)
        n = self.npk
        anc = _reach(s0, d0, n, pids, forward=False)                    # reach a changed package in the baseline graph
        out = tout0.copy()
        aff = np.flatnonzero(anc)
        out[aff] = 0
        vo = aff[n_out[aff] > 0]
        if len(vo):
            out[vo] = np.asarray(g1.neighborhood_size(vertices=vo.tolist(), order=n, mode="out")) - 1
        mask = np.zeros(n, dtype=bool)
        if len(rd):
            mask |= _reach(s0, d0, n, rd, forward=True)                 # descendants of removed heads (baseline graph)
        if len(ad):
            mask |= _reach(s1, d1, n, ad, forward=True)                 # descendants of added heads (new graph)
        inn = tin0.copy()
        aff = np.flatnonzero(mask)
        inn[aff] = 0
        vi = aff[n_in[aff] > 0]
        if len(vi):
            inn[vi] = np.asarray(g1.neighborhood_size(vertices=vi.tolist(), order=n, mode="in")) - 1
        return inn, out

    @staticmethod
    def _G(din, dout, sl, V, ec, tr_in, tr_out, detail):
        """The keys of analyze.graph_month from degree arrays (same formulas)."""
        G = {"vcount": V, "ecount": ec}
        if V == 0:
            return G
        n_in, n_out = din - sl, dout - sl
        G["connected"] = float(((din + dout) > 0).sum() / V)
        G["required"] = float((din > 0).sum() / V)
        G["dependent"] = float((dout > 0).sum() / V)
        G["toplevel"] = float(((n_in == 0) & (n_out > 0)).sum() / V)
        req_in = n_in[n_in > 0]
        if len(req_in):
            G["gini_in"] = float(L.gini(req_in) / (1 - 1 / len(req_in)))
        G["x_index_in"] = int(x_index_np(n_in))
        if tr_in is not None:
            G["tr_ratio"] = float(tr_out[tr_out > 0].sum() / ec) if ec else None
            G["tr_out_median"] = float(np.median(tr_out[n_out > 0])) if (n_out > 0).any() else None
            G["impact5"] = int((tr_in >= V * 5 / 100).sum())
        if detail:
            dep, req = n_out > 0, n_in > 0
            G["describe"] = {"out": _describe(n_out[dep]), "in": _describe(n_in[req])}
            if tr_in is not None:
                G["describe"]["tr_out"] = _describe(tr_out[dep])
                G["describe"]["tr_in"] = _describe(tr_in[req])
        return G

    # ------------------------------------------------------------------------------------------ orderings and fields
    def changes(self, ordering, groups):
        """{month: ((group key, new rid), ...)} and {group key: new rid} of the effective groups the ordering changes."""
        per_month, per_group = collections.defaultdict(list), {}
        for gk in groups:
            inf = self.info[gk]
            o = ordering.get(gk)
            if o is None or o[-1] == inf["default"]:
                continue
            rid = inf["reps"][o[-1]]
            per_group[gk] = rid
            if inf["in_months"]:
                for m in range(inf["mlo"], inf["mhi"] + 1):
                    per_month[m].append((gk, rid))
        return {m: tuple(sorted(v, key=lambda x: (x[0][0], str(x[0][1])))) for m, v in per_month.items()}, per_group

    def evaluator(self, key):
        """evaluate(ordering) -> value of the field `key`, as r2_repro.analyze_evaluator would give it."""
        sp = self.spec(key)
        groups = [g for g in self.groups_for(key) if self.info[g]["effective"]]    # the others cannot move any field
        import summarize as SM

        def evaluate(ordering):
            per_month, per_group = self.changes(ordering, groups)
            if sp["kind"] == "sn":
                v = self.sn0
                for gk, rid in per_group.items():
                    inf = self.info[gk]
                    v += int(self.edges_of(rid)[1].sum()) - int(self.edges_of(inf["reps"][inf["default"]])[1].sum())
                return v
            last = self.M - 1
            if sp["kind"] == "describe":
                return self.month_G(last, per_month.get(last, ()), sp["tr"], True)["describe"][sp["grp"]][sp["stat"]]
            months = {}
            for m in range(self.M):
                G = self.month_G(m, per_month.get(m, ()), sp["tr"], False)
                months[self.dates[m].strftime("%Y-%m")] = G
            out = {"months": months}
            s = SM.series(out, sp["name"], "2012-01", "2017-01")
            if sp["kind"] == "mml":
                return SM.mml(s)[sp["stat"]]
            r = SM.r2(s)
            if r is None:
                return None
            return r[0][sp["form"]] if sp["kind"] == "r2" else r[1]
        return evaluate
