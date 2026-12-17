"""Wave Bend Flange: add an edge flange with a wave bend already in its bend.

Sheet Metal > Create. Pick straight edges of one sheet metal body, set the
flange (height, angle, direction, height datum) and the wave bend options,
which are the Wave Bend dialog's own (waveBend.entry.add_param_inputs).

Once an edge is picked, height and angle have drag manipulators at the first
edge, and the flange direction an arrow. The bare flange always previews, at
once. The wave bend cuts (an unfold, cut and refold per bend) are slow, so
they preview only with Preview checked (off by default), and only once the
inputs have been still for SETTLE_SECONDS: while a manipulator is dragged,
just the flange follows it. The dialog checks the wave bend settings against
each bend as the flange will make it (core.flange.predict_flange_bend: rule
thickness, radius and K, the angle, the edge length). OK builds the flange, measures the real bends and cuts
them through the same code as Wave Bend, so Edit Wave Bend and Re-solve work
on the result. If any bend can't be cut, nothing is kept.

The sheet the flange is added to stays stationary while each bend is cut;
"Flip stationary side" keeps the new flange still instead.
"""

import math
import os
import threading

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...core import flange as cf
from ...fusion_ops import flange_ops, ui_util
from ...fusion_ops.wave_cut import apply_to_bends
from ..waveBend import entry as wave_ui

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_waveFlange'
CMD_NAME = 'Wave Bend Flange'
CMD_DESCRIPTION = ('Add an edge flange whose bend is cut with a wave bend (relief slots '
                   'or bend-inducing slits), so it can be bent by hand. Preview is off '
                   'by default: flanges over several edges take a while to compute.')
ICON_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', '')
PANEL = ui_util.CREATE

PROMPT = 'Select straight edges of one sheet metal body.'
ESTIMATE_NOTE = ('<i>Bends estimated from the sheet metal rule and the flange settings; '
                 'OK measures the real bends and checks again.</i>')
DATUM_LABELS = {
    cf.DATUM_OUTER: 'Outer faces',
    cf.DATUM_INNER: 'Inner faces',
    cf.DATUM_TANGENT: 'Tangent to bend',
}
DEFAULT_HEIGHT = 2.0   # cm, shown in the design's units
# The wave bend cuts are previewed once the inputs have been still this long.
SETTLE_SECONDS = 0.8
SETTLED_EVENT_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_waveFlangeSettled'
# Inputs whose change re-places the manipulators.
FRAME_INPUTS = ('edges', 'angle', 'flange_flip')

local_handlers = []
# defaults_applied: whether recommended values have been applied for the
# current edges. picks: each picked edge, measured once when it is picked,
# by pick point: (length, sheet metal rule values, edge frame) or an
# Exception. While a preview is shown the previewed flange has consumed the
# picked edges, and Fusion still runs inputChanged and validateInputs then,
# so they never read the edges themselves.
# cmd: the open command. seq: counts input changes; a settle timer only
# counts if no change came after it. full: the next preview may cut.
# held: Ctrl (Cmd) is down; the preview is hidden so the picked edges, which
# the previewed flange would consume, can be clicked to remove them.
_state = {'defaults_applied': False, 'picks': {}, 'cmd': None, 'seq': 0, 'full': False,
          'timer': None, 'held': False, 'shown': False, 'unconfirmed': set()}
# shown: a preview may be in the model now (from executePreview until the next
# one; Fusion only takes it out just before the next executePreview or OK).
# unconfirmed: pick keys measured while a preview was shown. The previewed
# flange can have trimmed the picked edge (a corner relief shortens the
# neighbouring edge), so the next preview, on the clean model, measures them again.
HOLD_KEYS = ('ControlKeyCode', 'MetaKeyCode')
_handlers = []          # (event, handler) pairs on application events, removed on stop


def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_DESCRIPTION,
                                                            ICON_FOLDER)
    futil.add_handler(cmd_def.commandCreated, command_created)
    panel = ui_util.find_panel(ui, PANEL)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(cmd_def)
    event = app.registerCustomEvent(SETTLED_EVENT_ID)
    _handlers.append((event, futil.add_handler(event, _on_settled, local_handlers=[])))


def stop():
    _cancel_timer()
    for event, handler in _handlers:
        try:
            event.remove(handler)
        except Exception:
            pass
    _handlers.clear()
    try:
        app.unregisterCustomEvent(SETTLED_EVENT_ID)
    except Exception:
        pass
    panel = ui_util.find_panel(ui, PANEL)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


# --------------------------------------------------------------------------- helpers

def _edges(inputs) -> list:
    """The picked edges as they are now; [] if any isn't a valid edge (Fusion
    can hand back a stale entity for a moment after a pick is removed)."""
    sel = inputs.itemById('edges')
    edges = [adsk.fusion.BRepEdge.cast(sel.selection(i).entity)
             for i in range(sel.selectionCount)]
    if not edges or any(e is None or not e.isValid for e in edges):
        return []
    return edges


def _datum(inputs) -> str:
    return wave_ui._selected_key(inputs, 'datum', DATUM_LABELS, cf.DATUM_OUTER)


def _flange_issues(inputs) -> list:
    issues = []
    if inputs.itemById('height').value <= 0:
        issues.append('The flange height must be more than 0.')
    angle = inputs.itemById('angle').value
    if not 0 < angle <= math.pi:
        issues.append('The flange angle must be more than 0 and at most 180&deg;.')
    return issues


def _measure_edge(edge):
    return (edge.length, flange_ops.rule_values(edge.body), flange_ops.edge_frame(edge))


def _measure_picks(inputs):
    """Measure newly picked edges; forget removed ones. Only on selection changes."""
    sel = inputs.itemById('edges')
    known, keep = _state['picks'], {}
    for i in range(sel.selectionCount):
        selection = sel.selection(i)
        key = wave_ui._pick_key(selection)
        entry = known.get(key)
        if entry is None:
            try:
                entry = _measure_edge(adsk.fusion.BRepEdge.cast(selection.entity))
            except Exception as ex:
                entry = ex
            if _state['shown']:
                _state['unconfirmed'].add(key)
        keep[key] = entry
    _state['picks'] = keep
    _state['unconfirmed'] &= set(keep)


def _confirm_picks(inputs) -> bool:
    """Measure unconfirmed picks again; only with no preview in the model.
    Returns whether any measurement changed."""
    if not _state['unconfirmed']:
        return False
    sel = inputs.itemById('edges')
    changed = False
    for i in range(sel.selectionCount):
        selection = sel.selection(i)
        key = wave_ui._pick_key(selection)
        if key not in _state['unconfirmed']:
            continue
        try:
            entry = _measure_edge(adsk.fusion.BRepEdge.cast(selection.entity))
        except Exception as ex:
            entry = ex
        old = _state['picks'].get(key)
        if isinstance(entry, Exception) or isinstance(old, Exception) or old is None \
                or abs(entry[0] - old[0]) > 1e-6 or entry[2] != old[2]:
            changed = True
        _state['picks'][key] = entry
    _state['unconfirmed'].clear()
    return changed


def _predict(inputs):
    """([BendInfo] as the flange will make them, errors), from the measured picks."""
    picks = list(_state['picks'].values())
    issues = _flange_issues(inputs)
    if not picks or issues:
        return [], issues
    errors = [f'Edge {i}: {p}' for i, p in enumerate(picks, 1) if isinstance(p, Exception)]
    if errors:
        return [], errors
    lengths = [p[0] for p in picks]
    rule = picks[0][1]
    height, angle, datum = (inputs.itemById('height').value, inputs.itemById('angle').value,
                            _datum(inputs))
    low = cf.min_flange_height(rule['thickness'], rule['bendRadius'], angle, datum)
    if height < low - 1e-9:
        return [], [f'Height: at least {wave_ui._fmt(low)} for a wave bend (the bend takes '
                    f'{wave_ui._fmt(low - rule["thickness"])} of it, plus 1 T of flat '
                    f'flange).']
    return flange_ops.predict(lengths, rule, height, angle, datum), []


def _flange_ok(inputs) -> bool:
    """Enough to build the bare flange: measured edges and a sane height and angle."""
    picks = list(_state['picks'].values())
    return (bool(picks) and not any(isinstance(p, Exception) for p in picks)
            and not _flange_issues(inputs))


def _flipped(inputs) -> bool:
    return inputs.itemById('flange_flip').isDirectionFlipped


def _place_manipulators(inputs):
    """Put the height, angle and direction manipulators on the first picked edge;
    hide those inputs until there is one (an unplaced manipulator sits at the origin)."""
    names = ('height', 'angle', 'flange_flip')
    frame = next((p[2] for p in _state['picks'].values() if not isinstance(p, Exception)),
                 None)
    for name in names:
        inputs.itemById(name).isVisible = frame is not None
    if frame is None:
        return
    P, V = adsk.core.Point3D.create, adsk.core.Vector3D.create
    mid, out, up = P(*frame[0]), V(*frame[1]), V(*frame[2])
    side = up.copy()
    if _flipped(inputs):
        side.scaleBy(-1)
    a = inputs.itemById('angle').value
    toward = V(out.x * math.cos(a) + side.x * math.sin(a),
               out.y * math.cos(a) + side.y * math.sin(a),
               out.z * math.cos(a) + side.z * math.sin(a))
    inputs.itemById('angle').setManipulator(mid, out, side)
    inputs.itemById('height').setManipulator(mid, toward)
    inputs.itemById('flange_flip').setManipulator(mid, up)


def _cancel_timer():
    timer = _state['timer']
    if timer is not None:
        timer.cancel()
    _state['timer'] = None


def _changed(inputs, changed_id):
    """An input changed: preview just the flange now, and the cuts once it settles."""
    _cancel_timer()
    _state['seq'] += 1
    if changed_id == 'preview':
        _state['full'] = True   # ticking Preview shows the cuts at once
        return
    _state['full'] = False
    if inputs.itemById('preview').value:
        seq = _state['seq']
        timer = threading.Timer(SETTLE_SECONDS, app.fireCustomEvent,
                                [SETTLED_EVENT_ID, str(seq)])
        timer.daemon = True
        _state['timer'] = timer
        timer.start()


def _on_settled(args: adsk.core.CustomEventArgs):
    """No input changed for SETTLE_SECONDS: preview the cuts too."""
    try:
        cmd = _state['cmd']
        if (cmd is None or _state['held']
                or args.additionalInfo != str(_state['seq'])):
            return
        if not cmd.commandInputs.itemById('preview').value:
            return
        _state['full'] = True
        cmd.doExecutePreview()
    except Exception:
        futil.handle_error('Wave Bend Flange settled')


def _refresh(inputs):
    infos, errors = _predict(inputs)
    wave_ui.show_info(inputs, infos, errors, empty=PROMPT, note=ESTIMATE_NOTE)


def _value_input(inputs, name) -> adsk.core.ValueInput:
    """The input's expression, so the flange's parameter keeps what was typed."""
    return adsk.core.ValueInput.createByString(inputs.itemById(name).expression)


def _run(inputs, group: bool = True) -> list:
    """Build the flange and cut its bends. Returns error messages."""
    design = adsk.fusion.Design.cast(app.activeProduct)
    edges = _edges(inputs)
    if not edges:
        return ['The picked edges could not be read; pick them again.']
    try:
        _, refs = flange_ops.flange_with_bends(
            edges, _value_input(inputs, 'height'), _value_input(inputs, 'angle'),
            _flipped(inputs), _datum(inputs))
    except Exception as ex:
        return [f'Flange: {ex}']
    if not refs:
        return ['The flange made no bends to cut.']
    params = wave_ui.read_params(inputs)
    return apply_to_bends(design, refs, params, flip=inputs.itemById('flip').value,
                          group=group,
                          pattern_label=wave_ui.PATTERN_LABELS.get(params.pattern, ''))


# --------------------------------------------------------------------------- events

def command_created(args: adsk.core.CommandCreatedEventArgs):
    _state.update(defaults_applied=False, picks={}, cmd=None, full=False, held=False,
                  shown=False, unconfirmed=set())
    _cancel_timer()
    cmd = args.command
    inputs = cmd.commandInputs
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        ui.messageBox('Wave Bend Flange needs an active Fusion design.')
        return
    units = design.unitsManager.defaultLengthUnits

    edges = inputs.addSelectionInput('edges', 'Edges', PROMPT)
    edges.addSelectionFilter('LinearEdges')
    edges.setSelectionLimits(1, 0)
    edges.tooltip = 'Straight outside edges of one sheet metal body.'

    height = inputs.addDistanceValueCommandInput(
        'height', 'Height', adsk.core.ValueInput.createByReal(DEFAULT_HEIGHT))
    height.minimumValue = 0.0
    height.isMinimumValueInclusive = False
    height.tooltip = 'Flange height, measured from the height datum. Drag the arrow to set it.'
    angle = inputs.addAngleValueCommandInput('angle', 'Flange angle',
                                             adsk.core.ValueInput.createByString('90 deg'))
    # No minimumValue/maximumValue: in Fusion 2707 setting minimumValue = 0
    # fails ("greater than maximum value") even after maximumValue = pi.
    # _flange_issues rejects angles outside (0, 180] instead.
    angle.tooltip = 'Bend angle of the flange. Drag the arc to set it.'
    direction = inputs.addDirectionCommandInput('flange_flip', 'Flip flange direction')
    direction.tooltip = 'Which side of the sheet the flange goes to. Click the arrow to flip.'

    datum = inputs.addDropDownCommandInput('datum', 'Height datum',
                                           adsk.core.DropDownStyles.TextListDropDownStyle)
    for key, label in DATUM_LABELS.items():
        datum.listItems.add(label, key == cf.DATUM_OUTER)
    datum.tooltip = 'Where the flange height is measured from.'

    wave_ui.add_param_inputs(inputs, units, preview=True, preview_default=False, empty=PROMPT)
    inputs.itemById('preview').tooltip = (
        'Preview the wave bend cuts as well (slow). The flange itself always previews; '
        f'the cuts follow once the inputs have been still for {SETTLE_SECONDS:g} s.')
    _place_manipulators(inputs)
    _state['cmd'] = cmd
    flip = inputs.itemById('flip')
    flip.tooltip = ('Off: the sheet the flange is added to stays still while each bend is '
                    'cut. On: the new flange does.')

    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.executePreview, command_preview, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_input, local_handlers=local_handlers)
    futil.add_handler(cmd.preSelect, command_pre_select, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)
    futil.add_handler(cmd.keyDown, command_key_down, local_handlers=local_handlers)
    futil.add_handler(cmd.keyUp, command_key_up, local_handlers=local_handlers)


def _is_hold_key(args) -> bool:
    return any(args.keyCode == getattr(adsk.core.KeyCodes, name, None) for name in HOLD_KEYS)


def command_key_down(args: adsk.core.KeyboardEventArgs):
    """Ctrl (Cmd) down: hide the preview, so the picked edges show and can be removed."""
    try:
        if not _is_hold_key(args) or _state['held']:
            return
        _state['held'] = True
        _cancel_timer()
        _state['full'] = False
        if _state['cmd'] is not None:
            _state['cmd'].doExecutePreview()
    except Exception:
        futil.handle_error('Wave Bend Flange keyDown')


def command_key_up(args: adsk.core.KeyboardEventArgs):
    """Ctrl (Cmd) up: the flange previews again, the cuts once settled."""
    try:
        if not _is_hold_key(args) or not _state['held']:
            return
        _state['held'] = False
        cmd = _state['cmd']
        if cmd is not None:
            _changed(cmd.commandInputs, 'key')
            cmd.doExecutePreview()
    except Exception:
        futil.handle_error('Wave Bend Flange keyUp')


def command_pre_select(args: adsk.core.SelectionEventArgs):
    edge = adsk.fusion.BRepEdge.cast(args.selection.entity)
    if not flange_ops.is_flange_edge(edge):
        args.isSelectable = False
        return
    # Fusion flanges edges of one body at a time.
    try:
        sel = args.activeInput and adsk.core.SelectionCommandInput.cast(args.activeInput)
        if sel and sel.selectionCount and sel.selection(0).entity.body != edge.body:
            args.isSelectable = False
    except Exception:
        pass


def command_input_changed(args: adsk.core.InputChangedEventArgs):
    inputs = args.inputs
    changed = args.input
    try:
        if changed.id == 'edges':
            _measure_picks(inputs)
        if changed.id in FRAME_INPUTS:
            _place_manipulators(inputs)
        _changed(inputs, changed.id)
        infos, _ = _predict(inputs)
        if not infos:
            _state['defaults_applied'] = False
        elif changed.id in ('reset', 'pattern') or not _state['defaults_applied']:
            wave_ui.apply_recommended(inputs, infos)
            _state['defaults_applied'] = True
        if changed.id in ('shape', 'pattern'):
            wave_ui.update_visibility(inputs)
        _refresh(inputs)
    except Exception:
        futil.handle_error('Wave Bend Flange inputChanged')


def command_validate_input(args: adsk.core.ValidateInputsEventArgs):
    try:
        if _state['unconfirmed'] and _flange_ok(args.inputs):
            # Let the preview run, which measures them on the clean model;
            # Fusion validates again soon after. (OK re-checks the real bends.)
            args.areInputsValid = True
            return
        infos, errors = _predict(args.inputs)
        args.areInputsValid = wave_ui.all_valid(args.inputs, infos, errors)
    except Exception:
        args.areInputsValid = False
        futil.handle_error('Wave Bend Flange validateInputs')


def command_preview(args: adsk.core.CommandEventArgs):
    """The bare flange; with Preview checked and the inputs settled, the cuts too."""
    inputs = args.command.commandInputs
    _state['shown'] = False      # Fusion has taken the last preview out
    if _confirm_picks(inputs):
        _place_manipulators(inputs)
        _refresh(inputs)
    if _state['held'] or not _flange_ok(inputs) or not _edges(inputs):
        return
    args.isValidResult = False   # execute redoes the work
    _state['shown'] = True
    infos, errors = _predict(inputs)
    cut = (inputs.itemById('preview').value and _state['full']
           and wave_ui.all_valid(inputs, infos, errors))
    try:
        if cut:
            # As in Wave Bend: no timeline groups in a preview.
            errors = _run(inputs, group=False)
        else:
            flange_ops.create_flange(_edges(inputs), _value_input(inputs, 'height'),
                                     _value_input(inputs, 'angle'), _flipped(inputs),
                                     _datum(inputs))
            errors = []
        if errors:
            futil.log('Wave Bend Flange preview: ' + '; '.join(errors))
    except Exception as ex:
        futil.log(f'Wave Bend Flange preview: {ex}')


def command_execute(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    try:
        errors = _run(inputs)
        if errors:
            # Fail the whole command: no flange is kept without its wave bends.
            args.executeFailed = True
            args.executeFailedMessage = ('Wave bend flange could not be created:\n'
                                         + '\n'.join(errors))
    except Exception:
        args.executeFailed = True
        futil.handle_error('Wave Bend Flange execute', show_message_box=True)


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    local_handlers = []
    _cancel_timer()
    _state.update(picks={}, cmd=None, full=False, held=False, shown=False,
                  unconfirmed=set())
