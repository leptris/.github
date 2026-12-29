#!/usr/bin/env bash
# native_verify_linux.sh — verify-gems linux-all cell: install + round
# trip the assembled x86_64 gnu and musl platform gems under every minor
# they claim, and the ruby-platform source gem, inside containers whose
# images come from the resolve-toolchain output (the same images the
# build cells used).
#
# env: GEM, VERSION, MINORS_BY_PLATFORM, TOOLCHAIN, TOOLCHAIN_KEYS,
#      SMOKE_SCRIPT (default scripts/gem_smoke.rb),
#      SOURCE_VERIFY (default true; false = skip the ruby-platform
#      source-gem container install — a compile-on-install source gem
#      that needs a toolchain the verify container lacks, e.g. Rust)
set -euo pipefail

GEM="${GEM:?GEM is required}"
VERSION="${VERSION:-}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM is required}"
TOOLCHAIN="${TOOLCHAIN:?TOOLCHAIN (the resolve-toolchain images output) is required}"
TOOLCHAIN_KEYS="${TOOLCHAIN_KEYS:?TOOLCHAIN_KEYS (the plan output) is required}"
SOURCE_VERIFY="${SOURCE_VERIFY:-true}"

verify_platform() {
  local plat="$1"
  local minors key image gemfile
  minors="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n "s/^${plat}://p" | tr '_' ' ')"
  if [ -z "$minors" ]; then
    echo "${plat}: not in the plan — skipping its container verify"
    return 0
  fi
  key="$(printf '%s' "$TOOLCHAIN_KEYS" | jq -r --arg p "$plat" '.[$p] // empty')"
  if [ -z "$key" ]; then
    echo "::error::no toolchain key for ${plat} in the plan output"
    exit 1
  fi
  gemfile="$(find pkg -maxdepth 1 -name "${GEM}-*-${plat}.gem" 2>/dev/null | head -1 || true)"
  if [ -z "$gemfile" ]; then
    echo "::error::no packed gem for ${plat} to verify"
    exit 1
  fi
  for minor in $minors; do
    image="$(printf '%s' "$TOOLCHAIN" | jq -r --arg k "$key" --arg m "$minor" '.[$k][$m] // empty')"
    if [ -z "$image" ]; then
      echo "::error::no toolchain image for ${plat} ruby ${minor}"
      exit 1
    fi
    echo "::group::verify ${plat} under ruby ${minor} (${image})"
    # alpine images ship no bash: enter through the sh bootstrap.
    # PLATFORM rides along: on ruby 3.0-3.2 (RubyGems 3.2-3.4) an
    # unpinned dependency install in a glibc container matches the
    # dependency's musl variant (both parse as "linux") — the install
    # script pins runtime dependencies to the platform under test.
    docker run --rm -v "$PWD:/w" -w /w -e GEM -e BUNDLE_WITHOUT -e SMOKE_SCRIPT \
      -e PLATFORM="$plat" \
      "$image" sh /w/.org-shared/.github/scripts/native_sh_bootstrap.sh \
      /w/.org-shared/.github/scripts/native_container_verify.sh "$gemfile"
    echo "::endgroup::"
  done
}

verify_platform "x86_64-linux-gnu"
verify_platform "x86_64-linux-musl"

# the ruby-platform source gem: "<gem>-<digits and dots>.gem" — no
# platform suffix. A prebuilt platform gem also matches a bare
# "-[0-9]*" glob and sorts first (teptris-0.3.39.5-aarch64-linux-gnu
# before teptris-0.3.39.5), so the pick must anchor on the version.
if [ "$SOURCE_VERIFY" != "true" ]; then
  echo "ruby-platform source gem verify skipped (SOURCE_VERIFY=${SOURCE_VERIFY})"
  exit 0
fi
srcgem="$(find pkg -maxdepth 1 -name "${GEM}-*.gem" 2>/dev/null \
  | grep -E "/${GEM}-[0-9][0-9.]*\.gem\$" | head -1 || true)"
if [ -z "$srcgem" ]; then
  echo "::error::no ruby-platform source gem in pkg/ to verify"
  exit 1
fi
gnu_key="$(printf '%s' "$TOOLCHAIN_KEYS" | jq -r '."x86_64-linux-gnu" // empty')"
first_minor="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n 's/^x86_64-linux-gnu://p' | tr '_' '\n' | head -1)"
image="$(printf '%s' "$TOOLCHAIN" | jq -r --arg k "$gnu_key" --arg m "$first_minor" '.[$k][$m] // empty')"
if [ -n "$image" ]; then
  echo "::group::verify source gem under ruby ${first_minor} (${image})"
  docker run --rm -v "$PWD:/w" -w /w -e GEM -e BUNDLE_WITHOUT -e SMOKE_SCRIPT \
    -e PLATFORM="x86_64-linux-gnu" \
    "$image" sh /w/.org-shared/.github/scripts/native_sh_bootstrap.sh \
    /w/.org-shared/.github/scripts/native_container_verify.sh "$srcgem"
  echo "::endgroup::"
else
  echo "::warning::no gnu toolchain image for ruby ${first_minor} — source gem container verify skipped"
fi
