#!/bin/bash
# Code-path test of the R2 graph configurations on the make_fixture.py data (CRAN and Cargo, small; run on C:).
# usage: bash r2_fixture_test.sh <repo root> <work dir on C:> <fixture P18_DATA>
# Checks: s2xro and rgx run and carry the r2 block (documented keys); P18_R2=1 runs on s0 s2x s2xo s1l s2l write only the side
# file and leave the stored main output byte-identical; s2xro equals s2xo run on an S2 from which the removed packages were
# deleted (so s2xro differs from s2xo only by those packages); r2 measures agree with the frozen ones (share above 80 vs
# lorenz80, tr share vs median, depth share vs the frozen depth bins); sample frame of cargo is consistent.
set -u
REPO=$1 W=$2 DATA=$3
mkdir -p "$W"; rm -rf "$W/code" "$W/data" "$W/data_ro"
cp -r "$REPO/analysis/code" "$W/code"
mkdir -p "$W/data/pq" "$W/data/tmp" "$W/data_ro/pq" "$W/data_ro/tmp"
cp "$DATA"/pq/*.parquet "$W/data/pq/"
cd "$W/code"; rm -rf out logs; mkdir -p out/r1 logs
export P18_DATA=$W/data P18_OUT=out P18_PROCS=1 P18_MEM=4GB P18_ECOS=cran,cargo
fail=0
step() { local n=$1; shift; if python -W ignore "$@" > "logs/$n.txt" 2>&1; then echo "ok   $n"; else fail=1; echo "FAIL $n"; tail -5 "logs/$n.txt"; fi; }
# registry-rebuild source "rg" (R2.C1): S1 layout; here a copy of S0 with the registry kind names
python -W ignore -I - "$W/data/pq" <<'EOF' || fail=1
import sys, duckdb
pq = sys.argv[1]
c = duckdb.connect()
c.execute(f"""COPY (SELECT eco, package, version, substr(time, 1, 19) published FROM '{pq}/s0_releases.parquet'
  WHERE eco IN ('cran','cargo')) TO '{pq}/rg_releases.parquet'""")
c.execute(f"""COPY (SELECT eco, package, version, dependency, CASE eco WHEN 'cran' THEN 'imports' ELSE 'normal' END kind
  FROM '{pq}/s0_deps.parquet' WHERE eco IN ('cran','cargo')) TO '{pq}/rg_deps.parquet'""")
# S2 without the removed packages, for the s2xro equivalence check
d = sys.argv[1].replace("/data/pq", "/data_ro/pq")
for f in ("s0_releases", "s0_deps", "s1_releases", "s1_deps"):
    c.execute(f"COPY (SELECT * FROM '{pq}/{f}.parquet') TO '{d}/{f}.parquet'")
c.execute(f"CREATE TABLE gone AS SELECT id, name, eco FROM '{pq}/s2_packages.parquet' WHERE lower(coalesce(status, '')) IN ('removed','unpublished')")
c.execute(f"COPY (SELECT * FROM '{pq}/s2_packages.parquet' WHERE id NOT IN (SELECT id FROM gone)) TO '{d}/s2_packages.parquet'")
c.execute(f"COPY (SELECT * FROM '{pq}/s2_versions.parquet' WHERE package_id NOT IN (SELECT id FROM gone)) TO '{d}/s2_versions.parquet'")
c.execute(f"""COPY (SELECT * FROM '{pq}/s2_deps.parquet' WHERE package_id NOT IN (SELECT id FROM gone)
  AND NOT EXISTS (SELECT 1 FROM gone g WHERE g.eco = ecosystem AND g.name = package_name)) TO '{d}/s2_deps.parquet'""")
print("removed packages in the fixture:", c.execute("SELECT count(*) FROM gone").fetchone()[0])
EOF
step coverage r1_extra.py coverage
for e in cran cargo; do
  step s2xo_$e analyze.py s2xo $e
  step s2xro_$e analyze.py s2xro $e
  step rgx_$e analyze.py rgx $e
done
for c in s0 s1l s2l s2x; do for e in cran cargo; do step ${c}_$e analyze.py $c $e; done; done
mkdir -p logs/before; for c in s0 s1l s2l s2x s2xo; do mkdir -p logs/before/$c; cp out/$c/*.json logs/before/$c/; done
# R2-only runs of existing configurations: side files, stored outputs untouched
export P18_R2=1
for c in s0 s1l s2l s2x s2xo; do for e in cran cargo; do step r2only_${c}_$e analyze.py $c $e; done; done
unset P18_R2
python - <<'EOF2' || fail=1
# the R2-only run adds the key "r2" and nothing else: the new file without that key, written in the same format, is the stored file
import glob, json, sys
bad = 0
for p in sorted(x.replace("\\", "/") for x in glob.glob("logs/before/*/*.json")):
    old = open(p, "rb").read().decode("utf-8").replace(chr(13) + chr(10), chr(10))   # Windows text mode writes CRLF
    cur = p.replace("logs/before/", "out/")
    d = json.load(open(cur, encoding="utf-8"))
    has = d.pop("r2", None) is not None
    if not has or json.dumps(d, indent=0, default=str) != old:
        bad += 1; print("FAIL", cur, "r2 added:", has)
print(("FAIL" if bad else "ok  ") + " R2-only runs: stored outputs unchanged but for the added key r2")
sys.exit(1 if bad else 0)
EOF2
# s2xo on S2 minus the removed packages (the equivalence reference for s2xro)
(export P18_DATA=$W/data_ro P18_OUT=out_ro; mkdir -p out_ro/r1; cp out/r1/cutoff.json out_ro/r1/
 for e in cran cargo; do step s2xo_ro_$e analyze.py s2xo $e; done)
python - <<'EOF' || fail=1
import json, sys
import pandas as pd
import analyze, r2x
ok = True
def chk(cond, msg):
    global ok
    print(("ok   " if cond else "FAIL ") + msg)
    ok &= bool(cond)
J = lambda p: json.load(open(p))
KEYS = ["version", "config", "eco", "source", "cutoff", "c_e", "snapshots", "share_above_80_in", "n_required_in",
        "tr_out_share_ge", "n_dependent", "depth_ge", "n_toplevel", "years"]
for e in ("cran", "cargo"):
    for cfg in ("s2xro", "rgx"):
        o = J(f"out/{cfg}/{e}.json")
        chk("r2" in o and all(k in o["r2"] for k in KEYS), f"{cfg} {e}: r2 block with the documented keys")
        chk(all(k in o["r2"]["f14"] for k in ("pre", "post")), f"{cfg} {e}: f14 interval summary")
    for cfg in ("s0", "s1l", "s2l", "s2x", "s2xo"):
        r = analyze.load_r2("out", cfg, e)
        chk(r and all(k in r for k in KEYS), f"{cfg} {e}: side file r2 block")
        chk(bool(r["snapshot_hash"]) == (cfg in ("s2x", "s2xo")), f"{cfg} {e}: snapshot hash only for s2x/s2xo")
    # s2xro == s2xo on S2 without the removed packages: every monthly frozen value and the activity counts
    a, b, x = J(f"out/s2xro/{e}.json"), J(f"out_ro/s2xo/{e}.json"), J(f"out/s2xo/{e}.json")
    chk(a["months"] == b["months"], f"{e}: s2xro months == s2xo on S2 minus removed packages")
    chk({k: a["activity"][k] for k in ("packages", "releases", "dependencies", "sn_dependencies", "monthly_updates")} ==
        {k: b["activity"][k] for k in ("packages", "releases", "dependencies", "sn_dependencies", "monthly_updates")},
        f"{e}: s2xro activity == reference")
    last = max(a["months"])
    chk(a["months"][last]["vcount"] < x["months"][last]["vcount"], f"{e}: s2xro has fewer packages than s2xo "
        f"({a['months'][last]['vcount']} vs {x['months'][last]['vcount']})")
    chk(a["months"][last]["ecount"] <= x["months"][last]["ecount"], f"{e}: s2xro has no more rows than s2xo")
    # r2 vs frozen measures, s2xro (full run)
    r = a["r2"]
    for m, v in r["share_above_80_in"].items():
        f = a["months"][m].get("lorenz80_in")
        n = r["n_required_in"][m]
        if v is None or f is None:
            continue
        if not (f - 1e-12 <= v <= f + 1 / n + 1e-9):
            chk(False, f"{e} {m}: share_above_80_in {v} vs lorenz80_in {f}")
            break
    else:
        chk(True, f"{e}: share_above_80_in within one unit of the frozen lorenz80_in, every month")
    for m, dp in r["depth_ge"]["3"].items():
        fr = a["months"][m].get("toplevel_depth_share")
        if dp is None or fr is None:
            continue
        chk(abs(dp - sum(fr[k] for k in ("3", "4", "5", "6+"))) < 1e-12 and abs(r["depth_ge"]["6"][m] - fr["6+"]) < 1e-12,
            f"{e} {m}: depth shares equal the frozen bins")
        break
    for m in r["tr_out_share_ge"]:
        if "describe" not in a["months"][m]:
            continue
        med = a["months"][m]["describe"]["tr_out"]["50%"]
        good = all((r["tr_out_share_ge"][m][str(n)] > 0.5) <= (med >= n) and (r["tr_out_share_ge"][m][str(n)] < 0.5) <= (med < n)
                   for n in r2x.TR_N)
        chk(good, f"{e} {m}: tr_out_share_ge consistent with the frozen median ({med})")
    h = r["snapshot_hash"]
    chk(r["snapshots"]["post"] in h and "2017-01" in h and "2020-01" in h and len(h) >= 10 and all(len(v["sha256"]) == 64 for v in h.values()),
        f"{e}: s2xro hashes at every 12th month (months with packages) and the snapshots ({len(h)})")
    ro = J(f"out_ro/s2xo/{e}.json")
# hash identical for s2xro (full) and s2xo on S2 minus removed (R2-only on that tree would be needed: compare s2xo vs s2x differ)
for e in ("cran", "cargo"):
    h1, h2 = analyze.load_r2("out", "s2x", e)["snapshot_hash"], analyze.load_r2("out", "s2xo", e)["snapshot_hash"]
    chk(h1.keys() == h2.keys(), f"{e}: s2x and s2xo hash the same months")
# F4 on s2xo side file against the frozen lorenz80_updated of s2x (different graph, same activity when no optional filter
# touches releases): years agree on the active count
for e in ("cran", "cargo"):
    r, x = analyze.load_r2("out", "s2xo", e), J(f"out/s2xo/{e}.json")
    for y, v in r["years"].items():
        fy = x["activity"]["years"][y]
        chk(v["n_active"] == fy["packages_updated"] and v["n_updates"] == fy["updates"] and
            abs(r["updates_by_age_lt12"][y] - sum(fy["updates_by_age_share"].get(k, 0) for k in ("3", "6", "12"))) < 1e-9 and
            fy["lorenz80_updated"] - 1e-12 <= r["share_above_80_updates"][y] <= fy["lorenz80_updated"] + 1 / v["n_active"] + 1e-9,
            f"{e} {y}: F4/F15 inputs agree with the frozen activity")
        break
    # interval file == R1's npz of the same run (same sample, same arrays)
    import numpy as np
    iv = pd.read_parquet(f"out/s2xo/{e}.intervals.parquet")
    for w in ("pre", "post"):
        z, t = np.load(f"out/s2xo/{e}.{w}.npz"), iv[iv.window == w]
        a1 = np.lexsort((t.required.to_numpy(), t.event.to_numpy(), t.duration_days.to_numpy()))   # row order is not fixed
        a2 = np.lexsort((z["req"], z["event"], z["dur"]))
        chk(len(t) == len(z["dur"]) and np.array_equal(t.duration_days.to_numpy()[a1], z["dur"][a2]) and
            np.array_equal(t.event.to_numpy().astype(bool)[a1], z["event"][a2]) and np.array_equal(t.required.to_numpy()[a1], z["req"][a2]),
            f"{e} s2xo intervals {w}: parquet == R1 npz ({len(t)} rows)")
    chk(list(iv.columns) == ["eco", "package", "window", "start", "duration_days", "event", "required"] and
        set(iv.eco) == {e} and
        (analyze.load_r2("out", "s2xro", e)["intervals_file"] == f"{e}.intervals.parquet"), f"{e}: interval columns and file key")
# sample frame (cargo)
r = analyze.load_r2("out", "s2xo", "cargo")
fr = r["sample_frame"]
df = pd.read_parquet("out/s2xo/cargo.frame.parquet")
chk(len(df) == fr["n_dependent"] == sum(fr["strata"].values()) and list(df.columns) == ["package", "version", "released", "n_out", "tr_out"],
    f"cargo frame: {len(df)} dependents, strata {fr['strata']}")
chk(df["version"].notna().all() and (df["tr_out"] >= df["n_out"]).all(), "cargo frame: versions present, tr_out >= n_out")
chk(r["tr_out_share_ge"][r["snapshots"]["post"]]["21"] is not None, "cargo s2xo: tr share at the post snapshot")
chk("sample_frame" not in analyze.load_r2("out", "s2xo", "cran"), "cran: no resolver frame")
for e in ("cran", "cargo"):
    g = J(f"out/rgx/{e}.json")
    chk(min(g["months"]) == "2012-01" and max(g["months"]) == g["r2"]["snapshots"]["post"] and g["source"] == "rg",
        f"rgx {e}: source rg, months 2012-01 to {max(g['months'])}")
# r2x.snapshot_hash == r2_export.snapshot_hash (the digest the R2.G rebuild test compares)
import igraph, numpy as np, r2_export
names = ["pkg-b", "pkg-a", "été", "ab", "Z", "z", "iso"]
arr = np.array(names, dtype=object)
order = np.argsort(arr, kind="stable")
r2x.RANK = np.empty(len(arr), dtype=np.int64); r2x.RANK[order] = np.arange(len(arr)); r2x.NAMES = arr[order]
pids = [0, 2, 3, 4, 5, 6]
ed = [(0, 2), (2, 0), (3, 3), (4, 0), (0, 2), (5, 4)]    # one parallel edge, one self-loop
g = igraph.Graph(n=len(pids), edges=[(pids.index(a), pids.index(b)) for a, b in ed], directed=True)
g.vs["pid"] = pids
chk(r2x.snapshot_hash(g)["sha256"] == r2_export.snapshot_hash([names[p] for p in pids], [(names[a], names[b]) for a, b in ed]),
    "r2x.snapshot_hash == r2_export.snapshot_hash")
sys.exit(0 if ok else 1)
EOF
# ---- Fifth-chat additions: items 4 (C3 comparator end to end), 5 (deposit rebuild: fails on missing results, recomputes the
# ---- S2-only numbers from the deposit) and 6 (E2 takes its fields from the classify output) on the fixture path.
mkdir -p "$W/results" out/r2
echo '{}' > "$W/results/r1.json"
step results_r2 results_r2.py out "$W/results/r2.json" --quick --no-gate-run --break-b 99 --gate "$W/results/r2_gate.json"
python -W ignore - "$W" <<'EOF3' || fail=1
# item 4: r2_registry.compare reads every ledger measure of the ecosystem through the results_r2 adapters from rgx and s2xo, the
# survival estimates from their interval files, and the cells whose status differs (results/r2.json comparisons.registry)
import json, sys
import r2_registry as G
W = sys.argv[1]
ok = True
def chk(cond, msg):
    global ok
    print(("ok   " if cond else "FAIL ") + msg)
    ok &= bool(cond)
led = json.load(open("r2_claims.json", encoding="utf8"))
for e in ("cran", "cargo"):
    dc = G.differing_cells_from(f"{W}/results/r2.json", e)
    c = G.compare(e, differing_cells=dc, out_dir="out")
    want = {G.cell_key(x) for x in led["cells"] if x["ecosystem"] == e and not x["measure"].startswith(("rmst", "p_next"))}
    chk(want <= set(c["measures"]), f"{e}: compare covers all {len(want)} ledger measures of the ecosystem")
    seen = [m for m, v in c["measures"].items() if v.get("n_common", 0) > 0]
    chk(len(seen) >= 5, f"{e}: {len(seen)} measures with observations in both sources (series and level cells)")
    chk("survival" in c and "flags" in c, f"{e}: survival block and flags present ({len(dc)} differing cells)")
    json.dump(c, open(f"out/r2/registry_compare_{e}.json", "w"), indent=1, default=str)
sys.exit(0 if ok else 1)
EOF3
# item 5: deposit from the fixture S2, server-side values, recomputation from the deposit, strict rebuild
step export r2_export.py export out/r2/deposit --pq "$P18_DATA/pq" --ecos cran,cargo
python -W ignore - <<'EOF4' > logs/server_hashes.txt 2>&1 || fail=1
import json
H, V = {}, {}
for cfg in ("s2x", "s2xo", "s2xro"):
    for e in ("cran", "cargo"):
        d = json.load(open(f"out/{cfg}/{e}.json"))
        for m, x in ((d.get("r2") or {}).get("snapshot_hash") or {}).items():
            H.setdefault(cfg, {}).setdefault(e, {})[m + "-01"] = x["sha256"]
            V.setdefault(cfg, {}).setdefault(e, {})[m + "-01"] = {"vcount": x["vcount"], "ecount": d["months"][m]["ecount"], "edges": x["ecount"]}
json.dump({"hashes": H, "values": V}, open("out/r2/server_hashes.json", "w"), indent=1)
EOF4
step s2_values r2_export.py s2-values "$W/results/r2.json" out out/r2/s2_values_server.json --ecos cran,cargo
python - <<'EOF5' || fail=1
import json
H = json.load(open("out/r2/server_hashes.json"))
H["recomputed"] = json.load(open("out/r2/s2_values_server.json"))
json.dump(H, open("out/r2/server_hashes.json", "w"), indent=1)
print("recomputed labels:", len(H["recomputed"]))
EOF5
step recompute r2_export.py recompute out/r2/deposit out/r2/rebuild_work --out out/r2/s2_values_rebuilt.json \
     --r1-out out/r1 --r1-json "$W/results/r1.json" --gate "$W/results/r2_gate.json" --ecos cran,cargo --break-b 99
python -W ignore -c "
import json, r2_export
a, b = json.load(open('out/r2/s2_values_server.json')), json.load(open('out/r2/s2_values_rebuilt.json'))
bad = r2_export.compare_values(a, b)
print('ok  ' if not bad and len(a) > 100 else 'FAIL', 'S2-only numbers recomputed from the deposit equal the server numbers:', len(a), 'labels,', len(bad), 'mismatches', bad[:3])
raise SystemExit(1 if bad or len(a) <= 100 else 0)" || fail=1
step rebuild_ok r2_export.py rebuild out/r2/deposit out/r2/server_hashes.json --report out/r2/rebuild_report.json \
     --recomputed out/r2/s2_values_rebuilt.json --ecos cran,cargo --cutoff out/r1/cutoff.json
python - <<'EOF6' || fail=1
# the same rebuild must FAIL when a required result is missing
import json, subprocess, sys
H = json.load(open("out/r2/server_hashes.json"))
def run(h, extra):
    json.dump(h, open("out/r2/sh_neg.json", "w"))
    return subprocess.run([sys.executable, "-W", "ignore", "r2_export.py", "rebuild", "out/r2/deposit", "out/r2/sh_neg.json",
                           "--recomputed", "out/r2/s2_values_rebuilt.json", "--cutoff", "out/r1/cutoff.json"] + extra, capture_output=True, text=True).returncode
ok = True
def neg(name, rc):
    global ok
    print(("ok   " if rc != 0 else "FAIL ") + "rebuild fails when " + name + f" (exit {rc})")
    ok &= rc != 0
cp = lambda: json.loads(json.dumps(H))
neg("required ecosystems have no hashes (all seven required)", run(H, []))
h = cp(); h["hashes"].pop("s2xro"); neg("a configuration has no hashes", run(h, ["--ecos", "cran,cargo"]))
h = cp(); d = h["hashes"]["s2xo"]["cargo"]; d.pop("2017-01-01"); neg("a required date is missing", run(h, ["--ecos", "cran,cargo"]))
h = cp(); d = h["hashes"]["s2x"]["cran"]; d.pop(min(d)); neg("the first required date is missing (Codex hard 1)", run(h, ["--ecos", "cran,cargo"]))
h = cp(); d = h["hashes"]["s2xro"]["cran"]; d.pop(max(d)); neg("the last required date is missing (Codex hard 1)", run(h, ["--ecos", "cran,cargo"]))
h = cp(); d = h["values"]["s2xo"]["cargo"]; d.pop(max(d)); neg("the values of one date are missing (Codex hard 1)", run(h, ["--ecos", "cran,cargo"]))
h = cp(); h["recomputed"] = {k: v for k, v in h["recomputed"].items() if not k.startswith("breaks")}; neg("the break block is missing (Codex hard 2)", run(h, ["--ecos", "cran,cargo"]))
h = cp(); h["recomputed"].pop(sorted(k for k in h["recomputed"] if ".months." in k and k.endswith(".vcount"))[3]); neg("a monthly key is missing (Codex hard 2)", run(h, ["--ecos", "cran,cargo"]))
h = cp(); h.pop("recomputed"); neg("the server lists no S2-only numbers", run(h, ["--ecos", "cran,cargo"]))
h = cp(); k = sorted(h["recomputed"])[0]; h["recomputed"][k] = 12345.5; neg("one recomputed number differs", run(h, ["--ecos", "cran,cargo"]))
sys.exit(0 if ok else 1)
EOF6
# item 6: E2 takes the fields from the classify output (class `cause not verified`), per ecosystem
python -W ignore - <<'EOF7' || fail=1
import json
cl = {"classes": {"graphs.describe.cran.out.mean": "cause not verified", "graphs.describe.cran.out.count": "identical",
                  "graphs.describe.cargo.out.mean": "cause not verified"}, "counts": {}}
json.dump(cl, open("out/r2/classify_noties.json", "w"))
EOF7
step tie_cran r2_repro.py tie-search "$P18_DATA/pq" cran out/r2/classify_noties.json out/r2/tie_search_cran.json --seed 18 --n-random 20 --budget-s 120
step tie_cargo r2_repro.py tie-search "$P18_DATA/pq" cargo out/r2/classify_noties.json out/r2/tie_search_cargo.json --seed 18 --n-random 20 --budget-s 120
python -W ignore - <<'EOF8' || fail=1
import json
a, b = json.load(open("out/r2/tie_search_cran.json")), json.load(open("out/r2/tie_search_cargo.json"))
ok = list(a) == ["graphs.describe.cran.out.mean"] and list(b) == ["graphs.describe.cargo.out.mean"]
print(("ok   " if ok else "FAIL ") + f"E2 searched exactly the classified fields (cran {list(a)}, cargo {list(b)})")
raise SystemExit(0 if ok else 1)
EOF8
# Codex hard 6: the plan from the frozen deviating fields, and classification that needs exactly the planned results
python -W ignore - <<'EOF9' || fail=1
import json, subprocess, sys, os
items = [{"eco": "cran", "field": "graphs.describe.out.mean"}, {"eco": "cargo", "field": "graphs.describe.out.mean"}]
json.dump({"r1d": {"lists": {"5": items}, "classes": {"5": 2}}}, open("out/r2/fx_r1.json", "w"))
json.dump({"fields": {}, "status": {}}, open("out/r2/fx_parsed.json", "w"))
def cli(*a):
    return subprocess.run([sys.executable, "-W", "ignore", "r2_repro.py", *a], capture_output=True, text=True).returncode
ok = cli("e2-plan", "out/r2/fx_r1.json", "out/r2/classify_noties.json", "out/r2/fx_plan.json", "--parsed", "out/r2/fx_parsed.json") == 0
plan = json.load(open("out/r2/fx_plan.json"))
ok &= sorted(plan["search"]) == ["graphs.describe.cargo.out.mean", "graphs.describe.cran.out.mean"]
both = ["out/r2/tie_search_cran.json", "out/r2/tie_search_cargo.json"]
ok &= cli("classify", "out/r2/fx_parsed.json", "out/r2/fx_classify.json", "--plan", "out/r2/fx_plan.json", "--ties", *both) == 0
ok &= os.path.exists("out/r2/fx_classify.json")
os.remove("out/r2/fx_classify.json")
ok &= cli("classify", "out/r2/fx_parsed.json", "out/r2/fx_classify.json", "--plan", "out/r2/fx_plan.json", "--ties", both[0]) == 2
ok &= not os.path.exists("out/r2/fx_classify.json")                 # a missing ecosystem output fails classification
print(("ok   " if ok else "FAIL ") + "E2 plan from frozen fields; classify --plan accepts the full set, refuses a missing output")
raise SystemExit(0 if ok else 1)
EOF9
echo "fail=$fail"; exit $fail
