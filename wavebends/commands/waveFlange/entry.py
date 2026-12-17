"""Wave Bend Flange: add an edge flange with a wave bend already in its bend.

Sheet Metal > Create. Pick straight edges of one sheet metal body, set the
flange (height, angle, direction, height datum) and the wave bend options,
which are the Wave Bend dialog's own (waveBend.entry.add_param_inputs).

Preview is off by default: a flange over several edges, plus an unfold, cut
and refold per bend, takes a while to compute. While it is off, the dialog
checks the wave bend settings against each bend as the flange will make it
(core.flange.predict_flange_bend: rule thickness, radius and K, the angle,
the edge length). OK builds the flange, measures the real bends and cuts
them through the same code as Wave Bend, so Edit Wave Bend and Re-solve work
on the result. If any bend can't be cut, nothing is kept.

The sheet the flange is added to stays stationary while each bend is cut;
"Flip stationary side" keeps the new flange still instead.
"""

import math
import os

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

local_handlers = []
# defaults_applied: whether recommended values have been applied for the
# current edges. picks: each picked edge, measured once when it is picked,
# by pick point: (length, sheet metal rule values) or an Exception. While a
# preview is shown the previewed flange has consumed the picked edges, and
# Fusion still runs inputChanged and validateInputs then, so they never
# read the edges themselves.
_state = {'defaults_applied': False, 'picks': {}}


def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_DESCRIPTION,
                                                            ICON_FOLDER)
    futil.add_handler(cmd_def.commandCreated, command_created)
    panel = ui_util.find_panel(ui, PANEL)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(cmd_def)


def stop():
    panel = ui_util.find_panel(ui, PANEL)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


# --------------------------------------------------------------------------- helpers

def _edges(inputs) -> list:
    sel = inputs.itemById('edges')
    return [adsk.fusion.BRepEdge.cast(sel.selection(i).entity)
            for i in range(sel.selectionCount)]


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
                edge = adsk.fusion.BRepEdge.cast(selection.entity)
                entry = (edge.length, flange_ops.rule_values(edge.body))
            except Exception as ex:
                entry = ex
        keep[key] = entry
    _state['picks'] = keep


def _predict(inputs):
    """([BendInfo] as the flange will make them, errors), from the measured picks."""
    picks = list(_state['picks'].values())
    issues = _flange_issues(inputs)
    if not picks or issues:
        return [], issues
    errors = [f'Edge {i}: {p}' for i, p in enumerate(picks, 1) if isinstance(p, Exception)]
    if errors:
        return [], errors
    lengths = [length for length, _ in picks]
    rule = picks[0][1]
    height, angle, datum = (inputs.itemById('height').value, inputs.itemById('angle').value,
                            _datum(inputs))
    low = cf.min_flange_height(rule['thickness'], rule['bendRadius'], angle, datum)
    if height < low - 1e-9:
        return [], [f'Height: at least {wave_ui._fmt(low)} for a wave bend (the bend takes '
                    f'{wave_ui._fmt(low - rule["thickness"])} of it, plus 1 T of flat '
                    f'flange).']
    return flange_ops.predict(lengths, rule, height, angle, datum), []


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
    try:
        _, refs = flange_ops.flange_with_bends(
            edges, _value_input(inputs, 'height'), _value_input(inputs, 'angle'),
            inputs.itemById('flange_flip').value, _datum(inputs))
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
    _state['defaults_applied'] = False
    _state['picks'] = {}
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

    height = inputs.addValueInput('height', 'Height', units,
                                  adsk.core.ValueInput.createByReal(DEFAULT_HEIGHT))
    height.tooltip = 'Flange height, measured from the height datum.'
    angle = inputs.addValueInput('angle', 'Flange angle', 'deg',
                                 adsk.core.ValueInput.createByString('90 deg'))
    angle.tooltip = 'Bend angle of the flange.'
    inputs.addBoolValueInput('flange_flip', 'Flip flange direction', True, '', False)
    datum = inputs.addDropDownCommandInput('datum', 'Height datum',
                                           adsk.core.DropDownStyles.TextListDropDownStyle)
    for key, label in DATUM_LABELS.items():
        datum.listItems.add(label, key == cf.DATUM_OUTER)
    datum.tooltip = 'Where the flange height is measured from.'

    wave_ui.add_param_inputs(inputs, units, preview=True, preview_default=False, empty=PROMPT)
    flip = inputs.itemById('flip')
    flip.tooltip = ('Off: the sheet the flange is added to stays still while each bend is '
                    'cut. On: the new flange does.')

    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.executePreview, command_preview, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_input, local_handlers=local_handlers)
    futil.add_handler(cmd.preSelect, command_pre_select, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)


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
        infos, errors = _predict(args.inputs)
        args.areInputsValid = wave_ui.all_valid(args.inputs, infos, errors)
    except Exception:
        args.areInputsValid = False
        futil.handle_error('Wave Bend Flange validateInputs')


def command_preview(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    if not inputs.itemById('preview').value:
        return
    infos, errors = _predict(inputs)
    if not wave_ui.all_valid(inputs, infos, errors):
        return
    try:
        # As in Wave Bend: no timeline groups in a preview, and execute redoes the work.
        errors = _run(inputs, group=False)
        args.isValidResult = False
        if errors:
            futil.log('Wave Bend Flange preview: ' + '; '.join(errors))
    except Exception:
        futil.handle_error('Wave Bend Flange preview')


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
    _state['picks'] = {}
