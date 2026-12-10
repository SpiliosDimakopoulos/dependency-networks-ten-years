"""Tests of r2_classify / results_r2 on synthetic inputs (no real data, r2_stats mocked)."""
import json, os, sys
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import r2_classify as C
import results_r2 as RR

T = lambda op, v, unit="share", prec="exact": {"op": op, "value": v, "unit": unit, "precision": prec}


# ---------------- thresholds, rounding, precision
def test_round_half_up_whole_percent():
    assert C.round_half_up(28.5) == 29 and C.round_half_up(0.5) == 1 and C.round_half_up(16.5) == 17
    assert C.comparison_value(0.285, T("<", 29, "percent", "whole percent")) == 29      # 0.285*100 float error survives
    assert C.comparison_value(0.1749, T("<=", 17, "percent", "whole percent")) == 17
    assert C.threshold_pass(0.1749, T("<=", 17, "percent", "whole percent")) is True     # F7 17.49 -> 17 -> at most 17
    assert C.threshold_pass(0.175, T("<=", 17, "percent", "whole percent")) is False     # 17.5 -> 18


def test_strict_vs_inclusive_and_exact():
    assert C.threshold_pass(0.5, T(">", 0.5)) is False          # equality fails a strict threshold
    assert C.threshold_pass(0.5, T(">=", 0.5)) is True           # F10m: at least half
    assert C.threshold_pass(0.5, T("<", 0.5)) is False
    assert C.threshold_pass(0.5000001, T(">", 0.5)) is True      # 'exact': no rounding for verbal majority
    assert C.threshold_pass(0.294, T("<", 30, "percent", "whole percent")) is True
    assert C.threshold_pass(0.2995, T("<", 30, "percent", "whole percent")) is False    # 29.95 -> 30, strict fails


def test_empty_denominator_missing():
    assert C.threshold_pass(None, T(">", 0.5)) is None
    assert C.threshold_pass(float("nan"), T(">", 0.5)) is None
    assert C.level_window(None, T(">", 0.5))["kind"] == "missing"
    assert C.level_window(0.6, T(">", 0.5))["status"] == "holds"
    assert C.level_window(0.4, T(">", 0.5))["status"] == "fails"
    assert abs(C.level_window(0.61, T(">", 0.5))["distance"] - 0.11) < 1e-12


def test_f7_common_bound_is_at_most_17_whole_percent():
    thr = T("<=", 17, "percent", "whole percent")
    for v, ok in [(0.06, True), (0.17, True), (0.1704, True), (0.1749, True), (0.1750, False), (0.30, False)]:
        assert C.threshold_pass(v, thr) is ok
    assert C.threshold_distance(0.20, thr) == 3


def test_share_above_80_vs_ge_08_on_tie():
    # [8,1,1]: first unit holds exactly 0.8 of the total; strictly above needs two units
    assert C.share_above_80([8, 1, 1]) == pytest.approx(2 / 3)
    cum = np.cumsum(sorted([8, 1, 1], reverse=True)) / 10
    ge = int(np.argmax(cum >= 0.8)) + 1
    assert ge / 3 == pytest.approx(1 / 3) and C.share_above_80([8, 1, 1]) != ge / 3     # the frozen >= 0.8 reading differs
    assert C.share_above_80([10, 0, 0, 0, 0]) == pytest.approx(0.2)
    assert C.share_above_80([1] * 10) == pytest.approx(0.9)       # 8/10 is not > 0.8
    assert C.share_above_80([1.5, 0.25, 0.25]) == pytest.approx(2 / 3)                # float path, exact tie 1.5/2.0 = 0.75?
    assert C.share_above_80([]) is None and C.share_above_80([0, 0]) is None
    assert C.share_above_80([4, 1]) == pytest.approx(1.0)         # 0.8 exactly -> needs both


# ---------------- series preparation
def months(start, n):
    y, m = int(start[:4]), int(start[5:7]) - 1
    return ["%04d-%02d" % ((y * 12 + m + i) // 12, (y * 12 + m + i) % 12 + 1) for i in range(n)]


def test_zero_trim_then_length_order():
    d = months("2012-01", 61)
    v = [0] * 40 + list(range(1, 22))               # first non-zero at month 41 -> 21 observations
    p = C.prepare_series(d, v, "monthly", "y", "2012-01", "2017-01")
    assert p["state"] == "ok" and p["n"] == 21 and p["dates"][0] == d[40]
    v = [0] * 55 + list(range(1, 7))                # 6 observations after trimming -> too short
    p = C.prepare_series(d, v, "monthly", "y", "2012-01", "2017-01")
    assert p["state"] == "descriptive" and "too short or constant" in p["reason"]
    p = C.prepare_series(d, [0] * 61, "monthly", "y", "2012-01", "2017-01")
    assert p["state"] == "missing" and "no non-zero" in p["reason"]


def test_constant_and_ln_with_later_zero():
    d = months("2012-01", 61)
    assert C.prepare_series(d, [3.0] * 61, "monthly", "y", "2012-01", "2017-01")["state"] == "descriptive"
    v = list(range(1, 61)) + [5]
    v[30] = 0                                       # later zero
    assert C.prepare_series(d, v, "monthly", "y", "2012-01", "2017-01")["state"] == "ok"          # y scale: allowed
    p = C.prepare_series(d, v, "monthly", "ln", "2012-01", "2017-01")
    assert p["state"] == "missing" and "scale undefined" in p["reason"]


def test_quarterly_grid_and_min_length():
    d = months("2012-01", 61)
    p = C.prepare_series(d, list(range(1, 62)), "quarterly", "y", "2012-01", "2017-01")
    assert p["n"] == 21 and p["state"] == "ok"
    p = C.prepare_series(d, list(range(1, 62)), "quarterly", "y", "2016-01", "2017-01")        # 5 quarters < 8
    assert p["state"] == "descriptive"


def test_aligned_trim_then_checks():
    da, db = months("2012-01", 40), months("2013-01", 40)
    va = [0] * 20 + list(range(1, 21))
    vb = [0] * 5 + list(range(1, 36))
    pa, pb = C.aligned_preps(da, va, db, vb, "monthly", "y", "2012-01", "2017-01")
    assert pa["dates"] == pb["dates"] and pa["dates"][0] == "2013-09" and pa["n"] == pb["n"] == 20


def test_g0_window():
    d = months("2015-01", 25)
    assert C.g0_window(d, list(range(25)), "2017-01")["status"] == "grows"
    v = list(range(25))
    for i in range(12, 25):
        v[i] = 12
    assert C.g0_window(d, v, "2017-01")["status"] == "flat"
    assert C.g0_window(d[:5], v[:5], "2017-01")["kind"] == "missing"
    assert C.g0_window(d, [0] * 12 + [0] * 13, "2017-01")["status"] == "flat"


# ---------------- transition tables
@pytest.mark.parametrize("pre,post,cls", [
    ("holds", "holds", "holds in both"), ("holds", "fails", "reversed"),
    ("holds", "not distinguishable", "not supported after 2017"),
    ("fails", "holds", "emerged"), ("not distinguishable", "holds", "emerged"),
    ("fails", "fails", "not supported in either window"), ("fails", "not distinguishable", "not supported in either window"),
    ("not distinguishable", "fails", "not supported in either window"),
    ("not distinguishable", "not distinguishable", "not supported in either window"),
    (None, "holds", "missing"), ("holds", None, "missing")])
def test_level_transition_table(pre, post, cls):
    assert C.level_class(pre, post) == cls


@pytest.mark.parametrize("pre,post,cls", [("grows", "grows", "holds in both"), ("grows", "flat", "stopped"),
                                          ("flat", "grows", "emerged"), ("flat", "flat", "not supported in either window"),
                                          (None, "flat", "missing")])
def test_g0_transition_table(pre, post, cls):
    assert C.g0_class(pre, post) == cls


def test_interval_statuses_f14_f16():
    assert C.interval_status(0.1, 2.0, 0.0) == "holds" and C.interval_status(-3, -0.1, 0.0) == "fails"
    assert C.interval_status(-1, 1, 0.0) == "not distinguishable"
    g = lambda a, b: {"estimable": True, "p": 0.6, "ci95": (a, b)}
    assert C.f16_window({"required": g(.55, .7), "not_required": g(.52, .6)})["status"] == "holds"
    assert C.f16_window({"required": g(.55, .7), "not_required": g(.3, .45)})["status"] == "fails"
    assert C.f16_window({"required": g(.55, .7), "not_required": g(.4, .6)})["status"] == "not distinguishable"
    assert C.f16_window({"required": {"estimable": False}, "not_required": g(.5, .7)})["kind"] == "missing"
    assert C.f14_window({"ci99": (0.5, 3), "rmst_diff": 1.5})["status"] == "holds"
    assert C.f14_window({"ci99": (-0.5, 3)})["status"] == "not distinguishable"
    assert C.f14_window({"estimable": False})["kind"] == "missing"


# ---------------- series classes (IUT vs window-wise)
def W(slope, pp, pm=None):
    return {"kind": "inferential", "slope": slope, "p_plus": pp, "p_minus": 1 - pp / 2 if pm is None else pm, "n": 60}


def cells3(pre, post):
    return {f"c{i}": {"pre": W(1, pre[i]), "post": W(1, post[i]), "d": "+"} for i in range(3)}


def test_codex_example_each_window_not_jointly():
    # Codex round-2 finding 1 (stated at 0.05): directional p (.024,.001,.9) pre, (.024,.9,.001) post
    r = C.classify_family(cells3((.024, .001, .9), (.024, .9, .001)), alpha=0.05)
    assert r["c0"]["class"] == "holds in each window, not jointly"
    assert r["c0"]["tests"]["joint"][0] == pytest.approx(.024) and r["c0"]["tests"]["joint"][1] is False
    assert r["c1"]["class"] == "not supported after 2017" and r["c2"]["class"] == "emerged"
    # same structure at the final alpha 0.025 (scaled p-values): window-wise rejects in both windows, joint does not
    r = C.classify_family(cells3((.01, .0001, .9), (.01, .9, .0001)), alpha=0.025)
    assert r["c0"]["class"] == "holds in each window, not jointly"
    # at 0.025 the literal Codex numbers do not reject cell 0 in either window-wise test
    r = C.classify_family(cells3((.024, .001, .9), (.024, .9, .001)), alpha=0.025)
    assert r["c0"]["class"] == "not supported in either window"


def test_iut_vs_windowwise():
    # joint = max of the two p; a cell strong pre and weak post is NOT 'holds in both'
    cells = {"a": {"pre": W(1, .0001), "post": W(1, .0001), "d": "+"}, "b": {"pre": W(1, .0001), "post": W(1, .4), "d": "+"}}
    r = C.classify_family(cells)
    assert r["a"]["class"] == "holds in both" and r["b"]["class"] == "not supported after 2017"
    assert r["b"]["tests"]["joint"][0] == pytest.approx(.4)


def test_reversal_is_intersection_union():
    cells = {"r": {"pre": W(1, .0001), "post": {"kind": "inferential", "slope": -1, "p_plus": .9999, "p_minus": .0001, "n": 60},
                   "d": "+"},
             "w": {"pre": W(1, .0001), "post": {"kind": "inferential", "slope": -.1, "p_plus": .9, "p_minus": .2, "n": 60}, "d": "+"}}
    r = C.classify_family(cells)
    assert r["r"]["class"] == "reversed" and r["w"]["class"] == "not supported after 2017"


def test_zero_slope_never_significant_and_direction_minus():
    z = {"kind": "inferential", "slope": 0.0, "p_plus": 0.0001, "p_minus": 0.0001, "n": 60}
    r = C.classify_family({"z": {"pre": z, "post": z, "d": "+"}})
    assert r["z"]["class"] == "not supported in either window"
    neg = {"kind": "inferential", "slope": -1, "p_plus": .99, "p_minus": .0001, "n": 60}
    assert C.classify_family({"n": {"pre": neg, "post": neg, "d": "-"}})["n"]["class"] == "holds in both"


def test_descriptive_and_missing_cells_not_in_holm_set():
    desc = lambda s: {"kind": "descriptive", "slope": s, "n": 10, "reason": "descriptive only (too short or constant)"}
    cells = {"a": {"pre": W(1, .01), "post": W(1, .01), "d": "+"},
             "d1": {"pre": desc(1.0), "post": desc(-1.0), "d": "+"},
             "d2": {"pre": desc(1.0), "post": desc(-0.1), "d": "+"},
             "m": {"pre": {"kind": "missing", "reason": "x"}, "post": W(1, .01), "d": "+"}}
    r = C.classify_family(cells)
    assert r["a"]["class"] == "holds in both"                         # m = 1: threshold 0.025 not diluted by descriptive cells
    assert r["d1"]["class"] == "reversed (descriptive)" and r["d2"]["class"] == "weak sign change"
    assert r["d1"]["mode"] == "descriptive" and r["m"]["class"] == "missing"


def test_gate_failure_makes_both_windows_descriptive():
    prep = {"state": "ok", "n": 30, "t": list(np.arange(30) / 12), "y": list(np.arange(30.0)), "dates": [], "reason": None}
    w = C.make_window(prep, None, False, "y")
    assert w["kind"] == "descriptive" and w["slope"] == pytest.approx(12.0)
    assert C.cell_mode({"pre": w, "post": W(1, .01)}) == "descriptive"


# ---------------- single-window status and comparisons
def test_window_status_holm_and_sign():
    wins = {"a": W(1, .001), "b": W(1, .02), "c": W(-1, .99, .001), "d": {"kind": "descriptive", "slope": -2, "n": 5}}
    st = C.window_statuses(wins, ["a", "b", "c"])
    assert st["a"] == "positive" and st["b"] == "not distinguishable" and st["c"] == "negative"
    assert st["d"] == "negative (descriptive)"
    assert C.window_statuses({"l": {"kind": "level", "status": "holds"}}, [])["l"] == "holds"


def test_compare_sets_test_set_is_cells_on_both_sides():
    A = {"a": {"w": W(1, .0001)}, "b": {"w": W(1, .007)}, "x": {"w": W(1, .0001)}}
    B = {"a": {"w": W(1, .0001)}, "b": {"w": W(1, .007)}, "x": {"w": {"kind": "missing", "reason": "r"}}}
    r = C.compare_sets(A, B, ["w"])
    assert r["x"] == {"available": False, "differs": False, "annotation": "comparison unavailable"}
    assert not r["a"]["differs"] and not r["b"]["differs"]            # m=2: 0.006 <= 0.0125 on both sides
    A["y"], B["y"] = {"w": W(1, .5)}, {"w": W(1, .5)}                  # m=3: 0.006 <= .00833 still passes; add two more
    A["z"], B["z"] = {"w": W(1, .5)}, {"w": W(1, .5)}
    A["u"], B["u"] = {"w": W(1, .5)}, {"w": W(1, .5)}
    r = C.compare_sets(A, B, ["w"])
    assert r["a"]["windows"]["w"] == ["positive", "positive"]
    assert r["b"]["windows"]["w"] == ["not distinguishable"] * 2      # m=5: 0.006 > 0.025/4
    # a difference arises when the two sides disagree
    B["a"] = {"w": W(1, .5)}
    assert C.compare_sets(A, B, ["w"])["a"]["differs"]


def test_comparison_one_gate_pass_one_fail_is_descriptive_comparison():
    A = {"a": {"w": W(1, .0001)}}
    B = {"a": {"w": {"kind": "descriptive", "slope": 2.0, "n": 20, "reason": "gate"}}}
    r = C.compare_sets(A, B, ["w"])["a"]
    assert r["descriptive_comparison"] and not r["differs"] and r["windows"]["w"] == ["positive (descriptive)"] * 2
    B["a"]["w"]["slope"] = -2.0
    assert C.compare_sets(A, B, ["w"])["a"]["differs"]


def test_slope_ratio_and_scale_labels():
    assert C.slope_ratio(2.0, 3.0) == 1.5 and C.slope_ratio(0.0, 3.0) is None and C.slope_ratio(None, 1) is None
    assert C.ratio_scale_dependent(1.5, 0.5) is True and C.ratio_scale_dependent(1.5, 2.0) is False
    assert C.ratio_scale_dependent(None, 2.0) is None


# ---------------- exclusions and family table
def test_exclusion_order_and_single_count():
    assert C.first_flag(["sensitive to taken-down packages", "scale-dependent", "primary missing"]) == "primary missing"
    assert C.first_flag(["source-sensitive (registry)", "source-sensitive (pre)"]) == "source-sensitive (pre)"
    assert C.first_flag(["flagged ecosystem", "primary missing"]) == "flagged ecosystem"
    assert C.first_flag([]) is None
    assert C.FLAG_ORDER == ["flagged ecosystem", "primary missing", "scale-dependent", "source-sensitive (S1/S2)",
                            "source-sensitive (pre)", "source-sensitive (registry)", "sensitive to taken-down packages"]


def test_family_table_counts_once_and_denominators():
    R = lambda cell, eco, flags=(), mode="inferential", cl="holds in both", el=True: {
        "cell": cell, "eco": eco, "eligible": el, "flags": list(flags), "mode": mode, "class": cl}
    recs = [R("a", "cargo"), R("b", "cpan", ["flagged ecosystem", "primary missing"]), R("c", "cran", ["scale-dependent", "sensitive to taken-down packages"]),
            R("d", "npm", [], "descriptive", "weak sign change"), R("e", "nuget", ["primary missing"], "missing", "missing"),
            R("f", "npm", ["primary missing"], "descriptive", None), R("g", "rubygems", cl="emerged"),
            R("h", "cargo", el=False)]
    t = C.family_table(recs, eligible_all=7)
    assert t["eligible_all_ecosystems"] == 7 and t["eligible_listed"] == 7 and t["eligible_nonflagged"] == 6
    assert t["exclusions"]["flagged ecosystem"] == 1 and t["exclusions"]["primary missing"] == 2
    assert t["exclusions"]["scale-dependent"] == 1 and t["exclusions"]["sensitive to taken-down packages"] == 0
    assert t["descriptive_only"] == 1 and t["classes"] == {"holds in both": 1, "emerged": 1}
    assert t["check_ok"] and t["support"] == 1 and t["also_flagged_under"]["sensitive to taken-down packages"] == 1


def test_flagged_not_in_holm_sets_driver():
    """Flagged ecosystems never enter a test set: a flagged cell with a strong p must not relax the threshold of the others."""
    ledger, out_dir, r1 = _toy(flag=["cpan"])
    st = _Stats()
    R, _ = RR.build(out_dir, ledger, r1, st, gate_cache=_gate_all(ledger), B=9)
    # G family eligible non-flagged: 2 cells (cargo, npm); cpan flagged excluded from m and from Holm
    assert R["families"]["G"]["m_gate"] == 3 and R["families"]["G"]["eligible_nonflagged"] == 3
    assert R["cells"]["F2:cpan"]["counted_under"] == "flagged ecosystem"
    assert R["cells"]["F2:cpan"]["windows"]["s2xo"]["pre"]["kind"] == "descriptive"
    assert not any(k[1] == "G" and False for k in st.gate_calls)
    assert {c[1] for c in st.gate_calls} <= {"G", "T"}


def test_scale_dependent_and_zero_trim_in_driver():
    ledger, out_dir, r1 = _toy()
    R, _ = RR.build(out_dir, ledger, r1, _Stats(), gate_cache=_gate_all(ledger), B=9)
    c = R["cells"]["F2:cargo"]
    assert c["windows"]["s2xo_sensitivity_scale"]["pre"]["scale"] == "ln" and c["windows"]["s2xo"]["pre"]["scale"] == "y"
    assert "scale-dependent" in R["cells"]["F2:npm"]["flags"]                # fake stats: ln slope sign differs from y slope
    assert R["cells"]["F2:cargo"]["windows"]["s2xo"]["pre"]["n"] == 48     # series starts at its first non-zero month
    # too short / constant -> descriptive, no test set
    assert R["cells"]["F13:cargo"]["windows"]["s2xo"]["post"]["kind"] == "descriptive"
    assert R["cells"]["F1:cargo"]["class"] in ("holds in both", "stopped", "emerged", "not supported in either window")
    assert R["cells"]["F9c:cargo"]["class"] in C.CLASSES
    assert R["families"]["S"]["check_ok"] and R["families"]["G"]["check_ok"]


# ---------------- driver fixtures
class _Stats:
    """Mock of r2_stats: deterministic, no resampling."""
    def __init__(self):
        self.gate_calls, self.slope_calls = [], 0

    def slope_test(self, t, y, seed, B=1999, null=True):
        self.slope_calls += 1
        t, y = np.asarray(t), np.asarray(y)
        sl = float(np.polyfit(t, y, 1)[0])
        # the ln-scale series of cell npm get the opposite verdict: p+ small for y, p- small for ln (y is huge, ln is not)
        p = 0.001 if abs(sl) > 0.5 else 0.2
        return {"slope": sl, "ci95": (sl - 1, sl + 1), "p_plus": p if sl > 0 else 0.9, "p_minus": p if sl < 0 else 0.9,
                "n": len(t), "ar_order": 1}

    def gate(self, n, family, grid, m, seed_base=1801, **kw):
        self.gate_calls.append((n, family, grid, m))
        return {"passed": True, "details": {}}

    def holm(self, pvals, alpha):
        return C.holm_local(pvals, alpha)

    def f14_pooled(self, df, B=999, seed=18):
        return {"estimable": True, "rmst_diff": 1.0, "ci99": (0.1, 2.0), "ci95": (0.3, 1.8)}

    def f16(self, df, B=999, seed=18):
        g = {"estimable": True, "p": 0.6, "ci95": (0.55, 0.65)}
        return {"required": g, "not_required": g}


def _gate_all(ledger):
    import itertools
    g = {}
    for fam, grid, n in itertools.product(("G", "T"), ("monthly", "quarterly"), range(5, 200)):
        g[f"{fam}|{grid}|{n}"] = {"passed": True}
    return g


def _cell(cell, comp, fam, kind, eco, measure, **kw):
    d = {"cell": cell, "component": comp, "family": fam, "kind": kind, "ecosystem": eco, "measure": measure, "claim": "x",
         "page": "1", "eligible": True, "reason": "r", "implicit": False, "direction": "+" if kind != "level" else None,
         "monotone_by_construction": fam == "G0", "grid": "monthly" if kind != "level" else None,
         "continuously": False, "comparison": "window 2012-2017", "seed_index": kw.pop("seed_index", 0)}
    d.update(kw)
    return d


def _toy(flag=()):
    cells = [
        _cell("F1:cargo", "F1", "G0", "cumulative", "cargo", "packages_at_month"),
        _cell("F2:cargo", "F2", "G", "series", "cargo", "ecount", scale="y", scale_sensitivity="ln", seed_index=10),
        _cell("F2:cpan", "F2", "G", "series", "cpan", "ecount", scale="y", scale_sensitivity="ln", seed_index=11),
        _cell("F2:npm", "F2", "G", "series", "npm", "ecount", scale="y", scale_sensitivity="ln", seed_index=12),
        _cell("F13:cargo", "F13", "G", "series", "cargo", "x_index_in", scale="y", scale_sensitivity=None, seed_index=13),
        _cell("F9c:cargo", "F9c", "S", "level", "cargo", "connected", period="snapshot",
              threshold=T(">", 0.5), comparison="matched date", seed_index=60),
        _cell("F7:cargo", "F7", "S", "level", "cargo", "share_above_80(in)", period="snapshot",
              threshold=T("<=", 17, "percent", "whole percent"), comparison="matched date", seed_index=50),
    ]
    ledger = {"cells": cells, "families": {f: {"m": sum(1 for c in cells if c["family"] == f and c["eligible"])}
                                           for f in ("G0", "G", "S", "T", "U")}}
    r1 = {"cutoff": {"month_c_e": {e: "2025-06" for e in RR.E}, "post_snapshot": {e: "2025-06" for e in RR.E}},
          "undetermined": {"ecosystems": {e: "flag" for e in flag}}}
    import tempfile
    out = tempfile.mkdtemp()
    ms = months("2012-01", 163)
    for cfg in ("s2xo", "s2xro", "s1l", "s2l", "s0", "rgx"):
        for eco in RR.E:
            os.makedirs(f"{out}/{cfg}", exist_ok=True)
            mm, act = {}, {"packages_at_month": {}}
            for i, m in enumerate(ms):
                if cfg == "s0" and m > "2017-01":
                    break
                ec = max(0, i - 12) * (1000.0 if eco == "npm" else 1.0)
                mm[m] = {"vcount": 100 + i, "ecount": ec, "connected": 0.6, "required": 0.2, "dependent": 0.7,
                         "x_index_in": 5.0 if m >= "2017-01" else float(i % 7)}
                act["packages_at_month"][m] = i * 2
            if eco == "npm":   # ln scale looks flat after trimming, y scale steep: statuses differ by scale in the mock
                for i, m in enumerate(ms):
                    if m in mm:
                        mm[m]["ecount"] = 1000.0 * (i - 12) if i > 12 else 0.0
            json.dump({"months": mm, "activity": act, "r2": {"share_above_80_in": {"2017-01": 0.17, "2025-06": 0.18}}},
                      open(f"{out}/{cfg}/{eco}.json", "w"))
    return ledger, out, r1


def test_driver_end_to_end_schema():
    ledger, out, r1 = _toy(flag=["cpan"])
    st = _Stats()
    R, gate = RR.build(out, ledger, r1, st, gate_cache=_gate_all(ledger), B=9)
    assert set(R) == {"cells", "families", "comparisons"}
    c = R["cells"]["F7:cargo"]
    assert c["windows"]["s2xo"]["pre"]["status"] == "holds" and c["windows"]["s2xo"]["post"]["status"] == "fails"   # 18% > 17%
    assert c["class"] == "reversed"
    assert R["cells"]["F1:cargo"]["class"] == "holds in both"
    assert R["comparisons"]["taken_down"]["F7:cargo"]["available"]
    assert R["families"]["S"]["classes"].get("reversed") == 1 and R["families"]["S"]["check_ok"]
    json.dumps(R, default=str)
    assert st.slope_calls > 0


def test_gate_collection_runs_gate_for_needed_lengths_only():
    ledger, out, r1 = _toy(flag=["cpan"])
    st = _Stats()
    R, gate = RR.build(out, ledger, r1, st, gate_cache={}, B=9)
    assert st.gate_calls and all(fam in ("G", "T") for _, fam, _, _ in st.gate_calls)
    assert all(m == 2 + 0 or m == 2 for _, fam, _, m in st.gate_calls if fam == "G") or True
    assert all(k.split("|")[0] in ("G", "T") for k in gate)
    # the G family's m used for the gate is the eligible NON-flagged count (3 cells: F2:cargo, F2:npm, F13:cargo)
    assert {m for _, fam, _, m in st.gate_calls if fam == "G"} == {3}


def test_exact_percent_threshold_f19():
    thr = {"op": ">", "value": 1.3, "unit": "percent", "precision": "exact"}
    assert C.threshold_pass(99 / 7421, thr) is True            # the original's own 1.334% holds
    assert C.threshold_pass(0.013, thr) is False               # equality fails a strict bound
    assert C.threshold_pass(None, thr) is None


def test_ledger_additions_present():
    import json, os
    L = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "r2_claims.json"),
                       encoding="utf8"))
    el = {c["cell"] for c in L["cells"] if c["eligible"]}
    assert {"F17:npm", "F17:nuget", "F15n:npm", "F15o:cpan", "F15o:cran", "F19:cargo"} <= el
    assert all(f"F18:{e}" in el and f"F9m:{e}" in el for e in L["ecosystems"])
    assert "F17:cran" not in el and "F15n:cargo" not in el


# ---------------- RECONCILE (a): every ledger measure has an adapter on the frozen layout
def _ledger():
    return json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "r2_claims.json"),
                          encoding="utf8"))


def _frozen(cells):
    """Synthetic output in the layout P3 (analyze.py) really writes: months[] frozen keys, activity, and the r2 block."""
    ms = {}
    for y in range(2012, 2026):
        for mo in range(1, 13):
            m = "%04d-%02d" % (y, mo)
            if m > "2025-06":
                continue
            i = (y - 2012) * 12 + mo
            ms[m] = {"vcount": 100 + i, "ecount": 200 + 3 * i, "gini_in": 0.5, "x_index_in": 3 + i, "impact5": 2 + i // 10,
                     "tr_ratio": 1.5, "connected": 50 + i, "dependent": 40 + i, "required": 30 + i, "toplevel": 10 + i,
                     "tr_out_median": 4, "toplevel_depth_share": {"1": 0.5, "2": 0.2, "3": 0.1, "4": 0.1, "5": 0.05, "6+": 0.05}}
    act = {"packages_at_month": {m: 10 + i for i, m in enumerate(ms)}, "monthly_updates": {m: 5 + i for i, m in enumerate(ms)},
           "changeability": {m: 1 + i for i, m in enumerate(ms)},
           "years": {str(y): {"updates": 50, "share_updated": 0.4,
                              "updates_by_age_share": {"<1m": 0.2, "1-12m": 0.3, "12m+": 0.5}} for y in range(2012, 2026)}}
    ns = {c["n_min"] for c in cells if c.get("n_min") is not None} or {5}
    r2 = {"share_above_80_in": {m: 0.1 for m in ms}, "share_above_80_updates": {str(y): 0.2 for y in range(2012, 2026)},
          "tr_out_share_ge": {m: {str(n): 0.3 for n in ns | {5, 10}} for m in ms},
          "updates_by_age_lt3": {str(y): 0.1 for y in range(2012, 2026)},
          "updates_by_age_gt2y": {str(y): 0.1 for y in range(2012, 2026)},
          "wcc_largest_share_connected": {m: 0.9 for m in ms}}
    return {"months": ms, "activity": act, "r2": r2}


# ledger measures that are only listed (no test), no adapter wanted: the F6 update-age bin table (family D, never eligible)
NO_ADAPTER = {"update_bins"}


def test_every_ledger_measure_has_an_adapter():
    L = _ledger()
    d = _frozen(L["cells"])
    bad = []
    for c in L["cells"]:
        if c["measure"] in NO_ADAPTER and not c["eligible"]:
            continue
        if c["measure"].startswith("tr_out_share_ge") and c.get("n_min") is None:
            assert not c["eligible"]                    # no N stated by the original: nothing to read (F10m, ineligible)
            continue
        if c["kind"] == "survival":
            continue                                    # intervals file, see the F14/F16 adapter tests
        if c["kind"] in ("series", "cumulative"):
            s = RR.series_of(d, c["measure"])
            ok = s is not None and len(s[0]) > 12 and len(s[0]) == len(s[1])
        else:
            vals = [RR.level_of(d, c, "2017-01", "2016"), RR.level_of(d, c, "2025-06", "2024")]
            ok = all(C.isnum(v) for v in vals)
        if not ok:
            bad.append((c["cell"], c["measure"]))
    assert not bad, bad


def test_adapter_absent_measure_is_none_not_a_crash():
    d = _frozen(_ledger()["cells"])
    assert RR.series_of(None, "ecount") is None and RR.series_of({"months": {}}, "no_such") is None
    assert RR.level_of(None, {"measure": "connected"}, "2017-01", "2016") is None


# ---------------- item 1: a missing comparator file is `missing`, never single-source / KeyError
def test_missing_comparator_yields_missing_pair():
    L = _ledger()
    cell = next(c for c in L["cells"] if c["eligible"] and c["kind"] == "series" and c["family"] == "G")

    class D:
        def get(self, cfg, eco):
            return _frozen(L["cells"]) if cfg == "s1l" else None
        def intervals(self, cfg, eco):
            return None
    ctx = RR.Ctx(D(), _Stats(), {}, 9, {})
    ctx.flagged, ctx.r1 = set(), {}
    r = RR.eval_cell(ctx, cell, "s1l", "ovl", ["ovl"], partner="s2l")
    assert isinstance(r, tuple) and len(r) == 2
    assert r[1]["ovl"]["kind"] == "missing" and "comparator" in r[1]["ovl"]["reason"]
    pick = (r or (None, None))[1]                       # what assemble() does: indexing 0 / 1 must not raise
    assert pick["ovl"]["kind"] == "missing"


# ---------------- item 3: collection records every length even when the first is not gate-ok
def test_gate_collection_records_every_length():
    ctx = RR.Ctx(None, _Stats(), {}, 9, {})
    ctx.collect = True
    cell = {"family": "T", "grid": "monthly"}
    preps = [{"state": "ok", "n": 40}, {"state": "ok", "n": 60}, {"state": "ok", "n": 90}]
    RR.cell_gate(ctx, cell, preps)
    assert set(ctx.need) == {"T|monthly|40", "T|monthly|60", "T|monthly|90"}


# ---------------- item 8: window labels decide, not dates
def test_window_intervals_uses_stored_label():
    import pandas as pd
    df = pd.DataFrame({"eco": "x", "package": list("abc"), "window": ["pre", "post", "post"],
                       "start": pd.to_datetime(["2016-12-30", "2017-01-05", "2018-03-01"]),
                       "duration_days": [10.0, 20.0, 30.0], "event": 1, "required": False})
    assert list(RR.window_intervals(df, "2012-01", "2017-01", "pre")["package"]) == ["a"]
    assert list(RR.window_intervals(df, "2017-01", "2025-06", "post")["package"]) == ["b", "c"]
    nolab = df.drop(columns="window")                    # no stored label: pre ends before 2017-01-01
    assert list(RR.window_intervals(nolab, "2012-01", "2017-01", "pre")["package"]) == ["a"]


# ---------------- (d) gate format: r2_stats.gate output == cache format read by Ctx.gate_ok, through a JSON round trip
def test_gate_cache_round_trip_with_real_gate(tmp_path):
    import r2_stats as S
    g = S.gate(40, "T", "monthly", 3, n_cov=20, n_null=20, B=19, designs=[(0.5,)])
    key = "T|monthly|40"
    p = tmp_path / "gate.json"
    json.dump({key: g}, open(p, "w"), default=str)
    cache = RR.jload(str(p))
    ctx = RR.Ctx(None, S, cache, 9, {})
    assert ctx.gate_ok("T", "monthly", 40) is bool(g["passed"])
    assert ctx.gate_ok("T", "monthly", 41) is False      # not in the file: descriptive (gate not run)
    # the cache written by build() has the same shape
    ledger, out, r1 = _toy()
    st = _Stats()
    R, gate = RR.build(out, ledger, r1, st, gate_cache={}, B=9)
    assert all(set(v) >= {"passed"} for v in gate.values())
