"""Wave Bend Flange edge cases, run in Fusion without the dialog.

Needs the add-in loaded by tools/fusion_dev_reload.py (module wavebends_dev).
Opens a new design document, builds a fresh sheet metal plate per case, and
runs what the dialog's OK runs: predict -> flange_with_bends -> apply_to_bends.
For each case it reports the predicted and measured bends, which flange stayed
stationary, the errors, and any unhealthy feature. Run it as a Fusion script
(or exec it from an MCP script with __file__ set) and read the printed table.
"""

import math
import sys
import traceback

import adsk.core
import adsk.fusion

MM = 0.1
RULE = 'Steel (mm)'


def _mods():
    get = lambda name: sys.modules[f'wavebends_dev.{name}']
    return (get('fusion_ops.flange_ops'), get('fusion_ops.wave_cut'), get('core'),
            get('fusion_ops.bend_analysis'))


def new_design():
    app = adsk.core.Application.get()
    app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    root = design.rootComponent
    root.activeSheetMetalRule = [r for r in design.librarySheetMetalRules if r.name == RULE][0]
    return design


def plate(design, x0, w=10.0, h=6.0):
    """A flat w x h plate at x0; returns (body, top face)."""
    root = design.rootComponent
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.sketchCurves.sketchLines.addTwoPointRectangle(adsk.core.Point3D.create(x0, 0, 0),
                                                     adsk.core.Point3D.create(x0 + w, h, 0))
    ff = root.features.flangeFeatures
    body = ff.add(ff.createBaseFlangeInput([sk.profiles.item(0)])).bodies.item(0)
    top = max((f for f in body.faces if isinstance(f.geometry, adsk.core.Plane)),
              key=lambda f: f.area)
    return body, top


def top_edges(top):
    """The top face's four edges, keyed 'long0', 'long1', 'short0', 'short1'."""
    lines = sorted(top.edges, key=lambda e: -e.length)
    longs, shorts = lines[:2], lines[2:4]

    def mid(e):
        a, b = e.startVertex.geometry, e.endVertex.geometry
        return (a.x + b.x, a.y + b.y, a.z + b.z)
    # Order each pair along the axis where their midpoints differ most.
    out = {}
    for name, pair in (('long', longs), ('short', shorts)):
        m0, m1 = mid(pair[0]), mid(pair[1])
        axis = max(range(3), key=lambda k: abs(m0[k] - m1[k]))
        pair = sorted(pair, key=lambda e: mid(e)[axis])
        out[name + '0'], out[name + '1'] = pair
    return out


def _bbox(body):
    b = body.boundingBox
    return tuple(round(v, 4) for v in b.minPoint.asArray() + b.maxPoint.asArray())


def run_case(design, x0, name, pick, height=2.5, angle=90.0, datum='outer',
             flange_flip=False, wave_flip=False, pattern='slots', w=10.0, h=6.0,
             params_from=None):
    fo, wc, core, ba = _mods()
    tl = design.timeline
    start = tl.count
    body, top = plate(design, x0, w, h)
    edges = [top_edges(top)[k] for k in pick]
    lengths = [e.length for e in edges]
    rule = fo.rule_values(body)
    infos = fo.predict(lengths, rule, height, math.radians(angle), datum)
    params = core.recommended_params(min(infos, key=lambda b: b.length), 'obround', pattern)
    if params_from:
        params_from(params)
    pred_issues = [i.message for b in infos for i in core.validate(b, params)]
    low = sys.modules['wavebends_dev.core.flange'].min_flange_height(
        rule['thickness'], rule['bendRadius'], math.radians(angle), datum)
    if height < low - 1e-9:
        pred_issues.insert(0, f'height below minimum {low:.3f} cm')
    res = {'case': name, 'pred_issues': pred_issues}
    try:
        _, refs = fo.flange_with_bends(edges, adsk.core.ValueInput.createByReal(height),
                                       adsk.core.ValueInput.createByString(f'{angle} deg'),
                                       flange_flip, datum)
    except Exception as ex:
        res['flange_error'] = str(ex)
        return res
    res['bends'] = len(refs)
    rows = []
    for ref, info in zip(refs, infos):
        face = ref.resolve(design)
        base_side = ba.flip_toward(face, ref.stationary_point)
        side = base_side != wave_flip
        g = ba.analyse(face, flip=side)
        m = g.info
        rows.append({
            'dL': m.length - info.length, 'dT': m.thickness - info.thickness,
            'dR': m.inner_radius - info.inner_radius,
            'dAngle_deg': math.degrees(m.angle - info.angle),
            'depth_pred': info.flange_depth_b,
            'depths_meas': (m.flange_depth_a, m.flange_depth_b),
            'stationary_to_base': ba.distance(g.stationary_face, ref.stationary_point),
            'real_issues': [i.message for i in core.validate(m, params)],
        })
    res['rows'] = rows
    before = _bbox(body)
    res['cut_errors'] = wc.apply_to_bends(design, refs, params, flip=wave_flip, group=True,
                                          pattern_label=pattern)
    # The cuts must leave the part where it was (a refold once swung it round).
    res['moved'] = _bbox(body) != before
    res['unhealthy'] = [tl.item(i).name for i in range(start, tl.count)
                        if not tl.item(i).isGroup and tl.item(i).healthState != 0]
    return res


CASES = [
    dict(name='90 outer, one edge', pick=['long0']),
    dict(name='45 deg', pick=['long0'], angle=45.0),
    dict(name='135 deg', pick=['long0'], angle=135.0),
    dict(name='inner datum', pick=['long0'], datum='inner'),
    dict(name='tangent datum', pick=['long0'], datum='tangent'),
    dict(name='tangent datum 45 deg', pick=['long0'], datum='tangent', angle=45.0),
    dict(name='tangent datum 135 deg', pick=['long0'], datum='tangent', angle=135.0),
    dict(name='inner datum 135 deg', pick=['long0'], datum='inner', angle=135.0),
    dict(name='flange flipped', pick=['long0'], flange_flip=True),
    dict(name='wave flip (flange stationary)', pick=['long0'], wave_flip=True),
    dict(name='two adjacent edges (mitre)', pick=['long0', 'short0']),
    dict(name='three edges (U)', pick=['long0', 'short0', 'long1']),
    dict(name='four edges (box)', pick=['long0', 'short0', 'long1', 'short1']),
    dict(name='two adjacent edges, wave flip', pick=['long0', 'short0'], wave_flip=True),
    dict(name='two adjacent edges, smile', pick=['long0', 'short0'], pattern='smile_trapezoid'),
    dict(name='smile arc', pick=['long0'], pattern='smile_arc'),
    dict(name='offset slits', pick=['long0'], pattern='offset_slits'),
    dict(name='short edge 8 mm', pick=['short0'], w=10.0, h=0.8),
    dict(name='low flange 4 mm', pick=['long0'], height=0.4),
    dict(name='low flange 6 mm', pick=['long0'], height=0.6),
    dict(name='flange at min height 7.5 mm', pick=['long0'], height=0.75),
]

# Set to a list of case names to run only those.
ONLY = None


def run(_context: str):
    design = new_design()
    for i, case in enumerate(CASES):
        if ONLY and case['name'] not in ONLY:
            continue
        case = dict(case)
        name = case.pop('name')
        try:
            res = run_case(design, i * 15.0, name, **case)
        except Exception:
            res = {'case': name, 'crash': traceback.format_exc().splitlines()[-1]}
        print(res)
