"""Applies the frozen PLAN.md rules to analyze.py outputs and writes results/results.json (every reported number).

usage: python results.py <out dir> <results.json path>   (reads orig_targets.json, pilot.json, audit.json if present)
"""
import json, math, os, sys
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
import p18lib as L
from summarize import summarize, flat, series

E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
OUT, RES = sys.argv[1], sys.argv[2]
TIE, MARGIN, CNT_REL = 0.01, 0.05, 0.10
PRE, POST = ("2012-01", "2017-01"), ("2017-01", "2025-06")
BREAKS = ["2017-01", "2019-01", "2021-01"]
R = {"design": {"ecosystems": 7, "orig_months": 61, "tie_r2": TIE, "margin": MARGIN, "count_rel": CNT_REL,
                "rq1_abs_tol": 0.0005, "first_year": 2012, "pre_end_year": 2017, "post_end": "2025-06",
                "sens_end": "2025-12", "impact_threshold_pct": 5, "spearman_min": 0.6, "breaks": [2017, 2019, 2021],
                "horizons": [12, 36, 60], "handcheck_per_eco": 20, "lorenz_share": 0.8, "depth_min": 3,
                "update_bins": [0, 1, 4, 5], "findings": 14, "logrank_alpha": 0.01, "sources": 3, "post_months": 102,
                "burst_factor": 10, "burst_min_rows": 100000, "burst_min_deps": 50,
                "zenodo_s0": 1109685, "zenodo_s1": 3626071, "licence_version": 4.0, "libraries_io_version": 1.6,
                "s2_dump_day": 5, "python_original": 2}}


def load(cfg, eco):
    p = f"{OUT}/{cfg}/{eco}.json"
    return json.load(open(p)) if os.path.exists(p) else None


def rnd(x, k=6):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else (round(x, k) if isinstance(x, float) else x)


# RQ1
T = json.load(open("orig_targets.json"))
rq1 = {"compared": 0, "deviating": 0, "deviations": []}
S0 = {}
for e in E:
    o = load("s0", e)
    if not o:
        continue
    S0[e] = summarize(o)
    for part in ("graphs", "activity"):
        mine = flat(S0[e][part])
        for k, tv in flat(T[part]).items():
            ks = k.split(".")
            if e not in ks:
                continue
            mk = ".".join(x for x in ks if x != e)
            mv = mine.get(mk)
            rq1["compared"] += 1
            if isinstance(tv, (int, float)) and isinstance(mv, (int, float)):
                d = abs(mv - tv)
                ok = d <= max(0.0005, 1e-5 * abs(tv)) or (abs(tv) >= 1e5 and d / abs(tv) < 5e-6)
            else:
                ok = tv == mv or (tv is None and mv in (None, 0, 0.0))
            if not ok:
                rq1["deviating"] += 1
                rq1["deviations"].append({"eco": e, "field": f"{part}.{mk}", "orig": tv, "port": mv})
rq1["share_reproduced"] = 1 - rq1["deviating"] / rq1["compared"] if rq1["compared"] else None
rq1["reproduced"] = rq1["compared"] - rq1["deviating"]
rq1["ecos_all_within"] = sum(1 for e in S0 if not any(d["eco"] == e for d in rq1["deviations"]))
# per-ecosystem summary of deviations: counts (relative) and other numbers (absolute); best-form flips among R2 tables
rq1["by_eco"] = {}
for e in E:
    ds = [d for d in rq1["deviations"] if d["eco"] == e]
    num = [d for d in ds if isinstance(d["orig"], (int, float)) and isinstance(d["port"], (int, float)) and d["orig"]]
    unit = [abs(d["port"] - d["orig"]) for d in num if 0 <= d["orig"] <= 1]     # shares and R2
    rel = [abs(d["port"] - d["orig"]) / abs(d["orig"]) for d in num if not 0 <= d["orig"] <= 1]  # counts, means, ratios
    rq1["by_eco"][e] = {"deviating": len(ds), "max_rel": max(rel) if rel else 0.0, "max_abs_unit": max(unit) if unit else 0.0}
flips = 0
for e in S0:
    mine = flat(S0[e]["graphs"]) | {"activity." + k: v for k, v in flat(S0[e]["activity"]).items()}
    tg = {k: v for k, v in flat(T["graphs"]).items() if e in k.split(".")}
    for k, v in tg.items():
        if k.endswith(".lin-lin"):
            kl = k[:-len("lin-lin")] + "lin-log"
            mk = ".".join(x for x in k.split(".") if x != e)
            mkl = mk[:-len("lin-lin")] + "lin-log"
            if kl in tg and mk in mine and mkl in mine and None not in (v, tg[kl], mine[mk], mine[mkl]):
                if (v >= tg[kl]) != (mine[mk] >= mine[mkl]) and abs(v - tg[kl]) >= 0.01:
                    flips += 1
rq1["form_flips"] = flips
if os.path.exists("rq1_ties.json"):
    rq1["ties"] = json.load(open("rq1_ties.json"))
R["rq1"] = rq1

# RQ2
PROP_KEYS = ("connected", "required", "dependent", "toplevel", "gini_in", "lorenz80", "share", "_r2", "depth_share")
CNT_KEYS = ("table.packages", "table.releases", "table.dependencies", "table.sn_dependencies", "impact5", "changeability",
            "x_index", "count")


def kind_of(field):
    if field.endswith("_slope"):
        return "slope"  # trends: judged by sign only (rule d), not as magnitudes
    if field.endswith((".existing", ".updated")):
        return "count"  # yearly numbers of existing / updated packages inside share_updated_<year>
    if any(k in field for k in PROP_KEYS):
        return "prop"
    return "count"  # counts and other magnitudes (means, ratios, medians): relative difference


def best_form(r2tab):
    if not r2tab:
        return None
    d = r2tab["lin-lin"] - r2tab["lin-log"]
    if d != d:  # NaN R2 (constant series)
        return None
    return "tie" if abs(d) < TIE else ("lin" if d > 0 else "exp")


def compare(a, b):
    """a = S0 summary, b = other source summary; field comparisons + conclusion-level disagreements."""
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
        f0, f1 = best_form(a[p].get(q)), best_form(b[p].get(q))
        if f0 in ("lin", "exp") and f1 in ("lin", "exp") and f0 != f1:
            dis.append({"field": k, "s0": f0, "other": f1, "rule": "c"})
    for k in ("impact5_slope", "x_index_in_slope"):
        sa, sb = a["graphs"].get(k), b["graphs"].get(k)
        if sa is not None and sb is not None and np.sign(sa) != np.sign(sb):
            dis.append({"field": f"graphs.{k}", "s0": sa, "other": sb, "rule": "d"})
    return rows, dis


rq2 = {}
for src in ("s1w", "s2w"):
    rq2[src] = {"fields": 0, "disagreements": 0, "by_eco": {}, "by_rule": {"a": 0, "b": 0, "c": 0, "d": 0}}
    for e in E:
        o = load(src, e)
        if not o or e not in S0:
            continue
        rows, dis = compare(S0[e], summarize(o))
        med_prop = float(np.median([abs(r[3]) for r in rows if kind_of(r[0]) == "prop"]))
        med_cnt = float(np.median([abs(r[3]) for r in rows if kind_of(r[0]) == "count"]))
        rq2[src]["by_eco"][e] = {"fields": len(rows), "disagreements": len(dis), "median_abs_prop_diff": med_prop,
                                 "median_abs_rel_diff": med_cnt, "list": dis,
                                 "packages_rel": next((r[3] for r in rows if r[0] == "activity.table.packages"), None),
                                 "deps_rel": next((r[3] for r in rows if r[0] == "activity.table.dependencies"), None)}
        rq2[src]["fields"] += len(rows)
        rq2[src]["disagreements"] += len(dis)
        for d in dis:
            rq2[src]["by_rule"][d["rule"]] += 1
for src in ("s1w", "s2w"):
    if rq2[src]["fields"]:
        rq2[src]["share"] = rq2[src]["disagreements"] / rq2[src]["fields"]
        rq2[src]["fields_per_eco"] = rq2[src]["fields"] // max(1, len(rq2[src]["by_eco"]))
# matched-record variant at 2017-01: graph measures of that snapshot
MKEYS = ("vcount", "ecount", "connected", "required", "dependent", "toplevel", "gini_in", "lorenz80_in", "x_index_in",
         "tr_ratio", "tr_out_median", "impact5")
for src, full in (("s1m", "s1w"), ("s2m", "s2w")):
    rq2[src] = {}
    for e in E:
        o, f, z = load(src, e), load(full, e), load("s0", e)
        if not (o and f and z):
            continue
        a0, af, am = z["months"]["2017-01"], f["months"]["2017-01"], o["months"]["2017-01"]
        rq2[src][e] = {k: {"s0": a0.get(k), "full": af.get(k), "matched": am.get(k)} for k in MKEYS}
R["rq2"] = rq2

# RQ3
def window_fit(s, w):
    s = s[(s.index >= pd.Timestamp(w[0] + "-01")) & (s.index <= pd.Timestamp(w[1] + "-01") + pd.offsets.MonthEnd(0))]
    s = s.dropna()
    if len(s) < 6 or (s <= 0).all():
        return None
    raw = L.evolution_linlog_regressions(s.to_frame("v").astype(float), return_raw=True)
    r2 = {f: float(raw.loc[f, "v"].rsquared) for f in ("lin-lin", "lin-log")}
    return {"r2": r2, "form": best_form(r2), "slope": float(raw.loc["lin-lin", "v"].params.iloc[0]), "n": len(s)}


def monthly_dict(d):
    return pd.Series({pd.Timestamp(k + "-01"): float(v) for k, v in d.items()}).sort_index()


def forecast(s, horizons=(12, 36, 60)):
    pre = s[(s.index >= pd.Timestamp("2012-01-01")) & (s.index < pd.Timestamp("2017-01-01"))].dropna()
    post = s[(s.index >= pd.Timestamp("2017-01-01")) & (s.index <= pd.Timestamp("2025-06-30"))].dropna()
    if len(pre) < 13 or len(post) < 2 or (pre <= 0).any():
        return None
    t0 = pre.index.min()
    x = lambda idx: (1 + (pd.Series(idx) - t0).dt.days).values.astype(float)
    xp, xq = x(pre.index), x(post.index)
    bl = np.polyfit(xp, pre.values, 1)
    be = np.polyfit(xp, np.log10(np.maximum(pre.values, 1e-4)), 1)
    ref = pre[pre.index <= pre.index[-1] - pd.DateOffset(months=12)]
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


def within(a, b):
    return None if a is None or b is None else ("persists" if abs(b - a) <= MARGIN else "does not persist")


def core(x, w):
    act, ms = x["activity"], x["months"]
    S = lambda k: series(x, k, "2012-01", "2025-06")
    sers = {"F1": monthly_dict(act["packages_at_month"]), "F2": S("ecount"),
            "F3": monthly_dict(act.get("monthly_updates", {})).rename(lambda t: t.replace(day=1)),
            "F12": S("impact5"), "F13": S("x_index_in")}
    r = {}
    for F, need in (("F1", False), ("F2", True), ("F3", True), ("F12", True), ("F13", True)):
        pre, post = window_fit(sers[F], PRE), window_fit(sers[F], POST)
        r[F] = {"pre": pre, "post": post, "verdict": verdict_form(pre, post, need), "forecast": forecast(sers[F]),
                "breaks": {b: verdict_form(pre, window_fit(sers[F], (b, POST[1])), need) for b in BREAKS}}
    y16, y24 = act["years"].get("2016", {}), act["years"].get("2024", {})
    r["F4"] = {"2016": y16.get("lorenz80_updated"), "2024": y24.get("lorenz80_updated")}
    r["F4"]["verdict"] = within(r["F4"]["2016"], r["F4"]["2024"])
    r["F5"] = {"2016": y16.get("share_updated"), "2024": y24.get("share_updated")}
    r["F5"]["verdict"] = within(r["F5"]["2016"], r["F5"]["2024"])
    if w:
        a0, a1 = w["activity"]["updates_per_package_share"], act["updates_per_package_share"]
        r["F6"] = {"window": a0, "cutoff": a1,
                   "verdict": "persists" if all(abs(a1[k] - a0[k]) <= MARGIN for k in a0) else "does not persist"}
    m0, m1 = ms["2017-01"], ms["2025-06"]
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
        p, q = window_fit(S(k), PRE), window_fit(S(k), POST)
        r["F10"][k] = {"2017": m0.get(k), "2025": m1.get(k), "pre_slope": p and p["slope"], "post_slope": q and q["slope"],
                       "verdict": "unassessable" if not q else "persists" if q["slope"] > 0 else "does not persist",
                       "breaks": {b: (lambda f: f and f["slope"])(window_fit(S(k), (b, POST[1]))) for b in BREAKS}}
    d3 = lambda m: None if not m.get("toplevel_depth_share") else sum(v for k, v in m["toplevel_depth_share"].items()
                                                                       if k in ("3", "4", "5", "6+"))
    r["F11"] = {"2017": d3(m0), "2025": d3(m1), "median_2017": m0.get("toplevel_depth_median"),
                "median_2025": m1.get("toplevel_depth_median")}
    r["F11"]["verdict"] = within(r["F11"]["2017"], r["F11"]["2025"])
    sv = act.get("survival_since_2017")
    r["F14"] = {"survival": sv, "verdict": "persists" if sv and sv["logrank_p"] < 0.01 and
                sv["median_months_required"] < sv["median_months_not_required"] else "does not persist"}
    r["impact5_share"] = {"2017": m0["impact5"] / m0["vcount"], "2025": m1["impact5"] / m1["vcount"]}
    r["size"] = {"packages_2017": m0["vcount"], "packages_2025": m1["vcount"], "edges_2017": m0["ecount"],
                 "edges_2025": m1["ecount"], "packages_growth": m1["vcount"] / m0["vcount"],
                 "edges_growth": m1["ecount"] / m0["ecount"]}
    return r, m0, m1, d3


AUD = json.load(open("audit.json")) if os.path.exists("audit.json") else {}
rq3 = {}
for e in E:
    x, w = load("s2x", e), load("s2w", e)
    if not x:
        continue
    r, m0, m1, d3 = core(x, w)
    xa = load("s2xa", e) if e == "npm" else None
    if xa:  # npm sensitivity: S2 packages with any status excluded (levels at 2017-01 / 2025-06, cheap-measure growth form)
        a0, a1 = xa["months"]["2017-01"], xa["months"]["2025-06"]
        Sa = lambda k: series(xa, k, "2012-01", "2025-06")
        ya16, ya24 = xa["activity"]["years"].get("2016", {}), xa["activity"]["years"].get("2024", {})
        r["sens_active_only"] = {
            "F2": verdict_form(window_fit(Sa("ecount"), PRE), window_fit(Sa("ecount"), POST), True),
            "F13": verdict_form(window_fit(Sa("x_index_in"), PRE), window_fit(Sa("x_index_in"), POST), True),
            "F4": within(ya16.get("lorenz80_updated"), ya24.get("lorenz80_updated")),
            "F5": within(ya16.get("share_updated"), ya24.get("share_updated")),
            "F7": within(a0.get("lorenz80_in"), a1.get("lorenz80_in")),
            "F8_level": within(a0.get("gini_in"), a1.get("gini_in")),
            "F9": {k: within(a0.get(k), a1.get(k)) for k in ("connected", "required", "dependent", "toplevel")},
            "F11": within(d3(a0), d3(a1)),
            "values_2025": {k: a1.get(k) for k in ("vcount", "ecount", "gini_in", "lorenz80_in", "connected", "required",
                                                    "dependent", "toplevel", "impact5", "tr_out_median")},
            "impact5_share_2025": a1["impact5"] / a1["vcount"] if a1.get("impact5") is not None else None}
    xb = load("s2xb", e)
    if xb:
        rb = core(xb, w)[0]
        r["expl_no_burst"] = {F: (v["verdict"] if "verdict" in v else {k: u["verdict"] for k, u in v.items()
                                  if isinstance(u, dict) and "verdict" in u})
                              for F, v in rb.items() if isinstance(v, dict) and F.startswith("F")}
        r["expl_no_burst"]["size"] = rb["size"]
        r["expl_no_burst"]["impact5_share"] = rb["impact5_share"]
    s = load("s2s", e)
    if s:
        r["sens_dec2025"] = {k: s["months"]["2025-12"].get(k) for k in MKEYS}
        # declared sensitivity: level verdicts with December 2025 in place of June 2025 (same rules, same margin)
        sd = s["months"]["2025-12"]
        r["sens_dec2025_verdicts"] = {
            "F7": within(m0.get("lorenz80_in"), sd.get("lorenz80_in")),
            "F8_level": within(m0.get("gini_in"), sd.get("gini_in")),
            "F9": {k: within(m0.get(k), sd.get(k)) for k in ("connected", "required", "dependent", "toplevel")},
            "F11": within(d3(m0), d3(sd))}
        mv = {"F7": r["F7"]["verdict"], "F8_level": within(m0.get("gini_in"), m1.get("gini_in")),
              "F11": r["F11"]["verdict"], **{"F9." + k: r["F9"][k]["verdict"] for k in r["F9"]}}
        sv2 = dict(r["sens_dec2025_verdicts"]); sv2.update({"F9." + k: v for k, v in sv2.pop("F9").items()})
        r["sens_dec2025_changed"] = sorted(k for k in mv if sv2.get(k) != mv[k])
    un = AUD.get("unassessable", {}).get(e, [])
    r["unassessable_years"] = un
    if any(int(yy) >= 2017 for yy in un):
        for F in r:
            subs = [r[F]] if isinstance(r[F], dict) and "verdict" in r[F] else \
                [v for v in r[F].values() if isinstance(v, dict) and "verdict" in v] if isinstance(r[F], dict) else []
            for v in subs:
                v["verdict_main"] = v["verdict"]
                v["verdict"] = "unassessable"
    rq3[e] = r
R["rq3"] = rq3
# cross-ecosystem rankings
rk = {}
for name, f in (("impact5_share", lambda r, y: r["impact5_share"][y]), ("gini", lambda r, y: r["F8"][y]),
                ("tr_out_median", lambda r, y: r["F10"]["tr_out_median"][y])):
    es = [e for e in E if e in rq3]
    a, b = [f(rq3[e], "2017") for e in es], [f(rq3[e], "2025") for e in es]
    if len(es) >= 3:
        rho = float(spearmanr(a, b).statistic)
        rk[name] = {"rho": rho, "persists": rho >= 0.6}
R["rq3_rankings"] = rk
# verdict tallies
tally = {}
for e, r in rq3.items():
    for F, v in r.items():
        vs = [v["verdict"]] if isinstance(v, dict) and "verdict" in v else \
             [x["verdict"] for x in v.values() if isinstance(x, dict) and "verdict" in x] if isinstance(v, dict) else []
        for vv in vs:
            tally.setdefault(F, {}).setdefault(vv, 0)
            tally[F][vv] += 1
R["rq3_tally"] = tally
R["rq3_total"] = {k: sum(t.get(k, 0) for t in tally.values()) for k in
                  ("persists", "does not persist", "indeterminate", "unassessable")}
# post hoc (added after review, labelled so in the paper): totals by family of finding, and margin sensitivity
GROWTH = ("F1", "F2", "F3", "F12", "F13")
for name, keep in (("growth", lambda F: F in GROWTH), ("other", lambda F: F not in GROWTH and F.startswith("F"))):
    R["rq3_total_" + name] = {k: sum(t.get(k, 0) for F, t in tally.items() if keep(F)) for k in
                              ("persists", "does not persist", "indeterminate")}


def _verdicts(r):
    for F, v in r.items():
        if not F.startswith("F"):
            continue
        if isinstance(v, dict) and "verdict" in v:
            yield F, v["verdict"]
        elif isinstance(v, dict):
            for k, u in v.items():
                if isinstance(u, dict) and "verdict" in u:
                    yield F + "." + k, u["verdict"]


_main = MARGIN
R["rq3_margin_sens"] = {}
for m in (0.02, 0.10):
    MARGIN = m
    tot, changed = {}, 0
    for e in rq3:
        x, w = load("s2x", e), load("s2w", e)
        alt = dict(_verdicts(core(x, w)[0]))
        for k, v in _verdicts(rq3[e]):
            tot[alt[k]] = tot.get(alt[k], 0) + 1
            changed += alt[k] != v
    R["rq3_margin_sens"][f"m{int(round(m * 100)):02d}"] = {"margin": m, "persists": tot.get("persists", 0),
                                                           "does_not_persist": tot.get("does not persist", 0),
                                                           "indeterminate": tot.get("indeterminate", 0),
                                                           "changed": changed}
MARGIN = _main
for f in ("pilot.json", "audit.json"):
    if os.path.exists(f):
        R[f.split(".")[0]] = json.load(open(f))
# coverage audit, pooled over the release years of the original window (descriptive)
if "audit" in R:
    agg = {}
    for x in R["audit"].get("coverage_s0", []):
        g = agg.setdefault(x["other"], {}).setdefault(x["eco"], {"n": 0, "matched": 0, "same_day": 0, "s0_with_deps": 0,
                                                                 "both_with_deps": 0})
        for k in g:
            g[k] += x.get(k, 0)
    for o in agg.values():
        for g in o.values():
            g["share_matched"] = g["matched"] / g["n"] if g["n"] else None
            g["share_same_day"] = g["same_day"] / g["matched"] if g["matched"] else None
            g["share_deps_kept"] = g["both_with_deps"] / g["s0_with_deps"] if g["s0_with_deps"] else None
    sy = {}
    for x in R["audit"].get("s2_years", []):
        if 2017 <= x["year"] <= 2025 and x["n"]:
            g = sy.setdefault(x["eco"], {"min_dated": 1.0, "min_with_deps": 1.0})
            g["min_dated"] = min(g["min_dated"], x["dated"] / x["n"])
            g["min_with_deps"] = min(g["min_with_deps"], x["with_deps"] / x["n"])
    R["audit_summary"] = {"coverage": agg, "s2_post_years": sy}
# exploratory, added after the run (not in the frozen plan): months after January 2017 in which the S2 snapshot's
# dependency count grows by more than design.jump_ratio over the previous month; descriptive only, no cause attributed
JUMP = 1.15
R["design"]["jump_ratio"] = JUMP
R["design"]["jump_pct"] = round((JUMP - 1) * 100)
jumps = {}
for e in E:
    x = load("s2x", e)
    if not x:
        continue
    ks = sorted(k for k in x["months"] if k >= "2017-01")
    for a, b in zip(ks, ks[1:]):
        ma, mb = x["months"][a], x["months"][b]
        if ma.get("ecount") and mb.get("ecount") and mb["ecount"] / ma["ecount"] > JUMP:
            jumps.setdefault(e, []).append({"month": b, "vcount_before": ma["vcount"], "vcount_after": mb["vcount"],
                                            "ecount_before": ma["ecount"], "ecount_after": mb["ecount"],
                                            "new_packages": mb["vcount"] - ma["vcount"],
                                            "new_edges": mb["ecount"] - ma["ecount"],
                                            "edges_per_new_package": ((mb["ecount"] - ma["ecount"]) / (mb["vcount"] - ma["vcount"])
                                                                      if mb["vcount"] > ma["vcount"] else None),
                                            "gini_before": ma["gini_in"], "gini_after": mb["gini_in"]})
R["s2_jumps"] = jumps
# summaries of RQ-C quoted in the text (descriptive)
GF = ("F1", "F2", "F3", "F12", "F13")
R["rq3_total"]["all"] = sum(R["rq3_total"].values())
R["design"]["verdicts_per_eco"] = R["rq3_total"]["all"] // max(1, len(rq3))
R["design"]["growth_findings"] = len(GF)
rob = {"same_all_starts": 0, "total": 0}
fc = {}
for e, r in rq3.items():
    for F in GF:
        b = r[F].get("breaks", {})
        if b:
            rob["total"] += 1
            rob["same_all_starts"] += len(set(b.values())) == 1
        for h, f in (r[F].get("forecast") or {}).items():
            if isinstance(f, dict) and None not in (f.get("lin"), f.get("exp"), f.get("naive")):
                g = fc.setdefault(h, {"n": 0, "naive_best": 0, "lin_best": 0, "exp_best": 0})
                g["n"] += 1
                g[min(("lin", "exp", "naive"), key=lambda k: f[k]) + "_best"] += 1
R["rq3_breaks"] = rob
# planned break-date sensitivity for the slope-based findings F8 (slope sign) and F10 (positive slope): same sign at all starts
_sb = {"same_all_starts": 0, "total": 0}
for e, r in rq3.items():
    for b in [r["F8"]["breaks"]] + [r["F10"][k]["breaks"] for k in r["F10"]]:
        sg = [None if v is None else v > 0 for v in b.values()]
        if None in sg:
            continue
        _sb["total"] += 1
        _sb["same_all_starts"] += len(set(sg)) == 1
R["rq3_breaks_slope"] = _sb
R["rq3_forecast_summary"] = fc
if "npm" in rq3 and "sens_active_only" in rq3["npm"]:
    sa, rn = rq3["npm"]["sens_active_only"], rq3["npm"]
    m0n = load("s2x", "npm")["months"]
    main = {"F2": rn["F2"]["verdict"], "F13": rn["F13"]["verdict"], "F4": rn["F4"]["verdict"], "F5": rn["F5"]["verdict"],
            "F7": rn["F7"]["verdict"], "F8_level": within(m0n["2017-01"]["gini_in"], m0n["2025-06"]["gini_in"]),
            "F11": rn["F11"]["verdict"], **{"F9." + k: rn["F9"][k]["verdict"] for k in rn["F9"]}}
    sens = {k: v for k, v in sa.items() if isinstance(v, str)}
    sens.update({"F9." + k: v for k, v in sa["F9"].items()})
    rn["sens_active_only_changed"] = sorted(k for k in main if sens.get(k) != main[k])
    rn["sens_active_only_compared"] = len(main)
R["s2_jumps_total"] = {e: {"new_edges": sum(j["new_edges"] for j in v),
                           "share_of_2025_edges": (sum(j["new_edges"] for j in v) / rq3[e]["size"]["edges_2025"]
                                                  if rq3[e]["size"]["edges_2025"] else None)}
                       for e, v in jumps.items() if e in rq3}
os.makedirs(os.path.dirname(RES) or ".", exist_ok=True)


def clean(o):
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if math.isnan(o) or math.isinf(o) else float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


# Amendment R1 (post hoc, added after review): results_r1.py output stored under "r1" when present; nothing above changes
_r1 = os.path.join(os.path.dirname(RES) or ".", "r1.json")
json.dump(clean(R), open(RES, "w"), indent=1)
if os.path.exists(_r1):  # the frozen aggregate above stays as it was; the combined export is a separate file
    R["r1"] = json.load(open(_r1))
    json.dump(clean(R), open(os.path.join(os.path.dirname(RES) or ".", "results_with_r1.json"), "w"), indent=1)
print("RQ1", rq1["compared"], rq1["deviating"], "| RQ2", {s: (rq2[s].get("fields"), rq2[s].get("disagreements")) for s in
      ("s1w", "s2w")}, "| RQ3", R["rq3_total"])
