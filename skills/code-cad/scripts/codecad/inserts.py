"""Heat-set threaded inserts in printed parts, from the sourced table in assets/inserts.toml.

    H = insert_hole("M3")                       # the hole for one insert type (ruthex by default)
    P = Params(..., ins_d=H.d, ins_depth=H.depth)   # its sizes as parameters, for the drawing
    ins = [Insert("M3", at=(x, y, top), axis=(0, 0, -1), mate_hole=p.lid_hole) for x, y in corners]
    for i in ins: body -= i.hole                # build(p) cuts the holes and returns (body, ins)

`at` is the centre of the hole's mouth on the surface; `axis` points into the material. The hole is the maker's
finished diameter + the printer profile's `insert_hole_offset` (printed holes come out small), as deep as the maker's
minimum blind depth unless `depth=` or `through=True`. make then checks for each insert: the hole is there, straight
and of that size; it is deep enough; the wall around it is at least the maker's minimum over the insert's length;
a mating clearance hole (mate_hole=) is wider than the screw and narrower than the insert's pilot. It adds a note
on the drawing and the insert as a bought-in part. Rows marked unverified only WARN.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from build123d import Cylinder, Location, Plane, Vector
from build123d import Align as _A

from .data import ASSETS, load_profile

_CTX = {"offset": None, "rule": None, "house": None, "used": False}


def use(profile=None, house=None):
    """Called by make before build(): the printer profile gives the hole allowance; the house may add rows."""
    _CTX["house"] = house
    if profile is None:
        _CTX.update(offset=None, rule=None, used=False)
        return
    _CTX["rule"] = profile.get("rules", {}).get("insert_hole_offset")
    _CTX["offset"] = (_CTX["rule"] or {}).get("value", 0.0)


def _offset():
    _CTX["used"] = True
    if _CTX["offset"] is None:                          # part.py imported outside make: the generic profile
        prof, _p = load_profile("fdm-generic")
        use(prof, _CTX["house"])
    return _CTX["offset"]


def table(house=None):
    import pathlib
    import tomllib
    t = tomllib.loads((ASSETS / "inserts.toml").read_text(encoding="utf-8"))
    h = house if house is not None else _CTX["house"]
    hp = pathlib.Path(h) / "inserts.toml" if h else None
    if hp and hp.exists():                              # house rows are merged over the shipped ones
        ht = tomllib.loads(hp.read_text(encoding="utf-8"))
        for k, v in ht.items():
            if isinstance(v, dict) and isinstance(t.get(k), dict):
                types = {**t[k].get("types", {}), **v.get("types", {})}
                t[k] = {**t[k], **v, "types": types}
            else:
                t[k] = v
    return t


@dataclass
class InsertHole:
    size: str
    maker: str
    article: str
    od: float
    pilot: float | None
    length: float
    hole: float                     # maker's finished hole
    depth: float                    # maker's minimum blind depth
    wall: float
    verified: bool
    source: str
    state: str                      # for the bought-in record
    offset: float                   # print allowance added in the model
    maker_name: str = ""

    @property
    def d(self):
        """Hole diameter in the model: maker's hole + the profile's allowance."""
        return round(self.hole + self.offset, 3)

    @property
    def thread(self):
        return float(self.size.split()[0][1:])


def insert_hole(size="M3", maker=None, house=None) -> InsertHole:
    t = table(house)
    maker = (maker or t.get("default_maker", "ruthex")).lower().replace(" ", "")
    if maker not in t or not isinstance(t[maker], dict):
        raise ValueError(f"insert maker {maker!r} not in inserts.toml (have: "
                         f"{', '.join(k for k, v in t.items() if isinstance(v, dict))})")
    types = t[maker].get("types", {})
    key = " ".join(str(size).split())
    key = key[0].upper() + key[1:].lower() if key else key
    if key not in types:
        raise ValueError(f"insert {key!r} not in inserts.toml for {maker} (have: {', '.join(types)})")
    r = types[key]
    state = r.get("state") or ("maker data" if r.get("verified") else "open")
    return InsertHole(size=key, maker=maker, article=r.get("article", key), od=r["od"], pilot=r.get("pilot"),
                      length=r["length"], hole=r["hole"], depth=r.get("depth", r["length"] + 1), wall=r["wall"],
                      verified=bool(r.get("verified")), source=r.get("source", ""), state=state,
                      offset=_offset(), maker_name=t[maker].get("maker", maker))


@dataclass
class Insert:
    size: str
    at: tuple
    axis: tuple = (0, 0, -1)
    maker: str | None = None
    depth: float | None = None          # None = the maker's minimum blind depth
    through: bool = False
    mate_hole: float | None = None      # Ø of the clearance hole in the part screwed on (checked against the pilot)
    name: str = ""
    house: object = None
    spec: InsertHole = field(init=False)
    hole: object = field(init=False)    # the solid to subtract

    def __post_init__(self):
        self.spec = insert_hole(self.size, self.maker, self.house)
        if Vector(*self.axis).length < 1e-9:
            raise ValueError("Insert(axis=...): the axis has no length")
        if self.depth is not None and self.depth < self.spec.length:
            raise ValueError(f"Insert(depth={self.depth}): shorter than the insert ({self.spec.length})")
        self.ax = Vector(*self.axis).normalized()
        ref = Vector(1, 0, 0) if abs(self.ax.X) < 0.9 else Vector(0, 1, 0)
        xd = (ref - self.ax * ref.dot(self.ax)).normalized()
        self.loc = Location(Plane(origin=tuple(self.at), x_dir=(xd.X, xd.Y, xd.Z),
                                  z_dir=(self.ax.X, self.ax.Y, self.ax.Z)))
        lead = 0.5                                       # starts a little outside the surface: no coplanar faces
        deep = 1000.0 if self.through else (self.depth or self.spec.depth)
        self.hole = self.loc * (Location((0, 0, -lead)) *
                                Cylinder(self.spec.d / 2, deep + lead, align=(_A.CENTER, _A.CENTER, _A.MIN)))
        self.name = self.name or f"{self.spec.size} at ({', '.join(f'{c:g}' for c in self.at)})"

    # ------------------------------------------------------------------ checks
    def check(self, solid):
        """[(result, check, text)] for this insert in the finished solid."""
        s, at, ax, r = self.spec, Vector(*self.at), self.ax, self.spec.d / 2
        sev = "FAIL" if s.verified else "WARN"
        out = []
        tag = f"{self.name} ({s.maker} {s.article})"
        if solid.is_inside(at - ax * 0.05) or not solid.is_inside(at + ax * 0.3 + self._perp() * (r + 0.3)):
            out.append((sev, "insert hole mouth", f"{tag}: `at` is not where the hole opens on the surface"))
        # the hole: a cylinder face of radius r on this axis, and no cone
        cyl, cone = None, False
        for f in solid.faces():
            gt = f.geom_type.name
            if gt not in ("CYLINDER", "CONE"):
                continue
            try:
                a = f.axis_of_rotation
            except Exception:
                continue
            if abs(abs(a.direction.dot(ax)) - 1) > 1e-4:
                continue
            p = a.position
            off = (at - p) - a.direction * (at - p).dot(a.direction)
            if off.length > 0.05:
                continue
            if gt == "CONE":
                cone = True
            elif abs(_radius(f) - r) < 0.01:
                cyl = f
        if cyl is None:
            out.append((sev, "insert hole", f"{tag}: no straight hole Ø{s.d:g} on this axis"
                        + (" (a tapered hole was found: inserts want a straight hole)" if cone else "")))
        else:
            out.append(("PASS", "insert hole", f"{tag}: straight hole Ø{s.d:g} = maker's Ø{s.hole:g} "
                        f"+ {s.offset:g} print allowance"))
        # depth: clear along the axis
        need = s.length if self.through else max(s.depth, self.depth or 0)
        t, step = 0.05, 0.1
        while t < need + 0.05 and not solid.is_inside(at + ax * t):
            t += step
        clear = min(t, need + 0.05)
        if clear < need - 0.01:
            out.append((sev, "insert hole depth", f"{tag}: clear to {clear:.1f}, the maker asks at least {need:g} "
                        f"({'insert length' if self.through else 'blind: insert ' + format(s.length, 'g') + ' + 1'})"))
        else:
            out.append(("PASS", "insert hole depth", f"{tag}: clear ≥ {need:g} "
                        f"({'through' if self.through else 'blind, maker minimum ' + format(s.depth, 'g')})"))
        # wall: material all round, out to the maker's minimum wall, over the insert's length
        worst, where = None, None
        e1 = self._perp()
        e2 = ax.cross(e1)
        n_z = max(4, int(s.length / 0.75))
        for k in range(n_z):
            z = 0.1 + k * (s.length - 0.2) / (n_z - 1)
            for rr in [r + 0.1 + 0.25 * i for i in range(int((s.wall - 0.1) / 0.25) + 1)] + [r + s.wall]:
                for j in range(72):
                    ang = 2 * math.pi * j / 72
                    q = at + ax * z + (e1 * math.cos(ang) + e2 * math.sin(ang)) * rr
                    if not solid.is_inside(q):
                        if worst is None or rr - r < worst:
                            worst, where = rr - r, (z, q)
                        break
        if worst is None:
            out.append(("PASS", "insert wall", f"{tag}: material all round to the maker's minimum wall {s.wall:g} "
                        f"over the insert length {s.length:g}"))
        else:
            z, q = where
            out.append((sev, "insert wall", f"{tag}: the wall gives out {worst:.2f} from the hole at {z:.1f} "
                        f"deep, towards ({q.X:.1f}, {q.Y:.1f}, {q.Z:.1f}); the maker asks at least {s.wall:g}: "
                        "add a boss or move the insert"))
        if self.mate_hole is not None:
            pilot = s.pilot if s.pilot is not None else s.hole - 0.2
            ok = s.thread < self.mate_hole < pilot
            out.append(("PASS" if ok else sev, "insert mating hole",
                        f"{tag}: clearance hole Ø{self.mate_hole:g} in the part screwed on: "
                        + (f"wider than the M{s.thread:g} screw and narrower than the insert's pilot Ø{pilot:g}"
                           if ok else f"must be wider than M{s.thread:g} and narrower than the pilot Ø{pilot:g}, or "
                           "the screw pulls the insert out (SPIROL design guide)")
                        + ("" if s.pilot is not None else " (pilot not published: hole - 0.2 used)")))
        if not s.verified:
            out.append(("WARN", "insert data", f"{tag}: unverified row ({s.source})"))
        return out

    def _perp(self):
        ref = Vector(1, 0, 0) if abs(self.ax.X) < 0.9 else Vector(0, 1, 0)
        return (ref - self.ax * ref.dot(self.ax)).normalized()


def _radius(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    try:
        return BRepAdaptor_Surface(face.wrapped).Cylinder().Radius()
    except Exception:
        return -1.0


def notes_and_bought(inserts):
    """Drawing notes (one per insert type) and Bought records for a list of Inserts."""
    from .api import Bought
    groups = {}
    for i in inserts:
        groups.setdefault((i.spec.maker, i.spec.size, i.through, i.depth), []).append(i)
    notes, bought = [], []
    for (_m, _s, through, depth), g in groups.items():
        s = g[0].spec
        deep = "through" if through else f"depth {depth or s.depth:g}"
        notes.append(f"{len(g)}x heat-set insert {s.article} ({s.maker_name.split(',')[0]}; {s.size}, Ø{s.od:g} x "
                     f"{s.length:g}): hole Ø{s.d:g} in the model = maker's Ø{s.hole:g} + {s.offset:g} print "
                     f"allowance, {deep}. Press in with a soldering iron and insert tip, flush with the surface.")
        bought.append(Bought(name=f"heat-set insert {s.article}, {len(g)} per part", url=s.source,
                             used=f"hole Ø{s.hole:g} (maker), Ø{s.d:g} modelled; depth min {s.depth:g}; wall min "
                                  f"{s.wall:g}", state=s.state))
    return notes, bought


def allowance_check():
    """One line on the print allowance used (WARN while the profile's value is unverified)."""
    rule = _CTX["rule"]
    if not _CTX["used"]:
        return []
    if not rule:
        return [("WARN", "insert print allowance", "the printer profile has no insert_hole_offset: holes are the "
                 "maker's finished size, which prints small")]
    ok = rule.get("verified")
    return [("PASS" if ok else "WARN", "insert print allowance",
             f"+{rule['value']:g} on the maker's hole ({'verified' if ok else 'unverified'}: {rule['source']})")]
