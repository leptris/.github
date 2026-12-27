#!/usr/bin/env bash
# native_publish_gate.sh — the publish completeness gate, derived ONLY
# from the plan outputs (never a hardcoded platform list): every
# platform the SSOT declares must have its packed gem in pkg/, and
# every platform gem must carry its declared per-minor bundles. This is
# the incident guard that failed once in leptris-ruby (#745) and once
# in yeptris (0.6.117.0) while three divergent copies of it existed.
#
# env: GEM, VERSION, PLATFORM_LIST, MINORS_BY_PLATFORM
set -euo pipefail

GEM="${GEM:?GEM is required}"
PLATFORM_LIST="${PLATFORM_LIST:?PLATFORM_LIST (the plan output) is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM (the plan output) is required}"
VERSION="${VERSION:-}"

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
  for minor in $minors; do
    flat="${minor/./_}"
    # gem-namespaced (the post-#233 contract: the ext's Init symbol is
    # derived from the basename, so a bare native_<min> collides with a
    # sibling gem under RTLD_GLOBAL) or the legacy bare spelling for a
    # gem that has not renamed yet
    if ! find /tmp/publish-gate \( -name "${GEM}_native_${flat}.*" -o -name "native_${flat}.*" \) | grep -q .; then
      missing="${missing} ${GEM}_native_${flat}"
    fi
  done
  if [ -n "$missing" ]; then
    echo "::error::${gemfile} is missing per-minor bundles:${missing}"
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
