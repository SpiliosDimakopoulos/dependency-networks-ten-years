"""Exploratory (PLAN amendment 2026-12-09, after the RQ3 run): find months in S2 where packages that first appear in that
month add an outsized number of runtime dependency rows, and describe them. No verdict depends on this file; it only
documents data events that may drive RQ3 verdicts.

usage: python diag_bursts.py <eco> [<eco> ...]   -> out/diag/<eco>.json, out/diag/burst_<eco>.csv
A month is a BURST month when the dependency rows declared by the first releases of its new packages exceed
10 x the median of that ecosystem's months 2017-01..2025-06 AND 100,000 rows. Burst packages = new packages of a burst month
whose first release declares >= 50 runtime dependencies.
"""
import json, os, sys
import duckdb

PQ = os.path.join(os.environ.get("P18_DATA", "/data"), "pq")
KINDS = json.load(open("kinds_s2.json"))
os.makedirs("out/diag", exist_ok=True)
con = duckdb.connect()
con.execute(f"SET memory_limit='{os.environ.get('P18_MEM', '20GB')}'")
for eco in sys.argv[1:]:
    k = ", ".join(f"'{x}'" for x in KINDS[eco])
    dn = "lower(d.package_name)" if eco == "nuget" else "d.package_name"
    con.execute(f"""CREATE OR REPLACE TEMP TABLE v AS SELECT v.id vid, p.name package, p.status pstatus,
        v.published_at::TIMESTAMP t FROM '{PQ}/s2_versions.parquet' v JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id
        WHERE v.eco = '{eco}' AND v.published_at IS NOT NULL AND v.published_at::TIMESTAMP >= TIMESTAMP '1980-01-01'
        AND v.published_at::TIMESTAMP <= TIMESTAMP '2025-12-31 23:59:59'""")
    # first release of each package (ties: smallest version id)
    con.execute("""CREATE OR REPLACE TEMP TABLE f AS SELECT package, pstatus, vid, t, strftime(t, '%Y-%m') m FROM
        (SELECT *, row_number() OVER (PARTITION BY package ORDER BY t, vid) rn FROM v) WHERE rn = 1""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE fd AS SELECT f.package, f.pstatus, f.m, count(d.version_id) ndep
        FROM f LEFT JOIN (SELECT version_id FROM '{PQ}/s2_deps.parquet' d WHERE d.kind IN ({k})) d ON d.version_id = f.vid
        GROUP BY ALL""")
    # alias was `rows`, a DuckDB keyword, so the script never ran before R1 (stage 1 fix; nothing else changed)
    months = con.execute("""SELECT m, count(*) newp, sum(ndep) nrows FROM fd WHERE m >= '2012-01' GROUP BY m ORDER BY m""").fetchall()
    post = sorted(r[2] for r in months if "2017-01" <= r[0] <= "2025-06")
    med = post[len(post) // 2] if post else 0
    burst = [r[0] for r in months if r[2] > max(10 * med, 100000)]
    res = {"eco": eco, "median_rows_new_packages_post": med, "burst_months": burst,
           "months": {r[0]: {"new_packages": r[1], "dep_rows_of_new": int(r[2])} for r in months}}
    bp = []
    if burst:
        ms = ", ".join(f"'{m}'" for m in burst)
        bp = con.execute(f"SELECT package, pstatus, ndep FROM fd WHERE m IN ({ms}) AND ndep >= 50").fetchall()
        res["burst_packages"] = len(bp)
        res["burst_dep_rows"] = int(sum(r[2] for r in bp))
        st = {}
        for r in bp:
            st[r[1] or "none"] = st.get(r[1] or "none", 0) + 1
        res["burst_status"] = st
        top = con.execute(f"""SELECT {dn} dep, count(DISTINCT f.package) n FROM f JOIN '{PQ}/s2_deps.parquet' d
            ON d.version_id = f.vid WHERE f.m IN ({ms}) AND d.kind IN ({k}) AND f.package IN
            (SELECT package FROM fd WHERE m IN ({ms}) AND ndep >= 50) GROUP BY 1 ORDER BY 2 DESC LIMIT 5""").fetchall()
        res["burst_top_targets"] = [[t[0], t[1]] for t in top]
    # written for every ecosystem (header only without burst months), so s2xb always has its exclusion list (R1 fix)
    with open(f"out/diag/burst_{eco}.csv", "w", encoding="utf-8") as fh:
        fh.write("package\n" + "".join(f'"{r[0]}"\n' for r in bp))
    json.dump(res, open(f"out/diag/{eco}.json", "w"), indent=1)
    print(eco, "median", med, "burst months", burst, "packages", res.get("burst_packages"), "rows", res.get("burst_dep_rows"),
          "status", res.get("burst_status"), flush=True)
