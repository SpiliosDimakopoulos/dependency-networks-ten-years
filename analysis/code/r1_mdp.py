"""Amendment R1.A: the uniform mass-dependency-package (MDP) rule (PLAN.md, tag plan-R1-2026-12-10).

usage: python r1_mdp.py <eco>                       -> out/r1/mdp_<eco>.csv (package, family), mdp_<eco>_detail.csv, .json
       python r1_mdp.py npm --validate s0           -> out/r1/mdp_valid_s0_npm.json (S0, loaded without the prefix filter)
       python r1_mdp.py npm --validate s2           -> out/r1/mdp_valid_s2_npm.json (S2 releases <= 2016-03-30)
Data are loaded with the frozen loader (p18lib.Source.load), so releases, rows and kinds are those of every other result.
"""
import json, os, re, sys
import numpy as np
import pandas as pd
import p18lib as L

D = os.environ.get("P18_DATA", "/data")
OUT = os.environ.get("P18_OUT", "out")
CUT = "2025-06-30 23:59:59"
LOOK = "2025-07-30 23:59:59"  # load cut: CUT + 30 days, so d(p) sees the whole window of a late-June arrival
VALID_CUT = "2016-03-30 23:59:59"
PREFIXES = L.NPM_FILTER
WINDOW_DAYS, GROUP_MIN, SINGLETON_D, MIN_D, REF_MIN, PCT = 30, 20, 1000, 10, 1000, 99.9


def family_key(name):
    """npm scope if scoped; else lower-cased first token (split at the first -, _ or .), digits removed; < 3 chars -> name."""
    n = name.lower()
    if n.startswith("@") and "/" in n:
        return n.split("/", 1)[0]
    tok = re.sub(r"[0-9]", "", re.split(r"[-_.]", n, maxsplit=1)[0])
    return tok if len(tok) >= 3 else name  # fallback: the full name as published


def thresholds(f_month, d):
    """T(e, m) per first-release month m (int month numbers): 99.9th percentile of d over packages first released in the
    12 months before m, else over all packages first released before m, else undefined (NaN)."""
    order = np.argsort(f_month, kind="stable")
    fm, dd = f_month[order], d[order]
    T = {}
    for m in np.unique(f_month):
        a, b = np.searchsorted(fm, m - 12, "left"), np.searchsorted(fm, m, "left")
        ref = dd[a:b] if b - a >= REF_MIN else (dd[:b] if b >= REF_MIN else None)
        T[int(m)] = float(np.percentile(ref, PCT, method="linear")) if ref is not None else float("nan")
    return T


def rule(c, pop_cut=None):
    """Applies the rule to the loaded tables rel/dep/pk; returns a DataFrame with one row per package.
    pop_cut: population = packages with f(p) <= pop_cut, outside in-degree from releases dated <= pop_cut; releases after it
    (loaded up to pop_cut + 30 days) serve only d(p). None: no cut beyond the load."""
    pc = f"TIMESTAMP '{pop_cut}'" if pop_cut else None
    c.execute("CREATE OR REPLACE TEMP TABLE fr AS SELECT pid, min(t) f FROM rel GROUP BY pid"
              + (f" HAVING min(t) <= {pc}" if pc else ""))
    df = c.execute(f"""SELECT fr.pid, pk.package, epoch(fr.f) fs, year(fr.f) * 12 + month(fr.f) - 1 fm,
          coalesce(x.d, 0) d FROM fr JOIN pk USING (pid) LEFT JOIN (
            SELECT r.pid, max(n.nd) d FROM (SELECT rid, count(DISTINCT dst) FILTER (WHERE dst <> pid) nd FROM dep GROUP BY rid) n
            JOIN rel r USING (rid) JOIN fr USING (pid) WHERE r.t <= fr.f + INTERVAL {WINDOW_DAYS} DAY GROUP BY r.pid) x
          USING (pid) ORDER BY fr.pid""").df()
    fm, d = df["fm"].to_numpy(np.int64), df["d"].to_numpy(np.int64)
    T = thresholds(fm, d)
    df["T"] = [T[m] for m in fm]
    df["candidate"] = ~np.isnan(df["T"].to_numpy()) & (d > df["T"].to_numpy()) & (d >= MIN_D)
    c.register("cand", df.loc[df["candidate"], ["pid"]])
    ind = c.execute("""SELECT dep.dst pid, count(DISTINCT dep.pid) FILTER (WHERE dep.pid <> dep.dst) indeg,
          count(DISTINCT dep.pid) FILTER (WHERE dep.pid <> dep.dst AND dep.pid NOT IN (SELECT pid FROM cand)) out_indeg
          FROM dep""" + (f" WHERE dep.rid IN (SELECT rid FROM rel WHERE t <= {pc})" if pc else "")
                    + " GROUP BY dep.dst").df()
    c.unregister("cand")
    df = df.merge(ind, on="pid", how="left").fillna({"indeg": 0, "out_indeg": 0})
    df["indeg_from_candidates"] = df["indeg"] - df["out_indeg"]
    two = df["candidate"].to_numpy() & (df["out_indeg"].to_numpy() == 0)
    fs = df["fs"].to_numpy(float)
    ts = np.sort(fs[two])
    w = WINDOW_DAYS + 1  # |f(q) - f(p)| <= 31 days
    near = np.searchsorted(ts, fs + w * 86400, "right") - np.searchsorted(ts, fs - w * 86400, "left") - 1
    df["group"] = two & (near >= GROUP_MIN - 1)
    df["singleton"] = two & (d >= SINGLETON_D)
    df["mdp"] = df["group"] | df["singleton"]
    df["family"] = [family_key(n) for n in df["package"]]
    return df


def main():
    eco = sys.argv[1]
    val = sys.argv[sys.argv.index("--validate") + 1] if "--validate" in sys.argv else None
    os.makedirs(f"{OUT}/r1", exist_ok=True)
    if val is None:
        src, cut, flt = "s2", LOOK, True
    else:
        src, cut, flt = val, (None if val == "s0" else VALID_CUT), False
    kinds = json.load(open("kinds_s2.json")) if src == "s2" else None
    s = L.Source(src, f"{D}/pq", kinds=kinds, cutoff=cut, npm_filter=flt)
    c = s.load(eco)
    df = rule(c, CUT if val is None else None)
    m = df[df["mdp"]]
    stats = {"eco": eco, "source": src, "cutoff": CUT if val is None else cut, "load_cutoff": cut, "npm_prefix_filter": flt, "packages": int(len(df)),
             "candidates": int(df["candidate"].sum()), "mdp": int(len(m)), "by_group": int(df["group"].sum()),
             "by_singleton": int(df["singleton"].sum()), "families": int(m["family"].nunique()),
             "months_without_threshold": int(df.loc[np.isnan(df["T"]), "fm"].nunique())}
    if val is None:
        m[["package", "family"]].to_csv(f"{OUT}/r1/mdp_{eco}.csv", index=False)
        cols = ["package", "family", "d", "T", "fs", "indeg", "indeg_from_candidates", "group", "singleton"]
        m[cols].assign(first_release=pd.to_datetime(m["fs"], unit="s")).drop(columns="fs").to_csv(
            f"{OUT}/r1/mdp_{eco}_detail.csv", index=False)
        fam = m.groupby("family").agg(packages=("package", "size"), first=("fs", "min"), last=("fs", "max"))
        stats["family_sizes"] = {k: int(v) for k, v in fam["packages"].sort_values(ascending=False).items()}
        json.dump(stats, open(f"{OUT}/r1/mdp_{eco}.json", "w"), indent=1)
    else:
        rec = {}
        for p in PREFIXES:
            k = df["package"].str.startswith(p)
            n = int(k.sum())
            share = float(df.loc[k, "mdp"].mean()) if n else None
            rec[p] = {"packages": n, "flagged": int(df.loc[k, "mdp"].sum()), "share": share,
                      "recovered": bool(n and share >= 0.90)}
        anyp = df["package"].str.startswith(PREFIXES)
        stats["prefixes"] = rec
        stats["all_recovered"] = all(r["recovered"] for r in rec.values())
        stats["flagged_outside_prefixes"] = int((df["mdp"] & ~anyp).sum())
        stats["flagged_outside_examples"] = df.loc[df["mdp"] & ~anyp, "package"].head(50).tolist()
        json.dump(stats, open(f"{OUT}/r1/mdp_valid_{val}_{eco}.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k not in ("family_sizes", "flagged_outside_examples")}), flush=True)


if __name__ == "__main__":
    main()
