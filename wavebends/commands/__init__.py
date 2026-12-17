# Commands provided by the add-in. Fusion calls start()/stop() on each.
from .waveBend import entry as waveBend
from .waveFlange import entry as waveFlange
from .editWave import entry as editWave
from .autoWave import entry as autoWave
from .resolveWaves import entry as resolveWaves
from .autoResolve import entry as autoResolve

# autoWave depends on waveBend's command definition, and autoResolve on
# resolveWaves', so each starts after the command it uses.
commands = [
    waveBend,
    waveFlange,
    editWave,
    autoWave,
    resolveWaves,
    autoResolve,
]


def start():
    for command in commands:
        command.start()


def stop():
    for command in reversed(commands):
        command.stop()
