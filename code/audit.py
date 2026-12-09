"""Paper 18 coverage audit (PLAN.md): release/dependency-metadata coverage of S0 in S1/S2 by release year, S2 metadata
coverage by year, the unassessable rule, and a stratified hand-check of disagreements against live registry APIs.

usage: python audit.py            (reads $P18_DATA/pq, writes audit.json)
"""
import gzip, json, os, random, time, urllib.parse, urllib.request
import duckdb
import p18lib as L

D = os.environ.get("P18_DATA", "/data")
PQ = f"{D}/pq"
UA = "dependency-network-replication-study/1.0 (academic research; non-commercial)"
E = L.ECOSYSTEMS
KINDS = json.load(open("kinds_s2.json"))
c = duckdb.connect()
c.execute(f"SET temp_directory='{D}/tmp'; SET preserve_insertion_order=false;")
TS = L.TS
A = {"coverage_s0": [], "s2_years": [], "handcheck": {}, "unassessable": {}}

c.execute(f"""CREATE TABLE s0r AS SELECT eco, CASE WHEN eco='nuget' THEN lower(package) ELSE package END package, version, {TS.format(c='time')} t FROM '{PQ}/s0_releases.parquet'""")
c.execute(f"""CREATE TABLE s0d AS SELECT DISTINCT eco, CASE WHEN eco='nuget' THEN lower(package) ELSE package END package, version FROM '{PQ}/s0_deps.parquet'""")
c.execute(f"""CREATE TABLE s1r AS SELECT eco, CASE WHEN eco='nuget' THEN lower(package) ELSE package END package, version, min({TS.format(c='published')}) t FROM '{PQ}/s1_releases.parquet'
              GROUP BY ALL""")
c.execute(f"""CREATE TABLE s1d AS SELECT DISTINCT eco, CASE WHEN eco='nuget' THEN lower(package) ELSE package END package, version FROM '{PQ}/s1_deps.parquet'""")
c.execute(f"""CREATE TABLE s2r AS SELECT v.eco, p.name AS "package", v.number AS "version", min({TS.format(c='v.published_at')}) t,
              min(v.id) vid FROM '{PQ}/s2_versions.parquet' v JOIN '{PQ}/s2_packages.parquet' p ON v.package_id = p.id GROUP BY ALL""")
c.execute(f"""CREATE TABLE s2dv AS SELECT DISTINCT version_id FROM '{PQ}/s2_deps.parquet'""")
c.execute("""CREATE TABLE s2d AS SELECT DISTINCT r.eco, r.package, r.version FROM '""" + PQ + """/s2_versions.parquet' v
              JOIN s2dv ON s2dv.version_id = v.id JOIN s2r r ON r.vid = v.id""")

for s in ("s1", "s2"):
    rows = c.execute(f"""SELECT a.eco, year(a.t) y, count(*) n, count(o.version) matched,
          sum((abs(epoch(a.t) - epoch(o.t)) <= 86400)::INT) same_day,
          sum((dd.version IS NOT NULL)::INT) s0_with_deps,
          sum((dd.version IS NOT NULL AND od.version IS NOT NULL)::INT) both_with_deps
        FROM s0r a LEFT JOIN {s}r o USING (eco, package, version)
        LEFT JOIN s0d dd USING (eco, package, version) LEFT JOIN {s}d od USING (eco, package, version)
        WHERE a.t >= TIMESTAMP '2012-01-01' AND a.t < TIMESTAMP '2017-01-01' GROUP BY ALL ORDER BY ALL""").fetchall()
    for r in rows:
        A["coverage_s0"].append(dict(zip(["other", "eco", "year", "n", "matched", "same_day", "s0_with_deps",
                                          "both_with_deps"], [s] + list(r))))
# S2 metadata coverage by year (year of published_at; undated versions counted by created_at year)
rows = c.execute(f"""SELECT v.eco, year(coalesce({TS.format(c='v.published_at')}, {TS.format(c='v.created_at')})) y, count(*) n,
      sum(({TS.format(c='v.published_at')} IS NOT NULL)::INT) dated, sum((s2dv.version_id IS NOT NULL)::INT) with_deps
    FROM '{PQ}/s2_versions.parquet' v LEFT JOIN s2dv ON s2dv.version_id = v.id GROUP BY ALL ORDER BY ALL""").fetchall()
for r in rows:
    if r[1] is not None and 2012 <= r[1] <= 2025:
        A["s2_years"].append(dict(zip(["eco", "year", "n", "dated", "with_deps"], r)))
for e in E:
    yrs = [x for x in A["s2_years"] if x["eco"] == e]
    base = sorted(x["with_deps"] / x["n"] for x in yrs if x["year"] <= 2016 and x["n"])
    med = base[len(base) // 2] if base else 0
    A["unassessable"][e] = [x["year"] for x in yrs if x["n"] and (x["with_deps"] / x["n"] < med / 2 or x["dated"] / x["n"] < 0.9)]


# ---------------------------------------------------------------- hand-check against live registries
def get(url, gz=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            if gz or b[:2] == b"\x1f\x8b":
                b = gzip.decompress(b)
            return json.loads(b)
    except urllib.error.HTTPError as ex:
        return {"__status": ex.code}
    except Exception as ex:  # network error: recorded as unknown
        return {"__error": str(ex)[:100]}


def registry_deps(eco, name, ver):
    """-> (status, n_runtime_deps): status in found / gone / error"""
    q = urllib.parse.quote
    if eco == "npm":
        j = get(f"https://registry.npmjs.org/{name.replace('/', '%2F')}/{q(ver)}")
        return ("found", len(j.get("dependencies") or {})) if "version" in j else ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "cargo":
        j = get(f"https://crates.io/api/v1/crates/{q(name)}/{q(ver)}/dependencies")
        if "dependencies" in j:
            return "found", sum(1 for d in j["dependencies"] if d.get("kind") == "normal")
        return ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "rubygems":
        j = get(f"https://rubygems.org/api/v2/rubygems/{q(name)}/versions/{q(ver)}.json")
        if "dependencies" in j:
            return "found", len(j["dependencies"].get("runtime") or [])
        return ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "packagist":
        j = get(f"https://repo.packagist.org/p2/{name}.json")
        if "packages" in j:
            for v in j["packages"].get(name, []):
                if v.get("version") == ver or v.get("version_normalized") == ver:
                    req = v.get("require") or {}
                    return "found", sum(1 for k in (req if isinstance(req, dict) else {}) if "/" in k)
            return "gone", None
        return ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "nuget":
        j = get(f"https://api.nuget.org/v3/registration5-gz-semver2/{name.lower()}/{ver.lower()}.json", gz=True)
        if "catalogEntry" in j:
            ce = get(j["catalogEntry"]) if isinstance(j["catalogEntry"], str) else j["catalogEntry"]
            ids = {d.get("id", "").lower() for g in ce.get("dependencyGroups", []) or [] for d in g.get("dependencies", []) or []}
            return "found", len(ids)
        return ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "cran":
        j = get(f"https://crandb.r-pkg.org/{q(name)}/{q(ver)}")
        if "Package" in j:
            n = sum(len(j.get(k) or {}) for k in ("Imports", "Depends"))
            return "found", n - (1 if "R" in (j.get("Depends") or {}) else 0)
        return ("gone", None) if j.get("__status") == 404 else ("error", None)
    if eco == "cpan":
        j = get(f"https://fastapi.metacpan.org/v1/release/_search?q=distribution:{q(name)}%20AND%20version:{q(ver)}&size=1")
        hits = (j.get("hits") or {}).get("hits") or []
        if hits:
            deps = hits[0]["_source"].get("dependency") or []
            return "found", sum(1 for d in deps if d.get("phase") == "runtime" and d.get("relationship") == "requires"
                                and d.get("module") != "perl")
        return ("gone", None) if "hits" in j else ("error", None)
    return "error", None


random.seed(20261209)
for e in E:
    cand = c.execute(f"""SELECT a.package, a.version, (o.version IS NULL) missing FROM s0r a JOIN s0d USING (eco, package, version)
        LEFT JOIN s2r o USING (eco, package, version) LEFT JOIN s2d od USING (eco, package, version)
        WHERE a.eco = '{e}' AND a.t >= TIMESTAMP '2012-01-01' AND a.t < TIMESTAMP '2017-01-01' AND od.version IS NULL""").fetchall()
    sample = random.sample(cand, min(len(cand), 20))
    res = []
    for name, ver, missing in sample:
        st, n = registry_deps(e, name, ver)
        cls = ("version gone" if st == "gone" else "registry lists dependencies" if st == "found" and n and n > 0
               else "registry lists none" if st == "found" else "unknown")
        res.append({"package": name, "version": ver, "missing_in_s2": bool(missing), "registry": st, "n_deps": n, "class": cls})
        time.sleep(0.5)
    A["handcheck"][e] = {"candidates": len(cand), "sampled": len(sample), "items": res,
                         "by_class": {k: sum(1 for r in res if r["class"] == k) for k in
                                      ("registry lists dependencies", "version gone", "registry lists none", "unknown")}}
json.dump(A, open("audit.json", "w"), indent=1, default=str)
print(json.dumps({"unassessable": A["unassessable"], "handcheck": {e: A["handcheck"][e]["by_class"] for e in E}}, indent=0))
