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
# Reached through native_sh_bootstrap.sh: alpine images ship no bash, so
# the container is entered with sh and bash is installed first there.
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
  # builds with the DISTRO ruby: install it before the toolchain.
  # ruby-full ships no bundler on a plain debian base, and the Gemfile
  # path below runs `bundle install` — take the distro's own
  # ruby-bundler package (never a hand-installed Bundler; its version
  # then flows through the scratch-lock logic below), with a gem
  # install as the last resort when the package is absent.
  if ! command -v ruby >/dev/null 2>&1; then
    apt-get install -y -qq --no-install-recommends ruby-full ruby-dev ruby-bundler \
      || apt-get install -y -qq --no-install-recommends --fix-missing ruby-full ruby-dev
    if ! command -v bundle >/dev/null 2>&1; then
      apt-get install -y -qq --no-install-recommends ruby-bundler \
        || gem install bundler --no-document
    fi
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

# git exists only now — a plain debian base (the riscv64 leg) installs
# it with the toolchain above, so the safe.directory mark must follow
git config --global --add safe.directory /work

if [ -f Gemfile ]; then
  # Bundler writes its lockfile next to the Gemfile, and /work is shared
  # by EVERY minor's container: a lockfile written there is read back by
  # the next minor's differently-versioned Bundler. Worse, Bundler
  # switches versions BY ITSELF when a lockfile's BUNDLED WITH differs
  # from its own — that is the yeptris-ruby#516 failure: a 3.3 container
  # rewrote BUNDLED WITH to 2.5.22, and the 4.x containers then installed
  # Bundler 2.5.22 and died on Pathname::SEPARATOR_PAT (removed in
  # Ruby 3.4). So every container gets its OWN Gemfile copy — and
  # therefore its own lockfile — in a scratch dir outside /work, and a
  # committed lock is reused only when its Bundler matches the image's.
  # Nothing is ever written to /work/Gemfile.lock and no Bundler version
  # is ever installed by hand.
  scratch="$(mktemp -d)"
  # eval_gemfile keeps the repo Gemfile byte-identical AND keeps its
  # `gemspec` resolving against /work (a gemspec copied or symlinked next
  # to the scratch Gemfile would not: require_relative inside a gemspec
  # follows the path the gemspec was loaded from). The lockfile bundler
  # writes lands next to THIS Gemfile, i.e. in the scratch dir.
  printf 'eval_gemfile "%s/Gemfile"\n' "$PWD" > "${scratch}/Gemfile"
  if [ -f Gemfile.lock ]; then
    want_bundler="$(awk '/^BUNDLED WITH$/{getline; gsub(/[[:space:]]/,""); print; exit}' Gemfile.lock || true)"
    # Bundler 4 prints the bare version, Bundler 2 "Bundler version x.y.z"
    have_bundler="$(bundle --version 2>/dev/null | grep -oE '[0-9]+(\.[0-9]+)+' | head -1 || true)"
    if [ -n "${want_bundler:-}" ] && [ "${want_bundler}" = "${have_bundler:-}" ]; then
      # same Bundler: the committed lock is reusable as it stands
      cp Gemfile.lock "${scratch}/Gemfile.lock"
    else
      # A lockfile whose BUNDLED WITH differs makes Bundler switch
      # versions by itself — Bundler 4 installs the locked 2.5.22 and
      # re-execs, and 2.5.22 dies on Pathname::SEPARATOR_PAT under
      # Ruby >= 3.4 (the yeptris-ruby#516 crash, reproduced on
      # ruby:4.0 + a 2.5.22 lock). Resolve from the Gemfile instead:
      # build dependencies only, and the resolved lock never leaves the
      # scratch dir.
      echo "Gemfile.lock was written by Bundler ${want_bundler:-?}; this image ships ${have_bundler:-?} — resolving from the Gemfile (scratch lockfile only)"
    fi
  fi
  export BUNDLE_GEMFILE="${scratch}/Gemfile"

  # the installed gems live in the container's own filesystem (not the
  # mounted workspace), so every container run installs its own
  bundle install --jobs 4 --retry 3
  runner=(bundle exec rake)
else
  # a repo without a Gemfile: default gems only
  runner=(rake)
fi

# the engine build is Ruby-independent: only the FIRST minor of a cell
# compiles it (compile); every further minor builds only its extension
# against the engine already in the workspace (ext)
if [ "$stage" = "compile" ]; then
  "${runner[@]}" compile
else
  "${runner[@]}" native:ext
fi
