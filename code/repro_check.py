"""RQ1: compare out/s0/<eco>.json with orig_targets.json; print every field with |diff| above tolerance."""
import json, os, sys
from summarize import summarize, flat
OUT = os.environ.get("P18_OUT", "out")
T = json.load(open("orig_targets.json"))
ecos = sys.argv[1:] or ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
for e in ecos:
    s = summarize(json.load(open(f"{OUT}/s0/{e}.json")))
    for part in ("graphs", "activity"):
        t = {k: v for k, v in flat(T[part]).items()}
        mine = flat(s[part])
        n = bad = 0
        for k, tv in t.items():
            ks = k.split(".")
            if e not in ks:
                continue
            mk = ".".join(x for x in ks if x != e)
            mv = mine.get(mk)
            n += 1
            if isinstance(tv, (int, float)) and isinstance(mv, (int, float)):
                d = abs(mv - tv)
                if d > max(0.0005, 1e-5 * abs(tv)) and not (abs(tv) >= 1e5 and d / abs(tv) < 5e-6):
                    bad += 1; print(f"  {e} {mk}: orig {tv} mine {mv}")
            elif tv != mv and not (tv is None and mv in (None, 0, 0.0)):
                bad += 1; print(f"  {e} {mk}: orig {tv} mine {mv}")
        print(e, part, "compared", n, "deviating", bad)
