#!/bin/sh
# native_sh_bootstrap.sh — the POSIX-sh entry point for every container
# the shared workflows enter. Alpine images (the musl cells, the smoke
# legs) ship NO bash, so `docker run … bash <script>` dies with "exec:
# bash: not found" (yeptris-ruby#516). This runs under /bin/sh, installs
# bash when the image lacks it, and re-execs the target script.
#
# usage (inside the container):
#   sh /work/.org-shared/.github/scripts/native_sh_bootstrap.sh \
#      /work/.org-shared/.github/scripts/native_container.sh compile
set -eu

if ! command -v bash >/dev/null 2>&1; then
  if [ -f /etc/alpine-release ]; then
    apk add --no-cache bash >/dev/null
  else
    apt-get update -qq >/dev/null
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
      --no-install-recommends bash >/dev/null
  fi
fi

exec bash "$@"
