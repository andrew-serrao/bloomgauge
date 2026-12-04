#!/bin/sh
# Make the public copy of a commit in a new folder, minus private paths, then scan it.
# Usage: tools/open-source/export.sh <commit> <empty-output-folder>
# Read-only for this repo: it never pushes or changes branches.
set -eu
commit=${1:?commit}
out=${2:?output folder}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
[ ! -e "$out" ] || [ -z "$(ls -A "$out")" ] || { echo "$out is not empty" >&2; exit 1; }
mkdir -p "$out"
git -C "$repo" archive "$commit" | tar -x -C "$out"
grep -v '^#' "$here/private-paths.txt" | grep -v '^$' | while read -r p; do rm -rf "${out:?}/$p"; done
python3 -I "$here/scan.py" "$out"
echo "Public copy of $(git -C "$repo" rev-parse --short "$commit") is in $out"
