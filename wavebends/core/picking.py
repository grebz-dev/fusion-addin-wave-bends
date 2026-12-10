"""Pure-Python side of picking an existing wave bend: faces to wave bends,
timeline group names, list labels and the highlight drawn on the chosen bend.

All lengths in cm.
"""

import math
import re
from typing import List, Optional, Sequence, Tuple

from .resolve import BendFingerprint, Vec3

# A picked face is on a wave bend's bend if its axis is this close to the
# stored one (angle, and distance between the axis lines) and its radius is the
# bend's inner or outer radius.
PICK_AXIS_ANGLE = math.radians(0.5)
PICK_TOL = 1e-3          # cm
# The pick point may lie this far (fraction of the bend length) past either end.
PICK_END_SLACK = 0.05

GROUP_PREFIX = 'Wave Bend'
_GROUP_RE = re.compile(r'^Wave Bend(?: (\d+))?(?: \((.*)\))?$')


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3, s: float = 1.0) -> Vec3:
    return (a[0] + s * b[0], a[1] + s * b[1], a[2] + s * b[2])


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _line_distance(p: Vec3, origin: Vec3, axis: Vec3) -> float:
    """Distance from p to the line through origin along unit axis."""
    d = _sub(p, origin)
    t = _dot(d, axis)
    return _norm(_add(d, axis, -t))


# --------------------------------------------------------------------------- faces

def face_score(fp: BendFingerprint, axis: Vec3, axis_point: Vec3, radius: float,
               point: Vec3) -> Optional[float]:
    """How far along the bend a picked cylindrical face lies (0 = at the bend's
    middle, 0.5 = at an end), or None if the face is not on this bend.

    axis/axis_point/radius describe the picked face's cylinder; point is the
    pick point (or any point on the face).
    """
    if abs(_dot(fp.axis, axis)) < math.cos(PICK_AXIS_ANGLE):
        return None
    if _line_distance(axis_point, fp.axis_point, fp.axis) > PICK_TOL:
        return None
    radii = (fp.radius, fp.radius + fp.thickness)
    if min(abs(radius - r) for r in radii) > PICK_TOL:
        return None
    along = abs(_dot(_sub(point, fp.mid), fp.axis)) / max(fp.length, 1e-6)
    if along > 0.5 + PICK_END_SLACK:
        return None
    return along


def pick_by_face(fps: Sequence[Optional[BendFingerprint]], axis: Vec3, axis_point: Vec3,
                 radius: float, point: Vec3) -> Optional[int]:
    """Index of the fingerprint the picked face belongs to (closest to its middle)."""
    best = None
    for i, fp in enumerate(fps):
        if fp is None:
            continue
        score = face_score(fp, axis, axis_point, radius, point)
        if score is not None and (best is None or score < best[0]):
            best = (score, i)
    return best[1] if best else None


def highlight_lines(fp: BendFingerprint) -> List[Tuple[Vec3, Vec3]]:
    """Segments along the bend's inner and outer surface, at mid-arc."""
    t = _dot(_sub(fp.mid, fp.axis_point), fp.axis)
    centre = _add(fp.axis_point, fp.axis, t)
    out = _sub(fp.mid, centre)
    n = _norm(out)
    if n < 1e-9:
        return []
    out = (out[0] / n, out[1] / n, out[2] / n)
    half = fp.length / 2
    lines = []
    for r in (fp.radius, fp.radius + fp.thickness):
        c = _add(centre, out, r)
        lines.append((_add(c, fp.axis, -half), _add(c, fp.axis, half)))
    return lines


# --------------------------------------------------------------------------- names

def group_number(name: str) -> Optional[int]:
    """N of a 'Wave Bend N (...)' group name we made, else None."""
    m = _GROUP_RE.match(name or '')
    return int(m.group(1)) if m and m.group(1) else None


def next_group_numbers(existing: Sequence[str], count: int) -> List[int]:
    """count new numbers, after the highest 'Wave Bend N' already in existing."""
    top = max([group_number(n) or 0 for n in existing] + [0])
    unnumbered = sum(1 for n in existing if _GROUP_RE.match(n or '') and group_number(n) is None)
    start = max(top, unnumbered) + 1
    return list(range(start, start + count))


def group_name(number: int, pattern_label: str) -> str:
    return f'{GROUP_PREFIX} {number} ({pattern_label})'


def renamed_group(name: str, pattern_label: str) -> Optional[str]:
    """The group name for a new pattern, or None to leave it alone (the user
    renamed it, or it already says this pattern)."""
    m = _GROUP_RE.match(name or '')
    if not m or not m.group(1):
        return None
    new = group_name(int(m.group(1)), pattern_label)
    return new if new != name else None


def list_labels(names: Sequence[str], pattern_labels: Sequence[str],
                positions: Sequence[int]) -> List[str]:
    """Dropdown labels: the group name, plus the pattern unless the name has
    it, plus the timeline position when two labels would be the same."""
    labels = []
    for name, pattern in zip(names, pattern_labels):
        labels.append(name if f'({pattern})' in name else f'{name}: {pattern}')
    counts = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    return [f'{label} @{pos}' if counts[label] > 1 else label
            for label, pos in zip(labels, positions)]
