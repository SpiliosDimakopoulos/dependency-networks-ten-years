"""Tests of r2_repro.py (synthetic data only; no Docker, seconds). usage: python -m pytest -q tests/test_r2_repro.py"""
import json, os, shutil, sys, time
import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)
import r2_repro as R

TS = pd.Timestamp
MONTHS = pd.date_range("2016-01-01", "2016-12-01", freq="MS")


def toy_rel():
    # a: tie {1.0, 1.1} at 2016-02-10, superseded 2016-08-05 by 2.0; b: tie {x, y, z} at 2016-03-01 00:00 (month start)
    # c: tie at 2015-12-20 (before the window), never superseded; d: tie superseded within the same month (not involved)
    rows = [("a", "1.0", "2016-02-10"), ("a", "1.1", "2016-02-10"), ("a", "2.0", "2016-08-05"),
            ("b", "x", "2016-03-01"), ("b", "y", "2016-03-01"), ("b", "z", "2016-03-01"),
            ("c", "1", "2015-12-20"), ("c", "2", "2015-12-20"),
            ("d", "1", "2016-04-02"), ("d", "2", "2016-04-02"), ("d", "3", "2016-04-20"),
            ("e", "1", "2016-05-01")]
    return pd.DataFrame([(p, v, TS(t)) for p, v, t in rows], columns=["package", "version", "t"])


def test_groups_involved_only():
    g = R.tie_groups(toy_rel(), MONTHS)
    assert set(k[0] for k in g) == {"a", "b", "c"}  # d is superseded before the next month start
    assert g[("b", TS("2016-03-01"))] == ("x", "y", "z")


def test_default_is_frozen_version_order():
    rel = toy_rel()
    g = R.tie_groups(rel, MONTHS)
    lm = R.latest_by_month(rel, R.default_ordering(g), MONTHS)
    assert lm[TS("2016-03-01")]["a"] == "1.1" and lm[TS("2016-03-01")]["b"] == "z"


def test_choice_persists_until_superseded():
    rel = toy_rel()
    g = R.tie_groups(rel, MONTHS)
    o = R.default_ordering(g)
    o[("a", TS("2016-02-10"))] = ("1.1", "1.0")  # choose 1.0 as latest
    lm = R.latest_by_month(rel, o, MONTHS)
    for m in pd.date_range("2016-03-01", "2016-08-01", freq="MS"):  # persists for every month before the supersession
        assert lm[m]["a"] == "1.0", m
    assert lm[TS("2016-09-01")]["a"] == "2.0"  # superseded by the newer release
    assert lm[TS("2016-02-01")].get("a") is None  # not yet released
    # the group released exactly at a month start counts from that month
    assert lm[TS("2016-03-01")]["b"] == "z"


def test_ordering_json_roundtrip_and_replay():
    rel = toy_rel()
    g = R.tie_groups(rel, MONTHS)
    o = R.default_ordering(g)
    o[("b", TS("2016-03-01"))] = ("z", "y", "x")
    o2 = R.ordering_from_json(json.loads(json.dumps(R.ordering_to_json(o))))
    assert o2 == o

    def ev(order):
        return R.latest_by_month(rel, order, MONTHS)[TS("2016-06-01")]["b"]
    ok, v = R.replay(ev, o, "x")
    assert ok and v == "x"
    ok, v = R.replay(ev, o, "z")
    assert not ok


def planted(n_groups=6, size=3, seed=3):
    rows = []
    for i in range(n_groups):
        for j in range(size):
            rows.append((f"p{i}", f"v{j}", TS("2016-02-10")))
    rel = pd.DataFrame(rows, columns=["package", "version", "t"])
    rng = np.random.default_rng(seed)
    want = {f"p{i}": f"v{rng.integers(size)}" for i in range(n_groups)}  # planted latest per package

    def evaluate(order):  # field: number of packages whose latest is the planted one
        lm = R.latest_by_month(rel, order, [TS("2016-03-01")])[TS("2016-03-01")]
        return sum(1 for p, v in lm.items() if want[p] == v)
    return rel, want, evaluate


def test_greedy_finds_planted_solution():
    rel, want, evaluate = planted()
    g = R.tie_groups(rel, MONTHS)
    res = R.tie_search(g, evaluate, len(want), seed=18, n_random=0)
    assert res["status"] == "hit" and res["method"] in ("default", "greedy") and res["replay_verified"]
    o = R.ordering_from_json(res["ordering"])
    assert all(o[(p, TS("2016-02-10"))][-1] == v for p, v in want.items())
    assert res["class"] == "reproduced by a tie choice"


def test_random_finds_planted_solution_when_greedy_has_no_gradient():
    rel, want, _ = planted(n_groups=4, size=3, seed=5)
    g = R.tie_groups(rel, MONTHS)

    def evaluate(order):  # all-or-nothing field: no gradient for the greedy step
        lm = R.latest_by_month(rel, order, [TS("2016-03-01")])[TS("2016-03-01")]
        return 1 if all(want[p] == v for p, v in lm.items()) else 0
    res = R.tie_search(g, evaluate, 1, seed=18, n_random=5000, max_passes=1)
    assert res["status"] == "hit" and res["replay_verified"]
    res2 = R.tie_search(g, evaluate, 1, seed=18, n_random=5000, max_passes=1)
    assert res2["ordering"] == res["ordering"]  # seed 18 is deterministic


def test_no_solution_is_not_found():
    rel, want, evaluate = planted(n_groups=2)
    g = R.tie_groups(rel, MONTHS)
    res = R.tie_search(g, evaluate, 99, seed=18, n_random=50)
    assert res["status"] == "not found" and res["class"] == "cause not verified" and res["ordering"] is None


def test_matches_rules():
    assert R.matches(5272, 5272.0) and not R.matches(5273, 5272.0)
    assert R.matches(0.9681743, 0.968174) and not R.matches(0.96818, 0.968174)
    assert R.matches(1078123.4, 1.07812e+06)
    assert R.matches(None, None) and not R.matches(None, 1.0)


# ---- parser: the saved dumps of the original notebooks are the printed outputs
SAVED = os.path.join(CODE, "..", "..", "sources", "original")


@pytest.mark.skipif(not os.path.exists(f"{SAVED}/nb_graphs.txt"), reason="saved dumps not in this checkout")
def test_parser_on_saved_dumps_gives_all_805_fields(tmp_path):
    for k in ("graphs", "activity"):
        shutil.copy(f"{SAVED}/nb_{k}.txt", tmp_path / f"nb_{k}.txt")
    P = R.parse_rerun(str(tmp_path), SAVED)
    T = R.target_fields()
    assert len(T) == 805 and P["status"] == {"graphs": "ok", "activity": "ok"}
    C = R.classify(P["fields"], T)
    assert C["counts"]["identical"] == 805


@pytest.mark.skipif(not os.path.exists(f"{SAVED}/nb_graphs.txt"), reason="saved dumps not in this checkout")
def test_parser_classes(tmp_path):
    g = open(f"{SAVED}/nb_graphs.txt", encoding="utf-8", newline="").read()
    lines = g.split("\n")
    a = lines[91].split()  # ecount r2 row 'lin-lin': change cargo by a visible amount, cpan by a rounding step
    assert a[0] == "lin-lin"
    a[1] = "0.700000"
    a[2] = "%.6f" % (float(a[2]) + 2e-6)
    lines[91] = " ".join(a)
    (tmp_path / "nb_graphs.txt").write_text("\n".join(lines), encoding="utf-8", newline="")
    # activity dump missing -> every activity field 'not printed'
    P = R.parse_rerun(str(tmp_path), SAVED)
    assert P["status"] == {"graphs": "ok", "activity": "missing"}
    T = R.target_fields()
    key_cargo, key_cpan = "graphs.ecount_r2.cargo.lin-lin", "graphs.ecount_r2.cpan.lin-lin"
    ties = {key_cargo: {"status": "hit", "replay_verified": True}}
    C = R.classify(P["fields"], T, ties)["classes"]
    assert C[key_cargo] == "tie-explained" and C[key_cpan] == "rounding"
    assert C["activity.table.cargo.packages"] == "not printed"
    assert R.classify(P["fields"], T, {key_cargo: {"status": "hit", "replay_verified": False}})["classes"][key_cargo] \
        == "cause not verified"
    assert C["graphs.ecount_r2.npm.lin-lin"] == "identical"
    # layout change -> not printed
    (tmp_path / "nb_graphs.txt").write_text("\n".join(lines[:-3]), encoding="utf-8", newline="")
    P2 = R.parse_rerun(str(tmp_path), SAVED)
    assert P2["status"]["graphs"] == "layout differs" and not P2["fields"]


def test_shuffle_and_collect(tmp_path):
    df = pd.DataFrame({"package": [f"p{i}" for i in range(50)], "version": "1", "time": "2016-01-01 00:00:00"})
    df.to_csv(tmp_path / "in.csv.gz", index=False)
    R.shuffle_releases(str(tmp_path / "in.csv.gz"), str(tmp_path / "o1.csv.gz"), 1)
    R.shuffle_releases(str(tmp_path / "in.csv.gz"), str(tmp_path / "o1b.csv.gz"), 1)
    R.shuffle_releases(str(tmp_path / "in.csv.gz"), str(tmp_path / "o2.csv.gz"), 2)
    a, b, c = (pd.read_csv(tmp_path / f, dtype=str) for f in ("o1.csv.gz", "o1b.csv.gz", "o2.csv.gz"))
    assert a.equals(b) and not a.equals(c) and sorted(a.package) == sorted(df.package)
    # collect: three seed dirs, one with a changed value
    if os.path.exists(f"{SAVED}/nb_graphs.txt"):
        runs = tmp_path / "runs"
        for s in (1, 2, 3):
            d = runs / f"seed_{s:02d}"
            d.mkdir(parents=True)
            for k in ("graphs", "activity"):
                shutil.copy(f"{SAVED}/nb_{k}.txt", d / f"nb_{k}.txt")
        t = (runs / "seed_02" / "nb_graphs.txt").read_text(encoding="utf-8").split("\n")
        x = t[91].split()
        x[1] = "0.700000"
        t[91] = " ".join(x)
        (runs / "seed_02" / "nb_graphs.txt").write_text("\n".join(t), encoding="utf-8", newline="")
        C = R.collect_runs(str(runs), R.target_fields())
        f = C["fields"]["graphs.ecount_r2.cargo.lin-lin"]
        assert C["seeds"] == ["seed_01", "seed_02", "seed_03"] and f["moved"] and f["n_runs"] == 3
        assert abs(f["range"] - (f["orig"] - 0.7)) < 1e-9
        assert C["n_fields_moved"] == 1


def test_ordered_source_changes_latest(tmp_path):
    duckdb = pytest.importorskip("duckdb")
    pytest.importorskip("igraph")
    import p18lib as L
    con = duckdb.connect()
    pq = tmp_path / "pq"
    pq.mkdir()
    rel = pd.DataFrame({"eco": "cran", "package": ["a", "a", "t", "u"], "version": ["1", "2", "1", "1"],
                        "time": ["2016-01-10 00:00:00"] * 2 + ["2015-01-01 00:00:00"] * 2})
    dep = pd.DataFrame({"eco": "cran", "package": ["a", "a"], "version": ["1", "2"], "dependency": ["t", "u"],
                        "constraint": ""})
    con.register("r", rel)
    con.register("d", dep)
    con.execute(f"COPY r TO '{pq}/s0_releases.parquet'")
    con.execute(f"COPY d TO '{pq}/s0_deps.parquet'")
    OS = R.ordered_source_class()

    def edges(ordering):
        class S(OS):
            pass
        S.ordering = ordering
        s = S("s0", str(pq), con=duckdb.connect())
        c = s.load("cran")
        sn = L.Snapshots(c, pd.date_range("2016-02-01", periods=1, freq="MS"))
        g, _ = sn.graph(0)
        names = dict(c.execute("SELECT pid, package FROM pk").fetchall())
        return sorted((names[g.vs[e.source]["pid"]], names[g.vs[e.target]["pid"]]) for e in g.es)
    assert edges(None) == [("a", "u")]  # frozen: latest = highest version string
    assert edges({("a", TS("2016-01-10")): ("2", "1")}) == [("a", "t")]


def test_fields_of_accepts_classify_output_and_lists():
    T = {"graphs.describe.out.count.rubygems": 1, "graphs.describe.out.count.npm": 2, "graphs.tr_ratio.min.rubygems": 3}
    cl = {"classes": {"graphs.describe.out.count.rubygems": "cause not verified", "graphs.describe.out.count.npm": "identical",
                      "graphs.tr_ratio.min.rubygems": "cause not verified"}, "counts": {}}
    assert R.fields_of(cl, T, "rubygems") == ["graphs.describe.out.count.rubygems", "graphs.tr_ratio.min.rubygems"]
    assert R.fields_of(cl, T, "npm") == []                       # npm's field is identical: nothing to search
    assert R.fields_of([{"eco": "npm", "field": "graphs.describe.out.count"}], T, "npm") == ["graphs.describe.out.count.npm"]


def test_budget_exhaustion_is_conservative_and_labelled():
    g = R.tie_groups(toy_rel(), MONTHS)
    res = R.tie_search(g, lambda o: 1.0, 5.0, n_random=1000, budget_s=-1)       # budget already spent
    assert res["status"] == "budget" and res["class"] == "cause not verified" and not res["replay_verified"]
    assert res["class_detail"] == "cause not verified (budget: 0 orderings tried)"
    out = R.classify({"f": 2.0}, {"f": 1.0}, {"f": res})
    assert out["classes"]["f"] == "cause not verified"


def test_hit_must_replay_through_the_verify_path():
    g = R.tie_groups(toy_rel(), MONTHS)
    key = ("a", TS("2016-02-10"))
    fast = lambda o: 1.0 if o[key][-1] == "1.0" else 0.0
    res = R.tie_search(g, fast, 1.0, verify=lambda o: 0.0, n_random=20)         # the original path always disagrees
    assert res["status"] == "not found" and not res["replay_verified"] and res["class"] == "cause not verified"
    assert res["ordering"] is None and res["n_rejected"] >= 1
    res = R.tie_search(g, fast, 1.0, verify=fast)
    assert res["status"] == "hit" and res["replay_verified"] and res["class"] == "reproduced by a tie choice"


def test_rejected_replay_is_a_rejected_candidate_and_the_search_continues():
    # finding 5: the fast path matches at once (the default ordering), the replay rejects it; a later ordering is accepted
    g = R.tie_groups(toy_rel(), MONTHS)
    key = ("a", TS("2016-02-10"))
    res = R.tie_search(g, lambda o: 1.0, 1.0, verify=lambda o: 1.0 if o[key][-1] == "1.0" else 0.0, n_random=0)
    assert res["status"] == "hit" and res["replay_verified"] and res["method"] == "greedy"
    assert R.ordering_from_json(res["ordering"])[key][-1] == "1.0"
    assert res["n_rejected"] >= 1
    r0 = res["rejected"][0]
    assert r0["method"] == "default" and r0["fast_value"] == 1.0 and r0["replay_value"] == 0.0


def test_replay_cut_by_the_deadline_leaves_the_witness_unverified():
    g = R.tie_groups(toy_rel(), MONTHS)

    def verify(o):
        raise R.Budget()
    res = R.tie_search(g, lambda o: 1.0, 1.0, verify=verify)
    assert res["status"] == "budget during replay" and not res["replay_verified"] and res["class"] == "cause not verified"
    assert res["ordering"] is None and res["unverified_candidate"] and "witness not verified" in res["class_detail"]
    assert R.classify({"f": 2.0}, {"f": 1.0}, {"f": res})["classes"]["f"] == "cause not verified"


# ---- supervision: workers and replays killed at the deadline (module-level classes: picklable under spawn)
class FakeState:
    def __init__(self, mode, delay=0.0, init_sleep=0.0):
        time.sleep(init_sleep)
        self.mode, self.delay = mode, delay

    def prepare(self, key):
        g = R.tie_groups(toy_rel(), MONTHS)
        if self.mode == "boom":
            raise RuntimeError("evaluator exploded")
        if self.mode == "hang":
            return {"ev": lambda o: time.sleep(600), "groups": g, "evaluator": "fake"}

        def ev(o):
            time.sleep(self.delay)
            return 1.0
        return {"ev": ev, "groups": g, "evaluator": "fake"}


class Hang:
    def __call__(self, o):
        time.sleep(600)


class Const:
    def __init__(self, v):
        self.v = v

    def __call__(self, o):
        return self.v


OPTS = {"seed": 18, "n_random": 1000, "max_greedy_evals": None}


def test_deadline_stops_a_slow_search_near_the_budget():
    sup = R.Supervisor(FakeState, ("slow", 0.2), grace_s=30)
    try:
        t0 = time.time()
        res = sup.field("f", 5.0, OPTS, 1.5, Const(0.0))
        dt = time.time() - t0
    finally:
        sup.finish()
    assert res["status"] == "budget" and 3 <= res["evals"] <= 12 and dt < 1.5 + 2.0, (res["status"], res["evals"], dt)
    assert res["class_detail"].startswith("cause not verified (budget:")


def test_an_evaluation_that_never_returns_is_killed_and_the_next_field_restarts():
    sup = R.Supervisor(FakeState, ("hang",), grace_s=1.0)
    try:
        t0 = time.time()
        res = sup.field("f", 5.0, OPTS, 1.0, Const(0.0))
        dt = time.time() - t0
        assert res["status"] == "budget" and res.get("worker_killed") and dt < 2.0 + 2.0, (res, dt)
        assert sup.proc is None                                     # the next field starts a fresh worker
        res2 = sup.field("g", 5.0, OPTS, 1.0, Const(0.0))
        assert res2["status"] == "budget" and res2.get("worker_killed")
    finally:
        sup.finish()


def test_replay_through_the_original_path_is_killed_at_the_deadline():
    sup = R.Supervisor(FakeState, ("slow", 0.0), grace_s=30)     # the fast path matches at once, the replay never returns
    try:
        t0 = time.time()
        res = sup.field("f", 1.0, OPTS, 1.5, Hang())
        dt = time.time() - t0
    finally:
        sup.finish()
    assert res["status"] == "budget during replay" and not res["replay_verified"] and dt < 1.5 + 3.0, (res["status"], dt)
    assert res["ordering"] is None and res["unverified_candidate"]


def test_supervised_replay_that_agrees_gives_a_hit():
    sup = R.Supervisor(FakeState, ("slow", 0.0), grace_s=30)
    try:
        res = sup.field("f", 1.0, OPTS, 30, Const(1.0))
    finally:
        sup.finish()
    assert res["status"] == "hit" and res["replay_verified"] and res["evaluator"] == "fake"


def test_initialization_has_its_own_budget_and_a_recorded_result():
    sup = R.Supervisor(FakeState, ("slow", 0.0, 600), init_budget_s=1.0)
    try:
        t0 = time.time()
        res = sup.field("f", 1.0, OPTS, 5, Const(1.0))
        res2 = sup.field("g", 1.0, OPTS, 5, Const(1.0))          # no second initialization attempt
        dt = time.time() - t0
    finally:
        sup.finish()
    assert res["status"] == "budget during initialization" and res2["status"] == "budget during initialization"
    assert dt < 1.0 + 3.0 and "initialization" in res["class_detail"]


class ScratchHang:
    def __call__(self, o):
        d = os.environ["R2_SCRATCH"]
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "junk"), "w").write("x" * 1000)
        time.sleep(600)


class Big:
    def __call__(self, o):
        return "x" * 20_000_000


def _tmp_calls():
    import glob, tempfile
    return set(glob.glob(os.path.join(tempfile.gettempdir(), "r2call_*")))


def test_killed_replay_leaves_no_scratch_directory():
    before = _tmp_calls()
    assert R.call_bounded(ScratchHang(), {}, 1.5)[0] == "timeout"
    assert _tmp_calls() == before                                  # the supervisor removed the killed child's scratch


def test_large_payload_goes_through_a_file_not_a_blocking_pipe():
    st, v = R.call_bounded(Big(), {}, 60)
    assert st == "ok" and len(v) == 20_000_000


def _slow_get(delay, only=""):
    real = R._get

    def get(path):
        if only in os.path.basename(path):
            time.sleep(delay)
        return real(path)
    return get


def test_bounded_call_result_loaded_after_the_deadline_is_not_accepted(monkeypatch):
    monkeypatch.setattr(R, "_get", _slow_get(2.0))
    assert R.call_bounded(Const(1.0), {}, 1.0)[0] == "timeout"


def _field_with_slow_load(monkeypatch, only, delay, budget, grace):
    sup = R.Supervisor(FakeState, ("fast",), grace_s=grace)
    try:
        sup._start()
        monkeypatch.setattr(R, "_get", _slow_get(delay, only))
        return sup.field("graphs.x.cargo", 1.0, OPTS, budget, Const(1.0))
    finally:
        sup.finish()


def test_supervisor_launches_no_replay_after_a_slow_ordering_load(monkeypatch):
    # Codex round 3: the remaining replay budget is taken after the ordering is loaded (load 1.5 s > field budget 1 s)
    res = _field_with_slow_load(monkeypatch, "orig_", 1.5, 1, 30)
    assert res["status"] == "budget during replay" and not res.get("replay_verified")


def test_supervisor_accepts_no_result_whose_load_outlasts_the_hard_deadline(monkeypatch):
    # Codex round 3: result announced in time, but loading it ends after budget 2 s + grace 0.5 s
    res = _field_with_slow_load(monkeypatch, "result_", 3.0, 2, 0.5)
    assert res["status"] == "budget" and res.get("worker_killed") is True


def test_worker_error_has_the_stub_schema_and_is_persisted():
    sup = R.Supervisor(FakeState, ("boom",), grace_s=30)
    try:
        res = sup.field("graphs.x.cargo", 5.0, OPTS, 5, Const(0.0))
    finally:
        sup.finish()
    assert res["status"] == "error" and res["method"] is None and res["evals"] == 0 and res["ordering"] is None
    assert "evaluator exploded" in res["error"] and res["status"] not in R.TERMINAL


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="POSIX process groups")
def test_kill_tree_signals_the_group_when_the_leader_already_died(tmp_path):
    import multiprocessing as mp, subprocess
    ctx = mp.get_context("fork")
    marker = tmp_path / "alive"

    def leader():
        os.setsid()
        subprocess.Popen([sys.executable, "-c", f"import time; open(r'{marker}','w').write('1'); time.sleep(600)"])
    p = ctx.Process(target=leader)
    p.start()
    p.join()                                                       # the leader exits, its child lives on in the group
    for _ in range(50):
        if marker.exists():
            break
        time.sleep(0.1)
    R._kill_tree(p)                                                # must still signal the group
    time.sleep(0.5)
    out = subprocess.run(["pgrep", "-g", str(p.pid)], capture_output=True, text=True).stdout.strip()
    assert out == ""


# ---- E2 plan from the frozen deviating fields, and the coverage of the outputs
def _r1(items, n=None):
    return {"r1d": {"lists": {"5": items}, "classes": {"5": len(items) if n is None else n}}}


T3 = {"graphs.a.max.cargo": 1.0, "graphs.b.max.cargo": 2.0, "graphs.c.max.npm": 3.0}
ITEMS = [{"eco": "cargo", "field": "graphs.a.max"}, {"eco": "cargo", "field": "graphs.b.max"}, {"eco": "npm", "field": "graphs.c.max"}]


def test_e2_plan_comes_from_the_frozen_fields_and_is_explicit_about_coverage():
    cl = {"classes": {"graphs.a.max.cargo": "identical", "graphs.b.max.cargo": "cause not verified",
                      "graphs.c.max.npm": "not printed"}}
    P = R.e2_plan(_r1(ITEMS), cl, T3, parsed={"fields": {"graphs.a.max.cargo": 1.0}})
    assert P["n_required"] == 3 and P["search"] == ["graphs.b.max.cargo", "graphs.c.max.npm"]
    assert P["not_needed"] == {"graphs.a.max.cargo": "identical"}
    assert P["uncovered_by_parser"] == ["graphs.b.max.cargo", "graphs.c.max.npm"]
    assert R.fields_of(P, T3, "cargo") == ["graphs.b.max.cargo"] and R.fields_of(P, T3, "npm") == ["graphs.c.max.npm"]
    # a preliminary classification that dropped a field (parser omission) does not drop it from the plan
    with pytest.raises(ValueError):
        R.e2_plan(_r1(ITEMS), {"classes": {"graphs.a.max.cargo": "identical"}}, T3)
    with pytest.raises(ValueError):
        R.e2_plan(_r1(ITEMS + [{"eco": "npm", "field": "graphs.zz"}]), cl, T3)       # not a field of the targets
    with pytest.raises(ValueError):
        R.e2_plan(_r1(ITEMS, n=75), cl, T3)                                         # count differs from the frozen 75


def test_tie_outputs_must_cover_the_plan_exactly(tmp_path):
    plan = {"search": ["graphs.b.max.cargo", "graphs.c.max.npm"]}
    ok = {"status": "not found"}
    f1, f2 = tmp_path / "c.json", tmp_path / "n.json"
    f1.write_text(json.dumps({"graphs.b.max.cargo": ok}))
    f2.write_text(json.dumps({"graphs.c.max.npm": {"status": "budget during replay"}}))
    merged, problems = R.check_ties(plan, [str(f1), str(f2)])
    assert problems == [] and len(merged) == 2
    f2.write_text("{}")                                                             # an ecosystem that wrote {} and exited 0
    assert any("no result for graphs.c.max.npm" in x for x in R.check_ties(plan, [str(f1), str(f2)])[1])
    f2.write_text(json.dumps({"graphs.c.max.npm": {"status": "error"}}))            # partial: no terminal status
    assert any("no terminal result" in x for x in R.check_ties(plan, [str(f1), str(f2)])[1])
    f2.write_text(json.dumps({"graphs.c.max.npm": ok, "graphs.b.max.cargo": ok, "graphs.zz.npm": ok}))
    pr = R.check_ties(plan, [str(f1), str(f2)])[1]
    assert any("2 results for graphs.b.max.cargo" in x for x in pr) and any("not planned" in x for x in pr)
    assert any("missing output" in x for x in R.check_ties(plan, [str(f1), str(tmp_path / "none.json")])[1])


def test_shuffle_keeps_gzip_when_the_temp_name_has_no_gz_suffix(tmp_path):
    import gzip
    src = tmp_path / "packages.csv.gz"
    df = pd.DataFrame({"package": list("abcde"), "version": ["1"] * 5, "time": ["2016-01-01 00:00:00 UTC"] * 5, "x": list("vwxyz")})
    df.to_csv(src, index=False)
    new = tmp_path / "packages.csv.gz.new"
    assert R.shuffle_releases(str(src), str(new), 3) == 5
    with gzip.open(new, "rt") as f:                                    # a real gzip file although the name is ".new"
        got = pd.read_csv(f, dtype=str)
    assert sorted(got.package) == list("abcde") and list(got.columns) == list(df.columns)
    os.replace(new, tmp_path / "shuffled.csv.gz")
    assert len(pd.read_csv(tmp_path / "shuffled.csv.gz")) == 5           # and it reads back under its final name
