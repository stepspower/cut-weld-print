"""Orthographic views by exact hidden-line removal (OpenCASCADE HLRBRep_Algo via build123d).

A view is a frame (u = p.X, v = p.Y in model mm) plus visible and hidden polylines in that frame. The same frame
maps feature positions for dimensions, so a dimension and the line it measures always agree.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from build123d import GeomType, Vector
from OCP.BRepTools import BRepTools

from .geom import cyl_info

# name: (direction from the part towards the viewer, up). X of the frame = up x direction (right-handed).
STD = {
    "front":  ((0, -1, 0), (0, 0, 1)),
    "rear":   ((0, 1, 0), (0, 0, 1)),
    "top":    ((0, 0, 1), (0, 1, 0)),
    "bottom": ((0, 0, -1), (0, -1, 0)),
    "left":   ((-1, 0, 0), (0, 0, 1)),     # seen from the left
    "right":  ((1, 0, 0), (0, 0, 1)),      # seen from the right
    "iso":    ((1, -1, 1), (0, 0, 1)),
}
# where each view sits relative to the front view: (column, row); row +1 = above
FIRST_ANGLE = {"front": (0, 0), "left": (1, 0), "right": (-1, 0), "top": (0, -1), "bottom": (0, 1), "rear": (2, 0)}
THIRD_ANGLE = {"front": (0, 0), "left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1), "rear": (2, 0)}


@dataclass
class View:
    name: str
    N: Vector
    X: Vector
    Y: Vector
    visible: list = field(default_factory=list)    # list of (k, 2) arrays, frame mm
    hidden: list = field(default_factory=list)
    circles: list = field(default_factory=list)    # (u, v, r) of cylinders seen end-on (for centre marks)
    thin: list = field(default_factory=list)       # extra thin lines (engraving on a laser part), frame mm

    def uv(self, p):
        p = Vector(p)
        return np.array([p.dot(self.X), p.dot(self.Y)])

    def bbox(self):
        pts = np.vstack(self.visible + self.hidden) if (self.visible or self.hidden) else np.zeros((1, 2))
        return pts.min(0), pts.max(0)

    def shape_box(self, shape):
        """2D box of a face or edge in this view."""
        pts = np.array([self.uv(q) for e in shape.edges() for q in _sample(e)])
        return pts.min(0), pts.max(0)


def _sample(edge, step=0.5):
    if edge.geom_type == GeomType.LINE:
        return [edge.position_at(0), edge.position_at(1)]
    n = max(8, min(400, int(edge.length / step)))
    return [edge.position_at(t) for t in np.linspace(0, 1, n + 1)]


def frame(name):
    n, up = STD[name]
    N = Vector(n).normalized()
    Y = Vector(up)
    Y = (Y - N * Y.dot(N)).normalized()
    X = Y.cross(N).normalized()
    return N, X, Y


def project(solid, name, hidden=True, D=10000.0) -> View:
    N, X, Y = frame(name)
    vis, hid = solid.project_to_viewport(tuple(N * D), viewport_up=tuple(Y), look_at=(0, 0, 0))
    v = View(name, N, X, Y)
    # the HLR output lies in the projector frame (x along X, y along Y, origin on the line of sight)
    v.visible = [np.array([[q.X, q.Y] for q in _sample(e)]) for e in vis]
    v.hidden = [np.array([[q.X, q.Y] for q in _sample(e)]) for e in hid] if hidden else []
    spans = {}
    for f in solid.faces():
        if f.geom_type == GeomType.CYLINDER:
            pos, direction, radius = cyl_info(f)
            if abs(direction.normalized().dot(N)) > 1 - 1e-6:
                u, w = v.uv(pos)
                c = (round(u, 4), round(w, 4), round(radius, 4))
                umin, umax, _v0, _v1 = BRepTools.UVBounds_s(f.wrapped)
                spans[c] = spans.get(c, 0.0) + (umax - umin)
    v.circles = [(*c, sp) for c, sp in spans.items()]
    return v


def check_frame(solid, v: View, tol=1e-3):
    """Verify that the HLR output and the frame agree (they must for dimensions to land on the lines)."""
    lo, hi = v.bbox()
    pts = np.array([v.uv(q) for q in solid.vertices()]) if solid.vertices() else None
    if pts is None:
        return True
    return bool((pts.min(0) >= lo - 0.05).all() and (pts.max(0) <= hi + 0.05).all())


def angle(p0, p1):
    return math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0]))
