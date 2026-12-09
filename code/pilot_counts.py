"""Paper 18 pilot: loading checks and counts only (no estimate of any finding).

Reads /data/pq/*.parquet written by extract.py and writes pilot_out/pilot.json and pilot_out/monthly_n.csv.
"""
import json, os, time
import duckdb

D = os.environ.get("P18_DATA", "/data")
PQ = f"{D}/pq"
OUT = "pilot_out"
os.makedirs(OUT, exist_ok=True)
con = duckdb.connect(f"{D}/pilot.duckdb")
con.execute(f"SET temp_directory='{D}/tmp'; SET preserve_insertion_order=false; SET enable_progress_bar=false; "
            f"SET memory_limit='{os.environ.get('P18_MEM', '20GB')}'")
TS = "TRY_CAST(replace({c}, ' UTC', '') AS TIMESTAMP)"
R = {}


def q(sql):
    return con.execute(sql).fetchall()


def t0():
    return time.time()


# Unified release and dependency views (eco, package, version, ts)
con.execute(f"""CREATE OR REPLACE TABLE rel AS
  SELECT 's0' src, eco, package, version, {TS.format(c='time')} ts FROM '{PQ}/s0_releases.parquet'
  UNION ALL SELECT 's1', eco, package, version, {TS.format(c='published')} FROM '{PQ}/s1_releases.parquet'
  UNION ALL SELECT 's2', v.eco, p.name, v.number, {TS.format(c='v.published_at')}
    FROM '{PQ}/s2_versions.parquet' v LEFT JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id""")
con.execute(f"""CREATE OR REPLACE TABLE dep AS
  SELECT 's0' src, eco, package, version, dependency, NULL kind FROM '{PQ}/s0_deps.parquet'
  UNION ALL SELECT 's1', eco, package, version, dependency, kind FROM '{PQ}/s1_deps.parquet'
  UNION ALL SELECT 's2', v.eco, p.name, v.number, d.package_name, d.kind
    FROM '{PQ}/s2_deps.parquet' d JOIN '{PQ}/s2_versions.parquet' v ON d.version_id = v.id
    LEFT JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id""")

R["releases"] = [dict(zip(["src", "eco", "releases", "packages", "null_ts", "min_ts", "max_ts", "null_name"], map(str, r)))
                 for r in q("""SELECT src, eco, count(*), count(DISTINCT package), sum((ts IS NULL)::INT),
                    min(ts), max(ts), sum((package IS NULL)::INT) FROM rel GROUP BY ALL ORDER BY ALL""")]
R["dependency_rows"] = [dict(zip(["src", "eco", "rows", "dependent_releases"], map(str, r)))
                        for r in q("SELECT src, eco, count(*), count(DISTINCT (package, version)) FROM dep GROUP BY ALL ORDER BY ALL")]
R["s2_dep_rows_total"] = q(f"SELECT count(*) FROM '{PQ}/s2_deps.parquet'")[0][0]
R["s2_dep_rows_joined_to_selected_versions"] = q("SELECT count(*) FROM dep WHERE src='s2'")[0][0]
R["kinds"] = [list(map(str, r)) for r in q("""SELECT src, eco, kind, count(*) n FROM dep WHERE src<>'s0'
                GROUP BY ALL HAVING count(*) > 100 ORDER BY src, eco, n DESC""")]
R["s2_version_status"] = [list(map(str, r)) for r in q(f"""SELECT eco, status, count(*) FROM '{PQ}/s2_versions.parquet'
                GROUP BY ALL ORDER BY ALL""")]
R["s2_package_status"] = [list(map(str, r)) for r in q(f"""SELECT eco, status, count(*) FROM '{PQ}/s2_packages.parquet'
                GROUP BY ALL ORDER BY ALL""")]
for f in ("s1_parse.json", "s2_parse.json"):
    if os.path.exists(f"{PQ}/{f}"):
        R[f] = json.load(open(f"{PQ}/{f}"))

# N per monthly snapshot: packages with a first dated release <= D
con.execute("""CREATE OR REPLACE TABLE firsts AS SELECT src, eco, package, min(ts) first_ts FROM rel
               WHERE ts IS NOT NULL AND ts >= TIMESTAMP '1980-01-01' GROUP BY ALL""")
con.execute(f"""COPY (SELECT k.src, k.eco, s.d::DATE AS snap, count(f.package) n_packages FROM
   (SELECT unnest(generate_series(TIMESTAMP '2012-01-01', TIMESTAMP '2026-01-01', INTERVAL 1 MONTH)) d) s
   CROSS JOIN (SELECT DISTINCT src, eco FROM firsts) k
   LEFT JOIN firsts f ON f.src=k.src AND f.eco=k.eco AND f.first_ts <= s.d
   GROUP BY ALL ORDER BY ALL) TO '{OUT}/monthly_n.csv' (HEADER)""")
R["n_at_january"] = [list(map(str, r)) for r in q(f"""SELECT src, eco, snap, n_packages FROM read_csv('{OUT}/monthly_n.csv')
                     WHERE month(snap)=1 ORDER BY ALL""")]

# Coverage audit (counts only): S0 releases dated <= 2016-12-31 matched in S1 / S2 by identity
con.execute("""CREATE OR REPLACE TABLE s0r AS SELECT eco, package, version, ts FROM rel
               WHERE src='s0' AND ts <= TIMESTAMP '2016-12-31 23:59:59'""")
cov = []
for s in ("s1", "s2"):
    for mode, key in (("exact", "package"), ("lower", "lower(package)")):
        rows = q(f"""WITH o AS (SELECT eco, {key} k, version, min(ts) ts FROM rel WHERE src='{s}' GROUP BY ALL)
            SELECT a.eco, count(*) n_s0, count(o.version) matched,
                   sum((abs(epoch(a.ts) - epoch(o.ts)) <= 86400)::INT) same_day
            FROM s0r a LEFT JOIN o ON o.eco=a.eco AND o.k={key.replace('package', 'a.package')} AND o.version=a.version
            GROUP BY ALL ORDER BY ALL""")
        cov += [dict(zip(["other", "mode", "eco", "n_s0_releases", "matched", "same_day"], [s, mode] + list(map(str, r))))
                for r in rows]
R["coverage_releases"] = cov
# dependency metadata presence: S0 releases with >=1 dependency row, matched release also has >=1 row in S1/S2
con.execute("CREATE OR REPLACE TABLE dkeys AS SELECT DISTINCT src, eco, package, version FROM dep")
R["coverage_dep_presence"] = [dict(zip(["other", "eco", "s0_releases_with_deps", "also_with_deps_in_other"], map(str, r)))
    for r in q("""SELECT o.src, a.eco, count(*), count(b.version) FROM
        (SELECT * FROM dkeys WHERE src='s0') a CROSS JOIN (SELECT 's1' src UNION ALL SELECT 's2') o
        LEFT JOIN dkeys b ON b.src=o.src AND b.eco=a.eco AND b.package=a.package AND b.version=a.version
        GROUP BY ALL ORDER BY ALL""")]

json.dump(R, open(f"{OUT}/pilot.json", "w"), indent=1, default=str)
print(json.dumps({k: R[k] for k in ("releases", "s2_dep_rows_total", "s2_dep_rows_joined_to_selected_versions")}, indent=0,
                 default=str)[:6000])
