"""The one place Python source becomes a tree."""
import ast

from ground_rules.errors import InputError

__all__ = []


class Unparseable(InputError):
    """The source is not Python this interpreter can parse. A scanner over many files turns this into an
    UNPARSEABLE finding for that file; a function over one source lets it propagate (exit 2)."""

    def __init__(self, filename: str, detail: str) -> None:
        super().__init__("%s does not parse: %s" % (filename, detail))
        self.filename = filename
        self.detail = detail


def parse_python(source: str, *, filename: str = "<source>") -> ast.Module:
    """The syntax tree of `source`. Raises InputError for a source that is not a str, and Unparseable (an
    InputError) wrapping the SyntaxError, or the ValueError, RecursionError, MemoryError or OverflowError
    some interpreters raise for a null byte or a pathologically deep source."""
    if not isinstance(source, str):
        raise InputError("source must be a str, not %s" % type(source).__name__)
    try:
        return ast.parse(source, filename=filename)
    except SyntaxError as exc:
        raise Unparseable(filename, "%s (line %s)" % (exc.msg, exc.lineno)) from exc
    except (ValueError, RecursionError, MemoryError, OverflowError) as exc:
        raise Unparseable(filename, "%s: %s" % (type(exc).__name__, exc)) from exc
