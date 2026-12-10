"""Find the wave bend a selected entity belongs to, and highlight a wave bend.

A wave bend can be picked as any of its four timeline features (in the
timeline or browser), its timeline group, or a face of its bend in the
canvas. Faces are matched by geometry against where each wave bend's bend is
now: the Unfold's bend faces, read at the end of the timeline, follow
upstream edits (the record's fingerprint is only as fresh as the last
re-solve). After the refold the bend face is cut up by the slots, so it no
longer pairs up as a bend; matching is by axis, radius and position.
"""

from typing import List, Optional, Sequence

import adsk.core
import adsk.fusion

from ..core import BendFingerprint
from ..core import picking as cp
from . import records


def _vec(v) -> tuple:
    return (v.x, v.y, v.z)


def _canonical_axis(axis) -> tuple:
    a = axis.copy()
    a.normalize()
    if a.x < 0 or (abs(a.x) < 1e-9 and (a.y < 0 or (abs(a.y) < 1e-9 and a.z < 0))):
        a.scaleBy(-1)
    return _vec(a)


def _token(entity) -> Optional[str]:
    try:
        return entity.entityToken
    except Exception:
        return None


def _group_index(wb) -> Optional[int]:
    try:
        group = wb.group
        return group.index if group else None
    except Exception:
        return None


def _axis_point(origin, axis) -> tuple:
    o = _vec(origin)
    d = sum(x * y for x, y in zip(o, axis))
    return tuple(x - d * a for x, a in zip(o, axis))


def live_fingerprint(wb) -> Optional[BendFingerprint]:
    """Where wb's bend is now, from the Unfold's bend faces; the stored
    fingerprint when those can't be read."""
    stored = wb.record.fingerprint
    try:
        faces = [f for f in wb.unfold.bendFaces if f is not None and f.isValid]
        cyls = [(f, adsk.core.Cylinder.cast(f.geometry)) for f in faces]
        cyls = [(f, c) for f, c in cyls if c is not None]
        if not cyls:
            return stored
        axis = _canonical_axis(cyls[0][1].axis)
        axis_point = _axis_point(cyls[0][1].origin, axis)
        radii = [c.radius for _, c in cyls]
        r_in, r_out = min(radii), max(radii)
        thickness = r_out - r_in if r_out - r_in > 1e-6 else (stored.thickness if stored else 0.0)
        along = [sum(a * b for a, b in zip(_vec(v.geometry), axis))
                 for f, _ in cyls for v in f.vertices]
        inner = [f for f, c in cyls if abs(c.radius - r_in) < 1e-6]
        lo = [min(_vec(f.boundingBox.minPoint)[k] for f in inner) for k in range(3)]
        hi = [max(_vec(f.boundingBox.maxPoint)[k] for f in inner) for k in range(3)]
        centre = tuple(0.5 * (a + b) for a, b in zip(lo, hi))
        if along:
            # Centre along the axis from the vertices (the box is skewed for slanted bends).
            shift = 0.5 * (min(along) + max(along)) - sum(a * b for a, b in zip(centre, axis))
            centre = tuple(c + shift * a for c, a in zip(centre, axis))
            length = max(along) - min(along)
        else:
            length = stored.length if stored else 0.0
        return BendFingerprint(axis=axis, axis_point=axis_point, radius=r_in, mid=centre,
                               length=length, angle=stored.angle if stored else 0.0,
                               thickness=thickness)
    except Exception:
        return stored


class WaveIndex:
    """Lookups from a selected entity to a wave bend, built once per dialog."""

    def __init__(self, waves: Sequence[records.WaveBendFeatures]):
        self.waves = list(waves)
        self._tokens = {}
        for i, wb in enumerate(self.waves):
            for feature in wb.features:
                token = _token(feature)
                if token:
                    self._tokens[token] = i
        self._groups = {}
        for i, wb in enumerate(self.waves):
            g = _group_index(wb)
            if g is not None:
                self._groups[g] = i
        self._fps = [live_fingerprint(wb) for wb in self.waves]

    def fingerprint(self, wb) -> Optional[BendFingerprint]:
        try:
            return self._fps[self.waves.index(wb)]
        except ValueError:
            return live_fingerprint(wb)

    def find(self, entity, point=None) -> Optional[records.WaveBendFeatures]:
        i = self.index(entity, point)
        return self.waves[i] if i is not None else None

    def index(self, entity, point=None) -> Optional[int]:
        if entity is None:
            return None
        group = adsk.fusion.TimelineGroup.cast(entity)
        if group:
            try:
                return self._groups.get(group.index)
            except Exception:
                return None
        tl = adsk.fusion.TimelineObject.cast(entity)
        if tl:
            try:
                entity = tl.entity
            except Exception:
                return None
        face = adsk.fusion.BRepFace.cast(entity)
        if face:
            return self._face_index(face, point)
        token = _token(entity)
        return self._tokens.get(token) if token else None

    def _face_index(self, face, point) -> Optional[int]:
        native = face.nativeObject or face
        cyl = adsk.core.Cylinder.cast(native.geometry)
        if cyl is None:
            return None
        if point is None or face.nativeObject:
            # Picks in an occurrence are in assembly space; use the face itself.
            point = native.pointOnFace
        axis = _canonical_axis(cyl.axis)
        axis_point = _axis_point(cyl.origin, axis)
        return cp.pick_by_face(self._fps, axis, axis_point, cyl.radius, _vec(point))


# --------------------------------------------------------------------------- highlight

HIGHLIGHT_ID = 'grebz_wavebends_edit_highlight'


class Highlight:
    """Custom graphics lines along the chosen wave bend's bend."""

    def __init__(self):
        self._group = None

    def show(self, wb: Optional[records.WaveBendFeatures],
             fp: Optional[BendFingerprint] = None) -> bool:
        self.clear()
        fp = fp or (live_fingerprint(wb) if wb else None)
        if fp is None:
            return False
        lines = cp.highlight_lines(fp)
        if not lines:
            return False
        comp = wb.unfold.parentComponent
        self._group = comp.customGraphicsGroups.add()
        self._group.id = HIGHLIGHT_ID
        coords = []
        for a, b in lines:
            coords.extend(a)
            coords.extend(b)
        cg_coords = adsk.fusion.CustomGraphicsCoordinates.create(coords)
        cg_lines = self._group.addLines(cg_coords, [], False)
        cg_lines.weight = 5
        cg_lines.isSelectable = False
        cg_lines.depthPriority = 1
        cg_lines.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
            adsk.core.Color.create(255, 120, 0, 255))
        adsk.core.Application.get().activeViewport.refresh()
        return True

    def clear(self):
        if self._group is not None:
            try:
                if self._group.isValid:
                    self._group.deleteMe()
            except Exception:
                pass
            self._group = None
            try:
                adsk.core.Application.get().activeViewport.refresh()
            except Exception:
                pass


def clear_stale_highlights(design: adsk.fusion.Design) -> None:
    """Remove highlights left behind (e.g. by a reload while the dialog was open)."""
    try:
        comps = design.allComponents
    except Exception:
        return
    for comp in comps:
        try:
            groups = comp.customGraphicsGroups
            for i in range(groups.count - 1, -1, -1):
                g = groups.item(i)
                if g.id == HIGHLIGHT_ID:
                    g.deleteMe()
        except Exception:
            continue


def group_names(design: adsk.fusion.Design) -> List[str]:
    names = []
    try:
        groups = design.timeline.timelineGroups
        for i in range(groups.count):
            g = groups.item(i)
            try:
                g.index  # skip stale groups (see records.timeline_group)
            except Exception:
                continue
            names.append(g.name)
    except Exception:
        pass
    return names
