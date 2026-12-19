#!/usr/bin/env sh
# wheelhouse.sh - build an offline, hash-verified wheelhouse from a fully pinned requirements file.
#
# Answers "how do I carry Python dependencies across an air gap and prove they were not swapped?".
# Every line in the requirements file must be `name==version --hash=sha256:...`
# (python pin_check.py --strict tells you which are not). pip refuses anything whose hash differs.
#
# Usage:
#   sh wheelhouse.sh <requirements.txt> [wheelhouse-dir] [--platform manylinux2014_x86_64 --python-version 3.12]
#   Then on the offline host:
#   pip install --no-index --find-links <wheelhouse-dir> --require-hashes -r <requirements.txt>
#
# Index: honours PIP_INDEX_URL (point it at your internal mirror). Credentials belong in pip's
# keyring / netrc, never in this script or the URL.
#
# NOTE: written for this toolkit but NOT executed in the authoring environment (no network there).
set -eu

REQ="${1:?usage: wheelhouse.sh <requirements.txt> [dir] [extra pip args]}"
DEST="${2:-wheelhouse}"
[ $# -ge 2 ] && shift 2 || shift 1
PY="${PYTHON:-python}"

[ -f "$REQ" ] || { echo "error: $REQ not found" >&2; exit 2; }
mkdir -p "$DEST"

# --only-binary :all: : never run a package's setup.py at download time
"$PY" -m pip download \
  --require-hashes \
  --only-binary ":all:" \
  --no-deps \
  --dest "$DEST" \
  -r "$REQ" "$@"

# record what we fetched, so the receiving side can verify before installing
( cd "$DEST" && find . -maxdepth 1 -type f ! -name SHA256SUMS -print | sed 's|^\./||' | sort | \
  while read -r f; do sha256sum "$f"; done ) > "$DEST/SHA256SUMS"
cp "$REQ" "$DEST/requirements.lock.txt"
echo "wheelhouse ready: $DEST ($(wc -l < "$DEST/SHA256SUMS") files). Verify with: (cd $DEST && sha256sum -c SHA256SUMS)"
