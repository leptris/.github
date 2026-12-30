# RubyGems 3.2 (Ruby 3.0) parses a linux platform string with the
# negative lookahead /linux-?((?!gnu)\w+)?/ (lib/rubygems/platform.rb),
# which drops the "gnu" suffix to a nil version — and a nil version
# matches EVERY linux variant (the === rule: "@version.nil? or
# other.version.nil? or @version == other.version"). So
# `gem install --platform x86_64-linux-gnu` on Ruby 3.0 can resolve the
# musl variant of a dependency: the teptris verify-gems (linux-all)
# ruby 3.0 cell installed yeptris-0.6.121.0-x86_64-linux-musl inside a
# glibc container (2026-12-29). RubyGems >= 3.3 parse linux-gnu
# natively (normalized_linux_version) — restore the version after the
# old parser runs, and only there.
#
# Loaded via RUBYOPT=-r<this file> (exported by native_install_smoke.sh
# and native_registry_smoke.sh for the whole script — installs, the
# dependency queries and the smoke — on RubyGems < 3.3).
begin
  require "rubygems"
rescue LoadError
  # no rubygems in this interpreter: nothing to patch
end

if defined?(Gem::Platform) &&
   Gem::Version.new(Gem::VERSION) < Gem::Version.new("3.3")
  module RubygemsLinuxGnuPlatform
    def initialize(arch)
      super
      if arch.is_a?(String) && (m = arch.match(/-linux-(gnu\w*)\z/))
        @version = m[1]
      end
    end
  end
  Gem::Platform.prepend(RubygemsLinuxGnuPlatform)
  # RubyGems boots before RUBYOPT -r files run and has already parsed
  # the gemspec stub lines with the old rule; the StubSpecification
  # cache then pins full_name to ...-x86_64-linux (version nil) and the
  # gnu gem directory ...-x86_64-linux-gnu never resolves on require.
  # Drop the cache so every stub is recomputed through the patched
  # parser (verified on Ruby 3.0.7 / RubyGems 3.2.33: before reset
  # Gem::Specification.stubs full_name = yeptris-0.6.121.0-x86_64-linux,
  # after reset = yeptris-0.6.121.0-x86_64-linux-gnu).
  Gem::Specification.reset if defined?(Gem::Specification) &&
                              Gem::Specification.respond_to?(:reset)
end
