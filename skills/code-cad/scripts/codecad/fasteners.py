"""Bolts, nuts and washers as solids, from the sourced tables in assets/fasteners.toml.

    hw = Bolt("M12", at=(75, 0, 125), axis=(0, 1, 0), on=back)          # head + washer on back's face at `at`
    hw = Bolt("M8", at=..., axis=..., on=a, length=30, nut_at=20)        # through a stack 20 thick, with a nut

`at` is where the washer (or the head) bears on the plate `on`; `axis` points from the head into the material.
Return a list of these as the third item from build(p) (with or next to Keep). make then:
- puts the head, washer, shank and nut in the STEP as named solids and in the parts list (hardware);
- checks that they keep clear of every other plate (head and washer by `min`, the shank and nut by 0);
- checks the hole in `on` against ISO 273 and that the washer does not overhang the plate's edge;
- with tool=True also checks that a socket fits over the head (one maker's socket, unverified sizes).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from build123d import Cylinder, Location, Plane, RegularPolygon, Vector, extrude

from .api import Keep
from .data import load_toml


def table(house=None):
    t, _p = load_toml("fasteners.toml", house)
    return t


def row(size, house=None):
    t = table(house)
    size = str(size).strip().upper()
    if size not in t["sizes"]:
        raise ValueError(f"fastener size {size!r} not in fasteners.toml ({', '.join(t['sizes'])})")
    i = t["sizes"].index(size)
    out = {"d": t["d"][i]}
    for k, v in t.items():
        if isinstance(v, dict):
            out[k] = {kk: (vv[i] if isinstance(vv, list) and kk != "one_source" else vv) for kk, vv in v.items()}
    return out


@dataclass
class Bolt:
    size: str
    at: tuple
    axis: tuple
    on: object = None                   # the plate the washer/head bears on
    length: float | None = None         # shank length under the head; None = head and washer only
    nut_at: float | None = None         # distance from `at` (along axis) to where the nut's washer bears
    washer: bool = True
    nut_washer: bool = True
    kind: str = "hex"                   # hex (ISO 4017) | socket (ISO 4762)
    min: float = 3.0                    # clearance the head and washer need to every other plate
    tool: bool = False                  # check a socket fits over the head
    name: str = ""
    house: object = None
    # filled
    solids: list = field(default_factory=list)
    keeps: list = field(default_factory=list)
    bom: list = field(default_factory=list)
    data: dict = field(default_factory=dict)
    length_check: tuple | None = None
    nut_seat: object = None
    notes: list = field(default_factory=list)

    def __post_init__(self):
        self.size = str(self.size).strip().upper()
        r = self.data = row(self.size, self.house)
        if self.on is None:
            raise ValueError("Bolt(on=...): name the plate the head (or its washer) bears on")
        if self.kind not in ("hex", "socket"):
            raise ValueError(f"Bolt(kind={self.kind!r}): use 'hex' (ISO 4017) or 'socket' (ISO 4762)")
        if Vector(*self.axis).length < 1e-9:
            raise ValueError("Bolt(axis=...): the axis has no length")
        if self.length is not None and self.length <= 0:
            raise ValueError(f"Bolt(length={self.length}): give the shank length under the head, or None")
        if self.nut_at is not None and self.length is None:
            raise ValueError("Bolt(nut_at=...) needs length= (the shank must reach the nut)")
        self.notes = []
        ax = Vector(*self.axis).normalized()
        ref = Vector(1, 0, 0) if abs(ax.X) < 0.9 else Vector(0, 1, 0)
        xd = (ref - ax * ref.dot(ax)).normalized()
        pl = Plane(origin=tuple(self.at), x_dir=(xd.X, xd.Y, xd.Z), z_dir=(ax.X, ax.Y, ax.Z))
        L = Location(pl)
        nm = self.name or f"{self.size} at ({', '.join(f'{c:g}' for c in self.at)})"
        z = 0.0                                                # build towards -z (the head side)
        if self.washer:
            w = r["washer"]
            body = extrude(Location((0, 0, -w["h_max"])) * _ring(w["d2_max"], w["d1_min"]), w["h_max"])
            self.solids.append((f"{self.size} washer {w['standard']}", L * body))
            z -= w["h_max"]
        if self.kind == "hex":
            h = r["hex_head"]
            head = extrude(Location((0, 0, z - h["k_max"])) * RegularPolygon(h["s_max"] / math.sqrt(3), 6),
                           h["k_max"])
            hk, std = h["k_max"], h["standard"]
        else:
            h = r["socket_head"]
            head = Location((0, 0, z - h["k_max"])) * Cylinder(h["dk_max"] / 2, h["k_max"],
                                                              align=(_C, _C, _MIN))
            hk, std = h["k_max"], h["standard"]
        top = z - hk
        under_head = z
        self.solids.append((f"{self.size} {'hex' if self.kind == 'hex' else 'socket'} head {std}", L * head))
        keep_body = L * head
        if self.washer:
            keep_body = keep_body + self.solids[0][1]
        self.keeps.append(Keep(f"{nm}: head and washer", keep_body, on=self.on, min=self.min,
                               source=f"{std} / ISO 7089 maxima from fasteners.toml"))
        desc = f"{self.size} {'hex bolt' if self.kind == 'hex' else 'socket head cap screw'} {std}"
        if self.length is not None:
            shank = Location((0, 0, under_head)) * Cylinder(r["d"] / 2, self.length, align=(_C, _C, _MIN))
            self.solids.append((f"{self.size}x{self.length:g} shank", L * shank))
            self.keeps.append(Keep(f"{nm}: shank", L * shank, on=None, min=0.0, source="nominal diameter"))
            desc = f"{self.size}x{self.length:g} " + desc.split(" ", 1)[1]
            if self.nut_at is not None:
                zn = self.nut_at
                if self.nut_washer:
                    w = r["washer"]
                    nw = extrude(Location((0, 0, zn)) * _ring(w["d2_max"], w["d1_min"]), w["h_max"])
                    self.solids.append((f"{self.size} washer {w['standard']}", L * nw))
                    self.keeps.append(Keep(f"{nm}: nut-side washer", L * nw, on=None, min=0.0, source=w["standard"]))
                    zn += w["h_max"]
                self.nut_seat = Vector(*self.at) + ax * self.nut_at       # where the nut side bears (world)
                n = r["nut"]
                nut = extrude(Location((0, 0, zn)) * RegularPolygon(n["s_max"] / math.sqrt(3), 6), n["m_max"])
                self.solids.append((f"{self.size} nut {n['standard']}", L * nut))
                self.keeps.append(Keep(f"{nm}: nut", L * nut, on=None, min=0.0, source=n["standard"]))
                end = under_head + self.length
                beyond = end - zn - n["m_max"]
                self.length_check = ("FAIL" if beyond < 0 else "PASS",
                                     f"{self.size}x{self.length:g}: " + (f"ends {-beyond:.1f} inside the nut: use a "
                                     "longer bolt" if beyond < 0 else f"{beyond:.1f} beyond the nut (with ISO 7089 "
                                     "and ISO 4032 maxima)"))
        else:
            desc += ", length to suit"
        self.bom.append(desc)
        if self.washer:
            self.bom.append(f"{self.size} washer ISO 7089")
        if self.length is not None and self.nut_at is not None:
            if self.nut_washer:
                self.bom.append(f"{self.size} washer ISO 7089")
            self.bom.append(f"{self.size} nut ISO 4032")
        if self.tool and self.kind != "hex":
            self.notes.append(("WARN", f"{nm}: tool=True checks a socket over a hex head only; a socket head needs "
                                       "a hex key: not checked"))
        if self.tool and self.kind == "hex":
            st = r["socket_tool"]
            depth = min(st["depth"], hk)
            sock = Location((0, 0, top + depth - st["length"])) * Cylinder(st["outer_d"] / 2, st["length"],
                                                                          align=(_C, _C, _MIN))
            self.keeps.append(Keep(f"{nm}: socket {st['tool']} (Ø{st['outer_d']:g})", L * sock, on=None, min=0.0,
                                   source=f"{st['tool']}, unverified: {st['source']}"))
        self.at_v = Vector(*self.at)
        self.ax_v = ax

    def hole_check(self, plates=()):
        """[(result, text)] for the hole in `on` under this bolt, and for what the nut bears on."""
        return list(self.notes) + self._hole() + self._nut_seat(plates)

    def _hole(self):
        from . import weld
        import shapely
        out = []
        p = self.on
        r = self.data
        if p is None or p.face is None:
            return out + [("WARN", f"{self.size} at {tuple(self.at)}: no plate given (on=None): hole not checked")]
        c = p.to_local(tuple(self.at))
        a = Vector(*p.dir_local(tuple(self.ax_v)))
        if abs(abs(a.Z) - 1) > 1e-6:
            return out + [("FAIL", f"{self.size} at {self.at}: the bolt axis is not square to {p.name}")]
        if min(abs(c[2]), abs(c[2] - p.t)) > 0.01:
            return out + [("FAIL", f"{self.size} at {self.at}: `at` is {min(abs(c[2]), abs(c[2] - p.t)):.2f} off the "
                                   f"faces of {p.name}; it must be where the washer or head bears on it")]
        into = (a.Z > 0) == (abs(c[2]) < 0.01)                 # the axis must point into the plate from that face
        if not into:
            out.append(("FAIL", f"{self.size} at {self.at}: the axis points away from {p.name}; it must point from "
                                "the head into the material"))
        poly = weld.face_poly(p.face)
        pt = shapely.Point(c[0], c[1])
        holes = [h for h in poly.interiors if shapely.Polygon(h).contains(pt)]
        if not holes:
            return out + [("FAIL", f"{self.size} at ({c[0]:.1f}, {c[1]:.1f}) on {p.name}: no hole there")]
        hp = shapely.Polygon(holes[0])
        clear_r = pt.distance(hp.exterior)                     # free radius around the bolt axis
        hc = hp.centroid
        dia = 2 * max(math.dist((hc.x, hc.y), q) for q in holes[0].coords)
        round_ = abs(hp.area - math.pi * (dia / 2) ** 2) < 0.01 * hp.area
        off = pt.distance(hc)
        ch = r["clearance_hole"]
        wd = r["washer"]["d2_max"] if self.washer else (r["hex_head"]["s_max"] if self.kind == "hex"
                                                        else r["socket_head"]["dk_max"])
        what = f"washer Ø{wd:g}" if self.washer else ("head" if self.kind == "hex" else "head Ø" + format(wd, "g"))
        if not round_:
            txt = (f"{self.size} in {p.name}: the hole is not round (a slot or other shape); free radius at the bolt "
                   f"{clear_r:.2f} (bolt {r['d'] / 2:g})")
            if clear_r < r["d"] / 2:
                return out + [("FAIL", txt + ": the shank does not pass")]
            span = max(math.dist(q1, q2) for q1 in holes[0].coords for q2 in holes[0].coords)
            sev = "FAIL" if span >= wd else "WARN"
            return out + [(sev, txt + (f"; it is {span:.1f} long, the {what} falls into it" if sev == "FAIL" else
                                       "; check the bearing by hand"))]
        series = "coarse+" if dia > ch["coarse"] + 1e-6 else "coarse" if dia >= ch["coarse"] - 1e-6 else \
            "medium" if dia >= ch["medium"] - 1e-6 else "fine" if dia >= ch["fine"] - 1e-6 else None
        edge = pt.distance(poly.exterior) - wd / 2
        txt = (f"{self.size} in {p.name}: hole Ø{dia:.1f} (ISO 273 fine {ch['fine']:g}, medium {ch['medium']:g}, "
               f"coarse {ch['coarse']:g})" + (f": {series}" if series else ": smaller than fine"))
        sev = "PASS"
        if series is None or clear_r < r["d"] / 2 - 1e-6:
            sev = "FAIL"
            txt += "" if series is None else f"; the bolt is {off:.2f} off centre and the shank does not pass"
        elif off > 0.05:
            sev = "WARN"
            txt += f"; the bolt is {off:.2f} off the hole's centre"
        if series == "coarse+":
            bear = (wd - dia) / 2
            if bear < 0.2 * (wd - r["d"]) / 2:
                sev = "FAIL"
                txt += (f"; larger than coarse and the {what} " + (f"bears only {bear:.1f} wide" if bear > 0 else
                        "falls through it") + ": use a smaller hole or a larger washer")
            elif sev == "PASS":
                sev = "WARN"
                txt += "; larger than coarse: check the bearing or use a larger washer"
        if edge < 0:
            sev = "FAIL" if -edge > wd / 4 else ("WARN" if sev == "PASS" else sev)
            txt += f"; the {what} overhangs the edge by {-edge:.1f}"
        else:
            txt += f"; {what} {edge:.1f} inside the edge"
        out.append((sev, txt))
        return out

    def _nut_seat(self, plates):
        """The nut side must bear on a plate face: at least half the washer's (or nut's) bearing ring on it."""
        from . import weld
        import shapely
        if self.nut_seat is None:
            return []
        r = self.data
        seat = self.nut_seat
        reach = r["washer"]["d2_max"] / 2 if self.nut_washer else r["nut"]["s_max"] / 2
        best, hit = 0.0, []
        for q in plates:
            lc = q.to_local((seat.X, seat.Y, seat.Z))
            if min(abs(lc[2]), abs(lc[2] - q.t)) > 0.01:
                continue
            ring = shapely.Point(lc[0], lc[1]).buffer(reach).difference(shapely.Point(lc[0], lc[1]).buffer(r["d"] / 2))
            share = ring.intersection(weld.face_poly(q.face)).area / ring.area
            if share > 1e-6:
                hit.append(f"{q.name} {100 * share:.0f} %")
            best = max(best, share)
        if best >= 0.5:
            return [("PASS", f"{self.size}: the nut side bears on {', '.join(hit)} of its ring ({self.nut_at:g} from "
                             "the head side)")]
        return [("FAIL", f"{self.size}: at nut_at={self.nut_at:g} " + (f"only {', '.join(hit)} of the bearing ring "
                         "is on a plate" if hit else "there is nothing to bear on") +
                 " (the far face of the clamped plates should be there, under at least half the ring)")]


from build123d import Align as _A  # noqa: E402

_C, _MIN = _A.CENTER, _A.MIN


def _ring(D, d):
    from build123d import Circle
    return Circle(D / 2) - Circle(d / 2)
