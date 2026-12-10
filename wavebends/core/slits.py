"""Thin-slit wave patterns: arc smiles, trapezoid smiles and offset slits.

Slits alternate sides of the bend line. Each slit's centre sits jog/2 from the
bend line on its own side, and (for smiles) its ends diverge further to that
side by `amplitude`. Neighbouring slits overlap along the line, so the
material between the end of one slit and the start of the next forms a strap
that crosses the bend line and twists as the part is bent.

Coordinates are the flat bend-local (s, t) frame used by layout.py.
Pure Python; all lengths cm, angles radians.
"""

import math
from typing import List, Optional, Tuple

from . import heuristics as H
from .model import (BendInfo, Issue, Range, WaveBendParams, PATTERN_OFFSET_SLITS,
                    PATTERN_SMILE_ARC, PATTERN_SMILE_TRAPEZOID, SLIT_PATTERNS)

Point = Tuple[float, float]


# --------------------------------------------------------------------------- geometry

def _bend_centre(bend: BendInfo) -> float:
    return 0.5 * bend.angle * (bend.inner_radius + bend.k_factor * bend.thickness)


def _leg_run(p: WaveBendParams) -> float:
    """Length along the bend line of one trapezoid leg."""
    return p.amplitude / math.tan(p.leg_angle) if p.leg_angle > 1e-9 else float('inf')


def centerline(p: WaveBendParams, s0: float, s1: float, tc: float, side: int):
    """Centreline of one slit from s0 to s1, on side +1 or -1 of the line t=tc.

    Returns ('poly', [points]) or ('arc', start, mid, end).
    """
    t_mid = tc + side * 0.5 * p.jog
    t_end = t_mid + side * p.amplitude
    if p.pattern == PATTERN_OFFSET_SLITS or p.amplitude <= 1e-9:
        return ('poly', [(s0, t_mid), (s1, t_mid)])
    if p.pattern == PATTERN_SMILE_TRAPEZOID:
        run = _leg_run(p)
        return ('poly', [(s0, t_end), (s0 + run, t_mid), (s1 - run, t_mid), (s1, t_end)])
    return ('arc', (s0, t_end), (0.5 * (s0 + s1), t_mid), (s1, t_end))


def _circle_through(a: Point, b: Point, c: Point) -> Tuple[Point, float]:
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), math.hypot(ax - ux, ay - uy)


def sample(cl, n: int = 48) -> List[Point]:
    """Points along a centreline (arcs are sampled)."""
    if cl[0] == 'poly':
        return list(cl[1])
    _, a, m, b = cl
    (cx, cy), r = _circle_through(a, m, b)
    a0 = math.atan2(a[1] - cy, a[0] - cx)
    am = math.atan2(m[1] - cy, m[0] - cx)
    a1 = math.atan2(b[1] - cy, b[0] - cx)
    sweep = (a1 - a0) % (2 * math.pi)
    if not (0 < (am - a0) % (2 * math.pi) < sweep):   # go the other way round
        sweep -= 2 * math.pi
    return [(cx + r * math.cos(a0 + sweep * i / n), cy + r * math.sin(a0 + sweep * i / n))
            for i in range(n + 1)]


def _unit(dx, dy):
    d = math.hypot(dx, dy)
    return (dx / d, dy / d)


def _offset_polyline(pts: List[Point], d: float) -> List[Point]:
    """Offset a polyline to its left by d, with mitred joins."""
    out = []
    for i, (x, y) in enumerate(pts):
        if i == 0:
            tx, ty = _unit(pts[1][0] - x, pts[1][1] - y)
            nx, ny = -ty, tx
            out.append((x + d * nx, y + d * ny))
        elif i == len(pts) - 1:
            tx, ty = _unit(x - pts[i - 1][0], y - pts[i - 1][1])
            nx, ny = -ty, tx
            out.append((x + d * nx, y + d * ny))
        else:
            t1 = _unit(x - pts[i - 1][0], y - pts[i - 1][1])
            t2 = _unit(pts[i + 1][0] - x, pts[i + 1][1] - y)
            n1, n2 = (-t1[1], t1[0]), (-t2[1], t2[0])
            mx, my = _unit(n1[0] + n2[0], n1[1] + n2[1])
            scale = d / max(1e-9, mx * n1[0] + my * n1[1])
            out.append((x + scale * mx, y + scale * my))
    return out


def slit_outline(cl, kerf: float, relief_diameter: float = 0.0) -> List[tuple]:
    """Closed outline of one slit (plus any relief circles) as primitives.

    Primitives: ('line', p0, p1), ('arc', start, mid, end) and
    ('circle', centre, radius). Relief circles are separate closed curves that
    overlap the slit ends; the cut takes every profile, so they merge.
    """
    h = 0.5 * kerf
    prims = []
    if cl[0] == 'poly':
        pts = cl[1]
        left = _offset_polyline(pts, h)
        right = _offset_polyline(pts, -h)
        for a, b in zip(left, left[1:]):
            prims.append(('line', a, b))
        e = pts[-1]
        te = _unit(e[0] - pts[-2][0], e[1] - pts[-2][1])
        prims.append(('arc', left[-1], (e[0] + h * te[0], e[1] + h * te[1]), right[-1]))
        rr = right[::-1]
        for a, b in zip(rr, rr[1:]):
            prims.append(('line', a, b))
        s = pts[0]
        ts = _unit(pts[1][0] - s[0], pts[1][1] - s[1])
        prims.append(('arc', right[0], (s[0] - h * ts[0], s[1] - h * ts[1]), left[0]))
        ends = (s, e)
    else:
        _, a, m, b = cl
        (cx, cy), r = _circle_through(a, m, b)

        def radial(p, rr):
            ux, uy = _unit(p[0] - cx, p[1] - cy)
            return (cx + rr * ux, cy + rr * uy)

        outer = [radial(q, r + h) for q in (a, m, b)]
        inner = [radial(q, r - h) for q in (a, m, b)]
        prims.append(('arc', outer[0], outer[1], outer[2]))
        pts = sample(cl, 8)
        tb = _unit(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
        prims.append(('arc', outer[2], (b[0] + h * tb[0], b[1] + h * tb[1]), inner[2]))
        prims.append(('arc', inner[2], inner[1], inner[0]))
        ta = _unit(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        prims.append(('arc', inner[0], (a[0] - h * ta[0], a[1] - h * ta[1]), outer[0]))
        ends = (a, b)
    if relief_diameter > kerf + 1e-9:
        for c in ends:
            prims.append(('circle', c, 0.5 * relief_diameter))
    return prims


# --------------------------------------------------------------------------- layout

def slit_count(bend: BendInfo, p: WaveBendParams) -> int:
    available = bend.length - 2.0 * p.end_margin
    pitch = p.slot_length - p.overlap
    if pitch <= H.EPS or p.slot_length <= H.EPS or available + H.EPS < p.slot_length:
        return 0
    return 1 + int(math.floor((available - p.slot_length + H.EPS) / pitch))


def layout_centerlines(bend: BendInfo, p: WaveBendParams):
    """Centrelines of every slit, alternating sides, centred along the line."""
    n = slit_count(bend, p)
    if n < 1:
        return []
    pitch = p.slot_length - p.overlap
    total = p.slot_length + (n - 1) * pitch
    s = 0.5 * (bend.length - total)
    tc = _bend_centre(bend)
    result = []
    for i in range(n):
        side = 1 if i % 2 == 0 else -1
        result.append(centerline(p, s, s + p.slot_length, tc, side))
        s += pitch
    return result


def layout_slit_outlines(bend: BendInfo, p: WaveBendParams) -> List[List[tuple]]:
    return [slit_outline(cl, p.kerf, p.relief_diameter) for cl in layout_centerlines(bend, p)]


# --------------------------------------------------------------------------- straps

def _seg_point_dist(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    u = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - ax - u * dx, p[1] - ay - u * dy)


def _segments_cross(a, b, c, d) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0) and 0 not in (o1, o2, o3, o4)


def _polyline_dist(p1: List[Point], p2: List[Point]) -> float:
    best = float('inf')
    for a, b in zip(p1, p1[1:]):
        for c, d in zip(p2, p2[1:]):
            if _segments_cross(a, b, c, d):
                return 0.0
            best = min(best, _seg_point_dist(a, c, d), _seg_point_dist(b, c, d),
                       _seg_point_dist(c, a, b), _seg_point_dist(d, a, b))
    return best


def _clearance(cl1, cl2, p: WaveBendParams) -> float:
    """Material width between two slits (kerf and relief holes removed)."""
    s1, s2 = sample(cl1), sample(cl2)
    clear = _polyline_dist(s1, s2) - p.kerf
    if p.relief_diameter > p.kerf:
        r = 0.5 * p.relief_diameter
        for end in (s1[0], s1[-1]):
            clear = min(clear, _polyline_dist([end, end], s2) - r - 0.5 * p.kerf)
        for end in (s2[0], s2[-1]):
            clear = min(clear, _polyline_dist([end, end], s1) - r - 0.5 * p.kerf)
    return clear


def strap_width(bend: BendInfo, p: WaveBendParams) -> Optional[float]:
    """Narrowest material between any two slits, or None with fewer than two."""
    cls = layout_centerlines(bend, p)
    if len(cls) < 2:
        return None
    w = _clearance(cls[0], cls[1], p)
    if len(cls) > 2:   # same-side neighbours must not run into each other either
        w = min(w, _clearance(cls[0], cls[2], p))
    return w


def strap_angle(p: WaveBendParams) -> float:
    """Angle of the straps to the bend line (radians)."""
    if p.pattern == PATTERN_SMILE_TRAPEZOID:
        return p.leg_angle
    if p.pattern == PATTERN_SMILE_ARC and p.amplitude > 0:
        # The chord-end tangent of a circular arc with sagitta h and half chord c.
        c = 0.5 * p.slot_length
        return 2.0 * math.atan2(p.amplitude, c)
    return 0.0


# --------------------------------------------------------------------------- limits

def default_kerf(thickness: float) -> float:
    """Default slit width for this stock: the cut chart's kerf (interpolated),
    or DEFAULT_KERF_T * T without a chart."""
    table = H.KERF_TABLE
    if not table:
        return H.DEFAULT_KERF_T * thickness
    if thickness <= table[0][0]:
        return table[0][1]
    for (t0, k0), (t1, k1) in zip(table, table[1:]):
        if thickness <= t1:
            return k0 + (k1 - k0) * (thickness - t0) / (t1 - t0)
    return table[-1][1]


def slit_limits(bend: BendInfo, p: WaveBendParams) -> dict:
    """Allowed range of each slit parameter (name -> Range)."""
    t = bend.thickness
    tc = _bend_centre(bend)
    kerf = Range(H.MIN_KERF_ABS, max(H.MAX_KERF_T * t, default_kerf(t)))
    if p.pattern == PATTERN_OFFSET_SLITS:
        # Straight slits: the strap is the gap between them, jog - kerf.
        jog = Range(p.kerf + H.MIN_STRAP_T * t, p.kerf + H.MAX_STRAP_T * t)
    else:
        jog = Range(0.0, H.MAX_JOG_T * t)

    # Slit ends must stay inside the flanges, leaving one T of material.
    reach = H.MAX_AMPLITUDE_T * t
    for depth in (bend.flange_depth_a, bend.flange_depth_b):
        if depth is not None:
            reach = min(reach, tc + depth - H.MIN_FLANGE_REMNANT_T * t
                        - 0.5 * p.jog - 0.5 * max(p.kerf, p.relief_diameter))
    if p.pattern == PATTERN_OFFSET_SLITS:
        amplitude = Range(0.0, 0.0)
    else:
        amplitude = Range(H.MIN_AMPLITUDE_T * t, reach)

    leg_angle = Range(math.radians(H.MIN_LEG_ANGLE_DEG), math.radians(H.MAX_LEG_ANGLE_DEG))

    if p.pattern == PATTERN_SMILE_TRAPEZOID:
        slit_min = 2.0 * _leg_run(p) + t
    elif p.pattern == PATTERN_SMILE_ARC:
        slit_min = max(2.0 * p.amplitude, 2.0 * t)   # at most a half circle
    else:
        slit_min = 2.0 * t
    slot_length = Range(slit_min, bend.length - 2.0 * p.end_margin)
    end_margin = Range(max(H.MIN_END_MARGIN_T * t, bend.relief_width),
                       0.5 * (bend.length - p.slot_length))
    overlap = Range(-0.5 * p.slot_length, 0.5 * p.slot_length)
    relief = Range(0.0, H.MAX_RELIEF_T * t)
    return dict(slot_length=slot_length, end_margin=end_margin, kerf=kerf, jog=jog,
                amplitude=amplitude, leg_angle=leg_angle, overlap=overlap,
                relief_diameter=relief)


def slit_fields(pattern: str) -> Tuple[str, ...]:
    """Parameters that apply to a slit pattern, in dialog order."""
    base = ('slot_length', 'overlap', 'end_margin', 'kerf', 'jog')
    if pattern == PATTERN_SMILE_TRAPEZOID:
        return base + ('amplitude', 'leg_angle', 'relief_diameter')
    if pattern == PATTERN_SMILE_ARC:
        return base + ('amplitude', 'relief_diameter')
    return base + ('relief_diameter',)


_LABELS = {
    'slot_length': 'Slit length', 'overlap': 'Overlap', 'end_margin': 'End margin',
    'kerf': 'Kerf', 'jog': 'Jog', 'amplitude': 'Amplitude', 'leg_angle': 'Leg angle',
    'relief_diameter': 'End relief',
}


def validate_slits(bend: BendInfo, p: WaveBendParams, fmt) -> List[Issue]:
    issues = []
    limits = slit_limits(bend, p)
    for name in slit_fields(p.pattern):
        rng, value = limits[name], getattr(p, name)
        label = _LABELS[name]
        show = (lambda v: f'{math.degrees(v):.1f} deg') if name == 'leg_angle' else fmt
        if rng.empty:
            issues.append(Issue(name, f'{label}: no valid value fits this bend '
                                      f'(min {show(rng.min)} > max {show(rng.max)}).'))
        elif not rng.contains(value):
            issues.append(Issue(name, f'{label} {show(value)} is outside '
                                      f'{show(rng.min)} to {show(rng.max)}.'))
    if issues:
        return issues
    n = slit_count(bend, p)
    if n < 2:
        issues.append(Issue('slot_length', 'At least two slits must fit on the bend line.'))
        return issues
    w = strap_width(bend, p)
    t = bend.thickness
    if w < H.MIN_STRAP_T * t - 1e-9 or w > H.MAX_STRAP_T * t + 1e-9:
        issues.append(Issue('overlap', f'Strap width {fmt(w)} is outside {fmt(H.MIN_STRAP_T * t)} '
                                       f'to {fmt(H.MAX_STRAP_T * t)}; adjust overlap or jog.'))
    return issues


# --------------------------------------------------------------------------- defaults

def _clamp(v: float, rng: Range) -> float:
    return rng.min if rng.empty else min(max(v, rng.min), rng.max)


def recommended_slit_params(bend: BendInfo, pattern: str) -> WaveBendParams:
    t = bend.thickness
    p = WaveBendParams(slot_length=H.DEFAULT_SLIT_LENGTH_T * t, bridge=0.0,
                       end_margin=H.DEFAULT_END_MARGIN_T * t, overrun=0.0, pattern=pattern,
                       kerf=default_kerf(t), leg_angle=math.radians(H.DEFAULT_LEG_ANGLE_DEG))
    p.kerf = _clamp(p.kerf, slit_limits(bend, p)['kerf'])
    if pattern == PATTERN_OFFSET_SLITS:
        p.jog = p.kerf + H.DEFAULT_OFFSET_STRAP_T * t
        p.overlap = H.DEFAULT_OFFSET_OVERLAP_T * t
    else:
        p.jog = H.DEFAULT_JOG_T * t
        p.amplitude = H.DEFAULT_AMPLITUDE_T * t
    for name in ('jog', 'amplitude', 'end_margin', 'slot_length'):
        setattr(p, name, _clamp(getattr(p, name), slit_limits(bend, p)[name]))
    if pattern != PATTERN_OFFSET_SLITS:
        p.overlap = solve_overlap(bend, p, H.DEFAULT_STRAP_T * t)
    return p


def solve_overlap(bend: BendInfo, p: WaveBendParams, target: float) -> float:
    """Overlap giving a strap width close to target (bisection; straps narrow
    as overlap grows)."""
    rng = slit_limits(bend, p)['overlap']
    lo, hi = rng.min, rng.max
    q = WaveBendParams(**{**p.__dict__})

    def width(ov):
        q.overlap = ov
        w = strap_width(bend, q)
        return float('inf') if w is None else w

    if width(hi) >= target:
        return hi
    if width(lo) <= target:
        return lo
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if width(mid) > target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)
