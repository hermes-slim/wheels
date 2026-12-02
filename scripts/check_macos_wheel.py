#!/usr/bin/env python3
"""Verify Mach-O extensions inside a macOS wheel without macOS tools (stdlib only).

Checks every `.so` / `.dylib` inside a wheel:
  - 64-bit Mach-O matching the expected CPU architecture (`x86_64` or `arm64`)
  - `LC_BUILD_VERSION` (or `LC_VERSION_MIN_MACOSX`) minos equals `--minos` (default `11.0`)
  - every `LC_LOAD_DYLIB` / `LC_LOAD_WEAK_DYLIB` / `LC_REEXPORT_DYLIB` starts with
    `/usr/lib/` or `/System/` (no Homebrew / OpenSSL / absolute host dylib leaks)
"""

from __future__ import annotations

import argparse
import struct
import sys
import zipfile
from pathlib import Path

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPES = {
    "x86_64": 0x01000007,
    "arm64": 0x0100000C,
}
LC_LOAD_DYLIB = 0xC
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_REEXPORT_DYLIB = 0x8000001F
LC_VERSION_MIN_MACOSX = 0x24
LC_BUILD_VERSION = 0x32
DYLIB_COMMANDS = {LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB}
ALLOWED_DYLIB_PREFIXES = ("/usr/lib/", "/System/")


def _decode_version(packed: int) -> tuple[int, int, int]:
    return ((packed >> 16) & 0xFFFF, (packed >> 8) & 0xFF, packed & 0xFF)


def _parse_minos(spec: str) -> tuple[int, int]:
    parts = [int(p) for p in spec.strip().split(".")]
    return (parts[0], parts[1] if len(parts) > 1 else 0)


def parse_macho_64(data: bytes) -> dict[str, object]:
    if len(data) < 32:
        raise ValueError("Mach-O binary is too small")
    magic, cputype, _cpusubtype, _filetype, ncmds, sizeofcmds, _flags, _reserved = struct.unpack_from(
        "<IiiIIIII", data, 0
    )
    if magic != MH_MAGIC_64:
        raise ValueError(f"not a 64-bit little-endian Mach-O (magic=0x{magic:08x})")
    offset = 32
    end = 32 + sizeofcmds
    if end > len(data):
        raise ValueError("Mach-O load commands exceed file size")
    dylibs: list[str] = []
    minos: tuple[int, int, int] | None = None
    for _ in range(ncmds):
        if offset + 8 > end:
            raise ValueError("truncated Mach-O load command header")
        cmd, cmdsize = struct.unpack_from("<II", data, offset)
        if cmdsize < 8 or offset + cmdsize > end:
            raise ValueError(f"invalid Mach-O load command size {cmdsize}")
        if cmd in DYLIB_COMMANDS:
            if cmdsize < 24:
                raise ValueError("truncated LC_LOAD_DYLIB command")
            str_off = struct.unpack_from("<I", data, offset + 8)[0]
            raw = data[offset + str_off : offset + cmdsize]
            dylibs.append(raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace"))
        elif cmd == LC_BUILD_VERSION and cmdsize >= 24:
            _platform, raw_minos, _sdk, _ntools = struct.unpack_from("<IIII", data, offset + 8)
            minos = _decode_version(raw_minos)
        elif cmd == LC_VERSION_MIN_MACOSX and cmdsize >= 16 and minos is None:
            raw_minos, _sdk = struct.unpack_from("<II", data, offset + 8)
            minos = _decode_version(raw_minos)
        offset += cmdsize
    return {"cputype": cputype, "dylibs": dylibs, "minos": minos}


def verify_macho_bytes(data: bytes, arch: str, expected_minos: str = "11.0", name: str = "<binary>") -> dict[str, object]:
    if arch not in CPU_TYPES:
        raise ValueError(f"unsupported arch: {arch}")
    info = parse_macho_64(data)
    if info["cputype"] != CPU_TYPES[arch]:
        raise ValueError(
            f"{name}: expected cputype 0x{CPU_TYPES[arch]:x} ({arch}), got 0x{info['cputype']:x}"
        )
    minos = info["minos"]
    want = _parse_minos(expected_minos)
    if minos is None or minos[:2] != want:
        raise ValueError(f"{name}: expected minos {expected_minos}, got {minos}")
    bad = [d for d in info["dylibs"] if not d.startswith(ALLOWED_DYLIB_PREFIXES)]
    if bad:
        raise ValueError(f"{name}: links non-system dylibs: {bad}")
    return info


def verify_wheel(wheel_path: Path, arch: str = "x86_64", expected_minos: str = "11.0") -> list[tuple[str, dict[str, object]]]:
    checked: list[tuple[str, dict[str, object]]] = []
    with zipfile.ZipFile(wheel_path) as zf:
        for member in zf.namelist():
            if member.endswith((".so", ".dylib")):
                info = verify_macho_bytes(zf.read(member), arch=arch, expected_minos=expected_minos, name=member)
                checked.append((member, info))
    if not checked:
        raise ValueError(f"{wheel_path}: no .so or .dylib extensions found inside wheel")
    return checked


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("wheel", type=Path, help="Path to the .whl file to inspect")
    ap.add_argument("--arch", default="x86_64", choices=sorted(CPU_TYPES))
    ap.add_argument("--minos", default="11.0")
    args = ap.parse_args(argv)
    try:
        results = verify_wheel(args.wheel, arch=args.arch, expected_minos=args.minos)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for name, info in results:
        print(f"OK {name}: arch={args.arch} minos={info['minos']} dylibs={info['dylibs']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
