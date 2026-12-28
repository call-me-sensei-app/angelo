# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unit tests for Angelo v4.0.0 release crash, ABI, and stdlib packaging fixes."""

import ctypes
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_ANGELO = ROOT / "scripts/angelo"
if str(SCRIPTS_ANGELO) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ANGELO))

import release_checks  # noqa: E402
from angelo_agent import deformable_multilayer_bridge as ml_bridge  # noqa: E402
from angelo_agent.deformable_bvh_bridge import NativeBvh  # noqa: E402


class PythonStdlibReleaseCheckTests(unittest.TestCase):
    def test_bundled_python_executable_paths_across_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mac_py = root / "Angelo.app/Contents/Resources/5.3/python/bin/python3.13"
            mac_py.parent.mkdir(parents=True)
            mac_py.write_text("", encoding="utf-8")
            mac_py.chmod(0o755)
            self.assertEqual(release_checks.bundled_python_executable(root / "Angelo.app", "macos"), mac_py)

            lin_py = root / "linux_install/5.3/python/bin/python3.13"
            lin_py.parent.mkdir(parents=True)
            lin_py.write_text("", encoding="utf-8")
            lin_py.chmod(0o755)
            self.assertEqual(release_checks.bundled_python_executable(root / "linux_install", "linux"), lin_py)

            win_py = root / "win_install/5.3/python/bin/python.exe"
            win_py.parent.mkdir(parents=True)
            win_py.write_text("", encoding="utf-8")
            self.assertEqual(release_checks.bundled_python_executable(root / "win_install", "windows"), win_py)

    def test_python_stdlib_problems_reports_missing_executable_and_failed_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            problems = release_checks.python_stdlib_problems(root, "linux")
            self.assertEqual(len(problems), 1)
            self.assertIn("lacks a bundled Python executable", problems[0])

            py = root / "5.3/python/bin/python3.13"
            py.parent.mkdir(parents=True)
            py.write_text("", encoding="utf-8")
            py.chmod(0o755)
            ok_run = lambda cmd, **_kw: SimpleNamespace(returncode=0, stdout="", stderr="")
            self.assertEqual(release_checks.python_stdlib_problems(root, "linux", runner=ok_run), [])

            fail_run = lambda cmd, **_kw: SimpleNamespace(
                returncode=1, stdout="", stderr="ModuleNotFoundError: No module named '_lzma'"
            )
            bad = release_checks.python_stdlib_problems(root, "linux", runner=fail_run)
            self.assertEqual(len(bad), 1)
            self.assertIn("_lzma", bad[0])


class MultilayerAbiTests(unittest.TestCase):
    def test_desc_keeps_v2_layout_without_bend_alpha_field(self):
        field_names = [name for name, _ in ml_bridge._CMultilayerDesc._fields_]
        self.assertNotIn("bend_alpha", field_names)
        self.assertEqual(field_names[-1], "backend_pref")

    def _dummy_layer_state(self, np, custom_bend=True):
        layer = SimpleNamespace(layer_order=0, seam_stiffness=0.95)
        st = {
            "layer": layer,
            "x": np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64),
            "inv_mass": np.array([1.0, 1.0, 1.0], dtype=np.float64),
            "pin_w": np.array([0.0, 0.0, 0.0], dtype=np.float64),
            "cmask": np.array([1, 1, 1], dtype=np.uint8),
            "cloth_edges": np.array([[0, 1], [1, 2], [2, 0]], dtype=np.int32),
            "rest_lens": np.array([1.0, 1.414, 1.0], dtype=np.float64),
            "bend_pairs": np.array([[0, 2]], dtype=np.int32),
            "bend_lens": np.array([1.0], dtype=np.float64),
            "seam_pairs": np.zeros((0, 2), dtype=np.int32),
            "seam_lens": np.zeros(0, dtype=np.float64),
            "cloth_tris": np.array([[0, 1, 2]], dtype=np.int32),
            "clearance_m": 0.002,
            "phys": {
                "stretch_compliance": 0.001,
                "bend_compliance": 0.01,
                "thickness_m": 0.001,
                "damping": 0.05,
                "friction_skin": 0.3,
                "friction_cloth": 0.2,
                "area_density_kg_m2": 0.2,
                "stiffness": 0.8,
                "bend_stiffness": 0.5,
            },
        }
        if custom_bend:
            st["bend_alpha"] = np.array([0.123], dtype=np.float32)
        return st

    def _dummy_bvh(self):
        import threading

        bvh = NativeBvh.__new__(NativeBvh)
        bvh._lock = threading.Lock()
        bvh._lib = None
        bvh._handle = ctypes.c_void_p(0x1234)
        return bvh

    def test_prefers_v3_passing_bend_alpha_and_falls_back_to_v2(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed in host test Python")

        calls = []

        class FakeLibV3:
            def angelo_def_multilayer_solve(self, *args):
                raise AssertionError("should prefer v3")

            def angelo_def_multilayer_solve_stateful_v3(
                self, desc_p, init_vel, bend_alpha, out_pos, out_vel, res_p, prism_p
            ):
                calls.append(("v3", bool(bend_alpha)))
                out_pos[0] = 0.5
                return 0

        with patch.object(ml_bridge, "_load_ml_lib", return_value=FakeLibV3()):
            slices, stats = ml_bridge.solve_multilayer_native([self._dummy_layer_state(np, True)], self._dummy_bvh())
        self.assertEqual(calls, [("v3", True)])
        self.assertIn("prism", stats)
        self.assertEqual(len(slices), 1)

        calls.clear()

        class FakeLibV2Only:
            def angelo_def_multilayer_solve(self, *args):
                raise AssertionError("should use v2")

            def angelo_def_multilayer_solve_stateful_v2(self, desc_p, init_vel, out_pos, out_vel, res_p, prism_p):
                calls.append(("v2",))
                return 0

        with patch.object(ml_bridge, "_load_ml_lib", return_value=FakeLibV2Only()):
            slices, stats = ml_bridge.solve_multilayer_native([self._dummy_layer_state(np, True)], self._dummy_bvh())
        self.assertEqual(calls, [("v2",)])
        self.assertIn("prism", stats)
        self.assertIn("multilayer_bend_alpha_unsupported", stats["fallback_reason"])

    def test_cross_platform_helper_and_manifest_versions_match_identity(self):
        ident = json.loads((ROOT / "scripts/modules/angelo_identity.json").read_text(encoding="utf-8"))
        ver = ident["version"]["label"]
        self.assertEqual(ver, "4.0.0")
        checks = [
            ("intern/angelo_dictate/angelo_dictate_common.hh", f'kHelperVersion = "{ver}"'),
            ("scripts/angelo/macos/angelo_dictate.swift", f'"{ver}"'),
            ("scripts/angelo/macos/angelo_facecam.swift", f'"{ver}"'),
            ("intern/angelo_lite/main.cc", f'kVersion = "{ver}"'),
            ("intern/angelo_lite/angelo_lite_mcp.cc", f'"version", "{ver}"'),
            ("scripts/addons_core/angelo_agent/component_packs_manifest.json", f'"version": "{ver}"'),
        ]
        for rel, needle in checks:
            with self.subTest(file=rel):
                self.assertIn(needle, (ROOT / rel).read_text(encoding="utf-8"))

    def test_bundled_python_executable_skips_python3_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "Contents/Resources/5.3/python/bin"
            bin_dir.mkdir(parents=True)
            cfg = bin_dir / "python3-config"
            py = bin_dir / "python3.13"
            cfg.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            cfg.chmod(0o755)
            py.chmod(0o755)
            found = release_checks.bundled_python_executable(tmp, "macos")
            self.assertEqual(found, py)

    def test_main_filepath_setter_and_dummy_uniform_buffer_present(self):
        bmain_hh = (ROOT / "source/blender/blenkernel/BKE_main.hh").read_text(encoding="utf-8")
        blender_cc = (ROOT / "source/blender/blenkernel/intern/blender.cc").read_text(encoding="utf-8")
        self.assertIn("BKE_main_blendfile_path_set", bmain_hh)
        self.assertIn("new std::mutex()", blender_cc)
        self.assertTrue((ROOT / "source/blender/gpu/dummy/dummy_uniform_buffer.hh").is_file())


if __name__ == "__main__":
    unittest.main()
