"""Example: wall plate for a welded-on beam, with engraved positioning ticks (run: python <skill>/scripts/make.py laser-plate.py --out out)."""
from build123d import Circle, Edge, GridLocations, Rectangle, fillet

from codecad import F, Params, Part
from codecad.laser import Flat, as_flat

P = Params(width=250.0, height=220.0, t=10.0, corner_r=10.0, hole_d=18.0, pitch_x=180.0, pitch_y=150.0,
           flange_b=100.0, beam_h=96.0, tick=10.0)
PART = Part(name="Beam wall plate", number="EX-001", rev="A", qty=1, material="S235", process="laser",
            thickness=P.t, profile="247tailorsteel")


def build(p):
    plate = fillet(Rectangle(p.width, p.height).vertices(), p.corner_r)
    plate = plate - [loc * Circle(p.hole_d / 2) for loc in GridLocations(p.pitch_x, p.pitch_y, 2, 2)]
    bx, by = p.flange_b / 2, p.beam_h / 2
    ticks = []
    for sx in (-1, 1):
        for sy in (-1, 1):                                  # corner ticks of the beam's footprint
            ticks.append(Edge.make_line((sx * bx, sy * by), (sx * (bx - p.tick), sy * by)))
            ticks.append(Edge.make_line((sx * bx, sy * by), (sx * bx, sy * (by - p.tick))))
    return Flat(as_flat(plate).face, engrave=ticks)


def drawing(d, p):
    d.views("top", "iso")
    m = p.t / 2
    left, bottom = F.plane("x", (-p.width / 2, 0, m)), F.plane("y", (0, -p.height / 2, m))
    h_ll = F.cyl((-p.pitch_x / 2 + p.hole_d / 2, -p.pitch_y / 2, m))
    h_ur = F.cyl((p.pitch_x / 2 + p.hole_d / 2, p.pitch_y / 2, m))
    h_ul = F.cyl((-p.pitch_x / 2 + p.hole_d / 2, p.pitch_y / 2, m))
    d.hdim("top", left, F.plane("x", (p.width / 2, 0, m)), p.width, name="width")
    d.vdim("top", bottom, F.plane("y", (0, p.height / 2, m)), p.height, name="height")
    d.hdim("top", left, h_ul, (p.width - p.pitch_x) / 2, side="top")
    d.hdim("top", h_ul, h_ur, p.pitch_x, side="top")
    d.vdim("top", bottom, h_ll, (p.height - p.pitch_y) / 2, side="left")
    d.vdim("top", h_ll, h_ul, p.pitch_y, side="left")
    d.dia("top", h_ll, p.hole_d, n=4)
    d.rad("top", F.cyl((p.width / 2 - p.corner_r, p.height / 2, m)), p.corner_r, n=4)
    d.derived(F.cyl((p.width / 2 - p.corner_r, p.height / 2, m)), "Corners R{r}.", axes="xy", n=4, r=p.corner_r)
    d.note("Engraved ticks: the beam's {b} x {h} footprint, centred; weld the beam on the engraved face.",
           b=p.flange_b, h=p.beam_h)
