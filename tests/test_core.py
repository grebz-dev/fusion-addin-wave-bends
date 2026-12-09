"""Unit tests for the pure-Python wave bend core. Run: python -m unittest discover tests"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

from core import (BendInfo, WaveBendParams, SHAPE_OBROUND, SHAPE_RECTANGLE,  # noqa: E402
                  bend_allowance, compute_limits, merge_limits, recommended_params,
                  slot_count, validate, layout_slots, slot_outline, slot_width)
from core import heuristics as H  # noqa: E402
from core.slits import _circle_through as circle_through  # noqa: E402

MM = 0.1  # 1 mm in cm


def bend(**kw):
    base = dict(thickness=1 * MM, inner_radius=1 * MM, angle=math.pi / 2,
                length=100 * MM, k_factor=0.44)
    base.update(kw)
    return BendInfo(**base)


class BendAllowanceTest(unittest.TestCase):
    def test_ninety_degree(self):
        b = bend()
        expected = math.pi / 2 * (1 + 0.44 * 1) * MM
        self.assertAlmostEqual(bend_allowance(b), expected)

    def test_slot_width_covers_bend_zone(self):
        b = bend()
        p = recommended_params(b)
        self.assertGreaterEqual(slot_width(b, p), bend_allowance(b))


class LimitsTest(unittest.TestCase):
    def test_minimums_scale_with_thickness(self):
        b = bend(thickness=2 * MM)
        lim = compute_limits(b, recommended_params(b))
        self.assertAlmostEqual(lim.bridge.min, H.MIN_BRIDGE_T * 2 * MM)
        self.assertAlmostEqual(lim.end_margin.min, H.MIN_END_MARGIN_T * 2 * MM)
        self.assertAlmostEqual(lim.slot_length.min, H.MIN_SLOT_LENGTH_T * 2 * MM)
        self.assertAlmostEqual(lim.overrun.max, H.MAX_OVERRUN_T * 2 * MM)

    def test_rule_relief_width_raises_end_margin(self):
        b = bend(relief_width=5 * MM)
        lim = compute_limits(b, recommended_params(b))
        self.assertAlmostEqual(lim.end_margin.min, 5 * MM)

    def test_rule_relief_remnant_raises_bridge(self):
        b = bend(relief_remnant=3 * MM)
        lim = compute_limits(b, recommended_params(b))
        self.assertAlmostEqual(lim.bridge.min, 3 * MM)

    def test_short_flange_limits_overrun(self):
        b = bend(flange_depth_a=2 * MM, flange_depth_b=10 * MM)
        lim = compute_limits(b, recommended_params(b))
        self.assertAlmostEqual(lim.overrun.max, 2 * MM - H.MIN_FLANGE_REMNANT_T * MM)

    def test_merge_takes_strictest(self):
        a, b = bend(length=100 * MM), bend(length=40 * MM, relief_width=4 * MM)
        p = recommended_params(b)
        merged = merge_limits([compute_limits(a, p), compute_limits(b, p)])
        self.assertAlmostEqual(merged.end_margin.min, 4 * MM)
        self.assertLessEqual(merged.slot_length.max, compute_limits(b, p).slot_length.max)


class ValidateTest(unittest.TestCase):
    def test_recommended_is_valid(self):
        for b in (bend(), bend(thickness=3 * MM, inner_radius=3 * MM, length=300 * MM),
                  bend(angle=math.pi / 6), bend(length=20 * MM)):
            self.assertEqual(validate(b, recommended_params(b)), [], b)
            self.assertEqual(validate(b, recommended_params(b, SHAPE_RECTANGLE)), [], b)

    def test_bridge_too_thin(self):
        b = bend()
        p = recommended_params(b)
        p.bridge = 0.5 * MM
        self.assertIn('bridge', [i.field for i in validate(b, p)])

    def test_negative_overrun(self):
        b = bend()
        p = recommended_params(b)
        p.overrun = -0.1 * MM
        self.assertIn('overrun', [i.field for i in validate(b, p)])

    def test_bend_too_short(self):
        b = bend(length=5 * MM)   # 2*2mm margins + 2mm min slot > 5mm
        issues = validate(b, recommended_params(b))
        self.assertTrue(issues)

    def test_bad_bend(self):
        self.assertIn('bend', [i.field for i in validate(bend(thickness=0), recommended_params(bend()))])
        self.assertIn('bend', [i.field for i in validate(bend(k_factor=1.5), recommended_params(bend()))])
        self.assertIn('bend', [i.field for i in validate(bend(angle=4.0), recommended_params(bend()))])

    def test_corner_radius_only_checked_for_rectangle(self):
        b = bend()
        p = recommended_params(b)
        p.corner_radius = 1000.0
        self.assertEqual(validate(b, p), [])
        p.shape = SHAPE_RECTANGLE
        self.assertIn('corner_radius', [i.field for i in validate(b, p)])


class LayoutTest(unittest.TestCase):
    def test_count_and_centering(self):
        b = bend(length=100 * MM)
        p = WaveBendParams(slot_length=10 * MM, bridge=2 * MM, end_margin=2 * MM, overrun=0.5 * MM)
        n = slot_count(b, p)
        self.assertEqual(n, (96 + 2) // 12)   # floor((L - 2m + bridge) / pitch) = 8
        lay = layout_slots(b, p)
        self.assertEqual(len(lay.slots), n)
        first, last = lay.slots[0], lay.slots[-1]
        self.assertAlmostEqual(first.s0, b.length - last.s1)      # centred
        self.assertGreaterEqual(first.s0, p.end_margin - 1e-9)
        for a, c in zip(lay.slots, lay.slots[1:]):
            self.assertAlmostEqual(c.s0 - a.s1, p.bridge)
        ba = bend_allowance(b)
        self.assertAlmostEqual(first.t0, -p.overrun)
        self.assertAlmostEqual(first.t1, ba + p.overrun)

    def test_obround_outline_closed(self):
        b = bend()
        lay = layout_slots(b, recommended_params(b))
        prims = slot_outline(lay.slots[0])
        self.assertEqual(sum(1 for p in prims if p[0] == 'arc'), 4)
        # Each primitive ends where the next begins.
        spans = [(p[1], p[2]) if p[0] == 'line' else (p[1], p[3]) for p in prims]
        for (_, end), (start, _) in zip(spans, spans[1:] + spans[:1]):
            self.assertAlmostEqual(end[0], start[0])
            self.assertAlmostEqual(end[1], start[1])

    def test_sharp_rectangle(self):
        b = bend()
        p = recommended_params(b, SHAPE_RECTANGLE)
        p.corner_radius = 0.0
        prims = slot_outline(layout_slots(b, p).slots[0])
        self.assertEqual([x[0] for x in prims], ['line'] * 4)

    def test_arcs_have_correct_radius(self):
        b = bend()
        p = recommended_params(b, SHAPE_RECTANGLE)
        slot = layout_slots(b, p).slots[0]
        for prim in slot_outline(slot):
            if prim[0] == 'arc':
                _, a, m, e = prim
                _, r = circle_through(a, m, e)
                self.assertAlmostEqual(r, slot.corner_radius)


if __name__ == '__main__':
    unittest.main()
