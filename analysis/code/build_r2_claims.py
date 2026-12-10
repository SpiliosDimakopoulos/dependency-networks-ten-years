"""Build the R2 cell ledger analysis/code/r2_claims.json (Amendment R2, A1-A4) from sources/decan2019/claims_v4.md.

Written from the original's wording only; no cell value is read. Run: python analysis/code/build_r2_claims.py
The ledger has three parts:
  quotes    every quote of claims_v4.md (by its line number) with the cells it creates or the reason it creates none
  cells     every component x ecosystem: family, eligible or not with the reason, measure, threshold, direction, scale
  conflicts sentences that contradict a governing sentence (listed, not used)
"""
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(ROOT, "sources", "decan2019", "claims_v4.md")
OUT = os.path.join(HERE, "r2_claims.json")
ECOS = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
ALL = set(ECOS)

# --- components (one per quote-measure); per ecosystem: eligible / reason -----------------------------------------------
# kind: series (slope of a monthly/quarterly series), cumulative (G0), level (snapshot or year value vs threshold),
#       survival (F14/F16)
COMPONENTS = [
    # G0
    dict(id="F1", family="G0", kind="cumulative", measure="packages_at_month", grid="monthly", direction="+",
         monotone=True, quote=15, eligible=ALL, claim="continue to grow (p10)"),
    # G
    dict(id="F2", family="G", kind="series", measure="ecount", grid="monthly", direction="+", monotone=False, quote=21,
         eligible=ALL, claim="continue to grow (p10)",
         scale={"cargo": "y", "cpan": "y", "cran": "ln", "npm": "ln", "nuget": "ln", "packagist": "y", "rubygems": "y"},
         sens={"cpan": "ln", "cran": "y"}, scale_quotes=[22, 23]),
    dict(id="F3", family="G", kind="series", measure="monthly_updates", grid="monthly", direction="+", monotone=False,
         quote=26, eligible={"npm", "nuget", "packagist", "rubygems"}, claim="growth p13",
         not_eligible={e: "original: 'stable' (no criterion)" for e in ("cargo", "cpan", "cran")},
         scale={e: "y" for e in ECOS}, sens={e: "ln" for e in ECOS}),
    dict(id="F12", family="G", kind="series", measure="impact5", grid="quarterly", direction="+", monotone=False,
         quote=30, eligible={"cargo", "cpan", "cran", "npm", "nuget"}, claim="continuously increases (p26; net trend)",
         not_eligible={e: "original: 'nearly stable' (no criterion)" for e in ("packagist", "rubygems")},
         scale={e: "y" for e in ECOS}, sens={e: "ln" for e in ECOS}, continuously=True),
    dict(id="F13", family="G", kind="series", measure="x_index_in", grid="monthly", direction="+", monotone=False,
         quote=35, eligible=ALL, claim="increasing over time for all ecosystems (p22)",
         scale={e: ("ln" if e in ("npm", "nuget") else "y") for e in ECOS},
         sens={"cpan": "ln", "cran": "ln", "npm": "y", "nuget": "y", "rubygems": "ln"}, scale_quotes=[36]),
    # S
    dict(id="F7", family="S", kind="level", measure="share_above_80(in)", direction=None, quote=66, eligible=ALL,
         reported_beside="lorenz80_in (frozen, cumulative >= 0.8)",
         threshold={"op": "<=", "value": 17, "unit": "percent", "precision": "whole percent"},
         claim="from only 6% to 17% of required packages concentrate more than 80% (p20): at most 17%"),
    dict(id="F9c", family="S", kind="level", measure="connected", direction=None, quote=55, eligible=ALL,
         threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="a large majority of the packages are connected (p19)"),
    dict(id="F9d", family="S", kind="level", measure="dependent", direction=None, quote=50, eligible=ALL, implicit=True,
         threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="a majority of packages depends on a small minority of other packages (p19-20)"),
    dict(id="F9r", family="S", kind="level", measure="required", direction=None, quote=53, eligible=ALL,
         threshold={"op": "<", "value": 30, "unit": "percent", "precision": "whole percent"},
         claim="less than 30% of the packages are required by other packages (p21)"),
    dict(id="F10m", family="S", kind="level", measure="tr_out_share_ge[N]", direction=None, quote=43,
         eligible={"cargo", "npm", "nuget"}, n_min={"cargo": 41, "npm": 21, "nuget": 27},
         threshold={"op": ">=", "value": 0.5, "unit": "share", "precision": "exact"},
         note="share of dependent packages with at least N transitive dependencies (round 2, finding 5; not the median)",
         claim="half of the dependent packages in Cargo, npm and NuGet have at least 41, 21 and 27 (p24)",
         not_eligible={e: "no number stated ('high', p24/p26: no criterion)" for e in ("cpan", "cran", "packagist",
                                                                                     "rubygems")}),
    dict(id="F11d3", family="S", kind="level", measure="toplevel_depth_share[>=3]", direction=None, quote=70,
         eligible=ALL, threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         bins=["3", "4", "5", "6+"], claim="more than half of the top-level packages have depth at least 3 (p25)"),
    dict(id="F11d5", family="S", kind="level", measure="toplevel_depth_share[>=5]", direction=None, quote=73,
         eligible={"npm"}, threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         bins=["5", "6+"], claim="for npm, more than 50% ... depth of at least 5 (p25)",
         not_eligible={e: "not claimed for this ecosystem" for e in ALL - {"npm"}}),
    dict(id="F11d6", family="S", kind="level", measure="toplevel_depth_share[>=6]", direction=None, quote=73,
         eligible={"cargo"}, threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         bins=["6+"], claim="Cargo: more than 50% at depth >= 6 (p26)",
         not_eligible={e: "not claimed for this ecosystem" for e in ALL - {"cargo"}}),
    # T (y only)
    dict(id="F2r", family="T", kind="series", measure="ecount/vcount", grid="monthly", direction="+", monotone=False,
         quote=24, eligible={"cargo", "cran", "npm", "nuget"}, claim="ratio increases for Cargo, CRAN, npm, NuGet (p12)",
         not_eligible={e: "original: ratio 'remains stable' (no criterion)" for e in ("cpan", "packagist", "rubygems")}),
    dict(id="F8", family="T", kind="series", measure="gini_in", grid="monthly", direction="+", monotone=False, quote=38,
         eligible=ALL, claim="continuously increases for all ecosystems (p20; net trend)", continuously=True),
    dict(id="F9dt", family="T", kind="series", measure="dependent", grid="monthly", direction="+", monotone=False,
         quote=50, eligible=ALL, implicit=True, claim="the proportion of dependent packages increases over time (p19-20)"),
    dict(id="F9ct", family="T", kind="series", measure="connected", grid="monthly", direction="+", monotone=False,
         quote=56, eligible={"cargo", "cpan", "cran", "packagist"},
         claim="smaller ecosystems ... with an increasing trend over time (p19)",
         not_eligible={e: "not claimed for this ecosystem (p19 names the smaller ecosystems)"
                       for e in ("npm", "nuget", "rubygems")}),
    dict(id="F10r", family="T", kind="series", measure="tr_ratio", grid="quarterly", direction="+", monotone=False,
         quote=46, eligible={"cargo", "npm", "nuget"}, claim="increasing for the three other ecosystems (p24)",
         not_eligible={e: "original: ratio 'stable' (no criterion)" for e in ("cpan", "cran", "packagist", "rubygems")},
         qualification={"npm": "p24 reports a decrease from early 2016 (quote line 48)"}),
    # U
    dict(id="F4", family="U", kind="level", measure="share_above_80(updates)", period="year", direction=None, quote=62,
         reported_beside="lorenz80_updated (frozen, cumulative >= 0.8)",
         eligible=ALL - {"cran"}, threshold={"op": "<", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="for all ecosystems except CRAN, a minority of packages ... more than 80% of all package updates (p15-16)",
         not_eligible={"cran": "original: CRAN exception, 60% stated as an observation (no bound)"}),
    dict(id="F14", family="U", kind="survival", measure="rmst365_diff_pooled", direction="+", quote=75,
         eligible={"pooled"}, claim="required packages are updated significantly more often (p14; scope not stated)",
         alpha=0.01, interval="two-sided 99% percentile (package bootstrap); 95% shown",
         note="one pooled cell over non-flagged ecosystems; per-ecosystem values = exploratory decomposition (quote 74)"),
    dict(id="F15", family="U", kind="level", measure="updates_by_age_share[<12m]", period="year", direction=None,
         quote=78, eligible={"cargo", "npm", "nuget", "packagist", "rubygems"}, bins=["3", "6", "12"],
         threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="with the exception of CPAN and CRAN, the majority of the updates involve packages up to 12 months old "
               "(p16; bins < 12 months of 30 days)",
         not_eligible={e: "original: exception (most updates by older packages)" for e in ("cpan", "cran")}),
    dict(id="F16", family="U", kind="survival", measure="p_next_release_60d[by group]", direction=None, quote=76,
         eligible=ALL - {"cran"}, threshold={"op": ">", "value": 0.5, "unit": "probability", "precision": "interval"},
         groups=["required", "not_required"], interval="95% percentile (package bootstrap)",
         claim="disregarding CRAN ... probability higher than 50% ... within two months, regardless of whether the "
               "package is required or not (p14)",
         not_eligible={"cran": "original: 'Disregarding CRAN'"}),
    # descriptive only (no criterion) -- listed so the ledger covers every component
    dict(id="F8lvl", family="D", kind="level", measure="gini_in", direction=None, quote=41, eligible=set(),
         claim="ranges from 0.77 to 0.87 (p20)",
         not_eligible={e: "observed numeric range, no direction or bound" for e in ECOS}),
    dict(id="F9rs", family="D", kind="series", measure="required", direction=None, quote=52, eligible=set(),
         claim="the proportion of required packages remains quite stable (p19-20)",
         not_eligible={e: "'quite stable' (no criterion); R1.E 'decreases' withdrawn" for e in ECOS}),
    dict(id="F9top", family="D", kind="level", measure="toplevel_share", direction=None, quote=60, eligible=set(),
         claim="top-level packages represent between 41% and 56% (p25)",
         not_eligible={e: "observed numeric range, no direction or bound" for e in ECOS}),
    dict(id="F10h", family="D", kind="level", measure="tr_out_median", direction=None, quote=42, eligible=set(),
         claim="much higher number of transitive dependencies (p24)",
         not_eligible={e: "'much higher', 'few', 'high' (no criterion)" for e in ECOS}),
    dict(id="F10x", family="D", kind="level", measure="tr_ratio", direction=None, quote=47, eligible=set(),
         claim="in January 2017 from 2 to 3 times higher for Cargo, npm and NuGet (p24)",
         not_eligible={e: "observed cross-ecosystem range, no bound" for e in ECOS}),
    dict(id="F5", family="D", kind="level", measure="share_updated", period="year", direction=None, quote=79,
         eligible=set(), claim="active packages between 15.9% and 53.1% (p15)",
         not_eligible={e: "observed numeric range, no direction or bound" for e in ECOS}),
    dict(id="F6", family="D", kind="level", measure="update_bins", direction=None, quote=81, eligible=set(),
         claim="between 26% and 33% never updated ... (p15)",
         not_eligible={e: "observed numeric ranges / 'close to one third' (no tolerance)" for e in ECOS}),
    # --- added 2026-12-10 from the blind second mapping (checks/r2-codex-claims.md section 5), decided by A1/A2 on wording
    #     only; appended at the end so the seed_index of every earlier component is unchanged
    dict(id="F17", family="G", kind="series", measure="changeability", grid="monthly", direction="+", monotone=False,
         quote=93, eligible={"npm", "nuget"}, claim="growing (npm) / increasing (NuGet) Changeability Index (p18); npm 'fastest' is a cross-ecosystem rank, "
               "not tested (A1)",
         not_eligible={**{e: "original: 'low and constant' (no criterion, p17)" for e in ("cpan", "cran")},
                       **{e: "original: 'more or less constant' (no criterion, p18)" for e in ("cargo", "rubygems")},
                       "packagist": "not claimed for this ecosystem"},
         scale={e: "y" for e in ECOS}, sens={e: "ln" for e in ECOS},
         note="original states no growth form (as F3, F12): y primary, ln sensitivity; 'highest'/'high' create nothing"),
    dict(id="F15n", family="U", kind="level", measure="updates_by_age_lt3", period="year", direction=None, quote=96,
         eligible={"npm"}, threshold={"op": ">", "value": 62, "unit": "percent", "precision": "exact"},
         claim="npm: more than 62% of the updates are done for packages of less than 3 months old (p17)",
         note="share of the year's updates by packages younger than 3 months of 30 days (same age rule as F15); compared "
              "exactly: 'more than 62%' reports a truncated observation, and whole-percent rounding could make the "
              "original's own value fail its sentence (as for F19)",
         not_eligible={e: "not claimed for this ecosystem" for e in ALL - {"npm"}}),
    dict(id="F15o", family="U", kind="level", measure="updates_by_age_gt2y", period="year", direction=None, quote=97,
         eligible={"cpan", "cran"}, threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="CPAN and CRAN: the majority of package updates involve packages older than 2 years (p17)",
         note="share of the year's updates by packages whose age exceeds 730 days; 58% and 59% are observations",
         not_eligible={e: "not claimed for this ecosystem" for e in ALL - {"cpan", "cran"}}),
    dict(id="F18", family="S", kind="level", measure="wcc_largest_share_connected", direction=None, quote=98,
         eligible=ALL, threshold={"op": ">", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="the overwhelming majority of connected packages are part of the largest weakly connected component (p19)",
         note="connected = at least one dependency or dependent in the snapshot; 89-99% is an observation"),
    dict(id="F9m", family="S", kind="level", measure="required", direction=None, quote=50, eligible=ALL, implicit=True,
         threshold={"op": "<", "value": 0.5, "unit": "share", "precision": "exact"},
         claim="a majority of packages depends on a small minority of other packages (p19-20): required share < 50%",
         note="nested in F9r (< 30%): a quoted predicate, not an independent confirmation; 'small' adds no criterion"),
    dict(id="F19", family="S", kind="level", measure="impact5_share", direction=None, quote=99, eligible={"cargo"},
         threshold={"op": ">", "value": 1.3, "unit": "percent", "precision": "exact"},
         claim="Cargo: 5-Impact Index more than 1.3% of all its packages in January 2017 (p26)",
         note="impact5 / packages in the snapshot, compared exactly: the original's own 99 / 7,421 = 1.334% would fail "
              "'more than 1.3%' if rounded to one decimal, so the sentence uses exact values; 7,421 and 99 are observations",
         not_eligible={e: "not claimed for this ecosystem" for e in ALL - {"cargo"}}),
]

# --- every quote line -> cells or reason ----------------------------------------------------------------------------------
NONE_ABSTRACT = "abstract, Sect. 10 or conclusion: never creates a cell on its own (A1)"
QUOTE_MAP = {
    15: ["F1"], 16: "scale only (A4; F1 is G0, no scale)", 17: "scale only (A4)", 18: "scale only (A4)",
    19: ["F1", "F2"], 20: NONE_ABSTRACT,
    21: ["F2"], 22: "scale (A4: F2 Cargo, CPAN linear; CPAN near tie)", 23: "scale (A4)", 24: ["F2r"],
    25: "governed by the more specific p13 sentence (line 26)", 26: ["F3"],
    27: "summary 'remains stable or tends to grow': no criterion", 28: NONE_ABSTRACT, 29: NONE_ABSTRACT,
    30: ["F12"], 31: "'4 out of 7 ... restrained': ecosystems not named, no criterion", 32: NONE_ABSTRACT,
    33: NONE_ABSTRACT, 34: NONE_ABSTRACT,
    35: ["F13"], 36: "scale (A4)", 37: NONE_ABSTRACT,
    38: ["F8"], 39: ["F8"], 40: NONE_ABSTRACT, 41: ["F8lvl"],
    42: ["F10h"], 43: ["F10m"], 44: "summary 'high': no criterion", 45: NONE_ABSTRACT,
    46: ["F10r"], 47: ["F10x"], 48: "qualification of F10r npm (decrease from early 2016)",
    49: "Sect. 10 'all studied ecosystems': conflicts with p24 (listed)",
    50: ["F9d", "F9dt", "F9m"], 52: ["F9rs"], 53: ["F9r"], 54: NONE_ABSTRACT,
    55: ["F9c"], 56: ["F9ct"], 57: "summary: connected trend for all seven conflicts with p19 subset (listed); "
                                    "'most' supports F9c",
    58: NONE_ABSTRACT, 59: ["F9c"], 60: ["F9top"], 61: NONE_ABSTRACT,
    62: ["F4"], 63: "summary without the CRAN exception: conflicts with p15-16 (listed)", 64: "definition of 'active'",
    65: NONE_ABSTRACT,
    66: ["F7"], 67: "summary 'less than 17%': conflicts with the original's NuGet 17% at its own precision (listed)",
    68: NONE_ABSTRACT, 69: NONE_ABSTRACT,
    70: ["F11d3"], 71: ["F11d3"], 72: NONE_ABSTRACT, 73: ["F11d5", "F11d6"],
    74: "per-ecosystem F14 reading (Fig. 4): exploratory decomposition, not counted", 75: ["F14"], 76: ["F16"],
    77: "summary 'young or required': required part = F14; young part = F15 (line 78)", 78: ["F15"],
    79: ["F5"], 80: ["F5"], 81: ["F6"], 82: ["F6"],
}
for k in range(83, 93):
    QUOTE_MAP[k] = "method statement (dependency kinds, data source, dates)"
QUOTE_MAP.update({93: ["F17"], 94: ["F17"], 95: ["F17"], 96: ["F15n"], 97: ["F15o"], 98: ["F18"], 99: ["F19"]})

CONFLICTS = [
    {"governing": 46, "conflicting": 49, "component": "F10r", "note": "Sect. 10 says all ecosystems; p24 says stable for four"},
    {"governing": 56, "conflicting": 57, "component": "F9ct", "note": "summary: connected trend for all; p19: smaller ones"},
    {"governing": 62, "conflicting": 63, "component": "F4", "note": "summary drops the CRAN exception"},
    {"governing": 66, "conflicting": 67, "component": "F7", "note": "'less than 17%' vs NuGet 17% (p20)"},
    {"governing": 26, "conflicting": 27, "component": "F3", "note": "summary 'stable or tends to grow' for all"},
    {"governing": 30, "conflicting": 34, "component": "F12", "note": "conclusion 'each ecosystem' vs Packagist, RubyGems "
                                                                     "nearly stable"},
    {"governing": 93, "conflicting": None, "component": "F17",
     "note": "Sect. 10.1 p33 'Changeability Index was increasing over time for most of the considered ecosystems' vs p18 "
             "(constant for Cargo, CPAN, CRAN, RubyGems); Sect. 10 never creates a cell and is not in claims_v4.md"},
]


def parse_quotes():
    rows = {}
    for i, line in enumerate(open(SRC, encoding="utf-8").read().splitlines(), 1):
        if line.startswith("|") and not line.startswith("|---") and "“" in line:
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            rows[i] = {"line": i, "component_v4": c[0], "quote": c[1], "page": c[2], "section": c[3],
                       "ecosystems_v4": c[4], "wording": c[5]}
    return rows


def comparison_label(c):
    """Actual temporal comparison of a cell (round 2, finding 14)."""
    if c["kind"] == "survival":
        return "truncated follow-up"  # original: whole lifetimes to 2017; here intervals starting 2012-2017
    if c.get("period") == "year":
        return "matched year"  # 2016 (original) vs 2016 (pre) / 2024 (post)
    if c["kind"] == "level":
        return "matched date"  # January 2017 (original) vs 2017-01 (pre)
    return "window 2012-2017"  # series: original fitted whole lifetimes, figures from 2012


def build():
    quotes = parse_quotes()
    missing = sorted(set(quotes) - set(QUOTE_MAP))
    extra = sorted(set(QUOTE_MAP) - set(quotes))
    if missing or extra:
        raise SystemExit(f"quote map out of sync with claims_v4.md: unmapped {missing}, unknown {extra}")
    comp_ids = {c["id"] for c in COMPONENTS}
    qout = []
    for ln in sorted(quotes):
        q = dict(quotes[ln])
        m = QUOTE_MAP[ln]
        if isinstance(m, list):
            assert all(x in comp_ids for x in m), (ln, m)
            q["creates"] = m
        else:
            q["creates"], q["reason_no_cell"] = [], m
        qout.append(q)
    cells = []
    for idx, c in enumerate(COMPONENTS):
        ecos = ["pooled"] if c["id"] == "F14" else ECOS
        for e in ecos:
            el = e in c["eligible"]
            cell = {"cell": f"{c['id']}:{e}", "component": c["id"], "family": c["family"], "kind": c["kind"],
                    "ecosystem": e, "measure": c["measure"], "claim": c["claim"], "quote_line": c["quote"],
                    "page": quotes[c["quote"]]["page"], "eligible": el,
                    "reason": ("claimed; wording names a direction or threshold the measure can violate" if el else
                               c.get("not_eligible", {}).get(e, "not claimed for this ecosystem")),
                    "implicit": bool(c.get("implicit")), "direction": c.get("direction"),
                    "monotone_by_construction": bool(c.get("monotone")), "grid": c.get("grid"),
                    "period": c.get("period", "snapshot" if c["kind"] == "level" else None),
                    "continuously": bool(c.get("continuously")),
                    "comparison": comparison_label(c)}
            if "threshold" in c:
                t = dict(c["threshold"])
                if isinstance(t["value"], dict):
                    t["value"] = t["value"].get(e)
                cell["threshold"] = t
            for k in ("bins", "groups", "note", "reported_beside", "alpha", "interval"):
                if k in c:
                    cell[k] = c[k]
            if c["kind"] == "series":
                cell["scale"] = c.get("scale", {}).get(e, "y")
                cell["scale_sensitivity"] = c.get("sens", {}).get(e)
            if "n_min" in c and e in c["n_min"]:
                cell["n_min"] = c["n_min"][e]
            if c.get("qualification", {}).get(e):
                cell["qualification"] = c["qualification"][e]
            cell["seed_index"] = idx * 10 + (ECOS.index(e) if e in ECOS else 0)
            cells.append(cell)
    fam = {}
    for cell in cells:
        if cell["eligible"]:
            fam.setdefault(cell["family"], []).append(cell["cell"])
    ledger = {
        "amendment": "R2 (PLAN.md, Amendment R2, A1-A4)",
        "source": "sources/decan2019/claims_v4.md",
        "source_sha256": hashlib.sha256(open(SRC, "rb").read()).hexdigest(),
        "ecosystems": ECOS,
        "families": {f: {"eligible_cells": v, "m": len(v)} for f, v in sorted(fam.items())},
        "m_note": "m here counts every eligible cell; the gate and Holm use eligible NON-FLAGGED cells (flag from results/r1.json)",
        "cells": cells, "quotes": qout, "conflicts": CONFLICTS,
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(ledger, f, indent=1, ensure_ascii=False)
        f.write("\n")
    return ledger


if __name__ == "__main__":
    L = build()
    print({f: v["m"] for f, v in L["families"].items()}, "cells", len(L["cells"]), "quotes", len(L["quotes"]))
