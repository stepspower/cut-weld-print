"""Printed parts: export STL and 3MF in print orientation, then check the written files and the solid (check 7)."""
from __future__ import annotations

import math
import re
import struct
import zipfile

import numpy as np
from build123d import Mesher, Pos, Rot, Vertex, export_stl
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

from .geom import volume

DOWN = {"-z": Rot(0, 0, 0), "+z": Rot(180, 0, 0), "-y": Rot(90, 0, 0), "+y": Rot(-90, 0, 0),
        "-x": Rot(0, -90, 0), "+x": Rot(0, 90, 0)}


def orient(solid, down: str):
    """Rotate so the named model face lies on the bed (z = 0) and move the part to x, y >= 0."""
    if down not in DOWN:
        raise ValueError(f"print_down must be one of {', '.join(DOWN)}")
    s = DOWN[down] * solid
    bb = s.bounding_box()
    return Pos(-bb.min.X, -bb.min.Y, -bb.min.Z) * s


def read_stl(path):
    data = path.read_bytes()
    n = struct.unpack_from("<I", data, 80)[0]
    rec = np.frombuffer(data, dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]), count=n, offset=84)
    return rec["v"].reshape(-1, 3).astype(float), np.arange(3 * n).reshape(-1, 3), None


def read_3mf(path):
    xml = zipfile.ZipFile(path).read("3D/3dmodel.model").decode()
    unit = re.search(r'<model[^>]*unit="([^"]+)"', xml)
    vs = np.array(re.findall(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"', xml), float)
    ts = np.array(re.findall(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"', xml), int)
    return vs, ts, (unit.group(1) if unit else None)


def mesh_facts(verts, tris):
    v, inv = np.unique(np.round(verts, 5), axis=0, return_inverse=True)
    t = inv.reshape(-1)[tris]
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    _, counts = np.unique(e, axis=0, return_counts=True)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    vol = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1) / 2
    with np.errstate(invalid="ignore", divide="ignore"):
        nz = n[:, 2] / np.linalg.norm(n, axis=1)
    return dict(triangles=len(t), open_edges=int((counts != 2).sum()), volume=vol, lo=v.min(0), hi=v.max(0),
                nz=nz, area=area, zmax_tri=np.maximum(np.maximum(a[:, 2], b[:, 2]), c[:, 2]))


def min_wall(solid, n=6):
    """Smallest thickness measured along the inward normal from sample points on every face (mm, where, samples).
    Points of the untrimmed surface that fall outside the face are skipped."""
    ix = IntCurvesFace_ShapeIntersector()
    ix.Load(solid.wrapped, 1e-6)
    best, where, count = math.inf, None, 0
    for f in solid.faces():
        nu = 4 * n if f.geom_type.name in ("CYLINDER", "CONE", "TORUS", "SPHERE") else n   # round faces: finer
        for i in range(nu):
            for j in range(n):
                p = f.position_at((i + 0.5) / nu, (j + 0.5) / n)
                if f.distance_to(Vertex(p.X, p.Y, p.Z)) > 1e-5:
                    continue
                nrm = f.normal_at(p)
                if not solid.is_inside(p - nrm * 0.01):
                    nrm = -nrm
                ix.Perform(gp_Lin(gp_Pnt(p.X, p.Y, p.Z), gp_Dir(-nrm.X, -nrm.Y, -nrm.Z)), 0.02, 1e6)
                ws = [ix.WParameter(k) for k in range(1, ix.NbPnt() + 1)]
                if not ws:
                    continue
                count += 1
                if min(ws) < best:
                    best, where = min(ws), (round(p.X, 2), round(p.Y, 2), round(p.Z, 2))
    return best, where, count


def export_and_check(solid, part, stem, profile):
    """Write <stem>.stl and <stem>.3mf in print orientation; returns (checks, files, facts)."""
    rules = profile.get("rules", {})
    checks = []
    printed = orient(solid, part.print_down)
    BRepTools.Clean_s(printed.wrapped)                        # drop cached triangulations (finer ones linger)
    stl, mf = stem.with_suffix(".stl"), stem.with_suffix(".3mf")
    export_stl(printed, stl, tolerance=0.01, angular_tolerance=0.2)
    m = Mesher()
    m.add_shape(printed, linear_deflection=0.01, angular_deflection=0.2, part_number=part.number)
    m.write(mf)
    V = volume(solid)
    bb = printed.bounding_box()
    size = np.array([bb.size.X, bb.size.Y, bb.size.Z])
    facts = {}
    for path, reader in ((stl, read_stl), (mf, read_3mf)):
        verts, tris, unit = reader(path)
        f = mesh_facts(verts, tris)
        facts[path.suffix] = f
        dv = 100 * (f["volume"] / V - 1)
        dsz = np.abs((f["hi"] - f["lo"]) - size).max()
        ok = f["open_edges"] == 0 and abs(dv) < 0.5 and dsz < 0.05 and (unit in (None, "millimeter"))
        checks.append(("7", f"{path.suffix[1:].upper()} file", "PASS" if ok else "FAIL",
                       f"{f['triangles']} triangles, open edges {f['open_edges']}, volume {dv:+.3f} % of the solid, "
                       f"size off by {dsz:.3f} mm" + (f", unit {unit}" if unit else "")))
    f = facts[".stl"]
    bed = rules.get("bed")
    if bed:
        bx, by, bz = bed["value"]                      # x, y of the bed and the build height
        sz = f["hi"] - f["lo"]                         # the STL as it lies on the bed (z up)
        fits = sz[2] <= bz + 1e-6 and all(a <= b + 1e-6 for a, b in zip(sorted(sz[:2]), sorted((bx, by))))
        checks.append(("7", "fits the bed", _st(fits, bed),
                       f"{' x '.join(f'{x:.1f}' for x in sz)} mm (x y z, as printed) on a "
                       f"{bx:g} x {by:g} bed, {bz:g} high ({_src(bed)})"))
    ov = rules.get("overhang_max")
    if ov:
        lim = -math.sin(math.radians(ov["value"]))
        on_bed = f["zmax_tri"] < f["lo"][2] + 0.05
        bad = (f["nz"] < lim - 1e-6) & ~on_bed
        area = float(f["area"][bad].sum())
        checks.append(("7", "overhangs", _st(area < 1.0, ov),
                       f"{area:.1f} mm² faces downwards steeper than {ov['value']:g}° from vertical, off the bed, "
                       f"printed {part.print_down} down ({_src(ov)})"))
    mw = rules.get("min_wall")
    if mw:
        t, where, count = min_wall(solid)
        if count == 0:
            checks.append(("7", "min wall", "FAIL", "could not be measured (no sample point hit the solid)"))
        else:
            checks.append(("7", "min wall", _st(t >= mw["value"] - 1e-6, mw),
                           f"thinnest {t:.2f} mm along the face normals ({count} samples; a sampled value, may read a few % "
                           f"high), at {where}; "
                           f"limit {mw['value']:g} ({_src(mw)})"))
    checks.append(("7", "print orientation stated", "PASS" if part.print_why else "FAIL",
                   f"{part.print_down} down: {part.print_why or 'no reason given (Part.print_why)'}"))
    return checks, [stl, mf], facts


def _st(ok, rule):
    return "PASS" if ok else ("FAIL" if rule.get("verified") else "WARN")


def _src(rule):
    return ("verified: " if rule.get("verified") else "unverified: ") + rule.get("source", "no source")
