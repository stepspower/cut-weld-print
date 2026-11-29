"""<Part name>: <one line on what it is and where it goes>. <qty> off, printed in <material>.
Brief: <where the numbers come from>.
Model frame: X right, Y away from the viewer of the front view (depth), Z up; mm.
This template is a working example (an L-bracket: a foot screwed to a wall, an upright with two heat-set inserts
in its front face that hold a sensor board): replace it. The insert holes come from insert_hole()/Insert()
(assets/inserts.toml, ruthex by default): never type a hole size in.
"""
from build123d import Box, Cylinder, Pos

from codecad import F, Insert, Params, Part, insert_hole

H = insert_hole("M3")
P = Params(
    width=40.0,          # along X
    foot=25.0,           # foot depth (Y)
    foot_t=5.0,          # foot thickness
    up_h=35.0,           # upright height above the foot
    up_t=10.0,           # upright thickness: holds the insert depth plus a back wall
    screw_d=4.5,         # foot holes: clearance for M4 wall screws
    screw_y=17.5,        # foot holes: from the front face (Y=0), in the middle of the free foot
    pitch=26.0,          # insert and screw spacing (X)
    ins_z=25.0,          # insert height above the underside
    ins_d=H.d,           # insert hole: maker's finished hole + the profile's print allowance
    ins_depth=H.depth,   # maker's minimum blind depth
    board_hole=3.4,      # the sensor board's holes (must stay narrower than the insert's pilot)
)

PART = Part(
    name="Sensor bracket", number="DRAFT-001", rev="A", qty=2, material="PETG",
    process="fdm", print_down="-z",
    print_why="on its foot: no supports; the insert holes print lying down, so set the inserts with care",
    assumptions=["Inserts ruthex RX-M3x5.7, set from the front face.",
                 "Sensor board holes Ø3.4, narrower than the insert's pilot."],
)


def build(p):
    foot = Pos(p.width / 2, p.foot / 2, p.foot_t / 2) * Box(p.width, p.foot, p.foot_t)
    up = Pos(p.width / 2, p.up_t / 2, (p.foot_t + p.up_h) / 2) * Box(p.width, p.up_t, p.foot_t + p.up_h)
    body = foot + up
    xs = [p.width / 2 - p.pitch / 2, p.width / 2 + p.pitch / 2]
    for x in xs:
        body -= Pos(x, p.screw_y, p.foot_t / 2) * Cylinder(p.screw_d / 2, p.foot_t)
    ins = [Insert("M3", at=(x, 0, p.ins_z), axis=(0, 1, 0), mate_hole=p.board_hole) for x in xs]
    for i in ins:
        body -= i.hole
    return body, ins


def drawing(d, p):
    d.views("front", "top", "left", "iso")
    x0 = F.plane("x", (0, p.up_t / 2, p.foot_t / 2))
    x1 = F.plane("x", (p.width, p.up_t / 2, p.foot_t / 2))
    y0 = F.plane("y", (p.width / 2, 0, p.foot_t / 2))
    yu = F.plane("y", (p.width / 2, p.up_t, p.foot_t + p.up_h / 2))
    y1 = F.plane("y", (p.width / 2, p.foot, p.foot_t / 2))
    z0 = F.plane("z", (p.width / 2, p.foot / 2, 0))
    zf = F.plane("z", (p.width / 2, (p.up_t + p.foot) / 2, p.foot_t))
    z1 = F.plane("z", (p.width / 2, p.up_t / 2, p.foot_t + p.up_h))
    xa, xb = p.width / 2 - p.pitch / 2, p.width / 2 + p.pitch / 2
    ia = F.cyl((xa - p.ins_d / 2, p.up_t / 4, p.ins_z))
    ib = F.cyl((xb + p.ins_d / 2, p.up_t / 4, p.ins_z))
    sa = F.cyl((xa - p.screw_d / 2, p.screw_y, p.foot_t / 2))
    sb = F.cyl((xb + p.screw_d / 2, p.screw_y, p.foot_t / 2))
    yb = F.plane("y", (xa, p.ins_depth, p.ins_z))
    d.hdim("front", x0, x1, p.width, name="width")
    d.hdim("front", x0, ia, xa, side="top")
    d.hdim("front", ia, ib, p.pitch, name="pitch", side="top")
    d.vdim("front", z0, z1, p.foot_t + p.up_h, name="height")
    d.vdim("front", z0, ia, p.ins_z, name="ins_z", side="right")
    d.dia("front", ia, p.ins_d, name="ins_d", n=2)
    d.vdim("left", z0, zf, p.foot_t, name="foot_t", side="right")
    d.hdim("left", y0, yu, p.up_t, name="up_t", side="top")
    d.hdim("left", y0, y1, p.foot, name="foot")
    d.vdim("top", y0, yb, p.ins_depth, name="ins_depth", side="left")
    d.vdim("top", y0, sa, p.screw_y, side="right")
    d.hdim("top", sa, sb, p.pitch, side="bottom")
    d.dia("top", sa, p.screw_d, name="screw_d", n=2)
    d.note("Sensor board screws M3 through Ø{bh} holes in the board.", bh=p.board_hole)
