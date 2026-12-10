"""Tests for core/picking.py: picking an existing wave bend, group names, labels."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

from core import picking as P  # noqa: E402
from core import resolve as R  # noqa: E402


def fp(**kw):
    # A bend along x, axis through (0, 0, 3), inner radius 0.15, 10 cm long, centred at x=5.
    base = dict(axis=(1.0, 0.0, 0.0), axis_point=(0.0, 0.0, 3.0), radius=0.15,
                mid=(5.0, 0.1, 2.9), length=10.0, angle=math.pi / 2, thickness=0.15)
    base.update(kw)
    return R.BendFingerprint(**base)


AXIS = (1.0, 0.0, 0.0)
ON_AXIS = (0.0, 0.0, 3.0)


class FaceTest(unittest.TestCase):
    def test_inner_and_outer_face_match(self):
        self.assertIsNotNone(P.face_score(fp(), AXIS, ON_AXIS, 0.15, (5.0, 0.1, 2.9)))
        self.assertIsNotNone(P.face_score(fp(), AXIS, ON_AXIS, 0.30, (2.0, 0.2, 2.8)))

    def test_other_radius_or_axis_does_not(self):
        self.assertIsNone(P.face_score(fp(), AXIS, ON_AXIS, 0.5, (5.0, 0, 3)))
        self.assertIsNone(P.face_score(fp(), (0.0, 1.0, 0.0), ON_AXIS, 0.15, (5.0, 0, 3)))
        self.assertIsNone(P.face_score(fp(), AXIS, (0.0, 1.0, 3.0), 0.15, (5.0, 0, 3)))

    def test_flipped_axis_matches(self):
        self.assertIsNotNone(P.face_score(fp(), (-1.0, 0.0, 0.0), ON_AXIS, 0.15, (5.0, 0, 3)))

    def test_collinear_bends_split_by_position(self):
        left = fp(mid=(5.0, 0.1, 2.9), length=10.0)
        right = fp(mid=(25.0, 0.1, 2.9), length=10.0)
        self.assertEqual(P.pick_by_face([left, right], AXIS, ON_AXIS, 0.15, (24.0, 0, 3)), 1)
        self.assertEqual(P.pick_by_face([left, right], AXIS, ON_AXIS, 0.15, (1.0, 0, 3)), 0)
        self.assertIsNone(P.pick_by_face([left, right], AXIS, ON_AXIS, 0.15, (15.0, 0, 3)))

    def test_legacy_without_fingerprint_is_skipped(self):
        self.assertEqual(P.pick_by_face([None, fp()], AXIS, ON_AXIS, 0.15, (5.0, 0, 3)), 1)

    def test_highlight_lines_lie_on_the_bend(self):
        lines = P.highlight_lines(fp())
        self.assertEqual(len(lines), 2)
        for (a, b), r in zip(lines, (0.15, 0.30)):
            self.assertAlmostEqual(b[0] - a[0], 10.0)
            self.assertAlmostEqual(math.hypot(a[1] - 0.0, a[2] - 3.0), r)


class NameTest(unittest.TestCase):
    def test_numbers_continue_after_existing(self):
        self.assertEqual(P.next_group_numbers(['Wave Bend 2 (Slots)', 'Flanges'], 2), [3, 4])
        self.assertEqual(P.next_group_numbers([], 1), [1])
        # Old unnumbered groups still count.
        self.assertEqual(P.next_group_numbers(['Wave Bend', 'Wave Bend'], 1), [3])

    def test_rename_only_our_numbered_names(self):
        self.assertEqual(P.renamed_group('Wave Bend 3 (Slots)', 'Offset slits'),
                         'Wave Bend 3 (Offset slits)')
        self.assertEqual(P.renamed_group('Wave Bend 3', 'Slots'), 'Wave Bend 3 (Slots)')
        self.assertIsNone(P.renamed_group('Wave Bend 3 (Slots)', 'Slots'))
        self.assertIsNone(P.renamed_group('Front lip', 'Slots'))
        self.assertIsNone(P.renamed_group('Wave Bend', 'Slots'))

    def test_labels(self):
        labels = P.list_labels(['Wave Bend 1 (Slots)', 'Wave Bend', 'Wave Bend'],
                               ['Slots', 'Smile (arc)', 'Smile (arc)'], [4, 9, 14])
        self.assertEqual(labels, ['Wave Bend 1 (Slots)', 'Wave Bend: Smile (arc) @9',
                                  'Wave Bend: Smile (arc) @14'])


if __name__ == '__main__':
    unittest.main()
