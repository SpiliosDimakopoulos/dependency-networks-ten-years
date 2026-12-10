"""Amendment R1.B: resolved dependency graphs from deps.dev for the resolved sample (npm and Cargo only, R1.0).

usage: python r1_depsdev.py [npm cargo]
Reads out/s2xe/<eco>.sample.json (r1x.resolved_frame: the 200 drawn dependent packages and the release the 2025-06 snapshot
uses), queries GET https://api.deps.dev/v3/systems/{NPM|CARGO}/packages/<name>/versions/<version>:dependencies once per
package (one retry after 10 s on an error; HTTP 404 = "not found"), keeps every raw response in out/r1/depsdev/<eco>/, and
writes out/r1/depsdev_<eco>.json: per package the outcome, N_res (resolved nodes minus the package itself), D_res (largest
shortest-path distance from the root over the returned edges) and the resolved names (root name excluded). deps.dev resolves
with its own resolver as of its crawl; the query time (UTC) is recorded. The comparison with the declared side is in results.
"""
import collections, json, os, sys, time, urllib.error, urllib.parse, urllib.request

OUT = os.environ.get("P18_OUT", "out")
API = "https://api.deps.dev/v3/systems/{sys}/packages/{name}/versions/{ver}:dependencies"
SYSTEM = {"npm": "NPM", "cargo": "CARGO"}
UA = "p18-research-script"
PAUSE = 0.2  # at most 5 requests per second


def fetch(url):
    """-> (outcome, http status, body text)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return "resolved", r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        return ("not found" if e.code == 404 else "error"), e.code, body
    except Exception as e:  # network errors, timeouts
        return "error", None, repr(e)


def measures(g, root_name):
    """N_res, D_res and resolved names from a deps.dev dependency graph (node 0 is the root, relation SELF)."""
    nodes, edges = g.get("nodes", []), g.get("edges", [])
    roots = [i for i, n in enumerate(nodes) if n.get("relation") == "SELF"] or [0]
    adj = collections.defaultdict(list)
    for e in edges:
        adj[e.get("fromNode", 0)].append(e.get("toNode", 0))
    dist, q = {roots[0]: 0}, collections.deque([roots[0]])
    while q:
        u = q.popleft()
        for v in adj[u]:
            if v not in dist:
                dist[v] = dist[u] + 1
                q.append(v)
    names = sorted({n["versionKey"]["name"] for i, n in enumerate(nodes) if i not in roots} - {root_name})
    return {"n_res": len(nodes) - len(roots), "d_res": max(dist.values()), "unreached_nodes": len(nodes) - len(dist),
            "names": names, "node_errors": sum(1 for n in nodes if n.get("errors"))}


def attempt(url, name):
    """One query, validated: "resolved" only for a parseable graph with nodes, a root and no API error object; a response
    that fails validation counts as an error (and gets the one retry)."""
    when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    outcome, code, body = fetch(url)
    r = {"outcome": outcome, "http": code, "query_utc": when}
    if outcome == "resolved":
        try:
            g = json.loads(body)
            if not isinstance(g, dict) or g.get("error"):
                raise ValueError(f"API error object: {g.get('error') if isinstance(g, dict) else type(g).__name__}")
            if not g.get("nodes"):
                raise ValueError("no nodes in the resolved graph")
            r.update(measures(g, name))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            r["outcome"], r["invalid"] = "error", repr(e)
    return r, body


def run(eco):
    fin = f"{OUT}/r1/depsdev_{eco}.json"
    if os.path.exists(fin):  # R1.B: queried once; a rerun of the driver never repeats the session's queries
        print(eco, "already queried:", fin, flush=True)
        return
    fr = json.load(open(f"{OUT}/s2xe/{eco}.sample.json"))
    raw = f"{OUT}/r1/depsdev/{eco}"
    os.makedirs(raw, exist_ok=True)
    res = []
    for k, s in enumerate(fr["sample"]):
        url = API.format(sys=SYSTEM[eco], name=urllib.parse.quote(s["name"], safe=""),
                         ver=urllib.parse.quote(s["version"], safe=""))
        tries = [attempt(url, s["name"])]
        if tries[0][0]["outcome"] == "error":  # one retry after 10 s; both attempts are kept
            time.sleep(10)
            tries.append(attempt(url, s["name"]))
        with open(f"{raw}/{k:03d}.json", "w", encoding="utf-8") as fh:
            json.dump({"url": url, "name": s["name"], "version": s["version"],
                       "attempts": [{"query_utc": a["query_utc"], "http": a["http"], "body": b} for a, b in tries]}, fh)
        r = {"name": s["name"], "version": s["version"], "tries": len(tries), **tries[-1][0]}
        if len(tries) == 2:
            r["first_attempt"] = {k_: v for k_, v in tries[0][0].items() if k_ != "names"}
        res.append(r)
        time.sleep(PAUSE)
    counts = collections.Counter(r["outcome"] for r in res)
    json.dump({"eco": eco, "snapshot": fr.get("snapshot"), "n_dependent": fr.get("n_dependent"), "api": API,
               "resolver": "deps.dev, its own resolution as of its crawl", "counts": dict(counts), "packages": res},
              open(fin + ".part", "w"), indent=0)
    os.replace(fin + ".part", fin)
    print(eco, dict(counts), flush=True)


if __name__ == "__main__":
    missing = []
    for e in (sys.argv[1:] or ["npm", "cargo"]):
        if os.path.exists(f"{OUT}/s2xe/{e}.sample.json"):
            run(e)
        else:
            print("no sample for", e, flush=True)
            missing.append(e)
    sys.exit(2 if missing else 0)
