"""Amendment R1.D: compare the re-executed original notebooks with their saved outputs.

usage: python r1_nbcompare.py <dir with "<name>.executed.ipynb"> <dir with saved nb_graphs.txt, nb_activity.txt> <out dir>
Each executed notebook is dumped in the format of the saved dumps (sources/original/nb_*.txt: "--- CODE[i]" + source, then
"  >>> OUT:" + each output's text cut at 1,800 characters, "#### MD[i] " + markdown source). Dumping the Zenodo notebooks
with their saved outputs this way gives the saved dumps (line endings aside). Per code cell: identical / differs / error
(an error output). If a dump has the saved line layout (same number of lines, markers on the same lines), build_targets.py
parses it and the RQ1 fields of that notebook go to <out dir>/orignb_fields.json, to be compared with orig_targets.json.
-> <out dir>/orignb_compare.json, orignb_fields.json, nb_graphs.txt and nb_activity.txt (dumps of the executed notebooks)
"""
import json, os, re, shutil, subprocess, sys, tempfile

NB = {"graphs": "Graphs metrics", "activity": "Ecosystem activity"}
CUT = 1800
HERE = os.path.dirname(os.path.abspath(__file__))


def _otext(o):
    t = o.get("output_type")
    if t == "stream":
        x = o.get("text", "")
    elif t in ("execute_result", "display_data"):
        x = o.get("data", {}).get("text/plain", "")
    elif t == "error":
        x = "\n".join(o.get("traceback", []))
    else:
        x = ""
    return "".join(x) if isinstance(x, list) else x


def dump(nb):
    """Saved-dump format; returns (text, {code cell index: has an error output})."""
    out, err = [], {}
    for i, c in enumerate(nb["cells"]):
        s = "".join(c["source"]) if isinstance(c["source"], list) else c["source"]
        if c["cell_type"] == "markdown":
            out.append("\n#### MD[%d] %s\n" % (i, s))
        elif c["cell_type"] == "code":
            out.append("\n--- CODE[%d]\n%s\n" % (i, s))
            os_ = c.get("outputs", [])
            err[i] = any(o.get("output_type") == "error" for o in os_)
            for o in os_:
                out.append("  >>> OUT:\n%s\n" % _otext(o)[:CUT])
    return "".join(out), err


def parse(text):
    """Dump -> {code cell index: [output texts]}; both sides are parsed the same way."""
    cells, cur, mode = {}, None, None
    for line in text.split("\n"):
        m = re.match(r"^--- CODE\[(\d+)\]$", line)
        if m:
            cur, mode = int(m[1]), "src"
            cells[cur] = []
        elif line.startswith("#### MD["):
            cur, mode = None, "md"
        elif line == "  >>> OUT:" and cur is not None:
            cells[cur].append([])
            mode = "out"
        elif mode == "out" and cur is not None:
            cells[cur][-1].append(line)
    return {i: ["\n".join(o).rstrip("\n") for o in outs] for i, outs in cells.items()}


def layout(text):
    lines = text.rstrip("\n").split("\n")
    return len(lines), [k for k, l in enumerate(lines) if l.startswith(("--- CODE[", "#### MD[")) or l == "  >>> OUT:"]


def main():
    ex_dir, saved_dir, out_dir = sys.argv[1:4]
    os.makedirs(out_dir, exist_ok=True)
    R, ok = {"notebooks": {}}, {}
    for key, name in NB.items():
        saved = open(f"{saved_dir}/nb_{key}.txt", encoding="utf-8", newline="").read().replace("\r\n", "\n")
        p = f"{ex_dir}/{name}.executed.ipynb"
        ok[key] = False
        if not os.path.exists(p):
            R["notebooks"][key] = {"status": "missing", "path": p}
            continue
        text, err = dump(json.load(open(p, encoding="utf-8")))
        with open(f"{out_dir}/nb_{key}.txt", "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        sv, ev = parse(saved), parse(text)
        rows = {}
        for i in sorted(set(sv) | set(ev)):
            rows[i] = "error" if err.get(i) else ("identical" if sv.get(i) == ev.get(i) else "differs")
        ok[key] = layout(saved) == layout(text)
        R["notebooks"][key] = {
            "status": "executed", "same_layout": ok[key],
            "counts": {k: sum(1 for v in rows.values() if v == k) for k in ("identical", "differs", "error")},
            "cells": {str(k): v for k, v in rows.items()},
            "differs_cells": [k for k, v in rows.items() if v == "differs"],
            "error_cells": [k for k, v in rows.items() if v == "error"]}
    fields = {}
    if any(ok.values()):
        with tempfile.TemporaryDirectory() as td:
            for key in NB:  # a notebook without the saved layout is replaced by the saved dump, and its fields are dropped
                shutil.copy(f"{out_dir}/nb_{key}.txt" if ok[key] else f"{saved_dir}/nb_{key}.txt", f"{td}/nb_{key}.txt")
            r = subprocess.run([sys.executable, os.path.join(HERE, "build_targets.py"), td], cwd=td, capture_output=True,
                               text=True)
            if r.returncode == 0:
                T = json.load(open(f"{td}/orig_targets.json"))
                fields = {k: T[k] for k in NB if ok[k]}
                R["build_targets"] = "ok"
            else:
                R["build_targets"] = "failed: " + r.stderr[-2000:]
    else:
        R["build_targets"] = "not run: no executed dump has the saved layout"
    json.dump(fields, open(f"{out_dir}/orignb_fields.json", "w"), indent=1)
    json.dump(R, open(f"{out_dir}/orignb_compare.json", "w"), indent=1)
    print(json.dumps({k: [v.get("counts"), v.get("same_layout")] for k, v in R["notebooks"].items()}), R["build_targets"])


if __name__ == "__main__":
    main()
