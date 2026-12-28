#!/usr/bin/env bash
# native_assemble.sh — assemble ONE platform gem from the artifacts the
# build cells staged, then gate it:
#
#   1. restore lib/ to the pristine checkout (no earlier platform's
#      natives may leak into this gem — the 0.2.40 contamination class)
#   2. overlay the cell's ext artifact (lib/**)
#   3. per-minor completeness, from the plan's minors_by_platform: every
#      minor the SSOT declares for the platform must have its bundle —
#      <gem>_native_<maj>_<min>.<ext> (gem-namespaced, the post-#233
#      spelling: MRI derives the ext's Init symbol from the basename and
#      dlopens RTLD_GLOBAL, so a bare native_<min> is answerable by a
#      sibling gem's init on glibc) or the legacy native_<maj>_<min>.<ext>
#      (gems that have not renamed yet). A missing minor is a silent FFI
#      degradation on that Ruby, never a ship (ruby#645)
#   4. pack `rake gem:pack:<platform>` (no compile: the platform task
#      assembles from the staged natives)
#   5. glibc floor gate, from the plan's floors (supported.rb
#      glibc_floor_for): the packed gem's max GLIBC_2.X symbol version
#      must not exceed the documented floor (the leptris-ruby#2109
#      class — a build-env refresh silently re-binds newer versions)
#
# env: GEM, PLATFORM, MINORS_BY_PLATFORM, FLOORS, ARTIFACT_DIR
set -euo pipefail

GEM="${GEM:?GEM is required}"
PLATFORM="${PLATFORM:?PLATFORM is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM is required}"
FLOORS="${FLOORS:-}"
ARTIFACT_DIR="${ARTIFACT_DIR:?ARTIFACT_DIR (the downloaded ext artifact) is required}"

# 1. pristine lib/
git checkout -- lib
git clean -fdq lib

# 2. overlay the platform's staged per-minor natives. actions/upload-artifact
# stores a single downloadable directory's CONTENTS at the artifact root
# (`path: lib` => `<gem>/...`, no `lib/` prefix); accept both layouts for
# every caller — the gem directory is ${GEM}, never a literal.
if [ -d "${ARTIFACT_DIR}/lib/${GEM}" ]; then
  SRC="${ARTIFACT_DIR}/lib"
elif [ -d "${ARTIFACT_DIR}/${GEM}" ]; then
  SRC="${ARTIFACT_DIR}"
else
  echo "::error::ext artifact for ${PLATFORM} carries no lib/${GEM} directory"
  find "$ARTIFACT_DIR" -maxdepth 4 -print | head -40
  exit 1
fi
cp -R "${SRC}/." lib/

# 3. per-minor completeness from the plan output (never an inline list).
# The expected bundle naming is BUNDLE_GLOB when the caller sets one
# (native_bundle_check.sh — the eiko* per-minor layout, or a single
# Ruby-independent bundle), else the leptris <gem>_native_<flat>.* /
# legacy native_<flat>.* naming.
# shellcheck source=/dev/null
source "$(dirname "$0")/native_bundle_check.sh"
minors="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n "s/^${PLATFORM}://p" | tr '_' ' ')"
if [ -z "$minors" ]; then
  echo "::error::${PLATFORM} has no minors in the plan output"
  exit 1
fi
missing=""
if bundle_glob_is_per_minor; then
  for minor in $minors; do
    if ! bundle_present . "$GEM" "$minor"; then
      missing="${missing} $(bundle_name_for "$GEM" "$minor")"
    fi
  done
else
  if ! bundle_present . "$GEM" ""; then
    missing=" $(bundle_name_for "$GEM" "")"
  fi
fi
if [ -n "$missing" ]; then
  echo "::error::${PLATFORM} is missing its native bundle(s):${missing}"
  echo "::error::a missing minor is a silent FFI degradation on that Ruby — blocking publication"
  find lib -type f \( -name '*.so' -o -name '*.bundle' -o -name '*.dylib' -o -name '*.dll' \) | sort | sed 's/^/  staged: /'
  exit 1
fi
echo "${PLATFORM}: bundle set complete [${minors}]"

# 4. pack from the staged natives
rm -rf pkg
bundle exec rake "gem:pack:${PLATFORM}"
gems="$(find pkg -maxdepth 1 -name '*.gem' | wc -l | tr -d ' ')"
if [ "$gems" != "1" ]; then
  echo "::error::expected exactly one packed gem for ${PLATFORM}, found ${gems}"
  ls -la pkg || true
  exit 1
fi
gemfile="$(find pkg -maxdepth 1 -name '*.gem' | head -1)"
echo "packed ${gemfile}"

# 5. gnu glibc floor gate (no floor entry = musl/darwin/mingw: no gate)
floor="$(printf '%s\n' "$FLOORS" | tr ' ' '\n' | sed -n "s/^${PLATFORM}://p")"
if [ -n "$floor" ]; then
  rm -rf /tmp/floor-gate && mkdir -p /tmp/floor-gate
  # a .gem's OUTER container is a plain POSIX tar, not gzip; only
  # data.tar.gz inside is gzip
  tar xf "$gemfile" -C /tmp/floor-gate data.tar.gz
  tar xzf /tmp/floor-gate/data.tar.gz -C /tmp/floor-gate
  so_count="$(find /tmp/floor-gate -name '*.so' | wc -l | tr -d ' ')"
  if [ "$so_count" -lt 1 ]; then
    echo "::error::${PLATFORM}: the packed gem carries no .so — cannot gate its glibc floor"
    exit 1
  fi
  max="$(find /tmp/floor-gate -name '*.so' -exec strings {} \; \
          | grep -oE 'GLIBC_2\.[0-9]+' | sort -uV | tail -1 || true)"
  if [ -z "$max" ]; then
    echo "::error::${PLATFORM}: no GLIBC symbol versions found in the gem's .so files — not gnu ELF artifacts"
    exit 1
  fi
  minor="${max#GLIBC_2.}"
  echo "${PLATFORM} max glibc symbol version: ${max} (floor 2.${floor}, ${so_count} .so files)"
  if [ "$minor" -gt "$floor" ]; then
    echo "::error::${PLATFORM} binds ${max}; the documented floor is 2.${floor} (supported.rb glibc_floor_for) — a build-env change narrowed the gnu floor"
    exit 1
  fi
  echo "${PLATFORM} glibc floor gate: OK (${max} <= 2.${floor})"
fi
