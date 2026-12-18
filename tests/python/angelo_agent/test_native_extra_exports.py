# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (no Blender, NO_NUMPY_OK) for Angelo's 3MF, COLLADA, DXF, X3D, and PMX exporters."""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import os
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    extra_exports_3mf,
    extra_exports_dae_xml,
    extra_exports_dxf,
    extra_exports_pmx_bin,
    extra_exports_x3d,
)


class Test3MF(unittest.TestCase):
    def test_write_and_verify_with_materials_and_vertex_colors(self):
        verts = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (5, 5, 10)]
        tris = [(0, 2, 1, 0), (0, 3, 2, 0), (0, 1, 4, 1), (1, 2, 4, 1), (2, 3, 4, 1), (3, 0, 4, 1)]
        vcols = [(1, 0, 0, 1), (0, 1, 0, 1), (0, 0, 1, 1), (1, 1, 0, 1), (1, 1, 1, 1)]
        mats = [{"name": "Red", "color": (0.9, 0.1, 0.1, 1.0)}, {"name": "Blue", "color": (0.1, 0.2, 0.9, 1.0)}]
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "pyramid.3mf")
            extra_exports_3mf.write_3mf_archive(
                out,
                [{"name": "Pyramid", "vertices": verts, "triangles": tris, "vertex_colors": vcols}],
                mats, unit="millimeter", title="Pyramid",
            )
            rb = extra_exports_3mf.verify_3mf_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["stats"]["objects"], 1)
            self.assertEqual(rb["stats"]["triangles"], 6)
            self.assertEqual(rb["stats"]["materials"], 2)
            self.assertEqual(rb["stats"]["unit"], "millimeter")
            with ZipFile(out, "r") as zf:
                xml_txt = zf.read("3D/3dmodel.model").decode("utf-8")
                self.assertIn("m:colorgroup", xml_txt)

    def test_verifier_catches_oob_triangle(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "bad.3mf")
            extra_exports_3mf.write_3mf_archive(
                out, [{"name": "Bad", "vertices": [(0, 0, 0), (1, 0, 0), (0, 1, 0)], "triangles": [(0, 1, 9, -1)]}], [],
            )
            rb = extra_exports_3mf.verify_3mf_file(out)
            self.assertFalse(rb["verified"])
            self.assertIn("3mf_tri_oob", {i["code"] for i in rb["issues"]})

    def test_vertex_color_only_sets_object_pid_and_corner_colors_deduplicate(self):
        verts = [(0, 0, 0), (10, 0, 0), (0, 10, 0)]
        tris = [(0, 1, 2, -1), (0, 0, 1, -1)]  # Second tri is degenerate and must be skipped!
        ccols = [((1, 0, 0, 1), (0, 1, 0, 1), (1, 0, 0, 1)), ((1, 1, 1, 1),) * 3]
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "vcol_only.3mf")
            extra_exports_3mf.write_3mf_archive(
                out, [{"name": "Tri", "vertices": verts, "triangles": tris, "corner_colors": ccols}], [],
            )
            rb = extra_exports_3mf.verify_3mf_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["stats"]["triangles"], 1)
            with ZipFile(out, "r") as zf:
                xml_txt = zf.read("3D/3dmodel.model").decode("utf-8")
                self.assertIn('pid="1" pindex="0"', xml_txt)
                self.assertIn("<m:colorgroup", xml_txt)


class TestCOLLADA(unittest.TestCase):
    def test_build_and_verify_skinned_animated_scene(self):
        ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        scene_data = {
            "up_axis": "Z_UP", "unit_scale": 1.0,
            "images": [{"id": "img_albedo", "name": "albedo", "filename": "albedo.png"}],
            "materials": [{"id": "mat_0", "effect_id": "eff_0", "name": "HeroMat",
                           "diffuse": (0.8, 0.5, 0.3, 1.0), "image_id": "img_albedo"}],
            "geometries": [{
                "id": "geo_0", "name": "Hero",
                "positions": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
                "normals": [(0, 0, 1)] * 3,
                "uvs": [(0, 0), (1, 0), (0, 1)],
                "colors": [(1, 0, 0, 1)] * 3,
                "triangle_groups": [{"material_symbol": "mat_0", "indices": [(0, 0, 0, 0), (1, 1, 1, 1), (2, 2, 2, 2)]}],
            }],
            "controllers": [{
                "id": "ctrl_0", "name": "HeroSkin", "geometry_id": "geo_0", "bind_shape_matrix": ident,
                "joints": ["hips"], "inv_bind_matrices": [ident], "weights": [1.0],
                "vcounts": [1, 1, 1], "vpairs": [0, 0, 0, 0, 0, 0],
            }],
            "animations": [{"id": "anim_hips", "target_node_id": "joint_hips", "times": [0.0, 1.0], "matrices": [ident, ident]}],
            "nodes": [
                {"id": "joint_hips", "name": "hips", "sid": "hips", "type": "JOINT", "matrix": ident, "children": []},
                {"id": "node_hero", "name": "Hero", "type": "NODE", "matrix": ident,
                 "controller_id": "ctrl_0", "skeletons": ["joint_hips"], "material_binds": [("mat_0", "mat_0")], "children": []},
            ],
        }
        raw = extra_exports_dae_xml.build_dae_xml(scene_data)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "hero.dae")
            Path(out).write_bytes(raw)
            rb = extra_exports_dae_xml.verify_dae_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["stats"]["geometries"], 1)
            self.assertEqual(rb["stats"]["controllers"], 1)
            self.assertEqual(rb["stats"]["animations"], 1)
            self.assertEqual(rb["stats"]["materials"], 1)
            self.assertIn(b'bind_vertex_input semantic="UVMap"', raw)
        # Non-ASCII / CJK IDs must never collide.
        alloc = extra_exports_dae_xml.IdAllocator()
        self.assertNotEqual(alloc.alloc("上半身", "j"), alloc.alloc("下半身", "j"))


class TestDXF(unittest.TestCase):
    def test_3d_and_2d_projection_and_verify(self):
        faces = [("Walls", [(0, 0, 10), (100, 0, 10), (100, 50, 20), (0, 50, 20)])]
        lines = [("Edges", (0, 0, 5), (100, 0, 15))]
        polys = [("Profile", True, [(0, 0, 3), (20, 0, 3), (20, 20, 9)])]
        layers = [("Walls", 1), ("Edges", 3), ("Profile", 5)]

        text_3d = extra_exports_dxf.build_dxf_text(faces, lines, polys, layers, units="MILLIMETERS", projection="3D")
        text_2d = extra_exports_dxf.build_dxf_text(faces, lines, polys, layers, units="MILLIMETERS", projection="TOP_XY")
        with tempfile.TemporaryDirectory() as tmp:
            p3 = os.path.join(tmp, "plan3d.dxf")
            p2 = os.path.join(tmp, "plan2d.dxf")
            Path(p3).write_text(text_3d, encoding="utf-8")
            Path(p2).write_text(text_2d, encoding="utf-8")
            r3 = extra_exports_dxf.verify_dxf_file(p3)
            r2 = extra_exports_dxf.verify_dxf_file(p2)
            self.assertTrue(r3["verified"] and r2["verified"])
            self.assertEqual(r3["stats"], {"faces": 1, "lines": 1, "polylines": 1, "layers": 3})
            # In TOP_XY 2D projection, every Z coordinate (group codes 30..33) must be 0, and LTYPE table exists.
            self.assertIn("\nLTYPE\n", text_3d)
            self.assertIn("\n$MEASUREMENT\n", text_3d)
            self.assertEqual(r2["stats"]["faces"], 0)
            self.assertGreaterEqual(r2["stats"]["lines"], 4)
            raw_pairs = text_2d.splitlines()
            for i in range(0, len(raw_pairs), 2):
                if raw_pairs[i].strip() in ("30", "31", "32", "33"):
                    self.assertEqual(float(raw_pairs[i + 1].strip()), 0.0)


class TestX3D(unittest.TestCase):
    def test_build_and_verify_with_vcols_lights_and_viewpoint(self):
        shapes = [{
            "name": "Crystal",
            "material": {"diffuse": (0.2, 0.7, 0.9), "shininess": 0.6, "texture": "crystal.png"},
            "coords": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            "coord_index": [0, 1, 2, -1],
            "normals": [(0, 0, 1)] * 3, "normal_index": [0, 1, 2, -1],
            "uvs": [(0, 0), (1, 0), (0, 1)], "uv_index": [0, 1, 2, -1],
            "colors": [(1, 0, 0), (0, 1, 0), (0, 0, 1)],
        }]
        lights = [
            {"kind": "SUN", "color": (1, 1, 0.9), "intensity": 0.9, "direction": (0, -1, 0)},
            {"kind": "POINT", "color": (1, 0.8, 0.6), "intensity": 0.7, "location": (2, 3, 4)},
        ]
        vps = [{"name": "MainCam", "position": (0, 1.5, 4), "orientation": (0, 1, 0, 0), "fov": 0.785}]
        raw = extra_exports_x3d.build_x3d_xml(shapes, lights=lights, viewpoints=vps)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "scene.x3d")
            Path(out).write_bytes(raw)
            rb = extra_exports_x3d.verify_x3d_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["stats"], {"shapes": 1, "lights": 2, "viewpoints": 1, "vertices": 3})
            # PointLight requires Immersive profile per X3D 3.3 spec.
            self.assertIn(b'profile="Immersive"', raw)


class TestPMX(unittest.TestCase):
    def test_build_and_verify_bdef124_and_morphs(self):
        model = {
            "name": "テストモデル", "name_en": "TestModel",
            "textures": ["tex_skin.png"],
            "vertices": [
                {"pos": (0, 0, 0), "normal": (0, 0, -1), "uv": (0, 0), "weights": [(0, 1.0)]},  # BDEF1
                {"pos": (1, 0, 0), "normal": (0, 0, -1), "uv": (1, 0), "weights": [(0, 0.6), (1, 0.4)]},  # BDEF2
                {"pos": (0, 1, 0), "normal": (0, 0, -1), "uv": (0, 1), "weights": [(0, 0.4), (1, 0.3), (2, 0.2), (0, 0.1)]},  # BDEF4
            ],
            "faces": [0, 1, 2],
            "materials": [{"name": "Body", "diffuse": (0.9, 0.8, 0.75, 1.0), "texture_index": 0, "face_index_count": 3}],
            "bones": [
                {"name": "下半身", "name_en": "lower body", "pos": (0, 10, 0), "parent": -1, "tail": (0, 1, 0)},
                {"name": "上半身", "name_en": "upper body", "pos": (0, 12, 0), "parent": 0, "tail": (0, 2, 0)},
                {"name": "頭", "name_en": "head", "pos": (0, 16, 0), "parent": 1, "tail": (0, 2, 0)},
            ],
            "morphs": [{"name": "まばたき", "name_en": "blink", "offsets": [(2, 0.0, -0.2, 0.0)]}],
        }
        raw = extra_exports_pmx_bin.build_pmx_bytes(model)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "model.pmx")
            Path(out).write_bytes(raw)
            rb = extra_exports_pmx_bin.verify_pmx_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["stats"], {"vertices": 3, "triangles": 1, "materials": 1, "bones": 3, "morphs": 1})

    def test_verifier_catches_material_face_mismatch(self):
        model = {
            "name": "Bad", "vertices": [{"pos": (0, 0, 0), "normal": (0, 1, 0), "uv": (0, 0)} for _ in range(3)],
            "faces": [0, 1, 2],
            "materials": [{"name": "M", "diffuse": (1, 1, 1, 1), "face_index_count": 6}],
            "bones": [{"name": "センター", "pos": (0, 0, 0), "parent": -1}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "bad.pmx")
            Path(out).write_bytes(extra_exports_pmx_bin.build_pmx_bytes(model))
            rb = extra_exports_pmx_bin.verify_pmx_file(out)
            self.assertFalse(rb["verified"])
            self.assertIn("pmx_mat_faces", {i["code"] for i in rb["issues"]})

    def test_morph_panel_word_boundaries_and_trailing_eof_check(self):
        self.assertEqual(extra_exports_pmx_bin._morph_panel("cheekPuff"), 4)
        self.assertEqual(extra_exports_pmx_bin._morph_panel("noseSneerLeft"), 4)
        self.assertEqual(extra_exports_pmx_bin._morph_panel("ee"), 3)
        self.assertEqual(extra_exports_pmx_bin._morph_panel("eyeBlinkLeft"), 2)
        self.assertEqual(extra_exports_pmx_bin._morph_panel("browInnerUp"), 1)
        model = {
            "name": "EOFTest", "vertices": [{"pos": (0, 0, 0), "normal": (0, 1, 0), "uv": (0, 0)} for _ in range(3)],
            "faces": [0, 1, 2],
            "materials": [{"name": "M", "diffuse": (1, 1, 1, 1), "face_index_count": 3}],
            "bones": [{"name": "センター", "pos": (0, 0, 0), "parent": -1}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "trailing.pmx")
            Path(out).write_bytes(extra_exports_pmx_bin.build_pmx_bytes(model) + b"\x00\x01")
            rb = extra_exports_pmx_bin.verify_pmx_file(out)
            self.assertFalse(rb["verified"])
            self.assertIn("pmx_trailing_bytes", {i["code"] for i in rb["issues"]})


if __name__ == "__main__":
    unittest.main()
