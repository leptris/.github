#!/usr/bin/env bash
# native_install_smoke.sh — install ONE assembled (not yet published)
# .gem locally and round-trip it: the pre-publish gate. The gem repo's
# scripts/gem_smoke.rb is the round trip; scripts/gem_verify.rb (when
# the repo carries it) is the packaging-doctrine check. Uninstalls
# afterwards so the next minor starts clean.
#
# usage: native_install_smoke.sh <gem-file>
# env: GEM (the gem name, for the uninstall)
set -euo pipefail

gemfile="${1:?usage: native_install_smoke.sh <gem-file>}"
GEM="${GEM:?GEM is required}"

echo "installing ${gemfile} (ruby ${RUBY_VERSION:-?})"
gem install --local "$gemfile" --force --no-document
if [ -f scripts/gem_verify.rb ]; then
  ruby scripts/gem_verify.rb
fi
ruby scripts/gem_smoke.rb
gem uninstall "$GEM" -a -x --force >/dev/null 2>&1 || true
