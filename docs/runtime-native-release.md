# Runtime native release workflows — the binding-repo contract

The nine non-Ruby leptris-org bindings share ONE release mechanism per
runtime kind, owned by this repository (`leptris/.github`, issue #2):

| File | Role |
|---|---|
| `.github/workflows/python-wheel-release.yml` | the reusable python release workflow (`on: workflow_call`) — plan, sdist (+ self-test), wheels, verify, publish |
| `.github/workflows/python-wheel-smoke.yml` | the reusable python post-publish smoke (published wheel from PyPI) |
| `.github/workflows/rust-crate-release.yml` | the reusable rust release workflow — plan (+ patch-only guard), release-pr, release |
| `.github/workflows/rust-crate-ci.yml` | the reusable rust CI workflow — plan, test, vendored, msrv |
| `.github/workflows/npm-wasm-release.yml` | the reusable TypeScript/WASM release workflow — plan, build-test, publish |
| `.github/workflows/npm-wasm-smoke.yml` | the reusable TypeScript/WASM post-publish smoke (published package from npm) |
| `.github/scripts/runtime_plan.py` | the plan reader: reads the caller's `leptris-runtime.toml`, validates it, emits every matrix and gate input |
| `.github/scripts/python_artifacts_gate.py` | the python packaging-doctrine + platform-completeness gate |
| `.github/scripts/python_registry_smoke.sh` | the published-wheel install + round-trip smoke (host and musl container) |

A binding repo's workflows shrink to thin `workflow_call` callers
(templates in §5). Everything else the repo must implement is the
contract in this document. The ruby precedent is
`docs/ruby-native-release.md` (same shape: one SSOT, a `plan` job, a
`publish: false` dry run, a separate smoke reusable workflow).

The engine-surface parity gate (leptris/.github#10) is the companion
contract — `.github/workflows/binding-surface-parity.yml` +
`.github/scripts/binding_surface_parity.py`, documented in
`docs/binding-surface-parity.md`. Every binding (all twelve, ruby
included) carries one caller (its §4); it compares the engine headers'
export macro declarations (`LEPTRIS_API` / `YEPTRIS_API` /
`TEPTRIS_API`) with the binding's low-level declaration source and
reports the per-binding parity table + fast-path coverage.

---

## 1. `leptris-runtime.toml` — the single source of truth

ONE TOML file at each binding repo's root. Every matrix, every image
pin, every completeness gate and every version check in the shared
workflows is derived from it through the `plan` job; **no workflow
inlines a floor, a minor, a platform, a node version or an engine
ref**, and no other file may carry a literal engine pin (a CI
`plan` run fails on drift — see §2).

```toml
# leptris-runtime.toml — the runtime SSOT (docs/runtime-native-release.md)
engine_repo = "leptris/leptris"       # the C engine repo, owner/name
engine_version = "1.10.16"            # the engine tag the build pins (v1.10.16)
package_version = "1.10.16.0"         # the published binding version
runtime = "python"                    # python | rust | ts

[python]
floor = "3.9"                         # requires-python floor (X.Y)
abi = "abi3"                          # abi3 | versioned
# minors: abi3 defaults to [floor]; versioned REQUIRES the full list
# minors = ["3.10", "3.11", "3.12", "3.13", "3.14"]
# versioned_minors (abi = "abi3" only): extra cpXY-cpXY wheels built
# ALONGSIDE the abi3 baseline (e.g. a non-limited-API fast allele)
# versioned_minors = ["3.12", "3.13", "3.14"]
free_threaded = "3.14"                # false | the cpXYt minor to also build
# free_threaded_platforms = [...]     # optional subset; default = platforms
platforms = [
  "manylinux2014_x86_64", "manylinux2014_aarch64", "manylinux2014_i686",
  "manylinux2014_armv7l", "manylinux2014_ppc64le", "manylinux2014_s390x",
  "manylinux_2_39_riscv64",
  "musllinux_1_2_x86_64", "musllinux_1_2_aarch64", "musllinux_1_2_i686",
  "musllinux_1_2_armv7l",
  "macosx_universal2", "win32", "win_amd64", "win_arm64",
]
engine_version_getter = "engine_version"   # the package's engine-version accessor
# cibuildwheel = "v4.3.5"             # optional pin fields — the plan asserts
# pypi_publish_action = "v1.14.3"     # they equal the workflow's `uses:` lines

[python.image_overrides]              # optional per-platform image override
# manylinux2014_i686 = "quay.io/pypa/manylinux_2_28_i686:2026.12.26-1"

[rust]
toolchain = "1.98.0"                  # the CI toolchain (rustup-installed)
msrv = "1.86"                         # the MSRV lane toolchain
vendored_default = true               # run the vendored lane on every OS
os = ["ubuntu-latest", "macos-latest", "windows-latest"]
# lib_path_env = "LEPTRIS_LIB_PATH"   # default: <CRATE>_LIB_PATH
# release_plz_action = "v0.5"         # optional pin fields (drift-asserted)
# crates_io_auth_action = "v1"

[ts]
node = ["20", "22", "24"]             # the CI/smoke matrix; the highest is the publish node
emsdk = "3.1.74"
os = ["ubuntu-latest", "macos-latest", "windows-latest"]
engine_version_fn = "engineVersion"   # named export returning the engine version
# setup_emsdk = "v16"                 # optional pin field (drift-asserted)
```

Only the section matching `runtime` is read; the other sections are
ignored (a repo may carry all three while it migrates, but the file
declares exactly one `runtime`).

### Top-level keys

| key | meaning | plan check |
|---|---|---|
| `engine_implementation` | `"c"` (default: a binding over a C engine) or `"rust"` (a native Rust engine such as `reptirs`, §8) | must be `"c"` or `"rust"`; `"rust"` requires `runtime = "rust"` and drops the `engine_repo`/`engine_version` requirement |
| `engine_repo` | the engine repository, `owner/name` | required for `"c"`; must be `owner/name` when present |
| `engine_version` | the engine release the build pins | required for `"c"`; `X.Y.Z`; the engine is checked out at `v<engine_version>` (rust/ts), and the rust vendored snapshot pin must equal it; validated when present for `"rust"` |
| `package_version` | the published binding version | python: PEP 440 numeric (`X.Y.Z[.W]`); rust/npm: `X.Y.Z`; must equal the package metadata (§2) |
| `runtime` | `python` \| `rust` \| `ts` | must match the workflow's kind |

### `[python]` keys

| key | meaning |
|---|---|
| `floor` | the `requires-python` floor, `X.Y` (must equal `pyproject.toml`) |
| `abi` | `abi3` (one wheel per platform, `cp<floor>-abi3`) or `versioned` (one wheel per declared minor) |
| `minors` | abi3: optional, defaults to `[floor]`; versioned: required, the full `cpXY` list, starting at the floor |
| `versioned_minors` | optional (abi3 only): X.Y list of extra per-version `cpXY-cpXY` wheels built on every platform alongside the abi3 baseline; each entry must be >= `floor` and unique |
| `free_threaded` | `false`, or the free-threaded interpreter minor (e.g. `"3.14"` → `cp314t` wheels) |
| `free_threaded_platforms` | optional subset of `platforms` that builds the free-threaded wheel; default: all |
| `platforms` | canonical platform ids from the shared vocabulary (§1.1) |
| `engine_version_getter` | the installed package's engine-version accessor (a callable or attribute); default `engine_version` |
| `cibuildwheel`, `pypi_publish_action` | optional pin fields; the plan asserts they equal the workflow's `uses:` pins |
| `[python.image_overrides]` | optional `platform = "registry/name:tag"` override (never `:latest`) |

### `[rust]` keys

| key | meaning |
|---|---|
| `toolchain` | the rustup toolchain every CI/release lane installs (`uses:` cannot carry an expression, so no floating toolchain action) |
| `msrv` | the MSRV lane toolchain; must equal `Cargo.toml [package].rust-version` when that key exists |
| `vendored_default` | whether the vendored-snapshot lane runs (default `true`; for `engine_implementation = "rust"` default `false` and `true` is refused) |
| `os` | the OS matrix; must include `ubuntu-latest`; the system-engine lane runs the non-Windows subset, the vendored lane all of it; native Rust engines test every OS here |
| `lib_path_env` | the env var `rust-crate-ci.yml` exports for the built engine; default `<CRATE>_LIB_PATH` (`LEPTRIS_LIB_PATH`, `YEPTRIS_LIB_PATH`, `TEPTRIS_LIB_PATH`); optional/empty for native Rust engines |
| `release_plz_action`, `crates_io_auth_action` | optional pin fields (drift-asserted) |

### `[ts]` keys

| key | meaning |
|---|---|
| `node` | the node major matrix for CI and smoke; the highest entry is the publish node and must be ≥ 24 (npm Trusted Publishing needs npm ≥ 11.5.1) |
| `emsdk` | the emsdk version every lane installs |
| `os` | the OS matrix (default ubuntu/macos/windows) |
| `engine_version_fn` | the package's named export returning the engine version string (sync or async); default `engineVersion` |
| `setup_emsdk` | optional pin field; the plan asserts it equals the workflow's `mymindstorm/setup-emsdk@` pin |

### 1.1 Canonical python platform vocabulary and the shared topology

| canonical id | cell (runner) | cibuildwheel target | container engine | qemu | image (dated pin) | wheel token the gate matches |
|---|---|---|---|---|---|---|
| `manylinux2014_x86_64` | `ubuntu-latest` | `manylinux_x86_64` | docker | — | `quay.io/pypa/manylinux2014_x86_64:2026.12.26-1` | `manylinux2014_x86_64` |
| `manylinux2014_aarch64` | `ubuntu-24.04-arm` | `manylinux_aarch64` | docker | — | `quay.io/pypa/manylinux2014_aarch64:2026.12.26-1` | `manylinux2014_aarch64` |
| `manylinux2014_i686` | `ubuntu-latest` | `manylinux_i686` | podman | — | `quay.io/pypa/manylinux2014_i686:2026.12.26-1` | `manylinux2014_i686` |
| `manylinux2014_armv7l` | `ubuntu-latest` | `manylinux_armv7l` | podman | `arm` | `quay.io/pypa/manylinux_2_31_armv7l:2026.12.26-1` ¹ | `manylinux2014_armv7l` |
| `manylinux2014_ppc64le` | `ubuntu-latest` | `manylinux_ppc64le` | podman | `ppc64le` | `quay.io/pypa/manylinux2014_ppc64le:2026.12.26-1` | `manylinux2014_ppc64le` |
| `manylinux2014_s390x` | `ubuntu-latest` | `manylinux_s390x` | podman | `s390x` | `quay.io/pypa/manylinux2014_s390x:2026.12.26-1` | `manylinux2014_s390x` |
| `manylinux_2_39_riscv64` | `ubuntu-latest` | `manylinux_riscv64` | podman | `riscv64` | `quay.io/pypa/manylinux_2_39_riscv64:2026.12.26-1` | `manylinux_2_39_riscv64` |
| `musllinux_1_2_x86_64` | `ubuntu-latest` | `musllinux_x86_64` | docker | — | `quay.io/pypa/musllinux_1_2_x86_64:2026.12.26-1` | `musllinux_1_2_x86_64` |
| `musllinux_1_2_aarch64` | `ubuntu-24.04-arm` | `musllinux_aarch64` | docker | — | `quay.io/pypa/musllinux_1_2_aarch64:2026.12.26-1` | `musllinux_1_2_aarch64` |
| `musllinux_1_2_i686` | `ubuntu-latest` | `musllinux_i686` | podman | — | `quay.io/pypa/musllinux_1_2_i686:2026.12.26-1` | `musllinux_1_2_i686` |
| `musllinux_1_2_armv7l` | `ubuntu-latest` | `musllinux_armv7l` | podman | `arm` | `quay.io/pypa/musllinux_1_2_armv7l:2026.12.26-1` | `musllinux_1_2_armv7l` |
| `musllinux_1_2_riscv64` | `ubuntu-latest` | `musllinux_riscv64` | podman | `riscv64` | `quay.io/pypa/musllinux_1_2_riscv64:2026.12.26-1` | `musllinux_1_2_riscv64` |
| `macosx_universal2` | `macos-latest` | `macosx_universal2` | — | — | — | `universal2` |
| `win32` | `windows-latest` | `win32` (`CIBW_ARCHS_WINDOWS=x86`) | — | — | — | `win32` |
| `win_amd64` | `windows-latest` | `win_amd64` | — | — | — | `win_amd64` |
| `win_arm64` | `windows-11-arm` | `win_arm64` | — | — | — | `win_arm64` |

¹ pypa publishes no `manylinux2014_armv7l` image: the cell rides the
`manylinux_2_31_armv7l` image with the plan-supplied
`CIBW_ENVIRONMENT` fragment `AUDITWHEEL_PLAT=manylinux2014_armv7l`
(the leptris-py release.yml policy).

Rules: manylinux2014 (glibc 2.17) is the default policy; every linux
image is a dated `quay.io` pin from ONE table in `runtime_plan.py`
(never `:latest`); podman is the engine for the emulated / 32-bit legs
(leptris-py#370); QEMU binfmt handlers are registered through
`docker/setup-qemu-action@v3` with the pinned
`tonistiigi/binfmt:qemu-v10.2.3` image. A repo may ship a subset of
the vocabulary while it migrates; an id with no cell fails the plan.

---

## 2. The `plan` job contract

Every shared workflow starts with a `plan` job that

1. checks out the **caller** repo (the default `actions/checkout` in a
   called workflow) at `inputs.ref || github.sha`, and this repository
   at the workflow's own pin (`job.workflow_repository` /
   `job.workflow_sha`) into `.org-shared`;
2. runs `python3 .org-shared/.github/scripts/runtime_plan.py --kind <kind>
   --workflow <this workflow file> | tee -a "$GITHUB_OUTPUT"`;
3. exposes the plan step's outputs as job outputs (below). Every
   downstream matrix is `include: ${{ fromJSON(needs.plan.outputs.<matrix>) }}`
   or `matrix.<axis>: ${{ fromJSON(...) }}`.

`runtime_plan.py` FAILS (the whole run) on:

- an SSOT schema violation (missing/ill-typed key, unknown platform,
  unknown runner, `:latest` image, a `minors` list that does not start
  at the floor, a `free_threaded` minor below the floor, a
  `versioned_minors` entry below the floor / duplicate, or
  `versioned_minors` used with `abi = "versioned"`);
- **package-metadata drift** — the SSOT `package_version` must equal
  `pyproject.toml [project].version` / `Cargo.toml [package].version` /
  `package.json version`; `pyproject.toml requires-python` must equal
  `>=floor`; `Cargo.toml rust-version` must equal `[rust].msrv` when
  present;
- **vendored-snapshot drift** (rust) — `vendor/<engine>/ENGINE_VERSION`
  or `vendor/<engine>/ENGINE_REF` must name the SSOT `engine_version`;
- **release-plz shape** (rust) — `release-plz.toml` must set
  `[workspace] publish = false` (the shared workflow owns the guarded
  explicit publish);
- **action-pin drift** — every third-party action the workflow uses
  (`pypa/cibuildwheel`, `pypa/gh-action-pypi-publish`,
  `MarcoIeni/release-plz-action`, `rust-lang/crates-io-auth-action`,
  `mymindstorm/setup-emsdk`) must be pinned at the SSOT's pin field
  (default: `v4.3.5`, `v1.14.3`, `v0.5`, `v1`, `v16`); bumping a pin
  is one SSOT edit plus the matching workflow edit;
- **the PATCH-ONLY law** (rust, every run incl. dry runs) — the crate
  version must stay on the most recently published version's
  `major.minor` line and raise the patch (leptris-rs
  `version-guard.yml`, now shared; the baseline is the LAST publish in
  the crates.io sparse index — the index is an append-only log — so a
  stray higher minor already on crates.io cannot mask a new non-patch
  bump).

A repo's own CI can run the same assertion on any PR:
`python3 .github/scripts/runtime_plan.py --kind <kind>` (vendored
copy) — or just let the `release-dryrun` caller's `plan` job fail.

### Plan outputs — python

| output | shape |
|---|---|
| `package_name`, `package_version`, `tag` | from `pyproject.toml` / the SSOT; `tag` = `v<package_version>` |
| `engine_repo`, `engine_version`, `engine_tag` | `engine_tag` = `v<engine_version>` |
| `python_floor`, `python_abi`, `python_free_threaded` | `"3.9"`, `abi3`\|`versioned`, `"3.14"`\|`false` |
| `python_platforms` | space-separated canonical ids |
| `python_engine_version_getter` | the accessor name |
| `python_required_tokens` | JSON list of wheel-filename tokens the completeness gate requires |
| `python_required_free_threaded` | JSON list of tokens that must carry a `cpXYt` wheel |
| `python_required_minors` | JSON list of `cpXY` (versioned abi; empty for abi3) |
| `python_required_versioned_minors` | JSON list of `cpXY` per-version wheels required alongside the abi3 baseline (`versioned_minors`; empty otherwise) |
| `python_wheel_matrix` | JSON `[{cell_name, platform, abi, match, target, os, cibw_build, archs_linux, archs_macos, archs_windows, container_engine, image_var, image, qemu, plan_cibw_environment}]` — a `versioned_minors` SSOT adds one `<platform>-versioned` cell per platform |
| `python_smoke_matrix` | JSON `[{family, os, python, kind: host\|alpine, image}]` |

### Plan outputs — rust

| output | shape |
|---|---|
| `package_name`, `package_version`, `tag` | crate name/version; `tag` = `<crate>-v<version>` (release-plz's workspace convention) |
| `engine_repo`, `engine_version`, `engine_tag` | `engine_tag` = `v<engine_version>`; all empty strings for a native Rust engine |
| `rust_toolchain`, `rust_msrv`, `rust_lib_path_env` | from the SSOT (`rust_lib_path_env` is `""` for a native Rust engine) |
| `rust_vendored_default` | `"true"` / `"false"` |
| `rust_vendor_pin_file` | the snapshot pin file (already asserted equal); `""` for a native Rust engine |
| `rust_published_latest` | the most recent crates.io publish ('' when unpublished) |
| `rust_test_matrix` | JSON `[{os}]` — the non-Windows OSes (every `[rust].os` runner for a native Rust engine) |
| `rust_vendored_matrix` | JSON `[{os}]` — every OS (`[]` for a native Rust engine) |
| `rust_msrv_matrix` | JSON `[{os: ubuntu-latest}]` |
| `rust_native_engine` | `"true"` when `engine_implementation = "rust"`, else `"false"` |

### Plan outputs — ts

| output | shape |
|---|---|
| `package_name`, `package_version`, `tag` | from `package.json`; `tag` = `v<package_version>` |
| `engine_repo`, `engine_version`, `engine_tag` | `engine_tag` = `v<engine_version>` |
| `ts_emsdk`, `ts_engine_version_fn` | from the SSOT |
| `ts_nodes`, `ts_os` | JSON lists (the matrix axes) |
| `ts_publish_node` | the highest `node` entry |

---

## 3. Build and packaging contract

The workflows run these repo commands; they never know the binding's
internals beyond this surface.

### 3.1 Python

| command / file | contract |
|---|---|
| `scripts/make-sdist.sh` | builds exactly ONE `dist/*.tar.gz` that compiles the engine at install (engine source vendored). Run on `ubuntu-latest` at the SSOT floor interpreter. |
| `scripts/cibw_env.sh` | optional per-cell hook, run before cibuildwheel with `CELL_PLATFORM`, `CELL_OS`, `CELL_ARCH`, `CELL_ABI`, `ENGINE_REPO`, `ENGINE_VERSION`, `ENGINE_TAG`, `PACKAGE_VERSION`, `PLAN_CIBW_ENVIRONMENT` in the environment; prints `CIBW_*=value` lines — the repo's build recipe (`CIBW_BEFORE_ALL_LINUX/MACOS/WINDOWS`, `CIBW_BEFORE_BUILD`, `CIBW_ENVIRONMENT*`, `CIBW_TEST_COMMAND`, `CIBW_TEST_REQUIRES`, `CIBW_BUILD_FRONTEND`, …). `CELL_ABI` is `abi3` for the baseline cells and `versioned` for the extra `versioned_minors` cells. Every cell's `CIBW_ENVIRONMENT` also carries `LEPTRIS_WHEEL_ABI=abi3|versioned` from the plan, so package build code can branch on it directly. |
| ↳ reserved keys | the workflow owns `CIBW_BUILD`, `CIBW_ARCHS_LINUX/MACOS/WINDOWS`, `CIBW_CONTAINER_ENGINE` and `CIBW_MANYLINUX_*_IMAGE` / `CIBW_MUSLLINUX_*_IMAGE`; a hook emitting one FAILS the cell. `CIBW_ENVIRONMENT` is merged: the plan fragment first, the hook's value last (it wins). Default `CIBW_TEST_COMMAND` when the hook gives none: `python scripts/runtime_smoke.py`. |
| `scripts/runtime_smoke.py` | imports the INSTALLED package by name, round-trips a parse, exits non-zero on failure. Run by the sdist self-test, cibuildwheel's test command and the published-wheel smoke — always from a directory that is not the checkout, so the import resolves to the installed copy. |
| `<package>.engine_version()` | the engine-version accessor (or `[python].engine_version_getter`, e.g. `libleptris_version`): returns the loaded engine's version string; the smokes assert it equals the SSOT `engine_version` (a leading `v` is tolerated). |

Packaging doctrine the `verify` job enforces on every artifact
(`python_artifacts_gate.py`): each wheel carries a compiled binary
(`.so`/`.pyd`/`.dylib`/`.dll`) AND ≥ 20 engine `.c`/`.h` sources; the
sdist carries ≥ 20 engine sources and a build file; macOS wheels are
`universal2` fat Mach-O with x86_64 + arm64 slices; wheels + the sdist
are ONE publish set (teptris-py#172); every SSOT platform token, every
free-threaded token and every declared minor is present. With
`versioned_minors`, the gate requires the abi3 baseline wheel for every
platform token AND a `cpXY-cpXY` wheel for every declared minor on
every platform token, and rejects versioned wheels whose minor was not
declared.

### 3.2 Rust

| command / file | contract |
|---|---|
| `Cargo.toml` | `[package] name/version` (version == SSOT `package_version`); the `vendored` feature compiles the checked-in snapshot (`vendor/<engine>/`) through `cc`, off by default |
| `vendor/<engine>/ENGINE_VERSION` or `vendor/<engine>/ENGINE_REF` | the snapshot's engine pin — a version line (`1.10.16`) or `ref refs/tags/vX.Y.Z`; must equal the SSOT `engine_version` (refreshed as one unit) |
| `release-plz.toml` | `[workspace] publish = false`; `git_release_enable = true` (the tag + GitHub release) |
| `scripts/build_engine.sh` | used by `rust-crate-ci.yml`: builds the checked-out engine (`ENGINE_SRC`) shared library and prints the library path on its LAST stdout line; the workflow exports `<lib_path_env>=<path>` for `cargo build/test/clippy` |
| `Cargo.lock` | committed (the MSRV lane runs `--locked`) |

### 3.3 TypeScript / WASM

| command / file | contract |
|---|---|
| `package.json` | `name`, `version` (== SSOT), a `test` script running the FULL suite (`npm test`) |
| `build.sh` | reads `ENGINESRC` (the engine `src/` dir the workflow checked out at `v<engine_version>`) and emits `dist/*.mjs` + `dist/*.wasm`; zero `emcc` warnings (the wasm32 portability class) |
| `<export>()` named by `[ts].engine_version_fn` | returns the engine version string (sync or async); the smoke asserts it equals the SSOT `engine_version` |
| `scripts/runtime_smoke.mjs` | imports the INSTALLED package by name and round-trips a wasm parse; exits non-zero on failure |

---

## 4. Tag, release and publish conventions

| runtime | tag | GitHub release | registry publish |
|---|---|---|---|
| python | `v<package_version>` created by the publish job (idempotent: an existing tag is reused) | created with the wheel + sdist assets | `pypa/gh-action-pypi-publish@v1.14.3`, `environment: pypi`, `skip-existing: true` after a check-first guard that compares the publish-set FILENAMES with the PyPI release's live files (a partial upload — leptris-py#442, 7 of 24 files — resumes instead of skipping) |
| rust | `<crate>-v<version>` created by release-plz `release` | created by release-plz | explicit `cargo publish --no-verify -p <crate>` after the sparse-index existence check, token from `rust-lang/crates-io-auth-action@v1` (OIDC); a yanked version fails loudly (crates.io never re-accepts it) |
| ts | `v<package_version>` created by the publish job | created with `dist/*.mjs` + `dist/*.wasm` | `npm publish --provenance --access public` through npm Trusted Publishing (OIDC) after the `npm view` check-first guard |

Idempotence: every publish path is check-first — a re-dispatch of a
published version is a no-op that still completes the tag and the
GitHub release. `publish: false` is the dry run everywhere (§5).

Permissions (the caller owns them; the called jobs declare none for
their write steps):

| caller | permissions |
|---|---|
| python publish | `contents: write` (tag, release), `id-token: write` (PyPI OIDC), `actions: read` |
| rust publish | `contents: write`, `pull-requests: write` (release PR), `id-token: write` (crates.io OIDC), `actions: read` |
| ts publish | `contents: write` (tag, release), `id-token: write` (npm OIDC), `actions: read` |
| every dry run | `contents: read`, `actions: read` |

Registry trusted-publisher registrations (owner setup, once per repo):

- **PyPI** — project → Trusted Publisher: owner `leptris`, repository
  `<binding>-py`, workflow filename = the CALLER's release workflow
  (`release.yml`), environment `pypi`.
  *Caveat:* the shared `publish` job carries the upload step
  (`pypi_upload: true`, the default). PyPI's trusted-publisher check
  matches the OIDC `job_workflow_ref` claim against the registered
  repository's own workflow file, and the PyPI docs state that
  reusable workflows cannot currently be the trusted publisher's
  workflow (warehouse#11096). If the upload is rejected on that claim,
  set `pypi_upload: false` and add the caller-side `pypi-publish` job
  (§5.1.1): it runs in the caller's own workflow file — which is the
  file the registration names — and uploads the `python-publish-set`
  artifact the shared workflow produced.
- **crates.io** — Account → Trusted Publishing: `<owner>/<binding>-rs`,
  workflow filename `release.yml` (the caller).
- **npm** — package → Trusted Publisher: repository `<binding>-ts`,
  workflow filename = the CALLER's release workflow filename (npm's
  validation "checks the calling workflow's name"), environment empty.

---

## 5. Caller templates

`@main` below is the pin the caller references; a repo may pin this
repository at a release tag instead. `workflows: [release]` in a smoke
caller must match the release caller's `name:`.

### 5.1 Python — `release.yml` (the real train)

```yaml
name: release

on:
  workflow_dispatch:
  # auto-release: a version bump landing on main IS the decision
  push:
    branches: [main]
    paths: ['pyproject.toml', 'leptris-runtime.toml']

concurrency:
  group: release
  cancel-in-progress: false

permissions:
  contents: write
  id-token: write
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/python-wheel-release.yml@main
    with:
      ref: ''
      publish: true
    secrets: inherit
```

#### 5.1.1 `pypi-publish` (only when `pypi_upload: false`)

```yaml
  pypi-publish:
    needs: release
    if: needs.release.outputs.publish_needed == 'true'
    runs-on: ubuntu-latest
    environment: pypi
    steps:
      - uses: actions/download-artifact@v8
        with:
          name: python-publish-set
          path: dist
      - uses: pypa/gh-action-pypi-publish@v1.14.3
        with:
          packages-dir: dist
          skip-existing: true
```

### 5.2 Python — `release-dryrun.yml` (the rehearsal lane)

```yaml
name: release-dryrun

on:
  pull_request:
    paths:
      - '.github/workflows/release*.yml'
      - '.github/workflows/wheel-smoke.yml'
      - 'leptris-runtime.toml'
      - 'pyproject.toml'
      - 'setup.py'
      - 'MANIFEST.in'
      - 'scripts/**'
  workflow_dispatch:

concurrency:
  group: release-dryrun-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/python-wheel-release.yml@main
    with:
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
      publish: false
    secrets: inherit
```

### 5.3 Python — `wheel-smoke.yml` (published-wheel smoke)

```yaml
name: wheel-smoke

on:
  workflow_run:
    workflows: [release]
    types: [completed]
  workflow_dispatch:
    inputs:
      version:
        description: 'Published version to smoke (default: latest on PyPI)'
        type: string
        required: false
        default: ''

permissions:
  contents: read

jobs:
  smoke:
    if: github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'
    uses: leptris/.github/.github/workflows/python-wheel-smoke.yml@main
    with:
      version: ${{ inputs.version || '' }}
      ref: ${{ github.event.workflow_run.head_sha || github.sha }}
    secrets: inherit
```

### 5.4 Rust — `release.yml` + `release-dryrun.yml`

```yaml
name: release

on:
  push:
    branches: [main]
  workflow_dispatch:

concurrency:
  group: release
  cancel-in-progress: false

permissions:
  contents: write
  pull-requests: write
  id-token: write
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/rust-crate-release.yml@main
    with:
      ref: ''
      publish: true
    secrets: inherit   # passes the optional RELEASE_TOKEN PAT
```

The dry run (also the release-PR gate — the patch-only guard runs in
`plan`):

```yaml
name: release-dryrun

on:
  pull_request:
    paths:
      - '.github/workflows/release*.yml'
      - 'leptris-runtime.toml'
      - 'Cargo.toml'
      - 'Cargo.lock'
      - 'release-plz.toml'
      - 'vendor/**'
  workflow_dispatch:

concurrency:
  group: release-dryrun-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/rust-crate-release.yml@main
    with:
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
      publish: false
    secrets: inherit
```

### 5.5 Rust — `ci.yml`

```yaml
name: ci

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

concurrency:
  group: ci-${{ github.head_ref || github.ref_name }}
  cancel-in-progress: true

permissions:
  contents: read

jobs:
  ci:
    uses: leptris/.github/.github/workflows/rust-crate-ci.yml@main
    with:
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
    secrets: inherit
```

### 5.6 TypeScript — `release.yml`, `release-dryrun.yml`, `wasm-smoke.yml`

```yaml
name: release

on:
  workflow_dispatch:
  push:
    branches: [main]
    paths: ['package.json', 'leptris-runtime.toml']

concurrency:
  group: release
  cancel-in-progress: false

permissions:
  contents: write
  id-token: write
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/npm-wasm-release.yml@main
    with:
      ref: ''
      publish: true
    secrets: inherit
```

```yaml
name: release-dryrun

on:
  pull_request:
    paths:
      - '.github/workflows/release*.yml'
      - '.github/workflows/wasm-smoke.yml'
      - 'leptris-runtime.toml'
      - 'package.json'
      - 'build.sh'
      - 'src/**'
      - 'scripts/runtime_smoke.mjs'
  workflow_dispatch:

concurrency:
  group: release-dryrun-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: read
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/npm-wasm-release.yml@main
    with:
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
      publish: false
    secrets: inherit
```

```yaml
name: wasm-smoke

on:
  workflow_run:
    workflows: [release]
    types: [completed]
  workflow_dispatch:
    inputs:
      version:
        description: 'Published version to smoke (default: latest on npm)'
        type: string
        required: false
        default: ''

permissions:
  contents: read

jobs:
  smoke:
    if: github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'
    uses: leptris/.github/.github/workflows/npm-wasm-smoke.yml@main
    with:
      version: ${{ inputs.version || '' }}
      ref: ${{ github.event.workflow_run.head_sha || github.sha }}
    secrets: inherit
```

---

## 6. Workflow interface reference

### `python-wheel-release.yml`

| input | type | default | meaning |
|---|---|---|---|
| `publish` | boolean | false | `false` = dry run (no tag, release, upload) |
| `ref` | string | '' | commit to build; empty = the calling ref |
| `pypi_upload` | boolean | true | `false` = skip the in-workflow PyPI upload (§4) |

Outputs: `version`, `tag`, `publish_needed`. Jobs: `plan` · `sdist` ·
`wheels` · `verify` · `publish`. Artifacts: `python-sdist`,
`python-wheels-<platform>`, `python-publish-set` (wheels + sdist).
Secrets: `RELEASE_TOKEN` (optional PAT with the `workflow` scope; used
for the tag push and the GitHub release, falling back to GITHUB_TOKEN).
GITHUB_TOKEN is refused when the tagged commit's workflow files differ
from the default branch head at push time — the PAT lets the tag land
even when main moved with a workflow change while the train was
building. The PyPI upload itself stays OIDC (no token).

### `python-wheel-smoke.yml`

| input | type | default | meaning |
|---|---|---|---|
| `version` | string | '' | published version; empty = latest on PyPI |
| `ref` | string | '' | caller repo commit (SSOT + `scripts/runtime_smoke.py`) |

Jobs: `plan` · `smoke` (one row per SSOT platform family: glibc linux
on `ubuntu-latest`, musl linux in `python:3.12.12-alpine3.22`, macOS on
`macos-latest`, Windows on `windows-latest`).

### `rust-crate-release.yml`

| input | type | default | meaning |
|---|---|---|---|
| `publish` | boolean | false | `false` = plan only (SSOT + pin + patch-only checks) |
| `ref` | string | '' | commit to release |

Secrets: `RELEASE_TOKEN` (optional PAT). Outputs: `version`, `tag`,
`published`. Jobs: `plan` · `release-pr` · `release`.

### `rust-crate-ci.yml`

| input | type | default | meaning |
|---|---|---|---|
| `ref` | string | '' | commit to test |

Jobs: `plan` · `test` (system engine at the SSOT tag, build/test +
fmt + clippy on the unix lanes) · `vendored` (every SSOT OS) · `msrv`.

### `npm-wasm-release.yml`

| input | type | default | meaning |
|---|---|---|---|
| `publish` | boolean | false | `false` = build + test the matrix only |
| `ref` | string | '' | commit to build |

Outputs: `version`, `tag`, `published`. Jobs: `plan` · `build-test`
(`node` × `os` from the SSOT) · `publish`.

### `npm-wasm-smoke.yml`

| input | type | default | meaning |
|---|---|---|---|
| `version` | string | '' | published version; empty = latest on npm |
| `ref` | string | '' | caller repo commit (SSOT + `scripts/runtime_smoke.mjs`) |

Jobs: `plan` · `smoke` (`node` × `os` from the SSOT).

### Action pins (one set, everywhere)

`actions/checkout@v7`, `actions/setup-python@v7`, `actions/setup-node@v7`,
`actions/upload-artifact@v7`, `actions/download-artifact@v8`,
`docker/setup-qemu-action@v3` (+ `tonistiigi/binfmt:qemu-v10.2.3`),
`pypa/cibuildwheel@v4.3.5`, `pypa/gh-action-pypi-publish@v1.14.3`,
`MarcoIeni/release-plz-action@v0.5`, `rust-lang/crates-io-auth-action@v1`,
`mymindstorm/setup-emsdk@v16`. No `@main`/`@master` action refs, no
`:latest` images (the musl smoke rides `python:3.12.12-alpine3.22`).
The rust toolchain is not an action pin: `uses:` cannot take an
expression, so every lane installs the SSOT toolchain with
`rustup toolchain install`.

---

## 7. What each repo changes when it migrates

Common to all nine:

1. Add `leptris-runtime.toml` (§1) and make the package metadata agree
   with it (`package_version`, floor/msrv).
2. Delete every literal engine ref from every workflow — the engine
   comes from the SSOT (checked out at `v<engine_version>`).
3. Replace the hand-written release/CI workflows with the §5 callers;
   add the dry-run and smoke callers.
4. Re-register the registry trusted publisher for the CALLER workflow
   filename (§4) and create the `pypi` environment where used.
5. Add the engine-surface parity caller (`docs/binding-surface-parity.md`
   §4), pinned to this repo's engine pin; start `report_only: true`.

Python-specific: one cibuildwheel (`v4.3.5`); `scripts/make-sdist.sh`
+ install-from-tarball self-test; `scripts/cibw_env.sh` carrying the
repo's before-all/environment recipe (leptris-py's
`vendor_libleptris.sh`, teptris-py's `ci-lib-build.sh`); an
`engine_version()` accessor (leptris-py: point
`engine_version_getter` at `libleptris_version` until it exists;
yeptris-py: expose one — `_ffi._ENGINE_VERSION` is private today); the
union platform list (§1.1) and the abi3 + free-threaded policy.

Rust-specific: `release-plz.toml [workspace] publish = false` in all
three; CI never builds the engine at `main` (leptris-rs, yeptris-rs);
`scripts/build_engine.sh`; one token identity decision
(`LEPTRIS_CI_PAT_TOKEN` or `github.token`) documented per repo.

TypeScript-specific: delete the dual-SHA `ENGINE_REF`
(yeptris-ts) and the default-branch checkout (teptris-ts js-tier);
`npm test` runs the full suite at publish (leptris-ts, yeptris-ts);
the publish workflow owns `v<version>` + the GitHub release
(leptris-ts, teptris-ts never created them); the smoke accessor name
in `[ts].engine_version_fn` (`version` for leptris-ts and yeptris-ts).

---

## 8. Native Rust engine repositories (`engine_implementation = "rust"`)

A native Rust engine (the engine implementation itself is the
published crate — `reptirs`, the RDF 1.2 engine) joins the same shared
train without the binding-specific engine pin. Its `leptris-runtime.toml`
declares `engine_implementation = "rust"` and drops `engine_repo` and
`engine_version`:

```toml
# leptris-runtime.toml — a native Rust engine (docs/runtime-native-release.md §8)
engine_implementation = "rust"   # the crate is the engine (no C engine pin)
package_version = "0.1.0"        # == Cargo.toml [package].version
runtime = "rust"

[rust]
toolchain = "stable"             # the toolchain every shared lane installs
msrv = "1.88"                    # == Cargo.toml [package].rust-version
vendored_default = false         # refused when true: there is no vendored snapshot
os = ["ubuntu-latest", "macos-latest", "windows-latest"]
```

### What the plan changes

* `load_ssot` requires only `package_version` and `runtime` (plus the
  `[rust]` section); `engine_repo`/`engine_version` are optional and,
  when present, still format-validated. `engine_implementation = "rust"`
  requires `runtime = "rust"`.
* `plan_rust` skips `vendor/<engine>/ENGINE_VERSION` and
  `scripts/build_engine.sh`; there is no vendored-snapshot lane
  (`rust_vendored_default = "false"`, `rust_vendored_matrix = "[]"`)
  and `[rust].vendored_default = true` is refused.
* The PATCH-ONLY guard, the `release-plz.toml` `[workspace] publish =
  false` requirement, the action-pin drift check, the crate
  name/version/msrv agreement (`Cargo.toml [package].rust-version ==
  [rust].msrv`) and the tag convention `<crate>-v<version>` are
  unchanged.
* Plan outputs `engine_repo`, `engine_version`, `engine_tag` and
  `rust_vendor_pin_file` are empty strings,
  `rust_native_engine = "true"`, and `rust_test_matrix` covers every
  `[rust].os` runner (including `windows-latest`: there is no engine
  build to exclude).

### CI lanes (`rust-crate-ci.yml`)

* `test` (`cargo test (ubuntu-latest, native engine)`): `cargo build
  --workspace`, `cargo test --workspace`, `cargo fmt --all --check` and
  `cargo clippy --workspace --all-targets -- -D warnings` (Linux) — no
  engine checkout, no `build_engine.sh`, no `lib_path_env` export.
* `vendored`: never runs for a native Rust engine.
* `msrv`: `cargo test -p "$CRATE" --locked` on the SSOT `msrv`
  toolchain (no `--features vendored`).

### Release train (`rust-crate-release.yml`)

The release PR (release-plz), the SSOT `package_version` sync, the
OIDC exchange (`rust-lang/crates-io-auth-action@v1`), the sparse-index
idempotence check, the explicit `cargo publish --no-verify -p <crate>`
and the `<crate>-v<version>` tag + GitHub release are identical to a
binding repo. The caller is a thin `release.yml` (the filename
crates.io Trusted Publishing registers — the caller's filename, not the
shared workflow's).

**First publish bootstrap:** crates.io has no pending trusted-publisher
concept for an unpublished crate. The owner publishes the first version
once with a `publish-new`-scoped API token (`cargo publish --locked`),
then registers the Trusted Publisher in the crate settings (provider
GitHub Actions, repository `leptris/<repo>`, workflow filename
`release.yml`, optional environment name), revokes the bootstrap token,
and later releases run through the shared OIDC flow. See §4 for the
Trusted Publisher registration details.
