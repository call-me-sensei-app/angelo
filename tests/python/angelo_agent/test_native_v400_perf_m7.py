# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression tests for Angelo v4.0.0 Milestone 7 core performance & parity invariants."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"


class TestMilestone7CorePerfInvariants(unittest.TestCase):
    def test_bmesh_mesh_convert_safe_pod_and_parallel_guards(self):
        src = (ROOT / "source/blender/bmesh/intern/bmesh_mesh_convert.cc").read_text(encoding="utf-8")
        # Zero-length temporary UV pin layer avoids multi-MB allocation per Edit Mode entry.
        self.assertIn("CustomData_add_layer_named(&mesh_ldata, CD_PROP_BOOL, CD_SET_DEFAULT, 0, name);", src)
        # Precomputed POD copy plan preserves non-zero defaults via CustomData_data_set_default_value.
        self.assertIn("bmesh_layer_type_is_trivially_copyable_pod", src)
        self.assertIn("CustomData_data_set_default_value(type, info.default_bytes.data());", src)
        # Separate elem_size from mesh_stride so AttrStorageType::Single (stride=0) never corrupts copies.
        self.assertIn("info.elem_size = CustomData_get_elem_size(&bm_layer);", src)
        self.assertIn("info.mesh_stride = 0;", src)
        # Parallel face/loop POD copy & normal update is gated on is_new && faces.size() >= 4096.
        self.assertIn("const bool parallel_face_post = is_new && (faces.size() >= 4096)", src)
        self.assertIn("threading::parallel_for(tasks_span.index_range()", src)
        # Non-POD types (CD_MDEFORMVERT, CD_MDISPS) must NOT be in the POD memcpy list.
        pod_block = src.split("bmesh_layer_type_is_trivially_copyable_pod", 1)[1].split("}", 1)[0]
        self.assertNotIn("CD_MDEFORMVERT", pod_block)
        self.assertNotIn("CD_MDISPS", pod_block)

    def test_subdiv_mesh_and_eval_fast_paths(self):
        mesh_src = (ROOT / "source/blender/blenkernel/intern/subdiv_mesh.cc").read_text(encoding="utf-8")
        self.assertIn("bool has_vert_interp;", mesh_src)
        self.assertIn("bool has_loop_interp;", mesh_src)
        # Must NOT bypass is_last_enabled in MOD_subsurf.cc (preserves modifier stack semantics).
        mod_src = (ROOT / "source/blender/modifiers/intern/MOD_subsurf.cc").read_text(encoding="utf-8")
        self.assertIn("is_last_enabled", mod_src)
        eval_src = (ROOT / "source/blender/blenkernel/intern/subdiv_eval.cc").read_text(encoding="utf-8")
        self.assertIn("evaluator->eval_output->setVertexData(interleaved.data(), 0, num_verts);", eval_src)

    def test_splat_mesh_native_gn_color_bake_uses_float_color_enum(self):
        src = (ADDON / "splat_mesh.py").read_text(encoding="utf-8")
        self.assertIn("def _bake_nearest_splat_colors_native(", src)
        # Blender 5.3 Geometry Nodes require FLOAT_COLOR (not RGBA) for Named/Sample/Store attribute nodes.
        fn_block = src.split("def _bake_nearest_splat_colors_native(", 1)[1].split("\ndef ", 1)[0]
        self.assertEqual(fn_block.count("data_type = 'FLOAT_COLOR'"), 3)
        self.assertNotIn("data_type = 'RGBA'", fn_block)
        self.assertIn("GeometryNodeSampleNearest", fn_block)
        self.assertIn("GeometryNodeSampleIndex", fn_block)
        self.assertIn("GeometryNodeStoreNamedAttribute", fn_block)


if __name__ == "__main__":
    unittest.main()
