"""Optional native MIDI ports for explicit input and output sessions."""
from __future__ import annotations

import importlib.util

import mido


def _backend():
    if importlib.util.find_spec("rtmidi") is None:
        raise RuntimeError("Install the midi-devices extra to use native MIDI ports.")
    return mido.Backend("mido.backends.rtmidi")


def list_inputs() -> list[str]:
    return _backend().get_input_names()


def list_outputs() -> list[str]:
    return _backend().get_output_names()


def list_ports() -> dict[str, list[str]]:
    backend = _backend()
    return {"inputs": backend.get_input_names(), "outputs": backend.get_output_names()}


def open_input(name: str, *, callback=None):
    """Return a context-managed Mido input; consumer owns polling and close."""
    if not name:
        raise ValueError("Choose an explicit MIDI input name")
    return _backend().open_input(name, callback=callback)


def open_output(name: str, *, autoreset=True):
    """Return a context-managed output that resets notes/controllers on close."""
    if not name:
        raise ValueError("Choose an explicit MIDI output name")
    return _backend().open_output(name, autoreset=autoreset)
