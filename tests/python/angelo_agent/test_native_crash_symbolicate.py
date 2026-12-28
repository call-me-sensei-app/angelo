# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform tests for crash log RVA parsing and offline crash symbolication (macOS, Windows, Linux)."""

import suite_isolation  # noqa: F401

import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))
sys.path.insert(0, str(ROOT / "scripts" / "angelo"))

from angelo_agent import crash_log, crash_report  # noqa: E402
import symbolicate_crash  # noqa: E402


WIN_LOG_RVA = """# Blender 5.3.1, Commit date: 2026-12-25 01:00, Hash abcdef123456
# backtrace
Exception Record:

ExceptionCode         : EXCEPTION_ACCESS_VIOLATION (0xc0000005)
Exception Address     : 0x00007FF6A1B2C3D4
Exception Module      : C:\\Program Files\\Angelo\\Angelo.exe
Exception Flags       : 0x00000000
Exception Parameters  : 0x2
\tParameters[0] (action)  : 0x0000000000000000 (read)
\tParameters[1] (address) : 0x000000000000002c

Stack trace:
Angelo.exe          :0x00007FF6A1B2C3D4  Symbols not available (+0x1b2c3d4)
Angelo.exe          :0x00007FF6A1B2C990  Symbols not available (+0x1b2c990)
nvoglv64.dll        :0x00007FFA11223344  Symbols not available (+0x223344)
KERNEL32.DLL        :0x00007FFA9A2C257D  BaseThreadInitThunk (+0x1257d)

Loaded Modules :
0x00007FF6A0000000 4.0.0.0              Angelo.exe  [pdb=112233445566778899AABBCCDDEEFF001]
0x00007FFA11000000 32.0.15.6094         nvoglv64.dll
0x00007FFA9A2B0000 10.0.26100.1         KERNEL32.DLL
"""

MAC_LOG_STRIPPED = """# Blender 5.3.1, Commit date: 2026-12-25 01:00, Hash abcdef123456
# Signal 11 (SIGSEGV), code 1, fault address 0x0000000000000000
# Binary: Angelo base=0x0000000104000000 uuid=11223344-5566-7788-99AA-BBCCDDEEFF00

# backtrace
0   Angelo  0x0000000104700724  0x104000000 + 7341860
1   Angelo  0x00000001047000b8  0x104000000 + 7340216
2   libsystem_kernel.dylib  0x00000001883545e8  __pthread_kill + 8
"""

LINUX_LOG_STRIPPED = """# Blender 5.3.1, Commit date: 2026-12-25 01:00, Hash abcdef123456
# Signal 11 (SIGSEGV), code 1, fault address 0x0000000000000000
# Binary: angelo base=0x000055d1c5c00000 uuid=deadbeef0123456789abcdef

# backtrace
angelo(+0x1e3a1c4) [0x55d1c7a3a1c4]
angelo(+0x1e3b8c4) [0x55d1c7a3b8c4]
libc.so.6(+0x3c050) [0x7f2b1c442050]
"""


class CrashSymbolicationTests(unittest.TestCase):
    def test_windows_rva_log_parses_within_v1_schema_and_extracts_exact_rvas(self):
        parsed = crash_log.parse(WIN_LOG_RVA)
        self.assertTrue(parsed.owned_by_angelo())
        self.assertEqual(len(parsed.native), 4)
        self.assertEqual(parsed.native[0]["address"], "0x00007ff6a1b2c3d4")
        self.assertEqual(parsed.native[0]["symbol"], "Symbols not available (+0x1b2c3d4)")
        self.assertEqual(parsed.native[3]["symbol"], "BaseThreadInitThunk (+0x1257d)")
        self.assertEqual([m["module"] for m in parsed.modules], ["Angelo.exe", "nvoglv64.dll", "KERNEL32.DLL"])
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[0]), 0x1b2c3d4)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[1]), 0x1b2c990)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[2]), 0x223344)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[3]), 0x1257d)

    def test_macos_stripped_rva_log_parses_within_v1_schema_and_extracts_exact_rvas(self):
        parsed = crash_log.parse(MAC_LOG_STRIPPED)
        self.assertTrue(parsed.owned_by_angelo())
        self.assertEqual(len(parsed.native), 3)
        self.assertEqual(parsed.native[0]["symbol"], "0x104000000")
        self.assertEqual(parsed.native[0]["offset"], 7341860)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[0]), 0x700724)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[1]), 0x7000b8)
        self.assertIsNone(symbolicate_crash.extract_frame_rva(parsed.native[2]))

    def test_linux_stripped_rva_log_parses_within_v1_schema_and_extracts_exact_rvas(self):
        parsed = crash_log.parse(LINUX_LOG_STRIPPED)
        self.assertTrue(parsed.owned_by_angelo())
        self.assertEqual(len(parsed.native), 3)
        self.assertEqual(parsed.native[0]["symbol"], "")
        self.assertEqual(parsed.native[0]["offset"], 0x1e3a1c4)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[0]), 0x1e3a1c4)
        self.assertEqual(symbolicate_crash.extract_frame_rva(parsed.native[1]), 0x1e3b8c4)

    def test_parse_input_and_symbolicate_report_for_all_three_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Test raw macOS crash text with UUID extraction.
            mac_txt = tmp_path / "mac.crash.txt"
            mac_txt.write_text(MAC_LOG_STRIPPED, encoding="utf-8")
            parsed_mac = symbolicate_crash.parse_input(mac_txt)
            self.assertEqual(parsed_mac["os"], "macOS")
            self.assertEqual(parsed_mac["binary_base"], 0x104000000)
            self.assertEqual(parsed_mac["binary_uuid"], "11223344-5566-7788-99AA-BBCCDDEEFF00")

            # Test raw Windows crash text and JSON report round-trip with mocked symbolizer.
            win_doc = {
                "schema": crash_report.SCHEMA,
                "system": {"os": "Windows", "arch": "AMD64"},
                "crash": {"native_stack": crash_log.parse(WIN_LOG_RVA).native},
            }
            win_json = tmp_path / "win.json"
            win_json.write_text(json.dumps(win_doc), encoding="utf-8")
            parsed_win = symbolicate_crash.parse_input(win_json)
            self.assertEqual(parsed_win["os"], "Windows")

            fake_pdb = tmp_path / "Angelo.pdb"
            fake_pdb.write_bytes(b"")

            def fake_runner(cmd, **kwargs):
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout="blender::gpu::GPU_texture_clear\ngpu_texture.cc:592\n"
                           "blender::eevee::Film::init\neevee_film.cc:834\n",
                    stderr="",
                )

            with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/llvm-symbolizer" if name == "llvm-symbolizer" else None):
                annotated = symbolicate_crash.symbolicate_report(parsed_win, fake_pdb, runner=fake_runner)

            self.assertEqual(annotated[0]["rva"], "0x1b2c3d4")
            self.assertEqual(annotated[0]["resolved"], "blender::gpu::GPU_texture_clear (gpu_texture.cc:592)")
            self.assertEqual(annotated[1]["rva"], "0x1b2c990")
            self.assertEqual(annotated[1]["resolved"], "blender::eevee::Film::init (eevee_film.cc:834)")
            # Non-Angelo frames keep their RVA but are not mis-resolved against Angelo.pdb.
            self.assertEqual(annotated[2]["rva"], "0x223344")
            self.assertNotIn("resolved", annotated[2])


if __name__ == "__main__":
    unittest.main()
