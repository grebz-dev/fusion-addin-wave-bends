"""SPIKE: wave bend as a Fusion custom feature. Model operations and logging.

See docs/CUSTOM_FEATURE_PLAN.md. This file answers questions; it is not the
production design. Every step logs what happened (Text Commands window and
spike_log.txt next to this file), because the point is to learn what the
preview API does with Unfold/Refold inside a custom feature.

Layout of one spike wave bend in the timeline:

    [ Unfold | Base Feature (cutter) | Combine (cut) | Refold ]   <- one custom feature node

Reuses the main add-in's core/ and fusion_ops/ (loaded under a private name).
"""

import importlib
import importlib.util
import json
import os
import sys
import time
import traceback

import adsk.core
import adsk.fusion

HERE = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.normpath(os.path.join(HERE, '..', '..', 'wavebends'))
LOG_FILE = os.path.join(HERE, 'spike_log.txt')

app = adsk.core.Application.get()

CF_DEF_ID = 'grebz_wavebend_cf_spike'
CF_DEF_NAME = 'Wave Bend (spike)'

# Named values stored on each custom feature.
NV_MODE = 'mode'            # 'compute' or 'notify'
NV_PATTERN = 'pattern'
NV_SHAPE = 'shape'
NV_FLIP = 'flip'
NV_RECORD = 'record'        # core.WaveRecord JSON (fingerprint, signature)
MODES = ('compute', 'notify')

# Dependency ids.
DEP_BEND = 'bend'
DEP_STATIONARY = 'stationary'

LENGTH_FIELDS = ('slot_length', 'bridge', 'end_margin', 'overrun', 'corner_radius',
                 'overlap', 'kerf', 'jog', 'amplitude', 'relief_diameter')

# --------------------------------------------------------------------------- package

_M = {}


def pkg():
    """core, bend_analysis, wave_cut, cutter, records modules of the main add-in."""
    if _M:
        return _M
    name = 'wb_cf_spike'
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(PKG_DIR, '__init__.py'), submodule_search_locations=[PKG_DIR])
    sys.modules[name] = importlib.util.module_from_spec(spec)
    _M['core'] = importlib.import_module(name + '.core')
    _M['cutter'] = importlib.import_module(name + '.core.cutter')
    _M['ba'] = importlib.import_module(name + '.fusion_ops.bend_analysis')
    _M['wave_cut'] = importlib.import_module(name + '.fusion_ops.wave_cut')
    return _M


# --------------------------------------------------------------------------- logging

def log(msg: str):
    line = f'{time.strftime("%H:%M:%S")} [wavecf] {msg}'
    app.log(line)
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def log_exc(where: str):
    log(f'{where} FAILED:\n{traceback.format_exc()}')


def describe_timeline(design, note=''):
    tl = design.timeline
    parts = []
    for i in range(tl.count):
        item = tl.item(i)
        ent = item.entity
        name = getattr(ent, 'name', '?') if ent else '(group)'
        kind = ent.objectType.split('::')[-1] if ent else 'TimelineGroup'
        health = getattr(item, 'healthState', '?')
        mark = ' <MARKER>' if i == tl.markerPosition else ''
        parts.append(f'  {i:3} {kind:22} {name} health={health}{mark}')
    if tl.markerPosition >= tl.count:
        parts.append('  --- <MARKER at end>')
    log(f'timeline {note}:\n' + '\n'.join(parts))


# --------------------------------------------------------------------------- cutter body

def _p3(geom, s, t):
    return pkg()['wave_cut']._point(geom, s, t)


def build_cutter(geom, cuts, thickness) -> adsk.fusion.BRepBody:
    """One temporary body: every primitive extruded through the sheet, unioned.

    The stationary face lies in the plane through geom.origin with normal
    geom.normal; the box/cylinder spans 1.1 T to each side of it, as the
    sketch cut spanned 1.05 T.
    """
    tbm = adsk.fusion.TemporaryBRepManager.get()
    n = geom.normal.copy()
    n.normalize()
    half = 1.1 * thickness
    body = None
    for prims in cuts:
        for q in prims:
            if q[0] == 'box':
                (cs, ct), (ds, dt), length, width = q[1], q[2], q[3], q[4]
                centre = _p3(geom, cs, ct)
                ldir = geom.along.copy()
                ldir.scaleBy(ds)
                tmp = geom.across.copy()
                tmp.scaleBy(dt)
                ldir.add(tmp)
                ldir.normalize()
                wdir = n.crossProduct(ldir)
                wdir.normalize()
                obb = adsk.core.OrientedBoundingBox3D.create(centre, ldir, wdir,
                                                             length, width, 2 * half)
                piece = tbm.createBox(obb)
            else:
                (cs, ct), r = q[1], q[2]
                c = _p3(geom, cs, ct)
                a = c.copy()
                b = c.copy()
                off = n.copy()
                off.scaleBy(half)
                b.translateBy(off)
                off.scaleBy(-1)
                a.translateBy(off)
                piece = tbm.createCylinderOrCone(a, r, b, r)
            if body is None:
                body = piece
            else:
                tbm.booleanOperation(body, piece, adsk.fusion.BooleanTypes.UnionBooleanType)
    if body is None:
        raise RuntimeError('no cutter primitives')
    return body


# --------------------------------------------------------------------------- params

def unique_prefix(design) -> str:
    i = 1
    while design.allParameters.itemByName(f'WaveBend{i}_slot_length') is not None:
        i += 1
    return f'WaveBend{i}'


def params_fields(params):
    core = pkg()['core']
    from_resolve = importlib.import_module(core.__name__ + '.resolve')
    return from_resolve.param_fields(params)


def read_params(cf):
    """WaveBendParams from the custom feature's parameters and named values."""
    core = pkg()['core']
    nv = named_values(cf)
    kw = dict(slot_length=0.0, bridge=0.0, end_margin=0.0, overrun=0.0,
              pattern=nv.get(NV_PATTERN, 'slots'), shape=nv.get(NV_SHAPE, 'obround'))
    for p in cf.parameters:
        key = p.id
        if key in LENGTH_FIELDS or key == 'leg_angle':
            kw[key] = p.value
    return core.WaveBendParams(**kw)


def named_values(cf) -> dict:
    out = {}
    try:
        # UNVERIFIED API shape: id(index) for the key, value(id) for the value.
        nvs = cf.customNamedValues
        for i in range(nvs.count):
            key = nvs.id(i)
            out[key] = nvs.value(key)
        return out
    except Exception as ex:
        log(f'customNamedValues read failed ({ex}); falling back to an attribute')
    # Fallback while the named-value API shape is unknown: an attribute on the feature.
    try:
        a = cf.attributes.itemByName('grebz_wavecf', 'named')
        if a:
            out.update(json.loads(a.value))
    except Exception:
        pass
    return out


def set_named_value(cf, key, value):
    try:
        cf.customNamedValues.addOrSetValue(key, value)
        return
    except Exception as ex:
        log(f'customNamedValues.addOrSetValue({key}) failed: {ex}; using an attribute')
    nv = named_values(cf)
    nv[key] = value
    cf.attributes.add('grebz_wavecf', 'named', json.dumps(nv))


# --------------------------------------------------------------------------- definition

_definition = None
_handlers = []
_creating = False   # compute fires during creation (forum, msg 18); log and skip then
compute_count = 0


def definition():
    return _definition


def register(edit_command_id, on_compute):
    """Create (or fetch) the custom feature definition and hook compute."""
    global _definition
    _definition = adsk.fusion.CustomFeatureDefinition.create(
        CF_DEF_ID, CF_DEF_NAME, os.path.join(HERE, 'resources', ''))
    _definition.editCommandId = edit_command_id

    class Handler(adsk.fusion.CustomFeatureEventHandler):
        def notify(self, args):
            on_compute(args)
    h = Handler()
    _definition.customFeatureCompute.add(h)
    _handlers.append(h)
    log(f'definition registered: {CF_DEF_ID}, edit command {edit_command_id}')
    return _definition


# --------------------------------------------------------------------------- create

def create(design, face, flip, mode, pattern, order, dep_strategy):
    """Build Unfold | BaseFeature | Combine | Refold and wrap it in a custom feature.

    order: 'features-first' (the doc's sample order) or 'empty-first' (forum
    workaround, msg by markSJVQS: create the custom feature first, then the
    features, then setStartAndEndFeatures).
    dep_strategy: 'input' (addDependency on the input, faces measured before
    the unfold) or 'rollback' (add after creation with the marker rolled back
    before the unfold, the forum workaround for "entity voided on add").
    """
    global _creating
    M = pkg()
    core, ba, wave_cut, cutter = M['core'], M['ba'], M['wave_cut'], M['cutter']
    geom = ba.analyse(face, flip=flip)
    params = core.recommended_params(geom.info, pattern=pattern)
    cuts = cutter.cut_primitives(geom.info, params)
    if cuts is None:
        raise RuntimeError(f'pattern {pattern} has no box/cylinder cutter in the spike')
    body = geom.body
    comp = body.parentComponent
    feats = comp.features
    record = core.WaveRecord('spike', params, flip=flip, fingerprint=ba.fingerprint(geom),
                             signature=core.layout_signature(geom.info, params, ba.frame(geom)))
    bend_token = geom.inner_face.entityToken
    stat_token = geom.stationary_face.entityToken
    describe_timeline(design, 'before create')

    _creating = True
    try:
        cf = None
        cf_input = feats.customFeatures.createInput(_definition)
        prefix = unique_prefix(design)
        units = design.unitsManager.defaultLengthUnits
        for name in params_fields(params):
            value = getattr(params, name)
            if name == 'leg_angle':
                vi, u = adsk.core.ValueInput.createByReal(value), 'deg'
            else:
                vi, u = adsk.core.ValueInput.createByReal(value), units
            cf_input.addCustomParameter(name, f'{prefix}_{name}', vi, u, True)
        if dep_strategy == 'input':
            cf_input.addDependency(DEP_BEND, geom.inner_face)
            cf_input.addDependency(DEP_STATIONARY, geom.stationary_face)
            log('dependencies added on the input (before the unfold exists)')

        if order == 'empty-first':
            cf = feats.customFeatures.add(cf_input)
            log(f'empty custom feature added: {cf.name if cf else None}')

        # 1. Unfold this bend.
        uf_input = feats.unfoldFeatures.createInput(geom.stationary_face)
        uf_input.isUnfoldAllBends = False
        uf_input.bendFaces = [geom.inner_face] + ([geom.outer_face] if geom.outer_face else [])
        unfold = feats.unfoldFeatures.add(uf_input)
        log(f'unfold: {unfold.name}, health {unfold.healthState}')

        # 2. Base feature holding the cutter (built in the flat frame; the
        #    stationary face doesn't move during the unfold).
        tool_tmp = build_cutter(geom, cuts, geom.info.thickness)
        base = feats.baseFeatures.add()
        base.startEdit()
        tool = comp.bRepBodies.add(tool_tmp, base)
        base.finishEdit()
        tool = base.bodies.item(0) if base.bodies.count else tool
        log(f'base feature: {base.name}, {base.bodies.count} body, '
            f'{tool.lumps.count if tool else "?"} lumps')

        # 3. Cut the (unfolded) sheet metal body.
        face_after = wave_cut.find_stationary_face(geom, comp, list(unfold.bodies))
        target = face_after.body if face_after else body
        tools = adsk.core.ObjectCollection.create()
        tools.add(tool)
        cb_input = feats.combineFeatures.createInput(target, tools)
        cb_input.operation = adsk.fusion.FeatureOperations.CutFeatureOperation
        cb_input.isKeepToolBodies = False
        combine = feats.combineFeatures.add(cb_input)
        log(f'combine: {combine.name}, health {combine.healthState}')

        # 4. Refold.
        refold = feats.refoldFeatures.add(feats.refoldFeatures.createInput(unfold))
        log(f'refold: {refold.name}, health {refold.healthState}')

        # 5. Group.
        if cf is None:
            cf_input.setStartAndEndFeatures(unfold, refold)
            cf = feats.customFeatures.add(cf_input)
        else:
            ok = cf.setStartAndEndFeatures(unfold, refold)
            log(f'setStartAndEndFeatures on the existing feature returned {ok}')
        log(f'custom feature: {cf.name}, health {cf.healthState}')

        set_named_value(cf, NV_MODE, mode)
        set_named_value(cf, NV_PATTERN, params.pattern)
        set_named_value(cf, NV_SHAPE, params.shape)
        set_named_value(cf, NV_FLIP, 'true' if flip else 'false')
        set_named_value(cf, NV_RECORD, record.to_json())

        if dep_strategy == 'rollback':
            add_dependencies_rolled_back(design, cf, unfold, bend_token, stat_token)
    finally:
        _creating = False
    describe_timeline(design, 'after create')
    report(cf)
    return cf


def add_dependencies_rolled_back(design, cf, unfold, bend_token, stat_token):
    tl = design.timeline
    marker = tl.markerPosition
    try:
        ok = cf.timelineObject.rollTo(True)
        log(f'rolled before the custom feature: {ok}')
        for dep_id, token in ((DEP_BEND, bend_token), (DEP_STATIONARY, stat_token)):
            ents = design.findEntityByToken(token)
            ent = ents[0] if ents else None
            log(f'{dep_id}: token resolves to {ent.objectType if ent else None}')
            if ent is not None:
                cf.dependencies.add(dep_id, ent)
    finally:
        tl.markerPosition = marker if marker < tl.count else tl.count
        tl.moveToEnd()


# --------------------------------------------------------------------------- inspect

def contained_features(cf):
    """Features grouped by the custom feature, in timeline order.

    UNVERIFIED: CustomFeature.features. Falls back to the timeline range
    between cf.startFeature and cf.endFeature if those exist.
    """
    try:
        return list(cf.features)
    except Exception as ex:
        log(f'cf.features failed: {ex}')
    try:
        start, end = cf.startFeature, cf.endFeature
        tl = start.timelineObject.parent if hasattr(start.timelineObject, 'parent') else None
        i0, i1 = start.timelineObject.index, end.timelineObject.index
        design = adsk.fusion.Design.cast(app.activeProduct)
        tl = tl or design.timeline
        return [tl.item(i).entity for i in range(i0, i1 + 1)]
    except Exception:
        log_exc('contained_features fallback')
        return []


def report(cf):
    if cf is None:
        log('report: no custom feature')
        return
    lines = [f'custom feature {cf.name}: health {cf.healthState} '
             f'"{getattr(cf, "errorOrWarningMessage", "")}"']
    for f in contained_features(cf):
        lines.append(f'  contains {f.objectType.split("::")[-1]} {f.name} health {f.healthState}')
    try:
        for d in cf.dependencies:
            e = d.entity
            lines.append(f'  dependency {d.id}: {e.objectType if e else None} '
                         f'valid={bool(e and e.isValid)}')
    except Exception:
        lines.append('  dependencies: ' + traceback.format_exc().splitlines()[-1])
    try:
        for p in cf.parameters:
            lines.append(f'  parameter {p.id} = {p.expression} ({p.value:.5g})')
    except Exception:
        lines.append('  parameters: ' + traceback.format_exc().splitlines()[-1])
    lines.append(f'  named values: {named_values(cf)}')
    log('\n'.join(lines))


def all_spike_features(design):
    out = []
    for comp in design.allComponents:
        try:
            for cf in comp.features.customFeatures:
                if cf.definition and cf.definition.id == CF_DEF_ID:
                    out.append(cf)
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------- compute

def plan_cutter(cf):
    """Measure the bend through the dependency and build the new cutter.

    Needs the folded bend: in compute the model should already be rolled back
    (docs: "rolled back to its state at creation"); outside compute, roll to
    before the unfold first. Returns (temporary body, status string).
    """
    M = pkg()
    core, ba, cutter = M['core'], M['ba'], M['cutter']
    deps = {d.id: d.entity for d in cf.dependencies}
    bend = deps.get(DEP_BEND)
    stationary = deps.get(DEP_STATIONARY)
    log(f'  bend dependency: {bend.objectType if bend else None}, '
        f'valid={bool(bend and bend.isValid)}, '
        f'geometry={type(bend.geometry).__name__ if bend and bend.isValid else None}')
    if bend is None or not bend.isValid:
        raise RuntimeError('bend dependency is gone')
    pair = ba.find_pair(bend)
    if pair is None:
        raise RuntimeError('bend dependency is no longer a bend face '
                           '(is the model unfolded at this point?)')
    nv = named_values(cf)
    geom = ba.analyse(pair[0], flip=nv.get(NV_FLIP) == 'true', stationary_face=stationary)
    params = read_params(cf)
    fit = core.refit_params(geom.info, params)
    log(f'  measured L={geom.info.length:.4f} R={geom.info.inner_radius:.4f} '
        f'T={geom.info.thickness:.4f} angle={geom.info.angle:.4f}; refit {fit.status}')
    if fit.status == 'impossible':
        raise RuntimeError('no wave bend fits this bend')
    if fit.changes:
        # Allowed in compute: parameters owned by the custom feature.
        for ch in fit.changes:
            p = cf.parameters.itemById(ch.field)
            if p is not None:
                p.value = ch.new
        log('  refit changed: ' + ', '.join(f'{c.field} {c.old:.4g}->{c.new:.4g}'
                                            for c in fit.changes))
    cuts = cutter.cut_primitives(geom.info, fit.params)
    if cuts is None:
        raise RuntimeError('pattern not supported by the spike cutter')
    return build_cutter(geom, cuts, geom.info.thickness), f'{len(cuts)} cuts, refit {fit.status}'


def replace_cutter(cf, tool_tmp):
    """Swap the base feature's body for tool_tmp (updateBody keeps face IDs stable)."""
    base = next((f for f in contained_features(cf)
                 if f.objectType == adsk.fusion.BaseFeature.classType()), None)
    if base is None:
        raise RuntimeError('no base feature inside the custom feature')
    base = adsk.fusion.BaseFeature.cast(base)
    base.startEdit()
    try:
        ok = base.updateBody(base.bodies.item(0), tool_tmp)
        log(f'  updateBody returned {ok}')
    finally:
        base.finishEdit()


def recompute_cutter(cf):
    """Compute-time path: measure, build, replace."""
    tool_tmp, status = plan_cutter(cf)
    replace_cutter(cf, tool_tmp)
    return status
