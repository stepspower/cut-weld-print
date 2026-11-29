"""What a part.py uses: Params, Part, F (selectors) and the drawing spec passed to drawing(d, p)."""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field

from .geom import F, Sel  # noqa: F401  (re-exported)


class Params:
    """Named sizes of a part. Every size in build() must come from here (an untracked number fails check 2b).
    Access is recorded so unused parameters can be reported."""

    def __init__(self, **values):
        object.__setattr__(self, "_v", dict(values))
        object.__setattr__(self, "_used", set())

    def __getattr__(self, k):
        v = object.__getattribute__(self, "_v")
        if k not in v:
            raise AttributeError(f"no parameter {k!r} (have: {', '.join(v)})")
        object.__getattribute__(self, "_used").add(k)
        return v[k]

    def __setattr__(self, k, val):
        raise AttributeError("Params are read-only; use derive() for computed sizes")

    def derive(self, **fns):
        """Computed sizes, e.g. P.derive(inner=lambda p: p.board + 2 * p.clearance)."""
        for k, f in fns.items():
            self._v[k] = f(self)
        return self

    def replace(self, **values) -> "Params":
        q = Params(**self._v)
        q._v.update(values)
        return q

    def items(self):
        return self._v.items()

    def unused(self):
        return sorted(set(self._v) - self._used)


@dataclass
class Part:
    name: str
    number: str = "DRAFT-001"
    rev: str = "A"
    qty: int = 1
    material: str = "PLA"               # a key of assets/materials.toml
    process: str = "fdm"                # fdm (printed) | laser (flat plate cut from sheet)
    profile: str | None = None          # a file in assets/profiles/ (or the house folder); None = fdm-generic or
                                        # laser-generic by process
    thickness: float | None = None      # laser: plate thickness in mm (build() returns the flat profile)
    print_down: str = "-z"              # which face of the model lies on the bed: -x +x -y +y -z +z
    print_why: str = ""                 # why this orientation (goes on the drawing)
    projection: str = "first"           # first | third
    sheet: str | None = None            # A4 | A3 | A2; None = choose
    scale: str | None = None            # e.g. "2:1"; None = choose
    author: str = ""
    date: str = field(default_factory=lambda: _dt.date.today().isoformat())
    assumptions: list = field(default_factory=list)
    bought: list = field(default_factory=list)   # Bought records (release is refused while one is "open")


@dataclass
class Bought:
    """A bought-in part whose dimensions the design relies on. state: "open" (not confirmed: release refused),
    "maker data" (read from the maker's page at url), "measured" (measured on a sample), "accepted" (accepted as is,
    test on the first parts)."""
    name: str
    url: str = ""
    used: str = ""                      # which dimensions the design uses, e.g. "flange 85.7 sq, 4x D5.5 on 69.5"
    state: str = "open"


@dataclass
class Assembly:
    """A weldment of laser-cut plates: build(p) returns (plates, joints) or (plates, joints, keeps)."""
    name: str
    number: str = "DRAFT-100"
    rev: str = "A"
    qty: int = 1                        # assemblies to make (part quantities are multiplied by it)
    profile: str | None = None          # fabricator profile for every plate; None = laser-generic
    weld: str = "Fillet welds a4 all round the joints."
    weld_a: float = 4.0                 # fillet throat a (mm), for the ISO 5817 root-gap check
    weld_level: str = "C"               # ISO 5817 quality level B, C or D
    mark: str | None = ""               # engraved item code prefix: "" = the number, None = no engraving
    mark_h: float = 10.0                # engraving text height (mm); smaller is tried down to 9 (1.5 mm lines)
    lift_limit: float | None = None     # kg one person may lift; None = the house value, if any
    bought: list = field(default_factory=list)   # Bought records
    projection: str = "first"
    sheet: str | None = None            # for the assembly page
    scale: str | None = None
    author: str = ""
    date: str = field(default_factory=lambda: _dt.date.today().isoformat())
    assumptions: list = field(default_factory=list)


@dataclass
class Keep:
    """A body that must stay clear of the plates (a bolt head, a washer, a tool, a hand): its smallest distance to
    every plate except `on` (the one it sits on) is reported, and FAILs below `min`."""
    name: str
    shape: object
    on: object = None
    min: float = 0.0
    source: str = ""                    # where its size comes from (or "assumed")


@dataclass
class Dim:
    kind: str                 # h | v | dia | rad
    view: str
    a: Sel
    b: Sel | None
    expect: float
    name: str | None = None
    side: str | None = None
    n: int = 1
    angle: float | None = None          # Ø/R leader direction in degrees; None = make picks a clear one
    prefix: str = ""
    suffix: str = ""
    # filled in by the solver
    ra: object = None
    rb: object = None
    axis: str | None = None
    value: float | None = None
    error: str | None = None
    between: list = field(default_factory=list)     # pattern members' positions (n > 1)


@dataclass
class Derived:
    sel: Sel
    why: str
    axes: str | None = None    # e.g. "x" or "xz"; None = all positions of the feature and its size
    values: dict = field(default_factory=dict)
    n: int = 1                 # cylinders: how many of that size it covers
    ref: object = None
    error: str | None = None


@dataclass
class Note:
    text: str
    values: dict = field(default_factory=dict)


class DrawingSpec:
    """Collected by drawing(d, p): views, dimensions, derived declarations and notes."""

    def __init__(self):
        self.view_names = ["front", "top", "left", "iso"]
        self.dims: list[Dim] = []
        self.derivations: list[Derived] = []
        self.notes: list[Note] = []

    def views(self, *names):
        """Orthographic views by name (front, top, left, right, bottom, rear) plus optional 'iso'."""
        self.view_names = list(names)

    def hdim(self, view, a: Sel, b: Sel, expect, name=None, side=None, prefix="", suffix="", n=1):
        """Horizontal distance in a view between two features; measured from the solid, compared to expect.
        side "bottom"/"top"; None = the side nearer the two features.
        n > 1: a pattern of n equal spaces from a to b; expect is one space (the pitch), the label reads
        "3× 80 (=240)", and a matching feature must sit at every pitch in between."""
        self.dims.append(Dim("h", view, a, b, float(expect), name, side, n=n, prefix=prefix, suffix=suffix))

    def vdim(self, view, a: Sel, b: Sel, expect, name=None, side=None, prefix="", suffix="", n=1):
        """Vertical distance in a view between two features. side "left"/"right"; None = the nearer side.
        n as for hdim."""
        self.dims.append(Dim("v", view, a, b, float(expect), name, side, n=n, prefix=prefix, suffix=suffix))

    def dia(self, view, cyl: Sel, expect, name=None, angle=None, n=1):
        """Diameter of a cylinder seen end-on; n > 1 means n equal cylinders ("4x Ø6"), and the count is checked."""
        self.dims.append(Dim("dia", view, cyl, None, float(expect), name, n=n, angle=angle))

    def rad(self, view, cyl: Sel, expect, name=None, angle=None, n=1):
        """Radius of an arc seen end-on; n as for dia."""
        self.dims.append(Dim("rad", view, cyl, None, float(expect), name, n=n, angle=angle))

    def derived(self, sel: Sel, why: str, axes=None, n=1, **values):
        """Declare a feature as fixed by others (tangent, symmetric, ...). why is shown as a note and may use
        {name} of measured dimensions and values given as for note(). axes limits it to some positions,
        e.g. axes="x" (its size and other positions must then still be dimensioned). For a cylinder, n > 1
        covers all n cylinders of that size (e.g. four rounded corners); the count is checked."""
        self.derivations.append(Derived(sel, why, axes, values, n=n))

    def note(self, text: str, **values):
        """A note. {name} is replaced by the measured value of the dimension called name; extra values may be
        functions of the measured dimensions m, e.g. clearance=lambda m: (m.inner - 22) / 2."""
        self.notes.append(Note(text, values))
