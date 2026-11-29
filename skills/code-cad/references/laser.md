# Laser-cut plates

## Contents
- The part script
- Holes for bolts and anchors
- Engraving and welded-on parts
- What make writes
- Check 6 (the DXF against the profile)
- Profiles
- Checking DXFs from other CAD
- Imported parts

## The part script
A laser part is a flat profile plus a thickness. `build(p)` returns one face in the XY plane: a build123d
`Sketch` built from `Rectangle`, `Circle`, `SlotOverall`, `fillet(...)`, boolean `+`/`-` and `Pos(x, y) * ...`.
`make` extrudes it by `Part(thickness=...)` (z from 0 to t) for the STEP, the views and the mass.

```python
PART = Part(name="Flange", number="FL-001", qty=2, material="S235", process="laser", thickness=P.t,
            profile="247tailorsteel")

def build(p):
    plate = Rectangle(p.length, p.width)                    # centred on the origin
    holes = [loc * Circle(p.hole_d / 2) for loc in GridLocations(p.pitch, p.row, p.nx, p.ny)]
    return plate - holes
```

Only lines and arcs reach the DXF: a spline or ellipse edge raises an error (approximate it with arcs).

Drawing: use the **top** view (it shows the profile; X right, Y up) and optionally `iso`. Select features at
mid-thickness, e.g. `F.plane("x", (x, y, p.t / 2))`, `F.cyl((cx + r, cy, p.t / 2))`. The thickness needs no
dimension: the title block shows the material as `S235 t12`. Hole patterns: `d.hdim("top", first, last, pitch,
n=3)` reads `3× 80 (=240)` and checks that a hole of the same size sits at every pitch in between.

Tips for a clean sheet: dimension each row or column of holes from its nearest side; declare a centred feature
derived ("centred on the plate") instead of chaining dimensions across the part; equal rounded corners are one
`d.rad(..., n=4)` plus one `d.derived(..., axes="xy", n=4)`.

## Holes for bolts and anchors
Take hole sizes from `assets/fasteners.toml` (sourced, no web search needed): `from codecad.fasteners import row`,
then `row("M16")`:
- **Bolts:** `["clearance_hole"]` gives ISO 273 `fine`, `medium` or `coarse` (M16: 17, 17.5, 18.5); medium is
  the usual choice.
- **Bonded (chemical) anchors** in concrete: `["anchor"]["df_pre"]` is the largest hole the anchor's ETA allows
  when the plate is set over the anchor (M16: 18). Use `df_through` (M16: 20) when the hole is drilled through
  the fixed plate.
- **Washer:** `["washer"]["d2_max"]` gives its outside diameter (M16: 30). Keep the washer (and a socket over the
  nut, about 1.2 x d2) clear of anything welded on the plate.

Say in `assumptions` which anchor family it is and that the actual product's ETA governs.

## Engraving and welded-on parts
`build(p)` may return `Flat(face, engrave=[edges])` (`from codecad.laser import Flat, as_flat`): `face` is the
plate, `as_flat(sketch).face`; `engrave` is a list of build123d `Edge`/`Wire` in the same XY plane. Engraving goes
on the DXF's engrave layer, is checked against the cuts, and shows thin and grey on the drawing's top view.

A plate with a bought or separate part welded on (a beam, a tube, a bracket) is still a laser part: model only the
plate. Mark where the other part goes with engraved ticks at its footprint's corners, and say in a note what is
welded where, with the weld assumed (e.g. "fillet a4 all round, assumed: check for the load"). Leave room for the
weld and for the washers and tools around it.

```python
from build123d import Edge
from codecad.laser import Flat, as_flat

def build(p):
    plate = fillet(Rectangle(p.w, p.h).vertices(), p.r) - [l * Circle(p.hole_d / 2) for l in GridLocations(...)]
    bx, by, k = p.beam_b / 2, p.beam_h / 2, p.tick
    ticks = [Edge.make_line((sx * bx, sy * by), (sx * (bx - k), sy * by)) for sx in (-1, 1) for sy in (-1, 1)]
    ticks += [Edge.make_line((sx * bx, sy * by), (sx * bx, sy * (by - k))) for sx in (-1, 1) for sy in (-1, 1)]
    return Flat(as_flat(plate).face, engrave=ticks)
```

## What make writes
- `<number>_<name>_rev<rev>_<material>_t<t>_qty<qty>.dxf`: R2010, `$INSUNITS` 4 (mm). Layers from the profile:
  `CUT` (colour 7) LINE/ARC/CIRCLE, `ENGRAVE` (colour 2), `START` (colour 3). No text, dimensions or frame.
- Start points, when the profile asks for them: a Ø0.4 circle centred exactly **on** each contour (a point off the
  contour is rejected by some shops, e.g. Sophia error E18). The outline gets one at the point nearest its
  lower-left corner; a cut-out gets one at the point nearest the centre of its largest inscribed circle, only if
  that circle's radius is at least `start_point_min_r` (none in narrow slots).
- STEP (one solid, named), PDF drawing with the cut-tolerance note from the profile, report.

## Check 6 (the DXF against the profile)
Run on the written DXF, so it checks what the shop receives:

| check | FAIL when |
|---|---|
| units | `$INSUNITS` not 4 (0 = WARN, read as mm) |
| entity types | (WARN) cut entities other than LINE/ARC/CIRCLE |
| contours | an open contour (loose end), two contours touching or crossing, duplicate entities |
| part size | smaller or larger than the profile's limits for that thickness (rotated bounding box) |
| narrow strip | narrower than the profile's width for its length |
| min hole | a round hole below the minimum diameter for the thickness |
| min slot | another cut-out narrower than the minimum slot (its largest inscribed circle); WARN for a narrower part of a wider cut-out, and FAIL for a notch in the outline narrower than a slot |
| min dam | material between two contours (hole to hole, hole to outline) below the minimum |
| narrow material | (WARN) a thin finger or sharp point narrower than the minimum dam |
| merged cut-outs | (WARN) a cut-out that is two wide openings joined by a narrow passage, or has a long narrow arm: usually two features that merged by accident |
| engraving | engraving touching a cut, outside the part or over a cut-out; WARN closer than `engrave_gap` |
| start points | a start point off its contour, two on one contour; WARN in a narrow cut-out |
| file name | (WARN) material, thickness or quantity missing from the name |
| DXF = part | the DXF's area differs from the solid's volume / t by more than 0.1 % |

A rule marked `verified = false` in the profile only warns.

## Profiles
`assets/profiles/<name>.toml`. Thickness-dependent rules have rows `{t_min, t_max, value[, per_t]}` meaning
`t_min < t <= t_max`; `per_t = true` multiplies by t. Each rule (or row) has `source` and `verified`. Keys:
`min_hole`, `min_slot`, `min_dam`, `corner_radius`, `corner_hole`, `part_min`, `part_max` (`[w, l]`),
`narrow_strip` (+ `table` of `[length from, to, min width]`), `cut_tolerance` (`sizes` column bounds and `values`
per row), `engrave_gap`, `start_point_min_r`, `tolerance_note`; `[dxf]` gives layers, colours, `start_points` and
the allowed cut entities.

- `laser-generic`: conservative rules of thumb (hole, slot, dam ≥ t), all unverified: they warn only.
- `247tailorsteel`: a worked example from 247TailorSteel's guidelines page, with dates; values the page shows only
  ambiguously are unverified.

To add a shop: copy one, fill every value from the shop's own guidelines page with the URL and date, set
`verified = true` only for values you read there, and pass `profile="<file stem>"` (or put it in the house
folder's `profiles/`).

## Checking DXFs from other CAD
`python <skill>/scripts/check.py FILE_OR_FOLDER --profile 247tailorsteel [--t 3] [--out DIR]` prints every
finding and writes `dxf-check.md` with `--out`. The thickness comes from `--t` or the file name (`..._t3_...`). Exit
code 1 if anything FAILs. Polylines (also with bulges), splines and ellipses are read (flattened) for the checks.

## Imported parts
A DXF drawn elsewhere can be the master of a part: `from codecad.laser import flat_from_dxf` and
`def build(p): return flat_from_dxf("plate.dxf")` (a relative path is taken from the folder of part.py). The largest outline and the cut-outs inside it become the face
(engraving is kept); the drawing, STEP, mass and checks then work as for a scripted part. Its sizes are not
parameters, so give the dimensions' expected values from the source drawing.
