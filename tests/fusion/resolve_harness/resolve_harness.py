"""In-Fusion test harness for re-solving wave bends after timeline edits.

Run it as a Fusion *script* (Utilities -> Scripts and Add-Ins -> + -> pick
this tests/fusion/resolve_harness folder) with the fixture design open. See docs/RESOLVE_PLAN.md, "In-Fusion
test plan", for how to build the fixture. In short: user parameters

    thk, bend_r, width, flange_h, flange_ang

drive the sheet metal rule, the base flange width and one edge flange, and at
least one wave bend exists on that flange's bend. Scenarios whose parameter
is missing are skipped.

It calls resolve_ops.resolve_all directly (a script can't wait for a command
to run), so "one undo step" (scenario 9 in the plan) is checked by hand.

Output goes to the Text Commands window and to last_run.txt next to this file.
Every parameter is restored at the end, even after a failure.
"""

import importlib
import importlib.util
import os
import sys
import time
import traceback

import adsk.core
import adsk.fusion

HERE = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.normpath(os.path.join(HERE, '..', '..', '..', 'wavebends'))
OUT_FILE = os.path.join(HERE, 'last_run.txt')

# Name of the edge flange feature in the timeline (for the suppress scenario).
FLANGE_FEATURE_NAME = 'Flange1'
TOL = 1e-4  # cm

app = adsk.core.Application.get()
ui = app.userInterface
_out = []


def _load_package():
    """Load wavebends/ under a private name, separate from the running add-in."""
    name = 'wb_harness'
    if name in sys.modules:
        for mod in [m for m in sys.modules if m == name or m.startswith(name + '.')]:
            del sys.modules[mod]
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(PKG_DIR, '__init__.py'), submodule_search_locations=[PKG_DIR])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[name] = pkg
    return (importlib.import_module(name + '.fusion_ops.resolve_ops'),
            importlib.import_module(name + '.fusion_ops.records'),
            importlib.import_module(name + '.fusion_ops.bend_analysis'),
            importlib.import_module(name + '.fusion_ops.wave_cut'),
            importlib.import_module(name + '.core'))


def log(msg=''):
    _out.append(msg)
    app.log(msg)


# --------------------------------------------------------------------------- checks

def _sketch_points_model(sketch):
    pts = []
    for curve in sketch.sketchCurves:
        for attr in ('startSketchPoint', 'endSketchPoint', 'centerSketchPoint'):
            sp = getattr(curve, attr, None)
            if sp is not None:
                try:
                    pts.append(sketch.sketchToModelSpace(sp.geometry))
                except Exception:
                    pass
    return pts


def _prim_points(prim):
    if prim[0] == 'line':
        return [prim[1], prim[2]]
    if prim[0] == 'arc':
        return [prim[1], prim[3]]
    if prim[0] == 'circle':
        return [prim[1]]
    return []


def verify_geometry(design, M):
    """Re-measure every wave bend from the model and compare the sketch with the
    layout it should have. Returns (problems, {wave_id: slot_count})."""
    resolve_ops, records, ba, wave_cut, core = M
    problems, counts = [], {}
    timeline = design.timeline
    try:
        for wb in records.find_wave_bends(design):
            name = wb.name
            for f in wb.features:
                if not resolve_ops._is_healthy(f):
                    problems.append(f'{name}: {f.name} is not healthy '
                                    f'({getattr(f, "errorOrWarningMessage", "")})')
            timeline.moveToEnd()   # never roll forward between wave bends (stale B-rep)
            wb.unfold.timelineObject.rollTo(True)
            inner, _, how = resolve_ops.find_bend(wb, wb.unfold.parentComponent)
            if inner is None:
                problems.append(f'{name}: bend not found ({how})')
                continue
            stationary = resolve_ops._valid(getattr(wb.unfold, 'stationaryFace', None))
            geom = ba.analyse(inner, flip=wb.record.flip, stationary_face=stationary)
            params = wb.record.params
            issues = core.validate(geom.info, params)
            if issues:
                problems.append(f'{name}: stored params invalid for the bend: '
                                + '; '.join(i.message for i in issues))
            cuts = core.layout_cuts(geom.info, params)
            counts[wb.record.wave_id] = len(cuts)
            expected = [wave_cut._point(geom, p[0], p[1])
                        for prims in cuts for prim in prims for p in _prim_points(prim)]
            wb.sketch.timelineObject.rollTo(False)
            actual = _sketch_points_model(wb.sketch)
            missing = [e for e in expected
                       if not any(e.distanceTo(a) < TOL for a in actual)]
            if missing:
                problems.append(f'{name}: {len(missing)} of {len(expected)} expected slot '
                                f'points not in the sketch')
            try:
                n_prof = wb.sketch.profiles.count
                if n_prof < len(cuts):
                    problems.append(f'{name}: {n_prof} profiles for {len(cuts)} cuts')
            except Exception:
                pass
    finally:
        timeline.moveToEnd()
    if timeline.markerPosition != timeline.count:
        problems.append('timeline marker not at the end')
    return problems, counts


# --------------------------------------------------------------------------- scenarios

SCENARIOS = [
    # (id, title, parameter, new expression, expected status, extra check)
    (2, 'wider base flange', 'width', '140 mm', 'updated', 'count_up'),
    (3, 'narrower base flange', 'width', '40 mm', 'updated', 'count_down_or_changes'),
    (4, 'shallow edge flange', 'flange_h', '8 mm', 'updated_or_unchanged', None),
    (5, 'flange angle 45', 'flange_ang', '45 deg', 'updated', None),
    (6, 'flange angle 135', 'flange_ang', '135 deg', 'updated', None),
    (7, 'larger bend radius', 'bend_r', '4 mm', 'updated', None),
    (8, 'thicker material', 'thk', '3 mm', 'updated', 'changes'),
]


def _statuses(results):
    return {r.status for r in results}


def _expect(results, expected):
    st = _statuses(results)
    if not results:
        return 'no wave bends found'
    if 'failed' in st:
        return 'failed: ' + '; '.join(r.line() for r in results if r.status == 'failed')
    if expected == 'unchanged' and st != {'unchanged'}:
        return f'expected unchanged, got {sorted(st)}'
    if expected == 'updated' and 'updated' not in st:
        return f'expected updated, got {sorted(st)}'
    return None


# Sheet metal rule values can't reference user parameters, so thk and bend_r
# fall back to the active rule of the root component.
RULE_FIELDS = {'thk': 'thickness', 'bend_r': 'bendRadius'}


def _set_param(design, name, expr):
    p = design.userParameters.itemByName(name)
    if p is None and name in RULE_FIELDS:
        rule = design.rootComponent.activeSheetMetalRule
        if rule is None:
            return None
        p = getattr(rule, RULE_FIELDS[name])
    if p is None:
        return None
    old = p.expression
    p.expression = expr
    adsk.doEvents()
    return old


def run_scenarios(design, M):
    resolve_ops = M[0]
    rows = []

    # Settle: legacy wave bends get a record and a redraw on the first pass.
    first = resolve_ops.resolve_all(design)
    log('settle: ' + ', '.join(f'{r.name}={r.status}' for r in first))
    problems, base_counts = verify_geometry(design, M)
    rows.append((0, 'fixture geometry', 'FAIL' if problems else 'pass', '; '.join(problems)))

    # 1. No change.
    res = resolve_ops.resolve_all(design)
    err = _expect(res, 'unchanged')
    rows.append((1, 'no change', 'FAIL' if err else 'pass', err or ''))

    for sid, title, pname, expr, expected, extra in SCENARIOS:
        old = None
        try:
            old = _set_param(design, pname, expr)
            if old is None:
                rows.append((sid, title, 'skip', f'no user parameter "{pname}"'))
                continue
            t0 = time.time()
            res = resolve_ops.resolve_all(design)
            dt = time.time() - t0
            err = None if expected == 'updated_or_unchanged' else _expect(res, expected)
            if err is None and 'failed' in _statuses(res):
                err = _expect(res, 'updated')
            problems, counts = verify_geometry(design, M)
            if problems:
                err = (err + '; ' if err else '') + '; '.join(problems)
            changes = [c for r in res for c in r.changes]
            if extra == 'count_up' and not err:
                if not any(counts.get(k, 0) > v for k, v in base_counts.items()):
                    err = f'slot count did not grow ({base_counts} -> {counts})'
            if extra == 'count_down_or_changes' and not err:
                if not changes and not any(counts.get(k, 0) < v for k, v in base_counts.items()):
                    err = 'neither fewer slots nor refit changes'
            if extra == 'changes' and not err and not changes:
                err = 'expected refit changes to be reported'
            detail = f'{dt:.1f}s; ' + ('; '.join(changes) if changes else 'no param changes')
            rows.append((sid, title, 'FAIL' if err else 'pass', err or detail))
        except Exception:
            rows.append((sid, title, 'ERROR', traceback.format_exc().splitlines()[-1]))
            log(traceback.format_exc())
        finally:
            if old is not None:
                _set_param(design, pname, old)
                back = resolve_ops.resolve_all(design)
                if 'failed' in _statuses(back):
                    rows.append((sid, f'{title}: restore', 'FAIL', _expect(back, 'updated')))

    rows.append(_suppress_scenario(design, M))
    return rows


def _suppress_scenario(design, M):
    resolve_ops = M[0]
    sid, title = 10, 'suppress / unsuppress edge flange'
    feat = None
    for i in range(design.timeline.count):
        ent = design.timeline.item(i).entity
        if getattr(ent, 'name', None) == FLANGE_FEATURE_NAME:
            feat = ent
            break
    if feat is None:
        return (sid, title, 'skip', f'no feature named "{FLANGE_FEATURE_NAME}"')
    try:
        try:
            feat.isSuppressed = True
        except RuntimeError as ex:
            # Fusion 2707 refuses (and leaves the model alone) when suppressing
            # would break downstream references, which it does here: the unfold
            # loses its bend. The UI allows it, so this one is checked by hand.
            if not feat.isSuppressed:
                return (sid, title, 'skip',
                        'API refuses the suppression (' + str(ex).split('/')[0].strip()
                        + ' would lose references); check by hand in the UI')
            raise
        adsk.doEvents()
        res = resolve_ops.resolve_all(design)
        suppressed_ok = 'failed' in _statuses(res)
        feat.isSuppressed = False
        adsk.doEvents()
        res2 = resolve_ops.resolve_all(design)
        problems, _ = verify_geometry(design, M)
        err = None
        if not suppressed_ok:
            err = f'expected failed while suppressed, got {sorted(_statuses(res))}'
        if 'failed' in _statuses(res2):
            err = (err + '; ' if err else '') + 'still failed after unsuppress'
        if problems:
            err = (err + '; ' if err else '') + '; '.join(problems)
        return (sid, title, 'FAIL' if err else 'pass', err or '')
    except Exception:
        log(traceback.format_exc())
        return (sid, title, 'ERROR', traceback.format_exc().splitlines()[-1])
    finally:
        try:
            feat.isSuppressed = False
        except Exception:
            pass


def run(context):
    _out.clear()
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if design is None:
            ui.messageBox('Open the wave bend re-solve fixture first.')
            return
        M = _load_package()
        log(f'Wave bend re-solve harness, {time.strftime("%Y-%m-%d %H:%M")}, '
            f'Fusion {app.version}')
        rows = run_scenarios(design, M)
        log('')
        log(f'{"#":>3}  {"result":6}  scenario')
        for sid, title, result, detail in rows:
            log(f'{sid:>3}  {result:6}  {title}' + (f'\n            {detail}' if detail else ''))
        failed = sum(1 for r in rows if r[2] in ('FAIL', 'ERROR'))
        log(f'\n{failed} failed of {len(rows)}')
        with open(OUT_FILE, 'w', encoding='utf-8') as f:
            f.write('\n'.join(_out) + '\n')
        ui.messageBox(f'{failed} failed of {len(rows)}. Details in Text Commands and\n{OUT_FILE}')
    except Exception:
        ui.messageBox('Harness crashed:\n' + traceback.format_exc())
