"""sql-text: the one SQL comment stripper.

Submodule: strip (`strip_comments` keeps literals; `blank_literals` blanks them for keyword scans).
"""
from . import strip

__all__ = ["strip"]
