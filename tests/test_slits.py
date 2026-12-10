"""Tests for the thin-slit patterns (smiles and offset slits)."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

import core  # noqa: E402
from core import heuristics as H  # noqa: E402
from core import slits  # noqa: E402

MM = 0.1
SMILES = (core.PATTERN_SMILE_ARC, core.PATTERN_SMILE_TRAPEZOID)


def bend(**kw):
    base = dict(thickness=1.5875 * MM, inner_radius=1.5875 * MM, angle=math.pi / 2,
                length=100 * MM, k_factor=0.44, flange_depth_a=30 * MM, flange_depth_b=30 * MM)
    base.update(kw)
    return core.BendInfo(**base)


def closed(test, prims):
    """Every non-circle primitive ends where the next begins."""
    curves = [p for p in prims if p[0] != 'circle']
    spans = [(p[1], p[2]) if p[0] == 'line' else (p[1], p[3]) for p in curves]
    for (_, end), (start, _) in zip(spans, spans[1:] + spans[:1]):
        test.assertAlmostEqual(end[0], start[0], places=9)
        test.assertAlmostEqual(end[1], start[1], places=9)


class RecommendedTest(unittest.TestCase):
    def test_valid_for_every_slit_pattern_and_thickness(self):
        for pattern in core.SLIT_PATTERNS:
            for t in (0.8 * MM, 1.5875 * MM, 3 * MM):
                b = bend(thickness=t, inner_radius=t)
                p = core.recommended_params(b, pattern=pattern)
                self.assertEqual(core.validate(b, p), [], (pattern, t))
                self.assertGreaterEqual(core.slot_count(b, p), 2)

    def test_smiles_hit_target_strap(self):
        b = bend()
        for pattern in SMILES:
            p = core.recommended_params(b, pattern=pattern)
            self.assertAlmostEqual(core.strap_width(b, p), H.DEFAULT_STRAP_T * b.thickness,
                                   delta=1e-4)

    def test_patent_limits(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        lim = core.slit_limits(b, p)
        self.assertAlmostEqual(lim['kerf'].max, H.MAX_KERF_T * b.thickness)
        self.assertAlmostEqual(lim['jog'].max, 1.0 * b.thickness)
        self.assertAlmostEqual(p.kerf, slits.default_kerf(b.thickness))
        self.assertLessEqual(math.degrees(core.strap_angle(p)), 26.0)


class GeometryTest(unittest.TestCase):
    def test_slits_alternate_sides(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        tc = 0.5 * core.bend_allowance(b)
        mids = [cl[1][1][1] for cl in core.layout_centerlines(b, p)]
        for i, t in enumerate(mids):
            self.assertAlmostEqual(t - tc, (0.5 if i % 2 == 0 else -0.5) * p.jog)

    def test_trapezoid_neighbouring_legs_are_parallel(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        a, c = core.layout_centerlines(b, p)[:2]
        leg_a = math.atan2(a[1][3][1] - a[1][2][1], a[1][3][0] - a[1][2][0])
        leg_c = math.atan2(c[1][1][1] - c[1][0][1], c[1][1][0] - c[1][0][0])
        self.assertAlmostEqual(leg_a, leg_c)
        self.assertAlmostEqual(leg_a, p.leg_angle)

    def test_outlines_closed(self):
        b = bend()
        for pattern in core.SLIT_PATTERNS:
            p = core.recommended_params(b, pattern=pattern)
            for prims in core.layout_cuts(b, p):
                closed(self, prims)

    def test_outline_width_is_kerf(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        prims = core.layout_cuts(b, p)[0]
        outer, inner = prims[0], prims[2]
        _, r_out = slits._circle_through(*outer[1:])
        _, r_in = slits._circle_through(*inner[1:])
        self.assertAlmostEqual(r_out - r_in, p.kerf)

    def test_relief_circles(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_OFFSET_SLITS)
        p.relief_diameter = 1.6 * b.thickness
        prims = core.layout_cuts(b, p)[0]
        self.assertEqual(sum(1 for x in prims if x[0] == 'circle'), 2)


class ValidationTest(unittest.TestCase):
    def test_strap_too_narrow(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        p.overlap = 0.49 * p.slot_length
        self.assertIn('overlap', [i.field for i in core.validate(b, p)])

    def test_default_kerf_from_chart(self):
        # Powermax45 SYNC, mild steel, 45 A: 1.5 mm -> 0.6 mm, 3 mm -> 0.8 mm.
        self.assertAlmostEqual(slits.default_kerf(1.5 * MM), 0.6 * MM)
        self.assertAlmostEqual(slits.default_kerf(2.5 * MM), 0.7 * MM)
        self.assertAlmostEqual(slits.default_kerf(0.2 * MM), 1.1 * MM)   # below the chart
        self.assertAlmostEqual(slits.default_kerf(40 * MM), 2.2 * MM)    # above the chart

    def test_default_kerf_without_chart(self):
        saved = H.KERF_TABLE
        try:
            H.KERF_TABLE = None
            self.assertAlmostEqual(slits.default_kerf(2 * MM), H.DEFAULT_KERF_T * 2 * MM)
        finally:
            H.KERF_TABLE = saved

    def test_thin_stock_allows_chart_kerf(self):
        b = bend(thickness=0.5 * MM, inner_radius=0.5 * MM)
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        self.assertAlmostEqual(p.kerf, 1.1 * MM)   # 2.2 T, above MAX_KERF_T
        self.assertEqual(core.validate(b, p), [])

    def test_kerf_too_wide(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        p.kerf = 2.0 * b.thickness
        self.assertIn('kerf', [i.field for i in core.validate(b, p)])

    def test_offset_slits_need_jog_above_kerf(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_OFFSET_SLITS)
        p.jog = p.kerf + 0.3 * b.thickness   # strap = jog - kerf < 0.5 T
        self.assertIn('jog', [i.field for i in core.validate(b, p)])

    def test_short_flange_limits_amplitude(self):
        b = bend(flange_depth_a=2 * MM)
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        lim = core.slit_limits(b, p)
        tc = 0.5 * core.bend_allowance(b)
        self.assertLess(lim['amplitude'].max, tc + 2 * MM)
        self.assertEqual(core.validate(b, p), [])

    def test_single_slit_rejected(self):
        b = bend(length=20 * MM)
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_TRAPEZOID)
        p.slot_length = 15 * MM
        self.assertTrue(core.validate(b, p))


if __name__ == '__main__':
    unittest.main()
