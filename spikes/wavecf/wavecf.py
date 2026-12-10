"""SPIKE add-in: wave bend as a Fusion custom feature (preview API).

Commands (Utilities -> Add-Ins panel, under "Wave Bend CF spike"):

* Create: pick a bend; choose mode (compute / notify), pattern, creation order
  and dependency strategy. Builds Unfold | Base Feature | Combine | Refold and
  wraps it in one custom feature node.
* Report: logs every spike feature (health, contained features, dependencies,
  parameters, named values) and the timeline.
* Edit (not on the toolbar): Fusion runs it on Edit Feature / double-click.

Compute handler:
* mode "compute": re-measures the bend from the dependency and replaces the
  cutter body (updateBody). This is the question: does compute work when the
  custom feature also holds Unfold and Refold?
* mode "notify": does nothing to the model; fires a custom event, and a
  command then re-solves outside compute, by taking the features out of the
  custom feature, editing them and putting them back (the documented workaround).

Everything is logged to the Text Commands window and spike_log.txt.
See docs/CUSTOM_FEATURE_PLAN.md for the questions each test (S1-S10) answers.
"""

import traceback

import adsk.core
import adsk.fusion

from . import cf_ops

app = adsk.core.Application.get()
ui = app.userInterface

PANEL_ID = 'SolidScriptsAddinsPanel'
CREATE_ID = 'grebz_wavecf_create'
EDIT_ID = 'grebz_wavecf_edit'
REPORT_ID = 'grebz_wavecf_report'
RESOLVE_ID = 'grebz_wavecf_resolve'
NOTIFY_EVENT_ID = 'grebz_wavecf_notify'

_handlers = []
_custom_event = None
_dirty_tokens = set()
_edit_state = {}


def _keep(h):
    _handlers.append(h)
    return h


class _Created(adsk.core.CommandCreatedEventHandler):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def notify(self, args):
        try:
            self.fn(args)
        except Exception:
            cf_ops.log_exc('commandCreated')


class _CmdEvent(adsk.core.CommandEventHandler):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def notify(self, args):
        try:
            self.fn(args)
        except Exception:
            cf_ops.log_exc(self.fn.__name__)


class _Custom(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            _dirty_tokens.add(args.additionalInfo)
            d = ui.commandDefinitions.itemById(RESOLVE_ID)
            if d:
                d.execute()
        except Exception:
            cf_ops.log_exc('notify custom event')


def _design():
    return adsk.fusion.Design.cast(app.activeProduct)


def _dropdown(inputs, id_, label, items, default):
    dd = inputs.addDropDownCommandInput(id_, label, adsk.core.DropDownStyles.TextListDropDownStyle)
    for it in items:
        dd.listItems.add(it, it == default)
    return dd


# --------------------------------------------------------------------------- compute

def on_compute(args: adsk.fusion.CustomFeatureEventArgs):
    cf_ops.compute_count += 1
    n = cf_ops.compute_count
    cf = args.customFeature
    design = _design()
    tl = design.timeline if design else None
    cf_ops.log(f'COMPUTE #{n}: {cf.name if cf else None}, creating={cf_ops._creating}, '
               f'marker={tl.markerPosition if tl else "?"}/{tl.count if tl else "?"}, '
               f'firingEvent={getattr(args, "firingEvent", None)}')
    if cf is None or cf_ops._creating:
        return
    mode = cf_ops.named_values(cf).get(cf_ops.NV_MODE, 'compute')
    try:
        if mode == 'notify':
            app.fireCustomEvent(NOTIFY_EVENT_ID, cf.entityToken)
            cf_ops.log(f'COMPUTE #{n}: notify mode, deferred re-solve queued')
            return
        status = cf_ops.recompute_cutter(cf)
        cf_ops.log(f'COMPUTE #{n}: done ({status})')
    except Exception as ex:
        cf_ops.log_exc(f'COMPUTE #{n}')
        _report_status(args, str(ex))


def _report_status(args, message):
    """UNVERIFIED API shape: try the likely ways to flag the feature red."""
    tries = []
    try:
        st = args.computeStatus
        tries.append(f'computeStatus={st}')
        msgs = getattr(st, 'statusMessages', None)
        if msgs is not None:
            for meth in ('addError', 'add'):
                fn = getattr(msgs, meth, None)
                if fn:
                    try:
                        fn('', message)
                        tries.append(f'statusMessages.{meth} ok')
                        break
                    except Exception as ex:
                        tries.append(f'statusMessages.{meth}: {ex}')
    except Exception as ex:
        tries.append(f'computeStatus: {ex}')
    cf_ops.log('compute status report: ' + '; '.join(tries))


# --------------------------------------------------------------------------- create

def create_created(args: adsk.core.CommandCreatedEventArgs):
    inputs = args.command.commandInputs
    sel = inputs.addSelectionInput('bend', 'Bend', 'Pick a sheet metal bend face')
    sel.addSelectionFilter('CylindricalFaces')
    sel.setSelectionLimits(1, 1)
    inputs.addBoolValueInput('flip', 'Flip stationary side', True, '', False)
    _dropdown(inputs, 'mode', 'Mode', cf_ops.MODES, 'compute')
    _dropdown(inputs, 'pattern', 'Pattern', ('slots', 'offset_slits', 'smile_trapezoid'), 'slots')
    _dropdown(inputs, 'order', 'Creation order', ('features-first', 'empty-first'),
              'features-first')
    _dropdown(inputs, 'deps', 'Dependencies', ('input', 'rollback'), 'input')
    cmd = args.command
    cmd.execute.add(_keep(_CmdEvent(create_execute)))


def create_execute(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    face = adsk.fusion.BRepFace.cast(inputs.itemById('bend').selection(0).entity)

    def pick(id_):
        return inputs.itemById(id_).selectedItem.name
    try:
        cf_ops.create(_design(), face, inputs.itemById('flip').value, pick('mode'),
                      pick('pattern'), pick('order'), pick('deps'))
    except Exception:
        cf_ops.log_exc('create')
        args.executeFailed = True
        args.executeFailedMessage = 'Spike create failed; see Text Commands / spike_log.txt'


# --------------------------------------------------------------------------- edit

def edit_created(args: adsk.core.CommandCreatedEventArgs):
    sel = ui.activeSelections
    cf = adsk.fusion.CustomFeature.cast(sel.item(0).entity) if sel.count else None
    cf_ops.log(f'EDIT created for {cf.name if cf else None}')
    _edit_state.clear()
    _edit_state['cf'] = cf
    inputs = args.command.commandInputs
    if cf is None:
        return
    for p in cf.parameters:
        inputs.addValueInput(p.id, p.id, p.unit, adsk.core.ValueInput.createByString(p.expression))
    nv = cf_ops.named_values(cf)
    inputs.addBoolValueInput('flip', 'Flip stationary side', True, '', nv.get('flip') == 'true')
    _dropdown(inputs, 'mode', 'Mode', cf_ops.MODES, nv.get(cf_ops.NV_MODE, 'compute'))
    cmd = args.command
    cmd.activate.add(_keep(_CmdEvent(edit_activate)))
    cmd.execute.add(_keep(_CmdEvent(edit_execute)))


def edit_activate(args: adsk.core.CommandEventArgs):
    cf = _edit_state.get('cf')
    design = _design()
    tl = design.timeline
    _edit_state['marker_at_end'] = tl.markerPosition >= tl.count
    ok = cf.timelineObject.rollTo(True)
    args.command.beginStep()
    cf_ops.log(f'EDIT activate: rolled before {cf.name}: {ok}; marker {tl.markerPosition}')
    cf_ops.report(cf)


def edit_execute(args: adsk.core.CommandEventArgs):
    cf = _edit_state.get('cf')
    inputs = args.command.commandInputs
    for p in cf.parameters:
        vi = inputs.itemById(p.id)
        if vi is not None and vi.expression != p.expression:
            cf_ops.log(f'EDIT: {p.id} {p.expression} -> {vi.expression}')
            p.expression = vi.expression
    cf_ops.set_named_value(cf, 'flip', 'true' if inputs.itemById('flip').value else 'false')
    cf_ops.set_named_value(cf, cf_ops.NV_MODE, inputs.itemById('mode').selectedItem.name)
    design = _design()
    tl = design.timeline
    ok = cf.timelineObject.rollTo(False)
    if _edit_state.get('marker_at_end'):
        tl.moveToEnd()
    cf_ops.log(f'EDIT execute: rolled after: {ok}; marker {tl.markerPosition}/{tl.count}')
    cf_ops.report(cf)


# --------------------------------------------------------------------------- notify mode

def resolve_created(args: adsk.core.CommandCreatedEventArgs):
    args.command.execute.add(_keep(_CmdEvent(resolve_execute)))


def resolve_execute(args: adsk.core.CommandEventArgs):
    """Re-solve outside compute: features out, edit, features back in."""
    design = _design()
    tokens = set(_dirty_tokens)
    _dirty_tokens.clear()
    for cf in cf_ops.all_spike_features(design):
        if tokens and cf.entityToken not in tokens:
            # Tokens can differ for the same entity (API docs); compare by lookup.
            same = any(cf == e for t in tokens for e in design.findEntityByToken(t))
            if not same:
                continue
        members = cf_ops.contained_features(cf)
        if not members:
            cf_ops.log(f'RESOLVE {cf.name}: no contained features reported')
            continue
        first, last = members[0], members[-1]
        tl = design.timeline
        try:
            ok = _ungroup(cf)
            cf_ops.log(f'RESOLVE {cf.name}: ungroup -> {ok}')
            if not ok:
                continue
            base = next(f for f in members if f.objectType == adsk.fusion.BaseFeature.classType())
            first.timelineObject.rollTo(True)         # folded state: measure here
            tool_tmp, status = cf_ops.plan_cutter(cf)
            base.timelineObject.rollTo(False)         # then edit the base feature
            cf_ops.replace_cutter(cf, tool_tmp)
            cf_ops.log(f'RESOLVE {cf.name}: {status}')
        except Exception:
            cf_ops.log_exc(f'RESOLVE {cf.name}')
        finally:
            try:
                tl.moveToEnd()
                ok = cf.setStartAndEndFeatures(first, last)
                cf_ops.log(f'RESOLVE {cf.name}: regroup -> {ok}')
            except Exception:
                cf_ops.log_exc(f'RESOLVE {cf.name} regroup')
            cf_ops.report(cf)


def _ungroup(cf) -> bool:
    """The docs say features can be moved out, but not how. Try the likely forms."""
    for label, call in (('setStartAndEndFeatures(None, None)',
                         lambda: cf.setStartAndEndFeatures(None, None)),):
        try:
            ok = call()
            cf_ops.log(f'ungroup via {label}: {ok}')
            if ok is not False:
                return True
        except Exception as ex:
            cf_ops.log(f'ungroup via {label} failed: {ex}')
    return False


# --------------------------------------------------------------------------- report

def report_created(args: adsk.core.CommandCreatedEventArgs):
    args.command.execute.add(_keep(_CmdEvent(report_execute)))


def report_execute(args):
    design = _design()
    cf_ops.describe_timeline(design, 'report')
    cfs = cf_ops.all_spike_features(design)
    cf_ops.log(f'{len(cfs)} spike custom features; {cf_ops.compute_count} computes so far')
    for cf in cfs:
        cf_ops.report(cf)


# --------------------------------------------------------------------------- run / stop

_COMMANDS = (
    (CREATE_ID, 'Wave Bend CF: Create', create_created, True),
    (REPORT_ID, 'Wave Bend CF: Report', report_created, True),
    (EDIT_ID, 'Wave Bend CF: Edit', edit_created, False),
    (RESOLVE_ID, 'Wave Bend CF: Re-solve (notify)', resolve_created, False),
)


def run(context):
    global _custom_event
    try:
        cf_ops.log('spike add-in starting')
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        for cid, name, fn, on_toolbar in _COMMANDS:
            d = ui.commandDefinitions.itemById(cid)
            if d is None:
                d = ui.commandDefinitions.addButtonDefinition(cid, name, name, './resources')
            d.commandCreated.add(_keep(_Created(fn)))
            if on_toolbar and panel and not panel.controls.itemById(cid):
                panel.controls.addCommand(d)
        cf_ops.register(EDIT_ID, on_compute)
        _custom_event = app.registerCustomEvent(NOTIFY_EVENT_ID)
        _custom_event.add(_keep(_Custom()))
    except Exception:
        ui.messageBox('wavecf spike failed to start:\n' + traceback.format_exc())


def stop(context):
    try:
        panel = ui.allToolbarPanels.itemById(PANEL_ID)
        for cid, _, _, _ in _COMMANDS:
            c = panel.controls.itemById(cid) if panel else None
            if c:
                c.deleteMe()
            d = ui.commandDefinitions.itemById(cid)
            if d:
                d.deleteMe()
        app.unregisterCustomEvent(NOTIFY_EVENT_ID)
        cf_ops.log('spike add-in stopped')
    except Exception:
        pass
