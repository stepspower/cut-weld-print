"""make: part.py -> STEP, STL + 3MF (printed parts), drawing PDF (+ PNG), report.md and checks.json.

A draft always writes every output; failed checks are listed in red on the drawing and in the report.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import re
import sys
import time

from build123d import export_step, extrude

from . import __version__, laser, printing, sheet, solve, weld
from . import release as release_mod
from .data import load_profile, load_toml
from .api import DrawingSpec
from .geom import Features, volume
from .views import project

def load_module(path: pathlib.Path, name: str):
    """Run a script from its source every time: no __pycache__, whose mtime+size check can miss a quick edit."""
    path = pathlib.Path(path).resolve()
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None, origin=str(path)))
    mod.__file__ = str(path)
    sys.modules[name] = mod
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), mod.__dict__)
    return mod


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def ascii_name(s):
    return s.encode("ascii", "replace").decode().replace("?", "_")


def mass_text(g):
    return f"{g:.1f} g" if g < 1000 else f"{g / 1000:.3f} kg"


def make(part_path, out_dir=None, house_dir=None, png=True, quiet=False, status=None):
    """status: None = DRAFT; dict(status="RELEASED", by=..., date=...) for release.py."""
    t0 = time.perf_counter()
    part_path = pathlib.Path(part_path).resolve()
    out = pathlib.Path(out_dir or part_path.parent / "out").resolve()
    out.mkdir(parents=True, exist_ok=True)
    house = pathlib.Path(house_dir).resolve() if house_dir else None
    style = dict(sheet.STYLE)
    hmod = None
    if house and not house.is_dir():
        raise SystemExit(f"--house {house_dir}: no such folder")
    if house and (house / "house.py").exists():               # a house folder may hold only profiles/ etc.
        hmod = load_module(house / "house.py", "codecad_house")
        style.update(getattr(hmod, "STYLE", {}))
    sheet.setup_fonts(style)

    from . import inserts as ins_mod
    ins_mod.use(None, house)
    mod = load_module(part_path, "codecad_part")
    if hasattr(mod, "ASM"):
        from .make_asm import make_assembly
        return make_assembly(mod, part_path, out, house, hmod, style, png=png, quiet=quiet, status=status)
    part, P = mod.PART, mod.P
    if part.process not in ("fdm", "laser"):
        raise SystemExit(f"Part(process={part.process!r}): use 'fdm' (3D printed) or 'laser' (laser-cut plate)")
    from .printing import DOWN
    if part.process != "laser" and part.print_down not in DOWN:
        raise SystemExit(f"Part(print_down={part.print_down!r}): use one of {', '.join(DOWN)}")
    checks = []                                                   # (check id, name, PASS/WARN/FAIL, detail)

    def add(cid, name, ok, detail, warn=False):
        checks.append((cid, name, "PASS" if ok else ("WARN" if warn else "FAIL"), detail))

    # ---- check 1: the solid
    if part.profile is None:
        part.profile = {"fdm": "fdm-generic", "laser": "laser-generic"}.get(part.process, "fdm-generic")
    profile, _ppath = load_profile(part.profile, house)
    if ins_mod._CTX["used"]:                       # insert holes sized at import with the generic allowance
        before = ins_mod._CTX["offset"]
        ins_mod.use(profile, house)
        if ins_mod._CTX["offset"] != before:      # this part's printer profile differs: size them again
            name = part.profile
            mod = load_module(part_path, "codecad_part")
            part, P = mod.PART, mod.P
            part.profile = name
    ins_mod.use(profile, house)
    built = mod.build(P)
    inserts = []
    if part.process == "fdm" and isinstance(built, tuple):
        built, hw = built[0], list(built[1]) if len(built) > 1 else []
        bad = [type(x).__name__ for x in hw if not isinstance(x, ins_mod.Insert)]
        if bad:
            raise SystemExit(f"build() returned {', '.join(bad)} next to the solid: a printed part returns (solid, "
                             "[Insert, ...])")
        inserts = hw
    flat = None
    if part.process == "laser":
        if not part.thickness:
            raise SystemExit("a laser part needs Part(thickness=...)")
        flat = laser.as_flat(built)
        solid = extrude(flat.face, part.thickness)
    else:
        solid = built
    solids = solid.solids()
    add("1", "one valid closed solid", len(solids) == 1 and solid.is_valid,
        f"{len(solids)} solid(s), valid {solid.is_valid}")
    if len(solids) == 1:
        solid = solids[0]
    V = volume(solid)
    bb = solid.bounding_box()
    mats, mats_path = load_toml("materials.toml", house)
    mat = mats.get(part.material)
    if mat:
        grams = V / 1000 * mat["density"]
        add("1", "mass" if flat else "mass (solid)", True if mat.get("verified") else False,
            f"{V / 1000:.3f} cm³ x {mat['density']} g/cm³ = {mass_text(grams)} ({part.material}; "
            f"{'verified' if mat.get('verified') else 'unverified'}: {mat['source']})", warn=True)
        mass = mass_text(grams)
    else:
        add("1", "mass (solid)", False, f"material {part.material!r} not in {mats_path.name}")
        mass = "?"
    add("1", "size", True, f"{bb.size.X:.2f} x {bb.size.Y:.2f} x {bb.size.Z:.2f} mm (x y z), "
                           f"volume {V:.1f} mm³")

    # ---- checks 2-4: dimensions against the solid
    feats = Features(solid)
    spec = DrawingSpec()
    mod.drawing(spec, P)
    measured = solve.measure(spec, feats)
    bad = [d for d in spec.dims if d.error]
    for d in bad:
        add("3", f"dimension {d.name or d.kind} ({d.view})", False, d.error)
    for dv in spec.derivations:
        if dv.error:
            add("3", "derived declaration", False, dv.error)
    if not bad:
        add("3", "dimensions measured from the solid", True,
            f"{len(spec.dims)} dimensions, all within {solve.TOL} mm of the parameters")
    cov = solve.coverage(spec, feats, skip_axes="z" if flat else "")
    for c in cov:
        add("2", "dimension coverage", False, c)
    if not cov:
        n_pos = sum(len(v) for v in feats.required()[0].values())
        add("2", "dimension coverage", True, f"{n_pos} positions, {len(feats.required()[1])} sizes and "
                                             f"{len(feats.required()[2])} free-form faces all dimensioned or derived")
    lits = solve.untracked_literals(mod)
    for x in lits:
        add("2b", "untracked number", False, x)
    if not lits:
        add("2b", "untracked numbers", True, "every size in the geometry code comes from the parameters")

    tol = profile.get("rules", {}).get("tolerance", {}).get("value")
    notes, note_problems = solve.note_text(spec, measured)
    for x in note_problems:
        add("4", "note values", False, x)
    if not note_problems:
        add("4", "note values from measurements", True, f"{len(notes)} notes filled from measured dimensions")
    unused = P.unused()                 # after the notes: a note lambda may be the only reader of a parameter
    if unused:
        add("2b", "unused parameters", False, ", ".join(unused), warn=True)
    base_notes = ["Dimensions in mm." + (f" General tolerance ±{tol:g} unless stated." if tol else "")]
    if part.process == "fdm":
        face = {"-y": "front face", "+y": "back face", "-z": "underside", "+z": "top face", "-x": "left side",
                "+x": "right side"}[part.print_down]
        base_notes.append(f"Print lying on its {face} (as seen in the front view): {part.print_why}.")
        if mat:
            base_notes.append(f"Mass (solid) = {V / 1000:.2f} cm³ x {mat['density']} g/cm³ ({part.material}); "
                              "a print with infill weighs less.")
    if flat:
        t = part.thickness
        size = max(bb.size.X, bb.size.Y)
        ct = profile.get("rules", {}).get("cut_tolerance", {})
        groups = []                                    # [value, upper bound of the last column with that value]
        for ub in ct.get("sizes", []):
            v = laser.cut_tolerance(profile, t, min(ub, size) - 1e-6)
            if v is not None:
                if groups and groups[-1][0] == v:
                    groups[-1][1] = min(ub, size)
                else:
                    groups.append([v, min(ub, size)])
            if ub >= size:
                break
        steps = [f"±{v:g} up to {u:g}" for v, u in groups]
        if steps and not ct.get("verified"):
            steps[-1] += " (unverified)"
        tn, _m = laser.rule(profile, "tolerance_note", t)
        base_notes = [f"Dimensions in mm. Plate t{t:g}; laser cut, cut tolerance {', '.join(steps) or 'not given by the profile: agree it with the shop'}"
                      + (f" ({tn})." if tn else ".")]
        if mat:
            base_notes.append(f"Mass = {V / 1000:.2f} cm³ x {mat['density']} g/cm³ ({part.material}).")
    if inserts:
        ins_notes, ins_bought = ins_mod.notes_and_bought(inserts)
        base_notes += ins_notes
        part.bought = list(part.bought) + ins_bought
    notes = base_notes + notes

    # ---- check 8: heat-set inserts
    for i in inserts:
        for res, name, txt in i.check(solid):
            checks.append(("8", name, res, txt))
    if inserts:
        checks += [("8", n, r, t) for r, n, t in ins_mod.allowance_check()]

    # ---- house rules
    if hmod and hasattr(hmod, "NUMBER"):
        add("H", "drawing number format", re.match(hmod.NUMBER, part.number) is not None,
            f"{part.number} against {hmod.NUMBER}")

    # ---- views and sheet (check 5)
    views = {n: project(solid, n, hidden=(n != "iso")) for n in spec.view_names}
    if flat is not None and flat.engrave and "top" in views:      # engraving shows thin on the top view
        import numpy as np
        from build123d import Vector as _V
        from .views import _sample
        vt = views["top"]
        for g in flat.engrave:
            for e in g.edges():
                vt.thin.append(np.array([vt.uv(q + _V(0, 0, part.thickness)) for q in _sample(e)]))
    geos = sheet.dim_geometry(views, spec.dims)
    stem = out / f"{part.number}_{slug(part.name)}_rev{part.rev}"
    info = dict(name=part.name, number=part.number, rev=part.rev, qty=part.qty,
                material=part.material + (f" t{part.thickness:g}" if flat else ""),
                mass=mass, mass_label="MASS" if flat else "MASS (SOLID)", date=part.date, projection=part.projection, author=part.author,
                status="DRAFT", draft=True)
    if status:
        info.update(status=f"{status['status']} {status['date']} {status['by']}", draft=False)
    ortho = {n: v for n, v in views.items() if n != "iso"}
    layout_problems = []
    for _attempt in range(3):
        fails = [c for c in checks if c[2] == "FAIL"] + [("5", "sheet layout", "FAIL", p) for p in layout_problems
                                                         if not p.startswith("warn: ")]
        red = [(f"DRAFT, {len(fails)} failed check(s): see the report.", "red")] + \
              [(f"[{c[0]}] {c[3]}", "red") for c in fails[:6]] if fails else []
        lines = red + [(f"{i + 1}  {t}", None) for i, t in enumerate(notes)]
        vals = [d.value for d in spec.dims if d.value]
        L = sheet.layout(ortho, geos, part, style, lines, iso_view=views.get("iso"),
                         smallest=min(vals) if vals else None)
        info.update(scale=sheet.scale_text(L.scale), sheet=L.sheet)
        new = sheet.render(views, geos, L, info, style, stem.with_suffix(".pdf"),
                           stem.with_suffix(".png") if png else None,
                           title_block=getattr(hmod, "title_block", None) if hmod else None)
        if not L.fits:
            new = [L.why] + new
        if new == layout_problems:
            break
        layout_problems = new
    for p in layout_problems:
        add("5", "sheet layout", False, p.removeprefix("warn: "), warn=p.startswith("warn: "))
    if not [p for p in layout_problems if not p.startswith("warn: ")]:
        add("5", "sheet layout", True, f"{L.sheet} at {sheet.scale_text(L.scale)}; no text or dimension collisions, "
                                       "nothing off the frame")
    if "iso" in spec.view_names and not L.iso:
        add("5", "iso view", False, "no room for the iso view", warn=True)

    # ---- STEP with the part name
    solid.label = ascii_name(f"{part.number} {part.name}")
    step = stem.with_suffix(".step")
    export_step(solid, step)
    names = re.findall(r"PRODUCT\('([^']*)'", step.read_text(errors="replace"))
    add("1", "STEP product name", solid.label in names, f"{names}")

    files = [step, stem.with_suffix(".pdf")]
    if flat:
        dxf = out / laser.file_name(stem.name, part.material, part.thickness, part.qty)
        try:
            pts = laser.write_dxf(flat, dxf, profile, part.thickness)
            files.append(dxf)
            found, _facts = laser.check_dxf(dxf, profile, t=part.thickness, expect=dict(area=V / part.thickness,
                                                                                       poly=weld.face_poly(flat.face)))
            sc = laser.stock_check(profile, part.material, part.thickness)
            found += [sc] if sc else []
            for f in found:
                checks.append(("6", f.check, f.result, f.detail))
            if pts:
                checks.append(("6", "start points written", "PASS", f"{len(pts)} start points on the contours"))
        except laser.LaserError as e:
            add("6", "DXF", False, str(e))
    if part.process == "fdm":
        pchecks, pfiles, _facts = printing.export_and_check(solid, part, stem, profile)
        checks += pchecks
        files += pfiles

    checks += bought_checks(part.bought)

    # ---- report
    counts = {k: sum(1 for c in checks if c[2] == k) for k in ("PASS", "WARN", "FAIL")}
    report = stem.parent / "report.md"
    report.write_text(report_md(part, P, spec, checks, counts, files, notes, time.perf_counter() - t0, L,
                                info["status"]), encoding="utf-8")
    (out / "checks.json").write_text(json.dumps(dict(
        part=part.number, name=part.name, rev=part.rev, status=info["status"], counts=counts,
        material=part.material, thickness=part.thickness if flat else None, qty=part.qty, notes=notes,
        checks=[dict(id=c[0], check=c[1], result=c[2], detail=c[3]) for c in checks],
        dimensions=[dict(name=d.name, view=d.view, kind=d.kind, value=d.value, expected=d.expect, error=d.error)
                    for d in spec.dims],
        volume_mm3=V, mass=mass, sheet=L.sheet, scale=sheet.scale_text(L.scale),
        files=[f.name for f in files]), indent=1, ensure_ascii=False), encoding="utf-8")
    if not status:
        rel = release_mod.draft_vs_release(part_path.parent, out, part.rev, part.number)
        if rel:
            checks.append(("R", "release", rel[0], rel[1]))
            counts = {k: sum(1 for c in checks if c[2] == k) for k in ("PASS", "WARN", "FAIL")}
            report.write_text(report_md(part, P, spec, checks, counts, files, notes, time.perf_counter() - t0, L,
                                        info["status"]), encoding="utf-8")
    if not quiet:
        for c in checks:
            if c[2] != "PASS":
                print(f"  {c[2]:4s} [{c[0]}] {c[1]}: {c[3]}")
        print(f"{part.number} rev {part.rev} {info['status']}: {counts['PASS']} pass, {counts['WARN']} warn, "
              f"{counts['FAIL']} fail; {L.sheet} {sheet.scale_text(L.scale)}; {time.perf_counter() - t0:.1f} s")
        print("wrote", ", ".join(str(f.relative_to(out)) for f in files + [report]))
    return checks, counts


def bought_checks(bought):
    out = []
    for b in bought:
        res = "WARN" if b.state == "open" else "PASS"
        out.append(("B", "bought-in", res, f"{b.name}: {b.state}" + (f" ({b.url})" if b.url else "") +
                    (f"; uses {b.used}" if b.used else "") + ("; release is refused until it is confirmed"
                                                               if b.state == "open" else "")))
    return out


def report_md(part, P, spec, checks, counts, files, notes, dt, L, status="DRAFT"):
    lines = [f"# {part.number} {part.name}, rev {part.rev}: check report ({status})", "",
             f"Made {part.date} by code-cad {__version__} in {dt:.1f} s. Sheet {L.sheet}, scale "
             f"{sheet.scale_text(L.scale)}, {part.projection}-angle projection.", "",
             f"**{counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail.** A draft always writes its "
             "outputs; failed checks are also listed in red on the drawing. WARN = an unverified rule or a "
             "non-blocking finding.", "", "## Files", ""]
    lines += [f"- `{f.name}`" for f in files] + ["", "## Checks", "", "| # | check | result | numbers |",
                                                  "|---|---|---|---|"]
    lines += [f"| {c[0]} | {c[1]} | {c[2]} | {c[3].replace('|', '/')} |" for c in checks]
    lines += ["", "## Dimensions on the drawing (measured from the solid)", "",
              "| view | dimension | measured | parameter |", "|---|---|---|---|"]
    for d in spec.dims:
        sym = {"dia": "Ø", "rad": "R"}.get(d.kind, "")
        val = "no match" if d.value is None else f"{sym}{solve.fmt(d.value)}"
        lines.append(f"| {d.view} | {d.name or '-'} | {val} | {solve.fmt(d.expect)} |")
    lines += ["", "## Notes on the drawing", ""] + [f"{i + 1}. {t}" for i, t in enumerate(notes)]
    lines += ["", "## Assumptions", ""] + ([f"- {a}" for a in part.assumptions] or ["- none stated"])
    if part.bought:
        lines += ["", "## Bought-in parts", "", "| part | state | source | dimensions used |", "|---|---|---|---|"]
        lines += [f"| {b.name} | {b.state} | {b.url or '-'} | {b.used or '-'} |" for b in part.bought]
    lines += ["", "## Parameters", "", ", ".join(f"{k} = {solve.fmt(v) if isinstance(v, float) else v}"
                                                 for k, v in P.items()), ""]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="make", description=__doc__)
    ap.add_argument("part", help="path to part.py")
    ap.add_argument("--out", help="output folder (default: out/ next to part.py)")
    ap.add_argument("--house", help="house style folder with house.py (optional)")
    ap.add_argument("--no-png", action="store_true", help="skip the PNG preview of the drawing")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    _checks, counts = make(a.part, a.out, a.house, png=not a.no_png)
    return 1 if counts.get("FAIL") else 0          # every output is written either way; 1 = a check FAILed


if __name__ == "__main__":
    sys.exit(main())
