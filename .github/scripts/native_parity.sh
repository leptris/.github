#!/usr/bin/env bash
# native_parity.sh — Ruby-source parity gate: every platform gem
# variant must carry byte-identical lib/**/*.rb, EOLs aside (the mingw
# cells package CRLF sources, everything else LF). A difference means
# one cell packaged from a different source state (the 0.2.x sibling
# class: a mingw-only Ruby/natives mismatch surfaces as NameErrors in
# host apps).
#
# Globs pkg/*.gem and pkg/**/*.gem (download-artifact's merge-multiple
# keeps upload paths' nesting).
set -euo pipefail
shopt -s globstar nullglob

rm -rf /tmp/parity && mkdir -p /tmp/parity
valid=0
for gem in pkg/**/*.gem; do
  [ -f "$gem" ] || continue
  name="$(basename "$gem" .gem)"
  # a .gem's OUTER container is a plain POSIX tar, not gzip (rubygems
  # never gzips it) — auto-detect; only data.tar.gz inside is gzip
  if ! tar tf "$gem" >/dev/null 2>&1; then
    echo "::warning::${name} is not a readable gem archive — skipping parity for it"
    continue
  fi
  d="/tmp/parity/${name}"
  mkdir -p "$d"
  tar xf "$gem" -C "$d" data.tar.gz
  tar xzf "$d/data.tar.gz" -C "$d"
  # EOL-normalize before hashing: the README contract is "byte-identical
  # EOLs aside"
  find "$d/lib" -name '*.rb' -type f -exec sh -c \
    'tr -d "\r" < "$1" > "$1.norm" && mv "$1.norm" "$1"' _ {} \;
  find "$d/lib" -name '*.rb' -type f | sed "s|$d/||" | sort > "$d/list.txt"
  valid=$((valid + 1))
done

if [ "$valid" -lt 2 ]; then
  echo "::error::fewer than two valid gem variants to compare"
  exit 1
fi

first="$(cd /tmp/parity && set -- * && echo "$1")"
ref_list="/tmp/parity/${first}/list.txt"
ref_hashes="$(cd "/tmp/parity/${first}" && xargs md5sum < list.txt | sort -k2)"
rc=0
for d in /tmp/parity/*/; do
  name="$(basename "$d")"
  [ "$name" = "$first" ] && continue
  if ! diff -q "$ref_list" "$d/list.txt" >/dev/null; then
    echo "::error::${name} ships a different lib/**/*.rb file set than ${first}"
    rc=1
    continue
  fi
  hashes="$(cd "$d" && xargs md5sum < list.txt | sort -k2)"
  if ! diff -q <(echo "$ref_hashes") <(echo "$hashes") >/dev/null; then
    echo "::error::${name} Ruby sources differ from ${first} (version skew)"
    rc=1
  fi
done
if [ "$rc" -ne 0 ]; then
  exit "$rc"
fi
echo "Ruby sources byte-identical across ${valid} variants"
