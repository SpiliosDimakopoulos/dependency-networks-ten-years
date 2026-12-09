"""Derive the original's reported summaries from one analyze.py output (same shape as orig_targets.json, one ecosystem).

summarize(out, months=("2012-01", "2017-01")) -> dict with the keys of orig_targets.json for that ecosystem.
"""
import numpy as np
import pandas as pd
import p18lib as L

FORMS = ("lin-lin", "lin-log", "log-lin", "log-log")


def series(out, key, m0, m1, skip_empty=True):
    ms = out["months"]
    idx, val = [], []
    for k in sorted(ms):
        if not (m0 <= k <= m1):
            continue
        v = ms[k].get(key)
        if skip_empty and ms[k]["vcount"] == 0:
            v = None
        idx.append(pd.Timestamp(k + "-01"))
        val.append(np.nan if v is None else float(v))
    return pd.Series(val, index=pd.DatetimeIndex(idx))


def r2(s):
    df = s.dropna().to_frame("v")
    if len(df) < 3:
        return None
    raw = L.evolution_linlog_regressions(df, return_raw=True)
    return {f: float(raw.loc[f, "v"].rsquared) for f in FORMS}, float(raw.loc["lin-lin", "v"].params.iloc[0])


def mml(s):
    return {"min": float(s.min()), "max": float(s.max()), "last": float(s.dropna().iloc[-1])}


def summarize(out, m0="2012-01", m1="2017-01"):
    g, a = {}, {}
    S = lambda k: series(out, k, m0, m1)
    g["ecount_r2"] = r2(S("ecount"))[0]
    last = out["months"][m1]
    g["describe"] = last.get("describe")
    for k in ("tr_ratio", "tr_out_median", "gini_in", "connected", "required", "dependent", "toplevel", "impact5"):
        g[k] = mml(S(k))
    g["lorenz80_in_last"] = last.get("lorenz80_in")
    g["gini_in_r2"] = r2(S("gini_in"))[0]
    g["toplevel_r2"] = r2(S("toplevel"))[0]
    g["toplevel_depth_share"] = last.get("toplevel_depth_share")
    g["impact5_r2"], g["impact5_slope"] = r2(S("impact5"))
    g["x_index_in_r2"], g["x_index_in_slope"] = r2(S("x_index_in"))
    act = out.get("activity")
    if act:
        a["table"] = {"packages": act["packages"], "releases": act["releases"], "dependencies": act["dependencies"],
                      "from_date": act["from_date"], "to_date": act["to_date"],
                      "sn_dependencies": act.get("sn_dependencies")}
        a["cum_packages_r2"] = {f: act["cum_packages_r2"][f]["r2"] for f in FORMS}
        a["monthly_updates_r2"] = {f: act["monthly_updates_r2"][f]["r2"] for f in FORMS}
        sv = act.get("survival")
        a["logrank_significant"] = bool(sv and sv["logrank_p"] < 0.01)
        a["updates_per_package_share"] = act["updates_per_package_share"]
        y = act["years"].get("2016")
        if y:
            a["updates_by_age_share_2016"] = y["updates_by_age_share"]
            a["share_updated_2016"] = {"updated": y["packages_updated"], "existing": y["packages_existing"],
                                       "share": y["share_updated"]}
            a["lorenz80_updated_2016"] = y["lorenz80_updated"]
        ch = pd.Series({k: v for k, v in act["changeability"].items() if "2012-01" <= k <= "2017-01"}, dtype=float)
        a["changeability"] = {"min": float(ch.min()), "max": float(ch.max())}
    return {"graphs": g, "activity": a}


def flat(d, p=""):
    """Flatten nested dicts to {'a.b.c': value}."""
    o = {}
    for k, v in (d or {}).items():
        kk = f"{p}.{k}" if p else str(k)
        if isinstance(v, dict):
            o.update(flat(v, kk))
        else:
            o[kk] = v
    return o
