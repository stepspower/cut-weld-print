"""Weldments of laser-cut plates joined by tabs and slots.

A Plate is a flat profile (build123d face in its own XY plane) of thickness t, placed by a Plane: local z from 0 to
t runs along the plane's normal. A Joint says that one plate's edge (the tab plate) sits against another plate's
face (the slot plate). From the placed plates the joint finds where they touch, puts tabs on that edge and cuts
matching slots in the other plate, sized by the worst-case fit (knowledge: fit.toml, thickness.toml and the
fabricator profile):

    slot width  W = t_tab + T+ (tab plate thickness tolerance) + d_cut(slot plate, at W) + clearance
    slot length L = w + d_cut(tab plate, at w) + d_cut(slot plate, at L) + clearance       (the locator tab)
                    + 2 x (d_cut(tab, s) + d_cut(slot, s)) for a tab at distance s from the locator

both rounded up to 0.1 mm. Then:
- slot corners are rounded by the laser (R = corner_radius of the slot plate); if the guaranteed clearances with the
  tab centred do not clear that fillet, the slot gets corner holes (mouse ears, corner_hole size);
- the tab root's inside corners are rounded too (R of the tab plate); unless the slot's end clearance exceeds it, the
  root gets a relief (corner_hole size of the tab plate) so the slot plate seats on the edge;
- tab tip corners get 45° chamfers (lead-in);
- a slot closer to the slot plate's edge than the edge dam becomes an open notch.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import shapely
from build123d import Circle, Edge, Location, Plane, Polygon as BPolygon, Pos, Vector, Wire, extrude
from shapely.geometry import Polygon

from . import font, laser

EPS = 1e-6


def plane(origin, x_dir, y_dir=None, normal=None) -> Plane:
    """Where a plate sits. x_dir and y_dir are the world directions of the sketch's x and y; the thickness runs from
    the plane along normal = x_dir x y_dir (right-handed). Give any two of y_dir and normal with x_dir; give all
    three to have them checked. Example, a wall plate with the sketch's y up and its thickness towards -y:
    plane((0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 0, 1), normal=(0, -1, 0))."""
    x = Vector(*x_dir).normalized()
    if y_dir is None and normal is None:
        raise ValueError("plane() needs y_dir or normal (or both) besides x_dir")
    if y_dir is not None:
        y = Vector(*y_dir).normalized()
        if abs(x.dot(y)) > 1e-6:
            raise ValueError(f"plane(): x_dir {tuple(x_dir)} and y_dir {tuple(y_dir)} are not square to each other")
        n = x.cross(y)
        if normal is not None and n.dot(Vector(*normal).normalized()) < 1 - 1e-6:
            nn = Vector(*normal)
            raise ValueError(
                f"plane(): with x_dir {tuple(x_dir)} and y_dir {tuple(y_dir)} the thickness runs along "
                f"{_r(n)} (x_dir x y_dir), not {tuple(normal)}: reverse x_dir to {_r(-x)} (the sketch is then "
                f"seen from the other face; mirror its x if it is not symmetric).")
    else:
        n = Vector(*normal).normalized()
        if abs(x.dot(n)) > 1e-6:
            raise ValueError(f"plane(): x_dir {tuple(x_dir)} lies along the normal {tuple(normal)}")
    return Plane(origin=tuple(origin), x_dir=_t(x), z_dir=_t(n))


def _r(v):
    return tuple(round(c, 6) + 0.0 for c in (v.X, v.Y, v.Z))  # + 0.0: no -0.0


def _ccw(pts):
    """A build123d face from a polygon, wound counter-clockwise so its normal is +z like the plate's (a clockwise
    one would not fuse with the plate)."""
    ring = shapely.geometry.polygon.orient(Polygon(pts), 1.0).exterior.coords[:-1]
    return BPolygon(*ring, align=None)


def ceil1(v):
    """Round up to 0.1 mm."""
    return math.ceil(round(v * 10, 6)) / 10


def face_poly(face) -> Polygon:
    rings = [laser._ring_points(laser.edges_to_segments(face.outer_wire().edges()))]
    holes = [laser._ring_points(laser.edges_to_segments(w.edges())) for w in face.inner_wires()]
    return Polygon(rings[0], holes)


def _t(v):
    return (v.X, v.Y, v.Z)


def _v(p):
    return Vector(p[0], p[1], p[2] if len(p) > 2 else 0.0)


@dataclass
class Plate:
    name: str
    profile: object                 # build123d Sketch/Face in the plate's own XY plane
    t: float
    plane: Plane
    material: str = "S235"
    stock: str | None = None        # thickness tolerance standard (thickness.toml key); None = the material's
    engrave: bool = True            # engrave the item code
    # filled by build
    item: str = ""
    face: object = None
    marks: list = field(default_factory=list)     # engraving polylines, local
    problems: list = field(default_factory=list)

    def base_face(self):
        f = laser.as_flat(self.profile).face
        return f

    def solid(self, face=None):
        return Location(self.plane) * extrude(face or self.face or self.base_face(), self.t, dir=(0, 0, 1))

    def to_local(self, p):
        q = self.plane.to_local_coords(_v(p))
        return (q.X, q.Y, q.Z)

    def to_world(self, p):
        q = self.plane.from_local_coords(_v(p))
        return (q.X, q.Y, q.Z)

    def dir_local(self, d):
        q = self.plane.to_local_coords(self.plane.origin + _v(d))
        return (q.X, q.Y, q.Z)

    def dir_world(self, d):
        o = self.plane.origin
        q = self.plane.from_local_coords(_v(d)) - o
        return (q.X, q.Y, q.Z)


@dataclass
class Joint:
    tab: Plate
    slot: Plate
    n: int | None = None            # number of tabs (None: from the length)
    width: float | None = None      # tab width (None: from the length)
    at: list | None = None          # tab start offsets along the contact (overrides n/width layout)
    # filled by build
    contact: tuple | None = None    # (p0 local 2D, e unit, nrm unit outward, c0, c1) on the tab plate
    d_world: tuple | None = None    # tab direction (from the tab plate into the slot plate)
    tabs: list = field(default_factory=list)      # dicts per tab: a0, w, L, W, open, ears, ...
    fit: dict = field(default_factory=dict)
    open_dirs: list = field(default_factory=list)  # world directions in which an open notch lets the tab slide out
    problems: list = field(default_factory=list)
    extra_w: float = 0.0            # slot widening a joint loop needs (set by build)

    @property
    def name(self):
        return f"{self.tab.name} → {self.slot.name}"


# ------------------------------------------------------------------ data

def thickness_tol(tables, materials, plate):
    std = plate.stock or materials.get(plate.material, {}).get("thickness_tolerance")
    if not std or std not in tables:
        return None, None, None, f"no thickness tolerance standard for {plate.material}"
    tab = tables[std]
    for r in tab["rows"]:
        if r["t_min"] < plate.t <= r["t_max"]:
            return r["plus"], r.get("minus"), std, tab["source"]
    return None, None, std, f"{std} has no row for t{plate.t:g}"


# ------------------------------------------------------------------ contact

def find_contact(A: Plate, B: Plate):
    """Where an edge face of A lies on a big face of B. Returns (p0, e, nrm, c0, c1, d_world) in A's local 2D
    coordinates (p0 on the edge line, e along it, nrm outward, contact from c0 to c1 along e) or None."""
    sA = A.solid(A.base_face())
    nA = Vector(*A.dir_world((0, 0, 1))).normalized()
    zB = Vector(*B.dir_world((0, 0, 1))).normalized()
    oB = B.plane.origin
    bpoly = face_poly(B.base_face())
    cands = []
    for f in sA.faces():
        if f.geom_type.name != "PLANE":
            continue
        m = f.normal_at()
        if abs(m.dot(zB)) < 1 - 1e-6:
            continue
        if abs(m.dot(nA)) > 1 - 1e-6:                # A's own big faces: A lies flat on B, no edge contact
            continue
        side_t = m.dot(zB) < 0                     # A's face looks at B's top face (local z = t)
        q = oB + zB * (B.t if side_t else 0.0)
        if abs((f.center() - q).dot(zB)) > 1e-5:
            continue
        pts = [B.to_local((v.X, v.Y, v.Z)) for v in f.vertices()]
        fpoly = shapely.convex_hull(shapely.MultiPoint([(x, y) for x, y, _z in pts]))
        ov = fpoly.intersection(bpoly)
        if ov.is_empty or ov.area < EPS:
            continue
        pieces = [g for g in getattr(ov, "geoms", [ov]) if g.geom_type == "Polygon" and g.area >= EPS]
        if not pieces:
            continue
        ov = max(pieces, key=lambda g: g.area)
        # the contact in A's local frame
        loc = [A.to_local(B.to_world((x, y, B.t if side_t else 0.0))) for x, y in ov.exterior.coords]
        fl = [A.to_local((v.X, v.Y, v.Z)) for v in f.vertices()]
        xs = [(x, y) for x, y, _z in fl]
        p0 = min(xs)
        p1 = max(xs, key=lambda p: math.dist(p, p0))
        L = math.dist(p0, p1)
        e = ((p1[0] - p0[0]) / L, (p1[1] - p0[1]) / L)
        nw = A.dir_local(_t(m))
        nrm = (nw[0], nw[1])
        # run the contact the same way in the world for every plate (a mirrored copy then gets mirrored tabs, so
        # both are one flat part): along the world direction with a positive dot on (1, 1e-3, 1e-6)
        ew = Vector(*A.dir_world((e[0], e[1], 0)))
        if ew.dot(Vector(1, 1e-3, 1e-6)) < 0:
            p0, e = p1, (-e[0], -e[1])
        s = [((x - p0[0]) * e[0] + (y - p0[1]) * e[1]) for x, y, _z in loc]
        c0, c1 = max(0.0, min(s)), min(L, max(s))
        cands.append((p0, e, nrm, c0, c1, tuple(_t(m)), len(pieces), ov.area))
    if not cands:
        return None
    best = max(cands, key=lambda c: c[-1])
    return best[:6] + (dict(pieces=best[6], others=len(cands) - 1),)


# ------------------------------------------------------------------ build

def _layout(J: Joint, fitc, c0, c1):
    tA = J.tab.t
    margin = fitc["tab_margin"]["value"] * tA
    U = (c1 - c0) - 2 * margin
    if J.at:
        w = J.width or fitc["tab_width"]["min"]
        return [(c0 + a, w) for a in J.at]
    if U <= 0:
        return []
    wmin, wmax = fitc["tab_width"]["min"], fitc["tab_width"]["max"]
    n = J.n or (1 if U < 2 * wmin + 20 else max(2, math.ceil(U / fitc["tab_spacing"]["value"]) + 1))
    w = J.width or max(min(wmax, U / (2 * n)), min(wmin, U / n * 0.6))
    w = min(w, U / n)
    asym = min(0.25 * w, (U - n * w) / max(n, 1)) if U > n * w else 0.0
    if n == 1:
        return [(c0 + margin + (U - w) / 2 - asym / 2, w)]
    span = U - asym - w
    return [(c0 + margin + span * i / (n - 1), w) for i in range(n)]


def _ok_rows(profile, t):
    """Which profile rules have a row for thickness t (for honest messages)."""
    miss = []
    for key in ("corner_radius", "corner_hole", "min_slot", "min_dam"):
        v, _m = laser.rule(profile, key, t)
        if v is None:
            miss.append(key)
    return miss


def _ctol(profile, t, size, missing):
    v = laser.cut_tolerance(profile, t, size)
    if v is None:
        missing.add(f"t{t:g} at size {size:.4g}")
        return 0.0
    return v


def _width_across(face, centre, direction, reach):
    """Length of the hole or notch in `face` (a build123d face in local 2D) along `direction` through `centre`:
    the open stretch of a line through the centre. None if the centre is material."""
    poly = face_poly(face)
    c = shapely.Point(centre)
    if poly.contains(c):
        return None
    dx, dy = direction
    ln = shapely.LineString([(centre[0] - dx * reach, centre[1] - dy * reach),
                             (centre[0] + dx * reach, centre[1] + dy * reach)])
    gap = ln.difference(poly)
    for g in getattr(gap, "geoms", [gap]):
        if g.distance(c) < 1e-6:
            return g.length
    return None


def build(plates, joints, profile, materials, tables, fitc, weld_a=4.0, weld_level="C"):
    """Add tabs, slots, reliefs and notches. Returns a list of (severity, check, text) for the report.
    Runs again when a joint loop needs wider slots (see _loops)."""
    for J in joints:
        J.extra_w = 0.0
    for _round in range(4):
        out = _build_once(plates, joints, profile, materials, tables, fitc, weld_a, weld_level)
        lp, widen = _loops(plates, joints, profile)
        if not widen:
            break
        for J, x in widen:
            J.extra_w += x
    return out + lp


def _build_once(plates, joints, profile, materials, tables, fitc, weld_a, weld_level):
    out = []
    adds = {id(p): [] for p in plates}
    cuts = {id(p): [] for p in plates}
    level = str(weld_level).upper()
    if level not in fitc["weld_gap"]:
        raise ValueError(f"weld_level {weld_level!r}: use one of {', '.join(k for k in fitc['weld_gap'] if len(k) == 1)}")
    ct_meta = profile.get("rules", {}).get("cut_tolerance", {})
    for J in joints:
        J.tabs, J.fit, J.open_dirs, J.problems = [], {}, [], []
        A, B = J.tab, J.slot
        con = find_contact(A, B)
        if con is None:
            J.problems.append(f"{J.name}: the plates do not touch (an edge face of {A.name} must lie on a face of "
                              f"{B.name})")
            out.append(("FAIL", "joint", J.problems[-1]))
            continue
        p0, e, nrm, c0, c1, d_world, info = con
        J.contact, J.d_world = (p0, e, nrm, c0, c1), d_world
        if info["pieces"] > 1:
            out.append(("WARN", "joint", f"{J.name}: the contact is split into {info['pieces']} pieces (a cut-out "
                                         "under the edge); tabs only on the longest piece"))
        if info["others"]:
            out.append(("WARN", "joint", f"{J.name}: {A.name} also touches {B.name} at {info['others']} other "
                                         "edge(s); only the longest contact gets tabs"))
        tA, tB = A.t, B.t
        missing = set()
        Tp, Tm, std, tsrc = thickness_tol(tables, materials, A)
        t_ver = bool(std and tables.get(std, {}).get("verified")) and Tp is not None
        std_assumed = std is not None and not A.stock
        if Tp is None:
            out.append(("WARN", "fit", f"{J.name}: {tsrc}; thickness tolerance taken as 0"))
            Tp = 0.0
        TpB, TmB, _stdB, _s = thickness_tol(tables, materials, B)
        c = fitc["clearance"]["value"]
        extra = getattr(J, "extra_w", 0.0)
        dB_W = _ctol(profile, tB, tA + 1, missing)
        W = ceil1(tA + Tp + dB_W + c)
        dB_W = _ctol(profile, tB, W, missing)
        while W - dB_W - (tA + Tp) < c - 1e-9:           # the column of the final W may be wider
            W = round(W + 0.1, 1)
            dB_W = _ctol(profile, tB, W, missing)
        W = round(W + extra, 1)
        tabs = _layout(J, fitc, c0, c1)
        if not tabs:
            J.problems.append(f"{J.name}: the contact is {c1 - c0:.1f} long, too short for a tab with the margins")
            out.append(("FAIL", "joint", J.problems[-1]))
            continue
        bad = _check_layout(J, tabs, c0, c1)
        for sev, txt in bad:
            out.append((sev, "joint", f"{J.name}: {txt}"))
        if any(sev == "FAIL" for sev, _t in bad):
            J.problems.append(f"{J.name}: tab layout rejected, no tabs or slots made")
            continue
        R_B, _m = laser.rule(profile, "corner_radius", tB)
        R_A, _m = laser.rule(profile, "corner_radius", tA)
        D_B, _m = laser.rule(profile, "corner_hole", tB)
        D_A, _m = laser.rule(profile, "corner_hole", tA)
        for t_, R_, D_ in ((tB, R_B, D_B), (tA, R_A, D_A)):
            if R_ is None or D_ is None:
                out.append(("WARN", "corners", f"{J.name}: the profile has no corner radius or corner hole for "
                                               f"t{t_:g}: corners taken as sharp, not checked"))
                break
        D_B, D_A = D_B or 2.0, D_A or 2.0
        slot_min, m_slot = laser.rule(profile, "min_slot", tB)
        dam_min, _m = laser.rule(profile, "min_dam", tB)
        if dam_min is None:
            out.append(("WARN", "edge", f"{J.name}: the profile has no minimum dam for t{tB:g}: open notches not "
                                        "decided by the shop's rule"))
        open_below = dam_min or 0.0                       # thinner than the shop's minimum dam: open notch
        edge_dam = max(open_below, fitc["edge_dam"]["value"] * tB)   # thinner than the house dam: warn
        tip = fitc["tip_chamfer"]["value"]
        loc0 = tabs[0][0] + tabs[0][1] / 2
        bpoly = face_poly(B.base_face())
        for i, (a0, w) in enumerate(tabs):
            dA_w = _ctol(profile, tA, w, missing)
            s = abs(a0 + w / 2 - loc0)
            pe = 0.0 if i == 0 else _ctol(profile, tA, s, missing) + _ctol(profile, tB, s, missing)
            L = w + dA_w + c + 2 * pe
            for _k in range(4):                           # the slot's own tolerance depends on its size
                L = ceil1(w + dA_w + c + 2 * pe + _ctol(profile, tB, L, missing))
            dB_L = _ctol(profile, tB, L, missing)
            while L - dB_L - (w + dA_w) - 2 * pe < c - 1e-9:
                L = round(L + 0.1, 1)
                dB_L = _ctol(profile, tB, L, missing)
            g_w = (W - dB_W - (tA + Tp)) / 2          # guaranteed clearance per side, tab centred
            g_l = (L - dB_L - (w + dA_w)) / 2 - pe    # ... after the position error of this tab
            clear_corner = (R_B or 0) <= 0 or g_w >= R_B or g_l >= R_B or \
                (R_B - g_w) ** 2 + (R_B - g_l) ** 2 <= R_B ** 2
            root_relief = (R_A or 0) > 0 and g_l < R_A
            # tab on A (local 2D)
            ax, ay = p0[0] + e[0] * a0, p0[1] + e[1] * a0
            bx, by = ax + e[0] * w, ay + e[1] * w

            def P(x, y, k):
                return (x + nrm[0] * k, y + nrm[1] * k)
            ch = min(tip, 0.1 * w, 0.25 * tB)
            tab_pts = [(ax, ay), P(ax, ay, tB - ch), P(ax + e[0] * ch, ay + e[1] * ch, tB),
                       P(bx - e[0] * ch, by - e[1] * ch, tB), P(bx, by, tB - ch), (bx, by)]
            adds[id(A)].append(_ccw(tab_pts))
            if root_relief:
                for (x, y) in ((ax, ay), (bx, by)):
                    cuts[id(A)].append(Pos(x, y) * Circle(D_A / 2))
            # slot on B: the tab's cross-section on B's face, grown by the clearances
            nA = Vector(*A.dir_world((0, 0, 1)))
            ew = Vector(*A.dir_world((e[0], e[1], 0)))
            base = Vector(*A.to_world((ax, ay, 0)))
            gl, gw = (L - w) / 2, (W - tA) / 2
            corners_w = [base - ew * gl - nA * gw, base + ew * (w + gl) - nA * gw,
                         base + ew * (w + gl) + nA * (tA + gw), base - ew * gl + nA * (tA + gw)]
            q = [B.to_local(_t(v))[:2] for v in corners_w]
            slot = Polygon(q)
            # sides: 0 = along e at -nA, 1 = across at +e end, 2 = along e at +nA, 3 = across at -e end
            open_sides, thin = [], []
            cxy = slot.centroid
            for k in range(4):
                a_, b_ = q[k], q[(k + 1) % 4]
                mid = ((a_[0] + b_[0]) / 2, (a_[1] + b_[1]) / 2)
                ox, oy = mid[0] - cxy.x, mid[1] - cxy.y
                on = math.hypot(ox, oy)
                ox, oy = ox / on, oy / on
                if not bpoly.contains(shapely.Point(mid)):
                    dist = -1.0                                     # this side is already outside the plate
                else:                                               # straight out of this side, from 3 points
                    dist = 1e9
                    for pt in (a_, mid, b_):
                        ray = shapely.LineString([pt, (pt[0] + ox * 1e5, pt[1] + oy * 1e5)])
                        hit = ray.intersection(bpoly.exterior)
                        if not hit.is_empty:
                            dist = min(dist, shapely.Point(pt).distance(hit))
                if dist < open_below:
                    open_sides.append(k)
                elif dist < edge_dam:
                    thin.append(dist)
            if open_sides:
                ext = 2 * open_below + tB + 1
                qq = [list(p) for p in q]
                for k in open_sides:
                    i0, i1 = k, (k + 1) % 4
                    j0, j1 = (k + 3) % 4, (k + 2) % 4               # the opposite corners
                    for a, b in ((i0, j0), (i1, j1)):
                        dx, dy = qq[a][0] - qq[b][0], qq[a][1] - qq[b][1]
                        n_ = math.hypot(dx, dy)
                        qq[a] = [qq[a][0] + dx / n_ * ext, qq[a][1] + dy / n_ * ext]
                q_cut = [tuple(p) for p in qq]
                for k in open_sides:                                # world direction out of the notch
                    mid_in = ((q[k][0] + q[(k + 1) % 4][0]) / 2, (q[k][1] + q[(k + 1) % 4][1]) / 2)
                    opp = ((q[(k + 2) % 4][0] + q[(k + 3) % 4][0]) / 2, (q[(k + 2) % 4][1] + q[(k + 3) % 4][1]) / 2)
                    dv = (mid_in[0] - opp[0], mid_in[1] - opp[1], 0)
                    J.open_dirs.append(_t(Vector(*B.dir_world(dv)).normalized()))
            else:
                q_cut = q
            cuts[id(B)].append(_ccw(q_cut))
            ears = []
            if not clear_corner:
                closed = [k for k in range(4) if k not in open_sides and (k + 3) % 4 not in open_sides]
                for k in closed:                                    # corner k joins sides k-1 and k
                    ears.append(q[k])
                    cuts[id(B)].append(Pos(*q[k]) * Circle(D_B / 2))
            wdir = B.dir_local(_t(nA))[:2]
            ldir = B.dir_local(_t(ew))[:2]
            J.tabs.append(dict(a0=a0, w=w, L=L, W=W, g_w=g_w, g_l=g_l, pe=pe, dA_w=dA_w, dB_L=dB_L,
                               open=bool(open_sides), open_sides=open_sides, ears=len(ears),
                               slot_c=(slot.centroid.x, slot.centroid.y), slot_poly=q, wdir=wdir, ldir=ldir,
                               thin=min(thin) if thin else None,
                               relief=root_relief, chamfer=ch, locator=(i == 0)))
        # the fit numbers of the joint (the same W for every tab)
        gap_lim = fitc["weld_gap"][level]
        h_lim = min(gap_lim["cap"], gap_lim["k"] * weld_a + gap_lim["b"])
        gap = W + dB_W - (tA - Tm) if Tm is not None else None
        unver = []
        if missing:
            unver.append(f"the profile has no cut tolerance for {', '.join(sorted(missing))} (taken as 0)")
        elif not ct_meta.get("verified"):
            unver.append("the profile's cut tolerance is unverified")
        if not t_ver:
            unver.append(f"thickness tolerance {std or '?'} is unverified or missing")
        if std_assumed:
            alt = ""
            if std.startswith("EN 10051") and "EN 10029 A" in tables:
                for r in tables["EN 10029 A"]["rows"]:
                    if r["t_min"] < tA <= r["t_max"]:
                        alt = (f"; if the stock is quarto plate (EN 10029 A, +{r['plus']:g}) the slot must be "
                               f"{ceil1(tA + r['plus'] + dB_W + c):g}: set Plate(stock=...) when the supplier "
                               "says which")
            unver.append(f"the stock's thickness standard {std} is assumed from materials.toml{alt}")
        J.fit = dict(tA=tA, tB=tB, Tp=Tp, Tm=Tm, std=std, tsrc=tsrc, dB_W=dB_W, c=c, W=W, R_B=R_B, R_A=R_A,
                     D_B=D_B, D_A=D_A, margin_w=W - dB_W - (tA + Tp), gap=gap, h_lim=h_lim, slot_min=slot_min,
                     m_slot=m_slot, edge_dam=edge_dam, extra_w=extra, unverified=unver, missing=sorted(missing),
                     TpB=TpB, TmB=TmB)
        if missing:
            out.append(("FAIL", "fit", f"{J.name}: the profile ({profile.get('name', '?')}) has no cut tolerance "
                                       f"for {', '.join(sorted(missing))}: the fit cannot be proven; add the row "
                                       "from the shop's table"))
        f = J.fit
        if slot_min is not None and W < slot_min - 1e-9:
            out.append((laser._sev(m_slot, False), "fit", f"{J.name}: slot {W:g} is narrower than the minimum slot "
                        f"{slot_min:g} for t{tB:g} ({laser.src(m_slot)}): make the tab plate at least "
                        f"{slot_min - Tp - dB_W - c:.1f} thick or the slot plate thinner"))
        if min(tA, tB) <= 3:
            out.append(("WARN", "weld gap", f"{J.name}: ISO 5817 3.2 is used here for t > 3 only; t{min(tA, tB):g}: "
                                            "weld gap not checked"))
        elif gap is None:
            out.append(("WARN", "weld gap", f"{J.name}: the minus tolerance of {std} is not known; weld gap not "
                                            "checked"))
        else:
            ok = gap <= h_lim + 1e-9
            out.append(("PASS" if ok else "WARN", "weld gap",
                        f"{J.name}: worst case {gap:.2f} on one side (slot at +{dB_W:g}, plate at -{Tm:g}) against "
                        f"ISO 5817 level {level} {h_lim:.2f} for a{weld_a:g}" +
                        ("" if ok else "; ISO 5817 allows a larger throat to compensate; nominal gap "
                                       f"{W - tA:.2f} in total")))
        n_ears = sum(t["ears"] for t in J.tabs)
        n_rel = sum(1 for t in J.tabs if t["relief"])
        gw0 = min(t["g_w"] for t in J.tabs)
        gl0 = min(t["g_l"] for t in J.tabs)
        out.append(("PASS", "corners", f"{J.name}: slot corners R{R_B or 0:g} (t{tB:g}); guaranteed clearance "
                    f"{gw0:.2f} x {gl0:.2f} per side (worst tab, after its position error) "
                    + (f"clears it" if not n_ears else f"does not clear it: {n_ears} corner holes Ø{D_B:g}")
                    + f"; tab roots R{R_A or 0:g}: " + (f"{n_rel} root reliefs Ø{D_A:g}" if n_rel else "no relief needed")
                    + f"; tip chamfers {J.tabs[0]['chamfer']:g}x45°"))
        if any(t["open"] for t in J.tabs):
            out.append(("PASS", "edge", f"{J.name}: {sum(1 for t in J.tabs if t['open'])} slot(s) closer than "
                        f"{open_below:g} (the shop's minimum dam) to the edge of {B.name} cut as open notches"))
        thins = [t["thin"] for t in J.tabs if t["thin"] is not None]
        if thins:
            out.append(("WARN", "edge", f"{J.name}: slot dam {min(thins):.2f} to the edge of {B.name}, under the "
                                        f"house edge dam {edge_dam:g} ({fitc['edge_dam']['source']}); above the "
                                        f"shop's minimum {open_below:g}"))
        tip_tol = f"tab tips flush with the far face of {B.name}: " + \
                  (f"{TpB:g} below to {TmB:g} proud with {B.name}'s thickness tolerance"
                   if TpB is not None and TmB is not None else f"{B.name}'s thickness tolerance unknown")
        ws = ", ".join(f"{t['w']:.4g}" for t in J.tabs)
        ls = ", ".join(f"{t['L']:g}" for t in J.tabs)
        out.append(("PASS", "tabs", f"{J.name}: {len(J.tabs)} tab(s) {ws} wide, slots {ls} long (locator first); "
                                    + tip_tol))
    # apply
    for p in plates:
        f = p.base_face()
        for a in adds[id(p)]:
            f = f + a
        for cshape in cuts[id(p)]:
            f = f - cshape
        faces = f.faces()
        if len(faces) != 1:
            out.append(("FAIL", "plate", f"{p.name}: tabs and slots split the plate into {len(faces)} pieces"))
            f = max(faces, key=lambda x: x.area)
        else:
            f = faces[0]
        p.face = f
    # the fit, measured on the geometry that is written to the DXFs
    for J in joints:
        if not J.fit:
            continue
        f = J.fit
        A, B = J.tab, J.slot
        worst_w, worst_l, notes = 1e9, 1e9, []
        p0, e, nrm, c0, c1 = J.contact
        for t in J.tabs:
            open_w = any(k in t["open_sides"] for k in (0, 2))          # open across: no fit across to prove
            open_l = any(k in t["open_sides"] for k in (1, 3))
            Wm = 1e9 if open_w else _width_across(B.face, t["slot_c"], t["wdir"], 3 * t["W"] + 10)
            if Wm is None:
                notes.append(f"no slot found at tab {t['a0']:.1f}")
                continue
            # the tab's width, measured half-way out on the tab plate
            mx = p0[0] + e[0] * (t["a0"] + t["w"] / 2) + nrm[0] * B.t / 2
            my = p0[1] + e[1] * (t["a0"] + t["w"] / 2) + nrm[1] * B.t / 2
            pa = face_poly(A.face)
            ln = shapely.LineString([(mx - e[0] * 2 * t["w"], my - e[1] * 2 * t["w"]),
                                     (mx + e[0] * 2 * t["w"], my + e[1] * 2 * t["w"])]).intersection(pa)
            wm = max((g.length for g in getattr(ln, "geoms", [ln]) if g.distance(shapely.Point(mx, my)) < 1e-6),
                     default=None)
            if not open_w:
                worst_w = min(worst_w, Wm - f["dB_W"] - (f["tA"] + f["Tp"]))
            if not open_l and wm is not None:
                Lm = _width_across(B.face, t["slot_c"], t["ldir"], 3 * t["L"] + 10)
                if Lm is not None:
                    worst_l = min(worst_l, Lm - t["dB_L"] - (wm + t["dA_w"]) - 2 * t["pe"])
        f["margin_w"] = worst_w if worst_w < 1e8 else None
        f["margin_l"] = worst_l if worst_l < 1e8 else None
        ok = (f["margin_w"] is None or worst_w >= f["c"] - 1e-6) and (f["margin_l"] is None or f["margin_l"] >= f["c"] - 1e-6) and not notes
        sev = "FAIL" if not ok else ("WARN" if f["unverified"] else "PASS")
        txt = (f"{J.name}: slot {f['W']:g} wide for a t{f['tA']:g} tab = {f['tA']:g} + {f['Tp']:g} ({f['std']} plus) "
               f"+ {f['dB_W']:g} (cut tolerance of the t{f['tB']:g} plate) + {f['c']:g} clearance, rounded up"
               + (f", + {f['extra_w']:g} for the joint loop" if f["extra_w"] else "")
               + "; measured on the cut geometry, the worst case leaves "
               + (f"{worst_w:.2f} across" if f["margin_w"] is not None else "open notches across")
               + (f" and {f['margin_l']:.2f} along (after the position error of each tab)" if f["margin_l"] is not None
                  else "")
               + (f" (at least {f['c']:g} needed)" if not ok else "")
               + ("; " + "; ".join(notes) if notes else "")
               + ("; " + "; ".join(f["unverified"]) if f["unverified"] else ""))
        out.insert(0, (sev, "fit", txt))
    return out


def _check_layout(J, tabs, c0, c1):
    """Tabs given with at=/width= must lie on the contact and not overlap."""
    bad = []
    if J.width and J.n and not J.at and any(abs(w - J.width) > 1e-6 for _a, w in tabs):
        bad.append(("WARN", f"width={J.width:g} does not fit {J.n} tabs on the contact: tabs {tabs[0][1]:.4g} wide"))
    for a0, w in tabs:
        if a0 < c0 - 1e-6 or a0 + w > c1 + 1e-6:
            bad.append(("FAIL", f"a tab at {a0 - c0:.1f}..{a0 - c0 + w:.1f} runs off the contact (0..{c1 - c0:.1f})"))
    s = sorted(tabs)
    for (a0, w), (b0, _w2) in zip(s, s[1:]):
        if b0 < a0 + w + 1e-6:
            bad.append(("FAIL", f"tabs at {a0 - c0:.1f} and {b0 - c0:.1f} overlap or touch (width {w:g})"))
    return bad


def _loops(plates, joints, profile):
    """A plate tabbed into two plates that are joined to each other: its two sets of slots must line up across the
    tab plate (both locate it along its own normal). Worst-case offset between them = position error of the slots
    in each slot plate (cut tolerance over the distance to the feature locating the other plate). It must fit in
    the play: both slots' clearance across, plus the play of the joint between the two slot plates along that
    direction. Returns (checks, [(joint, extra slot width)])."""
    out, widen = [], []
    for A in plates:
        Js = [J for J in joints if J.tab is A and J.tabs and J.fit]
        for i in range(len(Js)):
            for j in range(i + 1, len(Js)):
                J1, J2 = Js[i], Js[j]
                B1, B2 = J1.slot, J2.slot
                Ks = [K for K in joints if K.tabs and K.fit and ((K.tab is B1 and K.slot is B2) or (K.tab is B2 and K.slot is B1))]
                if not Ks:
                    continue
                K = Ks[0]
                u = Vector(*A.dir_world((0, 0, 1))).normalized()
                n1 = Vector(*B1.dir_world((0, 0, 1)))
                n2 = Vector(*B2.dir_world((0, 0, 1)))
                name = f"{A.name} in {B1.name} and {B2.name}"
                if abs(u.dot(n1)) > 1e-6 or abs(u.dot(n2)) > 1e-6:
                    out.append(("WARN", "joint loop", f"{name}: not square to each other; the line-up of its slots "
                                                      "is not checked"))
                    continue

                def k_feature(Bi):
                    t = K.tabs[0]
                    if Bi is K.slot:
                        return Vector(*Bi.to_world((t["slot_c"][0], t["slot_c"][1], 0)))
                    p0, e, _n, _c0, _c1 = K.contact
                    a = t["a0"] + t["w"] / 2
                    return Vector(*Bi.to_world((p0[0] + e[0] * a, p0[1] + e[1] * a, 0)))

                def spread(Jx, Bi):
                    k = k_feature(Bi)
                    return max(abs((Vector(*Bi.to_world((t["slot_c"][0], t["slot_c"][1], 0))) - k).dot(u))
                               for t in Jx.tabs)
                s1, s2 = spread(J1, B1), spread(J2, B2)
                d1 = laser.cut_tolerance(profile, B1.t, s1)
                d2 = laser.cut_tolerance(profile, B2.t, s2)
                if d1 is None or d2 is None:
                    miss = [f"t{Bx.t:g} at size {sx:.0f} ({Bx.name})" for Bx, sx, dx in ((B1, s1, d1), (B2, s2, d2))
                            if dx is None]
                    out.append(("FAIL", "joint loop", f"{name}: the profile gives no cut tolerance for "
                                                      f"{', '.join(miss)}: the loop's fit cannot be proved"))
                    continue
                nK = Vector(*K.tab.dir_world((0, 0, 1)))
                p0, e, _n, _c0, _c1 = K.contact
                eK = Vector(*K.tab.dir_world((e[0], e[1], 0)))
                if abs(abs(nK.dot(u)) - 1) < 1e-6:
                    play, how = min(t["g_w"] for t in K.tabs), "across its slots"
                elif abs(abs(eK.dot(u)) - 1) < 1e-6:
                    play, how = K.tabs[0]["g_l"], "along its locator slot"
                else:
                    play, how = 0.0, "none"
                g1 = min(t["g_w"] for t in J1.tabs)
                g2 = min(t["g_w"] for t in J2.tabs)
                mis, avail = d1 + d2, g1 + g2 + play
                txt = (f"{name}: worst-case offset between its slots {mis:.2f} (±{d1:g} at {s1:.0f} in {B1.name}, "
                       f"±{d2:g} at {s2:.0f} in {B2.name}); play {avail:.2f} = {g1:.2f} + {g2:.2f} across the slots "
                       f"+ {play:.2f} in {K.name} ({how})")
                if mis > avail + 1e-6:
                    x = ceil1(2 * (mis - avail))
                    widen.append((J2, x))
                    out.append(("PASS", "joint loop", txt + f": slots of {J2.name} widened by {x:g}"))
                else:
                    out.append(("PASS", "joint loop", txt + (f" (slots of {J2.name} widened by "
                                                            f"{J2.fit['extra_w']:g} for this)"
                                                            if J2.fit.get("extra_w") else "")))
    return out, widen


# ------------------------------------------------------------------ checks

def interference(plates):
    """Common volume of every pair of plates (tabs in slots must leave none)."""
    out = []
    sol = [(p, p.solid()) for p in plates]
    worst = 0.0
    for i in range(len(sol)):
        for j in range(i + 1, len(sol)):
            a, b = sol[i][1], sol[j][1]
            v = sum(s.volume for s in (a & b).solids())
            worst = max(worst, v)
            if v > 1e-3:
                out.append(("FAIL", "interference", f"{sol[i][0].name} and {sol[j][0].name} overlap by {v:.2f} mm³"))
    if not out:
        out.append(("PASS", "interference", f"{len(plates)} plates, no two overlap (largest common volume "
                                            f"{worst:.4f} mm³)"))
    return out


def _same(u, v):
    return Vector(*u).normalized().dot(Vector(*v).normalized()) > 1 - 1e-6


def build_order(plates, joints):
    """An order in which every plate goes on with one straight move (searching orders, so a plate that must go on
    early is found). Returns (order [(plate, direction or None)], findings)."""
    deg = {id(p): 0 for p in plates}
    for J in joints:
        if J.contact:
            deg[id(J.tab)] += 1
            deg[id(J.slot)] += 1
    solids = {id(p): p.solid() for p in plates}
    slots = {id(p): sum(1 for J in joints if J.contact and J.slot is p) for p in plates}
    bases = sorted(plates, key=lambda p: (-slots[id(p)], -deg[id(p)], -p.t * face_poly(p.face).area))
    memo = {}

    def moves(X, placed):
        dirs = None
        for J in joints:
            if not J.contact:
                continue
            if J.tab is X and J.slot in placed:
                allowed = [J.d_world] + [tuple(-v for v in o) for o in J.open_dirs]
            elif J.slot is X and J.tab in placed:
                allowed = [tuple(-v for v in J.d_world)] + list(J.open_dirs)
            else:
                continue
            dirs = allowed if dirs is None else [d for d in dirs if any(_same(d, a) for a in allowed)]
        if dirs is None:
            return []
        key = (id(X), frozenset(id(p) for p in placed))
        if key not in memo:
            memo[key] = [d for d in dirs if _sweep_clear(solids[id(X)], [solids[id(p)] for p in placed], d)]
        return memo[key]

    best = []

    def dfs(order, budget=[400]):
        nonlocal best
        if len(order) > len(best):
            best = list(order)
        if len(order) == len(plates):
            return True
        budget[0] -= 1
        if budget[0] < 0:
            return False
        placed = [p for p, _d in order]
        for X in plates:
            if X in placed:
                continue
            for d in moves(X, placed):
                order.append((X, d))
                if dfs(order):
                    return True
                order.pop()
        return False

    for b in bases:
        if dfs([(b, None)]):
            order = best
            return order, [("PASS", "build order", "every plate goes on with one straight move: " +
                            "; ".join(f"{i + 1} {p.name}" + (f" ({_dir_text(d)})" if d else " (base)")
                                      for i, (p, d) in enumerate(order)))]
    left = [p.name for p in plates if p not in [q for q, _d in best]]
    return best, [("FAIL", "build order", f"no order puts every plate on with one straight move; stuck after "
                                          f"{', '.join(p.name for p, _d in best)} with {', '.join(left)} left")]


def _dir_text(d):
    words = {(0, 0, 1): "up (+z)", (0, 0, -1): "down (-z)", (1, 0, 0): "along +x", (-1, 0, 0): "along -x",
             (0, 1, 0): "along +y", (0, -1, 0): "along -y"}
    for k, v in words.items():
        if _same(d, k):
            return f"moves {v}"
    return "moves along (" + ", ".join(f"{x:.2f}" for x in d) + ")"


def _sweep_clear(X, others, d):
    dv = Vector(*d).normalized()
    size = X.bounding_box().diagonal
    for s in (0.6, 1.5, 3, 6, 12, 25, 50, 100, 200, 400):
        if s > size + 50:
            break
        moved = X.moved(Location(-dv * s))
        for o in others:
            if sum(q.volume for q in (moved & o).solids()) > 1e-3:
                return False
    return True


def one_way(plates, joints):
    """Can a plate go in the wrong way round? Its interface (tabs added and slots cut) is compared with itself under
    the 7 other rotations and reflections about the interface's centre: when one maps the interface onto itself
    but not the whole plate, the plate fits a wrong way."""
    out = []
    used = {id(J.tab) for J in joints if J.tabs} | {id(J.slot) for J in joints if J.tabs}
    for p in plates:
        if id(p) not in used:
            continue
        base, fin = face_poly(p.base_face()), face_poly(p.face)
        iface = base.symmetric_difference(fin)
        if iface.is_empty:
            continue
        cx, cy = iface.centroid.x, iface.centroid.y
        tol = 1e-3 * iface.area + 1e-3
        wrong = []
        for name, M in _isometries():
            tf = [M[0], M[1], M[2], M[3], cx - M[0] * cx - M[1] * cy, cy - M[2] * cx - M[3] * cy]
            if iface.symmetric_difference(shapely.affinity.affine_transform(iface, tf)).area > tol:
                continue
            if fin.symmetric_difference(shapely.affinity.affine_transform(fin, tf)).area > 1e-3 * fin.area:
                wrong.append(name)
        if wrong:
            out.append(("WARN", "one way round", f"{p.name}: its tabs and slots also fit {wrong[0]}, but the plate is "
                                                 "not the same that way: offset a tab or slot"))
        else:
            out.append(("PASS", "one way round", f"{p.name}: fits one way only, or is the same plate every way its "
                                                 "tabs and slots fit"))
    return out


def _isometries():
    out = []
    for a in (90, 180, 270):
        c, s_ = round(math.cos(math.radians(a)), 12), round(math.sin(math.radians(a)), 12)
        out.append((f"turned {a}°", (c, -s_, s_, c)))
    for a in (0, 45, 90, 135):
        c, s_ = round(math.cos(math.radians(2 * a)), 12), round(math.sin(math.radians(2 * a)), 12)
        out.append((f"turned over (mirrored about a line at {a}°)", (c, s_, s_, -c)))
    return out


# ------------------------------------------------------------------ marks

def place_mark(p: Plate, text, joints, gap, h=10.0):
    """Engrave text on the plate's face, clear of cuts by gap + 1 and of the areas other plates cover."""
    poly = face_poly(p.face)
    keep = poly.buffer(-(gap + 1.0))
    # areas covered by other plates (their edges sit on this face): the slot zones grown by 15 mm
    for J in joints:
        if J.slot is p and J.contact:
            A = J.tab
            p0, e, nrm, c0, c1 = J.contact
            pts = [A.to_world((p0[0] + e[0] * s, p0[1] + e[1] * s, z)) for s in (c0, c1) for z in (0, A.t)]
            q = [p.to_local(x)[:2] for x in pts]
            keep = keep.difference(shapely.MultiPoint(q).convex_hull.buffer(15))
    for hh in (h,):
        w = font.width(text, hh)
        if keep.is_empty:
            break
        x0, y0, x1, y1 = keep.bounds
        cx, cy = poly.centroid.x, poly.centroid.y
        best = None
        step = max(2.0, hh / 2)
        nx, ny = int((x1 - x0) / step) + 1, int((y1 - y0) / step) + 1
        for i in range(nx):
            for j in range(ny):
                bx, by = x0 + i * step, y0 + j * step
                box = shapely.box(bx, by, bx + w, by + hh)
                if keep.contains(box):
                    dd = math.dist((bx + w / 2, by + hh / 2), (cx, cy))
                    if best is None or dd < best[0]:
                        best = (dd, bx, by)
        if best:
            p.marks = font.strokes(text, hh, best[1], best[2])
            return hh
    return None


def flat(p: Plate):
    """The plate as a laser.Flat with its engraving."""
    eng = []
    for line in p.marks:
        eng.append(Wire([Edge.make_line(Vector(*a, 0), Vector(*b, 0)) for a, b in zip(line, line[1:])]))
    return laser.Flat(p.face, eng)
