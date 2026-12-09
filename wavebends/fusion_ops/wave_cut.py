"""Cut wave bend slots: unfold -> sketch -> extrude cut -> refold.

All lengths are cm (Fusion internal units).
"""

import json
import math
from dataclasses import asdict
from typing import List, Optional, Sequence

import adsk.core
import adsk.fusion

from ..core import WaveBendParams, layout_slots, slot_outline, validate
from . import bend_analysis as ba

ATTR_GROUP = 'grebz_wavebends'
ATTR_PARAMS = 'params'


class WaveCutError(Exception):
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


def _sketch_slots(sketch: adsk.fusion.Sketch, geom: ba.BendGeometry, slots) -> None:
    lines = sketch.sketchCurves.sketchLines
    arcs = sketch.sketchCurves.sketchArcs
    to_sk = sketch.modelToSketchSpace

    def sp(s, t):
        return to_sk(_point(geom, s, t))

    sketch.isComputeDeferred = True
    try:
        for slot in slots:
            for prim in slot_outline(slot):
                if prim[0] == 'line':
                    _, a, b = prim
                    lines.addByTwoPoints(sp(*a), sp(*b))
                else:
                    _, c, a, b = prim
                    # Mid point of the quarter arc, so orientation does not matter.
                    vx, vy = (a[0] - c[0]) + (b[0] - c[0]), (a[1] - c[1]) + (b[1] - c[1])
                    norm = math.hypot(vx, vy)
                    r = math.hypot(a[0] - c[0], a[1] - c[1])
                    m = (c[0] + r * vx / norm, c[1] + r * vy / norm)
                    arcs.addByThreePoints(sp(*a), sp(*m), sp(*b))
    finally:
        sketch.isComputeDeferred = False


def apply_wave_bend(geom: ba.BendGeometry, params: WaveBendParams,
                    group_name: Optional[str] = 'Wave Bend') -> List[adsk.fusion.Feature]:
    """Cut a wave bend into one bend. Returns the features created."""
    issues = validate(geom.info, params)
    if issues:
        raise WaveCutError('; '.join(i.message for i in issues))
    layout = layout_slots(geom.info, params)
    if not layout.slots:
        raise WaveCutError('No slots fit on this bend.')

    body = geom.body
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
    probe_back = min(info.thickness, 0.5 * (info.flange_depth_a or info.thickness))
    probe = _point(geom, 0.5 * info.length, -probe_back)
    face = geom.stationary_face if geom.stationary_face.isValid else None
    if face is None:
        bodies = []
        try:
            bodies.extend(unfold.bodies)
        except Exception:
            pass
        if body.isValid:
            bodies.append(body)
        bodies.extend(comp.bRepBodies)
        for b in bodies:
            face = _find_flat_face(b, probe, geom.normal)
            if face:
                break
    if face is None:
        raise WaveCutError('Could not find the stationary face after unfolding.')
    cut_body = face.body

    sketch = comp.sketches.addWithoutEdges(face)
    sketch.name = 'Wave Bend Slots'
    _sketch_slots(sketch, geom, layout.slots)
    created.append(sketch)

    profiles = adsk.core.ObjectCollection.create()
    for prof in sketch.profiles:
        profiles.add(prof)
    if profiles.count < len(layout.slots):
        raise WaveCutError(f'Expected {len(layout.slots)} slot profiles, got {profiles.count}.')

    # 3. Cut through the thickness, only in this body.
    ext_input = feats.extrudeFeatures.createInput(
        profiles, adsk.fusion.FeatureOperations.CutFeatureOperation)
    ext_input.setSymmetricExtent(adsk.core.ValueInput.createByReal(1.05 * info.thickness), False)
    ext_input.participantBodies = [cut_body]
    cut = feats.extrudeFeatures.add(ext_input)
    created.append(cut)
    # The sketch only drives the cut; keep it out of the way like Fusion does.
    sketch.isVisible = False

    # 4. Refold.
    rf_input = feats.refoldFeatures.createInput(unfold)
    refold = feats.refoldFeatures.add(rf_input)
    created.append(refold)

    # 5. Record parameters and group the timeline entries.
    sketch.attributes.add(ATTR_GROUP, ATTR_PARAMS, json.dumps(asdict(params)))
    if timeline is not None and group_name:
        end_index = timeline.markerPosition - 1
        if end_index > start_index:
            group = timeline.timelineGroups.add(start_index, end_index)
            group.name = group_name
    return created


# --------------------------------------------------------------------------- multi-bend

class BendRef:
    """A bend remembered across feature creation (tokens + geometry key)."""

    def __init__(self, face: adsk.fusion.BRepFace):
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
                   flip: bool = False, group: bool = True) -> List[str]:
    """Apply the wave bend to each bend. Returns error messages (empty = all succeeded)."""
    errors = []
    for i, ref in enumerate(refs, 1):
        face = ref.resolve(design)
        if face is None:
            errors.append(f'Bend {i}: could not be found after previous cuts.')
            continue
        try:
            geom = ba.analyse(face, flip=flip)
            name = (f'Wave Bend {i}' if len(refs) > 1 else 'Wave Bend') if group else None
            apply_wave_bend(geom, params, group_name=name)
        except Exception as ex:  # report and continue with the other bends
            errors.append(f'Bend {i}: {ex}')
    return errors
