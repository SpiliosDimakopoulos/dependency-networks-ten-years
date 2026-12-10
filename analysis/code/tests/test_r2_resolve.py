import json, math, os, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import r2_resolve as R


def frame():
    rows = []
    sizes = {1: 300, 5: 250, 50: 210, 500: 40, 5000: 7}
    for d, n in sizes.items():
        for i in range(n):
            rows.append({"eco": "npm", "package": f"p{d}_{i:04d}", "version": "1.0.0", "declared": d})
    return rows


def test_strata_and_weights():
    s = R.draw_sample(frame())
    by = {}
    for r in s:
        by.setdefault(r["stratum"], []).append(r)
    assert {k: len(v) for k, v in by.items()} == {"1": 200, "2-10": 200, "11-100": 200, "101-1000": 40, ">1000": 7}
    assert abs(by["1"][0]["weight"] - 1.5) < 1e-12 and by["101-1000"][0]["weight"] == 1.0
    assert abs(sum(r["weight"] for r in s) - 807) < 1e-9  # weights sum to the population
    assert R.draw_sample(frame()) == s  # deterministic (seed 18)
    assert [R.stratum_of(x) for x in (1, 2, 10, 11, 100, 101, 1000, 1001)] == ["1", "2-10", "2-10", "11-100", "11-100", "101-1000", "101-1000", ">1000"]


def test_weighted_quantile_convention():
    p = [(1, 1), (2, 1), (3, 1), (4, 1)]
    assert R.wquantile(p, 0.5) == 2      # smallest v with CDF >= 0.5
    assert R.wquantile(p, 0.25) == 1 and R.wquantile(p, 0.75) == 3 and R.wquantile(p, 1.0) == 4
    assert R.wquantile([(1, 1), (10, 3)], 0.5) == 10
    assert R.wquantile([], 0.5) is None


def test_bounds_and_unidentified():
    succ = [(2, 1), (4, 1), (6, 1), (8, 1)]
    b = R.bounded_quantile(succ, 1.0, 0.5)  # 1 failure of weight 1, total 5
    assert b["successes_only"] == 4 and b["lower"] == 4 and b["upper"] == 6  # lower: 0,2,4,.. cum 3/5>=.5 at 4; upper: 2,4,6.. at 6
    assert b["lower"] <= b["successes_only"] <= b["upper"]
    b = R.bounded_quantile(succ, 5.0, 0.5)  # failure weight 5 > 1 - q of the total -> upper infinite
    assert b["upper"] == "unidentified" and b["lower"] == 0.0
    b = R.bounded_quantile(succ, 2.0, 0.75)
    assert b["upper"] == "unidentified"
    b = R.bounded_quantile(succ, 0.0, 0.5)
    assert b["lower"] == b["successes_only"] == b["upper"] == 4


def test_ratio_bounds_in_summary():
    recs = [{"eco": "npm", "package": f"a{i}", "stratum": "2-10", "declared": 4, "weight": 1.0, "outcome": "success",
             "resolved_size": 2 * (i + 1), "extra_versions": 0, "resolver": "deps.dev"} for i in range(4)]
    recs.append({"eco": "npm", "package": "f", "stratum": "2-10", "declared": 4, "weight": 1.0, "outcome": "failure", "failure_class": "timeout 120 s"})
    s = R.summarise_records(recs)
    q = s["pooled"]["ratio"]["0.5"]
    assert q["lower"] == 1.0 and q["upper"] == 1.5 and s["pooled"]["n_success"] == 4
    assert s["failure_classes"] == {"timeout 120 s": 1}
    ex = s["observed_extrema_scenario"]["0.5"]
    assert ex["low"] == 4 and ex["high"] == 6 and "not a bound" in ex["label"]
    # stratum with failures and no success: no scenario
    recs2 = [{"eco": "npm", "package": "f", "stratum": "1", "declared": 1, "weight": 2.0, "outcome": "failure", "failure_class": "other"}]
    assert R.summarise_records(recs2)["observed_extrema_scenario"]["0.5"] is None
    assert R.summarise_records(recs2)["pooled"]["resolved_size"]["0.5"]["upper"] == "unidentified"


def test_distinct_names_two_versions():
    ents = [("a", "1"), ("a", "2"), ("b", "1"), ("p18root", "0.1.0"), ("pkg", "9"), ("b", "1")]
    assert R.distinct_names(ents, "p18root", "pkg") == (2, 1)


def test_npm_lock_excludes_dev():
    lock = {"lockfileVersion": 3, "packages": {"": {"name": "p18root"},
            "node_modules/pkg": {"version": "1.0.0"}, "node_modules/pkg/node_modules/x": {"version": "2.0.0"},
            "node_modules/@s/y": {"version": "1.1.0"}, "node_modules/devdep": {"version": "3.0.0", "dev": True},
            "node_modules/opt": {"version": "1.0.0", "optional": True}}}
    assert sorted(R.parse_npm_lock(lock)) == [("@s/y", "1.1.0"), ("opt", "1.0.0"), ("pkg", "1.0.0"), ("x", "2.0.0")]
    v1 = {"dependencies": {"a": {"version": "1", "dependencies": {"b": {"version": "2"}, "d": {"version": "3", "dev": True}}}}}
    assert sorted(R.parse_npm_lock(v1)) == [("a", "1"), ("b", "2")]


CARGO_LOCK = '''version = 3
[[package]]
name = "p18root"
version = "0.1.0"
dependencies = [
 "foo",
]
[[package]]
name = "foo"
version = "1.0.0"
dependencies = [
 "bar 0.1.0",
 "bar 0.2.0",
]
[[package]]
name = "bar"
version = "0.1.0"
[[package]]
name = "bar"
version = "0.2.0"
[[package]]
name = "unrelated"
version = "9.9.9"
'''


def test_cargo_lock_and_metadata():
    ents = R.parse_cargo_lock(CARGO_LOCK)
    assert ents == [("bar", "0.1.0"), ("bar", "0.2.0"), ("foo", "1.0.0")]
    assert R.distinct_names(ents, "p18root", "foo") == (1, 1)
    md = {"packages": [{"id": i, "name": n, "version": "1"} for i, n in [("r", "p18root"), ("f", "foo"), ("d", "devd"), ("b", "buildd"), ("n", "norm")]],
          "resolve": {"root": "r", "nodes": [
              {"id": "r", "deps": [{"pkg": "f", "dep_kinds": [{"kind": None}]}]},
              {"id": "f", "deps": [{"pkg": "d", "dep_kinds": [{"kind": "dev"}]}, {"pkg": "b", "dep_kinds": [{"kind": "build"}]},
                                   {"pkg": "n", "dep_kinds": [{"kind": None, "target": None}, {"kind": "dev"}]}]},
              {"id": "d", "deps": []}, {"id": "b", "deps": []}, {"id": "n", "deps": []}]}}
    assert R.parse_cargo_metadata(md) == [("foo", "1"), ("norm", "1")]
    assert R._mini_toml_packages(CARGO_LOCK)[1]["dependencies"] == ["bar 0.1.0", "bar 0.2.0"]


def test_gemfile_and_composer_locks():
    gl = """GEM
  remote: https://rubygems.org/
  specs:
    foo (1.0.0)
      bar (>= 1)
    bar (2.3.4)
    nokogiri (1.15.0-x86_64-linux)

PLATFORMS
  ruby

DEPENDENCIES
  foo (= 1.0.0)
"""
    assert R.parse_gemfile_lock(gl) == [("foo", "1.0.0"), ("bar", "2.3.4"), ("nokogiri", "1.15.0")]
    cl = {"packages": [{"name": "a/b", "version": "1.0"}], "packages-dev": [{"name": "d/e", "version": "2.0"}]}
    assert R.parse_composer_lock(cl) == [("a/b", "1.0")]


def test_failure_classification():
    c = R.classify_failure
    assert c(None, "", timed_out=True) == "timeout 120 s"
    assert c(1, "npm ERR! code E404\nnpm ERR! 404 Not Found - GET https://registry.npmjs.org/zzz") == "not found"
    assert c(1, "npm ERR! code ERESOLVE\nunable to resolve dependency tree") == "resolution conflict"
    assert c(1, "npm ERR! code ENOTFOUND\nnetwork request failed") == "network"
    assert c(101, "error: no matching package named `zzz` found") == "not found"
    assert c(1, "Bundler could not find compatible versions for gem x") == "resolution conflict"
    assert c(1, "segfault") == "other"
    assert c(None, "", http=404) == "not found"
    assert set(R.FAIL_CLASSES) >= {c(1, "x")}


class P:  # fake subprocess result
    def __init__(self, rc, err="", out=""):
        self.returncode, self.stderr, self.stdout = rc, err, out


def test_lock_resolve_retry_once_and_failure(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return P(1, "npm ERR! code E404")
    r = R.lock_resolve("npm", "zzz", "1.0.0", "2025-06-30", run=run)
    assert r["outcome"] == "failure" and r["failure_class"] == "not found" and len(calls) == 2 and r["tries"] == ["not found"] * 2
    assert calls[0] == ["npm", "install", "--package-lock-only", "--ignore-scripts", "--before=2025-06-30"]


def test_lock_resolve_success_with_fake_runner():
    lock = {"packages": {"": {}, "node_modules/pkg": {"version": "1"}, "node_modules/a": {"version": "1"}, "node_modules/a/node_modules/b": {"version": "1"},
                         "node_modules/b": {"version": "2"}}}

    def run(argv, cwd, **kw):
        assert json.load(open(os.path.join(cwd, "package.json")))["dependencies"] == {"pkg": "1"}
        json.dump(lock, open(os.path.join(cwd, "package-lock.json"), "w"))
        return P(0)
    r = R.lock_resolve("npm", "pkg", "1", None, run=run)
    assert r["outcome"] == "success" and r["resolved_size"] == 2 and r["extra_versions"] == 1 and r["tries"] == ["ok"]


def test_depsdev_interpretation_and_retry():
    g = {"nodes": [{"versionKey": {"name": "pkg", "version": "1"}, "relation": "SELF"},
                   {"versionKey": {"name": "a", "version": "1"}}, {"versionKey": {"name": "a", "version": "2"}},
                   {"versionKey": {"name": "b", "version": "1"}}], "edges": []}
    seq = [(503, "x"), (200, json.dumps(g))]
    dd = R.DepsDev(pause=0, opener=lambda u: seq.pop(0), sleep=lambda s: None)
    r = dd.dependencies("npm", "@s/pkg", "1")
    assert r["outcome"] == "success" and r["resolved_size"] == 2 and r["extra_versions"] == 1 and r["tries"] == ["other", "ok"]
    dd = R.DepsDev(pause=0, opener=lambda u: (404, "{}"), sleep=lambda s: None)
    assert dd.dependencies("cargo", "x", "1")["outcome"] == "not covered"


def test_commands_and_root(tmp_path):
    assert R.lock_commands("packagist")[0][:3] == ["composer", "update", "--no-install"]
    assert R.lock_commands("rubygems") == [["bundle", "lock"]]
    R.root_project("cargo", "foo", "1.2.3", str(tmp_path))
    assert '"foo" = "=1.2.3"' in (tmp_path / "Cargo.toml").read_text()
