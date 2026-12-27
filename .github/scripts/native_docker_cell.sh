#!/usr/bin/env bash
# native_docker_cell.sh — one docker build cell, on the runner: installs
# the binfmt handlers for an emulated platform, resolves the cell's
# minors + images, then compiles the engine ONCE (the cell's first
# minor) and every further minor's extension against it — one container
# per minor, each from the resolve-toolchain output.
#
# env: PLATFORMS, MINORS_BY_PLATFORM, TOOLCHAIN, TOOLCHAIN_KEY, QEMU
set -euo pipefail

PLATFORMS="${PLATFORMS:?PLATFORMS is required}"
MINORS_BY_PLATFORM="${MINORS_BY_PLATFORM:?MINORS_BY_PLATFORM is required}"
TOOLCHAIN="${TOOLCHAIN:?TOOLCHAIN is required}"
TOOLCHAIN_KEY="${TOOLCHAIN_KEY:?TOOLCHAIN_KEY is required}"
QEMU="${QEMU:-}"
SCRIPTS=".org-shared/.github/scripts"

if [ -n "$QEMU" ]; then
  docker run --privileged --rm tonistiigi/binfmt --install arm,arm64,ppc64le,s390x,riscv64
fi

bash "$SCRIPTS/native_cell.sh" "${RUNNER_TEMP:-/tmp}"
MINORS="$(cat "${RUNNER_TEMP:-/tmp}/cell-minors.txt")"
IMAGES="$(cat "${RUNNER_TEMP:-/tmp}/cell-images.json")"
echo "cell ${PLATFORMS}: ruby minors ${MINORS}"

stage="compile"
for minor in $MINORS; do
  image="$(printf '%s' "$IMAGES" | jq -r --arg m "$minor" '.[$m] // empty')"
  if [ -z "$image" ]; then
    echo "::error::no toolchain image for ruby ${minor} (key '${TOOLCHAIN_KEY}') — the resolver found none for any preferred family" >&2
    exit 1
  fi
  echo "::group::${PLATFORMS} ruby ${minor} (${image}) — ${stage}"
  run=(docker run --rm -v "$PWD:/work" -w /work
       -e BUNDLE_WITHOUT -e ENGINE_VERSION -e ENGINE_REPO -e QEMU)
  if [ -n "$QEMU" ]; then
    run+=(--platform "$QEMU")
  fi
  # alpine images ship no bash: every container enters through the sh
  # bootstrap, which installs bash and re-execs the build script
  "${run[@]}" "$image" sh /work/.org-shared/.github/scripts/native_sh_bootstrap.sh \
    /work/.org-shared/.github/scripts/native_container.sh "$stage"
  stage="ext"
  echo "::endgroup::"
done

find lib -name '*native_*' -type f -print
