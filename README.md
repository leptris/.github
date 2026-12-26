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
