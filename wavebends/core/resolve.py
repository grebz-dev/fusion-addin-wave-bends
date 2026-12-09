"""Pure-Python side of re-solving wave bends after upstream timeline edits.

No Fusion imports. The Fusion adapter (fusion_ops/resolve_ops.py) measures the
bend again, then asks this module:

* which bend is "ours" now (match_bend against the stored fingerprint),
* whether the stored params still fit, and if not, how to refit them,
* whether the cut layout actually changed (layout_signature), and so
* what to do (decide).

All lengths in cm, angles in radians.
"""

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, fields
from typing import List, Optional, Sequence, Tuple

from . import slits
from .layout import layout_cuts
from .model import (BendInfo, Issue, Range, WaveBendParams, SHAPE_RECTANGLE, SLIT_PATTERNS)
from .rules import compute_limits, recommended_params, validate

RECORD_VERSION = 1

Vec3 = Tuple[float, float, float]


# --------------------------------------------------------------------------- fingerprint

@dataclass
class BendFingerprint:
    """Enough about a bend to find it again after the model changed."""
    axis: Vec3            # unit, canonical sign
    axis_point: Vec3      # axis point closest to the world origin
    radius: float         # inner radius
    mid: Vec3             # centre of the inner face's bounding box
    length: float         # bend line length
    angle: float = 0.0
    thickness: float = 0.0

    @staticmethod
    def from_dict(d: dict) -> 'BendFingerprint':
        names = {f.name for f in fields(BendFingerprint)}
        kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in d.items() if k in names}
        return BendFingerprint(**kw)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _dist(a: Vec3, b: Vec3) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


# A bend axis rotating by more than this is not the same bend.
MAX_AXIS_ANGLE = math.radians(20.0)
# Accept a match only below this score, and only if the runner-up is this much worse.
MATCH_ACCEPT = 1.0
MATCH_MARGIN = 0.15


def match_score(old: BendFingerprint, new: BendFingerprint) -> float:
    """0 for the same bend; grows with axis rotation, displacement and radius change.

    Returns inf when the axes are too far apart to be the same bend.
    """
    cos = abs(_dot(old.axis, new.axis))
    if cos < math.cos(MAX_AXIS_ANGLE):
        return math.inf
    scale = max(old.length, new.length, 1e-6)
    displacement = _dist(old.mid, new.mid) / scale
    radius_change = abs(new.radius - old.radius) / max(old.radius, old.thickness, 1e-6)
    return 10.0 * (1.0 - cos) + displacement + 0.25 * min(radius_change, 4.0)


def match_bend(old: BendFingerprint, candidates: Sequence[BendFingerprint]
               ) -> Tuple[Optional[int], str]:
    """Index of the candidate that is the same bend as old, or (None, reason)."""
    scored = sorted((match_score(old, c), i) for i, c in enumerate(candidates))
    scored = [(s, i) for s, i in scored if math.isfinite(s)]
    if not scored:
        return None, 'no bend with a similar axis'
    best, idx = scored[0]
    if best > MATCH_ACCEPT:
        return None, f'closest bend is too different (score {best:.2f})'
    if len(scored) > 1 and scored[1][0] - best < MATCH_MARGIN:
        return None, 'two bends match equally well'
    return idx, f'matched (score {best:.3f})'


# --------------------------------------------------------------------------- params

@dataclass
class Change:
    field: str
    old: float
    new: float


def param_fields(params: WaveBendParams) -> Tuple[str, ...]:
    """Value fields that apply to this pattern, in the order they are refit."""
    if params.pattern in SLIT_PATTERNS:
        return slits.slit_fields(params.pattern)
    names = ('end_margin', 'bridge', 'overrun', 'slot_length')
    return names + (('corner_radius',) if params.shape == SHAPE_RECTANGLE else ())


def field_ranges(bend: BendInfo, params: WaveBendParams) -> dict:
    if params.pattern in SLIT_PATTERNS:
        lim = slits.slit_limits(bend, params)
        return {n: lim[n] for n in param_fields(params) if n in lim}
    lim = compute_limits(bend, params)
    return {n: getattr(lim, n) for n in param_fields(params)}


def _clamp(v: float, r: Range) -> float:
    if r.empty:
        return v
    return min(max(v, r.min), r.max)


def _changes(old: WaveBendParams, new: WaveBendParams, eps: float = 1e-9) -> List[Change]:
    out = []
    for name in sorted(set(param_fields(old)) | set(param_fields(new))):
        a, b = getattr(old, name), getattr(new, name)
        if abs(a - b) > eps:
            out.append(Change(name, a, b))
    return out


@dataclass
class Refit:
    params: WaveBendParams
    status: str                 # 'kept' | 'clamped' | 'reset' | 'impossible'
    changes: List[Change] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)


def refit_params(bend: BendInfo, params: WaveBendParams, passes: int = 4) -> Refit:
    """Make params valid for a (changed) bend while keeping as much as possible.

    kept:       valid as they are.
    clamped:    each out-of-range value moved to the nearest limit.
    reset:      clamping wasn't enough; recommended values for the same pattern/shape.
    impossible: not even the recommended values fit this bend.
    """
    if not validate(bend, params):
        return Refit(WaveBendParams(**asdict(params)), 'kept')
    p = WaveBendParams(**asdict(params))
    for _ in range(passes):
        moved = False
        for name in param_fields(p):
            rng = field_ranges(bend, p).get(name)
            if rng is None:
                continue
            v = getattr(p, name)
            c = _clamp(v, rng)
            if abs(c - v) > 1e-12:
                setattr(p, name, c)
                moved = True
        if not moved:
            break
    if not validate(bend, p):
        return Refit(p, 'clamped', _changes(params, p))
    rec = recommended_params(bend, params.shape, params.pattern)
    issues = validate(bend, rec)
    if issues:
        return Refit(params, 'impossible', [], issues)
    return Refit(rec, 'reset', _changes(params, rec))


# --------------------------------------------------------------------------- signature

def layout_signature(bend: BendInfo, params: WaveBendParams,
                     frame: Optional[Sequence[Sequence[float]]] = None,
                     digits: int = 5) -> str:
    """Hash of everything that determines the cut: outlines, depth and placement.

    frame: optional (origin, along, across) in model coordinates, so a bend
    that moved in space also counts as changed. Rounded to 10**-digits cm.
    """
    def r(v):
        return round(float(v), digits) + 0.0   # + 0.0 folds -0.0 into 0.0

    def flat(x):
        if isinstance(x, (tuple, list)):
            return [flat(i) for i in x]
        return r(x) if isinstance(x, (int, float)) else x

    payload = {
        'cuts': flat(layout_cuts(bend, params)),
        'depth': r(bend.thickness),
        'frame': flat(frame) if frame is not None else None,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha1(blob.encode('utf-8')).hexdigest()


# --------------------------------------------------------------------------- record

@dataclass
class WaveRecord:
    """What a wave bend is, stored as JSON on its Unfold feature."""
    wave_id: str
    params: WaveBendParams
    flip: bool = False
    fingerprint: Optional[BendFingerprint] = None
    signature: str = ''
    version: int = RECORD_VERSION

    def to_json(self) -> str:
        d = {
            'version': self.version,
            'wave_id': self.wave_id,
            'params': asdict(self.params),
            'flip': self.flip,
            'fingerprint': asdict(self.fingerprint) if self.fingerprint else None,
            'signature': self.signature,
        }
        return json.dumps(d, sort_keys=True)

    @staticmethod
    def from_json(text: str) -> 'WaveRecord':
        d = json.loads(text)
        return WaveRecord(
            wave_id=d['wave_id'],
            params=params_from_dict(d.get('params') or {}),
            flip=bool(d.get('flip', False)),
            fingerprint=(BendFingerprint.from_dict(d['fingerprint'])
                         if d.get('fingerprint') else None),
            signature=d.get('signature', ''),
            version=int(d.get('version', RECORD_VERSION)),
        )


def params_from_dict(d: dict) -> WaveBendParams:
    """WaveBendParams from stored JSON, ignoring unknown keys (forward compatible)."""
    names = {f.name for f in fields(WaveBendParams)}
    kw = {k: v for k, v in d.items() if k in names}
    for required in ('slot_length', 'bridge', 'end_margin', 'overrun'):
        kw.setdefault(required, 0.0)
    return WaveBendParams(**kw)


# --------------------------------------------------------------------------- decision

ACTION_UNCHANGED = 'unchanged'
ACTION_UPDATE = 'update'
ACTION_FAIL = 'fail'


@dataclass
class Decision:
    action: str
    params: WaveBendParams
    signature: str = ''
    refit: Optional[Refit] = None
    reason: str = ''


def decide(record: WaveRecord, bend: BendInfo, frame=None,
           references_ok: bool = True, healthy: bool = True) -> Decision:
    """What to do with a wave bend, given the bend as it is now.

    references_ok: the bend and stationary face were found through the
    features' own references (not by geometric matching), so nothing needs
    re-pointing. healthy: all four features are healthy.
    """
    fit = refit_params(bend, record.params)
    if fit.status == 'impossible':
        msgs = '; '.join(i.message for i in fit.issues) or 'no valid parameters'
        return Decision(ACTION_FAIL, record.params, refit=fit,
                        reason=f'no wave bend fits this bend any more: {msgs}')
    sig = layout_signature(bend, fit.params, frame)
    if sig == record.signature and references_ok and healthy and fit.status == 'kept':
        return Decision(ACTION_UNCHANGED, fit.params, sig, fit, 'layout unchanged')
    why = []
    if sig != record.signature:
        why.append('layout changed')
    if not references_ok:
        why.append('references re-found')
    if not healthy:
        why.append('features were unhealthy')
    if fit.status != 'kept':
        why.append(f'params {fit.status}')
    return Decision(ACTION_UPDATE, fit.params, sig, fit, ', '.join(why))
