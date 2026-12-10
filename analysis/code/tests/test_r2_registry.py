"""Unit tests of r2_registry.py (synthetic tarball/JSON/tables only; no network). usage: python -m pytest -q tests/test_r2_registry.py"""
import gzip, io, json, os, sys, tarfile
import numpy as np
import pandas as pd
import duckdb
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import r2_registry as G


# ---------------------------------------------------------------- C1 Cargo
def make_dump(path):
    crates = "id,name,downloads\n1,alpha,5\n2,beta,6\n3,gamma,7\n"
    versions = ("id,crate_id,num,created_at,yanked,updated_at\n"
                "10,1,0.1.0,2016-05-01 10:00:00.123456+00,f,x\n"
                "11,1,0.2.0,2018-06-02 11:00:00+00,t,x\n"
                "12,2,1.0.0,2017-01-15 00:00:01+00,f,x\n")
    deps = ("id,version_id,crate_id,req,optional,kind,target\n"
            "1,11,2,^1,f,0,\n"      # alpha 0.2.0 -> beta normal: kept
            "2,11,3,^1,t,0,\n"      # optional: dropped
            "3,11,3,^1,f,1,\n"      # build dep: dropped
            "4,12,3,^1,f,2,\n"      # dev dep: dropped
            "5,12,1,^1,f,0,\n"      # beta 1.0.0 -> alpha normal: kept
            "6,10,3,^1,f,0,\n")     # alpha 0.1.0 -> gamma normal: kept
    with tarfile.open(path, "w:gz") as tf:
        for name, txt in (("2026-12-01-000000/metadata.json", json.dumps({"timestamp": "2026-12-01T00:00:00Z"})),
                          ("2026-12-01-000000/data/crates.csv", crates), ("2026-12-01-000000/data/versions.csv", versions),
                          ("2026-12-01-000000/data/dependencies.csv", deps), ("2026-12-01-000000/data/other.csv", "a\n1\n")):
            b = txt.encode()
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))


def test_build_cargo_layout(tmp_path):
    dump, out = str(tmp_path / "db-dump.tar.gz"), str(tmp_path / "pq")
    make_dump(dump)
    man = G.build_cargo(dump, out)
    rel = pd.read_parquet(f"{out}/rg_releases.parquet").sort_values(["package", "version"]).reset_index(drop=True)
    assert list(rel.columns) == ["eco", "package", "version", "published", "yanked", "date_field"]
    assert rel[["package", "version", "published", "yanked"]].values.tolist() == [
        ["alpha", "0.1.0", "2016-05-01 10:00:00 UTC", False],
        ["alpha", "0.2.0", "2018-06-02 11:00:00 UTC", True],     # yanked kept, flag stored
        ["beta", "1.0.0", "2017-01-15 00:00:01 UTC", False]]
    dep = pd.read_parquet(f"{out}/rg_deps.parquet").sort_values(["package", "version"])
    assert list(dep.columns) == ["eco", "package", "version", "dependency", "kind"]
    assert dep[["package", "version", "dependency", "kind"]].values.tolist() == [
        ["alpha", "0.1.0", "gamma", "normal"], ["alpha", "0.2.0", "beta", "normal"], ["beta", "1.0.0", "alpha", "normal"]]
    assert man["n_releases"] == 3 and man["n_yanked"] == 1 and man["n_dep_rows"] == 3
    assert man["dump_timestamp"] == "2026-12-01T00:00:00Z" and len(man["sha256"]) == 64
    assert not os.path.exists(f"{out}/_cargo_csv")
    # the frozen loader's timestamp cast (p18lib.TS) reads the stored string
    import p18lib as L
    con = duckdb.connect()
    assert con.execute(f"SELECT count(*) FROM (SELECT {L.TS.format(c='published')} t FROM '{out}/rg_releases.parquet') WHERE t IS NULL").fetchone()[0] == 0


# ---------------------------------------------------------------- C1 CRAN
ALLALL = {
    "pkgA": {"name": "pkgA", "versions": {
        "1.0": {"Date/Publication": "2015-03-04 10:11:12 UTC", "crandb_file_date": "2015-03-05", "date": "2015-03-01",
                "Depends": {"R": ">= 3.0", "pkgB": "*"}, "Imports": {"pkgB": "*", "pkgC": ">= 1"}},
        "1.1": {"crandb_file_date": "2016-01-02 03:04:05", "date": "2016-01-01", "Imports": {"pkgC": "*"}},
        "1.2": {"date": "2017-02-03", "Depends": {"R": "*"}},
        "1.3": {"Date/Publication": "garbage", "date": "not a date"}}},
    "pkgB": {"name": "pkgB", "versions": {"0.1": {"Date/Publication": "2014-06-06T08:00:00+02:00"}}},
}


@pytest.mark.parametrize("gz", [False, True])
def test_build_cran_layout_dates_and_kinds(tmp_path, gz):
    p = str(tmp_path / ("allall.json.gz" if gz else "allall.json"))
    txt = json.dumps(ALLALL, indent=1)
    (gzip.open if gz else open)(p, "wt").write(txt)
    out = str(tmp_path / "pq")
    man = G.build_cran(p, out)
    rel = pd.read_parquet(f"{out}/rg_releases.parquet").set_index(["package", "version"])
    assert rel.loc[("pkgA", "1.0"), ["published", "date_field"]].tolist() == ["2015-03-04 10:11:12 UTC", "Date/Publication"]
    assert rel.loc[("pkgA", "1.1"), ["published", "date_field"]].tolist() == ["2016-01-02 03:04:05 UTC", "crandb_file_date"]
    assert rel.loc[("pkgA", "1.2"), ["published", "date_field"]].tolist() == ["2017-02-03 00:00:00 UTC", "date"]
    assert rel.loc[("pkgA", "1.3"), "date_field"] == "none" and rel.loc[("pkgA", "1.3"), "published"] is None
    assert rel.loc[("pkgB", "0.1"), "published"] == "2014-06-06 06:00:00 UTC"   # converted to UTC
    assert man["date_field_counts"] == {"Date/Publication": 2, "crandb_file_date": 1, "date": 1, "none": 1}
    dep = pd.read_parquet(f"{out}/rg_deps.parquet")
    got = sorted(map(tuple, dep[["package", "version", "dependency", "kind"]].values.tolist()))
    assert got == [("pkgA", "1.0", "pkgB", "depends"), ("pkgA", "1.0", "pkgB", "imports"),
                   ("pkgA", "1.0", "pkgC", "imports"), ("pkgA", "1.1", "pkgC", "imports")]   # R dropped, both kinds kept
    assert set(dep["eco"]) == {"cran"} and man["n_releases"] == 5 and man["n_dep_rows"] == 4


def test_stdlib_streamer_across_small_chunks():
    txt = json.dumps({"a": {"x": [1, 2, {"y": "}{,\""}]}, "b": {"c": 3}}, indent=2)
    G.JSON_STREAMER = None
    try:
        import ijson  # noqa
        pytest.skip("ijson installed; the fallback streamer is exercised only without it")
    except ImportError:
        pass
    got = list(G.iter_top_level(io.StringIO(txt), chunk=7))
    assert got == [("a", {"x": [1, 2, {"y": "}{,\""}]}), ("b", {"c": 3})] and G.JSON_STREAMER == "json.raw_decode"


def test_combine_both_ecosystems(tmp_path):
    dump, p = str(tmp_path / "d.tar.gz"), str(tmp_path / "a.json")
    make_dump(dump)
    open(p, "w").write(json.dumps(ALLALL))
    out = str(tmp_path / "pq")
    G.build_cargo(dump, out)
    G.build_cran(p, out)
    assert set(pd.read_parquet(f"{out}/rg_releases.parquet")["eco"]) == {"cargo", "cran"}
    assert set(pd.read_parquet(f"{out}/rg_deps.parquet")["eco"]) == {"cargo", "cran"}


# ---------------------------------------------------------------- C2 matching
def tables(s2_rel, s2_dep, rg_rel, rg_dep):
    c = duckdb.connect()
    for name, rows, cols in (("s2_rel", s2_rel, ["package", "version", "t"]), ("rg_rel", rg_rel, ["package", "version", "t"]),
                             ("s2_dep", s2_dep, ["package", "version", "dependency", "kind"]),
                             ("rg_dep", rg_dep, ["package", "version", "dependency", "kind"])):
        df = pd.DataFrame(rows, columns=cols)
        if "t" in cols:
            df["t"] = pd.to_datetime(df["t"])
        c.register(name + "_df", df)
        c.execute(f"CREATE TABLE {name} AS SELECT * FROM {name}_df")
    return c


def test_match_splits_i_ii_iii():
    s2_rel = [("p1", "1", "2016-01-01 00:00:00"), ("p1", "2", "2017-02-01 12:00:00"), ("p1", "3", "2018-03-01 00:00:00"),
              ("only_s2", "1", "2017-05-05 00:00:00"), ("p2", "1", "2019-01-01 00:00:00")]
    rg_rel = [("p1", "1", "2016-01-01 06:00:00"), ("p1", "2", "2017-02-01 12:00:00"), ("p1", "4", "2018-04-01 00:00:00"),
              ("only_rg", "1", "2016-07-07 00:00:00"), ("only_rg", "2", "2016-08-08 00:00:00"), ("p2", "1", "2019-01-04 00:00:00")]
    s2_dep = [("p1", "2", "x", "normal"), ("p1", "2", "y", "normal"), ("p1", "2", "y", "normal"), ("p2", "1", "z", "normal"),
              ("p1", "3", "q", "normal")]
    rg_dep = [("p1", "2", "x", "normal"), ("p1", "2", "y", "normal"), ("p2", "1", "z", "normal"), ("p2", "1", "w", "normal")]
    R = G.match_core(tables(s2_rel, s2_dep, rg_rel, rg_dep))
    assert R["n_packages"] == {"s2": 3, "rg": 3, "both": 2, "s2_only": 1, "rg_only": 1}
    # (i) packages missing on either side, releases by year
    assert R["missing_packages"]["s2_only_releases_by_year"] == {"2017": 1}
    assert R["missing_packages"]["rg_only_releases_by_year"] == {"2016": 2}
    # (ii) releases missing within matched packages: p1 v3 not in rg (2018), p1 v4 not in s2 (2018)
    assert R["missing_releases"]["in_rg_by_year"] == {"2018": 1} and R["missing_releases"]["in_s2_by_year"] == {"2018": 1}
    # (iii) rows within matched releases only: p1 v2: s2 has y twice, rg once -> 1 missing in rg; p2 v1: rg has w extra
    assert R["missing_rows"]["in_rg"] == 1 and R["missing_rows"]["in_s2"] == 1
    assert R["missing_rows"]["in_rg_by_year"] == {"2017": 1} and R["missing_rows"]["in_s2_by_year"] == {"2019": 1}
    # rows of p1 v3 (not matched) are not counted anywhere in (iii)
    assert R["missing_rows"]["rows_s2_matched"] == 4 and R["missing_rows"]["rows_rg_matched"] == 4
    # date differences: p1v1 S2 - rg = -0.25 d; p1v2 0; p2v1 -3 d
    d = R["date_diff_days"]
    assert d["n"] == 3 and abs(d["median"] - (-0.25)) < 1e-9 and abs(d["share_within_1d"] - 2 / 3) < 1e-9
    assert R["n_releases"]["matched"] == 3


def test_edge_agreement_keyed_by_release_swapped_fails():
    # releases R1 and R2 swap their dependencies between the sources: unkeyed multisets are identical, keyed ones disagree
    rel = [("p", "1", "2018-01-01 00:00:00"), ("p", "2", "2018-02-01 00:00:00")]
    a = [("p", "1", "a", "normal"), ("p", "2", "b", "normal")]
    b = [("p", "1", "b", "normal"), ("p", "2", "a", "normal")]
    R = G.match_core(tables(rel, a, rel, b))
    assert R["edge_agreement"]["jaccard"] == 0.0 and R["edge_agreement"]["union"] == 4
    assert G.multiset_jaccard([(d, k) for _, _, d, k in a], [(d, k) for _, _, d, k in b]) == 1.0   # unkeyed would pass
    assert G.multiset_jaccard(G.edge_keys(a), G.edge_keys(b)) == 0.0
    # SQL and Counter versions agree on a partial case
    b2 = [("p", "1", "a", "normal"), ("p", "2", "b", "normal"), ("p", "2", "c", "normal")]
    R2 = G.match_core(tables(rel, a, rel, b2))
    assert abs(R2["edge_agreement"]["jaccard"] - G.multiset_jaccard(G.edge_keys(a), G.edge_keys(b2))) < 1e-12
    assert abs(R2["edge_agreement"]["jaccard"] - 2 / 3) < 1e-12


def test_edge_agreement_window_and_empty_union():
    rel = [("p", "1", "2016-01-01 00:00:00"), ("q", "1", "2018-01-01 00:00:00")]
    # a disagreement only in a release before 2017-01 does not count; the window's union is empty -> 1
    R = G.match_core(tables(rel, [("p", "1", "a", "normal")], rel, [("p", "1", "b", "normal")]))
    assert R["edge_agreement"]["jaccard"] == 1.0 and R["edge_agreement"]["union"] == 0 and R["edge_agreement"]["matched_releases"] == 1
    assert G.multiset_jaccard([], []) == 1.0


# ---------------------------------------------------------------- C3 tolerances
def test_tolerance_rules():
    w = G.within_tolerance
    assert w(0, 0, "ecount") and not w(0, 5, "ecount") and not w(5, 0, "ecount")           # both zero agree, one zero disagree
    assert w(100, 105, "ecount") and not w(100, 105.5, "ecount")                           # relative 5%
    assert w(100, 95, "packages_at_month") and not w(100, 94, "packages_at_month")
    assert w(100, 105, "tr_out_median") and w(200, 190, "impact5")
    # relative to the REGISTRY value: |s2 - reg| / reg
    assert w(reg=100, s2=105, measure="ecount")
    assert not w(reg=95, s2=100, measure="ecount")          # 5/95 = 5.26% > 5%
    assert w(0.50, 0.52, "connected") and not w(0.50, 0.521, "connected")                  # shares absolute 0.02
    assert w(0.30, 0.2801, "required") and w(5.0, 5.02, "tr_ratio") and not w(5.0, 5.03, "tr_ratio")
    assert w(0.800, 0.819, "gini_in") and not w(0.800, 0.821, "gini_in")
    assert G.tolerance_class("tr_out_share_ge[27]") == "absolute" and G.tolerance_class("tr_out_median") == "relative"


def test_evaluability_per_schedule():
    ms = G.scheduled_dates("monthly", "2025-03-31")
    assert ms[0] == "2017-01-01" and ms[-1] == "2025-03-01" and len(ms) == 99
    qs = G.scheduled_dates("quarterly", "2025-03-31")
    assert qs[0] == "2017-01-01" and qs[-1] == "2025-01-01" and len(qs) == 33
    assert G.scheduled_dates("year", "2025-03-31") == ["2024"]
    sn = G.scheduled_dates("snapshot", "2025-03-31")
    assert sn == ["2017-01-01", "2025-04-01"]
    full = {k: 1.0 for k in ms}
    assert G.evaluable(full, full, ms)[0]
    drop9 = dict(full)
    for k in ms[:9]:                       # 90 of 99 = 90.9% present: evaluable
        drop9.pop(k)
    assert G.evaluable(drop9, full, ms)[0]
    drop10 = dict(full)
    for k in ms[:10]:                      # 89 of 99 = 89.9%: not evaluable
        drop10.pop(k)
    assert not G.evaluable(drop10, full, ms)[0] and not G.evaluable(full, drop10, ms)[0]
    # quarterly: 33 scheduled, 30 present = 90.9% evaluable, 29 not
    q30 = {k: 1.0 for k in qs[:30]}
    q29 = {k: 1.0 for k in qs[:29]}
    assert G.evaluable(q30, {k: 1.0 for k in qs}, qs)[0] and not G.evaluable(q29, {k: 1.0 for k in qs}, qs)[0]
    # year / snapshot: both observations needed (90% of 2 = 1.8)
    assert not G.evaluable({"2017-01-01": 1.0}, {"2017-01-01": 1.0, "2025-04-01": 2.0}, sn)[0]
    assert G.evaluable({"2024": 0.3}, {"2024": 0.31}, ["2024"])[0]
    assert not G.evaluable({"2024": None}, {"2024": 0.31}, ["2024"])[0]           # a null is no value


def test_compare_measure_common_observations_only():
    ms = G.scheduled_dates("monthly", "2025-03-31")
    reg = {k: 100.0 for k in ms}
    s2 = {k: 100.0 for k in ms}
    r = G.compare_measure("ecount", "monthly", reg, s2, ms)
    assert r["evaluable"] and r["disagreements"] == []
    s2[ms[5]] = 120.0
    r = G.compare_measure("ecount", "monthly", reg, s2, ms)
    assert [d[0] for d in r["disagreements"]] == [ms[5]]
    s2[ms[5]] = None                       # no value: not compared, not a disagreement
    assert G.compare_measure("ecount", "monthly", reg, s2, ms)["disagreements"] == []


def test_compare_survival_tolerances():
    r = G.compare_survival({"rmst365_diff": 10.0, "p60_required": 0.60, "p60_not_required": 0.50},
                           {"rmst365_diff": 16.9, "p60_required": 0.62, "p60_not_required": None})
    assert r["rmst365_diff"]["agree"] is True and r["p60_required"]["agree"] is True
    assert r["p60_not_required"]["evaluable"] is False and r["p60_not_required"]["agree"] is None
    r = G.compare_survival({"rmst365_diff": 10.0}, {"rmst365_diff": 17.1})
    assert r["rmst365_diff"]["agree"] is False


# ---------------------------------------------------------------- C3 flags
def test_flag_combination():
    f = G.combine_flags(True, True, [], 0.99, [])
    assert f["outcome"] == "validated against a registry source" and not f["disagreement_observed"] and not f["evidence_unavailable"]
    # disagreement wins over unavailable
    f = G.combine_flags(True, False, [("ecount", "2018-01-01", 1.0, 2.0)], 0.99, [])
    assert f["disagreement_observed"] and f["evidence_unavailable"] and f["outcome"] == "disagreement observed"
    f = G.combine_flags(False, False, [], None, ["F7:cargo"])
    assert f["outcome"] == "disagreement observed" and f["source_sensitive_registry_cells"] == ["F7:cargo"]
    # edge agreement below 0.95 is a disagreement; exactly 0.95 is not
    assert G.combine_flags(True, True, [], 0.9499, [])["outcome"] == "disagreement observed"
    assert G.combine_flags(True, True, [], 0.95, [])["outcome"] == "validated against a registry source"
    # unavailable only
    assert G.combine_flags(False, True, [], 0.99, [])["outcome"] == "validation unavailable"
    assert G.combine_flags(True, False, [], 0.99, [])["outcome"] == "validation unavailable"
    assert G.combine_flags(True, True, [], None, [])["outcome"] == "validation unavailable"
    # survival: a measured disagreement counts; a non-evaluable survival quantity is unavailable
    sv = {"rmst365_diff": {"evaluable": True, "agree": False}}
    assert G.combine_flags(True, True, [], 0.99, [], sv)["outcome"] == "disagreement observed"
    sv = {"rmst365_diff": {"evaluable": False, "agree": None}}
    assert G.combine_flags(True, True, [], 0.99, [], sv)["outcome"] == "validation unavailable"


def test_compare_end_to_end(tmp_path, monkeypatch):
    ms = G.scheduled_dates("monthly", "2025-03-31")
    ledger = {"cells": [{"cell": "F1:cargo", "ecosystem": "cargo", "measure": "packages_at_month", "grid": "monthly", "period": None},
                        {"cell": "F2:cargo", "ecosystem": "cargo", "measure": "ecount", "grid": "monthly", "period": None}]}
    lp = tmp_path / "led.json"
    lp.write_text(json.dumps(ledger))
    mk = lambda v: {"r2": {"series": {"packages_at_month": {k[:7]: 100.0 for k in ms}, "ecount": {k[:7]: v for k in ms}}}}
    (tmp_path / "rgx.json").write_text(json.dumps(mk(500.0)))
    (tmp_path / "s2.json").write_text(json.dumps(mk(500.0)))
    (tmp_path / "m.json").write_text(json.dumps({"edge_agreement": {"jaccard": 0.97, "matched_releases": 10}}))
    kw = dict(ledger_path=str(lp), rgx_path=str(tmp_path / "rgx.json"), s2_path=str(tmp_path / "s2.json"),
              match_path=str(tmp_path / "m.json"), cutoff="2025-03-31")
    out = G.compare("cargo", **kw)
    assert out["flags"]["outcome"] == "validation unavailable"        # no interval files: survival not evaluable
    assert out["measures"]["ecount"]["evaluable"] and out["measures"]["ecount"]["n_common"] == len(ms)
    sv = {"rmst365_diff": 10.0, "p60_required": 0.6, "p60_not_required": 0.5}
    monkeypatch.setattr(G, "survival_estimates", lambda *a, **k: dict(sv))                    # both sources agree on the survival estimates
    assert G.compare("cargo", **kw)["flags"]["outcome"] == "validated against a registry source"
    out = G.compare("cargo", differing_cells=["F2:cargo"], **kw)
    assert out["flags"]["outcome"] == "disagreement observed"
    (tmp_path / "s2.json").write_text(json.dumps(mk(600.0)))
    assert G.compare("cargo", **kw)["flags"]["disagreement_observed"]


# ---------------------------------------------------------------- C5 screen scenarios
def test_l1_removal_keeps_incoming_rows_of_survivors():
    # 10 packages, 2 versions each; every version of package i has n = 5 rows (rows may point at removed packages)
    pkg = np.repeat(np.arange(10), 2)
    year = np.tile([2018, 2019], 10)
    n = np.full(20, 5)
    exists = np.ones(10, dtype=bool)
    exists[9] = False                         # package 9 not in the 2020-01 snapshot: never drawn
    rng = np.random.default_rng(3)
    rm = G.remove_packages(pkg, exists, 0.3, rng)   # round(0.3 * 9) = 3 packages
    assert rm.sum() == 3 and not rm[9]
    keep = ~rm[pkg]
    h = G.hist_by_year(year[keep], n[keep])
    assert h == {2018: {5: 7}, 2019: {5: 7}}   # survivors keep their full row count; removed packages' versions are gone
    assert G.remove_packages(pkg, exists, 0.0, rng).sum() == 0
    # same seed, same draw
    assert (G.remove_packages(pkg, exists, 0.3, np.random.default_rng(3)) == rm).all()


def test_l2_bernoulli_thinning_achieved_rate():
    rng = np.random.default_rng(18)
    n = rng.integers(0, 40, size=20000)
    kept, ach = G.thin_rows(n, 0.2, rng)
    assert (kept <= n).all() and abs(ach - 0.2) < 0.005 and abs(ach - (1 - kept.sum() / n.sum())) < 1e-12
    k0, a0 = G.thin_rows(n, 0.0, rng)
    assert (k0 == n).all() and a0 == 0.0
    assert G.thin_rows(np.zeros(5, dtype=int), 0.5, rng)[1] == 0.0


def synthetic_history(rng, npk=400, drop_2020=False):
    pkg, year, n = [], [], []
    for p in range(npk):
        for y in range(2012, 2025):
            for _ in range(2):
                pkg.append(p)
                year.append(y)
                n.append(int(rng.integers(1, 12)) if rng.random() > 0.1 else 0)
    return np.array(pkg), np.array(year), np.array(n)


def test_screen_scenarios_power_and_unperturbed_flag():
    rng = np.random.default_rng(1)
    pkg, year, n = synthetic_history(rng)
    exists = np.ones(400, dtype=bool)
    r = G.screen_scenarios(pkg, year, n, exists, loss_rate=0.5, k=0.9, sims=12)
    assert not r["unperturbed_flagged"]
    for sc in ("L1", "L2"):
        s = r["scenarios"][sc]
        assert 0 <= s["power"] <= 1 and s["ci95"][0] <= s["power"] <= s["ci95"][1] and s["power_status"] == "interpretable"
    assert abs(r["scenarios"]["L2"]["achieved_rate_mean"] - 0.5) < 0.01
    # a heavy row loss (L2, 50%) halves the mean rows of every year alike: the screen compares years, so it is NOT flagged,
    # unlike removal of rows concentrated in one year; check the flag logic directly on a year-specific loss
    h = G.hist_by_year(year, n)
    assert G.screen_flag(h, 0.9) == []
    h2 = G.hist_by_year(year, np.where(year == 2020, n // 4, n))
    assert 2020 in G.screen_flag(h2, 0.9)
    # unperturbed history already flagged -> power not interpretable
    n3 = np.where(year == 2020, n // 4, n)
    r3 = G.screen_scenarios(pkg, year, n3, exists, loss_rate=0.1, k=0.9, sims=5)
    assert r3["unperturbed_flagged"] and r3["scenarios"]["L1"]["power_status"] == "not interpretable"


def test_clopper_pearson():
    lo, hi = G.clopper_pearson(0, 200)
    assert lo == 0.0 and 0.017 < hi < 0.019
    lo, hi = G.clopper_pearson(200, 200)
    assert hi == 1.0 and 0.98 < lo < 0.99
    lo, hi = G.clopper_pearson(100, 200)
    assert 0.42 < lo < 0.43 and 0.57 < hi < 0.58


def test_cell_observations_level_through_results_r2_adapters():
    d = {"r2": {"share_above_80_in": {"2017-01": 0.4, "2025-03": 0.5}, "share_above_80_updates": {"2024": 0.7},
                "tr_out_share_ge": {"2017-01": {"21": 0.1}, "2025-03": {"21": 0.2}}}}
    c = {"kind": "level", "measure": "share_above_80(in)"}
    assert G.cell_observations(d, c, "snapshot", "2025-03-31", "2025-03-01") == {"2017-01-01": 0.4, "2025-03-01": 0.5}
    c = {"kind": "level", "measure": "share_above_80(updates)"}
    assert G.cell_observations(d, c, "year", "2025-03-31") == {"2024": 0.7}
    c = {"kind": "level", "measure": "tr_out_share_ge[N]", "n_min": 21}
    assert G.cell_key(c) == "tr_out_share_ge[N]@21"
    assert G.cell_observations(d, c, "snapshot", "2025-03-31", "2025-03-01")["2025-03-01"] == 0.2


def test_year_schedule_reads_the_year_of_its_key(monkeypatch):
    """Codex hard 9: the year branch always read level_of(..., "2017-01", "2024") whatever the scheduled key was."""
    d = {"r2": {"share_above_80_updates": {"2023": 0.31, "2024": 0.77}}}
    c = {"kind": "level", "measure": "share_above_80(updates)"}
    assert G.cell_observations(d, c, "year", "2025-03-31") == {"2024": 0.77}              # the frozen schedule: the post year
    monkeypatch.setattr(G, "scheduled_dates", lambda *a, **k: ["2023", "2024"])
    assert G.cell_observations(d, c, "year", "2025-03-31") == {"2023": 0.31, "2024": 0.77}
    assert G.level_args("year", "2024", "2025-03-01") == ("2025-03", "2024")
    assert G.level_args("snapshot", "2017-01-01") == ("2017-01", "2017")


def test_differing_cells_from_results(tmp_path):
    r = {"comparisons": {"registry": {"F1:cargo": {"available": True, "differs": True},
                                      "F2:cargo": {"available": True, "differs": False},
                                      "F3:cran": {"available": True, "differs": True},
                                      "F4:cargo": {"available": False, "differs": False}}}}
    (tmp_path / "r.json").write_text(json.dumps(r))
    assert G.differing_cells_from(str(tmp_path / "r.json"), "cargo") == ["F1:cargo"]
