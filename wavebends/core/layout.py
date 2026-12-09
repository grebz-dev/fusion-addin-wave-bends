"""Slot placement and outlines in the flat bend-local (s, t) frame.

s runs along the bend line from 0 to L. t runs across it from the stationary
tangent edge: the bend zone is 0 <= t <= BA.
"""

import math
from typing import List

from . import slits
from .model import BendInfo, Layout, Slot, WaveBendParams, SLIT_PATTERNS
from .rules import bend_allowance, effective_corner_radius, slot_count, slot_width


def layout_slots(bend: BendInfo, params: WaveBendParams) -> Layout:
    """Place slots centred on the bend zone and centred along the bend line."""
    ba = bend_allowance(bend)
    n = slot_count(bend, params)
    result = Layout(bend_allowance=ba)
    if n < 1:
        return result

    width = slot_width(bend, params)
    radius = effective_corner_radius(bend, params)
    t0 = 0.5 * ba - 0.5 * width
    t1 = t0 + width

    total = n * params.slot_length + (n - 1) * params.bridge
    s = 0.5 * (bend.length - total)
    for _ in range(n):
        result.slots.append(Slot(s, s + params.slot_length, t0, t1, radius))
        s += params.slot_length + params.bridge
    return result


def slot_outline(slot: Slot, eps: float = 1e-9) -> List[tuple]:
    """Closed counter-clockwise outline of a slot as line and arc primitives.

    Returns ('line', p0, p1) and ('arc', start, mid, end) tuples (three-point
    arcs, here quarter arcs). Zero-length lines are omitted, so an obround
    (radius = half the short side) becomes two lines and four arcs.
    """
    s0, s1, t0, t1, r = slot.s0, slot.s1, slot.t0, slot.t1, slot.corner_radius
    prims = []

    def line(a, b):
        if abs(a[0] - b[0]) > eps or abs(a[1] - b[1]) > eps:
            prims.append(('line', a, b))

    if r <= eps:
        corners = [(s0, t0), (s1, t0), (s1, t1), (s0, t1)]
        for i in range(4):
            line(corners[i], corners[(i + 1) % 4])
        return prims

    k = r * (1.0 - math.sqrt(0.5))   # quarter-arc midpoint inset from the corner

    # bottom edge, bottom-right arc, right edge, top-right arc, ...
    line((s0 + r, t0), (s1 - r, t0))
    prims.append(('arc', (s1 - r, t0), (s1 - k, t0 + k), (s1, t0 + r)))
    line((s1, t0 + r), (s1, t1 - r))
    prims.append(('arc', (s1, t1 - r), (s1 - k, t1 - k), (s1 - r, t1)))
    line((s1 - r, t1), (s0 + r, t1))
    prims.append(('arc', (s0 + r, t1), (s0 + k, t1 - k), (s0, t1 - r)))
    line((s0, t1 - r), (s0, t0 + r))
    prims.append(('arc', (s0, t0 + r), (s0 + k, t0 + k), (s0 + r, t0)))
    return prims


def layout_cuts(bend: BendInfo, params: WaveBendParams) -> List[List[tuple]]:
    """Outline primitives of every cut for any pattern (one list per cut)."""
    if params.pattern in SLIT_PATTERNS:
        return slits.layout_slit_outlines(bend, params)
    return [slot_outline(slot) for slot in layout_slots(bend, params).slots]
