#!/usr/bin/env bash
# native_container.sh — runs INSIDE a build container (the workspace is
# mounted at /work and the org-shared scripts ride with it). Sets up the
# distro toolchain, installs the repo's bundle, and runs ONE build stage:
#
#   compile  the engine + the extension for the container's ruby — the
#            cell's FIRST minor runs this (the engine is Ruby-independent
#            and lands in the workspace, so later minors reuse it)
#   ext      only the extension for the container's ruby, against the
#            engine the first minor built (rake native:ext)
#
# usage: native_container.sh compile|ext
set -euo pipefail

stage="${1:?usage: native_container.sh compile|ext}"
case "$stage" in
  compile | ext) ;;
  *) echo "::error::unknown stage '${stage}'" >&2; exit 1 ;;
esac

cd /work
export BUNDLE_WITHOUT="${BUNDLE_WITHOUT:-benchmark}"
git config --global --add safe.directory /work

if [ -f /etc/alpine-release ]; then
  apk add --no-cache build-base bash curl ca-certificates git cmake ninja make gcc g++ python3 linux-headers
else
  # shellcheck source=/dev/null
  codename="$(. /etc/os-release && echo "${VERSION_CODENAME:-}")"
  # bullseye went EOL (Aug 2026): deb.debian.org froze main at the last
  # point release while the image carries newer security-pool packages —
  # point the suites at archive.debian.org, where they still live (the
  # leptris-ruby release train's verified dance). The cmake toolchain
  # comes from the archived backports suite: the engine needs >= 3.20 and
  # bullseye ships 3.18; cmake is a build tool, so its own libc needs
  # never touch the artifact's symbol floor.
  if [ "${codename}" = "bullseye" ]; then
    printf "deb http://archive.debian.org/debian bullseye main\ndeb http://archive.debian.org/debian-security bullseye-security main\n" \
      > /etc/apt/sources.list
    rm -f /etc/apt/sources.list.d/*.list
  fi
  apt-get -o Acquire::Check-Valid-Until=false update -qq \
    || apt-get -o Acquire::Check-Valid-Until=false --fix-missing update -qq
  # a leg no official ruby image serves (riscv64 rides debian:trixie)
  # builds with the DISTRO ruby: install it before the toolchain
  if ! command -v ruby >/dev/null 2>&1; then
    apt-get install -y -qq --no-install-recommends ruby-full ruby-dev \
      || apt-get install -y -qq --no-install-recommends --fix-missing ruby-full ruby-dev
  fi
  apt-get install -y -qq build-essential bash curl ca-certificates git \
    || apt-get install -y -qq --fix-missing build-essential bash curl ca-certificates git
  if [ "${codename}" = "bullseye" ]; then
    echo "deb http://archive.debian.org/debian bullseye-backports main" \
      > /etc/apt/sources.list.d/bullseye-backports.list
    apt-get -o Acquire::Check-Valid-Until=false update -qq \
      || apt-get -o Acquire::Check-Valid-Until=false --fix-missing update -qq
    apt-get install -y -qq -t bullseye-backports cmake \
      || apt-get install -y -qq -t bullseye-backports --fix-missing cmake \
      || apt-get install -y -qq cmake
  else
    apt-get install -y -qq --no-upgrade cmake ninja-build \
      || apt-get install -y -qq --no-upgrade --fix-missing cmake ninja-build \
      || apt-get install -y -qq cmake
  fi
  cmake --version | head -1
fi

# align the container's Bundler with the lockfile's BUNDLED WITH (a
# lock written by a newer Bundler than the image ships)
if [ -f Gemfile.lock ]; then
  want_bundler="$(awk '/^BUNDLED WITH$/{getline; gsub(/[[:space:]]/,""); print; exit}' Gemfile.lock || true)"
  have_bundler="$(bundle --version 2>/dev/null | awk '{print $3}' || true)"
  if [ -n "${want_bundler:-}" ] && [ "${want_bundler}" != "${have_bundler}" ]; then
    echo "installing the lockfile's Bundler ${want_bundler} (image has ${have_bundler})"
    gem install bundler -v "${want_bundler}" --no-document || true
  fi
fi

# the bundle lives in the container's own filesystem (not the mounted
# workspace), so every container run installs its own
bundle install --jobs 4 --retry 3

# the engine build is Ruby-independent: only the FIRST minor of a cell
# compiles it (compile); every further minor builds only its extension
# against the engine already in the workspace (ext)
if [ "$stage" = "compile" ]; then
  bundle exec rake compile
else
  bundle exec rake native:ext
fi
