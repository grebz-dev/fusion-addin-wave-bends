"""Bend math, parameter limits and validation for wave bends.

Pure Python: no Fusion imports, so this module is unit-testable outside Fusion.
All lengths in cm, angles in radians.
"""

import math
from typing import Iterable, List

from . import heuristics as H
from . import slits
from .model import (BendInfo, Issue, Limits, Range, WaveBendParams, PATTERNS, PATTERN_SLOTS,
                    SHAPES, SHAPE_OBROUND, SHAPE_RECTANGLE, SLIT_PATTERNS)


def bend_allowance(bend: BendInfo) -> float:
    """Flat length of the bend zone: BA = theta * (R + K*T)."""
    return bend.angle * (bend.inner_radius + bend.k_factor * bend.thickness)


def slot_width(bend: BendInfo, params: WaveBendParams) -> float:
    """Slot extent across the bend line: the bend zone plus overrun each side."""
    return bend_allowance(bend) + 2.0 * params.overrun


def effective_corner_radius(bend: BendInfo, params: WaveBendParams) -> float:
    """Corner radius actually used for the slot outline."""
    half_min = 0.5 * min(params.slot_length, slot_width(bend, params))
    if params.shape == SHAPE_OBROUND:
        return half_min
    return max(0.0, min(params.corner_radius, half_min))


def bend_issues(bend: BendInfo) -> List[Issue]:
    """Problems with the bend itself, independent of the wave parameters."""
    issues = []
    if bend.thickness <= H.EPS:
        issues.append(Issue('bend', 'Material thickness must be positive.'))
    if bend.inner_radius < 0:
        issues.append(Issue('bend', 'Bend radius cannot be negative.'))
    if not (H.EPS < bend.angle <= math.pi + H.EPS):
        issues.append(Issue('bend', 'Bend angle must be between 0 and 180 degrees.'))
    if not (0.0 <= bend.k_factor <= 1.0):
        issues.append(Issue('bend', 'K factor must be between 0 and 1.'))
    if bend.length <= H.EPS:
        issues.append(Issue('bend', 'Bend line has no length.'))
    return issues


def compute_limits(bend: BendInfo, params: WaveBendParams) -> Limits:
    """Allowed range of each parameter for this bend.

    Some ranges depend on the other current parameters (for example, the
    maximum slot length depends on the end margin), so the current params
    are passed in.
    """
    t = bend.thickness
    length = bend.length

    end_margin_min = max(H.MIN_END_MARGIN_T * t, bend.relief_width)
    corner_min_len = 2.0 * params.corner_radius if params.shape == SHAPE_RECTANGLE else 0.0
    slot_min = max(H.MIN_SLOT_LENGTH_T * t, corner_min_len)

    slot_length = Range(slot_min, length - 2.0 * params.end_margin)
    end_margin = Range(end_margin_min, 0.5 * (length - params.slot_length))
    bridge = Range(max(H.MIN_BRIDGE_T * t, bend.relief_remnant), 0.5 * length)

    overrun_max = H.MAX_OVERRUN_T * t
    for depth in (bend.flange_depth_a, bend.flange_depth_b):
        if depth is not None:
            overrun_max = min(overrun_max, depth - H.MIN_FLANGE_REMNANT_T * t)
    overrun = Range(0.0, overrun_max)

    corner = Range(0.0, 0.5 * min(params.slot_length, slot_width(bend, params)))

    return Limits(slot_length=slot_length, bridge=bridge, end_margin=end_margin,
                  overrun=overrun, corner_radius=corner)


def merge_limits(limits: Iterable[Limits]) -> Limits:
    """Intersect the limits of several bends (strictest wins)."""
    limits = list(limits)
    if not limits:
        raise ValueError('no limits to merge')

    def merge(name):
        rs = [getattr(lim, name) for lim in limits]
        return Range(max(r.min for r in rs), min(r.max for r in rs))

    return Limits(slot_length=merge('slot_length'), bridge=merge('bridge'),
                  end_margin=merge('end_margin'), overrun=merge('overrun'),
                  corner_radius=merge('corner_radius'))


def slot_count(bend: BendInfo, params: WaveBendParams) -> int:
    """Number of cuts that fit between the end margins."""
    if params.pattern in SLIT_PATTERNS:
        return slits.slit_count(bend, params)
    available = bend.length - 2.0 * params.end_margin
    pitch = params.slot_length + params.bridge
    if pitch <= H.EPS or available + H.EPS < params.slot_length:
        return 0
    return int(math.floor((available + params.bridge + H.EPS) / pitch))


_LABELS = {
    'slot_length': 'Slot length',
    'bridge': 'Bridge',
    'end_margin': 'End margin',
    'overrun': 'Overrun',
    'corner_radius': 'Corner radius',
}


def validate(bend: BendInfo, params: WaveBendParams, fmt=None) -> List[Issue]:
    """Return every problem with these params on this bend (empty = valid).

    fmt: optional callable formatting a length (cm) for messages.
    """
    fmt = fmt or (lambda v: f'{v * 10:.3g} mm')
    issues = bend_issues(bend)
    if issues:
        return issues

    if params.pattern not in PATTERNS:
        return [Issue('pattern', f'Unknown pattern "{params.pattern}".')]
    if params.pattern in SLIT_PATTERNS:
        return slits.validate_slits(bend, params, fmt)

    if params.shape not in SHAPES:
        issues.append(Issue('shape', f'Unknown slot shape "{params.shape}".'))

    limits = compute_limits(bend, params)
    for name, label in _LABELS.items():
        if name == 'corner_radius' and params.shape != SHAPE_RECTANGLE:
            continue
        rng: Range = getattr(limits, name)
        value = getattr(params, name)
        if rng.empty:
            issues.append(Issue(name, f'{label}: no valid value fits this bend '
                                      f'(min {fmt(rng.min)} > max {fmt(rng.max)}).'))
        elif not rng.contains(value):
            issues.append(Issue(name, f'{label} {fmt(value)} is outside '
                                      f'{fmt(rng.min)} to {fmt(rng.max)}.'))

    if not issues and slot_count(bend, params) < 1:
        issues.append(Issue('slot_length', 'No slot fits on this bend line.'))
    return issues


def _clamp(v: float, rng: Range) -> float:
    if rng.empty:
        return rng.min
    return min(max(v, rng.min), rng.max)


def recommended_params(bend: BendInfo, shape: str = SHAPE_OBROUND,
                       pattern: str = PATTERN_SLOTS) -> WaveBendParams:
    """Sensible defaults for a bend, clamped into the valid ranges."""
    if pattern in SLIT_PATTERNS:
        p = slits.recommended_slit_params(bend, pattern)
        p.shape = shape
        return p
    t = bend.thickness
    p = WaveBendParams(
        slot_length=H.DEFAULT_SLOT_LENGTH_T * t,
        bridge=H.DEFAULT_BRIDGE_T * t,
        end_margin=H.DEFAULT_END_MARGIN_T * t,
        overrun=H.DEFAULT_OVERRUN_T * t,
        shape=shape,
        corner_radius=0.25 * t if shape == SHAPE_RECTANGLE else 0.0,
    )
    lim = compute_limits(bend, p)
    p.end_margin = _clamp(p.end_margin, lim.end_margin)
    p.bridge = _clamp(p.bridge, lim.bridge)
    p.overrun = _clamp(p.overrun, lim.overrun)
    lim = compute_limits(bend, p)
    p.slot_length = _clamp(p.slot_length, lim.slot_length)
    lim = compute_limits(bend, p)
    p.corner_radius = _clamp(p.corner_radius, lim.corner_radius)
    return p
