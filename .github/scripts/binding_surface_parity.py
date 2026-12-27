#!/usr/bin/env python3
"""binding_surface_parity.py — the cross-binding engine-surface gate.

The engine's public headers are the ONE contract: every function they
mark with the family export macro (LEPTRIS_API / YEPTRIS_API /
TEPTRIS_API) is a symbol every binding has to be able to reach. Each
binding hand-maintains its own low-level declaration of that surface
—an FFI attach list, a cffi cdef or ctypes argtypes, a set of
`extern "C"` blocks, or the engine calls a C shim makes— so an engine
function can land with a binding silently missing it. This script is
that gap's detector (leptris/.github#10).

Per binding it reports:

  exported   functions the engine headers mark with the export macro
  declared   the binding's own low-level declarations
  missing    exported but not declared                  -> gate failure
  stale      declared but not exported                  -> gate failure
  arity      both sides declare it, with different parameter counts
                                                       -> gate failure
  fast-path  the symbols the binding's direct-ABI face reaches (the
             ruby native extension's dlsym table, the python accel's
             bind list, the wasm shim's engine calls, the rust safe
             wrappers) — report-only, never a gate

    python3 binding_surface_parity.py --all --ref origin/main --report
    python3 binding_surface_parity.py --binding leptris-ruby \\
        --binding-root . --engine-root ../engine --report-only
    python3 binding_surface_parity.py --self-test

Exit status: 0 = parity holds, 1 = drift (or a baseline entry that no
longer applies), 2 = usage or parse error. ``--report-only`` never
fails — it is the coverage-report landing, before a gate is switched
on. ``--baseline FILE`` allows a recorded gap set and fails only on
drift beyond it; a baseline entry that no longer applies fails too, so
the file only ever tightens (re-record it when a gap closes).

``--ref`` reads every file through ``git show <ref>:<path>`` instead of
the working tree — the local checkouts sit on feature branches, and the
surface that matters is the committed one.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------
# The topology: one engine family per prefix, one row per binding repo.
# A binding repo that adds a new declaration source edits its row here;
# a new binding family adds a family plus four rows. Nothing else in
# this file knows a repo name (open/closed: the analysis is generic).
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Family:
    """One engine and the vocabulary its bindings speak."""

    repo: str            # the engine repo, owner/name
    export_macro: str    # the header export macro
    prefix: str          # every engine symbol starts with this
    header_globs: tuple[str, ...]   # the public headers, repo-relative
    own_prefix: str      # the bindings' own shim/extension prefix


@dataclass(frozen=True)
class Source:
    """One low-level declaration source inside a binding repo."""

    kind: str            # ruby_ffi | cffi_cdef | rust_extern | c_calls
    path: str            # repo-relative file


@dataclass(frozen=True)
class FastPath:
    """One direct-ABI face inside a binding repo (report-only)."""

    kind: str            # string_literals | c_calls | rust_ffi_refs
    path: str            # a repo-relative file or a glob
    label: str
    exclude: tuple[str, ...] = ()   # globs to leave out (e.g. the FFI layer)


@dataclass(frozen=True)
class Binding:
    """One binding repo: its family, its declaration and fast faces."""

    family: str
    runtime: str         # ruby | python | ts | rust
    declarations: tuple[Source, ...]
    fast_path: tuple[FastPath, ...] = ()


FAMILIES: dict[str, Family] = {
    "leptris": Family(
        repo="leptris/leptris",
        export_macro="LEPTRIS_API",
        prefix="leptris_",
        header_globs=("src/include/leptris.h", "src/include/leptris/**/*.h"),
        own_prefix="leptris_wasm_",
    ),
    "yeptris": Family(
        repo="yeptris/yeptris",
        export_macro="YEPTRIS_API",
        prefix="yeptris_",
        header_globs=("src/include/yeptris.h", "src/include/yeptris/**/*.h",
                      "src/include/yeptris/**/*.h.in"),
        own_prefix="yeptris_wasm_",
    ),
    "teptris": Family(
        repo="teptris/teptris",
        export_macro="TEPTRIS_API",
        prefix="teptris_",
        header_globs=("src/include/teptris/teptris.h", "src/include/teptris/**/*.h"),
        own_prefix="teptris_wasm_",
    ),
}

# The twelve binding repos. `c_calls` is the declaration source for the
# bindings with no FFI layer at all: their C extension / wasm shim links
# the engine directly, so the engine calls it makes ARE its declared
# surface (and its fast path — there is no portable fallback).
BINDINGS: dict[str, Binding] = {
    # ---- leptris family ----
    "leptris-ruby": Binding(
        family="leptris", runtime="ruby",
        declarations=(Source("ruby_ffi", "lib/leptris/xml/ffi.rb"),),
        fast_path=(FastPath("string_literals", "ext/leptris/native/native.c",
                            "native.c dlsym table"),),
    ),
    "leptris-py": Binding(
        family="leptris", runtime="python",
        declarations=(Source("cffi_cdef", "leptris/_ffi.py"),),
        fast_path=(FastPath("string_literals", "leptris/element.py",
                            "_BIND_NAMES accel bind list"),),
    ),
    "leptris-ts": Binding(
        family="leptris", runtime="ts",
        declarations=(Source("c_calls", "src/leptris_wasm.c"),),
        fast_path=(FastPath("c_calls", "src/leptris_wasm.c", "wasm shim"),),
    ),
    "leptris-rs": Binding(
        family="leptris", runtime="rust",
        declarations=(Source("rust_extern", "src/ffi.rs"),),
        fast_path=(FastPath("rust_ffi_refs", "src/**/*.rs", "safe wrappers",
                            exclude=("src/ffi.rs",)),),
    ),
    # ---- yeptris family ----
    "yeptris-ruby": Binding(
        family="yeptris", runtime="ruby",
        declarations=(Source("ruby_ffi", "lib/yeptris/ffi.rb"),),
        fast_path=(FastPath("c_calls", "ext/yeptris_native/yeptris_native.c",
                            "native materializer"),),
    ),
    "yeptris-py": Binding(
        family="yeptris", runtime="python",
        declarations=(Source("ctypes_decl", "yeptris/_ffi.py"),),
        fast_path=(FastPath("c_calls", "ext/yeptris_native.c",
                            "native materializer"),),
    ),
    "yeptris-ts": Binding(
        family="yeptris", runtime="ts",
        declarations=(Source("c_calls", "src/yeptris_wasm.c"),),
        fast_path=(FastPath("c_calls", "src/yeptris_wasm.c", "wasm shim"),),
    ),
    "yeptris-rs": Binding(
        family="yeptris", runtime="rust",
        declarations=(Source("rust_extern", "src/ffi.rs"),),
        fast_path=(FastPath("rust_ffi_refs", "src/**/*.rs", "safe wrappers",
                            exclude=("src/ffi.rs",)),),
    ),
    # ---- teptris family ----
    "teptris-ruby": Binding(
        family="teptris", runtime="ruby",
        declarations=(Source("c_calls", "ext/teptris_ext/materialize.c"),),
        fast_path=(FastPath("c_calls", "ext/teptris_ext/materialize.c",
                            "teptris_ext materialize"),),
    ),
    "teptris-py": Binding(
        family="teptris", runtime="python",
        declarations=(Source("c_calls", "src/teptris/_native.c"),),
        fast_path=(FastPath("c_calls", "src/teptris/_native.c", "_native accel"),),
    ),
    "teptris-ts": Binding(
        family="teptris", runtime="ts",
        declarations=(Source("c_calls", "src/teptris_wasm.c"),),
        fast_path=(FastPath("c_calls", "src/teptris_wasm.c", "wasm shim"),),
    ),
    "teptris-rs": Binding(
        family="teptris", runtime="rust",
        declarations=(Source("rust_extern", "src/ffi.rs"),),
        fast_path=(FastPath("rust_ffi_refs", "src/**/*.rs", "safe wrappers",
                            exclude=("src/ffi.rs",)),),
    ),
}

# Where the twelve checkouts live locally: <root-prefix>/<repo name>.
DEFAULT_ROOT_PREFIX = "~/src/leptris"

IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
CALL_RE_CACHE: dict[str, re.Pattern[str]] = {}


class ParityError(Exception):
    """A usage or parse failure (exit 2) — never a drift verdict."""


def note(msg: str) -> None:
    print(f"binding_surface_parity: {msg}", file=sys.stderr)


# --------------------------------------------------------------------------
# Reading a repo: working tree, or a committed ref through git show.
# --------------------------------------------------------------------------


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Repo-path glob where `**/` means zero or more directories.

    fnmatch has no `**` segment semantics (`a/**/x.h` would require two
    slashes), and a missed header is a silently narrower surface.
    """
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("(?s:" + "".join(out) + r")\Z")


class Repo:
    """One checkout, read from the working tree or from a git ref.

    ``ref`` is the whole point of the local runs: the checkouts sit on
    feature branches, and the surface that ships is the committed one.
    """

    def __init__(self, root: Path, ref: str | None = None) -> None:
        self.root = Path(root).expanduser()
        self.ref = ref
        self._tracked: list[str] | None = None
        if not self.root.is_dir():
            raise ParityError(f"not a directory: {self.root}")
        if ref and not self._git("rev-parse", "--verify", "--quiet", ref + "^{commit}"):
            raise ParityError(f"{self.root}: no ref {ref!r}")

    def _git(self, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode != 0:
            return ""
        return proc.stdout

    def _tracked_files(self) -> list[str]:
        if self._tracked is None:
            if self.ref:
                out = self._git("ls-tree", "-r", "--name-only", self.ref)
            elif (self.root / ".git").exists():
                # The CI checkout: the committed tree, listed by git (fast,
                # no walking a large engine checkout).
                out = self._git("ls-tree", "-r", "--name-only", "HEAD")
            else:
                out = ""
            if out:
                self._tracked = [line for line in out.splitlines() if line]
            else:
                self._tracked = [
                    str(p.relative_to(self.root))
                    for p in self.root.rglob("*")
                    if p.is_file() and ".git/" not in str(p)
                ]
        return self._tracked

    def exists(self, path: str) -> bool:
        if self.ref:
            return path in set(self._tracked_files())
        return (self.root / path).is_file()

    def read(self, path: str) -> str:
        if self.ref:
            out = self._git("show", f"{self.ref}:{path}")
            if not out:
                raise ParityError(f"{self.root.name}@{self.ref}: cannot read {path}")
            return out
        file = self.root / path
        if not file.is_file():
            raise ParityError(f"{self.root}: missing {path}")
        return file.read_text(encoding="utf-8", errors="replace")

    def glob(self, pattern: str) -> list[str]:
        matcher = glob_to_regex(pattern)
        return sorted(p for p in self._tracked_files() if matcher.match(p))

    def describe(self) -> str:
        if self.ref:
            sha = self._git("rev-parse", "--short", self.ref).strip()
            return f"{self.root.name}@{sha or self.ref}"
        sha = ""
        if (self.root / ".git").exists():
            sha = self._git("rev-parse", "--short", "HEAD").strip()
        return f"{self.root.name}@{sha}" if sha else self.root.name


# --------------------------------------------------------------------------
# C: comment stripping and function-declaration parsing. Used for the
# engine headers, for cffi cdefs (a cdef IS a C declaration list), and
# for the C shims whose engine calls are their declared surface.
# --------------------------------------------------------------------------


def strip_c_comments(text: str) -> str:
    """Drop /*..*/ and //.. comments, keeping newlines and strings."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end          # the newline itself stays
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append("\n" * text.count("\n", i, end))
            i = end
        elif ch in "\"'":
            out.append(ch)
            i += 1
            while i < n:
                if text[i] == "\\":
                    out.append(text[i:i + 2])
                    i += 2
                    continue
                out.append(text[i])
                if text[i] == ch:
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def strip_preprocessor(text: str) -> str:
    """Drop #directive lines (with their backslash continuations).

    The export macro's own #define carries the macro name and a paren
    attribute; left in, it would parse as a declaration.
    """
    out: list[str] = []
    directive = False
    for line in text.splitlines(keepends=True):
        if directive or line.lstrip().startswith("#"):
            directive = line.rstrip("\n").endswith("\\")
            out.append("\n" if line.endswith("\n") else "")
            continue
        out.append(line)
    return "".join(out)


def split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split on `sep` at zero bracket/paren/angle depth.

    `->` and `=>` are not angle-bracket closes (a rust fn-pointer type
    `Option<unsafe extern "C" fn(A) -> B>` must keep its depth).
    """
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for i, ch in enumerate(text):
        if ch == ">" and i and text[i - 1] in "-=":
            buf.append(ch)
            continue
        if ch in "([<{":
            depth += 1
        elif ch in ")]>}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def parameter_arity(params: str) -> tuple[int, bool]:
    """'(void)' -> (0, False); '(a, b)' -> (2, False); '(...)' -> (n, True)."""
    stripped = params.strip()
    if not stripped or stripped == "void":
        return 0, False
    variadic = False
    count = 0
    for part in split_top_level(stripped):
        part = part.strip()
        if not part:
            continue                  # a trailing comma in a rust list
        if part == "...":
            variadic = True
            continue
        count += 1
    return count, variadic


def balanced(text: str, open_at: int, pair: str = "()") -> int:
    """Index of the closing bracket for the one at `open_at`, or -1."""
    close = {"(": ")", "[": "]", "{": "}"}[pair[0]]
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == pair[0]:
            depth += 1
        elif text[i] == close:
            depth -= 1
            if depth == 0:
                return i
    return -1


@dataclass
class Decl:
    """One declared function: its name and, when known, its arity."""

    name: str
    arity: int | None = None
    variadic: bool = False
    where: str = ""       # the file (and header) it came from


def parse_c_declaration(decl: str, where: str) -> Decl:
    """'int leptris_foo(A a, B b)' -> Decl('leptris_foo', 2)."""
    open_at = decl.find("(")
    if open_at < 0:
        raise ParityError(f"{where}: no parameter list in {decl.strip()[:120]!r}")
    head = decl[:open_at]
    names = list(IDENT_RE.finditer(head))
    if not names:
        raise ParityError(f"{where}: no function name in {decl.strip()[:120]!r}")
    name = names[-1]
    before = re.sub(r"\s+", "", head[: name.start()])
    if before.endswith("(*") or before.endswith("("):
        # A function-pointer declaration ('void (*cb)(int)'): the name
        # would be misread. A pointer RETURN type ('const char* f(..)')
        # is fine — only the parenthesised name is ambiguous.
        raise ParityError(
            f"{where}: function-pointer declaration is not supported "
            f"({decl.strip()[:120]!r}) — teach the parser, do not skip it"
        )
    close_at = balanced(decl, open_at)
    if close_at < 0:
        raise ParityError(f"{where}: unbalanced parameter list in {decl.strip()[:120]!r}")
    arity, variadic = parameter_arity(decl[open_at + 1: close_at])
    return Decl(name.group(0), arity, variadic, where)


def parse_export_macro_declarations(repo: Repo, family: Family) -> dict[str, Decl]:
    """Every function the engine headers mark with the export macro."""
    macro = family.export_macro
    declared: dict[str, Decl] = {}
    duplicates: set[str] = set()
    headers: list[str] = []
    for pattern in family.header_globs:
        headers.extend(repo.glob(pattern))
    if not headers:
        raise ParityError(
            f"{repo.describe()}: no header matched {family.header_globs}"
        )
    for path in headers:
        text = strip_preprocessor(strip_c_comments(repo.read(path)))
        pos = 0
        while True:
            hit = text.find(macro, pos)
            if hit < 0:
                break
            pos = hit + len(macro)
            if text[hit - 1: hit].isalnum() or text[hit - 1] == "_":
                continue                      # a longer identifier
            if text[pos: pos + 1].isalnum() or text[pos: pos + 1] == "_":
                continue                      # a longer identifier
            end = text.find(";", pos)
            if end < 0:
                raise ParityError(f"{repo.describe()}:{path}: unterminated {macro} declaration")
            decl = parse_c_declaration(text[pos:end], f"{path}:{text.count(chr(10), 0, hit) + 1}")
            if decl.name in declared:
                duplicates.add(decl.name)
            else:
                declared[decl.name] = decl
    if duplicates:
        note(f"{repo.describe()}: {len(duplicates)} symbol(s) declared in more "
             f"than one header (umbrella repeat): {', '.join(sorted(duplicates)[:5])}"
             + (" ..." if len(duplicates) > 5 else ""))
    return declared


# --------------------------------------------------------------------------
# The four declaration-source readers.
# --------------------------------------------------------------------------


def strip_ruby_comments(text: str) -> str:
    """Drop # comments, respecting the strings and symbols around them."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "#":
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif ch in "\"'":
            out.append(ch)
            i += 1
            while i < n:
                if text[i] == "\\":
                    out.append(text[i:i + 2])
                    i += 2
                    continue
                out.append(text[i])
                if text[i] == ch:
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_ruby_ffi(repo: Repo, path: str, family: Family) -> dict[str, Decl]:
    """`attach_function :name, [:arg, ...], :ret` — FFI's three-arg form."""
    text = strip_ruby_comments(repo.read(path))
    declared: dict[str, Decl] = {}
    pos = 0
    while True:
        hit = text.find("attach_function", pos)
        if hit < 0:
            break
        pos = hit + len("attach_function")
        match = re.match(r"\s*:([A-Za-z_][A-Za-z0-9_]*[?!]?)\s*,", text[pos:])
        if not match:
            continue                      # a call without a symbol literal
        name = match.group(1)
        arity: int | None = None
        rest = pos + match.end()
        probe = re.match(r"\s*\[", text[rest:])
        if probe:
            open_at = rest + probe.end() - 1
            close_at = balanced(text, open_at, "[]")
            if close_at < 0:
                raise ParityError(f"{repo.describe()}:{path}: unbalanced arg list for {name}")
            arity, _ = parameter_arity(text[open_at + 1: close_at])
        declared.setdefault(name, Decl(name, arity, False, path))
    return declared


def read_cffi_cdef(repo: Repo, path: str, family: Family) -> dict[str, Decl]:
    """The C declarations inside cffi's `ffi.cdef(\"\"\"...\"\"\")` blocks."""
    raw = repo.read(path)
    blocks: list[str] = []
    pos = 0
    while True:
        hit = raw.find("cdef(", pos)
        if hit < 0:
            break
        pos = hit + len("cdef(")
        quote = re.match(r"\s*(\"\"\"|''')", raw[pos:])
        if not quote:
            continue                      # cdef from a file/variable
        mark = quote.group(1)
        start = pos + quote.end()
        end = raw.find(mark, start)
        if end < 0:
            raise ParityError(f"{repo.describe()}:{path}: unterminated cdef block")
        blocks.append(raw[start:end])
        pos = end + len(mark)
    if not blocks:
        raise ParityError(f"{repo.describe()}:{path}: no cdef block found")
    declared: dict[str, Decl] = {}
    for block in blocks:
        text = strip_preprocessor(strip_c_comments(block))
        for statement in text.split(";"):
            statement = statement.strip()
            if "(" not in statement:
                continue                  # a typedef or a struct member
            head = statement[: statement.find("(")]
            if not IDENT_RE.search(head) or head.startswith("typedef"):
                continue
            if "{" in head or "}" in head:
                continue                  # the inside of a struct body
            decl = parse_c_declaration(statement, path)
            declared.setdefault(decl.name, decl)
    return declared


def strip_python_comments(text: str) -> str:
    """Drop # comments and docstrings' bodies are kept — only # goes."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith(('"""', "'''"), i):
            mark = text[i:i + 3]
            end = text.find(mark, i + 3)
            end = n if end < 0 else end + 3
            out.append(text[i:end])
            i = end
        elif ch == "#":
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif ch in "\"'":
            out.append(ch)
            i += 1
            while i < n:
                if text[i] == "\\":
                    out.append(text[i:i + 2])
                    i += 2
                    continue
                out.append(text[i])
                if text[i] == ch:
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_ctypes_decl(repo: Repo, path: str, family: Family) -> dict[str, Decl]:
    """ctypes: `_lib.name.argtypes = [...]` / `_lib.name.restype = T`.

    argtypes states the parameter list (arity); restype alone still
    declares the symbol. A symbol reached through a loop-built getattr
    cannot be seen here — the parity gate reports it missing until the
    declaration is spelled out.
    """
    text = strip_python_comments(repo.read(path))
    declared: dict[str, Decl] = {}
    prefix = re.escape(family.prefix)
    for match in re.finditer(rf"\b({prefix}[a-z0-9_]+)\s*\.\s*argtypes\s*=\s*\[", text):
        name = match.group(1)
        open_at = match.end() - 1
        close_at = balanced(text, open_at, "[]")
        if close_at < 0:
            raise ParityError(f"{repo.describe()}:{path}: unbalanced argtypes for {name}")
        arity, _ = parameter_arity(text[open_at + 1: close_at])
        declared.setdefault(name, Decl(name, arity, False, path))
    for match in re.finditer(rf"\b({prefix}[a-z0-9_]+)\s*\.\s*restype\s*=", text):
        declared.setdefault(match.group(1), Decl(match.group(1), None, False, path))
    return declared


def strip_rust_comments(text: str) -> str:
    """Drop // and (nested) /*..*/ comments, respecting string literals."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            depth, i = 1, i + 2
            while i < n and depth:
                if text.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif text.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
        elif ch == "\"":
            out.append(ch)
            i += 1
            while i < n:
                if text[i] == "\\":
                    out.append(text[i:i + 2])
                    i += 2
                    continue
                out.append(text[i])
                if text[i] == "\"":
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_rust_extern(repo: Repo, path: str, family: Family) -> dict[str, Decl]:
    """`extern "C" { pub fn name(...); }` — the crate's raw FFI layer."""
    text = strip_rust_comments(repo.read(path))
    declared: dict[str, Decl] = {}
    pos = 0
    blocks = 0
    while True:
        match = re.compile(r'extern\s+"C[^"]*"\s*\{').search(text, pos)
        if not match:
            break
        open_at = match.end() - 1
        close_at = balanced(text, open_at, "{}")
        if close_at < 0:
            raise ParityError(f"{repo.describe()}:{path}: unbalanced extern block")
        pos = close_at + 1
        blocks += 1
        block = text[open_at + 1: close_at]
        for fn in re.finditer(r"\bpub\s+fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", block):
            name = fn.group(1)
            args_at = open_at + 1 + fn.end() - 1
            args_close = balanced(text, args_at, "()")
            if args_close < 0:
                raise ParityError(f"{repo.describe()}:{path}: unbounded params for {name}")
            arity, variadic = parameter_arity(text[args_at + 1: args_close])
            declared.setdefault(name, Decl(name, arity, variadic, path))
    if not blocks:
        raise ParityError(f"{repo.describe()}:{path}: no extern \"C\" block found")
    return declared


def call_references(text: str, prefix: str, own_prefix: str) -> dict[str, Decl]:
    """Engine functions a C source CALLS (or prototypes).

    A call is a prefixed identifier immediately followed by `(`; the
    same file's own definitions are dropped, and so is the binding's
    own shim prefix (leptris_wasm_* is not an engine symbol).
    """
    text = strip_preprocessor(strip_c_comments(text))
    pattern = CALL_RE_CACHE.get(prefix)
    if pattern is None:
        pattern = re.compile(rf"\b({prefix}[a-z0-9_]+)\s*\(")
        CALL_RE_CACHE[prefix] = pattern
    refs: dict[str, Decl] = {}
    for match in pattern.finditer(text):
        name = match.group(1)
        if name.startswith(own_prefix):
            continue
        open_at = match.end() - 1
        close_at = balanced(text, open_at, "()")
        if close_at < 0:
            continue
        if text[open_at + 1: close_at].lstrip().startswith("*"):
            continue                      # `teptris_status (*emit)(...)` is a
                                          # function-pointer declarator, not a call
        after = text[close_at + 1: close_at + 2]
        if after == "{":
            continue                      # this file DEFINES it, not calls it
        arity, variadic = parameter_arity(text[open_at + 1: close_at])
        refs.setdefault(name, Decl(name, arity, variadic, ""))
    return refs


def read_c_calls(repo: Repo, path: str, family: Family) -> dict[str, Decl]:
    """The engine surface a C shim/extension reaches by direct call.

    Arity here comes from CALL SITES, not from a prototype: a call that
    bundles arguments differs from a declaration, so arity is reported
    for these sources and never gated (see ARITY_GATED).
    """
    refs = call_references(repo.read(path), family.prefix, family.own_prefix)
    for decl in refs.values():
        decl.where = path
    return refs


READERS = {
    "ruby_ffi": read_ruby_ffi,
    "cffi_cdef": read_cffi_cdef,
    "ctypes_decl": read_ctypes_decl,
    "rust_extern": read_rust_extern,
    "c_calls": read_c_calls,
}

# Arity is gated only where the binding states a real parameter list. A
# C shim's call sites are evidence of reachability, not of signature.
ARITY_GATED = frozenset({"ruby_ffi", "cffi_cdef", "ctypes_decl", "rust_extern"})


# --------------------------------------------------------------------------
# The fast-path faces (report-only).
# --------------------------------------------------------------------------


def read_string_literals(repo: Repo, path: str, family: Family) -> set[str]:
    """Quoted engine names — a dlsym table, an accel bind list."""
    return set(re.findall(rf"[\"']({re.escape(family.prefix)}[a-z0-9_]+)[\"']",
                          repo.read(path)))


def read_rust_ffi_refs(repo: Repo, path: str, family: Family) -> set[str]:
    """`ffi::leptris_foo(...)` — what the safe wrappers reach."""
    text = strip_rust_comments(repo.read(path))
    return set(re.findall(rf"\bffi::({re.escape(family.prefix)}[a-z0-9_]+)\b", text))


FAST_READERS = {
    "string_literals": read_string_literals,
    "c_calls": lambda repo, path, family: set(
        call_references(repo.read(path), family.prefix, family.own_prefix)
    ),
    "rust_ffi_refs": read_rust_ffi_refs,
}


# --------------------------------------------------------------------------
# Comparison and reporting.
# --------------------------------------------------------------------------


@dataclass
class Verdict:
    """One binding's parity result."""

    binding: str
    runtime: str
    family: str
    engine: str
    exported: dict[str, Decl]
    declared: dict[str, Decl]
    missing: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    arity: dict[str, tuple[int, int]] = field(default_factory=dict)
    fast_path: dict[str, set[str]] = field(default_factory=dict)

    @property
    def drift(self) -> bool:
        return bool(self.missing or self.stale or self.arity)


def analyse(binding_name: str, binding_repo: Repo, engine_repo: Repo,
            exported: dict[str, Decl] | None = None) -> Verdict:
    binding = BINDINGS[binding_name]
    family = FAMILIES[binding.family]
    # Four bindings share one engine: parse the headers once.
    if exported is None:
        exported = parse_export_macro_declarations(engine_repo, family)
    declared: dict[str, Decl] = {}
    kinds: set[str] = set()
    for source in binding.declarations:
        if not binding_repo.exists(source.path):
            raise ParityError(
                f"{binding_repo.describe()}: declaration source {source.path} is missing "
                f"— update the {binding_name} row in BINDINGS"
            )
        kinds.add(source.kind)
        for name, decl in READERS[source.kind](binding_repo, source.path, family).items():
            declared.setdefault(name, decl)

    verdict = Verdict(
        binding=binding_name, runtime=binding.runtime, family=binding.family,
        engine=f"{family.repo} ({engine_repo.describe()})",
        exported=exported, declared=declared,
    )
    # A binding may declare symbols the engine headers never exported
    # under this prefix (a libc attach, a shim helper): those are not
    # surface claims, so `stale` counts only prefixed declarations.
    verdict.stale = sorted(
        name for name in declared
        if name.startswith(family.prefix) and name not in exported
    )
    verdict.missing = sorted(name for name in exported if name not in declared)
    if kinds & ARITY_GATED:
        for name in sorted(set(exported) & set(declared)):
            want, got = exported[name].arity, declared[name].arity
            if got is not None and want is not None and want != got:
                verdict.arity[name] = (want, got)
    for face in binding.fast_path:
        if any(ch in face.path for ch in "*?["):
            paths = binding_repo.glob(face.path)
            if face.exclude:
                drops = [glob_to_regex(pattern) for pattern in face.exclude]
                paths = [p for p in paths if not any(drop.match(p) for drop in drops)]
        elif binding_repo.exists(face.path):
            paths = [face.path]
        else:
            paths = []
        if not paths:
            note(f"{binding_name}: fast-path source {face.path} is missing (skipped)")
            continue
        names: set[str] = set()
        for path in paths:
            names |= FAST_READERS[face.kind](binding_repo, path, family)
        verdict.fast_path[f"{face.label} ({face.path})"] = names
    return verdict


def fast_path_total(verdict: Verdict) -> set[str]:
    """Engine symbols reached by at least one direct-ABI face."""
    total: set[str] = set()
    for names in verdict.fast_path.values():
        total |= set(names)
    return total


def portable_only(verdict: Verdict) -> list[str]:
    """Declared symbols no direct face reaches — the portable fallback."""
    reached = fast_path_total(verdict) & set(verdict.exported)
    return sorted(set(verdict.declared) - reached - set(verdict.missing))


def format_table(verdicts: list[Verdict], markdown: bool = False) -> str:
    header = ("binding", "runtime", "exported", "declared", "missing",
              "stale", "arity", "fast-path")
    rows = []
    for verdict in verdicts:
        rows.append((
            verdict.binding, verdict.runtime, str(len(verdict.exported)),
            str(len(verdict.declared)), str(len(verdict.missing)),
            str(len(verdict.stale)), str(len(verdict.arity)),
            str(len(fast_path_total(verdict) & set(verdict.exported))),
        ))
    widths = [max(len(cell) for cell in column) for column in zip(header, *rows)]
    lines = []
    if markdown:
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join("-" * (width + 2) for width in widths) + "|")
        for row in rows:
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines)
    for row in (header, *rows):
        lines.append("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    lines.insert(1, "-" * (sum(widths) + 2 * (len(widths) - 1)))
    return "\n".join(lines)


def detail_lines(verdict: Verdict, limit: int = 200) -> list[str]:
    lines = [f"{verdict.binding} — engine {verdict.engine}"]
    lines.append(f"  exported {len(verdict.exported)}  declared {len(verdict.declared)}"
                 f"  missing {len(verdict.missing)}  stale {len(verdict.stale)}"
                 f"  arity {len(verdict.arity)}")
    if verdict.missing:
        lines.append("  missing (exported, not declared):")
        lines.append("    " + ", ".join(verdict.missing[:limit])
                     + (f"  … +{len(verdict.missing) - limit}" if len(verdict.missing) > limit else ""))
    if verdict.stale:
        lines.append("  stale (declared, not exported):")
        lines.append("    " + ", ".join(verdict.stale[:limit]))
    if verdict.arity:
        lines.append("  arity (engine, binding):")
        lines.extend(f"    {name}: {want} -> {got}"
                     for name, (want, got) in list(verdict.arity.items())[:limit])
    if verdict.fast_path:
        reached = fast_path_total(verdict) & set(verdict.exported)
        lines.append(f"  fast-path: {len(reached)} of {len(verdict.exported)} exported symbols"
                     " reached by a direct face")
        for label, names in sorted(verdict.fast_path.items()):
            lines.append(f"    {len(set(names) & set(verdict.exported)):>4}  {label}")
        portable = portable_only(verdict)
        if portable:
            shown = 25
            lines.append(f"  portable-fallback only ({len(portable)}): "
                         + ", ".join(portable[:shown])
                         + (f", … +{len(portable) - shown}" if len(portable) > shown else ""))
    return lines


def to_json(verdicts: list[Verdict]) -> dict:
    return {
        "bindings": {
            verdict.binding: {
                "runtime": verdict.runtime,
                "engine": verdict.engine,
                "exported": len(verdict.exported),
                "declared": len(verdict.declared),
                "missing": verdict.missing,
                "stale": verdict.stale,
                "arity": {name: {"engine": want, "binding": got}
                          for name, (want, got) in verdict.arity.items()},
                "fast_path": {label: len(set(names) & set(verdict.exported))
                              for label, names in sorted(verdict.fast_path.items())},
                "fast_path_symbols": sorted(fast_path_total(verdict) & set(verdict.exported)),
                "portable_only": portable_only(verdict),
            }
            for verdict in verdicts
        }
    }


# --------------------------------------------------------------------------
# The baseline ratchet: a recorded gap set, failed only when it drifts.
# --------------------------------------------------------------------------


def load_baseline(path: Path) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ParityError(f"baseline not found: {path}")
    except json.JSONDecodeError as exc:
        raise ParityError(f"baseline {path} is not JSON: {exc}")
    return raw.get("bindings", raw)


def ratchet(verdict: Verdict, allowed: dict) -> tuple[list[str], list[str]]:
    """(new drift beyond the baseline, baseline entries that no longer apply)."""
    beyond: list[str] = []
    resolved: list[str] = []
    for kind, current in (("missing", verdict.missing), ("stale", verdict.stale)):
        recorded = set(allowed.get(kind, ()))
        beyond.extend(f"{kind}: {name}" for name in current if name not in recorded)
        resolved.extend(f"{kind}: {name}" for name in sorted(recorded - set(current)))
    recorded_arity = {
        name: (entry["engine"], entry["binding"]) if isinstance(entry, dict) else tuple(entry)
        for name, entry in (allowed.get("arity") or {}).items()
    }
    for name, pair in verdict.arity.items():
        if name not in recorded_arity:
            beyond.append(f"arity: {name} (engine {pair[0]}, binding {pair[1]})")
        elif recorded_arity[name] != pair:
            beyond.append(f"arity: {name} moved {recorded_arity[name]} -> {pair}")
    resolved.extend(f"arity: {name}" for name in sorted(set(recorded_arity) - set(verdict.arity)))
    return beyond, resolved


# --------------------------------------------------------------------------
# Self-test: synthetic fixtures that prove the gate can fail.
# --------------------------------------------------------------------------

SELF_TEST_HEADER = """
#ifndef LEPTRIS_SELFTEST_H
#define LEPTRIS_API

/* A comment mentioning LEPTRIS_API must not parse as a declaration. */
#define LEPTRIS_API __attribute__((visibility("default")))

typedef struct leptris_document* LeptrisDocument;
typedef struct leptris_element* LeptrisElement;

LEPTRIS_API LeptrisDocument leptris_parse_string(const char* xml, size_t len,
                                                 int* status);
LEPTRIS_API LeptrisElement leptris_document_root(LeptrisDocument doc);
LEPTRIS_API const char* leptris_element_name(LeptrisElement elem);
LEPTRIS_API void leptris_document_free(LeptrisDocument doc);
// LEPTRIS_API int leptris_commented_out(void);
LEPTRIS_API size_t leptris_node_children(LeptrisDocument doc,
    int (*callback)(LeptrisElement elem, void* user_data), void* user_data);
#endif
"""

SELF_TEST_RUBY = """
module SelfTest
  extend FFI::Library
  ffi_lib "libleptris"
  # attach_function :leptris_commented_out, [], :int
  attach_function :leptris_parse_string,
    [:string, :size_t, :pointer], :leptris_document
  attach_function :leptris_document_root, [:leptris_document], :leptris_element
  attach_function :leptris_element_name, [:leptris_element], :string
  attach_function :leptris_document_free, [:leptris_document], :void
  attach_function :leptris_node_children,
    [:leptris_document, :callback, :pointer], :size_t
end
"""

SELF_TEST_CDEF = '''
import cffi
ffi = cffi.FFI()
ffi.cdef(
    """
    typedef struct leptris_document* LeptrisDocument;
    LeptrisDocument leptris_parse_string(const char* xml, size_t len, int* status);
    LeptrisElement leptris_document_root(LeptrisDocument doc);
    const char* leptris_element_name(LeptrisElement elem);
    void leptris_document_free(LeptrisDocument doc);
    size_t leptris_node_children(LeptrisDocument doc,
        int (*callback)(LeptrisElement elem, void* user_data), void* user_data);
    """
)
'''

SELF_TEST_RUST = """
//! The raw FFI layer.
extern "C" {
    /// A doc comment mentioning leptris_document_free.
    pub fn leptris_parse_string(
        xml: *const c_char,
        len: usize,
        status: *mut LeptrisStatus,
    ) -> *mut LeptrisDocument;
    pub fn leptris_document_root(doc: *mut LeptrisDocument) -> *mut LeptrisElement;
    pub fn leptris_element_name(elem: *mut LeptrisElement) -> *const c_char;
    pub fn leptris_document_free(doc: *mut LeptrisDocument);
    pub fn leptris_node_children(
        doc: *mut LeptrisDocument,
        callback: Option<unsafe extern "C" fn(LeptrisElement, *mut c_void) -> c_int>,
        user_data: *mut c_void,
    ) -> usize;
}
/// A struct field typed as a fn pointer, not a declaration.
pub struct Handler {
    pub start: Option<unsafe extern "C" fn(user_data: *mut c_void)>,
}
"""


def self_test() -> int:
    """Prove each reader parses, and that the gate fails on drift."""
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="binding-parity-selftest-") as tmp:
        root = Path(tmp)
        (root / "include").mkdir()
        (root / "include/leptris.h").write_text(SELF_TEST_HEADER, encoding="utf-8")
        engine = Repo(root)
        family = Family("selftest/engine", "LEPTRIS_API", "leptris_",
                        ("include/*.h",), "leptris_wasm_")

        exported = parse_export_macro_declarations(engine, family)
        want = {"leptris_parse_string", "leptris_document_root",
                "leptris_element_name", "leptris_document_free",
                "leptris_node_children"}
        if set(exported) != want:
            failures.append(f"header parse: got {sorted(exported)}, want {sorted(want)}")
        if exported["leptris_parse_string"].arity != 3:
            failures.append("header parse: leptris_parse_string arity should be 3")
        if exported["leptris_node_children"].arity != 3:
            failures.append("header parse: function-pointer param should count once")

        fixtures = {
            "ruby_ffi": ("lib/self_test/ffi.rb", SELF_TEST_RUBY, read_ruby_ffi, (
                ("attach_function :leptris_element_name, [:leptris_element], :string",
                 "attach_function :leptris_element_name, [], :string"),
            )),
            "cffi_cdef": ("self_test/_ffi.py", SELF_TEST_CDEF, read_cffi_cdef, (
                ("const char* leptris_element_name(LeptrisElement elem);",
                 "const char* leptris_element_name(void);"),
            )),
            "rust_extern": ("src/ffi.rs", SELF_TEST_RUST, read_rust_extern, (
                ("pub fn leptris_element_name(elem: *mut LeptrisElement) -> *const c_char;",
                 "pub fn leptris_element_name() -> *const c_char;"),
            )),
        }
        for kind, (path, text, reader, shaves) in fixtures.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

            clean = reader(Repo(root), path, family)
            if set(clean) != want:
                failures.append(f"{kind}: clean fixture parsed {sorted(clean)}")
                continue
            for name in want:
                if clean[name].arity != exported[name].arity:
                    failures.append(
                        f"{kind}: {name} arity {clean[name].arity} != "
                        f"{exported[name].arity}"
                    )
            # The dropped-symbol case: remove one declaration, the gate
            # MUST report it missing and MUST NOT report it stale.
            dropped = "leptris_document_free"
            pruned = [line for line in text.splitlines(keepends=True)
                      if dropped not in line]
            target.write_text("".join(pruned), encoding="utf-8")
            drifted = reader(Repo(root), path, family)
            missing = sorted(set(exported) - set(drifted))
            if missing != [dropped]:
                failures.append(f"{kind}: dropping {dropped} reported missing={missing}")
            # Arity drift: shave one argument off a surviving declaration.
            arity_text = "".join(pruned)
            for old, new in shaves:
                arity_text = arity_text.replace(old, new)
            if arity_text == "".join(pruned):
                failures.append(f"{kind}: self-test shave did not apply — fix the fixture")
            target.write_text(arity_text, encoding="utf-8")
            drifted = reader(Repo(root), path, family)
            drifted_arity = {
                name: (exported[name].arity, drifted[name].arity)
                for name in set(exported) & set(drifted)
                if drifted[name].arity is not None
                and drifted[name].arity != exported[name].arity
            }
            if not drifted_arity:
                failures.append(f"{kind}: shaving an argument produced no arity drift")
            print(f"  self-test {kind}: clean=5 missing=[{dropped}] "
                  f"arity={sorted(drifted_arity)}")
            target.write_text(text, encoding="utf-8")

        # A stale declaration (declared, never exported) must be caught.
        (root / "lib/self_test/ffi.rb").write_text(
            SELF_TEST_RUBY + "  attach_function :leptris_vaporware, [:pointer], :int\n",
            encoding="utf-8",
        )
        declared = read_ruby_ffi(Repo(root), "lib/self_test/ffi.rb", family)
        stale = sorted(name for name in declared if name not in exported)
        if stale != ["leptris_vaporware"]:
            failures.append(f"stale detection: got {stale}")
        else:
            print("  self-test stale: leptris_vaporware reported stale")

    if failures:
        print("binding_surface_parity self-test FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 2
    print("binding_surface_parity self-test passed "
          "(clean fixture green, dropped symbol red, arity drift red, stale red)")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def resolve_repos(args: argparse.Namespace, binding_name: str
                  ) -> tuple[Repo, Repo]:
    binding = BINDINGS[binding_name]
    family = FAMILIES[binding.family]
    prefix = Path(args.root_prefix).expanduser()
    binding_root = Path(args.binding_root) if args.binding_root else prefix / binding_name
    engine_root = Path(args.engine_root) if args.engine_root else prefix / family.repo.split("/")[1]
    return Repo(binding_root, args.ref), Repo(engine_root, args.engine_ref or args.ref)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="binding_surface_parity.py",
        description="Compare the engine headers' export surface with each "
                    "binding's low-level declarations.",
    )
    parser.add_argument("--binding", action="append", default=[],
                        help="binding repo name (repeatable); default: all")
    parser.add_argument("--all", action="store_true", help="every binding in BINDINGS")
    parser.add_argument("--root-prefix", default=DEFAULT_ROOT_PREFIX,
                        help="where the checkouts live (default: %(default)s)")
    parser.add_argument("--binding-root", help="explicit binding checkout")
    parser.add_argument("--engine-root", help="explicit engine checkout")
    parser.add_argument("--ref", help="read the binding files at this git ref")
    parser.add_argument("--engine-ref", help="read the engine headers at this git ref")
    parser.add_argument("--report", action="store_true",
                        help="print the coverage table and the per-binding detail")
    parser.add_argument("--report-only", action="store_true",
                        help="coverage report only — never fail on drift")
    parser.add_argument("--baseline", help="JSON of allowed gaps (per binding)")
    parser.add_argument("--json", help="write the machine-readable report here")
    parser.add_argument("--summary-file",
                        help="write the markdown table here (GITHUB_STEP_SUMMARY)")
    parser.add_argument("--self-test", action="store_true",
                        help="run the synthetic fixtures and exit")
    parser.add_argument("--print-engine", metavar="BINDING",
                        help="print the engine repo (owner/name) for BINDING and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()
    if args.print_engine:
        if args.print_engine not in BINDINGS:
            parser.error(f"unknown binding: {args.print_engine}")
        print(FAMILIES[BINDINGS[args.print_engine].family].repo)
        return 0
    names = list(args.binding) or (list(BINDINGS) if args.all else [])
    if not names:
        parser.error("pass --binding NAME (repeatable), --all, or --self-test")
    unknown = sorted(set(names) - set(BINDINGS))
    if unknown:
        parser.error(f"unknown binding(s): {', '.join(unknown)} "
                     f"(known: {', '.join(sorted(BINDINGS))})")

    baseline: dict = {}
    if args.baseline:
        baseline = load_baseline(Path(args.baseline))

    verdicts: list[Verdict] = []
    surfaces: dict[str, dict[str, Decl]] = {}
    try:
        for name in names:
            binding_repo, engine_repo = resolve_repos(args, name)
            key = f"{BINDINGS[name].family}:{engine_repo.root}:{engine_repo.ref}"
            if key not in surfaces:
                surfaces[key] = parse_export_macro_declarations(
                    engine_repo, FAMILIES[BINDINGS[name].family]
                )
            verdicts.append(analyse(name, binding_repo, engine_repo, surfaces[key]))
    except ParityError as exc:
        note(str(exc))
        return 2

    drifted = False
    lines: list[str] = []
    for verdict in verdicts:
        allowed = baseline.get(verdict.binding, {})
        beyond, resolved = ratchet(verdict, allowed) if allowed else (
            [f"missing: {name}" for name in verdict.missing]
            + [f"stale: {name}" for name in verdict.stale]
            + [f"arity: {name} (engine {want}, binding {got})"
               for name, (want, got) in verdict.arity.items()],
            [],
        )
        if args.report:
            lines.extend(detail_lines(verdict))
        if beyond and not args.report_only:
            drifted = True
            print(f"::error::{verdict.binding}: {len(beyond)} surface drift(s) "
                  f"against {verdict.engine}")
            for entry in beyond[:40]:
                print(f"  {verdict.binding}: {entry}")
            if len(beyond) > 40:
                print(f"  {verdict.binding}: … +{len(beyond) - 40} more")
        if resolved and not args.report_only:
            # The ratchet only tightens: a baseline entry whose gap closed
            # must be dropped, or it silently masks the next regression.
            drifted = True
            print(f"::error::{verdict.binding}: {len(resolved)} baseline entrie(s) no "
                  f"longer apply — re-record the baseline:")
            for entry in resolved[:20]:
                print(f"  {verdict.binding}: {entry}")

    if args.report or args.report_only:
        print(f"\nengine-surface parity — {len(verdicts)} binding(s)\n")
        print(format_table(verdicts))
        print()
        if args.report:
            print("\n".join(lines))
    if args.json:
        Path(args.json).write_text(
            json.dumps(to_json(verdicts), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"\nwrote {args.json}")
    if args.summary_file:
        md: list[str] = [
            "## Binding surface parity",
            "",
            f"Engine-header export surface vs each binding's low-level "
            f"declarations ({len(verdicts)} binding(s)).",
            "",
            format_table(verdicts, markdown=True),
            "",
        ]
        for verdict in verdicts:
            md.append(f"### {verdict.binding}")
            md.append("")
            md.append("```")
            md.extend(detail_lines(verdict))
            md.append("```")
            md.append("")
        # Appended: GITHUB_STEP_SUMMARY is an append target.
        with open(args.summary_file, "a", encoding="utf-8") as handle:
            handle.write("\n".join(md) + "\n")

    if drifted:
        print("\nparity: DRIFT — declare the missing engine symbols (or record the "
              "gap in the baseline) before this gate can go green.", file=sys.stderr)
        return 1
    if not args.report_only:
        print(f"\nparity: clean for {len(verdicts)} binding(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
