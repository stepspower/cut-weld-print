"""make for a weldment (a module with ASM = Assembly(...)): tabs and slots, checks, one DXF per item, a STEP
assembly of named solids, a multi-page drawing (assembly with parts list, then one page per item) and the report."""
from __future__ import annotations

import collections
import io
import json
import math
import pathlib
import re
import time

import shapely
from build123d import Compound, Vertex, export_step, extrude
from matplotlib.backends.backend_pdf import PdfPages

from . import __version__, laser, sheet, solve, weld
from . import release as release_mod
from .api import DrawingSpec, Keep, Part
from .fasteners import Bolt
from .data import load_profile, load_toml
from .geom import F, Features, volume
from .views import project


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def ascii_name(s):
    return s.encode("ascii", "replace").decode().replace("?", "_")


def kg(g):
    return f"{g / 1000:.2f} kg" if g >= 1000 else f"{g:.0f} g"


# ------------------------------------------------------------------ items

_SAME_MM2 = 0.01        # absolute: two cut parts differing by more than 0.01 mm² of outline are different parts
_FLIPS = [(1, 0, 0, 1), (-1, 0, 0, 1), (1, 0, 0, -1), (-1, 0, 0, -1)]


def _norm(poly, flip):
    a, b, c, d = flip
    q = shapely.affinity.affine_transform(poly, [a, b, c, d, 0, 0])
    x0, y0, _x1, _y1 = q.bounds
    return shapely.affinity.translate(q, -x0, -y0)


def congruent(p: weld.Plate, q: weld.Plate):
    """'same', 'mirrored' (the same flat part turned over) or None."""
    if abs(p.t - q.t) > 1e-6 or p.material != q.material:
        return None
    a, b = weld.face_poly(p.face), weld.face_poly(q.face)
    if abs(a.area - b.area) > _SAME_MM2 or len(a.interiors) != len(b.interiors):
        return None
    na = _norm(a, _FLIPS[0])
    for i, fl in enumerate(_FLIPS):
        if na.symmetric_difference(_norm(b, fl)).area < _SAME_MM2:
            return "same" if i in (0, 3) else "mirrored"
    return None


def group_items(order):
    items = []                                    # dict(plates=[...], how=[...])
    for p, _d in order:
        for it in items:
            if it["plates"][0].name == p.name:
                how = congruent(it["plates"][0], p)
                if how:
                    it["plates"].append(p)
                    it["how"].append(how)
                    break
        else:
            items.append(dict(plates=[p], how=["same"]))
    return items


# ------------------------------------------------------------------ part pages

def _extreme_sel(feats, axis, val, m):
    """A selector for the outline's extreme along axis at val: a plane, else a straight edge, else an arc's
    extreme."""
    for pl in feats.planes:
        if pl.axis == axis and abs(pl.at - val) < 1e-4:
            c = pl.shape.center()
            return F.plane(axis, (c.X, c.Y, m))
    for e in feats.lines:
        if e.dir_axis == "z" and abs(getattr(e.p, axis.upper()) - val) < 1e-4:
            return F.edge((e.p.X, e.p.Y, m))
    for c in feats.cyls:
        if c.axis == "z":
            for sgn in (1, -1):
                if abs(getattr(c.center, axis.upper()) + sgn * c.r - val) < 1e-4:
                    pt = [c.center.X, c.center.Y, m]
                    pt["xy".index(axis)] += sgn * c.r
                    return F.cyl(tuple(pt)).ext(("+" if sgn > 0 else "-") + axis)
    return None


def part_spec(solid, t, angle=225):
    """Overall size and hole diameters for an item page (informational: the DXF is the cutting data)."""
    feats = Features(solid)
    spec = DrawingSpec()
    spec.views("top")
    bb = solid.bounding_box()
    m = t / 2
    for axis, lo, hi, kind in (("x", bb.min.X, bb.max.X, "h"), ("y", bb.min.Y, bb.max.Y, "v")):
        a, b = _extreme_sel(feats, axis, lo, m), _extreme_sel(feats, axis, hi, m)
        if a and b:
            (spec.hdim if kind == "h" else spec.vdim)("top", a, b, round(hi - lo, 4),
                                                      side="bottom" if kind == "h" else "left")
    holes = []
    poly = weld.face_poly(_top_face(solid))
    for hole in poly.interiors:
        h = shapely.Polygon(hole)
        c = h.centroid
        ds = [math.dist((c.x, c.y), q) for q in hole.coords]
        r = max(ds)                                   # the ring's points lie on the circle
        if len(ds) >= 12 and r - min(ds) < 1e-3 * r + 1e-6 and abs(h.area / (math.pi * r * r) - 1) < 0.01:
            holes.append((round(2 * r, 2), c.x, c.y))
    by = {}
    for d, x, y in holes:
        by.setdefault(d, []).append((x, y))
    for d, pts in by.items():
        x, y = pts[0]
        try:
            spec.dia("top", F.cyl((x + d / 2, y, m)), d, n=len(pts), angle=angle)
        except Exception:
            pass
    return spec, by


def _top_face(solid):
    return max((f for f in solid.faces() if f.geom_type.name == "PLANE" and abs(f.normal_at().Z) > 0.999),
               key=lambda f: f.center().Z)


# ------------------------------------------------------------------ main

def make_assembly(mod, part_path, out, house, hmod, style, png=True, quiet=False, status=None):
    t0 = time.perf_counter()
    A, P = mod.ASM, mod.P
    checks = []

    def add(cid, name, res, detail):
        checks.append((cid, name, res if isinstance(res, str) else ("PASS" if res else "FAIL"), detail))

    profile, _pp = load_profile(A.profile or "laser-generic", house)
    mats, _ = load_toml("materials.toml", house)
    tables, _ = load_toml("thickness.toml", house)
    fitc, _ = load_toml("fit.toml", house)
    res = mod.build(P)
    lits = solve.untracked_literals(mod)                          # check 2b, as for a single part
    for x in lits:
        add("2b", "untracked number", False, x)
    if not lits:
        add("2b", "untracked numbers", True, "every size in the geometry code comes from the parameters")
    plates, joints = res[0], res[1]
    keeps, hardware = [], []
    for x in (res[2] if len(res) > 2 else []):
        if isinstance(x, Bolt):
            hardware.append(x)
            keeps += x.keeps
        else:
            keeps.append(x)
    for p in plates:
        if p.material not in mats:
            add("1", "material", False, f"{p.name}: material {p.material!r} not in materials.toml")
    for c in weld.build(plates, joints, profile, mats, tables, fitc, A.weld_a, A.weld_level):
        add("W", c[1], c[0], c[2])
    sols = {id(p): p.solid() for p in plates}
    for p in plates:
        s = sols[id(p)]
        add("1", "solid", len(s.solids()) == 1 and s.is_valid, f"{p.name}: {len(s.solids())} solid, valid "
                                                                 f"{s.is_valid}")
    for c in weld.interference(plates) + weld.one_way(plates, joints):
        add("W", c[1], c[0], c[2])
    order, bo = weld.build_order(plates, joints)
    for c in bo:
        add("W", c[1], c[0], c[2])
    placed = [q for q, _d in order]
    order += [(p, None) for p in plates if p not in placed]

    # items, codes, marks
    items = group_items(order)
    frozen, used = release_mod.previous_items(pathlib.Path(part_path).parent, A.number)   # frozen once released
    if frozen:
        nxt = max(used) + 1
        for it in items:
            nm = it["plates"][0].name
            if nm in frozen and frozen[nm] not in [x.get("k") for x in items]:
                it["k"] = frozen[nm]
        for it in items:
            if "k" not in it:
                it["k"], nxt = nxt, nxt + 1
        items.sort(key=lambda it: it["k"])
    prefix = A.number if A.mark == "" else A.mark
    for i, it in enumerate(items, 1):
        k = it.get("k", i)
        p0 = it["plates"][0]
        it["k"], it["qty"] = k, len(it["plates"]) * A.qty
        it["code"] = f"{A.number}-{k}"
        for p in it["plates"]:
            p.item = it["code"]
        mat = mats.get(p0.material, {})
        it["g"] = volume(sols[id(p0)]) / 1000 * mat.get("density", float("nan"))
        twins = [o for o in items[:i - 1] if o["plates"][0].name == p0.name]
        for o in twins:
            add("A", "identical parts", "WARN", f"items {o['k']} and {k} are both named '{p0.name}' but are not the "
                                                "same flat part (not even mirrored): different tabs or holes; give them "
                                                "different names, or make them alike so one DXF serves both")
        for o in items[:i - 1]:
            q0 = o["plates"][0]
            if q0.name != p0.name and congruent(q0, p0):
                add("A", "identical parts", "WARN", f"items {o['k']} '{q0.name}' and {k} '{p0.name}' are the same "
                                                    "flat part (a mirrored one turned over): give them one name to "
                                                    "cut them from one DXF")
        if len(it["plates"]) > 1:
            how = "identical" if all(h == "same" for h in it["how"]) else "the same flat part, mirrored ones " \
                                                                        "turned over"
            add("A", "identical parts", True, f"item {k} {p0.name}: {len(it['plates'])} plates are {how}: one "
                                              "DXF")
    if prefix is not None:                       # one form of the mark for every item: the longest that fits all
        tail = prefix.split("-")[-1] if prefix else ""
        forms = [prefix + "-"] + ([tail + "-"] if tail and tail != prefix else []) + [""]
        for form in forms:
            placed_all = []
            for it in items:
                p0 = it["plates"][0]
                gap, _m = laser.rule(profile, "engrave_gap", p0.t)
                h = None
                for hh in sorted({A.mark_h, 9.0}, reverse=True):
                    h = weld.place_mark(p0, f"{form}{it['k']}", joints, gap or 1.5, h=hh)
                    if h:
                        break
                placed_all.append(h)
            if all(placed_all) or form == forms[-1]:
                break
        for it, h in zip(items, placed_all):
            p0 = it["plates"][0]
            text = f"{form}{it['k']}"
            if h:
                for p in it["plates"][1:]:
                    p.marks = p0.marks
                it["mark"] = text
                add("W", "item mark", True, f"item {it['k']} {p0.name}: '{text}' engraved, {h:g} mm high, clear of "
                    "the cuts and of the areas the other plates cover" +
                    ("" if form == forms[0] else f" (the full code '{forms[0]}{it['k']}' does not fit every item)"))
            else:
                p0.marks = []
                add("W", "item mark", "WARN", f"item {it['k']} {p0.name}: no room for '{text}' at 9 mm or more; "
                                              "mark=None to leave marks out")
    total = sum(it["g"] * len(it["plates"]) for it in items)
    lim = A.lift_limit if A.lift_limit is not None else getattr(hmod, "LIFT_LIMIT_KG", None) if hmod else None
    heavy = max(items, key=lambda it: it["g"])
    if lim:
        add("A", "lift weight", total / 1000 <= lim or "WARN",
            f"assembly {kg(total)}, heaviest part {heavy['plates'][0].name} {kg(heavy['g'])}; one-person limit "
            f"{lim:g} kg" + ("" if total / 1000 <= lim else ": needs two people or a hoist once welded"))
    else:
        add("A", "mass", True, f"assembly {kg(total)}, heaviest part {heavy['plates'][0].name} {kg(heavy['g'])} "
                               "(no lift limit set)")
    for hw in hardware:
        for res_, txt in hw.hole_check(plates):
            add("A", "bolt hole", res_, txt)
        if hw.length_check:
            add("A", "bolt length", *hw.length_check)
    for i, h1 in enumerate(hardware):                     # bolts must not run into each other
        b1 = [b for _l, b in h1.solids]
        for h2 in hardware[i + 1:]:
            ov = sum(x.volume for a in b1 for b in (b for _l, b in h2.solids) for x in (a & b).solids())
            if ov > 1e-3:
                add("A", "clearance", False, f"{h1.size} at {tuple(h1.at)} and {h2.size} at {tuple(h2.at)} overlap "
                                             f"({ov:.1f} mm³)")
    for kp in keeps:
        ds, hits = [], []
        for p in plates:
            ov = sum(x.volume for x in (kp.shape & sols[id(p)]).solids())
            if ov > 1e-3:
                hits.append(f"{p.name} ({ov:.1f} mm³)")
            if p is kp.on:
                continue
            ds.append((kp.shape.distance_to(sols[id(p)]), p.name))
        ds.sort()
        if hits:
            add("A", "clearance", False, f"{kp.name} runs into {', '.join(hits)}")
        elif ds:
            d, nm = ds[0]
            ok = d >= kp.min - 1e-9
            add("A", "clearance", ok, f"{kp.name}: {d:.1f} mm to {nm} (nearest), "
                + ", ".join(f"{x:.1f} to {n}" for x, n in ds[1:4]) + f"; minimum {kp.min:g}"
                + (f"; size from {kp.source}" if kp.source else "; size assumed"))

    # files
    stem = out / f"{A.number}_{slug(A.name)}_rev{A.rev}"
    files = []
    for it in items:
        p0 = it["plates"][0]
        dxf = out / laser.file_name(f"{it['code']}_{slug(p0.name)}", p0.material, p0.t, it["qty"])
        try:
            fl = weld.flat(p0)
            laser.write_dxf(fl, dxf, profile, p0.t)
            files.append(dxf)
            found, _f = laser.check_dxf(dxf, profile, t=p0.t, expect=dict(poly=weld.face_poly(p0.face)))
            sc = laser.stock_check(profile, p0.material, p0.t)
            for f in found + ([sc] if sc else []):
                checks.append(("6", f.check, f.result, f"item {it['k']}: {f.detail}"))
        except laser.LaserError as e:
            add("6", "DXF", False, f"item {it['k']}: {e}")
    solids = []
    for p in plates:
        s = sols[id(p)]
        s.label = ascii_name(f"{p.item} {p.name}")
        solids.append(s)
    for hw in hardware:
        for lab, body in hw.solids:
            for b in body.solids():
                b.label = ascii_name(lab)
                solids.append(b)
    asm = Compound(children=solids)
    asm.label = ascii_name(f"{A.number} {A.name}")
    step = stem.with_suffix(".step")
    export_step(asm, step)
    names = re.findall(r"PRODUCT\('([^']*)'", step.read_text(errors="replace"))
    add("1", "STEP product names", all(s.label in names for s in solids), f"{sorted(set(names))}")
    files.append(step)

    # drawing
    notes_parts = [f"{it['k']}  {it['plates'][0].name}, {it['plates'][0].material} t{it['plates'][0].t:g}, "
                   f"{it['qty']} off, {kg(it['g'])} each" for it in items]
    by_plate = {id(p): it for it in items for p in it["plates"]}
    bo_text = []
    for i, (p, d) in enumerate(order):
        bo_text.append(f"{by_plate[id(p)]['k']} {p.name}" + (f" {weld._dir_text(d)}" if d else " first, flat"))
    spec = DrawingSpec()
    has_drawing = hasattr(mod, "drawing")
    if has_drawing:
        mod.drawing(spec, P)
    if not spec.view_names:
        spec.views("front", "top", "left", "iso")
    feats = Features(asm)
    measured = solve.measure(spec, feats)
    for d in spec.dims:
        if d.error:
            add("3", f"dimension {d.name or d.kind} ({d.view})", False, d.error)
    if spec.dims and not any(d.error for d in spec.dims):
        add("3", "assembly dimensions", True, f"{len(spec.dims)} dimensions measured from the assembly")
    user_notes, note_problems = solve.note_text(spec, measured)
    for x in note_problems:
        add("4", "note values", False, x)
    hw_count = collections.Counter(line for hw in hardware for line in hw.bom)
    if hw_count:
        notes_parts.append("Hardware: " + "; ".join(f"{n * A.qty}x {t}" for t, n in hw_count.items()) + ".")
    lines_parts = ["PARTS LIST (item, name, material, quantity, mass each):"] + notes_parts + \
                  [f"Total {kg(total)}." + (f" One-person lift limit {lim:g} kg." if lim else "")]
    fit0 = next((j.fit for j in joints if j.fit), None)
    asm_notes = lines_parts + [
        A.weld,
        "Build order (each part goes on with one straight move): " + "; ".join(bo_text) + ".",
        "Tabs and slots: slot = plate t + its plus thickness tolerance + cut tolerance + 0.2; one locator tab per "
        "joint fits along its length, the others have room for the cut tolerances. Tab tips flush with the far "
        "face.",
        "Dimensions in mm. Laser cut parts per the DXF files; item codes engraved.",
    ] + user_notes
    sheet.setup_fonts(style)
    views = {n: project(asm, n, hidden=False) for n in spec.view_names}
    geos = sheet.dim_geometry(views, spec.dims)
    pdf_path = stem.with_suffix(".pdf")
    pages = []
    info0 = dict(name=A.name, number=A.number, rev=A.rev, qty=A.qty, material="see parts list", mass=kg(total),
                 mass_label="MASS", date=A.date, projection=A.projection, author=A.author, status="DRAFT",
                 draft=True)
    if status:
        info0.update(status=f"{status['status']} {status['date']} {status['by']}", draft=False)
    asm_part = Part(A.name, A.number, A.rev, projection=A.projection, sheet=A.sheet, scale=A.scale)
    def anchor(p, v):
        """A point on the part's face that looks most towards the viewer, as far as possible from the other parts
        as they appear in the view (so the leader ends on something visible)."""
        vd = v.N
        faces = [f for f in sols[id(p)].faces() if f.geom_type.name == "PLANE" and f.normal_at().dot(vd) > 0.05]
        if not faces:
            return v.uv(sols[id(p)].center())
        f = max(faces, key=lambda f: f.area * f.normal_at().dot(vd))
        bodies = [sols[id(q)] for q in plates if q is not p] + [b for hw in hardware for _l, b in hw.solids]
        others = shapely.unary_union([shapely.MultiPoint([tuple(v.uv(x)) for x in q.vertices()]).convex_hull
                                      for q in bodies])
        own = shapely.Polygon([tuple(v.uv(x)) for x in f.outer_wire().vertices()]).convex_hull
        best, bd = None, -1e9
        for i in range(1, 12):
            for j in range(1, 12):
                q = f.position_at(i / 12, j / 12)
                if f.distance_to(Vertex(q.X, q.Y, q.Z)) > 1e-3:
                    continue                                  # outside the trimmed face
                uv = shapely.Point(tuple(v.uv(q)))
                if not own.buffer(-1.0).contains(uv):
                    continue
                dd = uv.distance(others.boundary) * (-1 if others.contains(uv) else 1)
                if dd > bd:
                    best, bd = uv, dd
        if best is None:
            c = f.center()
            return v.uv(c)
        return (best.x, best.y)

    def balloons(cv, L, s, frames):
        if "iso" not in frames:
            return
        ox, oy, k = frames["iso"]
        v = views["iso"]
        lo, hi = v.bbox()
        cx, cy = ox + (lo[0] + hi[0]) / 2 * k, oy + (lo[1] + hi[1]) / 2 * k
        rx, ry = (hi[0] - lo[0]) / 2 * k + 9, (hi[1] - lo[1]) / 2 * k + 9
        done = []
        drawn = shapely.unary_union([ln for ln, lo in cv.lines if lo.startswith("view:iso")])
        fr, tb, _va, _na = sheet.frame_rects(L.W, L.H, cv.st, L.band)
        sheet_frame, sheet_tb = shapely.box(*fr), shapely.box(*tb)
        for it in items:
            u = anchor(it["plates"][0], v)
            ax_, ay_ = ox + u[0] * k, oy + u[1] * k
            ang = math.atan2(ay_ - cy, ax_ - cx)

            def bad(a):
                near = any(abs(math.remainder(a - b, 2 * math.pi)) < 0.5 for b in done)
                label = abs(math.remainder(a + math.pi / 2, 2 * math.pi)) < 0.45      # the view's label below
                return near or label

            def spot(a, clear_lines):
                for f in [1 + 0.05 * i for i in range(13)]:  # an ellipse cuts inside the view's corners: step out
                    bx, by = cx + rx * f * math.cos(a), cy + ry * f * math.sin(a)
                    ball = shapely.Point(bx, by).buffer(5.5)
                    if not sheet_frame.contains(ball) or ball.intersects(sheet_tb):
                        return None                          # never off the frame or into the title block
                    if not clear_lines or not ball.intersects(drawn):
                        return bx, by
                return None
            steps = [0] + [x * sg for x in (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0) for sg in (1, -1)]
            got = None
            for clear_lines, avoid in ((True, True), (False, True), (False, False)):
                for st_ in steps:
                    a = ang + st_
                    if avoid and bad(a):
                        continue
                    xy = spot(a, clear_lines)
                    if xy:
                        got = (a, xy)
                        break
                if got:
                    break
            ang, (bx, by) = got if got else (ang, (cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
            done.append(ang)
            d = math.hypot(bx - ax_, by - ay_)
            ex, ey = bx - (bx - ax_) / d * 3.5, by - (by - ay_) / d * 3.5
            cv.line([ax_, ex], [ay_, ey], owner=f"balloon{it['k']}")
            cv.ax.plot([ax_], [ay_], "o", ms=2, color=cv.st["ink"], zorder=3)
            th = [math.radians(a) for a in range(0, 361, 10)]
            cv.line([bx + 3.5 * math.cos(a) for a in th], [by + 3.5 * math.sin(a) for a in th],
                    owner=f"balloon{it['k']}")
            cv.text(bx, by, str(it["k"]), owner=f"balloon{it['k']}", ha="center", va="center")

    def engraving(p):
        def draw(cv, L, s, frames):
            if "top" not in frames or not p.marks:
                return
            ox, oy, k = frames["top"]
            for line in p.marks:
                cv.line([ox + x * k for x, _y in line], [oy + y * k for _x, y in line], lw=cv.st["lw_thin"],
                        owner="view:top:mark", color=cv.st["muted"], check=False)
        return draw

    layout_problems = []
    with PdfPages(pdf_path) as pdf:
        fails = [c for c in checks if c[2] == "FAIL"]
        red = ([(f"DRAFT, {len(fails)} failed check(s): see the report.", "red")] +
               [(f"[{c[0]}] {c[3]}", "red") for c in fails[:4]]) if fails else []
        lines = red + [(t, None) for t in asm_notes]
        ortho = {n: v for n, v in views.items() if n != "iso"}
        L = sheet.layout(ortho, geos, asm_part, style, lines, iso_view=views.get("iso"))
        info = dict(info0, scale=sheet.scale_text(L.scale), sheet=L.sheet)
        pr = sheet.render(views, geos, L, info, style, pdf, stem.with_name(stem.name + "_p1.png") if png else None,
                          title_block=getattr(hmod, "title_block", None) if hmod else None, extra=balloons)
        layout_problems += [f"page 1: {x}" for x in ([L.why] if not L.fits else []) + pr]
        pages.append(f"1 assembly ({L.sheet} {sheet.scale_text(L.scale)})")
        for it in items:
            p0 = it["plates"][0]
            loc = extrude(p0.face, p0.t)
            pv = {"top": project(loc, "top", hidden=False)}
            pf = Features(loc)
            _spec0, holes = part_spec(loc, p0.t)
            x0, y0 = weld.face_poly(p0.face).bounds[:2]
            hl = [f"Ø{d:g} at " + ", ".join(f"({x - x0:.1f}, {y - y0:.1f})" for x, y in pts) for d, pts in
                  holes.items()]
            sl = []
            for J in joints:
                if J.slot is p0:
                    for tb in J.tabs:
                        sx, sy = tb["slot_c"]
                        sl.append(f"{tb['W']:g} x {tb['L']:g} at ({sx - x0:.1f}, {sy - y0:.1f})"
                                  + (" open" if tb["open"] else "") + (" +corner holes" if tb["ears"] else ""))
            pn = [f"Item {it['k']} of {A.number}: {it['qty']} off; {kg(it['g'])} each.",
                  f"Cut from {laser.file_name(it['code'] + '_' + slug(p0.name), p0.material, p0.t, it['qty'])}; "
                  "the DXF is the cutting data. Positions from the lower-left corner of the outline.",
                  ] + ([f"Holes: {'; '.join(hl)}."] if hl else []) + \
                 ([f"Slots (centre, w x l): {'; '.join(sl)}."] if sl else []) + \
                 ([f"Engraved '{it.get('mark')}' on this face (grey)."] if p0.marks else [])
            tries = []
            for ang in (225, 45, 135, 315):                  # leader angles until the page has no collision
                pspec, holes = part_spec(loc, p0.t, ang)
                solve.measure(pspec, pf)
                bad_dims = [d for d in pspec.dims if d.error]
                pspec.dims = [d for d in pspec.dims if not d.error]
                pg = sheet.dim_geometry(pv, pspec.dims)
                vals = [d.value for d in pspec.dims if d.value]
                PL = sheet.layout(pv, pg, Part(p0.name, it["code"], A.rev, projection=A.projection), style,
                                  [(t_, None) for t_ in pn], smallest=min(vals) if vals else None)
                probe = sheet.render(pv, pg, PL, dict(info0, scale="", sheet=""), style, io.BytesIO())
                tries.append((len([x for x in probe if not x.startswith("warn: ")]), ang))
                if tries[-1][0] == 0:
                    break
            ang = min(tries)[1]
            pspec, holes = part_spec(loc, p0.t, ang)
            solve.measure(pspec, pf)
            for d in pspec.dims:
                if d.error:
                    add("5", "item page dimension", "WARN", f"item {it['k']}: {d.error}")
            pspec.dims = [d for d in pspec.dims if not d.error]
            pg = sheet.dim_geometry(pv, pspec.dims)
            ppart = Part(p0.name, it["code"], A.rev, projection=A.projection)
            vals = [d.value for d in pspec.dims if d.value]
            PL = sheet.layout(pv, pg, ppart, style, [(t, None) for t in pn], smallest=min(vals) if vals else None)
            pinfo = dict(info0, name=p0.name, number=it["code"], qty=it["qty"], material=f"{p0.material} t{p0.t:g}",
                         mass=kg(it["g"]), scale=sheet.scale_text(PL.scale), sheet=PL.sheet)
            pr = sheet.render(pv, pg, PL, pinfo, style, pdf,
                              stem.with_name(stem.name + f"_p{it['k'] + 1}.png") if png else None,
                              title_block=getattr(hmod, "title_block", None) if hmod else None,
                              extra=engraving(p0))
            layout_problems += [f"page {it['k'] + 1}: {x}" for x in ([PL.why] if not PL.fits else []) + pr]
            pages.append(f"{it['k'] + 1} item {it['k']} {p0.name} ({PL.sheet} {sheet.scale_text(PL.scale)})")
    for x in layout_problems:
        add("5", "sheet layout", "WARN" if "warn: " in x else False, x.replace("warn: ", ""))
    if not [x for x in layout_problems if "warn: " not in x]:
        add("5", "sheet layout", True, f"{len(pages)} pages: {'; '.join(pages)}; no collisions")
    files.append(pdf_path)

    for b in A.bought:
        checks.append(("B", "bought-in", "WARN" if b.state == "open" else "PASS",
                       f"{b.name}: {b.state}" + (f" ({b.url})" if b.url else "") + (f"; uses {b.used}" if b.used else "")
                       + ("; release is refused until it is confirmed" if b.state == "open" else "")))
    counts = {k: sum(1 for c in checks if c[2] == k) for k in ("PASS", "WARN", "FAIL")}
    report = out / "report.md"
    report.write_text(report_md(A, P, items, joints, checks, counts, files, asm_notes, time.perf_counter() - t0,
                                info0["status"]), encoding="utf-8")
    (out / "checks.json").write_text(json.dumps(dict(
        assembly=A.number, name=A.name, rev=A.rev, status=info0["status"], counts=counts,
        checks=[dict(id=c[0], check=c[1], result=c[2], detail=c[3]) for c in checks],
        items=[dict(item=it["k"], code=it["code"], name=it["plates"][0].name, material=it["plates"][0].material,
                    t=it["plates"][0].t, qty=it["qty"], mass_g=round(it["g"], 1)) for it in items],
        joints=[dict(joint=J.name, tabs=[{k: v for k, v in t.items() if k != "slot_poly"} for t in J.tabs],
                     fit={k: v for k, v in J.fit.items()}) for J in joints],
        notes=asm_notes, mass_g=round(total, 1), files=[f.name for f in files]), indent=1, ensure_ascii=False, default=str),
        encoding="utf-8")
    if not status:
        rel = release_mod.draft_vs_release(pathlib.Path(part_path).parent, out, A.rev, A.number)
        if rel:
            checks.append(("R", "release", rel[0], rel[1]))
            counts = {k: sum(1 for c in checks if c[2] == k) for k in ("PASS", "WARN", "FAIL")}
            report.write_text(report_md(A, P, items, joints, checks, counts, files, asm_notes,
                                        time.perf_counter() - t0, info0["status"]), encoding="utf-8")
    if not quiet:
        for c in checks:
            if c[2] != "PASS":
                print(f"  {c[2]:4s} [{c[0]}] {c[1]}: {c[3]}")
        print(f"{A.number} rev {A.rev} {info0['status']}: {counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail; "
              f"{len(items)} items, {len(plates)} plates, {kg(total)}; {time.perf_counter() - t0:.1f} s")
        print("wrote", ", ".join(f.name for f in files + [report]))
    return checks, counts


def report_md(A, P, items, joints, checks, counts, files, notes, dt, status="DRAFT"):
    L = [f"# {A.number} {A.name}, rev {A.rev}: check report ({status})", "",
         f"Made {A.date} by code-cad {__version__} in {dt:.1f} s.", "",
         f"**{counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail.** WARN = an unverified rule or a "
         "non-blocking finding.", "", "## Files", ""] + [f"- `{f.name}`" for f in files]
    L += ["", "## Parts list", "", "| item | code | name | material | t | qty | mass each |", "|---|---|---|---|---|---|---|"]
    for it in items:
        p = it["plates"][0]
        L.append(f"| {it['k']} | {it['code']} | {p.name} | {p.material} | {p.t:g} | {it['qty']} | {kg(it['g'])} |")
    L += ["", "## Tab-and-slot fit (worst case)", "",
          "| joint | tab t | T+ / T- (standard) | cut tol. slot plate | slot W | worst-case clearance | worst gap one side "
          "| tabs (w) | slots (L) | corner holes | root reliefs |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for J in joints:
        f = J.fit
        if not f:
            continue
        L.append(f"| {J.name} | {f['tA']:g} | +{f['Tp']:g} / -{f['Tm'] if f['Tm'] is not None else '?'} ({f['std']}) "
                 f"| ±{f['dB_W']:g} | {f['W']:g} | {'open' if f['margin_w'] is None else format(f['margin_w'], '.2f')} | "
                 f"{'?' if f['gap'] is None else format(f['gap'], '.2f')} (limit {f['h_lim']:.2f}) | "
                 f"{', '.join(format(t['w'], '.4g') for t in J.tabs)} | {', '.join(format(t['L'], 'g') for t in J.tabs)} "
                 f"| {sum(t['ears'] for t in J.tabs)} | {2 * sum(1 for t in J.tabs if t['relief'])} |")
    L += ["", "## Checks", "", "| # | check | result | numbers |", "|---|---|---|---|"]
    L += [f"| {c[0]} | {c[1]} | {c[2]} | {c[3].replace('|', '/')} |" for c in checks]
    L += ["", "## Notes on the drawing", ""] + [f"- {t}" for t in notes]
    L += ["", "## Assumptions", ""] + ([f"- {a}" for a in A.assumptions] or ["- none stated"])
    if A.bought:
        L += ["", "## Bought-in parts", "", "| part | state | source | dimensions used |", "|---|---|---|---|"]
        L += [f"| {b.name} | {b.state} | {b.url or '-'} | {b.used or '-'} |" for b in A.bought]
    L += ["", "## Parameters", "", ", ".join(f"{k} = {solve.fmt(v) if isinstance(v, float) else v}"
                                             for k, v in P.items()), ""]
    return "\n".join(L)
