"""Amendment R2.E E6: registry check redone with a stated frame and verified endpoints.

CLI
  python r2_regcheck.py frame <releases.csv> <out.csv>              100 releases per ecosystem (seed 18) from ALL S0 releases 2012-2016
  python r2_regcheck.py verify-endpoints [--out endpoints.json] [--eco E ...]   known present / yanked-or-unlisted / deleted per registry
  python r2_regcheck.py check <frame.csv> <out.json> [--endpoints endpoints.json] [--eco E ...]

releases.csv columns: eco, package, version, t (release time, ISO date). Classes: present, yanked or unlisted, deleted,
not found, cause unknown. Reading against each registry's policy is in POLICY (a package-level 404 and an absent version of a
live package are different cases; see classify_*). Every HTTP status is logged in the output. An ecosystem whose endpoint did
not separate the known cases (verify-endpoints) is `not checkable` and is skipped by `check` (unless --force).
Nothing here is called in tests (a `fetch` function is injected; tests mock it).
"""
import argparse, csv, gzip, json, os, random, sys, time, urllib.error, urllib.parse, urllib.request

SEED = 18
N_PER_ECO = 100
ECOS = ("npm", "cargo", "rubygems", "packagist", "nuget", "cran", "cpan")
CLASSES = ("present", "yanked or unlisted", "deleted", "not found, cause unknown")
UA = "p18-research-script"
PAUSE = 0.5

# What each registry's policy says about removal (used when reading results; not used to classify).
POLICY = {
    "npm": "versions can be unpublished (removed from `versions`, kept in `time`); no yank; deprecated stays installable",
    "cargo": "yank hides a version from resolution but keeps it listed (`yanked: true`); deletion only by the crates.io team",
    "rubygems": "yank removes a version from the index (record and page stay); no unlisting",
    "packagist": "no yank; versions disappear when the tag/branch is removed from the VCS; abandoned packages stay installable",
    "nuget": "unlist keeps the package (`listed: false`); deletion only by NuGet support (rare)",
    "cran": "archiving moves superseded versions and removed packages to src/contrib/Archive; nothing is deleted",
    "cpan": "versions removed from CPAN stay on BackPAN (`status: backpan`); deletion is not a normal state",
}

# Known test versions: eco -> {"present": (pkg, ver) | None, "yanked": (pkg, ver) | None, "deleted": (pkg, ver) | None}.
# `yanked` is None where the registry has no such state. Entries marked "verify in Stage 2" were not confirmed by a call.
KNOWN = {
    "cargo": {"present": ("serde", "1.0.0"),
              "yanked": ("openssl-sys", "0.9.0"),            # verify in Stage 2 (a yanked version is needed; this is a guess)
              "deleted": ("chess", "0.1.1")},                # confirmed absent from the version list 2026-12-10 (checks/r2-stage0.md V2)
    "npm": {"present": ("left-pad", "1.3.0"), "yanked": None,
            "deleted": ("left-pad", "0.0.0")},               # verify in Stage 2 (need a version unpublished from a live package)
    "rubygems": {"present": ("rake", "13.0.6"),
                 "yanked": ("rails", "0.0.1"),               # verify in Stage 2 (concrete yanked version unknown)
                 "deleted": None},                           # verify in Stage 2 (RubyGems keeps yanked records; maybe no deleted state)
    "packagist": {"present": ("monolog/monolog", "3.0.0"), "yanked": None,
                  "deleted": ("monolog/monolog", "0.0.1")},  # verify in Stage 2 (concrete removed tag unknown; V2 found Packagist 'gone' examples)
    "nuget": {"present": ("newtonsoft.json", "13.0.1"),
              "yanked": ("newtonsoft.json", "0.0.1"),        # verify in Stage 2 (a concrete unlisted version is needed)
              "deleted": ("fileultimate", "0.0.0")},         # verify in Stage 2 (V2: BlobNotFound seen for fileultimate; version not recorded)
    "cran": {"present": ("ggplot2", "3.4.0"), "yanked": ("MASS", "7.3-1"),  # archived-and-superseded example; verify in Stage 2
             "deleted": None},                               # verify in Stage 2
    "cpan": {"present": ("Moose", "2.2015"), "yanked": ("Moose", "0.01"),   # verify in Stage 2 (BackPAN-only release)
             "deleted": None},                               # verify in Stage 2
}


# ---------------------------------------------------------------- HTTP
_last = [0.0]


def default_fetch(url):
    """-> (status or None, text). Gunzips gzip bodies (NuGet gz hive). Rate limited."""
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        b, code = e.read(), e.code
    except Exception as e:
        _last[0] = time.time()
        return None, repr(e)
    _last[0] = time.time()
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return code, b.decode("utf-8", "replace")


def _json(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _res(cls, codes, detail=""):
    return {"class": cls, "codes": codes, "detail": detail}


def _unknown(codes, detail="request failed or unexpected response"):
    return _res("not found, cause unknown", codes, detail)


# ---------------------------------------------------------------- per-registry classifiers
# Rule used for all registries: a version found in the package's listing with a yanked/unlisted marker is `yanked or unlisted`;
# found without a marker is `present`; a live package whose complete listing lacks the version (or whose tombstone says it was
# removed) is `deleted`; a package-level 404, or any response that cannot be read, is `not found, cause unknown`.
def classify_cargo(name, ver, fetch):
    u = f"https://crates.io/api/v1/crates/{urllib.parse.quote(name)}"
    st, body = fetch(u)
    c = [(u, st)]
    if st == 404:
        return _unknown(c, "crate not found")
    j = _json(body) if st == 200 else None
    if not isinstance(j, dict) or "versions" not in j:
        return _unknown(c)
    for v in j["versions"]:
        if v.get("num") == ver:
            return _res("yanked or unlisted" if v.get("yanked") else "present", c)
    return _res("deleted", c, "crate listed, version absent")


def classify_npm(name, ver, fetch):
    u = f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@').replace('/', '%2F')}"
    st, body = fetch(u)
    c = [(u, st)]
    if st == 404:
        return _unknown(c, "package not found (never existed, or fully unpublished)")
    j = _json(body) if st == 200 else None
    if not isinstance(j, dict):
        return _unknown(c)
    if ver in (j.get("versions") or {}):
        return _res("present", c, "deprecated" if j["versions"][ver].get("deprecated") else "")
    if ver in (j.get("time") or {}):
        return _res("deleted", c, "in time, not in versions: unpublished")
    return _unknown(c, "package listed, version in neither versions nor time")


def classify_rubygems(name, ver, fetch):
    u = f"https://rubygems.org/api/v2/rubygems/{urllib.parse.quote(name)}/versions/{urllib.parse.quote(ver)}.json"
    st, body = fetch(u)
    c = [(u, st)]
    if st == 200:
        j = _json(body)
        if isinstance(j, dict):
            return _res("yanked or unlisted" if j.get("yanked") else "present", c)
        return _unknown(c)
    if st == 404:
        u2 = f"https://rubygems.org/api/v1/gems/{urllib.parse.quote(name)}.json"
        st2, _ = fetch(u2)
        c.append((u2, st2))
        if st2 == 200:
            # R2-AMBIGUOUS: a 404 on a live gem's version is read as yanked (RubyGems' only removal is a yank); the endpoint
            # cannot tell a yank from a never-published version. verify in Stage 2.
            return _res("yanked or unlisted", c, "gem live, version endpoint 404 (read as yanked)")
        return _unknown(c, "gem not found")
    return _unknown(c)


def classify_packagist(name, ver, fetch):
    u = f"https://repo.packagist.org/p2/{name}.json"
    st, body = fetch(u)
    c = [(u, st)]
    if st == 404:
        return _unknown(c, "package not found")
    j = _json(body) if st == 200 else None
    if not isinstance(j, dict) or "packages" not in j:
        return _unknown(c)
    for v in (j["packages"].get(name) or j["packages"].get(name.lower()) or []):
        if ver in (v.get("version"), v.get("version_normalized")):
            return _res("present", c, "abandoned" if v.get("abandoned") else "")
    return _res("deleted", c, "package listed, version absent from p2")
    # R2-AMBIGUOUS: p2/<name>.json lists tagged releases only; dev branches live in p2/<name>~dev.json (not queried).


def classify_nuget(name, ver, fetch):
    lid, lver = name.lower(), ver.lower()
    u = f"https://api.nuget.org/v3/registration5-gz-semver2/{lid}/{lver}.json"
    st, body = fetch(u)
    c = [(u, st)]
    if st == 200:
        j = _json(body)
        ce = j.get("catalogEntry") if isinstance(j, dict) else None
        if isinstance(ce, str):
            st2, b2 = fetch(ce)
            c.append((ce, st2))
            ce = _json(b2) if st2 == 200 else None
        if isinstance(ce, dict) and "listed" in ce:
            return _res("present" if ce["listed"] else "yanked or unlisted", c)
        return _unknown(c, "no `listed` in catalog entry")
    if st == 404:
        u2 = f"https://api.nuget.org/v3-flatcontainer/{lid}/index.json"
        st2, b2 = fetch(u2)
        c.append((u2, st2))
        if st2 == 200:
            return _res("deleted", c, "package listed, version registration 404")
        return _unknown(c, "package not found")
    return _unknown(c)
    # R2-AMBIGUOUS: unlisted is read from catalogEntry.listed on the registration leaf; some leaves of old packages may lack it.


def classify_cran(name, ver, fetch):
    cur = f"https://cran.r-project.org/src/contrib/{name}_{ver}.tar.gz"
    arch = f"https://cran.r-project.org/src/contrib/Archive/{name}/{name}_{ver}.tar.gz"
    st, _ = fetch(cur)
    c = [(cur, st)]
    if st == 200:
        return _res("present", c, "current")
    st2, _ = fetch(arch)
    c.append((arch, st2))
    if st2 != 200:
        return _res("deleted", c, "neither current nor Archive") if st2 == 404 and st == 404 else _unknown(c)
    page = f"https://cran.r-project.org/web/packages/{name}/index.html"
    st3, _ = fetch(page)
    c.append((page, st3))
    if st3 == 200:
        return _res("present", c, "Archive, superseded by a newer version of a live package")
    # R2-AMBIGUOUS: a package no longer on CRAN (archived) is read as `yanked or unlisted` (kept in Archive, off the index);
    # the status of web/packages pages of archived packages is unconfirmed. verify in Stage 2.
    return _res("yanked or unlisted", c, "Archive, package page not 200 (archived off CRAN)")


def classify_cpan(name, ver, fetch):
    u = ("https://fastapi.metacpan.org/v1/release/_search?size=1&fields=status,version,maturity&q="
         + urllib.parse.quote(f"distribution:{name} AND version:{ver}"))
    st, body = fetch(u)
    c = [(u, st)]
    j = _json(body) if st == 200 else None
    if not isinstance(j, dict) or "hits" not in j:
        return _unknown(c)
    hits = j["hits"].get("hits") or []
    if not hits:
        return _res("deleted", c, "no release for distribution+version")
        # R2-AMBIGUOUS: an empty search is read as deleted (MetaCPAN covers CPAN and BackPAN); a misspelt distribution name
        # would give the same answer.
    src = hits[0].get("fields") or hits[0].get("_source") or {}
    status = src.get("status")
    status = status[0] if isinstance(status, list) else status
    if status in ("latest", "cpan"):
        return _res("present", c, status)
    if status == "backpan":
        return _res("yanked or unlisted", c, "backpan: off CPAN, kept on BackPAN")
    return _unknown(c, f"status {status}")


CLASSIFIERS = {"npm": classify_npm, "cargo": classify_cargo, "rubygems": classify_rubygems, "packagist": classify_packagist,
               "nuget": classify_nuget, "cran": classify_cran, "cpan": classify_cpan}
EXPECTED = {"present": "present", "yanked": "yanked or unlisted", "deleted": "deleted"}


def classify(eco, name, ver, fetch=default_fetch):
    return CLASSIFIERS[eco](name, ver, fetch)


# ---------------------------------------------------------------- verification of endpoints
def verify_endpoint(eco, known=None, fetch=default_fetch):
    """Run the classifier on the registry's known present / yanked-or-unlisted / deleted versions. The endpoint is used only
    if every known case that exists gives the expected class AND present is tested AND at least one non-present case is
    tested (otherwise it separates nothing). Entries None = registry has no such state / no confirmed example."""
    known = (KNOWN if known is None else known)[eco]
    cases, ok = {}, True
    for state, exp in EXPECTED.items():
        pv = known.get(state)
        if pv is None:
            cases[state] = {"tested": False}
            continue
        r = classify(eco, pv[0], pv[1], fetch)
        cases[state] = {"tested": True, "version": list(pv), "expected": exp, "got": r["class"], "codes": r["codes"], "ok": r["class"] == exp}
        ok &= r["class"] == exp
    tested_np = any(cases[s]["tested"] for s in ("yanked", "deleted"))
    checkable = bool(ok and cases["present"]["tested"] and tested_np)
    return {"eco": eco, "checkable": checkable, "cases": cases, "policy": POLICY[eco],
            "reason": "" if checkable else ("a known case gave an unexpected class" if not ok else "too few known cases")}


# ---------------------------------------------------------------- frame and check
def read_releases(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def draw_frame(rows, seed=SEED, n=N_PER_ECO):
    """100 releases per ecosystem (seed 18) from all S0 releases with 2012 <= year <= 2016 (by `t`); candidates sorted by
    (package, version) before the draw; one Random(seed) per ecosystem."""
    out = []
    for eco in sorted({r["eco"] for r in rows}):
        pool = sorted(((r["package"], r["version"], r["t"]) for r in rows
                       if r["eco"] == eco and "2012" <= str(r["t"])[:4] <= "2016"))
        for p, v, t in random.Random(seed).sample(pool, min(n, len(pool))):
            out.append({"eco": eco, "package": p, "version": v, "t": t, "frame_size": len(pool)})
    return out


def check(frame_rows, endpoints=None, fetch=default_fetch, ecos=None, force=False):
    """-> dict(items, by_eco). Ecosystems without verified endpoint are `not checkable` (skipped) unless force."""
    items, by_eco, skipped = [], {}, {}
    for eco in (ecos or sorted({r["eco"] for r in frame_rows})):
        e = (endpoints or {}).get(eco)
        if not force and not (e and e.get("checkable")):
            skipped[eco] = "not checkable: endpoint not verified" + (f" ({e['reason']})" if e else "")
            continue
        cnt = {c: 0 for c in CLASSES}
        for r in (r for r in frame_rows if r["eco"] == eco):
            res = classify(eco, r["package"], r["version"], fetch)
            cnt[res["class"]] += 1
            items.append({"eco": eco, "package": r["package"], "version": r["version"], **res})
        by_eco[eco] = {"n": sum(cnt.values()), "classes": cnt, "policy": POLICY[eco]}
    return {"items": items, "by_eco": by_eco, "not_checkable": skipped, "checked_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("frame"); p.add_argument("releases"); p.add_argument("out")
    p = sub.add_parser("verify-endpoints"); p.add_argument("--out", default="endpoints.json"); p.add_argument("--eco", nargs="*")
    p = sub.add_parser("check"); p.add_argument("frame"); p.add_argument("out"); p.add_argument("--endpoints", default="endpoints.json")
    p.add_argument("--eco", nargs="*"); p.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "frame":
        fr = draw_frame(read_releases(a.releases))
        with open(a.out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, ["eco", "package", "version", "t", "frame_size"])
            w.writeheader()
            w.writerows(fr)
        print(len(fr), "releases in frame")
    elif a.cmd == "verify-endpoints":
        res = {e: verify_endpoint(e) for e in (a.eco or ECOS) if e in KNOWN}
        json.dump(res, open(a.out, "w"), indent=1)
        print({e: r["checkable"] for e, r in res.items()})
    else:
        eps = json.load(open(a.endpoints)) if os.path.exists(a.endpoints) else {}
        res = check(read_releases(a.frame), eps, ecos=a.eco, force=a.force)
        json.dump(res, open(a.out, "w"), indent=1)
        print({e: r["classes"] for e, r in res["by_eco"].items()}, res["not_checkable"])


if __name__ == "__main__":
    main()
