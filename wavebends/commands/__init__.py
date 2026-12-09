# Commands provided by the add-in. Fusion calls start()/stop() on each.
from .waveBend import entry as waveBend
from .autoWave import entry as autoWave

# autoWave depends on waveBend's command definition, so start it second.
commands = [
    waveBend,
    autoWave,
]


def start():
    for command in commands:
        command.start()


def stop():
    for command in reversed(commands):
        command.stop()
