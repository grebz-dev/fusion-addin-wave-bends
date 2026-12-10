"""Edit Wave Bend: change an existing wave bend's pattern and settings in place.

The dialog is the Wave Bend dialog with a wave bend list in place of the bend
selection. Each wave bend's bend is measured once, as it is just before the
wave bend (timeline rolled back and restored), for both stationary sides. OK
redraws the wave bend through the re-solve code: the same Unfold, Sketch and
Refold are kept and the cut is rebuilt in its timeline slot, so features after
it keep their references. There is no preview: it would delete and rebuild the
cut inside Fusion's preview transaction.
"""

import os
import traceback

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...fusion_ops import records, resolve_ops, ui_util
from ..waveBend import entry as wave_ui

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_editWave'
CMD_NAME = 'Edit Wave Bend'
CMD_DESCRIPTION = ('Change the pattern and settings of an existing wave bend in place. '
                   'Its timeline features are kept, so later features stay attached.')
ICON_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'waveBend', 'resources', '')

local_handlers = []

# The wave bends listed in the open dialog, and each one's measured bend:
# {flip: BendInfo or Exception}, or an Exception when it couldn't be measured.
_state = {'waves': [], 'measured': []}


def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_DESCRIPTION,
                                                            ICON_FOLDER)
    futil.add_handler(cmd_def.commandCreated, command_created)
    panel = ui_util.find_panel(ui)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(cmd_def)


def stop():
    panel = ui_util.find_panel(ui)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


# --------------------------------------------------------------------------- helpers

def _label(i: int, wb: records.WaveBendFeatures) -> str:
    pattern = wb.record.params.pattern
    return f'Wave Bend {i}: {wave_ui.PATTERN_LABELS.get(pattern, pattern)}'


def _index(inputs) -> int:
    item = inputs.itemById('wave').selectedItem
    return item.index if item else 0


def _bend(inputs):
    """([BendInfo], errors) for the chosen wave bend and stationary side."""
    if not _state['waves']:
        return [], []
    measured = _state['measured'][_index(inputs)]
    if isinstance(measured, Exception):
        return [], [f'This wave bend could not be measured: {measured}']
    info = measured[inputs.itemById('flip').value]
    if isinstance(info, Exception):
        return [], [f'The other side of this bend could not be measured: {info}']
    return [info], []


def _select(dropdown, key, labels):
    label = labels.get(key)
    for item in dropdown.listItems:
        if item.name == label:
            item.isSelected = True


def _load(inputs):
    """Fill the dialog with the chosen wave bend's stored settings."""
    record = _state['waves'][_index(inputs)].record
    _select(inputs.itemById('pattern'), record.params.pattern, wave_ui.PATTERN_LABELS)
    _select(inputs.itemById('shape'), record.params.shape, wave_ui.SHAPE_LABELS)
    inputs.itemById('flip').value = record.flip
    wave_ui.write_params(inputs, record.params)


def _refresh(inputs):
    infos, errors = _bend(inputs)
    wave_ui.show_info(inputs, infos, errors, empty='No wave bends in this design.')


def _measure_all(design, waves):
    measured = []
    with resolve_ops.keep_marker(design):
        for wb in waves:
            try:
                measured.append(resolve_ops.measure_for_edit(design, wb))
            except Exception as ex:
                futil.log(f'Edit Wave Bend: {wb.name} not measured\n{traceback.format_exc()}')
                measured.append(ex)
    return measured


# --------------------------------------------------------------------------- events

def command_created(args: adsk.core.CommandCreatedEventArgs):
    cmd = args.command
    inputs = cmd.commandInputs
    _state['waves'], _state['measured'] = [], []
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        ui.messageBox('Edit Wave Bend needs an active Fusion design.')
        return

    waves = resolve_ops.active_wave_bends(design)
    wave = inputs.addDropDownCommandInput('wave', 'Wave bend',
                                          adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, wb in enumerate(waves, 1):
        wave.listItems.add(_label(i, wb), i == 1)
    wave.tooltip = 'The wave bend to change, in timeline order.'
    wave_ui.add_param_inputs(inputs, design.unitsManager.defaultLengthUnits, preview=False)

    if waves:
        _state['waves'], _state['measured'] = waves, _measure_all(design, waves)
        _load(inputs)
    else:
        wave.isEnabled = False
    _refresh(inputs)

    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_input, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)


def command_input_changed(args: adsk.core.InputChangedEventArgs):
    inputs = args.inputs
    changed = args.input
    try:
        if not _state['waves']:
            return
        if changed.id == 'wave':
            _load(inputs)
        elif changed.id in ('reset', 'pattern'):
            infos, _ = _bend(inputs)
            if infos:
                wave_ui.apply_recommended(inputs, infos)
        if changed.id in ('shape', 'pattern'):
            wave_ui.update_visibility(inputs)
        _refresh(inputs)
    except Exception:
        futil.handle_error('Edit Wave Bend inputChanged')


def command_validate_input(args: adsk.core.ValidateInputsEventArgs):
    try:
        infos, errors = _bend(args.inputs)
        args.areInputsValid = wave_ui.all_valid(args.inputs, infos, errors)
    except Exception:
        args.areInputsValid = False
        futil.handle_error('Edit Wave Bend validateInputs')


def command_execute(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        chosen = _state['waves'][_index(inputs)]
        # Find it again: the features may have been re-evaluated since the dialog opened.
        wb = next((w for w in records.find_wave_bends(design)
                   if w.record.wave_id == chosen.record.wave_id), chosen)
        result = resolve_ops.edit_one(design, wb, wave_ui.read_params(inputs),
                                      inputs.itemById('flip').value)
        futil.log(f'Edit Wave Bend: {result.line()}')
        if result.status == resolve_ops.STATUS_FAILED:
            args.executeFailed = True
            args.executeFailedMessage = f'The wave bend could not be changed: {result.reason}'
    except Exception:
        args.executeFailed = True
        futil.handle_error('Edit Wave Bend execute', show_message_box=True)


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    local_handlers = []
    _state['waves'], _state['measured'] = [], []
