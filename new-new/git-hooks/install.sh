#!/bin/sh
# install.sh - point a repo's core.hooksPath at this module's hooks/ folder. Previews unless --apply.
# Usage: sh install.sh [--repo <repo-dir>] [--apply]      (default repo: the current directory)
# Undo:  git -C <repo-dir> config --unset core.hooksPath
set -eu
repo=.
apply=0
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) repo=$2; shift 2 ;;
    --apply) apply=1; shift ;;
    -h|--help) sed -n '2,4p' "$0"; exit 0 ;;
    *) echo "install.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
hooks=$(CDPATH= cd -- "$(dirname -- "$0")/hooks" && pwd -P)
git_top=$(git -C "$repo" rev-parse --show-toplevel 2>/dev/null) || { echo "install.sh: $repo is not a git repo" >&2; exit 2; }
top=$(CDPATH= cd -- "$git_top" && pwd -P)   # same form as $hooks, for the prefix test
case "$hooks" in
  "$top"/*) value=${hooks#"$top"/} ;;   # inside the repo: relative, so every clone works
  *) value=$hooks ;;
esac
if command -v cygpath >/dev/null 2>&1 && [ "$value" = "$hooks" ]; then value=$(cygpath -m "$hooks"); fi
chmod +x "$hooks"/* 2>/dev/null || true
current=$(git -C "$git_top" config --get core.hooksPath || true)
echo "repo:     $git_top"
echo "current:  core.hooksPath=${current:-<unset>}"
echo "new:      core.hooksPath=$value"
if [ "$apply" -ne 1 ]; then
  echo "preview only; re-run with --apply to set it"
  exit 0
fi
git -C "$git_top" config core.hooksPath "$value"
echo "installed. CI should also run: python hook_runner.py --all-files"
