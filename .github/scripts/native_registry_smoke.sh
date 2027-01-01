#!/usr/bin/env bash
# native_registry_smoke.sh — install the PUBLISHED gem from rubygems.org
# on this platform/ruby and round-trip it (the post-publish smoke). Runs
# on a host runner or inside a container; the workspace must be the
# calling repo checkout so scripts/gem_smoke.rb is reachable.
#
# env: GEM; VERSION (empty = latest), GEM_PLATFORM (empty = host
#      default; legacy PLATFORM still read), IN_CONTAINER (1 inside a
#      container image); SMOKE_SCRIPT (default scripts/gem_smoke.rb)
set -euo pipefail

GEM="${GEM:?GEM is required}"
VERSION="${VERSION:-}"
# GEM_PLATFORM is the canonical name: on mswin rows ruby/setup-ruby's
# MSVC setup exports the Visual Studio `Platform=x64` variable into
# GITHUB_ENV, which on Windows collides case-insensitively with an env
# var named PLATFORM and silently rewrote it to "x64".
PLATFORM="${GEM_PLATFORM:-${PLATFORM:-}}"
IN_CONTAINER="${IN_CONTAINER:-0}"
SMOKE_SCRIPT="${SMOKE_SCRIPT:-scripts/gem_smoke.rb}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# RubyGems 3.2 (Ruby 3.0) drops a linux platform's "gnu" suffix to a nil
# version, which then matches every linux variant — this prelude restores
# it so `--platform x86_64-linux-gnu` resolves the gnu gem (2026-12-29:
# the teptris verify-gems linux-all ruby 3.0 cell installed
# yeptris-x86_64-linux-musl inside a glibc container).
# It must ride the smoke process too: the gnu gem installs under
# ...-x86_64-linux-gnu, while an unpatched RubyGems 3.2 recomputes that
# spec's full_name as ...-x86_64-linux (version nil) at activation,
# misses its gem dir, and the smoke's require LoadError falls back to
# installing the musl variant (2026-12-30: the same cell aborted in
# ensure_runtime_deps with libc.musl-x86_64.so.1).
GNU_PLATFORM_PRELUDE="${SCRIPT_DIR}/rubygems_linux_gnu_platform.rb"
export RUBYOPT="-r${GNU_PLATFORM_PRELUDE}${RUBYOPT:+ ${RUBYOPT}}"

if [ -z "$VERSION" ]; then
  VERSION="$(curl -fsSL "https://rubygems.org/api/v1/versions/${GEM}/latest.json" \
    | sed -E 's/.*"version":"([^"]+)".*/\1/')"
  [ -n "$VERSION" ] || { echo "::error::could not resolve the latest ${GEM} version"; exit 1; }
fi
echo "smoking ${GEM} ${VERSION} (platform '${PLATFORM:-host}', ruby ${RUBY_VERSION:-?})"

if [ "$IN_CONTAINER" = "1" ]; then
  # a leg whose base image is a plain distro (no official ruby image)
  if ! command -v gem >/dev/null 2>&1; then
    apt-get update -qq >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ruby-full >/dev/null
  fi
  # a compiler for the runtime dependencies that build from source on
  # newer rubies (ffi from 4.1 on: its prebuilt gems stop at < 4.1.dev;
  # libffi includes <linux/limits.h>, hence linux-headers on alpine).
  # The official ruby images already carry one; alpine and the plain
  # distro bases do not — a user there needs it too.
  # cmake on alpine: a runtime dependency with no prebuilt gem for the
  # musl platform (yeptris on s390x-linux-musl) compiles its native
  # engine with cmake at install. Without cmake that build leaves the
  # library unloadable, `require` raises LoadError, and the binding
  # reinstalls the dependency from source a second time (a ~6 min
  # rebuild under qemu on the s390x cell) — the first build must be
  # able to finish.
  if [ -f /etc/alpine-release ]; then
    apk add --no-cache build-base linux-headers cmake >/dev/null
  elif ! command -v gcc >/dev/null 2>&1; then
    apt-get update -qq >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends build-essential >/dev/null
  fi
fi

# mswin Ruby ships gem.cmd only (no extensionless `gem` binstub for
# Git Bash): drive RubyGems' own CLI runner through the interpreter
# there so the same `gem ...` invocations work on every host cell.
# Defined AFTER the container setup block above: there `command -v gem`
# must see the real (missing) binstub so a plain-distro container
# (debian:trixie riscv64) installs ruby-full first — a `gem` shell
# function defined earlier would satisfy `command -v gem` and skip the
# install, leaving `ruby: command not found` when the function runs.
if ! command -v gem >/dev/null 2>&1; then
  gem() { ruby -rrubygems/gem_runner -e 'Gem::GemRunner.new.run(ARGV)' -- "$@"; }
fi

retry() {
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if "$@"; then
      return 0
    fi
    if [ "$attempt" = "6" ]; then
      return 1
    fi
    # latest.json can lead the installable index by a minute or two
    # right after a release — retry through the propagation
    echo "attempt ${attempt} failed; retrying"
    sleep 25
  done
}

case "$PLATFORM" in
  *musl)
    # rubygems resolution on musl can fall through to the glibc gem —
    # fetch the musl gem file and install it locally, which bypasses
    # matching entirely. --force installs the local gem without
    # resolving its runtime dependencies (--local would fail on them:
    # a gem with runtime dependencies — teptris -> yeptris — cannot
    # see them in the local cache), so install each declared runtime
    # dependency from rubygems.org the way a real user installs (the
    # gem under test is the local file), pinned to the platform under
    # test (ruby 3.0-3.2's RubyGems matches a dependency's glibc
    # variant inside a musl container, both parse as "linux").
    retry gem fetch "$GEM" -v "$VERSION" --platform "$PLATFORM"
    gem install --local "./${GEM}-${VERSION}-${PLATFORM}.gem" --force --no-document
    while IFS=$'\t' read -r dep_name dep_req; do
      [ -n "$dep_name" ] || continue
      echo "installing runtime dependency ${dep_name} (${dep_req})"
      retry gem install "$dep_name" -v "${dep_req}" --platform "${PLATFORM}" --no-document
    done < <(ruby -rrubygems -e '
      spec = Gem::Specification.find_by_name(ARGV[0])
      spec.runtime_dependencies.each { |dep| puts "#{dep.name}\t#{dep.requirement}" }
    ' "$GEM")
    ;;
  "")
    retry gem install "$GEM" --version "$VERSION" --no-document
    ;;
  *)
    # fetch the platform gem file and install it locally with --force
    # (runtime dependencies installed explicitly below, pinned to
    # $PLATFORM: on ruby 3.0-3.2's RubyGems an unpinned dependency
    # install inside a glibc container matches the dependency's musl
    # variant — both parse as "linux").
    retry gem fetch "$GEM" -v "$VERSION" --platform "$PLATFORM"
    gem install --local "./${GEM}-${VERSION}-${PLATFORM}.gem" --force --no-document
    while IFS=$'\t' read -r dep_name dep_req; do
      [ -n "$dep_name" ] || continue
      echo "installing runtime dependency ${dep_name} (${dep_req})"
      retry gem install "$dep_name" -v "${dep_req}" --platform "${PLATFORM}" --no-document
    done < <(ruby -rrubygems -e '
      spec = Gem::Specification.find_by_name(ARGV[0])
      spec.runtime_dependencies.each { |dep| puts "#{dep.name}\t#{dep.requirement}" }
    ' "$GEM")
    # a platform leg MUST resolve the platform gem: a just-pushed
    # platform file can lag the resolver index (rubygems falls back to
    # the pure gem silently). The check is the filesystem — the unpack
    # dir carries the platform suffix.
    gem_home="$(gem env home 2>/dev/null || gem env gemdir)"
    if ! ls -d "${gem_home}"/gems/"${GEM}"-*-"${PLATFORM}" >/dev/null 2>&1; then
      echo "::error::resolved gem is not the ${PLATFORM} platform gem (index lag?)"
      ls -d "${gem_home}"/gems/"${GEM}"-* || true
      exit 1
    fi
    ;;
esac

ruby "$SMOKE_SCRIPT"
