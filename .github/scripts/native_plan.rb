#!/usr/bin/env ruby
# frozen_string_literal: true

# native_plan.rb — the shared release-plan reader for
# leptris/.github's native-gem-release.yml and native-gem-smoke.yml.
#
# Reads the gem repository's supported.rb — the SINGLE SOURCE
# OF TRUTH for the ruby minor list, the per-platform minor map, the
# canonical platform list and the glibc floors — validates it against
# the shared build topology, and emits every downstream job's inputs as
# GITHUB_OUTPUT key=value lines.
#
#   GEM=<gem> ruby -Ilib scripts/native_plan.rb >> "$GITHUB_OUTPUT"
#
# The supported.rb location is name-agnostic: lib/<gem>/supported.rb,
# the nested path of a hyphenated gem (eikomatrix-qr =>
# lib/eikomatrix/qr/supported.rb), or any lib/**/supported.rb the repo
# ships. The module is discovered by its contract methods, not by
# guessing a constant name from the gem name (so hyphenated gem names
# and nested <Namespace>::<Gem>::Supported modules both work).
#
# VERSION_FILE (optional env) names the repo's version file; empty =
# the conventional locations.
#
# Outputs (workflow names):
#   version             release version read from the checkout
#   minors_by_platform  "plat:min_a_min_b ..."  (workflow map shape)
#   platform_list       "plat plat ..."          (canonical RubyGems names)
#   floors              "plat:NN ..."            (glibc floor per gnu platform)
#   minors_default      "3.3 3.4 4.0"            (the modal minor set)
#   toolchain_matrix    JSON spec for actions/native-toolchain
#   toolchain_keys      JSON {platform: toolchain key}
#   native_matrix / musl_matrix / qemu_matrix   JSON matrix includes
#   assemble_matrix     JSON [{platform: ...}, ...]
#   build_action_matrix JSON [{platform, ruby_versions, os}, ...] (the build_action lane)
#   verify_matrix       JSON [{kind, os, platforms, minors, setup_ruby_prefix}, ...]
#   smoke_matrix        JSON [{kind, os, platform, minor, ruby_version, toolchain_key, qemu}]
#   has_native / has_musl / has_qemu             "true" | "false"
#
# Drift assertion: a platform (or a ruby minor shown on a host cell) in
# supported.rb that this shared workflow has no cell/step for FAILS here
# with the file to update — no workflow ever inlines a minor/platform/
# floor list.

require "json"

gem_name = ENV.fetch("GEM")
lib_dir = File.expand_path("lib")
$LOAD_PATH.unshift(lib_dir) unless $LOAD_PATH.include?(lib_dir)

# ---------------------------------------------------------------------
# Locate and load supported.rb, name-agnostically. A hyphenated gem's
# namespace is nested (eikomatrix-qr => lib/eikomatrix/qr/supported.rb);
# a repo whose layout differs can still put it anywhere under lib/.
# ---------------------------------------------------------------------
supported_candidates = [
  File.join("lib", gem_name, "supported.rb"),
  File.join("lib", gem_name.tr("-", "/"), "supported.rb")
]
supported_file = supported_candidates.find { |path| File.file?(path) } ||
                 Dir.glob("lib/**/supported.rb").min
if supported_file.nil?
  abort "native_plan: no supported.rb (looked in #{supported_candidates.join(', ')} " \
        "and lib/**/supported.rb — docs/ruby-native-release.md)"
end

# ---------------------------------------------------------------------
# The contract surface (docs/ruby-native-release.md): a module that
# responds to platforms, minors_for(platform) and glibc_floor_for(platform)
# (minors_map is optional — derived from platforms/minors_for when absent).
# <Gem>::Supported is the canonical home; the gem's top-level module is
# accepted while a repo migrates. The module is found by walking the
# constants the file just defined — never by Object.const_get on a name
# derived from the gem name, which breaks on hyphens (Eikomatrix-qr) and
# on nested namespaces (Eikomatrix::Qr::Supported).
# ---------------------------------------------------------------------
contract_methods = %i[platforms minors_for glibc_floor_for]
supported_module = lambda do |mod|
  return nil unless mod.is_a?(Module)
  return mod if contract_methods.all? { |name| mod.respond_to?(name) }

  if mod.const_defined?(:Supported, false)
    inner = mod.const_get(:Supported)
    return inner if inner.respond_to?(:platforms)
  end
  nil
end

before_consts = Object.constants
load File.expand_path(supported_file)

find_supported = lambda do |mod, depth|
  found = supported_module.call(mod)
  return found if found
  return nil if depth <= 0

  mod.constants(false).each do |name|
    begin
      inner = mod.const_get(name)
    rescue NameError, LoadError
      next
    end
    next unless inner.is_a?(Module)
    next if inner.name.to_s.start_with?("Gem::", "Bundler::")

    found = find_supported.call(inner, depth - 1)
    return found if found
  end
  nil
end

root = nil
supported = nil
(Object.constants - before_consts).each do |name|
  begin
    mod = Object.const_get(name)
  rescue NameError, LoadError
    next
  end
  supported = find_supported.call(mod, 3)
  if supported
    root = mod
    break
  end
end

unless supported
  abort "native_plan: #{supported_file} does not define a module " \
        "responding to #{contract_methods.join('/')} — the gem's " \
        "<Namespace>::Supported contract (docs/ruby-native-release.md)"
end

platforms = Array(supported.platforms).map(&:to_s)
abort "native_plan: supported.rb platforms is empty" if platforms.empty?

minors_for = lambda do |platform|
  list = Array(supported.minors_for(platform)).map(&:to_s)
  abort "native_plan: minors_for(#{platform.inspect}) is empty" if list.empty?
  list
end

# minors_map: canonical contract is a no-arg method returning the
# workflow string "plat:min_a_min_b ..."; a one-arg form taking the
# platform list and a Hash return are accepted.
minors_by_platform =
  if supported.respond_to?(:minors_map)
    method = supported.method(:minors_map)
    value = method.arity.zero? ? supported.minors_map : supported.minors_map(platforms)
    if value.is_a?(String)
      value
    else
      platforms.map do |platform|
        minors = Array(value[platform] || value[platform.to_sym])
        "#{platform}:#{minors.join('_')}"
      end.join(" ")
    end
  else
    platforms.map { |platform| "#{platform}:#{minors_for.call(platform).join('_')}" }.join(" ")
  end

floors = platforms.filter_map do |platform|
  floor = supported.glibc_floor_for(platform)
  floor.nil? ? nil : "#{platform}:#{floor}"
end.join(" ")

glibc_floor = lambda { |platform| supported.glibc_floor_for(platform) }

minors_default = platforms.map { |platform| minors_for.call(platform) }
                          .tally.max_by { |_list, count| count }
                          .then { |list, _count| list }

# ---------------------------------------------------------------------
# The shared build topology: canonical RubyGems platform name -> cell.
#
# Canonical names only: powerpc64le-linux-gnu (never ppc64le-...),
# riscv64-linux-gnu, both s390x-linux-gnu and s390x-linux-musl, and the
# gnu-suffixed x86_64/aarch64/arm forms. `family` is the Docker family
# PREFERENCE list for the toolchain action (first family with a tag for
# the minor wins; e.g. "bullseye bookworm" gives 3.x bullseye's glibc
# 2.31 floor and falls through to bookworm where bullseye stopped
# shipping, as it did at ruby 4.0). `image` pins a leg no official ruby
# image serves (riscv64 rides debian:trixie's distro ruby 3.3).
# `setup_ruby_prefix` is the host cell's ruby/setup-ruby version
# prefix: empty = RubyInstaller (plain `<minor>`, the mingw/ucrt ABI),
# "mswin-" = the MSVC build of Ruby (`mswin-<minor>`, e.g. `mswin-4.1`
# → ruby-4.1.0-x64-mswin64_140 from cache.ruby-lang.org with the
# vcpkg/vcvars toolchain; a different ABI the mingw/ucrt gems never
# match — RubyGems platform `x64-mswin64` vs `x64-mingw-ucrt`).
# ---------------------------------------------------------------------
TOPOLOGY = {
  "x86_64-linux-gnu" => {
    job: "build-native", kind: "docker", os: "ubuntu-22.04",
    family: "bullseye bookworm", arch: "amd64", qemu: ""
  },
  "aarch64-linux-gnu" => {
    job: "build-native", kind: "docker", os: "ubuntu-24.04-arm",
    family: "bullseye bookworm", arch: "arm64", qemu: ""
  },
  "arm-linux-gnu" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "bullseye bookworm", arch: "arm", qemu: "linux/arm/v7"
  },
  "powerpc64le-linux-gnu" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "bookworm", arch: "ppc64le", qemu: "linux/ppc64le"
  },
  "s390x-linux-gnu" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "trixie bookworm", arch: "s390x", qemu: "linux/s390x"
  },
  "riscv64-linux-gnu" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "", arch: "riscv64", qemu: "linux/riscv64",
    image: "debian:trixie"
  },
  "x86_64-linux-musl" => {
    job: "build-musl", kind: "docker", os: "ubuntu-latest",
    family: "alpine", arch: "amd64", qemu: ""
  },
  "aarch64-linux-musl" => {
    job: "build-musl", kind: "docker", os: "ubuntu-24.04-arm",
    family: "alpine", arch: "arm64", qemu: ""
  },
  "arm-linux-musl" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "alpine", arch: "arm", qemu: "linux/arm/v7"
  },
  "s390x-linux-musl" => {
    job: "build-qemu", kind: "docker", os: "ubuntu-latest",
    family: "alpine", arch: "s390x", qemu: "linux/s390x"
  },
  "x86_64-darwin" => {
    job: "build-native", kind: "host", os: "macos-15-intel", qemu: ""
  },
  "arm64-darwin" => {
    job: "build-native", kind: "host", os: "macos-15", qemu: ""
  },
  "x64-mingw32" => {
    job: "build-native", kind: "host-windows", os: "windows-latest", qemu: ""
  },
  "x64-mingw-ucrt" => {
    job: "build-native", kind: "host-windows", os: "windows-latest", qemu: ""
  },
  "aarch64-mingw-ucrt" => {
    job: "build-native", kind: "host-windows", os: "windows-11-arm", qemu: ""
  },
  "x64-mswin64" => {
    job: "build-native", kind: "host-windows", os: "windows-latest", qemu: "",
    setup_ruby_prefix: "mswin-"
  }
}.freeze

# The ruby minors for which the workflow carries static ruby/setup-ruby
# step pairs on host cells (macOS/Windows cannot run docker; setup-ruby
# is an action and cannot be called from a bash loop). A minor in
# supported.rb outside this catalogue FAILS the plan — add its step
# pair to native-gem-release.yml and this list together.
HOST_STEP_CATALOGUE = %w[3.0 3.1 3.2 3.3 3.4 4.0 4.1].freeze

unknown = platforms - TOPOLOGY.keys
unless unknown.empty?
  abort "native_plan: supported.rb lists platform(s) with no shared " \
        "workflow cell: #{unknown.join(', ')} — add the cell to " \
        "TOPOLOGY in leptris/.github/.github/scripts/native_plan.rb"
end

present = TOPOLOGY.select { |name, _| platforms.include?(name) }

host_minors = present.filter_map do |name, cell|
  next unless cell[:kind].to_s.start_with?("host")

  minors_for.call(name)
end.flatten.uniq

uncatalogued = host_minors - HOST_STEP_CATALOGUE
unless uncatalogued.empty?
  abort "native_plan: ruby minor(s) #{uncatalogued.join(', ')} have host " \
        "cells but no static setup-ruby step pair — add it to " \
        "HOST_STEP_CATALOGUE and .github/workflows/native-gem-release.yml " \
        "(leptris/.github)"
end

toolchain_key = lambda do |name|
  cell = TOPOLOGY.fetch(name)
  return "" unless cell[:kind] == "docker"

  cell[:image] ? "#{cell[:arch]}|image" : "#{cell[:arch]}|#{cell[:family]}"
end

# The glibc version each Docker ruby family carries. The verify-gems
# containers are chosen from the gem's declared glibc floor: a gem built
# on a newer base (e.g. the eiko* gems from the Ubuntu 22.04 rb-sys-dock
# image, glibc 2.34) cannot load inside a bullseye container (glibc
# 2.31), so a family whose glibc is below the platform's floor is
# skipped for the verify image. Leptris-family floors (<= 31) keep
# bullseye, as before.
FAMILY_GLIBC = {
  "bullseye" => 31,
  "bookworm" => 36,
  "trixie" => 41
}.freeze

verify_family = lambda do |name, cell|
  fams = cell[:family].to_s.split
  floor = glibc_floor.call(name)
  return fams if floor.nil? || fams.empty?

  kept = fams.select { |family| FAMILY_GLIBC.fetch(family, 0) >= floor.to_i }
  kept.empty? ? fams : kept
end

verify_toolchain_key = lambda do |name|
  cell = TOPOLOGY.fetch(name)
  return "" unless cell[:kind] == "docker"

  cell[:image] ? "#{cell[:arch]}|image" : "#{cell[:arch]}|#{verify_family.call(name, cell).join(' ')}"
end

# toolchain_matrix: distinct (arch, family-preference, minors) specs for
# the composite action; the action returns {key: {minor: image}}.
toolchain_entries = {}
present.each do |name, cell|
  next unless cell[:kind] == "docker"

  key = toolchain_key.call(name)
  entry = toolchain_entries[key] ||= {
    key: key, family: cell[:family].to_s, arch: cell[:arch].to_s,
    image: cell[:image].to_s, minors: []
  }
  entry[:minors] = (entry[:minors] + minors_for.call(name)).uniq.sort_by { |m| m.split(".").map(&:to_i) }
end

# the verify-gems containers' own keys (glibc-floor aware, see
# verify_family): add any not already in the matrix — for the
# platforms native_verify_linux.sh actually looks up (the linux-all
# leg container-verifies the x86_64 gnu + musl gems and the source
# gem). A floor-narrowed key for another platform would make the
# resolver demand an image that family never served (s390x-linux-gnu
# floor 41 → trixie, but ruby:3.1-trixie does not exist — the 3.1
# s390x gem builds on bookworm).
VERIFY_CONTAINER_PLATFORMS = %w[x86_64-linux-gnu x86_64-linux-musl].freeze
present.each do |name, cell|
  next unless cell[:kind] == "docker"
  next unless VERIFY_CONTAINER_PLATFORMS.include?(name)

  key = verify_toolchain_key.call(name)
  next if toolchain_entries.key?(key)

  toolchain_entries[key] = {
    key: key, family: verify_family.call(name, cell).join(" "), arch: cell[:arch].to_s,
    image: cell[:image].to_s,
    minors: minors_for.call(name).uniq.sort_by { |m| m.split(".").map(&:to_i) }
  }
end

def cell_row(name, cell, minors)
  row = {
    cell: name,
    os: cell[:os],
    kind: cell[:kind],
    platform: name,
    minors: minors.join(" "),
    first_minor: minors.first,
    qemu: cell[:qemu].to_s,
    setup_ruby_prefix: cell[:setup_ruby_prefix].to_s
  }
  if cell[:kind] == "docker"
    row[:toolchain_key] = cell[:image] ? "#{cell[:arch]}|image" : "#{cell[:arch]}|#{cell[:family]}"
    row[:family] = cell[:family].to_s
    row[:arch] = cell[:arch].to_s
  end
  row
end

rows = present.map { |name, cell| cell_row(name, cell, minors_for.call(name)) }

native_matrix = rows.select { |row| TOPOLOGY.fetch(row[:cell])[:job] == "build-native" }
musl_matrix = rows.select { |row| TOPOLOGY.fetch(row[:cell])[:job] == "build-musl" }
qemu_matrix = rows.select { |row| TOPOLOGY.fetch(row[:cell])[:job] == "build-qemu" }

assemble_matrix = present.keys.map { |name| { platform: name } }

# build_action_matrix: one cell per platform for the generic
# build_action lane (a gem whose cross-build is a composite action —
# rb-sys-dock, ... — instead of the C-engine rake-compiler cells).
# ruby_versions is the comma-separated minor list the action's
# `ruby-versions` input takes (the rb-sys-dock cross-gem interface).
build_action_matrix = present.keys.map do |name|
  {
    platform: name,
    ruby_versions: minors_for.call(name).join(","),
    os: "ubuntu-latest"
  }
end

# verify_matrix: the pre-publish install + round-trip cells. Host cells
# verify the platform gem(s) on the runner itself; linux-all verifies
# the x86_64 gnu + musl gems and the source gem inside containers.
# Each host group's setup-ruby prefix is the one its platforms carry in
# TOPOLOGY (the mswin MSVC build needs `mswin-<minor>`; every other
# host cell is the plain RubyInstaller build) — the plan asserts they
# agree so a row can never set up an ABI its platforms cannot match.
verify_cells = []
host_groups = {
  "darwin-arm" => ["macos-latest", ["arm64-darwin"], ""],
  "darwin-x64" => ["macos-15-intel", ["x86_64-darwin"], ""],
  "windows-x64" => ["windows-latest", %w[x64-mingw32 x64-mingw-ucrt], ""],
  "windows-arm" => ["windows-11-arm", ["aarch64-mingw-ucrt"], ""],
  "windows-mswin-x64" => ["windows-latest", ["x64-mswin64"], "mswin-"]
}
host_groups.each do |kind, (os, names, prefix)|
  kept = names.select { |name| platforms.include?(name) }
  next if kept.empty?

  mismatched = kept.reject { |name| TOPOLOGY.fetch(name)[:setup_ruby_prefix].to_s == prefix }
  unless mismatched.empty?
    abort "native_plan: verify cell #{kind} setup-ruby prefix #{prefix.inspect} " \
          "disagrees with TOPOLOGY for #{mismatched.join(', ')}"
  end

  verify_cells << {
    kind: kind, os: os, platforms: kept.join(" "),
    setup_ruby_prefix: prefix,
    minors: kept.flat_map { |name| minors_for.call(name) }.uniq
                         .sort_by { |m| m.split(".").map(&:to_i) }.join(" ")
  }
end
linux_platforms = present.keys.select { |name| name.include?("-linux-") }
unless linux_platforms.empty?
  verify_cells << {
    kind: "linux-all", os: "ubuntu-latest",
    platforms: linux_platforms.join(" "), minors: "",
    setup_ruby_prefix: ""
  }
end

# smoke_matrix: one row per (platform, minor) for the published-gem
# smoke (native-gem-smoke.yml): host runners for darwin/mingw/mswin,
# and containers (qemu where the topology emulates) for linux.
# Container smoke needs no pinned build image, so the floating ubuntu
# runners are used (arm64 keeps its native arm runner). `ruby_version`
# is the row's setup-ruby value (`<minor>`, or `mswin-<minor>` for the
# mswin MSVC cells) — the smoke workflow calls setup-ruby with it
# verbatim.
smoke_os = lambda do |cell|
  return cell[:os] if cell[:kind].to_s.start_with?("host")
  return "ubuntu-24.04-arm" if cell[:os].to_s.include?("arm")

  "ubuntu-latest"
end
smoke_matrix = present.flat_map do |name, cell|
  host = cell[:kind].to_s.start_with?("host")
  prefix = cell[:setup_ruby_prefix].to_s
  minors_for.call(name).map do |minor|
    {
      kind: host ? "host" : "container",
      os: smoke_os.call(cell),
      platform: name,
      minor: minor,
      ruby_version: host ? "#{prefix}#{minor}" : "",
      toolchain_key: cell[:kind] == "docker" ? toolchain_key.call(name) : "",
      qemu: cell[:qemu].to_s
    }
  end
end

# version: VERSION_FILE when the caller pinned it; else the contract
# path lib/<gem>/version.rb, a hyphenated gem's nested path
# (eikomatrix-qr => lib/eikomatrix/qr/version.rb), lib/<gem>.rb, or
# any lib/**/version.rb the repo ships.
version_files = []
pinned_version_file = ENV["VERSION_FILE"].to_s
version_files << pinned_version_file unless pinned_version_file.empty?
version_files.concat([
  File.join("lib", gem_name, "version.rb"),
  File.join("lib", gem_name.tr("-", "/"), "version.rb"),
  File.join("lib", "#{gem_name}.rb")
])
version_file = version_files.find { |path| File.file?(path) } ||
               Dir.glob("lib/**/version.rb").min
abort "native_plan: no version file (#{version_files.join(' or ')})" unless version_file
version = File.read(version_file).match(/VERSION\s*=\s*"([^"]+)"/)&.captures&.first
abort "native_plan: no VERSION constant in #{version_file}" if version.nil?

def emit(key, value)
  value = value.to_json if value.is_a?(Array) || value.is_a?(Hash)
  puts "#{key}=#{value}"
end

emit "version", version
emit "minors_by_platform", minors_by_platform
emit "platform_list", platforms.join(" ")
emit "floors", floors
emit "minors_default", minors_default.join(" ")
emit "toolchain_matrix", toolchain_entries.values
emit "toolchain_keys", present.keys.to_h { |name| [name, toolchain_key.call(name)] }
emit "verify_toolchain_keys", present.keys.to_h { |name| [name, verify_toolchain_key.call(name)] }
emit "native_matrix", native_matrix
emit "musl_matrix", musl_matrix
emit "qemu_matrix", qemu_matrix
emit "assemble_matrix", assemble_matrix
emit "build_action_matrix", build_action_matrix
emit "verify_matrix", verify_cells
emit "smoke_matrix", smoke_matrix
emit "has_native", (!native_matrix.empty?).to_s
emit "has_musl", (!musl_matrix.empty?).to_s
emit "has_qemu", (!qemu_matrix.empty?).to_s
