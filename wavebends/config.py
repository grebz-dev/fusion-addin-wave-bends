# Application global variables shared across modules.

import os

# Write extra information (command IDs, panel IDs) to the Text Command window.
# Set to False when distributing the add-in.
DEBUG = True

# Name of the add-in, taken from its folder. Used to build unique UI IDs.
ADDIN_NAME = os.path.basename(os.path.dirname(__file__))
COMPANY_NAME = 'grebz'

# Auto Wave Bend: whether the checkbox starts checked (the last state is
# remembered in settings.json next to this file).
AUTO_WAVE_DEFAULT = False

# Exact native command IDs to watch for Auto Wave Bend, in addition to any ID
# containing "flange" or "bend". Fill in from the DEBUG log if needed.
AUTO_WAVE_COMMAND_IDS = []

# Auto Re-solve: re-solve wave bends after edits upstream of them. Off by
# default until validated in Fusion (see docs/RESOLVE_PLAN.md).
AUTO_RESOLVE_DEFAULT = False
