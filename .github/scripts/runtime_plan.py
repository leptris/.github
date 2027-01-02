#!/usr/bin/env python3
"""runtime_plan.py — the shared runtime plan reader for leptris/.github.

Reads the caller repository's ``leptris-runtime.toml`` (the per-repo
single source of truth — docs/runtime-native-release.md), validates it
against the shared runtime topology, and emits every downstream job's
inputs as ``GITHUB_OUTPUT`` key=value lines. A native Rust engine
declares ``engine_implementation = "rust"`` and drops the
``engine_repo``/``engine_version`` pin (docs §8).

    python3 runtime_plan.py --kind python|rust|ts [--workflow FILE]

``--workflow`` points at the shared workflow file being run (checked out
at ``.org-shared``); the plan then asserts the workflow's static action
pins match the SSOT's pin fields (the drift assertion — an action bump
is a one-line SSOT edit plus the matching workflow edit, and a mismatch
fails the plan loudly).

Outputs are single-line JSON for lists/matrices. Nothing is inlined in
the workflows: every matrix and every completeness gate consumes the
plan outputs.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    import tomllib  # Python >= 3.11
except ModuleNotFoundError:  # pragma: no cover - local Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

# The one dated pypa image tag every manylinux/musllinux pin in the
# shared topology uses (never :latest; verified active on quay.io).
IMAGE_PIN = "2026.12.26-1"

# The pinned musl smoke container (a Python >= the abi3 floor; abi3
# wheels install on any newer Python).
MUSL_SMOKE_IMAGE = "python:3.12.12-alpine3.22"

# Canonical python platform vocabulary -> shared build topology.
#   target        cibuildwheel platform word for CIBW_BUILD selectors
#   os            the GitHub runner the cell builds on
#   archs_*       CIBW_ARCHS_* for the cell
#   engine        container engine on linux cells (podman for the
#                 emulated / 32-bit legs — leptris-py#370)
#   qemu          docker/setup-qemu-action platforms input ("" = native)
#   image         the dated quay pin (never :latest)
#   image_var     CIBW_*_IMAGE variable the pin rides
#   match         the token every built wheel filename must carry
#   env           the plan-derived CIBW_ENVIRONMENT fragment
#   host          True for the macOS/Windows runner cells
PY_TOPOLOGY: dict[str, dict[str, str | bool]] = {
    "manylinux2014_x86_64": dict(
        target="manylinux_x86_64", os="ubuntu-latest", archs_linux="auto",
        engine="docker", qemu="",
        image=f"quay.io/pypa/manylinux2014_x86_64:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_X86_64_IMAGE", match="manylinux2014_x86_64",
        env="", host=False,
    ),
    "manylinux2014_aarch64": dict(
        target="manylinux_aarch64", os="ubuntu-24.04-arm", archs_linux="auto",
        engine="docker", qemu="",
        image=f"quay.io/pypa/manylinux2014_aarch64:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_AARCH64_IMAGE", match="manylinux2014_aarch64",
        env="", host=False,
    ),
    "manylinux2014_i686": dict(
        target="manylinux_i686", os="ubuntu-latest", archs_linux="i686",
        engine="podman", qemu="",
        image=f"quay.io/pypa/manylinux2014_i686:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_I686_IMAGE", match="manylinux2014_i686",
        env="", host=False,
    ),
    "manylinux2014_armv7l": dict(
        target="manylinux_armv7l", os="ubuntu-latest", archs_linux="armv7l",
        engine="podman", qemu="arm",
        # pypa publishes no manylinux2014_armv7l image: the 2_31 image +
        # the manylinux2014 auditwheel plat is the manylinux2014_armv7l
        # policy (leptris-py release.yml).
        image=f"quay.io/pypa/manylinux_2_31_armv7l:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_ARMV7L_IMAGE", match="manylinux2014_armv7l",
        env="AUDITWHEEL_PLAT=manylinux2014_armv7l", host=False,
    ),
    "manylinux2014_ppc64le": dict(
        target="manylinux_ppc64le", os="ubuntu-latest", archs_linux="ppc64le",
        engine="podman", qemu="ppc64le",
        image=f"quay.io/pypa/manylinux2014_ppc64le:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_PPC64LE_IMAGE", match="manylinux2014_ppc64le",
        env="", host=False,
    ),
    "manylinux2014_s390x": dict(
        target="manylinux_s390x", os="ubuntu-latest", archs_linux="s390x",
        engine="podman", qemu="s390x",
        image=f"quay.io/pypa/manylinux2014_s390x:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_S390X_IMAGE", match="manylinux2014_s390x",
        env="", host=False,
    ),
    "manylinux_2_39_riscv64": dict(
        target="manylinux_riscv64", os="ubuntu-latest", archs_linux="riscv64",
        engine="podman", qemu="riscv64",
        image=f"quay.io/pypa/manylinux_2_39_riscv64:{IMAGE_PIN}",
        image_var="CIBW_MANYLINUX_RISCV64_IMAGE", match="manylinux_2_39_riscv64",
        env="", host=False,
    ),
    "musllinux_1_2_x86_64": dict(
        target="musllinux_x86_64", os="ubuntu-latest", archs_linux="auto",
        engine="docker", qemu="",
        image=f"quay.io/pypa/musllinux_1_2_x86_64:{IMAGE_PIN}",
        image_var="CIBW_MUSLLINUX_X86_64_IMAGE", match="musllinux_1_2_x86_64",
        env="", host=False,
    ),
    "musllinux_1_2_aarch64": dict(
        target="musllinux_aarch64", os="ubuntu-24.04-arm", archs_linux="auto",
        engine="docker", qemu="",
        image=f"quay.io/pypa/musllinux_1_2_aarch64:{IMAGE_PIN}",
        image_var="CIBW_MUSLLINUX_AARCH64_IMAGE", match="musllinux_1_2_aarch64",
        env="", host=False,
    ),
    "musllinux_1_2_i686": dict(
        target="musllinux_i686", os="ubuntu-latest", archs_linux="i686",
        engine="podman", qemu="",
        image=f"quay.io/pypa/musllinux_1_2_i686:{IMAGE_PIN}",
        image_var="CIBW_MUSLLINUX_I686_IMAGE", match="musllinux_1_2_i686",
        env="", host=False,
    ),
    "musllinux_1_2_armv7l": dict(
        target="musllinux_armv7l", os="ubuntu-latest", archs_linux="armv7l",
        engine="podman", qemu="arm",
        image=f"quay.io/pypa/musllinux_1_2_armv7l:{IMAGE_PIN}",
        image_var="CIBW_MUSLLINUX_ARMV7L_IMAGE", match="musllinux_1_2_armv7l",
        env="", host=False,
    ),
    "musllinux_1_2_riscv64": dict(
        target="musllinux_riscv64", os="ubuntu-latest", archs_linux="riscv64",
        engine="podman", qemu="riscv64",
        image=f"quay.io/pypa/musllinux_1_2_riscv64:{IMAGE_PIN}",
        image_var="CIBW_MUSLLINUX_RISCV64_IMAGE", match="musllinux_1_2_riscv64",
        env="", host=False,
    ),
    "macosx_universal2": dict(
        target="macosx_universal2", os="macos-latest", archs_macos="universal2",
        engine="", qemu="", image="", image_var="", match="universal2",
        env="", host=True,
    ),
    "win32": dict(
        target="win32", os="windows-latest", archs_windows="x86",
        engine="", qemu="", image="", image_var="", match="win32",
        env="", host=True,
    ),
    "win_amd64": dict(
        target="win_amd64", os="windows-latest", archs_windows="AMD64",
        engine="", qemu="", image="", image_var="", match="win_amd64",
        env="", host=True,
    ),
    "win_arm64": dict(
        target="win_arm64", os="windows-11-arm", archs_windows="ARM64",
        engine="", qemu="", image="", image_var="", match="win_arm64",
        env="", host=True,
    ),
}

RUST_OS_ALLOWED = ("ubuntu-latest", "macos-latest", "windows-latest")
TS_OS_ALLOWED = ("ubuntu-latest", "macos-latest", "windows-latest")

# Static action pins the shared workflows carry. The --workflow drift
# assertion reads the workflow's `uses:` lines and requires every
# occurrence of the action to match the SSOT field (or its default).
WORKFLOW_PINS: dict[str, list[tuple[str, str, str]]] = {
    "python": [
        ("pypa/cibuildwheel", "cibuildwheel", "v4.3.5"),
        ("pypa/gh-action-pypi-publish", "pypi_publish_action", "v1.14.3"),
    ],
    "rust": [
        ("MarcoIeni/release-plz-action", "release_plz_action", "v0.5"),
        ("rust-lang/crates-io-auth-action", "crates_io_auth_action", "v1"),
    ],
    "ts": [
        ("mymindstorm/setup-emsdk", "setup_emsdk", "v16"),
    ],
}

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
PY_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(\.\d+)?$")
MINOR_RE = re.compile(r"^\d+\.\d+$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def fail(msg: str) -> None:
    print(f"::error::runtime_plan: {msg}", file=sys.stderr)
    sys.exit(1)


def notice(msg: str) -> None:
    print(f"runtime_plan: {msg}", file=sys.stderr)


def minor_tuple(minor: str) -> tuple[int, int]:
    if not MINOR_RE.match(minor):
        fail(f"not an X.Y minor: {minor!r}")
    a, b = minor.split(".")
    return int(a), int(b)


def minor_nodot(minor: str) -> str:
    a, b = minor_tuple(minor)
    return f"{a}{b}"


def load_ssot(root: Path) -> dict:
    path = root / "leptris-runtime.toml"
    if not path.is_file():
        fail("no leptris-runtime.toml at the repository root (docs/runtime-native-release.md)")
    try:
        ssot = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        fail(f"leptris-runtime.toml is not valid TOML: {exc}")
    implementation = ssot.get("engine_implementation", "c")
    if implementation not in ("c", "rust"):
        fail(
            "leptris-runtime.toml: engine_implementation must be \"c\" (a binding over a "
            f"C engine) or \"rust\" (a native Rust engine), got {implementation!r}"
        )
    ssot["engine_implementation"] = implementation
    if implementation == "rust":
        if ssot.get("runtime") != "rust":
            fail(
                "engine_implementation = \"rust\" is only supported with runtime = \"rust\""
            )
        required = ("package_version", "runtime")
    else:
        required = ("engine_repo", "engine_version", "package_version", "runtime")
    for key in required:
        if not isinstance(ssot.get(key), str) or not ssot[key]:
            fail(f"leptris-runtime.toml: top-level {key!r} is required (string)")
    # Native Rust engine repos carry no engine pin; when the keys are
    # present anyway they must still be well-formed.
    if "engine_repo" in ssot and not REPO_RE.match(str(ssot["engine_repo"])):
        fail(f"engine_repo must be owner/name, got {ssot['engine_repo']!r}")
    if "engine_version" in ssot and not SEMVER_RE.match(str(ssot["engine_version"])):
        fail(f"engine_version must be X.Y.Z, got {ssot['engine_version']!r}")
    return ssot


def check_workflow_pins(workflow: Path, kind: str, section: dict) -> None:
    if workflow is None:
        return
    if not workflow.is_file():
        fail(f"--workflow file not found: {workflow}")
    text = workflow.read_text(encoding="utf-8")
    for action, field, default in WORKFLOW_PINS.get(kind, []):
        expected = str(section.get(field, default))
        found = set(re.findall(re.escape(action) + r"@([^\s\"']+)", text))
        if not found:
            # this workflow does not use the action (e.g. the rust CI
            # workflow carries no release-plz step) — nothing to drift
            continue
        if found != {expected}:
            fail(
                f"{workflow.name}: {action} is pinned at {sorted(found)}, but the "
                f"SSOT [{kind}] {field} (default {default}) expects {expected!r} — "
                "update leptris-runtime.toml and the workflow together"
            )


# ---------------------------------------------------------------- python

def plan_python(root: Path, ssot: dict, workflow: Path | None) -> dict[str, str]:
    out: dict[str, str] = {}
    section = ssot.get("python")
    if not isinstance(section, dict):
        fail("runtime = \"python\" requires a [python] section")

    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.is_file():
        fail("python repo must carry pyproject.toml (the package metadata)")
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = pyproject.get("project") or {}
    package = project.get("name")
    if not isinstance(package, str) or not package:
        fail("pyproject.toml [project].name is required")
    if project.get("version") != ssot["package_version"]:
        fail(
            f"pyproject.toml [project].version {project.get('version')!r} != SSOT "
            f"package_version {ssot['package_version']!r} — one of them is stale"
        )
    if not PY_VERSION_RE.match(ssot["package_version"]):
        fail(f"package_version must be PEP 440 numeric (X.Y.Z or X.Y.Z.W), got {ssot['package_version']!r}")

    floor = section.get("floor")
    if not isinstance(floor, str) or not MINOR_RE.match(floor):
        fail("[python].floor must be an X.Y string (e.g. \"3.9\")")
    requires = str(project.get("requires-python", "")).strip()
    if requires != f">={floor}":
        fail(
            f"pyproject.toml requires-python {requires!r} != SSOT floor \">={floor}\" — "
            "the SSOT is the one floor"
        )

    abi = section.get("abi", "abi3")
    if abi not in ("abi3", "versioned"):
        fail(f"[python].abi must be \"abi3\" or \"versioned\", got {abi!r}")

    # Optional supplementary per-version (non-limited-API) wheels built
    # ALONGSIDE the abi3 baseline: versioned_minors = ["3.12", ...]
    # adds `cpXY-cpXY` cells for each listed minor on every platform.
    versioned_minors = section.get("versioned_minors", [])
    if not isinstance(versioned_minors, list):
        fail("[python].versioned_minors must be a list of X.Y minor strings")
    if versioned_minors and abi != "abi3":
        fail("[python].versioned_minors is only valid with abi = \"abi3\" "
             "(extra cpXY-cpXY wheels alongside the abi3 baseline)")
    for m in versioned_minors:
        if not isinstance(m, str) or not MINOR_RE.match(m):
            fail(f"[python].versioned_minors entry {m!r} is invalid "
                 "(must be an X.Y string)")
        if minor_tuple(m) < minor_tuple(floor):
            fail(f"[python].versioned_minors entry {m!r} is below the floor {floor}")
    if len(set(versioned_minors)) != len(versioned_minors):
        fail("[python].versioned_minors has duplicates")

    if abi == "abi3":
        minors = section.get("minors", [floor])
        if not isinstance(minors, list) or not minors:
            fail("[python].minors must be a non-empty list")
        for m in minors:
            if not isinstance(m, str) or minor_tuple(m) < minor_tuple(floor):
                fail(f"[python].minors entry {m!r} is invalid (must be >= floor {floor})")
        if minor_tuple(minors[0]) != minor_tuple(floor):
            fail(f"abi3 [python].minors must start at the floor {floor}, got {minors}")
    else:
        minors = section.get("minors")
        if not isinstance(minors, list) or not minors:
            fail("[python].minors is required for abi = \"versioned\"")
        for m in minors:
            minor_tuple(m)
        if minor_tuple(min(minors, key=minor_tuple)) != minor_tuple(floor):
            fail(f"versioned [python].minors must start at the floor {floor}, got {minors}")

    free_threaded = section.get("free_threaded", False)
    if free_threaded not in (False, True) and not isinstance(free_threaded, str):
        fail("[python].free_threaded must be false or a \"3.14\" minor string")
    ft_minor: str | None = None
    if free_threaded is True:
        fail("[python].free_threaded must name the interpreter minor (e.g. \"3.14\"), not true")
    if isinstance(free_threaded, str):
        minor_tuple(free_threaded)
        ft_minor = free_threaded
        if minor_tuple(ft_minor) < minor_tuple(floor):
            fail(f"[python].free_threaded {ft_minor} is below the floor {floor}")

    platforms = section.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        fail("[python].platforms must be a non-empty list of canonical platform ids")
    unknown = [p for p in platforms if p not in PY_TOPOLOGY]
    if unknown:
        fail(
            f"[python].platforms names platform(s) the shared topology has no cell for: "
            f"{unknown}. Known: {sorted(PY_TOPOLOGY)}"
        )
    if len(set(platforms)) != len(platforms):
        fail("[python].platforms has duplicates")

    image_overrides = section.get("image_overrides", {})
    if not isinstance(image_overrides, dict):
        fail("[python.image_overrides] must be a table of platform = image")
    for k, v in image_overrides.items():
        if k not in PY_TOPOLOGY:
            fail(f"[python.image_overrides] names unknown platform {k!r}")
        has_tag = ":" in v.split("/")[-1]
        if not isinstance(v, str) or v.endswith(":latest") or not (has_tag or "@" in v):
            fail(f"[python.image_overrides].{k} must be a pinned image ref (name:tag), got {v!r}")

    if ft_minor is None:
        ft_platforms: list[str] = []
    else:
        ft_platforms = section.get("free_threaded_platforms", platforms)
        if not isinstance(ft_platforms, list):
            fail("[python].free_threaded_platforms must be a list")
        stray = [p for p in ft_platforms if p not in platforms]
        if stray:
            fail(f"[python].free_threaded_platforms names platforms not in platforms: {stray}")

    check_workflow_pins(workflow, "python", section)

    getter = str(section.get("engine_version_getter", "engine_version"))

    # CIBW_BUILD selectors and the per-cell matrix
    cells = []
    required_tokens: list[str] = []
    required_ft_tokens: list[str] = []
    required_minors: list[str] = []
    required_versioned_minors: list[str] = []
    if abi == "versioned":
        required_minors = [f"cp{minor_nodot(m)}" for m in minors]
    elif versioned_minors:
        required_versioned_minors = [f"cp{minor_nodot(m)}"
                                     for m in versioned_minors]

    def make_cell(pid: str, spec: dict, target: str, image: str,
                  cell_abi: str, cell_name: str,
                  cell_selectors: list[str]) -> dict:
        base_env = str(spec.get("env", ""))
        abi_env = f"LEPTRIS_WHEEL_ABI={cell_abi}"
        plan_env = f"{base_env} {abi_env}" if base_env else abi_env
        return {
            "cell_name": cell_name,
            "platform": pid,
            "abi": cell_abi,
            "match": spec["match"],
            "target": target,
            "os": spec["os"],
            "cibw_build": " ".join(cell_selectors),
            "archs_linux": spec.get("archs_linux", ""),
            "archs_macos": spec.get("archs_macos", ""),
            "archs_windows": spec.get("archs_windows", ""),
            "container_engine": spec["engine"],
            "image_var": spec["image_var"],
            "image": image,
            "qemu": spec["qemu"],
            "plan_cibw_environment": plan_env,
        }

    for pid in platforms:
        spec = PY_TOPOLOGY[pid]
        target = spec["target"]
        selectors: list[str] = []
        if abi == "abi3":
            # cibuildwheel build identifiers carry NO abi component:
            # the identifier is cp39-manylinux_x86_64, never
            # cp39-abi3-manylinux_x86_64 (build-platforms.toml +
            # selector.py fnmatch). The selector picks the floor
            # interpreter that builds the wheel; cibuildwheel emits the
            # cp39-abi3-* FILENAME when the package declares
            # py_limited_api. A `cp39-abi3-<target>` selector matched
            # zero identifiers and silently built no wheels at all.
            selectors.append(f"cp{minor_nodot(floor)}-{target}")
        else:
            selectors.extend(f"cp{minor_nodot(m)}-{target}" for m in minors)
        if ft_minor is not None and pid in ft_platforms:
            selectors.append(f"cp{minor_nodot(ft_minor)}t-{target}")
        image = image_overrides.get(pid, spec["image"])
        cells.append(make_cell(pid, spec, target, image, abi, pid, selectors))
        if abi == "abi3" and versioned_minors:
            vselectors = [f"cp{minor_nodot(m)}-{target}"
                          for m in versioned_minors]
            cells.append(make_cell(pid, spec, target, image, "versioned",
                                   f"{pid}-versioned", vselectors))
        required_tokens.append(spec["match"])
        if ft_minor is not None and pid in ft_platforms:
            required_ft_tokens.append(spec["match"])

    # the smoke matrix: one row per platform family the SSOT ships.
    # Floor-runner choice: actions/python-versions carries the floor
    # interpreter only on some runner images — ubuntu-latest (26.04)
    # has no Python < 3.10 build (ubuntu-24.04 does), and macOS arm64
    # builds start at 3.13 (older floors are x64-only: macos-15-intel).
    floor_linux_os = "ubuntu-24.04" if minor_tuple(floor) < (3, 10) else "ubuntu-latest"
    floor_macos_os = "macos-15-intel" if minor_tuple(floor) < (3, 13) else "macos-latest"
    smoke = []
    if any(p.startswith("manylinux") for p in platforms):
        smoke.append({"family": "linux-glibc", "os": floor_linux_os, "python": floor, "kind": "host", "image": ""})
    if any(p.startswith("musllinux") for p in platforms):
        smoke.append({"family": "linux-musl", "os": "ubuntu-latest", "python": floor, "kind": "alpine", "image": MUSL_SMOKE_IMAGE})
    if "macosx_universal2" in platforms:
        smoke.append({"family": "macos", "os": floor_macos_os, "python": floor, "kind": "host", "image": ""})
    if any(p.startswith("win") for p in platforms):
        smoke.append({"family": "windows", "os": "windows-latest", "python": floor, "kind": "host", "image": ""})
    if not smoke:
        fail("[python].platforms names no smoke-able platform family")

    out.update({
        "runtime": "python",
        "engine_repo": ssot["engine_repo"],
        "engine_version": ssot["engine_version"],
        "engine_tag": f"v{ssot['engine_version']}",
        "package_name": package,
        "package_version": ssot["package_version"],
        "tag": f"v{ssot['package_version']}",
        "python_floor": floor,
        "python_abi": abi,
        "python_free_threaded": ft_minor or "false",
        "python_platforms": " ".join(platforms),
        "python_engine_version_getter": getter,
        "python_required_tokens": json.dumps(required_tokens),
        "python_required_free_threaded": json.dumps(required_ft_tokens),
        "python_required_minors": json.dumps(required_minors),
        "python_required_versioned_minors": json.dumps(required_versioned_minors),
        "python_wheel_matrix": json.dumps(cells),
        "python_smoke_matrix": json.dumps(smoke),
    })
    return out


# ------------------------------------------------------------------ rust

def read_crate_version(root: Path) -> tuple[str, str, str | None]:
    cargo_path = root / "Cargo.toml"
    if not cargo_path.is_file():
        fail("rust repo must carry Cargo.toml")
    cargo = tomllib.loads(cargo_path.read_text(encoding="utf-8"))
    pkg = cargo.get("package")
    if not isinstance(pkg, dict):
        fail("Cargo.toml has no [package] table")
    name, version = pkg.get("name"), pkg.get("version")
    if not isinstance(name, str) or not name:
        fail("Cargo.toml [package].name is required")
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        fail(f"Cargo.toml [package].version must be X.Y.Z, got {version!r}")
    return name, version, pkg.get("rust-version")


def rust_vendor_pin(root: Path) -> tuple[Path, str]:
    candidates = sorted(root.glob("vendor/*/ENGINE_VERSION")) + sorted(
        root.glob("vendor/*/ENGINE_REF")
    )
    if not candidates:
        fail(
            "no vendored engine snapshot pin found: expected vendor/<engine>/ENGINE_VERSION "
            "or vendor/<engine>/ENGINE_REF (the shared CI verifies it equals the SSOT engine pin)"
        )
    if len(candidates) > 1:
        fail(f"ambiguous vendored engine snapshot pins: {[str(c) for c in candidates]}")
    path = candidates[0]
    version: str | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^ref\s+refs/tags/v?([0-9][0-9A-Za-z.\-]*)$", line)
        if m:
            version = m.group(1)
            break
        m = re.match(r"^v?([0-9]+\.[0-9]+\.[0-9]+)$", line)
        if m:
            version = m.group(1)
            break
    if version is None:
        fail(f"{path}: could not parse an engine version pin (expected a version line or 'ref refs/tags/vX.Y.Z')")
    return path, version


def sparse_index_versions(crate: str) -> list[tuple[str, bool]]:
    """The crate's crates.io sparse-index entries as (version, yanked),
    in PUBLISH order (the index is an append-only log)."""
    name = crate.lower()
    if len(name) == 1:
        rel = f"1/{name}"
    elif len(name) == 2:
        rel = f"2/{name}"
    elif len(name) == 3:
        rel = f"3/{name[0]}/{name}"
    else:
        rel = f"{name[:2]}/{name[2:4]}/{name}"
    url = f"https://index.crates.io/{rel}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        fail(f"sparse index lookup {url} failed: HTTP {exc.code}")
    entries: list[tuple[str, bool]] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        vers = record.get("vers")
        if isinstance(vers, str):
            entries.append((vers, bool(record.get("yanked", False))))
    return entries


def patch_guard(crate: str, head: str, index: list[tuple[str, bool]]) -> str:
    """The shared patch-only law (leptris-rs version-guard.yml as a plan
    check): a release bump must stay on the same major.minor line and
    raise the patch component. release-plz computes minor/major bumps
    from feat:/breaking commits, which once pushed 1.10.0 -> 1.11.0.

    The baseline is the MOST RECENT publish (the index is an
    append-only log), not the numerically highest version: the leptris
    crate already carries the stray 1.11.x line, and a max-version
    baseline would let 1.11.4 through as a "decrease". Returns the
    baseline version ('' when the crate is not published yet)."""
    live = [v for v, yanked in index if not yanked and SEMVER_RE.match(v)]
    if not live:
        notice(f"{crate}: no published version on crates.io — first publish, patch guard skipped")
        return ""
    published = live[-1]
    h = tuple(int(x) for x in head.split("."))
    p = tuple(int(x) for x in published.split("."))
    if h == p:
        notice(f"{crate}: {head} is already published on crates.io — idempotent no-op")
    elif h < p:
        notice(f"{crate}: version decrease (explicit revert) {published} -> {head} allowed")
    elif (h[0], h[1]) != (p[0], p[1]):
        fail(
            f"PATCH-ONLY guard: version bump {published} -> {head} is NOT patch-only; "
            f"stay on {p[0]}.{p[1]}.x and raise the patch component"
        )
    elif h[2] <= p[2]:
        fail(f"PATCH-ONLY guard: version bump {published} -> {head} must raise the patch component")
    else:
        notice(f"{crate}: patch-only version bump OK: {published} -> {head}")
    return published


def plan_rust(root: Path, ssot: dict, workflow: Path | None) -> dict[str, str]:
    section = ssot.get("rust")
    if not isinstance(section, dict):
        fail("runtime = \"rust\" requires a [rust] section")
    native = ssot.get("engine_implementation", "c") == "rust"

    crate, version, rust_version = read_crate_version(root)
    if version != ssot["package_version"]:
        fail(
            f"Cargo.toml [package].version {version!r} != SSOT package_version "
            f"{ssot['package_version']!r} — one of them is stale"
        )

    toolchain = section.get("toolchain")
    if not isinstance(toolchain, str) or not toolchain:
        fail("[rust].toolchain is required (e.g. \"1.98.0\")")
    msrv = section.get("msrv")
    if not isinstance(msrv, str) or not msrv:
        fail("[rust].msrv is required (e.g. \"1.86\")")
    if rust_version is not None and rust_version != msrv:
        fail(f"Cargo.toml [package].rust-version {rust_version!r} != SSOT [rust].msrv {msrv!r}")

    # Native Rust engine crates compile the engine they ship: there is no
    # vendored C snapshot lane, so vendored_default defaults to false and
    # an explicit true is refused.
    vendored_default = section.get("vendored_default", not native)
    if not isinstance(vendored_default, bool):
        fail("[rust].vendored_default must be a boolean")
    if native and vendored_default:
        fail(
            "[rust].vendored_default must be false for a native Rust engine "
            "(engine_implementation = \"rust\" has no vendored engine snapshot)"
        )

    os_list = section.get("os", list(RUST_OS_ALLOWED))
    if not isinstance(os_list, list) or "ubuntu-latest" not in os_list:
        fail(f"[rust].os must be a list including ubuntu-latest, got {os_list!r}")
    stray = [o for o in os_list if o not in RUST_OS_ALLOWED]
    if stray:
        fail(f"[rust].os names unsupported runner(s) {stray}; allowed: {list(RUST_OS_ALLOWED)}")

    if native:
        vendor_path = None
    else:
        vendor_path, vendor_version = rust_vendor_pin(root)
        if vendor_version != ssot["engine_version"]:
            fail(
                f"vendored snapshot pin {vendor_path.relative_to(root)} names {vendor_version} "
                f"but the SSOT engine_version is {ssot['engine_version']} — "
                "refresh the vendored snapshot and the SSOT together"
            )

    plz_path = root / "release-plz.toml"
    if not plz_path.is_file():
        fail("rust repo must carry release-plz.toml (the shared release flow reads it)")
    plz = tomllib.loads(plz_path.read_text(encoding="utf-8"))
    plz_publish = plz.get("workspace", {}).get("publish", plz.get("publish", True))
    if plz_publish is not False:
        fail(
            "release-plz.toml must set [workspace] publish = false: the shared workflow owns the "
            "sparse-index-guarded explicit `cargo publish`; release-plz only opens the release PR "
            "and creates the tag + GitHub release"
        )

    check_workflow_pins(workflow, "rust", section)

    if native:
        lib_path_env = section.get("lib_path_env", "")
        if not isinstance(lib_path_env, str) or (
            lib_path_env and not re.match(r"^[A-Z][A-Z0-9_]*$", lib_path_env)
        ):
            fail(f"[rust].lib_path_env must be an UPPER_SNAKE env var name, got {lib_path_env!r}")
    else:
        lib_path_env = str(section.get("lib_path_env", f"{crate.upper()}_LIB_PATH"))
        if not re.match(r"^[A-Z][A-Z0-9_]*$", lib_path_env):
            fail(f"[rust].lib_path_env must be an UPPER_SNAKE env var name, got {lib_path_env!r}")

    crate_for_index = crate
    index = sparse_index_versions(crate_for_index)

    # NOTE: the patch-only guard queries crates.io from the plan job. A
    # dry-run plan (publish: false) still enforces it: that is the
    # release-PR gate (a release PR proposing 1.11.0 fails here).
    latest = patch_guard(crate_for_index, version, index)

    if native:
        # The crate is the engine implementation: its tests run on every
        # [rust].os runner without an engine checkout or system library.
        test_os = list(os_list)
    else:
        test_os = [o for o in os_list if o != "windows-latest"]
        if not test_os:
            fail("[rust].os leaves no unix runner for the system-engine test lane")
    out = {
        "runtime": "rust",
        "engine_repo": "" if native else ssot["engine_repo"],
        "engine_version": "" if native else ssot["engine_version"],
        "engine_tag": "" if native else f"v{ssot['engine_version']}",
        "package_name": crate,
        "package_version": version,
        # release-plz's workspace tag convention: <crate>-v<version>
        "tag": f"{crate}-v{version}",
        "rust_toolchain": toolchain,
        "rust_msrv": msrv,
        "rust_vendored_default": "true" if vendored_default else "false",
        "rust_lib_path_env": lib_path_env,
        "rust_vendor_pin_file": "" if native else str(vendor_path.relative_to(root)),
        "rust_test_matrix": json.dumps([{"os": o} for o in test_os]),
        "rust_vendored_matrix": json.dumps([] if native else [{"os": o} for o in os_list]),
        "rust_msrv_matrix": json.dumps([{"os": "ubuntu-latest"}]),
        "rust_published_latest": latest,
        "rust_native_engine": "true" if native else "false",
    }
    return out


# -------------------------------------------------------------------- ts

def plan_ts(root: Path, ssot: dict, workflow: Path | None) -> dict[str, str]:
    section = ssot.get("ts")
    if not isinstance(section, dict):
        fail("runtime = \"ts\" requires a [ts] section")

    pkg_path = root / "package.json"
    if not pkg_path.is_file():
        fail("ts repo must carry package.json")
    pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    name = pkg.get("name")
    version = pkg.get("version")
    if not isinstance(name, str) or not name:
        fail("package.json name is required")
    if version != ssot["package_version"]:
        fail(
            f"package.json version {version!r} != SSOT package_version "
            f"{ssot['package_version']!r} — one of them is stale"
        )
    if not SEMVER_RE.match(ssot["package_version"]):
        fail(f"package_version must be npm semver X.Y.Z, got {ssot['package_version']!r}")

    node_list = section.get("node", ["20", "22", "24"])
    if not isinstance(node_list, list) or not node_list:
        fail("[ts].node must be a non-empty list of node major strings")
    node_list = [str(n) for n in node_list]
    for n in node_list:
        if not n.isdigit():
            fail(f"[ts].node entry {n!r} is not a node major number")
    publish_node = max(node_list, key=int)
    if int(publish_node) < 24:
        fail(
            f"[ts].node's highest entry is {publish_node}: npm Trusted Publishing needs "
            "npm >= 11.5.1 (Node 24+) — declare a node >= 24 in [ts].node"
        )

    emsdk = section.get("emsdk")
    if not isinstance(emsdk, str) or not emsdk:
        fail("[ts].emsdk is required (e.g. \"3.1.74\")")

    os_list = section.get("os", list(TS_OS_ALLOWED))
    if not isinstance(os_list, list) or not os_list:
        fail("[ts].os must be a non-empty list")
    stray = [o for o in os_list if o not in TS_OS_ALLOWED]
    if stray:
        fail(f"[ts].os names unsupported runner(s) {stray}; allowed: {list(TS_OS_ALLOWED)}")

    check_workflow_pins(workflow, "ts", section)

    version_fn = str(section.get("engine_version_fn", "engineVersion"))
    if not re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", version_fn):
        fail(f"[ts].engine_version_fn must be a JS identifier, got {version_fn!r}")

    return {
        "runtime": "ts",
        "engine_repo": ssot["engine_repo"],
        "engine_version": ssot["engine_version"],
        "engine_tag": f"v{ssot['engine_version']}",
        "package_name": name,
        "package_version": version,
        "tag": f"v{version}",
        "ts_emsdk": emsdk,
        "ts_engine_version_fn": version_fn,
        "ts_nodes": json.dumps(node_list),
        "ts_os": json.dumps(os_list),
        "ts_publish_node": publish_node,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kind", required=True, choices=["python", "rust", "ts"])
    ap.add_argument("--root", default=".", help="repository root (default: cwd)")
    ap.add_argument("--workflow", default=None, help="shared workflow file to drift-check pins against")
    args = ap.parse_args(argv[1:])

    root = Path(args.root).resolve()
    ssot = load_ssot(root)
    if ssot["runtime"] != args.kind:
        fail(
            f"leptris-runtime.toml declares runtime = {ssot['runtime']!r} but this workflow "
            f"is the {args.kind!r} runtime"
        )
    workflow = Path(args.workflow) if args.workflow else None

    if args.kind == "python":
        out = plan_python(root, ssot, workflow)
    elif args.kind == "rust":
        out = plan_rust(root, ssot, workflow)
    else:
        out = plan_ts(root, ssot, workflow)

    for key, value in out.items():
        if "\n" in str(value):
            fail(f"plan output {key} contains a newline (GITHUB_OUTPUT requires single-line values)")
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
