# Release, revisions and bought-in parts

## Contents
- Draft and release
- Running a release
- What is refused
- Bought-in parts
- Items stay frozen
- House publish hook

## Draft and release
Every `make` build is a **DRAFT**: watermarked, with failed checks in red, free to change. A release builds the same
script without the watermark, stores the files as built, and records a **geometry signature**:
- every STEP solid's volume, bounding box and faces (type, area and centre of each);
- every DXF's cut and engrave entities in a canonical order;
- every measured dimension, the material and thickness, the drawing's notes;
- for an assembly also the items (name, material, t, qty) and every joint's tabs, slots and fit.

The signature comes from the output files, so a change anywhere (a typed number in a helper, a library update)
shows.

The revision letter is the `rev` set in the script (`Part(rev="B")` / `Assembly(rev="B")`): capitals, A to Z, then
AA. After a release, any change needs the next letter and a change-log line. A released letter is never reused. One
part or assembly number per folder: `released/` holds the history of that number only.

## Running a release
```
python <skill>/scripts/release.py part.py --by "A. Name" [--note "what changed"] [--house DIR] [--publish]
```
- It builds once as a check, then again as the release.
- It writes `released/<rev>/` next to the script: the files, `release.json` (signature, counts, items, bought-in
  records), and a line in `released/CHANGELOG.md`.
- The drawing's status reads `RELEASED <date> <name>`.
- Exit code 0 means released (or already released with this geometry); 2 means refused, and the reasons are
  printed. A refused or failed release leaves no files marked RELEASED.

After a release, every draft `make` compares itself with the release of the same letter: check `R` PASSes when
the geometry is the same, and WARNs with the differences when it is not ("set the next letter").

## What is refused
| refusal | fix |
|---|---|
| any FAIL in the build | fix it; a draft never blocks, a release does |
| `bought-in 'X' is still open` | confirm its dimensions (state below) |
| `the geometry differs from released rev A (...)` | set `rev="B"` in the script and give `--note` |
| `rev B after A needs a change-log line` | `--note "hole 11 -> 13 for M12"` |
| `rev A is below the last release B` | set the next letter after the last release |
| `already released ... nothing to do` | (not an error, exit 0: the same letter and the same geometry) |
| `rev 'a' is not a revision letter` | capitals only: `rev="A"` |
| `released/ holds releases of X` | one part number per folder: give this part its own folder |
| `CHANGELOG.md says rev C was released, but its record ... is gone` | restore `released/C/`, or set the next letter |
| `rev C was released before (not the last)` | set the next letter after the last release |

## Bought-in parts
A design that relies on a bought part's dimensions (an inlet's hole pattern, a bearing's bore) records it:

```python
from codecad import Bought
PART = Part(..., bought=[Bought("CEE inlet 32A", url="https://maker.example/datasheet.pdf",
                                used="flange 85.7 sq, 4x D5.5 on 69.5 x 69.5", state="maker data")])
```
| state | meaning |
|---|---|
| `open` | not confirmed yet: WARN in a draft, release refused |
| `maker data` | read from the maker's own page or datasheet (give `url`) |
| `measured` | measured on a sample |
| `accepted` | accepted as is; test on the first parts |

The report lists them in a table; `release.json` keeps them.

## Items stay frozen
In an assembly the item numbers (and so the engraved codes and DXF names) are assigned in build order. Once a rev is
released they are frozen: a later build gives every plate name its number from the latest release that had it, and
new plates the next number never used in any release, even when the build order changes. A removed plate's number is
retired, not given to another plate.

## House publish hook
A house folder's `house.py` may define `publish(dest, record, dry_run=True)`, returning lines to print. `release.py`
calls it after a release. It is a dry run unless `--publish` is given. Use it, for example, to copy the released
folder to a document store.
