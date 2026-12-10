"""Cutter solids for a wave bend, as boxes and cylinders in the flat (s, t) frame.

The custom-feature design (docs/CUSTOM_FEATURE_PLAN.md) cuts with a tool body
held in a Base Feature instead of a sketch and extrude, because a custom
feature's compute may only change base feature bodies, sketch contents and its
own parameters. Fusion's TemporaryBRepManager can make boxes and cylinders
directly (createBox, createCylinderOrCone) and union them, so each cut is
broken down into those:

* ('box', centre (s, t), direction (ds, dt) unit, length, width): a rectangle
  centred at centre, `length` along direction and `width` across it.
* ('cyl', centre (s, t), radius): a disc.

The Fusion adapter extrudes each one symmetrically through the sheet (normal
to the stationary face) and unions them into one tool body.

Exact for slots (any corner radius) and for polyline slits (offset slits and
trapezoid smiles: a capsule per segment, discs at the joints). Arc smiles
return None. The production cutter would use BRepBodyDefinition prisms built
from core.layout_cuts outlines instead (see the plan, step P3).
"""

import math
from typing import List, Optional

from . import slits
from .layout import layout_slots
from .model import BendInfo, Slot, WaveBendParams, PATTERN_SMILE_ARC, SLIT_PATTERNS

EPS = 1e-9


def _box(s0, s1, t0, t1):
    return ('box', (0.5 * (s0 + s1), 0.5 * (t0 + t1)), (1.0, 0.0), s1 - s0, t1 - t0)


def slot_primitives(slot: Slot) -> List[tuple]:
    """A rounded rectangle as up to two boxes and four discs (fewer when degenerate)."""
    s0, s1, t0, t1, r = slot.s0, slot.s1, slot.t0, slot.t1, slot.corner_radius
    r = max(0.0, min(r, 0.5 * (s1 - s0), 0.5 * (t1 - t0)))
    if r <= EPS:
        return [_box(s0, s1, t0, t1)]
    prims = []
    if s1 - s0 - 2 * r > EPS:
        prims.append(_box(s0 + r, s1 - r, t0, t1))
    if t1 - t0 - 2 * r > EPS:
        prims.append(_box(s0, s1, t0 + r, t1 - r))
    for cs in (s0 + r, s1 - r):
        for ct in (t0 + r, t1 - r):
            prims.append(('cyl', (cs, ct), r))
    # An obround collapses two corner discs onto one centre; drop the duplicates.
    seen, out = set(), []
    for p in prims:
        key = p[0] if p[0] == 'box' else (round(p[1][0], 12), round(p[1][1], 12))
        if p[0] == 'box' or key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _capsule_chain(pts, half_width) -> List[tuple]:
    prims = []
    for a, b in zip(pts, pts[1:]):
        ds, dt = b[0] - a[0], b[1] - a[1]
        length = math.hypot(ds, dt)
        if length <= EPS:
            continue
        prims.append(('box', (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])),
                      (ds / length, dt / length), length, 2 * half_width))
    for p in pts:
        prims.append(('cyl', tuple(p), half_width))
    return prims


def cut_primitives(bend: BendInfo, params: WaveBendParams) -> Optional[List[List[tuple]]]:
    """Primitives for every cut (one list per cut), or None if not supported."""
    if params.pattern not in SLIT_PATTERNS:
        return [slot_primitives(s) for s in layout_slots(bend, params).slots]
    if params.pattern == PATTERN_SMILE_ARC:
        return None
    result = []
    h = 0.5 * params.kerf
    for cl in slits.layout_centerlines(bend, params):
        if cl[0] != 'poly':
            return None
        prims = _capsule_chain(cl[1], h)
        if params.relief_diameter > params.kerf + EPS:
            for c in (cl[1][0], cl[1][-1]):
                prims.append(('cyl', tuple(c), 0.5 * params.relief_diameter))
        result.append(prims)
    return result


# --------------------------------------------------------------------------- geometry tests

def point_in_primitive(p, prim, eps: float = 0.0) -> bool:
    if prim[0] == 'cyl':
        (cs, ct), r = prim[1], prim[2]
        return math.hypot(p[0] - cs, p[1] - ct) <= r + eps
    (cs, ct), (ds, dt), length, width = prim[1], prim[2], prim[3], prim[4]
    vs, vt = p[0] - cs, p[1] - ct
    along = vs * ds + vt * dt
    across = -vs * dt + vt * ds
    return abs(along) <= 0.5 * length + eps and abs(across) <= 0.5 * width + eps


def point_in_cut(p, prims, eps: float = 0.0) -> bool:
    return any(point_in_primitive(p, q, eps) for q in prims)
