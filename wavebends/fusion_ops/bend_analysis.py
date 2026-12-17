"""Turn a selected bend face into measured bend geometry.

Thin Fusion adapter: everything that needs adsk lives here or in wave_cut.py.
All lengths are cm (Fusion internal units).
"""

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import adsk.core
import adsk.fusion

from ..core import BendInfo

TOL = 1e-4  # cm


class BendAnalysisError(Exception):
    pass


@dataclass
class BendGeometry:
    body: adsk.fusion.BRepBody
    inner_face: adsk.fusion.BRepFace
    outer_face: Optional[adsk.fusion.BRepFace]
    stationary_face: adsk.fusion.BRepFace
    tangent_edge: adsk.fusion.BRepEdge
    origin: adsk.core.Point3D     # P0: start of the stationary tangent edge
    along: adsk.core.Vector3D     # e: unit, along the bend line
    across: adsk.core.Vector3D    # u: unit, in the stationary plane, into the bend
    normal: adsk.core.Vector3D    # stationary face outward normal
    info: BendInfo


# --------------------------------------------------------------------------- helpers

def _is_cylinder(face) -> bool:
    return isinstance(face.geometry, adsk.core.Cylinder)


def _is_plane(face) -> bool:
    return isinstance(face.geometry, adsk.core.Plane)


def _coaxial(c1: adsk.core.Cylinder, c2: adsk.core.Cylinder) -> bool:
    a1, a2 = c1.axis.copy(), c2.axis.copy()
    a1.normalize()
    a2.normalize()
    if abs(abs(a1.dotProduct(a2)) - 1.0) > 1e-6:
        return False
    d = c1.origin.vectorTo(c2.origin)
    cross = d.crossProduct(a1)
    return cross.length < TOL


def _line_edges(face) -> List[adsk.fusion.BRepEdge]:
    return [e for e in face.edges if isinstance(e.geometry, adsk.core.Line3D)]


def _arc_edges(face) -> List[adsk.fusion.BRepEdge]:
    return [e for e in face.edges
            if isinstance(e.geometry, (adsk.core.Arc3D, adsk.core.Circle3D))]


def _other_face(edge, face):
    for f in edge.faces:
        if f != face:
            return f
    return None


def _sheet_metal_rule(body):
    comp = body.parentComponent
    try:
        return comp.activeSheetMetalRule
    except Exception:
        return None


def _rule_value(rule, name: str) -> float:
    try:
        return float(getattr(rule, name).value)
    except Exception:
        return 0.0


def body_bend_pairs(body) -> List[Tuple[adsk.fusion.BRepFace, Optional[adsk.fusion.BRepFace]]]:
    """(inner, outer) bend face pairs of a sheet metal body.

    Uses BRepBody.getBendFaces (Preview API) when available; otherwise pairs
    coaxial cylindrical faces whose radii differ by the rule thickness.
    """
    if not getattr(body, 'isSheetMetal', False):
        return []
    if hasattr(body, 'getBendFaces'):
        try:
            ok, inner, outer = body.getBendFaces()
            # Observed in Fusion 2707: returns ok with no bends on converted
            # sheet metal bodies, so an empty result also falls back.
            if ok and len(inner):
                return list(zip(list(inner), list(outer)))
        except Exception:
            pass
    return _fallback_bend_pairs(body)


def _fallback_bend_pairs(body):
    rule = _sheet_metal_rule(body)
    thickness = _rule_value(rule, 'thickness') if rule else 0.0
    cylinders = [f for f in body.faces if _is_cylinder(f)]
    pairs, used = [], set()
    for i, fi in enumerate(cylinders):
        if i in used:
            continue
        for j in range(i + 1, len(cylinders)):
            if j in used:
                continue
            fj = cylinders[j]
            gi, gj = fi.geometry, fj.geometry
            if not _coaxial(gi, gj):
                continue
            dr = abs(gi.radius - gj.radius)
            if thickness > 0 and abs(dr - thickness) > max(TOL, 0.01 * thickness):
                continue
            inner, outer = (fi, fj) if gi.radius < gj.radius else (fj, fi)
            pairs.append((inner, outer))
            used.update((i, j))
            break
    return pairs


def find_pair(face) -> Optional[Tuple[adsk.fusion.BRepFace, Optional[adsk.fusion.BRepFace]]]:
    """Return the (inner, outer) bend pair containing face, or None if not a bend."""
    if face is None or not _is_cylinder(face):
        return None
    for inner, outer in body_bend_pairs(face.body):
        if face == inner or face == outer:
            return inner, outer
    return None


def is_bend_face(face) -> bool:
    try:
        return find_pair(face) is not None
    except Exception:
        return False


def bend_key(inner_face, digits: int = 4) -> tuple:
    """Geometry key identifying a bend, used to diff bends before/after a command."""
    cyl = inner_face.geometry
    axis = cyl.axis.copy()
    axis.normalize()
    if axis.x < 0 or (abs(axis.x) < 1e-9 and (axis.y < 0 or (abs(axis.y) < 1e-9 and axis.z < 0))):
        axis.scaleBy(-1)
    # Project origin onto the plane through the world origin perpendicular to axis.
    o = cyl.origin
    d = o.x * axis.x + o.y * axis.y + o.z * axis.z
    p = (o.x - d * axis.x, o.y - d * axis.y, o.z - d * axis.z)
    bb = inner_face.boundingBox
    mid = ((bb.minPoint.x + bb.maxPoint.x) / 2, (bb.minPoint.y + bb.maxPoint.y) / 2,
           (bb.minPoint.z + bb.maxPoint.z) / 2)
    r = lambda v: round(v, digits)
    return (tuple(map(r, (axis.x, axis.y, axis.z))), tuple(map(r, p)), r(cyl.radius),
            tuple(map(r, mid)))


# --------------------------------------------------------------------------- analysis

def _face_depth(face, origin, direction) -> Optional[float]:
    """Largest distance of the face's vertices from origin along direction."""
    best = None
    for v in face.vertices:
        d = origin.vectorTo(v.geometry).dotProduct(direction)
        best = d if best is None else max(best, d)
    return best


def _same_flange(face, target) -> bool:
    """face is target, or lies in the same plane as target (re-split by an edit)."""
    if face is None or target is None:
        return False
    try:
        if face == target:
            return True
        g1, g2 = face.geometry, target.geometry
        if not (isinstance(g1, adsk.core.Plane) and isinstance(g2, adsk.core.Plane)):
            return False
        if abs(abs(g1.normal.dotProduct(g2.normal)) - 1.0) > 1e-6:
            return False
        return abs(g1.origin.vectorTo(g2.origin).dotProduct(g1.normal)) < TOL
    except Exception:
        return False


def analyse(face, flip: bool = False, stationary_face=None) -> BendGeometry:
    """Measure the bend that face belongs to.

    flip chooses which of the two flanges stays stationary during the unfold.
    stationary_face, if given and adjacent to the bend, overrides flip: the
    tangent edge bordering that face becomes the stationary side. Re-solve
    uses this because "flip" is relative to the longer tangent edge, which is
    ambiguous when both are the same length.
    """
    pair = find_pair(face)
    if pair is None:
        raise BendAnalysisError('The selected face is not a sheet metal bend.')
    inner, outer = pair
    body = inner.body
    cyl: adsk.core.Cylinder = inner.geometry
    radius = cyl.radius

    thickness = abs(outer.geometry.radius - radius) if outer is not None else 0.0
    rule = _sheet_metal_rule(body)
    if thickness <= TOL and rule is not None:
        thickness = _rule_value(rule, 'thickness')
    if thickness <= TOL:
        raise BendAnalysisError('Could not determine the material thickness.')

    k = 0.44
    relief_width = relief_remnant = 0.0
    if rule is not None:
        try:
            k = float(rule.kFactor)
        except Exception:
            pass
        relief_width = _rule_value(rule, 'reliefWidth')
        relief_remnant = _rule_value(rule, 'reliefRemnant')

    # Tangent edges: straight edges of the inner bend face shared with planar faces.
    tangents = []
    for e in _line_edges(inner):
        other = _other_face(e, inner)
        if other is not None and _is_plane(other):
            tangents.append((e, other))
    if len(tangents) < 2:
        raise BendAnalysisError('The bend is not bounded by two flat flanges.')
    tangents.sort(key=lambda et: et[0].length, reverse=True)
    (edge_a, face_a), (edge_b, face_b) = tangents[0], tangents[1]
    if flip:
        (edge_a, face_a), (edge_b, face_b) = (edge_b, face_b), (edge_a, face_a)
    if stationary_face is not None:
        if _same_flange(face_b, stationary_face) and not _same_flange(face_a, stationary_face):
            (edge_a, face_a), (edge_b, face_b) = (edge_b, face_b), (edge_a, face_a)

    p0 = edge_a.startVertex.geometry
    p1 = edge_a.endVertex.geometry
    along = p0.vectorTo(p1)
    length = along.length
    along.normalize()

    # Radial direction at the tangent line, then the tangent into the bend.
    axis = cyl.axis.copy()
    axis.normalize()
    to_p = cyl.origin.vectorTo(p0)
    radial = to_p.copy()
    proj = axis.copy()
    proj.scaleBy(to_p.dotProduct(axis))
    radial.subtract(proj)
    radial.normalize()

    # Bend angle: between the radial directions at the two tangent lines. The
    # side edges are often trimmed (NURBS) curves, so arc lengths are unreliable.
    angle = min(radial.angleTo(_radial(cyl, edge_b.startVertex.geometry)), math.pi)

    across = axis.crossProduct(radial)
    across.normalize()
    # Any interior point of the bend arc lies on the +across side (also at 180 deg,
    # where the far tangent edge would be ambiguous).
    q = inner.pointOnFace
    if p0.vectorTo(q).dotProduct(across) < 0:
        across.scaleBy(-1)

    # Outward normal of the stationary face at p0.
    ok, normal = face_a.evaluator.getNormalAtPoint(p0)
    if not ok:
        normal = face_a.geometry.normal

    # Flange depths: stationary flange extends in -across from the tangent line;
    # the other flange extends away from its own tangent edge.
    neg = across.copy()
    neg.scaleBy(-1)
    depth_a = _face_depth(face_a, p0, neg)
    depth_b = _other_flange_depth(inner, edge_b, face_b, cyl)

    info = BendInfo(thickness=thickness, inner_radius=radius, angle=angle, length=length,
                    k_factor=k, relief_width=relief_width, relief_remnant=relief_remnant,
                    flange_depth_a=depth_a, flange_depth_b=depth_b)
    return BendGeometry(body=body, inner_face=inner, outer_face=outer, stationary_face=face_a,
                        tangent_edge=edge_a, origin=p0, along=along, across=across,
                        normal=normal, info=info)


def _radial(cyl, p) -> adsk.core.Vector3D:
    """Unit vector from the cylinder axis to point p, perpendicular to the axis."""
    axis = cyl.axis.copy()
    axis.normalize()
    to_p = cyl.origin.vectorTo(p)
    proj = axis.copy()
    proj.scaleBy(to_p.dotProduct(axis))
    radial = to_p.copy()
    radial.subtract(proj)
    radial.normalize()
    return radial


def _other_flange_depth(inner, edge_b, face_b, cyl) -> Optional[float]:
    p = edge_b.startVertex.geometry
    axis = cyl.axis.copy()
    axis.normalize()
    radial = _radial(cyl, p)
    tangent = axis.crossProduct(radial)
    tangent.normalize()
    # Pointing away from the bend: away from the inner face's midpoint.
    mid = inner.pointOnFace
    if p.vectorTo(mid).dotProduct(tangent) > 0:
        tangent.scaleBy(-1)
    return _face_depth(face_b, p, tangent)


def distance(entity, point: adsk.core.Point3D) -> float:
    """Shortest distance from a face (or other B-Rep entity) to a point, cm."""
    mm = adsk.core.Application.get().measureManager
    return mm.measureMinimumDistance(entity, point).value


def flip_toward(face, point: adsk.core.Point3D) -> bool:
    """The flip value whose stationary flange is nearest point.

    Wave Bend Flange keeps the sheet the flange was added to stationary; flip
    alone can't say which side that is when both tangent edges are as long.
    """
    best = None
    for flip in (False, True):
        try:
            g = analyse(face, flip=flip)
        except BendAnalysisError:
            continue
        d = distance(g.stationary_face, point)
        if best is None or d < best[0]:
            best = (d, flip)
    if best is None:
        raise BendAnalysisError('The bend is not bounded by two flat flanges.')
    return best[1]


# --------------------------------------------------------------------------- fingerprint

def _vec(v):
    return (v.x, v.y, v.z)


def fingerprint(geom: BendGeometry):
    """core.BendFingerprint of a measured bend (for finding it again later)."""
    from ..core import BendFingerprint
    cyl = geom.inner_face.geometry
    axis = cyl.axis.copy()
    axis.normalize()
    if axis.x < 0 or (abs(axis.x) < 1e-9 and (axis.y < 0 or (abs(axis.y) < 1e-9 and axis.z < 0))):
        axis.scaleBy(-1)
    o = cyl.origin
    d = o.x * axis.x + o.y * axis.y + o.z * axis.z
    p = (o.x - d * axis.x, o.y - d * axis.y, o.z - d * axis.z)
    bb = geom.inner_face.boundingBox
    mid = tuple(0.5 * (a + b) for a, b in zip(_vec(bb.minPoint), _vec(bb.maxPoint)))
    info = geom.info
    return BendFingerprint(axis=_vec(axis), axis_point=p, radius=cyl.radius, mid=mid,
                           length=info.length, angle=info.angle, thickness=info.thickness)


def frame(geom: BendGeometry):
    """(origin, along, across) as plain tuples, for core.layout_signature."""
    return (_vec(geom.origin), _vec(geom.along), _vec(geom.across))


def face_fingerprint(inner_face):
    """Fingerprint straight from a bend's inner face, without a full analysis.

    Used to score candidate bends while re-finding one; length is the longest
    straight edge (the bend line), angle and thickness are left at 0.
    """
    from ..core import BendFingerprint
    cyl = inner_face.geometry
    axis = cyl.axis.copy()
    axis.normalize()
    if axis.x < 0 or (abs(axis.x) < 1e-9 and (axis.y < 0 or (abs(axis.y) < 1e-9 and axis.z < 0))):
        axis.scaleBy(-1)
    o = cyl.origin
    d = o.x * axis.x + o.y * axis.y + o.z * axis.z
    p = (o.x - d * axis.x, o.y - d * axis.y, o.z - d * axis.z)
    bb = inner_face.boundingBox
    mid = tuple(0.5 * (a + b) for a, b in zip(_vec(bb.minPoint), _vec(bb.maxPoint)))
    length = max((e.length for e in _line_edges(inner_face)), default=0.0)
    return BendFingerprint(axis=_vec(axis), axis_point=p, radius=cyl.radius, mid=mid,
                           length=length)
