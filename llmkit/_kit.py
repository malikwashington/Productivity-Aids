"""The one place llmkit finds another kit module. Resolution goes through the registry by
name (`_kitpath`), never a path."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from ._kitpath import resolve

__all__ = ["structured_output", "llm_client", "pricing", "spend", "promptcache", "outbound_privacy"]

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


def llm_client():
    """The llm-client module (`Client`, `Request`, `LLMError`: the one provider wire), loaded once.
    llmkit builds its clients through `llmkit.llm`, which adds the fsio write guard."""
    if "llm_client" not in _LOADED:
        path = resolve("llm-client", "llm_client", start=Path(__file__))
        spec = importlib.util.spec_from_file_location("llmkit_llm_client", str(path))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _LOADED["llm_client"] = mod
    return _LOADED["llm_client"]


def pricing():
    """The pricing lib's `cost` module (exact call cost from token counts and a dated price
    table), loaded once. The lib is found by name and put on sys.path."""
    if "pricing" not in _LOADED:
        lib = str(resolve("pricing", start=Path(__file__)))
        if lib not in sys.path:
            sys.path.insert(0, lib)
        from pricing import cost
        _LOADED["pricing"] = cost
    return _LOADED["pricing"]


def spend():
    """The spend lib's `memory` module (Bounds, Spend and the money helpers), loaded once. The
    lib is found by name and put on sys.path, so `from spend.memory import ...` works after."""
    if "spend" not in _LOADED:
        lib = str(resolve("spend", start=Path(__file__)))
        if lib not in sys.path:
            sys.path.insert(0, lib)
        from spend import memory
        _LOADED["spend"] = memory
    return _LOADED["spend"]


def promptcache():
    """The promptcache lib's package (`outcome` and `prefix`: the stable-prefix rule and
    per-call cache outcomes), loaded once. The lib is found by name and put on sys.path."""
    if "promptcache" not in _LOADED:
        lib = str(resolve("promptcache", start=Path(__file__)))
        if lib not in sys.path:
            sys.path.insert(0, lib)
        import promptcache as pkg
        _LOADED["promptcache"] = pkg
    return _LOADED["promptcache"]


def outbound_privacy():
    """The outbound-privacy lib (`load`, `Gate`, `PrivacyConfigError`: the privacy decision
    a sender needs), loaded once. Every runner and HTTP embedder takes its rule from it."""
    if "outbound_privacy" not in _LOADED:
        path = resolve("outbound-privacy", "outbound_privacy", start=Path(__file__))
        spec = importlib.util.spec_from_file_location("llmkit_outbound_privacy", str(path))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _LOADED["outbound_privacy"] = mod
    return _LOADED["outbound_privacy"]


def load_privacy(spec, *, who: str):
    """The Gate for a sending `who`, or a refusal (outbound-privacy's PrivacyConfigError, a
    ValueError) when `spec` is missing, malformed or has a blank approval_ref."""
    from pathlib import Path as _P
    return outbound_privacy().load(spec, sends=True, base_dir=_P.cwd(), who=who)
