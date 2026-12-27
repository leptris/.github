# .github

Organization-level community health files and shared workflows.

## Shared workflows

- [native-gem-release.yml](.github/workflows/native-gem-release.yml) — the
  org-owned release train for the Leptris Ruby bindings (`leptris-ruby`,
  `yeptris-ruby`, `teptris-ruby`): bump, build every platform cell,
  assemble + gate the platform gems, verify, publish.
- [native-gem-smoke.yml](.github/workflows/native-gem-smoke.yml) — the
  post-publish published-gem smoke.
- [.github/actions/native-toolchain](.github/actions/native-toolchain/action.yml) —
  the composite action that resolves every build cell's docker image.

The contract a gem repo must implement (`lib/<gem>/supported.rb`, the
rake tasks, the thin caller templates) is in
[docs/ruby-native-release.md](docs/ruby-native-release.md).

### Python, Rust and TypeScript/WASM runtimes

One reusable workflow pair per runtime kind, each called from the
binding repo (`leptris-py`, `yeptris-py`, `teptris-py`; `leptris-rs`,
`yeptris-rs`, `teptris-rs`; `leptris-ts`, `yeptris-ts`, `teptris-ts`)
and driven by the repo's `leptris-runtime.toml` SSOT:

- [python-wheel-release.yml](.github/workflows/python-wheel-release.yml) —
  plan, sdist (+ install self-test), cibuildwheel wheels, the doctrine +
  platform-completeness gate, PyPI Trusted Publishing.
- [python-wheel-smoke.yml](.github/workflows/python-wheel-smoke.yml) —
  the published-wheel smoke (install + behavior, per platform family).
- [rust-crate-release.yml](.github/workflows/rust-crate-release.yml) —
  one release-plz flow shape with the shared patch-only guard and the
  sparse-index idempotent crates.io publish.
- [rust-crate-ci.yml](.github/workflows/rust-crate-ci.yml) — test
  against the SSOT engine tag, vendored lane, MSRV lane, fmt + clippy.
- [npm-wasm-release.yml](.github/workflows/npm-wasm-release.yml) —
  plan, the node x os build/test matrix, npm Trusted Publishing with
  provenance, tag + GitHub release with the wasm assets.
- [npm-wasm-smoke.yml](.github/workflows/npm-wasm-smoke.yml) — the
  published-package smoke (engine version + wasm round-trip).
- [runtime_plan.py](.github/scripts/runtime_plan.py) — the plan reader
  every runtime workflow shares.

The SSOT schema, the plan contract and the caller templates are in
[docs/runtime-native-release.md](docs/runtime-native-release.md).
