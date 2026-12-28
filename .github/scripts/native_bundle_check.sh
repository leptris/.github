#!/usr/bin/env bash
# native_bundle_check.sh — the per-minor / per-platform native bundle
# predicate shared by native_assemble.sh and native_publish_gate.sh.
# Sourced, never executed.
#
# env: GEM (the gem name), BUNDLE_GLOB (optional)
#
# Default (BUNDLE_GLOB empty) = the leptris naming: the gem-namespaced
# <gem>_native_<maj>_<min>.<ext> (the post-#233 contract) or the legacy
# bare native_<maj>_<min>.<ext>, somewhere under lib/.
#
# BUNDLE_GLOB set = a glob pattern relative to the searched root with
# optional {minor} / {flat} placeholders (e.g.
# lib/eikomatrix/qr/{minor}/qr_ruby.so for the eiko* per-minor
# directory layout). A pattern carrying a placeholder is required per
# ruby minor; a pattern without one (e.g.
# lib/eikogram/svg/native/libclaricle_ffi.*) is ONE Ruby-independent
# bundle shared by every minor and is checked once per platform.

# bundle_glob_is_per_minor — true when the expected bundle is per ruby
# minor (BUNDLE_GLOB unset, or set with a {minor}/{flat} placeholder).
bundle_glob_is_per_minor() {
  if [ -z "${BUNDLE_GLOB:-}" ]; then
    return 0
  fi
  [[ "$BUNDLE_GLOB" == *"{minor}"* || "$BUNDLE_GLOB" == *"{flat}"* ]]
}

# bundle_name_for <gem> <minor> — the human-readable expected bundle
# name for an error message (the default naming or the expanded glob).
bundle_name_for() {
  local gem="$1" minor="${2:-}" flat pattern
  flat="${minor/./_}"
  if [ -z "${BUNDLE_GLOB:-}" ]; then
    echo "${gem}_native_${flat}"
    return 0
  fi
  pattern="${BUNDLE_GLOB//\{minor\}/$minor}"
  echo "${pattern//\{flat\}/$flat}"
}

# bundle_present <root> <gem> [minor] — is the bundle there under $root?
# Pass minor "" when the bundle is Ruby-independent (single bundle).
bundle_present() {
  local root="$1" gem="$2" minor="${3:-}" flat pattern
  if [ -n "${BUNDLE_GLOB:-}" ]; then
    if bundle_glob_is_per_minor; then
      [ -n "$minor" ] || return 1
      flat="${minor/./_}"
      pattern="${BUNDLE_GLOB//\{minor\}/$minor}"
      pattern="${pattern//\{flat\}/$flat}"
    else
      pattern="$BUNDLE_GLOB"
    fi
    shopt -s nullglob globstar
    local matches=( "$root"/$pattern )
    shopt -u nullglob globstar
    [ "${#matches[@]}" -ge 1 ] && [ -e "${matches[0]}" ]
    return $?
  fi
  [ -n "$minor" ] || return 1
  flat="${minor/./_}"
  find "$root/lib" \( -name "${gem}_native_${flat}.*" -o -name "native_${flat}.*" \) 2>/dev/null | grep -q .
}
