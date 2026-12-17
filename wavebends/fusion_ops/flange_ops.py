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


def predict(lengths: Sequence[float], rule: Dict[str, float], height: float, angle: float,
            datum: str) -> list:
    """Predicted BendInfo per edge (by length), before the flange exists."""
    return [cf.predict_flange_bend(rule['thickness'], rule['bendRadius'], angle, length,
                                   height, rule['kFactor'], rule['reliefWidth'],
                                   rule['reliefRemnant'], datum)
            for length in lengths]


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


def edge_frame(edge: adsk.fusion.BRepEdge):
    """(middle, outward, up) of an edge, as plain (x, y, z) tuples.

    outward: in the sheet's plane, away from the sheet. up: the outward normal
    of the sheet face the edge lies on, the side an unflipped flange goes to
    (checked in Fusion 2707). Plain tuples, so they outlive the edge.
    """
    face = sorted(edge.faces, key=lambda f: f.area, reverse=True)[0]
    p0, p1 = edge.startVertex.geometry, edge.endVertex.geometry
    mid = adsk.core.Point3D.create((p0.x + p1.x) / 2, (p0.y + p1.y) / 2, (p0.z + p1.z) / 2)
    ok, up = face.evaluator.getNormalAtPoint(mid)
    if not ok:
        up = face.geometry.normal
    inside = base_point(edge)
    out = inside.vectorTo(mid)
    if out.length < ba.TOL:   # base_point found no inside: guess
        out = up.crossProduct(p0.vectorTo(p1))
    out.normalize()
    return mid.asArray(), out.asArray(), up.asArray()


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


def _edge_line(edge):
    p0, p1 = edge.startVertex.geometry, edge.endVertex.geometry
    along = p0.vectorTo(p1)
    length = along.length
    along.normalize()
    return p0, along, length


def _made_by_edge(inner, line, reach: float) -> bool:
    """Whether the bend with inner face inner runs along the edge line (p0, along, length).

    reach: how far the bend axis can lie from the edge (a few times R + T).
    """
    p0, along, length = line
    cyl = inner.geometry
    axis = cyl.axis.copy()
    axis.normalize()
    if abs(axis.dotProduct(along)) < 0.999:
        return False
    to_axis = p0.vectorTo(cyl.origin)
    off = to_axis.copy()
    proj = axis.copy()
    proj.scaleBy(to_axis.dotProduct(axis))
    off.subtract(proj)
    if off.length > reach:
        return False
    bb = inner.boundingBox
    mid = adsk.core.Point3D.create((bb.minPoint.x + bb.maxPoint.x) / 2,
                                   (bb.minPoint.y + bb.maxPoint.y) / 2,
                                   (bb.minPoint.z + bb.maxPoint.z) / 2)
    s = p0.vectorTo(mid).dotProduct(along)
    return -reach <= s <= length + reach


def flange_with_bends(edges: Sequence[adsk.fusion.BRepEdge], height: adsk.core.ValueInput,
                      angle: adsk.core.ValueInput, flip: bool, datum: str):
    """Create the flange; return (feature, [BendRef], one per edge).

    A bend counts as the flange's when it is new and runs along a picked edge:
    a corner relief can reshape a neighbouring bend, which then looks new too.
    Each BendRef keeps the sheet the flange was added to stationary (unless
    the wave bend's own flip says otherwise).
    """
    comp = edges[0].body.parentComponent
    rule = rule_values(edges[0].body)
    reach = 3 * (rule['bendRadius'] + rule['thickness']) + ba.TOL
    lines = [_edge_line(e) for e in edges]
    points = [base_point(e) for e in edges]
    before = set(bend_faces(comp))
    feature = create_flange(edges, height, angle, flip, datum)
    found = [[] for _ in edges]
    for key, face in bend_faces(comp).items():
        if key in before:
            continue
        hits = [i for i, line in enumerate(lines) if _made_by_edge(face, line, reach)]
        if hits:
            i = min(hits, key=lambda j: ba.distance(face, points[j]))
            found[i].append(face)
    refs = []
    for i, faces in enumerate(found, 1):
        if len(faces) != 1:
            raise FlangeError(f'Edge {i}: found {len(faces)} new bends along it, expected 1.')
        refs.append(BendRef(faces[0], stationary_point=points[i - 1]))
    return feature, refs
