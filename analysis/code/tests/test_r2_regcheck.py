import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import r2_regcheck as G


def mock(table):
    """table: url substring -> (status, body); first match wins."""
    def f(url):
        for k, v in table.items():
            if k in url:
                return v[0], v[1] if isinstance(v[1], str) else json.dumps(v[1])
        return 404, ""
    return f


def test_cargo():
    body = {"versions": [{"num": "1.0.0", "yanked": False}, {"num": "1.0.1", "yanked": True}]}
    f = mock({"crates.io": (200, body)})
    assert G.classify("cargo", "x", "1.0.0", f)["class"] == "present"
    assert G.classify("cargo", "x", "1.0.1", f)["class"] == "yanked or unlisted"
    assert G.classify("cargo", "x", "9", f)["class"] == "deleted"
    r = G.classify("cargo", "x", "1.0.0", mock({"crates.io": (404, "")}))
    assert r["class"] == "not found, cause unknown" and r["codes"][0][1] == 404
    assert G.classify("cargo", "x", "1.0.0", mock({"crates.io": (500, "")}))["class"] == "not found, cause unknown"


def test_npm():
    j = {"versions": {"1.0.0": {}, "1.1.0": {"deprecated": "old"}}, "time": {"1.0.0": "t", "1.1.0": "t", "1.2.0": "t"}}
    f = mock({"registry.npmjs.org": (200, j)})
    assert G.classify("npm", "@s/p", "1.1.0", f)["class"] == "present"
    assert G.classify("npm", "@s/p", "1.2.0", f)["class"] == "deleted"
    assert G.classify("npm", "@s/p", "7.0.0", f)["class"] == "not found, cause unknown"
    assert G.classify("npm", "p", "1.0.0", mock({}))["class"] == "not found, cause unknown"


def test_nuget():
    leaf = {"catalogEntry": "https://api.nuget.org/v3/catalog0/x.json"}
    f = mock({"registration5": (200, leaf), "catalog0": (200, {"listed": False})})
    assert G.classify("nuget", "Foo", "1.0", f)["class"] == "yanked or unlisted"
    f = mock({"registration5": (200, {"catalogEntry": {"listed": True}})})
    assert G.classify("nuget", "Foo", "1.0", f)["class"] == "present"
    f = mock({"registration5": (404, ""), "flatcontainer": (200, {"versions": []})})
    assert G.classify("nuget", "Foo", "1.0", f)["class"] == "deleted"
    assert G.classify("nuget", "Foo", "1.0", mock({}))["class"] == "not found, cause unknown"


def test_rubygems_packagist():
    assert G.classify("rubygems", "r", "1", mock({"/api/v2/": (200, {"yanked": False})}))["class"] == "present"
    assert G.classify("rubygems", "r", "1", mock({"/api/v2/": (200, {"yanked": True})}))["class"] == "yanked or unlisted"
    assert G.classify("rubygems", "r", "1", mock({"/api/v1/gems/": (200, {})}))["class"] == "yanked or unlisted"
    assert G.classify("rubygems", "r", "1", mock({}))["class"] == "not found, cause unknown"
    p = {"packages": {"a/b": [{"version": "v1.0.0", "version_normalized": "1.0.0.0"}]}}
    assert G.classify("packagist", "a/b", "1.0.0.0", mock({"p2/": (200, p)}))["class"] == "present"
    assert G.classify("packagist", "a/b", "2.0.0", mock({"p2/": (200, p)}))["class"] == "deleted"


def test_cran_cpan():
    cur = mock({"/src/contrib/Archive/": (404, ""), "/src/contrib/x_1.tar.gz": (200, "")})
    assert G.classify("cran", "x", "1", cur)["class"] == "present"
    arch = mock({"Archive/x/x_1.tar.gz": (200, ""), "web/packages": (200, "")})
    assert G.classify("cran", "x", "1", arch)["class"] == "present"
    gone = mock({"Archive/x/x_1.tar.gz": (200, ""), "web/packages": (404, "")})
    assert G.classify("cran", "x", "1", gone)["class"] == "yanked or unlisted"
    assert G.classify("cran", "x", "1", mock({}))["class"] == "deleted"
    h = lambda s: {"hits": {"hits": [{"fields": {"status": s}}]}}
    assert G.classify("cpan", "D", "1", mock({"metacpan": (200, h(["latest"]))}))["class"] == "present"
    assert G.classify("cpan", "D", "1", mock({"metacpan": (200, h("backpan"))}))["class"] == "yanked or unlisted"
    assert G.classify("cpan", "D", "1", mock({"metacpan": (200, {"hits": {"hits": []}})}))["class"] == "deleted"


def test_verify_endpoints():
    body = {"versions": [{"num": "1", "yanked": False}, {"num": "2", "yanked": True}]}
    known = {"cargo": {"present": ("x", "1"), "yanked": ("x", "2"), "deleted": ("x", "3")}}
    r = G.verify_endpoint("cargo", known, mock({"crates.io": (200, body)}))
    assert r["checkable"] and all(c["ok"] for c in r["cases"].values())
    # an endpoint that calls everything present does not separate
    flat = {"versions": [{"num": v, "yanked": False} for v in "123"]}
    assert not G.verify_endpoint("cargo", known, mock({"crates.io": (200, flat)}))["checkable"]
    # only a present case: nothing separated
    only = {"cargo": {"present": ("x", "1"), "yanked": None, "deleted": None}}
    assert not G.verify_endpoint("cargo", only, mock({"crates.io": (200, body)}))["checkable"]


def test_frame_and_check():
    rows = [{"eco": e, "package": f"p{i}", "version": "1", "t": f"{y}-05-01"} for e in ("npm", "cargo") for i, y in
            enumerate([2011, 2012, 2014, 2016, 2017] * 60)]
    fr = G.draw_frame(rows)
    assert len([r for r in fr if r["eco"] == "npm"]) == 100 and all("2012" <= r["t"][:4] <= "2016" for r in fr)
    assert G.draw_frame(rows) == fr
    f = mock({"crates.io": (200, {"versions": [{"num": "1", "yanked": False}]})})
    res = G.check(fr, {"cargo": {"checkable": True}}, f)
    assert res["by_eco"]["cargo"]["classes"]["present"] == 100 and "npm" in res["not_checkable"]
    assert all(i["codes"] for i in res["items"])
    assert set(G.KNOWN) == set(G.ECOS) == set(G.POLICY)
