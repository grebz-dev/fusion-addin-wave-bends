"""Build an edge flange and find the bends it made (for Wave Bend Flange).

FlangeFeatures.createEdgeFlangeInput is a Preview API in Fusion 2707.
All lengths are cm (Fusion internal units); angles in radians.
"""

from typing import Dict, List, Sequence, Tuple

import adsk.core
import adsk.fusion

from ..core import flange as cf
from . import bend_analysis as ba
from .wave_cut import BendRef


class FlangeError(Exception):
    pass


def _datum_types():
    t = adsk.fusion.FlangeHeightDatumTypes
    return {cf.DATUM_OUTER: t.OuterFacesFlangeHeightDatumType,
            cf.DATUM_INNER: t.InnerFacesFlangeHeightDatumType,
            cf.DATUM_TANGENT: t.TangentToBendFlangeHeightDatumType}


def is_flange_edge(edge) -> bool:
    """A straight edge of a sheet metal body (Fusion checks the rest on OK)."""
    try:
        return (edge is not None and isinstance(edge.geometry, adsk.core.Line3D)
                and getattr(edge.body, 'isSheetMetal', False))
    except Exception:
        return False


def rule_values(body) -> Dict[str, float]:
    """Thickness, bend radius, K and relief sizes from the body's sheet metal rule."""
    rule = ba._sheet_metal_rule(body)
    if rule is None:
        raise FlangeError('This body has no sheet metal rule.')
    values = {name: ba._rule_value(rule, name)
              for name in ('thickness', 'bendRadius', 'reliefWidth', 'reliefRemnant')}
    if values['thickness'] <= ba.TOL:
        raise FlangeError('Could not read the thickness from the sheet metal rule.')
    try:
        values['kFactor'] = float(rule.kFactor)
    except Exception:
        values['kFactor'] = 0.44
    return values


def predict(edges: Sequence[adsk.fusion.BRepEdge], height: float, angle: float,
            datum: str) -> Tuple[list, List[str]]:
    """Predicted BendInfo per edge, and problems, before the flange exists."""
    if not edges:
        return [], []
    try:
        rule = rule_values(edges[0].body)
    except FlangeError as ex:
        return [], [str(ex)]
    infos = [cf.predict_flange_bend(rule['thickness'], rule['bendRadius'], angle, e.length,
                                    height, rule['kFactor'], rule['reliefWidth'],
                                    rule['reliefRemnant'], datum)
             for e in edges]
    return infos, []


def base_point(edge: adsk.fusion.BRepEdge) -> adsk.core.Point3D:
    """A point on the sheet the flange is added to, just inside the edge.

    Of the edge's two faces, the larger is the sheet's face (the other is the
    thin side face). The point is a little way into it, at the edge's middle.
    """
    faces = sorted(edge.faces, key=lambda f: f.area, reverse=True)
    face = faces[0]
    p0, p1 = edge.startVertex.geometry, edge.endVertex.geometry
    mid = adsk.core.Point3D.create((p0.x + p1.x) / 2, (p0.y + p1.y) / 2, (p0.z + p1.z) / 2)
    ok, normal = face.evaluator.getNormalAtPoint(mid)
    if not ok:
        return mid
    along = p0.vectorTo(p1)
    inward = normal.crossProduct(along)
    inward.normalize()
    step = min(0.1, edge.length / 4)
    for sign in (1, -1):
        q = mid.copy()
        v = inward.copy()
        v.scaleBy(sign * step)
        q.translateBy(v)
        ok, param = face.evaluator.getParameterAtPoint(q)
        if ok and face.evaluator.isParameterOnFace(param):
            return q
    return mid


def bend_faces(component) -> Dict[tuple, adsk.fusion.BRepFace]:
    """{bend key: inner face} over the component's sheet metal bodies."""
    result = {}
    for body in component.bRepBodies:
        try:
            for inner, _ in ba.body_bend_pairs(body):
                result[ba.bend_key(inner)] = inner
        except Exception:
            continue
    return result


def create_flange(edges: Sequence[adsk.fusion.BRepEdge], height: adsk.core.ValueInput,
                  angle: adsk.core.ValueInput, flip: bool, datum: str):
    """Add one full-length edge flange on the edges (all from one body)."""
    comp = edges[0].body.parentComponent
    flanges = comp.features.flangeFeatures
    flange_input = flanges.createEdgeFlangeInput(list(edges), height)
    if flange_input is None:
        raise FlangeError('Fusion could not set up a flange on these edges.')
    flange_input.angle = angle
    flange_input.isFlipped = flip
    flange_input.heightDatumType = _datum_types()[datum]
    feature = flanges.add(flange_input)
    if feature is None:
        raise FlangeError('Fusion could not create the flange.')
    return feature


def flange_with_bends(edges: Sequence[adsk.fusion.BRepEdge], height: adsk.core.ValueInput,
                      angle: adsk.core.ValueInput, flip: bool, datum: str):
    """Create the flange; return (feature, [BendRef] for each new bend).

    Each BendRef keeps the sheet the flange was added to stationary (unless
    the wave bend's own flip says otherwise).
    """
    comp = edges[0].body.parentComponent
    points = [base_point(e) for e in edges]
    before = set(bend_faces(comp))
    feature = create_flange(edges, height, angle, flip, datum)
    refs = []
    for key, face in bend_faces(comp).items():
        if key in before:
            continue
        point = min(points, key=lambda p: ba.distance(face, p))
        refs.append(BendRef(face, stationary_point=point))
    return feature, refs
