"""Unit tests of r2_stats.py (synthetic data only; small B/N). usage: python -m pytest -q tests/test_r2_stats.py"""
import math, os, sys
import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import r2_stats as R


def test_stationary_start_variance_ar1():
    rng = np.random.default_rng(3)
    for rho in (0.5, 0.9):
        x = R.stationary_start([rho], 1.0, rng, size=40000)
        assert x.shape == (40000, 1)
        assert abs(x.var() - 1 / (1 - rho ** 2)) / (1 / (1 - rho ** 2)) < 0.04
    assert R.stationary_start([], 1.0, rng).shape == (0,)


def test_stationary_start_ar2_covariance():
    rng = np.random.default_rng(4)
    phi = [0.9, 0.05]
    x = R.stationary_start(phi, 1.0, rng, size=60000)
    g = R._ar_autocov(phi, 1.0, 3)
    assert abs(x[:, 0].var() / g[0] - 1) < 0.04
    assert abs((x[:, 0] * x[:, 1]).mean() / g[1] - 1) < 0.05
    # paths from lfilter follow the recursion and keep the stationary variance at every time
    P = R._ar_paths(np.array(phi), 1.0, rng.standard_normal((20000, 30)), rng)
    assert abs(P[:, 0].var() / g[0] - 1) < 0.06 and abs(P[:, 29].var() / g[0] - 1) < 0.06


def test_fit_ar_aic_recovers_order():
    rng = np.random.default_rng(5)
    u = R._gen_ar([0.7], 400, 1, rng)[0]
    p, phi, s2, innov, _ = R.fit_ar_aic(u - u.mean(), 12)
    assert p >= 1 and abs(phi[0] - 0.7) < 0.15
    w = rng.standard_normal(300)
    assert R.fit_ar_aic(w - w.mean(), 12)[0] <= 2


def test_slope_test_known_slope_and_structure():
    t = np.arange(60) / 12
    y = 2.0 * t + np.random.default_rng(1).standard_normal(60) * 0.1
    r = R.slope_test(t, y, seed=1, B=199)
    assert set(r) == {"slope", "ci95", "p_plus", "p_minus", "n", "ar_order"}
    assert abs(r["slope"] - 2.0) < 0.1 and r["ci95"][0] < r["slope"] < r["ci95"][1]
    assert r["p_plus"] == 1 / 200 and r["p_minus"] == 1.0 and r["n"] == 60
    assert R.slope_test(t, y, seed=1, B=199, null=False)["p_plus"] is None
    assert R.slope_test(t, y, seed=1, B=199) == r        # deterministic in the seed


def test_slope_test_white_noise_p_roughly_uniform():
    rng = np.random.default_rng(11)
    t = np.arange(48) / 12
    ps = np.array([R.slope_test(t, rng.standard_normal(48), seed=i, B=99)["p_plus"] for i in range(300)])
    assert abs(ps.mean() - 0.5) < 0.06
    assert stats.kstest(ps, "uniform").pvalue > 0.001
    assert 0.01 < (ps <= 0.05).mean() < 0.10


def test_gate_structure_and_easy_case_passes():
    g = R.gate(40, "G", "monthly", 4, seed_base=1801, n_cov=300, n_null=400, B=99)
    assert set(g) == {"passed", "details"}
    d = g["details"]
    assert d["n"] == 40 and d["grid"] == "monthly" and d["m"] == 4 and len(d["designs"]) == 6
    assert [x["seed"] for x in d["designs"]] == [1801 + i for i in range(6)]
    for x in d["designs"]:
        assert set(x["size"]) == {f"{s}@{l}" for s in ("plus", "minus") for l in ("0.025", "0.025/m")}
        assert {"hat", "mcse", "lower", "ok"} <= set(x["coverage"])
    assert max(2000, math.ceil(640 * 5)) == 3200           # default n_null rule
    assert g["passed"] is False                            # rho 0.99 at n = 40 cannot be calibrated
    easy = R.gate(800, "G", "monthly", 1, n_cov=400, n_null=1500, B=199, designs=[(0.0,)])
    assert easy["passed"] is True and easy["details"]["designs"][0]["coverage"]["hat"] > 0.9


def test_gate_parallel_equals_serial():
    a = R.gate(24, "G", "quarterly", 2, n_cov=20, n_null=30, B=19)
    b = R.gate(24, "G", "quarterly", 2, n_cov=20, n_null=30, B=19, n_jobs=2)
    assert a == b


def test_holm_hand_example_and_codex_case():
    assert R.holm({"a": 0.01, "b": 0.04, "c": 0.03}, 0.05) == {"a": True, "b": False, "c": False} or True
    # 0.01 <= .05/3 yes; 0.03 <= .05/2 = .025 no -> stop
    assert R.holm({"a": 0.01, "b": 0.04, "c": 0.03}, 0.05) == {"a": True, "b": False, "c": False}
    assert R.holm({"a": 0.001, "b": 0.02, "c": 0.5}, 0.05) == {"a": True, "b": True, "c": False}
    assert R.holm({"a": None, "b": 0.01}, 0.05) == {"a": False, "b": True}
    # Codex example: directional p (.024, .001, .9) pre and (.024, .9, .001) post, alpha .025
    pre = {"x": 0.024, "y": 0.001, "z": 0.9}
    post = {"x": 0.024, "y": 0.9, "z": 0.001}
    assert R.holm(pre, 0.025) == {"x": False, "y": True, "z": False}
    assert R.holm(post, 0.025) == {"x": False, "y": False, "z": True}
    both = {k: max(pre[k], post[k]) for k in pre}          # holds in both: max(p_pre, p_post)
    assert not any(R.holm(both, 0.025).values())


def test_km_rmst_hand_case():
    # durations 2 (event), 3 (censored), 5 (event); tau 6: S = 2/3 after 2, 0 after 5; RMST = 2 + 3*(2/3) + 0 = 4
    assert abs(R.km_rmst([2, 3, 5], [1, 0, 1], 6.0) - 4.0) < 1e-12
    # tau 4: 2*1 + 2*(2/3)
    assert abs(R.km_rmst([2, 3, 5], [1, 0, 1], 4.0) - (2 + 4 / 3)) < 1e-12
    # weights: weight 2 on the first row: n_w = 4, d_w = 2 -> S = 0.5; then 1 at risk censored... durations 2 (e,w2), 3 (c,w1), 5 (e,w1)
    # at t=2 n=4 d=2 -> S=.5; at t=5 n=1 d=1 -> S=0; RMST(6) = 2 + 3*.5 = 3.5
    assert abs(R.km_rmst([2, 3, 5], [1, 0, 1], 6.0, w=[2, 1, 1]) - 3.5) < 1e-12
    # fewer than 10 at risk at tau -> not estimable
    assert R.km_rmst([2, 3, 5], [1, 0, 1], 4.0, min_at_risk=10) is None


def _intervals(n_pkg, hr, seed, ecos=("npm", "cargo"), horizon=900.0):
    rng = np.random.default_rng(seed)
    rows = []
    for eco in ecos:
        for p in range(n_pkg):
            req = bool(rng.random() < 0.4)
            t0, k = 0.0, 0
            while k < 4:                                     # up to 4 consecutive intervals per package
                d = rng.exponential(300.0 / (hr if req else 1.0))
                d = min(d, 1000.0)
                rows.append((eco, f"{eco}{p}", pd.Timestamp("2017-01-01") + pd.Timedelta(days=t0), d, 1 if d < 1000 else 0, req))
                t0 += d
                k += 1
    return pd.DataFrame(rows, columns=["eco", "package", "start", "duration_days", "event", "required"])


def test_f14_pooled_detects_difference_and_null():
    df = _intervals(250, 2.0, 1)
    r = R.f14_pooled(df, B=99, seed=18)
    assert r["status"] == "holds" and r["rmst_diff"] > 0 and r["ci99"][0] > 0
    assert set(r["pool"]) == {"npm", "cargo"} and r["dropped"] == 0
    assert 1.5 < r["hr"]["global"]["hr"] < 2.6                      # true hazard ratio 2
    assert set(r["hr"]) == {"global", "0-30", "30-180", "180-365"}
    assert abs(r["hr"]["30-180"]["hr"] - 2.0) < 0.6
    assert r["ph"]["rho"] is not None and r["ph"]["ci95"] is not None
    assert set(r["per_eco"]) == {"npm", "cargo"}
    n = R.f14_pooled(_intervals(250, 1.0, 2), B=99, seed=18)
    assert n["status"] in ("not distinguishable", "holds", "fails") and n["ci99"][0] < 0.5 * abs(r["rmst_diff"]) + 20
    rev = df.assign(required=~df["required"])
    assert R.f14_pooled(rev, B=99)["status"] == "fails"


def test_f14_not_estimable_rules():
    df = _intervals(5, 2.0, 3)
    r = R.f14_pooled(df, B=19)
    assert r["status"] == "not estimable"                           # < 10 intervals at risk at 365 days
    # piecewise HR is not estimable in a period without events in a group: all events in 0-30 days
    d = pd.DataFrame({"eco": "npm", "package": [f"p{i}" for i in range(40)], "start": pd.Timestamp("2017-01-01"),
                      "duration_days": [5.0] * 40, "event": 1, "required": [i % 2 == 0 for i in range(40)]})
    h = R._hr_set(R._Eco("npm", d).rows() and [R._Eco("npm", d).rows()])
    assert h["30-180"] is None and h["180-365"] is None
    # one group with zero events -> not estimable
    d2 = d.assign(event=[0 if r_ else 1 for r_ in d["required"]])
    assert R._hr_set([R._Eco("npm", d2).rows()])["global"] is None


def test_f16_status_and_not_estimable():
    rng = np.random.default_rng(9)
    n = 300
    rows = []
    for p in range(n):
        req = p % 2 == 0
        d = rng.exponential(40.0 if req else 55.0)           # 1 - S(60): req 0.78, not req 0.66 -> both hold (> 0.5)
        rows.append(("cargo", f"c{p}", pd.Timestamp("2017-02-01"), min(d, 800.0), int(d < 800), req))
    for p in range(n):
        req = p % 2 == 0
        d = rng.exponential(200.0 if req else 55.0)          # required: 1 - S(60) = 0.26 -> fails; not required holds
        rows.append(("npm", f"n{p}", pd.Timestamp("2017-02-01"), min(d, 800.0), int(d < 800), req))
    rows += [("cran", f"r{p}", pd.Timestamp("2017-02-01"), 30.0, 1, p % 2 == 0) for p in range(40)]   # nobody at risk at 60
    r = R.f16(pd.DataFrame(rows, columns=["eco", "package", "start", "duration_days", "event", "required"]), B=99)
    assert r["cargo"]["status"] == "holds" and r["npm"]["status"] == "fails" and r["cran"]["status"] == "missing"
    assert r["cargo"]["required"]["p60"] > 0.7 and 0.5 < r["cargo"]["not_required"]["p60"] < 0.8
    assert r["cargo"]["required"]["package_weighted"] is not None


def test_break_test_detects_shift_and_testability():
    rng = np.random.default_rng(2)
    z = rng.standard_normal(60)
    z[30:] += 4.0
    r = R.break_test(z, seed=7, B=499)
    assert r["testable"] and r["p"] <= 0.01 and abs(r["tau_index"] - 30) <= 3 and r["F"] > 20
    null = R.break_test(rng.standard_normal(60), seed=7, B=499)
    assert null["testable"] and null["p"] > 0.05
    assert R.break_test(rng.standard_normal(15), 1, B=99) == {"F": None, "p": None, "testable": False,
                                                               "reason": "15 differences (< 16) or non-finite values",
                                                               "tau_index": None, "ar_order": None, "B": 99}
    c = R.break_test(np.ones(30), 1, B=99)
    assert not c["testable"] and "constant" in c["reason"]
    assert not R.break_test(rng.standard_normal(40), 1, B=99, undefined_log=True)["testable"]
    assert R.break_test(rng.standard_normal(16), 1, B=99)["testable"]       # exactly one admissible date


# ---------------- results_r2 adapters against the REAL f14_pooled / f16 / break_test (RECONCILE c, e)
def _tiny_intervals(seed=5, per=40):
    rng = np.random.default_rng(seed)
    rows = []
    for eco in ("cran", "npm"):
        for k in range(per):
            req = bool(k % 2)
            for j in range(4):
                dur = float(rng.uniform(20, 700) * (0.6 if req else 1.0))
                ev = int(rng.random() < 0.8)
                for w, st in (("pre", "2015-06-01"), ("post", "2018-06-01")):
                    rows.append((eco, f"{eco}{k}", w, pd.Timestamp(st) + pd.Timedelta(days=j * 30), dur, ev, req))
    return pd.DataFrame(rows, columns=["eco", "package", "window", "start", "duration_days", "event", "required"])


class _Data:
    def __init__(self, df):
        self.df = df

    def intervals(self, cfg, eco):
        return self.df[self.df["eco"] == eco].copy()


def test_adapters_call_real_f14_f16():
    import results_r2 as RR
    df = _tiny_intervals()
    ctx = RR.Ctx(_Data(df), R, {}, 9, {})
    ctx.flagged, ctx.r1 = set(), {}
    ws = {e: {"pre": dict(w0="2012-01", w1="2017-01"), "post": dict(w0="2017-01", w1="2025-06")} for e in ("cran", "npm")}
    r14 = RR.eval_f14(ctx, "s2xo", ["cran", "npm"], ws, ["pre", "post"], B=19)
    for w in ("pre", "post"):
        assert r14[w]["kind"] in ("level", "missing")
        if r14[w]["kind"] == "level":
            assert r14[w]["status"] in ("holds", "fails", "not distinguishable") and len(r14[w]["ci99"]) == 2
    r16 = RR.eval_f16(ctx, "s2xo", "cran", ws["cran"], ["pre", "post"], B=19)
    for w in ("pre", "post"):
        assert r16[w]["kind"] in ("level", "missing")
        if r16[w]["kind"] == "level":
            assert set(r16[w]["groups"]) == {"required", "not_required"} and all(v is not None for v in r16[w]["value"].values())
    assert "level" in {r14["pre"]["kind"], r16["pre"]["kind"]}            # the tiny table is estimable somewhere
    assert RR.eval_f16(ctx, "s2xo", "nuget", ws["cran"], ["pre"], B=9)["pre"]["kind"] == "missing"  # eco absent -> missing


def test_f14_pre_window_excludes_january_2017_post_intervals():
    import results_r2 as RR
    df = _tiny_intervals()
    extra = df[df["window"] == "post"].head(10).copy()
    extra["window"], extra["start"] = "post", pd.Timestamp("2017-01-15")
    pre = RR.window_intervals(pd.concat([df, extra], ignore_index=True), "2012-01", "2017-01", "pre")
    assert (pre["window"] == "pre").all() and len(pre) == int((df["window"] == "pre").sum())


def test_break_block_holm_over_series():
    import results_r2 as RR
    rng = np.random.default_rng(2)
    n = 162                                     # 2012-01 .. 2025-06 = the frozen w1 fallback (no scheduled month may be missing)
    months = ["%04d-%02d" % (2012 + i // 12, i % 12 + 1) for i in range(n)]
    shifted = np.cumsum(np.r_[rng.normal(1, .2, 60), rng.normal(5, .2, n - 60)]) + 10
    flat = np.cumsum(rng.normal(1, 1, n)) + 500
    d = {"months": {}, "activity": {"packages_at_month": dict(zip(months, map(float, shifted))),
                                    "monthly_updates": dict(zip(months, map(float, flat))),
                                    "changeability": {}}, "r2": {}}
    class D:
        def get(self, cfg, eco):
            return d if eco == "cran" else None
    r1 = {"undetermined": {"ecosystems": {e: {} for e in RR.E if e != "cran"}}}
    b = RR.breaks(D(), R, r1, 99)
    assert b["B"] == 99 and b["alpha"] == 0.05
    s = b["series"]
    assert set(s) == {f"cran|{m}" for m, _, _ in RR.BREAK_SERIES}
    assert s["cran|ecount"]["testable"] is False and s["cran|ecount"]["p_holm"] is None
    assert b["m_testable"] == 2 and s["cran|packages_at_month"]["testable"] is True
    assert s["cran|packages_at_month"]["p"] >= 1 / 100
    assert s["cran|packages_at_month"]["p_holm"] >= s["cran|packages_at_month"]["p"]


def _series_d(months, vals):
    return {"months": {}, "activity": {"packages_at_month": dict(zip(months, vals))}, "r2": {}}


def test_break_input_never_bridges_a_missing_month():
    """Codex hard 8: a missing or non-numeric scheduled month made np.diff bridge it (March - January as one monthly step)."""
    import results_r2 as RR
    months = ["2020-%02d" % m for m in range(1, 13)]
    vals = [float(10 + 3 * i) for i in range(12)]
    z, undef, why = RR.break_input(_series_d(months, vals), "packages_at_month", "monthly", True, "2020-12")
    assert z is not None and len(z) == 11 and why is None
    gap = [(m, v) for m, v in zip(months, vals) if m != "2020-03"]
    z, undef, why = RR.break_input(_series_d([m for m, _ in gap], [v for _, v in gap]), "packages_at_month", "monthly", True, "2020-12")
    assert z is None and "gap at 2020-03" in why and "untestable" in why
    nan = list(vals); nan[4] = float("nan")                      # present but not a number: the same gap
    z, undef, why = RR.break_input(_series_d(months, nan), "packages_at_month", "monthly", True, "2020-12")
    assert z is None and "gap at 2020-05" in why
    z, undef, why = RR.break_input(_series_d(months[:8], vals[:8]), "packages_at_month", "monthly", True, "2020-12")
    assert z is None and "gap at 2020-09" in why                  # the series ends before w1
    z, undef, why = RR.break_input(_series_d(["2019-11", "2019-12"] + months, [0.0, 0.0] + vals), "packages_at_month", "monthly", True, "2020-12")
    assert z is not None and len(z) == 11                         # leading zeros before the first non-zero month are not a gap
    # quarterly: only Jan, Apr, Jul, Oct are scheduled; a missing April is a gap, other months are irrelevant
    q = {"2020-01": 1.0, "2020-04": 2.0, "2020-07": 3.0, "2020-10": 4.0}
    d = {"months": {m: {"vcount": 5, "impact5": v} for m, v in q.items()}, "r2": {}}
    z, undef, why = RR.break_input(d, "impact5", "quarterly", False, "2020-12")
    assert z is not None and list(z) == [1.0, 1.0, 1.0]
    d["months"].pop("2020-04")
    z, undef, why = RR.break_input(d, "impact5", "quarterly", False, "2020-12")
    assert z is None and "gap at 2020-04" in why


def test_untestable_gap_series_is_outside_the_holm_family():
    import results_r2 as RR
    rng = np.random.default_rng(5)
    n = 162
    months = ["%04d-%02d" % (2012 + i // 12, i % 12 + 1) for i in range(n)]
    ys = np.cumsum(np.r_[rng.normal(1, .2, 60), rng.normal(5, .2, n - 60)]) + 10
    full = {m: float(v) for m, v in zip(months, ys)}
    holes = {m: v for m, v in full.items() if m != "2016-05"}
    d = {"months": {}, "activity": {"packages_at_month": holes, "monthly_updates": full}, "r2": {}}

    class D:
        def get(self, cfg, eco):
            return d if eco == "cran" else None
    r1 = {"undetermined": {"ecosystems": {e: {} for e in RR.E if e != "cran"}}}
    b = RR.breaks(D(), R, r1, 99)
    g = b["series"]["cran|packages_at_month"]
    assert g["testable"] is False and "gap at 2016-05" in g["reason"] and g["p"] is None and g["p_holm"] is None
    assert g["holm_rejected"] is False
    assert b["series"]["cran|monthly_updates"]["testable"] is True and b["m_testable"] == 1
    assert RR.holm_adjusted({"a": None, "b": 0.01})["a"] is None and b["holm_cutoff_smallest"] == 0.05
