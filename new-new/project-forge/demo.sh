#!/bin/sh
# demo.sh - the 60-second proof: generate, run the generated CI, probe the generated service, verify.
# Usage: sh demo.sh [--all] [--recipe NAME] [--keep]      (offline; everything happens in a temp folder)
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# Git Bash / MSYS: hand a Windows Python a C:/... path rather than /c/...
if command -v cygpath >/dev/null 2>&1; then here=$(cygpath -m "$here"); fi
for py in "${FORGE_PYTHON:-}" python3 python; do
  [ -n "$py" ] || continue
  if "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    start=$(date +%s)
    PYTHONDONTWRITEBYTECODE=1 "$py" "$here/demo.py" "$@" && rc=0 || rc=$?
    echo "demo: wall clock $(( $(date +%s) - start ))s"
    exit "$rc"
  fi
done
echo "demo.sh: no Python 3.9+ found; set FORGE_PYTHON" >&2
exit 2
