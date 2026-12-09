"""Paper 18 figures from analyze.py outputs and results.json (no number is computed here that the text reports).

usage: python figures.py <out dir> <results.json> <figure dir>
"""
import json, os, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np
import pandas as pd

OUT, RES, FIG = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(FIG, exist_ok=True)
E = ["cargo", "cpan", "cran", "npm", "nuget", "packagist", "rubygems"]
NAME = {"cargo": "Cargo", "cpan": "CPAN", "cran": "CRAN", "npm": "npm", "nuget": "NuGet", "packagist": "Packagist",
        "rubygems": "RubyGems"}
# categorical palette validated with the dataviz validator (light mode, CVD adjacent dE >= 9.1); line styles and direct labels
# carry identity as well, so the figures survive grey-scale printing
COL = dict(zip(E, ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"]))
LS = dict(zip(E, ["-", "--", "-.", ":", "-", "--", "-."]))
INK, MUTED = "#2b2b29", "#8a8984"
plt.rcParams.update({"font.size": 8, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": INK,
                     "ytick.color": INK, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#e6e5e0", "grid.linewidth": 0.5, "lines.linewidth": 1.4, "legend.frameon": False,
                     "savefig.dpi": 300, "font.family": "DejaVu Sans"})
R = json.load(open(RES))


def load(cfg, e):
    p = f"{OUT}/{cfg}/{e}.json"
    return json.load(open(p)) if os.path.exists(p) else None


def mser(o, key, m0="2012-01", m1="2025-06"):
    ms = o["months"]
    ks = [k for k in sorted(ms) if m0 <= k <= m1 and ms[k].get("vcount") and ms[k].get(key) is not None]
    return pd.Series([float(ms[k][key]) for k in ks], index=pd.to_datetime([k + "-01" for k in ks]))


def lines(ax, getter, ylabel, logy=False, label_ends=True, gap=0.06):
    ends = []
    for e in E:
        o = load("s2x", e)
        if not o:
            continue
        s = getter(o)
        if s is None or s.empty:
            continue
        ax.plot(s.index, s.values, color=COL[e], ls=LS[e], label=NAME[e])
        ends.append((NAME[e], s.index[-1], float(s.values[-1])))
    ax.axvline(pd.Timestamp("2017-01-01"), color=MUTED, lw=0.8, ls=(0, (2, 2)))
    ax.set_ylabel(ylabel)
    if logy:
        ax.set_yscale("log")
    ax.xaxis.set_major_locator(mdates.YearLocator(2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.set_xlim(pd.Timestamp("2012-01-01"), pd.Timestamp("2027-06-01"))
    if label_ends and ends:
        # direct labels at line ends, pushed apart vertically (axes fraction) so they never overlap
        to_ax = lambda y: ax.transAxes.inverted().transform(ax.transData.transform((0, y)))[1]
        pts = sorted([(to_ax(y), n, x, y) for n, x, y in ends])
        pos = [p[0] for p in pts]
        for _ in range(50):
            for i in range(1, len(pos)):
                if pos[i] - pos[i - 1] < gap:
                    mid = (pos[i] + pos[i - 1]) / 2
                    pos[i - 1], pos[i] = mid - gap / 2, mid + gap / 2
        for (fy, n, x, y), py in zip(pts, pos):
            xa = ax.transAxes.inverted().transform(ax.transData.transform((mdates.date2num(x), y)))[0]
            ax.annotate(n, (xa, fy), xycoords="axes fraction", xytext=(xa + 0.01, py), textcoords="axes fraction",
                        fontsize=6.5, color=INK, va="center")


# Figure 1: size (packages, dependency rows), S2 2012-01..2025-06
fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.8))
lines(ax[0], lambda o: mser(o, "vcount"), "packages in snapshot (log)", logy=True)
lines(ax[1], lambda o: mser(o, "ecount"), "dependency rows in snapshot (log)", logy=True)
ax[0].set_title("a) packages", loc="left", fontsize=8)
ax[1].set_title("b) dependencies", loc="left", fontsize=8)
h, l = ax[0].get_legend_handles_labels()
fig.legend(h, l, ncol=7, loc="lower center", bbox_to_anchor=(0.5, -0.02), fontsize=7)
fig.tight_layout(rect=(0, 0.07, 1, 1))
fig.savefig(f"{FIG}/fig1_size.pdf"); fig.savefig(f"{FIG}/fig1_size.png")
plt.close(fig)

# Figure 2: concentration and exposure: Gini of in-degree, share of packages with tr-in >= 5% (5-impact share)
fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.8))
lines(ax[0], lambda o: mser(o, "gini_in"), "normalised Gini of in-degree")


def imp_share(o):
    a, v = mser(o, "impact5"), mser(o, "vcount")
    return (a / v.reindex(a.index)) * 100


lines(ax[1], imp_share, "5-impact packages (% of packages, log)", logy=True)
ax[0].set_title("a) concentration of reverse dependencies", loc="left", fontsize=8)
ax[1].set_title("b) packages reaching >= 5% of the network", loc="left", fontsize=8)
h, l = ax[0].get_legend_handles_labels()
fig.legend(h, l, ncol=7, loc="lower center", bbox_to_anchor=(0.5, -0.02), fontsize=7)
fig.tight_layout(rect=(0, 0.07, 1, 1))
fig.savefig(f"{FIG}/fig2_concentration.pdf"); fig.savefig(f"{FIG}/fig2_concentration.png")
plt.close(fig)

# Figure 3: verdict matrix (ecosystem x finding), RQ3
FINDINGS = ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12", "F13", "F14"]
CODE = {"persists": 0, "partly": 1, "does not persist": 2, "indeterminate": 3, "unassessable": 4}
# sequential-free categorical with symbols: identity is carried by the glyph, colour only reinforces it
VC = {0: "#2a78d6", 1: "#86b6ef", 2: "#eb6834", 3: "#d9d8d2", 4: "#f2f1ec"}
GLYPH = {0: "P", 1: "p", 2: "N", 3: "?", 4: "-"}


def verdict(r, F):
    v = r.get(F)
    if not isinstance(v, dict):
        return None
    if "verdict" in v:
        return v["verdict"]
    subs = [x["verdict"] for x in v.values() if isinstance(x, dict) and "verdict" in x]
    if not subs:
        return None
    if all(s == subs[0] for s in subs):
        return subs[0]
    if "unassessable" in subs:
        return "unassessable"
    return "partly" if "persists" in subs else "does not persist"


rq3 = R.get("rq3", {})
es = [e for e in E if e in rq3]
M = np.full((len(es), len(FINDINGS)), 4)
for i, e in enumerate(es):
    for j, F in enumerate(FINDINGS):
        v = verdict(rq3[e], F)
        M[i, j] = CODE.get(v, 4)
fig, ax = plt.subplots(figsize=(7.2, 2.6))
for i in range(len(es)):
    for j in range(len(FINDINGS)):
        c = M[i, j]
        ax.add_patch(plt.Rectangle((j + 0.04, i + 0.04), 0.92, 0.92, color=VC[c], lw=0))
        ax.text(j + 0.5, i + 0.5, GLYPH[c], ha="center", va="center", fontsize=7,
                color="white" if c in (0, 2) else INK, fontweight="bold")
ax.set_xlim(0, len(FINDINGS)); ax.set_ylim(len(es), 0)
ax.set_xticks(np.arange(len(FINDINGS)) + 0.5, FINDINGS)
ax.set_yticks(np.arange(len(es)) + 0.5, [NAME[e] for e in es])
ax.grid(False)
for s in ax.spines.values():
    s.set_visible(False)
ax.tick_params(length=0)
from matplotlib.patches import Patch
lab = {0: "P persists", 1: "p persists for some measures", 2: "N does not persist", 3: "? indeterminate (form tie)",
       4: "- unassessable"}
ax.legend(handles=[Patch(color=VC[k], label=lab[k]) for k in lab], ncol=5, loc="upper center", bbox_to_anchor=(0.5, -0.1),
          fontsize=6.5)
fig.tight_layout()
fig.savefig(f"{FIG}/fig3_verdicts.pdf"); fig.savefig(f"{FIG}/fig3_verdicts.png")
plt.close(fig)
print("figures written to", FIG)
