"""check: run the fabricator checks (check 6) on DXF files made by any CAD.

    python <skill>/scripts/check.py FILE_OR_FOLDER ... [--profile 247tailorsteel] [--t 3] [--house DIR] [--out DIR]

The thickness comes from --t or from the file name (..._t3_...). Exit code 1 when a check FAILs.
"""
from __future__ import annotations

import argparse
import collections
import pathlib
import re
import sys

from . import laser
from .data import load_profile


def run(paths, profile_name="laser-generic", t=None, house=None, out=None, quiet=False):
    prof, ppath = load_profile(profile_name, house)
    files = []
    for p in paths:
        p = pathlib.Path(p)
        files += sorted(p.glob("*.dxf")) + sorted(p.glob("*.DXF")) if p.is_dir() else [p]
    rows, total = [], collections.Counter()
    lines = [f"# DXF check against {prof.get('name', ppath.stem)}", "",
             f"Profile `{ppath.name}`. FAIL = breaks a verified rule; WARN = an unverified rule or a heuristic.", ""]
    if not files:
        print("no DXF files found in " + ", ".join(str(p) for p in paths))
        total["FAIL"] += 1
    for f in files:
        findings, facts = laser.check_dxf(f, prof, t=t)
        m = re.search(r"_t(\d+(?:\.\d+)?)(?:_|\.|$)", f.stem)
        if t is not None and m and abs(float(m.group(1)) - t) > 1e-9:
            findings.append(laser.Finding("thickness", "WARN", f"--t {t:g} overrides t{m.group(1)} in the file name"))
        if facts and facts.get("t"):
            sc = laser.stock_check(prof, None, facts["t"])
            if sc:
                findings.append(sc)
        c = collections.Counter(x.result for x in findings)
        total.update(c)
        rows.append((f, c, facts))
        lines += [f"## {f.name}", ""]
        if facts:
            size = facts.get("size")
            lines.append(f"t{facts['t']:g}; {facts['parts']} part(s)" + (f", {size[0]:g} x {size[1]:g}" if size else "")
                         + f"; {facts['holes']} cut-outs; cut length {facts['cut_length'] / 1000:.2f} m; "
                         f"{facts['pierces']} pierces" +
                         (f"; smallest dams {', '.join(f'{w[0]:g}' for w in facts.get('webs', [])[:3])}"
                          if facts.get("webs") else ""))
            lines.append("")
        lines += ["| check | result | detail |", "|---|---|---|"]
        lines += [f"| {x.check} | {x.result} | {x.detail.replace('|', '/')} |" for x in findings]
        lines.append("")
        if not quiet:
            bad = [x for x in findings if x.result != "PASS"]
            print(f"{f.name}: {c['PASS']} pass, {c['WARN']} warn, {c['FAIL']} fail")
            for x in bad:
                print(f"  {x.result:4s} {x.check}: {x.detail}")
    summary = f"{len(files)} file(s): {total['PASS']} pass, {total['WARN']} warn, {total['FAIL']} fail"
    lines[2:2] = [f"**{summary}.**", ""]
    if out:
        o = pathlib.Path(out)
        o.mkdir(parents=True, exist_ok=True)
        (o / "dxf-check.md").write_text("\n".join(lines), encoding="utf-8")
    if not quiet:
        print(summary)
    return rows, total


def main(argv=None):
    ap = argparse.ArgumentParser(prog="check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="DXF files or folders")
    ap.add_argument("--profile", default="laser-generic", help="profile name in assets/profiles (or the house "
                                                               "folder's profiles/), or a path to a .toml")
    ap.add_argument("--t", type=float, help="plate thickness in mm (default: from the file name, ..._t3_...)")
    ap.add_argument("--house", help="house folder with its own profiles/")
    ap.add_argument("--out", help="write dxf-check.md into this folder")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _rows, total = run(a.paths, a.profile, a.t, a.house, a.out)
    return 1 if total["FAIL"] else 0
