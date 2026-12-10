"""Unit-test fixture: S0, S1- and S2-shaped Parquet from the local S0 package (CRAN, CPAN, Cargo only; small data).

usage: python -I make_fixture.py <S0 data dir with cran/cpan/cargo> <P18_DATA dir>
S2 = S0 plus, in CRAN: a family of 30 packages 'spamfam-<i>' first released within a day in May 2016, each depending on 300
existing packages; one 'megapkg' declaring 1,200 packages (2016-08); 2% of packages with status 'removed'; 10% of rows
optional; 1% of packages missing (survivorship). S1 = S0 minus a different 1% of packages, cut at 2020-01-12.
"""
import os, sys
import numpy as np
import pandas as pd
import duckdb

src, data = sys.argv[1], sys.argv[2]
pq = os.path.join(data, "pq")
os.makedirs(pq, exist_ok=True)
os.makedirs(os.path.join(data, "tmp"), exist_ok=True)
ECOS = ["cran", "cpan", "cargo"]
KIND = {"cran": "imports", "cpan": "runtime", "cargo": "normal"}
rng = np.random.default_rng(7)
rel, dep = [], []
for e in ECOS:
    p = pd.read_csv(f"{src}/{e}/packages.csv.gz", dtype=str, keep_default_na=False).iloc[:, :3]
    p.columns = ["package", "version", "time"]
    d = pd.read_csv(f"{src}/{e}/dependencies.csv.gz", dtype=str, keep_default_na=False).iloc[:, :4]
    d.columns = ["package", "version", "dependency", "constraint"]
    p.insert(0, "eco", e)
    d.insert(0, "eco", e)
    rel.append(p)
    dep.append(d)
rel, dep = pd.concat(rel, ignore_index=True), pd.concat(dep, ignore_index=True)
con = duckdb.connect()
con.register("rel_df", rel)
con.register("dep_df", dep)
con.execute(f"COPY rel_df TO '{pq}/s0_releases.parquet'")
con.execute(f"COPY dep_df TO '{pq}/s0_deps.parquet'")

# S2: S0 + injected families
cr = rel[rel.eco == "cran"]
old = sorted(set(cr.loc[cr.time < "2016-01-01", "package"]))
add_r, add_d = [], []
for i in range(30):
    name, t = f"spamfam-{i}", pd.Timestamp("2016-05-10") + pd.Timedelta(minutes=40 * i)
    add_r.append(("cran", name, "0.1", str(t)))
    add_d += [("cran", name, "0.1", x, "") for x in rng.choice(old, 300, replace=False)]
add_r.append(("cran", "megapkg", "1.0", "2016-08-02 10:00:00"))
add_d += [("cran", "megapkg", "1.0", x, "") for x in rng.choice(old, 1200, replace=False)]
r2 = pd.concat([rel, pd.DataFrame(add_r, columns=rel.columns)], ignore_index=True)
d2 = pd.concat([dep, pd.DataFrame(add_d, columns=dep.columns)], ignore_index=True)
pk = r2[["eco", "package"]].drop_duplicates().reset_index(drop=True)
gone2 = rng.random(len(pk)) < 0.01
gone2 &= ~pk.package.str.startswith(("spamfam", "megapkg")).to_numpy()
pk = pk[~gone2].reset_index(drop=True)
pk["id"] = np.arange(len(pk)).astype(str)
pk["status"] = np.where(rng.random(len(pk)) < 0.02, "removed", None)
r2 = r2.merge(pk, on=["eco", "package"])
r2["vid"] = np.arange(len(r2)).astype(str)
r2["published_at"] = r2["time"].str.slice(0, 19) + " UTC"
d2 = d2.merge(r2[["eco", "package", "version", "vid", "id"]], on=["eco", "package", "version"])
d2["kind"] = d2["eco"].map(KIND)
d2["optional"] = np.where(rng.random(len(d2)) < 0.10, "t", "f")
con.register("p2", pd.DataFrame({"id": pk["id"], "registry_id": pk["eco"], "name": pk["package"], "ecosystem": pk["eco"],
                                 "status": pk["status"], "created_at": None, "versions_count": None, "eco": pk["eco"]}))
con.register("v2", pd.DataFrame({"id": r2["vid"], "package_id": r2["id"], "number": r2["version"],
                                 "published_at": r2["published_at"], "status": None, "created_at": None, "eco": r2["eco"]}))
con.register("d2", pd.DataFrame({"id": np.arange(len(d2)).astype(str), "package_id": d2["id"], "version_id": d2["vid"],
                                 "package_name": d2["dependency"], "ecosystem": d2["eco"], "kind": d2["kind"],
                                 "optional": d2["optional"], "requirements": d2["constraint"]}))
for t, n in (("p2", "packages"), ("v2", "versions"), ("d2", "deps")):
    con.execute(f"COPY {t} TO '{pq}/s2_{n}.parquet'")

# S1: S0 minus 1% of packages (different draw); Libraries.io columns
pk1 = rel[["eco", "package"]].drop_duplicates()
keep1 = pk1[rng.random(len(pk1)) >= 0.01]
r1 = rel.merge(keep1, on=["eco", "package"])
d1 = dep.merge(keep1, on=["eco", "package"])
con.register("r1", pd.DataFrame({"eco": r1.eco, "package": r1.package, "version": r1.version,
                                 "published": r1.time.str.slice(0, 19), "created": None}))
con.register("dd1", pd.DataFrame({"eco": d1.eco, "package": d1.package, "version": d1.version, "dependency": d1.dependency,
                                  "dep_platform": None, "kind": d1.eco.map(KIND), "optional": "false",
                                  "constraint": d1.constraint}))
con.execute(f"COPY r1 TO '{pq}/s1_releases.parquet'")
con.execute(f"COPY dd1 TO '{pq}/s1_deps.parquet'")
print("fixture", pq, "S0 releases", len(rel), "S2 versions", len(r2), "S2 rows", len(d2), "S1 releases", len(r1))
