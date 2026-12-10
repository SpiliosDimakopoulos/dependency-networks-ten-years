"""R2 classification (PLAN.md, Amendment R2, A1-A6, R2.B, R2.C3 status comparison). Pure functions: no file or network access,
no import of r2_stats (the Holm function and the slope test are injected, defaults are local equivalents).

Representation
  window result ("win"), one per cell and window:
    {"kind": "inferential", "slope", "ci95", "p_plus", "p_minus", "n", "ar_order", "scale"}   gate passed, A5 inference
    {"kind": "descriptive", "slope", "n", "reason", "scale"}                                     too short / constant / gate failed
    {"kind": "level", "status": "holds"|"fails"|"not distinguishable", "value", "distance"}        S, F4, F15, F14, F16
    {"kind": "g0", "status": "grows"|"flat", ...}                                                 G0
    {"kind": "missing", "reason"}
Every R2-AMBIGUOUS comment marks a literal reading chosen where the plan is silent; the list is returned by AMBIGUOUS.
"""
import math
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

import numpy as np

ALPHA = 0.025
MIN_LEN = {"monthly": 12, "quarterly": 8}
FLAG_ORDER = ["flagged ecosystem", "primary missing", "scale-dependent", "source-sensitive (S1/S2)",
              "source-sensitive (pre)", "source-sensitive (registry)", "sensitive to taken-down packages"]
CLASSES = ["holds in both", "reversed", "holds in each window, not jointly", "not supported after 2017", "emerged",
           "not supported in either window", "stopped", "missing"]
AMBIGUOUS = []


def _amb(s):
    AMBIGUOUS.append(s)
    return s


# ------------------------------------------------------------------ numbers and thresholds
def isnum(v):
    return v is not None and not isinstance(v, (str, bool)) and not (isinstance(v, float) and math.isnan(v))


def round_half_up(x, nd=0):
    """Round half up (away from zero for positive x) on the decimal representation, so 28.5 -> 29 and 0.285*100 -> 29."""
    q = Decimal(1).scaleb(-nd)
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP)) if nd else int(
        Decimal(repr(float(x))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


OPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def comparison_value(v, thr):
    """The value as compared with the threshold: percent thresholds work on 100*share, 'whole percent' precision rounds
    half-up to a whole percent first (A2); 'exact' compares the share itself."""
    if not isnum(v):
        return None
    if thr.get("unit") == "percent":
        x = Decimal(repr(float(v))) * 100
        if "whole" in str(thr.get("precision", "")):
            return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        return float(x)
    return float(v)


def threshold_pass(v, thr):
    """True/False by the ledger threshold {op, value, unit, precision}; None if the value is missing (empty denominator).
    Strict ops fail at equality at the comparison precision."""
    x = comparison_value(v, thr)
    if x is None:
        return None
    return bool(OPS[thr["op"]](x, thr["value"]))


def threshold_distance(v, thr):
    """Signed distance value - threshold in the comparison unit (percent points, or share); reported, never excludes."""
    x = comparison_value(v, thr)
    return None if x is None else x - thr["value"]


def share_above_80(values):
    """Smallest share of units whose cumulative total (units taken from the largest down) is STRICTLY above 0.8 of the total
    (A2, F4/F7). None if there are no units or the total is not positive. Exact: integer or rational arithmetic."""
    v = [x for x in values if isnum(x)]
    if not v:
        return None
    if all(float(x) == int(x) for x in v):
        a = np.sort(np.asarray([int(x) for x in v], dtype=object if max(v) > 2 ** 40 else np.int64))[::-1]
        tot = int(a.sum())
        if tot <= 0:
            return None
        cum = np.cumsum(a)
        k = int(np.argmax(cum * 5 > tot * 4)) + 1
        return k / len(a)
    a = sorted((Fraction(x) for x in v), reverse=True)
    tot = sum(a)
    if tot <= 0:
        return None
    cum = Fraction(0)
    for i, x in enumerate(a, 1):
        cum += x
        if cum > Fraction(4, 5) * tot:
            return i / len(a)
    return 1.0


def holm_local(pvals, alpha=ALPHA):
    """Holm step-down; same contract as r2_stats.holm: dict key -> bool (rejected). Missing p -> not rejected, not counted."""
    items = sorted(((p, k) for k, p in pvals.items() if isnum(p)), key=lambda t: (t[0], str(t[1])))
    m = len(items)
    out = {k: False for k in pvals}
    for i, (p, k) in enumerate(items):
        if p <= alpha / (m - i):
            out[k] = True
        else:
            break
    return out


# ------------------------------------------------------------------ series preparation (A4: zero, trim, length)
def mi(d):
    return int(d[:4]) * 12 + int(d[5:7]) - 1


def ols_slope(t, y):
    t, y = np.asarray(t, float), np.asarray(y, float)
    if len(t) < 2 or np.ptp(t) == 0:
        return None
    tc = t - t.mean()
    return float(tc @ (y - y.mean()) / (tc @ tc))


def prepare_series(dates, values, grid, scale, w0, w1):
    """Window series for one cell (A4): keep dates in [w0, w1] (quarterly grid: months 1, 4, 7, 10), start at the first
    non-zero value, then: no non-zero -> missing; ln with a later zero -> missing (scale undefined); fewer than 12 monthly /
    8 quarterly observations or constant -> descriptive only. Returns dict(state in ok|descriptive|missing, reason, dates, y,
    t (years from w0), n)."""
    pairs = sorted((d, float(v)) for d, v in zip(dates, values) if isnum(v) and w0 <= d <= w1)
    if grid == "quarterly":
        pairs = [(d, v) for d, v in pairs if int(d[5:7]) in (1, 4, 7, 10)]
    nz = [i for i, (_, v) in enumerate(pairs) if v != 0]
    if not nz:
        return {"state": "missing", "reason": "missing (no non-zero value)", "n": 0, "dates": [], "y": [], "t": []}
    pairs = pairs[nz[0]:]
    ds = [d for d, _ in pairs]
    y = np.asarray([v for _, v in pairs], float)
    if scale == "ln":
        if np.any(y <= 0):
            return {"state": "missing", "reason": "missing (scale undefined)", "n": len(y), "dates": ds, "y": [], "t": []}
        y = np.log(y)
    t = np.asarray([(mi(d) - mi(w0)) / 12.0 for d in ds])
    st, why = "ok", None
    if len(y) < MIN_LEN[grid] or float(np.ptp(y)) == 0.0:
        st, why = "descriptive", "descriptive only (too short or constant)"
    return {"state": st, "reason": why, "n": len(y), "dates": ds, "y": y.tolist(), "t": t.tolist()}


def align_trim(da, va, db, vb):
    """Two sources / scales (A4): keep dates where both have a value; the caller then trims both to the first aligned date at
    which both are non-zero (done by prepare_series on the aligned pair via common_start) and applies the checks."""
    A = {d: float(v) for d, v in zip(da, va) if isnum(v)}
    B = {d: float(v) for d, v in zip(db, vb) if isnum(v)}
    ds = sorted(set(A) & set(B))
    return ds, [A[d] for d in ds], [B[d] for d in ds]


def common_start(ds, va, vb):
    """Indices from the first aligned date at which both are non-zero."""
    for i, (a, b) in enumerate(zip(va, vb)):
        if a != 0 and b != 0:
            return ds[i:], va[i:], vb[i:]
    return [], [], []


def aligned_preps(da, va, db, vb, grid, scale, w0, w1):
    """Both series on common observation dates: align, trim to the first aligned date with both non-zero, then the A4 checks
    (no non-zero, scale undefined, too short or constant) on each, in that order."""
    pa = [(d, v) for d, v in zip(da, va) if w0 <= d <= w1]
    pb = [(d, v) for d, v in zip(db, vb) if w0 <= d <= w1]
    ds, xa, xb = align_trim([d for d, _ in pa], [v for _, v in pa], [d for d, _ in pb], [v for _, v in pb])
    if grid == "quarterly":
        keep = [i for i, d in enumerate(ds) if int(d[5:7]) in (1, 4, 7, 10)]
        ds, xa, xb = [ds[i] for i in keep], [xa[i] for i in keep], [xb[i] for i in keep]
    ds, xa, xb = common_start(ds, xa, xb)
    return (prepare_series(ds, xa, grid, scale, w0, w1), prepare_series(ds, xb, grid, scale, w0, w1))


# ------------------------------------------------------------------ window results
def sign(x):
    return None if x is None else (1 if x > 0 else (-1 if x < 0 else 0))


def make_window(prep, slope_res, gate_ok, scale):
    """Combine a prepared series, the (maybe None) slope_test result and the gate outcome into a win (see module doc)."""
    if prep["state"] == "missing":
        return {"kind": "missing", "reason": prep["reason"], "scale": scale}
    sl = ols_slope(prep["t"], prep["y"])
    if prep["state"] == "descriptive" or not gate_ok or slope_res is None:
        why = prep["reason"] or ("descriptive only (calibration gate failed)" if not gate_ok else "descriptive only (not run)")
        return {"kind": "descriptive", "slope": sl, "n": prep["n"], "reason": why, "scale": scale}
    return {"kind": "inferential", "slope": slope_res["slope"], "ci95": list(slope_res["ci95"]), "p_plus": slope_res["p_plus"],
            "p_minus": slope_res["p_minus"], "n": slope_res["n"], "ar_order": slope_res.get("ar_order"), "scale": scale}


def level_window(value, thr):
    """Level cell window (S, F4, F15): holds / fails by the threshold; value missing (empty denominator) -> missing."""
    ok = threshold_pass(value, thr)
    if ok is None:
        return {"kind": "missing", "reason": "missing (empty denominator or no value)"}
    return {"kind": "level", "status": "holds" if ok else "fails", "value": float(value), "distance": threshold_distance(value, thr)}


def interval_status(lo, hi, bound):
    """holds if the interval lies above `bound`, fails if below, else not distinguishable (F14: bound 0 on the 99% interval;
    F16: bound 0.5 on the 95% interval)."""
    if not (isnum(lo) and isnum(hi)):
        return None
    return "holds" if lo > bound else ("fails" if hi < bound else "not distinguishable")


def f16_window(groups):
    """groups: the per-ecosystem dict of r2_stats.f16 {"required": {p60, ci95, status}, "not_required": {...}, status} (p / estimable
    also accepted). Cell status: holds
    if both groups hold, fails if either fails, else not distinguishable; a group not estimable -> the window is missing."""
    st = {}
    for g in ("required", "not_required"):
        r = (groups or {}).get(g) or {}
        ci = r.get("ci95")
        if not r.get("estimable", True) or r.get("status") == "not estimable" or not ci or interval_status(ci[0], ci[1], 0.5) is None:
            return {"kind": "missing", "reason": f"missing (F16 group {g} not estimable)"}
        st[g] = interval_status(ci[0], ci[1], 0.5)
    s = "holds" if all(v == "holds" for v in st.values()) else ("fails" if "fails" in st.values() else "not distinguishable")
    return {"kind": "level", "status": s, "groups": st, "value": {g: groups[g].get("p", groups[g].get("p60")) for g in st}}


def f14_window(res):
    """res from r2_stats.f14_pooled: keys ci99 (lo, hi), ci95, rmst_diff, status (not estimable -> missing; `estimable` also accepted). Status on the 99% interval."""
    if not res or res.get("estimable") is False or res.get("status") == "not estimable" or not res.get("ci99"):
        return {"kind": "missing", "reason": "missing (F14 not estimable)"}
    s = interval_status(res["ci99"][0], res["ci99"][1], 0.0)
    if s is None:
        return {"kind": "missing", "reason": "missing (F14 interval undefined)"}
    return {"kind": "level", "status": s, "value": res.get("rmst_diff"), "ci99": list(res["ci99"]), "ci95": res.get("ci95")}


def g0_window(dates, values, w1):
    """G0: `grows` if the count at the window's last month exceeds the count 12 months earlier, `flat` otherwise (never an
    interval). Missing if either month has no value."""
    m = {d: float(v) for d, v in zip(dates, values) if isnum(v)}
    k = w1
    mm = mi(w1) - 12
    prev = "%04d-%02d" % (mm // 12, mm % 12 + 1)
    if k not in m or prev not in m:
        return {"kind": "missing", "reason": "missing (no value at window end or 12 months before)"}
    return {"kind": "g0", "status": "grows" if m[k] > m[prev] else "flat", "last": m[k], "prev": m[prev]}


def exact_p(win, which):
    """p-value of a window for the Holm sets; an exact zero slope is never significant (A5)."""
    if win.get("kind") != "inferential":
        return None
    if win["slope"] == 0:
        return 1.0
    return win["p_" + which]


def dir_names(d):
    return ("plus", "minus") if d == "+" else ("minus", "plus")


# ------------------------------------------------------------------ classes
def level_class(pre, post):
    """Transition table for level-type cells (rows pre, columns post). Statuses holds / fails / not distinguishable."""
    if pre is None or post is None:
        return "missing"
    if pre == "holds":
        return {"holds": "holds in both", "fails": "reversed", "not distinguishable": "not supported after 2017"}[post]
    if post == "holds":
        return "emerged"
    return "not supported in either window"


def g0_class(pre, post):
    if pre is None or post is None:
        return "missing"
    return {("grows", "grows"): "holds in both", ("grows", "flat"): "stopped", ("flat", "grows"): "emerged",
            ("flat", "flat"): "not supported in either window"}[(pre, post)]


def descriptive_class(pre, post, d="+"):
    """Gate failed / too short: window status = sign of the slope. `reversed (descriptive)` only for a sign change with
    |post| >= 0.25 |pre| (else `weak sign change`). Never counted anywhere (A5)."""
    sp, so = sign(pre.get("slope")), sign(post.get("slope"))
    if sp is None or so is None:
        return "descriptive only (slope undefined)"
    dd = 1 if d == "+" else -1
    # R2-AMBIGUOUS: the plan names only the reversal wording for descriptive cells; the other labels are the literal sign analogues
    a, b = sp == dd, so == dd
    if a and b:
        return "holds in both (descriptive)"
    if a and so == -dd:
        return ("reversed (descriptive)" if abs(post["slope"]) >= 0.25 * abs(pre["slope"]) else "weak sign change")
    if a:
        return "not supported after 2017 (descriptive)"
    if b:
        return "emerged (descriptive)"
    return "not supported in either window (descriptive)"


def cell_mode(c):
    """inferential | descriptive | level | g0 | missing, from the two windows of a cell dict {pre, post}."""
    kp, ko = c["pre"]["kind"], c["post"]["kind"]
    if "missing" in (kp, ko):
        return "missing"
    for k in ("level", "g0"):
        if kp == k and ko == k:
            return k
    return "inferential" if kp == ko == "inferential" else "descriptive"


def classify_family(cells, alpha=ALPHA, holm=holm_local):
    """Classes of one family's cells. cells: key -> {"pre": win, "post": win, "d": "+"|"-"}; pass ONLY the unflagged eligible
    cells (flagged ecosystems are never in a test set). Level / G0 cells use the transition tables. Inferential series cells:
    four test sets, each Holm at `alpha` over the family's inferential cells: joint (max of the two claimed-direction p),
    reversal (claimed pre, opposite post; intersection-union), window-wise pre and window-wise post. Class order: holds in
    both, reversed, then window-wise (both windows -> `holds in each window, not jointly`; pre only -> `not supported after
    2017`; post only -> `emerged`; neither -> `not supported in either window`). Returns key -> dict(mode, class, tests)."""
    out, inf = {}, []
    for k, c in cells.items():
        m = cell_mode(c)
        if m == "level":
            out[k] = {"mode": m, "class": level_class(c["pre"]["status"], c["post"]["status"])}
        elif m == "g0":
            out[k] = {"mode": m, "class": g0_class(c["pre"]["status"], c["post"]["status"])}
        elif m == "missing":
            out[k] = {"mode": m, "class": "missing"}
        elif m == "descriptive":
            out[k] = {"mode": m, "class": descriptive_class(c["pre"], c["post"], c.get("d", "+")), "counted": False}
        else:
            inf.append(k)
    pj, pr, pp, po = {}, {}, {}, {}
    for k in inf:
        c = cells[k]
        dn, on = dir_names(c.get("d", "+"))
        a, b = exact_p(c["pre"], dn), exact_p(c["post"], dn)
        pj[k], pp[k], po[k] = max(a, b), a, b
        pr[k] = max(a, exact_p(c["post"], on))
    sj, sr, sp_, so_ = holm(pj, alpha), holm(pr, alpha), holm(pp, alpha), holm(po, alpha)
    for k in inf:
        if sj[k]:
            cl = "holds in both"
        elif sr[k]:
            cl = "reversed"
        elif sp_[k] and so_[k]:
            cl = "holds in each window, not jointly"
        elif sp_[k]:
            cl = "not supported after 2017"
        elif so_[k]:
            cl = "emerged"
        else:
            cl = "not supported in either window"
        out[k] = {"mode": "inferential", "class": cl,
                  "tests": {"joint": [pj[k], sj[k]], "reversal": [pr[k], sr[k]], "pre": [pp[k], sp_[k]], "post": [po[k], so_[k]]}}
    return out


# ------------------------------------------------------------------ single-window status and comparisons
def sign_label(win):
    s = sign(win.get("slope"))
    return None if s is None else {1: "positive", -1: "negative", 0: "zero"}[s] + " (descriptive)"


def window_statuses(wins, inferential_keys, alpha=ALPHA, holm=holm_local):
    """Single-window status of every cell in `wins` (key -> win): inferential keys (the comparison's test set) get `positive`
    / `negative` if the window-wise Holm test (each tail its own set, `alpha`) rejects, else `not distinguishable`; level and
    G0 cells their own status; descriptive cells, and inferential ones outside the test set, the sign of the slope."""
    inf = [k for k in inferential_keys if wins[k]["kind"] == "inferential"]
    sp = holm({k: exact_p(wins[k], "plus") for k in inf}, alpha)
    sm = holm({k: exact_p(wins[k], "minus") for k in inf}, alpha)
    out = {}
    for k, w in wins.items():
        if w["kind"] in ("level", "g0"):
            out[k] = w["status"]
        elif w["kind"] == "missing":
            out[k] = None
        elif k in inf:
            out[k] = "positive" if sp[k] else ("negative" if sm[k] else "not distinguishable")
        else:
            out[k] = sign_label(w)
    return out


def compare_sets(A, B, windows, alpha=ALPHA, holm=holm_local):
    """Compare two sides of a comparison (two scales, graphs, sources). A, B: key -> {window: win}. Test set = the cells
    available (no window missing) on BOTH sides, the same on both sides; flagged ecosystems must not be passed. A window
    is compared by Holm statuses when the cell is inferential on both sides, else by descriptive sign
    (`descriptive comparison`). A cell not available on both sides is `comparison unavailable` (annotation only).
    Returns key -> dict(available, differs, descriptive_comparison, windows {w: [status_a, status_b]})."""
    res = {}
    avail = [k for k in A if k in B and all(A[k][w]["kind"] != "missing" and B[k][w]["kind"] != "missing" for w in windows)]
    sa, sb = {}, {}
    for w in windows:
        wa, wb = {k: A[k][w] for k in avail}, {k: B[k][w] for k in avail}
        both = [k for k in avail if wa[k]["kind"] == wb[k]["kind"] == "inferential"]
        sa[w] = window_statuses(wa, both, alpha, holm)
        sb[w] = window_statuses(wb, both, alpha, holm)
    for k in A:
        if k not in avail:
            res[k] = {"available": False, "differs": False, "annotation": "comparison unavailable"}
            continue
        desc, diff, ws = False, False, {}
        for w in windows:
            a, b = A[k][w], B[k][w]
            x, y = sa[w][k], sb[w][k]
            mixed = (a["kind"] == "inferential") != (b["kind"] == "inferential")
            if mixed and a["kind"] in ("inferential", "descriptive") and b["kind"] in ("inferential", "descriptive"):
                # one passes the gate, the other fails: both compared by the sign of the slope (A5)
                x, y = sign_label(a), sign_label(b)
                desc = True
            elif a["kind"] == "descriptive":
                desc = True
            ws[w] = [x, y]
            diff = diff or (x != y)
        res[k] = {"available": True, "differs": diff, "descriptive_comparison": desc, "windows": ws}
    return res


def slope_ratio(pre_slope, post_slope):
    """post slope / pre slope; None (undefined) when the pre slope is 0 or missing."""
    if not isnum(pre_slope) or not isnum(post_slope) or pre_slope == 0:
        return None
    return post_slope / pre_slope


def ratio_scale_dependent(r1, r2_):
    """Labelled scale-dependent if the two ratios fall on different sides of 1 (undefined ratios: not labelled)."""
    return None if r1 is None or r2_ is None else ((r1 > 1) != (r2_ > 1) or (r1 == 1) != (r2_ == 1))


# ------------------------------------------------------------------ exclusions and family tables
def first_flag(flags):
    """Counted once, under the first flag of FLAG_ORDER; None if the cell carries none."""
    for f in FLAG_ORDER:
        if f in flags:
            return f
    return None


def family_table(records, eligible_all=None):
    """records: list of dicts {cell, eco, eligible, flags (list), mode, class}. Only eligible cells are counted. Every eligible
    cell is counted exactly once: under its first exclusion flag, else `descriptive only` (gate failed / too short), else its
    class (inferential or level cells). `eligible_all` = the ledger's count over all seven (flagged included).
    R2-AMBIGUOUS: a descriptive-only cell that also carries an exclusion is counted under the exclusion (once), so the
    descriptive-only line is the descriptive cells with no exclusion; `descriptive_any` lists all of them."""
    el = [r for r in records if r["eligible"]]
    t = {"eligible_all_ecosystems": eligible_all if eligible_all is not None else len(el), "eligible_listed": len(el),
         "eligible_nonflagged": sum(1 for r in el if "flagged ecosystem" not in r["flags"]),
         "exclusions": {f: 0 for f in FLAG_ORDER}, "descriptive_only": 0, "classes": {}, "descriptive_any": 0,
         "also_flagged_under": {f: 0 for f in FLAG_ORDER}, "comparison_unavailable": 0, "support": 0}
    for r in el:
        for f in r["flags"]:
            t["also_flagged_under"][f] += 1
        if r.get("comparison_unavailable"):
            t["comparison_unavailable"] += 1
        if r["mode"] == "descriptive":
            t["descriptive_any"] += 1
        f = first_flag(r["flags"])
        if f:
            t["exclusions"][f] += 1
        elif r["mode"] == "descriptive":
            t["descriptive_only"] += 1
        else:
            t["classes"][r["class"]] = t["classes"].get(r["class"], 0) + 1
            if r["class"] == "holds in both":
                t["support"] += 1
    t["check_sum"] = sum(t["exclusions"].values()) + t["descriptive_only"] + sum(t["classes"].values())
    t["check_ok"] = t["check_sum"] == t["eligible_listed"]
    return t


# R2-AMBIGUOUS (listed here for the report; each is also marked where it is decided)
_amb("window-wise Holm: pre and post are two separate Holm sets over the family's inferential cells (each class its own set), not one set of 2m p-values")
_amb("single-window status 'negative'/'positive': each tail is its own Holm set at alpha over the comparison's cells")
_amb("Codex's example numbers (.024,.001,.9)/(.024,.9,.001) reach 'holds in each window, not jointly' only at alpha 0.05 (as in the first draft), not at 0.025; the code follows 0.025")
_amb("descriptive-only classes other than the reversal wording ('weak sign change') are literal sign analogues, never counted")
_amb("a descriptive-only cell that carries an exclusion is counted under the exclusion")
_amb("graph comparison (s2xo vs s2xro) uses each side's own trimmed window; sources (S1/S2, S0/S2, registry) and scales are aligned (A4 names sources and scales; registry treated as a source)")
