"""Edit Wave Bend: change an existing wave bend's pattern and settings in place.

Ways in:
* right-click any of a wave bend's features (timeline or browser), its
  timeline group, or a face of its bend, and choose Edit Wave Bend;
* or start Edit Wave Bend from the toolbar and pick the wave bend the same
  way (canvas, timeline, browser), or choose it from the list.

The rest of the dialog is the Wave Bend dialog. Every wave bend's bend is
measured when the dialog opens, as it is just before the wave bend (timeline
rolled back and restored), for both stationary sides: rolling the timeline
later, while a pick is in the selection box, drops the pick.

The chosen wave bend is highlighted from executePreview, the only place
temporary graphics survive (Fusion undoes what inputChanged adds). The
preview draws nothing else: rebuilding the cut there would delete and
rebuild it inside Fusion's preview transaction. OK redraws the wave bend
through the re-solve code: the same Unfold, Sketch and Refold are kept and
the cut is rebuilt in its timeline slot, so features after it keep their
references.
"""

import os
import traceback

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...core import picking as cp
from ...fusion_ops import picking, records, resolve_ops, ui_util
from ..waveBend import entry as wave_ui

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_editWave'
CMD_NAME = 'Edit Wave Bend'
CMD_DESCRIPTION = ('Change the pattern and settings of an existing wave bend in place. '
                   'Its timeline features are kept, so later features stay attached. '
                   'Also on the right-click menu of a wave bend.')
ICON_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'waveBend', 'resources', '')

PROMPT = ('Pick a wave bend: a face of its bend, any of its features in the timeline '
          'or browser, or choose it from the list.')
NO_WAVES = 'No wave bends in this design (before the timeline marker).'
# First list item, selected while no wave bend is chosen; wave bend i is item i + 1.
NONE_LABEL = '-'

local_handlers = []
_handlers = []          # (event, handler) pairs on application events, removed on stop

# The open dialog: the wave bends (picking.WaveIndex), the chosen one's
# wave_id, and each measured wave bend's bend by wave_id: {flip: BendInfo or
# Exception}, or an Exception when it couldn't be measured.
_state = {'index': None, 'chosen': None, 'measured': {}, 'busy': False}
# Wave bend under the last right-click, opened by the next Edit Wave Bend.
_pending = {'wave_id': None}
_highlight = picking.Highlight()


def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_DESCRIPTION,
                                                            ICON_FOLDER)
    futil.add_handler(cmd_def.commandCreated, command_created)
    panel = ui_util.find_panel(ui)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(cmd_def)
    handler = futil.add_handler(ui.markingMenuDisplaying, _on_marking_menu, local_handlers=[])
    _handlers.append((ui.markingMenuDisplaying, handler))


def stop():
    for event, handler in _handlers:
        try:
            event.remove(handler)
        except Exception:
            pass
    _handlers.clear()
    _highlight.clear()
    panel = ui_util.find_panel(ui)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


# --------------------------------------------------------------------------- right-click

def _on_marking_menu(args: adsk.core.MarkingMenuEventArgs):
    """Show Edit Wave Bend on the right-click menu of anything that is part of
    a wave bend, and remember which one."""
    try:
        controls = args.linearMarkingMenu.controls
        control = controls.itemById(CMD_ID)
        wb = None
        design = adsk.fusion.Design.cast(app.activeProduct)
        entities = list(args.selectedEntities or [])
        if design is not None and entities:
            index = picking.WaveIndex(resolve_ops.active_wave_bends(design))
            if index.waves:
                for entity in entities:
                    wb = index.find(entity)
                    if wb:
                        break
            if config.DEBUG:
                futil.log('Edit Wave Bend menu: ' + ', '.join(e.objectType for e in entities)
                          + (f' -> {wb.name}' if wb else ' -> no wave bend'))
        _pending['wave_id'] = wb.record.wave_id if wb else None
        if wb is None:
            if control:
                control.isVisible = False
            return
        if control is None:
            cmd_def = ui.commandDefinitions.itemById(CMD_ID)
            if cmd_def is None:
                return
            controls.addSeparator()
            control = controls.addCommand(cmd_def)
        control.isVisible = True
    except Exception:
        futil.handle_error('Edit Wave Bend menu')


# --------------------------------------------------------------------------- helpers

def _labels(waves):
    patterns = [wave_ui.PATTERN_LABELS.get(wb.record.params.pattern, wb.record.params.pattern)
                for wb in waves]
    return cp.list_labels([wb.name for wb in waves], patterns,
                          [wb.timeline_index for wb in waves])


def _waves():
    index = _state['index']
    return index.waves if index else []


def _chosen():
    wave_id = _state['chosen']
    return next((wb for wb in _waves() if wb.record.wave_id == wave_id), None)


def _bend(inputs):
    """([BendInfo], errors) for the chosen wave bend and stationary side."""
    wb = _chosen()
    if wb is None:
        return [], []
    measured = _state['measured'].get(wb.record.wave_id)
    if measured is None:
        return [], []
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


def _load(inputs, wb):
    """Fill the dialog with the wave bend's stored settings."""
    record = wb.record
    _select(inputs.itemById('pattern'), record.params.pattern, wave_ui.PATTERN_LABELS)
    _select(inputs.itemById('shape'), record.params.shape, wave_ui.SHAPE_LABELS)
    inputs.itemById('flip').value = record.flip
    wave_ui.write_params(inputs, record.params)


def _refresh(inputs):
    infos, errors = _bend(inputs)
    empty = PROMPT if _waves() else NO_WAVES
    wave_ui.show_info(inputs, infos, errors, empty=empty)


def _measure_all(design, waves):
    """Measure every wave bend's bend (rolls the timeline back and restores it)."""
    with resolve_ops.keep_marker(design):
        for wb in waves:
            try:
                _state['measured'][wb.record.wave_id] = resolve_ops.measure_for_edit(design, wb)
            except Exception as ex:
                futil.log(f'Edit Wave Bend: {wb.name} not measured\n{traceback.format_exc()}')
                _state['measured'][wb.record.wave_id] = ex


def _choose(inputs, wb, picked=False):
    """Make wb the wave bend being edited (the preview highlights it).

    The selection box always shows the choice: unless wb was picked there,
    its Unfold is put in it, so clearing the box means nothing is chosen.
    """
    _state['busy'] = True
    try:
        _state['chosen'] = wb.record.wave_id
        dropdown = inputs.itemById('wave')
        item = dropdown.listItems.item(_waves().index(wb) + 1)
        if not item.isSelected:
            item.isSelected = True
        if not picked:
            sel = inputs.itemById('pick')
            sel.clearSelection()
            try:
                sel.addSelection(wb.unfold)
            except Exception:
                futil.log(f'Edit Wave Bend: could not show {wb.name} in the selection box\n'
                          f'{traceback.format_exc()}')
        _load(inputs, wb)
    finally:
        _state['busy'] = False


def _unchoose(inputs):
    """Nothing chosen: no highlight, OK disabled, the list shows '-', the box is empty."""
    _state['busy'] = True
    try:
        _state['chosen'] = None
        none = inputs.itemById('wave').listItems.item(0)
        if not none.isSelected:
            none.isSelected = True
        sel = inputs.itemById('pick')
        if sel.selectionCount:
            sel.clearSelection()
    finally:
        _state['busy'] = False


def _initial_choice(index):
    """The wave bend to open on: right-clicked, else selected, else the only one."""
    wave_id, _pending['wave_id'] = _pending['wave_id'], None
    wb = next((w for w in index.waves if w.record.wave_id == wave_id), None) if wave_id else None
    if wb is None:
        try:
            for i in range(ui.activeSelections.count):
                wb = index.find(ui.activeSelections.item(i).entity)
                if wb:
                    break
        except Exception:
            wb = None
    if wb is None and len(index.waves) == 1:
        wb = index.waves[0]
    return wb


# --------------------------------------------------------------------------- events

def command_created(args: adsk.core.CommandCreatedEventArgs):
    cmd = args.command
    inputs = cmd.commandInputs
    _state.update(index=None, chosen=None, measured={}, busy=False)
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        ui.messageBox('Edit Wave Bend needs an active Fusion design.')
        return
    picking.clear_stale_highlights(design)

    index = picking.WaveIndex(resolve_ops.active_wave_bends(design))
    first = _initial_choice(index)

    pick = inputs.addSelectionInput('pick', 'Wave bend', PROMPT)
    for f in ('CylindricalFaces', 'Features', 'Sketches'):
        pick.addSelectionFilter(f)
    pick.setSelectionLimits(0, 1)
    pick.tooltip = ('Click a face of the bend, or a wave bend feature in the timeline or '
                    'browser.')

    wave = inputs.addDropDownCommandInput('wave', 'From list',
                                          adsk.core.DropDownStyles.TextListDropDownStyle)
    wave.listItems.add(NONE_LABEL, True)
    for label in _labels(index.waves):
        wave.listItems.add(label, False)
    wave.tooltip = 'The wave bends in this design, by timeline group, in timeline order.'
    wave_ui.add_param_inputs(inputs, design.unitsManager.defaultLengthUnits, preview=False)

    _state['index'] = index
    _measure_all(design, index.waves)
    if not index.waves:
        pick.isEnabled = False
        wave.isEnabled = False
    elif first is not None:
        _choose(inputs, first)
    _refresh(inputs)

    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_input, local_handlers=local_handlers)
    futil.add_handler(cmd.executePreview, command_preview, local_handlers=local_handlers)
    futil.add_handler(cmd.preSelect, command_pre_select, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)


def command_pre_select(args: adsk.core.SelectionEventArgs):
    try:
        index = _state['index']
        sel = args.selection
        args.isSelectable = bool(index) and index.index(sel.entity, sel.point) is not None
    except Exception:
        args.isSelectable = False


def command_input_changed(args: adsk.core.InputChangedEventArgs):
    inputs = args.inputs
    changed = args.input
    try:
        if _state['busy'] or not _waves():
            return
        if changed.id == 'pick':
            sel = inputs.itemById('pick')
            if sel.selectionCount:
                selection = sel.selection(0)
                wb = _state['index'].find(selection.entity, selection.point)
                if wb is not None and wb.record.wave_id != _state['chosen']:
                    _choose(inputs, wb, picked=True)
            else:
                _unchoose(inputs)
        elif changed.id == 'wave':
            item = inputs.itemById('wave').selectedItem
            if item is None or item.index == 0:
                if _state['chosen'] is not None:
                    _unchoose(inputs)
            else:
                wb = _waves()[item.index - 1]
                if wb.record.wave_id != _state['chosen']:
                    _choose(inputs, wb)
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


def command_preview(args: adsk.core.CommandEventArgs):
    """Highlight the chosen wave bend; Fusion removes it before the next preview."""
    args.isValidResult = False   # OK runs execute, which does the edit
    try:
        wb = _chosen()
        if wb is not None:
            _highlight.show(wb, _state['index'].fingerprint(wb))
    except Exception:
        futil.log(f'Edit Wave Bend: highlight failed\n{traceback.format_exc()}')


def _rename_group(wb, params):
    try:
        group = wb.group
        if group is None:
            return
        name = cp.renamed_group(group.name, wave_ui.PATTERN_LABELS.get(params.pattern, ''))
        if name:
            group.name = name
    except Exception:
        futil.log(f'Edit Wave Bend: group not renamed\n{traceback.format_exc()}')


def command_execute(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    _highlight.clear()
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        chosen = _chosen()
        if chosen is None:
            args.executeFailed = True
            args.executeFailedMessage = 'No wave bend chosen.'
            return
        # Find it again: the features may have been re-evaluated since the dialog opened.
        wb = next((w for w in records.find_wave_bends(design)
                   if w.record.wave_id == chosen.record.wave_id), chosen)
        params = wave_ui.read_params(inputs)
        result = resolve_ops.edit_one(design, wb, params, inputs.itemById('flip').value)
        futil.log(f'Edit Wave Bend: {result.line()}')
        if result.status == resolve_ops.STATUS_FAILED:
            args.executeFailed = True
            args.executeFailedMessage = f'The wave bend could not be changed: {result.reason}'
            return
        _rename_group(wb, params)
    except Exception:
        args.executeFailed = True
        futil.handle_error('Edit Wave Bend execute', show_message_box=True)


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    local_handlers = []
    _highlight.clear()
    _state.update(index=None, chosen=None, measured={}, busy=False)
