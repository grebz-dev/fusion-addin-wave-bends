"""Load (or reload) the wavebends add-in in Fusion without registering it.

Run it as a Fusion script (Scripts and Add-Ins, or an MCP script call) after
each code change. It stops any copy it loaded before, drops the cached
modules, imports the add-in fresh from ADDIN_DIR and starts it. The script
then stays alive (adsk.autoTerminate(False)) so the add-in's event handlers
keep working; a plain script's handlers are released when it ends.

Don't also run the add-in registered in Scripts and Add-Ins: both would
create the same commands.
"""

import importlib.util
import os
import sys

import adsk

# The add-in folder. Taken from this file's location when run from the repo;
# set it explicitly when the source is pasted into an MCP script call.
ADDIN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(
    globals().get('__file__', '')))), 'wavebends')
MODULE = 'wavebends_dev'


def _unload():
    old = sys.modules.get(MODULE)
    if old is not None:
        try:
            old.stop('')
        except Exception as ex:
            print(f'stop failed: {ex}')
    for name in [m for m in sys.modules if m == MODULE or m.startswith(MODULE + '.')]:
        del sys.modules[name]


def _load():
    spec = importlib.util.spec_from_file_location(
        MODULE, os.path.join(ADDIN_DIR, 'wavebends.py'),
        submodule_search_locations=[ADDIN_DIR])
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE] = module
    spec.loader.exec_module(module)
    return module


def run(_context: str):
    if not os.path.isfile(os.path.join(ADDIN_DIR, 'wavebends.py')):
        raise FileNotFoundError(f'No add-in at {ADDIN_DIR}')
    _unload()
    _load().run('')
    adsk.autoTerminate(False)
    print(f'wavebends loaded from {ADDIN_DIR}')
