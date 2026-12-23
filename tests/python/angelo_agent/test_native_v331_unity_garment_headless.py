# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v3.3.1 regression tests: Unity/Mixamo/VRM/Biped rig orientation, modular framing, T-pose pattern placement,
mm-scale matrix admission, all-format headless import/export, and compact MCP exposure (NO_NUMPY_OK where applicable).
"""

import suite_isolation  # noqa: F401

import json
import math
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_signature_card,
    cloth_refit_frame,
    cloth_refit_orient,
    cloth_refit_state,
    external_background,
    external_background_paths,
    external_mcp_hidden,
    external_mcp_tools,
    garment_pattern_placement,
    tier0_surface,
    worker_export,
    worker_import,
)


def _mixamo_bones_plus_y():
    """Minimal +Y-facing Mixamo skeleton (left arm at -X, right arm at +X, z=[0..1.72])."""
    return [
        {"name": "mixamorig:Hips", "head": (0.0, 0.0, 0.90), "tail": (0.0, 0.0, 1.02), "parent": None, "deform": True},
        {"name": "mixamorig:Spine", "head": (0.0, 0.0, 1.02), "tail": (0.0, 0.0, 1.18), "parent": "mixamorig:Hips", "deform": True},
        {"name": "mixamorig:Spine2", "head": (0.0, 0.0, 1.18), "tail": (0.0, 0.0, 1.40), "parent": "mixamorig:Spine", "deform": True},
        {"name": "mixamorig:Neck", "head": (0.0, 0.0, 1.44), "tail": (0.0, 0.0, 1.54), "parent": "mixamorig:Spine2", "deform": True},
        {"name": "mixamorig:Head", "head": (0.0, 0.0, 1.54), "tail": (0.0, 0.0, 1.72), "parent": "mixamorig:Neck", "deform": True},
        {"name": "mixamorig:LeftShoulder", "head": (-0.04, 0.0, 1.41), "tail": (-0.17, 0.0, 1.41), "parent": "mixamorig:Spine2", "deform": True},
        {"name": "mixamorig:LeftArm", "head": (-0.17, 0.0, 1.41), "tail": (-0.45, 0.0, 1.41), "parent": "mixamorig:LeftShoulder", "deform": True},
        {"name": "mixamorig:LeftForeArm", "head": (-0.45, 0.0, 1.41), "tail": (-0.70, 0.0, 1.41), "parent": "mixamorig:LeftArm", "deform": True},
        {"name": "mixamorig:RightShoulder", "head": (0.04, 0.0, 1.41), "tail": (0.17, 0.0, 1.41), "parent": "mixamorig:Spine2", "deform": True},
        {"name": "mixamorig:RightArm", "head": (0.17, 0.0, 1.41), "tail": (0.45, 0.0, 1.41), "parent": "mixamorig:RightShoulder", "deform": True},
        {"name": "mixamorig:RightForeArm", "head": (0.45, 0.0, 1.41), "tail": (0.70, 0.0, 1.41), "parent": "mixamorig:RightArm", "deform": True},
        {"name": "mixamorig:LeftUpLeg", "head": (-0.10, 0.0, 0.88), "tail": (-0.10, 0.0, 0.45), "parent": "mixamorig:Hips", "deform": True},
        {"name": "mixamorig:LeftLeg", "head": (-0.10, 0.0, 0.45), "tail": (-0.10, 0.0, 0.05), "parent": "mixamorig:LeftUpLeg", "deform": True},
        {"name": "mixamorig:RightUpLeg", "head": (0.10, 0.0, 0.88), "tail": (0.10, 0.0, 0.45), "parent": "mixamorig:Hips", "deform": True},
        {"name": "mixamorig:RightLeg", "head": (0.10, 0.0, 0.45), "tail": (0.10, 0.0, 0.05), "parent": "mixamorig:RightUpLeg", "deform": True},
    ]


class UnityRigOrientationAndFramingTests(unittest.TestCase):
    def test_universal_bone_side_detection(self):
        cases = {
            "mixamorig:LeftArm": ("L", "arm"),
            "mixamorig:RightArm": ("R", "arm"),
            "LeftUpperArm": ("L", "upperarm"),
            "RightUpperArm": ("R", "upperarm"),
            "LeftShoulder": ("L", "shoulder"),
            "RightShoulder": ("R", "shoulder"),
            "ShoulderLeft": ("L", "shoulder"),
            "ShoulderRight": ("R", "shoulder"),
            "J_Bip_L_UpperArm": ("L", "jbipupperarm"),
            "J_Bip_R_UpperArm": ("R", "jbipupperarm"),
            "Bip001 L UpperArm": ("L", "bip001upperarm"),
            "Bip001 R UpperArm": ("R", "bip001upperarm"),
            "upperarm_l": ("L", "upperarm"),
            "upperarm_r": ("R", "upperarm"),
            "DEF-upper_arm.L": ("L", "defupperarm"),
            "Spine2": ("", ""),
            "Root": ("", ""),
            "LowerLip": ("", ""),
        }
        for name, expected in cases.items():
            with self.subTest(bone=name):
                self.assertEqual(cloth_refit_orient._split_side_base(name), expected)

    def test_modular_torso_mesh_with_full_mixamo_rig_infers_true_orient_and_height(self):
        import numpy as np

        # Torso-only modular cylinder vertices (z=0.85..1.45), no feet, +Y-facing Mixamo rig!
        ang = np.linspace(0, 2 * math.pi, 24, endpoint=False)
        zs = np.linspace(0.85, 1.45, 16)
        verts = np.array([[0.16 * math.cos(a), 0.11 * math.sin(a), z] for z in zs for a in ang], dtype=np.float64)
        bones = _mixamo_bones_plus_y()
        frame = cloth_refit_frame.infer_body_frame(verts, bones)
        self.assertAlmostEqual(abs(frame.orient.yaw_deg), 180.0, delta=2.0)
        self.assertGreater(frame.height, 1.55)
        self.assertEqual(frame.bone_roles.get("upper_arm_l"), "mixamorig:LeftArm")
        self.assertEqual(frame.bone_roles.get("upper_arm_r"), "mixamorig:RightArm")
        self.assertAlmostEqual(frame.z_shoulder, 1.41, delta=0.04)
        self.assertAlmostEqual(frame.arm_angle_l, 0.0, delta=0.05)

    def test_pattern_placement_respects_tpose_arm_angle(self):
        import numpy as np

        ang = np.linspace(0, 2 * math.pi, 24, endpoint=False)
        zs = np.linspace(0.0, 1.72, 24)
        verts = np.array([[0.16 * math.cos(a), 0.11 * math.sin(a), z] for z in zs for a in ang], dtype=np.float64)
        frame = cloth_refit_frame.infer_body_frame(verts, _mixamo_bones_plus_y())
        pts_2d = np.array([[u, v] for v in np.linspace(0.0, 0.50, 8) for u in np.linspace(-0.14, 0.14, 8)], dtype=np.float64)
        placed = garment_pattern_placement.place_panel_3d(pts_2d, {"placement": "ARM_L"}, frame)
        # In T-pose (arm_angle=0), sleeve center Z stays near shoulder height (not dropping 25cm like A-pose).
        self.assertAlmostEqual(float(placed[:, 2].mean()), frame.z_shoulder, delta=0.06)
        self.assertGreater(float(placed[:, 0].max()), frame.shoulder_half_x + 0.18)

    def test_scale_aware_invertible_matrix_accepts_mm_rig_and_rejects_zero_scale(self):
        class _Mat3:
            def __init__(self, rows):
                self._r = rows

            def __iter__(self):
                return iter(self._r)

            def __getitem__(self, idx):
                return self._r[idx]

            def to_3x3(self):
                return self

            def determinant(self):
                a, b, c = self._r[0]
                d, e, f = self._r[1]
                g, h, i = self._r[2]
                return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)

            def inverted(self):
                det = self.determinant()
                if abs(det) == 0.0:
                    raise ValueError("singular")
                s = 1.0 / (self._r[0][0] or 1.0)
                return _Mat3([[s, 0.0, 0.0], [0.0, s, 0.0], [0.0, 0.0, s]])

        # Valid 0.0005 scale matrix (det = 1.25e-10, previously close to rejection) and 0.001 mm rig (det = 1e-9).
        cloth_refit_state.check_invertible_matrix(_Mat3([[0.001, 0, 0], [0, 0.001, 0], [0, 0, 0.001]]), "mm_rig")
        cloth_refit_state.check_invertible_matrix(_Mat3([[0.0005, 0, 0], [0, 0.0005, 0], [0, 0, 0.0005]]), "sub_mm_rig")
        with self.assertRaises(ValueError):
            cloth_refit_state.check_invertible_matrix(_Mat3([[1, 0, 0], [0, 0, 0], [0, 0, 1]]), "flat_rig")
        with self.assertRaises(ValueError):
            cloth_refit_state.check_invertible_matrix(_Mat3([[float("nan"), 0, 0], [0, 1, 0], [0, 0, 1]]), "nan_rig")


class AllFormatHeadlessImportExportAndCompactMcpTests(unittest.TestCase):
    def test_all_supported_export_formats_resolve_and_confine(self):
        expected = {
            "GLB": ".glb", "GLTF": ".glb", "FBX": ".fbx", "USD": ".usdc", "USDC": ".usdc",
            "USDA": ".usda", "USDZ": ".usdz", "OBJ": ".obj", "ABC": ".abc", "STL": ".stl",
            "PLY": ".ply", "3MF": ".3mf", "DAE": ".dae", "DXF": ".dxf", "X3D": ".x3d",
            "PMX": ".pmx", "STEP": ".step", "IGES": ".iges", "3DM": ".3dm", "BLEND": ".blend",
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for fmt, ext in expected.items():
                with self.subTest(fmt=fmt):
                    out, tgt, resolved_fmt = worker_export.prepare_background_output(root, export_format=fmt)
                    self.assertIsNone(tgt)
                    self.assertEqual(resolved_fmt, fmt)
                    self.assertEqual(out.suffix, ext)
                    self.assertEqual(out.parent, root)

    def test_all_supported_import_formats_and_security_confinement(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            samples = {
                "char.fbx": (b"Kaydara FBX Binary  \x00\x1a\x00", "FBX"),
                "mesh.obj": (b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", "OBJ"),
                "part.stl": (b"solid test\nendsolid test\n", "STL"),
                "scan.ply": (b"ply\nformat ascii 1.0\nend_header\n", "PLY"),
                "scene.usdc": (b"PXR-USDC" + b"\x00" * 32, "USD"),
                "scene.usdz": (b"PK\x03\x04" + b"\x00" * 32, "USD"),
                "anim.abc": (b"\x00" * 32, "ABC"),
                "cad.step": (b"ISO-10303-21;\nEND-ISO-10303-21;\n", "STEP"),
                "cad.iges": (b"                                                                        S      1\n", "IGES"),
                "plan.dxf": (b"0\nSECTION\n0\nEOF\n", "DXF"),
            }
            for fname, (payload, expected_fmt) in samples.items():
                p = root / fname
                p.write_bytes(payload)
                resolved, fmt = worker_import.prepare_background_import(fname, target_dir=root)
                self.assertEqual(resolved, p)
                self.assertEqual(fmt, expected_fmt)

            # Security checks: traversal, URI scheme, symlink, non-blend open hint.
            with self.assertRaises(ValueError):
                worker_import.prepare_background_import("../escape.fbx", target_dir=root)
            with self.assertRaises(ValueError):
                worker_import.prepare_background_import("https://evil.test/a.fbx", target_dir=root)
            if os.name != "nt":
                link = root / "link.fbx"
                link.symlink_to(root / "char.fbx")
                with self.assertRaises(ValueError):
                    worker_import.prepare_background_import(str(link), target_dir=root)
            with self.assertRaises(ValueError) as ctx:
                external_background_paths._check_blend_path(str(root / "char.fbx"), must_exist=False)
            self.assertIn("angelo_import_file", str(ctx.exception))

    def test_background_session_and_hidden_tool_import_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            blend = root / "work.blend"
            blend.write_bytes(b"BLENDER-v300")
            fbx = root / "hero.fbx"
            fbx.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00")

            class _FakeWorker:
                def __init__(self, path, environ=None):
                    self.path = path
                    self.ready = {"layout": {"revision": 1}}
                    self._alive = False

                def start(self):
                    self._alive = True

                def alive(self):
                    return self._alive

                def stop(self):
                    self._alive = False

                def request(self, op, timeout, **kwargs):
                    if op == "vet_source":
                        return {"vetted_in_worker": True}
                    if op == "import_file":
                        return {"import": {
                            "imported_objects": [{"name": "Armature", "type": "ARMATURE", "bones": 21},
                                                 {"name": "Hero_Body", "type": "MESH", "vertices": 1200, "faces": 1100}],
                            "object_count": 2, "total_vertices": 1200, "format": "FBX", "file": "hero.fbx",
                            "stripped_drivers": 0, "saved": str(self.path), "revision": 2,
                        }}
                    return {}

            sess = external_background.BackgroundSession(blend, blend, worker_factory=_FakeWorker)
            sess.open()
            host = types.SimpleNamespace(_background_session=sess, _background_expired=False, state=root, client="claude")
            res = external_mcp_hidden.HiddenTools.hidden_tool(host, "angelo_import_file", {"file": str(fbx)})
            self.assertFalse(res.get("isError"), res)
            self.assertEqual(res["structuredContent"]["object_count"], 2)
            self.assertEqual(res["structuredContent"]["format"], "FBX")

            ro = external_background.BackgroundSession(blend, blend, read_only=True, worker_factory=_FakeWorker)
            ro.open()
            denied = ro.import_file(str(fbx))
            self.assertEqual(denied["code"], "refused")
            sess.close(save_on_close=False)
            ro.close(save_on_close=False)

    def test_compact_mcp_surface_routing_line_caps_and_no_numpy_ok(self):
        compact = external_mcp_tools.app_tools("compact")
        names = {t["name"] for t in compact["tools"]}
        self.assertTrue({"angelo_open_file", "angelo_file_status", "angelo_import_file", "angelo_export_file", "angelo_close_file"} <= names)
        line1 = compact["instructions"].splitlines()[0]
        self.assertLessEqual(len(line1), 250)
        self.assertIn("garment", line1.lower())
        self.assertIn("FBX/GLB", line1)
        card = action_signature_card.render_signature_card(include_mcp=False)
        self.assertIn("garment_pattern_create", card)
        self.assertIn("cloth_refit_avatar", card)
        self.assertIn("asset_import, asset_export", card)

        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.worker_import\n"
            "import angelo_agent.worker_export\n"
            "import angelo_agent.cloth_refit_orient\n"
            "import angelo_agent.cloth_refit_frame\n"
            "import angelo_agent.external_mcp_tools\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

        for mod in (
            "cloth_refit_orient.py", "cloth_refit_frame.py", "garment_pattern_placement.py",
            "garment_pattern_graph_mesh.py", "garment_pattern_graph_ops.py", "garment_clean_polish.py",
            "garment_studio_pipeline.py", "cloth_refit_state.py", "engine_preflight.py",
            "action_context.py", "action_cloth_refit_ops.py", "action_garment_studio_ops.py",
            "worker_import.py", "worker_export.py", "worker_host.py", "worker_direct_client.py",
            "external_background.py", "external_background_paths.py", "external_mcp_hidden.py",
            "external_mcp_hidden_tools.py", "external_mcp_tools.py", "tier0_surface.py",
            "action_signature_card.py", "server_worker_ops.py", "server_worker_session.py",
            "server_codex_spec.py", "server_pool_worker.py", "server_v320_routes.py",
            "server_session.py", "server_gpu_pool.py",
        ):
            p = ADDON_PARENT / "angelo_agent" / mod
            n_lines = len(p.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, 500, f"{mod} has {n_lines} lines (> 500)")

    def test_server_option_b_all_format_parity(self):
        from angelo_agent import server_codex_spec, server_v320_routes
        sys.path.insert(0, str(ROOT / "scripts" / "angelo"))
        import angelo_server_mcp

        expected_exports = set(worker_export.FORMAT_EXTENSIONS)
        codex_export = next(t for t in server_codex_spec.headless_dynamic_tools() if t["name"] == "angelo_export_scene")
        self.assertTrue(expected_exports <= set(codex_export["inputSchema"]["properties"]["export_format"]["enum"]))
        for tool_name in ("angelo_server_run", "angelo_server_session_export"):
            tool = next(t for t in angelo_server_mcp.TOOLS if t["name"] == tool_name)
            self.assertTrue(expected_exports <= set(tool["inputSchema"]["properties"]["export_format"]["enum"]))
        for ext in (".blend", ".fbx", ".glb", ".gltf", ".usdc", ".usdz", ".obj", ".abc", ".stl", ".ply", ".step", ".iges", ".dxf", ".3dm"):
            self.assertIn(ext, angelo_server_mcp._ALLOWED_UPLOAD_EXTS)
            self.assertIn(ext, server_v320_routes._ALLOWED_UPLOAD_EXTS)


if __name__ == "__main__":
    unittest.main()
