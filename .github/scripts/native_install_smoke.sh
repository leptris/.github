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

echo "installing ${gemfile} (ruby ${RUBY_VERSION:-?})"
if ! gem install --local "$gemfile" --force --no-document; then
  # --local resolves dependencies from the local cache only. A platform gem
  # with runtime dependencies (e.g. the eiko* super-model gems) needs
  # rubygems.org for them, the way a real user installs: retry with remote
  # dependency resolution (the gem under test is still the local file).
  echo "local install failed — retrying with remote dependency resolution"
  gem install "$gemfile" --force --no-document
fi
if [ -f scripts/gem_verify.rb ]; then
  ruby scripts/gem_verify.rb
fi
ruby "$SMOKE_SCRIPT"
gem uninstall "$GEM" -a -x --force >/dev/null 2>&1 || true
