"""Resolve the drawing spec against the solid: measure every dimension (check 3), test dimension coverage (check 2),
find untracked numbers in build() (check 2b), and fill note text from measurements (check 4)."""
from __future__ import annotations

import ast
import inspect
import math
import textwrap

from .geom import AXES, CylRef, ExtRef, Features, FaceRef, SelectError, principal
from .views import frame

TOL = 0.01                               # measured vs expected, mm
ALLOWED = {0, 1, 2, 0.5, 90, 180, 360}   # numbers that may appear in build() without being a parameter


def fmt(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class Measured(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(f"no dimension named {k!r} (named: {', '.join(self)})") from None


def measure(spec, feats: Features):
    """Resolve and measure all dimensions; returns Measured {name: value}. Errors stay on the Dim."""
    m = Measured()
    for d in spec.dims:
        try:
            if d.kind in ("h", "v"):
                _N, X, Y = frame(d.view)
                d.axis = principal(X if d.kind == "h" else Y)
                if d.axis is None:
                    raise SelectError(f"view {d.view} is not square to the model axes")
                d.ra, d.rb = feats.resolve(d.a), feats.resolve(d.b)
                d.value = round(abs(d.rb.pos(d.axis) - d.ra.pos(d.axis)) / d.n, 4)
                if d.n > 1:
                    d.between = _pattern_members(feats, d)
            else:
                d.ra = feats.resolve(d.a)
                if not isinstance(d.ra, CylRef):
                    raise SelectError(f"{d.a!r} is not a cylinder")
                N, _X, _Y = frame(d.view)
                if d.ra.axis is None or principal(N) != d.ra.axis:
                    raise SelectError(f"{d.ra.desc} is not seen end-on in the {d.view} view")
                d.value = round(2 * d.ra.r if d.kind == "dia" else d.ra.r, 4)
                same = _same_size(feats, d.ra)
                if len(same) != d.n:
                    raise SelectError(f"{'Ø' if d.kind == 'dia' else 'R'}{fmt(d.value)} declared {d.n}x, "
                                      f"the solid has {len(same)}")
            if abs(d.value - d.expect) > TOL:
                d.error = f"measured {fmt(d.value)}, expected {fmt(d.expect)}"
        except SelectError as e:
            d.error = str(e)
            d.value = None
        if d.name and d.value is not None:
            m[d.name] = d.value
    for dv in spec.derivations:
        try:
            dv.ref = feats.resolve(dv.sel)
            dv.refs = [dv.ref]
            if dv.n > 1:
                if not isinstance(dv.ref, CylRef):
                    raise SelectError(f"derived(n={dv.n}) needs a cylinder, {dv.ref.desc} is not one")
                dv.refs = _same_size(feats, dv.ref)
                if len(dv.refs) != dv.n:
                    raise SelectError(f"derived R{fmt(dv.ref.r)} declared {dv.n}x, the solid has {len(dv.refs)}")
        except SelectError as e:
            dv.error = str(e)
    return m


def _pattern_members(feats, d):
    """Positions along d.axis of the features at each pitch between the pattern's ends (same kind and size as the
    first end). A missing one is an error."""
    a0, a1 = d.ra.pos(d.axis), d.rb.pos(d.axis)
    step = (a1 - a0) / d.n
    out = []
    for k in range(1, d.n):
        x = a0 + k * step
        if isinstance(d.ra, CylRef):
            hit = [c for c in feats.cyls if c.axis == d.ra.axis and abs(c.r - d.ra.r) < 1e-3
                   and abs(c.pos(d.axis) - x) < TOL]
        else:
            hit = [q for q in feats.planes if q.axis == d.axis and abs(q.at - x) < TOL]
        if not hit:
            raise SelectError(f"pattern {d.n}x {fmt(abs(step))}: nothing like {d.ra.desc} at {d.axis}={fmt(x)}")
        out.append(round(x, 4))
    return out


def _same_size(feats, c: CylRef):
    _nodes, radii, _ff = feats.required()
    return [r for r in radii if r.axis == c.axis and abs(r.r - c.r) < 1e-3]


def coverage(spec, feats: Features, skip_axes=""):
    """Check 2: every position, size and free-form face is dimensioned, patterned or declared derived.
    skip_axes: positions along these axes need no dimension (a laser part's thickness, given in the title block).
    Returns a list of problems (strings); empty = covered."""
    nodes, radii, freeform = feats.required()
    parent = {}

    def find(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        parent[find(a)] = find(b)

    for d in spec.dims:
        if d.error or d.kind not in ("h", "v"):
            continue
        ends = []
        for r in (d.ra, d.rb):
            p = (d.axis, r.pos(d.axis))
            ends.append(p)
            if isinstance(r, ExtRef):              # the extreme is tied to the centre by the radius
                union(p, (d.axis, r.cyl.pos(d.axis)))
        union(*ends)
        for x in getattr(d, "between", []):                # pattern members are tied by the pitch
            for v in [k for k in nodes.get(d.axis, {}) if abs(k - x) < TOL]:
                union((d.axis, v), ends[0])

    excused = {a: set() for a in AXES}
    for a in skip_axes:
        excused[a] = set(nodes.get(a, {}))
    sized, covered_ff = set(), set()
    for dv in spec.derivations:
        if dv.error:
            continue
        axes = dv.axes or "xyz"
        for ref in getattr(dv, "refs", [dv.ref]):
            for a, v in ref.nodes().items():
                if a in axes:
                    excused[a].add(v)
            if isinstance(ref, CylRef) and dv.axes is None:
                sized.add(_ckey(ref))
            if isinstance(ref, (FaceRef, CylRef)):
                covered_ff.add(id(ref.shape))
    for d in spec.dims:
        if d.error or d.kind not in ("dia", "rad"):
            continue
        for c in _same_size(feats, d.ra):
            sized.add(_ckey(c))

    problems = []
    for a, pos in nodes.items():
        req = [v for v in pos if v not in excused[a]]
        if len(req) < 2:
            continue
        comps = {}
        for v in req:
            comps.setdefault(find((a, v)), []).append(v)
        if len(comps) > 1:
            main = max(comps.values(), key=len)
            for grp in comps.values():
                if grp is main:
                    continue
                for v in sorted(grp):
                    problems.append(f"{a}={fmt(v)} is not tied to the other {a} positions by any dimension "
                                    f"({'; '.join(sorted(set(nodes[a][v])))})")
    for c in radii:
        if _ckey(c) not in sized:
            problems.append(f"size of {c.desc} not dimensioned")
    for f in freeform:
        if id(f.shape) not in covered_ff:
            problems.append(f"{f.desc} is neither dimensioned nor declared derived")
    return problems


def _ckey(c):
    return (c.axis, c.r, tuple(round(v, 3) for v in c.center))


_DECL = {"Params", "Part", "Assembly", "Bought", "note", "derived"}   # calls that hold values and metadata, not
                                                                     # geometry (Plate, Bolt, Keep, Joint are scanned)


def untracked_literals(module):
    """Check 2b: numbers written into the geometry code instead of coming from the parameters. Scans the whole
    part.py (functions, lambdas, module-level constants) except drawing() (whose numbers only place selectors)
    and the arguments of the declarations in _DECL (where the parameters and metadata are written)."""
    try:
        tree = ast.parse(inspect.getsource(module))
    except (OSError, TypeError):
        return ["part.py source not found"]
    skip = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == "drawing":
            skip.update(id(x) for x in ast.walk(n))
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in _DECL:
                for a in list(n.args) + [k.value for k in n.keywords]:
                    skip.update(id(x) for x in ast.walk(a))
    parents = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parents[id(c)] = n

    def where(node):
        q = node
        while id(q) in parents:
            q = parents[id(q)]
            if isinstance(q, ast.FunctionDef):
                return f"{q.name}()"
        return "module level"
    out = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool) and node.value not in ALLOWED:
            out.append(f"part.py line {node.lineno}: {node.value!r} in {where(node)} is not a parameter")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("int", "float") \
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            out.append(f"part.py line {node.lineno}: {node.func.id}({node.args[0].value!r}) in {where(node)} is "
                       "a number written as text, not a parameter")
    return sorted(set(out))


def note_text(spec, m: Measured):
    """Fill the notes and derived reasons from measured values (check 4). Returns (lines, problems)."""
    lines, problems = [], []

    def fill(text, values):
        vals = {k: fmt(v) for k, v in m.items()}
        for k, v in values.items():
            try:
                v = v(m) if callable(v) else v
            except Exception as e:  # noqa: BLE001 - report any failure of a user function
                problems.append(f"note value {k}: {e}")
                v = math.nan
            vals[k] = fmt(v) if isinstance(v, (int, float)) else str(v)
        try:
            return text.format(**vals)
        except KeyError as e:
            problems.append(f"note {text[:40]!r}: no measured value {e}")
            return text

    for n in spec.notes:
        lines.append(fill(n.text, n.values))
    for dv in spec.derivations:
        t = fill(dv.why, dv.values)
        if t not in lines:
            lines.append(t)
    return lines, problems
