"""Moved to the shared core (`_core`) (vitalis._core.voice.types). This alias keeps every existing import and monkeypatch target working."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("vitalis._core.voice.types")
