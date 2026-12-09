"""Re-solve Wave Bends: bring every wave bend up to date with the model.

A command with no dialog: execute runs straight away, so the whole re-solve
is a single undo step. Auto Re-solve runs this same command quietly.
"""

import os

import adsk.core
import adsk.fusion

from ...lib import fusionAddInUtils as futil
from ... import config
from ...fusion_ops import resolve_ops, ui_util

app = adsk.core.Application.get()
ui = app.userInterface

CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_resolveWaves'
CMD_NAME = 'Re-solve Wave Bends'
CMD_DESCRIPTION = ('Update every wave bend after bends or flanges before it were edited: '
                   're-find the bend, refit the parameters, and redraw the slots.')
ICON_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'waveBend', 'resources', '')

local_handlers = []

# Set by Auto Re-solve before it runs the command: no message box unless something failed.
_quiet = False
# Design signature after the last re-solve, per document (see resolve_ops.design_signature).
_clean = {}


def _doc_key(design) -> str:
    try:
        return design.parentDocument.creationId
    except Exception:
        return str(id(design))


def mark_clean(design) -> None:
    """Remember the current state as up to date (no re-solve needed)."""
    if design is not None:
        _clean[_doc_key(design)] = resolve_ops.design_signature(design)


def is_clean(design) -> bool:
    return _clean.get(_doc_key(design)) == resolve_ops.design_signature(design)


def has_baseline(design) -> bool:
    return _doc_key(design) in _clean


def run(quiet: bool = False) -> None:
    """Start the command (from a custom event, never from inside another event)."""
    global _quiet
    _quiet = quiet
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.execute()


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


def command_created(args: adsk.core.CommandCreatedEventArgs):
    futil.add_handler(args.command.execute, command_execute, local_handlers=local_handlers)
    futil.add_handler(args.command.destroy, command_destroy, local_handlers=local_handlers)


def command_execute(args: adsk.core.CommandEventArgs):
    global _quiet
    quiet, _quiet = _quiet, False
    design = adsk.fusion.Design.cast(app.activeProduct)
    if design is None:
        if not quiet:
            ui.messageBox('Re-solve Wave Bends needs an active Fusion design.')
        return
    try:
        results = resolve_ops.resolve_all(design)
    except Exception:
        args.executeFailed = True
        futil.handle_error('Re-solve Wave Bends', show_message_box=not quiet)
        return
    finally:
        mark_clean(design)

    failed = [r for r in results if r.status == resolve_ops.STATUS_FAILED]
    updated = [r for r in results if r.status == resolve_ops.STATUS_UPDATED]
    if quiet and not failed:
        return
    if not results:
        ui.messageBox('No wave bends in this design.', CMD_NAME)
        return
    lines = [f'{len(updated)} updated, {len(failed)} failed, '
             f'{len(results) - len(updated) - len(failed)} unchanged.', '']
    lines += [r.line() for r in results if r.status != resolve_ops.STATUS_UNCHANGED]
    if failed:
        lines += ['', 'A failed wave bend is left as it was. If it can\'t be fixed by '
                      'editing the bend, delete its timeline group and run Wave Bend again.']
    ui.messageBox('\n'.join(lines), CMD_NAME)


def command_destroy(args: adsk.core.CommandEventArgs):
    global local_handlers
    local_handlers = []
