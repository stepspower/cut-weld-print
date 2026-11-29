"""Insert coupon: finds the print allowance for heat-set insert holes on one printer and filament.
Brief: one row of holes for one insert type, at the maker's finished hole + 0, +0.1, +0.2, +0.3 (left to right; the
notch marks the +0 end). Print it in the part's material and settings, set an insert in each hole with the iron, and
keep the smallest hole where the insert starts without force, ends flush and leaves no burr. Put that allowance in
your printer profile as rules.insert_hole_offset (verified = true, source = "coupon, <date>, <printer>, <filament>").
Model frame: X right, Y away from the viewer of the front view (depth), Z up; mm.
"""
from build123d import Box, Cylinder, Pos

from codecad import F, Params, Part, insert_hole

H = insert_hole("M3")                    # the insert to test (maker: ruthex unless maker= is given)
P = Params(n=4, step=0.1, hole=H.hole, depth=H.depth, pitch=H.od + 2 * H.wall + 2.0, floor=2.0,
           width=H.od + 2 * H.wall + 4.0, notch=1.0)

PART = Part(
    name=f"Insert coupon {H.article}", number="DRAFT-INS-01", rev="A", qty=1, material="PLA",
    process="fdm", print_down="-z", print_why="flat, holes vertical as in most parts",
    assumptions=[f"Insert {H.article} ({H.maker}): maker's finished hole Ø{H.hole:g}, depth {H.depth:g} ({H.source})."],
)


def build(p):
    length = p.n * p.pitch
    height = p.depth + p.floor
    bar = Pos(length / 2, p.width / 2, height / 2) * Box(length, p.width, height)
    for k in range(p.n):
        x = p.pitch / 2 + k * p.pitch
        d = p.hole + k * p.step
        bar -= Pos(x, p.width / 2, height - p.depth / 2) * Cylinder(d / 2, p.depth)
    bar -= Pos(0, p.width / 2, height / 2) * Box(2 * p.notch, 2 * p.notch, height)
    return bar


def drawing(d, p):
    d.views("top", "front", "iso")
    length, height = p.n * p.pitch, p.depth + p.floor
    zm = height - p.depth / 2
    x0 = F.plane("x", (0, p.notch + 1, zm))
    x1 = F.plane("x", (length, p.width / 2, zm))
    y0 = F.plane("y", (length / 2, 0, zm))
    y1 = F.plane("y", (length / 2, p.width, zm))
    z0 = F.plane("z", (length / 2, 1, 0))
    z1 = F.plane("z", (length / 2, 1, height))
    zb = F.plane("z", (p.pitch / 2, p.width / 2, p.floor))
    holes = [F.cyl((p.pitch / 2 + k * p.pitch - (p.hole + k * p.step) / 2, p.width / 2, zm)) for k in range(p.n)]
    d.hdim("top", x0, x1, length, name="length")
    d.vdim("top", y0, y1, p.width, name="width")
    d.hdim("top", x0, holes[0], p.pitch / 2, side="top")
    for a, b in zip(holes, holes[1:]):
        d.hdim("top", a, b, p.pitch, side="top")
    d.vdim("top", y0, holes[0], p.width / 2, side="left")
    for k, h in enumerate(holes):
        d.dia("top", h, p.hole + k * p.step)
    d.vdim("front", z0, z1, height, name="height")
    d.vdim("front", z1, zb, p.depth, name="depth", side="left")
    nx = F.plane("x", (p.notch, p.width / 2, zm))
    ny = F.plane("y", (p.notch / 2, p.width / 2 + p.notch, zm))
    d.hdim("top", x0, nx, p.notch, side="bottom")
    d.vdim("top", y0, ny, p.width / 2 + p.notch, side="left")
    d.derived(F.plane("y", (p.notch / 2, p.width / 2 - p.notch, zm)), "Notch {s} x {s} marks the +0 end.",
              axes="y", s=2 * p.notch)
    d.note("Holes: the maker's finished Ø{h} + 0, +{st}, +{st2}, +{st3} (left to right). Keep the smallest hole the "
           "insert enters without force, flush and without a burr; that addition is the printer's "
           "insert_hole_offset.", h=p.hole, st=p.step, st2=2 * p.step, st3=3 * p.step)
