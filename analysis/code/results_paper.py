"""Derived summaries for the manuscript (stage 3 of revision R1).

Reads results/results_with_r1.json (frozen results + "r1", both written by the analysis code) and writes
results/results_paper.json = the same content plus a key "paper" with counts and shares that the text quotes,
and analysis/out/r1/appendix_r1e.md (the appendix table of R1.E). Nothing here recomputes a measure from data:
every value is a count, sum, share or rounding of values already in the results file. results.json is not touched.

Usage: python results_paper.py <results_with_r1.json> <results_paper.json> <appendix.md>
"""
import collections
import json
import math
import sys

ECOS = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
ECO_NAME = {"cargo": "Cargo", "cpan": "CPAN", "cran": "CRAN", "npm": "npm", "nuget": "NuGet",
            "packagist": "Packagist", "rubygems": "RubyGems"}
VARIANTS = ["s2x", "s2xu", "s2xus"]
COMPS = ["F1", "F2", "F3", "F12", "F13", "F8.trend", "F10.tr_out_median", "F10.tr_ratio", "F9.dependent",
         "F9.required", "F4", "F7", "F9.connected", "F11", "F8.level", "F14", "F5", "F9.toplevel", "F6.0", "F6.1-4",
         "F6.5+"]
DESCR = {"F5", "F9.toplevel", "F6.0", "F6.1-4", "F6.5+"}
GROWTH = {"F1", "F2", "F3", "F12", "F13"}
LEVEL = {"F4", "F7", "F9.connected", "F11", "F8.level"}
SLOPE = {"F8.trend", "F10.tr_out_median", "F10.tr_ratio", "F9.dependent", "F9.required"}
SHORT = {"changed down": "down", "changed up": "up", "confirmed": "conf", "emerged": "emerg",
         "not supported in either window": "n.s.", "reversed": "rev", "strengthened": "str", "unchanged": "unch",
         "undetermined": "und", "weakened": "weak"}



def heat_one(e, cfg):
    """Per grid point, the number of cells of one variant whose class differs from its main class."""
    codes, order = e["class_codes"], e["grid_order"]
    h = dict.fromkeys(order, 0)
    for comps in e["cells"][cfg].values():
        for c in comps.values():
            for g, k in zip(order, c["grid_classes"]):
                h[g] += codes[k] != c["class"]
    return h

def share(a, b):
    return a / b if b else None


def main():
    src, dst, app = sys.argv[1], sys.argv[2], sys.argv[3]
    A = json.load(open(src, encoding="utf-8"))
    R = A["r1"]
    P = {}

    # ---- R1.E classification
    e = R["r1e"]
    cells = e["cells"]
    stable = set(e["stable_cells"])
    pe = {}
    for v in VARIANTS:
        claims = collections.Counter()
        descr = collections.Counter()
        st_claims = collections.Counter()
        st_descr = collections.Counter()
        by_comp = {}
        for eco in ECOS:
            for comp in COMPS:
                c = cells[v][eco].get(comp)
                if c is None:
                    continue
                cl = c["class"]
                key = f"{v}|{eco}|{comp}"
                tgt, stt = (descr, st_descr) if comp in DESCR else (claims, st_claims)
                tgt[cl] += 1
                if key in stable:
                    stt[cl] += 1
                by_comp.setdefault(comp, collections.Counter())[cl] += 1
        n_claims = sum(claims.values())
        n_det = n_claims - claims["undetermined"]
        st_det = sum(n for k, n in st_claims.items() if k != "undetermined")
        pe[v] = {"claims_n": n_claims, "claims_determined": n_det, "descr_n": sum(descr.values()),
                 "claims": dict(claims), "descr": dict(descr),
                 "stable_claims": dict(st_claims), "stable_claims_determined": st_det,
                 "stable_claims_determined_share": share(st_det, n_det),
                 "stable_descr": dict(st_descr),
                 "stable_cells_all": sum(1 for s in stable if s.startswith(v + "|")),
                 "by_comp": {k: dict(x) for k, x in by_comp.items()},
                 "growth_claims": dict(sum((by_comp[k] for k in GROWTH), collections.Counter())),
                 "level_claims": dict(sum((by_comp[k] for k in LEVEL), collections.Counter())),
                 "slope_claims": dict(sum((by_comp[k] for k in SLOPE), collections.Counter()))}
        hb = ("strengthened", "weakened", "confirmed")
        pe[v]["holds_both"] = sum(claims[k] for k in hb)
        pe[v]["holds_pre"] = pe[v]["holds_both"] + claims["reversed"]
        pe[v]["holds_post"] = pe[v]["holds_both"] + claims["emerged"]
        pe[v]["stable_holds_both"] = sum(st_claims[k] for k in hb)
        for fam in ("level_claims", "slope_claims", "growth_claims"):
            pe[v][fam + "_holds_both"] = sum(pe[v][fam].get(k, 0) for k in hb)
            pe[v][fam + "_n"] = sum(pe[v][fam].values())
    # agreement between variants (same cell, same class), claims only
    for a, b in (("s2x", "s2xu"), ("s2x", "s2xus")):
        diff = []
        for eco in ECOS:
            for comp in COMPS:
                ca, cb = cells[a][eco].get(comp), cells[b][eco].get(comp)
                if ca and cb and ca["class"] != cb["class"]:
                    diff.append(f"{eco}|{comp}")
        pe[f"differ_{a}_{b}"] = {"n": len(diff), "cells": diff}
    h = e["heat_changed_vs_main"]
    pe["heat"] = {"min": min(h.values()), "max": max(h.values()), "grid_points": len(h),
                  "zero_points": sum(1 for x in h.values() if x == 0)}
    for thr in ("0.4", "0.5", "0.6"):
        sub = {k: x for k, x in h.items() if k.startswith(thr + "|")}
        pe["heat"][f"max_thr_{thr}"] = max(sub.values())
        pe["heat"][f"min_thr_{thr}"] = min(sub.values())
    # the same count on the 147 cells of s2x alone (the heat above sums the cells of all three variants)
    hs = heat_one(e, "s2x")
    pe["heat_s2x"] = {"cells": sum(len(x) for x in e["cells"]["s2x"].values()), "min": min(hs.values()),
                      "max": max(hs.values()), "zero_points": sum(1 for x in hs.values() if x == 0)}
    for thr in ("0.4", "0.5", "0.6"):
        sub = [x for k, x in hs.items() if k.startswith(thr + "|")]
        pe["heat_s2x"][f"max_thr_{thr}"], pe["heat_s2x"][f"min_thr_{thr}"] = max(sub), min(sub)
    P["r1e"] = pe

    # ---- R1.D accounting of the 75 deviating fields
    d = R["r1d"]
    dev = d["lists"]["5"]
    by_eco = collections.Counter(x["eco"] for x in dev)

    def match(orig, val):
        if val is None or orig is None:
            return False
        if float(orig).is_integer() and float(val).is_integer():
            return orig == val
        return abs(val - orig) <= 0.0005 or abs(val - orig) <= 1e-5 * abs(orig)

    desc_match = [x for x in dev if match(x["orig"], x["port_desc"])]
    P["r1d"] = {"deviating": len(dev), "by_eco": dict(by_eco), "desc_order_matches": len(desc_match),
                "desc_order_matches_by_eco": dict(collections.Counter(x["eco"] for x in desc_match)),
                "desc_order_no_match": len(dev) - len(desc_match)}
    nb = d["notebook_compare"]["notebooks"]
    P["r1d"]["nb_cells"] = {k: dict(v["counts"], total=sum(v["counts"].values())) for k, v in nb.items()}

    # ---- R1.A mass-dependency packages and bursts
    a = R["r1a"]
    pa = {"mdp": {}, "bursts": {}}
    for eco in ECOS:
        m = a[eco]["mdp"]
        fs = m.get("family_sizes", {})
        pa["mdp"][eco] = {"mdp": m["mdp"], "families": m["families"], "candidates": m["candidates"],
                          "largest_family": max(fs.items(), key=lambda kv: kv[1])[0] if fs else None,
                          "largest_family_n": max(fs.values()) if fs else 0,
                          "largest_family_share": share(max(fs.values()), m["mdp"]) if fs else None}
        bl = [b for b in a[eco]["bursts"] if b["X"] > 0]
        pa["bursts"][eco] = {"months_X_pos": len(bl),
                             "months_closed": sum(1 for b in bl if b["C"] is not None and b["C"] >= 0.95),
                             "gate_closed": a[eco]["closed"],
                             "unexplained_rows_total": sum(a[eco]["unexplained_rows"].values()),
                             "months": {b["month"]: {"I": b["I"], "X": b["X"], "A": b["A"], "C": b["C"],
                                                     "C_pct": None if b["C"] is None else 100 * b["C"]}
                                        for b in bl}}
    pa["mdp_total"] = sum(x["mdp"] for x in pa["mdp"].values())
    pa["burst_months_X_pos_total"] = sum(x["months_X_pos"] for x in pa["bursts"].values())
    pa["burst_months_closed_total"] = sum(x["months_closed"] for x in pa["bursts"].values())
    big = {k: v for eco in ECOS for k, v in ((f"{eco}|{m}", b) for m, b in pa["bursts"][eco]["months"].items())
           if v["I"] >= 100000}
    pa["large_bursts"] = big
    pa["large_bursts_n"] = len(big)
    pa["large_bursts_closed"] = sum(1 for v in big.values() if v["C"] is not None and v["C"] >= 0.95)
    for eco in ("npm", "rubygems"):
        dg = a[eco]["diag_bursts"]
        st = dg.get("burst_status", {})
        pa[f"diag_{eco}"] = {"packages": dg.get("burst_packages"), "rows": dg.get("burst_dep_rows"),
                             "status": st, "flagged_status": sum(n for k, n in st.items() if k != "none"),
                             "flagged_status_share": share(sum(n for k, n in st.items() if k != "none"),
                                                           dg.get("burst_packages"))}
    val = a["validation"]
    pa["validation_s0_recovered"] = sum(1 for x in val["s0"]["prefixes"].values() if x["recovered"])
    P["r1a"] = pa

    # ---- R1.B
    b = R["r1b"]
    P["r1b"] = {"tree_claim_kept": sum(1 for x in b["tree_claim"].values() if x["kept"]),
                "resolved_queried": {k: sum(v["counts"].values()) for k, v in b["resolved"].items()}}

    # ---- R1.C
    c = R["r1c"]
    tight = c["screen"]["tightened"]
    P["r1c"] = {"screen_no_k": sum(1 for x in tight.values() if x["k"] is None),
                "screen_with_k": sum(1 for x in tight.values() if x["k"] is not None),
                "overlap_disagreements_total": sum(x["disagreements"] for x in c["overlap"].values()),
                "overlap_fields_total": sum(x["fields"] for x in c["overlap"].values()),
                "edge_loss_matched_max": max(x["rows_snapshot_2020_01"]["absent_among_matched_share"]
                                             for x in c["survivorship"].values()),
                "nuget_before_1980_share_of_mismatch_a": share(c["nuget_dates"]["a"]["classes"]["s2_before_1980"],
                                                               c["nuget_dates"]["a"]["mismatch"]),
                "nuget_before_1980_share_of_mismatch_b": share(c["nuget_dates"]["b"]["classes"]["s2_before_1980"],
                                                               c["nuget_dates"]["b"]["mismatch"])}
    P["r1c"]["overlap_disagreement_share"] = share(P["r1c"]["overlap_disagreements_total"],
                                                   P["r1c"]["overlap_fields_total"])

    # ---- R1.F
    f = R["r1f"]
    agree = collections.Counter()
    bound = collections.Counter()
    fits = 0
    for eco, comps in f["series"].items():
        for comp, x in comps.items():
            for w in ("pre", "post"):
                fa = x.get("forms_" + w) or {}
                if not fa:
                    continue
                fits += 1
                agree[(w, x.get("frozen_form_" + w) == fa.get("form"))] += 1
                fl = fa.get("flags", [])
                bound["any"] += bool(fl)
                bound["both"] += ("rho_lin_at_bound" in fl and "rho_exp_at_bound" in fl)
    rw = f["rolling_wins_total"]
    P["r1f"] = {"series_windows": fits, "agree_pre": agree[("pre", True)], "agree_post": agree[("post", True)],
                "rho_bound_any": bound["any"], "rho_bound_both": bound["both"],
                "rolling_origins_total": sum(rw.values()),
                "rolling_naive_share": share(rw["naive"], sum(rw.values())),
                "quarterly_frozen_changed_n": sum(len(v) for v in f["quarterly_frozen_changed"].values()),
                "quarterly_r1_changed_n": sum(len(v) for v in f["quarterly_r1_class_changed"].values())}

    # ---- R1.G
    g = R["r1g"]
    P["r1g"] = {"sens_changed": {s: sum(len(x["changed"]) for x in g["sens"][s].values()) for s in g["sens"]},
                "sens_compared": {s: sum(x["compared"] for x in g["sens"][s].values()) for s in g["sens"]},
                "determinism_identical": sum(1 for x in g["determinism"].values() if x["identical"]),
                "f14_status": {}}
    for k, x in g["f14"].items():
        v, eco, w = k.split("|")
        P["r1g"]["f14_status"].setdefault(v, {}).setdefault(w, collections.Counter())[x["status"]] += 1
        P["r1g"].setdefault("f14_hr_ci_above1", {}).setdefault(v, collections.Counter())[w] += x["hr_ci"][0] > 1
        P["r1g"].setdefault("f14_mdiff_ci_below0", {}).setdefault(v, collections.Counter())[w] += \
            x["median_diff_ci"][1] < 0
    rq = {}
    for s, per in g["rqb"].items():
        rq[s] = {"literal_total": sum(x["literal_total"] for x in per.values()),
                 "implemented_total": sum(x["implemented_total"] for x in per.values())}
    P["r1g"]["rqb_totals"] = rq

    # ---- R1.H
    hh = {}
    for v in ("s2x", "s2xu"):
        for eco, x in R["r1h"][v].items():
            k5 = x["f5_main"]["kitagawa"]
            k6 = x["f6_main"]["kitagawa"]
            hh.setdefault(v, {})[eco] = {
                "f5_change_pp": 100 * k5["change"], "f5_comp_pp": 100 * k5["composition"],
                "f5_rate_pp": 100 * k5["rate"], "f5_comp_share": share(k5["composition"], k5["change"]),
                "f6_change_pp": 100 * k6["change"], "f6_comp_pp": 100 * k6["composition"],
                "f6_rate_pp": 100 * k6["rate"]}
        hh[v + "_f5_composition_dominant"] = sum(1 for eco in ECOS if abs(hh[v][eco]["f5_comp_pp"]) >
                                                 abs(hh[v][eco]["f5_rate_pp"]))
    P["r1h"] = hh

    A["paper"] = P
    json.dump(A, open(dst, "w", encoding="utf-8"), indent=1)

    # ---- appendix table: every pre and post value (s2x) and the class in all three variants
    def fmt(x):
        if x is None or (isinstance(x, float) and not math.isfinite(x)):
            return "–"
        ax = abs(x)
        if ax == 0:
            return "0"
        if ax >= 1000:
            return f"{x:,.0f}"
        if ax >= 100:
            return f"{x:.0f}"
        if ax >= 1:
            return f"{x:.2f}"
        return f"{x:.3f}"

    def prepost(c):
        if c["type"] in ("growth", "decline"):
            return fmt(c["pre"]["rate"]) if c["pre"] else "–", fmt(c["post"]["rate"]) if c["post"] else "–", \
                {"abs": "abs./yr", "rel": "rel./yr"}.get(c.get("rate_kind"), c.get("rate_kind") or "")
        if c["type"] == "effect":
            f14 = c.get("f14") or {}
            return (fmt((f14.get("pre") or {}).get("hr")), fmt((f14.get("post") or {}).get("hr")), "HR")
        if isinstance(c["pre"], dict) or isinstance(c["post"], dict):  # "stable" claims: |ln(end/start)| per window
            def lr(w):
                return None if not w or not w.get("start") or not w.get("end") or w["start"] <= 0 or w["end"] <= 0 \
                    else math.log(w["end"] / w["start"])
            return fmt(lr(c["pre"])), fmt(lr(c["post"])), "ln(end/start)"
        return fmt(c["pre"]), fmt(c["post"]), "level"

    out = ["| Ecosystem | Component | Pre | Post | Scale | s2x | s2xu | s2xus |", "|---|---|---:|---:|---|---|---|---|"]
    for eco in ECOS:
        for comp in COMPS:
            c = cells["s2x"][eco].get(comp)
            if c is None:
                continue
            pre, post, unit = prepost(c)
            cls = [SHORT[cells[v][eco][comp]["class"]] + ("" if f"{v}|{eco}|{comp}" in stable else "†")
                   for v in VARIANTS]
            out.append(f"| {ECO_NAME[eco]} | {comp} | {pre} | {post} | {unit} | " + " | ".join(cls) + " |")
    open(app, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("paper keys:", list(P), "| appendix rows:", len(out) - 2)


if __name__ == "__main__":
    main()
