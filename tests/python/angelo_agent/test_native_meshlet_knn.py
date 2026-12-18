# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for native meshlet-knn broadphase headers, CUDA/Metal parity ABI, and MIT notices."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent.deformable_solver_spec import DEFORMABLE_COMPUTE_BACKENDS  # noqa: E402


class MeshletKnnContractTests(unittest.TestCase):
    def test_cuda_and_metal_backends_declared(self):
        self.assertIn("METAL", DEFORMABLE_COMPUTE_BACKENDS)
        self.assertIn("CUDA", DEFORMABLE_COMPUTE_BACKENDS)
        self.assertIn("CPU", DEFORMABLE_COMPUTE_BACKENDS)

    def test_native_headers_and_mit_notices(self):
        base = ROOT / "intern/angelo_deformable"
        for fname in (
            "angelo_deformable_api.h",
            "deformable_internal.h",
            "deformable_meshlet_knn.h",
            "deformable_cpu.cpp",
            "deformable_metal_shaders.h",
            "deformable_metal.mm",
            "deformable_cuda.cu",
            "THIRD_PARTY_NOTICES.md",
        ):
            self.assertTrue((base / fname).is_file(), f"Missing {fname}")
        api_h = (base / "angelo_deformable_api.h").read_text(encoding="utf-8")
        self.assertIn("ANGELO_DEF_BACKEND_CUDA = 4", api_h)
        self.assertIn("angelo_def_detect_pairs_debug", api_h)
        notices = (base / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("LuckyIYI/fast-collision-detection", notices)
        self.assertIn("MIT License", notices)


if __name__ == "__main__":
    unittest.main()
