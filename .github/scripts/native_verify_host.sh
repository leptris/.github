#!/usr/bin/env bash
# native_verify_host.sh — verify-gems host cell: for one ruby minor
# (the step's setup-ruby), install every assembled platform gem the
# cell owns that declares that minor, and round-trip it.
#
# usage: native_verify_host.sh <ruby-minor>
# env: GEM, PLATFORMS, MINORS_BY_PLATFORM
set -euo pipefail

minor="${1:?usage: native_verify_host.sh <ruby-minor>}"
GEM="${GEM:?GEM is required}"
PLATFORMS="${PLATFORMS:?PLATFORMS is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM is required}"

for plat in $PLATFORMS; do
  minors="$(printf '%s\n' "$MINORS_BY_PLATFORM" | tr ' ' '\n' | sed -n "s/^${plat}://p" | tr '_' ' ')"
  case " ${minors} " in
    *" ${minor} "*) ;;
    *) continue ;;
  esac
  gemfile="$(find pkg -maxdepth 1 -name "${GEM}-*-${plat}.gem" 2>/dev/null | head -1 || true)"
  if [ -z "$gemfile" ]; then
    echo "::error::no packed gem for ${plat} (expected for ruby ${minor})"
    exit 1
  fi
  echo "::group::verify ${plat} under ruby ${minor} (${gemfile})"
  bash .org-shared/.github/scripts/native_install_smoke.sh "$gemfile"
  echo "::endgroup::"
done
