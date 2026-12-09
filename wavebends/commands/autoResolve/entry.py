"""Auto Re-solve: a checkbox that re-solves wave bends after edits upstream.

Fusion has no "timeline recomputed" event, so this listens to
ui.commandTerminated. After a completed command it compares a cheap design
signature (parameters, sheet metal rules, timeline length, wave bend health;
see resolve_ops.design_signature) with the one after the last re-solve, and
only if it changed does it run Re-solve Wave Bends quietly. That keeps undo
free of no-op steps.

Undo/redo, our own commands and view/selection commands only refresh the
baseline: re-solving after an undo would wipe the redo stack.
"""

import json
import os

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...fusion_ops import resolve_ops, ui_util
from ..resolveWaves import entry as resolve_cmd

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_autoResolve'
CMD_NAME = 'Auto Re-solve Wave Bends'
CMD_TOOLTIP = ('When checked, wave bends are re-solved automatically after a command '
               'changes parameters, sheet metal rules or features before them.')
CUSTOM_EVENT_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_autoResolveEvent'
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'settings.json')
SETTINGS_KEY = 'auto_resolve'

# Command IDs containing any of these never trigger a re-solve (case-insensitive);
# they only refresh the baseline. View and selection commands need no entry:
# they don't change the design signature. Undo/redo: see the module docstring.
IGNORE_SUBSTRINGS = ('undo', 'redo', f'{config.COMPANY_NAME}_'.lower())

_handlers = []
_custom_event = None


def _load_enabled() -> bool:
    try:
        with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
            return bool(json.load(f).get(SETTINGS_KEY, config.AUTO_RESOLVE_DEFAULT))
    except Exception:
        return config.AUTO_RESOLVE_DEFAULT


def _save_enabled(enabled: bool):
    try:
        data = {}
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
        data[SETTINGS_KEY] = enabled
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception:
        futil.handle_error('Auto Re-solve: save settings')


def _is_enabled() -> bool:
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        return False
    return adsk.core.CheckBoxControlDefinition.cast(cmd_def.controlDefinition).isChecked


def _connect(event, callback):
    handler = futil.add_handler(event, callback, local_handlers=[])
    _handlers.append((event, handler))


def start():
    global _custom_event
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addCheckBoxDefinition(CMD_ID, CMD_NAME, CMD_TOOLTIP,
                                                              _load_enabled())
    _connect(cmd_def.commandCreated, _toggle_created)
    panel = ui_util.find_panel(ui)
    if panel and not panel.controls.itemById(CMD_ID):
        panel.controls.addCommand(cmd_def)
    _custom_event = app.registerCustomEvent(CUSTOM_EVENT_ID)
    _connect(_custom_event, _on_custom_event)
    _connect(ui.commandTerminated, _on_command_terminated)


def stop():
    global _custom_event
    for event, handler in _handlers:
        try:
            event.remove(handler)
        except Exception:
            pass
    _handlers.clear()
    if _custom_event is not None:
        app.unregisterCustomEvent(CUSTOM_EVENT_ID)
        _custom_event = None
    panel = ui_util.find_panel(ui)
    control = panel.controls.itemById(CMD_ID) if panel else None
    if control:
        control.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()


def _toggle_created(args: adsk.core.CommandCreatedEventArgs):
    enabled = _is_enabled()
    _save_enabled(enabled)
    if enabled:
        design = adsk.fusion.Design.cast(app.activeProduct)
        resolve_cmd.mark_clean(design)   # start from "up to date"; don't fire right away


def _active_design():
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if design and design.designType == adsk.fusion.DesignTypes.ParametricDesignType:
            return design
    except Exception:
        pass
    return None


def _on_command_terminated(args: adsk.core.ApplicationCommandEventArgs):
    if not _is_enabled():
        return
    if args.terminationReason != adsk.core.CommandTerminationReason.CompletedTerminationReason:
        return
    design = _active_design()
    if design is None or not resolve_ops.has_wave_bends(design):
        return
    cid = (args.commandId or '').lower()
    if not resolve_cmd.has_baseline(design) or any(s in cid for s in IGNORE_SUBSTRINGS):
        resolve_cmd.mark_clean(design)
        return
    if resolve_cmd.is_clean(design):
        return
    if config.DEBUG:
        futil.log(f'Wave Bends: auto re-solve after {args.commandId}')
    # Defer: starting a command from inside commandTerminated is not safe.
    app.fireCustomEvent(CUSTOM_EVENT_ID, args.commandId or '')


def _on_custom_event(args: adsk.core.CustomEventArgs):
    resolve_cmd.run(quiet=True)
