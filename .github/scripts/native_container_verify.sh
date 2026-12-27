#!/usr/bin/env bash
# native_container_verify.sh — runs INSIDE a verify container: adds the
# build toolchain (the source gem compiles at install), then installs
# and round-trips the given assembled gem.
set -euo pipefail

gemfile="${1:?usage: native_container_verify.sh <gem-file>}"
export BUNDLE_WITHOUT="${BUNDLE_WITHOUT:-benchmark}"

if [ -f /etc/alpine-release ]; then
  # linux-headers: a runtime dependency that builds from source on newer
  # rubies (ffi from 4.1 on) includes <linux/limits.h>
  apk add --no-cache build-base cmake linux-headers >/dev/null
else
  # bullseye went EOL (Aug 2026): deb.debian.org froze main at the last
  # point release while the image carries newer security-pool packages —
  # the same archive.debian.org dance the build container does
  # (native_container.sh); the gnu verify cells ride bullseye for the
  # glibc floor
  # shellcheck source=/dev/null
  codename="$(. /etc/os-release && echo "${VERSION_CODENAME:-}")"
  if [ "${codename}" = "bullseye" ]; then
    printf "deb http://archive.debian.org/debian bullseye main\ndeb http://archive.debian.org/debian-security bullseye-security main\n" \
      > /etc/apt/sources.list
    rm -f /etc/apt/sources.list.d/*.list
    apt-get -o Acquire::Check-Valid-Until=false update -qq >/dev/null \
      || apt-get -o Acquire::Check-Valid-Until=false --fix-missing update -qq >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Check-Valid-Until=false install -y -qq --no-install-recommends \
      build-essential cmake >/dev/null \
      || DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Check-Valid-Until=false --fix-missing install -y -qq --no-install-recommends \
           build-essential cmake >/dev/null
  else
    apt-get update -qq >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      build-essential cmake >/dev/null
  fi
fi
# the riscv64-style legs riding a plain debian base carry the distro ruby
if ! command -v ruby >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    ruby-full ruby-dev >/dev/null
fi

bash /w/.org-shared/.github/scripts/native_install_smoke.sh "/w/${gemfile}"
