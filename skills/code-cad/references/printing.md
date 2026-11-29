# Printed parts: heat-set threaded inserts

Brass heat-set (thermal) inserts give a printed part metal threads: the insert is pressed into a hole with a
soldering iron, the plastic melts into its knurl and sets. The hole decides whether it holds.

## Contents
- The makers and the data
- Rules for the hole (with sources)
- In part.py: `insert_hole` and `Insert`
- Check 8
- The print allowance and the coupon
- Inserts from an unknown kit, other makers

## The makers and the data

`assets/inserts.toml` holds two makers' metric tables, M2-M8, standard and short lengths and the "Voron" M3 x OD5
x 4, each row with its source and read date:

- **ruthex** (Oldenburg, DE), the default: hole sizes from ruthex's own drawings on ruthex.de; STEP models of each
  insert at https://www.ruthex.de/pages/cad-daten.
- **CNC Kitchen** (Immenstadt, DE; also sold by Prusa Research): from its "Dimensions & Design Guidelines" poster
  on cnckitchen.com. Its M4-M8 holes are 0.1 larger than ruthex's (5.7/6.5/8.1/9.7 against 5.6/6.4/8.0/9.6).

Both are sold across the EU (3DJake, Amazon EU, Prusa). Both copy the industrial SPIROL Series 19 insert, so their
outside diameters and lengths agree for most sizes. Example, M3 standard: Ø4.6 x 5.7, pilot Ø3.9, hole Ø4.0, blind
depth at least 6.7, wall at least 1.6.

**Which insert?** Use the one the user names. When none is named, use ruthex standard length and say so in
`Part.assumptions`; use a short insert only where the wall is too thin for the standard one.

## Rules for the hole (with sources)

| rule | source |
|---|---|
| Hole diameter = the **maker's** figure for that insert, never a generic rule. It follows the pilot (the plain lead-in end), not the knurl: about pilot + 0.1 | ruthex and CNC Kitchen drawings; SPIROL Series 19 (pilot + 0.08, hole tolerance +0.08/-0) |
| The maker's hole is the **finished** size; printed holes come out small, so the model adds an allowance (default +0.2) | CNC Kitchen, "Are our heat-set insert datasheets wrong?", 2026-03-28: holes printed about 0.25 under CAD; M3 best at 4.2 in CAD; "add 0.2 to 0.3 mm". Voron models 4.7 for a 4.4 hole |
| Straight hole, not tapered; normally no chamfer | CNC Kitchen design rules; SPIROL: at most 1° included taper for straight inserts |
| Blind hole at least insert length + 1 mm; a through hole need not be longer than the insert | ruthex and CNC Kitchen; SPIROL asks length + 2 thread pitches |
| Wall around the hole at least the maker's minimum W (1.3 for M2 up to 4.5 for M8) over the insert's length | ruthex and CNC Kitchen drawings; SPIROL's optimum boss is 2-3x the insert diameter |
| The clearance hole in the part screwed on must be **wider than the screw and narrower than the insert's pilot**, or tightening pulls the insert out | SPIROL design guide |
| Set flush with the surface | SPIROL: at most 0.13 proud |

Unsourced practice, say so if you rely on it: inserts are easiest to set with the hole vertical and opening upwards
in the print; a hole printed lying down comes out less round.

## In part.py: insert_hole and Insert

Start from `assets/templates/part_inserts.py` (an L-bracket with two inserts in a vertical face, set sideways).

```python
from codecad import F, Insert, Params, Part, insert_hole

H = insert_hole("M3")                       # "M3", "M3 short", "M3 voron"; maker="cnckitchen" for the other table
P = Params(..., ins_d=H.d, ins_depth=H.depth, boss_r=H.d / 2 + H.wall + 0.4, lid_hole=3.4)

def build(p):
    ...
    ins = [Insert("M3", at=(x, y, p.height), axis=(0, 0, -1), mate_hole=p.lid_hole) for x, y in pts]
    for i in ins:
        body -= i.hole
    return body, ins                        # make checks each insert (check 8)
```

- `insert_hole(size, maker=None)` gives the numbers: `od`, `pilot`, `length`, `hole` (maker's finished hole), `d`
  (hole + the printer profile's allowance: the size to model and dimension), `depth`, `wall`, `article`, `source`,
  `verified`. Put the ones the drawing needs into `Params`; never type a hole size in.
- `Insert(size, at, axis=(0, 0, -1), maker=None, depth=None, through=False, mate_hole=None)`: `at` is the centre
  of the hole's mouth on the surface, `axis` points into the material. `.hole` is the solid to subtract (maker's
  minimum blind depth unless `depth=` or `through=True`).
- Give the insert material around it: a boss or a thickened corner of radius at least `d/2 + wall` (the template
  adds 0.4 so the wall check is not marginal). At 6 from the outside of a 2.5 wall, the hole is in the cavity:
  without a boss there is nothing to hold it.
- Dimension the hole like any other: `d.dia(view, hole, p.ins_d, n=4)`, its position, and its depth from the
  surface to the hole's floor (`F.plane("z", (x, y, top - p.ins_depth))`).
- make adds a note per insert type ("4x heat-set insert RX-M3x5.7 ...: hole Ø4.2 in the model = maker's Ø4 + 0.2
  print allowance, depth 6.7 ...") and the insert as a bought-in record ("maker data", or "open" for an
  unverified row, which blocks release).

## Check 8

For each `Insert`, in the finished solid:

- the hole opens at `at`, is straight (a cylinder of Ø`d` on the axis; a cone is reported) and clear to the maker's
  minimum depth;
- material all round the hole out to the maker's minimum wall, sampled along the insert's length;
- with `mate_hole=`: wider than the thread and narrower than the pilot;
- one line on the print allowance used: WARN while the profile's `insert_hole_offset` is unverified.

A verified row FAILs; an unverified row (or the generic allowance) WARNs.

## The print allowance and the coupon

`fdm-generic` adds 0.2 (CNC Kitchen's measurement, one printer, PLA: unverified for yours). To set your own, make
`assets/templates/insert_coupon.py`: one row of holes for one insert at the maker's hole +0, +0.1, +0.2, +0.3 (a
notch marks the +0 end). Print it with the part's material and settings, set an insert in each hole, keep the
smallest hole where it goes in without force, ends flush and leaves no burr, and write that number into a copy of
the profile:

```toml
[rules.insert_hole_offset]
value = 0.2
unit = "mm added to the insert maker's finished hole diameter in the model"
source = "coupon DRAFT-INS-01, 2026-12-03, <printer>, <filament>"
date = "2026-12-03"
verified = true
```

## Inserts from an unknown kit, other makers

Kits sold on marketplaces (an iron with "380 inserts M2-M8") rarely publish the hole. Do not take a hole size from
a marketplace listing or from memory. Instead:

1. Measure a few inserts of each size with a caliper: outside (knurl) Ø, pilot Ø (the plain end), length.
2. Hole = pilot + 0.1 (the pattern of the makers above), depth = length + 1, wall = the ruthex wall for the nearest
   outside diameter. These are inferences: mark them `verified = false` with a source like "measured 2026-12-02,
   n=5 per size; hole from pilot + 0.1".
3. Add them as a maker in the house folder's `inserts.toml` (merged over the shipped table):

```toml
[kit]
maker = "unbranded kit, measured"
[kit.types]
"M3" = { article = "kit M3", od = 4.5, pilot = 3.9, length = 5.0, hole = 4.0, depth = 6.0, wall = 1.6, verified = false, state = "measured", source = "measured 2026-12-02 (5 pieces); hole = pilot + 0.1" }
```

   then `Insert("M3", maker="kit", ...)` and `make --house <folder>`.
4. Print the coupon for that insert before the real part.

For another brand: take OD, pilot, length, hole, depth and wall from **that maker's own drawing** (search the
maker's site for "dimensions", "design guidelines", "Einbaumaße" or the article number), with the URL and date, and
add it the same way. Industrial makers (SPIROL, PEM, Böllhoff, Kerb Konus, Tappex) publish design guides with hole
tolerances and boss sizes for moulded parts; their heat/ultrasonic insert holes fit printed parts as finished sizes.
