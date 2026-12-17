"""Tests for core/flange.py: predicting a new edge flange's bend."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

from core import recommended_params, validate  # noqa: E402
from core import flange as F  # noqa: E402

MM = 0.1


class SetbackTest(unittest.TestCase):
    def test_ninety_degree_outer_is_radius_plus_thickness(self):
        self.assertAlmostEqual(F.flange_setback(2 * MM, 3 * MM, math.pi / 2, F.DATUM_OUTER),
                               5 * MM)

    def test_ninety_degree_inner_is_radius(self):
        self.assertAlmostEqual(F.flange_setback(2 * MM, 3 * MM, math.pi / 2, F.DATUM_INNER),
                               3 * MM)

    def test_tangent_is_radius_plus_thickness_at_any_angle(self):
        # As Fusion 2707 builds it, measured at 45, 90 and 135 degrees.
        for deg in (45, 90, 135):
            self.assertAlmostEqual(
                F.flange_setback(1 * MM, 3 * MM, math.radians(deg), F.DATUM_TANGENT), 4 * MM)

    def test_min_height_leaves_flat_material(self):
        t, r = 2 * MM, 3 * MM
        h = F.min_flange_height(t, r, math.pi / 2, F.DATUM_OUTER)
        self.assertGreater(h, F.flange_setback(t, r, math.pi / 2, F.DATUM_OUTER))

    def test_shallow_angle_sets_back_less(self):
        self.assertLess(F.flange_setback(2 * MM, 3 * MM, math.radians(45), F.DATUM_OUTER),
                        F.flange_setback(2 * MM, 3 * MM, math.radians(90), F.DATUM_OUTER))


class LowFlangeTest(unittest.TestCase):
    def test_flange_at_min_height_has_valid_overrun(self):
        t, r = 2.5 * MM, 2.5 * MM
        h = F.min_flange_height(t, r, math.pi / 2, F.DATUM_OUTER)
        b = F.predict_flange_bend(t, r, math.pi / 2, 100 * MM, h, 0.44)
        self.assertEqual(validate(b, recommended_params(b)), [])


class PredictTest(unittest.TestCase):
    def predict(self, **kw):
        args = dict(thickness=2 * MM, radius=2 * MM, angle=math.pi / 2, edge_length=100 * MM,
                    height=25 * MM, k_factor=0.44)
        args.update(kw)
        return F.predict_flange_bend(**args)

    def test_bend_takes_edge_and_rule(self):
        b = self.predict()
        self.assertAlmostEqual(b.length, 100 * MM)
        self.assertAlmostEqual(b.thickness, 2 * MM)
        self.assertAlmostEqual(b.inner_radius, 2 * MM)
        self.assertAlmostEqual(b.angle, math.pi / 2)
        self.assertAlmostEqual(b.flange_depth_b, 21 * MM)
        self.assertIsNone(b.flange_depth_a)

    def test_short_flange_depth_not_negative(self):
        self.assertEqual(self.predict(height=1 * MM).flange_depth_b, 0.0)

    def test_recommended_values_pass_on_prediction(self):
        b = self.predict()
        self.assertEqual(validate(b, recommended_params(b)), [])


if __name__ == '__main__':
    unittest.main()
