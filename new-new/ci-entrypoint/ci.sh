#!/bin/sh
# ci.sh - thin POSIX shim: find a working Python 3.9+ and hand every argument to ci.py.
# Usage: ./ci.sh --event pull_request    (same flags as ci.py)
# Override the interpreter with CI_PYTHON=/path/to/python.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# Git Bash / MSYS: give a Windows Python a C:/... path, not /c/...
if command -v cygpath >/dev/null 2>&1; then here=$(cygpath -m "$here"); fi
for candidate in "${CI_PYTHON:-}" python3 python; do
  [ -n "$candidate" ] || continue
  if command -v "$candidate" >/dev/null 2>&1 && \
     "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    exec "$candidate" "$here/ci.py" "$@"
  fi
done
echo "ci.sh: no Python 3.9+ found (set CI_PYTHON)" >&2
exit 2
