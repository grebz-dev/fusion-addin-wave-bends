"""Find where to put our controls in the Fusion UI.

The sheet metal panel IDs are not documented, so we look for them by ID
substring at runtime and fall back to the Scripts and Add-ins panel.
"""

import adsk.core

from ..lib import fusionAddInUtils as futil

WORKSPACE_ID = 'FusionSolidEnvironment'
FALLBACK_PANEL_ID = 'SolidScriptsAddinsPanel'

MODIFY = 'modify'
CREATE = 'create'
# Tried in order; the first found wins.
PREFERRED_PANEL_IDS = {
    MODIFY: ('SheetMetalModifyPanel', 'SheetMetalCreatePanel'),
    CREATE: ('SheetMetalCreatePanel', 'SheetMetalModifyPanel'),
}


def find_panel(ui: adsk.core.UserInterface, kind: str = MODIFY):
    """The sheet metal panel of that kind (MODIFY or CREATE), else the nearest one."""
    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if workspace is None:
        return None
    panels = workspace.toolbarPanels
    for pid in PREFERRED_PANEL_IDS[kind]:
        panel = panels.itemById(pid)
        if panel:
            return panel
    # Any sheet metal panel of that kind, then any sheet metal panel.
    candidates = [p for p in panels if 'sheetmetal' in p.id.lower()]
    for p in candidates:
        if kind in p.id.lower():
            return p
    if candidates:
        return candidates[0]
    futil.log('Wave Bends: sheet metal panel not found; using Scripts and Add-ins panel.')
    return panels.itemById(FALLBACK_PANEL_ID)


def log_panels(ui: adsk.core.UserInterface):
    """Debug helper: log every panel ID in the Design workspace."""
    workspace = ui.workspaces.itemById(WORKSPACE_ID)
    if workspace:
        futil.log('Panels: ' + ', '.join(p.id for p in workspace.toolbarPanels))
