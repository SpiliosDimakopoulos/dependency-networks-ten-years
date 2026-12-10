"""Statistics of Amendment R1 (PLAN.md, tag plan-R1-2026-12-10). Pure functions on arrays; no data access.

R1.F: exact Gaussian AR(1) likelihood (Prais-Winsten), AICc of the linear and exponential forms, sup-LR changepoint test with a
      parametric bootstrap, Holm, annual growth, rolling-origin forecasts.
R1.G: Cox model with one binary covariate and Efron ties (own Newton code), Kaplan-Meier medians, package-level bootstrap,
      Spearman with exact permutation p, Fisher-z (Bonett-Wright) interval and leave-one-out range.
R1.C: coverage-screen power by simulated thinning.  R1.H: Kitagawa decomposition with the empty-cell rule.
"""
import itertools, math
import numpy as np
from scipy.optimize import least_squares, minimize_scalar

SEED = 18
RHO_MAX = 0.99


# ---------- R1.F: AR(1) likelihood ----------
def _pw(a, rho):
    """Prais-Winsten transform of a vector or of the columns of a matrix."""
    a = np.asarray(a, dtype=float)
    out = np.empty_like(a)
    out[0] = math.sqrt(1 - rho * rho) * a[0]
    out[1:] = a[1:] - rho * a[:-1]
    return out


def _loglik(ssr, n, rho):
    """Exact AR(1) Gaussian log-likelihood with sigma^2 concentrated out (sigma^2 = SSR / n)."""
    s2 = max(ssr / n, 1e-300)
    return -0.5 * n * (math.log(2 * math.pi * s2) + 1) + 0.5 * math.log(1 - rho * rho)


def _gls_lin(y, X, rho):
    ys, Xs = _pw(y, rho), _pw(X, rho)
    beta, *_ = np.linalg.lstsq(Xs, ys, rcond=None)
    r = ys - Xs @ beta
    return float(r @ r), beta


def fit_linear(y, X):
    """Exact ML of y = X beta + AR(1) error; returns (logL, beta, rho, sigma2)."""
    y, X = np.asarray(y, float), np.asarray(X, float)
    n = len(y)
    res = minimize_scalar(lambda r: -_loglik(_gls_lin(y, X, r)[0], n, r), bounds=(-RHO_MAX, RHO_MAX), method="bounded",
                          options={"xatol": 1e-6})
    rho = float(res.x)
    ssr, beta = _gls_lin(y, X, rho)
    return _loglik(ssr, n, rho), beta, rho, ssr / n


def _ssr_exp(y, t, rho, p0):
    f = lambda p: _pw(y - p[0] * np.exp(p[1] * t), rho)
    r = least_squares(f, p0, bounds=([1e-12, -np.inf], [np.inf, np.inf]), method="trf")
    return float(r.fun @ r.fun), r.x


def fit_exp(y, t):
    """Exact ML of y = a exp(b t) + AR(1) error (a > 0); start from the OLS fit of ln y (positive y)."""
    y, t = np.asarray(y, float), np.asarray(t, float)
    # fit on t - t0 (t0 = first observation): a exp(b t) = a' exp(b (t - t0)) with a = a' exp(-b t0), the same likelihood;
    # the start value of a' is then a fitted level inside the data, never an extrapolated intercept below the bound
    t0 = float(t.min())
    ts = t - t0
    pos = y > 0
    b, la = np.polyfit(ts[pos], np.log(y[pos]), 1) if pos.sum() >= 2 else (0.0, math.log(max(y.mean(), 1e-9)))
    p0 = np.array([min(max(math.exp(min(la, 700.0)), 1e-9), 1e300), b])
    n = len(y)
    res = minimize_scalar(lambda r: -_loglik(_ssr_exp(y, ts, r, p0)[0], n, r), bounds=(-RHO_MAX, RHO_MAX),
                          method="bounded", options={"xatol": 1e-5})
    rho = float(res.x)
    ssr, p = _ssr_exp(y, ts, rho, p0)
    return _loglik(ssr, n, rho), np.array([p[0] * math.exp(-p[1] * t0), p[1]]), rho, ssr / n


def aicc(logl, k, n):
    return -2 * logl + 2 * k + (2 * k * (k + 1) / (n - k - 1) if n - k - 1 > 0 else float("inf"))


def forms_aicc(y, t):
    """R1.F forms by one likelihood: AICc (k = 4) of lin and exp on the same observations; better form, tie if diff < 2."""
    y, t = np.asarray(y, float), np.asarray(t, float)
    n = len(y)
    if n < 6 or not (y > 0).any():  # AICc with k = 4 is defined for n > 5
        return None
    X = np.column_stack([np.ones(n), t])
    ll, _, rl, _ = fit_linear(y, X)
    le, pe, re_, _ = fit_exp(y, t)
    a_l, a_e = aicc(ll, 4, n), aicc(le, 4, n)
    # convergence flags (reported, never used to change the rule): rho at the profile bound, a non-finite likelihood,
    # or the exponential level a at its lower bound
    flags = [f for f, bad in (("rho_lin_at_bound", abs(rl) > RHO_MAX - 1e-3), ("rho_exp_at_bound", abs(re_) > RHO_MAX - 1e-3),
                              ("loglik_not_finite", not (math.isfinite(ll) and math.isfinite(le))),
                              ("exp_level_at_bound", pe[0] <= 1e-9)) if bad]
    if not (math.isfinite(a_l) and math.isfinite(a_e)):
        return {"n": n, "aicc_lin": a_l, "aicc_exp": a_e, "form": None, "exp_rate": float(pe[1]), "flags": flags,
                "undefined": "non-finite AICc"}
    form = "tie" if abs(a_l - a_e) < 2 else ("lin" if a_l < a_e else "exp")
    return {"n": n, "aicc_lin": a_l, "aicc_exp": a_e, "form": form, "exp_rate": float(pe[1]), "rho_lin": rl,
            "rho_exp": re_, "flags": flags}


# ---------- R1.F: changepoint ----------
def _pw_design(t, tau):
    X = np.column_stack([np.ones(len(t)), t])
    return X if tau is None else np.column_stack([X, np.maximum(0.0, t - tau)])


def break_grid(t, frac=0.15):
    lo, hi = t.min() + frac * (t.max() - t.min()), t.max() - frac * (t.max() - t.min())
    return t[(t >= lo) & (t <= hi)]


def sup_lr(z, t, taus):
    l0 = fit_linear(z, _pw_design(t, None))[0]
    best, tau_hat = -np.inf, None
    for tau in taus:
        l1 = fit_linear(z, _pw_design(t, tau))[0]
        if l1 > best:
            best, tau_hat = l1, float(tau)
    return max(0.0, 2 * (best - l0)), tau_hat


def changepoint(z, t, B=999, seed=SEED):
    """sup-LR test of one continuous break against none, AR(1) errors; parametric bootstrap from the fitted null."""
    z, t = np.asarray(z, float), np.asarray(t, float)
    if len(z) < 12 or not np.isfinite(z).all():
        return {"ineligible": f"{len(z)} observations (< 12) or non-finite values"}
    taus = break_grid(t)
    if len(taus) == 0:
        return {"ineligible": "no grid point in the middle 70% of the span"}
    lr, tau_hat = sup_lr(z, t, taus)
    _, beta, rho, s2 = fit_linear(z, _pw_design(t, None))
    mu = _pw_design(t, None) @ beta
    rng = np.random.default_rng(seed)
    n, ge = len(z), 0
    for _ in range(B):
        e = rng.normal(0, math.sqrt(s2), n)
        u = np.empty(n)
        u[0] = e[0] / math.sqrt(1 - rho * rho)
        for i in range(1, n):
            u[i] = rho * u[i - 1] + e[i]
        ge += sup_lr(mu + u, t, taus)[0] >= lr
    return {"lr": lr, "tau": tau_hat, "p": (1 + ge) / (B + 1), "B": B, "n": n, "rho_null": rho}


def holm(p, m=None):
    """Holm-adjusted p-values (None stays None). m = family size (default: the number of p-values given); tests without
    a p-value count in m and are never rejected (conservative)."""
    idx = [i for i, v in enumerate(p) if v is not None]
    order = sorted(idx, key=lambda i: p[i])
    m, adj, run = (m or len(idx)), [None] * len(p), 0.0
    for r, i in enumerate(order):
        run = max(run, min(1.0, (m - r) * p[i]))
        adj[i] = run
    return adj


# ---------- R1.F: forecasts ----------
def rolling_forecast(dates, y, origins, last, horizon=12):
    """Rolling origins: fit lin (OLS on y) and exp (OLS on log10 y) on points before the origin (from the first positive
    point), forecast points in [o, o + horizon months) up to `last`; loss = sum|pred - y| / sum|y|; naive drift from the
    12 months before o. dates: numpy datetime64[M] array (grid points), y: values."""
    dates, y = np.asarray(dates, "datetime64[M]"), np.asarray(y, float)
    pos = np.flatnonzero(y > 0)
    res = {"wins": {"lin": 0.0, "exp": 0.0, "naive": 0.0}, "loss": {"lin": [], "exp": [], "naive": []}, "skipped": []}
    res["skipped_reason"] = {}
    if not len(pos):
        res["skipped"] = [str(o) for o in origins]
        res["skipped_reason"] = {str(o): "no positive value" for o in origins}
        res["mean_loss"] = {k: None for k in res["loss"]}
        return res
    first = dates[pos[0]]
    for o in np.asarray(origins, "datetime64[M]"):
        fit = (dates >= first) & (dates < o)
        hz = (dates >= o) & (dates < o + horizon) & (dates <= np.datetime64(last, "M"))
        # naive drift: mean change per month over the 12 months ending at the last grid point before o
        lp = dates[fit][-1] if fit.any() else o
        ref = fit & (dates >= lp - 12)
        why = ("fewer than 2 fit points" if fit.sum() < 2 else "no horizon point" if not hz.any() else
               "all horizon values 0" if np.abs(y[hz]).sum() == 0 else
               "a value <= 0 in the fit points (log10 fit undefined)" if (y[fit] <= 0).any() else
               "fewer than 2 points in the 12 months before o" if ref.sum() < 2 else None)
        if why:
            res["skipped"].append(str(o))
            res["skipped_reason"][str(o)] = why
            continue
        x = (dates - first).astype(float)
        bl = np.polyfit(x[fit], y[fit], 1)
        be = np.polyfit(x[fit], np.log10(y[fit]), 1)
        yr, xr = y[ref], x[ref]
        drift = (yr[-1] - yr[0]) / (xr[-1] - xr[0])
        pred = {"lin": np.polyval(bl, x[hz]), "exp": 10 ** np.polyval(be, x[hz]),
                "naive": y[fit][-1] + drift * (x[hz] - x[fit][-1])}
        loss = {k: float(np.abs(v - y[hz]).sum() / np.abs(y[hz]).sum()) for k, v in pred.items()}
        best = min(loss.values())
        win = [k for k, v in loss.items() if abs(v - best) <= 1e-12]
        for k in loss:
            res["loss"][k].append(loss[k])
            if k in win:
                res["wins"][k] += 1.0 / len(win)
    res["mean_loss"] = {k: (float(np.mean(v)) if v else None) for k, v in res["loss"].items()}
    return res


# ---------- R1.G: Cox (Efron, one binary covariate), Kaplan-Meier, bootstrap ----------
def _risk_tables(dur, event, x):
    o = np.argsort(dur, kind="stable")
    dur, event, x = dur[o], event[o], x[o]
    n = len(dur)
    ev_t, inv = np.unique(dur[event], return_inverse=True)
    if not len(ev_t):
        return None
    d = np.bincount(inv, minlength=len(ev_t)).astype(float)
    d1 = np.bincount(inv, weights=x[event].astype(float), minlength=len(ev_t))
    first = np.searchsorted(dur, ev_t, "left")             # at risk: dur >= t
    n_at = n - first
    cx = np.r_[np.cumsum(x[::-1])[::-1], 0.0]               # number with x = 1 among positions >= i
    n1 = cx[first]
    return d, d1, n_at - n1, n1


def cox_binary(dur, event, x, iters=50):
    """beta of a Cox model with one binary covariate, Efron ties, Newton-Raphson; None if not estimable."""
    tab = _risk_tables(np.asarray(dur, float), np.asarray(event, bool), np.asarray(x, bool))
    if tab is None:
        return None
    d, d1, n0, n1 = tab
    if n1.max() == 0 or n0.max() == 0 or d1.sum() == 0 or d1.sum() == d.sum():
        return None
    dd = d.astype(np.int64)
    j = np.repeat(np.arange(len(d)), dd)
    l = np.arange(dd.sum()) - np.repeat(np.cumsum(dd) - dd, dd)
    frac = l / d[j]
    b = 0.0
    for _ in range(iters):
        eb = math.exp(b)
        A = n0[j] + n1[j] * eb - frac * ((d[j] - d1[j]) + d1[j] * eb)
        Bv = eb * (n1[j] - frac * d1[j])
        q = Bv / A
        U = d1.sum() - q.sum()
        I = (q - q * q).sum()
        if I <= 0:
            return None
        step = U / I
        b += max(-2.0, min(2.0, step))
        if abs(step) < 1e-10:
            return b if abs(b) < 20 else None  # |beta| >= 20: (quasi-)separation, not estimable
    return None  # no convergence


def km_median(dur, event):
    """Kaplan-Meier median; if not reached, the largest observed duration with reached=False."""
    dur, event = np.asarray(dur, float), np.asarray(event, bool)
    if not len(dur):
        return None, False
    t, inv = np.unique(dur, return_inverse=True)
    dth = np.bincount(inv, weights=event.astype(float), minlength=len(t))
    cnt = np.bincount(inv, minlength=len(t))
    at = len(dur) - np.r_[0, np.cumsum(cnt)[:-1]]
    s = np.cumprod(1 - dth / at)
    k = np.flatnonzero(s <= 0.5)
    return (float(t[k[0]]), True) if len(k) else (float(dur.max()), False)


def _f14_point(dur, event, req):
    b = cox_binary(dur, event, req)
    m1, r1 = km_median(dur[req], event[req])
    m0, r0 = km_median(dur[~req], event[~req])
    diff = None if m1 is None or m0 is None else m0 - m1
    return (None if b is None else math.exp(b)), diff, (m0, r0), (m1, r1)


def f14(dur, event, req, grp, B=999, seed=SEED, min_days=7.0):
    """R1.G F14 on one sample: HR (required vs not), KM medians, median difference (not required - required, days),
    package-level bootstrap percentile intervals; status holds / opposite / no difference."""
    dur, event, req, grp = (np.asarray(dur, float), np.asarray(event, bool), np.asarray(req, bool), np.asarray(grp))
    if len(dur) == 0 or req.all() or (~req).all():
        return {"status": "missing", "n": int(len(dur))}
    hr, diff, (m0, r0), (m1, r1) = _f14_point(dur, event, req)
    o = np.argsort(grp, kind="stable")
    dur, event, req, grp = dur[o], event[o], req[o], grp[o]
    ug, start, cnt = np.unique(grp, return_index=True, return_counts=True)
    rng = np.random.default_rng(seed)
    hrs, dfs, unreached = [], [], 0
    for _ in range(B):
        pick = rng.integers(0, len(ug), len(ug))
        c = cnt[pick]
        idx = np.repeat(start[pick] - np.r_[0, np.cumsum(c)[:-1]], c) + np.arange(c.sum())
        h, d_, (_, b0), (_, b1) = _f14_point(dur[idx], event[idx], req[idx])
        unreached += not (b0 and b1)
        if h is not None:   # each statistic keeps its own valid replicates (a failed Cox fit does not drop the median)
            hrs.append(h)
        if d_ is not None:
            dfs.append(d_)
    # percentile interval over the valid replicates (no validity threshold is in the Amendment; the counts are reported)
    ci = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if len(v) else None
    hci, dci = ci(hrs), ci(dfs)
    if hr is None or hci is None or dci is None:
        st = "missing"
    elif hci[0] > 1 and dci[0] > min_days:
        st = "holds"
    elif hci[1] < 1 and dci[1] < -min_days:
        st = "opposite"
    else:
        st = "no difference"
    return {"status": st, "hr": hr, "hr_ci": hci, "median_not_required": m0, "reached_not_required": r0,
            "median_required": m1, "reached_required": r1, "median_diff": diff, "median_diff_ci": dci,
            "n": int(len(dur)), "packages": int(len(ug)), "B_valid": len(hrs), "B_valid_hr": len(hrs), "B_valid_median_diff": len(dfs),
            # PLAN R1.G sets an unreached median to the largest observed duration and flags it; the flag is carried here
            # (point estimate and bootstrap replicates) so the paper can state when a status rests on such a substitute
            "median_flagged": bool(not (r0 and r1)), "B_median_unreached": int(unreached)}


def spearman_exact(a, b):
    """Spearman rho, exact permutation p (two-sided, all n! permutations), Fisher-z interval with the Bonett-Wright SE,
    leave-one-out range."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    n = len(a)
    from scipy.stats import rankdata
    if n != 7 or not (np.isfinite(a).all() and np.isfinite(b).all()):  # R1.G: n = 7, 5,040 permutations
        return {"undefined": f"{n} paired values (7 finite pairs required)", "n": n}
    ra, rb = rankdata(a), rankdata(b)  # average ranks for ties; rho = Pearson correlation of the ranks
    if ra.std() == 0 or rb.std() == 0:
        return {"undefined": "constant ranks (rho undefined)", "n": n}
    rho = lambda x, y: (float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else None)
    r = rho(ra, rb)
    perms = [rho(ra, np.array(p)) for p in itertools.permutations(rb)]
    p = float(np.mean([abs(x) >= abs(r) - 1e-12 for x in perms]))
    se = math.sqrt((1 + r * r / 2) / (n - 3))
    z = math.atanh(r) if abs(r) < 1 else math.copysign(math.inf, r)  # |rho| = 1: the Fisher limit, interval [rho, rho]
    loo = []
    for i in range(n):
        k = np.arange(n) != i
        loo.append(rho(rankdata(a[k]), rankdata(b[k])))
    return {"rho": float(r), "p_exact": p, "permutations": len(perms),
            "ci_fisher_bw": [math.tanh(z - 1.96 * se), math.tanh(z + 1.96 * se)], "loo_range": ([min(v for v in loo if v is not None), max(v for v in loo if v is not None)]
                          if any(v is not None for v in loo) else None),
            "loo_undefined": sum(v is None for v in loo)}


# ---------- R1.C: screen power ----------
def _stats(hist):
    """hist: dict n_rows -> number of versions. Returns (S = share with rows, Q = mean rows)."""
    v = sum(hist.values())
    return (1 - hist.get(0, 0) / v, sum(k * c for k, c in hist.items()) / v) if v else (None, None)


def _flag(y, S, Q, k):
    oth = [x for x in S if x != y and S[x] is not None]
    if not oth or S[y] is None:
        return False
    return S[y] < k * np.median([S[x] for x in oth]) or Q[y] < k * np.median([Q[x] for x in oth])


def screen_power(hists, ks=(0.95, 0.90, 0.85, 0.80, 0.75), qs=(0.05, 0.10, 0.20), years=range(2017, 2025),
                 ref_years=range(2012, 2017), sims=200, seed=SEED):
    """hists: {year: {n_rows: versions}} for 2012-2024. Returns k choice, false alarms, detection probabilities."""
    S, Q = {}, {}
    for y, h in hists.items():
        S[y], Q[y] = _stats(h)
    fa = {k: [y for y in ref_years if y in S and _flag(y, S, Q, k)] for k in ks}
    ok = [k for k in ks if not fa[k]]
    kk = max(ok) if ok else None
    out = {"k": kk, "false_alarms": {str(k): v for k, v in fa.items()},
           "observed_flags": {str(y): bool(kk is not None and _flag(y, S, Q, kk)) for y in years if y in S},
           "detection": {}, "missing": {}}
    if kk is None:  # every required cell is listed with its reason
        out["missing"] = {f"{y}|{m}|{q}": "no k qualifies: tightened screen not used" for y in years
                          for m in ("row", "version") for q in qs}
        return out
    rng = np.random.default_rng(seed)
    CH = 1 << 22  # versions per binomial call (memory bound); the draw sequence equals one call of size c
    for y in years:
        if y not in hists or not hists[y]:
            out["missing"].update({f"{y}|{m}|{q}": "no dated versions in this year" for m in ("row", "version")
                                   for q in qs})
            continue
        h = hists[y]
        v = sum(h.values())
        for mech in ("row", "version"):
            for q in qs:
                hit = 0
                for _ in range(sims):
                    # only S (versions with rows) and Q (mean rows) enter the screen, so the thinned histogram is
                    # reduced to two sums; the random draws are the same as drawing one row count per version
                    zero, rows = 0, 0
                    for n, c in h.items():
                        if mech == "row":
                            if not n:
                                zero += c
                                continue
                            for s in range(0, c, CH):
                                vals = rng.binomial(n, 1 - q, size=min(CH, c - s))
                                zero += vals.size - np.count_nonzero(vals)
                                rows += int(vals.sum())
                        else:
                            lost = rng.binomial(c, q) if n else 0
                            zero += lost if n else c
                            rows += n * (c - lost)
                    S2, Q2 = dict(S), dict(Q)
                    S2[y], Q2[y] = (1 - zero / v, rows / v)
                    hit += _flag(y, S2, Q2, kk)
                out["detection"][f"{y}|{mech}|{q}"] = hit / sims
    return out


# ---------- R1.H: Kitagawa ----------
def kitagawa(n0, u0, n1, u1):
    """Classes: dicts class -> count (population n, updated u) for years 0 and 1. Returns change = composition + rate."""
    N0, N1 = sum(n0.values()), sum(n1.values())
    if not N0 or not N1:
        return None
    comp = rate = 0.0
    for a in sorted(set(n0) | set(n1)):
        w0, w1 = n0.get(a, 0) / N0, n1.get(a, 0) / N1
        if w0 == 0 and w1 == 0:
            continue
        s0 = u0.get(a, 0) / n0[a] if n0.get(a) else None
        s1 = u1.get(a, 0) / n1[a] if n1.get(a) else None
        s0 = s1 if s0 is None else s0
        s1 = s0 if s1 is None else s1
        comp += (w1 - w0) * (s1 + s0) / 2
        rate += (s1 - s0) * (w1 + w0) / 2
    tot = sum(u1.values()) / N1 - sum(u0.values()) / N0
    return {"change": tot, "composition": comp, "rate": rate, "residual": tot - comp - rate}
