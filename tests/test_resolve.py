"""Tests for core/resolve.py: re-solving wave bends after upstream edits."""

import math
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

import core  # noqa: E402
from core import resolve as R  # noqa: E402
from core import heuristics as H  # noqa: E402

MM = 0.1


def bend(**kw):
    base = dict(thickness=1.5 * MM, inner_radius=1.5 * MM, angle=math.pi / 2,
                length=100 * MM, k_factor=0.44, flange_depth_a=30 * MM, flange_depth_b=30 * MM)
    base.update(kw)
    return core.BendInfo(**base)


def fp(**kw):
    base = dict(axis=(1.0, 0.0, 0.0), axis_point=(0.0, 0.0, 3.0), radius=0.15,
                mid=(5.0, 0.1, 3.1), length=10.0, angle=math.pi / 2, thickness=0.15)
    base.update(kw)
    return R.BendFingerprint(**base)


def record_for(b, params, frame=None):
    return R.WaveRecord('w1', params, fingerprint=fp(),
                        signature=R.layout_signature(b, params, frame))


class MatchTest(unittest.TestCase):
    def test_identical_bend_matches(self):
        idx, _ = R.match_bend(fp(), [fp(mid=(5.0, 9.0, 0.0)), fp()])
        self.assertEqual(idx, 1)

    def test_wider_flange_still_matches(self):
        # Width 100 -> 140 mm: mid moves 2 cm along the axis, length grows.
        new = fp(mid=(7.0, 0.1, 3.1), length=14.0)
        idx, _ = R.match_bend(fp(), [new])
        self.assertEqual(idx, 0)

    def test_radius_and_angle_change_still_matches(self):
        new = fp(radius=0.4, mid=(5.0, 0.2, 3.2), angle=math.pi / 4)
        idx, _ = R.match_bend(fp(), [new])
        self.assertEqual(idx, 0)

    def test_perpendicular_bend_rejected(self):
        idx, reason = R.match_bend(fp(), [fp(axis=(0.0, 1.0, 0.0))])
        self.assertIsNone(idx)
        self.assertIn('axis', reason)

    def test_far_bend_rejected(self):
        idx, _ = R.match_bend(fp(), [fp(mid=(5.0, 30.0, 3.1))])
        self.assertIsNone(idx)

    def test_ambiguous_rejected(self):
        # Two identical bends mirrored about the old one: can't tell which.
        a = fp(mid=(5.0, 0.6, 3.1))
        b = fp(mid=(5.0, -0.4, 3.1))
        idx, reason = R.match_bend(fp(), [a, b])
        self.assertIsNone(idx)
        self.assertIn('equally', reason)

    def test_parallel_neighbour_does_not_steal(self):
        # A second parallel bend 5 cm away should lose clearly.
        idx, _ = R.match_bend(fp(), [fp(mid=(5.0, 5.1, 3.1)), fp(mid=(5.0, 0.15, 3.1))])
        self.assertEqual(idx, 1)


class RefitTest(unittest.TestCase):
    def test_kept_when_still_valid(self):
        b = bend()
        p = core.recommended_params(b)
        fit = R.refit_params(bend(length=140 * MM), p)
        self.assertEqual(fit.status, 'kept')
        self.assertEqual(fit.changes, [])

    def test_shallow_flange_clamps_overrun(self):
        b = bend()
        p = core.recommended_params(b)
        p.overrun = 3 * b.thickness
        self.assertEqual(core.validate(b, p), [])
        shallow = bend(flange_depth_b=3 * MM)
        fit = R.refit_params(shallow, p)
        self.assertEqual(fit.status, 'clamped')
        self.assertEqual([c.field for c in fit.changes], ['overrun'])
        self.assertEqual(core.validate(shallow, fit.params), [])
        self.assertAlmostEqual(fit.params.overrun, 3 * MM - H.MIN_FLANGE_REMNANT_T * 1.5 * MM)

    def test_thicker_material_clamps_minimums(self):
        b = bend()
        p = core.recommended_params(b)
        thick = bend(thickness=3 * MM, inner_radius=3 * MM)
        fit = R.refit_params(thick, p)
        self.assertIn(fit.status, ('clamped', 'reset'))
        self.assertEqual(core.validate(thick, fit.params), [])
        self.assertTrue(fit.changes)

    def test_short_bend_reduces_or_resets(self):
        b = bend()
        p = core.recommended_params(b)
        p.slot_length = 60 * MM
        short = bend(length=30 * MM)
        fit = R.refit_params(short, p)
        self.assertIn(fit.status, ('clamped', 'reset'))
        self.assertEqual(core.validate(short, fit.params), [])
        self.assertGreaterEqual(core.slot_count(short, fit.params), 1)

    def test_impossible(self):
        p = core.recommended_params(bend())
        tiny = bend(length=1 * MM)
        fit = R.refit_params(tiny, p)
        self.assertEqual(fit.status, 'impossible')
        self.assertTrue(fit.issues)
        self.assertEqual(fit.params, p)  # untouched

    def test_slit_patterns_refit(self):
        for pattern in core.SLIT_PATTERNS:
            b = bend()
            p = core.recommended_params(b, pattern=pattern)
            thick = bend(thickness=2.5 * MM, inner_radius=2.5 * MM)
            fit = R.refit_params(thick, p)
            self.assertNotEqual(fit.status, 'impossible', pattern)
            self.assertEqual(core.validate(thick, fit.params), [], pattern)
            self.assertEqual(fit.params.pattern, pattern)

    def test_rectangle_keeps_shape(self):
        b = bend()
        p = core.recommended_params(b, shape=core.SHAPE_RECTANGLE)
        fit = R.refit_params(bend(thickness=3 * MM, inner_radius=3 * MM), p)
        self.assertEqual(fit.params.shape, core.SHAPE_RECTANGLE)


class SignatureTest(unittest.TestCase):
    def test_stable(self):
        b = bend()
        p = core.recommended_params(b)
        self.assertEqual(R.layout_signature(b, p), R.layout_signature(replace(b), replace(p)))

    def test_ignores_float_noise(self):
        b = bend()
        p = core.recommended_params(b)
        noisy = replace(b, length=b.length + 1e-9, inner_radius=b.inner_radius - 1e-9)
        self.assertEqual(R.layout_signature(b, p), R.layout_signature(noisy, p))

    def test_sensitive_to_geometry(self):
        b = bend()
        p = core.recommended_params(b)
        base = R.layout_signature(b, p)
        for changed in (replace(b, length=b.length + 0.01), replace(b, inner_radius=0.3),
                        replace(b, angle=math.pi / 4), replace(b, thickness=0.2)):
            self.assertNotEqual(base, R.layout_signature(changed, p))

    def test_flange_depth_alone_does_not_change_layout(self):
        b = bend()
        p = core.recommended_params(b)
        self.assertEqual(R.layout_signature(b, p),
                         R.layout_signature(replace(b, flange_depth_a=50 * MM), p))

    def test_frame_counts(self):
        b = bend()
        p = core.recommended_params(b)
        f1 = ((0, 0, 0), (1, 0, 0), (0, 1, 0))
        f2 = ((0.5, 0, 0), (1, 0, 0), (0, 1, 0))
        self.assertNotEqual(R.layout_signature(b, p, f1), R.layout_signature(b, p, f2))
        self.assertEqual(R.layout_signature(b, p, f1), R.layout_signature(b, p, [list(v) for v in f1]))


class RecordTest(unittest.TestCase):
    def test_round_trip(self):
        b = bend()
        p = core.recommended_params(b, pattern=core.PATTERN_SMILE_ARC)
        rec = R.WaveRecord('abc', p, flip=True, fingerprint=fp(), signature='s')
        back = R.WaveRecord.from_json(rec.to_json())
        self.assertEqual(back, rec)

    def test_forward_compatible(self):
        text = ('{"wave_id": "x", "params": {"slot_length": 1, "bridge": 0.2, '
                '"end_margin": 0.3, "overrun": 0.1, "future_knob": 7}, "new_field": 1}')
        rec = R.WaveRecord.from_json(text)
        self.assertEqual(rec.params.slot_length, 1)
        self.assertIsNone(rec.fingerprint)
        self.assertEqual(rec.signature, '')

    def test_legacy_params_only(self):
        # PR #1 stored asdict(params) on the sketch; it must load as params.
        p = core.recommended_params(bend())
        import json
        from dataclasses import asdict
        self.assertEqual(R.params_from_dict(json.loads(json.dumps(asdict(p)))), p)


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.b = bend()
        self.p = core.recommended_params(self.b)
        self.rec = record_for(self.b, self.p)

    def test_unchanged(self):
        d = R.decide(self.rec, self.b)
        self.assertEqual(d.action, R.ACTION_UNCHANGED)

    def test_flange_height_only_is_unchanged(self):
        d = R.decide(self.rec, replace(self.b, flange_depth_a=60 * MM))
        self.assertEqual(d.action, R.ACTION_UNCHANGED)

    def test_width_change_updates(self):
        d = R.decide(self.rec, replace(self.b, length=140 * MM))
        self.assertEqual(d.action, R.ACTION_UPDATE)
        self.assertIn('layout changed', d.reason)
        self.assertGreater(core.slot_count(replace(self.b, length=140 * MM), d.params),
                           core.slot_count(self.b, self.p))

    def test_unhealthy_forces_update(self):
        d = R.decide(self.rec, self.b, healthy=False)
        self.assertEqual(d.action, R.ACTION_UPDATE)

    def test_rematched_reference_forces_update(self):
        d = R.decide(self.rec, self.b, references_ok=False)
        self.assertEqual(d.action, R.ACTION_UPDATE)

    def test_legacy_record_without_signature_updates_once(self):
        rec = R.WaveRecord('w', self.p)
        d = R.decide(rec, self.b)
        self.assertEqual(d.action, R.ACTION_UPDATE)
        rec.signature = d.signature
        self.assertEqual(R.decide(rec, self.b).action, R.ACTION_UNCHANGED)

    def test_impossible_fails(self):
        d = R.decide(self.rec, replace(self.b, length=1 * MM))
        self.assertEqual(d.action, R.ACTION_FAIL)


if __name__ == '__main__':
    unittest.main()
