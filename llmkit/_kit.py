"""The one place llmkit finds another kit module. Resolution goes through the registry by
name (`_kitpath`), never a path."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from ._kitpath import resolve

__all__ = ["structured_output"]

_LOADED: dict = {}


def structured_output():
    """The structured-output module (JSON-schema checking, JSON extraction), loaded once."""
    if "structured_output" not in _LOADED:
        path = resolve("structured-output", "structured_output", start=Path(__file__))
        spec = importlib.util.spec_from_file_location("llmkit_structured_output", str(path))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _LOADED["structured_output"] = mod
    return _LOADED["structured_output"]
