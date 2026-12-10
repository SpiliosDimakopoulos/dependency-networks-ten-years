"""Unit tests of r1_stats.py (synthetic data only; seconds on a PC). usage: python tests/test_r1_stats.py"""
import math, os, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import r1_stats as R

rng = np.random.default_rng(1)
fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name, info)
    if not ok:
        fails.append(name)


# Cox with Efron ties against lifelines (durations rounded to whole days -> many ties)
n = 3000
x = rng.random(n) < 0.4
dur = np.ceil(rng.exponential(np.where(x, 20.0, 35.0)))
event = rng.random(n) < 0.85
b = R.cox_binary(dur, event, x)
try:
    import pandas as pd
    from lifelines import CoxPHFitter
    cph = CoxPHFitter().fit(pd.DataFrame({"d": dur, "e": event, "x": x.astype(float)}), "d", "e")
    bl = float(cph.params_["x"])
    check("cox efron = lifelines", b is not None and abs(b - bl) < 1e-5, f"{b} vs {bl}")
except ImportError:
    print("SKIP lifelines not installed")
# separation: every required interval ends before every other one -> not estimable
check("cox separation -> None", R.cox_binary(np.r_[np.arange(1, 51), np.arange(100, 150)], np.ones(100, bool),
                                              np.r_[np.ones(50, bool), np.zeros(50, bool)]) is None)

# KM median, reached and not reached
m, r = R.km_median(np.array([1, 2, 3, 4, 5.0]), np.ones(5, bool))
check("km median", m == 3 and r, f"{m} {r}")
m, r = R.km_median(np.array([1, 2, 3, 4, 5.0]), np.array([1, 0, 0, 0, 0], bool))
check("km median unreached -> max, flagged", m == 5 and not r)

# F14 end to end on clustered data
grp = rng.integers(0, 300, n)
res = R.f14(dur, event, x, grp, B=99)
check("f14 holds when required update faster", res["status"] == "holds", str({k: res[k] for k in ("hr", "hr_ci",
      "median_diff", "median_diff_ci", "B_valid")}))
check("f14 carries median flags", "median_flagged" in res and "B_median_unreached" in res)

# Spearman: ties use average ranks (scipy reference), exact p over 5040 permutations
from scipy.stats import spearmanr
a = np.array([1, 2, 2, 3, 5, 5, 7.0]); c = np.array([2, 1, 3, 3, 6, 5, 9.0])
s = R.spearman_exact(a, c)
check("spearman ties = scipy", abs(s["rho"] - spearmanr(a, c)[0]) < 1e-12, f"{s['rho']}")
check("spearman 5040 permutations", s["permutations"] == 5040 and 0 < s["p_exact"] <= 1)
check("spearman needs 7 finite pairs", "undefined" in R.spearman_exact(a[:5], c[:5]) and
      "undefined" in R.spearman_exact(np.r_[a[:6], np.nan], c) and "undefined" in R.spearman_exact(np.ones(7), c))
s1 = R.spearman_exact(a, a)
check("spearman rho = 1 -> Fisher limit", s1["rho"] == 1.0 and s1["ci_fisher_bw"] == [1.0, 1.0], str(s1["ci_fisher_bw"]))
check("holm fixed family m", R.holm([0.01, None, 0.04, 0.03], m=4) == [0.04, None, 0.09, 0.09],
      str(R.holm([0.01, None, 0.04, 0.03], m=4)))
check("changepoint empty -> ineligible", "ineligible" in R.changepoint(np.array([]), np.array([])))

# Exponential fit with calendar-year predictors (Codex: extrapolated intercept below the bound)
t = 2012 + np.arange(80) / 12.0
y = 50 * np.exp(0.3 * (t - 2012)) * (1 + 0.01 * rng.standard_normal(80))
ll, p, rho, s2 = R.fit_exp(y, t)
check("exp fit on calendar years", abs(p[1] - 0.3) < 0.01 and math.isfinite(ll), f"b={p[1]:.4f}")
f = R.forms_aicc(y, t - 2012)
check("forms: exp series -> exp", f["form"] == "exp", str(f["form"]))
yl = 100 + 40 * (t - 2012) + rng.standard_normal(80)
check("forms: linear series -> lin", R.forms_aicc(yl, t - 2012)["form"] == "lin")

# AR(1) exact ML recovers rho
e = np.zeros(400); w = rng.standard_normal(400)
for i in range(1, 400):
    e[i] = 0.6 * e[i - 1] + w[i]
tt = np.arange(400) / 12.0
_, beta, rho, _ = R.fit_linear(1 + 2 * tt + e, np.column_stack([np.ones(400), tt]))
check("AR(1) rho recovered", abs(rho - 0.6) < 0.1, f"rho={rho:.3f}")

# changepoint: clear break detected, none -> large p (small B for speed)
tt = np.arange(96) / 12.0
z1 = np.where(tt < 4, 0.1 * tt, 0.4 + 0.6 * (tt - 4)) + 0.02 * rng.standard_normal(96)
c1 = R.changepoint(z1, tt, B=49)
check("changepoint found", c1["p"] <= 0.05 and abs(c1["tau"] - 4) < 0.3, str(c1))
c0 = R.changepoint(0.3 * tt + 0.05 * rng.standard_normal(96), tt, B=49)
check("no changepoint", c0["p"] > 0.05, str(c0["p"]))
check("holm", R.holm([0.01, None, 0.04, 0.03]) == [0.03, None, 0.06, 0.06], str(R.holm([0.01, None, 0.04, 0.03])))

# rolling forecast: linear series -> lin or naive wins, never exp; zero horizon skipped
dates = np.arange(np.datetime64("2012-01"), np.datetime64("2025-07"))
yl = 10 + 3.0 * np.arange(len(dates))
fc = R.rolling_forecast(dates, yl, np.arange(np.datetime64("2017-01"), np.datetime64("2025-01"), 12), "2025-06")
check("forecast linear", fc["wins"]["exp"] == 0 and sum(fc["wins"].values()) == 8, str(fc["wins"]))

# Kitagawa: parts sum to the change; empty cells; zero population -> None
k = R.kitagawa({"0": 50, "1": 30, "3": 20}, {"0": 40, "1": 10, "3": 2}, {"0": 20, "1": 30, "5": 50}, {"0": 15, "1": 9, "5": 5})
check("kitagawa sums", abs(k["residual"]) < 1e-12, str(k))
check("kitagawa zero population", R.kitagawa({}, {}, {"0": 1}, {"0": 1}) is None)

# screen power: a clean ecosystem chooses a k and detects a 20% version deletion
h = {y: {0: 100, 1: 300, 2: 300, 3: 300} for y in range(2012, 2025)}
sp = R.screen_power(h, sims=50)
check("screen k chosen", sp["k"] == 0.95, str(sp["k"]))
check("screen detects 20% version loss", sp["detection"]["2020|version|0.2"] >= 0.8, str(sp["detection"]["2020|version|0.2"]))

print("FAILED:", fails if fails else "none")
sys.exit(1 if fails else 0)
