"""Smoke tests for fusion_ops/resolve_ops.py with adsk mocked out.

These don't prove anything about Fusion; they catch control-flow mistakes
(marker restore, failure capture, the no-change path) that would otherwise
only show up in Fusion. The real test is tests/fusion/resolve_harness.py.
"""

import math
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import importlib.util

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PKG_DIR = os.path.join(ROOT, 'wavebends')

_adsk = mock.MagicMock()
sys.modules.setdefault('adsk', _adsk)
sys.modules.setdefault('adsk.core', _adsk.core)
sys.modules.setdefault('adsk.fusion', _adsk.fusion)

# Other tests put wavebends/ itself on sys.path, where "wavebends" would be the
# add-in's entry module (wavebends.py). Load the folder as a package under its
# own name so the relative imports in fusion_ops resolve.
_spec = importlib.util.spec_from_file_location(
    'wb_pkg', os.path.join(PKG_DIR, '__init__.py'), submodule_search_locations=[PKG_DIR])
_pkg = importlib.util.module_from_spec(_spec)
sys.modules['wb_pkg'] = _pkg

from wb_pkg.fusion_ops import resolve_ops  # noqa: E402
from wb_pkg.fusion_ops import records  # noqa: E402
from wb_pkg import core  # noqa: E402

MM = 0.1
HEALTHY = object()
_adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState = HEALTHY
PARAMETRIC = object()
_adsk.fusion.DesignTypes.ParametricDesignType = PARAMETRIC


def bend_info(**kw):
    base = dict(thickness=1.5 * MM, inner_radius=1.5 * MM, angle=math.pi / 2,
                length=100 * MM, k_factor=0.44, flange_depth_a=30 * MM, flange_depth_b=30 * MM)
    base.update(kw)
    return core.BendInfo(**base)


class FakeTimeline:
    def __init__(self, count, marker=None):
        self.count = count
        self.markerPosition = count if marker is None else marker
        self.moved_to_end = False

    def moveToEnd(self):
        self.moved_to_end = True
        self.markerPosition = self.count


def feature(index, timeline):
    tl_obj = mock.MagicMock()
    tl_obj.index = index

    def roll(before):
        timeline.markerPosition = index if before else index + 1
        return True
    tl_obj.rollTo.side_effect = roll
    f = mock.MagicMock()
    f.timelineObject = tl_obj
    f.healthState = HEALTHY
    return f


def wave(timeline, start, info, frame=((0, 0, 0), (1, 0, 0), (0, 1, 0))):
    params = core.recommended_params(info)
    rec = core.WaveRecord('w%d' % start, params,
                          signature=core.layout_signature(info, params, frame))
    unfold, sketch, cut, refold = (feature(start + i, timeline) for i in range(4))
    unfold.timelineObject.parentGroup = None
    return records.WaveBendFeatures(unfold, sketch, cut, refold, rec)


def design_with(timeline):
    return SimpleNamespace(designType=PARAMETRIC, timeline=timeline)


class ResolveAllTest(unittest.TestCase):
    def test_marker_restored_to_end_even_on_error(self):
        tl = FakeTimeline(20)
        d = design_with(tl)
        wbs = [wave(tl, 3, bend_info()), wave(tl, 9, bend_info())]
        with mock.patch.object(records, 'find_wave_bends', return_value=wbs), \
                mock.patch.object(resolve_ops, 'resolve_one',
                                  side_effect=[RuntimeError('boom'),
                                               resolve_ops.ResolveResult('b', 'unchanged')]):
            results = resolve_ops.resolve_all(d)
        self.assertTrue(tl.moved_to_end)
        self.assertEqual([r.status for r in results], ['failed', 'unchanged'])
        self.assertIn('boom', results[0].reason)

    def test_rolled_back_marker_is_restored_and_later_waves_skipped(self):
        tl = FakeTimeline(20, marker=8)
        d = design_with(tl)
        wbs = [wave(tl, 3, bend_info()), wave(tl, 9, bend_info())]
        calls = []

        def fake_resolve(design, wb, force=False):
            calls.append(wb.timeline_index)
            tl.markerPosition = 0
            return resolve_ops.ResolveResult(wb.name, 'unchanged')
        with mock.patch.object(records, 'find_wave_bends', return_value=wbs), \
                mock.patch.object(resolve_ops, 'resolve_one', side_effect=fake_resolve):
            resolve_ops.resolve_all(d)
        self.assertEqual(calls, [3])
        self.assertEqual(tl.markerPosition, 8)


class ResolveOneTest(unittest.TestCase):
    def _geom(self, info, frame=((0, 0, 0), (1, 0, 0), (0, 1, 0))):
        return SimpleNamespace(info=info, stationary_face='S', inner_face='I', outer_face='O')

    def _run(self, wb, info, refs_ok=True, frame=((0, 0, 0), (1, 0, 0), (0, 1, 0))):
        wb.unfold.stationaryFace = mock.MagicMock(isValid=True)
        geom = self._geom(info)
        with mock.patch.object(resolve_ops, 'find_bend', return_value=('I', refs_ok, 'how')), \
                mock.patch.object(resolve_ops.ba, 'analyse', return_value=geom), \
                mock.patch.object(resolve_ops.ba, '_same_flange', return_value=True), \
                mock.patch.object(resolve_ops.ba, 'frame', return_value=frame), \
                mock.patch.object(resolve_ops.ba, 'fingerprint', return_value=None), \
                mock.patch.object(resolve_ops.wave_cut, 'find_stationary_face',
                                  return_value=mock.MagicMock()) as fsf, \
                mock.patch.object(resolve_ops.wave_cut, 'draw_cuts') as draw, \
                mock.patch.object(resolve_ops.wave_cut, 'clear_sketch'), \
                mock.patch.object(resolve_ops.wave_cut, 'cut_profiles',
                                  return_value=mock.MagicMock(count=1)), \
                mock.patch.object(resolve_ops.records, 'update_record') as upd:
            result = resolve_ops.resolve_one(mock.MagicMock(), wb)
        return result, draw, upd, fsf

    def test_unchanged_does_not_touch_features(self):
        tl = FakeTimeline(10)
        info = bend_info()
        wb = wave(tl, 2, info)
        result, draw, upd, _ = self._run(wb, info)
        self.assertEqual(result.status, 'unchanged')
        draw.assert_not_called()
        upd.assert_not_called()
        wb.cut.deleteMe.assert_not_called()

    def test_wider_bend_redraws_and_records(self):
        tl = FakeTimeline(10)
        wb = wave(tl, 2, bend_info())
        old_sig = wb.record.signature
        old_cut = wb.cut
        result, draw, upd, _ = self._run(wb, bend_info(length=140 * MM))
        self.assertEqual(result.status, 'updated', result.reason)
        draw.assert_called_once()
        upd.assert_called_once()
        self.assertNotEqual(wb.record.signature, old_sig)
        old_cut.deleteMe.assert_called_once()           # the cut is recreated
        self.assertIsNot(wb.cut, old_cut)
        wb.unfold.setUnfoldBends.assert_not_called()   # references were fine

    def test_rematched_bend_repoints_unfold(self):
        tl = FakeTimeline(10)
        wb = wave(tl, 2, bend_info())
        result, *_ = self._run(wb, bend_info(), refs_ok=False)
        self.assertEqual(result.status, 'updated')
        wb.unfold.setUnfoldBends.assert_called()

    def test_impossible_bend_fails_without_edits(self):
        tl = FakeTimeline(10)
        wb = wave(tl, 2, bend_info())
        result, draw, upd, _ = self._run(wb, bend_info(length=1 * MM))
        self.assertEqual(result.status, 'failed')
        draw.assert_not_called()
        upd.assert_not_called()

    def test_thickness_change_reports_param_changes(self):
        tl = FakeTimeline(10)
        wb = wave(tl, 2, bend_info())
        result, *_ = self._run(wb, bend_info(thickness=3 * MM, inner_radius=3 * MM))
        self.assertEqual(result.status, 'updated')
        self.assertTrue(result.changes)


class EditOneTest(unittest.TestCase):
    """Edit Wave Bend: new params (and side) through resolve_one, in place."""

    def _edit(self, wb, info, params, flip):

        wb.unfold.stationaryFace = mock.MagicMock(isValid=True)
        geom = SimpleNamespace(info=info, stationary_face='S', inner_face='I', outer_face='O')
        with mock.patch.object(resolve_ops, 'find_bend', return_value=('I', True, 'how')), \
                mock.patch.object(resolve_ops.ba, 'analyse', return_value=geom) as analyse, \
                mock.patch.object(resolve_ops.ba, '_same_flange', return_value=True), \
                mock.patch.object(resolve_ops.ba, 'frame',
                                  return_value=((0, 0, 0), (1, 0, 0), (0, 1, 0))), \
                mock.patch.object(resolve_ops.ba, 'fingerprint', return_value=None), \
                mock.patch.object(resolve_ops.wave_cut, 'find_stationary_face',
                                  return_value=mock.MagicMock()), \
                mock.patch.object(resolve_ops.wave_cut, 'draw_cuts') as draw, \
                mock.patch.object(resolve_ops.wave_cut, 'clear_sketch'), \
                mock.patch.object(resolve_ops.wave_cut, 'cut_profiles',
                                  return_value=mock.MagicMock(count=1)), \
                mock.patch.object(resolve_ops.records, 'update_record') as upd:
            result = resolve_ops.edit_one(design_with(self.tl), wb, params, flip)
        return result, analyse, draw, upd

    def setUp(self):
        self.tl = FakeTimeline(10)

    def test_pattern_change_redraws_in_place(self):
        info = bend_info()
        wb = wave(self.tl, 2, info)
        smile = core.recommended_params(info, pattern=core.PATTERN_SMILE_ARC)
        result, analyse, draw, upd = self._edit(wb, info, smile, flip=False)
        self.assertEqual(result.status, 'updated', result.reason)
        self.assertEqual(wb.record.params.pattern, core.PATTERN_SMILE_ARC)
        draw.assert_called_once()
        upd.assert_called_once()
        wb.unfold.setUnfoldBends.assert_not_called()      # same side: unfold untouched
        self.assertIsNotNone(analyse.call_args.kwargs['stationary_face'])
        self.assertTrue(self.tl.moved_to_end)             # marker restored

    def test_same_params_are_still_written(self):
        info = bend_info()
        wb = wave(self.tl, 2, info)
        result, _, draw, _ = self._edit(wb, info, wb.record.params, flip=False)
        self.assertEqual(result.status, 'updated')
        draw.assert_called_once()

    def test_flip_repoints_the_unfold(self):
        info = bend_info()
        wb = wave(self.tl, 2, info)
        result, analyse, _, _ = self._edit(wb, info, wb.record.params, flip=True)
        self.assertEqual(result.status, 'updated', result.reason)
        self.assertIsNone(analyse.call_args.kwargs['stationary_face'])
        self.assertTrue(analyse.call_args.kwargs['flip'])
        wb.unfold.setUnfoldBends.assert_called()
        self.assertTrue(wb.record.flip)



class SignatureTest(unittest.TestCase):
    """Auto Re-solve fires only when design_signature changes."""

    def _design(self, bend_position):
        definition = SimpleNamespace(bendPositionType=bend_position, heightDatumType=1,
                                     isFlipped=False, isMiteredCorners=True, extentType=0,
                                     edgeDefinitions=SimpleNamespace(count=1))
        flange = SimpleNamespace(isSuppressed=False, bendRadiusOverride=None,
                                 definition=definition)
        item = SimpleNamespace(entity=flange, isGroup=False, isSuppressed=False)
        timeline = SimpleNamespace(count=1, item=lambda i: item)
        return SimpleNamespace(allParameters=[], allComponents=[], timeline=timeline,
                               findAttributes=lambda *a: [])

    def test_bend_position_changes_signature(self):
        # A flange's bend position is a setting, not a parameter (seen in Fusion 2707).
        with mock.patch.object(records, 'find_wave_bends', return_value=[]):
            a = resolve_ops.design_signature(self._design(3))
            b = resolve_ops.design_signature(self._design(3))
            c = resolve_ops.design_signature(self._design(4))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_feature_settings_reduces_objects_to_presence(self):
        feat = SimpleNamespace(isSuppressed=False, bendRadiusOverride=object(),
                               definition=SimpleNamespace(isFlipped=True))
        settings = dict(resolve_ops.feature_settings(feat))
        self.assertIs(settings['bendRadiusOverride'], True)
        self.assertIs(settings['isFlipped'], True)


if __name__ == '__main__':
    unittest.main()
