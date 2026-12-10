"""Amendment R1.C extras on the extracted sources (PLAN.md, tag plan-R1-2026-12-10). One part per call, one file per part.

usage: python r1_extra.py coverage       -> out/r1/cutoff.json      late-2025 monthly coverage and the R1 cutoff c_e
       python r1_extra.py screen         -> out/r1/screen.json      yearly coverage screen with simulated power
       python r1_extra.py survivorship   -> out/r1/survivorship.json S1 records missing from S2
       python r1_extra.py nuget_dates    -> out/r1/nuget_dates.json NuGet date classes and the assessability gate
Releases are filtered as in the frozen loader (p18lib.Source: dates >= 1980, pandas NA names and versions dropped, npm
prefix filter); a dependency row is a row of the runtime kinds (kinds_s2.json for S2, the Libraries.io kinds for S1) as
returned by p18lib's _dep_sql, before the target-name filter. All counting is done in DuckDB.
"""
import json, os, sys
import numpy as np
import p18lib as L
import r1_stats

D = os.environ.get("P18_DATA", "/data")
PQ = f"{D}/pq"
OUT = os.environ.get("P18_OUT", "out")
ECOS = [e for e in L.ECOSYSTEMS if not os.environ.get("P18_ECOS") or e in os.environ["P18_ECOS"].split(",")]
KINDS = json.load(open("kinds_s2.json"))
S1_DAY = "2020-01-12 23:59:59"


def _filters(eco, col_p="package", col_v="version", col_t="t"):
    """WHERE clause of p18lib.Source.load (preprocessing items 1-2) on a release query."""
    w = (f"{col_p} IS NOT NULL AND {col_v} IS NOT NULL AND {col_t} IS NOT NULL AND {col_t} >= TIMESTAMP '1980-01-01' "
         f"AND {col_p} NOT IN {L.NA_SQL} AND {col_v} NOT IN {L.NA_SQL}")
    if eco == "npm":
        w += " AND NOT (" + " OR ".join(f"starts_with({col_p}, '{p}')" for p in L.NPM_FILTER) + ")"
    return w


def source(name):
    return L.Source(name, PQ, kinds=KINDS if name == "s2" else None)


def s2_version_rows(c, eco):
    """Temp table v2(vid, t, n): every dated S2 version after the loader filters, with its runtime row count."""
    s = source("s2")
    k = ", ".join(f"'{x}'" for x in KINDS[eco])
    c.execute(f"""CREATE OR REPLACE TEMP TABLE v2 AS SELECT r.vid, r.t, coalesce(n.n, 0)::BIGINT n
        FROM ({s._rel_sql(eco)}) r LEFT JOIN (SELECT version_id, count(*) n FROM '{PQ}/s2_deps.parquet'
          WHERE kind IN ({k}) GROUP BY version_id) n ON n.version_id = r.vid
        WHERE {_filters(eco)}""")
    return s


def coverage():
    """R1.C late-2025 monthly coverage; c_e per ecosystem."""
    s = source("s2")
    c = s.con
    R = {"cutoff": {}, "coverage": {}, "reference": {}, "passes": {}, "rule": "R1.C late-2025 monthly coverage"}
    months = [f"{y}-{m:02d}" for y in (2024, 2025) for m in range(1, 13)]
    for e in ECOS:
        s2_version_rows(c, e)
        got = dict((r[0], (int(r[1]), int(r[2]))) for r in c.execute("""SELECT strftime(t, '%Y-%m') m, count(*),
            sum((n >= 1)::INT) FROM v2 WHERE t >= TIMESTAMP '2024-01-01' AND t < TIMESTAMP '2026-01-01' GROUP BY 1""").fetchall())
        cov = {m: [got.get(m, (0, 0))[0], got.get(m, (0, 0))[1],
                   (got[m][1] / got[m][0]) if got.get(m, (0, 0))[0] else None] for m in months}
        ref_sh = [cov[m][2] for m in months if m.startswith("2024") and cov[m][0]]
        ref = float(np.median(ref_sh)) if ref_sh else None
        ps = {m: bool(ref is not None and cov[m][0] >= 1 and cov[m][2] >= 0.9 * ref) for m in months if m.startswith("2025")
              and m <= "2025-06"}
        last = None
        for m in sorted(ps):
            if not ps[m]:
                break
            last = m
        if last is None:
            ce = "2024-12-31 23:59:59"
        else:
            y, mm = int(last[:4]), int(last[5:])
            nxt = np.datetime64(f"{y}-{mm:02d}") + 1
            ce = str((nxt.astype("datetime64[D]") - 1)) + " 23:59:59"
        R["cutoff"][e], R["coverage"][e], R["reference"][e], R["passes"][e] = ce, cov, ref, ps
        print("coverage", e, ce, ref, flush=True)
    return R


def frozen_screen(c):
    """The frozen screen, exactly as audit.py computes it ("unassessable" years); audit.json is copied if present."""
    TS = L.TS
    c.execute(f"CREATE OR REPLACE TEMP TABLE s2dv AS SELECT DISTINCT version_id FROM '{PQ}/s2_deps.parquet'")
    rows = c.execute(f"""SELECT v.eco, year(coalesce({TS.format(c='v.published_at')}, {TS.format(c='v.created_at')})) y,
        count(*) n, sum(({TS.format(c='v.published_at')} IS NOT NULL)::INT) dated, sum((s2dv.version_id IS NOT NULL)::INT) wd
        FROM '{PQ}/s2_versions.parquet' v LEFT JOIN s2dv ON s2dv.version_id = v.id GROUP BY ALL ORDER BY ALL""").fetchall()
    yrs = [dict(zip(["eco", "year", "n", "dated", "with_deps"], r)) for r in rows if r[1] is not None and 2012 <= r[1] <= 2025]
    res = {}
    for e in ECOS:
        ys = [x for x in yrs if x["eco"] == e]
        base = sorted(x["with_deps"] / x["n"] for x in ys if x["year"] <= 2016 and x["n"])
        med = base[len(base) // 2] if base else 0
        res[e] = [x["year"] for x in ys if x["n"] and (x["with_deps"] / x["n"] < med / 2 or x["dated"] / x["n"] < 0.9)]
    stored = None
    if os.path.exists("audit.json"):
        stored = json.load(open("audit.json")).get("unassessable")
    return {"unassessable": res, "audit_json_unassessable": stored}


def screen():
    """R1.C coverage screen: yearly histograms of runtime rows per dated S2 version, tightened screen with simulated power."""
    s = source("s2")
    c = s.con
    R = {"frozen": frozen_screen(c), "hists": {}, "tightened": {}, "smallest_q_detected": {}}
    for e in ECOS:
        s2_version_rows(c, e)
        h = {}
        for y, n, k in c.execute("""SELECT year(t) y, n, count(*) FROM v2 WHERE year(t) BETWEEN 2012 AND 2024
                GROUP BY ALL ORDER BY ALL""").fetchall():
            h.setdefault(int(y), {})[int(n)] = int(k)
        R["hists"][e] = {str(y): {str(n): k for n, k in v.items()} for y, v in h.items()}
        sp = r1_stats.screen_power(h)
        R["tightened"][e] = sp
        sm = {}
        for mech in ("row", "version"):
            per_year = {}
            for y in range(2017, 2025):
                qs = [q for q in (0.05, 0.10, 0.20) if sp["detection"].get(f"{y}|{mech}|{q}", 0) >= 0.80]
                per_year[str(y)] = min(qs) if qs else None
            allq = [q for q in (0.05, 0.10, 0.20) if all(sp["detection"].get(f"{y}|{mech}|{q}", 0) >= 0.80
                                                         for y in range(2017, 2025) if str(y) in R["hists"][e])]
            have = any(str(y) in R["hists"][e] for y in range(2017, 2025))
            sm[mech] = {"every_year": min(allq) if allq and have and sp["k"] is not None else None, "by_year": per_year}
        R["smallest_q_detected"][e] = sm
        print("screen", e, "k", sp["k"], sm["version"]["every_year"], flush=True)
    return R


def survivorship():
    """R1.C survivorship of S1 records in S2 (NuGet ids lower-cased on both sides)."""
    s1, s2 = source("s1"), source("s2")
    c = s1.con
    R = {}
    for e in ECOS:
        lp = (lambda x: f"lower({x})") if e == "nuget" else (lambda x: x)
        # every release occurrence kept (as the frozen loader keeps a (package, version) listed k times)
        c.execute(f"""CREATE OR REPLACE TEMP TABLE r1s AS SELECT {lp('package')} AS "package", version, t
            FROM ({s1._rel_sql(e)}) r WHERE {_filters(e)}""")
        c.execute(f"""CREATE OR REPLACE TEMP TABLE p2s AS SELECT DISTINCT {lp('name')} AS "package" FROM '{PQ}/s2_packages.parquet'
            WHERE eco = '{e}'""")
        c.execute(f"""CREATE OR REPLACE TEMP TABLE v2s AS SELECT DISTINCT {lp('p.name')} AS "package", v.number AS "version"
            FROM '{PQ}/s2_versions.parquet' v JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id WHERE v.eco = '{e}'""")
        n, gone = c.execute(f"""SELECT count(*), sum((p2s.package IS NULL)::INT) FROM (SELECT DISTINCT package FROM r1s
            WHERE t <= TIMESTAMP '{S1_DAY}') a LEFT JOIN p2s USING (package)""").fetchone()
        nr, goner = c.execute("""SELECT count(*), sum((v2s.version IS NULL)::INT) FROM (SELECT DISTINCT package, version FROM r1s
            WHERE t >= TIMESTAMP '2017-01-01' AND t < TIMESTAMP '2020-01-01') a LEFT JOIN v2s USING (package, version)""").fetchone()
        # rows of the S1 snapshot at 2020-01 (first instant): each package's latest release with t <= 2020-01-01 00:00:00
        c.execute(f"""CREATE OR REPLACE TEMP TABLE snap AS SELECT package, arg_max(version, (t, version)) AS "version" FROM r1s
            WHERE t <= TIMESTAMP '2020-01-01 00:00:00' GROUP BY package""")
        d1 = s1._dep_sql(e)
        assert d1.startswith("SELECT package, version, dependency FROM"), d1
        d1 = d1.replace("SELECT package, version, dependency", f"SELECT {lp('package')} AS \"package\", version, "
                                     f"{lp('dependency')} AS dependency")
        # S1 rows with their multiplicity (the S2 side is a set: existence of the triple)
        c.execute(f"""CREATE OR REPLACE TEMP TABLE rows1 AS SELECT d.package, d.version, d.dependency FROM ({d1}) d
            JOIN snap USING (package, version)""")
        tri = int(c.execute("SELECT count(*) FROM (SELECT DISTINCT * FROM rows1)").fetchone()[0])
        c.execute(f"""CREATE OR REPLACE TEMP TABLE rows2 AS SELECT DISTINCT {lp('package')} AS "package", version, dependency
            FROM ({s2._dep_sql(e)}) x""")  # S2 dependency names are already lower-cased for NuGet in _dep_sql
        tot, del_pkg, del_rel, surv, lost = c.execute("""SELECT count(*),
              sum((p2s.package IS NULL)::INT),
              sum((p2s.package IS NOT NULL AND v2s.version IS NULL)::INT),
              sum((v2s.version IS NOT NULL)::INT),
              sum((v2s.version IS NOT NULL AND rows2.dependency IS NULL)::INT)
            FROM rows1 LEFT JOIN p2s USING (package) LEFT JOIN v2s USING (package, version)
            LEFT JOIN rows2 USING (package, version, dependency)""").fetchone()
        f = lambda a, b: (a / b) if b else None
        tot, del_pkg, del_rel, surv, lost = (int(x or 0) for x in (tot, del_pkg, del_rel, surv, lost))
        R[e] = {"packages": {"s1": int(n), "absent_in_s2": int(gone or 0), "share": f(int(gone or 0), int(n))},
                "releases_2017_2019": {"s1": int(nr), "absent_in_s2": int(goner or 0), "share": f(int(goner or 0), int(nr))},
                "rows_snapshot_2020_01": {
                    "s1_rows": tot, "s1_distinct_triples": tri,
                    "note": "S1 runtime rows (with multiplicity) of the 2020-01 snapshot releases; a row is matched if its "
                            "(package, version, dependency name) triple exists in S2",
                    "source_package_absent": del_pkg, "source_package_absent_share": f(del_pkg, tot),
                    "release_absent_package_present": del_rel, "release_absent_share": f(del_rel, tot),
                    "rows_of_matched_releases": surv, "absent_among_matched": lost,
                    "absent_among_matched_share": f(lost, surv)}}
        print("survivorship", e, R[e]["packages"], flush=True)
    return R


def _date_classes(c, left_sql, lo, hi, unlisted_rule=None):
    """Match releases of left_sql (package lower-cased, version, t) dated in [lo, hi) to S2 NuGet versions (lower-cased id,
    exact version; S2 record = the earliest-dated of duplicate records, with its status); classes of the matched pairs with |difference| > 1 day."""
    TS = L.TS
    c.execute(f"""CREATE OR REPLACE TEMP TABLE m AS SELECT a.package, a.version, a.t ta, b.t tb, b.unlisted, b.n_rec
        FROM (SELECT package, version, min(t) t FROM ({left_sql}) x WHERE t >= TIMESTAMP '{lo}' AND t < TIMESTAMP '{hi}'
              GROUP BY ALL) a
        JOIN (SELECT package, version, arg_min(t, (t, unlisted)) t, arg_min(unlisted, (t, unlisted)) unlisted,
                     count(*) n_rec
              FROM (SELECT lower(p.name) AS "package", v.number AS "version", {TS.format(c='v.published_at')} t,
                           coalesce(CAST(v.status AS VARCHAR), '') = 'unlisted' unlisted
                    FROM '{PQ}/s2_versions.parquet' v JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id
                    WHERE v.eco = 'nuget') WHERE t IS NOT NULL GROUP BY ALL) b USING (package, version)""")
    # duplicate S2 records of one (id, version): the earliest-dated record is used, with ITS status (date and status stay
    # together; on equal dates a listed record wins); the number of matched keys with > 1 record is reported
    q = lambda w: int(c.execute(f"SELECT count(*) FROM m WHERE {w}").fetchone()[0])
    dd = "(epoch(tb) - epoch(ta)) / 86400.0"
    mis = f"abs({dd}) > 1"
    r = {"matched": q("TRUE"), "mismatch": q(mis),
         "classes": {"s2_before_1980": q(f"{mis} AND tb < TIMESTAMP '1980-01-01'"),
                     "s2_later_1_30_days": q(f"{mis} AND tb >= TIMESTAMP '1980-01-01' AND {dd} > 1 AND {dd} <= 30"),
                     "s2_later_over_30_days": q(f"{mis} AND tb >= TIMESTAMP '1980-01-01' AND {dd} > 30"),
                     "s2_earlier_over_1_day": q(f"{mis} AND tb >= TIMESTAMP '1980-01-01' AND {dd} < -1")},
         "mismatch_unlisted": q(f"{mis} AND unlisted"), "matched_unlisted": q("unlisted"),
         "matched_with_duplicate_s2_records": q("n_rec > 1")}
    keep = "tb >= TIMESTAMP '1980-01-01'" + (" AND NOT unlisted" if unlisted_rule else "")
    r["after_rule"] = {"matched": q(keep), "mismatch": q(f"{keep} AND {mis}")}
    r["after_rule"]["residual_share"] = (r["after_rule"]["mismatch"] / r["after_rule"]["matched"]
                                         if r["after_rule"]["matched"] else None)
    return r


def nuget_dates():
    """R1.C NuGet dates: (a) S0 <= 2016 and (b) S1 2017-2019 against S2; unlisted rule; assessability gate."""
    s0, s1 = source("s0"), source("s1")
    c = s0.con
    left = {"a": (f"SELECT lower(package) AS \"package\", version, t FROM ({s0._rel_sql('nuget')}) r WHERE {_filters('nuget')}",
                  "1980-01-01", "2017-01-01"),
            "b": (f"SELECT lower(package) AS \"package\", version, t FROM ({s1._rel_sql('nuget')}) r WHERE {_filters('nuget')}",
                  "2017-01-01", "2020-01-01")}
    a0 = _date_classes(c, *left["a"])
    fired = bool(a0["mismatch"] and a0["mismatch_unlisted"] / a0["mismatch"] >= 0.80)
    R = {"unlisted_share_of_a_mismatches": (a0["mismatch_unlisted"] / a0["mismatch"]) if a0["mismatch"] else None,
         "unlisted_rule_fired": fired,
         "note": ("computed before the configurations; if fired, the unlisted NuGet versions (and their rows) are dropped "
                  "in s2xu and s2xus; the frozen s2x keeps them, so its NuGet date-based R1.E cells are undetermined"),
         "a": _date_classes(c, *left["a"], unlisted_rule=fired), "b": _date_classes(c, *left["b"], unlisted_rule=fired)}
    ra, rb = R["a"]["after_rule"]["residual_share"], R["b"]["after_rule"]["residual_share"]
    R["assessable"] = bool(ra is not None and rb is not None and ra <= 0.05 and rb <= 0.05)
    print("nuget_dates", "fired", fired, "residual", ra, rb, "assessable", R["assessable"], flush=True)
    return R


PARTS = {"coverage": ("cutoff.json", coverage), "screen": ("screen.json", screen),
         "survivorship": ("survivorship.json", survivorship), "nuget_dates": ("nuget_dates.json", nuget_dates)}

if __name__ == "__main__":
    os.makedirs(f"{OUT}/r1", exist_ok=True)
    for part in sys.argv[1:]:
        fn, f = PARTS[part]
        json.dump(f(), open(f"{OUT}/r1/{fn}", "w"), indent=1, default=str)
