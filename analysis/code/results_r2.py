"""Amendment R2 results (PLAN.md, Amendment R2): reads out/<config>/<eco>.json (blocks `months`, `activity`, `r2`), the ledger
r2_claims.json and results/r1.json (R1.C flagged ecosystems, c_e), calls r2_stats (slope_test, gate, holm, f14_pooled, f16) and
writes results/r2.json: every cell with its values, window statuses (primary s2xo and each comparison), class, flags, family
counts. Nothing is computed unless this file is run on the server after the code freeze.

usage: python results_r2.py <out dir> <results/r2.json> [--gate results/r2_gate.json] [--quick] [--no-gate-run] [--break-b N]
  --break-b N   break test replicates (default: env R2_BREAK_B; with neither the break test is not run, --quick -> 99);
                results/r2.json gets `breaks` (Holm over the testable series)
  --quick       B = 99 bootstrap replicates (fixture runs only)
  --no-gate-run only read the gate file; a (family, grid, n) not in it is `descriptive only (gate not run)`
The gate file is the stored output of r2_stats.gate keyed "family|grid|n" (computed here when missing and --no-gate-run is absent).

Expected input keys (adapters below; one function per measure; P3 reconciles). Fallback = the frozen layout:
  series (monthly dict "YYYY-MM": value): r2["series"][name] else frozen: packages_at_month <- activity.packages_at_month,
     monthly_updates <- activity.monthly_updates, ecount, gini_in, x_index_in, impact5, tr_ratio, connected, dependent,
     required <- months[m][name] (months with vcount 0 dropped), "ecount/vcount" <- months[m].ecount / vcount.
  level, snapshot ("YYYY-MM"): r2["share_above_80_in"][m]; r2["tr_out_share_ge"][m][str(N)]; connected/dependent/required <-
     months[m]; toplevel_depth_share[>=k] <- sum of months[m].toplevel_depth_share bins >= k.
  level, year ("YYYY"): r2["share_above_80_updates"][y]; r2["updates_by_age_lt12"][y] else the sum of activity.years[y]
     .updates_by_age_share over the ledger's `bins`.
  survival: r2["intervals_file"] (parquet/csv; columns eco, package, start, duration_days, event, required), relative to the
     config dir; windows are cut here (starts inside, censored at the window end).
r2_stats result keys expected: slope_test -> slope, ci95, p_plus, p_minus, n, ar_order; gate -> passed; f14_pooled -> rmst_diff,
  ci99, ci95, status (holds/fails/not distinguishable/not estimable); f16 -> {eco: {"required"|"not_required": {p60, ci95,
  status}, status}}; gate -> {"passed", "details"} stored under "family|grid|n" (same format in the cache file).
"""
import json, math, os, sys
import numpy as np
import pandas as pd
import r2_classify as C

E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
HERE = os.path.dirname(os.path.abspath(__file__))
PRE0, PRE1 = "2012-01", "2017-01"
FALLBACK_CE = "2025-06"
FALLBACK_POST = "2025-06"
GATE_FAMS = ("G", "T")
MONTHS_KEYS = ("ecount", "gini_in", "x_index_in", "impact5", "tr_ratio", "connected", "dependent", "required", "toplevel",
               "tr_out_median")
ADAPTER_KEYS = {
    "series": "r2['series'][name] or frozen months[m][name] / activity.{packages_at_month,monthly_updates}",
    "levels": ["r2.share_above_80_in[m]", "r2.share_above_80_updates[y]", "r2.tr_out_share_ge[m][N]",
               "r2.updates_by_age_lt12[y] (else frozen bins from the ledger)", "months[m].toplevel_depth_share bins"],
    "survival": "r2.intervals_file",
}


# ------------------------------------------------------------------ io
def jload(p):
    return json.load(open(p, encoding="utf8")) if os.path.exists(p) else None


class Data:
    def __init__(self, out):
        self.out, self.cache = out, {}

    def get(self, cfg, eco):
        k = (cfg, eco)
        if k not in self.cache:
            self.cache[k] = jload(f"{self.out}/{cfg}/{eco}.json")
        return self.cache[k]

    def intervals(self, cfg, eco):
        d = self.get(cfg, eco)
        f = ((d or {}).get("r2") or {}).get("intervals_file")
        if not f:
            return None
        p = f if os.path.isabs(f) else os.path.join(self.out, cfg, f)
        if not os.path.exists(p):
            return None
        df = pd.read_parquet(p) if p.endswith(".parquet") else pd.read_csv(p)
        df["start"] = pd.to_datetime(df["start"])
        df["eco"] = eco if "eco" not in df else df["eco"]
        return df


# ------------------------------------------------------------------ adapters (one per measure; ledger measure -> reader)
def _months(d, key):
    ms = (d or {}).get("months") or {}
    ds, vs = [], []
    for m in sorted(ms):
        if ms[m].get("vcount", 1) == 0:
            continue
        v = ms[m].get(key)
        if C.isnum(v):
            ds.append(m)
            vs.append(float(v))
    return ds, vs


def _dict_series(dct):
    ks = sorted(dct)
    return ks, [dct[k] for k in ks]


def series_of(d, measure):
    """(dates, values) of a monthly series cell measure; None if the data does not hold it."""
    if d is None:
        return None
    s = ((d.get("r2") or {}).get("series") or {})
    name = {"ecount/vcount": "ecount_per_vcount"}.get(measure, measure)
    if name in s:
        return _dict_series(s[name])
    act = d.get("activity") or {}
    if measure in ("packages_at_month", "monthly_updates", "changeability") and measure in act:
        return _dict_series(act[measure])
    if measure == "ecount/vcount":
        ms = d.get("months") or {}
        ds = [m for m in sorted(ms) if ms[m].get("vcount")]
        return ds, [ms[m]["ecount"] / ms[m]["vcount"] for m in ds]
    if measure in MONTHS_KEYS and d.get("months"):
        return _months(d, measure)
    return None


def level_of(d, cell, date, year):
    """Level value of a level cell at snapshot `date` ("YYYY-MM") or `year` ("YYYY"); None = missing / not available."""
    if d is None:
        return None
    r2 = d.get("r2") or {}
    ms, yr = d.get("months") or {}, ((d.get("activity") or {}).get("years") or {})
    m, meas = ms.get(date) or {}, cell["measure"]
    if meas == "share_above_80(in)":
        return (r2.get("share_above_80_in") or {}).get(date)
    if meas == "share_above_80(updates)":
        return (r2.get("share_above_80_updates") or {}).get(str(year))
    if meas.startswith("tr_out_share_ge"):
        return ((r2.get("tr_out_share_ge") or {}).get(date) or {}).get(str(cell.get("n_min")))
    if meas.startswith("toplevel_depth_share[>="):
        k = int(meas.split(">=")[1].rstrip("]"))
        b = m.get("toplevel_depth_share")
        if not b or not m.get("vcount"):
            return None
        return sum(v for kk, v in b.items() if int(kk.rstrip("+")) >= k)
    if meas in ("updates_by_age_lt3", "updates_by_age_gt2y"):  # F15n, F15o (r2 block only; no frozen fallback)
        return (r2.get(meas) or {}).get(str(year))
    if meas == "wcc_largest_share_connected":  # F18 (r2 block, detail months only)
        return (r2.get(meas) or {}).get(date)
    if meas == "impact5_share":  # F19: impact5 / packages in the snapshot
        if not m.get("vcount") or not C.isnum(m.get("impact5")):
            return None
        return m["impact5"] / m["vcount"]
    if meas.startswith("updates_by_age_share"):
        if str(year) in (r2.get("updates_by_age_lt12") or {}):
            return r2["updates_by_age_lt12"][str(year)]
        b = (yr.get(str(year)) or {}).get("updates_by_age_share")
        if not b or not (yr.get(str(year)) or {}).get("updates"):
            return None
        return sum(b.get(x, 0) for x in cell.get("bins", []))
    if meas == "share_updated":
        return (yr.get(str(year)) or {}).get("share_updated")
    if meas in ("connected", "dependent", "required", "gini_in", "tr_ratio", "tr_out_median") or meas in m:
        if not m.get("vcount"):
            return None
        return m.get(meas)
    if meas == "toplevel_share":
        return m.get("toplevel") if m.get("vcount") else None
    return None


# ------------------------------------------------------------------ windows
def month_end(m):
    return (pd.Timestamp(m + "-01") + pd.offsets.MonthEnd(0)).normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)


def window_intervals(df, w0, w1, label=None):
    """Intervals of window `label`. The intervals file stores a `window` column (pre: starts 2012-01-01 <= t < 2017-01-01,
    censored 2017-01-01; post: starts 2017-01-01 .. c_e); when the file has it the stored label decides (no date re-cut, so
    January-2017 post intervals never enter the pre window). Without the column: starts inside [w0, end of month w1] (the
    pre window ends before 2017-01-01 for label `pre`); those still open at the window end are censored there."""
    # R2-AMBIGUOUS: both windows end at the last day of their end month (pre: 2016-12-31, post: end of month(c_e))
    if label is not None and "window" in df.columns and (df["window"] == label).any():
        return df[df["window"] == label].copy()
    s, e = pd.Timestamp(w0 + "-01"), month_end(w1)
    if label == "pre" and w1 == PRE1:
        e = pd.Timestamp(PRE1 + "-01") - pd.Timedelta(seconds=1)
    x = df[(df["start"] >= s) & (df["start"] <= e)].copy()
    room = (e - x["start"]).dt.total_seconds() / 86400.0
    over = x["duration_days"] > room
    x.loc[over, "duration_days"] = room[over]
    x.loc[over, "event"] = 0
    return x


def specs(r1, eco):
    ce = ((r1.get("cutoff") or {}).get("month_c_e") or {}).get(eco, FALLBACK_CE)
    ps = ((r1.get("cutoff") or {}).get("post_snapshot") or {}).get(eco, FALLBACK_POST)
    return {"main": {"pre": dict(w0=PRE0, w1=PRE1, snap="2017-01", year="2016"),
                     "post": dict(w0=PRE1, w1=ce, snap=ps, year="2024")},
            "ovl": {"ovl": dict(w0=PRE1, w1="2020-01", snap="2020-01", year="2019")},
            "s0pre": {"pre": dict(w0=PRE0, w1=PRE1, snap="2017-01", year="2016")}}


def flagged_ecos(r1):
    return sorted(((r1.get("undetermined") or {}).get("ecosystems") or {}))


# ------------------------------------------------------------------ evaluation of one cell
class Ctx:
    """Shared state: data, stats module, gate cache, collection mode (first pass records the (family, grid, n) to calibrate)."""

    def __init__(self, data, stats, gate, B, m_by_family, gate_run=True, holm=None):
        self.data, self.S, self.gate, self.B = data, stats, gate, B
        self.m, self.collect, self.need, self.gate_run = m_by_family, False, {}, gate_run
        self.holm = holm or (stats.holm if stats is not None else C.holm_local)
        self.slopes = {}

    def gate_ok(self, fam, grid, n):
        key = f"{fam}|{grid}|{n}"
        if self.collect:
            self.need[key] = (fam, grid, n)
            return False
        r = self.gate.get(key)
        if r is None:
            return False
        return bool(r["passed"])

    def slope(self, prep, seed):
        k = (tuple(prep["dates"]), tuple(np.round(prep["y"], 12)), seed)
        if k not in self.slopes:
            self.slopes[k] = self.S.slope_test(np.asarray(prep["t"]), np.asarray(prep["y"]), seed, B=self.B)
        return self.slopes[k]


def win_from_prep(ctx, cell, prep, scale, inferential, gate_state):
    """gate_state: dict collecting reasons; inference only if `inferential` and the gate passes (decided by the caller for
    the cell's windows together)."""
    if prep["state"] == "ok" and inferential and gate_state["ok"]:
        return C.make_window(prep, ctx.slope(prep, 18 + cell["seed_index"]), True, scale)
    w = C.make_window(prep, None, False, scale)
    if w["kind"] == "descriptive" and prep["state"] == "ok":
        w["reason"] = gate_state.get("reason") or "descriptive only (not eligible, flagged, or gate)"
    return w


def cell_gate(ctx, cell, preps):
    """A cell is inferential only if the gate passes for every window length; otherwise descriptive in all windows (A5)."""
    if any(p["state"] != "ok" for p in preps):
        return {"ok": False, "reason": None}
    oks = [ctx.gate_ok(cell["family"], (cell.get("grid") or "monthly"), p["n"]) for p in preps]  # every length is recorded
    ok = all(oks)
    return {"ok": ok, "reason": None if ok else "descriptive only (calibration gate failed or not run)"}


def eval_series(ctx, cell, dA, dB, wspec, scale, inferential, windows, paired=False):
    """Windows of a series cell on one side (dB None) or aligned on two sides. Returns {window: win} or ({..}, {..})."""
    paired = paired or dB is not None  # a missing comparator file is still a comparison: missing, never single-source
    sa = series_of(dA, cell["measure"])
    sb = series_of(dB, cell["measure"]) if dB is not None else None
    if sa is None or (paired and sb is None):
        why = "missing (comparator output not found)" if paired and dB is None else "missing (measure not in output)"
        miss = {"kind": "missing", "reason": why}
        a = {w: dict(miss) for w in windows}
        return (a, {w: dict(miss) for w in windows}) if paired else a
    preps = {}
    for w in windows:
        s = wspec[w]
        if dB is None:
            preps[w] = (C.prepare_series(sa[0], sa[1], (cell.get("grid") or "monthly"), scale, s["w0"], s["w1"]),)
        else:
            preps[w] = C.aligned_preps(sa[0], sa[1], sb[0], sb[1], (cell.get("grid") or "monthly"), scale, s["w0"], s["w1"])
    side = 2 if paired else 1
    outs = [{}, {}]
    for i in range(side):
        gs = cell_gate(ctx, cell, [preps[w][i] for w in windows])
        for w in windows:
            outs[i][w] = win_from_prep(ctx, cell, preps[w][i], scale, inferential, gs)
    return (outs[0], outs[1]) if paired else outs[0]


def eval_level(cell, dA, wspec, windows):
    out = {}
    for w in windows:
        s = wspec[w]
        v = level_of(dA, cell, s["snap"], s["year"]) if dA is not None else None
        if cell.get("threshold"):
            out[w] = C.level_window(v, cell["threshold"])
        else:  # no threshold (not eligible): value only
            out[w] = {"kind": "missing", "reason": "descriptive value only", "value": v} if v is None else {
                "kind": "value", "value": float(v)}
    return out


def eval_g0(cell, dA, wspec, windows):
    s = series_of(dA, cell["measure"]) if dA is not None else None
    return {w: (C.g0_window(s[0], s[1], wspec[w]["w1"]) if s else {"kind": "missing", "reason": "missing (measure not in output)"})
            for w in windows}


def steps_with_decrease(dates, values, w0, w1):
    m = {d: v for d, v in zip(dates, values) if C.isnum(v) and w0 <= d <= w1}
    n = dec = 0
    for d in sorted(m):
        mm = C.mi(d) - 12
        p = "%04d-%02d" % (mm // 12, mm % 12 + 1)
        if p in m:
            n += 1
            dec += m[d] < m[p]
    return {"steps": n, "decreases": dec}


def eval_f14(ctx, cfg, ecos, wspec, windows, B=999):
    out = {}
    if ctx.collect:
        return {w: {"kind": "missing", "reason": "collect pass"} for w in windows}
    frames = {e: ctx.data.intervals(cfg, e) for e in ecos}
    if any(v is None for v in frames.values()) or not frames:
        return {w: {"kind": "missing", "reason": "comparison unavailable / missing (no intervals)"} for w in windows}
    for w in windows:
        parts = [window_intervals(frames[e], wspec[e][w]["w0"], wspec[e][w]["w1"], w) for e in ecos]
        df = pd.concat(parts, ignore_index=True)
        out[w] = C.f14_window(ctx.S.f14_pooled(df, B=B, seed=18))
    return out


def eval_f16(ctx, cfg, eco, wspec, windows, B=999):
    df = None if ctx.collect else ctx.data.intervals(cfg, eco)
    if df is None:
        return {w: {"kind": "missing", "reason": "comparison unavailable / missing (no intervals)"} for w in windows}
    out = {}
    for w in windows:
        res = ctx.S.f16(window_intervals(df, wspec[w]["w0"], wspec[w]["w1"], w), B=B, seed=18)
        out[w] = C.f16_window(res.get(eco))  # r2_stats.f16 returns {eco: {required, not_required, status}}
    return out


def eval_cell(ctx, cell, cfg, spec_key, windows, scale=None, partner=None):
    """Windows of one cell on config `cfg` (and aligned against `partner` for series). Returns wins (or a pair)."""
    eco = cell["ecosystem"]
    wspec = {w: v for w, v in specs(ctx.r1, eco if eco != "pooled" else E[0])[spec_key].items()}
    dA = ctx.data.get(cfg, eco) if eco != "pooled" else None
    dB = ctx.data.get(partner, eco) if partner else None
    kind = cell["kind"]
    if cell["measure"].startswith("rmst365") or kind == "survival" and eco == "pooled":
        nf = [e for e in E if e not in ctx.flagged]
        ws = {e: specs(ctx.r1, e)[spec_key] for e in nf}
        return eval_f14(ctx, cfg, nf, ws, windows)
    if cell["measure"].startswith("p_next_release_60d"):
        return eval_f16(ctx, cfg, eco, wspec, windows)
    if cell["family"] == "G0":
        return eval_g0(cell, dA, wspec, windows)
    if kind == "level":
        return eval_level(cell, dA, wspec, windows)
    infer = cell["eligible"] and cell["family"] in GATE_FAMS and eco not in ctx.flagged
    return eval_series(ctx, cell, dA, dB, wspec, scale or cell.get("scale") or "y", infer, windows, paired=partner is not None)


# ------------------------------------------------------------------ driver
def other_scale(s):
    return "ln" if s == "y" else "y"


def ratio_block(wins):
    pre, post = wins.get("pre", {}), wins.get("post", {})
    return C.slope_ratio(pre.get("slope"), post.get("slope"))


def eligible_keys(cells, flagged, fam):
    return [c["cell"] for c in cells if c["family"] == fam and c["eligible"] and c["ecosystem"] not in flagged]


def build(out, ledger, r1, stats, gate_cache=None, B=1999, gate_run=True):
    flagged = flagged_ecos(r1)
    cells = ledger["cells"]
    byid = {c["cell"]: c for c in cells}
    m_nf = {f: len(eligible_keys(cells, flagged, f)) for f in ("G0", "G", "S", "T", "U")}
    gate = {} if gate_cache is None else gate_cache
    data = Data(out)
    ctx = Ctx(data, stats, gate, B, m_nf, gate_run)
    ctx.flagged, ctx.r1 = set(flagged), r1

    def run_all(collect):
        ctx.collect = collect
        res = {}
        for c in cells:
            k = c["cell"]
            eco = c["ecosystem"]
            ser = c["kind"] == "series" and c["family"] in GATE_FAMS
            surv = c["kind"] == "survival"
            r = {"main": eval_cell(ctx, c, "s2xo", "main", ["pre", "post"]),
                 "td": (eval_cell(ctx, c, "s2xro", "main", ["pre", "post"]) if c["eligible"] else None), "pairs": {}}
            if ser and c["eligible"] and c.get("scale_sensitivity"):
                r["sens"] = eval_cell(ctx, c, "s2xo", "main", ["pre", "post"], scale=c["scale_sensitivity"])
            P = r["pairs"]
            if not surv and c["eligible"]:
                # S1 vs S2 overlap, S0 vs s2xo (pre), registry vs s2xo (Cargo, CRAN): series aligned on common dates
                P["ov"] = ((eval_cell(ctx, c, "s1l", "ovl", ["ovl"], partner="s2l")) if ser else
                           (eval_cell(ctx, c, "s1l", "ovl", ["ovl"]), eval_cell(ctx, c, "s2l", "ovl", ["ovl"])))
                P["s0"] = ((eval_cell(ctx, c, "s0", "s0pre", ["pre"], partner="s2xo")) if ser else
                           (eval_cell(ctx, c, "s0", "s0pre", ["pre"]), {"pre": r["main"]["pre"]}))
                if eco in ("cargo", "cran"):
                    P["rg"] = ((eval_cell(ctx, c, "rgx", "main", ["pre", "post"], partner="s2xo")) if ser else
                               (eval_cell(ctx, c, "rgx", "main", ["pre", "post"]), r["main"]))
            elif c["eligible"] and eco in ("cargo", "cran") and c["measure"].startswith("p_next"):
                P["rg"] = (eval_cell(ctx, c, "rgx", "main", ["pre", "post"]), r["main"])
            res[k] = r
        return res

    # pass 1: which (family, grid, n) must be calibrated; then the gate; pass 2: the real evaluation
    run_all(True)
    for key, (fam, grid, n) in sorted(ctx.need.items()):
        if key not in gate and gate_run and stats is not None:
            gate[key] = stats.gate(n, fam, grid, m_nf[fam], seed_base=1801)
    R = run_all(False)
    return assemble(ctx, ledger, r1, R, flagged, m_nf), gate


def pair_to_sides(v):
    return v if isinstance(v, tuple) else (v, None)


def assemble(ctx, ledger, r1, R, flagged, m_nf):
    cells = ledger["cells"]
    byid = {c["cell"]: c for c in cells}
    holm = ctx.holm
    flags, notes = {c["cell"]: [] for c in cells}, {c["cell"]: [] for c in cells}
    out_cells = {}
    elig = [c for c in cells if c["eligible"]]
    unfl = [c for c in elig if c["ecosystem"] not in flagged]

    # ---- classes (primary s2xo), one family at a time, flagged cells never in a test set
    cls = {}
    for fam in ("G0", "G", "S", "T", "U"):
        fc = {c["cell"]: {"pre": R[c["cell"]]["main"]["pre"], "post": R[c["cell"]]["main"]["post"], "d": c.get("direction") or "+"}
              for c in unfl if c["family"] == fam}
        cls.update(C.classify_family(fc, C.ALPHA, holm))
    # ---- comparisons
    comps = {}

    def run_cmp(name, subset, getA, getB, windows, flag):
        A = {c["cell"]: getA(c) for c in subset}
        B = {c["cell"]: getB(c) for c in subset}
        ok = [k for k in A if A[k] is not None and B[k] is not None]
        res = {}
        for fam in ("G0", "G", "S", "T", "U"):
            ks = [k for k in ok if byid[k]["family"] == fam]
            res.update(C.compare_sets({k: A[k] for k in ks}, {k: B[k] for k in ks}, windows, C.ALPHA, holm))
        for c in subset:
            k = c["cell"]
            if k not in res:
                res[k] = {"available": False, "differs": False, "annotation": "comparison unavailable"}
                notes[k].append(f"comparison unavailable ({name})")
            elif not res[k]["available"]:
                notes[k].append(f"comparison unavailable ({name})")
            elif res[k]["differs"]:
                flags[k].append(flag)
        comps[name] = res

    for c in elig:
        if c["ecosystem"] in flagged:
            flags[c["cell"]].append("flagged ecosystem")
        elif any(R[c["cell"]]["main"][w]["kind"] == "missing" for w in ("pre", "post")):
            flags[c["cell"]].append("primary missing")
    # scale comparison
    sc = [c for c in unfl if "sens" in R[c["cell"]]]
    A = {c["cell"]: R[c["cell"]]["main"] for c in sc}
    B = {c["cell"]: R[c["cell"]]["sens"] for c in sc}
    sres = {}
    for fam in ("G", "T"):
        ks = [k for k in A if byid[k]["family"] == fam]
        sres.update(C.compare_sets({k: A[k] for k in ks}, {k: B[k] for k in ks}, ["pre", "post"], C.ALPHA, holm))
    for k, v in sres.items():
        if v["available"] and v["differs"]:
            flags[k].append("scale-dependent")
        if not v["available"]:
            notes[k].append("sensitivity scale unavailable (ln undefined or missing)")
    comps["scale"] = sres
    run_cmp("taken_down", unfl, lambda c: R[c["cell"]]["main"], lambda c: R[c["cell"]]["td"], ["pre", "post"],
            "sensitive to taken-down packages")
    pick = lambda name: (lambda c, i: (R[c["cell"]]["pairs"].get(name) or (None, None))[i])
    run_cmp("s1_s2", unfl, lambda c: pick("ov")(c, 0), lambda c: pick("ov")(c, 1), ["ovl"], "source-sensitive (S1/S2)")
    run_cmp("s0_pre", unfl, lambda c: pick("s0")(c, 0), lambda c: pick("s0")(c, 1), ["pre"], "source-sensitive (pre)")
    reg = [c for c in unfl if c["ecosystem"] in ("cargo", "cran")]
    run_cmp("registry", reg, lambda c: pick("rg")(c, 0), lambda c: pick("rg")(c, 1), ["pre", "post"],
            "source-sensitive (registry)")

    # ---- records and tables
    recs = {f: [] for f in ("G0", "G", "S", "T", "U")}
    for c in cells:
        k = c["cell"]
        main = R[k]["main"]
        mode = C.cell_mode(main) if main["pre"]["kind"] != "value" else "value"
        cl = cls.get(k)
        fl = [f for f in C.FLAG_ORDER if f in flags[k]]
        rec = {"cell": k, "eco": c["ecosystem"], "eligible": c["eligible"], "flags": fl, "mode": (cl or {}).get("mode", mode),
               "class": (cl or {}).get("class"), "comparison_unavailable": any(n.startswith("comparison unavailable") for n in notes[k])}
        if c["eligible"] and c["ecosystem"] in flagged:
            rec["mode"] = mode
        if c["family"] in recs:
            recs[c["family"]].append(rec)
        sens = R[k].get("sens")
        oc = {"cell": k, "component": c["component"], "family": c["family"], "ecosystem": c["ecosystem"],
              "eligible": c["eligible"], "reason": c["reason"], "measure": c["measure"], "claim": c["claim"], "page": c["page"],
              "temporal_comparison": c.get("comparison"), "threshold": c.get("threshold"), "scale": c.get("scale"),
              "scale_sensitivity": c.get("scale_sensitivity"), "flagged_ecosystem": c["ecosystem"] in flagged,
              "windows": {"s2xo": main, "s2xro": R[k]["td"]}, "class": rec["class"], "mode": rec["mode"],
              "tests": (cl or {}).get("tests"), "flags": fl, "counted_under": C.first_flag(fl), "annotations": notes[k]}
        if sens:
            oc["windows"]["s2xo_sensitivity_scale"] = sens
            oc["slope_ratio"] = {c["scale"]: ratio_block(main), c["scale_sensitivity"]: ratio_block(sens)}
            oc["ratio_scale_dependent"] = C.ratio_scale_dependent(*oc["slope_ratio"].values())
        elif c["kind"] == "series":
            oc["slope_ratio"] = {c.get("scale") or "y": ratio_block(main)}
        for nm, key in (("rgx", "rg"), ("s1l_s2l", "ov"), ("s0", "s0")):
            if R[k]["pairs"].get(key) is not None:
                oc["windows"][nm] = R[k]["pairs"][key]
        if c.get("continuously") and c["kind"] == "series":
            s = series_of(ctx.data.get("s2xo", c["ecosystem"]), c["measure"])
            sp = specs(ctx.r1, c["ecosystem"])["main"]
            if s:
                oc["steps_with_decrease"] = {w: steps_with_decrease(s[0], s[1], sp[w]["w0"], sp[w]["w1"]) for w in ("pre", "post")}
        out_cells[k] = oc
    fams = {}
    for f, r in recs.items():
        t = C.family_table(r, eligible_all=ledger["families"][f]["m"])
        t["m_gate"] = m_nf[f]
        fams[f] = t
    return {"cells": out_cells, "families": fams, "comparisons": comps}


# ------------------------------------------------------------------ break test (PLAN R2.F)
BREAK_SERIES = (("packages_at_month", "monthly", True), ("ecount", "monthly", True), ("monthly_updates", "monthly", True),
                ("impact5", "quarterly", False), ("x_index_in", "monthly", False))  # (measure, grid, ln); F1-F3 ln y, F12, F13 y
BREAK_ALPHA = 0.05


def scheduled_periods(first, w1, grid):
    """Scheduled observation months ("YYYY-MM") of a break-test series from `first` to `w1`: every month (monthly) or Jan, Apr,
    Jul, Oct (quarterly)."""
    ms = [d.strftime("%Y-%m") for d in pd.period_range(first, w1, freq="M").to_timestamp()]
    return [m for m in ms if grid != "quarterly" or int(m[5:7]) in (1, 4, 7, 10)]


def break_input(d, measure, grid, ln, w1):
    """First differences of one break-test series on the span 2012-01..w1 from its first non-zero month (before logs and
    differencing). Returns (z_diff or None, undefined_log, reason): undefined_log = ln y meets a zero after the first non-zero
    month; None z = the series is untestable, `reason` says why: the data does not hold it, it never leaves zero, or a scheduled
    period (every month; every quarter start for quarterly series) from the first non-zero month to w1 is missing or not a
    number ("gap at <month>"). A gap is never bridged: differencing across it would give a multi-period change as one first
    difference. An untestable series has p None and is outside Holm's family (breaks, holm_adjusted)."""
    s = series_of(d, measure)
    if s is None:
        return None, False, "missing (measure not in output)"
    obs = {m: float(v) for m, v in zip(*s) if C.isnum(v) and "2012-01" <= m <= w1}
    if grid == "quarterly":
        obs = {m: v for m, v in obs.items() if int(m[5:7]) in (1, 4, 7, 10)}
    nz = sorted(m for m, v in obs.items() if v != 0)
    if not nz:
        return None, False, "no non-zero value"
    sched = scheduled_periods(nz[0], w1, grid)
    gap = [m for m in sched if m not in obs]
    if gap:
        return None, False, f"series untestable: gap at {gap[0]} ({len(gap)} scheduled {grid} periods missing or non-numeric)"
    y = np.asarray([obs[m] for m in sched], float)
    if ln:
        if (y <= 0).any():
            return np.diff(y), True, None
        y = np.log(y)
    return np.diff(y), False, None


def holm_adjusted(pvals):
    """Holm step-down adjusted p-values on {key: p}; keys with p None are outside the set (m = number of real p-values)."""
    ok = sorted((k for k, v in pvals.items() if v is not None), key=lambda k: pvals[k])
    m, out, run = len(ok), {k: None for k in pvals}, 0.0
    for i, k in enumerate(ok):
        run = max(run, min(1.0, (m - i) * pvals[k]))
        out[k] = run
    return out


def breaks(data, stats, r1, B):
    """Break test on first differences, sup-F mean shift, date search repeated in every replicate, B replicates (9,999; the
    cost rule may lower it through R2_BREAK_B), p = (1 + #{F* >= F}) / (1 + B), Holm at 0.05 over the testable series of the
    non-flagged ecosystems (m = number of testable series)."""
    flagged = set(flagged_ecos(r1))
    res, pv = {}, {}
    for e in E:
        if e in flagged:
            continue
        w1 = specs(r1, e)["main"]["post"]["w1"]
        for i, (meas, grid, ln) in enumerate(BREAK_SERIES):
            key = f"{e}|{meas}"
            z, undef, why = break_input(data.get("s2xo", e), meas, grid, ln, w1)
            if z is None:
                res[key] = {"testable": False, "reason": why, "p": None}
            else:
                seed = 18 + 100 * E.index(e) + i
                res[key] = stats.break_test(z, seed, B=B, undefined_log=undef)
                res[key]["seed"] = seed
            pv[key] = res[key]["p"] if res[key].get("testable") else None
    adj, rej = holm_adjusted(pv), stats.holm(pv, BREAK_ALPHA)
    for k in res:
        res[k]["p_holm"], res[k]["holm_rejected"] = adj[k], bool(rej[k])
    m = sum(v is not None for v in pv.values())
    return {"B": B, "alpha": BREAK_ALPHA, "m_testable": m, "series": res,
            "smallest_p_attainable": 1.0 / (1 + B), "holm_cutoff_smallest": BREAK_ALPHA / m if m else None,
            "rejected": sorted(k for k in res if res[k]["holm_rejected"]),
            "note": "sup-F mean shift on first differences; date search inside every replicate; exploratory"}


def main():
    out, res = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    quick = "--quick" in sys.argv
    gp = sys.argv[sys.argv.index("--gate") + 1] if "--gate" in sys.argv else os.path.join(os.path.dirname(res), "r2_gate.json")
    sys.path.insert(0, HERE)
    import r2_stats as S
    ledger = jload(os.path.join(HERE, "r2_claims.json"))
    r1 = jload(os.path.join(os.path.dirname(res), "r1.json")) or {}
    gate = jload(gp) or {}
    R, gate = build(out, ledger, r1, S, gate, B=99 if quick else 1999, gate_run="--no-gate-run" not in sys.argv)
    bb = (int(sys.argv[sys.argv.index("--break-b") + 1]) if "--break-b" in sys.argv else
          int(os.environ["R2_BREAK_B"]) if os.environ.get("R2_BREAK_B") else 99 if quick else 0)
    R["breaks"] = breaks(Data(out), S, r1, bb) if bb > 0 else {"status": "not run (no --break-b / R2_BREAK_B)"}
    R.update({"note": "Amendment R2 (EXPLORATORY; rules fixed before the run)", "alpha": C.ALPHA, "bootstrap_B": 99 if quick else 1999,
              "flagged_ecosystems": flagged_ecos(r1), "cutoff": r1.get("cutoff"), "adapters": ADAPTER_KEYS,
              "gate_file": gp, "r2_ambiguous": C.AMBIGUOUS})
    json.dump(gate, open(gp, "w", encoding="utf8"), indent=1, default=str)
    json.dump(R, open(res, "w", encoding="utf8"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))


if __name__ == "__main__":
    main()
