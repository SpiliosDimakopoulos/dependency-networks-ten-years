"""Parse the saved outputs of the original notebooks (text dumps) into orig_targets.json (the RQ1 reproduction targets).

usage: python build_targets.py <dir with nb_activity.txt and nb_graphs.txt>
Line ranges refer to those dumps (made from the Zenodo 1109685 notebooks with their saved outputs).
"""
import json, re, sys

E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
src = sys.argv[1]
G = open(f"{src}/nb_graphs.txt", encoding="utf-8").read().splitlines()
A = open(f"{src}/nb_activity.txt", encoding="utf-8").read().splitlines()


def num(x):
    return None if x == "NaN" else float(x)


def rows(lines, a, b):
    """lines a..b (1-based, inclusive) -> {first token: [numbers]}"""
    out = {}
    for l in lines[a - 1:b]:
        t = l.split()
        out[t[0]] = [num(v) for v in t[1:]]
    return out


def r2(lines, a):
    r = rows(lines, a, a + 3)
    return {e: {f: r[f][i] for f in ("lin-lin", "lin-log", "log-lin", "log-log")} for i, e in enumerate(E)}


def minmaxlast(lines, a):
    r = rows(lines, a, a + 6)
    return {e: dict(zip(("min", "max", "last"), r[e])) for e in E}


def slopes(lines, a):
    return {lines[a - 1 + 2 * i].strip(): float(lines[a + 2 * i]) for i in range(7)}


T = {"graphs": {}, "activity": {}}
g = T["graphs"]
g["ecount_r2"] = r2(G, 92)
d1, d2 = rows(G, 210, 216), rows(G, 221, 227)
d3, d4 = rows(G, 242, 248), rows(G, 253, 259)
g["describe"] = {}
for e in E:
    # out/tr-out: first block count, mean, std (pairs) + min out; second block min tr-out, then 25%,50%,75%,max pairs
    o1, o2 = d1[e], d2[e]
    i1, i2 = d3[e], d4[e]  # in/tr-in: count, mean, std pairs; then min, 25%, 50%, 75%, max pairs
    dd = {"out": {}, "tr_out": {}, "in": {}, "tr_in": {}}
    for i, s_ in enumerate(("count", "mean", "std")):
        dd["out"][s_], dd["tr_out"][s_] = o1[2 * i], o1[2 * i + 1]
        dd["in"][s_], dd["tr_in"][s_] = i1[2 * i], i1[2 * i + 1]
    dd["out"]["min"], dd["tr_out"]["min"] = o1[6], o2[0]
    for i, s_ in enumerate(("25%", "50%", "75%", "max")):
        dd["out"][s_], dd["tr_out"][s_] = o2[1 + 2 * i], o2[2 + 2 * i]
    for i, s_ in enumerate(("min", "25%", "50%", "75%", "max")):
        dd["in"][s_], dd["tr_in"][s_] = i2[2 * i], i2[2 * i + 1]
    g["describe"][e] = dd
g["tr_ratio"] = minmaxlast(G, 289)
g["tr_out_median"] = minmaxlast(G, 331)
g["lorenz80_in_last"] = {l.split(":")[0]: float(l.split(":")[1]) for l in G[392:399]}
g["gini_in"] = minmaxlast(G, 479)
g["gini_in_r2"] = r2(G, 491)
g["connected"] = minmaxlast(G, 536)
g["required"] = minmaxlast(G, 569)
g["dependent"] = minmaxlast(G, 581)
g["toplevel"] = minmaxlast(G, 622)
g["toplevel_r2"] = r2(G, 634)
dep = rows(G, 744, 750)
g["toplevel_depth_share"] = {e: dict(zip(["1", "2", "3", "4", "5", "6+"], dep[e])) for e in E}
g["impact5"] = minmaxlast(G, 785)
g["impact5_r2"] = r2(G, 797)
g["impact5_slope"] = slopes(G, 807)
g["x_index_in_r2"] = r2(G, 853)
g["x_index_in_slope"] = slopes(G, 863)

a = T["activity"]
tab = {}
for blk in ((63, 68, E[0:2]), (71, 76, E[2:4]), (79, 84, E[4:7])):
    for l in A[blk[0] - 1:blk[1]]:
        key = l.split()[0]
        vals = re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", l) if key.endswith("date") else [num(v) for v in l.split()[1:]]
        for e, v in zip(blk[2], vals):
            tab.setdefault(e, {})[key] = v
a["table"] = tab  # note: values printed like 1.07812e+06 carry 6 significant digits only
a["cum_packages_r2"] = r2(A, 163)
a["monthly_updates_r2"] = r2(A, 205)
a["logrank_significant"] = {l.split(":")[0]: ("significant: True" in l) for l in A[285:292]}
up = rows(A, 374, 380)
a["updates_per_package_share"] = {e: dict(zip(["0", "1-4", "5+"], up[e])) for e in E}
age1, age2 = rows(A, 472, 477), rows(A, 481, 486)
a["updates_by_age_share_2016"] = {e: {k: (age1[k][i] if i < 6 else age2[k][0]) for k in ["3", "6", "12", "24", "48", "+"]}
                                  for i, e in enumerate(E)}
ch = [l.split() for l in A[531:545]]
a["changeability"] = {e: {"min": float(ch[i][1]), "max": float(ch[7 + i][1])} for i, e in enumerate(E)}
a["share_updated_2016"] = {}
for l in A[622:629]:
    m = re.match(r"(\w+): (\d+)/(\d+) = ([\d.]+)%", l)
    a["share_updated_2016"][m[1]] = {"updated": int(m[2]), "existing": int(m[3]), "share": float(m[4]) / 100}
a["lorenz80_updated_2016"] = {l.split(":")[0]: float(l.split(":")[1]) for l in A[683:690]}
json.dump(T, open("orig_targets.json", "w"), indent=1)
print("targets:", sum(1 for _ in json.dumps(T).split(",")), "fields")
