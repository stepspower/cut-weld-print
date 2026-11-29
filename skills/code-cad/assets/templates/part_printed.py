"""<Part name>: <one line on what it is and where it goes>. <qty> off, printed in <material>.
Brief: <where the numbers come from>.
Model frame: X right, Y away from the viewer of the front view (depth), Z up; mm.
This template is a working example (a mounting plate with two holes and rounded corners): replace it.
"""
from build123d import Axis, Box, Cylinder, Pos, fillet

from codecad import F, Params, Part

P = Params(
    length=40.0,
    width=20.0,
    thick=4.0,
    hole_d=4.5,          # clearance for M4
    pitch=28.0,          # hole centres
    corner_r=3.0,
)

PART = Part(
    name="Mounting plate", number="DRAFT-001", rev="A", qty=2, material="PLA",
    process="fdm", profile="fdm-generic", print_down="-z",
    print_why="flat on the bed, holes vertical: round holes and no supports",
    assumptions=["M4 screws: Ø4.5 clearance holes."],
)


def build(p):
    plate = Pos(p.length / 2, p.width / 2, p.thick / 2) * Box(p.length, p.width, p.thick)
    plate = fillet(plate.edges().filter_by(Axis.Z), p.corner_r)
    for x in (p.length / 2 - p.pitch / 2, p.length / 2 + p.pitch / 2):
        plate -= Pos(x, p.width / 2, p.thick / 2) * Cylinder(p.hole_d / 2, p.thick)
    return plate


def drawing(d, p):
    d.views("top", "front", "iso")
    x0 = F.plane("x", (0, p.width / 2, p.thick / 2))
    x1 = F.plane("x", (p.length, p.width / 2, p.thick / 2))
    y0 = F.plane("y", (p.length / 2, 0, p.thick / 2))
    y1 = F.plane("y", (p.length / 2, p.width, p.thick / 2))
    z0 = F.plane("z", (p.length / 2, p.width / 2 + p.hole_d, 0))
    z1 = F.plane("z", (p.length / 2, p.width / 2 + p.hole_d, p.thick))
    xa = p.length / 2 - p.pitch / 2
    hole_l = F.cyl((xa - p.hole_d / 2, p.width / 2, p.thick / 2))
    hole_r = F.cyl((xa + p.pitch + p.hole_d / 2, p.width / 2, p.thick / 2))
    d.hdim("top", x0, x1, p.length, name="length")
    d.hdim("top", hole_l, hole_r, p.pitch, name="pitch", side="top")
    d.hdim("top", x0, hole_l, xa, side="top")
    d.vdim("top", y0, y1, p.width, name="width")
    d.vdim("top", y0, hole_r, p.width / 2, side="right")
    d.vdim("front", z0, z1, p.thick, name="thick")
    d.dia("top", hole_l, p.hole_d, name="hole", n=2)
    d.rad("top", F.cyl((p.length, p.width, p.thick / 2), tol=2), p.corner_r, n=4)
    for cx in (0, p.length):
        for cy in (0, p.width):
            d.derived(F.cyl((cx, cy, p.thick / 2), tol=2), "Corners rounded R{r}, tangent to the edges.",
                      axes="xy", r=p.corner_r)
    d.note("Holes Ø{hole} for M4 screws, {pitch} apart.")
