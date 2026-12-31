# Ruby native-bundle release workflow — the gem-repo contract

The leptris ruby bindings (`leptris-ruby`, `yeptris-ruby`, `teptris-ruby`)
share ONE release train, owned by this repository:

| File | Role |
|---|---|
| `.github/workflows/native-gem-release.yml` | the reusable release workflow (`on: workflow_call`) — bump, plan, toolchain, build, assemble, verify, publish |
| `.github/workflows/native-gem-smoke.yml` | the reusable post-publish smoke workflow (`on: workflow_call`) |
| `.github/actions/native-toolchain/action.yml` | the composite action that resolves every build cell's docker image from Docker Hub at run time |
| `.github/scripts/native_plan.rb` | the plan reader: reads the gem repo's `lib/<gem>/supported.rb`, validates it against the shared topology, emits every matrix and gate input |
| `.github/scripts/*` | the shared build/assemble/gate shell scripts the workflow jobs run |

A gem repo's `.github/workflows/release.yml` shrinks to a thin
`workflow_call` caller (templates below). Everything else the repo must
implement is the contract in this document.

The same train also serves gems outside the leptris bindings — the
eiko* Rust/magnus gems, built by a shared rb-sys-dock cross-build
composite action instead of the C-engine rake-compiler cells — through
the optional generalized inputs (`build_action`, `build_action_inputs`,
`source_command`, `version_file`, `bundle_glob`, `smoke_script`,
`source_verify`; `engine_repo`/`engine_version` are optional). Every
generalized input defaults to today's C-engine behavior, so existing
callers are unchanged. See section 6.

---

## 1. `lib/<gem>/supported.rb` — the single source of truth

The ruby minor list, the per-platform minor map, the canonical platform
list and the glibc floors live in ONE Ruby file per gem, read by the
`plan` job (`scripts/native_plan.rb`). **No workflow inlines any of
them** — the plan fails when `supported.rb` names a platform or host
minor the shared workflow has no cell/step for (the CI drift
assertion), and the publish completeness gate is derived from the plan
outputs, never hardcoded.

The file's location is name-agnostic: `lib/<gem>/supported.rb`, the
nested path of a hyphenated gem (`eikomatrix-qr` →
`lib/eikomatrix/qr/supported.rb`), or any `lib/**/supported.rb` the
repo ships. The module is discovered by its contract methods (the
plan walks the constants the file defines), so a hyphenated gem name or
a nested namespace (`Eikomatrix::Qr::Supported`) both resolve — the
plan never derives a constant name from the gem name.

```ruby
# frozen_string_literal: true

module Leptris
  module Supported
    # The canonical RubyGems platform names this gem publishes.
    def self.platforms
      %w[
        x86_64-linux-gnu x86_64-linux-musl
        aarch64-linux-gnu aarch64-linux-musl
        arm-linux-gnu arm-linux-musl
        powerpc64le-linux-gnu
        s390x-linux-gnu s390x-linux-musl
        riscv64-linux-gnu
        x86_64-darwin arm64-darwin
        x64-mingw32 x64-mingw-ucrt aarch64-mingw-ucrt
      ]
    end

    DEFAULT_MINORS = %w[3.1 3.2 3.3 3.4 4.0 4.1].freeze

    # Platforms whose minor set differs from DEFAULT_MINORS.
    MINORS_BY_PLATFORM = {
      "x64-mingw32" => %w[3.0],
      "x64-mingw-ucrt" => %w[3.1 3.2 3.3 3.4 4.0 4.1],
      "aarch64-mingw-ucrt" => %w[3.4 4.0 4.1],
      "s390x-linux-gnu" => %w[3.3 3.4 4.0 4.1],
      "riscv64-linux-gnu" => %w[3.3]
    }.freeze

    # The max GLIBC_2.X symbol version a gnu platform gem may bind —
    # the value the assemble floor gate asserts (integer X). nil for
    # musl / darwin / mingw (no glibc version strings).
    GLIBC_FLOORS = {
      "x86_64-linux-gnu" => 31,
      "aarch64-linux-gnu" => 31,
      "arm-linux-gnu" => 31,
      "powerpc64le-linux-gnu" => 36,
      "s390x-linux-gnu" => 36,
      "riscv64-linux-gnu" => 41
    }.freeze

    def self.minors_for(platform)
      MINORS_BY_PLATFORM.fetch(platform, DEFAULT_MINORS)
    end

    # Workflow map shape: "plat:min_a_min_b ..." (underscores between
    # the minors). Built from platforms/minors_for — never a copy.
    def self.minors_map
      platforms.map { |p| "#{p}:#{minors_for(p).join("_")}" }.join(" ")
    end

    def self.glibc_floor_for(platform)
      GLIBC_FLOORS[platform]
    end
  end
end
```

Contract methods (all four are required):

| method | returns |
|---|---|
| `platforms` | Array of canonical RubyGems platform names (the gem's published set) |
| `minors_for(platform)` | Array of ruby minor strings (`"3.3"`, `"4.0"`, `"4.1"`, …) the gem ships for the platform — non-empty |
| `minors_map` | String `"plat:min_a_min_b ..."` for every platform in `platforms` (a Hash `{platform => [minors]}` or a one-arg `minors_map(platforms)` is also accepted) |
| `glibc_floor_for(platform)` | Integer `X` (the max `GLIBC_2.X` symbol version a gnu platform gem may bind) or `nil` |

Module home: `<Gem>::Supported` (e.g. `Leptris::Supported`). The gem's
top-level module (`Teptris.minors_for` shape) is accepted while a repo
migrates.

The file must load standalone (`ruby -Ilib -r<gem>/supported`) with no
gem dependencies — the `plan` job requires it directly on a bare ruby.
A repo's CI can run the same assertion on PRs:
`GEM=<gem> ruby .github/scripts/native_plan.rb` (vendored copy) or just
let the `release-dryrun` caller's `plan` job fail on drift.

### Canonical platform list and the shared build topology

RubyGems-canonical names only. **`powerpc64le-linux-gnu`, not
`ppc64le-linux-gnu`** (`Gem::Platform.new("ppc64le-linux-gnu") ===
Gem::Platform.new("powerpc64le-linux-gnu")` is `false`, so a real
powerpc64le host never selects such a gem). The union shipped today:

| canonical platform | cell (job / runner) | docker family preference | qemu platform |
|---|---|---|---|
| `x86_64-linux-gnu` | build-native · `ubuntu-22.04` | `bullseye bookworm` | — |
| `aarch64-linux-gnu` | build-native · `ubuntu-24.04-arm` | `bullseye bookworm` | — |
| `arm-linux-gnu` | build-qemu · `ubuntu-latest` | `bullseye bookworm` | `linux/arm/v7` |
| `powerpc64le-linux-gnu` | build-qemu · `ubuntu-latest` | `bookworm` | `linux/ppc64le` |
| `s390x-linux-gnu` | build-qemu · `ubuntu-latest` | `trixie bookworm` | `linux/s390x` |
| `riscv64-linux-gnu` | build-qemu · `ubuntu-latest` | `debian:trixie` (distro ruby) | `linux/riscv64` |
| `x86_64-linux-musl` | build-musl · `ubuntu-latest` | `alpine` | — |
| `aarch64-linux-musl` | build-musl · `ubuntu-24.04-arm` | `alpine` | — |
| `arm-linux-musl` | build-qemu · `ubuntu-latest` | `alpine` | `linux/arm/v7` |
| `s390x-linux-musl` | build-qemu · `ubuntu-latest` | `alpine` | `linux/s390x` |
| `x86_64-darwin` | build-native · `macos-15-intel` | host | — |
| `arm64-darwin` | build-native · `macos-15` | host | — |
| `x64-mingw32` | build-native · `windows-latest` | host | — |
| `x64-mingw-ucrt` | build-native · `windows-latest` | host | — |
| `aarch64-mingw-ucrt` | build-native · `windows-11-arm` | host | — |
| `x64-mswin64` | build-native · `windows-latest` | host (`mswin-<minor>`, MSVC) | — |

A gem may ship a subset of the list while it migrates; the plan only
builds/verifies the platforms `supported.rb` names, and fails on a
platform name with no cell. Concrete docker image tags are never
hand-written: `resolve-toolchain` queries Docker Hub for the newest
stable `ruby:<minor>-<family>` tag per minor (filtered to the arch the
tag's manifest list carries), falling back to the newest
`<minor>-rc-*` tag **only while no stable tag exists** (the single
`4.1 → 4.1-rc-*` fallback; it stops being used by itself when the
official image publishes a stable tag). The family preference list is
tried in order, so `bullseye bookworm` yields bullseye's glibc 2.31
floor where bullseye still ships the minor and falls through to
bookworm where it stopped (ruby 4.0).

Host cells (darwin/windows) carry a static `ruby/setup-ruby` step pair
per minor (`setup-ruby` is an action and cannot be called from a bash
loop): the catalogue is `3.0 3.1 3.2 3.3 3.4 4.0 4.1` in
`scripts/native_plan.rb` (`HOST_STEP_CATALOGUE`) and the workflow
steps; `plan` FAILS when `supported.rb` gives a host platform a minor
outside it.

`x64-mswin64` is the MSVC build of Ruby, a different ABI from the
RubyInstaller mingw/ucrt gems: no ucrt/mingw platform gem matches it.
The host cell carries `setup_ruby_prefix: "mswin-"` in `TOPOLOGY`, and
every setup-ruby step on a host cell builds its version as
`<setup_ruby_prefix><minor>` — `mswin-4.1` resolves through
`ruby/setup-ruby` to ruby/actions' `ruby-4.1.0-x64-mswin64_140.zip`
from cache.ruby-lang.org plus the vcpkg/vcvars MSVC environment
(`windows-mswin-versions.json` / `windows-mswin-toolchain-versions.json`
in ruby/setup-ruby). `verify_matrix` carries a separate
`windows-mswin-x64` cell (its own setup-ruby, so the `x64-mswin64` gem
is installable on the runner), and `smoke_matrix` rows carry the
resolved `ruby_version` per row. The plan asserts a verify cell's
prefix agrees with `TOPOLOGY`. The mswin cell's build-native step runs
detached (`BUNDLE_GEMFILE=/dev/null rake compile`): the Gemfile's
source-built runtime dependencies (ffi, yeptris) are not needed to
compile the engine + extension.

---

## 2. Build and packaging contract (Rakefile + scripts)

The workflow jobs run these repo commands (the workflow never knows the
gem's internals beyond this surface):

| command | contract |
|---|---|
| `rake compile` | build the engine (pinned by `ENGINE_VERSION` env when set, else the repo's own pin) **and** the native extension for the Ruby on PATH into the native layout. Run as `bundle exec rake compile` after `bundle install`. |
| `rake native:ext` | build **only** the native extension for the Ruby on PATH, against the engine `rake compile` already built in the workspace. Must run without Bundler (`rake native:ext`, default gems only). Must verify the produced artifact loads/exports its minor symbol (the Windows DLL export-symbol gate / dlopen check) and fail loudly otherwise. |
| `rake gem:pack:<platform>` | pack the `<platform>` gem (canonical name argument, e.g. `gem:pack:powerpc64le-linux-gnu`) from the native files staged in `lib/` — **no compile**, and no cross-platform cleanup needed (the workflow restores a pristine `lib/` per platform). Run as `bundle exec rake gem:pack:<platform>`. It may fetch/stage engine sources itself. |
| `rake gem:source` | pack the ruby-platform source gem (the sdist: engine + extension compile at install). Run as `bundle exec rake gem:source`. Must be self-contained (stage whatever it carries). |
| `Gemfile` | the build-container entry point. It is evaluated through a per-container scratch wrapper (`eval_gemfile`), so it must not rely on `path:` entries relative to the Gemfile's own directory — `gemspec` and ordinary gem entries are fine. |
| `scripts/gem_smoke.rb` | require the **installed** gem and round-trip the public surface; exit non-zero on any failure. Used by `verify-gems` (local .gem) and by the smoke workflow (published gem). |
| `scripts/gem_verify.rb` | optional: pre-publish packaging-doctrine assertions on the installed gem. Run when present. |
| `lib/<gem>/version.rb` | defines `<Module>::VERSION = "x.y.z[.w]"` (the bump job edits this file; a repo still carrying VERSION in `lib/<gem>.rb` is accepted, but the canonical home is `lib/<gem>/version.rb`). |

Native artifact layout (the shared scripts rely on this): every
per-minor native extension is named `<gem>_native_<maj>_<min>.<ext>`
(`teptris_native_3_3.so`, `yeptris_native_4_0.bundle`, …) somewhere
under `lib/` and produced into `lib/` so the `ext-<platform>` artifact
(uploaded as the whole `lib/` tree) carries it. The gem prefix is part
of the contract, not decoration: MRI derives the extension's `Init_`
symbol from the file basename and opens every extension `RTLD_GLOBAL`,
so the family's gems all shipping a bare `native_<maj>_<min>` exported
ONE symbol name between them — on glibc the first-loaded gem's init
answers for every later gem's `require`, which returns true while
defining nothing (teptris-ruby#233). The per-minor completeness gates
look for `<gem>_native_<maj>_<min>.*` **or** the legacy
`native_<maj>_<min>.*` under `lib/` (a gem that has not renamed yet);
the gem's own loader and `gem_verify.rb`/`gem_smoke.rb` gate the exact
name that gem expects. The `gem:pack` task must package it.

Environment the build jobs provide:

- `ENGINE_REPO` — the `engine_repo` input (`owner/name`)
- `ENGINE_VERSION` — the `engine_version` input
- `BUNDLE_WITHOUT=benchmark`
- docker cells: the workspace is mounted at `/work`; the container runs
  `scripts/native_container.sh` (distro toolchain, `bundle install`,
  then `rake compile` on the cell's **first** minor and `rake
  native:ext` on every further minor). `QEMU` is set inside an emulated
  (qemu) cell — a repo that trains PGO should skip training when it is
  set.
- `bundle install` in a container NEVER touches `/work/Gemfile.lock`: it
  runs against a per-container `BUNDLE_GEMFILE` in a scratch dir (an
  `eval_gemfile` wrapper around the repo Gemfile, so the Gemfile and its
  `gemspec` stay where they are), so the lockfile one minor's Bundler
  writes is never read back by the next minor's differently-versioned
  Bundler. The committed lock is reused only when its `BUNDLED WITH`
  matches the image's Bundler exactly — otherwise the cell resolves from
  the Gemfile, because Bundler self-switches to a differing locked
  version and Bundler 2.5.x dies on `Pathname::SEPARATOR_PAT` under
  Ruby >= 3.4 (the yeptris-ruby#516 crash). No Bundler version is ever
  installed by hand. A repo without a Gemfile builds with default gems
  (`rake`, no `bundle exec`).
- containers are entered with `/bin/sh` through
  `scripts/native_sh_bootstrap.sh`, which installs bash where the image
  has none (alpine) and re-execs the target script.

---

## 3. Caller templates

### 3.1 `release.yml` (the real train)

```yaml
name: release

on:
  workflow_dispatch:
    inputs:
      next_version:
        description: 'Version to release (x.y.z[.w], or major/minor/patch). Empty = current VERSION.'
        type: string
        required: false
  # optional: auto-release when a version bump lands on main
  push:
    branches: [main]
    paths: ['lib/<gem>/version.rb']

# ONE global release group per repo, cancel-in-progress: false — a
# reusable workflow cannot declare workflow-level concurrency, so the
# caller owns it. A duplicate QUEUES behind an in-flight publish
# instead of cancelling it; never a version-interpolated group.
concurrency:
  group: release
  cancel-in-progress: false

# The caller owns the token permissions: the reusable workflow declares
# none for its write jobs (a called workflow's job permissions are
# validated statically against the caller's grant at startup), so a
# publish caller must grant the union its write jobs need:
#   contents: write      the bump commit + tag + the GitHub release
#   id-token: write      RubyGems Trusted Publishing (OIDC)
#   pull-requests: write the release-branch bump PR (protected default branch)
#   actions: read        artifact access
permissions:
  contents: write
  id-token: write
  pull-requests: write
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/native-gem-release.yml@main
    with:
      gem: <gem>
      engine_repo: leptris/<engine>
      engine_version: <engine version>
      next_version: ${{ inputs.next_version || '' }}
      ref: ''
      publish: true
    secrets: inherit
```

`secrets: inherit` passes the repo's `RELEASE_TOKEN` (optional PAT with
`contents: write`) through — set it so the bump PR's required checks
actually run (a `GITHUB_TOKEN` push never fires `pull_request`
workflows) and the bump can land on a protected default branch.

### 3.2 `release-dryrun.yml` (the rehearsal lane)

`publish: false` runs the whole matrix — plan, toolchain, build, assemble,
verify — with no bump, no tag, no push, no release. Fire it on every PR
that touches the release machinery:

```yaml
name: release-dryrun

on:
  pull_request:
    paths:
      - '.github/workflows/release*.yml'
      - '.github/workflows/gem-smoke.yml'
      - 'lib/<gem>/supported.rb'
      - 'Rakefile'
      - 'ext/**'
      - 'scripts/gem_smoke.rb'
      - 'scripts/gem_verify.rb'
  workflow_dispatch:

concurrency:
  group: release-dryrun-${{ github.ref }}
  cancel-in-progress: true

# read-only is enough: `publish: false` skips every write step (no bump
# commit, no tag, no push, no release) and the reusable workflow inherits
# the caller's grant instead of requesting write for them — requesting
# write in a called workflow fails the whole run at startup when the
# caller grants read-only.
permissions:
  contents: read
  actions: read

jobs:
  release:
    uses: leptris/.github/.github/workflows/native-gem-release.yml@main
    with:
      gem: <gem>
      engine_repo: leptris/<engine>
      engine_version: <engine version>
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
      publish: false
    secrets: inherit
```

### 3.3 `gem-smoke.yml` (published-gem smoke on `workflow_run`)

A reusable workflow cannot itself be triggered by `workflow_run` — the
caller owns the trigger. `workflows: [release]` must match the release
caller's `name:` (`release`).

```yaml
name: gem-smoke

on:
  workflow_run:
    workflows: [release]
    types: [completed]
  workflow_dispatch:
    inputs:
      version:
        description: 'Published version to smoke (default: latest)'
        type: string
        required: false
        default: ''

permissions:
  contents: read

jobs:
  smoke:
    if: github.event_name == 'workflow_dispatch' || github.event.workflow_run.conclusion == 'success'
    uses: leptris/.github/.github/workflows/native-gem-smoke.yml@main
    with:
      gem: <gem>
      version: ${{ inputs.version || '' }}
      ref: ${{ github.event.workflow_run.head_sha || github.sha }}
    secrets: inherit
```

---

## 4. Workflow interface reference

### `native-gem-release.yml` inputs

| input | type | required | meaning |
|---|---|---|---|
| `gem` | string | yes | `leptris` \| `yeptris` \| `teptris` — or any gem honoring the contract |
| `engine_repo` | string | no | the C engine repo the binding vendors, `owner/name`; empty = none (a crates.io engine) |
| `engine_version` | string | no | the engine version the build pins (exported as `ENGINE_VERSION`); empty = none |
| `next_version` | string | no | `x.y.z[.w]` or `major/minor/patch`; empty = current `VERSION` (tag + build only). A relative bump requires the 4-segment lockstep scheme; a 3-segment gem passes an explicit version |
| `ref` | string | no | commit to build; empty = the calling ref (publish runs build the default-branch bump) |
| `publish` | boolean | no (false) | `false` = dry run |
| `build_action` | string | no (`''`) | composite-action ref (`owner/repo/path@ref` or `./local/path`): the generic cross-build lane — one cell per plan platform calls it with `platform` + `ruby-versions` (the platform's comma-separated minors), expects `pkg/<gem>-*-<platform>.gem`, uploads `pkg-<platform>`; the C-engine build cells and `assemble` skip |
| `build_action_inputs` | string | no (`''`) | JSON object of extra inputs forwarded to `build_action` |
| `source_command` | string | no (`bundle exec rake gem:source`) | the command that packs the ruby-platform source gem |
| `version_file` | string | no (`''`) | VERSION file path; empty = `lib/<gem>/version.rb`, the nested hyphenated path, `lib/<gem>.rb`, or `lib/**/version.rb` |
| `bundle_glob` | string | no (`''`) | the platform gem's native bundle glob for the completeness gates, with `{minor}`/`{flat}` placeholders (`lib/eikomatrix/qr/{minor}/qr_ruby.so`); no placeholder = one Ruby-independent bundle per platform; empty = the `<gem>_native_<flat>.*` / `native_<flat>.*` naming |
| `smoke_script` | string | no (`scripts/gem_smoke.rb`) | the gem repo smoke script (run by verify-gems and the smoke workflow) |
| `source_verify` | boolean | no (true) | `false` = skip the ruby-platform source gem install in verify-gems (a compile-on-install source gem needing a toolchain the verify container lacks, e.g. Rust) |

Secrets: `RELEASE_TOKEN` (optional). Workflow outputs: `version`, `tag`,
`sha`, `published`.

### `native-gem-release.yml` jobs

`bump` · `plan` · `resolve-toolchain` · `build-action` ·
`build-native` · `build-musl` · `build-qemu` · `build-source` ·
`assemble` · `verify-gems` · `gate` · `publish`

`build-action` runs only when `build_action` is set (the C-engine
cells and `assemble` skip). `gate` runs `native_parity.sh` +
`native_publish_gate.sh` on EVERY successful build — `publish: false`
included — so a caller that keeps its own publish job (section 6) still
gets the plan-derived completeness gate before publishing.

### `plan` job outputs (the names)

| output | shape |
|---|---|
| `version` | the checkout's `VERSION` |
| `minors_by_platform` | `"plat:min_a_min_b ..."` (underscores between minors) |
| `platform_list` | `"plat plat ..."` canonical names |
| `floors` | `"plat:NN ..."` (only gnu platforms with a floor) |
| `minors_default` | the modal minor set `"3.3 3.4 4.0"` |
| `toolchain_matrix` | JSON spec for `native-toolchain` |
| `toolchain_keys` | JSON `{platform: toolchain key}` |
| `native_matrix` / `musl_matrix` / `qemu_matrix` | JSON matrix includes (`os`, `kind`, `platform`, `minors`, `first_minor`, `qemu`, `setup_ruby_prefix`, `toolchain_key` for docker cells) |
| `assemble_matrix` | JSON `[{platform}]` |
| `build_action_matrix` | JSON `[{platform, ruby_versions, os}]` (the build_action lane) |
| `verify_matrix` | JSON `[{kind, os, platforms, minors, setup_ruby_prefix}]` |
| `smoke_matrix` | JSON `[{kind, os, platform, minor, ruby_version, toolchain_key, qemu}]` (`ruby_version` = the row's setup-ruby value: `<minor>` or `mswin-<minor>`) |
| `has_native` / `has_musl` / `has_qemu` | `"true"` / `"false"` |

### `resolve-toolchain` job outputs

| output | shape |
|---|---|
| `images` | JSON `{toolchain key: {minor: image}}` |
| `details` | JSON `{key: {minor: {source, tag, family}}}` |

### `native-toolchain` action

Inputs `spec` (JSON `[{key, minors, family, arch, image}]`) or the
simple `minors` / `family` / `arch` / `image`; outputs `images`,
`details`. Standalone use:

```yaml
- id: toolchain
  uses: ./.org-shared/.github/actions/native-toolchain
  with:
    minors: "3.3 3.4 4.0 4.1"
    family: "bullseye bookworm"
    arch: "amd64"
```

### Artifacts

`ext-<platform>` (the build cell's `lib/`), `pkg-<platform>` (the
assembled platform gem), `pkg-ruby-platform` (the source gem). In the
`build_action` lane the `build-action` cell uploads `pkg-<platform>`
directly (the action produced the finished platform gem).

### Gates (all in one place, shared by the three repos)

- **per-minor completeness** — `assemble` (before packing), the `gate`
  job and `publish` (`native_publish_gate.sh`), from
  `minors_by_platform` (or `bundle_glob`)
- **platform completeness** — the `gate` job and `publish`, from
  `platform_list`
- **glibc floor** — `assemble`, from `floors` (max `GLIBC_2.X` symbol
  version of the packed gem's `.so` files ≤ `glibc_floor_for`)
- **Ruby-source parity** — `verify-gems` (linux-all), the `gate` job and
  `publish`, EOL-normalized md5 across every platform variant
- **pre-publish install + round-trip** — `verify-gems` (host cells,
  linux containers, the source gem)
- **idempotent publish** — `publish` (already-pushed gems are skipped;
  a half-failed run can be re-dispatched) + GitHub release with the
  gem assets (`gh release create --generate-notes`)

### `native-gem-smoke.yml` inputs

| input | type | required | meaning |
|---|---|---|---|
| `gem` | string | yes | gem to smoke |
| `version` | string | no | published version (empty = latest on rubygems.org) |
| `ref` | string | no | caller repo commit (for the smoke script) |
| `version_file` | string | no | VERSION file path (see `native-gem-release.yml`) |
| `smoke_script` | string | no (`scripts/gem_smoke.rb`) | the gem repo smoke script |

---

## 5. What each repo changes when it migrates

Common to all three:

1. Add `lib/<gem>/supported.rb` (canonical platform names; the union
   list above — including `powerpc64le-linux-gnu`, `riscv64-linux-gnu`,
   `s390x-linux-gnu` and `s390x-linux-musl`).
2. Add the `rake native:ext` task and make sure `rake compile`,
   `rake gem:pack:<platform>` (canonical name argument) and
   `rake gem:source` satisfy the contract.
3. Keep `scripts/gem_smoke.rb`; add `scripts/gem_verify.rb` if the repo
   has pre-publish doctrine assertions.
4. Replace the hand-written `release.yml` with the 3.1 caller; add the
   dry-run and smoke callers.
5. Pin actions to a released tag: `actions/checkout@v7`,
   `actions/upload-artifact@v7`, `actions/download-artifact@v8`,
   `ruby/setup-ruby@v1`, `rubygems/configure-rubygems-credentials@v2.1.0`
   (the shared workflow does this — no `@master`/`@main` action refs).

Repo-specific notes:

- **leptris-ruby**: `SUPPORTED_MINORS` → `Supported`; fix
  `ppc64le-linux-gnu` → `powerpc64le-linux-gnu`; add `riscv64-linux-gnu`
  and `s390x-linux-gnu`; the Windows DLL `Init_native_<minor>` export
  check moves into `rake native:ext`.
- **yeptris-ruby**: move `VERSION` to `lib/yeptris/version.rb`; replace
  `scripts/build-platform-gem.sh` with `rake gem:pack:<platform>` /
  `rake gem:source`; declare `glibc_floor_for` per arch (its 2.14 /
  2.17 history).
- **teptris-ruby**: move `Teptris.minors_*` into `Teptris::Supported`
  and add `platforms` / `glibc_floor_for`; add `riscv64-linux-gnu`;
  its `release-matrix.yml` and `release-dryrun.yml` reduce to the
  callers above.

---

## 6. The `build_action` lane — other gem families (eiko* Rust/magnus gems)

A gem whose native build is a cross-toolchain composite action instead
of the C-engine rake-compiler cells uses the same train in **build-only**
mode: the caller calls the train with `publish: false` and keeps its own
publish job. RubyGems Trusted Publishing matches the OIDC
`job_workflow_ref` claim, which for a job defined in a called workflow
names the CALLED workflow file — so the publish job must stay in the
caller's own `release.yml` (the same reason the eiko* gems' TP entries
name their own `release.yml`; eikogram-svg-ruby#212).

### 6.1 The shared eiko* cross-build action

`claricle/.github/.github/actions/rb-sys-cross-gem` is the ONE shared
copy of the rb-sys-dock cross-build composite action (promoted from
eikogram-svg-ruby's `cross-gem-1.13`, the copy that carried the
x64-mingw-ucrt binutils 2.45 toolchain pin; it resolves the
rake-compiler-dock 1.13-line version at run time from the rubygems.org
versions API). The train's `build_action` input calls it:

```
build_action: claricle/.github/.github/actions/rb-sys-cross-gem@<sha>
```

(`.github/workflows/native-gem-release.yml` cannot put an expression in
`uses:`, so the `build-action` job generates a tiny composite shim that
forwards `platform` + `ruby-versions` to the configured ref.)

Inputs the train passes: `platform`, `ruby-versions` (the platform's
comma-separated minors from `supported.rb`). Extra inputs (e.g.
`build-command`) go through `build_action_inputs` as a JSON object.

### 6.2 Caller template: build-only + local publish

```yaml
name: release

on:
  workflow_dispatch:

# ONE release at a time — duplicate dispatches queue behind an in-flight
# publish instead of racing it into a half-published gem.
concurrency:
  group: release
  cancel-in-progress: false

permissions:
  contents: read

jobs:
  build:
    name: Build (shared train, publish: false)
    uses: leptris/.github/.github/workflows/native-gem-release.yml@main
    with:
      gem: eikomatrix-qr
      version_file: lib/eikomatrix/qr/version.rb
      source_command: bundle exec rake gem:native:any
      smoke_script: scripts/gem_smoke.rb
      bundle_glob: 'lib/eikomatrix/qr/{minor}/qr_ruby.so'
      build_action: claricle/.github/.github/actions/rb-sys-cross-gem@<sha>
      publish: false
    secrets: inherit
    permissions:
      contents: read

  publish:
    name: Publish
    needs: build
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write     # RubyGems Trusted Publishing (OIDC)
    steps:
      - uses: ruby/setup-ruby@v1
        with:
          ruby-version: '3.4'
      - uses: actions/download-artifact@v8
        with:
          pattern: pkg-*
          merge-multiple: true
          path: pkg/
      - name: Configure RubyGems credentials (Trusted Publishing / OIDC)
        uses: rubygems/configure-rubygems-credentials@v2.1.0
      - name: Push the gems to rubygems.org (idempotent)
        working-directory: pkg/
        run: |
          set -euo pipefail
          final_rc=0
          for f in *.gem; do
            if push_out=$(gem push "$f" 2>&1); then echo "$push_out"; continue; fi
            echo "$push_out"
            if printf '%s' "$push_out" | grep -qiE 'already been pushed|Repushing of gem versions is not allowed'; then
              echo "::notice title=Idempotent publish::$f already on rubygems.org; treating as success."
              continue
            fi
            final_rc=1
          done
          exit "$final_rc"
```

What the train runs for that call:

- `plan` — reads `lib/<gem>/supported.rb` (or the nested hyphenated
  path), emits `platform_list`, `minors_by_platform`,
  `build_action_matrix`, `verify_matrix`, ...
- `build-action` — one cell per platform; the shared action builds
  `pkg/<gem>-*-<platform>.gem`; uploaded as `pkg-<platform>`.
- `build-source` — `source_command` packs the ruby-platform source gem
  (`pkg-ruby-platform`).
- `verify-gems` — installs + round-trips each platform gem on host
  runners (darwin/mingw/mswin) and in linux containers per minor; runs the
  Ruby-source parity gate. Set `source_verify: false` when the source gem
  compiles a toolchain the verify container lacks (e.g. Rust).
- `gate` — `native_publish_gate.sh` (every platform + its declared
  minors from `supported.rb`, or the `bundle_glob`) + parity. Runs on
  `publish: false` too.

`bundle_glob` names the native bundle the completeness gates look for in
each platform gem:

| layout | `bundle_glob` |
|---|---|
| per-minor directory (`lib/eikomatrix/qr/3.2/qr_ruby.so`) | `lib/eikomatrix/qr/{minor}/qr_ruby.so` |
| one Ruby-independent cdylib (`lib/eikogram/svg/native/libclaricle_ffi.so`) | `lib/eikogram/svg/native/libclaricle_ffi.*` (no placeholder → checked once per platform) |

### 6.3 Per-repo prep (eiko* gems)

1. Add `lib/<gem>/supported.rb` (or the nested path for a hyphenated
   gem) with `platforms`, `minors_for(platform)`, `minors_map`,
   `glibc_floor_for(platform)`. The platform set and per-platform minors
   are the SHIPPED policy (e.g. the mingw ucrt minors; `aarch64-mingw-ucrt`
   carries only the minors the windows-11-arm runner can verify).
2. Add `scripts/gem_smoke.rb` (wrap the existing
   `.github/scripts/test_installed_gem.rb`) and pass `smoke_script`.
3. Replace the hand-written cross-build matrix in `release.yml` with the
   6.2 caller (local publish job stays); make the dry-run lane a
   `publish: false` caller on PRs touching native paths.
4. Delete the repo's private `.github/actions/cross-gem-*` copy once
   nothing references it — the shared action is the only copy.

