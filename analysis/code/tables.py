"""Fill the generated tables of manuscript.md from results/results.json (rerunnable; replaces the text between markers).

usage: python tables.py <results.json> <manuscript.md>
Markers: <!-- TABLE3 --> ... <!-- /TABLE3 -->, <!-- TABLE4 --> ... <!-- /TABLE4 -->
"""
import json, re, sys

R = json.load(open(sys.argv[1], encoding="utf-8"))
MS = sys.argv[2]
E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
N = {"cargo": "Cargo", "cpan": "CPAN", "cran": "CRAN", "npm": "npm", "nuget": "NuGet", "packagist": "Packagist",
     "rubygems": "RubyGems"}


def rules(src, e):
    b = R["rq2"][src]["by_eco"].get(e)
    if not b:
        return "-"
    c = {"a": 0, "b": 0, "c": 0, "d": 0}
    for x in b["list"]:
        c[x["rule"]] += 1
    return f"{b['disagreements']} ({c['a']} / {c['b']} / {c['c']} / {c['d']})"


def t3():
    L = ["**Table 3** Conclusion-level disagreements with S0 on the original window, per ecosystem: total (rule a / b / c / d). "
         "Rules: (a) proportion or R² differs by more than 0.05; (b) count or magnitude differs by more than 10%; (c) the better "
         "growth form changes; (d) a trend changes sign", "",
         "| Ecosystem | S1, same provider | S2, other provider |", "|---|---:|---:|"]
    for e in E:
        L.append(f"| {N[e]} | {rules('s1w', e)} | {rules('s2w', e)} |")
    s1, s2 = R["rq2"]["s1w"], R["rq2"]["s2w"]
    L.append(f"| All | {s1['disagreements']} of {s1['fields']} | {s2['disagreements']} of {s2['fields']} |")
    return "\n".join(L)


def f3(x):
    return "-" if x is None else f"{x:.3f}"


def t4():
    L = ["**Table 4** S2 network size and structure in January 2017 and June 2025, and the number of the fourteen findings that "
         "persist (P), do not persist (N) or are indeterminate (?) per ecosystem", "",
         "| Ecosystem | Packages 2017 | Packages 2025 | Gini 2017 | Gini 2025 | Connected 2017 | Connected 2025 | 5-impact share 2017 | 5-impact share 2025 | P / N / ? |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for e in E:
        r = R["rq3"].get(e)
        if not r:
            continue
        cnt = {"persists": 0, "does not persist": 0, "indeterminate": 0, "unassessable": 0}
        for F, v in r.items():
            if F.startswith("F") and isinstance(v, dict):
                vs = [v["verdict"]] if "verdict" in v else [x["verdict"] for x in v.values() if isinstance(x, dict) and "verdict" in x]
                for vv in vs:
                    cnt[vv] = cnt.get(vv, 0) + 1
        L.append(f"| {N[e]} | {r['size']['packages_2017']:,} | {r['size']['packages_2025']:,} | {f3(r['F8']['2017'])} | "
                 f"{f3(r['F8']['2025'])} | {f3(r['F9']['connected']['2017'])} | {f3(r['F9']['connected']['2025'])} | "
                 f"{100 * r['impact5_share']['2017']:.2f}% | {100 * r['impact5_share']['2025']:.2f}% | "
                 f"{cnt['persists']} / {cnt['does not persist']} / {cnt['indeterminate']} |")
    L += ["", "Verdict counts include the four shares of F9 and the two measures of F10 separately (" + f"{R['design']['verdicts_per_eco']} verdicts per ecosystem, {R['rq3_total']['all']} in all)."]
    return "\n".join(L)


t = open(MS, encoding="utf-8").read()
for tag, fn in (("TABLE3", t3), ("TABLE4", t4)):
    block = f"<!-- {tag} -->\n{fn()}\n<!-- /{tag} -->"
    pat = re.compile(rf"<!-- {tag} -->.*?<!-- /{tag} -->", re.S)
    if pat.search(t):
        t = pat.sub(lambda m: block, t)
    else:
        t = t.replace(f"<!-- {tag} -->", block)
open(MS, "w", encoding="utf-8").write(t)
print("tables written")
