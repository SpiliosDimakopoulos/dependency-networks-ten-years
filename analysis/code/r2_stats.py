"""Statistics of Amendment R2 (PLAN.md, tag plan-R2-2026-12-10). Pure functions on arrays/DataFrames; no data access.

R2.A A5   slope_test   OLS slope per year, sieve bootstrap (AR(p) by Yule-Walker + AIC, stationary start), percentile CI
                       (around-fit) and null-imposed one-sided p-values (1 + #) / (1 + B).
          gate         calibration gate (coverage and size, designs AR(1) rho 0.80..0.99 and AR(2) (0.90, 0.05)).
          holm         Holm step-down on a dict of p-values.
R2.F      f14_pooled   pooled RMST(365) difference, package bootstrap stratified by ecosystem, 99% rule, piecewise Cox
                       (Breslow, weighted), Grambsch-Therneau on log(t + 0.5 day).
          f16          per ecosystem and group 1 - S(60 d), 95% interval, holds / fails / not distinguishable.
          break_test   sup-F mean-shift test on first differences, date search repeated in every bootstrap replicate.
Shared    stationary_start(phi, sigma2, rng)  Gaussian draw of the first p values from the fitted AR(p)'s stationary covariance.

Every place where the Amendment is silent or not computable as written carries a `# R2-AMBIGUOUS:` comment.
"""
import math

import numpy as np
from scipy.signal import lfilter

SEED = 18
GATE_DESIGNS = [((0.80,), "AR1 0.80"), ((0.85,), "AR1 0.85"), ((0.90,), "AR1 0.90"), ((0.95,), "AR1 0.95"),
                ((0.99,), "AR1 0.99"), ((0.90, 0.05), "AR2 0.90 0.05")]


# ---------------------------------------------------------------- AR machinery (shared by every bootstrap)
def _levinson(g, pmax):
    """Levinson-Durbin on autocovariances g[0..pmax] -> (list of phi arrays for p = 0..pmax, list of innovation variances)."""
    phis, vs = [np.zeros(0)], [float(g[0])]
    phi, v = np.zeros(0), float(g[0])
    for k in range(1, pmax + 1):
        if v <= 1e-300:
            break
        kappa = (g[k] - float(np.dot(phi, g[k - 1:0:-1][:k - 1]) if k > 1 else 0.0)) / v
        phi = np.r_[phi - kappa * phi[::-1], kappa]
        v = v * (1.0 - kappa * kappa)
        phis.append(phi.copy())
        vs.append(float(v))
    return phis, vs


def fit_ar_aic(u, pmax):
    """Yule-Walker AR(p) of the mean-zero series u (biased autocovariances, so the fit is stationary), p by AIC
    n ln(sigma2_p) + 2p over 0..pmax. Returns (p, phi, sigma2, innovations, gamma)."""
    # R2-AMBIGUOUS: the Amendment names "AIC" without a formula; the Gaussian form n*ln(sigma2_p) + 2p with the
    # Yule-Walker innovation variance sigma2_p is used.
    u = np.asarray(u, float)
    n = len(u)
    pmax = max(0, min(pmax, n - 2))
    g = np.array([np.dot(u[k:], u[:n - k]) / n for k in range(pmax + 1)])
    if g[0] <= 1e-300:
        return 0, np.zeros(0), 0.0, u - u.mean(), g
    phis, vs = _levinson(g, pmax)
    aic = [n * math.log(max(v, 1e-300)) + 2 * p for p, v in enumerate(vs)]
    p = int(np.argmin(aic))
    phi = phis[p]
    if p == 0:
        innov = u
    else:
        innov = u[p:] - sum(phi[j] * u[p - 1 - j:n - 1 - j] for j in range(p))
    return p, phi, vs[p], innov - innov.mean(), g


def _ar_autocov(phi, sigma2, nlags):
    """Autocovariances gamma_0..gamma_{nlags-1} of the stationary AR(phi) with innovation variance sigma2."""
    p = len(phi)
    A = np.eye(p + 1)
    for k in range(p + 1):
        for j in range(1, p + 1):
            A[k, abs(k - j)] -= phi[j - 1]
    rhs = np.zeros(p + 1)
    rhs[0] = sigma2
    gam = list(np.linalg.solve(A, rhs))
    for k in range(p + 1, nlags):
        gam.append(sum(phi[j - 1] * gam[k - j] for j in range(1, p + 1)))
    return np.array(gam[:nlags])


def stationary_start(phi, sigma2, rng, size=None):
    """The first p values (u_0..u_{p-1}) of the stationary AR(p) with coefficients phi and innovation variance sigma2:
    a Gaussian draw from the stationary covariance (Toeplitz of the autocovariances from the Yule-Walker equations).
    size=None -> array of length p; size=B -> array (B, p). p = 0 -> empty."""
    phi = np.asarray(phi, float)
    p = len(phi)
    shape = (p,) if size is None else (size, p)
    if p == 0:
        return np.zeros(shape)
    gam = _ar_autocov(phi, sigma2, p)
    idx = np.abs(np.subtract.outer(np.arange(p), np.arange(p)))
    cov = gam[idx]
    try:
        L = np.linalg.cholesky(cov)
    except np.linalg.LinAlgError:
        w, V = np.linalg.eigh(cov)
        L = V * np.sqrt(np.clip(w, 0, None))
    z = rng.standard_normal(shape)
    return z @ L.T


def _ar_paths(phi, sigma2, e, rng):
    """AR paths from innovations e (B, n): the first p values are stationary draws, the rest follow the recursion
    u_t = sum phi_j u_{t-j} + e_t. Vectorised across rows (lfilter; the first p innovations are set so that the filter
    reproduces the drawn start values)."""
    phi = np.asarray(phi, float)
    p = len(phi)
    if p == 0:
        return e
    e = e.copy()
    x0 = stationary_start(phi, sigma2, rng, size=e.shape[0])
    for i in range(p):
        acc = x0[:, i].copy()
        for j in range(1, i + 1):
            acc -= phi[j - 1] * x0[:, i - j]
        e[:, i] = acc
    return lfilter([1.0], np.r_[1.0, -phi], e, axis=1)


def _sieve_paths(phi, sigma2, innov, n, B, rng):
    e = innov[rng.integers(0, len(innov), (B, n))]
    return _ar_paths(phi, sigma2, e, rng)


def _gen_ar(phi, n, N, rng, sd=1.0):
    """N stationary Gaussian AR series of length n (innovation sd), stationary start."""
    return _ar_paths(np.asarray(phi, float), sd * sd, sd * rng.standard_normal((N, n)), rng)


# ---------------------------------------------------------------- R2.A A5: slopes
def _slope_core(t, y, B, rng, want_ci=True, want_p=True):
    t, y = np.asarray(t, float), np.asarray(y, float)
    n = len(y)
    tc = t - t.mean()
    stt = float(tc @ tc)
    b = float(tc @ (y - y.mean()) / stt)
    resid = y - y.mean() - b * tc
    p, phi, s2, innov, _ = fit_ar_aic(resid, min(12, n // 4))
    out = {"slope": b, "n": n, "ar_order": p, "phi": phi, "ci95": None, "p_plus": None, "p_minus": None}
    if want_ci:   # (i) around the fitted line: b* = b + slope of the bootstrap residual series
        bs = b + _sieve_paths(phi, s2, innov, n, B, rng) @ tc / stt
        out["ci95"] = (float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)))
    if want_p:    # (ii) null-imposed: fitted line with slope 0, same residual model, its own bootstrap draws
        b0 = _sieve_paths(phi, s2, innov, n, B, rng) @ tc / stt
        out["p_plus"] = (1 + int((b0 >= b).sum())) / (1 + B)
        out["p_minus"] = (1 + int((b0 <= b).sum())) / (1 + B)
    return out


def slope_test(t_years, y, seed, B=1999, null=True):
    """OLS slope per year with sieve bootstrap (PLAN R2.A5). Returns dict(slope, ci95=(lo, hi), p_plus, p_minus, n, ar_order);
    p_plus = (1 + #{b0* >= b}) / (1 + B), p_minus = (1 + #{b0* <= b}) / (1 + B); with null=False the p-values are None."""
    r = _slope_core(t_years, y, B, np.random.default_rng(seed), True, null)
    r.pop("phi")
    return r


def _tgrid(grid, n):
    per_year = {"monthly": 12.0, "quarterly": 4.0}[grid]
    return np.arange(n) / per_year


def _gate_design(args):
    n, grid, m, di, seed_base, n_cov, n_null, B, designs = args
    phi, name = designs[di]
    seed = seed_base + di
    t = _tgrid(grid, n)
    res = {"design": name, "phi": list(phi), "seed": seed}
    # coverage: slope 0.5 per year
    rng = np.random.default_rng([seed, 0])
    Y = 0.5 * t + _gen_ar(phi, n, n_cov, rng)
    cov = 0
    for i in range(n_cov):
        lo, hi = _slope_core(t, Y[i], B, rng, True, False)["ci95"]
        cov += lo <= 0.5 <= hi
    c = cov / n_cov
    mcse = math.sqrt(max(c * (1 - c), 0.0) / n_cov)
    res["coverage"] = {"hat": c, "mcse": mcse, "lower": c - 1.96 * mcse, "need": 0.90, "ok": bool(c - 1.96 * mcse >= 0.90)}
    # size: slope 0
    rng = np.random.default_rng([seed, 1])
    Y = _gen_ar(phi, n, n_null, rng)
    P = np.array([[r["p_plus"], r["p_minus"]] for r in
                  (_slope_core(t, Y[i], B, rng, False, True) for i in range(n_null))])
    res["size"], ok = {}, res["coverage"]["ok"]
    for lab, a in (("0.025", 0.025), ("0.025/m", 0.025 / m)):
        for j, sg in ((0, "plus"), (1, "minus")):
            s = float((P[:, j] <= a + 1e-12).mean())
            mc = math.sqrt(max(s * (1 - s), 0.0) / n_null)
            good = bool(s + 1.96 * mc <= 2 * a)
            res["size"][f"{sg}@{lab}"] = {"hat": s, "mcse": mc, "upper": s + 1.96 * mc, "limit": 2 * a, "nominal": a, "ok": good}
            ok = ok and good
    res["ok"] = bool(ok)
    return res


def gate(n, family, grid, m, seed_base=1801, n_cov=2000, n_null=None, B=1999, n_jobs=1, designs=None):
    """Calibration gate for (family, grid, n) (PLAN R2.A5). grid 'monthly' (t = i/12) or 'quarterly' (t = i/4); m = the
    family's eligible non-flagged cell count. Per design (5 AR(1), 1 AR(2); seeds seed_base + design index): n_cov series
    with slope 0.5/year (coverage of the 95% interval) and n_null series with slope 0 (size of p+ and p- at 0.025 and at
    0.025/m). passed = every design: coverage - 1.96 MCSE >= 0.90 and size_hat + 1.96 MCSE <= 2 x nominal.
    n_null default max(2000, ceil(640 m)). `designs` (tests only) replaces the six fixed designs by a list of phi tuples. n_jobs > 1 runs the designs in parallel processes (same numbers)."""
    if n_null is None:
        n_null = max(2000, math.ceil(640 * m))
    designs = GATE_DESIGNS if designs is None else [(tuple(d), "AR" + str(len(d)) + " " + " ".join(map(str, d))) for d in designs]
    jobs = [(n, grid, m, di, seed_base, n_cov, n_null, B, designs) for di in range(len(designs))]
    if n_jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(n_jobs) as ex:
            ds = list(ex.map(_gate_design, jobs))
    else:
        ds = [_gate_design(j) for j in jobs]
    return {"passed": bool(all(d["ok"] for d in ds)),
            "details": {"family": family, "grid": grid, "n": n, "m": m, "n_cov": n_cov, "n_null": n_null, "B": B,
                        "seed_base": seed_base, "designs": ds}}


def holm(pvals, alpha, m=None):
    """Holm step-down at familywise level alpha on {key: p}. Rejects the smallest p while p_(i) <= alpha / (m - i + 1) (i from
    1), stops at the first failure. Keys with p None / NaN are not in the test set (m counts only real p-values unless m is
    given) and are never rejected. Returns {key: bool}."""
    # R2-AMBIGUOUS: the Amendment says Holm "over the family's inferential cells"; tests without a p-value are outside the set.
    ok = {k: v for k, v in pvals.items() if v is not None and not (isinstance(v, float) and math.isnan(v))}
    out = {k: False for k in pvals}
    mm = len(ok) if m is None else m
    for r, k in enumerate(sorted(ok, key=lambda k: ok[k])):
        if ok[k] <= alpha / (mm - r) + 1e-15:
            out[k] = True
        else:
            break
    return out


# ---------------------------------------------------------------- R2.F: Kaplan-Meier and Cox on weighted, sorted arrays
def _km_steps(t, e, W):
    """Weighted KM of rows sorted by t: (event times, survival after each)."""
    te = t[e]
    if not len(te):
        return np.zeros(0), np.zeros(0)
    tu, inv = np.unique(te, return_inverse=True)
    d = np.bincount(inv, weights=W[e], minlength=len(tu))
    suf = np.cumsum(W[::-1])[::-1]
    at = suf[np.searchsorted(t, tu, "left")]
    return tu, np.cumprod(1.0 - d / at)


def _rmst(tu, S, tau):
    k = tu < tau
    edges = np.r_[0.0, tu[k], tau]
    surv = np.r_[1.0, S[k]]
    return float((surv * np.diff(edges)).sum())


def _surv_at(tu, S, tau):
    k = np.searchsorted(tu, tau, "right")
    return 1.0 if k == 0 else float(S[k - 1])


def km_rmst(dur, event, tau, w=None, min_at_risk=0):
    """Weighted Kaplan-Meier restricted mean up to tau. None if fewer than min_at_risk rows have duration >= tau
    (unweighted count). Event times equal to a censoring time: the event comes first (at risk = duration >= t)."""
    dur, event = np.asarray(dur, float), np.asarray(event, bool)
    w = np.ones(len(dur)) if w is None else np.asarray(w, float)
    if len(dur) == 0 or (min_at_risk > 0 and (dur >= tau).sum() < min_at_risk):
        return None
    o = np.argsort(dur, kind="stable")
    tu, S = _km_steps(dur[o], event[o], w[o])
    return _rmst(tu, S, tau)


def _cox_tables(t, e, x, W):
    te = t[e]
    if not len(te):
        return None
    tu, inv = np.unique(te, return_inverse=True)
    We = W[e]
    D = np.bincount(inv, weights=We, minlength=len(tu))
    D1 = np.bincount(inv, weights=We * x[e], minlength=len(tu))
    s1 = np.cumsum((W * x)[::-1])[::-1]
    s0 = np.cumsum((W * (~x))[::-1])[::-1]
    pos = np.searchsorted(t, tu, "left")
    R1, R0 = s1[pos], s0[pos]
    return tu, inv, D, D1, R0, R1


def _cox_fit(strata, iters=50):
    """Weighted Cox, one binary covariate, Breslow ties, strata summed. strata: list of (t, e, x, W) sorted by t (rows with
    t, e = event flag, x bool, W weight). Returns (beta, tables) or (None, reason)."""
    tabs = [tb for tb in (_cox_tables(*s) for s in strata) if tb is not None]
    if not tabs:
        return None, "no event"
    D = np.concatenate([tb[2] for tb in tabs]); D1 = np.concatenate([tb[3] for tb in tabs])
    R0 = np.concatenate([tb[4] for tb in tabs]); R1 = np.concatenate([tb[5] for tb in tabs])
    both = (R0 > 0) & (R1 > 0)
    if not both.any():
        return None, "risk sets do not overlap"       # no event time with both groups at risk
    if D1.sum() <= 0 or D1.sum() >= D.sum():
        return None, "a group has no event"
    b = 0.0
    for _ in range(iters):
        eb = math.exp(b)
        q = R1 * eb / (R0 + R1 * eb)
        U = D1.sum() - (D * q).sum()
        I = (D * q * (1 - q)).sum()
        if I <= 0:
            return None, "singular"
        step = U / I
        b += max(-2.0, min(2.0, step))
        if abs(step) < 1e-10:
            return (b, tabs) if abs(b) < 20 else (None, "separation")
    return None, "no convergence"


PERIODS = (("0-30", 0.0, 30.0), ("30-180", 30.0, 180.0), ("180-365", 180.0, 365.0))


def _period(s, a, b):
    t, e, x, W, c = s
    keep = (t >= 0) if a == 0 else (t > a)       # R2-AMBIGUOUS: a period is (a, b] (the first [0, 30]): at risk if dur > a, event if dur <= b
    tt = np.minimum(t[keep], b)
    ee = e[keep] & (t[keep] <= b)
    return tt, ee, x[keep], W[keep], c[keep]


def _events_by_group(strata):
    ev = np.array([[(s[4] * (s[1] & s[2])).sum(), (s[4] * (s[1] & ~s[2])).sum()] for s in strata]).sum(axis=0)
    return int(ev[0]), int(ev[1])


def _hr_one(strata):
    """HR (required vs not) of the strata, None when not estimable by the R2.F rules (a group with zero events, no overlap)."""
    if not strata:
        return None
    e1, e0 = _events_by_group(strata)
    if e1 == 0 or e0 == 0:
        return None
    b, _ = _cox_fit([s[:4] for s in strata])
    return None if b is None else math.exp(b)


def _hr_set(strata):
    """Global HR and the piecewise HRs 0-30, 30-180, 180-365 of strata (each (t, e, x, W, c) sorted by t)."""
    out = {"global": _hr_one(strata)}
    for name, a, b in PERIODS:
        out[name] = _hr_one([_period(s, a, b) for s in strata])
    return out


def _wcorr(a, g, w):
    sw = w.sum()
    if sw <= 0:
        return None
    ma, mg = (w * a).sum() / sw, (w * g).sum() / sw
    va, vg = (w * (a - ma) ** 2).sum() / sw, (w * (g - mg) ** 2).sum() / sw
    if va <= 1e-300 or vg <= 1e-300:
        return None
    return float((w * (a - ma) * (g - mg)).sum() / sw / math.sqrt(va * vg))


def _gt_rho(strata):
    """Weighted Grambsch-Therneau: correlation of the Schoenfeld residuals x - E(x | risk set) (scaled residuals differ by a
    positive constant) with log(t + 0.5 day), weights = the events' weights, global Cox fit (Breslow)."""
    # R2-AMBIGUOUS: weighted Pearson correlation over event rows with the observation weights as weights; global fit, strata
    # (ecosystems) share one beta; zero-time events allowed by the +0.5 day.
    b, tabs = _cox_fit([s[:4] for s in strata])
    if b is None:
        return None
    rs, gs, ws = [], [], []
    for s in strata:
        t, e, x, W = s[:4]
        tb = _cox_tables(t, e, x, W)
        if tb is None:
            continue
        tu, inv, D, D1, R0, R1 = tb
        q = R1 * math.exp(b) / (R0 + R1 * math.exp(b))
        rs.append(x[e].astype(float) - q[inv]); gs.append(np.log(t[e] + 0.5)); ws.append(W[e])
    return _wcorr(np.concatenate(rs), np.concatenate(gs), np.concatenate(ws))


class _Eco:
    """One ecosystem's intervals sorted by duration, weights 1 / (intervals of the package in its group), package index."""

    def __init__(self, eco, df, weighted=True):
        self.eco = eco
        d = df.sort_values("duration_days", kind="stable")
        self.dur = d["duration_days"].to_numpy(float)
        self.ev = d["event"].to_numpy().astype(bool)
        self.req = d["required"].to_numpy().astype(bool)
        pk, uniq = _factorize(d["package"].to_numpy())
        self.pk, self.P = pk, len(uniq)
        if weighted:
            key = pk * 2 + self.req
            cnt = np.bincount(key, minlength=2 * self.P)
            self.w = 1.0 / cnt[key]
        else:
            self.w = np.ones(len(pk))

    def draw(self, rng):
        return np.bincount(rng.integers(0, self.P, self.P), minlength=self.P)

    def rows(self, kk=None):
        """(t, e, x, W, c) of the (re)sample; kk = copies per package (None = original)."""
        if kk is None:
            return self.dur, self.ev, self.req, self.w, np.ones(len(self.dur))
        c = kk[self.pk].astype(float)
        m = c > 0
        return self.dur[m], self.ev[m], self.req[m], (self.w * c)[m], c[m]


def _factorize(a):
    uniq, inv = np.unique(a, return_inverse=True)
    return inv, uniq


def _group_stat(rows, grp, tau, min_risk, what):
    """KM statistic of one group of a (re)sample: 'rmst' at tau or 'cum' = 1 - S(tau); None if < min_risk rows at risk at tau."""
    t, e, x, W, c = rows
    m = (x == grp)
    if not m.any() or c[m & (t >= tau)].sum() < min_risk:
        return None
    tu, S = _km_steps(t[m], e[m], W[m])
    return _rmst(tu, S, tau) if what == "rmst" else 1.0 - _surv_at(tu, S, tau)


def _pctl(v, lo, hi):
    return None if len(v) == 0 else (float(np.percentile(v, lo)), float(np.percentile(v, hi)))


def f14_pooled(intervals_df, B=999, seed=SEED, tau=365.0, min_at_risk=10, exclude=()):
    """F14 (PLAN R2.F). intervals_df columns: eco, package, start, duration_days, event (0/1), required (bool); one row per
    release interval that starts inside the window (open intervals censored at the window end, event = 0). `exclude`
    removes ecosystems (flagged ones). Pooled estimand: RMST_not_required - RMST_required at 365 days, weighted KM (each
    package weight 1 / its intervals in the group), ecosystem curves combined with weights proportional to the ecosystem's
    number of packages; ecosystems whose group curve is not estimable (< 10 intervals at risk at 365) are left out of the
    pool in the point estimate. Package bootstrap stratified by ecosystem (B replicates, seed). Returns dict with
    rmst_diff, ci95, ci99, status (holds / fails / not distinguishable / not estimable), pooled ecosystems, hr (global
    and per period, ecosystem-stratified Cox) with intervals, ph (Grambsch-Therneau rho, ci95, rejected), per_eco
    (exploratory decomposition), dropped replicates."""
    df = intervals_df[~intervals_df["eco"].isin(list(exclude))]
    ecos = sorted(df["eco"].unique())
    E = [_Eco(e, df[df["eco"] == e]) for e in ecos]
    rows0 = [x.rows() for x in E]

    def point(rows_list):
        """rmst per eco and group (None if not estimable)."""
        return [(_group_stat(r, False, tau, min_at_risk, "rmst"), _group_stat(r, True, tau, min_at_risk, "rmst"))
                for r in rows_list]

    r0 = point(rows0)
    pool = [i for i, (a, b) in enumerate(r0) if a is not None and b is not None]
    npk = np.array([x.P for x in E], float)

    def pooled(rs, idx):
        w = npk[idx] / npk[idx].sum()
        return float(sum(w[k] * (rs[i][0] - rs[i][1]) for k, i in enumerate(idx)))

    res = {"tau": tau, "ecosystems": ecos, "pool": [ecos[i] for i in pool],
           "left_out": [ecos[i] for i in range(len(E)) if i not in pool], "B": B, "seed": seed,
           "n_intervals": int(len(df)), "n_packages": int(sum(x.P for x in E))}
    hr_pt = _hr_set(rows0)
    ph_pt = _gt_rho(rows0)
    per_pt = {x.eco: {"rmst_not_required": r0[i][0], "rmst_required": r0[i][1],
                      "diff": None if r0[i][0] is None or r0[i][1] is None else r0[i][0] - r0[i][1],
                      "hr": _hr_set([rows0[i]]), "n_packages": x.P} for i, x in enumerate(E)}
    if not pool:
        res.update(status="not estimable", reason="no ecosystem with >= 10 intervals at risk at 365 days in both groups",
                   rmst_diff=None, ci95=None, ci99=None, hr=hr_pt, ph={"rho": ph_pt}, per_eco=per_pt, dropped=0)
        return res
    diff = pooled(r0, pool)
    rng = np.random.default_rng(seed)
    dif, dropped = [], 0
    hrs = {k: [] for k in hr_pt}
    rho = []
    pe_d = {x.eco: [] for x in E}
    pe_h = {x.eco: {k: [] for k in hr_pt} for x in E}
    for _ in range(B):
        rows = [x.rows(x.draw(rng)) for x in E]
        rs = point(rows)
        if all(rs[i][0] is not None and rs[i][1] is not None for i in pool):
            dif.append(pooled(rs, pool))
        else:   # R2-AMBIGUOUS: the pool is fixed by the point estimate; a replicate where a pooled member is not estimable is dropped
            dropped += 1
        h = _hr_set(rows)
        for k, v in h.items():
            if v is not None:
                hrs[k].append(v)
        v = _gt_rho(rows)
        if v is not None:
            rho.append(v)
        for i, x in enumerate(E):
            if rs[i][0] is not None and rs[i][1] is not None:
                pe_d[x.eco].append(rs[i][0] - rs[i][1])
            for k, v in _hr_set([rows[i]]).items():
                if v is not None:
                    pe_h[x.eco][k].append(v)
    res["dropped"] = dropped
    res["B_valid"] = len(dif)
    res["rmst_diff"] = diff
    res["ci95"] = _pctl(dif, 2.5, 97.5)
    res["ci99"] = _pctl(dif, 0.5, 99.5)
    if dropped > 0.05 * B or res["ci99"] is None:
        res["status"] = "not estimable"
        res["reason"] = f"{dropped} of {B} replicates dropped (> 5%)"
    else:
        lo, hi = res["ci99"]
        res["status"] = "holds" if lo > 0 else "fails" if hi < 0 else "not distinguishable"
    res["hr"] = {k: {"hr": hr_pt[k], "ci95": _pctl(hrs[k], 2.5, 97.5), "B_valid": len(hrs[k])} for k in hr_pt}
    rci = _pctl(rho, 2.5, 97.5)
    res["ph"] = {"rho": ph_pt, "ci95": rci, "B_valid": len(rho),
                 "rejected": None if rci is None else bool(rci[0] > 0 or rci[1] < 0)}
    for x in E:
        p_ = per_pt[x.eco]
        p_["diff_ci95"] = _pctl(pe_d[x.eco], 2.5, 97.5)
        p_["hr"] = {k: {"hr": v, "ci95": _pctl(pe_h[x.eco][k], 2.5, 97.5)} for k, v in p_["hr"].items()}
    res["per_eco"] = per_pt
    return res


def _grp_status(lo, hi, thr):
    return "holds" if lo > thr else "fails" if hi < thr else "not distinguishable"


def f16(intervals_df, B=999, seed=SEED, tau=60.0, min_at_risk=10, exclude=()):
    """F16 (PLAN R2.F): per ecosystem and group (required / not required) 1 - S(60 d) from a release-level Kaplan-Meier
    (weight 1 per interval), 95% percentile interval of the package bootstrap (stratified by ecosystem). Group status: holds
    if the interval lies above 0.5, fails if below, else not distinguishable; a group with < 10 intervals at risk at 60 days
    is not estimable. Cell status: missing if a group is not estimable, holds if both hold, fails if either fails, else not
    distinguishable. The package-weighted value is reported as an extension (never counted). Returns {eco: {...}}."""
    df = intervals_df[~intervals_df["eco"].isin(list(exclude))]
    ecos = sorted(df["eco"].unique())
    E = [_Eco(e, df[df["eco"] == e], weighted=False) for e in ecos]
    Ew = [_Eco(e, df[df["eco"] == e], weighted=True) for e in ecos]
    rng = np.random.default_rng(seed)
    pt = {x.eco: {g: _group_stat(x.rows(), g, tau, min_at_risk, "cum") for g in (False, True)} for x in E}
    ext = {x.eco: {g: _group_stat(x.rows(), g, tau, min_at_risk, "cum") for g in (False, True)} for x in Ew}
    boot = {x.eco: {g: [] for g in (False, True)} for x in E}
    for _ in range(B):
        for x, xw in zip(E, Ew):
            kk = x.draw(rng)
            r = x.rows(kk)
            for g in (False, True):
                v = _group_stat(r, g, tau, min_at_risk, "cum")
                # R2-AMBIGUOUS: a replicate in which the group has < 10 intervals at risk at 60 days is not estimable and is dropped
                if v is not None:
                    boot[x.eco][g].append(v)
    out = {}
    for x in E:
        cell = {"B": B, "seed": seed, "n_packages": x.P, "n_intervals": int(len(x.dur))}
        sts = []
        for g, nm in ((False, "not_required"), (True, "required")):
            v = pt[x.eco][g]
            if v is None:
                cell[nm] = {"p60": None, "ci95": None, "status": "not estimable", "B_valid": len(boot[x.eco][g]),
                            "package_weighted": ext[x.eco][g]}
                sts.append("not estimable")
                continue
            ci = _pctl(boot[x.eco][g], 2.5, 97.5)
            st = "not distinguishable" if ci is None else _grp_status(ci[0], ci[1], 0.5)
            cell[nm] = {"p60": v, "ci95": ci, "status": st, "B_valid": len(boot[x.eco][g]), "package_weighted": ext[x.eco][g]}
            sts.append(st)
        cell["status"] = ("missing" if "not estimable" in sts else "holds" if all(s == "holds" for s in sts)
                          else "fails" if "fails" in sts else "not distinguishable")
        out[x.eco] = cell
    return out


# ---------------------------------------------------------------- R2.F: break test on first differences
def _sup_f(Z, kmin):
    """sup over admissible break dates of the mean-shift F of each row of Z (B, n); undefined candidates (SSR1 ~ 0) are
    ignored; rows with no defined candidate give 0. Returns (F, argmax index k)."""
    B, n = Z.shape
    cs = np.cumsum(Z, axis=1)
    S, SS = cs[:, -1:], (Z * Z).sum(axis=1, keepdims=True)
    ks = np.arange(kmin, n - kmin + 1)
    s1 = cs[:, ks - 1]
    s2 = S - s1
    ssr1 = SS - s1 * s1 / ks - s2 * s2 / (n - ks)
    ssr0 = SS - S * S / n
    ok = ssr1 > 1e-10 * np.maximum(ssr0, 1e-300)
    F = np.where(ok, (ssr0 - ssr1) / np.where(ok, ssr1, 1.0) * (n - 2), -np.inf)
    j = F.argmax(axis=1)
    best = F[np.arange(B), j]
    return np.where(np.isfinite(best), np.maximum(best, 0.0), 0.0), ks[j], ok


def break_test(y_diff, seed, B=9999, undefined_log=False, chunk=2000):
    """Sup-F test of a mean shift in first differences (PLAN R2.F). Admissible dates: both segments >= max(8, ceil(0.15 n))
    observations. Not testable (decided before any statistic): `undefined_log` (the caller says ln y meets a zero after
    the first non-zero month), n < 16 differences, constant differences. Null: constant mean with AR(p) errors, p by AIC over
    0..min(12, floor(n/10)); p = (1 + #{F* >= F}) / (1 + B) from a sieve bootstrap (stationary start) in which the date
    search is repeated in every replicate; an undefined replicate statistic counts as F* = 0.
    Returns dict(F, p, testable, reason, tau_index, ar_order, B)."""
    z = np.asarray(y_diff, float)
    n = len(z)
    nt = lambda why: {"F": None, "p": None, "testable": False, "reason": why, "tau_index": None, "ar_order": None, "B": B}
    if undefined_log:
        return nt("ln y meets a zero after its first non-zero month")
    if n < 16 or not np.isfinite(z).all():
        return nt(f"{n} differences (< 16) or non-finite values")
    if np.ptp(z) == 0:
        return nt("differences are constant (F undefined)")
    kmin = max(8, math.ceil(0.15 * n))
    F, k, ok = _sup_f(z[None, :], kmin)
    # R2-AMBIGUOUS: an observed series that a step function fits exactly (SSR1 = 0 at some date) has F = +inf; it can never be
    # matched by a replicate, so p = 1 / (1 + B).
    F = float("inf") if (~ok).any() else float(F[0])
    mu = z.mean()
    p, phi, s2, innov, _ = fit_ar_aic(z - mu, min(12, n // 10))
    rng = np.random.default_rng(seed)
    ge, done = 0, 0
    while done < B:
        b = min(chunk, B - done)
        Zs = mu + _sieve_paths(phi, s2, innov, n, b, rng)
        Fs = _sup_f(Zs, kmin)[0]
        ge += int((Fs >= F).sum())
        done += b
    return {"F": F, "p": (1 + ge) / (1 + B), "testable": True, "reason": None, "tau_index": int(k[0]), "ar_order": p, "B": B}
