"""Download the three public sources and write per-source Parquet extracts for seven ecosystems.

S0  Zenodo 1109685 (Decan, Mens & Grosjean 2019 package): data/<eco>/{packages,dependencies}.csv.gz
S1  Zenodo 3626071 (Libraries.io open data 1.6.0, 2020-01-12): versions + dependencies CSV inside one tar.gz
S2  data.ecosyste.ms packages-2026-02-05 (pg_dump custom format inside a tar.gz): registries, packages, versions, dependencies

Output: /data/pq/{s0,s1,s2}_*.parquet. Idempotent: a step whose output exists is skipped.
No estimate of any finding is computed here.
"""
import csv, io, json, os, shutil, subprocess, sys, tarfile, time, zipfile, hashlib

D = os.environ.get("P18_DATA", "/data")
PQ = f"{D}/pq"
UA = "dependency-network-replication-study/1.0 (academic research; non-commercial)"
ECOS = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
LIO_PLAT = {"Cargo": "cargo", "CPAN": "cpan", "CRAN": "cran", "NPM": "npm", "NuGet": "nuget",
            "Packagist": "packagist", "Rubygems": "rubygems"}
S2_REG = {"crates.io": "cargo", "metacpan.org": "cpan", "cran.r-project.org": "cran", "npmjs.org": "npm",
          "nuget.org": "nuget", "packagist.org": "packagist", "rubygems.org": "rubygems"}
S0_URL = "https://zenodo.org/api/records/1109685/files/ecos-emse-replicable.zip/content"
S0_SHA = "90fc96c5dc6b98cc60101e0b5f829e57c6e3ed5f30cbdcceaa23216304498981"
S1_URL = "https://zenodo.org/api/records/3626071/files/libraries-1.6.0-2020-01-12.tar.gz/content"
S2_URL = "https://data.ecosyste.ms/packages-2026-02-05.tar.gz"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sh(cmd):
    log("$", cmd)
    subprocess.run(cmd, shell=True, check=True, executable="/bin/bash")


def duck():
    import duckdb
    con = duckdb.connect()
    con.execute(f"SET temp_directory='{D}/tmp'; SET preserve_insertion_order=false;")
    return con


# S0
def s0():
    if os.path.exists(f"{PQ}/s0_deps.parquet"):
        return
    z = f"{D}/s0.zip"
    if not os.path.exists(z):
        sh(f"curl -sSfL -A '{UA}' -o {z}.part '{S0_URL}' && mv {z}.part {z}")
    h = hashlib.sha256(open(z, "rb").read()).hexdigest()
    assert h == S0_SHA, f"S0 sha256 mismatch {h}"
    out = f"{D}/s0"
    with zipfile.ZipFile(z) as zf:
        for n in zf.namelist():
            if "/data/" in n and n.endswith(".csv.gz"):
                p = os.path.join(out, *n.split("/data/")[1].split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with zf.open(n) as src, open(p, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    con = duck()
    parts_p, parts_d = [], []
    for e in ECOS:
        parts_p.append(f"SELECT '{e}' AS eco, \"package\", \"version\", \"time\" FROM read_csv('{out}/{e}/packages.csv.gz', header=true, all_varchar=true, quote='\"', escape='\"')")
        parts_d.append(f"SELECT '{e}' AS eco, \"package\", \"version\", \"dependency\", \"constraint\" FROM "
                       f"read_csv('{out}/{e}/dependencies.csv.gz', header=true, all_varchar=true, quote='\"', escape='\"')")
    con.execute(f"COPY ({' UNION ALL '.join(parts_p)}) TO '{PQ}/s0_releases.parquet'")
    con.execute(f"COPY ({' UNION ALL '.join(parts_d)}) TO '{PQ}/s0_deps.parquet'")
    log("S0 done")


# S1
def s1():
    if os.path.exists(f"{PQ}/s1_deps.parquet"):
        return
    raw = f"{D}/s1raw"
    os.makedirs(raw, exist_ok=True)
    done = f"{raw}/.done"
    if not os.path.exists(done):
        p = subprocess.Popen(f"set -o pipefail; curl -sSfL -A '{UA}' '{S1_URL}' | tee >(sha256sum > {D}/sha256_s1.txt) | pigz -dc", shell=True, stdout=subprocess.PIPE,
                             executable="/bin/bash", bufsize=1 << 24)
        plats = {k.encode() for k in LIO_PLAT}
        with tarfile.open(fileobj=p.stdout, mode="r|") as tf:
            for m in tf:
                base = os.path.basename(m.name)
                log("member", m.name, m.size)
                kind = "versions" if base.startswith("versions-") else "dependencies" if base.startswith("dependencies-") else None
                if kind is None or not m.isfile():
                    continue
                f = tf.extractfile(m)
                kept = total = 0
                with open(f"{raw}/{kind}.csv", "wb") as out:
                    out.write(f.readline())  # header
                    for line in f:
                        total += 1
                        parts = line.split(b",", 2)
                        if len(parts) > 2 and parts[1] in plats:
                            out.write(line)
                            kept += 1
                log(kind, "rows", total, "kept", kept)
        while p.stdout.read(1 << 24):  # drain the tar padding, so pigz never sees SIGPIPE under pipefail
            pass
        rc = p.wait()
        assert rc == 0, f"S1 download/decompress failed rc={rc}"
        open(done, "w").write("ok")
    con = duck()
    plat_case = "CASE " + " ".join(f"WHEN Platform='{k}' THEN '{v}'" for k, v in LIO_PLAT.items()) + " END"
    opts = "header=true, all_varchar=true, ignore_errors=true, store_rejects=false, max_line_size=10000000"
    con.execute(f"""COPY (SELECT {plat_case} AS eco, "Project Name" AS "package", "Number" AS "version",
        "Published Timestamp" AS published, "Created Timestamp" AS created FROM read_csv('{raw}/versions.csv', {opts}))
        TO '{PQ}/s1_releases.parquet'""")
    con.execute(f"""COPY (SELECT {plat_case} AS eco, "Project Name" AS "package", "Version Number" AS "version",
        "Dependency Name" AS "dependency", "Dependency Platform" AS dep_platform, "Dependency Kind" AS kind,
        "Optional Dependency" AS "optional", "Dependency Requirements" AS "constraint" FROM read_csv('{raw}/dependencies.csv', {opts}))
        TO '{PQ}/s1_deps.parquet'""")
    n_in = {k: int(subprocess.run(f"wc -l < {raw}/{k}.csv", shell=True, capture_output=True, text=True).stdout) - 1
            for k in ("versions", "dependencies")}
    n_out = {k: con.execute(f"SELECT count(*) FROM '{PQ}/s1_{k}.parquet'").fetchone()[0]
             for k in ("releases", "deps")}
    json.dump({"lines_in": n_in, "rows_parsed": n_out}, open(f"{PQ}/s1_parse.json", "w"))
    log("S1 parse", n_in, n_out)
    shutil.rmtree(raw)


# S2
def s2():
    if os.path.exists(f"{PQ}/s2_deps.parquet"):
        return
    dump = f"{D}/eco.dump"
    if not os.path.exists(dump):
        sh(f"set -o pipefail; curl -sSfL -A '{UA}' '{S2_URL}' | tee >(sha256sum > {D}/sha256_s2.txt) | pigz -dc | {{ tar -xO; cat > /dev/null; }} > {dump}.part "
           f"&& mv {dump}.part {dump}")  # R1: the SHA-256 of the downloaded archive is recorded (no change to the data)
    # the tar holds a README before the dump and `tar -xO` concatenates members: cut everything before the PGDMP magic
    with open(dump, "rb") as fh:
        off = fh.read(1 << 20).find(b"PGDMP")
    assert off >= 0, "no PGDMP magic in the first MB of the dump"
    if off > 0:
        log("stripping", off, "bytes before PGDMP")
        sh(f"tail -c +{off + 1} {dump} > {dump}.fixed && mv {dump}.fixed {dump}")
    reg = subprocess.run(f"pg_restore -a -t registries -f - {dump}", shell=True, capture_output=True, text=True,
                         check=True).stdout
    rows = [l.split("\t") for l in reg.splitlines() if l and not l.startswith(("COPY", "\\.", "--", "SET", "SELECT"))
            and "\t" in l]
    regs = [{"id": r[0], "name": r[1], "ecosystem": r[3], "packages_count": r[5]} for r in rows]
    json.dump(regs, open(f"{PQ}/s2_registries.json", "w"), indent=1)
    chosen = {r["id"]: S2_REG[r["name"]] for r in regs if r["name"] in S2_REG}
    assert len(chosen) == 7, f"registries not all found: {chosen}"
    ecosys = sorted({r["ecosystem"] for r in regs if r["id"] in chosen})
    log("chosen registries", chosen, "ecosystem values", ecosys)
    ids_awk = " ".join(f"ids[\"{i}\"]=1;" for i in chosen)
    eco_awk = " ".join(f"e[\"{x}\"]=1;" for x in ecosys)
    tsv = f"{D}/s2tsv"
    os.makedirs(tsv, exist_ok=True)
    # COPY text format: tab-separated, \N null, tabs/newlines inside values are backslash-escaped.
    jobs = {
        # packages: id, registry_id, name, ecosystem, ..., status(15), ..., created_at(17)
        "packages": f"BEGIN{{{ids_awk}}} ($2 in ids){{print $1,$2,$3,$4,$15,$17,$10}}",
        # versions: id, package_id, number, published_at, licenses, integrity, status, created_at, updated_at, metadata, registry_id
        "versions": f"BEGIN{{{ids_awk}}} ($11 in ids){{print $1,$2,$3,$4,$7,$8,$11}}",
        # dependencies: id, package_id, version_id, package_name, ecosystem, kind, optional, requirements
        "dependencies": f"BEGIN{{{eco_awk}}} ($5 in e){{print $1,$2,$3,$4,$5,$6,$7,$8}}",
    }
    procs = []
    for t, prog in jobs.items():
        out = f"{tsv}/{t}.tsv"
        if os.path.exists(out + ".done"):
            continue
        cmd = (f"pg_restore -a -t {t} -f - {dump} | grep -v -e '^COPY ' -e '^\\\\\\.$' -e '^--' -e '^SET ' -e '^SELECT ' -e '^$' "
               f"| mawk -F'\\t' -v OFS='\\t' '{prog}' > {out} && touch {out}.done")
        log("$", cmd)
        procs.append(subprocess.Popen(cmd, shell=True, executable="/bin/bash"))
    for p in procs:
        assert p.wait() == 0, "pg_restore pipeline failed"
    con = duck()
    regmap = "CASE " + " ".join(f"WHEN registry_id='{i}' THEN '{e}'" for i, e in chosen.items()) + " END"
    o = "delim='\\t', header=false, quote='', escape='', nullstr='\\N', all_varchar=true, max_line_size=10000000"
    con.execute(f"""COPY (SELECT id, registry_id, name, ecosystem, status, created_at, versions_count, {regmap} eco FROM
        read_csv('{tsv}/packages.tsv', {o}, names=['id','registry_id','name','ecosystem','status','created_at','versions_count']))
        TO '{PQ}/s2_packages.parquet'""")
    con.execute(f"""COPY (SELECT id, package_id, number, published_at, status, created_at, {regmap} eco FROM
        read_csv('{tsv}/versions.tsv', {o}, names=['id','package_id','number','published_at','status','created_at','registry_id']))
        TO '{PQ}/s2_versions.parquet'""")
    con.execute(f"""COPY (SELECT * FROM read_csv('{tsv}/dependencies.tsv', {o},
        names=['id','package_id','version_id','package_name','ecosystem','kind','optional','requirements']))
        TO '{PQ}/s2_deps.parquet'""")
    lines = {t: int(subprocess.run(f"wc -l < {tsv}/{t}.tsv", shell=True, capture_output=True, text=True).stdout)
             for t in jobs}
    parsed = {t: con.execute(f"SELECT count(*) FROM '{PQ}/s2_{'deps' if t == 'dependencies' else t}.parquet'").fetchone()[0]
              for t in jobs}
    json.dump({"lines_in": lines, "rows_parsed": parsed, "chosen": chosen, "ecosystem_values": ecosys},
              open(f"{PQ}/s2_parse.json", "w"), indent=1)
    log("S2 parse", lines, parsed)
    shutil.rmtree(tsv)


if __name__ == "__main__":
    os.makedirs(PQ, exist_ok=True)
    os.makedirs(f"{D}/tmp", exist_ok=True)
    which = sys.argv[1:] or ["s0", "s1", "s2"]
    for w in which:
        t = time.time()
        globals()[w]()
        log(w, "finished in", round(time.time() - t), "s")
