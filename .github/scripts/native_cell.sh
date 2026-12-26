#!/usr/bin/env bash
# native_cell.sh — compute one docker build cell's inputs from the plan
# and toolchain outputs. Writes two files into the given output dir:
#
#   cell-minors.txt   the cell's ruby minor list (space separated), the
#                     union of its platforms' minors from the plan output
#   cell-images.json  {"<minor>": "<image>"} picked from the
#                     resolve-toolchain output by the cell's toolchain key
#
# env: PLATFORMS, MINORS_BY_PLATFORM, TOOLCHAIN, TOOLCHAIN_KEY
# usage: native_cell.sh <output-dir>
set -euo pipefail

PLATFORMS="${PLATFORMS:?PLATFORMS (the cell platform list) is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM (the plan output) is required}"
TOOLCHAIN="${TOOLCHAIN:?TOOLCHAIN (the resolve-toolchain images output) is required}"
TOOLCHAIN_KEY="${TOOLCHAIN_KEY:?TOOLCHAIN_KEY (the cell toolchain key) is required}"
out_dir="${1:?usage: native_cell.sh <output-dir>}"

minors=""
for plat in $PLATFORMS; do
  entry="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n "s/^${plat}://p" | tr '_' ' ')"
  if [ -z "$entry" ]; then
    echo "::error::no minors in the plan output for ${plat}" >&2
    exit 1
  fi
  minors="${minors} ${entry}"
done
# sorted unique minor ladder: the minors the CELL compiles (a cell may
# serve several platforms; the ladder is the union of their sets)
printf '%s\n' "$minors" | tr ' ' '\n' | sed '/^$/d' | sort -uV | tr '\n' ' ' \
  | sed 's/ $//' > "${out_dir}/cell-minors.txt"

images="$(printf '%s' "$TOOLCHAIN" | jq -c --arg k "$TOOLCHAIN_KEY" '.[$k] // empty')"
if [ -z "$images" ]; then
  echo "::error::toolchain key '${TOOLCHAIN_KEY}' is missing from the resolve-toolchain output" >&2
  exit 1
fi
printf '%s' "$images" > "${out_dir}/cell-images.json"
