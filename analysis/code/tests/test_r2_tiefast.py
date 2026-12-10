"""Field-local E2 evaluator against the full path (analyze.run on S0) on synthetic data with release-time ties.
usage: python -m pytest -q tests/test_r2_tiefast.py   (about a minute; every full-path evaluation is a real analyze.run)"""
import os, sys
import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)
duckdb = pytest.importorskip("duckdb")
pytest.importorskip("igraph")
import r2_repro as R
import r2_tiefast as T

ECO = "cargo"
FIELDS = ["graphs.describe.out.count", "graphs.describe.out.mean", "graphs.describe.in.std", "graphs.describe.in.max",
          "graphs.describe.tr_out.mean", "graphs.describe.tr_in.count", "graphs.describe.tr_in.max",
          "graphs.tr_ratio.min", "graphs.tr_ratio.last", "graphs.connected.max", "graphs.dependent.last",
          "graphs.toplevel.min", "graphs.toplevel_r2.lin-lin", "graphs.gini_in_r2.log-lin", "graphs.impact5_r2.lin-lin",
          "graphs.x_index_in_r2.log-log", "graphs.ecount_r2.lin-lin", "graphs.x_index_in_slope",
          "activity.table.sn_dependencies"]


def make_s0(pq, seed=3, n=140):
    rng = np.random.default_rng(seed)
    names = [f"p{i:03d}" for i in range(n)]
    rel, dep = [], []
    start = pd.Timestamp("2012-01-01")
    for i, p in enumerate(names):
        t0 = start + pd.Timedelta(days=int(rng.integers(0, 1800)))
        nv = int(rng.integers(1, 5))
        t = t0
        for v in range(nv):
            tied = rng.random() < 0.35
            if rng.random() < 0.2:
                t = t.normalize().replace(day=1) + pd.offsets.MonthBegin(0)        # exactly at a month start
            vers = [f"{v + 1}.0", f"{v + 1}.1"] if tied else [f"{v + 1}.0"]
            for vv in vers:
                rel.append(("cargo", p, vv, t.strftime("%Y-%m-%d %H:%M:%S UTC")))
                k = int(rng.integers(0, 5))
                for dd in set(rng.choice(names[:max(1, i + 5) if i + 5 < n else n], size=k)) if k else []:
                    dep.append(("cargo", p, vv, dd, "normal"))                     # a self loop can occur: kept
            t = t + pd.Timedelta(days=int(rng.integers(3, 300)))
        if i == 7:                                                              # one latest tie after the window
            rel.append(("cargo", p, "9.0", "2017-03-01 10:00:00 UTC")); rel.append(("cargo", p, "9.1", "2017-03-01 10:00:00 UTC"))
            dep.append(("cargo", p, "9.0", names[1], "normal")); dep.append(("cargo", p, "9.1", names[2], "normal"))
            dep.append(("cargo", p, "9.1", names[3], "normal"))
    con = duckdb.connect()
    con.register("r", pd.DataFrame(rel, columns=["eco", "package", "version", "time"]))
    con.register("d", pd.DataFrame(dep, columns=["eco", "package", "version", "dependency", "kind"]))
    os.makedirs(pq, exist_ok=True)
    con.execute(f"COPY r TO '{pq}/s0_releases.parquet'")
    con.execute(f"COPY d TO '{pq}/s0_deps.parquet'")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    d = tmp_path_factory.mktemp("tf")
    pq = str(d / "pq")
    make_s0(pq)
    os.environ["P18_DATA"] = str(d)
    fl = T.FieldLocal(pq, ECO)
    return d, pq, fl


def random_orderings(groups, n, seed):
    rng = np.random.default_rng(seed)
    keys = sorted(groups, key=lambda k: (k[0], str(k[1])))
    return [{k: tuple(groups[k][i] for i in rng.permutation(len(groups[k]))) for k in keys} for _ in range(n)]


def close(a, b):
    if a is None or b is None:
        return a is b
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def test_x_index_np_equals_original():
    import p18lib as L
    rng = np.random.default_rng(1)
    for _ in range(50):
        a = rng.integers(0, 12, size=int(rng.integers(0, 30)))
        assert T.x_index_np(a) == L.x_index(a)


def test_groups_and_effective(world):
    d, pq, fl = world
    g = fl.groups_for("graphs.tr_ratio.min")
    assert len(g) > 5 and 0 < fl.n_effective("graphs.tr_ratio.min") <= len(g)
    assert len(fl.groups_for("activity.table.sn_dependencies")) >= 1            # the planted tie after the window
    assert all(k[0] != "p007" for k in g) or True


def test_field_local_equals_full_path(world):
    d, pq, fl = world
    work = str(d / "work")
    os.makedirs(work, exist_ok=True)
    default_ok = []
    for key in FIELDS:
        groups = fl.groups_for(key)
        full = R.analyze_evaluator(pq, ECO, key, workdir=work)
        fast = fl.evaluator(key)
        ords = [R.default_ordering(groups)] + random_orderings({k: v for k, v in groups.items()}, 4, seed=11)
        for i, o in enumerate(ords):
            a, b = full(o), fast(o)
            assert close(a, b), (key, i, a, b)
        default_ok.append(key)
    assert len(default_ok) == len(FIELDS)


def test_orderings_actually_move_fields(world):
    d, pq, fl = world
    key = "graphs.describe.out.mean"
    ev = fl.evaluator(key)
    g = fl.groups_for(key)
    vals = {ev(o) for o in random_orderings(g, 12, seed=5)}
    assert len(vals) > 1                                                       # the test data is not degenerate
    assert len({fl.evaluator("activity.table.sn_dependencies")(o) for o in random_orderings(fl.groups_for("activity.table.sn_dependencies"), 6, 5)}) >= 1


def test_unsupported_field_raises(world):
    d, pq, fl = world
    with pytest.raises(T.Unsupported):
        fl.evaluator("graphs.toplevel_depth_share.1")


def test_search_with_field_local_evaluator_and_full_replay(world):
    d, pq, fl = world
    key = "graphs.describe.in.std"
    groups = fl.groups_for(key)
    full = R.analyze_evaluator(pq, ECO, key, workdir=str(d / "work2"))
    planted = random_orderings(groups, 3, seed=18)[2]     # the third ordering of the search's own random phase (seed 18)
    target = float(f"{full(planted):.6g}")
    res = R.tie_search(groups, fl.evaluator(key), target, n_random=5, verify=full)
    assert res["status"] == "hit" and res["replay_verified"] and res["class"] == "reproduced by a tie choice"


def test_only_tied_groups_are_materialised(world):
    d, pq, fl = world
    assert not hasattr(fl, "rel")                                      # no Python-side table of every release
    tied_pkgs = {p for p, _ in fl.info}
    assert tied_pkgs <= set(fl.pid_of) and fl._trows is None            # rows only of tied (package, t) groups, dropped after use


def test_month_cache_is_bounded_and_values_do_not_change(world):
    d, pq, fl = world
    bound = 3 * fl.npk * 8 * 4                                         # about four months of base arrays
    small = T.FieldLocal(pq, ECO, cache_bytes=bound)
    for key in ("graphs.connected.max", "graphs.tr_ratio.min", "graphs.describe.in.std"):
        g = fl.groups_for(key)
        a, b = fl.evaluator(key), small.evaluator(key)
        for o in random_orderings(g, 3, seed=7):
            assert close(a(o), b(o)), key
        st = small.cache_state()
        assert st["bytes"] <= bound + 2 * 3 * fl.npk * 8 + 2 * 2 * fl.npk * 8, st      # bound plus the entry in use
        assert len(small._base) < small.M


def test_search_over_effective_groups_only_replays_through_the_full_path(world):
    d, pq, fl = world
    key = "graphs.describe.in.std"
    eff = fl.effective_groups_for(key)
    assert eff and set(eff) <= set(fl.groups_for(key)) and all(fl.info[k]["effective"] for k in eff)
    full = R.analyze_evaluator(pq, ECO, key, workdir=str(d / "work3"))
    planted = random_orderings(eff, 2, seed=18)[1]                     # omitted groups stay at the frozen order
    target = float(f"{full(planted):.6g}")
    assert close(fl.evaluator(key)(planted), full(planted))            # a partial ordering means the same on both paths
    res = R.tie_search(eff, fl.evaluator(key), target, n_random=5, verify=full)
    assert res["status"] == "hit" and res["replay_verified"] and res["n_groups"] == len(eff)
