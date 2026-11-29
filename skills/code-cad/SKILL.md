---
name: code-cad
description: CAD for laser cutting, welding and 3D printing. Turns a brief (text, sketch, dimensions) into a part that can be made directly - laser-cut DXF files for sheet metal that a shop such as 247TailorSteel accepts (also tab-and-slot weldments of several plates), STL and 3MF files ready to slice, a STEP model, a dimensioned PDF engineering drawing with title block, and a check report - by writing a build123d part script and running checks on the outputs, including a fabricator's cutting rules. Use when asked to design, model, draw or dimension a part, a laser-cut or sheet-metal plate, a welded steel assembly, a bracket or a printable part, make a workshop, technical or engineering drawing, or check DXF files from any CAD against a laser cutter's rules.
license: Apache-2.0 (LICENSE.txt)
compatibility: Needs Python 3.11+ with build123d 0.13 (OpenCASCADE) and the pinned packages in scripts/requirements.txt; installing them needs network access once. Not usable in a sandbox without package installs.
metadata:
  version: "0.3.0"
---

# code-cad

You write one `part.py` (parameters, geometry, drawing spec); `scripts/make.py` builds it and writes every output,
then checks them. You never draw a view, place a dimension or type a number onto the sheet yourself: views come
from hidden-line projection of the solid, dimensions are measured from it, notes are filled from those measurements.
That is what keeps the drawing and the part in agreement.

It covers **printed parts** (FDM), **laser-cut plates** (DXF) and **weldments** of laser-cut plates joined by tabs
and slots. For a laser part read [references/laser.md](references/laser.md) as well; for a weldment
[references/weldment.md](references/weldment.md) (the script differs: `ASM` and plates instead of `PART`). For a
printed part with **heat-set threaded inserts** (or screws into plastic) read
[references/printing.md](references/printing.md) first.

## Workflow

1. **Environment.** Run `python <skill>/scripts/env_check.py` with the Python you will use. If it fails, start
   the install it prints **in the background** (`python3 <skill>/scripts/install_env.py > install.log 2>&1 &`)
   and do steps 2-3 while it runs; wait for `INSTALL DONE` in install.log, then use `.venv/bin/python` below.
2. **Read the brief.** Write down every number it gives, and every size it does *not* give that the part needs.
   Each missing size becomes an assumption in `Part.assumptions` (and is shown in the report). Ask the user only
   when an assumption would change what the part is for.
3. **Start from the template.** Copy `assets/templates/part_printed.py` (printed), `part_inserts.py` (printed,
   with heat-set inserts), `part_laser.py` (laser) or `weldment.py` (welded plates) to the work folder as `part.py`. It is a complete, passing example. Replace its
   contents and keep its structure:
   - `P = Params(...)`: **every** size, with a comment where it came from. Computed sizes with `P.derive(...)`.
   - `PART = Part(...)`: name, number, rev, qty, material (a key of `assets/materials.toml`), assumptions; for
     printing `print_down` and `print_why` (the face on the bed and why); for laser `process="laser"`,
     `thickness` and the fabricator `profile`.
   - `build(p)`: build123d code returning one solid (printed; `(solid, [Insert, ...])` with inserts) or one flat
     face in the XY plane (laser). Use only
     `p.<name>`; numbers other than 0, 1, 2, 0.5, 90, 180 and 360 fail the untracked-number check.
   - `drawing(d, p)`: views, dimensions, derived declarations and notes (see below and
     [references/api.md](references/api.md)).
4. **Run** `python <skill>/scripts/make.py part.py --out out` (add `--house <folder>` when the user has a house
   style). It prints every check that did not pass and exits 1 when one FAILs (all outputs are written anyway).
5. **Fix every FAIL**, run again, repeat. Then **look at the PNG** of the drawing (`out/*.png`) yourself: a passing
   layout check does not prove the drawing reads well.
6. **Deliver** the files in `out/`: `.step`, `.pdf`, `report.md` and `.stl` + `.3mf` (printed) or `.dxf` (laser),
   all written by make; do not write a separate report unless asked. Tell the user what was assumed and what
   failed or warned, from `report.md`.
7. **Release** only when the user asks for it: `python <skill>/scripts/release.py part.py --by NAME [--note ...]`.
   It refuses on any FAIL, an open bought-in record, or changed geometry under a released letter; see
   [references/release.md](references/release.md). Bought-in parts the design depends on go in `bought=[...]`.

To check DXF files made elsewhere: `python <skill>/scripts/check.py FILE_OR_FOLDER --profile <name>` (thickness
from `--t` or the file name).

A draft always writes all outputs, with failed checks in red on the drawing and in the report; a FAIL is never
hidden by skipping a check. Do not claim a check passed unless `report.md` says so.

## Model frame and views

X right, Y away from the viewer (depth), Z up, millimetres. The **front** view looks along +Y (X right, Z up),
**top** looks down, **left** is seen from the left. Default projection is **first-angle** (ISO E): the left view
is placed right of the front view, the top view below it. Set `Part(projection="third")` only when asked.

Put the part's main profile in the X-Z plane so the front view shows it. A profile drawn in build123d's sketch
plane (X-Y) becomes X-Z with `Pos(0, depth, 0) * Rot(90, 0, 0) * extrude(face, depth)`.

## Dimensions: select, then state what you expect

A dimension names two features by a point on each, plus the value the parameters say it must have. `make` finds
the features in the solid, measures them, prints the **measured** value, and fails if it differs from `expect`.

```python
x0 = F.plane("x", (0, mid, 10))                 # flat face, normal along x, the one nearest the point
hole = F.cyl((cx, mid, cz - r))                 # cylindrical face nearest the point (holes, arcs, rounds)
d.hdim("front", x0, F.plane("x", (p.W, mid, 10)), p.W, name="W")
d.vdim("front", F.plane("z", (1, mid, 0)), hole, p.cz, side="right")   # to a hole centre
d.hdim("front", bead_l.ext("+x"), bead_r.ext("-x"), p.opening)          # between two arc extremes
d.hdim("top", hole_1, hole_4, p.pitch, n=3)    # a pattern: "3× 80 (=240)", every hole in between is checked
d.dia("front", hole, p.hole_d, n=2)            # "2x Ø4.5": the count of equal holes is checked
d.rad("front", corner, p.r, n=4)              # leader angle is found automatically
```

Pick selector points that lie **on** the feature (mid-depth of an extruded face, a point on a hole's wall). A
point that is ambiguous or more than 1 mm from any such feature is an error, not a guess.

**Coverage (check 2).** Every flat-face position, hole/arc centre and radius must be tied to the rest by
dimensions, or declared derived:

```python
d.derived(F.face(mid_of_slanted_face), "The arm's flanks are tangent to the Ø{rim_d} rim.")
d.derived(F.cyl(pt), "Corners rounded R{r}, tangent to the edges.", axes="xy", n=4, r=p.corner_r)
```

A size that is only implied (a slot depth that is "20 - 3") fails coverage until it is dimensioned. When coverage
fails it names the coordinate and the face, e.g. `z=17 is not tied ... (plane z=17)`: add a dimension to it.

## Notes

Write notes with `{name}` placeholders of named dimensions, or functions of the measured values `m`:

```python
d.note("Fits a {board} mm board: {clr} clearance per side.", board=p.board,
       clr=lambda m: (m.inner - p.board) / 2)
```

`make` adds the general notes itself: units and tolerance, how to print it (from `print_down`/`print_why`), and
the mass basis. The title block shows the **solid** mass from volume x density; it says so, since infill lowers the
real weight.

## Layout

Sheet (A4, A3, A2) and scale (ISO 5455 steps) are chosen so everything fits and the smallest dimension reads at
least 3 mm on paper. A dimension goes on the side nearer both its features unless `side=` says otherwise; use
`side=` to spread them. Ø/R leaders find a clear angle themselves; give `angle=` only to override. If check 5
reports a collision, move that dimension's side; do not shrink text.

## Checks in the report

| # | what |
|---|---|
| 1 | one valid closed solid; size; mass (solid) with the density's source; STEP carries the part name |
| 2 | dimension coverage; 2b untracked numbers in the geometry code, unused parameters |
| 3 | every dimension found and measured equal to its parameter |
| 4 | notes filled from measurements |
| 5 | sheet layout: fits, no text collisions, nothing off the frame |
| 6 | laser DXF against the fabricator profile: units, entities, closed contours, min hole/slot/dam, part size, narrow strips, engraving, start points, file name, DXF = solid |
| 7 | STL and 3MF: closed, volume and size match the solid; fits the bed; overhangs; min wall; orientation stated |
| 8 | heat-set inserts: straight hole of the maker's size + print allowance, depth, wall around it, mating hole < pilot |
| W, A | weldments: tab-and-slot fit, weld gap, corners, edges, interference, one way round, build order, marks; items, lift weight, bolts, clearances (weldment.md) |
| B, R | bought-in records; comparison with the release of the same letter (release.md) |

Rules from a profile (`assets/profiles/*.toml`) carry a source and a `verified` flag: an unverified rule can only
WARN. The generic profiles (`fdm-generic`, `laser-generic`) are conservative rules of thumb; `247tailorsteel` is a
worked example of a real shop. For a known printer or shop, copy a profile, fill in values from the maker's own
page with source and date, mark them verified, and set `Part(profile=...)`. Materials (`assets/materials.toml`)
work the same way.

## References
- [references/api.md](references/api.md): every function of `part.py`, selector details, error messages and fixes.
- [references/laser.md](references/laser.md): laser parts, hole sizes for bolts and anchors, engraving, plates
  with a welded-on part, the DXF written, check 6, profiles, imported DXFs.
- [references/weldment.md](references/weldment.md): plates, plane(), joints, the tab-and-slot fit, bolts with
  sourced sizes, keep-out bodies, the multi-page drawing and the weldment checks.
- [references/release.md](references/release.md): release, revisions, signature, bought-in records, frozen items.
- [references/printing.md](references/printing.md): printed parts with heat-set threaded inserts: makers, hole
  rules with sources, `Insert`, check 8, the print-allowance coupon, inserts from an unknown kit.
