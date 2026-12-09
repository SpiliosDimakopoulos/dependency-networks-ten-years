"""RQ1: count, per ecosystem, packages of S0 whose latest release time is shared by >= 2 releases.
The original sorted releases with an unstable sort, so for these packages it may pick a different 'latest' release
than the port (which breaks ties by version string). Usage: python rq1_ties.py <S0 data dir> <out json>"""
import json, sys
import pandas as pd

base, out = sys.argv[1], sys.argv[2]
res = {}
for eco in ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]:
    p = pd.read_csv(f"{base}/{eco}/packages.csv.gz", usecols=[0, 1, 2], header=0)
    p.columns = ["package", "version", "time"]
    p = p.dropna()
    mx = p.groupby("package").time.transform("max")
    n = p[p.time == mx].groupby("package").size()
    res[eco] = {"tied_latest": int((n > 1).sum()), "packages": int(len(n)), "share": float((n > 1).mean())}
json.dump(res, open(out, "w"), indent=1)
print(res)
