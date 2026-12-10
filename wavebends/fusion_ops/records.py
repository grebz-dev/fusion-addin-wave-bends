"""Find wave bends in a design and read/write their records (attributes).

A wave bend is four timeline features: Unfold, Sketch, Extrude (cut), Refold.

* The Unfold carries the WaveRecord JSON (ATTR_RECORD).
* Sketch, Extrude and Refold carry {"wave_id", "role"} (ATTR_MEMBER).
* Wave bends made before records existed (PR #1) only have ATTR_PARAMS on the
  sketch. They are adopted by timeline position (sketch-1, +1, +2) and get a
  record the first time they are re-solved.
"""

import json
import uuid
from dataclasses import asdict, dataclass
from typing import List, Optional

import adsk.core
import adsk.fusion

from ..core import WaveRecord, params_from_dict

ATTR_GROUP = 'grebz_wavebends'
ATTR_PARAMS = 'params'      # legacy, still written for older add-in versions
ATTR_RECORD = 'record'
ATTR_MEMBER = 'member'

ROLE_SKETCH = 'sketch'
ROLE_CUT = 'cut'
ROLE_REFOLD = 'refold'


@dataclass
class WaveBendFeatures:
    unfold: adsk.fusion.UnfoldFeature
    sketch: adsk.fusion.Sketch
    cut: adsk.fusion.ExtrudeFeature
    refold: adsk.fusion.RefoldFeature
    record: WaveRecord
    legacy: bool = False

    @property
    def timeline_index(self) -> int:
        try:
            return self.unfold.timelineObject.index
        except Exception:
            return -1

    @property
    def features(self):
        return [self.unfold, self.sketch, self.cut, self.refold]

    @property
    def group(self):
        """The timeline group holding the unfold, or None."""
        try:
            timeline = self.unfold.parentComponent.parentDesign.timeline
        except Exception:
            return None
        return timeline_group(timeline, self.timeline_index)

    @property
    def name(self) -> str:
        group = self.group
        return group.name if group else f'Wave Bend @{self.timeline_index}'


def timeline_group(timeline, index: int):
    """The valid timeline group containing the item at index, or None.

    Not TimelineObject.parentGroup: after the cut is rebuilt (re-solve, edit),
    Fusion 2707 returns a stale group from it, with another name and no index.
    """
    if index < 0:
        return None
    try:
        groups = timeline.timelineGroups
        count = groups.count
    except Exception:
        return None
    for i in range(count):
        try:
            g = groups.item(i)
            g.index  # stale groups raise here
            if any(g.item(j).index == index for j in range(g.count)):
                return g
        except Exception:
            continue
    return None


def new_wave_id() -> str:
    return uuid.uuid4().hex


def write_record(unfold, sketch, cut, refold, record: WaveRecord) -> None:
    """Store the record on the unfold and tag the other three features."""
    unfold.attributes.add(ATTR_GROUP, ATTR_RECORD, record.to_json())
    for ent, role in ((sketch, ROLE_SKETCH), (cut, ROLE_CUT), (refold, ROLE_REFOLD)):
        if ent is not None:
            ent.attributes.add(ATTR_GROUP, ATTR_MEMBER,
                               json.dumps({'wave_id': record.wave_id, 'role': role}))
    if sketch is not None:
        sketch.attributes.add(ATTR_GROUP, ATTR_PARAMS, json.dumps(asdict(record.params)))


def update_record(wb: WaveBendFeatures) -> None:
    write_record(wb.unfold, wb.sketch, wb.cut, wb.refold, wb.record)


def _attr_parents(design, name):
    try:
        return [(a, a.parent) for a in design.findAttributes(ATTR_GROUP, name)]
    except Exception:
        return []


def _timeline_entity(design, index):
    try:
        tl = design.timeline
        if 0 <= index < tl.count:
            return tl.item(index).entity
    except Exception:
        pass
    return None


def find_wave_bends(design: adsk.fusion.Design) -> List[WaveBendFeatures]:
    """Every wave bend in the design, in timeline order."""
    members = {}
    for attr, parent in _attr_parents(design, ATTR_MEMBER):
        try:
            m = json.loads(attr.value)
            members.setdefault(m['wave_id'], {})[m['role']] = parent
        except Exception:
            continue

    found, claimed_sketches = [], set()
    for attr, parent in _attr_parents(design, ATTR_RECORD):
        unfold = adsk.fusion.UnfoldFeature.cast(parent)
        if unfold is None:
            continue
        try:
            record = WaveRecord.from_json(attr.value)
        except Exception:
            continue
        roles = members.get(record.wave_id, {})
        sketch = adsk.fusion.Sketch.cast(roles.get(ROLE_SKETCH))
        cut = adsk.fusion.ExtrudeFeature.cast(roles.get(ROLE_CUT))
        refold = adsk.fusion.RefoldFeature.cast(roles.get(ROLE_REFOLD)) or unfold.refoldFeature
        if sketch is None or cut is None or refold is None:
            continue
        claimed_sketches.add(sketch.entityToken)
        found.append(WaveBendFeatures(unfold, sketch, cut, refold, record))

    for attr, parent in _attr_parents(design, ATTR_PARAMS):
        sketch = adsk.fusion.Sketch.cast(parent)
        if sketch is None or sketch.entityToken in claimed_sketches:
            continue
        if any(a.name == ATTR_MEMBER for a in sketch.attributes.itemsByGroup(ATTR_GROUP)):
            continue
        wb = _adopt_legacy(design, sketch, attr.value)
        if wb:
            found.append(wb)

    found.sort(key=lambda w: w.timeline_index)
    return found


def _adopt_legacy(design, sketch, params_json) -> Optional[WaveBendFeatures]:
    try:
        i = sketch.timelineObject.index
    except Exception:
        return None
    unfold = adsk.fusion.UnfoldFeature.cast(_timeline_entity(design, i - 1))
    cut = adsk.fusion.ExtrudeFeature.cast(_timeline_entity(design, i + 1))
    refold = adsk.fusion.RefoldFeature.cast(_timeline_entity(design, i + 2))
    if unfold is None or cut is None or refold is None:
        return None
    try:
        params = params_from_dict(json.loads(params_json))
    except Exception:
        return None
    # No fingerprint or signature: the first re-solve finds the bend through
    # the unfold's own references and always rewrites the sketch once.
    record = WaveRecord(new_wave_id(), params)
    return WaveBendFeatures(unfold, sketch, cut, refold, record, legacy=True)
