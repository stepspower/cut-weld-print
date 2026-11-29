# Cut, Weld, Print

**CAD for laser cutting, welding and 3D printing**: laser-cut DXF for sheet metal, welded steel
assemblies, STL/3MF print files, STEP models and dimensioned engineering drawings, from a plain-language brief.

Turn a brief — a few sentences, a sketch, a list of dimensions — into a part you can send straight to a laser
cutter or a 3D printer. Claude writes one parametric [build123d](https://github.com/gumyr/build123d) script, and
the skill's scripts build every output from it and check them.

Made for the European way of working: metric, ISO fasteners, A-series sheets at ISO 5455 scales, **first-angle projection by
default**, EN steel grades (S235, S355) and a ready-made profile for **247TailorSteel**, the online laser-cutting
service: DXFs are checked against its published cutting guidelines, stock list and tolerance table (or against
your own shop's profile).

- **Laser-cut plates:** DXF in the layer, unit and file-name conventions a sheet-metal shop expects, with start
  points, checked against that shop's published cutting rules (minimum hole, slot and web, part size, narrow strips,
  engraving, stock thickness). The check also works on DXF files made in any other CAD.
- **3D-printed parts:** STL and 3MF, checked for closed meshes, bed fit, overhangs, wall thickness and a stated
  print orientation. Brass **heat-set threaded inserts** (ruthex, CNC Kitchen; M2-M8) get the maker's hole plus a
  print allowance, and are checked for depth, wall around the insert and the mating screw hole; a test coupon sets
  the allowance for your printer.
- **Welded assemblies of laser-cut plates:** tab-and-slot joints sized to fit worst case (thickness tolerance, cut
  tolerance, position error), weld gaps, interference, one-move fit-up and build order, engraved item numbers, a
  parts list with lifting weight, and ISO bolts, nuts and washers with sourced sizes.
- **Every part:** a STEP model, a dimensioned PDF workshop drawing with title block, and a check report.

![Laser plate drawing with engraved positioning ticks](examples/laser-plate.png)

## What makes it different

- **Welded assemblies of laser-cut plates, designed to fit.** Tab-and-slot joints are sized worst case from the
  plate thickness tolerance, the shop's cut tolerance and the position error, including joint loops (a plate tabbed
  into two plates that are themselves joined). Then it checks weld gaps, interference, that each plate goes on with
  one straight move, the build order, engraved item numbers, the parts list and the lifting weight.
- **The drawing is checked against the design, not only against the solid.** Views are hidden-line projections and
  every dimension is measured from the solid, then compared with the value the parameters say it must have: a
  mismatch fails. Every hole, face position and radius must be dimensioned or declared derived (coverage check), a
  number typed into the geometry code instead of a named parameter fails, and notes are filled in from the
  measurements. Claude never types a number onto the sheet. First-angle (ISO E) by default, third-angle on request.
- **Shop rules carry their source.** Each rule in a fabricator profile has a source, a date and a `verified` flag,
  and an unverified rule can only warn. The bundled `247tailorsteel` profile (a European laser-cutting service)
  is a worked example; this project is not affiliated with 247TailorSteel. Copy it for your own shop or printer.
- **Hardware data is sourced, not remembered.** Clearance holes (ISO 273), bolts, nuts and washers (ISO 4017, 4762,
  4032, 7089), bonded-anchor fixture holes (from the anchors' ETAs and EOTA TR 029) and heat-set insert holes (from
  the insert makers' own drawings) are tables with sources.
- **Release control.** A draft always writes every output, with failed checks in red on the drawing. A release
  refuses any failed check, unconfirmed bought-in parts, or changed geometry under an old revision letter; it keeps
  a geometry signature per revision and never reuses a revision letter or a retired item number.

### Your own house style

A house-style folder (`--house <folder>`, kept outside the skill) can add your logo and title block, enforce your
drawing-number format and run your own publish step on release. This drawing is the example plate above, drawn in
the house style of Step's Power Services, the Amsterdam workshop where this skill is built and used:

![House-style example: Step's Power Services title block](examples/house-style-sps.jpg)

| Weldment: assembly page | Weldment: one plate | Printed part |
|---|---|---|
| ![Weldment assembly page](examples/weldment-assembly.png) | ![Weldment plate page](examples/weldment-plate.png) | ![Printed part](examples/printed-part.png) |

## Install

- **claude.ai and Cowork:** add Cut, Weld, Print from the plugin directory.
- **Claude Code:** `/plugin install cut-weld-print --marketplace stepspower/cut-weld-print` (Claude Code 2.1.275 or
  later), or from the shell `claude plugin marketplace add stepspower/cut-weld-print` and then
  `claude plugin install cut-weld-print@stepspower-cut-weld-print`.
- The plugin holds one skill, `code-cad`; Claude uses it on its own when you ask for a part or drawing.

## Using it

Ask Claude for a part, for example:

> Design a 100 x 60 x 3 mm S235 laser-cut plate with 4 x Ø6.5 holes 10 mm in from the corners.

> Design a 10 mm steel wall plate for a 100 mm wide I-beam, fixed with 4 x M16 chemical anchors. I need a STEP
> file, a drawing and a DXF for the laser cutter.

Claude states every size the brief did not give as an assumption in the report. In our tests a simple plate took
30-65 s in Claude Code with the packages installed, and the wall-plate brief above took about 2.5 minutes on
claude.ai including the package install.

This is the part script Claude wrote for the laser plate above; `make.py` turns it into the DXF, STEP, drawing
and report. The skill's `assets/templates/` hold one passing example per part type.

<details><summary>Example part script (laser plate with engraved ticks)</summary>

```python
"""Example: wall plate for a welded-on beam, with engraved positioning ticks."""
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
```

</details>

## Requirements, and what the plugin runs and fetches

- **Python 3.11+** and the pinned packages in `skills/code-cad/scripts/requirements.txt` (build123d 0.13 with
  OpenCASCADE, ezdxf, shapely, matplotlib, numpy, lib3mf and their dependencies, about 870 MB installed).
- **Network, once:** when the packages are missing, the skill tells Claude to run `scripts/install_env.py`. It
  creates `.venv` in the work folder and installs the pinned packages from PyPI with
  [uv](https://github.com/astral-sh/uv). If uv is not on the PATH, it is first installed from PyPI into its own
  `.venv-uv` folder; uv may download a standalone Python 3.11 build (python-build-standalone) when none is
  installed. If that route fails it falls back to `python -m venv` and `pip`. Nothing is installed into the
  system Python, and nothing else is downloaded.
- **No data leaves your machine.** The scripts make no network requests, collect no telemetry and read no
  credentials. They read the part script and the skill's own data files, and write outputs only to the output
  folder you name, plus a `released/` folder (with its `CHANGELOG.md`) next to the part script when you ask for a
  release. A house-style folder you supply with `--house` can add your own title block or publish step; that is
  your own code.
- **Where it works:** Claude Code, and claude.ai / Cowork where the code sandbox can install Python packages.
  The plugin has no hooks, MCP servers or commands; it is one skill.

## Limits

This is a drafting and manufacturing-file tool, not a structural calculation: it checks fit, geometry and shop
rules, not strength. Loads, welds and anchors must be checked by a competent person. Rules from a profile are only
as good as their source; confirm them with your shop. Sheet metal bending is not covered.

## License

Apache-2.0, see [LICENSE](LICENSE). The bundled tables cite their sources; standards and maker data remain those
owners' work.
