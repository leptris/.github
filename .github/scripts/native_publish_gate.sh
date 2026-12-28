#!/usr/bin/env bash
# native_publish_gate.sh — the publish completeness gate, derived ONLY
# from the plan outputs (never a hardcoded platform list): every
# platform the SSOT declares must have its packed gem in pkg/, and
# every platform gem must carry its declared per-minor bundles. This is
# the incident guard that failed once in leptris-ruby (#745) and once
# in yeptris (0.6.117.0) while three divergent copies of it existed.
#
# env: GEM, VERSION, PLATFORM_LIST, MINORS_BY_PLATFORM, BUNDLE_GLOB (optional)
set -euo pipefail

GEM="${GEM:?GEM is required}"
PLATFORM_LIST="${PLATFORM_LIST:?PLATFORM_LIST (the plan output) is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM (the plan output) is required}"
VERSION="${VERSION:-}"

# shellcheck source=/dev/null
source "$(dirname "$0")/native_bundle_check.sh"

rc=0
checked=0

for plat in $PLATFORM_LIST; do
  gems=(pkg/"${GEM}"-*-"${plat}".gem)
  if [ "${#gems[@]}" -lt 1 ] || [ ! -e "${gems[0]}" ]; then
    echo "::error::no packed gem for platform ${plat} — the plan declares it, so a build/assemble cell failed silently"
    rc=1
    continue
  fi
  gemfile="${gems[0]}"
  minors="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n "s/^${plat}://p" | tr '_' ' ')"
  if [ -z "$minors" ]; then
    echo "::error::${plat} has no minors in the plan output"
    rc=1
    continue
  fi
  rm -rf /tmp/publish-gate && mkdir -p /tmp/publish-gate
  # a .gem's OUTER container is a plain POSIX tar, not gzip
  if ! tar xf "$gemfile" -C /tmp/publish-gate data.tar.gz 2>/dev/null; then
    echo "::error::${gemfile} is not a readable gem archive"
    rc=1
    continue
  fi
  tar xzf /tmp/publish-gate/data.tar.gz -C /tmp/publish-gate
  missing=""
  if bundle_glob_is_per_minor; then
    for minor in $minors; do
      if ! bundle_present /tmp/publish-gate "$GEM" "$minor"; then
        missing="${missing} $(bundle_name_for "$GEM" "$minor")"
      fi
    done
  else
    # one Ruby-independent bundle shared by every minor
    if ! bundle_present /tmp/publish-gate "$GEM" ""; then
      missing=" $(bundle_name_for "$GEM" "")"
    fi
  fi
  if [ -n "$missing" ]; then
    echo "::error::${gemfile} is missing its native bundle(s):${missing}"
    rc=1
  else
    echo "${plat}: complete [${minors}]"
    checked=$((checked + 1))
  fi
done

# the ruby-platform source gem must be there too (its file name carries
# no platform suffix: <gem>-<version>.gem)
if ! ls pkg/"${GEM}"-[0-9]*.gem >/dev/null 2>&1; then
  echo "::error::no ruby-platform source gem (pkg/${GEM}-<version>.gem) in pkg/"
  rc=1
fi

if [ "$checked" -lt 1 ]; then
  echo "::error::no platform gem found to gate — the plan platform list was empty or nothing was assembled"
  rc=1
fi
exit "$rc"
