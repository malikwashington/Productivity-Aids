"""Input checks shared by the submodules of this package."""
from collections.abc import Mapping
from typing import Any, Dict

from ground_rules.errors import InputError

__all__ = []


def require_mapping(value: Any, *, what: str) -> Mapping:
    """`value` itself when it is a Mapping; InputError for anything else, so no AttributeError escapes."""
    if not isinstance(value, Mapping):
        raise InputError("%s must be a mapping, not %s" % (what, type(value).__name__))
    return value


def require_sources(files: Any, *, what: str = "files") -> Dict[str, str]:
    """A mapping of path to source text, copied. A path or a source that is not a str is InputError.

    The mapping may be empty: a scanner reports an empty file set as INCONCLUSIVE, so nothing scanned
    never reads as clean.
    """
    require_mapping(files, what=what)
    found: Dict[str, str] = {}
    for path, source in files.items():
        if not isinstance(path, str):
            raise InputError("%s: a path must be a str, not %s" % (what, type(path).__name__))
        if not isinstance(source, str):
            raise InputError("%s: the source of %s must be a str, not %s" % (what, path, type(source).__name__))
        found[path] = source
    return found
