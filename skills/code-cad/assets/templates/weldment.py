"""Template: a welded angle bracket from laser-cut plate (base, upright, one gusset), tab-and-slot.

Copy, rename and edit. Every plate is a flat profile in its own XY plane, placed by plane(origin, x_dir, y_dir,
normal): the sketch's x and y run along x_dir and y_dir, and the thickness runs from the plane along
normal = x_dir x y_dir (give all three and make checks them). A Joint(tab=..., slot=...) says that an edge
of the tab plate sits on a face of the slot plate; make finds where, adds the tabs, cuts the slots (open notches
near an edge), corner holes and root reliefs, and checks the fit.

World frame (the drawing's): x right, y back (away from the front view's viewer), z up.
"""
from build123d import Align, Circle, Polygon, Pos, Rectangle

from codecad import Assembly, Bolt, Joint, Params, Plate, plane

P = Params(
    base_w=160.0, base_d=120.0, base_t=8.0,        # base plate, lies on the floor
    up_h=140.0, up_t=8.0,                          # upright at the back edge of the base, full width
    g_d=90.0, g_h=90.0, g_t=6.0,                   # gusset: a triangle in front of the upright, centred
    hole_d=11.0, hole_e=25.0,                      # 2 x M10 in the base, 25 from the front and sides
    bolt_l=30.0,                                   # M10x30: base 8 + washers + nut + 2 threads
)
ASM = Assembly(
    name="Angle bracket", number="DRAFT-200", rev="A", qty=2, profile="247tailorsteel",
    weld="Fillet welds a4 both sides of every joint.", weld_a=4.0,
    assumptions=["S235 from stock sheet (EN 10051 thickness tolerance)."],
)


def build(p):
    base_sk = Rectangle(p.base_w, p.base_d, align=(Align.CENTER, Align.MIN)) - [
        Pos(x, p.hole_e) * Circle(p.hole_d / 2) for x in (-(p.base_w / 2 - p.hole_e), p.base_w / 2 - p.hole_e)]
    base = Plate("Base", base_sk, p.base_t, plane((0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 1, 0), normal=(0, 0, 1)))
    # upright on the base's top face at its back edge; sketch y = up, thickness towards +y (so x runs to -x)
    up = Plate("Upright", Rectangle(p.base_w, p.up_h, align=(Align.CENTER, Align.MIN)), p.up_t,
               plane((0, p.base_d - p.up_t, p.base_t), x_dir=(-1, 0, 0), y_dir=(0, 0, 1), normal=(0, 1, 0)))
    # gusset in front of the upright, centred in x: sketch x = towards the front (-y), y = up, thickness to -x
    gusset = Plate("Gusset", Polygon((0, 0), (p.g_d, 0), (0, p.g_h), align=None), p.g_t,
                   plane((p.g_t / 2, p.base_d - p.up_t, p.base_t), x_dir=(0, -1, 0), y_dir=(0, 0, 1),
                         normal=(-1, 0, 0)))
    joints = [Joint(tab=up, slot=base), Joint(tab=gusset, slot=base), Joint(tab=gusset, slot=up)]
    # M10 bolts down through the base (head on top, nut below); sizes from assets/fasteners.toml
    bolts = [Bolt("M10", at=(x, p.hole_e, p.base_t), axis=(0, 0, -1), on=base, length=p.bolt_l, nut_at=p.base_t,
                  tool=True) for x in (-(p.base_w / 2 - p.hole_e), p.base_w / 2 - p.hole_e)]
    return [base, up, gusset], joints, bolts


def drawing(d, p):
    d.views("front", "left", "top", "iso")
    d.note("Upright full width at the back edge of the base; gusset centred.")
