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
  if ruby -rrubygems/package -rrubygems -e '
      spec = Gem::Package.new(ARGV[0]).spec
      exit(Gem::Platform.match_spec?(spec) ? 0 : 1)
    ' "$gemfile"; then
    bash .org-shared/.github/scripts/native_install_smoke.sh "$gemfile"
  else
    # A host-incompatible platform alias: leptris-ruby ships a legacy
    # x64-mingw32 gem beside x64-mingw-ucrt, and a Ruby 3.3+ Windows
    # host reports x64-mingw-ucrt — RubyGems refuses to activate the
    # legacy tag (gem install --force succeeds, find_by_name/require
    # cannot see it). The install+require round trip cannot exercise
    # the alias here; verify the package carries the payload instead:
    # the declared platform, this minor's native bundle, and the
    # engine library. The installable twin gets the full round trip.
    echo "${plat}: not installable on this host ($(ruby -rrubygems -e 'print Gem::Platform.local')) — structural verify only"
    ruby -rrubygems/package -rrubygems -e '
      gemfile, gem_name, minor, plat = ARGV
      spec = Gem::Package.new(gemfile).spec
      abort "#{gemfile}: packaged platform #{spec.platform} != #{plat}" unless spec.platform.to_s == plat
      minor_us = minor.tr(".", "_")
      # The bundle is gem-namespaced since #793 (leptris_native_<minor>;
      # the shared Init symbol used to collide across tris gems under
      # RTLD_GLOBAL). Legacy un-namespaced names stay accepted for gems
      # that have not migrated yet.
      bundle = spec.files.grep(%r{\Alib/(?:[^/]+/)*(?:#{Regexp.escape(gem_name)}_)?native_#{minor_us}\.(?:so|bundle)\z})
      abort "#{gemfile}: no #{gem_name}_native_#{minor_us} bundle in the package" if bundle.empty?
      engine = spec.files.grep(%r{\Alib/(?:[^/]+/)*(?:lib)?#{Regexp.escape(gem_name)}\.(?:so|dylib|dll)\z})
      abort "#{gemfile}: no #{gem_name} engine library in the package" if engine.empty?
      puts "#{plat}: payload OK (bundle #{bundle.first}, engine #{engine.first})"
    ' "$gemfile" "$GEM" "$minor" "$plat"
  fi
  echo "::endgroup::"
done
