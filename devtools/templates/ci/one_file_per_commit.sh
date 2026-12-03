#!/bin/sh
# Usage: one_file_per_commit.sh <commit range> [max files] [excluded dir]
#   one_file_per_commit.sh origin/main..HEAD            # at most 1 file outside tests/
#   one_file_per_commit.sh origin/main..HEAD 2 spec/    # at most 2 outside spec/
#
# Fails when a commit in the range, merges aside, changes more than <max files> (default
# 1) files outside <excluded dir> (default tests/; "" counts every file). Small commits
# keep each change reviewable and revertable on its own; tests are exempt so a commit can
# bring the tests its one file needs. A rename counts as two files, the old path and the
# new one, since rename detection is off.
set -eu
range="$1"
max="${2:-1}"
excluded="${3-tests/}"
case "$max" in
  '' | *[!0-9]*) echo "max files must be a whole number, got '$max'" >&2; exit 2 ;;
esac
if [ -n "$excluded" ]; then
  case "$excluded" in */) ;; *) excluded="$excluded/" ;; esac
  label="outside $excluded"
else
  label="in all"
fi
commits="$(git rev-list --no-merges "$range")"
failed=0
for commit in $commits; do
  # A prefix test, not a regular expression: a dot or bracket in the folder name is literal.
  outside="$(git -c core.quotepath=off diff-tree --root --no-commit-id --name-only -r "$commit" |
    awk -v dir="$excluded" 'dir == "" || index($0, dir) != 1')"
  count="$(printf '%s' "$outside" | grep -c . || true)"
  if [ "$count" -gt "$max" ]; then
    echo "FAIL $(git log -1 --format='%h %s' "$commit")"
    printf '%s\n' "$outside" | sed 's/^/       /'
    failed=$((failed + 1))
  fi
done
checked="$(printf '%s' "$commits" | grep -c . || true)"
echo "$checked commits checked in $range, $failed with more than $max file(s) $label"
[ "$failed" -eq 0 ]
