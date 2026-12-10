"""core/cutter.py: box/disc decomposition must cover exactly the cut outlines."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

import core  # noqa: E402
from core import cutter  # noqa: E402
from core.slits import _circle_through  # noqa: E402

MM = 0.1


def bend(**kw):
    base = dict(thickness=1.5 * MM, inner_radius=1.5 * MM, angle=math.pi / 2,
                length=100 * MM, k_factor=0.44, flange_depth_a=30 * MM, flange_depth_b=30 * MM)
    base.update(kw)
    return core.BendInfo(**base)


def _arc_points(a, m, b, n=64):
    (cx, cy), r = _circle_through(a, m, b)
    a0 = math.atan2(a[1] - cy, a[0] - cx)
    am = math.atan2(m[1] - cy, m[0] - cx)
    a1 = math.atan2(b[1] - cy, b[0] - cx)

    def ccw(x, y):
        return (y - x) % (2 * math.pi)
    sweep = ccw(a0, a1)
    if ccw(a0, am) > sweep:       # mid isn't on the ccw path: go clockwise
        sweep -= 2 * math.pi
    return [(cx + r * math.cos(a0 + sweep * i / n), cy + r * math.sin(a0 + sweep * i / n))
            for i in range(n + 1)]


def outline_regions(prims):
    """(polygon, circles) from layout primitives."""
    poly, circles = [], []
    for p in prims:
        if p[0] == 'line':
            poly += [p[1], p[2]]
        elif p[0] == 'arc':
            poly += _arc_points(p[1], p[2], p[3])
        elif p[0] == 'circle':
            circles.append((p[1], p[2]))
    return poly, circles


def in_polygon(pt, poly):
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def in_outline(pt, region):
    poly, circles = region
    return in_polygon(pt, poly) or any(math.hypot(pt[0] - c[0], pt[1] - c[1]) <= r
                                       for c, r in circles)


def mismatch(test, b, p, n=60, tol=None):
    """Fraction of grid points (around each cut) where primitives and outline disagree,
    skipping points within tol of either boundary."""
    outlines = core.layout_cuts(b, p)
    prims = cutter.cut_primitives(b, p)
    test.assertEqual(len(prims), len(outlines))
    tol = tol if tol is not None else 0.002 * b.thickness
    bad = total = 0
    for out, pr in zip(outlines, prims):
        region = outline_regions(out)
        xs = [q[0] for q in region[0]]
        ys = [q[1] for q in region[0]]
        for c, r in region[1]:
            xs += [c[0] - r, c[0] + r]
            ys += [c[1] - r, c[1] + r]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        mx, my = 0.1 * (x1 - x0) + tol, 0.1 * (y1 - y0) + tol
        for i in range(n + 1):
            for j in range(n + 1):
                pt = (x0 - mx + (x1 - x0 + 2 * mx) * i / n, y0 - my + (y1 - y0 + 2 * my) * j / n)
                a = in_outline(pt, region)
                strict = cutter.point_in_cut(pt, pr, -tol)
                loose = cutter.point_in_cut(pt, pr, tol)
                if strict != loose:
                    continue      # on the primitives' boundary
                total += 1
                if a != strict:
                    bad += 1
    return bad / max(total, 1)


class SlotTest(unittest.TestCase):
    def test_obround_exact(self):
        b = bend()
        p = core.recommended_params(b)
        self.assertLess(mismatch(self, b, p), 0.005)

    def test_rectangle_corner_radii(self):
        b = bend()
        for r in (0.0, 0.2 * MM, 0.5 * MM):
            p = core.recommended_params(b, shape=core.SHAPE_RECTANGLE)
            p.corner_radius = r
            self.assertEqual(core.validate(b, p), [], r)
            self.assertLess(mismatch(self, b, p), 0.005, r)

    def test_obround_dedupes_discs(self):
        s = core.Slot(0.0, 1.0, 0.0, 3.0, 0.5)   # long across: discs collapse in s
        prims = cutter.slot_primitives(s)
        self.assertEqual(sum(1 for q in prims if q[0] == 'cyl'), 2)
        self.assertEqual(sum(1 for q in prims if q[0] == 'box'), 1)

    def test_sharp_rectangle_is_one_box(self):
        prims = cutter.slot_primitives(core.Slot(0.0, 2.0, 0.0, 1.0, 0.0))
        self.assertEqual(prims, [('box', (1.0, 0.5), (1.0, 0.0), 2.0, 1.0)])


class SlitTest(unittest.TestCase):
    def test_offset_slits(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_OFFSET_SLITS)
        self.assertLess(mismatch(self, b, p), 0.005)

    def test_trapezoid_smiles(self):
        # Joints: the outline mitres the outer corner, the discs round it, so
        # allow a small difference there.
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        self.assertLess(mismatch(self, b, p), 0.02)

    def test_relief_holes(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_OFFSET_SLITS)
        p.relief_diameter = 2 * p.kerf
        prims = cutter.cut_primitives(b, p)
        self.assertTrue(all(sum(1 for q in c if q[0] == 'cyl' and abs(q[2] - p.kerf) < 1e-12) == 2
                            for c in prims))

    def test_arc_smiles_unsupported(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        self.assertIsNone(cutter.cut_primitives(b, p))


if __name__ == '__main__':
    unittest.main()
