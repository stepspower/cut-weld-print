# code-cad API for part.py

`from codecad import F, Params, Part` (make puts the skill's `scripts/` folder on the path).

## Contents
- Params
- Part
- Selectors (F)
- Drawing spec (d)
- Heat-set inserts (printed parts)
- Command line
- Messages and fixes

## Params
```python
P = Params(board=22.0, clearance=0.25).derive(inner=lambda p: p.board + 2 * p.clearance)
p.inner            # read-only access; unknown names raise AttributeError listing the known ones
P.replace(board=18.0)   # a variant
```
Every size used by `build()` (and any helper function it calls) comes from here. The untracked-number check scans
every function in part.py except `drawing()`; allowed literals: 0, 1, 2, 0.5, 90, 180, 360. Parameters never read
are listed as a warning.

## Part
| field | default | meaning |
|---|---|---|
| name, number, rev | | title block; the number and name also name the files and the STEP product |
| qty | 1 | quantity |
| material | "PLA" | key in `assets/materials.toml` (or the house folder's copy) |
| process | "fdm" | "fdm" printed part, or "laser" (build returns a flat face; see laser.md) |
| thickness | None | laser: plate thickness in mm |
| profile | None | file in `assets/profiles/` (or the house folder's `profiles/`); None = fdm-generic / laser-generic |
| print_down | "-z" | model face on the bed: -x +x -y +y -z +z; STL/3MF are written in this orientation, the STEP as modelled |
| print_why | "" | the reason, printed on the drawing; empty fails check 7 |
| projection | "first" | "first" (ISO E) or "third" |
| sheet, scale | None | force e.g. "A3", "2:1"; None = choose |
| author, date | "", today | title block |
| assumptions | [] | listed in the report |
| bought | [] | `Bought(name, url, used, state)` records of bought-in parts (see release.md) |

## Selectors (F)
A selector names one feature by a point near it; it is resolved against the built solid on every run.

| selector | finds | use as |
|---|---|---|
| `F.plane(axis, pt)` | a flat face whose normal is along `axis` ('x', 'y', 'z') | a position along `axis` |
| `F.cyl(pt)` | a cylindrical face (hole, boss, round, profile arc) | its centre (along the two other axes), its size in `dia`/`rad` |
| `F.cyl(pt).ext("+x")` | the extreme of that cylinder along +x (or -x, +y, ...) | a position: centre + r |
| `F.edge(pt)` | a straight edge | its position along the axes it does not run along |
| `F.face(pt)` | any face | `derived(...)` |

`tol=` (default 1.0 mm) is the largest allowed distance from the point to the feature. Equal distances to two
different features are reported as "several matches".

## Drawing spec (d)
| call | does |
|---|---|
| `d.views("front", "left", "iso")` | orthographic views (front, top, left, right, bottom, rear) and optionally an iso view (no dimensions on it) |
| `d.hdim(view, a, b, expect, name=None, side=None, n=1)` | horizontal distance in that view; side "bottom"/"top", None = the nearer side; `n` > 1 = a pattern of n equal spaces, expect = one pitch, every member checked |
| `d.vdim(view, a, b, expect, name=None, side=None, n=1)` | vertical distance; side "left"/"right" |
| `d.dia(view, cyl, expect, name=None, angle=None, n=1)` | Ø of a cylinder seen end-on in that view; `n` equal ones, count checked; the leader finds a clear angle unless `angle=` (degrees) is given |
| `d.rad(view, cyl, expect, name=None, angle=None, n=1)` | R of an arc seen end-on (leader as for `dia`) |
| `d.derived(sel, why, axes=None, n=1, **values)` | the feature is fixed by others; `why` becomes a note; `axes="x"` excuses only those positions (its size and other positions still need dimensions); `n` > 1 on a cylinder covers all n of that size (count checked) |
| `d.note(text, **values)` | a note; `{name}` = measured value of the dimension called `name`; values may be numbers or `lambda m: ...` of the measured values |

`prefix=` / `suffix=` on `hdim`/`vdim` add text around the measured value (e.g. `suffix=" (2x)"`).
Measured values print with up to two decimals, trailing zeros dropped.

## Heat-set inserts (printed parts)
| call | does |
|---|---|
| `insert_hole(size="M3", maker=None)` | the maker's numbers for one insert (`assets/inserts.toml`, ruthex by default; "cnckitchen" or a house maker): `od`, `pilot`, `length`, `hole` (maker's finished Ø), `d` (hole + the profile's `insert_hole_offset`: model and dimension this), `depth`, `wall`, `article`, `source`, `verified` |
| `Insert(size, at, axis=(0, 0, -1), maker=None, depth=None, through=False, mate_hole=None)` | one insert: `.hole` is the solid to subtract; `at` = centre of the hole's mouth, `axis` into the material; build() returns `(solid, [Insert, ...])` and make runs check 8 on each; see printing.md |

## Command line
```
python <skill>/scripts/make.py part.py [--out DIR] [--house DIR] [--no-png]
python <skill>/scripts/check.py DXF_OR_FOLDER [--profile NAME] [--t MM] [--out DIR]
python <skill>/scripts/release.py part.py --by NAME [--note TEXT] [--house DIR] [--publish]
python <skill>/scripts/env_check.py
```
Outputs in DIR (default `out/` next to part.py): `<number>_<name>_rev<rev>.step/.pdf/.png`, `.stl/.3mf`
(printed) or `..._<material>_t<t>_qty<n>.dxf` (laser), `report.md`, `checks.json`. A house folder may hold `house.py` (STYLE dict, `NUMBER` regex for drawing numbers,
`title_block(cv, box, info)`), `materials.toml` and `profiles/`.

## Messages and fixes
| message | meaning | fix |
|---|---|---|
| `F.plane(...): no match (nearest ... is 2.4 mm away)` | the point is not on such a face, or the geometry is not where the parameters say | put the point on the face; if the face really moved, the geometry code ignores a parameter |
| `several matches` | the point is as close to two features | move the point onto one of them |
| `measured 16.75, expected 17` | the solid disagrees with the parameters | fix build() (often a typed number) or the expect value |
| `z=17 is not tied to the other z positions` | a face position no dimension reaches | add a dimension to it (from a face already dimensioned) |
| `size of cylinder r1.5 ... not dimensioned` | an arc or hole without Ø/R | `d.rad`/`d.dia`, with `n=` for equal ones |
| `slanted flat face ... neither dimensioned nor declared derived` | a face at an angle | `d.derived(F.face(pt), "why it is where it is")`, and dimension the corner where it starts |
| `corner where the slanted flat face ... starts` | the start of a slanted face is not located | dimension that edge: `F.edge(pt)` |
| `declared 2x, the solid has 3` | `n=` does not match the count of equal cylinders | correct `n` |
| `line N: 3.5 in profile() is not a parameter` | a typed number in geometry code | make it a parameter |
| `text '4' runs off the frame` / `overlaps` | layout | change `side=` or `angle=` of that dimension |
| `min wall ... could not be measured` | no sample hit the solid | report it; check the solid is closed |
| `pattern 3x 80: nothing like ... at x=40` | a pattern member is missing or off its pitch | fix build() or `n`/the pitch |
| `derived R10 declared 4x, the solid has 2` | `n=` on derived does not match | correct `n` |
| `edge of type BSPLINE ...` (laser) | the profile has a spline | build it from lines and arcs |
| `[6] ... < Ø6 at t12` | a fabricator rule fails | change the part, or the profile if the rule is wrong (with a source) |
