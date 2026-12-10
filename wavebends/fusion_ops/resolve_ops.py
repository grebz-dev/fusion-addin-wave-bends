"""Re-solve wave bends in place after upstream timeline edits.

See docs/RESOLVE_PLAN.md ("Design", section 2) for the step list this follows.
Everything here keeps the four features (Unfold, Sketch, Cut, Refold) and only
edits them, so downstream references to the refolded body survive.

Not yet run in Fusion: the calls marked UNVERIFIED log which form worked.
"""

import contextlib
import hashlib
import traceback
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import adsk.core
import adsk.fusion

from ..core import (ACTION_FAIL, ACTION_UNCHANGED, ACTION_UPDATE, decide, layout_cuts,
                    match_bend)
from ..lib import fusionAddInUtils as futil
from . import bend_analysis as ba
from . import records
from . import wave_cut

STATUS_UNCHANGED = 'unchanged'
STATUS_UPDATED = 'updated'
STATUS_FAILED = 'failed'


@dataclass
class ResolveResult:
    name: str
    status: str
    reason: str = ''
    changes: List[str] = field(default_factory=list)

    def line(self) -> str:
        text = f'{self.name}: {self.status}'
        if self.reason:
            text += f' ({self.reason})'
        for c in self.changes:
            text += f'\n    {c}'
        return text


def _log(msg: str):
    futil.log(f'Wave Bends: {msg}')


def _valid(ent):
    try:
        return ent if ent is not None and ent.isValid else None
    except Exception:
        return None


def _is_healthy(ent) -> bool:
    try:
        return ent.healthState == adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState
    except Exception:
        return True   # sketches in older builds may lack healthState


def is_healthy(wb: records.WaveBendFeatures) -> bool:
    return all(_is_healthy(f) for f in wb.features)


# --------------------------------------------------------------------------- finding the bend

def _bend_from_unfold(wb) -> Optional[adsk.fusion.BRepFace]:
    """The bend through the unfold's own (resolved) references, if they survived."""
    try:
        faces = list(wb.unfold.bendFaces)
    except Exception:
        return None
    for f in faces:
        f = _valid(f)
        if f is None:
            continue
        pair = ba.find_pair(f)
        if pair:
            return pair[0]
    return None


def _bend_by_match(wb, comp) -> Tuple[Optional[adsk.fusion.BRepFace], str]:
    fp = wb.record.fingerprint
    if fp is None:
        return None, 'no stored fingerprint to match against'
    candidates = []
    for body in comp.bRepBodies:
        try:
            for inner, _ in ba.body_bend_pairs(body):
                candidates.append(inner)
        except Exception:
            continue
    idx, reason = match_bend(fp, [ba.face_fingerprint(f) for f in candidates])
    return (candidates[idx] if idx is not None else None), reason


def find_bend(wb, comp) -> Tuple[Optional[adsk.fusion.BRepFace], bool, str]:
    """(inner face, found through references?, how). The marker must be before the unfold."""
    face = _bend_from_unfold(wb)
    if face is not None:
        return face, True, 'unfold references'
    face, reason = _bend_by_match(wb, comp)
    return face, False, reason


# --------------------------------------------------------------------------- unverified calls

def _set_unfold_bends(unfold, faces) -> None:
    """UNVERIFIED signature (doc page unavailable). Try the likely forms, log the winner."""
    attempts = (
        ('setUnfoldBends(False, faces)', lambda: unfold.setUnfoldBends(False, faces)),
        ('setUnfoldBends(faces)', lambda: unfold.setUnfoldBends(faces)),
    )
    errors = []
    for label, call in attempts:
        try:
            ok = call()
            if ok is False:
                errors.append(f'{label} returned False')
                continue
            _log(f'unfold re-pointed with {label}')
            return
        except Exception as ex:
            errors.append(f'{label}: {ex}')
    raise RuntimeError('Could not re-point the unfold: ' + '; '.join(errors))


def _replace_cut(old_cut, comp, profiles, depth, body):
    """Delete old_cut and add an equivalent cut extrude in its place.

    The marker must be right before old_cut; the new extrude lands at the same
    timeline position (between the sketch and the refold).
    """
    name = old_cut.name
    if not old_cut.deleteMe():
        raise RuntimeError('could not delete the old cut extrude')
    extrudes = comp.features.extrudeFeatures
    ext_input = extrudes.createInput(profiles, adsk.fusion.FeatureOperations.CutFeatureOperation)
    ext_input.setSymmetricExtent(depth, False)
    try:
        ext_input.participantBodies = [body]
    except Exception:
        pass   # a single-body part doesn't need it
    cut = extrudes.add(ext_input)
    try:
        cut.name = name
    except Exception:
        pass
    return cut


# --------------------------------------------------------------------------- re-solve

def _format_change(c) -> str:
    def mm(v):
        return f'{v * 10:.3g} mm'
    if c.field == 'leg_angle':
        import math
        return f'{c.field}: {math.degrees(c.old):.1f} -> {math.degrees(c.new):.1f} deg'
    return f'{c.field}: {mm(c.old)} -> {mm(c.new)}'


def _stationary_face_after_unfold(wb, geom, comp):
    try:
        unfold_bodies = list(wb.unfold.bodies)
    except Exception:
        unfold_bodies = []
    face = wave_cut.find_stationary_face(geom, comp, unfold_bodies)
    if face is None:
        raise RuntimeError('stationary face not found after the unfold')
    return face


def resolve_one(design: adsk.fusion.Design, wb: records.WaveBendFeatures,
                force: bool = False, restation: bool = False) -> ResolveResult:
    """Bring one wave bend up to date with the model upstream of it.

    restation: choose the stationary side from record.flip again instead of
    keeping the unfold's current stationary face (Edit, after Flip changed).
    The caller restores the timeline marker (resolve_all does).
    """
    name = wb.name
    comp = wb.unfold.parentComponent
    healthy = is_healthy(wb)

    # 1. Back to the folded state just before this wave bend. Roll back from the
    # end: rolling *forward* from an earlier wave bend's unfold leaves stale
    # B-rep (Fusion 2707 measured a 2.5 mm, 0 deg fragment of a 100 mm bend).
    design.timeline.moveToEnd()
    if not wb.unfold.timelineObject.rollTo(True):
        return ResolveResult(name, STATUS_FAILED, 'could not roll the timeline before the unfold')

    # 2. Which bend is ours now?
    inner, refs_ok, how = find_bend(wb, comp)
    if inner is None:
        return ResolveResult(name, STATUS_FAILED, f'bend not found: {how}')

    # 3. Which side stays put?
    stationary = None if restation else _valid(getattr(wb.unfold, 'stationaryFace', None))
    geom = ba.analyse(inner, flip=wb.record.flip, stationary_face=stationary)
    if stationary is None or not ba._same_flange(geom.stationary_face, stationary):
        refs_ok = False

    # 4-5. Refit and decide.
    decision = decide(wb.record, geom.info, ba.frame(geom), references_ok=refs_ok,
                      healthy=healthy)
    changes = [_format_change(c) for c in (decision.refit.changes if decision.refit else [])]
    if decision.action == ACTION_FAIL:
        return ResolveResult(name, STATUS_FAILED, decision.reason)
    if decision.action == ACTION_UNCHANGED and not force:
        return ResolveResult(name, STATUS_UNCHANGED)
    reason = decision.reason if decision.action == ACTION_UPDATE else 'forced'
    if not refs_ok:
        reason += f'; bend {how}'

    # Everything that identifies the bend must be read before the model moves on.
    new_fp = ba.fingerprint(geom)
    cuts = layout_cuts(geom.info, decision.params)
    thickness = geom.info.thickness

    # 6. Re-point the unfold (the marker is right before it).
    if not refs_ok:
        faces = [geom.inner_face] + ([geom.outer_face] if geom.outer_face else [])
        _set_unfold_bends(wb.unfold, faces)
        try:
            wb.unfold.stationaryFace = geom.stationary_face
        except Exception as ex:
            raise RuntimeError(f'Could not set the unfold stationary face: {ex}')

    # 7. Make sure the sketch sits on the stationary face. Fusion only lets us read
    # a face-based referencePlane with the marker before the sketch (the model is
    # unfolded there, not yet cut).
    if not wb.sketch.timelineObject.rollTo(True):
        raise RuntimeError('could not roll the timeline before the sketch')
    face = _stationary_face_after_unfold(wb, geom, comp)
    plane = _valid(getattr(wb.sketch, 'referencePlane', None))
    if plane is None or not ba._same_flange(face, plane):
        if not wb.sketch.redefine(face):
            raise RuntimeError('could not move the sketch onto the stationary face')
        _log(f'{name}: sketch redefined onto the stationary face')

    # Redraw the sketch with the model just after it.
    if not wb.sketch.timelineObject.rollTo(False):
        raise RuntimeError('could not roll the timeline after the sketch')
    face = _stationary_face_after_unfold(wb, geom, comp)
    wave_cut.clear_sketch(wb.sketch)
    wave_cut.draw_cuts(wb.sketch, geom, cuts)

    # 8. Replace the cut. Clearing the sketch loses the extrude's profile
    # reference, and Fusion (2707) then refuses any new profile ("curProfile"),
    # so the extrude is recreated in the same timeline slot.
    if not wb.cut.timelineObject.rollTo(True):
        raise RuntimeError('could not roll the timeline before the cut')
    profiles = wave_cut.cut_profiles(wb.sketch, len(cuts))
    wb.cut = _replace_cut(wb.cut, comp, profiles, wave_cut.cut_depth(thickness), face.body)

    # 9. Remember the new state.
    wb.record.params = decision.params
    wb.record.signature = decision.signature
    wb.record.fingerprint = new_fp
    records.update_record(wb)
    return ResolveResult(name, STATUS_UPDATED, reason, changes)


@contextlib.contextmanager
def keep_marker(design: adsk.fusion.Design):
    """Restore the timeline marker (or keep it at the end) after the block."""
    timeline = design.timeline
    marker = timeline.markerPosition
    at_end = marker >= timeline.count
    try:
        yield
    finally:
        try:
            if at_end:
                timeline.moveToEnd()
            else:
                timeline.markerPosition = marker
        except Exception:
            _log(f'could not restore the timeline marker:\n{traceback.format_exc()}')


def active_wave_bends(design: adsk.fusion.Design) -> List[records.WaveBendFeatures]:
    """Wave bends before the timeline marker (all of them when it is at the end)."""
    if design.designType != adsk.fusion.DesignTypes.ParametricDesignType:
        return []
    timeline = design.timeline
    marker = timeline.markerPosition
    at_end = marker >= timeline.count
    return [wb for wb in records.find_wave_bends(design)
            if at_end or wb.timeline_index < marker]


def resolve_all(design: adsk.fusion.Design, force: bool = False) -> List[ResolveResult]:
    """Re-solve every wave bend in timeline order, restoring the marker afterwards."""
    results = []
    with keep_marker(design):
        for wb in active_wave_bends(design):
            try:
                results.append(resolve_one(design, wb, force=force))
            except Exception as ex:
                _log(f'{wb.name} failed:\n{traceback.format_exc()}')
                results.append(ResolveResult(wb.name, STATUS_FAILED, str(ex)))
    for r in results:
        _log(r.line())
    return results


# --------------------------------------------------------------------------- edit

def measure_for_edit(design: adsk.fusion.Design, wb: records.WaveBendFeatures) -> dict:
    """The bend as it is just before this wave bend, for both stationary sides.

    Returns {flip: BendInfo or Exception}; record.flip maps to the side the
    unfold uses now. Rolls the timeline; the caller restores it (keep_marker).
    """
    design.timeline.moveToEnd()
    if not wb.unfold.timelineObject.rollTo(True):
        raise RuntimeError('could not roll the timeline before the unfold')
    inner, _, how = find_bend(wb, wb.unfold.parentComponent)
    if inner is None:
        raise RuntimeError(f'bend not found: {how}')
    stationary = _valid(getattr(wb.unfold, 'stationaryFace', None))
    current = ba.analyse(inner, flip=wb.record.flip, stationary_face=stationary)
    other = RuntimeError('the other side of this bend could not be measured')
    for flip in (not wb.record.flip, wb.record.flip):
        try:
            g = ba.analyse(inner, flip=flip)
        except Exception as ex:
            other = ex
            continue
        if not ba._same_flange(g.stationary_face, current.stationary_face):
            other = g.info
            break
    return {wb.record.flip: current.info, (not wb.record.flip): other}


def edit_one(design: adsk.fusion.Design, wb: records.WaveBendFeatures,
             params, flip: bool) -> ResolveResult:
    """Give an existing wave bend new parameters (and stationary side) in place."""
    restation = flip != wb.record.flip
    wb.record.params = params
    wb.record.flip = flip
    with keep_marker(design):
        return resolve_one(design, wb, force=True, restation=restation)


# --------------------------------------------------------------------------- change detection

# Feature settings that move geometry without being parameters, read from
# feature.definition when present (flange bend position, height datum, flip, ...).
SETTING_ATTRS = ('bendPositionType', 'heightDatumType', 'isFlipped', 'isMiteredCorners',
                 'extentType', 'orientation', 'direction', 'definitionType')
# Read from the feature itself; overrides are objects, so only their presence counts.
FEATURE_ATTRS = ('isSuppressed', 'bendRadiusOverride', 'bendReliefOverride',
                 'twoBendCornerOverride', 'threeBendCornerOverride')


def _simple(v):
    return v if isinstance(v, (bool, int, float, str, type(None))) else (v is not None)


def feature_settings(entity) -> tuple:
    """Non-parameter settings of a timeline feature, as a hashable tuple."""
    out = []
    for a in FEATURE_ATTRS:
        try:
            out.append((a, _simple(getattr(entity, a))))
        except Exception:
            pass
    try:
        definition = entity.definition
    except Exception:
        definition = None
    if definition is not None:
        for a in SETTING_ATTRS:
            try:
                out.append((a, _simple(getattr(definition, a))))
            except Exception:
                pass
        try:
            out.append(('edges', definition.edgeDefinitions.count))
        except Exception:
            pass
    return tuple(out)


def design_signature(design: adsk.fusion.Design) -> str:
    """Cheap hash of what can move a wave bend, without rolling the timeline.

    Parameters (expressions and values), sheet metal rules, non-parameter
    feature settings (e.g. a flange's bend position), the timeline length and
    the health of the wave bend features.
    """
    h = hashlib.sha1()

    def add(*parts):
        h.update(repr(parts).encode('utf-8'))

    try:
        for p in design.allParameters:
            add(p.name, p.expression, round(p.value, 9))
    except Exception:
        pass
    try:
        for comp in design.allComponents:
            rule = comp.activeSheetMetalRule
            if rule is None:
                continue
            for attr in ('thickness', 'bendRadius', 'reliefWidth', 'reliefDepth',
                         'reliefRemnant'):
                try:
                    add(comp.name, attr, getattr(rule, attr).expression)
                except Exception:
                    pass
            add(comp.name, 'k', getattr(rule, 'kFactor', None))
    except Exception:
        pass
    try:
        timeline = design.timeline
        for i in range(timeline.count):
            item = timeline.item(i)
            entity = item.entity
            if entity is not None and not item.isGroup:
                add(i, item.isSuppressed, feature_settings(entity))
    except Exception:
        pass
    try:
        add('timeline', design.timeline.count)
        for wb in records.find_wave_bends(design):
            add(wb.record.wave_id, is_healthy(wb))
    except Exception:
        pass
    return h.hexdigest()


def has_wave_bends(design: adsk.fusion.Design) -> bool:
    try:
        return bool(design.findAttributes(records.ATTR_GROUP, records.ATTR_RECORD)) or \
            bool(design.findAttributes(records.ATTR_GROUP, records.ATTR_PARAMS))
    except Exception:
        return False
