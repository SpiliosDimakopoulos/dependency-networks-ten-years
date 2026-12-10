"""Amendment R2.E reproduction tools (E1 row-order runs, E2 tie explanation, E3 parser, classes).

CLIs (python r2_repro.py <command> ...):
  shuffle-runs shuffle <packages.csv.gz> <out.csv.gz> --seed N      E1: the release table's rows in a seeded random order
  shuffle-runs collect <runs_dir> <out.json> [--targets T]          E1: per-field range over the runs <runs_dir>/seed_NN/nb_*.txt
  parse-rerun <dump_dir> <out.json> [--saved DIR]                   E3: printed outputs of the rerun -> the 805 fields
  tie-search <pq_dir> <eco> <fields.json> <out.json> [--seed 18 --n-random 10000 --targets T --max-greedy-evals N
                                                      --budget-s S --full-evaluator]; fields.json = classify output or a list
                                                                    E2: greedy then random search, one ordering per tied
                                                                    (package, timestamp) group for the whole field
  e2-plan <r1.json> <classify_noties.json> <out.json> [--parsed P --targets T]     E2 work list from the frozen R1 deviating fields
  classify <parsed.json> <out.json> [--ties f ...] [--plan e2_plan.json] [--targets T]   E3: identical / rounding / tie-explained /
                                                                    cause not verified / not printed per field; with --plan the
                                                                    ties files must hold exactly one terminal result per planned field

Tie model (E2). The frozen code orders the releases of a package by (time, version string); of releases with equal time the
last one is the "latest". An *ordering* assigns each tied (package, timestamp) group a permutation of its versions; the
last element is the latest. A snapshot at month start d takes, per package, the last release by (time, position) among
those with time <= d, so a chosen latest persists in every later month until a newer release supersedes it: there is one
ordering per group for the whole field and every snapshot of the field derives from it. A group is *involved* when its
timestamp is the package's latest time at some month start of the field's window. A hit is stored with its ordering and is
accepted only after a full replay (evaluate again from the ordering as read back from its stored JSON form).
"""
import argparse
import collections
import json
import math
import os
import subprocess
import sys
import tempfile
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SAVED = os.path.join(HERE, "..", "..", "sources", "original")
CLASSES = ("identical", "rounding", "tie-explained", "cause not verified", "not printed")


# ----------------------------------------------------------------------------------------------------------- tie model
def tie_groups(rel, months):
    """{(package, t): sorted versions} for the involved tied groups.
    rel: DataFrame(package, version, t); months: month-start timestamps of the field's window."""
    d = rel[["package", "version", "t"]].drop_duplicates()
    dt = d[d.groupby(["package", "t"]).version.transform("nunique") > 1]
    if dt.empty:
        return {}
    tied = dt[["package", "t"]].drop_duplicates()
    u = d[["package", "t"]].drop_duplicates().sort_values(["package", "t"])
    u["tn"] = u.groupby("package").t.shift(-1)
    tied = tied.merge(u, on=["package", "t"])
    vers = dt.groupby(["package", "t"]).version.apply(lambda s: tuple(sorted(s)))     # tied groups only
    return involved_groups(tied, vers, months)


def involved_groups(tied, vers, months):
    """tied: DataFrame(package, t, tn) of the tied groups (tn = the package's next release time or NaT); vers[(package, t)] =
    the sorted versions. A group is involved when its time is the package's latest at some month start of `months`."""
    months = pd.DatetimeIndex(sorted(months))
    out = {}
    for r in tied.itertuples(index=False):
        i = months.searchsorted(r.t, side="left")  # first month start >= t
        if i < len(months) and (pd.isna(r.tn) or months[i] < r.tn):
            out[(r.package, r.t)] = vers[(r.package, r.t)]
    return out


def default_ordering(groups):
    """The frozen code's order: version string ascending (the last is the latest)."""
    return {k: tuple(sorted(v)) for k, v in groups.items()}


def rank_table(rel, ordering):
    """rel plus column `rank` = position within (package, t): version-ascending by default, the ordering where given."""
    r = rel.drop_duplicates(["package", "version", "t"]).copy()
    r["rank"] = r.groupby(["package", "t"]).version.rank(method="first").astype(int) - 1
    for (pkg, t), vs in ordering.items():
        m = (r.package == pkg) & (r.t == t)
        pos = {v: i for i, v in enumerate(vs)}
        r.loc[m, "rank"] = r.loc[m, "version"].map(pos)
    return r


def latest_at(ranked, d):
    """Series package -> version of the latest release (by time, then rank) among those with time <= d."""
    x = ranked[ranked.t <= pd.Timestamp(d)].sort_values(["package", "t", "rank"])
    return x.groupby("package").tail(1).set_index("package").version


def latest_by_month(rel, ordering, months):
    r = rank_table(rel, ordering)
    return {pd.Timestamp(m): latest_at(r, m).to_dict() for m in months}


def ordering_to_json(ordering):
    return [{"package": k[0], "t": pd.Timestamp(k[1]).isoformat(), "order": list(v)}
            for k, v in sorted(ordering.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))]


def ordering_from_json(items):
    return {(i["package"], pd.Timestamp(i["t"])): tuple(i["order"]) for i in items}


# --------------------------------------------------------------------------------------------------------- matching
def _num(x):
    return isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool)


def matches(value, target):
    """Exact equality for counts (integral target); for decimals the published rounding: the value rounded to 6 decimals
    or to 6 significant digits (pandas/numpy print styles of the notebooks) equals the target.
    # R2-AMBIGUOUS: 'the published rounding' is not stated per field; both print styles of the saved outputs are accepted."""
    if value is None or (_num(value) and math.isnan(value)):
        return target is None or (_num(target) and math.isnan(target))
    if target is None:
        return False
    if not (_num(value) and _num(target)):
        return value == target
    if float(target).is_integer() and float(value).is_integer():
        return float(value) == float(target)
    v = float(value)
    return round(v, 6) == float(target) or float(f"{v:.6g}") == float(target)


def _dist(value, target):
    if _num(value) and _num(target) and not math.isnan(value):
        return abs(float(value) - float(target))
    return 0.0 if matches(value, target) else 1.0


# ----------------------------------------------------------------------------------------------------------- search
def replay(evaluate, ordering, target):
    """Replay of the field from the stored (JSON round-tripped) ordering. The caller passes the ORIGINAL path (the full
    analyze.run evaluator) as `evaluate`; tie_search(verify=...) does that for every hit of a field-local search."""
    stored = ordering_from_json(json.loads(json.dumps(ordering_to_json(ordering))))
    v = evaluate(stored)
    return matches(v, target), v


class Budget(Exception):
    pass


class ReplayBudget(Budget):
    """The deadline passed during the replay of a candidate: the witness stays unverified."""


class Deadline:
    """A monotonic wall-clock deadline (None = no limit)."""

    def __init__(self, budget_s=None):
        self.t_end = None if budget_s is None else time.monotonic() + budget_s

    def remaining(self):
        return None if self.t_end is None else self.t_end - time.monotonic()

    def expired(self):
        r = self.remaining()
        return r is not None and r <= 0


def tie_search(groups, evaluate, target, seed=18, n_random=10000, max_greedy_evals=None, max_passes=3, verify=None,
               budget_s=None, deadline=None, progress=None):
    """Greedy then random search for one ordering per tied group that reproduces `target`; the first candidate that survives
    the replay wins.
    evaluate(ordering) -> value of the field when every snapshot derives from that ordering.
    # R2-AMBIGUOUS: greedy = per group in sorted key order, try each other version as 'latest' (others keep their
    # relative order), keep the one with the smallest distance to the target when it improves; up to 3 passes.
    verify: evaluator of the original path used to replay a candidate (default: `evaluate` itself); it may raise Budget when
    its own deadline passes. A candidate whose replay disagrees is REJECTED (recorded in res["rejected"] with its fast and its
    replay value) and the search goes on; status "hit" and the stored ordering exist only after a successful replay.
    budget_s / deadline: wall-clock budget of this field (a Deadline, shared with the caller's own checks); when it is exhausted
    the search stops with status "budget" and class "cause not verified (budget: k orderings tried)"; when it passes during the
    replay of a candidate the status is "budget during replay" and the witness is not verified (conservative: no hit claimed).
    progress(n): called with the number of evaluations done after each evaluation."""
    keys = sorted(groups, key=lambda k: (k[0], str(k[1])))
    res = {"n_groups": len(keys), "evals": 0, "target": target, "status": "not found", "method": None,
           "replay_verified": False, "ordering": None, "value": None, "class": "cause not verified", "rejected": [],
           "n_rejected": 0}
    budget = [max_greedy_evals]
    dl = deadline if deadline is not None else Deadline(budget_s)
    t_start = time.time()

    def ev(o):
        if dl.expired():
            raise Budget()
        res["evals"] += 1
        if progress is not None:
            progress(res["evals"])
        return evaluate(o)

    def hit(o, v, method):
        try:
            ok, v2 = replay(verify or evaluate, o, target)
        except Budget:
            res.update(status="budget during replay", method=method, unverified_candidate=ordering_to_json(o), value=v,
                       class_detail=f"cause not verified (budget during replay: {res['evals']} orderings tried; "
                                    "witness not verified)")
            raise ReplayBudget()
        if ok:
            res.update(status="hit", method=method, ordering=ordering_to_json(o), value=v, replay_verified=True)
            res["class"] = "reproduced by a tie choice"
            return True
        res["n_rejected"] += 1
        if len(res["rejected"]) < 20:
            res["rejected"].append({"method": method, "fast_value": v, "replay_value": v2, "evals": res["evals"]})
        return False

    try:
        _search(groups, keys, ev, hit, target, seed, n_random, budget, max_passes, res)
    except ReplayBudget:
        pass
    except Budget:
        res.update(status="budget", class_detail=f"cause not verified (budget: {res['evals']} orderings tried)")
    res["seconds"] = round(time.time() - t_start, 1)
    return res


def _search(groups, keys, ev, hit, target, seed, n_random, budget, max_passes, res):
    cur = default_ordering({k: groups[k] for k in keys})
    v = ev(cur)
    if matches(v, target) and hit(cur, v, "default"):
        return res
    best = _dist(v, target)
    for _ in range(max_passes):
        improved = False
        for k in keys:
            vs = cur[k]
            cand_best = None
            for c in vs:
                if c == vs[-1]:
                    continue
                if budget[0] is not None and budget[0] <= 0:
                    break
                if budget[0] is not None:
                    budget[0] -= 1
                o = dict(cur)
                o[k] = tuple(x for x in vs if x != c) + (c,)
                val = ev(o)
                if matches(val, target):
                    if hit(o, val, "greedy"):
                        return res
                    continue                    # rejected by the replay: not a candidate for the greedy step either
                d = _dist(val, target)
                if d < best and (cand_best is None or d < cand_best[0]):
                    cand_best = (d, o)
            if cand_best is not None:
                best, cur, improved = cand_best[0], cand_best[1], True
        if not improved:
            break
    rng = np.random.default_rng(seed)
    for _ in range(n_random):
        o = {k: tuple(groups[k][i] for i in rng.permutation(len(groups[k]))) for k in keys}
        val = ev(o)
        if matches(val, target) and hit(o, val, "random"):
            return res
    return res


# ------------------------------------------------------------------------------------------------- supervision (E2)
# A field search runs in a worker process that is killed when its field deadline plus a grace period has passed (an
# evaluation cannot expire by itself); the replay through the original path (hours on npm) runs in a child of the SUPERVISOR
# that is killed at the deadline. The supervisor has no big data in memory.
TERMINAL = ("hit", "not found", "budget", "budget during replay", "budget during initialization")


def _mp_ctx():
    import multiprocessing as mp
    return mp.get_context("fork" if "fork" in mp.get_all_start_methods() else "spawn")


def _own_group():
    if hasattr(os, "setsid"):
        try:
            os.setsid()
        except OSError:
            pass


_LIVE = []          # processes (worker, replay child) to terminate when the supervisor exits or is terminated
_HOOKED = [False]


def _cleanup_live():
    for p in list(_LIVE):
        _kill_tree(p)


def _hook_exit():
    """atexit and SIGTERM both kill every live worker and replay group (they run in their own sessions)."""
    if _HOOKED[0]:
        return
    _HOOKED[0] = True
    import atexit
    import signal
    atexit.register(_cleanup_live)
    try:
        def on_term(sig, frm):
            _cleanup_live()
            sys.exit(128 + sig)
        signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError):        # not the main thread
        pass


def _kill_tree(p):
    """Kill a child and everything in its process group (POSIX: it leads its own session), also when the child itself
    already died but left descendants."""
    if p is None:
        return
    if hasattr(os, "killpg") and p.pid:
        import signal
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if p.is_alive():
        p.kill()
    p.join(10)
    if p in _LIVE:
        _LIVE.remove(p)


def _put(path, obj):
    """Atomic publication of a payload: tmp file, then rename (a reader sees nothing or everything)."""
    import pickle
    with open(path + ".tmp", "wb") as fh:
        pickle.dump(obj, fh)
    os.replace(path + ".tmp", path)


def _get(path):
    import pickle
    with open(path, "rb") as fh:
        return pickle.load(fh)


def _call_main(path, fn, arg, scratch):
    _own_group()
    os.environ["R2_SCRATCH"] = scratch
    try:
        _put(path, ("ok", fn(arg)))
    except BaseException as ex:
        _put(path, ("error", f"{type(ex).__name__}: {ex}"[:500]))


def call_bounded(fn, arg, timeout_s):
    """fn(arg) in a child process that is killed after timeout_s seconds. The result travels through an atomically written
    file, never through a blocking pipe read, and the scratch directory the child works in (env R2_SCRATCH) is removed here,
    after the child (and its group) is reaped. -> ("ok", value) | ("timeout", None) | ("error", message)"""
    import shutil
    if timeout_s is not None and timeout_s <= 0:
        return "timeout", None
    _hook_exit()
    ctx = _mp_ctx()
    d = tempfile.mkdtemp(prefix="r2call_")
    path = os.path.join(d, "result.pkl")
    p = ctx.Process(target=_call_main, args=(path, fn, arg, os.path.join(d, "scratch")), daemon=True)
    end = None if timeout_s is None else time.monotonic() + timeout_s
    try:
        p.start()
        _LIVE.append(p)
        p.join(timeout_s)
        if p.is_alive():
            r = ("timeout", None)
        elif os.path.exists(path):
            r = _get(path)
            if end is not None and time.monotonic() > end:   # result loaded only after the deadline: not accepted
                r = ("timeout", None)
        else:
            r = ("error", "child exited without a result")
    finally:
        _kill_tree(p)
        shutil.rmtree(d, ignore_errors=True)
    return r


def _peak_rss_mb():
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    except Exception:
        return None


def _worker_field(state, key, target, opts, budget_s, conn, tmpdir):
    dl = Deadline(budget_s)
    last = [0.0]

    def progress(n):
        now = time.monotonic()
        if now - last[0] > 0.5:
            last[0] = now
            conn.send(("progress", n))

    def orig(ordering):                          # the original path, run and bounded by the supervisor
        path = os.path.join(tmpdir, f"orig_{os.getpid()}.pkl")
        _put(path, ordering)
        conn.send(("orig", path))
        st, val = conn.recv()
        if st == "ok":
            return val
        if st == "timeout":
            raise Budget()
        raise RuntimeError(val)

    t0 = time.time()
    prep = state.prepare(key)                    # inside the field deadline (evaluator construction, group loading)
    res = tie_search(prep["groups"], prep["ev"] or orig, target, verify=orig, deadline=dl, progress=progress, **opts)
    res["evaluator"] = prep.get("evaluator")
    res.update(prep.get("extra") or {})
    res["seconds"] = round(time.time() - t0, 1)
    res["worker_peak_rss_mb"] = _peak_rss_mb()
    return res


def _worker_main(conn, factory, fargs, tmpdir):
    _own_group()
    try:
        state = factory(*fargs)
    except BaseException as ex:
        conn.send(("init_error", f"{type(ex).__name__}: {ex}"[:500]))
        return
    conn.send(("ready", None))
    while True:
        try:
            m = conn.recv()
        except (EOFError, OSError):
            return
        if m[0] == "stop":
            return
        _, key, target, opts, budget_s = m
        try:
            res = _worker_field(state, key, target, opts, budget_s, conn, tmpdir)
        except BaseException as ex:
            res = _stub("error", f"cause not verified (error: {type(ex).__name__}: {ex})"[:500], 0, target, field=key,
                        error=f"{type(ex).__name__}: {ex}"[:500])
        path = os.path.join(tmpdir, f"result_{os.getpid()}.pkl")
        _put(path, res)
        conn.send(("result", path))


def _stub(status, detail, evals, target, **kw):
    d = {"status": status, "evals": evals, "target": target, "method": None, "replay_verified": False, "ordering": None,
         "value": None, "class": "cause not verified", "class_detail": detail}
    d.update(kw)
    return d


class Supervisor:
    """Runs the field searches of one ecosystem in a worker that builds its state once (`factory(*fargs)`, budget
    init_budget_s; the state offers prepare(key) -> {"ev", "groups", ...}) and is killed by the monotonic deadline of a field
    (budget_s + grace_s) when an evaluation does not return; the next field starts a fresh worker. `orig` (picklable
    callable, per field) is the original path, called in a killed-at-the-deadline child for every replay or full evaluation."""

    def __init__(self, factory, fargs=(), init_budget_s=None, grace_s=60.0):
        self.factory, self.fargs, self.init_budget_s, self.grace_s = factory, fargs, init_budget_s, grace_s
        self.proc = self.conn = None
        self.init_failed = None
        self.tmp = tempfile.mkdtemp(prefix="r2sup_")      # payload files of the worker (orderings, results); removed by closing

    def finish(self):
        """close() and remove the payload directory (the supervisor is done)."""
        import shutil
        self.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def close(self):
        if self.conn is not None:
            try:
                self.conn.send(("stop",))
            except (OSError, ValueError):
                pass
        _kill_tree(self.proc)
        self.proc = self.conn = None

    def _start(self):
        t0 = time.monotonic()
        _hook_exit()
        ctx = _mp_ctx()
        a, b = ctx.Pipe()
        p = ctx.Process(target=_worker_main, args=(b, self.factory, self.fargs, self.tmp), daemon=True)
        p.start()
        _LIVE.append(p)
        b.close()
        self.proc, self.conn = p, a
        while True:
            left = None if self.init_budget_s is None else self.init_budget_s - (time.monotonic() - t0)
            if left is not None and left <= 0:
                self.close()
                self.init_failed = ("budget during initialization",
                                    f"cause not verified (budget: initialization of the ecosystem exceeded {self.init_budget_s:g} s)")
                return
            if a.poll(1.0 if left is None else min(left, 1.0)):
                try:
                    m = a.recv()
                except (EOFError, OSError):
                    m = ("init_error", "worker exited during initialization")
                if m[0] == "ready":
                    return
                self.close()
                self.init_failed = ("error", "initialization failed: " + str(m[1]))
                return
            if not p.is_alive():
                self.close()
                self.init_failed = ("error", "initialization failed: worker exited")
                return

    def field(self, key, target, opts, budget_s, orig):
        if self.init_failed is None and self.proc is None:
            self._start()
        if self.init_failed:
            return _stub(self.init_failed[0], self.init_failed[1], 0, target, evaluator=None)
        inf = float("inf")
        t_end = inf if budget_s is None else time.monotonic() + budget_s
        hard = inf if budget_s is None else t_end + self.grace_s
        evals = 0
        self.conn.send(("job", key, target, opts, budget_s))
        while True:
            left = hard - time.monotonic()
            if left <= 0:
                self.close()
                return _stub("budget", f"cause not verified (budget: {evals} orderings tried)", evals, target,
                             worker_killed=True)
            ok = False
            try:
                ok = self.conn.poll(min(left, 0.5))
                m = self.conn.recv() if ok else None
            except (EOFError, OSError):
                self.close()
                return _stub("error", "worker died", evals, target)
            if not ok:
                if not self.proc.is_alive():
                    self.close()
                    return _stub("error", "worker exited without a result", evals, target)
                continue
            if m[0] == "progress":
                evals = m[1]
            elif m[0] == "orig":
                try:
                    ordering = _get(m[1])
                    os.remove(m[1])
                    # the remaining budget is taken AFTER the payload is loaded: a slow load never launches a replay
                    # past the field deadline (call_bounded returns "timeout" at once when nothing is left)
                    rem = None if budget_s is None else t_end - time.monotonic()
                    reply = call_bounded(orig, ordering, rem)
                except (OSError, ValueError, EOFError) as ex:
                    reply = ("error", f"payload unreadable: {ex}")
                self.conn.send(reply)
            elif m[0] == "result":
                now = time.monotonic()
                if now > hard:                      # completed after the hard deadline: not accepted
                    self.close()
                    return _stub("budget", f"cause not verified (budget: {evals} orderings tried)", evals, target,
                                 worker_killed=True)
                try:
                    res = _get(m[1])
                    os.remove(m[1])
                except (OSError, ValueError, EOFError) as ex:
                    self.close()
                    return _stub("error", f"result unreadable: {ex}", evals, target)
                if time.monotonic() > hard:         # the load itself outlasted the hard deadline: not accepted either
                    self.close()
                    return _stub("budget", f"cause not verified (budget: {evals} orderings tried)", evals, target,
                                 worker_killed=True)
                if now > t_end:
                    res["finished_in_grace"] = True
                return res


class EcoState:
    """Worker-side state of one ecosystem: the field-local evaluator (r2_tiefast.FieldLocal), built once."""

    def __init__(self, pq_dir, eco, full_only=False):
        self.pq_dir, self.eco, self.fl = pq_dir, eco, None
        if not full_only:
            import r2_tiefast
            self.fl = r2_tiefast.FieldLocal(pq_dir, eco)

    def prepare(self, key):
        if self.fl is not None:
            import r2_tiefast
            try:
                ev = self.fl.evaluator(key)
                return {"ev": ev, "groups": self.fl.effective_groups_for(key), "evaluator": "field-local",
                        "extra": {"n_involved_groups": len(self.fl.groups_for(key)), "n_effective_groups": self.fl.n_effective(key),
                                  "cache": self.fl.cache_state()}}
            except r2_tiefast.Unsupported:
                return {"ev": None, "groups": self.fl.months_groups, "evaluator": "full"}   # every evaluation = the original path
        import duckdb
        r = duckdb.connect().execute(
            f"SELECT package, version, TRY_CAST(replace(CAST(time AS VARCHAR), ' UTC', '') AS TIMESTAMP) t "
            f"FROM '{self.pq_dir}/s0_releases.parquet' WHERE eco='{self.eco}' AND t IS NOT NULL").df()
        return {"ev": None, "groups": tie_groups(r, pd.date_range("2012-01-01", "2017-01-01", freq="MS")), "evaluator": "full"}


class OriginalPath:
    """Picklable evaluator of the original path (analyze.run on s0) for one field; each call uses a scratch directory."""

    def __init__(self, pq_dir, eco, key):
        self.pq_dir, self.eco, self.key = pq_dir, eco, key

    def __call__(self, ordering):
        import shutil
        wd = os.environ.get("R2_SCRATCH") or tempfile.mkdtemp(prefix="r2tie_")   # call_bounded's scratch: removed by the supervisor
        os.makedirs(wd, exist_ok=True)
        try:
            return analyze_evaluator(self.pq_dir, self.eco, self.key, workdir=wd)(ordering)
        finally:
            if not os.environ.get("R2_SCRATCH"):
                shutil.rmtree(wd, ignore_errors=True)


# ------------------------------------------------------------------------ evaluator on S0 (server use; heavy)
def ordered_source_class():
    """p18lib.Source subclass whose load() re-ranks releases by a given tie ordering (release ids permuted inside each tied
    group; dependency rows follow their release). Imported lazily (duckdb, igraph)."""
    import p18lib as L

    class OrderedSource(L.Source):
        ordering = None  # {(package, t): versions}

        def load(self, eco):
            c = super().load(eco)
            if self.ordering:
                rows = [(p, str(pd.Timestamp(t)), v, i) for (p, t), vs in self.ordering.items() for i, v in enumerate(vs)]
                c.register("ord_df", pd.DataFrame(rows, columns=["package", "ts", "version", "rk"]))
                c.execute("""CREATE OR REPLACE TEMP TABLE rid_map AS SELECT rid old_rid, (row_number() OVER (
                    ORDER BY pid, t, coalesce(rk, 0), version, rid))::BIGINT - 1 new_rid FROM (
                    SELECT rel.rid, rel.pid, rel.t, rel.version, o.rk FROM rel JOIN pk USING (pid)
                    LEFT JOIN ord_df o ON o.package = pk.package AND o.version = rel.version
                         AND CAST(rel.t AS TIMESTAMP) = CAST(o.ts AS TIMESTAMP))""")
                c.execute("UPDATE rel SET rid = m.new_rid FROM rid_map m WHERE rel.rid = m.old_rid")
                c.execute("UPDATE dep SET rid = m.new_rid FROM rid_map m WHERE dep.rid = m.old_rid")
            return c

    return OrderedSource


def analyze_evaluator(pq_dir, eco, target_key, workdir=None):
    """evaluate(ordering) -> the port's value of the field `target_key` (a key of flat(orig_targets), ecosystem token
    removed as in results_r1) for config s0 on <pq_dir>/s0_*.parquet, every snapshot from the one ordering.
    # R2-AMBIGUOUS: re-running analyze.run('s0', eco) once per candidate ordering is the literal reading of 'replay of the
    # field'; for npm/Packagist/RubyGems each evaluation is a full month series (hours) - budget on the server."""
    workdir = workdir or tempfile.mkdtemp(prefix="r2tie_")
    os.environ["P18_OUT"] = workdir
    os.environ["P18_DATA"] = os.path.dirname(os.path.abspath(pq_dir))
    import analyze
    import p18lib as L
    from summarize import summarize, flat
    analyze.PQ, analyze.OUT = os.path.abspath(pq_dir), workdir      # the module may have been imported with other paths
    OS = ordered_source_class()
    part = target_key.split(".")[0]
    mk = ".".join(x for x in target_key.split(".")[1:] if x != eco)

    def evaluate(ordering):
        class S(OS):
            pass
        S.ordering = ordering
        old = L.Source
        L.Source = S
        analyze.L.Source = S
        try:
            analyze.run("s0", eco)
        finally:
            L.Source = old
            analyze.L.Source = old
        out = json.load(open(f"{workdir}/s0/{eco}.json"))
        return flat(summarize(out)[part]).get(mk)
    return evaluate


# ------------------------------------------------------------------------------------------------ parser (E3)
def _flat(d, p=""):
    o = {}
    for k, v in (d or {}).items():
        kk = f"{p}.{k}" if p else str(k)
        if isinstance(v, dict):
            o.update(_flat(v, kk))
        else:
            o[kk] = v
    return o


def parse_rerun(dump_dir, saved_dir=DEFAULT_SAVED):
    """Printed outputs of the rerun (nb_graphs.txt, nb_activity.txt, the dump format of r1_nbcompare.py) -> the fields of
    orig_targets.json by the R1 parser rules (build_targets.py, fixed line ranges) when the dump has the saved line layout.
    A notebook that is missing, has another layout or does not parse contributes no fields (class 'not printed').
    -> {"fields": {"graphs.<key>": value, ...}, "status": {notebook: ok | missing | layout differs | parse failed: ...}}"""
    from r1_nbcompare import layout
    saved = {k: open(f"{saved_dir}/nb_{k}.txt", encoding="utf-8", newline="").read().replace("\r\n", "\n")
             for k in ("graphs", "activity")}
    texts, status = {}, {}
    for k in saved:
        p = f"{dump_dir}/nb_{k}.txt"
        if not os.path.exists(p):
            status[k] = "missing"
            continue
        t = open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")
        if layout(t) != layout(saved[k]):
            status[k] = "layout differs"
            continue
        texts[k], status[k] = t, "ok"
    fields = {}
    for k in texts:
        with tempfile.TemporaryDirectory() as td:
            for j in saved:  # the other notebook is the saved dump, so build_targets.py always has both files
                with open(f"{td}/nb_{j}.txt", "w", encoding="utf-8", newline="") as fh:
                    fh.write(texts[k] if j == k else saved[j])
            r = subprocess.run([sys.executable, os.path.join(HERE, "build_targets.py"), td], cwd=td, capture_output=True,
                               text=True)
            if r.returncode != 0:
                status[k] = "parse failed: " + r.stderr.strip().splitlines()[-1][:200] if r.stderr.strip() else "parse failed"
                continue
            T = json.load(open(f"{td}/orig_targets.json"))
            fields.update({f"{k}.{kk}": v for kk, v in _flat(T[k]).items()})
    return {"fields": fields, "status": status}


def target_fields(targets_path=os.path.join(HERE, "orig_targets.json")):
    T = json.load(open(targets_path))
    return {f"{p}.{k}": v for p in T for k, v in _flat(T[p]).items()}


def _tol_ok(tv, mv):
    """The R1 tolerance of results_r1.py (rounding of the printed values)."""
    if _num(tv) and _num(mv):
        d = abs(mv - tv)
        return d <= max(0.0005, 1e-5 * abs(tv)) or (abs(tv) >= 1e5 and d / abs(tv) < 5e-6)
    return tv == mv or (tv is None and mv in (None, 0, 0.0))


def classify(parsed_fields, targets, ties=None):
    """Per field of `targets`: identical (equal), rounding (within the R1 printing tolerance), tie-explained (differs, and
    a replay-verified ordering reproduces the published value: ties[key]['replay_verified']), cause not verified, or
    not printed (absent from the rerun's parsed fields). -> {"classes": {key: class}, "counts": {class: n}}"""
    ties = ties or {}
    cls = {}
    for k, tv in targets.items():
        if k not in parsed_fields:
            cls[k] = "not printed"
            continue
        mv = parsed_fields[k]
        if mv == tv or (tv is None and mv is None):
            cls[k] = "identical"
        elif _tol_ok(tv, mv):
            cls[k] = "rounding"
        elif (ties.get(k) or {}).get("status") == "hit" and (ties.get(k) or {}).get("replay_verified"):
            cls[k] = "tie-explained"
        else:
            cls[k] = "cause not verified"
    return {"classes": cls, "counts": {c: sum(1 for v in cls.values() if v == c) for c in CLASSES}}


def fields_of(obj, targets, eco):
    """The fields to search for one ecosystem. `obj` is either a list of field names / {"eco","field"} items, or the output of
    `classify` ({"classes": {key: class}, "counts": ...}): then the fields of that ecosystem classed `cause not verified`
    (printed, outside the rounding tolerance, no tie hit yet). Keys carry the ecosystem as one of their dot parts."""
    if isinstance(obj, dict) and "search" in obj:            # the E2 plan (e2_plan): driven by the frozen deviating fields
        items = obj["search"]
    elif isinstance(obj, dict):
        cl = obj.get("classes", {})
        items = [k for k, c in cl.items() if c == "cause not verified"]
    else:
        items = obj
    keys = resolve_field_keys(items, targets)
    return [k for k in keys if eco in k.split(".")]


def resolve_field_keys(items, targets):
    """Field names -> keys of targets. An item is a full key, or {"eco","field"} as in results/r1.json r1d lists
    (field = '<part>.<key without the ecosystem token>')."""
    keys = []
    for it in items:
        if isinstance(it, str):
            if it in targets:
                keys.append(it)
            continue
        e, f = it["eco"], it["field"]
        for k in targets:
            ks = k.split(".")
            if e in ks and ".".join(x for x in ks if x != e) == f:
                keys.append(k)
                break
    return keys


SEARCH_CLASSES = ("cause not verified", "not printed")      # classes of the rerun parse that still need a tie search


def e2_plan(r1, noties, targets, parsed=None, expect=None):
    """The E2 work list from the FROZEN R1 deviating fields (results/r1.json r1d.lists['5'], 75), not from a preliminary
    classification. `noties` = classify output without ties. A deviating field whose rerun value is identical or within the
    rounding tolerance has a known cause and is not searched; every other one (cause not verified, not printed) is.
    Raises ValueError when a frozen field is not a field of `targets`, is listed twice, is missing from the classification, or
    the count differs from the frozen one. -> {"required", "search", "not_needed", "uncovered_by_parser", ...}"""
    items = r1["r1d"]["lists"]["5"]
    n_expect = expect if expect is not None else r1["r1d"]["classes"]["5"]
    keys = []
    for it in items:
        k = resolve_field_keys([it], targets)
        if len(k) != 1:
            raise ValueError(f"frozen deviating field {it.get('eco')}/{it.get('field')} is not a field of orig_targets")
        keys.append(k[0])
    if len(keys) != len(set(keys)):
        raise ValueError("a frozen deviating field is listed twice")
    if len(keys) != n_expect:
        raise ValueError(f"{len(keys)} frozen deviating fields found, {n_expect} expected")
    cl = noties.get("classes", {})
    miss = [k for k in keys if k not in cl]
    if miss:
        raise ValueError(f"fields missing from the classification: {miss[:5]}")
    search = [k for k in keys if cl[k] in SEARCH_CLASSES]
    not_needed = {k: cl[k] for k in keys if cl[k] not in SEARCH_CLASSES}
    unc = sorted(k for k in keys if parsed is not None and k not in (parsed.get("fields") or {}))
    return {"n_required": len(keys), "required": keys, "search": search, "not_needed": not_needed,
            "uncovered_by_parser": unc, "parser_status": (parsed or {}).get("status")}


def check_ties(plan, tie_files):
    """Exactly one terminal result per planned field, from THIS run's files (named explicitly, all must exist); nothing else.
    -> (merged results, list of problems)"""
    problems, merged, seen = [], {}, collections.Counter()
    for f in tie_files:
        if not os.path.exists(f):
            problems.append(f"missing output {f}")
            continue
        try:
            d = json.load(open(f))
        except ValueError:
            problems.append(f"unreadable output {f}")
            continue
        for k, v in d.items():
            seen[k] += 1
            merged[k] = v
    want = set(plan["search"])
    for k in sorted(want):
        if seen[k] == 0:
            problems.append(f"no result for {k}")
        elif seen[k] > 1:
            problems.append(f"{seen[k]} results for {k}")
        elif merged[k].get("status") not in TERMINAL:
            problems.append(f"no terminal result for {k} (status {merged[k].get('status')!r})")
    for k in sorted(set(seen) - want):
        problems.append(f"result for a field that is not planned: {k}")
    return merged, problems


# ----------------------------------------------------------------------------------------------------------- E1
def shuffle_releases(src, dst, seed):
    df = pd.read_csv(src, dtype=str, keep_default_na=False)
    df = df.iloc[np.random.default_rng(seed).permutation(len(df))]
    # dst may be "<name>.csv.gz.new" (r2_orignb.sh): the compression follows the SOURCE name, not the temporary one
    df.to_csv(dst, index=False, lineterminator=chr(10), compression="gzip" if str(src).endswith(".gz") else None)
    return len(df)


def collect_runs(runs_dir, targets):
    """<runs_dir>/seed_NN/nb_graphs.txt, nb_activity.txt -> per field: values per seed, min, max, range (E1)."""
    seeds = sorted(d for d in os.listdir(runs_dir) if d.startswith("seed_") and os.path.isdir(f"{runs_dir}/{d}"))
    per = {}
    for s in seeds:
        per[s] = parse_rerun(f"{runs_dir}/{s}")
    out = {}
    for k, tv in targets.items():
        vals = [per[s]["fields"].get(k) for s in seeds]
        nums = [v for v in vals if _num(v) and not math.isnan(v)]
        out[k] = {"orig": tv, "values": vals, "n_runs": len(nums), "min": min(nums) if nums else None,
                  "max": max(nums) if nums else None, "range": (max(nums) - min(nums)) if nums else None,
                  "moved": bool(nums) and max(nums) != min(nums)}
    return {"seeds": seeds, "status": {s: per[s]["status"] for s in seeds}, "fields": out,
            "n_fields_moved": sum(1 for v in out.values() if v["moved"])}


# ------------------------------------------------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shuffle-runs")
    ss = s.add_subparsers(dest="what", required=True)
    a = ss.add_parser("shuffle")
    a.add_argument("src")
    a.add_argument("dst")
    a.add_argument("--seed", type=int, required=True)
    a = ss.add_parser("collect")
    a.add_argument("runs_dir")
    a.add_argument("out")
    a.add_argument("--targets", default=os.path.join(HERE, "orig_targets.json"))
    p = sub.add_parser("parse-rerun")
    p.add_argument("dump_dir")
    p.add_argument("out")
    p.add_argument("--saved", default=DEFAULT_SAVED)
    t = sub.add_parser("tie-search")
    t.add_argument("pq_dir")
    t.add_argument("eco")
    t.add_argument("fields")
    t.add_argument("out")
    t.add_argument("--seed", type=int, default=18)
    t.add_argument("--n-random", type=int, default=10000)
    t.add_argument("--max-greedy-evals", type=int, default=None)
    t.add_argument("--budget-s", type=float, default=None, help="wall-clock budget per field (seconds); see tie_search")
    t.add_argument("--init-budget-s", type=float, default=None, help="budget of the ecosystem initialization (seconds)")
    t.add_argument("--grace-s", type=float, default=60.0, help="a worker whose evaluation outlasts the field budget by this is killed")
    t.add_argument("--full-evaluator", action="store_true", help="search with the full analyze.run path (slow; tests)")
    t.add_argument("--targets", default=os.path.join(HERE, "orig_targets.json"))
    e = sub.add_parser("e2-plan")
    e.add_argument("r1")
    e.add_argument("noties")
    e.add_argument("out")
    e.add_argument("--parsed", default=None)
    e.add_argument("--targets", default=os.path.join(HERE, "orig_targets.json"))
    c = sub.add_parser("classify")
    c.add_argument("parsed")
    c.add_argument("out")
    c.add_argument("--ties", nargs="*", default=None, help="tie_search outputs (one per ecosystem); merged")
    c.add_argument("--plan", default=None, help="e2_plan output: the ties files must cover it exactly")
    c.add_argument("--targets", default=os.path.join(HERE, "orig_targets.json"))
    A = ap.parse_args(argv)
    if A.cmd == "shuffle-runs" and A.what == "shuffle":
        print("rows", shuffle_releases(A.src, A.dst, A.seed))
    elif A.cmd == "shuffle-runs":
        R = collect_runs(A.runs_dir, target_fields(A.targets))
        json.dump(R, open(A.out, "w"), indent=1)
        print("seeds", len(R["seeds"]), "fields moved", R["n_fields_moved"])
    elif A.cmd == "parse-rerun":
        R = parse_rerun(A.dump_dir, A.saved)
        json.dump(R, open(A.out, "w"), indent=1)
        print(R["status"], len(R["fields"]), "fields")
    elif A.cmd == "e2-plan":
        T = target_fields(A.targets)
        try:
            P = e2_plan(json.load(open(A.r1)), json.load(open(A.noties)), T,
                        json.load(open(A.parsed)) if A.parsed else None)
        except ValueError as ex:
            print("E2 PLAN FAILED:", ex)
            sys.exit(2)
        json.dump(P, open(A.out, "w"), indent=1)
        print("required", P["n_required"], "search", len(P["search"]), "not needed", len(P["not_needed"]),
              "not covered by the parser", len(P["uncovered_by_parser"]))
    elif A.cmd == "tie-search":
        T = target_fields(A.targets)
        keys = fields_of(json.load(open(A.fields)), T, A.eco)
        res = {}
        if not keys:
            json.dump(res, open(A.out, "w"), indent=1, default=str)
            print(A.eco, "no deviating field")
            return
        opts = {"seed": A.seed, "n_random": A.n_random, "max_greedy_evals": A.max_greedy_evals}
        sup = Supervisor(EcoState, (A.pq_dir, A.eco, A.full_evaluator), init_budget_s=A.init_budget_s, grace_s=A.grace_s)
        t_all = time.time()
        try:
            for k in keys:
                t0 = time.time()
                res[k] = sup.field(k, T[k], opts, A.budget_s, OriginalPath(A.pq_dir, A.eco, k))
                res[k]["seconds"] = round(time.time() - t0, 1)
                print(k, res[k]["status"], res[k].get("method"), res[k].get("evals"), res[k]["seconds"], "s", flush=True)
                json.dump(res, open(A.out, "w"), indent=1, default=str)
        finally:
            sup.finish()
        print(A.eco, len(keys), "fields", round(time.time() - t_all), "s")
        json.dump(res, open(A.out, "w"), indent=1, default=str)
        bad = [k for k, v in res.items() if v.get("status") not in TERMINAL]
        if bad:
            for k in bad:
                print("NO TERMINAL RESULT:", k, "-", res[k].get("error") or res[k].get("class_detail"))
            sys.exit(3)
    elif A.cmd == "classify":
        P = json.load(open(A.parsed))
        ties = {}
        if A.plan:
            merged, problems = check_ties(json.load(open(A.plan)), A.ties or [])
            if problems:
                print("E2 COVERAGE FAILED:", *problems[:20], sep="\n  ")
                if os.path.exists(A.out):
                    os.remove(A.out)
                sys.exit(2)
            ties = merged
        else:
            for f in (A.ties or []):
                if os.path.exists(f):
                    ties.update(json.load(open(f)))
        R = classify(P["fields"], target_fields(A.targets), ties)
        R["status"] = P.get("status")
        R["budget_exhausted"] = {k: v["class_detail"] for k, v in ties.items() if v.get("status", "").startswith("budget")}
        json.dump(R, open(A.out, "w"), indent=1)
        print(R["counts"])


if __name__ == "__main__":
    main()
