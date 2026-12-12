# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Dynamic Wrinkle & Tension Maps (no Blender required).

Covers:
1. Dependency-free NO_NUMPY_OK importability of ``wrinkle_maps_spec``.
2. Typed schema validation, references, work counts, kind notes, learn routes, and cross-field
   refusals for ``wrinkle_tension_maps``.
3. Pure-NumPy tangent basis orthonormalization, flat rest normal encoding, non-zero physics-driven
   XPBD compression buckling fold normals, concave crease AO darkening, 4-channel RGBA regional
   masks (CLOTHING & FACE), vectorized UV barycentric rasterization + island padding, and JSON
   engine manifest generation.
4. ``GarmentStudioCard`` integration for ``wrinkle_maps`` and ``wrinkle_export`` actions.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import (  # noqa: E402
    card_kit as kit,
    garment_studio_card as card_mod,
    kind_notes,
    learn_routes,
    wrinkle_maps_spec as spec,
)
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references,
    estimated_work,
    validate_operation,
    written_references,
)
from test_native_cloth_refit import VIEW  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_GARMENT = "doc:object:shirt_mesh"
OBJ_BODY = "doc:object:body_mesh"
OBJ_ARM = "doc:object:char_rig"


def _make_cylinder_mesh(rings=12, segs=16, radius=0.075, height=0.45):
    verts, uvs, tris, edges = [], [], [], set()
    for iz in range(rings + 1):
        v_t = iz / float(rings)
        z = -0.5 * height + v_t * height
        for iseg in range(segs + 1):
            u_t = iseg / float(segs)
            ang = 2.0 * math.pi * u_t
            verts.append((radius * math.cos(ang), radius * math.sin(ang), z))
            uvs.append((0.05 + 0.90 * u_t, 0.05 + 0.90 * v_t))
    stride = segs + 1
    for iz in range(rings):
        for iseg in range(segs):
            v00 = iz * stride + iseg
            v10 = v00 + 1
            v01 = v00 + stride
            v11 = v01 + 1
            tris.append((v00, v10, v11))
            tris.append((v00, v11, v01))
            for a, b in ((v00, v10), (v10, v11), (v11, v01), (v01, v00)):
                edges.add((min(a, b), max(a, b)))
    return (
        np.asarray(verts, dtype=np.float64),
        np.asarray(uvs, dtype=np.float64),
        np.asarray(tris, dtype=np.int32),
        np.asarray(sorted(edges), dtype=np.int32),
    )


class WrinkleMapsSpecAndSchemaTests(unittest.TestCase):
    def test_bare_import_without_numpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import wrinkle_maps_spec as s; "
            "assert 'wrinkle_tension_maps' in s.WRINKLE_MAPS_SCHEMAS; "
            "m = s.build_wrinkle_pack_manifest('Shirt', target_mode='CLOTHING'); "
            "assert m['region_channels']['R'] == 'shoulder_upper_arm'"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schema_validation_references_notes_routes_and_refusals(self):
        op = validate_operation({
            "kind": "wrinkle_tension_maps",
            "target": OBJ_GARMENT,
            "parameters": {
                "operation": "FULL_PIPELINE",
                "target_mode": "CLOTHING",
                "body_object": OBJ_BODY,
                "armature": OBJ_ARM,
                "resolution": 512,
                "tension_sensitivity": 3.5,
            },
        })
        self.assertEqual(op["parameters"]["operation"], "FULL_PIPELINE")
        self.assertEqual(affected_references(op), (OBJ_GARMENT, OBJ_BODY, OBJ_ARM))
        self.assertEqual(written_references(op), (OBJ_GARMENT,))
        self.assertGreater(estimated_work(op, {"verts": 500, "edges": 1000, "faces": 500})["faces"], 500)
        self.assertTrue(kind_notes.note("wrinkle_tension_maps"))
        self.assertIn("wrinkle_tension_maps", learn_routes.answered())

        # Face mode with explicit shape keys
        op_face = validate_operation({
            "kind": "wrinkle_tension_maps",
            "target": OBJ_GARMENT,
            "parameters": {
                "operation": "FULL_PIPELINE",
                "target_mode": "FACE",
                "compress_shape_key": "Brow_Furrow",
                "stretch_shape_key": "Brow_Raise",
            },
        })
        self.assertEqual(op_face["parameters"]["target_mode"], "FACE")

        bad_ops = [
            {"kind": "wrinkle_tension_maps", "target": OBJ_BODY, "parameters": {"body_object": OBJ_BODY}},
            {"kind": "wrinkle_tension_maps", "target": OBJ_ARM, "parameters": {"armature": OBJ_ARM}},
            {"kind": "wrinkle_tension_maps", "target": OBJ_GARMENT, "parameters": {
                "compress_shape_key": "Same", "stretch_shape_key": "Same",
            }},
            {"kind": "wrinkle_tension_maps", "target": OBJ_GARMENT, "parameters": {"operation": "UNKNOWN"}},
            {"kind": "wrinkle_tension_maps", "target": OBJ_GARMENT, "parameters": {"resolution": 32}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

    def test_garment_card_exposes_wrinkle_actions(self):
        calls = []
        baked = {"count": 0}
        src = SimpleNamespace(
            snapshot=lambda: card_mod.Snapshot(
                body_name="Body", garment_name="Shirt", tri_count=1200,
                has_live_tension=bool(baked["count"]), wrinkle_map_count=baked["count"],
            ),
            apply=lambda act, opts, _host: (calls.append((act, dict(opts))) or (True, "success", "OK", "")),
        )
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        card = card_mod.GarmentStudioCard(src)
        card.act("toggle_wrinkles", None, host)
        plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("wrinkle_maps", plan.hit_actions())
        self.assertNotIn("wrinkle_export", plan.hit_actions())
        card.act("wrinkle_mode", "FACE", host)
        card.act("wrinkle_res", "256", host)
        card.act("wrinkle_maps", None, host)
        self.assertEqual(calls[-1][0], "wrinkle_maps")
        self.assertEqual(calls[-1][1]["wrinkle_mode"], "FACE")
        self.assertEqual(calls[-1][1]["wrinkle_res"], 256)
        baked["count"] = 5
        plan2 = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("wrinkle_export", plan2.hit_actions())


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class WrinkleTensionEngineMathTests(unittest.TestCase):
    def test_tangent_basis_physics_wrinkles_ao_masks_and_rasterizer(self):
        from angelo_agent import wrinkle_tension_engine as eng

        verts, uvs, tris, edges = _make_cylinder_mesh()
        bt, bb, bn = eng.compute_vertex_tangent_basis(verts, uvs, tris)

        # Orthonormality check: T, B, N are unit vectors and mutually orthogonal
        self.assertTrue(np.allclose(np.linalg.norm(bt, axis=1), 1.0, atol=1e-5))
        self.assertTrue(np.allclose(np.linalg.norm(bb, axis=1), 1.0, atol=1e-5))
        self.assertTrue(np.allclose(np.linalg.norm(bn, axis=1), 1.0, atol=1e-5))
        self.assertLess(float(np.max(np.abs(np.einsum("ij,ij->i", bt, bn)))), 1e-5)
        self.assertLess(float(np.max(np.abs(np.einsum("ij,ij->i", bt, bb)))), 1e-5)

        # Rest state encodes to exact flat tangent normal (0.5, 0.5, 1.0)
        rest_rgba, rest_mean_deg, rest_max_deg = eng.encode_tangent_space_normals(verts, tris, bt, bb, bn)
        self.assertLess(rest_mean_deg, 1e-3)
        self.assertLess(rest_max_deg, 1e-2)
        self.assertTrue(np.allclose(rest_rgba[:, :3], np.array([0.5, 0.5, 1.0]), atol=1e-3))

        # Physics XPBD compression generates real non-flat fold normal tilts
        vc, vs = eng.solve_physics_wrinkle_states(verts, edges, tris, fabric_preset="COTTON_POPLIN", sim_steps=16)
        comp_rgba, comp_mean_deg, comp_max_deg = eng.encode_tangent_space_normals(vc, tris, bt, bb, bn)
        _str_rgba, str_mean_deg, _ = eng.encode_tangent_space_normals(vs, tris, bt, bb, bn)
        self.assertGreater(comp_mean_deg, 1.5, "Expected real physical buckling fold tilt")
        self.assertGreater(comp_max_deg, 5.0, "Expected crisp peak/valley fold normal deflection")
        self.assertLess(str_mean_deg, comp_mean_deg)

        # Crease AO darkens concave fold valleys strictly within [0.45, 1.0]
        ao_rgba = eng.compute_wrinkle_crease_ao(vc, edges, tris)
        self.assertGreaterEqual(float(ao_rgba[:, 0].min()), 0.44)
        self.assertLessEqual(float(ao_rgba[:, 0].max()), 1.001)
        self.assertLess(float(ao_rgba[:, 0].min()), 0.95)

        # Regional masks for CLOTHING and FACE stay in [0, 1] and separate regions
        for mode in ("CLOTHING", "FACE", "GENERIC"):
            reg = eng.compute_regional_wrinkle_mask(verts, target_mode=mode)
            self.assertEqual(reg.shape, (len(verts), 4))
            self.assertGreaterEqual(float(reg.min()), 0.0)
            self.assertLessEqual(float(reg.max()), 1.0)
            self.assertGreater(float(reg.std()), 0.05)

        # Vectorized UV rasterizer covers interior texels cleanly with island edge padding
        tex = eng.rasterize_uv_attribute(uvs, tris, comp_rgba, 128, 128, pad_iters=4)
        self.assertEqual(tex.shape, (128, 128, 4))
        self.assertTrue(np.all(np.isfinite(tex)))
        diff_from_flat = float(np.max(np.abs(tex[:, :, :2] - 0.5)))
        self.assertGreater(diff_from_flat, 0.04)


if __name__ == "__main__":
    unittest.main()
