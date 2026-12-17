"""Wave Bend command: select bends, set slot parameters, cut relief slots."""

import math
import os
import traceback

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...core import (SHAPE_OBROUND, SHAPE_RECTANGLE, WaveBendParams, bend_allowance,
                     compute_limits, merge_limits, recommended_params, slot_count, validate,
                     PATTERN_SLOTS, PATTERN_SMILE_ARC, PATTERN_SMILE_TRAPEZOID,
                     PATTERN_OFFSET_SLITS, SLIT_PATTERNS, Range, slit_fields, slit_limits,
                     strap_width, strap_angle)
from ...fusion_ops import bend_analysis as ba
from ...fusion_ops import picking, resolve_ops, ui_util
from ...fusion_ops.wave_cut import BendRef, apply_to_bends

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_waveBend'
CMD_NAME = 'Wave Bend'
CMD_DESCRIPTION = ('Cut relief slots or bend-inducing slits (smiles, offset slits) '
                   'along sheet metal bends so they can be bent by hand.')
IS_PROMOTED = False

ICON_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', '')

SHAPE_LABELS = {SHAPE_OBROUND: 'Obround', SHAPE_RECTANGLE: 'Rectangle'}
PATTERN_LABELS = {
    PATTERN_SLOTS: 'Slots',
    PATTERN_SMILE_TRAPEZOID: 'Smile (trapezoid)',
    PATTERN_SMILE_ARC: 'Smile (arc)',
    PATTERN_OFFSET_SLITS: 'Offset slits',
}
VALUE_INPUTS = ('slot_length', 'bridge', 'end_margin', 'overrun', 'corner_radius',
                'overlap', 'kerf', 'jog', 'amplitude', 'leg_angle', 'relief_diameter')
FIELD_LABELS = {
    'slot_length': 'Cut length', 'bridge': 'Bridge', 'end_margin': 'End margin',
    'overrun': 'Overrun', 'corner_radius': 'Corner radius', 'overlap': 'Overlap',
    'kerf': 'Kerf', 'jog': 'Jog', 'amplitude': 'Amplitude', 'leg_angle': 'Leg angle',
    'relief_diameter': 'End relief',
}


def _fields(params: WaveBendParams):
    """Value inputs that apply to the current pattern, in dialog order."""
    if params.pattern in SLIT_PATTERNS:
        return slit_fields(params.pattern)
    fields = ('slot_length', 'bridge', 'end_margin', 'overrun')
    return fields + (('corner_radius',) if params.shape == SHAPE_RECTANGLE else ())

# Picking a bend that already has a wave bend opens Edit Wave Bend on it
# instead (cutting over one breaks it), through this event: a command can't
# start another from inside its own event handlers.
EDIT_EVENT_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_waveBendToEdit'

local_handlers = []
_handlers = []          # (event, handler) pairs on application events, removed on stop

# Faces to preselect the next time the command starts (set by the auto watcher).
_pending_faces = []
# Whether recommended values have been applied for the current selection.
_defaults_applied = False


def set_pending_faces(faces):
    global _pending_faces
    _pending_faces = list(faces)


def start():
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, CMD_NAME, CMD_DESCRIPTION, ICON_FOLDER)
    futil.add_handler(cmd_def.commandCreated, command_created)
    event = app.registerCustomEvent(EDIT_EVENT_ID)
    _handlers.append((event, futil.add_handler(event, _open_edit, local_handlers=[])))

    panel = ui_util.find_panel(ui)
    if panel and not panel.controls.itemById(CMD_ID):
        control = panel.controls.addCommand(cmd_def)
        control.isPromoted = IS_PROMOTED
    if config.DEBUG:
        ui_util.log_panels(ui)


def stop():
    for event, handler in _handlers:
        try:
            event.remove(handler)
        except Exception:
            pass
    _handlers.clear()
    try:
        app.unregisterCustomEvent(EDIT_EVENT_ID)
    except Exception:
        pass
    panel = ui_util.find_panel(ui)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


# --------------------------------------------------------------------------- helpers

def _units():
    design = adsk.fusion.Design.cast(app.activeProduct)
    return design.unitsManager


def _fmt(value_cm: float) -> str:
    um = _units()
    return um.formatInternalValue(value_cm, um.defaultLengthUnits, True)


def _selected_key(inputs, item_id, labels, default):
    item = inputs.itemById(item_id).selectedItem
    for key, label in labels.items():
        if item and item.name == label:
            return key
    return default


def read_params(inputs) -> WaveBendParams:
    shape = _selected_key(inputs, 'shape', SHAPE_LABELS, SHAPE_OBROUND)
    pattern = _selected_key(inputs, 'pattern', PATTERN_LABELS, PATTERN_SLOTS)
    vals = {name: inputs.itemById(name).value for name in VALUE_INPUTS}
    return WaveBendParams(shape=shape, pattern=pattern, **vals)


def update_visibility(inputs):
    params = read_params(inputs)
    visible = set(_fields(params))
    for name in VALUE_INPUTS:
        inputs.itemById(name).isVisible = name in visible
    inputs.itemById('shape').isVisible = params.pattern == PATTERN_SLOTS


def write_params(inputs, params: WaveBendParams):
    for name in VALUE_INPUTS:
        inputs.itemById(name).value = getattr(params, name)
    update_visibility(inputs)


# Analysis of the current selection. Measured only when the selection or the
# flip option changes (and when the cut runs), never while a preview is shown:
# the previewed slots break the bend's tangent edges, so re-measuring then fails.
# waves: the design's wave bends (picking.WaveIndex), indexed when the dialog
# opens. note: shown in the info box after a pick was dropped. busy: the
# dialog is changing the selection itself.
_cache = {'geoms': [], 'errors': [], 'picks': {}, 'waves': None, 'note': '', 'busy': False}


def _analyse_all(inputs, refresh: bool = False, fresh: bool = False):
    """Measured bends for the current selection, as (geoms, errors).

    refresh: re-read the selection. fresh: also re-measure bends already
    measured (only when no preview is in the model).
    """
    if fresh:
        _cache['picks'] = {}
    if refresh or fresh:
        _cache['geoms'], _cache['errors'] = _measure(inputs)
    return _cache['geoms'], _cache['errors']


def _pick_key(selection) -> tuple:
    p = selection.point
    return (round(p.x, 5), round(p.y, 5), round(p.z, 5))


def _measure_face(face, flip: bool):
    """(bend key, {flip: geom or error}) for one picked face, measured both
    ways so toggling Flip needs no re-measure. Raises if the current side fails."""
    geoms = {flip: ba.analyse(face, flip=flip)}
    try:
        geoms[not flip] = ba.analyse(face, flip=not flip)
    except Exception as ex:
        geoms[not flip] = ex
    return ba.bend_key(geoms[flip].inner_face), geoms


def _measure(inputs):
    """Analyse each selected bend. Returns (geoms, errors).

    Each pick is measured once, when it is added, and remembered by its pick
    point. Picking a second bend while the first is previewed would otherwise
    re-measure the first one with the preview's slots in it, which fails.
    """
    flip = inputs.itemById('flip').value
    sel = inputs.itemById('bends')
    known = _cache['picks']
    geoms, errors, seen, keep = [], [], set(), {}
    for i in range(sel.selectionCount):
        selection = sel.selection(i)
        pick = _pick_key(selection)
        entry = known.get(pick)
        if entry is None:
            try:
                entry = _measure_face(adsk.fusion.BRepFace.cast(selection.entity), flip)
            except Exception as ex:
                errors.append(f'Bend {i + 1}: {ex}')
                continue
        keep[pick] = entry
        key, by_flip = entry
        g = by_flip[flip]
        if isinstance(g, Exception):
            errors.append(f'Bend {i + 1}: {g}')
            continue
        if key in seen:   # inner and outer face of the same bend both picked
            continue
        seen.add(key)
        geoms.append(g)
    _cache['picks'] = keep
    return geoms, errors


def merged_limits(infos, params) -> dict:
    """Strictest range of each applicable parameter over all bends (BendInfo list)."""
    if params.pattern in SLIT_PATTERNS:
        per_bend = [slit_limits(b, params) for b in infos]
        return {name: Range(max(lim[name].min for lim in per_bend),
                            min(lim[name].max for lim in per_bend))
                for name in slit_fields(params.pattern)}
    merged = merge_limits(compute_limits(b, params) for b in infos)
    return {name: getattr(merged, name) for name in _fields(params)}


def apply_recommended(inputs, infos):
    current = read_params(inputs)
    # Start from the most constrained (shortest) bend, then clamp to all bends.
    base = min(infos, key=lambda b: b.length)
    params = recommended_params(base, current.shape, current.pattern)
    for name, rng in merged_limits(infos, params).items():
        if not rng.empty:
            setattr(params, name, min(max(getattr(params, name), rng.min), rng.max))
    write_params(inputs, params)


def _update_info(inputs):
    geoms, errors = _analyse_all(inputs)
    show_info(inputs, [g.info for g in geoms], errors, note=_cache['note'])


def _existing_wave(selection):
    """The wave bend already cut into the picked bend, or None."""
    index = _cache['waves']
    if index is None or not index.waves:
        return None
    try:
        return index.find(selection.entity, selection.point)
    except Exception:
        return None


def _divert_existing(inputs) -> bool:
    """Picks of bends that already have a wave bend: alone, hand over to Edit
    Wave Bend (returns True); among other picks, drop them with a note."""
    sel = inputs.itemById('bends')
    found = [(i, _existing_wave(sel.selection(i))) for i in range(sel.selectionCount)]
    found = [(i, wb) for i, wb in found if wb is not None]
    if not found:
        return False
    if sel.selectionCount == 1:
        app.fireCustomEvent(EDIT_EVENT_ID, found[0][1].record.wave_id)
        return True
    drop = {i for i, _ in found}
    keep = [sel.selection(i).entity for i in range(sel.selectionCount) if i not in drop]
    _cache['busy'] = True
    try:
        sel.clearSelection()
        for entity in keep:
            sel.addSelection(entity)
    finally:
        _cache['busy'] = False
    names = ', '.join(wb.name for _, wb in found)
    _cache['note'] = (f'<span style="color:#c00">{names} already has a wave bend; not added. '
                      'Pick it on its own, or use Edit Wave Bend, to change it.</span>')
    return False


def _open_edit(args: adsk.core.CustomEventArgs):
    """Start Edit Wave Bend on the wave bend picked in Wave Bend."""
    try:
        from ..editWave import entry as edit_ui   # editWave imports this module
        edit_ui._pending['wave_id'] = args.additionalInfo
        cmd_def = ui.commandDefinitions.itemById(edit_ui.CMD_ID)
        if cmd_def:
            cmd_def.execute()   # ends Wave Bend
    except Exception:
        futil.handle_error('Wave Bend: open Edit Wave Bend')


def show_info(inputs, infos, errors, empty='Select one or more sheet metal bends.',
              note: str = ''):
    """Fill the info box: note (if any bends), each bend, the allowed ranges,
    and every problem."""
    info = inputs.itemById('info')
    if not infos and not errors:
        info.formattedText = empty
        return
    params = read_params(inputs)
    lines = [note] if note and infos else []
    slits = params.pattern in SLIT_PATTERNS
    for i, b in enumerate(infos, 1):
        line = (f'<b>Bend {i}</b>: T {_fmt(b.thickness)}, R {_fmt(b.inner_radius)}, '
                f'{math.degrees(b.angle):.1f}&deg;, L {_fmt(b.length)}, '
                f'BA {_fmt(bend_allowance(b))}, K {b.k_factor:.3g} '
                f'&rarr; {slot_count(b, params)} {"slits" if slits else "slots"}')
        if slits:
            w = strap_width(b, params)
            if w is not None:
                line += (f', straps {_fmt(w)} at {math.degrees(strap_angle(params)):.0f}&deg;'
                         f' (aim for 0.7&ndash;2.5 T, &le;26&deg;)')
        lines.append(line)
    if infos:
        lines.append('<b>Allowed</b>:')
        for name, rng in merged_limits(infos, params).items():
            show = (lambda v: f'{math.degrees(v):.1f}&deg;') if name == 'leg_angle' else _fmt
            lines.append(f'&nbsp;&nbsp;{FIELD_LABELS[name]}: {show(rng.min)} to {show(rng.max)}')
    for i, b in enumerate(infos, 1):
        for issue in validate(b, params, fmt=_fmt):
            lines.append(f'<span style="color:#c00">Bend {i}: {issue.message}</span>')
    for err in errors:
        lines.append(f'<span style="color:#c00">{err}</span>')
    info.formattedText = '<br>'.join(lines)


def _all_valid(inputs) -> bool:
    geoms, errors = _analyse_all(inputs)
    return all_valid(inputs, [g.info for g in geoms], errors)


def all_valid(inputs, infos, errors) -> bool:
    if errors or not infos:
        return False
    params = read_params(inputs)
    return all(not validate(b, params) for b in infos)


def _run(inputs, group: bool = True) -> list:
    design = adsk.fusion.Design.cast(app.activeProduct)
    # Preview and execute both start from the un-previewed model, so measure fresh.
    geoms, errors = _analyse_all(inputs, fresh=True)
    if errors:
        return errors
    refs = [BendRef(g.inner_face) for g in geoms]
    params = read_params(inputs)
    return apply_to_bends(design, refs, params, flip=inputs.itemById('flip').value,
                          group=group, pattern_label=PATTERN_LABELS.get(params.pattern, ''))


# --------------------------------------------------------------------------- events

def command_created(args: adsk.core.CommandCreatedEventArgs):
    global _defaults_applied, _pending_faces
    _defaults_applied = False
    _cache.update(geoms=[], errors=[], picks={}, waves=None, note='', busy=False)
    cmd = args.command
    inputs = cmd.commandInputs
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        ui.messageBox('Wave Bend needs an active Fusion design.')
        return
    try:
        _cache['waves'] = picking.WaveIndex(resolve_ops.active_wave_bends(design))
    except Exception:
        futil.log(f'Wave Bend: wave bends not indexed\n{traceback.format_exc()}')
    sel = inputs.addSelectionInput('bends', 'Bends', 'Select the bend faces to add wave slots to')
    sel.addSelectionFilter('CylindricalFaces')
    sel.setSelectionLimits(1, 0)
    add_param_inputs(inputs, design.unitsManager.defaultLengthUnits)

    for face in _pending_faces:
        try:
            if face.isValid:
                sel.addSelection(face)
        except Exception:
            futil.log(f'Wave Bend: could not preselect face\n{traceback.format_exc()}')
    _pending_faces = []
    if sel.selectionCount:
        _on_selection_changed(inputs)

    futil.add_handler(cmd.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(cmd.inputChanged, command_input_changed, local_handlers=local_handlers)
    futil.add_handler(cmd.executePreview, command_preview, local_handlers=local_handlers)
    futil.add_handler(cmd.validateInputs, command_validate_input, local_handlers=local_handlers)
    futil.add_handler(cmd.preSelect, command_pre_select, local_handlers=local_handlers)
    futil.add_handler(cmd.destroy, command_destroy, local_handlers=local_handlers)


def add_param_inputs(inputs, units: str, preview: bool = True, preview_default: bool = True,
                     empty: str = 'Select one or more sheet metal bends.'):
    """Flip, pattern, shape, every value input, reset, preview and info (shared
    with Edit Wave Bend and Wave Bend Flange).

    preview: add the Preview checkbox, checked when preview_default.
    empty: what the info box says until there is something to show.
    """
    zero = adsk.core.ValueInput.createByReal(0.0)
    inputs.addBoolValueInput('flip', 'Flip stationary side', True, '', False)

    pattern = inputs.addDropDownCommandInput('pattern', 'Pattern',
                                             adsk.core.DropDownStyles.TextListDropDownStyle)
    for key, label in PATTERN_LABELS.items():
        pattern.listItems.add(label, key == PATTERN_SLOTS)
    pattern.tooltip = ('Slots: wide relief slots across the bend zone. Smiles and offset '
                       'slits: thin slits alternating sides of the bend line, leaving '
                       'straps that twist to form the bend.')

    shape = inputs.addDropDownCommandInput('shape', 'Slot shape',
                                           adsk.core.DropDownStyles.TextListDropDownStyle)
    shape.listItems.add(SHAPE_LABELS[SHAPE_OBROUND], True)
    shape.listItems.add(SHAPE_LABELS[SHAPE_RECTANGLE], False)

    tips = {
        'slot_length': 'Length of each slot or slit along the bend line.',
        'bridge': 'Material left between neighbouring slots.',
        'end_margin': 'Distance from each end of the bend line to the first cut.',
        'overrun': 'How far each slot extends past the bend zone into each flange.',
        'corner_radius': 'Corner radius of rectangular slots.',
        'overlap': 'How far neighbouring slits overlap along the bend line. More overlap '
                   'gives narrower straps.',
        'kerf': 'Width of each slit, i.e. your cutter\'s kerf. The default comes from the '
                'cut chart in heuristics.py (Powermax45 SYNC, mild steel, 45 A).',
        'jog': 'Distance across the bend line between alternating slits (at most 1 T, '
               'about 0.3 T preferred).',
        'amplitude': 'How far each smile\'s ends diverge from its centre.',
        'leg_angle': 'Angle of trapezoid legs, and so of the straps, to the bend line '
                     '(26 deg or less preferred).',
        'relief_diameter': 'Stress-relief hole at each slit end (0 for none).',
    }
    for name in VALUE_INPUTS:
        if name == 'leg_angle':
            vi = inputs.addValueInput(name, FIELD_LABELS[name], 'deg',
                                      adsk.core.ValueInput.createByString('25 deg'))
        else:
            vi = inputs.addValueInput(name, FIELD_LABELS[name], units, zero)
        vi.tooltip = tips[name]
    update_visibility(inputs)

    inputs.addBoolValueInput('reset', 'Use recommended values', False, '', False)
    if preview:
        inputs.addBoolValueInput('preview', 'Preview', True, '', preview_default)
    info = inputs.addTextBoxCommandInput('info', '', empty, 8, True)
    info.isFullWidth = True


def _on_selection_changed(inputs):
    global _defaults_applied
    geoms, _ = _analyse_all(inputs, refresh=True)
    if not geoms:
        _defaults_applied = False
    elif not _defaults_applied:
        apply_recommended(inputs, [g.info for g in geoms])
        _defaults_applied = True
    _update_info(inputs)


def command_pre_select(args: adsk.core.SelectionEventArgs):
    face = adsk.fusion.BRepFace.cast(args.selection.entity)
    if face is None:
        args.isSelectable = False
    elif not ba.is_bend_face(face):
        # A wave bend's cut bend often no longer pairs up as a bend; it is
        # still pickable, and picking it opens Edit Wave Bend.
        args.isSelectable = _existing_wave(args.selection) is not None


def command_input_changed(args: adsk.core.InputChangedEventArgs):
    inputs = args.inputs
    changed = args.input
    try:
        if _cache['busy']:
            return
        if changed.id == 'bends':
            _cache['note'] = ''
            if _divert_existing(inputs):
                return
        if changed.id in ('bends', 'flip'):
            _on_selection_changed(inputs)
            return
        if changed.id in ('reset', 'pattern'):
            geoms, _ = _analyse_all(inputs)
            if geoms:
                apply_recommended(inputs, [g.info for g in geoms])
        if changed.id in ('shape', 'pattern'):
            update_visibility(inputs)
        _update_info(inputs)
    except Exception:
        futil.handle_error('Wave Bend inputChanged')


def command_validate_input(args: adsk.core.ValidateInputsEventArgs):
    try:
        args.areInputsValid = _all_valid(args.inputs)
    except Exception:
        args.areInputsValid = False
        futil.handle_error('Wave Bend validateInputs')


def command_preview(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    if not inputs.itemById('preview').value or not _all_valid(inputs):
        return
    try:
        # Preview without timeline groups, and let execute redo the work on OK:
        # cancelling a preview that created groups crashed Fusion 2707.
        errors = _run(inputs, group=False)
        args.isValidResult = False
        if errors:
            futil.log('Wave Bend preview: ' + '; '.join(errors))
    except Exception:
        futil.handle_error('Wave Bend preview')


def command_execute(args: adsk.core.CommandEventArgs):
    inputs = args.command.commandInputs
    try:
        errors = _run(inputs)
        if errors:
            # Abort the whole command so no half-unfolded bend is left behind.
            msg = 'Wave bend could not be created:\n' + '\n'.join(errors)
            args.executeFailed = True
            args.executeFailedMessage = msg
    except Exception:
        args.executeFailed = True
        futil.handle_error('Wave Bend execute', show_message_box=True)


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    local_handlers = []
