"""Amendment R2.D: resolved sample, resolvers, failure handling, weighted summaries with worst-case bounds.

CLI
  python r2_resolve.py sample <frame.csv> <out.csv>          stratified draw (seed 18) per ecosystem, weights N_h / n_h
  python r2_resolve.py pilot <eco> --sample S.csv [--out P.json] [--cutoff YYYY-MM-DD]   lock-only pilot of 20 (seed 18), >= 80 % rule
  python r2_resolve.py resolve <eco> <sample.csv> <outdir> [--cutoff YYYY-MM-DD] [--limit N]
  python r2_resolve.py summarise <outdir>                    -> <outdir>/summary.json

frame.csv columns: eco, package, version, declared  (declared = transitive closure size of the package's latest release at the
s2xo post snapshot; the coordinator builds it from the graph code; `version` = that latest release).
sample.csv adds: stratum, N_h, n_h, weight.
resolve writes <outdir>/<eco>/results.jsonl (resumable, one record per sampled package) and <outdir>/<eco>/log.jsonl (every
HTTP call or subprocess run with time, status, duration; nothing is dropped). npm and Cargo: deps.dev v3 first; failures (after
the one retry) and non-covered packages go to the lock-only resolver; RubyGems and Packagist: lock-only. Nothing here runs in tests.
"""
import argparse, collections, csv, json, math, os, random, re, subprocess, sys, tempfile, time
import urllib.error, urllib.parse, urllib.request

SEED = 18
STRATA = [("1", 1, 1), ("2-10", 2, 10), ("11-100", 11, 100), ("101-1000", 101, 1000), (">1000", 1001, math.inf)]
PER_STRATUM = 200
TIMEOUT = 120  # s, lock-only resolver
FAIL_CLASSES = ("not found", "resolution conflict", "timeout 120 s", "network", "other")
DEPSDEV = "https://api.deps.dev/v3/systems/{sys}/packages/{name}/versions/{ver}:dependencies"
DD_SYSTEM = {"npm": "NPM", "cargo": "CARGO"}
UA = "p18-research-script"
PAUSE = 0.2
LOCK_ECOS = ("npm", "cargo", "rubygems", "packagist")


# ---------------------------------------------------------------- sampling
def stratum_of(declared):
    d = int(declared)
    for label, lo, hi in STRATA:
        if lo <= d <= hi:
            return label
    return STRATA[0][0]  # declared 0 cannot occur for a dependent package; kept in the smallest stratum
    # R2-AMBIGUOUS: declared closure size 0 (no dependencies) is outside the plan's strata; such rows are not dependent packages.


def draw_sample(rows, seed=SEED, per_stratum=PER_STRATUM):
    """rows: dicts with eco, package, version, declared. -> sample rows with stratum, N_h, n_h, weight.
    Per ecosystem: rng = Random(seed); strata in the plan's order; candidates sorted by package name; a stratum with fewer than
    per_stratum packages contributes all of them (weight 1)."""
    out = []
    for eco in sorted({r["eco"] for r in rows}):
        rng = random.Random(seed)
        by = collections.defaultdict(list)
        for r in rows:
            if r["eco"] == eco:
                by[stratum_of(r["declared"])].append(r)
        for label, _, _ in STRATA:
            pool = sorted(by.get(label, []), key=lambda r: (r["package"], str(r["version"])))
            if not pool:
                continue
            n_h = min(per_stratum, len(pool))
            pick = pool if n_h == len(pool) else rng.sample(pool, n_h)
            for r in sorted(pick, key=lambda r: r["package"]):
                out.append({**r, "stratum": label, "N_h": len(pool), "n_h": n_h, "weight": len(pool) / n_h})
    return out
    # R2-AMBIGUOUS: "drawn (seed 18)" does not say whether one RNG runs through the strata; here one Random(18) per ecosystem
    # is consumed stratum by stratum in the order 1, 2-10, 11-100, 101-1000, >1000.


# ---------------------------------------------------------------- weighted quantiles and bounds
def wquantile(pairs, q):
    """Weighted quantile: the smallest observed value v with weighted CDF(v) >= q. pairs: (value, weight); value may be inf."""
    pairs = sorted((p for p in pairs if p[1] > 0), key=lambda p: p[0])
    if not pairs:
        return None
    tot = sum(w for _, w in pairs)
    cum = 0.0
    for v, w in pairs:
        cum += w
        if cum >= q * tot * (1 - 1e-12):
            return v
    return pairs[-1][0]


def _fmt(v):
    return "unidentified" if v is not None and math.isinf(v) else v


def bounded_quantile(succ, fail_weight, q):
    """succ: (value, weight) of successes; failures (total weight fail_weight) are NOT imputed. Returns the successes-only
    quantile and worst-case bounds: failures at 0 (lower) and at +inf (upper; `unidentified` if the quantile is infinite)."""
    lo = wquantile(list(succ) + [(0.0, fail_weight)], q)
    hi = wquantile(list(succ) + [(math.inf, fail_weight)], q)
    return {"q": q, "successes_only": wquantile(succ, q), "lower": lo, "upper": _fmt(hi)}


def extrema_scenario(strata_data, q):
    """Labelled sensitivity scenario (NOT a bound): failures of each stratum at the smallest / largest resolved size of that
    stratum's successes. strata_data: {label: dict(succ=[(v, w)], fail_weight=float)}. None when a stratum with failures has
    no success (no scenario exists for it)."""
    lo, hi = [], []
    for d in strata_data.values():
        lo += d["succ"]
        hi += d["succ"]
        if d["fail_weight"] > 0:
            if not d["succ"]:
                return None
            vals = [v for v, _ in d["succ"]]
            lo.append((min(vals), d["fail_weight"]))
            hi.append((max(vals), d["fail_weight"]))
    return {"label": "observed-extrema scenario (sensitivity, not a bound)", "q": q,
            "low": wquantile(lo, q), "high": wquantile(hi, q)}


def distinct_names(entries, root_name=None, sampled_name=None):
    """entries: iterable of (name, version). -> (n distinct names minus root and sampled package, extra versions).
    Extra versions = entries of those names beyond one per name (two versions of one name count once)."""
    skip = {root_name, sampled_name} - {None}
    names = collections.Counter(n for n, _ in {(n, v) for n, v in entries} if n not in skip)
    return len(names), sum(c - 1 for c in names.values())


# ---------------------------------------------------------------- lock-file parsers (runtime scope only)
def _npm_name(key):
    return key.rsplit("node_modules/", 1)[-1]


def parse_npm_lock(d):
    """package-lock.json (v2/v3 `packages`, v1 `dependencies`) -> [(name, version)]; entries with dev: true are dropped.
    devOptional entries are kept (reachable through an optional runtime edge)."""
    out = []
    if "packages" in d:
        for key, v in d["packages"].items():
            if key == "" or v.get("dev") is True or v.get("link"):
                continue
            out.append((v.get("name") or _npm_name(key), v.get("version")))
        return out

    def walk(deps):
        for name, v in (deps or {}).items():
            if v.get("dev") is True:
                continue
            out.append((name, v.get("version")))
            walk(v.get("dependencies"))
    walk(d.get("dependencies"))
    return out


def parse_cargo_lock(text, root="p18root"):
    """Cargo.lock text -> [(name, version)] reachable from the root package over the lock graph (lock edges do not tell the
    kind; build edges of dependencies are inside it; use parse_cargo_metadata where `cargo metadata` ran). Root excluded."""
    try:
        import tomllib
        pk = tomllib.loads(text).get("package", [])
    except Exception:
        pk = _mini_toml_packages(text)
    by_name = collections.defaultdict(list)
    for p in pk:
        by_name[p["name"]].append(p)
    index = {(p["name"], p["version"]): p for p in pk}

    def target(dep):
        parts = dep.split()
        cands = by_name.get(parts[0], [])
        if len(parts) > 1:
            return (parts[0], parts[1]) if (parts[0], parts[1]) in index else None
        return (cands[0]["name"], cands[0]["version"]) if len(cands) == 1 else None
    start = [(p["name"], p["version"]) for p in by_name.get(root, [])]
    seen, stack = set(start), list(start)
    while stack:
        for dep in index[stack.pop()].get("dependencies", []):
            t = target(dep)
            if t and t not in seen:
                seen.add(t)
                stack.append(t)
    return sorted(seen - set(start))


def _mini_toml_packages(text):
    pk, cur, in_deps = [], None, False
    for line in text.splitlines():
        s = line.strip()
        if s == "[[package]]":
            cur = {"dependencies": []}
            pk.append(cur)
            in_deps = False
        elif cur is not None and (m := re.match(r'(name|version)\s*=\s*"(.*)"', s)):
            cur[m.group(1)] = m.group(2)
        elif cur is not None and s.startswith("dependencies"):
            in_deps = True
        elif in_deps and s.startswith("]"):
            in_deps = False
        elif in_deps and (m := re.match(r'"(.*)",?$', s)):
            cur["dependencies"].append(m.group(1))
    return pk


def parse_cargo_metadata(md):
    """`cargo metadata --format-version 1 --filter-platform <host>` JSON -> [(name, version)] reachable from the root
    package through normal edges only (dep_kinds kind null; dev and build edges dropped). Root excluded."""
    pk = {p["id"]: (p["name"], p["version"]) for p in md["packages"]}
    nodes = {n["id"]: n for n in md["resolve"]["nodes"]}
    root = md["resolve"].get("root")
    seen, stack = {root}, [root]
    while stack:
        for d in nodes[stack.pop()].get("deps", []):
            kinds = d.get("dep_kinds") or [{"kind": None}]
            if any(k.get("kind") is None for k in kinds) and d["pkg"] not in seen:
                seen.add(d["pkg"])
                stack.append(d["pkg"])
    return sorted(pk[i] for i in seen - {root})


def parse_gemfile_lock(text):
    """Gemfile.lock -> [(name, version)] of the GEM specs (default group: the generated Gemfile has no groups). Platform
    suffixes of versions are stripped. Dependencies of specs (six-space lines) and DEPENDENCIES are not entries."""
    out, in_specs = [], False
    for line in text.splitlines():
        if line.strip() == "specs:":
            in_specs = True
            continue
        if in_specs:
            m = re.match(r"^    (\S+) \(([^)]+)\)\s*$", line)
            if m:
                out.append((m.group(1), m.group(2).split("-")[0]))
            elif line and not line.startswith("    "):
                in_specs = False
    return out


def parse_composer_lock(d):
    """composer.lock -> [(name, version)] from `packages` only (not `packages-dev`)."""
    return [(p["name"], p.get("version")) for p in d.get("packages", [])]


# ---------------------------------------------------------------- failure classification
_PATTERNS = [  # order matters: network first, then not found, then conflict
    ("network", r"ENOTFOUND|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EAI_AGAIN|Could not resolve host|spurious network error|"
                r"failed to download|network|Connection (?:refused|reset|timed out)|SSL|Could not fetch|curl error|Gem::RemoteFetcher"),
    ("not found", r"E404|404 Not Found|No matching version|notarget|no matching package named|could not find (?:the )?(?:gem|package)|"
                  r"Could not find (?:gem|package|a version)|candidate versions found which didn'?t match|not found in registry|"
                  r"Could not find any package|could not be found in any of the sources"),
    ("resolution conflict", r"ERESOLVE|conflict|could not be resolved|incompatible|failed to select a version|"
                            r"Bundler could not find compatible versions|Your requirements could not"),
]


def classify_failure(returncode=None, stderr="", timed_out=False, http=None):
    """-> one of FAIL_CLASSES. timeout 120 s when the run was killed at the limit; the text patterns are unverified."""
    if timed_out:
        return "timeout 120 s"
    if http == 404:
        return "not found"
    for cls, pat in _PATTERNS:
        if re.search(pat, stderr or "", re.I):
            return cls
    return "other"
    # R2-AMBIGUOUS: the plan names the five classes but not the criteria; the text patterns above are a heuristic that Stage 2
    # must check against real error output (raw stderr is kept in the log so classes can be re-derived).


# ---------------------------------------------------------------- lock-only resolvers
def root_project(eco, name, version, dirpath):
    """Writes the generated root project: one runtime dependency on the sampled package at the exact sampled version."""
    def w(fn, s):
        with open(os.path.join(dirpath, fn), "w", encoding="utf-8") as fh:
            fh.write(s)
    if eco == "npm":
        w("package.json", json.dumps({"name": "p18root", "version": "1.0.0", "private": True, "dependencies": {name: version}}))
    elif eco == "cargo":
        os.makedirs(os.path.join(dirpath, "src"), exist_ok=True)
        w("Cargo.toml", f'[package]\nname = "p18root"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'
                        f'"{name}" = "={version}"\n')
        w(os.path.join("src", "lib.rs"), "")
    elif eco == "rubygems":
        w("Gemfile", f"source 'https://rubygems.org'\ngem '{name}', '= {version}'\n")
    elif eco == "packagist":
        w("composer.json", json.dumps({"name": "p18/root", "require": {name: version}, "minimum-stability": "dev",
                                       "prefer-stable": True, "config": {"allow-plugins": False}}))
        # R2-AMBIGUOUS: stability is not specified; minimum-stability dev with prefer-stable lets an exact pre-release be pinned.
    else:
        raise ValueError(eco)


def lock_commands(eco, cutoff=None):
    """Exact commands (list of argv lists, run in order in the root project directory)."""
    if eco == "npm":
        c = ["npm", "install", "--package-lock-only", "--ignore-scripts"]
        if cutoff:
            c.append(f"--before={cutoff}")
        return [c]
    if eco == "cargo":
        return [["cargo", "generate-lockfile"],
                ["cargo", "metadata", "--format-version", "1", "--filter-platform", "x86_64-unknown-linux-gnu"]]
    if eco == "rubygems":
        return [["bundle", "lock"]]
    if eco == "packagist":
        return [["composer", "update", "--no-install", "--ignore-platform-reqs", "--no-interaction", "--no-scripts"]]
    raise ValueError(eco)


def parse_lock_outputs(eco, dirpath, metadata_text=None):
    rd = lambda fn: open(os.path.join(dirpath, fn), encoding="utf-8").read()
    if eco == "npm":
        return parse_npm_lock(json.loads(rd("package-lock.json")))
    if eco == "cargo":
        if metadata_text:
            return parse_cargo_metadata(json.loads(metadata_text))
        return parse_cargo_lock(rd("Cargo.lock"))
    if eco == "rubygems":
        return parse_gemfile_lock(rd("Gemfile.lock"))
    if eco == "packagist":
        return parse_composer_lock(json.loads(rd("composer.lock")))
    raise ValueError(eco)


def _log(logf, rec):
    if logf:
        logf.write(json.dumps(rec) + "\n")
        logf.flush()


def lock_once(eco, name, version, cutoff, logf=None, run=subprocess.run):
    """One lock-only resolution. -> dict(outcome 'success'|'failure', failure_class, entries, ...)."""
    with tempfile.TemporaryDirectory(prefix="p18res_") as d:
        root_project(eco, name, version, d)
        md = None
        for argv in lock_commands(eco, cutoff):
            t0 = time.time()
            try:
                p = run(argv, cwd=d, capture_output=True, text=True, timeout=TIMEOUT)
                rc, err, out, to = p.returncode, p.stderr, p.stdout, False
            except subprocess.TimeoutExpired as e:
                rc, err, out, to = None, str(e.stderr or ""), "", True
            except OSError as e:
                rc, err, out, to = None, repr(e), "", False
            _log(logf, {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "argv": argv, "rc": rc, "timed_out": to,
                        "secs": round(time.time() - t0, 2), "stderr_tail": (err or "")[-2000:], "package": name, "version": version})
            if to or rc != 0:
                return {"outcome": "failure", "failure_class": classify_failure(rc, err, to), "rc": rc}
            if argv[:2] == ["cargo", "metadata"]:
                md = out
        try:
            entries = parse_lock_outputs(eco, d, md)
        except (OSError, ValueError, KeyError) as e:
            return {"outcome": "failure", "failure_class": "other", "rc": 0, "detail": repr(e)}
    n, extra = distinct_names(entries, "p18root", name)
    return {"outcome": "success", "resolved_size": n, "extra_versions": extra, "names": sorted({e[0] for e in entries} - {name})}


def lock_resolve(eco, name, version, cutoff, logf=None, run=subprocess.run):
    """Lock-only resolution; a failure is retried once. Both attempts' classes are kept."""
    r = lock_once(eco, name, version, cutoff, logf, run)
    tries = [r.get("failure_class", "ok")]
    if r["outcome"] == "failure":
        r = lock_once(eco, name, version, cutoff, logf, run)
        tries.append(r.get("failure_class", "ok"))
    r["tries"] = tries
    r["resolver"] = "lock-only"
    return r


# ---------------------------------------------------------------- deps.dev client
class DepsDev:
    """deps.dev v3 `:dependencies` client: rate limited (PAUSE s between calls), every call logged, one retry after 10 s."""

    def __init__(self, logf=None, pause=PAUSE, opener=None, sleep=time.sleep):
        self.logf, self.pause, self.sleep, self._last = logf, pause, sleep, 0.0
        self.opener = opener or self._open

    @staticmethod
    def _open(url):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception as e:
            return None, repr(e)

    def _call(self, url):
        wait = self.pause - (time.time() - self._last)
        if wait > 0:
            self.sleep(wait)
        t0 = time.time()
        code, body = self.opener(url)
        self._last = time.time()
        _log(self.logf, {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "url": url, "http": code,
                         "secs": round(self._last - t0, 2), "body_head": body[:300]})
        return code, body

    def dependencies(self, eco, name, version):
        """-> dict(outcome 'success'|'failure'|'not covered', failure_class, resolved_size, extra_versions, names)."""
        url = DEPSDEV.format(sys=DD_SYSTEM[eco], name=urllib.parse.quote(name, safe=""), ver=urllib.parse.quote(version, safe=""))
        tries = []
        for attempt in range(2):
            code, body = self._call(url)
            res = self._interpret(code, body, name)
            tries.append(res.get("failure_class", "ok"))
            if res["outcome"] != "failure" or res.get("failure_class") == "not found":
                break  # a 404 is a definite answer ("not covered"); only errors are retried
            if attempt == 0:
                self.sleep(10)
        res["tries"], res["resolver"] = tries, "deps.dev"
        res["query_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return res
        # R2-AMBIGUOUS: the plan retries "each failure once"; for deps.dev a 404 is read as "not covered" (goes to the lock-only
        # resolver without a retry), every other failure (network, 5xx, invalid body) is retried once after 10 s.

    @staticmethod
    def _interpret(code, body, name):
        if code == 404:
            return {"outcome": "not covered", "failure_class": "not found"}
        if code is None:
            return {"outcome": "failure", "failure_class": "network"}
        if code != 200:
            return {"outcome": "failure", "failure_class": "other", "http": code}
        try:
            g = json.loads(body)
            if not isinstance(g, dict) or g.get("error") or not g.get("nodes"):
                raise ValueError("empty or error graph")
        except ValueError:
            return {"outcome": "failure", "failure_class": "other", "http": code}
        nodes = g["nodes"]
        roots = {i for i, n in enumerate(nodes) if n.get("relation") == "SELF"} or {0}
        ents = [(n["versionKey"]["name"], n["versionKey"].get("version")) for i, n in enumerate(nodes) if i not in roots]
        n, extra = distinct_names(ents, name, name)
        return {"outcome": "success", "resolved_size": n, "extra_versions": extra,
                "names": sorted({e[0] for e in ents} - {name})}


# ---------------------------------------------------------------- runner
def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def run_resolve(eco, sample_rows, outdir, cutoff=None, limit=None, dd=None, run=subprocess.run):
    d = os.path.join(outdir, eco)
    os.makedirs(d, exist_ok=True)
    resf = os.path.join(d, "results.jsonl")
    done = set()
    if os.path.exists(resf):
        done = {(json.loads(l)["package"], json.loads(l)["version"]) for l in open(resf, encoding="utf-8") if l.strip()}
    rows = [r for r in sample_rows if r["eco"] == eco and (r["package"], r["version"]) not in done]
    if limit:
        rows = rows[:limit]
    with open(os.path.join(d, "log.jsonl"), "a", encoding="utf-8") as logf, open(resf, "a", encoding="utf-8") as out:
        if eco in DD_SYSTEM and dd is None:
            dd = DepsDev(logf)
        for r in rows:
            res = None
            if eco in DD_SYSTEM:
                res = dd.dependencies(eco, r["package"], r["version"])
                if res["outcome"] != "success":
                    first = res
                    res = lock_resolve(eco, r["package"], r["version"], cutoff, logf, run)
                    res["depsdev_first"] = {k: first.get(k) for k in ("outcome", "failure_class", "tries")}
            else:
                res = lock_resolve(eco, r["package"], r["version"], cutoff, logf, run)
            rec = {"eco": eco, "package": r["package"], "version": r["version"], "stratum": r["stratum"],
                   "declared": int(r["declared"]), "weight": float(r["weight"]), **res}
            out.write(json.dumps(rec) + "\n")
            out.flush()


def pilot(eco, sample_rows, cutoff=None, k=20, run=subprocess.run, logf=None):
    rows = sorted((r for r in sample_rows if r["eco"] == eco), key=lambda r: (r["package"], r["version"]))
    pick = random.Random(SEED).sample(rows, min(k, len(rows)))
    res = [lock_resolve(eco, r["package"], r["version"], cutoff, logf, run) for r in pick]
    ok = sum(1 for r in res if r["outcome"] == "success")
    return {"eco": eco, "n": len(pick), "successes": ok, "share": ok / len(pick) if pick else 0.0, "passes_80": bool(pick) and ok / len(pick) >= 0.8,
            "failure_classes": dict(collections.Counter(r["failure_class"] for r in res if r["outcome"] == "failure")),
            "packages": [{"package": r["package"], "version": r["version"], "outcome": x["outcome"],
                          "failure_class": x.get("failure_class")} for r, x in zip(pick, res)]}


# ---------------------------------------------------------------- summary
def _stratum_stats(recs, qs=(0.25, 0.5, 0.75)):
    succ = [(r["resolved_size"], r["weight"]) for r in recs if r["outcome"] == "success"]
    ratio = [(r["resolved_size"] / r["declared"], r["weight"]) for r in recs if r["outcome"] == "success"]
    fw = sum(r["weight"] for r in recs if r["outcome"] != "success")
    return succ, ratio, fw


def summarise_records(recs, qs=(0.25, 0.5, 0.75)):
    """recs: result records of one ecosystem. Per stratum and pooled: success share, weighted quantiles with bounds for the
    resolved size and the resolved/declared ratio, extra versions, observed-extrema scenario (labelled)."""
    def block(rs):
        succ, ratio, fw = _stratum_stats(rs)
        tw = sum(r["weight"] for r in rs)
        ns = sum(1 for r in rs if r["outcome"] == "success")
        return {"n_sampled": len(rs), "n_success": ns, "success_share": ns / len(rs) if rs else None,
                "weighted_failure_share": fw / tw if tw else None,
                "extra_versions_total": sum(r.get("extra_versions", 0) for r in rs if r["outcome"] == "success"),
                "resolved_size": {str(q): bounded_quantile(succ, fw, q) for q in qs},
                "ratio": {str(q): bounded_quantile(ratio, fw, q) for q in qs}}
    labels = [s[0] for s in STRATA]
    out = {"pooled": block(recs), "strata": {l: block([r for r in recs if r["stratum"] == l]) for l in labels
                                             if any(r["stratum"] == l for r in recs)}}
    sd = {l: {"succ": [(r["resolved_size"], r["weight"]) for r in recs if r["stratum"] == l and r["outcome"] == "success"],
              "fail_weight": sum(r["weight"] for r in recs if r["stratum"] == l and r["outcome"] != "success")} for l in out["strata"]}
    out["observed_extrema_scenario"] = {str(q): extrema_scenario(sd, q) for q in qs}
    out["resolvers"] = dict(collections.Counter(r.get("resolver") for r in recs if r["outcome"] == "success"))
    out["failure_classes"] = dict(collections.Counter(r.get("failure_class") for r in recs if r["outcome"] != "success"))
    return out


def summarise(outdir):
    res, attempted, succeeded = {}, [], []
    for eco in LOCK_ECOS:
        f = os.path.join(outdir, eco, "results.jsonl")
        if not os.path.exists(f):
            continue
        recs = [json.loads(l) for l in open(f, encoding="utf-8") if l.strip()]
        if not recs:
            continue
        attempted.append(eco)
        res[eco] = summarise_records(recs)
        if res[eco]["pooled"]["n_success"] > 0:
            succeeded.append(eco)
    summ = {"ecosystems_attempted": attempted, "ecosystems_with_successful_resolutions": succeeded, "by_eco": res,
            "claim": "a resolver's outcome under the stated conditions, not installed trees"}
    with open(os.path.join(outdir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summ, fh, indent=1)
    return summ


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sample"); p.add_argument("frame"); p.add_argument("out")
    p = sub.add_parser("pilot"); p.add_argument("eco"); p.add_argument("--sample", required=True)
    p.add_argument("--out"); p.add_argument("--cutoff")
    p = sub.add_parser("resolve"); p.add_argument("eco"); p.add_argument("sample"); p.add_argument("outdir")
    p.add_argument("--cutoff"); p.add_argument("--limit", type=int)
    p = sub.add_parser("summarise"); p.add_argument("outdir")
    a = ap.parse_args(argv)
    if a.cmd == "sample":
        rows = read_csv(a.frame)
        for r in rows:
            r["declared"] = int(r["declared"])
        s = draw_sample(rows)
        with open(a.out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, ["eco", "package", "version", "declared", "stratum", "N_h", "n_h", "weight"])
            w.writeheader()
            w.writerows({k: r[k] for k in w.fieldnames} for r in s)
        print(len(s), "sampled")
    elif a.cmd == "pilot":
        r = pilot(a.eco, read_csv(a.sample), a.cutoff)
        print(json.dumps({k: v for k, v in r.items() if k != "packages"}))
        if a.out:
            json.dump(r, open(a.out, "w"), indent=1)
    elif a.cmd == "resolve":
        run_resolve(a.eco, read_csv(a.sample), a.outdir, a.cutoff, a.limit)
    else:
        s = summarise(a.outdir)
        print("attempted:", s["ecosystems_attempted"], "successful:", s["ecosystems_with_successful_resolutions"])


if __name__ == "__main__":
    main()
