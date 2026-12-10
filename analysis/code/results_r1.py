"""Amendment R1 results (PLAN.md, section "Amendment R1", tag plan-R1-2026-12-10): reads analyze.py / r1_*.py outputs and
writes results/r1.json. Everything here is post hoc ("added after review"); no frozen number is changed.

usage: python results_r1.py <out dir> <results/r1.json> [--quick]      (--quick: 99 bootstrap replicates instead of 999)
Reads orig_targets.json (and results/results.json next to the output for the frozen-verdict check) from this directory.
Parallel parts (changepoint bootstraps, F14) use P18_PROCS processes.
"""
import hashlib, json, math, os, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd
import p18lib as L
import r1_stats as RS
from summarize import summarize, flat, series

E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
HERE = os.path.dirname(os.path.abspath(__file__))
TIE, MARGIN, CNT_REL = 0.01, 0.05, 0.10
PRE = ("2012-01", "2017-01")
BREAKS = ["2017-01", "2019-01", "2021-01"]
FROZEN_CE = "2025-06-30"
LAST = "2025-06"
GROWTH_F = ("F1", "F2", "F3", "F12", "F13")
R2KEY = {"F1": ("activity", "cum_packages_r2"), "F2": ("graphs", "ecount_r2"), "F3": ("activity", "monthly_updates_r2"),
         "F12": ("graphs", "impact5_r2"), "F13": ("graphs", "x_index_in_r2")}
MAIN = (0.05, 0.20, 0.5)                                          # m_a, m_r, level threshold
GRID_MA = [round(0.01 * i, 2) for i in range(1, 16)]
GRID_MR = [round(0.05 * i, 2) for i in range(1, 11)]
GRID_THR = (0.4, 0.5, 0.6)
AGE_MAIN = [("[0,1)", 0, 1), ("[1,2)", 1, 2), ("[2,3)", 2, 3), ("[3,5)", 3, 5), ("[5,8)", 5, 8), ("[8,inf)", 8, 10 ** 6)]
AGE_SENS = [("[0,1)", 0, 1), ("[1,3)", 1, 3), ("[3,inf)", 3, 10 ** 6)]
OUT = None


# ---------------------------------------------------------------- helpers
def load(cfg, eco):
    p = f"{OUT}/{cfg}/{eco}.json"
    return json.load(open(p)) if os.path.exists(p) else None


def jload(p):
    return json.load(open(p)) if os.path.exists(p) else None


def mlabel(ts):
    return pd.Timestamp(ts).strftime("%Y-%m")


def monthly_dict(d):
    return pd.Series({pd.Timestamp(k + "-01"): float(v) for k, v in d.items()}, dtype=float).sort_index()


def quarterly(s):
    return s[s.index.month.isin((1, 4, 7, 10))]


def cut(s, w0, w1):
    return s[(s.index >= pd.Timestamp(w0 + "-01")) & (s.index <= pd.Timestamp(w1 + "-01"))].dropna()


def first_pos(s):
    """The series from its first positive value on (empty if none)."""
    p = np.flatnonzero(s.values > 0)
    return s.iloc[p[0]:] if len(p) else s.iloc[:0]


def years_from(idx, w0):
    t0 = pd.Timestamp(w0 + "-01")
    return np.asarray([(d.year - t0.year) + (d.month - t0.month) / 12.0 for d in idx], float)


def ols_slope(y, t):
    return float(np.polyfit(t, y, 1)[0]) if len(y) >= 2 and np.ptp(t) > 0 else None


def best_form(r2tab):
    if not r2tab:
        return None
    d = r2tab["lin-lin"] - r2tab["lin-log"]
    if d != d:
        return None
    return "tie" if abs(d) < TIE else ("lin" if d > 0 else "exp")


def clean(o):
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if math.isnan(o) or math.isinf(o) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def qstats(v):
    v = [x for x in v if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not v:
        return {"n": 0}
    q = np.percentile(v, [0, 25, 50, 75, 100])
    return {"n": len(v), "min": q[0], "q1": q[1], "median": q[2], "q3": q[3], "max": q[4]}


# ------------------------------------------- parameterised copy of results.py core() (frozen rules, frozen margin)
def window_fit(s, w):
    s = s[(s.index >= pd.Timestamp(w[0] + "-01")) & (s.index <= pd.Timestamp(w[1] + "-01") + pd.offsets.MonthEnd(0))]
    s = s.dropna()
    if len(s) < 6 or (s <= 0).all():
        return None
    raw = L.evolution_linlog_regressions(s.to_frame("v").astype(float), return_raw=True)
    r2 = {f: float(raw.loc[f, "v"].rsquared) for f in ("lin-lin", "lin-log")}
    return {"r2": r2, "form": best_form(r2), "slope": float(raw.loc["lin-lin", "v"].params.iloc[0]), "n": len(s)}


def forecast(s, post_end=LAST, trim=False, horizons=(12, 36, 60)):
    """Frozen forecast check; trim=True: the pre window starts at the series' first positive month (R1.F)."""
    pre = s[(s.index >= pd.Timestamp("2012-01-01")) & (s.index < pd.Timestamp("2017-01-01"))].dropna()
    post = s[(s.index >= pd.Timestamp("2017-01-01")) &
             (s.index <= pd.Timestamp(post_end + "-01") + pd.offsets.MonthEnd(0))].dropna()
    if trim:
        pre = first_pos(pre)
    if len(pre) < 13 or len(post) < 2 or (pre <= 0).any():
        return None
    t0 = pre.index.min()
    x = lambda idx: (1 + (pd.Series(idx) - t0).dt.days).values.astype(float)
    xp, xq = x(pre.index), x(post.index)
    bl = np.polyfit(xp, pre.values, 1)
    be = np.polyfit(xp, np.log10(np.maximum(pre.values, 1e-4)), 1)
    ref = pre[pre.index <= pre.index[-1] - pd.DateOffset(months=12)]
    if not len(ref):
        return None
    gap = (pre.index[-1].year - ref.index[-1].year) * 12 + pre.index[-1].month - ref.index[-1].month
    last, drift = pre.iloc[-1], (pre.iloc[-1] - ref.iloc[-1]) / gap
    months = ((post.index.year - pre.index[-1].year) * 12 + post.index.month - pre.index[-1].month).values
    pred = {"lin": np.polyval(bl, xq), "exp": 10 ** np.polyval(be, xq), "naive": last + drift * months}
    out = {}
    ok = post.values != 0
    for h in list(horizons) + ["full"]:
        m = ok & (months <= (h if h != "full" else 10 ** 6))
        if m.sum() == 0:
            continue
        out[str(h)] = {k: float(np.mean(np.abs(v[m] - post.values[m]) / np.abs(post.values[m]))) for k, v in pred.items()}
    return out


def verdict_form(pre, post, need_pos=False):
    if not pre or not post:
        return "unassessable"
    if pre["form"] is None or post["form"] is None:
        return "unassessable"
    if pre["form"] == "tie" or post["form"] == "tie":
        return "indeterminate"
    ok = pre["form"] == post["form"] and (not need_pos or post["slope"] > 0)
    return "persists" if ok else "does not persist"


def within(a, b, margin=MARGIN):
    return None if a is None or b is None else ("persists" if abs(b - a) <= margin else "does not persist")


def d3(m):
    return None if not m.get("toplevel_depth_share") else sum(v for k, v in m["toplevel_depth_share"].items()
                                                              if k in ("3", "4", "5", "6+"))


def frozen_defs():
    """The frozen results.py definitions (imports, functions, upper-case constants), loaded verbatim from its source without
    running its script part; used to check core_p() against the frozen core() on every input it is applied to."""
    import ast
    ns = {"__name__": "results_frozen"}
    up = lambda t: (isinstance(t, ast.Name) and t.id.isupper() and t.id != "R") or (
        isinstance(t, ast.Tuple) and all(up(z) for z in t.elts))
    for n in ast.parse(open(os.path.join(HERE, "results.py"), encoding="utf-8").read()).body:
        txt = ast.unparse(n)
        if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef)) or (
                isinstance(n, ast.Assign) and all(up(t) for t in n.targets) and "sys.argv" not in txt
                and "open(" not in txt):
            try:
                exec(compile(ast.Module(body=[n], type_ignores=[]), "results.py", "exec"), ns)
            except NameError:  # an assignment from the script part (e.g. MARGIN = _main, a reset to the same value)
                if not isinstance(n, ast.Assign):
                    raise
    return ns


def core_p(x, w, post_end=LAST, y_post="2024", post_snap=LAST, quarterly_tr=False):
    """results.py core() with the post window end, the post year and the post snapshot as parameters (frozen values:
    2025-06, 2024, 2025-06). quarterly_tr: F10 and F12 series on the quarterly grid (R1.F)."""
    act, ms = x["activity"], x["months"]
    POST = ("2017-01", post_end)
    S = lambda k: series(x, k, "2012-01", post_end)
    Sq = (lambda k: quarterly(S(k))) if quarterly_tr else S
    sers = {"F1": monthly_dict(act["packages_at_month"]), "F2": S("ecount"),
            "F3": monthly_dict(act.get("monthly_updates", {})), "F12": Sq("impact5"), "F13": S("x_index_in")}
    r = {}
    for F, need in (("F1", False), ("F2", True), ("F3", True), ("F12", True), ("F13", True)):
        pre, post = window_fit(sers[F], PRE), window_fit(sers[F], POST)
        r[F] = {"pre": pre, "post": post, "verdict": verdict_form(pre, post, need),
                "forecast": forecast(sers[F], post_end),
                "breaks": {b: verdict_form(pre, window_fit(sers[F], (b, POST[1])), need) for b in BREAKS}}
    y16, y24 = act["years"].get("2016", {}), act["years"].get(y_post, {})
    r["F4"] = {"2016": y16.get("lorenz80_updated"), "2024": y24.get("lorenz80_updated")}
    r["F4"]["verdict"] = within(r["F4"]["2016"], r["F4"]["2024"])
    r["F5"] = {"2016": y16.get("share_updated"), "2024": y24.get("share_updated")}
    r["F5"]["verdict"] = within(r["F5"]["2016"], r["F5"]["2024"])
    if w:
        a0, a1 = w["activity"]["updates_per_package_share"], act["updates_per_package_share"]
        r["F6"] = {"window": a0, "cutoff": a1,
                   "verdict": "persists" if all(abs(a1[k] - a0[k]) <= MARGIN for k in a0) else "does not persist"}
    m0, m1 = ms["2017-01"], ms[post_snap]
    r["F7"] = {"2017": m0.get("lorenz80_in"), "2025": m1.get("lorenz80_in")}
    r["F7"]["verdict"] = within(r["F7"]["2017"], r["F7"]["2025"])
    gpre, gpost = window_fit(S("gini_in"), PRE), window_fit(S("gini_in"), POST)
    r["F8"] = {"2017": m0.get("gini_in"), "2025": m1.get("gini_in"), "pre_slope": gpre and gpre["slope"],
               "post_slope": gpost and gpost["slope"],
               "breaks": {b: (lambda f: f and f["slope"])(window_fit(S("gini_in"), (b, POST[1]))) for b in BREAKS}}
    same_sign = gpre and gpost and np.sign(gpre["slope"]) == np.sign(gpost["slope"])
    lvl = within(r["F8"]["2017"], r["F8"]["2025"])
    r["F8"]["verdict"] = ("unassessable" if lvl is None or not (gpre and gpost) else
                          "persists" if lvl == "persists" and same_sign else "does not persist")
    r["F9"] = {k: {"2017": m0.get(k), "2025": m1.get(k), "verdict": within(m0.get(k), m1.get(k))}
               for k in ("connected", "required", "dependent", "toplevel")}
    r["F10"] = {}
    for k in ("tr_ratio", "tr_out_median"):
        p, q = window_fit(Sq(k), PRE), window_fit(Sq(k), POST)
        r["F10"][k] = {"2017": m0.get(k), "2025": m1.get(k), "pre_slope": p and p["slope"], "post_slope": q and q["slope"],
                       "verdict": "unassessable" if not q else "persists" if q["slope"] > 0 else "does not persist",
                       "breaks": {b: (lambda f: f and f["slope"])(window_fit(Sq(k), (b, POST[1]))) for b in BREAKS}}
    r["F11"] = {"2017": d3(m0), "2025": d3(m1), "median_2017": m0.get("toplevel_depth_median"),
                "median_2025": m1.get("toplevel_depth_median")}
    r["F11"]["verdict"] = within(r["F11"]["2017"], r["F11"]["2025"])
    sv = act.get("survival_since_2017")
    r["F14"] = {"survival": sv, "verdict": "persists" if sv and sv["logrank_p"] < 0.01 and
                sv["median_months_required"] < sv["median_months_not_required"] else "does not persist"}
    r["impact5_share"] = {"2017": m0["impact5"] / m0["vcount"] if m0.get("vcount") else None,
                          "2025": m1["impact5"] / m1["vcount"] if m1.get("vcount") and m1.get("impact5") is not None
                          else None}
    r["size"] = {"packages_2017": m0["vcount"], "packages_2025": m1["vcount"], "edges_2017": m0["ecount"],
                 "edges_2025": m1["ecount"]}
    return r


def verdicts(r):
    """{component: verdict} of a core()/core_p() result (18 components per ecosystem)."""
    o = {}
    for F, v in r.items():
        if not F.startswith("F"):
            continue
        if isinstance(v, dict) and "verdict" in v:
            o[F] = v.get("verdict_main", v["verdict"])
        elif isinstance(v, dict):
            for k, u in v.items():
                if isinstance(u, dict) and "verdict" in u:
                    o[F + "." + k] = u.get("verdict_main", u["verdict"])
    return o


# ---------------------------------------------------------------- cutoff, gates
def cutoffs():
    c = jload(f"{OUT}/r1/cutoff.json")
    ce = {e: (str(c["cutoff"][e])[:10] if c and e in c["cutoff"] else FROZEN_CE) for e in E}
    flag = c is None
    mce = {e: ce[e][:7] for e in E}
    ps = {e: min(mlabel(pd.Timestamp(ce[e]) + pd.offsets.MonthBegin(1)), LAST) for e in E}
    return ce, mce, ps, flag


def undetermined():
    """R1.C: ecosystems whose tightened screen flags a year 2017-2024 (all cells) and the NuGet date gate."""
    sc = jload(f"{OUT}/r1/screen.json") or {}
    nd = jload(f"{OUT}/r1/nuget_dates.json") or {}
    eco = {}
    fz = ((sc.get("frozen") or {}).get("unassessable")) or {}
    for e in E:
        if not sc:  # no screen artifact: no cell of any ecosystem can be classified without the R1.C gate
            eco[e] = "coverage screen not computed"
            continue
        t = (sc.get("tightened") or {}).get(e) or {}
        if t.get("k") is None:  # R1.C: no k qualifies -> only the frozen screen applies (its years 2017-2024)
            fl = sorted(str(y) for y in fz.get(e, []) if 2017 <= int(y) <= 2024)
            if fl:
                eco[e] = "frozen screen (no tightened k) flags " + ",".join(fl)
            continue
        fl = sorted(y for y, v in (t.get("observed_flags") or {}).items() if v and 2017 <= int(y) <= 2024)
        if fl:
            eco[e] = "tightened screen flags " + ",".join(fl)
    nuget_ok = nd.get("assessable")
    if nd.get("unlisted_rule_fired"):  # the drop is applied in s2xu/s2xus (analyze.py); s2x is frozen and keeps the versions
        nuget_ok = {"s2x": "NuGet unlisted drop fired; not applicable to the frozen s2x data",
                    "gate": nuget_ok}
    return eco, nuget_ok, {"screen_present": bool(sc), "nuget_dates_present": bool(nd)}


# ---------------------------------------------------------------- R1.E cells
def growth_values(s, w0, w1, absolute):
    """slope per year of y (holds test) and the rate (absolute slope, or slope of ln y) of a window. The window starts at
    the later of w0 and the series' first positive month (R1.E/R1.F), so a zero after that month stays in the window and
    makes the ln-rate undefined (and a stable cell missing). None if fewer than 2 observations (OLS undefined); no other
    minimum is imposed (none is in the Amendment)."""
    s = s.dropna()
    fp = first_pos(s)
    if not len(fp):
        return None
    s = cut(s, max(w0, mlabel(fp.index[0])), w1)
    if len(s) < 2:
        return None
    t = years_from(s.index, w0)
    lin = ols_slope(s.values, t)
    pos = bool((s.values > 0).all())
    rate = lin if absolute else (ols_slope(np.log(s.values), t) if pos else None)
    return {"slope": lin, "rate": rate, "n": len(s), "first": mlabel(s.index[0]), "all_pos": pos,
            "start": float(s.iloc[0]), "end": float(s.iloc[-1])}


def growth_cell(F, comp, s, mce, kind, original_form):
    """kind: growth / decline / stable. Exponential original form -> ln-rate unless undefined in a window (then absolute
    for both, stated)."""
    exp = original_form == "exp"
    pre, post = growth_values(s, *PRE, False), growth_values(s, "2017-01", mce, False)
    rate_kind = "ln" if exp else "abs"
    if exp and (not pre or not post or not pre["all_pos"] or not post["all_pos"]):
        rate_kind = "abs (ln undefined)"
    for v in (pre, post):
        if v:
            v["rate"] = v["slope"] if rate_kind != "ln" else v["rate"]
    return {"F": F, "comp": comp, "type": kind, "pre": pre, "post": post, "rate_kind": rate_kind,
            "original_form": original_form}


def level_cell(F, comp, a, b, side):
    return {"F": F, "comp": comp, "type": "level", "side": side, "pre": a, "post": b}


def cells_for(x, w, e, ce, mce, ps, r1cfg, qgrid=True):
    """All R1.E cells of one configuration and ecosystem (values only; classes come from classify()). qgrid: F10 and F12
    on the quarterly grid (R1.F; False = every month with a value, for the R1.F comparison only)."""
    Q = quarterly if qgrid else (lambda s: s)
    act, ms = x["activity"], x["months"]
    S = lambda k: series(x, k, "2012-01", mce)
    T = json.load(open(os.path.join(HERE, "orig_targets.json")))
    of = {F: best_form(T[p][k].get(e)) for F, (p, k) in R2KEY.items()}
    C = []
    gs = {"F1": monthly_dict(act["packages_at_month"]), "F2": S("ecount"), "F3": monthly_dict(act.get("monthly_updates", {})),
          "F12": Q(S("impact5")), "F13": S("x_index_in")}
    for F in GROWTH_F:
        C.append(growth_cell(F, F, gs[F], mce, "growth", of[F]))
    C.append(growth_cell("F8", "F8.trend", S("gini_in"), mce, "growth", "lin"))
    C.append(growth_cell("F10", "F10.tr_out_median", Q(S("tr_out_median")), mce, "growth", "lin"))
    C.append(growth_cell("F10", "F10.tr_ratio", Q(S("tr_ratio")), mce,
                         "growth" if e in ("cargo", "npm", "nuget") else "stable", "lin"))
    C.append(growth_cell("F9", "F9.dependent", S("dependent"), mce, "growth", "lin"))
    C.append(growth_cell("F9", "F9.required", S("required"), mce, "decline", "lin"))
    y16, y24 = act["years"].get("2016", {}), act["years"].get("2024", {})
    m0, m1 = ms.get("2017-01", {}), ms.get(ps, {})
    C.append(level_cell("F4", "F4", y16.get("lorenz80_updated"), y24.get("lorenz80_updated"), "<"))
    C.append(level_cell("F7", "F7", m0.get("lorenz80_in"), m1.get("lorenz80_in"), "<"))
    C.append(level_cell("F9", "F9.connected", m0.get("connected"), m1.get("connected"), ">"))
    C.append(level_cell("F11", "F11", d3(m0), d3(m1), ">"))
    C.append({"F": "F8", "comp": "F8.level", "type": "dirlevel", "pre": m0.get("gini_in"), "post": m1.get("gini_in")})
    C.append({"F": "F5", "comp": "F5", "type": "descr", "pre": y16.get("share_updated"), "post": y24.get("share_updated")})
    C.append({"F": "F9", "comp": "F9.toplevel", "type": "descr", "pre": m0.get("toplevel"), "post": m1.get("toplevel")})
    # F6 (R1.E: S2 at the S0 to_date and at c_e) from this configuration's own cohort counts at both dates, so every
    # variant (s2x, s2xu, s2xus) uses its own population; frozen buckets 0 / 1-4 / 5+ with numerator and denominator
    f6 = (x.get("r1") or {}).get("cohorts", {}).get("f6", {})
    def f6share(label, j):
        ba = (f6.get(label) or {}).get("by_age") or {}
        n = sum(v[0] for v in ba.values())
        k = sum(v[j] for v in ba.values() if len(v) > j)
        ok = n > 0 and all(len(v) > j for v in ba.values())
        return (k / n if ok else None), [int(k), int(n)] if ok else None
    for j, k in ((1, "0"), (2, "1-4"), (3, "5+")):
        (a, na), (b, nb) = f6share("s0_to", j), f6share("cutoff_r1", j)
        C.append({"F": "F6", "comp": f"F6.{k}", "type": "descr", "pre": a, "post": b, "pre_num_den": na, "post_num_den": nb})
    C.append({"F": "F14", "comp": "F14", "type": "effect", "pre": None, "post": None, "f14_cfg": r1cfg})
    return C


DATE_BASED = ("F3", "F4", "F5", "F6", "F14")


def mark_undetermined(C, e, und_eco, nuget_ok, cfg="s2x"):
    if isinstance(nuget_ok, dict):  # unlisted rule fired: s2x NuGet date cells cannot carry it; other variants use the gate
        if cfg == "s2x" and e == "nuget":
            for c in C:
                if c["F"] in DATE_BASED:
                    c["undetermined"] = nuget_ok["s2x"]
        nuget_ok = nuget_ok["gate"]
    for c in C:
        if e in und_eco:
            c["undetermined"] = und_eco[e]
        elif e == "nuget" and nuget_ok is not True and c["F"] in DATE_BASED:
            c["undetermined"] = "NuGet date gate" if nuget_ok is False else "NuGet date gate not computed"


def fin(v):
    """A finite number, else None (NaN, inf, None, bool and non-numbers are all 'missing' for a decision)."""
    return float(v) if isinstance(v, (int, float, np.floating, np.integer)) and not isinstance(v, bool) and         math.isfinite(v) else None


def finite_cell(c):
    """Pre/post values validated before any decision: non-finite scalars -> None; a window dict whose decision value
    (slope / start / end) is not finite -> None; rates that are not finite -> None."""
    out = dict(c)
    for w in ("pre", "post"):
        v = c.get(w)
        if isinstance(v, dict):
            v = {k: (fin(x) if isinstance(x, (int, float, np.floating, np.integer)) and not isinstance(x, bool) else x)
                 for k, x in v.items()}
            need = {"growth": ("slope",), "decline": ("slope",), "stable": ("start", "end")}.get(c["type"], ())
            for k in need:
                v[k] = fin(c[w].get(k)) if not isinstance(c[w].get(k), (str, bool)) else None
            out[w] = None if any(v.get(k) is None for k in need) else v
        elif v is not None:
            out[w] = fin(v)
    return out


def status(c, which, m_r, thr):
    v = c[which]
    t = c["type"]
    if t == "effect":
        st = (c.get("f14") or {}).get(which, {}).get("status")
        return None if st in (None, "missing") else ("holds" if st == "holds" else "fails")
    if v is None:
        return None
    if t == "growth":
        return "holds" if v["slope"] > 0 else "fails"
    if t == "decline":
        return "holds" if v["slope"] < 0 else "fails"
    if t == "stable":
        if not (v["start"] > 0 and v["end"] > 0):
            return None
        return "holds" if abs(math.log(v["end"] / v["start"])) <= math.log(1 + m_r) + 1e-12 else "fails"
    if t == "level":
        return "holds" if (v < thr if c["side"] == "<" else v > thr) else "fails"
    raise ValueError(t)


def classify(c, m_a, m_r, thr):
    c = finite_cell(c)
    t = c["type"]
    if c.get("undetermined"):
        return "undetermined"
    if t == "descr":
        if c["pre"] is None or c["post"] is None:
            return "undetermined"
        d = c["post"] - c["pre"]
        return "unchanged" if abs(d) <= m_a + 1e-12 else ("changed up" if d > 0 else "changed down")
    if t == "dirlevel":
        if c["pre"] is None or c["post"] is None:
            return "undetermined"
        d = c["post"] - c["pre"]
        return "confirmed" if abs(d) <= m_a + 1e-12 else ("strengthened" if d > 0 else "weakened")
    a, b = status(c, "pre", m_r, thr), status(c, "post", m_r, thr)
    if a is None or b is None:
        return "undetermined"
    if (a, b) == ("fails", "fails"):
        return "not supported in either window"
    if (a, b) == ("fails", "holds"):
        return "emerged"
    if (a, b) == ("holds", "fails"):
        return "reversed"
    if t in ("growth", "decline"):
        rp, rq = c["pre"]["rate"], c["post"]["rate"]
        if rp is None or rq is None or rp == 0:
            return "undetermined"
        r = rq / rp
        if r <= 0:  # holds/holds with rates of opposite sign (ln-rate vs lin-lin holds test): outside the table's domain
            return "undetermined"
        return "strengthened" if r > 1 + m_r else "weakened" if r < 1 / (1 + m_r) else "confirmed"
    if t == "level":
        d = c["post"] - c["pre"]
        if abs(d) <= m_a + 1e-12:
            return "confirmed"
        return "strengthened" if (d < 0 if c["side"] == "<" else d > 0) else "weakened"
    return "confirmed"  # stable, effect


def size_measures(c):
    c = finite_cell(c)
    t = c["type"]
    if t in ("growth", "decline", "stable"):
        a, b = (c["pre"] or {}).get("rate"), (c["post"] or {}).get("rate")
    elif t == "effect":
        a, b = ((c.get("f14") or {}).get(w, {}).get("hr") for w in ("pre", "post"))
    else:
        a, b = c["pre"], c["post"]
    a, b = fin(a), fin(b)
    if a is None or b is None:
        return {"abs_diff": None, "log_ratio": None}
    lr = math.log(b / a) if (a > 0 and b > 0) or (a < 0 and b < 0) else None
    return {"abs_diff": b - a, "log_ratio": lr}


def grid(cells_all):
    """450 variants: per grid point the number of cells whose class differs from the main class; stable cells."""
    main = [classify(c, *MAIN) for c in cells_all]
    seen = [set() for _ in cells_all]
    heat, at = {}, [[] for _ in cells_all]  # at[i] = class of cell i at every grid point, in grid_order
    for thr in GRID_THR:
        for ma in GRID_MA:
            for mr in GRID_MR:
                n = 0
                for i, c in enumerate(cells_all):
                    k = classify(c, ma, mr, thr)
                    seen[i].add(k)
                    at[i].append(k)
                    n += k != main[i]
                heat[f"{thr}|{ma}|{mr}"] = n
    return main, [len(s) == 1 for s in seen], heat, at


def grid_order():
    return [f"{thr}|{ma}|{mr}" for thr in GRID_THR for ma in GRID_MA for mr in GRID_MR]


# ---------------------------------------------------------------- parallel jobs
def _job_cp(a):
    key, z, t, B = a
    return key, RS.changepoint(z, t, B=B)


def _job_f14(a):
    key, path, B = a
    if not os.path.exists(path):
        return key, {"status": "missing", "reason": "no " + os.path.basename(path)}
    d = np.load(path)
    return key, RS.f14(d["dur"], d["event"], d["req"], d["grp"], B=B)


def pmap(fn, jobs):
    procs = int(os.environ.get("P18_PROCS", "1"))
    if procs > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(procs) as ex:
            return dict(ex.map(fn, jobs))
    return dict(map(fn, jobs))


# ---------------------------------------------------------------- RQ-B (compare as implemented; signed diffs)
PROP_KEYS = ("connected", "required", "dependent", "toplevel", "gini_in", "lorenz80", "share", "_r2", "depth_share")


def kind_of(field):
    if field.endswith("_slope"):
        return "slope"
    if field.endswith((".existing", ".updated")):
        return "count"
    if any(k in field for k in PROP_KEYS):
        return "prop"
    return "count"


def kind_literal(field):
    """The frozen rule as written: absolute for every proportion, R2 and index (incl. Gini, x-index, changeability)."""
    if field.endswith("_slope"):
        return "slope"
    if kind_of(field) == "prop" or any(k in field for k in ("gini", "x_index", "changeability")):
        return "prop"
    return "count"


def family(field):
    if "_r2" in field:
        return "growth-form R2"
    if field.startswith("activity.table.") and field.split(".")[-1] in ("packages", "releases", "dependencies",
                                                                         "sn_dependencies"):
        return "root counts"
    if field.startswith("activity."):
        return "activity"
    if field.split(".")[-1] in ("vcount", "ecount"):  # snapshot packages and snapshot dependency rows
        return "root counts"
    if any(k in field for k in ("gini", "lorenz", "x_index", "describe")):
        return "concentration"
    if any(k in field for k in ("tr_", "impact5", "depth")):
        return "transitive"
    # remaining graph fields: shares if the frozen comparator types them as proportions, else other magnitudes
    return "graph shares" if kind_of(field) == "prop" else "graph magnitudes (other)"


def compare_impl(a, b):
    """results.py compare(): field comparisons and conclusion-level disagreements (as implemented)."""
    fa, fb = flat(a), flat(b)
    rows, dis = [], []
    for k, va in fa.items():
        vb = fb.get(k)
        if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)) or isinstance(va, bool):
            continue
        if kind_of(k) == "slope":
            continue
        if kind_of(k) == "prop":
            diff = vb - va
            bad = abs(diff) > MARGIN
        else:
            diff = (vb - va) / abs(va) if va else (0.0 if vb == 0 else float("inf"))
            bad = abs(diff) > CNT_REL
        rows.append((k, va, vb, diff, bad))
        if bad:
            dis.append({"field": k, "s0": va, "other": vb, "diff": diff, "rule": "a" if kind_of(k) == "prop" else "b"})
    for k in ("graphs.ecount_r2", "graphs.gini_in_r2", "graphs.toplevel_r2", "graphs.impact5_r2", "graphs.x_index_in_r2",
              "activity.cum_packages_r2", "activity.monthly_updates_r2"):
        p, q = k.split(".")
        f0, f1 = best_form((a.get(p) or {}).get(q)), best_form((b.get(p) or {}).get(q))
        if f0 in ("lin", "exp") and f1 in ("lin", "exp") and f0 != f1:
            dis.append({"field": k, "s0": f0, "other": f1, "rule": "c"})
    for k in ("impact5_slope", "x_index_in_slope"):
        sa, sb = (a.get("graphs") or {}).get(k), (b.get("graphs") or {}).get(k)
        if sa is not None and sb is not None and np.sign(sa) != np.sign(sb):
            dis.append({"field": f"graphs.{k}", "s0": sa, "other": sb, "rule": "d"})
    return rows, dis


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not (isinstance(v, float) and math.isnan(v))


def signed_diffs(a, b):
    """R1.G: signed differences (other - S0) by family, literal-rule disagreements, missing fields."""
    fa, fb = flat(a), flat(b)
    fam, undefined, missing = {}, {}, {"s0_only": 0, "other_only": 0}
    lit = {"a": 0, "b": 0, "d": 0}
    for k in sorted(set(fa) | set(fb)):
        va, vb = fa.get(k), fb.get(k)
        if num(va) != num(vb):
            missing["s0_only" if num(va) else "other_only"] += 1
            continue
        if not num(va):
            continue
        kl = kind_literal(k)
        if kl == "slope":
            if k.endswith(("impact5_slope", "x_index_in_slope")) and np.sign(va) != np.sign(vb):
                lit["d"] += 1
            continue
        F = family(k)
        if kl == "prop":
            d = vb - va
            lit["a"] += abs(d) > MARGIN
        elif va == 0:
            if vb == 0:
                d = 0.0
            else:
                undefined[F] = undefined.get(F, 0) + 1
                lit["b"] += 1
                continue
        else:
            d = (vb - va) / abs(va)
            lit["b"] += abs(d) > CNT_REL
        fam.setdefault(F, []).append(d)
    _, dis = compare_impl(a, b)
    impl = {}
    for d in dis:
        impl[d["rule"]] = impl.get(d["rule"], 0) + 1
    return {"families": {F: qstats(v) for F, v in fam.items()}, "undefined": undefined, "missing": missing,
            "literal_disagreements": lit, "literal_total": sum(lit.values()),
            "implemented_disagreements": impl, "implemented_total": len(dis),
            "typing_note": "count/proportion typing = the frozen comparator's kind_of(); tr_ratio and other ratios, means "
                           "and medians are counts there (relative difference)"}


# ---------------------------------------------------------------- R1.H
def bin_counts(by_age, bins):
    n, u = {}, {}
    for a, v in by_age.items():
        a, cn, cu = int(a), v[0], v[1]
        lab = next(l for l, lo, hi in bins if lo <= a < hi)
        n[lab] = n.get(lab, 0) + cn
        u[lab] = u.get(lab, 0) + cu
    return n, u


def cohort_part(x):
    co = (x.get("r1") or {}).get("cohorts")
    if not co:
        return None
    o = {}
    f5 = co.get("f5", {})
    if "2016" in f5 and "2024" in f5:
        for nm, bins in (("main", AGE_MAIN), ("sens", AGE_SENS)):
            n0, u0 = bin_counts(f5["2016"], bins)
            n1, u1 = bin_counts(f5["2024"], bins)
            o[f"f5_{nm}"] = {"kitagawa": RS.kitagawa(n0, u0, n1, u1), "2016": {"n": n0, "updated": u0},
                             "2024": {"n": n1, "updated": u1}}
    f6 = co.get("f6", {})
    if "s0_to" in f6 and "cutoff_r1" in f6:
        for nm, bins in (("main", AGE_MAIN), ("sens", AGE_SENS)):
            n0, z0 = bin_counts(f6["s0_to"]["by_age"], bins)
            n1, z1 = bin_counts(f6["cutoff_r1"]["by_age"], bins)
            o[f"f6_{nm}"] = {"kitagawa": RS.kitagawa(n0, z0, n1, z1), "dates": [f6["s0_to"]["date"],
                             f6["cutoff_r1"]["date"]], "s0_to": {"n": n0, "none": z0}, "cutoff_r1": {"n": n1, "none": z1}}
    o["followup24"] = {y: {"n": n, "none24": z, "share": z / n if n else None}
                       for y, (n, z) in co.get("followup24", {}).items()}
    return o


# ---------------------------------------------------------------- determinism
def first_diff(a, b, p=""):
    if type(a) != type(b):
        return p or "<root>"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{p}.{k}"
            d = first_diff(a[k], b[k], f"{p}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return p + "[len]"
        for i, (u, v) in enumerate(zip(a, b)):
            d = first_diff(u, v, f"{p}[{i}]")
            if d:
                return d
        return None
    same = a == b or (isinstance(a, float) and isinstance(b, float) and a != a and b != b)  # NaN equals NaN here
    return None if same else (p or "<root>")


def first_diff_files(pa, pb):
    """First differing key or list element; if the parsed values are equal, the first differing byte (a serialization-only
    difference: key order, formatting or number representation)."""
    k = first_diff(json.load(open(pa)), json.load(open(pb)))
    if k:
        return {"first_differing_key": k}
    ba, bb = open(pa, "rb").read(), open(pb, "rb").read()
    i = next((j for j, (x, y) in enumerate(zip(ba, bb)) if x != y), min(len(ba), len(bb)))
    return {"first_differing_key": None, "serialization_only": True, "first_differing_byte": i,
            "context_stored": ba[max(0, i - 40):i + 40].decode("utf-8", "replace"),
            "context_rerun": bb[max(0, i - 40):i + 40].decode("utf-8", "replace")}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ================================================================ main
def main():
    global OUT
    OUT, RES = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    B = 99 if "--quick" in sys.argv else 999
    os.chdir(HERE)  # orig_targets.json, rq1_ties.json (as results.py)
    R = {"note": "Amendment R1, post hoc, added after review (PLAN.md tag plan-R1-2026-12-10)", "bootstrap_B": B}
    ce, mce, ps, ce_flag = cutoffs()
    R["cutoff"] = {"c_e": ce, "month_c_e": mce, "post_snapshot": ps, "cutoff_json_missing": ce_flag}
    und_eco, nuget_ok, und_src = undetermined()
    R["undetermined"] = {"ecosystems": und_eco, "nuget_assessable": nuget_ok, **und_src}
    for f in ("cutoff", "screen", "survivorship", "nuget_dates"):
        R.setdefault("r1c", {})[f] = jload(f"{OUT}/r1/{f}.json")
    X = lambda e: load("s2xe", e) or load("s2x", e)          # s2x data with the R1 post snapshot (s2xe = s2x + extras)
    fp = [os.path.join(os.path.dirname(RES), "results.json"), os.path.join(HERE, "..", "..", "results", "results.json")]
    frozen = next((jload(p) for p in fp if os.path.exists(p)), None) or {}
    R["frozen_results_read"] = next((os.path.normpath(p) for p in fp if os.path.exists(p)), None)

    # ---- check: core_p() with the frozen parameters reproduces every frozen rq3 verdict
    chk = {"compared": 0, "mismatch": []}
    for e in E:
        x, w = load("s2x", e), load("s2w", e)
        fr = (frozen.get("rq3") or {}).get(e)
        if not (x and fr):
            continue
        mine, theirs = verdicts(core_p(x, w)), verdicts(fr)
        if len(theirs) != 18:
            chk["mismatch"].append({"eco": e, "component": "*", "frozen_components": len(theirs)})
        for k, v in theirs.items():
            chk["compared"] += 1
            if mine.get(k) != v:
                chk["mismatch"].append({"eco": e, "component": k, "frozen": v, "core_p": mine.get(k)})
    chk["frozen_results_found"] = bool(frozen)
    if frozen and chk["compared"] != 18 * len(E):  # no frozen results.json (fixture): the check is reported as not run
        chk["mismatch"].append({"eco": "*", "component": "*", "compared": chk["compared"], "expected": 18 * len(E)})
    # the copy must also give the frozen core()'s verdicts on every variant input it is applied to (frozen parameters)
    FZ = frozen_defs()
    fv = lambda r: dict(FZ["_verdicts"](r))
    chk["variant_parity"] = {}
    for cfg in ("s2x", "s2xo", "s2xu", "s2xus", "s2xs"):
        for e in E:
            x, w = load(cfg, e), load("s2w", e)
            if not x:  # a missing expected input is recorded, never skipped silently
                chk["variant_parity"][f"{cfg}|{e}"] = {"missing": f"out/{cfg}/{e}.json"}
                continue
            try:
                a, b = fv(FZ["core"](x, w)[0]), verdicts(core_p(x, w))
            except Exception as ex:  # reported; the variant's verdicts are then not accepted
                chk["variant_parity"][f"{cfg}|{e}"] = {"error": repr(ex)[:200]}
                chk["mismatch"].append({"eco": e, "component": f"{cfg} parity", "error": repr(ex)[:200]})
                continue
            bad = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
            chk["variant_parity"][f"{cfg}|{e}"] = {"components": len(a), "differ": bad, "ok": not bad and len(a) == 18}
            if bad or len(a) != 18:
                chk["mismatch"].append({"eco": e, "component": f"{cfg} parity", "differ": bad, "components": len(a)})
    R["core_check"] = chk
    print("core_p check:", chk["compared"], "compared,", len(chk["mismatch"]), "mismatches", flush=True)

    # ---- F14 (parallel): s2x -> s2xe npz
    f14_jobs = [((cfg, e, wn), f"{OUT}/{'s2xe' if cfg == 's2x' else cfg}/{e}.{wn}.npz", B)
                for cfg in ("s2x", "s2xu", "s2xus") for e in E for wn in ("pre", "post")]
    F14 = pmap(_job_f14, f14_jobs)

    # ---- R1.E
    re_ = {"cells": {}, "main": {"m_a": MAIN[0], "m_r": MAIN[1], "threshold": MAIN[2]}}
    allc, keys = [], []
    for cfg in ("s2x", "s2xu", "s2xus"):
        for e in E:
            x = X(e) if cfg == "s2x" else load(cfg, e)
            if not x:
                continue
            C = cells_for(x, load("s2w", e), e, ce[e], mce[e], ps[e], cfg)
            mark_undetermined(C, e, und_eco, nuget_ok, cfg)
            for c in C:
                if c["type"] == "effect":
                    c["f14"] = {wn: F14.get((cfg, e, wn), {"status": "missing"}) for wn in ("pre", "post")}
                allc.append(c)
                keys.append((cfg, e, c["comp"]))
    main, stable, heat, at = grid(allc)
    codes = sorted({k for a in at for k in a})
    re_["grid_order"], re_["class_codes"] = grid_order(), codes
    for (cfg, e, comp), c, k, st, a in zip(keys, allc, main, stable, at):
        out = {kk: vv for kk, vv in c.items() if kk not in ("F",)}
        fc = finite_cell(c)
        for w in ("pre", "post"):
            ok_w = fc["type"] not in ("descr", "dirlevel") and (fc[w] is not None or fc["type"] == "effect")
            out["status_" + w] = status(fc, w, MAIN[1], MAIN[2]) if ok_w else None
        if c["type"] == "stable":  # the decision value: |ln(end / start)| per window
            out["decision_value"] = {w: (math.log(fc[w]["end"] / fc[w]["start"]) if fc[w] and fc[w]["start"] > 0
                                         and fc[w]["end"] > 0 else None) for w in ("pre", "post")}
        if c["type"] == "effect":  # both F14 estimands, per window
            out["decision_value"] = {w: {kk: ((c.get("f14") or {}).get(w) or {}).get(kk) for kk in
                                         ("hr", "hr_ci", "median_diff", "median_diff_ci", "status")} for w in ("pre", "post")}
        out.update({"class": k, "stable": st, **size_measures(c),
                    "grid_classes": [codes.index(z) for z in a]})  # class at each grid point (index into class_codes)
        re_["cells"].setdefault(cfg, {}).setdefault(e, {})[comp] = out
    re_["heat_changed_vs_main"] = heat
    re_["stable_cells"] = [f"{cfg}|{e}|{comp}" for (cfg, e, comp), s in zip(keys, stable) if s]
    tot = {}
    for (cfg, e, comp), k, c in zip(keys, main, allc):
        fam = "descriptive" if c["type"] == "descr" else "claims"
        t = tot.setdefault(cfg, {}).setdefault(fam, {})
        t[k] = t.get(k, 0) + 1
    re_["totals"] = tot
    re_["n_cells"] = len(allc)
    R["r1e"] = re_

    # ---- R1.F growth (35 series on s2x data)
    rf = {"series": {}}
    cp_jobs, cp_keys = [], []
    for e in E:
        x = X(e)
        if not x:
            continue
        act = x["activity"]
        S = lambda k, end=mce[e]: series(x, k, "2012-01", end)
        sers = {"F1": monthly_dict(act["packages_at_month"]), "F2": S("ecount"),
                "F3": monthly_dict(act.get("monthly_updates", {})), "F12": quarterly(S("impact5")), "F13": S("x_index_in")}
        # annual growth (R1.F) uses complete January snapshots whatever c_e is ("year-based findings use 2024 in every
        # case"): the graph series are not cut at month(c_e) here, so 2024 has its 2025-01 endpoint
        full = {"F1": sers["F1"], "F2": S("ecount", LAST), "F3": sers["F3"], "F12": quarterly(S("impact5", LAST)),
                "F13": S("x_index_in", LAST)}
        for F, s in sers.items():
            d = {}
            fr = ((frozen.get("rq3") or {}).get(e) or {}).get(F) or {}
            for wn, (w0, w1) in (("pre", PRE), ("post", ("2017-01", mce[e]))):
                sw = first_pos(cut(s, w0, w1))
                fa = RS.forms_aicc(sw.values, years_from(sw.index, w0)) if len(sw) else None
                d[f"forms_{wn}"] = fa
                d[f"frozen_form_{wn}"] = (fr.get(wn) or {}).get("form")
            # annual growth
            ag = {}
            for Y in range(2012, 2025):
                a, b = pd.Timestamp(f"{Y}-01-01"), pd.Timestamp(f"{Y + 1}-01-01")
                if F == "F3":
                    U = lambda yy: full[F][full[F].index.year == yy].sum() if (full[F].index.year == yy).any() else None
                    ua, ub = U(Y - 1), U(Y)
                    ag[Y] = math.log(ub / ua) if ua and ub and ua > 0 and ub > 0 else None
                else:
                    ya, yb = full[F].get(a), full[F].get(b)
                    if ya is None or yb is None or (isinstance(ya, float) and math.isnan(ya)) or \
                            (isinstance(yb, float) and math.isnan(yb)):
                        ag[Y] = None
                    elif F in ("F1", "F2"):
                        ag[Y] = math.log(yb / ya) if ya > 0 and yb > 0 else None
                    else:  # indices: difference, missing when an argument is <= 0 (R1.F)
                        ag[Y] = yb - ya if ya > 0 and yb > 0 else None
            d["annual_growth"] = ag
            # changepoint on the full span 2012-01..month(c_e)
            # (R1.F series rule: from the series' first positive month, every analysis, F12 on the quarterly grid)
            sf = first_pos(cut(s, "2012-01", mce[e]))
            cp_keys.append((e, F))
            if not len(sf):
                d["changepoint_ineligible"] = "no positive value"
            elif F in ("F1", "F2", "F3") and (sf.values <= 0).any():
                d["changepoint_ineligible"] = "zero after the first positive month"
            else:
                z = np.log(sf.values) if F in ("F1", "F2", "F3") else sf.values
                cp_jobs.append(((e, F), z, years_from(sf.index, "2012-01"), B))
            # forecasts: rolling origins and the frozen check with the trimmed pre window
            sr = cut(s, "2012-01", mce[e])
            d["rolling"] = RS.rolling_forecast(sr.index.values.astype("datetime64[M]"), sr.values,
                                               [f"{Y}-01" for Y in range(2017, 2025)], mce[e])
            d["forecast_trimmed"] = forecast(s, mce[e], trim=True)
            d["forecast_frozen_missing"] = fr.get("forecast") is None if fr else None
            rf["series"].setdefault(e, {})[F] = d
    CP = pmap(_job_cp, cp_jobs) if cp_jobs else {}
    # Holm over the fixed family (R1.F: 35 series): every listed series counts in m, an uncomputable one as not rejected
    order = sorted(cp_keys)
    pv = [(CP.get(k) or {}).get("p") for k in order]
    adj = RS.holm(pv, m=max(35, len(order)))
    for k, a in zip(order, adj):
        if k in CP:
            rf["series"][k[0]][k[1]]["changepoint"] = CP[k]
            if CP[k] and "ineligible" in CP[k]:
                rf["series"][k[0]][k[1]]["changepoint_ineligible"] = CP[k]["ineligible"]
        rf["series"][k[0]][k[1]]["changepoint_p_raw"] = pv[order.index(k)]
        rf["series"][k[0]][k[1]]["changepoint_p_holm"] = a
    rf["changepoint_series"] = len(order)
    rf["changepoint_family_m"] = max(35, len(order))
    rf["changepoint_computed"] = sum(1 for v in pv if v is not None)
    rf["changepoint_holm_rejected"] = sum(1 for a in adj if a is not None and a <= 0.05)
    wins = {"lin": 0.0, "exp": 0.0, "naive": 0.0}
    for e in rf["series"]:
        for F, d in rf["series"][e].items():
            for k in wins:
                wins[k] += d["rolling"]["wins"][k]
    rf["rolling_wins_total"] = wins
    # F10, F12 frozen fits on the quarterly grid: do frozen verdicts change?
    qchg = {}
    for e in E:
        x, w = load("s2x", e), load("s2w", e)
        if not x:
            continue
        a, b = verdicts(core_p(x, w)), verdicts(core_p(x, w, quarterly_tr=True))
        qchg[e] = sorted(k for k in a if a[k] != b.get(k) and (k.startswith("F10") or k.startswith("F12")))
    rf["quarterly_frozen_changed"] = qchg
    # R1 classes of the F10/F12 cells (s2x data) with every month instead of the quarterly grid
    rchg = {}
    for e in E:
        x = X(e)
        if not x:
            continue
        cls = {}
        for q in (True, False):
            C = cells_for(x, load("s2w", e), e, ce[e], mce[e], ps[e], "s2x", qgrid=q)
            mark_undetermined(C, e, und_eco, nuget_ok)
            cls[q] = {c["comp"]: classify(c, *MAIN) for c in C if c["F"] in ("F10", "F12")}
        rchg[e] = sorted(k for k in cls[True] if cls[True][k] != cls[False][k])
    rf["quarterly_r1_class_changed"] = rchg
    R["r1f"] = rf

    # ---- R1.A
    def family_table(e):
        """Every MDP family, untruncated, with its packages; names are given in stage 3 only where an R1.0 source matches
        the family by scope, name pattern or publisher and by month; until then every family is "unknown"."""
        p = f"{OUT}/r1/mdp_{e}.csv"
        if not os.path.exists(p):
            return None
        df = pd.read_csv(p, dtype=str, keep_default_na=False, na_filter=False)
        return {f: {"packages": sorted(g["package"].tolist()), "name": "unknown"} for f, g in df.groupby("family")}
    ra = {}
    for e in E:
        x, xu, xe = load("s2x", e), load("s2xu", e), load("s2xe", e)
        if not x:
            continue
        ks = sorted(k for k in x["months"] if "2012-01" <= k <= LAST)
        numv = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(v) else np.nan
        # the complete monthly grid: an absent month stays missing (never closes the gap between its neighbours)
        ks = [str(p) for p in pd.period_range("2012-01", LAST, freq="M")]
        Em = np.array([numv((x["months"].get(k) or {}).get("ecount")) for k in ks], float)
        I = np.r_[np.nan, np.diff(Em)]
        Rm = (np.array([Em[i] - numv((xu["months"].get(k) or {}).get("ecount")) for i, k in enumerate(ks)], float)
              if xu else None)
        rows_by = ((xe or {}).get("r1") or {}).get("mdp_rows") or {}
        fam, fam_read = {}, False
        p = f"{OUT}/s2xe/{e}.mdp_rows.csv"
        if os.path.exists(p):
            fam_read = True
            df = pd.read_csv(p, dtype={"family": str, "month": str, "rows": np.int64}, keep_default_na=False,
                             na_filter=False)
            for f, g in df.groupby("family"):
                fam[f] = dict(zip(g["month"], g["rows"]))
        bursts = []
        for i in range(1, len(ks)):
            if not (np.isfinite(Em[i]) and Em[i - 1] > 0 and Em[i] / Em[i - 1] > 1.15):
                continue
            prev = [I[j] for j in range(max(1, i - 12), i) if np.isfinite(I[j])]
            Bm = float(np.median(prev)) if len(prev) >= 6 else 0.0
            Xm = I[i] - Bm
            b = {"month": ks[i], "E_prev": Em[i - 1], "E": Em[i], "I": I[i], "B": Bm, "X": Xm}
            if Rm is not None:
                A = Rm[i] - Rm[i - 1]
                A = A if np.isfinite(A) else None
                b.update({"R": Rm[i] if np.isfinite(Rm[i]) else None, "A": A})
                rb = rows_by.get("rows_by_month", {})
                # mdp_rows.csv holds every nonzero (family, month) cell of the frozen month grid, so an absent cell is 0
                b["families"] = {f: int(v.get(ks[i], 0) - v.get(ks[i - 1], 0)) for f, v in fam.items()
                                 if v.get(ks[i], 0) - v.get(ks[i - 1], 0) != 0}
                ac = {"R_mdp_rows": [rb.get(ks[i - 1]), rb.get(ks[i])], "family_sidecar_read": fam_read,
                       "R_equal_both_months": bool(rb) and all(
                           rb.get(k) is not None and np.isfinite(Rm[j]) and rb.get(k) == int(Rm[j])
                           for k, j in ((ks[i - 1], i - 1), (ks[i], i))),
                       "family_sum": int(sum(b["families"].values()))}
                ac["family_sum_equals_A"] = A is not None and ac["family_sum"] == int(A)
                b["attribution_check"] = ac
                b["attribution_ok"] = bool(fam_read and ac["R_equal_both_months"] and ac["family_sum_equals_A"])
                b["C"] = A / Xm if (A is not None and Xm > 0 and b["attribution_ok"]) else None
            b["packages"] = (((xe or {}).get("r1") or {}).get("burst_package_shares") or {}).get(ks[i])
            bursts.append(b)
        gate = [b for b in bursts if b["X"] > 0]
        closed = bool(Rm is not None and all(b.get("C") is not None and b["C"] >= 0.95 for b in gate))
        ra[e] = {"bursts": bursts, "gate_months": len(gate), "closed": closed if Rm is not None else None,
                 "gate_months_attribution_failed": [b["month"] for b in gate if not b.get("attribution_ok")],
                 "unexplained_rows": {b["month"]: (b["X"] - b["A"]) if b.get("A") is not None else "attribution missing"
                                      for b in gate},
                 "mdp": jload(f"{OUT}/r1/mdp_{e}.json"), "family_table": family_table(e),
                 "diag_bursts": jload(f"{OUT}/diag/{e}.json")}
    ra["validation"] = {v: jload(f"{OUT}/r1/mdp_valid_{v}_npm.json") for v in ("s0", "s2")}
    ra["diag_bursts_note"] = "diag_bursts.py outputs (out/diag, thresholds of the 2026-12-09 amendment), as written"
    R["r1a"] = ra

    # ---- R1.B
    rb = {"scc": {}, "tree_claim": {}, "resolved": {}, "depth_pairs": {}}
    ge3 = lambda sh: (sum(v for k, v in sh.items() if k in ("3", "4", "5", "6+")) if isinstance(sh, dict) and sh else None)
    for e in E:
        xe = load("s2xe", e)
        if xe and xe.get("r1"):
            rb["scc"][e] = xe["r1"].get("months")
        rule = {}
        for cfg in ("s2x", "s2xo", "s2xu"):
            x = load(cfg, e)
            if not x:
                rule[cfg] = None
                continue
            a, b = x["months"].get("2017-01", {}), x["months"].get(LAST, {})
            rule[cfg] = {k: (None if a.get(k) is None or b.get(k) is None else b[k] > a[k])
                         for k in ("tr_out_median", "toplevel_depth_median")}
            rule[cfg].update({k + "_values": [a.get(k), b.get(k)] for k in ("tr_out_median", "toplevel_depth_median")})
        # condensation depth on each variant graph (frozen graph = s2xe extras); read as "in each of the three variants"
        for cfg, src in (("s2x", "s2xe"), ("s2xo", "s2xo"), ("s2xu", "s2xu")):
            xv = load(src, e)
            cm = ((xv or {}).get("r1") or {}).get("months", {}) or {}
            a, b = (cm.get("2017-01") or {}).get("cond_depth_median"), (cm.get(LAST) or {}).get("cond_depth_median")
            rule[f"cond_depth_median_{cfg}"] = None if a is None or b is None else b > a
            rule[f"cond_depth_values_{cfg}"] = [a, b]
            # original and condensed depth side by side at every detail month (R1.B)
            xo = load(cfg, e)
            if xo:
                rb["depth_pairs"].setdefault(e, {})[cfg] = {
                    k: {"original": {"toplevel_depth_median": (xo["months"].get(k) or {}).get("toplevel_depth_median"),
                                     "toplevel_depth_share_ge3": ge3((xo["months"].get(k) or {}).get("toplevel_depth_share"))},
                        "condensed": {f: v.get(f) for f in ("cond_depth_median", "cond_depth_share3", "cond_top_level",
                                                            "cond_depth_ge3")}}
                    for k, v in sorted(cm.items()) if v.get("cond_depth_median") is not None}
        tests = [rule[c][k] if rule.get(c) else None for c in ("s2x", "s2xo", "s2xu")
                 for k in ("tr_out_median", "toplevel_depth_median")] + [
                     rule[f"cond_depth_median_{c}"] for c in ("s2x", "s2xo", "s2xu")]
        rule["kept"] = None if None in tests else all(tests)
        rb["tree_claim"][e] = rule
    for e in ("npm", "cargo"):
        dd, sx, so = (jload(f"{OUT}/r1/depsdev_{e}.json"), jload(f"{OUT}/s2xe/{e}.sample.json"),
                      jload(f"{OUT}/s2xo/{e}.sample.json"))
        if not (dd and sx):
            rb["resolved"][e] = {"missing": [n for n, v in (("depsdev", dd), ("s2xe sample", sx)) if not v]}
            continue
        key = lambda r: (r["name"], r.get("version"))   # the exact sampled release, not the name alone
        dec = {key(r): r for r in sx["sample"]}
        deo = {key(r): r for r in (so or {}).get("sample", [])}
        unmatched = 0
        dn, rat, dd_, rec, prec, dno, ok = [], [], [], [], [], [], []
        inter = nres = ndec = 0
        for p in dd["packages"]:
            if p.get("outcome") != "resolved":
                continue
            if key(p) not in dec:
                unmatched += 1
                continue
            d = dec[key(p)]
            ok.append(d)
            dn.append(d["n_dec"] - p["n_res"])
            rat.append((d["n_dec"] + 1) / (p["n_res"] + 1))
            dd_.append(d["d_dec"] - p["d_res"])
            rs, cs = set(p.get("names", [])), set(d.get("closure", []))
            k = len(rs & cs)
            inter, nres, ndec = inter + k, nres + len(rs), ndec + len(cs)
            rec.append(k / len(rs) if rs else None)
            prec.append(k / len(cs) if cs else None)
            if key(p) in deo:
                dno.append(deo[key(p)]["n_dec"] - p["n_res"])
        rb["resolved"][e] = {"counts": dd.get("counts"), "N_dec_minus_N_res": qstats(dn), "ratio_plus1": qstats(rat),
                             "D_dec_minus_D_res": qstats(dd_), "recall_per_package": qstats(rec),
                             "precision_per_package": qstats(prec),
                             "recall_pooled": inter / nres if nres else None, "recall_pooled_num_den": [inter, nres],
                             "precision_pooled": inter / ndec if ndec else None,
                             "precision_pooled_num_den": [inter, ndec], "resolved_unmatched_to_sample": unmatched,
                             "query_utc_range": [min((p["query_utc"] for p in dd["packages"]), default=None),
                                                 max((p["query_utc"] for p in dd["packages"]), default=None)],
                             "N_res_zero": sum(1 for p in dd["packages"] if p.get("outcome") == "resolved" and
                                               p["n_res"] == 0),
                             "N_dec_nooptional_minus_N_res": qstats(dno),
                             "declared_medians_resolved_subset": {"n_dec": qstats([r["n_dec"] for r in ok]),
                                                                  "d_dec": qstats([r["d_dec"] for r in ok])},
                             "declared_medians_full_sample": {"n_dec": qstats([r["n_dec"] for r in sx["sample"]]),
                                                              "d_dec": qstats([r["d_dec"] for r in sx["sample"]])},
                             "resolved_medians": {"n_res": qstats([p["n_res"] for p in dd["packages"]
                                                                   if p.get("outcome") == "resolved"]),
                                                  "d_res": qstats([p["d_res"] for p in dd["packages"]
                                                                   if p.get("outcome") == "resolved"])}}
    R["r1b"] = rb

    # ---- R1.C overlap s1l vs s2l
    rc = {"overlap": {}}
    for e in E:
        a, b = load("s1l", e), load("s2l", e)
        if not (a and b):
            continue
        try:
            sa, sb = summarize(a, "2017-01", "2020-01"), summarize(b, "2017-01", "2020-01")
        except Exception as ex:  # noqa: BLE001 - reported, not hidden
            rc["overlap"][e] = {"error": repr(ex)}
            continue
        rows, dis = compare_impl(sa, sb)
        sd = {}
        for m in ("2018-01", "2019-01", "2020-01"):  # every numeric field of the two snapshots
            fa_, fb_ = flat(a["months"].get(m) or {}), flat(b["months"].get(m) or {})
            sd[m] = {"diff": {}, "missing": [], "undefined": []}
            for k in sorted(set(fa_) | set(fb_)):
                va, vb = fa_.get(k), fb_.get(k)
                if isinstance(va, bool) or isinstance(vb, bool) or not (num(va) or num(vb)):
                    continue
                if not (num(va) and num(vb)):
                    sd[m]["missing"].append(k)  # num() = finite-number predicate (module level)
                elif kind_literal(k) == "prop":
                    sd[m]["diff"][k] = vb - va
                elif va:
                    sd[m]["diff"][k] = (vb - va) / abs(va)
                elif vb == 0:
                    sd[m]["diff"][k] = 0.0
                else:
                    sd[m]["undefined"].append(k)
        rc["overlap"][e] = {"fields": len(rows), "disagreements": len(dis), "list": dis, "signed": signed_diffs(sa, sb),
                            "signed_at": sd}
    R["r1c"].update(rc)

    # ---- R1.D
    rd = {}
    T = json.load(open("orig_targets.json"))
    nb = jload(f"{OUT}/r1/orignb_fields.json")
    nbs = jload(f"{OUT}/r1/orignb/status.json")
    ties = jload("rq1_ties.json")
    p_nb = f"{OUT}/r1/orignb/nb_status.txt"
    nb_runs = ([dict(zip(("notebook", "rc", "output"), l.rstrip().split("|", 2)))
                for l in open(p_nb, encoding="utf-8") if l.strip()] if os.path.exists(p_nb) else None)

    def ok(tv, mv):
        if isinstance(tv, (int, float)) and isinstance(mv, (int, float)):
            d = abs(mv - tv)
            return d <= max(0.0005, 1e-5 * abs(tv)) or (abs(tv) >= 1e5 and d / abs(tv) < 5e-6)
        return tv == mv or (tv is None and mv in (None, 0, 0.0))
    cls = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    listing = {2: [], 3: [], 4: [], 5: []}
    fnb = {p: flat(nb[p]) for p in ("graphs", "activity") if isinstance(nb, dict) and p in nb}  # per notebook
    no_port = []
    for e in E:
        o, olo = load("s0", e), load("s0lo", e)
        if not o:  # every field of this ecosystem stays accounted for: listed as "port output missing"
            no_port += [k for part in ("graphs", "activity") for k in flat(T[part]) if e in k.split(".")]
            continue
        S0, S0lo = summarize(o), (summarize(olo) if olo else None)
        for part in ("graphs", "activity"):
            mine, lo = flat(S0[part]), (flat(S0lo[part]) if S0lo else {})
            for k, tv in flat(T[part]).items():
                ks = k.split(".")
                if e not in ks:
                    continue
                mk = ".".join(z for z in ks if z != e)
                if ok(tv, mine.get(mk)):
                    cls[1] += 1
                    continue
                item = {"eco": e, "field": f"{part}.{mk}", "orig": tv, "port": mine.get(mk), "port_desc": lo.get(mk)}
                if part not in fnb or k not in fnb[part]:  # this notebook's rerun unavailable -> class 5
                    c = 5
                else:
                    item["rerun"] = fnb[part][k]
                    c = 3 if not ok(tv, fnb[part][k]) else (2 if ok(tv, lo.get(mk)) else 4)
                if c == 4:  # unexplained: listed with the affected package count of rq1_ties.py
                    item["tied_latest_packages"] = ((ties or {}).get(e) or {}).get("tied_latest")
                cls[c] += 1
                listing[c].append(item)
    n_all = sum(1 for part in ("graphs", "activity") for k in flat(T[part]) if set(k.split(".")) & set(E))
    rd = {"classes": cls, "total": sum(cls.values()), "port_missing": no_port, "fields_expected": n_all,
          "accounted": sum(cls.values()) + len(no_port) == n_all, "lists": listing, "rerun_status": nbs, "rerun_per_notebook": nb_runs,
          "rerun_fields_present": sorted(fnb), "rq1_ties": jload("rq1_ties.json"),
          "notebook_compare": jload(f"{OUT}/r1/orignb_compare.json")}
    R["r1d"] = rd

    # ---- R1.G
    rg = {"rqb": {}, "spearman": {}, "sens": {}, "determinism": {}, "values": {}}
    for src in ("s1w", "s2w"):
        for e in E:
            o, z = load(src, e), load("s0", e)
            if o and z:
                rg["rqb"].setdefault(src, {})[e] = signed_diffs(summarize(z), summarize(o))
    xs = {e: load("s2x", e) for e in E}
    xs = {e: x for e, x in xs.items() if x}
    if xs:  # R1.G needs all 7 finite pairs; spearman_exact reports "undefined" with the reason otherwise
        for name, f in (("impact5_share", lambda m: m["impact5"] / m["vcount"] if m.get("vcount") else None),
                        ("gini", lambda m: m.get("gini_in")), ("tr_out_median", lambda m: m.get("tr_out_median"))):
            a = [f(xs[e]["months"]["2017-01"]) for e in xs]
            b = [f(xs[e]["months"][LAST]) for e in xs]
            nan = lambda v: [np.nan if u is None else u for u in v]
            rg["spearman"][name] = RS.spearman_exact(nan(a), nan(b))
        rg["spearman"]["ecosystems"] = list(xs)
    for cfg, kw in (("s2xs", {}), ("s2xd", {"post_end": "2025-12", "y_post": "2025", "post_snap": "2025-12"})):
        for e in E:
            x, w, z = load(cfg, e), load("s2w", e), load("s2x", e)
            if not (x and z):
                continue
            try:
                a, b = verdicts(core_p(z, w)), verdicts(core_p(x, w, **kw))
            except KeyError as ex:
                rg["sens"].setdefault(cfg, {})[e] = {"error": "missing " + str(ex)}
                continue
            rg["sens"].setdefault(cfg, {})[e] = {"compared": len(a), "changed": sorted(k for k in a if b.get(k) != a[k]),
                                                 "verdicts": b}
    # every measure of every F-finding (incl. the F1-F3, F12, F13 fits) per variant, next to the frozen s2x values
    for cfg in ("s2x", "s2xo", "s2xu", "s2xus"):
        for e in E:
            x, w = load(cfg, e), load("s2w", e)
            if not x:
                rg["values"].setdefault(cfg, {})[e] = {"missing": f"out/{cfg}/{e}.json"}
                continue
            r = core_p(x, w)
            v = verdicts(r)
            base = (rg["values"].get("s2x") or {}).get(e, {}).get("verdicts") or {}
            rg["values"].setdefault(cfg, {})[e] = {
                "verdicts": v, "components": len(v),
                "parity_ok": bool((chk["variant_parity"].get(f"{cfg}|{e}") or {}).get("ok")),
                "changed_vs_frozen": None if cfg == "s2x" else sorted(k for k in set(v) | set(base)
                                                                     if v.get(k) != base.get(k)),
                "core": r}
    det = os.environ.get("P18_DET") or os.path.join(os.path.dirname(os.path.abspath(OUT)), "det")
    for e in E:
        a, b = f"{OUT}/s2x/{e}.json", f"{det}/s2x/{e}.json"
        if os.path.exists(a) and os.path.exists(b):
            ha, hb = sha(a), sha(b)
            rg["determinism"][e] = {"sha_stored": ha, "sha_rerun": hb, "identical": ha == hb,
                                    "first_diff": None if ha == hb else first_diff_files(a, b)}
        else:
            rg["determinism"][e] = {"missing": [p for p in (a, b) if not os.path.exists(p)]}
    rg["f14"] = {f"{c}|{e}|{w}": v for (c, e, w), v in F14.items()}
    R["r1g"] = rg

    # ---- R1.H
    rh = {}
    for cfg in ("s2xe", "s2xu"):
        for e in E:
            x = load(cfg, e)
            if x:
                part = cohort_part(x)
                if e == "nuget":  # R1.C gate: the activity part of R1.H is date-based
                    v = "s2x" if cfg == "s2xe" else cfg
                    g = nuget_ok
                    if isinstance(g, dict):
                        g = False if v == "s2x" else g["gate"]
                    if g is not True:
                        part = {"undetermined": "NuGet date gate" if g is False else "NuGet date gate not computed",
                                "values_as_computed": part}
                rh.setdefault("s2x" if cfg == "s2xe" else cfg, {})[e] = part
    R["r1h"] = rh

    os.makedirs(os.path.dirname(os.path.abspath(RES)), exist_ok=True)
    json.dump(clean(R), open(RES, "w"), indent=1)
    print("R1", "core_check", chk["compared"], len(chk["mismatch"]), "| cells", len(allc), "| totals",
          json.dumps(tot.get("s2x", {})), "| changepoints", len(order), flush=True)
    return 0 if not chk["mismatch"] else 3


if __name__ == "__main__":
    sys.exit(main())
