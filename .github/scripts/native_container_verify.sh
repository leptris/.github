#!/usr/bin/env bash
# native_container_verify.sh — runs INSIDE a verify container: adds the
# build toolchain (the source gem compiles at install), then installs
# and round-trips the given assembled gem.
set -euo pipefail

gemfile="${1:?usage: native_container_verify.sh <gem-file>}"
export BUNDLE_WITHOUT="${BUNDLE_WITHOUT:-benchmark}"

if [ -f /etc/alpine-release ]; then
  apk add --no-cache build-base cmake >/dev/null
else
  apt-get update -qq >/dev/null
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    build-essential cmake >/dev/null
fi
# the riscv64-style legs riding a plain debian base carry the distro ruby
if ! command -v ruby >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    ruby-full ruby-dev >/dev/null
fi

bash /w/.org-shared/.github/scripts/native_install_smoke.sh "/w/${gemfile}"
