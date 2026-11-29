"""The drawing sheet: picks sheet size and scale, lays out the views (first- or third-angle), draws dimensions from
the measured features, notes, title block and DRAFT marking, then checks the layout for collisions (check 5)."""
from __future__ import annotations

import math
import textwrap
from dataclasses import dataclass, field

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np
import shapely  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

from .geom import CylRef, EdgeRef, ExtRef, PlaneRef  # noqa: E402
from .solve import fmt  # noqa: E402
from .views import FIRST_ANGLE, THIRD_ANGLE  # noqa: E402

SHEETS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}
SCALES = [(10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50), (1, 100)]   # ISO 5455
MM = 72 / 25.4                                   # points per mm

STYLE = dict(
    font=["DejaVu Sans"], font_files=[], ink="#000000", muted="#555555", red="#C8102E", bg="#FFFFFF",
    lw_thick=0.5, lw_thin=0.25,                  # mm, ISO 128 line widths
    t_dim=8.5, t_note=8.0, t_label=5.5, t_value=8.5, t_title=12.0,    # pt
    frame_left=20.0, frame=10.0, tb_w=170.0, tb_h=40.0,
    footer_left="", footer_right="", logo=None,
)
GAP0, STEP, ARROW, AW = 8.0, 7.0, 3.0, 0.55     # first dimension line offset, spacing, arrow length, half-width (mm)


def scale_text(s):
    a, b = s
    return f"{a}:{b}"


def parse_scale(t):
    a, b = (int(x) for x in t.split(":"))
    return (a, b)


# ------------------------------------------------------------------ text measuring

_measure = {}


def text_size(s, pt, family):
    """(width, height) of a one-line text in mm."""
    key = (s, pt, tuple(family))
    if key not in _measure:
        fig = plt.figure(figsize=(4, 1), dpi=100)
        t = fig.text(0, 0, s, fontsize=pt, family=family)
        bb = t.get_window_extent(fig.canvas.get_renderer())
        _measure[key] = (bb.width / 100 * 25.4, bb.height / 100 * 25.4)
        plt.close(fig)
    return _measure[key]


# ------------------------------------------------------------------ geometry of one dimension in view units

@dataclass
class DimGeo:
    dim: object
    view: str
    side: str
    ua: float = 0.0          # positions along the dimension direction (view units)
    ub: float = 0.0
    ea: float = 0.0          # where each extension line starts (view units, across the dimension)
    eb: float = 0.0
    text: str = ""
    tier: int = 0
    outside: bool = False


def _anchor(view, ref, horiz, side):
    """(position along the dimension, start of the extension line across it) in view units."""
    i, j = (0, 1) if horiz else (1, 0)
    hi_side = side in ("top", "right")
    if isinstance(ref, PlaneRef) or (isinstance(ref, EdgeRef)):
        lo, hi = view.shape_box(ref.shape)
        return (lo[i] + hi[i]) / 2, (hi[j] if hi_side else lo[j])
    if isinstance(ref, CylRef):
        c = view.uv(ref.center)
        return c[i], c[j] + (ref.r if hi_side else -ref.r)
    if isinstance(ref, ExtRef):
        p = view.uv(ref.point())
        return p[i], p[j]
    p = view.uv(ref.point())
    return p[i], p[j]


def dim_geometry(views, dims):
    out = {}
    for d in dims:
        if d.error or d.view not in views:
            continue
        v = views[d.view]
        if d.kind in ("h", "v"):
            horiz = d.kind == "h"
            side = d.side
            if side is None:                                  # the side nearer both features
                lo, hi = v.bbox()
                j = 1 if horiz else 0
                _u, e1 = _anchor(v, d.ra, horiz, "bottom" if horiz else "left")
                _u, e2 = _anchor(v, d.rb, horiz, "bottom" if horiz else "left")
                _u, f1 = _anchor(v, d.ra, horiz, "top" if horiz else "right")
                _u, f2 = _anchor(v, d.rb, horiz, "top" if horiz else "right")
                near_lo = max(e1, e2) - lo[j]
                near_hi = hi[j] - min(f1, f2)
                side = ("bottom" if near_lo <= near_hi else "top") if horiz else \
                       ("left" if near_lo <= near_hi else "right")
            ua, ea = _anchor(v, d.ra, horiz, side)
            ub, eb = _anchor(v, d.rb, horiz, side)
            if ua > ub:
                ua, ub, ea, eb = ub, ua, eb, ea
            g = DimGeo(d, d.view, side, ua, ub, ea, eb, text=d.prefix + (f"{d.n}× {fmt(d.value)} (={fmt(d.value * d.n)})" if d.n > 1 else fmt(d.value))
                                                                    + d.suffix)
        else:
            sym = "Ø" if d.kind == "dia" else "R"
            pre = f"{d.n}× " if d.n > 1 else ""
            g = DimGeo(d, d.view, "leader", text=f"{pre}{sym}{fmt(d.value)}")
        out.setdefault(d.view, []).append(g)
    return out


# ------------------------------------------------------------------ layout

@dataclass
class Layout:
    sheet: str
    scale: tuple
    W: float
    H: float
    origins: dict = field(default_factory=dict)      # view -> (ox, oy) sheet mm of view (0, 0)
    occ: dict = field(default_factory=dict)          # view -> (x0, y0, x1, y1) occupied, relative to origin
    iso: tuple | None = None                         # (ox, oy, scale)
    notes: list = field(default_factory=list)        # wrapped lines (text, colour)
    fits: bool = True
    why: str = ""
    band: float = 0.0


def _pack(geos, s, style, horiz):
    """Assign tiers to the dimensions on one side of one view; returns the number of tiers."""
    tiers = []                                        # per tier: list of occupied intervals
    ext = [math.inf, -math.inf]                       # extent along the dimension direction, text included
    for g in sorted(geos, key=lambda g: g.ub - g.ua):
        tw, _ = text_size(g.text, style["t_dim"], style["font"])
        a, b = g.ua * s, g.ub * s
        g.outside = (b - a) < tw + 2 * ARROW + 2
        lo, hi = a - (ARROW + 3 + tw if g.outside else 0), b + (ARROW + 3 + tw if g.outside else 0)
        ext = [min(ext[0], lo), max(ext[1], hi)]
        for t, ivs in enumerate(tiers):
            if all(hi + 1.5 < x0 or lo - 1.5 > x1 for x0, x1 in ivs):
                g.tier = t
                ivs.append((lo, hi))
                break
        else:
            g.tier = len(tiers)
            tiers.append([(lo, hi)])
    return len(tiers), ext


def _band(n):
    return 0.0 if n == 0 else GAP0 + STEP * (n - 1) + 4.5


def _leader_points(view, g, s, style):
    d = g.dim
    c = view.uv(d.ra.center) * s
    rs = d.ra.r * s
    th = math.radians(45.0 if d.angle is None else d.angle)
    u = np.array([math.cos(th), math.sin(th)])
    tip = c + rs * u
    tw, th_ = text_size(g.text, style["t_dim"], style["font"])
    sgn = 1 if u[0] >= -1e-9 else -1
    lines = _view_lines(view, s)
    for ext in np.arange(7.0, 60.0, 2.0):           # lengthen the leader until its text is clear of the part
        knee = c + (rs + ext) * u
        end = knee + np.array([sgn * (tw + 1.5), 0])
        box = shapely.box(min(knee[0], end[0]), knee[1] - 0.5, max(knee[0], end[0]), knee[1] + th_ + 1.0)
        if lines is None or not lines.intersects(box):
            break
    return tip, knee, end, sgn, tw, th_


_VL = {}


def _view_lines(view, s):
    """The view's visible lines on paper (relative to the view origin), cached per view and scale."""
    k = (id(view), s)
    if k not in _VL:
        segs = [np.asarray(pl) * s for pl in view.visible if len(pl) > 1]
        _VL[k] = shapely.MultiLineString([pl.tolist() for pl in segs]) if segs else None
    return _VL[k]


def view_occupancy(views, geos, s, style):
    occ = {}
    for name, v in views.items():
        if name == "iso":
            continue
        lo, hi = v.bbox()
        x0, y0, x1, y1 = lo[0] * s, lo[1] * s, hi[0] * s, hi[1] * s
        bands, along = {}, {}
        for side in ("bottom", "top", "left", "right"):
            gs = [g for g in geos.get(name, []) if g.side == side]
            n, along[side] = _pack(gs, s, style, side in ("bottom", "top"))
            bands[side] = _band(n)
        bx0, by0, bx1, by1 = x0 - bands["left"], y0 - bands["bottom"], x1 + bands["right"], y1 + bands["top"]
        for side in ("bottom", "top"):
            bx0, bx1 = min(bx0, along[side][0]), max(bx1, along[side][1])
        for side in ("left", "right"):
            by0, by1 = min(by0, along[side][0]), max(by1, along[side][1])
        for g in geos.get(name, []):
            if g.side == "leader":
                _tip, knee, end, _sgn, _tw, th_ = _leader_points(v, g, s, style)
                bx0, bx1 = min(bx0, knee[0], end[0]), max(bx1, knee[0], end[0])
                by0, by1 = min(by0, knee[1] - 1), max(by1, knee[1] + th_ + 1.5)
        occ[name] = (bx0, by0, bx1, by1)
    return occ


def frame_rects(W, H, st, band=None):
    """Frame, title block, views area and notes area. band = height of the bottom band (default: the title
    block's); notes taller than the title block raise it."""
    fx0, fy0, fx1, fy1 = st["frame_left"], st["frame"], W - st["frame"], H - st["frame"]
    band = max(band or 0, st["tb_h"])
    tb = (fx1 - st["tb_w"], fy0, fx1, fy0 + st["tb_h"])
    va = (fx0 + 4, fy0 + band + 4, fx1 - 4, fy1 - 4)          # views area
    na = (fx0 + 4, fy0 + 3, tb[0] - 6, fy0 + band - 2)        # notes area
    return (fx0, fy0, fx1, fy1), tb, va, na


def wrap_notes(lines, width_mm, style):
    cw, _ = text_size("abcdefghijklmnopqrstuvwxyz0123456789", style["t_note"], style["font"])
    n = max(20, int(width_mm / (cw / 36) * 0.97))
    out = []
    for text, colour in lines:
        out += [(w, colour) for w in textwrap.wrap(text, n, subsequent_indent="   ")]
    return out


def layout(views, geos, part, style, note_lines, iso_view=None, smallest=None):
    """Choose sheet and scale, place the views. Per sheet the largest standard scale that fits; then the smallest
    sheet on which the smallest dimension (smallest, mm) shows at least 3 mm, else the largest scale found."""
    proj = FIRST_ANGLE if part.projection == "first" else THIRD_ANGLE
    ortho = [n for n in views if n != "iso"]
    sheets = [part.sheet] if part.sheet else ["A4", "A3"]
    scales = [parse_scale(part.scale)] if part.scale else SCALES
    best, per_sheet = None, []
    for sh in sheets:
        W, H = SHEETS[sh]
        _fr, _tb, _va, na = frame_rects(W, H, style)
        notes = wrap_notes(note_lines, na[2] - na[0], style)
        band = len(notes) * style["t_note"] / MM * 1.5 + 5
        _fr, _tb, va, na = frame_rects(W, H, style, band)
        notes_ok = band < 0.4 * H
        for sc in scales:
            s = sc[0] / sc[1]
            occ = view_occupancy({n: views[n] for n in ortho}, geos, s, style)
            cols, rows = {}, {}
            for n in ortho:
                c, r = proj[n]
                x0, y0, x1, y1 = occ[n]
                cols[c] = (min(cols.get(c, (1e9, 0))[0], x0), max(cols.get(c, (0, -1e9))[1], x1))
                rows[r] = (min(rows.get(r, (1e9, 0))[0], y0), max(rows.get(r, (0, -1e9))[1], y1))
            gw = sum(b - a for a, b in cols.values()) + 10 * (len(cols) - 1)
            gh = sum(b - a for a, b in rows.values()) + 10 * (len(rows) - 1)
            if gw <= va[2] - va[0] and gh <= va[3] - va[1] and notes_ok:
                L = Layout(sh, sc, W, H, occ=occ, notes=notes, band=band)
                x = va[0]
                colx = {}
                for c in sorted(cols):
                    colx[c] = x - cols[c][0]
                    x += cols[c][1] - cols[c][0] + 10
                y = va[3]
                rowy = {}
                for r in sorted(rows, reverse=True):
                    rowy[r] = y - rows[r][1]
                    y -= rows[r][1] - rows[r][0] + 10
                for n in ortho:
                    c, r = proj[n]
                    L.origins[n] = (colx[c], rowy[r])
                if iso_view is not None:
                    L.iso = _place_iso(iso_view, L, cols, rows, colx, rowy, proj, ortho, va, s)
                per_sheet.append(L)
                break
    for L in per_sheet:
        k = L.scale[0] / L.scale[1]
        if smallest and smallest * k >= 3.0:
            best = L
            break
        if best is None or k > best.scale[0] / best.scale[1] + 1e-9:
            best = L
    if best is None and not part.sheet:
        return layout(views, geos, _with_sheet(part, "A2"), style, note_lines, iso_view, smallest)
    if best is None:
        W, H = SHEETS[sheets[-1]]
        best = Layout(sheets[-1], scales[-1], W, H, fits=False,
                      why="the views do not fit on the sheet at any scale tried")
    return best


def _with_sheet(part, sh):
    import copy
    q = copy.copy(part)
    q.sheet = sh
    return q


def _place_iso(iv, L, cols, rows, colx, rowy, proj, ortho, va, s):
    lo, hi = iv.bbox()
    w, h = hi - lo
    gx1 = max(colx[c] + cols[c][1] for c in cols)
    gy0 = min(rowy[r] + rows[r][0] for r in rows)
    cands = [(gx1 + 10, va[1], va[2], va[3])]
    used = {proj[n] for n in ortho}
    for c in cols:
        for r in rows:
            if (c, r) not in used:
                cands.append((colx[c] + cols[c][0], rowy[r] + rows[r][0], colx[c] + cols[c][1],
                              rowy[r] + rows[r][1]))
    cands.append((va[0], va[1], va[2], gy0 - 10))
    best = None
    for x0, y0, x1, y1 in cands:
        if x1 - x0 < 30 or y1 - y0 < 30:
            continue
        fit = min((x1 - x0 - 6) / w, (y1 - y0 - 12) / h)
        cap = s if s <= 1 else max(1.0, s / 2)
        sc = next(((a, b) for a, b in SCALES if a / b <= min(fit, cap) + 1e-9), None)
        if sc is None:
            continue
        k = sc[0] / sc[1]
        if best is None or k > best[2]:
            ox = (x0 + x1) / 2 - (lo[0] + w / 2) * k
            oy = (y0 + y1) / 2 - (lo[1] + h / 2) * k + 3
            best = (ox, oy, k, sc)
    return best


# ------------------------------------------------------------------ drawing

class Canvas:
    def __init__(self, W, H, style):
        self.st = style
        self.fig = plt.figure(figsize=(W / 25.4, H / 25.4))
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, W)
        self.ax.set_ylim(0, H)
        self.ax.set_aspect("equal")
        self.ax.axis("off")
        self.fig.patch.set_facecolor(style["bg"])
        self.lines, self.texts = [], []                      # (geometry, owner)

    def line(self, xs, ys, lw=None, owner="", ls="-", color=None, z=2, check=True):
        lw = self.st["lw_thin"] if lw is None else lw
        self.ax.plot(xs, ys, lw=lw * MM, color=color or self.st["ink"], ls=ls, zorder=z,
                     solid_capstyle="round", dash_capstyle="butt")
        if check and len(xs) > 1:
            self.lines.append((LineString(list(zip(xs, ys))), owner))

    def text(self, x, y, s, pt=None, owner="", color=None, check=True, **kw):
        kw.setdefault("zorder", 4)
        t = self.ax.text(x, y, s, fontsize=pt or self.st["t_dim"], color=color or self.st["ink"],
                         family=self.st["font"], **kw)
        if check:
            self.texts.append((t, owner, s))
        return t

    def arrow(self, tip, direction, owner):
        d = np.asarray(direction, float)
        d = d / np.linalg.norm(d)
        n = np.array([-d[1], d[0]])
        base = np.asarray(tip) - d * ARROW
        pts = np.array([tip, base + n * AW, base - n * AW])
        self.ax.fill(pts[:, 0], pts[:, 1], color=self.st["ink"], lw=0, zorder=3)


def draw_view(cv, v, ox, oy, s, owner, hidden=True, centre_marks=True):
    st = cv.st
    for pl in v.visible:
        cv.line(ox + pl[:, 0] * s, oy + pl[:, 1] * s, lw=st["lw_thick"], owner=owner)
    if hidden:
        for pl in v.hidden:
            cv.line(ox + pl[:, 0] * s, oy + pl[:, 1] * s, lw=st["lw_thin"], ls=(0, (3 * MM, 1.5 * MM)),
                    owner=owner)
    for pl in getattr(v, "thin", []):              # engraving: thin, grey, not a cut edge
        cv.line(ox + pl[:, 0] * s, oy + pl[:, 1] * s, lw=st["lw_thin"], color=st["muted"], owner=owner + ":cl")
    if centre_marks:
        cl = (0, (10 * MM, 1.5 * MM, 1 * MM, 1.5 * MM))
        for (u, w, r, span) in v.circles:
            if span < math.pi or r * s < 2.5:
                continue
            e = r * s + 3
            cx, cy = ox + u * s, oy + w * s
            cv.line([cx - e, cx + e], [cy, cy], ls=cl, owner=owner + ":cl")
            cv.line([cx, cx], [cy - e, cy + e], ls=cl, owner=owner + ":cl")


def _ext_crossings(gs, me, s, horiz, origin):
    """Positions (sheet) where extension lines of other, outer dimensions cross my dimension line."""
    xs = []
    for g in gs:
        if g is me or g.tier <= me.tier:
            continue
        for u in (g.ua, g.ub):
            xs.append(origin + u * s)
    return xs


def draw_linear(cv, v, g, gs, ox, oy, s, lo, hi):
    st = cv.st
    owner = f"dim{id(g)}"
    if not hasattr(cv, "dim_info"):
        cv.dim_info = {}
    cv.dim_info[owner] = (g.text, g.side)
    horiz = g.side in ("bottom", "top")
    tw, th = text_size(g.text, st["t_dim"], st["font"])
    sgn = -1 if g.side in ("bottom", "left") else 1
    if horiz:
        base = oy + (lo[1] if sgn < 0 else hi[1]) * s
        o = ox
    else:
        base = ox + (lo[0] if sgn < 0 else hi[0]) * s
        o = oy
    pos = base + sgn * (GAP0 + STEP * g.tier)
    a, b = o + g.ua * s, o + g.ub * s
    oth = oy if horiz else ox
    # extension lines: from 1 mm off the feature to 2 mm past the dimension line
    for u, e in ((a, oth + g.ea * s), (b, oth + g.eb * s)):
        start = e + sgn * 1.0
        if (pos - start) * sgn > 0:
            xs, ys = ([u, u], [start, pos + sgn * 2]) if horiz else ([start, pos + sgn * 2], [u, u])
            cv.line(xs, ys, owner=owner + ":ext")
    def P(along, across):
        return (along, across) if horiz else (across, along)
    if not g.outside:
        cross = _ext_crossings(gs, g, s, horiz, o)
        mid = (a + b) / 2
        cands = [mid] + [mid + k * d for d in np.arange(1, (b - a) / 2, 1.0) for k in (1, -1)]
        tc = next((c for c in cands if c - tw / 2 > a + ARROW + 0.5 and c + tw / 2 < b - ARROW - 0.5
                   and all(abs(x - c) > tw / 2 + 0.8 for x in cross)), None)
        if tc is None:
            g.outside = True
    if not g.outside:
        xs, ys = zip(P(a, pos), P(b, pos))
        cv.line(list(xs), list(ys), owner=owner)
        cv.arrow(P(a, pos), P(-1, 0), owner)
        cv.arrow(P(b, pos), P(1, 0), owner)
        tpos = tc
    else:
        mid_view = o + ((lo[0] + hi[0]) / 2 if horiz else (lo[1] + hi[1]) / 2) * s
        if (a + b) / 2 < mid_view:                       # text outside on the left (or below)
            tpos = a - ARROW - 2 - tw / 2
            xs, ys = zip(P(a - ARROW - 3 - tw, pos), P(b + ARROW + 2, pos))
        else:
            tpos = b + ARROW + 2 + tw / 2
            xs, ys = zip(P(a - ARROW - 2, pos), P(b + ARROW + 3 + tw, pos))
        cv.line(list(xs), list(ys), owner=owner)
        cv.arrow(P(a, pos), P(1, 0), owner)
        cv.arrow(P(b, pos), P(-1, 0), owner)
    if horiz:
        cv.text(tpos, pos + 0.7, g.text, owner=owner, ha="center", va="bottom")
    else:
        cv.text(pos - 0.7, tpos, g.text, owner=owner, ha="center", va="bottom", rotation=90,
                rotation_mode="anchor")


LEADER_ANGLES = (45, 135, 225, 315, 30, 150, 210, 330, 60, 120, 240, 300, 15, 165, 195, 345)


def _pick_angle(cv, v, g, ox, oy, s, fr, tb):
    """The first leader angle whose leader and text are clear of every line and text already drawn (other
    dimensions, the views) and stay on the sheet, outside the title block. Falls back to 45°."""
    r = cv.fig.canvas.get_renderer()
    inv = cv.ax.transData.inverted()
    texts = []
    for t, owner, _s in cv.texts:
        bb = t.get_window_extent(r)
        (x0, y0), (x1, y1) = inv.transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
        texts.append(box(x0, y0, x1, y1))
    lines = [ln for ln, lo in cv.lines if lo != "frame" and not lo.endswith(":cl")]
    dims = [ln for ln, lo in cv.lines if lo.startswith("dim")]      # a leader may cross the part, not a dimension
    inner, tbox = box(*fr), box(*tb)
    o = np.array([ox, oy])
    for a in LEADER_ANGLES:
        g.dim.angle = float(a)
        tip, knee, end, sgn, tw, th_ = _leader_points(v, g, s, cv.st)
        tip, knee, end = tip + o, knee + o, end + o
        tbx = box(min(knee[0], end[0]) - 0.3, knee[1] - 0.3, max(knee[0], end[0]) + 0.3, knee[1] + th_ + 1.2)
        lead = LineString([tuple(knee), tuple(tip)]).difference(Point(*tip).buffer(1.0))
        if not inner.contains(tbx) or tbx.intersects(tbox):
            continue
        if any(tbx.intersects(b_) for b_ in texts) or any(lead.intersects(b_) for b_ in texts):
            continue
        if any(tbx.intersects(ln) for ln in lines):
            continue
        if any(lead.intersects(ln) for ln in dims):
            continue
        return
    g.dim.angle = 45.0


def draw_leader(cv, v, g, ox, oy, s):
    owner = f"dim{id(g)}"
    tip, knee, end, sgn, tw, _th = _leader_points(v, g, s, cv.st)
    o = np.array([ox, oy])
    tip, knee, end = tip + o, knee + o, end + o
    cv.line([knee[0], tip[0]], [knee[1], tip[1]], owner=owner)
    cv.arrow(tip, tip - knee, owner)
    cv.line([knee[0], end[0]], [knee[1], end[1]], owner=owner)
    x = knee[0] + sgn * 0.75
    cv.text(x, knee[1] + 0.7, g.text, owner=owner, ha="left" if sgn > 0 else "right", va="bottom")


def projection_symbol(cv, x, y, first=True, owner="tb"):
    """ISO 128 projection symbol: truncated cone (small end left) and its end view; the end view sits right of
    the cone in first-angle, left in third-angle."""
    st = cv.st
    cone_x = x if first else x + 12
    circ_x = x + 18 if first else x + 3
    cv.line([cone_x, cone_x + 8, cone_x + 8, cone_x, cone_x], [y - 1.5, y - 2.6, y + 2.6, y + 1.5, y - 1.5],
            lw=st["lw_thin"], owner=owner, check=False)
    for r in (1.5, 2.6):
        cv.ax.add_patch(plt.Circle((circ_x, y), r, fill=False, color=st["ink"], lw=st["lw_thin"] * MM))


def default_title_block(cv, tb, info):
    """Generic title block (ISO 7200 fields). A house style may replace it."""
    st = cv.st
    x0, y0, x1, y1 = tb
    L = lambda xs, ys, lw=None: cv.line(xs, ys, lw=lw, owner="tb", check=False)  # noqa: E731
    L([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], lw=st["lw_thick"])
    rows = [y1, y1 - 16, y1 - 24, y1 - 32, y0]
    for y in rows[1:-1]:
        L([x0, x1], [y, y])

    def cell(xa, xb, ya, yb, lab, val, pt=None, color=None, weight="normal"):
        if xa > x0:
            L([xa, xa], [ya, yb])
        cv.text(xa + 1.5, yb - 1.2, lab, pt=st["t_label"], color=st["muted"], owner="tb", ha="left", va="top")
        cv.text(xa + 1.5, ya + 1.3, val, pt=pt or st["t_value"], color=color, owner="tb", ha="left", va="bottom",
                weight=weight)
    cell(x0, x0 + 105, rows[1], rows[0], "TITLE", info["name"], st["t_title"], weight=600)
    cell(x0 + 105, x1, rows[1], rows[0], "DRAWING NO. / REV", f"{info['number']}  rev {info['rev']}",
         st["t_value"], weight=600)
    xs = [x0, x0 + 30, x0 + 80, x0 + 135, x1]
    for (xa, xb), (lab, val) in zip(zip(xs, xs[1:]), [("QTY", str(info["qty"])), ("MATERIAL", info["material"]),
                                                       (info.get("mass_label", "MASS"), info["mass"]), ("SCALE", info["scale"])]):
        cell(xa, xb, rows[2], rows[1], lab, val)
    for (xa, xb), (lab, val) in zip(zip(xs, xs[1:]), [("SHEET", info["sheet"]), ("PROJECTION", ""),
                                                       ("UNITS", "mm"), ("DATE", info["date"])]):
        cell(xa, xb, rows[3], rows[2], lab, val)
    projection_symbol(cv, xs[1] + 22, rows[3] + 3.2, info["projection"] == "first")
    cell(x0, x0 + 80, rows[4], rows[3], "DRAWN", info["author"] or "-")
    cell(x0 + 80, x1, rows[4], rows[3], "STATUS", info["status"], color=st["red"] if info["draft"] else None,
         weight=600)


def render(views, geos, L: Layout, info, style, out_pdf, out_png=None, title_block=None, extra=None):
    """Draw everything; returns the layout problems found (check 5). out_pdf may be a matplotlib PdfPages (one
    page per call). extra(cv, L, s, frames) draws more (balloons) before the collision check; frames = {view:
    (ox, oy, scale)}."""
    cv = Canvas(L.W, L.H, style)
    st = style
    s = L.scale[0] / L.scale[1]
    fr, tb, va, na = frame_rects(L.W, L.H, st, L.band)
    view_occupancy({n: views[n] for n in L.origins}, geos, s, st)       # tiers for the chosen scale
    cv.line([fr[0], fr[2], fr[2], fr[0], fr[0]], [fr[1], fr[1], fr[3], fr[3], fr[1]], lw=0.7, owner="frame",
            check=False)
    for n, (ox, oy) in L.origins.items():
        v = views[n]
        draw_view(cv, v, ox, oy, s, owner=f"view:{n}")
        lo, hi = v.bbox()
        gs = geos.get(n, [])
        for g in gs:                                       # linear dimensions first, then the leaders around them
            if g.side != "leader":
                same = [h for h in gs if h.side == g.side]
                draw_linear(cv, v, g, same, ox, oy, s, lo, hi)
        for g in gs:
            if g.side == "leader":
                if g.dim.angle is None:
                    _pick_angle(cv, v, g, ox, oy, s, fr, tb)
                draw_leader(cv, v, g, ox, oy, s)
    if L.iso and "iso" in views:
        ox, oy, k, sc = L.iso
        draw_view(cv, views["iso"], ox, oy, k, owner="view:iso", hidden=False, centre_marks=False)
        lo, _hi = views["iso"].bbox()
        cx = ox + (views["iso"].bbox()[0][0] + views["iso"].bbox()[1][0]) / 2 * k
        cv.text(cx, oy + lo[1] * k - 4, f"ISO VIEW  {scale_text(sc)}", pt=st["t_label"] + 1, color=st["muted"],
                owner="iso", ha="center", va="top")
    if extra:
        frames = {n: (ox, oy, s) for n, (ox, oy) in L.origins.items()}
        if L.iso and "iso" in views:
            frames["iso"] = (L.iso[0], L.iso[1], L.iso[2])
        extra(cv, L, s, frames)
    y = na[3]
    for text, colour in L.notes:
        cv.text(na[0], y, text, pt=st["t_note"], owner="notes", color=st.get(colour, colour) if colour else None,
                ha="left", va="top")
        y -= st["t_note"] / MM * 1.5
    (title_block or default_title_block)(cv, tb, info)
    if st["footer_left"]:
        cv.text(fr[0], fr[1] - 5, st["footer_left"], pt=6.5, owner="footer", ha="left", va="center", weight=600)
    if st["footer_right"]:
        cv.text(fr[2], fr[1] - 5, st["footer_right"], pt=6.5, owner="footer", ha="right", va="center",
                color=st["muted"])
    if info["draft"]:
        cv.text((va[0] + va[2]) / 2, (va[1] + va[3]) / 2, "DRAFT", pt=min(L.W, L.H) * 0.55, color=st["red"],
                alpha=0.07, ha="center", va="center", rotation=28, weight=600, check=False, zorder=0)
    problems = collisions(cv, fr)
    cv.fig.savefig(out_pdf, facecolor=st["bg"], format="pdf")
    if out_png:
        cv.fig.savefig(out_png, dpi=150, facecolor=st["bg"])
    plt.close(cv.fig)
    return problems


def collisions(cv, fr):
    """Check 5: text over text, text over a line it does not belong to, anything off the frame."""
    r = cv.fig.canvas.get_renderer()
    inv = cv.ax.transData.inverted()
    boxes = []
    for t, owner, s in cv.texts:
        bb = t.get_window_extent(r)
        (x0, y0), (x1, y1) = inv.transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
        boxes.append((box(x0 + 0.15, y0 + 0.15, x1 - 0.15, y1 - 0.15), owner, s))
    inner = box(*fr)
    problems = []
    for i, (b1, o1, s1) in enumerate(boxes):
        if not inner.contains(b1) and o1 != "footer":
            problems.append(f"text {s1!r} runs off the frame")
        for b2, o2, s2 in boxes[i + 1:]:
            if b1.intersects(b2) and b1.intersection(b2).area > 0.05:
                problems.append(f"text {s1!r} overlaps text {s2!r}")
        if o1 in ("tb", "footer"):
            continue
        for ln, lo in cv.lines:
            if lo.split(":")[0] == o1.split(":")[0]:
                continue
            if b1.intersects(ln):
                what = lo.split(":")[0]
                kind = "a view line" if what.startswith("view") else "a dimension line"
                problems.append(f"text {s1!r} is crossed by {kind}")
                break
    vis = [ln for ln, lo in cv.lines if lo.startswith("view:") and not lo.endswith(":cl")]
    for ln, lo in cv.lines:
        if lo.endswith(":ext"):
            seg = ln.difference(ln.interpolate(0).buffer(1.6))      # ignore where it leaves its own feature
            pts = set()
            for v in vis:
                if seg.intersects(v):
                    x = seg.intersection(v)
                    for g in getattr(x, "geoms", [x]):
                        if g.geom_type == "Point":
                            pts.add((round(g.x, 1), round(g.y, 1)))
            n = len(pts)
            if n > 2:                                    # leaving an inner feature crosses 1-2 lines; more = wrong side
                txt, side = getattr(cv, "dim_info", {}).get(lo[:-4], ("?", "?"))
                other = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}.get(side, "other")
                problems.append(f"warn: an extension line of dimension {txt!r} (side={side!r}) crosses {n} lines of "
                                f"the part: select the features nearest the {side} (the outermost edge or hole on that side) "
                                f"or use side={other!r}")
    for ln, lo in cv.lines:
        if not inner.buffer(0.01).contains(ln):
            what = "a view" if lo.startswith("view") else "a dimension"
            problems.append(f"{what} runs off the frame")
            break
    return sorted(set(problems))


def setup_fonts(style):
    import logging
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    for f in style.get("font_files", []):
        font_manager.fontManager.addfont(str(f))
    plt.rcParams.update({"pdf.fonttype": 42, "lines.scale_dashes": False})
