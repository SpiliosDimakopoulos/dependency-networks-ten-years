"""Tests of r2_export.py on a tiny synthetic S2 (no network, no Docker, seconds). usage: python -m pytest -q tests/test_r2_export.py"""
import json, os, sys
import pandas as pd
import pytest

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("igraph")
HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)
import r2_export as X
import p18lib as L

DATES = ["2016-01-01", "2016-03-01", "2016-06-01", "2016-09-01", "2017-01-01"]


def make_s2(root, drop_isolated=False):
    """cran: a->b, a (new release at 2016-05) -> c; t1,t2 tied at 2016-02-10 (t depends on x in 1.0, on y in 1.1);
    r 'removed' (depended on by b); iso isolated; dup listed twice; optional edge b->iso."""
    pq = root / "pq"
    pq.mkdir(parents=True, exist_ok=True)
    P = [("1", "a", None), ("2", "b", None), ("3", "c", None), ("4", "t", None), ("5", "x", None), ("6", "y", None),
         ("7", "r", "removed"), ("8", "iso", None), ("9", "dup", "deprecated"), ("10", "ghost", None)]
    if drop_isolated:
        P = [p for p in P if p[1] != "iso"]
    V = [("11", "1", "1.0", "2015-01-05 00:00:00 UTC"), ("12", "1", "2.0", "2016-05-10 12:00:00 UTC"),
         ("13", "2", "1.0", "2015-06-01 00:00:00 UTC"), ("14", "3", "1.0", "2015-07-01 00:00:00 UTC"),
         ("15", "4", "1.0", "2016-02-10 08:00:00 UTC"), ("16", "4", "1.1", "2016-02-10 08:00:00 UTC"),
         ("17", "5", "1.0", "2015-02-01 00:00:00 UTC"), ("18", "6", "1.0", "2015-02-01 00:00:00 UTC"),
         ("19", "7", "1.0", "2015-03-01 00:00:00 UTC"), ("20", "8", "1.0", "2016-01-01 00:00:00 UTC"),
         ("21", "9", "1.0", "2016-02-01 00:00:00 UTC"), ("22", "9", "1.0", "2016-02-01 00:00:00 UTC"),
         ("23", "10", "1.0", "1970-01-01 00:00:00 UTC")]  # pre-1980: cleaned away
    if drop_isolated:
        V = [v for v in V if v[1] != "8"]
    D = [("11", "b", "imports", "f"), ("12", "c", "imports", "f"), ("13", "r", "imports", "f"),
         ("13", "iso", "imports", "t"), ("15", "x", "imports", "f"), ("16", "y", "imports", "f"),
         ("21", "a", "imports", "f"), ("11", "b", "suggests", "f"), ("14", "nonexistent", "imports", "f")]
    if drop_isolated:
        D = [d for d in D if d[1] != "iso"]
    con = duckdb.connect()
    con.register("p", pd.DataFrame({"id": [p[0] for p in P], "registry_id": "cran", "name": [p[1] for p in P],
                                    "ecosystem": "cran", "status": [p[2] for p in P], "created_at": None,
                                    "versions_count": None, "eco": "cran"}))
    con.register("v", pd.DataFrame({"id": [v[0] for v in V], "package_id": [v[1] for v in V], "number": [v[2] for v in V],
                                    "published_at": [v[3] for v in V], "status": None, "created_at": None, "eco": "cran"}))
    con.register("d", pd.DataFrame({"id": [str(i) for i in range(len(D))], "package_id": None,
                                    "version_id": [d[0] for d in D], "package_name": [d[1] for d in D], "ecosystem": "cran",
                                    "kind": [d[2] for d in D], "optional": [d[3] for d in D], "requirements": ""}))
    for t, n in (("p", "packages"), ("v", "versions"), ("d", "deps")):
        con.execute(f"COPY {t} TO '{pq}/s2_{n}.parquet'")
    return str(pq)


def server_side(pq, config, dates):
    """What the server computes: p18lib Snapshots on the S2 parquet with the config's source switches; the hash of vertex
    names and edge names. s2xro = packages with status removed/unpublished excluded (coalesce: NULL status stays)."""
    kinds = json.load(open(os.path.join(CODE, "kinds_s2.json")))
    s = L.Source("s2", pq, con=duckdb.connect(), kinds=kinds, no_optional=config in ("s2xo", "s2xro"),
                 exclude_sql="coalesce(pstatus, '') IN ('removed', 'unpublished')" if config == "s2xro" else None)
    c = s.load("cran")
    names = dict(c.execute("SELECT pid, package FROM pk").fetchall())
    ds = pd.DatetimeIndex(pd.date_range("2012-01-01", "2017-01-01", freq="MS"))
    sn = L.Snapshots(c, ds)
    out = {}
    for d in dates:
        g, ec = sn.graph(list(ds).index(pd.Timestamp(d)))
        V = [names[p] for p in g.vs["pid"]]
        E = [(V[e.source], V[e.target]) for e in g.es]
        out[d] = (X.snapshot_hash(V, E), {"vcount": len(V), "ecount": ec, "edges": len(E)})
    return out


def server_json(pq):
    H, Vv = {}, {}
    for cfg in X.CONFIGS:
        r = server_side(pq, cfg, DATES)
        H[cfg] = {"cran": {d: h for d, (h, _) in r.items()}}
        Vv[cfg] = {"cran": {d: n for d, (_, n) in r.items()}}
    return {"hashes": H, "values": Vv}


def test_snapshot_hash_properties():
    h = X.snapshot_hash(["a", "b", "iso"], [("a", "b")])
    assert h == X.snapshot_hash(["iso", "b", "a", "a"], [("a", "b"), ("a", "b")])  # order and duplicates do not matter
    assert h != X.snapshot_hash(["a", "b"], [("a", "b")])  # isolated vertex counts
    assert h != X.snapshot_hash(["a", "b", "iso"], [("b", "a")])  # edge direction counts
    assert X.snapshot_hash(["ab", "c"], []) != X.snapshot_hash(["a", "bc"], [])  # no separator ambiguity


@pytest.fixture(scope="module")
def deposit(tmp_path_factory):
    root = tmp_path_factory.mktemp("s2")
    pq = make_s2(root)
    out = root / "deposit"
    man = X.export(str(out), pq=pq, ecos=["cran"], split_rows=5)  # tiny split: exercises the part files
    return root, pq, out, man


def test_export_layout_and_cleaning(deposit):
    root, pq, out, man = deposit
    f = man["ecosystems"]["cran"]["files"]
    assert any(x["path"].startswith("cran/deps.part-") for x in f)  # split
    assert all(len(x["sha256"]) == 64 for x in f)
    con = duckdb.connect()
    pk = con.execute(f"SELECT name, status, has_optional_deps FROM '{out}/cran/packages.parquet'").df()
    assert "iso" in set(pk.name) and "ghost" not in set(pk.name)  # isolated kept, pre-1980 package gone
    assert pk.set_index("name").loc["b", "has_optional_deps"]
    rel = con.execute(f"SELECT * FROM read_parquet('{out}/cran/releases.part-*.parquet') WHERE package_id = '4' ORDER BY tie_order").df()
    assert list(rel.version) == ["1.0", "1.1"] and list(rel.tie_order) == [0, 1]  # version order = frozen tie order
    cols = set(con.execute(f"SELECT * FROM read_parquet('{out}/cran/releases.part-*.parquet')").df().columns)
    assert {"release_id", "package_id", "version", "published", "status", "tie_order"} <= cols
    dp = con.execute(f"SELECT * FROM read_parquet('{out}/cran/deps.part-*.parquet')").df()
    assert set(dp.kind) == {"imports"} and "nonexistent" not in set(dp.dependency)  # kinds filter, unknown target gone
    assert len(dp[dp.release_id.isin(["21", "22"])]) == 2 * 2  # duplicated (package, version): rows multiplied as in p18lib


def test_round_trip_identical_hashes_and_values(deposit):
    root, pq, out, man = deposit
    S = server_json(pq)
    rep = X.rebuild(str(out), S)
    assert rep["passed"], rep
    assert rep["checked_hashes"] == 3 * len(DATES) and rep["checked_values"] == 3 * len(DATES) * 3
    # the three configurations really differ (otherwise the test proves nothing)
    assert S["hashes"]["s2x"]["cran"]["2017-01-01"] != S["hashes"]["s2xo"]["cran"]["2017-01-01"]
    assert S["hashes"]["s2xo"]["cran"]["2017-01-01"] != S["hashes"]["s2xro"]["cran"]["2017-01-01"]
    # tie order: the tied release with the highest version is the latest
    V, E, _ = X.Deposit(str(out), "cran").snapshot("s2x", "2016-06-01")
    assert ("t", "y") in E and ("t", "x") not in E and ("a", "c") in E and ("a", "b") not in E


def test_hash_changes_when_isolated_package_dropped(deposit, tmp_path):
    root, pq, out, man = deposit
    S = server_json(pq)
    pq2 = make_s2(tmp_path, drop_isolated=True)
    out2 = tmp_path / "deposit2"
    X.export(str(out2), pq=pq2, ecos=["cran"])
    rep = X.rebuild(str(out2), S)
    assert not rep["passed"]
    bad = {(m["config"], m["date"]) for m in rep["hash_mismatches"]}
    assert ("s2x", "2017-01-01") in bad  # the isolated package is a vertex at 2017


def test_value_mismatch_detected(deposit):
    root, pq, out, man = deposit
    S = server_json(pq)
    S["values"]["s2x"]["cran"]["2017-01-01"]["vcount"] += 1
    rep = X.rebuild(str(out), S)
    assert not rep["passed"] and not rep["hash_mismatches"] and len(rep["value_mismatches"]) == 1
    S = server_json(pq)
    S["recomputed"] = {"cell.a": 3, "cell.f": 0.1 + 0.2}
    assert X.rebuild(str(out), S, recomputed={"cell.a": 3, "cell.f": 0.3})["passed"]  # float within 1e-12
    assert not X.rebuild(str(out), S, recomputed={"cell.a": 4, "cell.f": 0.3})["passed"]  # count must be exact


def test_reconstruct_pq_reproduces_server_hashes(deposit, tmp_path):
    root, pq, out, man = deposit
    pq2 = X.reconstruct_pq(str(out), str(tmp_path / "pq2"))
    a, b = server_side(pq, "s2xo", DATES), server_side(pq2, "s2xo", DATES)
    assert a == b


def test_hash_dates():
    d = X.hash_dates()
    assert d[0] == "2012-01-01" and "2017-01-01" in d and "2025-01-01" in d and "2025-06-01" not in d
    assert "2025-06-01" in X.hash_dates(extra=("2017-01-01", "2025-06-01"))


def test_release_check_fails_when_a_required_result_is_missing(deposit):
    root, pq, out, man = deposit
    dates = X.hash_dates(last="2017-01-01")
    H, Vv = {}, {}
    for cfg in X.CONFIGS:
        r = server_side(pq, cfg, dates)
        H[cfg] = {"cran": {d: h for d, (h, _) in r.items()}}
        Vv[cfg] = {"cran": {d: n for d, (_, n) in r.items()}}
    S = {"hashes": H, "values": Vv, "recomputed": {"cell.a": 3}}
    req = {"ecos": ["cran"], "post": {"cran": "2017-01-01"}, "grid_end": "2017-01-01", "s2_contract": False}   # hash part only
    ok = X.rebuild(str(out), S, recomputed={"cell.a": 3}, require=req)
    assert ok["passed"] and ok["strict"], ok
    # (a) no rebuilt recomputed numbers: test (2) was not run
    assert not X.rebuild(str(out), S, require=req)["passed"]
    # (b) the server wrote no recomputed S2-only numbers
    S2 = dict(S); S2.pop("recomputed")
    assert not X.rebuild(str(out), S2, recomputed={}, require=req)["passed"]
    # (c) a required ecosystem has no hashes (e.g. its s2xro run failed), (d) a configuration is absent, (e) a date is absent
    assert not X.rebuild(str(out), S, recomputed={"cell.a": 3}, require=dict(req, ecos=["cran", "npm"]))["passed"]
    S3 = json.loads(json.dumps(S)); S3["hashes"].pop("s2xro")
    assert not X.rebuild(str(out), S3, recomputed={"cell.a": 3}, require=req)["passed"]
    S4 = json.loads(json.dumps(S)); S4["hashes"]["s2xo"]["cran"].pop("2016-01-01")
    r = X.rebuild(str(out), S4, recomputed={"cell.a": 3}, require=req)
    assert not r["passed"] and any("2016-01-01" in m for m in r["missing"])
    # (f) the recomputed numbers of the rebuild differ or lack a label
    assert not X.rebuild(str(out), S, recomputed={"cell.a": 4}, require=req)["passed"]
    assert not X.rebuild(str(out), S, recomputed={}, require=req)["passed"]


def test_s2_only_values_same_on_both_sides(tmp_path):
    (tmp_path / "s2xo").mkdir(); (tmp_path / "s2xro").mkdir()
    d = {"months": {"2017-01": {"vcount": 3, "ecount": 4, "gini_in": 0.5, "describe": {"x": 1}}},
         "r2": {"share_above_80_in": {"2017-01": 0.25}, "snapshot_hash": {"2017-01": {"sha256": "x"}}, "f14": {"pre": {"n": 2}}}}
    (tmp_path / "s2xo" / "cran.json").write_text(json.dumps(d))
    R = {"cells": {"F1:cran": {"windows": {"s2xo": {"pre": {"kind": "value", "value": 0.5}}, "rgx": {"pre": {"value": 9}}},
                               "class": "holds", "mode": "inferential"}}}
    v = X.s2_only_values(R, str(tmp_path), ["cran"])
    assert v["cell.F1:cran.s2xo.pre.value"] == 0.5 and v["cell.F1:cran.class"] == "holds"
    assert v["s2xo.cran.months.2017-01.gini_in"] == 0.5 and v["s2xo.cran.r2.share_above_80_in.2017-01"] == 0.25
    assert not any("rgx" in k or "snapshot_hash" in k or "describe" in k for k in v)       # S2-only, deterministic keys
    assert v == X.s2_only_values(R, str(tmp_path), ["cran"])


def _strict_server(pq, extra=("2016-06-01",)):
    """Server file with every date of the frozen schedule (grid 2012-01..2017-01, step 12, + the post date 2016-06)."""
    dates = sorted(set(X.hash_dates(last="2017-01-01")) | set(extra))
    H, Vv = {}, {}
    for cfg in X.CONFIGS:
        r = server_side(pq, cfg, dates)
        H[cfg] = {"cran": {d: h for d, (h, _) in r.items()}}
        Vv[cfg] = {"cran": {d: n for d, (_, n) in r.items()}}
    return {"hashes": H, "values": Vv, "recomputed": {"cell.a": 3}}


STRICT = {"ecos": ["cran"], "post": {"cran": "2016-06-01"}, "grid_end": "2017-01-01", "s2_contract": False}


def test_required_dates_are_independent_of_the_submitted_hashes(deposit):
    """Codex hard 1: the required dates came from the submitted hashes' own min/max."""
    root, pq, out, man = deposit
    dep = X.Deposit(str(out), "cran")
    assert dep.first_date("s2x") == "2015-02-01"                       # first release 2015-01-05 -> first snapshot month
    need = X.required_dates("2015-02-01", "2016-06-01", grid=("2012-01-01", "2017-01-01"))
    assert need == ["2016-01-01", "2016-06-01", "2017-01-01"]          # grid 12th months from the grid start, post, pre = last
    assert X.required_dates("2012-01-01", "2025-06-01")[0] == "2012-01-01"
    assert X.post_snapshot_of("2025-03-31 23:59:59") == "2025-04-01" and X.post_snapshot_of("2025-06-30") == "2025-06-01"
    S = _strict_server(pq)
    ok = X.rebuild(str(out), S, recomputed={"cell.a": 3}, require=STRICT)
    assert ok["passed"], ok
    # (1) first required date, (2) last (= pre) date, (3) the post date, (4) a grid date: each dropped from every submitted file
    for gone in ("2016-01-01", "2017-01-01", "2016-06-01"):
        S1 = json.loads(json.dumps(S))
        for cfg in X.CONFIGS:
            S1["hashes"][cfg]["cran"].pop(gone)
        r = X.rebuild(str(out), S1, recomputed={"cell.a": 3}, require=STRICT)
        assert not r["passed"] and any(gone in m for m in r["missing"]), (gone, r["missing"])
    # (5) the whole prefix and the post date gone: only the final hash is submitted (the old code derived the range from it)
    S2 = json.loads(json.dumps(S))
    for cfg in X.CONFIGS:
        S2["hashes"][cfg]["cran"] = {"2017-01-01": S["hashes"][cfg]["cran"]["2017-01-01"]}
    assert not X.rebuild(str(out), S2, recomputed={"cell.a": 3}, require=STRICT)["passed"]
    # (6) the post dates were not supplied at all
    assert not X.rebuild(str(out), S, recomputed={"cell.a": 3}, require=dict(STRICT, post=None))["passed"]


def test_values_required_with_all_three_keys_for_every_date(deposit):
    root, pq, out, man = deposit
    S = _strict_server(pq)
    # one date's values of one configuration deleted: the other dates still have values (the old check only wanted one nonempty dict)
    S1 = json.loads(json.dumps(S)); S1["values"]["s2xo"]["cran"].pop("2016-01-01")
    r = X.rebuild(str(out), S1, recomputed={"cell.a": 3}, require=STRICT)
    assert not r["passed"] and any("values" in m and "2016-01-01" in m for m in r["missing"])
    for key in X.COUNT_KEYS:
        S2 = json.loads(json.dumps(S)); S2["values"]["s2x"]["cran"]["2017-01-01"].pop(key)
        r = X.rebuild(str(out), S2, recomputed={"cell.a": 3}, require=STRICT)
        assert not r["passed"] and any(key not in S2["values"]["s2x"]["cran"]["2017-01-01"] and "2017-01-01" in m for m in r["missing"])


# ------------------------------------------------------------------------------------------------ S2-only contract
def make_s2_outputs(tmp, ecos=("cran",), grid=X.GRID):
    """A complete synthetic results/r2.json + out/<cfg>/<eco>.json that satisfies the contract (every ledger cell of `ecos`)."""
    ledger = json.load(open(os.path.join(CODE, "r2_claims.json"), encoding="utf8"))
    import results_r2 as RR
    months = [d.strftime("%Y-%m") for d in pd.date_range(*grid, freq="MS")]
    cells = {}
    for c in ledger["cells"]:
        if c["ecosystem"] in ecos:
            w = {"s2xo": {"pre": {"kind": "value", "value": 0.5}, "post": {"kind": "value", "value": 0.6}}}
            if c["eligible"]:
                w["s2xro"] = {"pre": {"kind": "value", "value": 0.4}, "post": {"kind": "missing", "reason": "x"}}
            cells[c["cell"]] = {"windows": w, "class": "holds", "mode": "inferential"}
    series = {f"{e}|{m}": {"testable": False, "reason": "no non-zero value", "p": None, "p_holm": None, "holm_rejected": False}
              for e in ecos for m, _, _ in RR.BREAK_SERIES}
    R = {"cells": cells, "comparisons": {"taken_down": {}, "scale": {}}, "flagged_ecosystems": [],
         "breaks": {"B": 99, "series": series, "m_testable": 0}}
    for cfg in X.S2_CFGS:
        os.makedirs(os.path.join(tmp, cfg), exist_ok=True)
        for e in ecos:
            mo = {}
            for m in months:
                g = {"vcount": 3, "ecount": 2}
                g.update({k: 1 for k in X.MONTH_NONEMPTY})
                g.update({k: 1 for k in X.MONTH_TR})
                mo[m] = g
            r2 = {k: {"2017-01": {"1": 0.5}} for k in X.R2_REQUIRED}
            json.dump({"months": mo, "r2": r2}, open(os.path.join(tmp, cfg, f"{e}.json"), "w"))
    return R


def test_s2_contract_complete_and_every_gap_fails(tmp_path):
    """Codex hard 2: a missing per-ecosystem file, month, measure, cell or break block was silently skipped on both sides."""
    tmp = str(tmp_path)
    R = make_s2_outputs(tmp)
    v = X.s2_only_values(R, tmp, ["cran"], strict=True)
    assert X.contract_missing(v, ["cran"]) == [] and v["breaks.B"] == 99
    assert any(k.startswith("breaks.series.cran|ecount") for k in v)              # the break block is extracted
    # a required ecosystem whose outputs do not exist at all fails on both sides
    with pytest.raises(ValueError):
        X.s2_only_values(R, tmp, ["cran", "npm"], strict=True)
    assert any(l.startswith("s2xo.npm.months") for l in X.contract_missing(v, ["cran", "npm"]))
    # a deleted file, month key, measure key, ledger cell, break series, the whole break block each fail
    def broken(mutate):
        w = json.loads(json.dumps(v)) if False else dict(v)
        mutate(w)
        return X.contract_missing(w, ["cran"])
    assert broken(lambda w: [w.pop(k) for k in [k for k in w if k.startswith("s2xro.cran.months.2013-05")]])
    assert broken(lambda w: w.pop("s2xo.cran.months.2025-06.ecount"))
    assert broken(lambda w: w.pop("s2xo.cran.months.2017-01.tr_ratio"))
    assert broken(lambda w: w.pop("s2xo.cran.months.2020-03.gini_in", None) or w.pop("s2xo.cran.months.2020-03.x_index_in"))
    assert broken(lambda w: [w.pop(k) for k in [k for k in w if k.startswith("s2xro.cran.r2.depth_ge")]])
    ck = sorted({k.split(".")[1] for k in v if k.startswith("cell.")})[0]
    assert broken(lambda w: w.pop(f"cell.{ck}.class"))
    assert broken(lambda w: [w.pop(k) for k in [k for k in w if k.startswith(f"cell.{ck}.s2xo.")]])
    assert broken(lambda w: w.pop("breaks.series.cran|x_index_in.p"))
    for k in X.BREAK_KEYS:                                                     # Holm decision and adjusted p are required too
        assert broken(lambda w: w.pop(f"breaks.series.cran|ecount.{k}"))
    for wn in X.WINDOWS:                                                       # one window of one cell: other windows still present
        assert broken(lambda w: w.pop(f"cell.{ck}.s2xo.{wn}.kind"))
    assert broken(lambda w: w.__setitem__("s2xo.cran.months.2015-07.vcount", None))          # null count
    assert broken(lambda w: w.__setitem__("s2xro.cran.months.2015-07.ecount", None))
    assert any("frame_sha256" in m and "cargo" in m for m in X.contract_missing(v, ["cran", "cargo"]))   # frame identity required
    assert broken(lambda w: [w.pop(k) for k in [k for k in w if k.startswith("breaks")]])
    # a flagged ecosystem keeps its per-ecosystem contract (computed) but has no break series
    w = dict(v)
    for k in [k for k in w if k.startswith("breaks.series.cran")]:
        w.pop(k)
    assert X.contract_missing(w, ["cran"])
    w["flagged_ecosystems[0]"] = "cran"
    assert X.contract_missing(w, ["cran"]) == []
    # the CLI-side strict call raises on a missing month of the file itself
    d = json.load(open(os.path.join(tmp, "s2xo", "cran.json")))
    d["months"].pop("2014-02")
    json.dump(d, open(os.path.join(tmp, "s2xo", "cran.json"), "w"))
    with pytest.raises(ValueError):
        X.s2_only_values(R, tmp, ["cran"], strict=True)
    assert X.s2_only_values(R, tmp, ["cran"])                                     # lenient (unit tests) still works


def test_breaks_block_is_compared(tmp_path):
    tmp = str(tmp_path)
    R = make_s2_outputs(tmp)
    a = X.s2_only_values(R, tmp, ["cran"], strict=True)
    R["breaks"]["series"]["cran|ecount"].update({"testable": True, "p": 0.01, "p_holm": 0.02, "holm_rejected": True})
    b = X.s2_only_values(R, tmp, ["cran"], strict=True)
    assert {m["label"] for m in X.compare_values(a, b)} >= {"breaks.series.cran|ecount.p", "breaks.series.cran|ecount.holm_rejected"}


def test_rebuild_strict_validates_both_sides_against_the_contract(deposit, tmp_path):
    root, pq, out, man = deposit
    S = _strict_server(pq)
    req = dict(STRICT, s2_contract=True)
    r = X.rebuild(str(out), S, recomputed={"cell.a": 3}, require=req)
    assert not r["passed"] and any("lack required labels" in m for m in r["missing"])


def test_clean_env_is_minimal(monkeypatch, tmp_path):
    monkeypatch.setenv("P18_R2", "1"); monkeypatch.setenv("P18_FAKE", "1"); monkeypatch.setenv("PYTHONPATH", "x")
    monkeypatch.setenv("R2_BREAK_B", "5"); monkeypatch.setenv("P18_TR_STEP", "6")
    env = X.clean_env(str(tmp_path))
    assert not {"P18_R2", "P18_FAKE", "PYTHONPATH", "R2_BREAK_B"} & set(env) and env["P18_TR_STEP"] == "6"
    assert env["P18_DATA"].startswith(str(tmp_path)) and env["P18_OUT"].startswith(str(tmp_path)) and "PATH" in env
    assert all(k in X.ENV_PASS or k in ("P18_DATA", "P18_OUT", "P18_PROCS") for k in env)
