"""Features of a solid: planes, cylinders and edges, found by selectors and enumerated for the coverage check.

Model frame: X right, Y away from the viewer of the front view (depth), Z up. All lengths in mm.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from build123d import GeomType, Vector, Vertex
from OCP.BRepAdaptor import BRepAdaptor_Surface

AXES = {"x": Vector(1, 0, 0), "y": Vector(0, 1, 0), "z": Vector(0, 0, 1)}
PAR = 1 - 1e-6          # |cos| above this counts as parallel
DEC = 4                 # positions are compared rounded to 1e-4 mm


def principal(v) -> str | None:
    """'x', 'y' or 'z' when the direction v is parallel to that axis, else None."""
    v = Vector(v).normalized()
    for k, a in AXES.items():
        if abs(v.dot(a)) > PAR:
            return k
    return None


def cyl_info(face):
    """(point on axis, axis direction, radius) of a cylindrical face, straight from OpenCASCADE's surface
    (build123d's Face.radius can be None after some booleans)."""
    c = BRepAdaptor_Surface(face.wrapped).Cylinder()
    a = c.Axis()
    loc, d = a.Location(), a.Direction()
    return Vector(loc.X(), loc.Y(), loc.Z()), Vector(d.X(), d.Y(), d.Z()), c.Radius()


def coord(p, axis: str) -> float:
    return round(Vector(p).dot(AXES[axis]), DEC)


class SelectError(Exception):
    pass


# ---------------------------------------------------------------- feature references (results of a selector)

@dataclass
class Ref:
    """A resolved feature with a position along one or more model axes and the shape used to draw anchors."""
    kind: str                      # plane | cyl | edge | face | ext | point
    shape: object = None           # build123d Face / Edge (None for a point)
    desc: str = ""

    def pos(self, axis: str) -> float:
        raise SelectError(f"{self.desc} has no position along {axis}")

    def nodes(self) -> dict:
        """{axis: coordinate} this feature fixes (used by the coverage graph)."""
        return {}

    def point(self):
        """A model point on the feature (used to draw leaders and extension lines)."""
        return self.shape.center()


@dataclass
class PlaneRef(Ref):
    axis: str = "x"
    at: float = 0.0

    def pos(self, axis):
        if axis != self.axis:
            raise SelectError(f"{self.desc}: a plane normal to {self.axis} has no position along {axis}")
        return self.at

    def nodes(self):
        return {self.axis: self.at}


@dataclass
class CylRef(Ref):
    axis: str | None = None        # principal axis of the cylinder, or None when oblique
    center: Vector = None
    r: float = 0.0
    group: list = field(default_factory=list)   # all faces on the same axis line and radius

    def pos(self, axis):
        if self.axis is None or axis == self.axis:
            raise SelectError(f"{self.desc}: no centre position along its own axis {axis}")
        return coord(self.center, axis)

    def nodes(self):
        return {a: coord(self.center, a) for a in AXES if self.axis and a != self.axis}

    def ext(self, side: str) -> "ExtRef":
        """Extreme of the cylinder along an axis, e.g. ext('+x'): the centre + r along x."""
        sgn, a = (1 if side[0] == "+" else -1), side[1]
        if a == self.axis:
            raise SelectError(f"{self.desc}: no extreme along its own axis")
        return ExtRef("ext", self.shape, f"{self.desc} {side} extreme", cyl=self, sign=sgn, along=a)

    def point(self):
        return self.center


@dataclass
class ExtRef(Ref):
    cyl: CylRef = None
    sign: int = 1
    along: str = "x"

    def pos(self, axis):
        if axis != self.along:
            raise SelectError(f"{self.desc}: an extreme along {self.along} used along {axis}")
        return round(self.cyl.pos(axis) + self.sign * self.cyl.r, DEC)

    def nodes(self):
        return {}

    def point(self):
        return self.cyl.center + AXES[self.along] * (self.sign * self.cyl.r)


@dataclass
class EdgeRef(Ref):
    dir_axis: str | None = None
    p: Vector = None

    def pos(self, axis):
        if axis == self.dir_axis:
            raise SelectError(f"{self.desc}: an edge along {axis} has no position along {axis}")
        return coord(self.p, axis)

    def nodes(self):
        return {a: coord(self.p, a) for a in AXES if self.dir_axis and a != self.dir_axis}

    def point(self):
        return self.p


@dataclass
class FaceRef(Ref):
    def nodes(self):
        return {}


# ---------------------------------------------------------------- selectors (declared in part.py, resolved later)

@dataclass
class Sel:
    kind: str
    near: tuple
    axis: str | None = None
    side: str | None = None        # for ext
    tol: float = 1.0               # the selector point must be this close to the feature (mm)

    def ext(self, side: str) -> "Sel":
        if self.kind != "cyl":
            raise SelectError("ext() works on F.cyl(...) only")
        return Sel("ext", self.near, side=side, tol=self.tol)

    def __repr__(self):
        nm = {"plane": f"F.plane('{self.axis}', near={self.near})", "cyl": f"F.cyl(near={self.near})",
              "ext": f"F.cyl(near={self.near}).ext('{self.side}')", "edge": f"F.edge(near={self.near})",
              "face": f"F.face(near={self.near})"}
        return nm[self.kind]


class F:
    """Feature selectors. A selector names a feature by a point near it, never by a stored id
    (OpenCASCADE has no stable names). The point should sit on the feature; it may be computed from parameters."""

    @staticmethod
    def plane(axis: str, near, tol=1.0) -> Sel:
        """A flat face whose normal is along axis ('x', 'y' or 'z'), the one nearest to the point."""
        return Sel("plane", tuple(near), axis=axis, tol=tol)

    @staticmethod
    def cyl(near, tol=1.0) -> Sel:
        """A cylindrical face (hole, boss, round, arc in a profile), the one nearest to the point."""
        return Sel("cyl", tuple(near), tol=tol)

    @staticmethod
    def edge(near, tol=1.0) -> Sel:
        """A straight edge, the one nearest to the point (e.g. the corner where a slanted face starts)."""
        return Sel("edge", tuple(near), tol=tol)

    @staticmethod
    def face(near, tol=1.0) -> Sel:
        """Any face, the one nearest to the point (for derived declarations)."""
        return Sel("face", tuple(near), tol=tol)


# ---------------------------------------------------------------- the feature index of one solid

class Features:
    def __init__(self, solid):
        self.solid = solid
        self.planes, self.cyls, self.oblique, self.other, self.lines = [], [], [], [], []
        for f in solid.faces():
            gt = f.geom_type
            if gt == GeomType.PLANE:
                n = f.normal_at()
                a = principal(n)
                if a:
                    self.planes.append(PlaneRef("plane", f, f"plane {a}={coord(f.center(), a):g}", axis=a,
                                                at=coord(f.center(), a)))
                else:
                    self.oblique.append(FaceRef("face", f, f"slanted flat face at {_fmt(f.center())}"))
            elif gt == GeomType.CYLINDER:
                c, direction, radius = cyl_info(f)
                a = principal(direction)
                if a:                                  # move the centre onto the plane through the origin
                    c = c - AXES[a] * c.dot(AXES[a])
                self.cyls.append(CylRef("cyl", f, f"cylinder r{round(radius, 4):g} at {_fmt(c)}", axis=a,
                                        center=c, r=round(radius, DEC)))
            else:
                self.other.append(FaceRef("face", f, f"{gt.name.lower()} face at {_fmt(f.center())}"))
        # group cylinder faces that share an axis line and radius (a hole split in two faces is one feature)
        for c in self.cyls:
            c.group = [d for d in self.cyls if d.axis == c.axis and d.r == c.r
                       and (d.center - c.center).length < 1e-3]
        for e in solid.edges():
            if e.geom_type == GeomType.LINE:
                d = e.end_point() - e.start_point()
                self.lines.append(EdgeRef("edge", e, f"edge at {_fmt(e.center())}", dir_axis=principal(d),
                                          p=e.center()))

    # -- selection
    def _pick(self, cands, sel: Sel, key):
        if not cands:
            raise SelectError(f"{sel!r}: the solid has no such feature")
        pt = Vertex(*sel.near)
        ds = sorted(((c.shape.distance_to(pt), i) for i, c in enumerate(cands)), key=lambda t: t[0])
        best_d, i = ds[0]
        if best_d > sel.tol:
            raise SelectError(f"{sel!r}: no match (nearest {cands[i].desc} is {best_d:.3f} mm away, "
                              f"limit {sel.tol})")
        best = cands[i]
        for d, j in ds[1:]:
            if d - best_d > 1e-6:
                break
            if key(cands[j]) != key(best):
                raise SelectError(f"{sel!r}: several matches ({best.desc}; {cands[j].desc})")
        return best

    def resolve(self, sel: Sel) -> Ref:
        if sel.kind == "plane":
            return self._pick([p for p in self.planes if p.axis == sel.axis], sel, lambda r: r.at)
        if sel.kind in ("cyl", "ext"):
            c = self._pick(self.cyls, sel, lambda r: (r.axis, r.r, tuple(round(v, 3) for v in r.center)))
            return c.ext(sel.side) if sel.kind == "ext" else c
        if sel.kind == "edge":
            return self._pick(self.lines, sel, lambda r: tuple(round(v, 3) for v in r.p))
        if sel.kind == "face":
            allf = self.planes + self.cyls + self.oblique + self.other
            return self._pick(allf, sel, lambda r: id(r.shape))
        raise SelectError(f"unknown selector {sel!r}")

    # -- what has to be located on the drawing (check 2)
    def required(self):
        """(nodes, radii, freeform): nodes = {axis: {coord: [descriptions]}} of positions that must be tied
        together by dimensions; radii = cylinder groups that need a size; freeform = faces that must be
        declared derived (slanted faces, cones, splines, cylinders on a slanted axis)."""
        nodes = {a: {} for a in AXES}
        for p in self.planes:
            nodes[p.axis].setdefault(p.at, []).append(p.desc)
        radii, seen = [], set()
        for c in self.cyls:
            if c.axis is None:
                continue
            key = (c.axis, c.r, tuple(round(v, 3) for v in c.center))
            if key in seen:
                continue
            seen.add(key)
            radii.append(c)
            for a, v in c.nodes().items():
                nodes[a].setdefault(v, []).append(f"centre of {c.desc}")
        # where a slanted flat face starts on a principal plane, that corner must be located
        for o in self.oblique:
            for e in o.shape.edges():
                if e.geom_type != GeomType.LINE:
                    continue
                da = principal(e.end_point() - e.start_point())
                if not da or not any(q.axis != da and abs(coord(e.center(), q.axis) - q.at) < 1e-4
                                     and e.distance_to(q.shape) < 1e-6 for q in self.planes):
                    continue               # only where it meets a square face; tangent edges are derived
                for a in AXES:
                    if a != da:
                        v = coord(e.center(), a)
                        nodes[a].setdefault(v, []).append(f"corner where the {o.desc} starts")
        freeform = self.oblique + self.other + [c for c in self.cyls if c.axis is None]
        return nodes, radii, freeform


def _fmt(v):
    return "(" + ", ".join(f"{round(x, 2):g}" for x in tuple(v)) + ")"


def volume(shape) -> float:
    """Volume of all solids (build123d's Compound.volume skips nested compounds)."""
    return sum(s.volume for s in shape.solids())


def angle_deg(a, b) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, Vector(a).normalized().dot(Vector(b).normalized())))))
