"""Template: a laser-cut plate (S235 t8, 6 holes in a grid, a window, rounded corners).

Copy it as part.py, replace the contents, keep the structure. build() returns the flat profile in the XY plane
(a build123d Sketch with one face); make extrudes it by Part.thickness for the STEP and the views, writes the DXF
for the laser and checks the DXF against the fabricator profile (check 6).
    python <skill>/scripts/make.py part.py --out out
"""
from build123d import Circle, GridLocations, Rectangle, fillet

from codecad import F, Params, Part

P = Params(
    length=160.0,      # plate along x
    width=90.0,        # plate along y
    t=8.0,             # plate thickness (S235 t8 is stocked)
    corner_r=10.0,     # outer corners
    hole_d=11.0,       # M10 clearance, medium (ISO 273)
    nx=3, ny=2,        # hole grid
    pitch=60.0,        # holes along x
    row=50.0,          # hole rows along y
    win_l=40.0,        # window (cable pass-through)
    win_w=12.0,
)

PART = Part(
    name="Base plate",
    number="DRAFT-002",
    rev="A",
    qty=2,
    material="S235",
    process="laser",
    thickness=P.t,
    profile="laser-generic",          # or a fabricator profile, e.g. "247tailorsteel"
    assumptions=["M10 bolts: Ø11 clearance holes (ISO 273 medium).", "Window centred on the plate."],
)


def build(p):
    plate = fillet(Rectangle(p.length, p.width).vertices(), p.corner_r)
    holes = [loc * Circle(p.hole_d / 2) for loc in GridLocations(p.pitch, p.row, p.nx, p.ny)]
    window = Rectangle(p.win_l, p.win_w)
    return plate - holes - window


def drawing(d, p):
    d.views("top", "iso")
    m = p.t / 2                                        # selector points at mid-thickness
    x0, x1 = -p.length / 2, p.length / 2
    y0, y1 = -p.width / 2, p.width / 2
    hx0 = -p.pitch * (p.nx - 1) / 2                    # first hole centre
    hy0 = -p.row * (p.ny - 1) / 2
    r = p.hole_d / 2
    left = F.plane("x", (x0, 0, m))
    bottom = F.plane("y", (0, y0, m))
    hole_a = F.cyl((hx0 + r, hy0, m))                  # a point on the hole wall: lower left
    hole_ul = F.cyl((hx0 + r, -hy0, m))                # upper left
    hole_ur = F.cyl((-hx0 + r, -hy0, m))               # upper right
    hole_lr = F.cyl((-hx0 + r, hy0, m))                # lower right
    win = [F.plane("x", (-p.win_l / 2, 0, m)), F.plane("x", (p.win_l / 2, 0, m)),
           F.plane("y", (0, -p.win_w / 2, m)), F.plane("y", (0, p.win_w / 2, m))]

    d.hdim("top", left, F.plane("x", (x1, 0, m)), p.length, name="length")
    d.vdim("top", bottom, F.plane("y", (0, y1, m)), p.width, name="width")
    d.hdim("top", left, hole_ul, hx0 - x0, side="top")                     # dimension each row and column
    d.hdim("top", hole_ul, hole_ur, p.pitch, name="pitch", n=p.nx - 1, side="top")   # from its nearest side
    d.vdim("top", bottom, hole_lr, hy0 - y0, side="right")
    d.vdim("top", hole_lr, hole_ur, p.row, name="row", side="right")
    d.dia("top", hole_a, p.hole_d, name="hole", n=p.nx * p.ny)
    d.hdim("top", win[0], win[1], p.win_l, name="win_l")
    d.vdim("top", win[2], win[3], p.win_w, name="win_w")
    for sel, ax in zip(win, "xxyy"):                    # its position: centred, said once in a note
        d.derived(sel, "Window {win_l} x {win_w} centred on the plate.", axes=ax)
    d.rad("top", F.cyl((x1 - p.corner_r, y1, m)), p.corner_r, n=4)
    d.derived(F.cyl((x1 - p.corner_r, y1, m)), "Corners rounded R{r}, tangent to the edges.", axes="xy",
              n=4, r=p.corner_r)
    d.note("Holes Ø{hole} for M10 bolts, {pitch} x {row} grid.")
