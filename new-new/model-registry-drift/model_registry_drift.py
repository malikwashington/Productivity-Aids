#!/usr/bin/env python3
"""model_registry_drift.py - single entry point for the registry and the drift check.

Answers "which of the two tools do I want?" by dispatching to them:

Usage:
    python model_registry_drift.py registry <register|promote|card|verify|list|export> ...
    python model_registry_drift.py drift compare --baseline b.csv --current c.csv [--config cfg.json]

Inputs:  as for model_registry.py and drift.py (see their docstrings).
Outputs: as for model_registry.py and drift.py.
Exit codes: passed through from the sub-tool (0 ok, 1 finding, 2 bad input).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drift  # noqa: E402
import model_registry  # noqa: E402


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("registry", "drift"):
        print(__doc__.split("Usage:")[1].split("Inputs:")[0].strip(), file=sys.stderr)
        return 2
    tool, rest = argv[0], argv[1:]
    return model_registry.main(rest) if tool == "registry" else drift.main(rest)


if __name__ == "__main__":
    sys.exit(main())
