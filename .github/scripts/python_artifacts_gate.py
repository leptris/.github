#!/usr/bin/env python3
"""python_artifacts_gate.py — the shared pre-publish gate for the python
runtime (python-wheel-release.yml's verify/publish jobs).

Two halves, ONE gate:
  1. packaging doctrine: EVERY wheel carries the compiled engine/binding
     binary AND the engine source tree (>= 20 .c/.h members); the sdist
     carries the engine source tree and a build file (pyproject.toml or
     setup.py); every macOS wheel is a universal2 fat Mach-O with both
     x86_64 and arm64 slices.
  2. platform completeness, derived from the plan outputs (never a
     hardcoded list): every SSOT platform token must appear in a wheel
     filename; every free-threaded platform must carry a cpXYt wheel;
     abi3 wheels must all carry the abi3 tag (plus optional
     versioned_minors cpXY-cpXY wheels alongside, each covering every
     platform); versioned builds must cover every declared minor.

Usage:
  python3 python_artifacts_gate.py --artifacts-dir DIR \\
      --platforms JSON --free-threaded JSON --free-threaded-minor S \\
      --minors JSON --abi abi3|versioned --universal2 true|false \\
      [--versioned-minors JSON]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import struct
import sys
import tarfile
import zipfile

ENGINE_SOURCE_MIN = 20
BINARY_SUFFIXES = (".so", ".pyd", ".dylib", ".dll")
FAT_MAGIC = (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")
FAT_ARCHS = {0x01000007: "x86_64", 0x0100000C: "arm64"}


def fail(msg: str) -> None:
    print(f"::error::artifacts_gate: {msg}", file=sys.stderr)
    sys.exit(1)


def is_source(name: str) -> bool:
    return name.endswith((".c", ".h"))


def check_wheel(path: str) -> list[str]:
    names = zipfile.ZipFile(path).namelist()
    binaries = [n for n in names if n.endswith(BINARY_SUFFIXES)]
    sources = [n for n in names if is_source(n)]
    if not binaries:
        fail(f"{os.path.basename(path)}: no compiled engine/binding binary "
             f"(one of {BINARY_SUFFIXES}) — packaging doctrine violated")
    if len(sources) < ENGINE_SOURCE_MIN:
        fail(f"{os.path.basename(path)}: only {len(sources)} engine source "
             f"files (.c/.h); the doctrine requires >= {ENGINE_SOURCE_MIN} "
             "(binary + source in every wheel)")
    return names


def check_sdist(path: str) -> None:
    with tarfile.open(path) as tf:
        names = tf.getnames()
    sources = [n for n in names if is_source(n)]
    if len(sources) < ENGINE_SOURCE_MIN:
        fail(f"{os.path.basename(path)}: only {len(sources)} engine source "
             f"files; the sdist must carry the engine source tree")
    if not any(n.endswith(("pyproject.toml", "setup.py")) for n in names):
        fail(f"{os.path.basename(path)}: no pyproject.toml/setup.py build metadata")
    print(f"doctrine OK sdist {os.path.basename(path)}: {len(sources)} engine sources")


def check_universal2(path: str) -> None:
    base = os.path.basename(path)
    if "macosx" not in base:
        return
    if "universal2" not in base:
        fail(f"{base}: a macOS wheel is not universal2")
    z = zipfile.ZipFile(path)
    binaries = [n for n in z.namelist() if n.endswith(BINARY_SUFFIXES)]
    # the first Mach-O binary member (skip Windows-style .pyd if any)
    data = None
    for member in binaries:
        blob = z.read(member)
        if blob[:4] in FAT_MAGIC:
            data = blob
            break
        if blob[:4] == b"\xcf\xfa\xed\xfe":  # thin 64-bit Mach-O
            fail(f"{base}: {member} is a thin Mach-O, not a universal2 fat binary")
    if data is None:
        fail(f"{base}: no Mach-O binary member found")
    nfat = struct.unpack(">I", data[4:8])[0]
    archs = {struct.unpack(">i", data[8 + 20 * i:12 + 20 * i])[0] for i in range(nfat)}
    if not set(FAT_ARCHS) <= archs:
        fail(f"{base}: Mach-O slices {sorted(FAT_ARCHS[a] for a in archs & set(FAT_ARCHS))} "
             "do not carry both x86_64 and arm64")
    print(f"universal2 OK {base}: fat Mach-O x86_64+arm64")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifacts-dir", required=True)
    ap.add_argument("--platforms", required=True, help="JSON list of required platform tokens")
    ap.add_argument("--free-threaded", required=True, help="JSON list of free-threaded platform tokens")
    ap.add_argument("--free-threaded-minor", default="false", help="e.g. 3.14 or false")
    ap.add_argument("--minors", required=True, help="JSON list of cpXY minors (versioned abi)")
    ap.add_argument("--versioned-minors", default="[]",
                    help="JSON list of cpXY minors built as cpXY-cpXY wheels "
                         "alongside the abi3 baseline (abi3 only)")
    ap.add_argument("--abi", required=True, choices=["abi3", "versioned"])
    ap.add_argument("--universal2", default="false")
    args = ap.parse_args(argv[1:])

    platforms = json.loads(args.platforms)
    free_threaded = json.loads(args.free_threaded)
    minors = json.loads(args.minors)
    versioned_minors = json.loads(args.versioned_minors)
    if not isinstance(versioned_minors, list):
        fail("--versioned-minors must be a JSON list")
    for m in versioned_minors:
        if not isinstance(m, str) or not re.fullmatch(r"cp\d+", m):
            fail(f"--versioned-minors entry {m!r} is not a cpXY token")
    if versioned_minors and args.abi != "abi3":
        fail("--versioned-minors is only valid with --abi abi3")

    wheels = sorted(glob.glob(os.path.join(args.artifacts_dir, "*.whl")))
    sdists = sorted(glob.glob(os.path.join(args.artifacts_dir, "*.tar.gz")))
    if not wheels:
        fail(f"no wheel artifacts in {args.artifacts_dir}")
    if len(sdists) != 1:
        fail(f"the publish set must carry exactly one sdist (both halves, teptris-py#172): "
             f"found {len(sdists)}")

    print(f"artifacts: {len(wheels)} wheels + {len(sdists)} sdist")
    for w in wheels:
        check_wheel(w)
    check_sdist(sdists[0])

    names = [os.path.basename(w) for w in wheels]
    for tok in platforms:
        if not any(tok in n for n in names):
            fail(f"platform completeness: no wheel carries the SSOT platform token {tok!r} — "
                 f"a build leg dropped silently (have: {names})")

    if args.abi == "abi3":
        allowed_ver = set(versioned_minors)
        for n in names:
            ft = re.search(r"cp\d+t-", n) is not None
            if ft or "-abi3-" in n:
                continue
            m = re.search(r"-(cp\d+)-(cp\d+)-", n)
            if (m and m.group(1) == m.group(2) and
                    m.group(1) in allowed_ver):
                continue
            fail(f"{n}: abi3 policy violated (wheel is neither -abi3-, "
                 "free-threaded, nor a declared versioned cpXY-cpXY wheel)")
        # the abi3 baseline must still exist for every platform token
        for tok in platforms:
            if not any(tok in n and "-abi3-" in n for n in names):
                fail(f"abi3 baseline completeness: no -abi3- wheel for "
                     f"platform token {tok!r}")
        # supplementary versioned wheels: every declared minor must
        # cover every platform token as cpXY-cpXY
        for minor in versioned_minors:
            tag = f"-{minor}-{minor}-"
            for tok in platforms:
                if not any(tok in n and tag in n for n in names):
                    fail(f"versioned completeness: no {minor}-{minor} wheel "
                         f"for platform token {tok!r}")

    if args.free_threaded_minor and args.free_threaded_minor != "false":
        a, b = args.free_threaded_minor.split(".")
        ft_tag = f"cp{int(a)}{int(b)}t"
        for tok in free_threaded:
            if not any(tok in n and ft_tag in n for n in names):
                fail(f"free-threaded completeness: no {ft_tag} wheel for platform token {tok!r}")

    for minor in minors:
        if not any(f"-{minor}-" in n or f"-{minor}t-" in n for n in names):
            fail(f"versioned completeness: no wheel for declared minor {minor}")

    if args.universal2 == "true":
        mac = [w for w in wheels if "macosx" in os.path.basename(w)]
        if not mac:
            fail("no macOS wheel found (SSOT declares macosx_universal2)")
        for w in mac:
            check_universal2(w)

    print(f"artifacts gate OK: doctrine + completeness ({len(platforms)} platforms, "
          f"abi={args.abi}, {len(wheels)} wheels + sdist"
          + (f", versioned_minors={','.join(versioned_minors)}"
             if versioned_minors else "") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
