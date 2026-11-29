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
  print orientation.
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
  4032, 7089) and bonded-anchor fixture holes (from the anchors' ETAs and EOTA TR 029) are tables with sources.
- **Release control.** A draft always writes every output, with failed checks in red on the drawing. A release
  refuses any failed check, unconfirmed bought-in parts, or changed geometry under an old revision letter; it keeps
  a geometry signature per revision and never reuses a revision letter or a retired item number.

### Your own house style

A house-style folder (`--house <folder>`, kept outside the skill) can add your logo and title block, enforce your
drawing-number format and run your own publish step on release. This drawing is the example plate above, drawn in
the house style of Step's Power Services, the Amsterdam workshop where this skill is built and used:

![House-style example: Step's Power Services title block](examples/house-style-sps.png)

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

`examples/laser-plate.py` is a complete part script; the skill's `assets/templates/` hold one passing example per
part type.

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
