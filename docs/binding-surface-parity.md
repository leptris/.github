# Binding surface parity — the engine-header contract

The engine's public headers are the ONE contract. Every function the
headers mark with the family export macro (`LEPTRIS_API` in
`leptris/leptris`, `YEPTRIS_API` in `leptris/yeptris`, `TEPTRIS_API`
in `leptris/teptris`) is a symbol every binding has to be able to
reach. Each binding hand-maintains its own low-level declaration of
that surface, so nothing has ever stopped a new engine function from
landing with a binding silently missing it (leptris/.github#10).

This document is the contract and the caller template for the shared
gate:

| File | Role |
|---|---|
| `.github/scripts/binding_surface_parity.py` | reads the engine headers' export macro declarations and each binding's low-level declaration source; reports exported / declared / missing / stale / arity + the fast-path coverage table |
| `.github/workflows/binding-surface-parity.yml` | the reusable workflow (`on: workflow_call` + `workflow_dispatch`) — checks out the binding repo and the engine at a pin, runs the script, writes the job summary and uploads the report artifact |

One script holds the whole topology (`FAMILIES` + `BINDINGS`): the
engine repo, the header globs, the export macro, the symbol prefix and
which files in a binding are its declaration source. Nothing about a
family is inlined in a workflow.

---

## 1. What "declared" means per binding

A binding's low-level declaration source is the file(s) that state the
engine surface it can reach. The four shapes the script understands:

| kind | binding | declaration source | arity from |
|---|---|---|---|
| `ruby_ffi` | `leptris-ruby` `lib/leptris/xml/ffi.rb`, `yeptris-ruby` `lib/yeptris/ffi.rb` | `attach_function :name, [:arg, ...], :ret` | the arg list |
| `cffi_cdef` | `leptris-py` `leptris/_ffi.py` | the C declarations inside `ffi.cdef("""...""")` | the parameter list |
| `ctypes_decl` | `yeptris-py` `yeptris/_ffi.py` | `_lib.name.argtypes = [...]` / `.restype = T` | `argtypes` |
| `rust_extern` | `*-rs` `src/ffi.rs` | `pub fn name(...)` inside `extern "C" { ... }` | the parameter list |
| `c_calls` | `*-ts` `src/<engine>_wasm.c`, `teptris-ruby` `ext/teptris_ext/materialize.c`, `teptris-py` `src/teptris/_native.c` | the engine calls a C shim / extension makes (there is no FFI layer) | call sites — **report-only**, never gated |

`c_calls` bindings have no separate declaration: their C source links
the engine directly, so the calls it makes ARE the surface it reaches.
Arity is gated only for the four declaration kinds — a call site is
evidence of reachability, not of the declared signature.

A declared name outside the family prefix (`leptris_` / `yeptris_` /
`teptris_`) is not a surface claim (a libc attach, a helper) and is
ignored. A declared name the headers do not export under that prefix
is **stale** — a link error waiting for the next engine bump.

## 2. The verdict

| field | meaning | gate |
|---|---|---|
| `exported` | unique functions the engine headers mark with the export macro (declarations repeated across the umbrella header and the per-topic header are deduped) | — |
| `declared` | the binding's declarations (union over its declaration sources) | — |
| `missing` | exported, not declared | **fail** |
| `stale` | declared (prefixed), not exported | **fail** |
| `arity` | both declare it, and the parameter counts differ (declaration kinds only) | **fail** |
| `fast-path` | symbols a direct-ABI face reaches — ruby `native.c` dlsym table, py accel bind list, ts wasm shim, rs safe wrappers | report-only |
| `portable-fallback only` | declared symbols no direct face reaches | report-only |

Exit status: `0` parity holds, `1` drift (or a baseline entry that no
longer applies), `2` usage / parse error. `--report-only` never fails.

### The baseline ratchet

The first landing is the coverage report (`report_only: true`): every
binding has known gaps today, and a permanent red gate is a gate nobody
reads. Once a binding records its gap set in a baseline, the caller
flips to `report_only: false`:

```json
{
  "bindings": {
    "leptris-py": {
      "missing": ["leptris_capabilities", "..."],
      "stale": [],
      "arity": {}
    }
  }
}
```

Under `--baseline FILE` the gate fails only on drift **beyond** the
file: a new missing symbol, a renamed one, an arity move. A baseline
entry whose gap has closed **also fails** — re-record the file — so the
ratchet only ever tightens. `--report` prints the current gap set in
the baseline's shape.

## 3. Running it

Locally (the checkouts may sit on feature branches — `--ref` reads the
committed tree through `git show <ref>:<path>`):

```bash
# every binding, both sides at origin/main
python3 .github/scripts/binding_surface_parity.py --all --ref origin/main --report

# one binding against explicit checkouts (the CI shape)
python3 .github/scripts/binding_surface_parity.py \
  --binding leptris-ruby --binding-root . --engine-root ../leptris --report

# the gate with a recorded baseline
python3 .github/scripts/binding_surface_parity.py --binding leptris-py \
  --binding-root . --engine-root ../leptris \
  --baseline .github/binding-surface-baseline.json

# the synthetic fixtures (clean green, dropped symbol red, arity red, stale red)
python3 .github/scripts/binding_surface_parity.py --self-test
```

Flags: `--binding NAME` (repeatable) or `--all`; `--root-prefix`
(default `~/src/leptris`, repos resolved as `<prefix>/<name>`);
`--binding-root` / `--engine-root` (explicit checkouts); `--ref` /
`--engine-ref`; `--report` (table + detail); `--report-only`;
`--baseline FILE`; `--json FILE`; `--summary-file FILE` (appends the
markdown table, for `GITHUB_STEP_SUMMARY`); `--print-engine BINDING`
(the engine `owner/name` for the workflow checkout); `--self-test`.

## 4. The reusable workflow

```yaml
# binding repo caller — .github/workflows/parity.yml
name: binding-surface-parity

on:
  pull_request:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  parity:
    permissions:
      contents: read
    uses: leptris/.github/.github/workflows/binding-surface-parity.yml@main
    with:
      binding: leptris-py           # this repo's row in binding_surface_parity.py
      engine_ref: v1.10.18          # the engine pin (leptris-runtime.toml engine_version)
      report_only: true             # false once a baseline is recorded
      baseline: .github/binding-surface-baseline.json
```

Inputs:

| input | type | default | meaning |
|---|---|---|---|
| `binding` | string | — (required) | the `BINDINGS` row: `leptris-ruby`, `leptris-py`, `leptris-ts`, `leptris-rs`, `yeptris-*`, `teptris-*` |
| `engine_ref` | string | '' | engine tag / branch / SHA; empty = the engine default branch |
| `binding_ref` | string | '' | binding commit; empty = the calling sha (`workflow_call`) or the default branch (`workflow_dispatch`) |
| `binding_repo` | string | '' | binding `owner/name`; empty = the calling repository |
| `report_only` | boolean | true | `true` = coverage report; `false` = the gate |
| `baseline` | string | '' | path in the binding repo to the recorded-gap JSON |

The engine repository is not an input: the workflow asks the script
(`--print-engine`) and checks it out. The job writes the table and
per-binding detail to the step summary and uploads `parity-report.txt`
/ `parity-report.json` (kept on failure, 14 days). Permissions are
read-only throughout.

Pin the engine the way the repo already pins it: `leptris-runtime.toml`
`engine_version` → `vX.Y.Z` (the nine non-ruby bindings; the plan job's
`engine_tag` output), the Rakefile engine pin for the ruby bindings.
`engine_ref` empty is the "a new engine symbol landed — is the binding
ready?" comparison against the engine's default branch.

### 4.1 A manual run from leptris/.github

`workflow_dispatch` (Actions → binding-surface-parity → Run workflow)
takes the same inputs; `binding_repo` names the repository to check
(e.g. `leptris/leptris-ruby`), and an empty `binding_ref` checks the
binding repository's default branch.

## 5. What each repo changes

1. Add the caller workflow above (one job, `permissions: contents:
   read`), pinned to `leptris/.github` at the shared workflow's ref.
2. Pass its own engine pin as `engine_ref`, its row name as `binding`.
3. Start `report_only: true`. When convenient, record the gap set into
   `.github/binding-surface-baseline.json` and flip to `false`.
4. Keep the declaration source in the file the `BINDINGS` table names
   (a new FFI module or a renamed path is a one-line row edit in
   `binding_surface_parity.py`).

## 6. Why these paths (the module decisions)

- **The headers, not a symbol dump.** The export macro in the headers
  is the ABI contract (the visibility attributes live on those
  declarations); `LEPTRIS_API` omitted is not exported. Parsing the
  headers catches a new function before it is ever built.
- **Comments and `#define` lines are stripped first** — the macro's
  own definition, and a commented-out declaration, are not declarations.
- **A declaration that cannot be parsed fails loudly** (exit 2) rather
  than being skipped: a function-pointer declaration or a new
  declaration shape needs the parser taught, not a quietly narrower
  surface.
- **Umbrella repeats are deduped** — 61 leptris and 42 teptris symbols
  are declared in both the umbrella header and their topic header.
- **`version.h.in` counts** for yeptris: `yeptris_version` lives in the
  generated header template and would otherwise read as stale in every
  yeptris binding.
- **Same-file definitions and the binding's own shim prefix** are
  excluded from `c_calls` (`leptris_wasm_*` is the ts binding's own
  export, not an engine symbol).
