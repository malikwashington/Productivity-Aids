"""Input checks shared by the submodules of this package."""
from collections.abc import Mapping
from typing import Any

from ground_rules.errors import InputError

__all__ = []


def require_mapping(value: Any, *, what: str) -> Mapping:
    """`value` itself when it is a Mapping; InputError for anything else, so no AttributeError escapes."""
    if not isinstance(value, Mapping):
        raise InputError("%s must be a mapping, not %s" % (what, type(value).__name__))
    return value
