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
# Loaded via RUBYOPT=-r<this file> on the platform-pinned gem commands.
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

  # RubyGems 3.2 builds its installed-stub index while `require
  # "rubygems"` runs — before this file can prepend (Gem::Platform
  # does not exist yet) — so @@stubs holds the nil-version linux
  # platform. Activation then recomputes full_name as
  # ...-x86_64-linux, misses the installed ...-x86_64-linux-gnu gem
  # dir, and `require` raises LoadError (2026-12-30: the teptris
  # verify-gems ruby 3.0 cell's smoke still failed with the prelude
  # exported via RUBYOPT, then fell back to installing yeptris-musl).
  # Rebuild the caches with the patched parser.
  Gem::Specification.reset
end
