#!/usr/bin/env bash
# native_install_smoke.sh — install ONE assembled (not yet published)
# .gem locally and round-trip it: the pre-publish gate. The gem repo's
# smoke script (SMOKE_SCRIPT, default scripts/gem_smoke.rb) is the
# round trip; scripts/gem_verify.rb (when the repo carries it) is the
# packaging-doctrine check. Uninstalls afterwards so the next minor
# starts clean.
#
# usage: native_install_smoke.sh <gem-file>
# env: GEM (the gem name, for the uninstall); SMOKE_SCRIPT (default
#      scripts/gem_smoke.rb)
set -euo pipefail

gemfile="${1:?usage: native_install_smoke.sh <gem-file>}"
GEM="${GEM:?GEM is required}"
SMOKE_SCRIPT="${SMOKE_SCRIPT:-scripts/gem_smoke.rb}"

# mswin Ruby ships gem.cmd only (no extensionless `gem` binstub for
# Git Bash): drive RubyGems' own CLI runner through the interpreter
# there so the same `gem ...` invocations work on every host cell.
if ! command -v gem >/dev/null 2>&1; then
  gem() { ruby -rrubygems/gem_runner -e 'Gem::GemRunner.new.run(ARGV)' -- "$@"; }
fi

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

echo "installing ${gemfile} (ruby ${RUBY_VERSION:-?})"
gem install --local "$gemfile" --force --no-document

# --force installs the gem WITHOUT resolving its runtime dependencies.
# A platform gem with runtime dependencies (the eiko* super-model gems:
# eikomatrix -> eikomatrix-qr, eikopixel -> eikopixel-png, eikogram-svg ->
# leptris, ...) needs them present for the smoke to require the gem —
# install each declared runtime dependency from rubygems.org, the way a
# real user installs (the gem under test is the local file).
# PLATFORM (optional, the platform under test): ruby 3.0-3.2's RubyGems
# (3.2-3.4) matches a dependency's musl variant inside a glibc container
# — both parse as "linux" — so pin the dependency install to the
# platform under test when the caller knows it.
while IFS=$'\t' read -r dep_name dep_req; do
  [ -n "$dep_name" ] || continue
  echo "installing runtime dependency ${dep_name} (${dep_req})"
  if [ -n "${PLATFORM:-}" ]; then
    gem install "$dep_name" -v "${dep_req}" --platform "${PLATFORM}" --no-document
  else
    gem install "$dep_name" -v "${dep_req}" --no-document
  fi
done < <(ruby -rrubygems -e '
  spec = Gem::Specification.find_by_name(ARGV[0])
  spec.runtime_dependencies.each { |dep| puts "#{dep.name}\t#{dep.requirement}" }
' "$GEM")

if [ -f scripts/gem_verify.rb ]; then
  ruby scripts/gem_verify.rb
fi
ruby "$SMOKE_SCRIPT"
gem uninstall "$GEM" -a -x --force >/dev/null 2>&1 || true
