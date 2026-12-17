"""Cut wave bend slots: unfold -> sketch -> extrude cut -> refold.

All lengths are cm (Fusion internal units).
"""

from typing import List, Optional, Sequence

import adsk.core
import adsk.fusion

from ..core import WaveBendParams, WaveRecord, layout_cuts, layout_signature, validate
from . import bend_analysis as ba
from . import records
from . import picking
from ..core import picking as cp

ATTR_GROUP = records.ATTR_GROUP
ATTR_PARAMS = records.ATTR_PARAMS
CUT_DEPTH_FACTOR = 1.05   # symmetric cut extent, as a multiple of T


class WaveCutError(Exception):
    pass


class RefoldMovedError(WaveCutError):
    """The refold left the body somewhere else. Fusion 2707's Refold does not
    always keep the unfold's stationary side still: on a second bend sharing a
    corner with an earlier one it can swing the rest of the part instead."""


def _anchor(geom: ba.BendGeometry) -> adsk.core.Point3D:
    """The body vertex farthest from the bend axis: where it is after the
    refold shows whether the body stayed put (the cuts never reach it)."""
    cyl = geom.inner_face.geometry
    axis = cyl.axis.copy()
    axis.normalize()

    def off_axis(p):
        v = cyl.origin.vectorTo(p)
        along = axis.copy()
        along.scaleBy(v.dotProduct(axis))
        v.subtract(along)
        return v.length
    best = max((v.geometry for v in geom.body.vertices), key=off_axis)
    return best.copy()


def _still_there(comp, point: adsk.core.Point3D) -> bool:
    for body in comp.bRepBodies:
        for v in body.vertices:
            if v.geometry.distanceTo(point) < ba.TOL:
                return True
    return False


def _delete(features) -> None:
    for f in reversed(features):
        try:
            if f.isValid:
                f.deleteMe()
        except Exception:
            pass


def _point(geom: ba.BendGeometry, s: float, t: float) -> adsk.core.Point3D:
    o, e, u = geom.origin, geom.along, geom.across
    return adsk.core.Point3D.create(o.x + s * e.x + t * u.x,
                                    o.y + s * e.y + t * u.y,
                                    o.z + s * e.z + t * u.z)


def _find_flat_face(body, point: adsk.core.Point3D, normal: adsk.core.Vector3D):
    """Planar face of body through point, parallel to normal, containing point."""
    for face in body.faces:
        geo = face.geometry
        if not isinstance(geo, adsk.core.Plane):
            continue
        n = geo.normal
        if abs(abs(n.dotProduct(normal)) - 1.0) > 1e-6:
            continue
        if abs(geo.origin.vectorTo(point).dotProduct(n)) > ba.TOL:
            continue
        ok, param = face.evaluator.getParameterAtPoint(point)
        if ok and face.evaluator.isParameterOnFace(param):
            return face
    return None


def clear_sketch(sketch: adsk.fusion.Sketch) -> None:
    """Delete every curve and point the add-in drew (re-solve redraws from scratch)."""
    curves = [c for c in sketch.sketchCurves]
    for c in curves:
        try:
            if c.isValid:
                c.deleteMe()
        except Exception:
            pass
    origin = sketch.originPoint
    pts = [p for p in sketch.sketchPoints]
    for p in pts:
        try:
            if p.isValid and p != origin:
                p.deleteMe()
        except Exception:
            pass


def draw_cuts(sketch: adsk.fusion.Sketch, geom: ba.BendGeometry, cuts) -> None:
    """Draw each cut's outline primitives (from core.layout_cuts) in the sketch."""
    curves = sketch.sketchCurves
    to_sk = sketch.modelToSketchSpace

    def sp(pt):
        return to_sk(_point(geom, pt[0], pt[1]))

    sketch.isComputeDeferred = True
    try:
        for prims in cuts:
            for prim in prims:
                kind = prim[0]
                if kind == 'line':
                    curves.sketchLines.addByTwoPoints(sp(prim[1]), sp(prim[2]))
                elif kind == 'arc':
                    curves.sketchArcs.addByThreePoints(sp(prim[1]), sp(prim[2]), sp(prim[3]))
                elif kind == 'circle':
                    curves.sketchCircles.addByCenterRadius(sp(prim[1]), prim[2])
    finally:
        sketch.isComputeDeferred = False


def probe_point(geom: ba.BendGeometry) -> adsk.core.Point3D:
    """A point on the stationary flange, just outside the bend zone."""
    info = geom.info
    back = min(info.thickness, 0.5 * (info.flange_depth_a or info.thickness))
    return _point(geom, 0.5 * info.length, -back)


def find_stationary_face(geom: ba.BendGeometry, comp, extra_bodies=()):
    """The stationary face, or the planar face now at its place (after an unfold)."""
    face = geom.stationary_face
    try:
        if face is not None and face.isValid:
            return face
    except Exception:
        pass
    probe = probe_point(geom)
    bodies = list(extra_bodies)
    try:
        if geom.body.isValid:
            bodies.append(geom.body)
    except Exception:
        pass
    bodies.extend(comp.bRepBodies)
    for b in bodies:
        face = _find_flat_face(b, probe, geom.normal)
        if face:
            return face
    return None


def cut_profiles(sketch: adsk.fusion.Sketch, n_cuts: int) -> adsk.core.ObjectCollection:
    profiles = adsk.core.ObjectCollection.create()
    for prof in sketch.profiles:
        profiles.add(prof)
    # Relief circles overlapping a slit add extra profiles, so expect at least one per cut.
    if profiles.count < n_cuts:
        raise WaveCutError(f'Expected {n_cuts} cut profiles, got {profiles.count}.')
    return profiles


def cut_depth(thickness: float) -> adsk.core.ValueInput:
    return adsk.core.ValueInput.createByReal(CUT_DEPTH_FACTOR * thickness)


def apply_wave_bend(geom: ba.BendGeometry, params: WaveBendParams,
                    group_name: Optional[str] = 'Wave Bend',
                    flip: bool = False) -> List[adsk.fusion.Feature]:
    """Cut a wave bend into one bend. Returns the features created."""
    issues = validate(geom.info, params)
    if issues:
        raise WaveCutError('; '.join(i.message for i in issues))
    cuts = layout_cuts(geom.info, params)
    if not cuts:
        raise WaveCutError('No cuts fit on this bend.')
    # Measure what identifies this bend before the unfold changes its faces.
    record = WaveRecord(records.new_wave_id(), params, flip=flip,
                        fingerprint=ba.fingerprint(geom),
                        signature=layout_signature(geom.info, params, ba.frame(geom)))

    body = geom.body
    anchor = _anchor(geom)
    comp: adsk.fusion.Component = body.parentComponent
    design = adsk.fusion.Design.cast(comp.parentDesign)
    timeline = design.timeline if design.designType == adsk.fusion.DesignTypes.ParametricDesignType else None
    start_index = timeline.markerPosition if timeline else None
    feats = comp.features
    created = []

    # 1. Unfold just this bend about the stationary flange.
    uf_input = feats.unfoldFeatures.createInput(geom.stationary_face)
    uf_input.isUnfoldAllBends = False
    bend_faces = [geom.inner_face] + ([geom.outer_face] if geom.outer_face else [])
    uf_input.bendFaces = bend_faces
    unfold = feats.unfoldFeatures.add(uf_input)
    created.append(unfold)

    # 2. Sketch on the (unmoved) stationary face.
    info = geom.info
    try:
        unfold_bodies = list(unfold.bodies)
    except Exception:
        unfold_bodies = []
    face = find_stationary_face(geom, comp, unfold_bodies)
    if face is None:
        raise WaveCutError('Could not find the stationary face after unfolding.')
    cut_body = face.body

    sketch = comp.sketches.addWithoutEdges(face)
    sketch.name = 'Wave Bend Cuts'
    draw_cuts(sketch, geom, cuts)
    created.append(sketch)

    profiles = cut_profiles(sketch, len(cuts))

    # 3. Cut through the thickness, only in this body.
    ext_input = feats.extrudeFeatures.createInput(
        profiles, adsk.fusion.FeatureOperations.CutFeatureOperation)
    ext_input.setSymmetricExtent(cut_depth(info.thickness), False)
    ext_input.participantBodies = [cut_body]
    cut = feats.extrudeFeatures.add(ext_input)
    created.append(cut)
    # The sketch only drives the cut; keep it out of the way like Fusion does.
    sketch.isVisible = False

    # 4. Refold.
    rf_input = feats.refoldFeatures.createInput(unfold)
    refold = feats.refoldFeatures.add(rf_input)
    created.append(refold)
    if not _still_there(comp, anchor):
        _delete(created)
        raise RefoldMovedError('The refold moved the part.')

    # 5. Record what this wave bend is (for re-solve) and group the timeline entries.
    records.write_record(unfold, sketch, cut, refold, record)
    if timeline is not None and group_name:
        end_index = timeline.markerPosition - 1
        if end_index > start_index:
            group = timeline.timelineGroups.add(start_index, end_index)
            group.name = group_name
    return created


# --------------------------------------------------------------------------- multi-bend

class BendRef:
    """A bend remembered across feature creation (tokens + geometry key)."""

    def __init__(self, face: adsk.fusion.BRepFace,
                 stationary_point: Optional[adsk.core.Point3D] = None):
        # stationary_point: a point on the flange to keep stationary when flip
        # is off (Wave Bend Flange: the sheet the flange was added to). None:
        # flip picks the side, relative to the longer tangent edge.
        self.stationary_point = stationary_point
        pair = ba.find_pair(face)
        if pair is None:
            raise ba.BendAnalysisError('Not a bend face.')
        inner = pair[0]
        self.token = inner.entityToken
        self.key = ba.bend_key(inner)
        self.body_name = inner.body.name
        self.component = inner.body.parentComponent

    def resolve(self, design: adsk.fusion.Design) -> Optional[adsk.fusion.BRepFace]:
        try:
            for ent in design.findEntityByToken(self.token):
                face = adsk.fusion.BRepFace.cast(ent)
                if face and face.isValid and ba.find_pair(face):
                    return face
        except Exception:
            pass
        # Fall back to geometry: find the bend with the same key.
        for body in self.component.bRepBodies:
            for inner, _ in ba.body_bend_pairs(body):
                if ba.bend_key(inner) == self.key:
                    return inner
        return None


def apply_to_bends(design: adsk.fusion.Design, refs: Sequence[BendRef], params: WaveBendParams,
                   flip: bool = False, group: bool = True, pattern_label: str = '') -> List[str]:
    """Apply the wave bend to each bend. Returns error messages (empty = all succeeded).

    Each wave bend's timeline group is named 'Wave Bend N (pattern)', N unique
    in the design.
    """
    errors = []
    numbers = (cp.next_group_numbers(picking.group_names(design), len(refs))
               if group else [None] * len(refs))
    for i, ref in enumerate(refs, 1):
        face = ref.resolve(design)
        if face is None:
            errors.append(f'Bend {i}: could not be found after previous cuts.')
            continue
        try:
            side = flip
            if ref.stationary_point is not None:
                side = ba.flip_toward(face, ref.stationary_point) != flip
            name = (cp.group_name(numbers[i - 1], pattern_label or params.pattern)
                    if group else None)
            try:
                apply_wave_bend(ba.analyse(face, flip=side), params, group_name=name,
                                flip=side)
            except RefoldMovedError:
                # Fusion's refold kept the other side still: keep that side
                # still from the start instead (the cut is the same).
                face = ref.resolve(design)
                if face is None:
                    raise WaveCutError('could not be found again after a failed refold.')
                side = not side
                apply_wave_bend(ba.analyse(face, flip=side), params, group_name=name,
                                flip=side)
        except Exception as ex:  # report and continue with the other bends
            errors.append(f'Bend {i}: {ex}')
    return errors
