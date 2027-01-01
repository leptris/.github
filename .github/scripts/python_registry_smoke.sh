#!/bin/sh
# python_registry_smoke.sh — the published-wheel smoke (python-wheel-smoke.yml).
#
# Installs the PUBLISHED package from PyPI (wheels only) into a clean
# venv and asserts BOTH halves (leptris-py#442: a partial upload left
# the project at an old version while the release was marked done):
#   1. the install succeeded and imports from site-packages (not the
#      checkout), and the installed __version__ equals the published one;
#   2. the engine version reported by the installed package equals the
#      SSOT engine_version, and the repo's scripts/runtime_smoke.py
#      round-trips a parse.
#
# Runs on a host runner OR inside the pinned musl container (POSIX sh,
# no bashisms). Environment:
#   PACKAGE, VERSION, GETTER, ENGINE_VERSION, REPO_ROOT (default $PWD)
set -eu

: "${PACKAGE:?PACKAGE is required}"
: "${VERSION:?VERSION is required}"
: "${GETTER:?GETTER is required}"
: "${ENGINE_VERSION:?ENGINE_VERSION is required}"
REPO_ROOT="${REPO_ROOT:-$PWD}"

PY="${PYTHON_BIN:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  PY=python
fi
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "::error::no python interpreter found for the registry smoke" >&2
  exit 1
fi

work="${TMPDIR:-/tmp}/registry-smoke-$$"
rm -rf "$work"
mkdir -p "$work/venv" "$work/smoke"
"$PY" -m venv "$work/venv"
# POSIX venvs put the interpreter in venv/bin; a Windows Python venv
# (Git Bash / MSYS host row) puts it in venv/Scripts/python.exe.
vp="$work/venv/bin/python"
if [ ! -x "$vp" ]; then
  vp="$work/venv/Scripts/python.exe"
fi
"$vp" -m pip install -q --upgrade pip >/dev/null 2>&1 || true

# a fresh publish can take a minute to reach the CDN edge pip reads
attempt=1
while :; do
  if "$vp" -m pip install -q --only-binary :all: --no-cache-dir "${PACKAGE}==${VERSION}"; then
    break
  fi
  if [ "$attempt" -ge 8 ]; then
    echo "::error::pip install ${PACKAGE}==${VERSION} failed after ${attempt} attempts" >&2
    exit 1
  fi
  echo "pip install ${PACKAGE}==${VERSION} not ready (attempt ${attempt}) — retrying"
  attempt=$((attempt + 1))
  sleep 15
done

mkdir -p "$work/smoke/scripts"
cp "$REPO_ROOT/scripts/runtime_smoke.py" "$work/smoke/scripts/"
cd "$work/smoke"

"$vp" - "$PACKAGE" "$VERSION" "$GETTER" "$ENGINE_VERSION" <<'PY'
import importlib
import pathlib
import sys

pkg, version, getter, want_engine = sys.argv[1:5]
mod = importlib.import_module(pkg)
path = pathlib.Path(getattr(mod, "__file__")).resolve()
assert "site-packages" in str(path), (
    f"{pkg} imported from {path} — not the installed distribution")
got_version = str(getattr(mod, "__version__", ""))
assert got_version == version, (
    f"{pkg} __version__ {got_version!r} != published {version!r}")
obj = getattr(mod, getter, None)
assert obj is not None, (
    f"{pkg} does not expose the engine-version accessor {getter!r} "
    "(set [python].engine_version_getter in leptris-runtime.toml)")
got = obj() if callable(obj) else obj


def norm(v):
    v = str(v).strip()
    return v[1:] if v[:1] in ("v", "V") else v


assert norm(got) == norm(want_engine), (
    f"engine version {got!r} != SSOT engine_version {want_engine!r}")
print(f"registry smoke: {pkg} {version} installed at {path}; engine {got}")
PY

"$vp" scripts/runtime_smoke.py
echo "registry smoke OK: ${PACKAGE} ${VERSION} (engine ${ENGINE_VERSION})"
