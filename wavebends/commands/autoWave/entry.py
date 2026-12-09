"""Auto Wave Bend: a checkbox in the sheet metal panel.

Fusion does not let add-ins add inputs to native command dialogs, so this is
the closest we can get to an "Add wave bend" checkbox in Flange/Bend: while it
is checked, finishing a native Flange or Bend command that creates new bends
opens the Wave Bend dialog with those bends preselected.
"""

import json
import os

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...fusion_ops import bend_analysis as ba
from ...fusion_ops import ui_util
from ..waveBend import entry as wave_bend

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_autoWave'
CMD_NAME = 'Auto Wave Bend'
CMD_TOOLTIP = ('When checked, finishing a Flange or Bend command offers to add '
               'wave bend slots to the new bends.')
CUSTOM_EVENT_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_autoWaveEvent'
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'settings.json')

# Native commands are matched by ID substring (case-insensitive) because the
# exact IDs are undocumented. Exact IDs found in Fusion can be added to
# config.AUTO_WAVE_COMMAND_IDS.
WATCH_SUBSTRINGS = ('flange', 'bend')
IGNORE_SUBSTRINGS = ('unfold', 'refold', 'unbend', 'flatpattern', 'wavebend', 'autowave')

_handlers = []          # (event, handler) pairs to remove on stop
_custom_event = None
_before = None          # bend keys before the watched command started
_watching_id = None


# --------------------------------------------------------------------------- settings

def _load_enabled() -> bool:
    try:
        with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
            return bool(json.load(f).get('auto_wave', config.AUTO_WAVE_DEFAULT))
    except Exception:
        return config.AUTO_WAVE_DEFAULT


def _save_enabled(enabled: bool):
    try:
        data = {}
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
        data['auto_wave'] = enabled
        with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception:
        futil.handle_error('Auto Wave Bend: save settings')


def _is_enabled() -> bool:
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        return False
    return adsk.core.CheckBoxControlDefinition.cast(cmd_def.controlDefinition).isChecked


# --------------------------------------------------------------------------- start / stop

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
    _connect(ui.commandStarting, _on_command_starting)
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


# --------------------------------------------------------------------------- handlers

def _toggle_created(args: adsk.core.CommandCreatedEventArgs):
    # The checkbox state has already flipped when commandCreated fires.
    _save_enabled(_is_enabled())


def _is_watched(command_id: str) -> bool:
    cid = (command_id or '').lower()
    if cid in (i.lower() for i in config.AUTO_WAVE_COMMAND_IDS):
        return True
    if any(s in cid for s in IGNORE_SUBSTRINGS):
        return False
    return any(s in cid for s in WATCH_SUBSTRINGS)


def _all_bends():
    """{bend key: inner face} over every sheet metal body in the active design."""
    design = adsk.fusion.Design.cast(app.activeProduct)
    result = {}
    if design is None:
        return result
    for comp in design.allComponents:
        for body in comp.bRepBodies:
            try:
                for inner, _ in ba.body_bend_pairs(body):
                    result[ba.bend_key(inner)] = inner
            except Exception:
                continue
    return result


def _on_command_starting(args: adsk.core.ApplicationCommandEventArgs):
    global _before, _watching_id
    if config.DEBUG:
        futil.log(f'Wave Bends: command starting: {args.commandId}')
    if not _is_enabled() or not _is_watched(args.commandId):
        return
    _before = set(_all_bends().keys())
    _watching_id = args.commandId


def _on_command_terminated(args: adsk.core.ApplicationCommandEventArgs):
    global _before, _watching_id
    if config.DEBUG:
        futil.log(f'Wave Bends: command terminated: {args.commandId} ({args.terminationReason})')
    if _watching_id is None or args.commandId != _watching_id:
        return
    before, _before, _watching_id = _before, None, None
    if args.terminationReason != adsk.core.CommandTerminationReason.CompletedTerminationReason:
        return
    new_keys = [k for k in _all_bends().keys() if k not in (before or set())]
    if new_keys:
        # Defer: starting a command from inside commandTerminated is not safe.
        app.fireCustomEvent(CUSTOM_EVENT_ID, json.dumps([list(map(_jsonable, k)) for k in new_keys]))


def _jsonable(part):
    return list(part) if isinstance(part, tuple) else part


def _on_custom_event(args: adsk.core.CustomEventArgs):
    wanted = json.loads(args.additionalInfo or '[]')
    wanted = {json.dumps(k) for k in wanted}
    faces = [face for key, face in _all_bends().items()
             if json.dumps([_jsonable(p) for p in key]) in wanted]
    if not faces:
        return
    wave_bend.set_pending_faces(faces)
    cmd_def = ui.commandDefinitions.itemById(wave_bend.CMD_ID)
    if cmd_def:
        cmd_def.execute()
