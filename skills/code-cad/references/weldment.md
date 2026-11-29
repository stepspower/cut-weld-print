# Weldments: laser-cut plates joined by tabs and slots

## Contents
- The assembly script
- Placing a plate: plane()
- Joints: what make adds
- The fit (why the slots are the size they are)
- Bolts (sourced sizes)
- Keep-out bodies (anything else)
- What make writes
- Checks
- Messages and fixes

## The assembly script
Start from `assets/templates/weldment.py`. Instead of `PART` the script has `ASM`, and `build(p)` returns the
plates and joints (plus, optionally, bolts and keep-out bodies):

```python
from build123d import Align, Circle, Polygon, Pos, Rectangle
from codecad import Assembly, Bolt, Joint, Keep, Params, Plate, plane

P = Params(w=200.0, h=150.0, t=10.0, ...)
ASM = Assembly(name="Shelf bracket", number="BR-001", qty=1, profile="247tailorsteel",
               weld="Fillet welds a4 all round.", weld_a=4.0, assumptions=[...])

def build(p):
    back = Plate("Back plate", Rectangle(p.w, p.h, align=(Align.CENTER, Align.MIN)), p.t,
                 plane((0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 0, 1), normal=(0, -1, 0)), material="S235")
    ...
    return [back, arm, g1, g2], [Joint(tab=arm, slot=back), ...], [Bolt("M12", at=..., axis=..., on=back)]

def drawing(d, p):                     # optional
    d.views("front", "left", "top", "iso")
    d.note("...")
```

Plates are drawn **as nominal plates without tabs or slots**: an edge of the tab plate touches the face of the
slot plate, nothing overlaps. `make` adds the tabs and cuts the slots. Plates with the same name and the same
final shape become one item (one DXF, quantity counted); a mirrored copy is the same flat part turned over.

`Assembly` fields: `name, number, rev, qty` (assemblies to make; part quantities are multiplied), `profile`
(fabricator profile for every plate), `weld` (the weld note), `weld_a`/`weld_level` (fillet throat and ISO 5817
level for the gap check), `mark` ("" = engrave the item code, None = no engraving, or a prefix text),
`mark_h` (10; at least 9 so engraved lines stay 1.5 mm apart), `lift_limit` (kg; None = the house value),
`bought` (bought-in records, see release.md), `projection, sheet, scale, author, date, assumptions`.

## Placing a plate: plane()
`plane(origin, x_dir, y_dir, normal)`: the sketch's x and y run along `x_dir` and `y_dir` in the world, and the
plate's thickness runs from the plane along `normal`, which must equal `x_dir × y_dir` (right-handed). Give all
three: make checks them and says how to fix a mismatch.

| plate | x_dir | y_dir | normal (thickness towards) |
|---|---|---|---|
| floor plate, thickness up | (1,0,0) | (0,1,0) | (0,0,1) |
| wall plate facing the viewer (y up), thickness towards -y | (1,0,0) | (0,0,1) | (0,-1,0) |
| wall plate, thickness towards +y | (-1,0,0) | (0,0,1) | (0,1,0) |
| side plate in the y-z plane, thickness towards -x | (0,-1,0) | (0,0,1) | (-1,0,0) |
| plate hanging down from its plane, thickness towards -x | (0,1,0) | (0,0,-1) | (-1,0,0) |

So a plate whose thickness must go towards +y with its sketch upright has its x running to -x: a symmetric
sketch does not care; otherwise mirror its x. The origin is a corner of the plate's face on the plane; the plate
occupies origin + 0..t along the normal.

Check the placement before the joints: the report's interference check and the iso view show a plate that went
the wrong way at once.

## Joints: what make adds
`Joint(tab=A, slot=B, n=None, width=None, at=None)`: an edge face of A lies on a face of B (make finds where;
"the plates do not touch" means they do not). Then:
- **tabs** on that edge of A, as deep as B is thick (flush with B's far face). Default layout: margins 1.5 x t
  from the ends of the contact, tabs 30-60 wide, at most 250 apart, the pattern offset so it is not symmetric.
  `n=` and `width=` override the count and width, `at=[...]` the start offsets along the contact.
- **slots** in B, sized by the fit below. A slot closer to B's edge than the shop's minimum dam becomes an **open
  notch** (cut through the edge), so no sliver remains; a dam under 1 x t (house rule) WARNs.
- **corner holes** (mouse ears) at the slot corners when the laser's inside-corner radius would hold the tab off;
  **root reliefs** at the tab roots when the radius on the tab plate would hold the slot plate off its edge;
  **45° chamfers** on the tab tips as a lead-in.
- the first tab of each joint is the **locator**: its slot fits along its length; the others are longer by the
  cut tolerances over their distance from it, so the plates always go together.

## The fit (why the slots are the size they are)
Worst case, every term from a sourced table (`assets/fit.toml`, `assets/thickness.toml`, the profile):

    slot width  W = t_tab + T+ (tab plate thickness tolerance, EN 10051 for sheet) + cut tolerance of the slot
                    plate + 0.2 clearance, rounded up to 0.1
    slot length L = tab width + cut tolerance (tab plate) + cut tolerance (slot plate) + 0.2
                    + 2 x the position error of that tab (cut tolerances over its distance from the locator)

- **Corners:** corner holes and root reliefs are decided per tab from the clearance left *after* its position
  error, so every tab gets them when the laser's corner radius would hold it off.
- **Joint loops:** a plate tabbed into two plates that are joined to each other (a gusset in a base and an
  upright) must find both sets of slots in line. make adds the slots' position errors in both plates and compares
  them with the play: both slots' clearance, plus the play between the two plates. Where the play is short, it
  widens the second joint's slots and says so ("joint loop").
- **Measured:** the fit row is measured on the cut geometry written to the DXFs, not recomputed from the formula.
  It FAILs below the 0.2 clearance.
- **WARN, not PASS,** when a term is not verified: the profile's cut tolerance, or the thickness tolerance.
  The stock's thickness standard is an assumption in `materials.toml` unless `Plate(stock="EN 10029 A")` names
  it. The WARN shows the slot that quarto plate would need.
- **No row in the profile** for a thickness (cut tolerance) is a FAIL: the fit cannot be proven.

The report also shows, per joint:
- the worst one-sided gap against ISO 5817's limit for the fillet weld (t > 3). This is a WARN: the standard
  allows a larger throat to compensate;
- the slot width against the shop's minimum slot;
- the corner and edge treatment;
- whether the thickness is one the shop lists.

## Bolts (sourced sizes)
`Bolt(size, at, axis, on=plate, length=None, nut_at=None, washer=True, nut_washer=True, kind="hex", min=3.0,
tool=False, name="", house=None)`:
- `on` (required) is the plate the head or its washer bears on, and `at` is that point on its face;
- `axis` points from the head into the material, square to `on`;
- sizes M3-M24 come from `assets/fasteners.toml` (ISO 7089 washer, ISO 4017 head, ISO 4032 nut, ISO 4762 socket
  head, ISO 273 holes; read 2026-11-29; each table says which columns two sources confirm), always the maximum
  size;
- `length=None` models only the head and washer (a bolt into a wall); with `length` the shank is modelled too,
  and `nut_at` (distance from `at` along the axis, needs `length`) adds the far washer (`nut_washer`) and nut;
- `kind="socket"` gives an ISO 4762 head (only "hex" and "socket" exist);
- `tool=True` also checks that a hand socket fits over a hex head (one maker's socket, unverified); for a socket
  head it WARNs that the key is not checked.

make then checks:
- `at` lies on a face of `on` and the axis is square to it and points into it (FAIL otherwise);
- the hole in `on` against ISO 273: FAIL if there is no hole, it is smaller than fine, the shank does not pass,
  or it is larger than coarse with no bearing left; WARN if larger than coarse, if the bolt is off the hole's
  centre, or if the hole is not round (FAIL when a slot is long enough for the washer to fall in);
- the washer (or head) against the plate edge: WARN when it overhangs, FAIL past a quarter of its width;
- with `nut_at`: a plate face there under at least half of the nut-side washer's (or nut's) bearing ring (FAIL on
  a nut in mid-air or over a large hole);
- the head, washer, shank, nut-side washer, nut and socket against every plate (`min` for the head and washer; no
  overlap for the rest) and bolts against each other (no overlap);
- the thread left beyond the nut.

It also lists the hardware on the parts list and puts named solids in the STEP. Return the bolts in the third
list from `build(p)`.

## Keep-out bodies (anything else)
`Keep(name, shape, on=plate, min=3.0, source="...")`: any build123d solid placed in the world (a tool's swing, a
hand, a bought part's envelope). The report gives its smallest distance to every plate except `on`, FAILs under
`min` and FAILs on any overlap. Name where its size came from in `source`, or say "assumed".

## What make writes
- one DXF per item: `<number>-<item>_<name>_<material>_t<t>_qty<n>.dxf`, checked like a laser part (check 6), with
  the item code engraved (yellow layer) where no other plate covers it;
- `<number>_<name>_rev<rev>.step`: the assembly, every plate a named solid (`<number>-<item> <name>`);
- `<number>_<name>_rev<rev>.pdf`: page 1 the assembly (views, iso with item balloons, parts list with mass each,
  weld note, build order); then one page per item (outline, overall size, holes, slot table, engraving);
- `report.md` (parts list, fit table per joint, every check) and `checks.json`.

## Checks
| # | what |
|---|---|
| W fit | measured worst-case clearance across and along every slot ≥ 0.2; WARN when a term is assumed or unverified; slot ≥ the shop's minimum slot |
| W joint loop | slots of a plate held by two joined plates line up within the play (widened where not) |
| W weld gap | worst one-sided gap against ISO 5817 (level C by default) for the fillet throat a |
| W corners | slot corner radius against the guaranteed clearance; corner holes and root reliefs added |
| W edge | slots near an edge cut as open notches; dams under the house minimum |
| W interference | no two plates share volume |
| W one way round | no plate fits a wrong way round (turned or flipped) with its tabs still in the slots |
| W build order | an order in which every plate goes on with one straight move, and the direction of each |
| W item mark | the item code engraved, 9 mm or higher, clear of cuts and of the other plates |
| A | identical parts, mass and lift weight, bolt holes (ISO 273), bolt length, keep-out clearances |
| 1, 3-6 | solids, assembly dimensions (if any), notes, sheet layout, each DXF against the profile |

## Messages and fixes
| message | fix |
|---|---|
| `plane(): ... the thickness runs along (0,-1,0) ... not (0,1,0)` | reverse x_dir as the message says (mirror the sketch's x if it is not symmetric) |
| `the plates do not touch` | the tab plate's edge must lie exactly on the slot plate's face: check origins and thicknesses |
| `interference: A and B overlap` | a plate is placed into another (often the wrong normal) |
| `the contact is 20.0 long, too short for a tab` | lengthen the contact or join the plates another way |
| `slot 6.8 is narrower than the minimum slot` | a thicker tab plate, or a thinner slot plate |
| `no order puts every plate on with one straight move` | open a slot to the edge, move a tab, or split the joint |
| `its tabs and slots also fit turned 180°` | offset a tab (`at=`) so the pattern is not symmetric |
| `a tab ... runs off the contact` / `tabs ... overlap` | fix `at=` / `width=`; that joint gets no tabs until then |
| `no cut tolerance for t30 ...` | the profile lacks that thickness: add the shop's row, or use a listed thickness |
| `the stock's thickness standard ... is assumed` | ask the shop whether the plate is from coil (EN 10051) or quarto plate (EN 10029), then set `Plate(stock=...)` |
| `the contact is split into N pieces` | a cut-out under the edge: only the longest piece gets tabs; add tabs elsewhere with another joint if needed |
| `no room for '...' at 9 mm or more` | a shorter `mark=`, or `mark=None` |
