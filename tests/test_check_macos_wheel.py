from __future__ import annotations

import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_macos_wheel as cmw  # noqa: E402


def _make_macho_64(cputype: int, minos: tuple[int, int, int] | None, dylibs: list[str]) -> bytes:
    cmds = bytearray()
    ncmds = 0
    if minos is not None:
        packed = (minos[0] << 16) | (minos[1] << 8) | minos[2]
        cmds += struct.pack("<IIIIII", cmw.LC_BUILD_VERSION, 24, 1, packed, packed, 0)
        ncmds += 1
    for path in dylibs:
        raw = path.encode("utf-8") + b"\x00"
        pad = (8 - (len(raw) % 8)) % 8
        cmdsize = 24 + len(raw) + pad
        cmds += struct.pack("<IIIIII", cmw.LC_LOAD_DYLIB, cmdsize, 24, 2, 0x10000, 0x10000)
        cmds += raw + (b"\x00" * pad)
        ncmds += 1
    header = struct.pack("<IiiIIIII", cmw.MH_MAGIC_64, cputype, 3, 6, ncmds, len(cmds), 0, 0)
    return header + bytes(cmds)


def _write_wheel(path: Path, macho_bytes: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("cryptography/hazmat/bindings/_rust.abi3.so", macho_bytes)
    return path


class CheckMacosWheelTests(unittest.TestCase):
    def test_accepts_valid_x86_64_minos_11_system_dylibs(self):
        with tempfile.TemporaryDirectory() as td:
            whl = _write_wheel(
                Path(td) / "cryptography-50.0.2-cp314-abi3-macosx_11_0_x86_64.whl",
                _make_macho_64(cmw.CPU_TYPES["x86_64"], (11, 0, 0), ["/usr/lib/libSystem.B.dylib", "/usr/lib/libiconv.2.dylib"]),
            )
            results = cmw.verify_wheel(whl, arch="x86_64", expected_minos="11.0")
            self.assertEqual(len(results), 1)

    def test_rejects_missing_deployment_target_minos_15(self):
        with tempfile.TemporaryDirectory() as td:
            whl = _write_wheel(
                Path(td) / "bad-minos.whl",
                _make_macho_64(cmw.CPU_TYPES["x86_64"], (15, 0, 0), ["/usr/lib/libSystem.B.dylib"]),
            )
            with self.assertRaisesRegex(ValueError, "expected minos 11.0"):
                cmw.verify_wheel(whl, arch="x86_64", expected_minos="11.0")

    def test_rejects_non_system_openssl_dylib(self):
        with tempfile.TemporaryDirectory() as td:
            whl = _write_wheel(
                Path(td) / "bad-dylib.whl",
                _make_macho_64(
                    cmw.CPU_TYPES["x86_64"],
                    (11, 0, 0),
                    ["/usr/lib/libSystem.B.dylib", "/usr/local/opt/openssl@3/lib/libcrypto.3.dylib"],
                ),
            )
            with self.assertRaisesRegex(ValueError, "non-system dylibs"):
                cmw.verify_wheel(whl, arch="x86_64", expected_minos="11.0")


if __name__ == "__main__":
    unittest.main()
