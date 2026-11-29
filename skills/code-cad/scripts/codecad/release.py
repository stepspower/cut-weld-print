"""Release: build a part or assembly without the DRAFT mark, store the files as built with a geometry signature,
and refuse what must not be released.

Refused:
- any FAIL in the build (a draft never blocks; a release does);
- a bought-in record still in state "open";
- a revision letter below the last released one;
- the same letter as the last release with a different geometry (bump the letter, with a change-log line);
- a new letter without a change-log line (--note), except the first release.

The signature is taken from the output files, not from the script: the STEP's solids (name, volume, bounding box),
every DXF's cut and engrave entities in a canonical order, and the measured dimensions from checks.json. So it also
catches a change made by a library update or a typed number in a helper.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import pathlib
import re
import shutil

import ezdxf

RELEASED_DIR = "released"
STATES = ("open", "maker data", "measured", "accepted")      # bought-in record states (api.Bought)


class Refused(Exception):
    pass


class NothingToDo(Exception):
    """The same letter with the same geometry is already released: not an error."""


def _r(v, nd=3):
    return round(float(v) + 0.0, nd) + 0.0


def dxf_signature(path):
    doc = ezdxf.readfile(path)
    ents = []
    for e in doc.modelspace():
        lay = e.dxf.layer.upper()
        if lay.startswith("START"):
            continue                                   # start points move freely; the contour does not
        t = e.dxftype()
        if t == "LINE":
            a, b = sorted([(_r(e.dxf.start.x), _r(e.dxf.start.y)), (_r(e.dxf.end.x), _r(e.dxf.end.y))])
            ents.append((lay, t, a, b))
        elif t == "ARC":
            ents.append((lay, t, _r(e.dxf.center.x), _r(e.dxf.center.y), _r(e.dxf.radius),
                         _r(e.dxf.start_angle % 360, 2), _r(e.dxf.end_angle % 360, 2)))
        elif t == "CIRCLE":
            ents.append((lay, t, _r(e.dxf.center.x), _r(e.dxf.center.y), _r(e.dxf.radius)))
        else:
            ents.append((lay, t, str(e.dxf.handle)))
    ents.sort(key=repr)
    return dict(entities=len(ents), sha=hashlib.sha256(repr(ents).encode()).hexdigest()[:16])


def step_signature(path):
    from build123d import import_step
    shape = import_step(str(path))
    out = []
    for s in shape.solids():
        bb = s.bounding_box()
        faces = sorted((f.geom_type.name if hasattr(f.geom_type, "name") else str(f.geom_type), _r(f.area, 1),
                        tuple(_r(v, 2) for v in tuple(f.center()))) for f in s.faces())
        out.append(dict(name=getattr(s, "label", "") or "", volume=_r(s.volume, 1),
                        bbox=[_r(bb.min.X, 2), _r(bb.min.Y, 2), _r(bb.min.Z, 2), _r(bb.max.X, 2), _r(bb.max.Y, 2),
                              _r(bb.max.Z, 2)],
                        faces=len(faces), face_sha=hashlib.sha256(repr(faces).encode()).hexdigest()[:12]))
    out.sort(key=lambda d: (d["name"], d["volume"], d["bbox"], d["face_sha"]))
    return out


def signature(out_dir):
    """Geometry signature of a build's output folder."""
    out_dir = pathlib.Path(out_dir)
    cj = json.loads((out_dir / "checks.json").read_text(encoding="utf-8"))
    sig = dict(solids=[], dxf={}, dimensions=[])
    built = set(cj.get("files", []))                  # only this build's files, not an older letter's in the folder
    for p in sorted(out_dir.glob("*.step")):
        if p.name in built:
            sig["solids"] += step_signature(p)
    for p in sorted(out_dir.glob("*.dxf")):
        if p.name in built:
            sig["dxf"][re.sub(r"_qty\d+", "", _strip_rev(p.name))] = dxf_signature(p)   # qty is in items
    sig["dimensions"] = sorted(([d.get("name") or "", d.get("view") or "", d.get("kind") or "",
                                 None if d.get("value") is None else _r(d["value"], 3)]
                                for d in cj.get("dimensions", [])), key=repr)
    sig["material"] = [cj.get("material"), cj.get("thickness")]
    sig["qty"] = cj.get("qty")
    sig["items"] = sorted([it.get("name"), it.get("material"), it.get("t"), it.get("qty")]
                          for it in cj.get("items", []))
    sig["joints"] = hashlib.sha256(json.dumps(cj.get("joints", []), sort_keys=True, default=str).encode()
                                   ).hexdigest()[:16] if cj.get("joints") else None   # tab and slot sizes, fit
    sig["notes"] = cj.get("notes", [])                 # the drawing's notes (weld note, tolerances, how to make it)
    sig["sha"] = hashlib.sha256(json.dumps({k: v for k, v in sig.items() if k != "sha"}, sort_keys=True)
                                .encode()).hexdigest()[:16]
    return sig


def _strip_rev(name):
    return re.sub(r"_rev[A-Z]+", "", name)


def diff(a, b):
    """What differs between two signatures, in words."""
    out = []

    def label(sol, i):
        return f"solid '{sol['name']}'" if sol["name"] else f"solid {i + 1} (bbox {sol['bbox']})"
    sa, sb = a["solids"], b["solids"]
    if len(sa) != len(sb):
        out.append(f"{len(sa)} solids -> {len(sb)}")
    for i, (x, y) in enumerate(zip(sa, sb)):
        if x != y:
            what = [f"volume {x['volume']} -> {y['volume']}"] if x["volume"] != y["volume"] else []
            what += [f"bbox {x['bbox']} -> {y['bbox']}"] if x["bbox"] != y["bbox"] else []
            what += ["faces changed"] if x.get("face_sha") != y.get("face_sha") and not what else []
            out.append(f"{label(x, i)}: {', '.join(what) or 'changed'}")
    for k in sorted(set(a["dxf"]) | set(b["dxf"])):
        if a["dxf"].get(k) != b["dxf"].get(k):
            out.append(f"DXF {k} changed")
    da = {tuple(d[:3]): d[3] for d in a["dimensions"]}
    db = {tuple(d[:3]): d[3] for d in b["dimensions"]}
    for k in sorted(set(da) | set(db), key=repr):
        if da.get(k) != db.get(k):
            out.append(f"dimension {k[0] or k[2]} ({k[1]}): {da.get(k)} -> {db.get(k)}")
    for k, what in (("material", "material"), ("items", "items (name, material, t, qty)"),
                    ("joints", "tabs, slots or their fit"), ("notes", "notes")):
        if a.get(k) != b.get(k):
            out.append(f"{what}: {a.get(k)} -> {b.get(k)}" if k == "material" else f"{what} changed")
    return out or ["no difference found"]


def releases(part_dir, number=None):
    """Earlier releases in part_dir, oldest first: [(rev, record)]; only those of `number` when it is given."""
    root = pathlib.Path(part_dir) / RELEASED_DIR
    out = []
    if root.is_dir():
        for d in root.iterdir():
            f = d / "release.json"
            if f.is_file():
                rec = json.loads(f.read_text(encoding="utf-8"))
                if number is None or rec.get("number") == number:
                    out.append((rec["rev"], rec))
    out.sort(key=lambda r: _rev_key(r[0]))
    return out


REV = re.compile(r"[A-Z]{1,3}")


def _rev_key(rev):
    return (len(rev), rev)                             # A < B < ... < Z < AA


def check_bought(bought):
    """Refusal reasons from bought-in records (api.Bought)."""
    bad = []
    for b in bought:
        if b.state not in STATES:
            bad.append(f"bought-in '{b.name}': state {b.state!r} is not one of {', '.join(STATES)}")
        elif b.state == "open":
            bad.append(f"bought-in '{b.name}' is still open: confirm its dimensions from {b.url or 'the maker'} "
                       "(state 'maker data', 'measured' or 'accepted')")
        if b.state != "open" and not b.url and b.state == "maker data":
            bad.append(f"bought-in '{b.name}': state 'maker data' needs the maker's page (url=)")
    return bad


def release(part_path, by, note="", house_dir=None, publish=False, today=None):
    """Release the part or assembly at part_path. Returns (release dir, record, messages); raises Refused."""
    from .make import load_module, make
    part_path = pathlib.Path(part_path).resolve()
    part_dir = part_path.parent
    mod = load_module(part_path, "codecad_release_probe")
    head = getattr(mod, "ASM", None) or getattr(mod, "PART")
    number, rev = head.number, head.rev
    if not by:
        raise Refused("a release needs a name: --by")
    if not isinstance(rev, str) or not REV.fullmatch(rev):
        raise Refused(f"rev {rev!r} is not a revision letter: use capitals A, B, ... Z, AA (ISO 7200)")
    msgs = []
    reasons = check_bought(getattr(head, "bought", []))
    others = sorted({rec.get("number") for _r_, rec in releases(part_dir)} - {number})
    if others:
        reasons.append(f"{part_dir / RELEASED_DIR} holds releases of {', '.join(map(str, others))}: one part (number) "
                       "per folder, so its history cannot be mixed up")
    dest = part_dir / RELEASED_DIR / rev
    log0 = part_dir / RELEASED_DIR / "CHANGELOG.md"
    logged = log0.exists() and f"- {number} rev {rev}," in log0.read_text(encoding="utf-8")
    if logged and not (dest / "release.json").exists():
        reasons.append(f"CHANGELOG.md says {number} rev {rev} was released, but its record released/{rev}/release.json "
                       "is gone: restore it (a released letter is never reused) or set the next letter")
    elif dest.exists() and not (dest / "release.json").exists():
        reasons.append(f"{dest} exists without a release record: rev {rev} may have been released and its record "
                       "lost; look at it, and remove it by hand only if it never left the house")
    # build once as a draft into staging and look at it
    stage = part_dir / RELEASED_DIR / ".staging"
    if stage.exists():
        shutil.rmtree(stage)
    checks, counts = make(part_path, stage, house_dir, png=False, quiet=True)
    fails = [c for c in checks if c[2] == "FAIL"]
    reasons += [f"[{c[0]}] {c[1]}: {c[3]}" for c in fails]
    sig = signature(stage)
    prev = releases(part_dir, number)
    if prev:
        last_rev, last = prev[-1]
        if _rev_key(rev) < _rev_key(last_rev):
            reasons.append(f"rev {rev} is below the last release {last_rev}")
        elif rev == last_rev:
            if last["signature"]["sha"] == sig["sha"]:
                shutil.rmtree(stage, ignore_errors=True)
                raise NothingToDo(f"{number} rev {rev} is already released ({last['date']}) with this geometry; "
                                  "nothing to do")
            reasons.append(f"the geometry differs from released rev {rev} ({'; '.join(diff(last['signature'], sig)[:6])})"
                           f": set the next letter in the script and give a change-log line with --note")
        elif any(r_ == rev for r_, _x in prev):
            reasons.append(f"rev {rev} was released before (not the last): a letter is never reused")
        elif not note:
            reasons.append(f"rev {rev} after {last_rev} needs a change-log line: --note \"what changed\"")
    if reasons:
        shutil.rmtree(stage, ignore_errors=True)
        raise Refused(f"{number} rev {rev} not released:\n- " + "\n- ".join(reasons))
    # the release build: no DRAFT mark, stored as built
    date = today or _dt.date.today().isoformat()
    if dest.exists():                                  # same letter, its record says the same number: rebuilt
        shutil.rmtree(dest)
    checks, counts = make(part_path, dest, house_dir, png=True, quiet=True,
                          status=dict(status="RELEASED", by=by, date=date))
    sig2 = signature(dest)
    if sig2["sha"] != sig["sha"]:
        shutil.rmtree(dest, ignore_errors=True)        # never leave files marked RELEASED that are not
        shutil.rmtree(stage, ignore_errors=True)
        raise Refused("the release build differs from the checked build (" + "; ".join(diff(sig, sig2)[:4]) +
                      "): the script is not deterministic")
    shutil.rmtree(stage, ignore_errors=True)
    rec = dict(number=number, rev=rev, date=date, by=by, note=note, counts=counts, signature=sig2,
               files=sorted(p.name for p in dest.iterdir() if p.is_file()),
               bought=[dict(name=b.name, url=b.url, used=b.used, state=b.state)
                       for b in getattr(head, "bought", [])])
    cj = json.loads((dest / "checks.json").read_text(encoding="utf-8"))
    if "items" in cj:
        rec["items"] = cj["items"]
    (dest / "release.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    log = part_dir / RELEASED_DIR / "CHANGELOG.md"
    line = f"- {number} rev {rev}, {date}, released by {by}: {note or 'first release'}\n"
    log.write_text((log.read_text(encoding="utf-8") if log.exists() else f"# {number}: releases\n\n") + line,
                   encoding="utf-8")
    msgs.append(f"released {number} rev {rev} to {dest}")
    if house_dir and (pathlib.Path(house_dir).resolve() / "house.py").exists():
        from .make import load_module as _lm
        hmod = _lm(pathlib.Path(house_dir).resolve() / "house.py", "codecad_house")
        if hasattr(hmod, "publish"):
            msgs += hmod.publish(dest, rec, dry_run=not publish)
    return dest, rec, msgs


def previous_items(part_dir, number=None):
    """Item numbers of every earlier release: ({name: item} from the latest release naming it, every number ever
    used). Items are frozen once released, and a retired item number is never given to another part."""
    names, used = {}, set()
    for _rev, rec in releases(part_dir, number):
        for it in rec.get("items", []):
            names[it["name"]] = it["item"]
            used.add(it["item"])
    return names, used


def draft_vs_release(part_dir, out_dir, rev, number=None):
    """For a draft build: (result, text) comparing it with the release of the same letter, or None."""
    prev = dict(releases(part_dir, number))
    if rev not in prev:
        return None
    sig = signature(out_dir)
    if sig["sha"] == prev[rev]["signature"]["sha"]:
        return ("PASS", f"same geometry as released rev {rev} ({prev[rev]['date']})")
    return ("WARN", f"differs from released rev {rev}: {'; '.join(diff(prev[rev]['signature'], sig)[:4])}; set the "
                    "next letter before releasing")
