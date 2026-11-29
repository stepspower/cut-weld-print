"""Laser-cut flat parts: a 2D profile + thickness. Writes plain DXF (LINE, ARC, CIRCLE; mm; one layer per role;
optional start points) and checks any DXF against a fabricator profile (check 6).

Geometry is kept as exact segments so that start points land exactly on the contour:
    ("L", (x0, y0), (x1, y1))          line
    ("A", (cx, cy), r, a0, a1)         arc, counter-clockwise from a0 to a1 (degrees)
    ("C", (cx, cy), r)                 full circle
    ("Ar", (cx, cy), r, a0, a1)        the same arc walked from a1 back to a0 (only inside chained contours)
Checks run on shapely polygons made from these segments (arcs flattened to a 0.005 mm chord error).
"""
from __future__ import annotations

import math
import pathlib
import re
from dataclasses import dataclass, field

import ezdxf
import shapely
import shapely.affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import unary_union

SAG = 0.005            # chord error when arcs are flattened for checks (mm)
SNAP = 1e-3            # endpoints closer than this are the same point (mm)
ON = 0.01              # a start point counts as on a contour within this distance (mm)


class LaserError(Exception):
    pass


# ------------------------------------------------------------------ segments

def _ang(c, p):
    return math.degrees(math.atan2(p[1] - c[1], p[0] - c[0])) % 360.0


def _pt(c, r, a):
    return (c[0] + r * math.cos(math.radians(a)), c[1] + r * math.sin(math.radians(a)))


def _span(a0, a1):
    s = (a1 - a0) % 360.0
    return 360.0 if s < 1e-9 else s


def seg_ends(s):
    if s[0] == "L":
        return s[1], s[2]
    if s[0] == "A":
        return _pt(s[1], s[2], s[3]), _pt(s[1], s[2], s[4])
    if s[0] == "Ar":
        return _pt(s[1], s[2], s[4]), _pt(s[1], s[2], s[3])
    p = _pt(s[1], s[2], 0.0)
    return p, p


def seg_points(s):
    """Points from the segment's start to its end (arcs flattened)."""
    if s[0] == "L":
        return [s[1], s[2]]
    c, r = s[1], s[2]
    a0, span = (s[3], _span(s[3], s[4])) if s[0] in ("A", "Ar") else (0.0, 360.0)
    step = 2 * math.degrees(math.acos(max(-1.0, 1 - SAG / r))) if r > SAG else 90.0
    n = max(2, math.ceil(span / max(step, 0.5)))
    pts = [_pt(c, r, a0 + span * i / n) for i in range(n + 1)]
    return pts[::-1] if s[0] == "Ar" else pts


def seg_length(s):
    if s[0] == "L":
        return math.dist(s[1], s[2])
    return math.radians(_span(s[3], s[4]) if s[0] in ("A", "Ar") else 360.0) * s[2]


def seg_nearest(s, q):
    """The point of the segment nearest to q, exactly."""
    if s[0] == "L":
        (x0, y0), (x1, y1) = s[1], s[2]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((q[0] - x0) * dx + (q[1] - y0) * dy) / L2))
        return (x0 + t * dx, y0 + t * dy)
    c, r = s[1], s[2]
    if math.dist(c, q) < 1e-12:
        a = 270.0
    else:
        a = _ang(c, q)
    if s[0] in ("A", "Ar") and (a - s[3]) % 360.0 > _span(s[3], s[4]):
        e0, e1 = seg_ends(s)
        return e0 if math.dist(e0, q) <= math.dist(e1, q) else e1
    return _pt(c, r, a)


def edges_to_segments(edges):
    """build123d edges (in the XY plane) -> segments. Only lines and circles/arcs are accepted."""
    from build123d import Face, GeomType
    out = []
    for e in edges:
        gt = e.geom_type
        p0, p1 = e.start_point(), e.end_point()
        if gt == GeomType.LINE:
            out.append(("L", (p0.X, p0.Y), (p1.X, p1.Y)))
        elif gt == GeomType.CIRCLE:
            c = e.arc_center
            r = e.radius
            c2 = (c.X, c.Y)
            if (p1 - p0).length < 1e-9:
                out.append(("C", c2, r))
                continue
            a0, a1 = _ang(c2, (p0.X, p0.Y)), _ang(c2, (p1.X, p1.Y))
            pm = e.position_at(0.5)
            am = _ang(c2, (pm.X, pm.Y))
            if (am - a0) % 360.0 < _span(a0, a1):
                out.append(("A", c2, r, a0, a1))
            else:
                out.append(("A", c2, r, a1, a0))
        else:
            raise LaserError(f"edge of type {gt.name} at {e.center()}: a laser profile may only have lines and "
                             "arcs (approximate splines and ellipses with arcs)")
    return out


# ------------------------------------------------------------------ the flat part

@dataclass
class Flat:
    """A flat part: a face in the XY plane (holes as inner wires) plus optional engraving (edges or wires)."""
    face: object
    engrave: list = field(default_factory=list)

    def contours(self):
        """[(segments, is_outer)] of the outline and every hole."""
        f = self.face
        return [(edges_to_segments(f.outer_wire().edges()), True)] + \
               [(edges_to_segments(w.edges()), False) for w in f.inner_wires()]

    def engraving(self):
        segs = []
        for g in self.engrave:
            segs += edges_to_segments(g.edges())
        return segs


def as_flat(obj) -> Flat:
    if isinstance(obj, Flat):
        return obj
    faces = obj.faces() if hasattr(obj, "faces") else [obj]
    if len(faces) != 1:
        raise LaserError(f"build() must return one flat face (a Sketch with one face), got {len(faces)} faces")
    f = faces[0]
    n = f.normal_at()
    if abs(abs(n.Z) - 1) > 1e-9:
        raise LaserError("the laser profile must lie in the XY plane (build it with build123d sketches)")
    if n.Z < 0:                     # a clockwise outline gives a face looking down: turn it up (same outline)
        from build123d import Face
        f = Face(f.wrapped.Reversed())
    return Flat(f)


# ------------------------------------------------------------------ profiles

def rule(profile, key, t):
    """Value of a thickness-dependent rule: (value or None, meta). Rows are {t_min, t_max, value[, per_t]}:
    t_min < t <= t_max. per_t = true means value x t."""
    r = profile.get("rules", {}).get(key)
    if not r:
        return None, {}
    for row in r.get("rows", []):
        if row.get("t_min", -1) < t <= row.get("t_max", 1e9):
            v = row["value"]
            if isinstance(v, list):
                v = tuple(v)
            elif row.get("per_t"):
                v = v * t
            meta = dict(r)
            meta.update({k: row[k] for k in ("source", "verified", "note") if k in row})
            return v, meta
    return None, dict(r)


def src(meta):
    if not meta:
        return "no rule in the profile"
    return f"{'verified' if meta.get('verified') else 'unverified'}: {meta.get('source', 'no source')}"


def cut_tolerance(profile, t, size):
    """Limit deviation (±) of a cut size at thickness t from the profile's table, or None."""
    tab = profile.get("rules", {}).get("cut_tolerance")
    if not tab:
        return None
    cols = tab["sizes"]                         # upper bounds of the nominal size columns
    for row in tab["rows"]:
        if row["t_min"] < t <= row["t_max"]:
            for ub, v in zip(cols, row["values"]):
                if size < ub:
                    return v if v >= 0 else None
            return None                         # larger than the table's last column: not given
    return None


# ------------------------------------------------------------------ writing

def _role(profile, role):
    d = profile.get("dxf", {}).get(role, {})
    defaults = {"cut": ("CUT", 7), "engrave": ("ENGRAVE", 2), "mark": ("MARK", 30), "start": ("START", 3)}
    lay, col = defaults[role]
    return d.get("layer", lay), d.get("color", col)


def file_name(stem, material, t, qty):
    return f"{stem}_{re.sub(r'[^A-Za-z0-9]+', '', material)}_t{t:g}_qty{qty}.dxf"


def start_points(contours, profile, t):
    """One point exactly on each contour where the fabricator wants one: the outline at the point nearest its
    lower-left corner; a cut-out at the point nearest the centre of its largest inscribed circle, only when that
    circle is big enough (no points in narrow slots)."""
    min_r, _m = rule(profile, "start_point_min_r", t)
    out = []
    for segs, outer in contours:
        poly = Polygon(_ring_points(segs))
        if outer:
            x0, y0, _x1, _y1 = poly.bounds
            target = (x0, y0)
        else:
            if min_r is not None and _inscribed_r(segs, poly) < min_r:
                continue
            if len(segs) == 1 and segs[0][0] == "C":
                c, r = segs[0][1], segs[0][2]
                out.append((c[0], c[1] - r))
                continue
            mic = shapely.maximum_inscribed_circle(poly, 0.01)
            target = mic.coords[0]
        best = min((seg_nearest(s, target) for s in segs), key=lambda p: math.dist(p, target))
        out.append(best)
    return out


def write_dxf(flat: Flat, path, profile, t, with_start_points=None):
    """Plain DXF R2010 in mm: cut contours as LINE/ARC/CIRCLE, engraving on its own layer, start points as
    small circles on the contours (if the profile asks for them). Returns the start points written."""
    doc = ezdxf.new("R2010", setup=False)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    for role in ("cut", "engrave", "start"):
        lay, col = _role(profile, role)
        if lay not in doc.layers:
            doc.layers.add(lay, color=col)
    msp = doc.modelspace()

    def emit(s, role):
        lay, col = _role(profile, role)
        a = dict(layer=lay, color=col)
        if s[0] == "L":
            msp.add_line(s[1], s[2], dxfattribs=a)
        elif s[0] == "A":
            msp.add_arc(s[1], s[2], s[3], s[4], dxfattribs=a)
        else:
            msp.add_circle(s[1], s[2], dxfattribs=a)

    contours = flat.contours()
    for segs, _o in contours:
        for s in segs:
            emit(s, "cut")
    for s in flat.engraving():
        emit(s, "engrave")
    sp = profile.get("dxf", {}).get("start_points", False) if with_start_points is None else with_start_points
    pts = start_points(contours, profile, t) if sp else []
    d_sp = profile.get("dxf", {}).get("start", {}).get("diameter", 0.4)
    for p in pts:
        emit(("C", p, d_sp / 2), "start")
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(path)
    return pts


# ------------------------------------------------------------------ reading

@dataclass
class Contour:
    segs: list
    poly: Polygon
    circle: tuple | None = None        # (cx, cy, r) when the contour is one circle
    depth: int = 0                     # 0 = outline of a part, 1 = cut-out, 2 = part inside a cut-out, ...
    name: str = ""

    @property
    def ring(self):
        return self.poly.exterior


@dataclass
class DxfRead:
    path: pathlib.Path
    units: int
    types: dict
    contours: list
    engrave: list                       # segments
    starts: list                        # (x, y, r)
    problems: list                      # (severity, text)
    duplicates: int = 0


def _ring_points(segs):
    """Chain the segments of one closed contour into a ring of points."""
    if len(segs) == 1 and segs[0][0] == "C":
        return seg_points(segs[0])[:-1]
    pts = []
    for s in segs:
        p = seg_points(s)
        if pts and math.dist(pts[-1], p[0]) > 10 * SNAP and math.dist(pts[-1], p[-1]) < 10 * SNAP:
            p = p[::-1]
        pts += p if not pts else p[1:]
    return pts


def _inscribed_r(segs, poly):
    if len(segs) == 1 and segs[0][0] == "C":
        return segs[0][2]
    return shapely.maximum_inscribed_circle(poly, 0.01).length


def _role_of(e, layers, profile):
    col = e.dxf.color
    if col in (0, 256):                                         # BYBLOCK / BYLAYER
        lay = layers.get(e.dxf.layer)
        col = lay.color if lay is not None else 7
    name = e.dxf.layer.upper()
    for role in ("engrave", "mark", "start"):
        lay, c = _role(profile, role)
        if col == c or name == lay.upper():
            return role
    return "cut"


def _entity_segments(e):
    t = e.dxftype()
    if t == "LINE":
        return [("L", (e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y))]
    if t in ("ARC", "CIRCLE") and e.dxf.extrusion.z < 0:     # mirrored (OCS z down): x is flipped in the world
        ocs = e.ocs()
        cw = ocs.to_wcs(e.dxf.center)
        c = (cw.x, cw.y)
        if t == "CIRCLE":
            return [("C", c, e.dxf.radius)]
        r = e.dxf.radius

        def ang(a):                                          # an OCS angle's point, as a world angle
            q = ocs.to_wcs(e.dxf.center + (r * math.cos(math.radians(a)), r * math.sin(math.radians(a)), 0))
            return math.degrees(math.atan2(q.y - cw.y, q.x - cw.x)) % 360.0
        return [("A", c, r, ang(e.dxf.end_angle), ang(e.dxf.start_angle))]   # the mirror reverses the sense
    if t == "ARC":
        c = (e.dxf.center.x, e.dxf.center.y)
        return [("A", c, e.dxf.radius, e.dxf.start_angle % 360.0, e.dxf.end_angle % 360.0)]
    if t == "CIRCLE":
        return [("C", (e.dxf.center.x, e.dxf.center.y), e.dxf.radius)]
    if t in ("LWPOLYLINE", "POLYLINE"):
        out = []
        for v in e.virtual_entities():
            out += _entity_segments(v)
        return out
    if t in ("SPLINE", "ELLIPSE"):
        pts = [(p.x, p.y) for p in e.flattening(SAG)]
        return [("L", a, b) for a, b in zip(pts, pts[1:])]
    return None


def read_dxf(path, profile) -> DxfRead:
    path = pathlib.Path(path)
    doc = ezdxf.readfile(path)
    layers = {l.dxf.name: l for l in doc.layers}
    units = doc.header.get("$INSUNITS", 0)
    problems, types, cut, engr, starts = [], {}, [], [], []
    d_sp = profile.get("dxf", {}).get("start", {}).get("diameter", 0.4)
    for e in doc.modelspace():
        t = e.dxftype()
        role = _role_of(e, layers, profile)
        types[(t, role)] = types.get((t, role), 0) + 1
        segs = _entity_segments(e)
        if segs is None:
            problems.append(("FAIL", f"{t} on layer {e.dxf.layer}: not geometry a laser can cut (no text, "
                                     "dimensions, blocks or hatches in a cut file)"))
            continue
        if role == "start":
            if t == "CIRCLE" and abs(2 * e.dxf.radius - d_sp) < 0.02:
                starts.append((e.dxf.center.x, e.dxf.center.y, e.dxf.radius))
                continue
            role = "cut"
        (engr if role in ("engrave", "mark") else cut).extend(segs)
    contours, open_ends, dups, bad_rings = _chain(cut)
    for p in bad_rings:
        problems.append(("FAIL", f"a contour crosses itself (near ({p[0]:.2f}, {p[1]:.2f})): the laser path is "
                                 "ambiguous; redraw it as a simple closed outline"))
    for p, gap in open_ends:
        problems.append(("FAIL", f"open contour: loose end at ({p[0]:.2f}, {p[1]:.2f})"
                                 + (f", {gap:.3f} mm from the next loose end" if gap is not None else "")))
    return DxfRead(path, units, types, contours, engr, starts, problems, dups)


def _chain(segs):
    """Closed contours from loose segments. Returns (contours, open ends, number of duplicate segments)."""
    keys, nodes = {}, []

    def node(p):
        k = (round(p[0] / SNAP), round(p[1] / SNAP))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                kk = (k[0] + dx, k[1] + dy)
                if kk in keys and math.dist(nodes[keys[kk]], p) <= SNAP:
                    return keys[kk]
        keys[k] = len(nodes)
        nodes.append(p)
        return keys[k]

    seen, uniq, dups = set(), [], 0
    bad_rings = []
    for s in segs:
        k = ("C", round(s[1][0], 3), round(s[1][1], 3), round(s[2], 3)) if s[0] == "C" else \
            (s[0],) + tuple(sorted((round(p[0], 3), round(p[1], 3)) for p in seg_ends(s)))
        if s[0] in ("A", "Ar"):                    # two arcs between the same ends differ by their middle
            sp = seg_points(s)
            mid = sp[len(sp) // 2]
            k += (round(s[1][0], 3), round(s[1][1], 3), round(mid[0], 3), round(mid[1], 3))
        if k in seen:
            dups += 1
            continue
        seen.add(k)
        uniq.append(s)
    contours, adj, ends = [], {}, []
    for i, s in enumerate(uniq):
        if s[0] == "C":
            contours.append(Contour([s], Polygon(seg_points(s)[:-1]), circle=(s[1][0], s[1][1], s[2])))
            continue
        a, b = (node(p) for p in seg_ends(s))
        if a == b:
            if s[0] in ("A", "Ar") and _span(s[3], s[4]) > 359.9 or (s[0] in ("A", "Ar") and abs(s[3] - s[4]) < 1e-9):
                c = ("C", s[1], s[2])                # one 360° arc is a circle
                contours.append(Contour([c], Polygon(seg_points(c)[:-1]), circle=(s[1][0], s[1][1], s[2])))
            continue
        ends.append((i, a, b))
        adj.setdefault(a, []).append(len(ends) - 1)
        adj.setdefault(b, []).append(len(ends) - 1)
    used = [False] * len(ends)
    open_ends = []
    for n, lst in adj.items():
        if len(lst) != 2:
            open_ends.append(n)
    for k in range(len(ends)):
        if used[k]:
            continue
        chain, cur_e, start = [], k, ends[k][1]
        cur_n = start
        ok = True
        while True:
            used[cur_e] = True
            i, a, b = ends[cur_e]
            s = uniq[i]
            nxt = b if a == cur_n else a
            chain.append(s if a == cur_n else _reverse(s))
            cur_n = nxt
            if cur_n == start:
                break
            cand = [e for e in adj.get(cur_n, []) if not used[e]]
            if len(adj.get(cur_n, [])) != 2 or not cand:
                ok = False
                break
            cur_e = cand[0]
        if ok and len(chain) >= 2:
            pts = []
            for s in chain:
                p = seg_points(s)
                pts += p if not pts else p[1:]
            poly = Polygon(pts[:-1])
            if not poly.is_valid:
                bad_rings.append(pts[0])
                poly = shapely.make_valid(poly)
                if poly.geom_type != "Polygon":
                    poly = max(getattr(poly, "geoms", [poly]), key=lambda g: g.area)
            contours.append(Contour(chain, poly))
    oe = []
    for n in open_ends:
        others = [math.dist(nodes[n], nodes[m]) for m in open_ends if m != n]
        oe.append((nodes[n], min(others) if others else None))
    return contours, oe, dups, bad_rings


def _reverse(s):
    if s[0] == "L":
        return ("L", s[2], s[1])
    if s[0] in ("A", "Ar"):
        return ("Ar" if s[0] == "A" else "A",) + tuple(s[1:])
    return s


# ------------------------------------------------------------------ check 6

@dataclass
class Finding:
    check: str
    result: str          # PASS | WARN | FAIL
    detail: str
    where: tuple | None = None


def _sev(meta, ok):
    if ok:
        return "PASS"
    return "FAIL" if meta.get("verified") else "WARN"


def _narrow(poly, r, depth_min):
    """Parts of poly narrower than 2r: what an opening (erode, dilate by r) removes, kept only where it reaches
    more than depth_min from what remains (corner slivers are not narrow parts). [(geometry, depth)]"""
    if poly.is_empty or r <= 0:
        return []
    opened = poly.buffer(-r, quad_segs=16).buffer(r, quad_segs=16)
    lost = poly.difference(opened.buffer(1e-4))
    out = []
    for g in getattr(lost, "geoms", [lost]):
        if g.is_empty or g.area < 1e-6:
            continue
        b = g.boundary.segmentize(max(r / 4, 0.05))
        pts = [Point(c) for line in getattr(b, "geoms", [b]) for c in line.coords]
        depth = max(opened.distance(p) for p in pts) if not opened.is_empty else math.inf
        if depth > depth_min:
            out.append((g, depth))
    return out


def _xy(p):
    return f"({p[0]:.1f}, {p[1]:.1f})"


def check_dxf(path, profile, t=None, expect=None):
    """Check 6 on one DXF. t (thickness) and the material/qty come from the file name when not given.
    expect = dict(area=..., material=..., qty=...) to compare with the part that wrote it. Returns (findings,
    facts)."""
    path = pathlib.Path(path)
    F = []

    def add(check, result, detail, where=None):
        F.append(Finding(check, result, detail, where))

    fn = profile.get("dxf", {}).get("file_name")
    name_t = re.search(r"(?:^|[_\-])t(\d+(?:[.,]\d+)?)(?=[_\-.]|$)", path.stem)
    if t is None and name_t:
        t = float(name_t.group(1).replace(",", "."))
    if fn:
        have = dict(thickness=name_t is not None,
                    quantity=re.search(r"(?:^|[_\-])qty\d+", path.stem) is not None,
                    material=re.search(fn.get("material", r"_[A-Za-z][A-Za-z0-9]*_t\d"), path.name) is not None)
        miss = [k for k, v in have.items() if not v]
        add("file name", "PASS" if not miss else _sev(fn, False),
            f"{path.name}: " + ("material, thickness and quantity in the name" if not miss else
                                f"no {' / '.join(miss)} in the name ({src(fn)})"))
    if t is None:
        add("thickness", "FAIL", "thickness unknown: give it, or put t<mm> in the file name")
        return F, {}

    try:
        r = read_dxf(path, profile)
    except (OSError, ezdxf.DXFError) as e:
        add("read", "FAIL", f"cannot read {path.name}: {e}")
        return F, {}
    add("units", "PASS" if r.units == 4 else ("WARN" if r.units == 0 else "FAIL"),
        {4: "$INSUNITS 4 (mm)", 0: "$INSUNITS 0 (unitless): read as mm"}.get(r.units, f"$INSUNITS {r.units}, not mm"))
    allowed = set(profile.get("dxf", {}).get("cut_entities", ["LINE", "ARC", "CIRCLE"]))
    odd = {k: v for k, v in r.types.items() if k[1] == "cut" and k[0] not in allowed}
    add("entity types", "PASS" if not odd else "WARN",
        ", ".join(f"{v} {k[0]}/{k[1]}" for k, v in sorted(r.types.items())) +
        ("" if not odd else f"; cut entities other than {'/'.join(sorted(allowed))} (converted for the checks, "
                            "but export lines and arcs)"))
    for sev, txt in r.problems:
        add("contours", sev, txt)
    if r.duplicates:
        add("duplicates", "FAIL", f"{r.duplicates} duplicate cut entities (cut twice)")
    cs = r.contours
    if not cs:
        add("contours", "FAIL", "no closed cut contour")
        return F, {}

    # nesting: depth = how many contours contain it
    cs.sort(key=lambda c: -c.poly.area)
    for i, c in enumerate(cs):
        rp = c.poly.representative_point()
        c.depth = sum(1 for o in cs[:i] if o.poly.contains(rp))
    outers = [c for c in cs if c.depth % 2 == 0]
    tree = shapely.STRtree([c.ring for c in cs])
    crossing = set()
    for i, c in enumerate(cs):
        for j in tree.query(c.ring, predicate="intersects"):
            if j > i:
                crossing.add((i, j))
    for i, j in sorted(crossing)[:10]:
        p = cs[i].ring.intersection(cs[j].ring).representative_point()
        add("contours", "FAIL", f"two cut contours touch or cross at {_xy((p.x, p.y))}", (p.x, p.y))
    if not crossing:
        add("contours", "PASS", f"{len(cs)} closed contours ({len(outers)} part outline(s), "
                                f"{len(cs) - len(outers)} cut-outs), none touching")
    if len(outers) > 1:
        add("parts per file", "WARN", f"{len(outers)} separate parts in one file; the quantity applies to each")

    # sizes
    hole_min, m_hole = rule(profile, "min_hole", t)
    slot_min, m_slot = rule(profile, "min_slot", t)
    dam_min, m_dam = rule(profile, "min_dam", t)
    pmin, m_pmin = rule(profile, "part_min", t)
    pmax, m_pmax = rule(profile, "part_max", t)
    no_row = [k for k, v, m in (("min hole", hole_min, m_hole), ("min slot", slot_min, m_slot),
                                ("min dam", dam_min, m_dam), ("part min", pmin, m_pmin), ("part max", pmax, m_pmax))
              if v is None and m]
    if no_row:
        add("thickness", "WARN", f"the profile has no row for t{t:g} in: {', '.join(no_row)}: those sizes are NOT "
                                 "checked; use a listed thickness or add the shop's rows")
    facts = dict(t=t, parts=len(outers), holes=0, cut_length=0.0, pierces=len(cs), area=0.0)
    for k, o in enumerate(outers):
        holes = [c for c in cs if c.depth == o.depth + 1 and o.poly.contains(c.poly.representative_point())]
        part = Polygon(o.ring.coords, [h.ring.coords for h in holes])
        facts["area"] += part.area
        facts["holes"] += len(holes)
        rect = part.minimum_rotated_rectangle
        xy = list(rect.exterior.coords)
        sides = sorted([math.dist(xy[0], xy[1]), math.dist(xy[1], xy[2])])
        w, L = sides
        facts.setdefault("size", (round(L, 2), round(w, 2)))
        lab = f"part {k + 1}: " if len(outers) > 1 else ""
        if pmin is not None:
            pm = sorted(pmin) if isinstance(pmin, tuple) else (pmin, pmin)
            add("part size", _sev(m_pmin, w >= pm[0] - 1e-6 and L >= pm[1] - 1e-6),
                f"{lab}{L:.1f} x {w:.1f}; minimum {pm[1]:g} x {pm[0]:g} at t{t:g} ({src(m_pmin)})")
        if pmax is not None:
            pM = sorted(pmax)
            add("part size", _sev(m_pmax, w <= pM[0] + 1e-6 and L <= pM[1] + 1e-6),
                f"{lab}{L:.1f} x {w:.1f}; maximum {pM[1]:g} x {pM[0]:g} at t{t:g} ({src(m_pmax)})")
        strips, m_strip = rule(profile, "narrow_strip", t)
        if strips is None:
            strips, m_strip = rule(profile, "narrow_strip", 1.0)     # not thickness dependent
        if strips:
            need = next((wmin for lmin, lmax, wmin in m_strip.get("table", []) if lmin < L <= lmax), None)
            if need is not None:
                add("narrow strip", _sev(m_strip, w >= need),
                    f"{lab}{w:.1f} wide over {L:.0f} long; at least {need:g} for that length ({src(m_strip)})")

        # holes and slots
        for h in holes:
            if h.circle:
                d = 2 * h.circle[2]
                h.name = f"hole Ø{d:g} at {_xy(h.circle)}"
                if hole_min is not None and d < hole_min - 1e-6:
                    add("min hole", _sev(m_hole, False), f"{h.name} < Ø{hole_min:g} at t{t:g} ({src(m_hole)})",
                        h.circle[:2])
            else:
                ir = _inscribed_r(h.segs, h.poly)
                c = h.poly.centroid
                h.name = f"cut-out {h.poly.bounds[2] - h.poly.bounds[0]:.1f} x " \
                         f"{h.poly.bounds[3] - h.poly.bounds[1]:.1f} at {_xy((c.x, c.y))}"
                if slot_min is not None:
                    if 2 * ir < slot_min - 0.01:
                        add("min slot", _sev(m_slot, False),
                            f"{h.name} is {2 * ir:.2f} wide < {slot_min:g} at t{t:g} ({src(m_slot)})", (c.x, c.y))
                    else:
                        for g, depth in _narrow(h.poly, slot_min / 2 - 0.01, slot_min):
                            q = g.representative_point()
                            add("min slot", "WARN", f"{h.name}: a part of it {depth:.1f} long is narrower than "
                                                    f"{slot_min:g} at {_xy((q.x, q.y))}", (q.x, q.y))
                # merged features (e.g. two hexagons joined by a tab slot into one cut): an opening at half
                # the inscribed radius leaves two or more wide parts, or removes a long narrow arm
                opened = h.poly.buffer(-ir / 2, quad_segs=16).buffer(ir / 2, quad_segs=16)
                wide = [g for g in getattr(opened, "geoms", [opened]) if g.area > 0.05 * h.poly.area]
                if len(wide) > 1:
                    q = h.poly.difference(opened.buffer(1e-4)).representative_point()
                    add("merged cut-outs", "WARN", f"{h.name} is {len(wide)} wide openings joined by a narrow "
                                                   f"passage near {_xy((q.x, q.y))}: two features merged into one "
                                                   "cut?", (q.x, q.y))
                    continue
                for g, depth in _narrow(h.poly, ir / 2, 1.5 * ir / 2):
                    if g.area > 0.02 * h.poly.area:
                        q = g.representative_point()
                        add("merged cut-outs", "WARN",
                            f"{h.name} has a narrow arm {depth:.1f} long at {_xy((q.x, q.y))}: two features "
                            "merged into one cut? (intended keyholes are fine)", (q.x, q.y))
                        break
        if slot_min is not None:                       # notches in the outline narrower than a slot
            env = o.poly.envelope.buffer(slot_min * 2, join_style="mitre")
            scrap = env.difference(o.poly)
            for g, depth in _narrow(scrap, slot_min / 2 - 0.01, slot_min / 2):
                q = g.representative_point()
                sev = _sev(m_slot, False) if depth > slot_min else "WARN"
                add("min slot", sev, f"{lab}a notch in the outline narrower than {slot_min:g} over {depth:.1f} at "
                                     f"{_xy((q.x, q.y))} ({src(m_slot)})", (q.x, q.y))
        # dams: material between two contours
        rings = [o] + holes
        best = []
        rt = shapely.STRtree([c.ring for c in rings])
        lim = max(dam_min or 0, 25.0)
        for i, c in enumerate(rings):
            for j in rt.query(c.ring, predicate="dwithin", distance=lim):
                if j <= i:
                    continue
                d = c.ring.distance(rings[j].ring)
                best.append((d, i, j))
        best.sort()
        facts.setdefault("webs", [])
        for d, i, j in best[:5]:
            a, b = rings[i], rings[j]
            na = "the outline" if a is o else a.name
            facts["webs"].append((round(d, 2), na, b.name))
        if dam_min is not None:
            bad = [(d, i, j) for d, i, j in best if d < dam_min - 1e-6]
            for d, i, j in bad[:12]:
                a, b = rings[i], rings[j]
                p1, _p2 = shapely.ops.nearest_points(a.ring, b.ring)
                na = "the outline" if a is o else a.name
                add("min dam", _sev(m_dam, False), f"{lab}{d:.2f} of material between {na} and {b.name}; minimum "
                                                   f"{dam_min:g} at t{t:g} ({src(m_dam)})", (p1.x, p1.y))
            if len(bad) > 12:
                add("min dam", _sev(m_dam, False), f"... and {len(bad) - 12} more narrow dams")
            if not bad:
                sm = f"; smallest {best[0][0]:.2f}" if best else ""
                add("min dam", "PASS", f"{lab}all material between contours ≥ {dam_min:g} at t{t:g}{sm} "
                                       f"({src(m_dam)})")
            for g, depth in _narrow(part, dam_min / 2 - 0.01, dam_min):
                q = g.representative_point()
                add("narrow material", "WARN", f"{lab}material narrower than {dam_min:g} over {depth:.1f} at "
                                               f"{_xy((q.x, q.y))} (a thin finger or a sharp point)", (q.x, q.y))
                break
        holes_ok = [h for h in holes if h.circle]
        if hole_min is not None and holes_ok and all(2 * h.circle[2] >= hole_min - 1e-6 for h in holes_ok):
            add("min hole", "PASS", f"{lab}{len(holes_ok)} round holes, smallest "
                                    f"Ø{min(2 * h.circle[2] for h in holes_ok):g} ≥ Ø{hole_min:g} at t{t:g} "
                                    f"({src(m_hole)})")
        slots = [h for h in holes if not h.circle]
        if slot_min is not None and slots and not any(f.check == "min slot" and f.result != "PASS" for f in F):
            add("min slot", "PASS", f"{lab}{len(slots)} other cut-outs, all at least {slot_min:g} wide "
                                    f"({src(m_slot)})")
        for m, key in ((m_hole, "min hole"), (m_slot, "min slot"), (m_dam, "min dam")):
            if not m:
                add(key, "WARN", f"the profile has no {key} rule for t{t:g}: not checked")
    facts["cut_length"] = sum(seg_length(s) for c in cs for s in c.segs)

    # engraving
    if r.engrave:
        lines = [LineString(seg_points(s)) for s in r.engrave]
        eng = unary_union(lines)
        cuts = MultiLineString([list(c.ring.coords) for c in cs])
        dmin = eng.distance(cuts)
        gap, m_gap = rule(profile, "engrave_gap", t)
        inside = unary_union([Polygon(o.ring.coords) for o in outers])
        out_side = eng.difference(inside.buffer(1e-6))
        ok_touch = dmin > 1e-6 and out_side.is_empty
        add("engraving", "PASS" if ok_touch else "FAIL",
            f"{len(r.engrave)} engraved segments, {eng.length / 1000:.2f} m; nearest cut {dmin:.2f} mm" +
            ("" if ok_touch else ": engraving touches a cut or lies outside the part"))
        if gap is not None and ok_touch and dmin < gap - 0.005:
            add("engraving", _sev(m_gap, False), f"engraving {dmin:.2f} from a cut; keep {gap:g} ({src(m_gap)})")
        for h in [c for c in cs if c.depth % 2 == 1]:
            if eng.intersects(h.poly.buffer(-1e-6)):
                add("engraving", "FAIL", f"engraving over {h.name or 'a cut-out'}")
                break
        facts["engrave_length"] = eng.length

    # start points
    if r.starts:
        on = {}
        bad = 0
        min_r, m_sr = rule(profile, "start_point_min_r", t)
        for x, y, _rr in r.starts:
            p = Point(x, y)
            d, i = min((c.ring.distance(p), i) for i, c in enumerate(cs))
            if d > ON:
                bad += 1
                add("start points", "FAIL", f"start point at {_xy((x, y))} is {d:.3f} mm off the nearest contour "
                                            "(Sophia: E18 'Start point is not on cutting contour')", (x, y))
            else:
                on.setdefault(i, []).append((x, y))
        for i, lst in on.items():
            if len(lst) > 1:
                add("start points", "FAIL", f"{len(lst)} start points on one contour")
            c = cs[i]
            if c.depth % 2 == 1 and min_r is not None and _inscribed_r(c.segs, c.poly) < min_r:
                add("start points", "WARN", f"start point in a narrow cut-out at {_xy(lst[0])}: no room for the "
                                            f"lead-in (inscribed radius under {min_r:g}; {src(m_sr)})")
        if not bad:
            add("start points", "PASS", f"{len(r.starts)} start points, all on a contour (within {ON} mm)")

    if expect:
        if "poly" in expect and cs:
            from functools import reduce
            region = reduce(lambda a, b: a.symmetric_difference(b), [c.poly for c in cs])
            part = expect["poly"]
            dx, dy = part.bounds[0] - region.bounds[0], part.bounds[1] - region.bounds[1]
            region = shapely.affinity.translate(region, dx, dy)
            diff = region.symmetric_difference(part).area
            add("DXF = part", diff < 0.05, f"the DXF's cut region and the part's flat face differ by {diff:.3f} mm² "
                                           f"(shape compared, not only area; {len(cs)} contours)")
        elif "area" in expect:
            da = abs(facts["area"] - expect["area"]) / expect["area"]
            add("DXF = part", da < 1e-3, f"DXF area {facts['area']:.1f} mm², the part's {expect['area']:.1f} "
                                         f"({da * 100:.3f} %)")
    for f in F:
        if f.result is True:
            f.result = "PASS"
        elif f.result is False:
            f.result = "FAIL"
    return F, facts


def stock_check(profile, material, t):
    """Which grades of this material the shop stocks at thickness t: Finding or None (profile has no stock list)."""
    st = profile.get("stock")
    thick = profile.get("thicknesses")
    if thick and not any(abs(t - x) < 1e-6 for x in thick):
        return Finding("stock", "FAIL" if profile.get("thicknesses_verified", st.get("verified") if st else False)
                       else "WARN", f"t{t:g} is not a thickness this shop lists "
                                    f"({', '.join(f'{x:g}' for x in thick)})")
    if not st or material not in st:
        return None
    ok = [g["grade"] for g in st[material]
          if (t in g.get("t_list", [])) or (g.get("t_from", 1e9) <= t <= g.get("t_to", -1))]
    no = [g["grade"] for g in st[material] if g["grade"] not in ok]
    src_ = f"{'verified' if st.get('verified') else 'unverified'}: {st.get('source', '')}"
    if ok:
        return Finding("stock", "PASS", f"{material} t{t:g} is stocked as {' or '.join(ok)}"
                                        + (f"; not as {', '.join(no)}" if no else "") + f" ({src_})")
    return Finding("stock", "FAIL" if st.get("verified") else "WARN",
                   f"{material} t{t:g} is not in the shop's stock list ({', '.join(no)}) ({src_})")


# ------------------------------------------------------------------ imported parts

def _edge(s):
    from build123d import Edge, Vector
    if s[0] == "L":
        return Edge.make_line(Vector(*s[1], 0), Vector(*s[2], 0))
    if s[0] == "C":
        return Edge.make_circle(s[2], start_angle=0, end_angle=360).moved(_loc(s[1]))
    a0, a1 = (s[3], s[4])
    e = Edge.make_circle(s[2], start_angle=a0, end_angle=a0 + _span(a0, a1)).moved(_loc(s[1]))
    return e.reversed() if s[0] == "Ar" else e


def _loc(c):
    from build123d import Location
    return Location((c[0], c[1], 0))


def flat_from_dxf(path, profile=None) -> Flat:
    """A Flat from a DXF made in another CAD (an imported part): the largest outline and the cut-outs inside it.
    Engraving entities are kept as engraving. Use in part.py: def build(p): return flat_from_dxf("plate.dxf")."""
    from build123d import Face, Wire
    import inspect
    path = pathlib.Path(path)
    if not path.is_absolute():                       # relative to the part.py that calls this, not the CWD
        caller = pathlib.Path(inspect.stack()[1].filename).resolve().parent
        if (caller / path).exists():
            path = caller / path
    r = read_dxf(path, profile or {})
    bad = [t for sev, t in r.problems if sev == "FAIL"]
    if bad:
        raise LaserError(f"{pathlib.Path(path).name}: {bad[0]}")
    cs = sorted(r.contours, key=lambda c: -c.poly.area)
    if not cs:
        raise LaserError(f"{pathlib.Path(path).name}: no closed contour")
    outer = cs[0]
    holes = [c for c in cs[1:] if outer.poly.contains(c.poly.representative_point())
             and not any(o is not c and o.poly.area > c.poly.area and o is not outer
                         and o.poly.contains(c.poly.representative_point()) for o in cs[1:])]

    def wire(c):
        return Wire([_edge(s) for s in c.segs])

    face = Face(wire(outer), [wire(h) for h in holes])
    eng = [Wire([_edge(s)]) for s in r.engrave] if r.engrave else []
    return Flat(face, eng)
