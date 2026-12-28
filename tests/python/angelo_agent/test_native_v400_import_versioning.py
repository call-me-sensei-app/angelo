# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Stream 1: glTF/PMX import fidelity, side-by-side versioning & 3D diff matching."""

import suite_isolation  # noqa: F401

import json
import os
import py_compile
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    asset_import_versioning as imp_ver,
    pmx_format,
    pmx_weld,
    v300_path_guard as path_guard,
    v330_asset_io_ops as io_ops,
    v330_asset_io_spec as io_spec,
    visual_3d_diff as vdiff,
)
from angelo_agent.action_schema_types import _validate  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_native_pmx_format import BONE, TEXTURE, VERTEX, Writer  # noqa: E402


def _make_glb(doc):
    jb = json.dumps(doc).encode("utf-8")
    jb += b" " * (-len(jb) % 4)
    return b"glTF" + struct.pack("<IIII", 2, 12 + 8 + len(jb), len(jb), 0x4E4F534A) + jb


def _make_minimal_pmx(textures=(), num_verts=3):
    w = Writer(encoding=1, sizes=(2, 1, 1, 2, 1, 1), uvs=0, version=2.0)
    w.header()
    w.raw("i", num_verts)
    for i in range(num_verts):
        w.raw("8f", float(i), 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        w.raw("B", 0)
        w.index(BONE, 0)
        w.raw("f", 1.0)
    w.raw("i", 3 if num_verts >= 3 else 0)
    if num_verts >= 3:
        for vi in (0, 1, 2):
            w.index(VERTEX, vi)
    w.raw("i", len(textures))
    for tex in textures:
        w.text(tex)
    w.raw("i", 1)
    w.text("Body"); w.text("Body")
    w.raw("4f", 1.0, 1.0, 1.0, 1.0); w.raw("3f", 0.0, 0.0, 0.0); w.raw("f", 5.0); w.raw("3f", 0.4, 0.4, 0.4)
    w.raw("B", 0x01); w.raw("4f", 0.0, 0.0, 0.0, 1.0); w.raw("f", 1.0)
    w.index(TEXTURE, 0 if textures else -1); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 0)
    w.text("")
    w.raw("i", 3 if num_verts >= 3 else 0)
    w.raw("i", 1)
    w.text("Root"); w.text("Root"); w.raw("3f", 0.0, 0.0, 0.0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0.0, 1.0, 0.0)
    w.raw("i", 0); w.raw("i", 0); w.raw("i", 0); w.raw("i", 0)
    return bytes(w.out)


class _FakeObj:
    def __init__(self, name, obj_type="MESH", parent=None, location=(0.0, 0.0, 0.0)):
        self.name = name
        self.type = obj_type
        self.parent = parent
        self.location = tuple(location)
        self._props = {}

    def __setitem__(self, k, v):
        self._props[k] = v

    def __getitem__(self, k):
        return self._props[k]

    def get(self, k, default=None):
        return self._props.get(k, default)


class _FakeImage:
    def __init__(self, name, uid, filepath="", packed=False, alpha_mode="STRAIGHT", colorspace="sRGB"):
        self.name = name
        self.session_uid = uid
        self.filepath = filepath
        self.filepath_raw = filepath
        self.packed_file = object() if packed else None
        self.alpha_mode = alpha_mode
        self.colorspace_settings = SimpleNamespace(name=colorspace)
        self.use_fake_user = False

    def pack(self):
        self.packed_file = object()

    def unpack(self, method="REMOVE"):
        self.packed_file = None


class TestV400AssetIoSchemasAndPmxConfinement(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.job = self.root / "job"
        self.outside = self.root / "outside"
        self.job.mkdir()
        self.outside.mkdir()
        (self.outside / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    def tearDown(self):
        self._tmp.cleanup()

    def test_asset_import_schema_supports_pmx_prefix_and_offset(self):
        rules = io_spec.v330_asset_io_spec_rules()
        imp = _validate(
            {"path": "chars/miku.pmx", "name_prefix": "v2_", "offset": [1.5, 0.0, 0.0]},
            io_spec.ASSET_IMPORT_SCHEMA, "asset_import",
        )
        self.assertEqual(imp["name_prefix"], "v2_")
        self.assertEqual(imp["offset"], [1.5, 0.0, 0.0])
        op = {"kind": "asset_import", "target": None, "parameters": imp}
        rules["asset_import"](op, op)
        self.assertEqual(op["parameters"]["format"], "PMX")

        # Reserved internal prefix rejected
        bad_pref = _validate({"path": "a.glb", "name_prefix": "__angelo_bad_"}, io_spec.ASSET_IMPORT_SCHEMA, "asset_import")
        with self.assertRaises(RefusalError) as ctx_p:
            rules["asset_import"]({"kind": "asset_import", "target": None, "parameters": bad_pref}, {})
        self.assertEqual(ctx_p.exception.code, "VALIDATION")

        # asset_export still rejects PMX
        with self.assertRaises(RefusalError) as ctx_e:
            io_spec.infer_asset_format("out/miku.pmx", allowed_formats=io_spec.ASSET_EXPORT_FORMATS)
        self.assertEqual(ctx_e.exception.code, "VALIDATION")

    def test_pmx_uri_scan_accepts_confined_textures_and_blocks_escapes(self):
        tex = self.job / "tex"
        tex.mkdir()
        (tex / "Body.PNG").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        good_pmx = self.job / "good.pmx"
        good_pmx.write_bytes(_make_minimal_pmx(textures=("tex\\body.png",)))
        with path_guard.server_confinement(self.job):
            info = io_spec.scan_referenced_uris(good_pmx)
        self.assertEqual(info["format"], "PMX")
        self.assertEqual(len(info["referenced_files"]), 1)

        # Path traversal, absolute path, URL scheme, drive letter, and symlink all blocked with READ_ONLY
        for idx, bad_tex in enumerate((
            "../outside/secret.png",
            "..\\outside\\secret.png",
            "/etc/passwd",
            "https://evil.example/a.png",
            "C:\\Windows\\secret.png",
            "tex\x00.png",
        )):
            bad_pmx = self.job / f"bad_{idx}.pmx"
            bad_pmx.write_bytes(_make_minimal_pmx(textures=(bad_tex,)))
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError, msg=f"Must reject PMX texture {bad_tex!r}") as ctx:
                    io_spec.scan_referenced_uris(bad_pmx)
            self.assertEqual(ctx.exception.code, "READ_ONLY")

        # Exact-case AND case-mismatched symlink blocked
        os.symlink(self.outside / "secret.png", tex / "link_tex.png")
        for idx, ref in enumerate(("tex/link_tex.png", "TEX\\LINK_TEX.PNG")):
            sym_pmx = self.job / f"sym_{idx}.pmx"
            sym_pmx.write_bytes(_make_minimal_pmx(textures=(ref,)))
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError) as ctx:
                    io_spec.scan_referenced_uris(sym_pmx)
            self.assertEqual(ctx.exception.code, "READ_ONLY")

        # Vertex cap & corrupt PMX validation
        big_pmx = self.job / "big.pmx"
        big_pmx.write_bytes(_make_minimal_pmx(num_verts=12))
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_lim:
                io_spec.scan_referenced_uris(big_pmx, max_vertices=5)
        self.assertEqual(c_lim.exception.code, "LIMIT_EXCEEDED")

        corrupt = self.job / "bad.pmx"
        corrupt.write_bytes(b"NOT_PMX_BYTES")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_val:
                io_spec.scan_referenced_uris(corrupt)
        self.assertEqual(c_val.exception.code, "VALIDATION")

    def test_scan_pmx_checks_size_before_reading_and_bounds_read(self):
        good_pmx = self.job / "capped.pmx"
        payload = _make_minimal_pmx()
        good_pmx.write_bytes(payload)
        base_limits = {"binary": len(payload) - 1, "data_uri": 1024, "uris": 16, "max_vertices": 100}

        # 1. stat().st_size > max_pmx refuses with LIMIT_EXCEEDED without opening or reading the file
        with patch("builtins.open", side_effect=AssertionError("must not open oversized PMX")):
            with self.assertRaises(RefusalError) as ctx_stat:
                io_spec._scan_pmx(good_pmx, 0, base_limits)
        self.assertEqual(ctx_stat.exception.code, "LIMIT_EXCEEDED")

        # 2. pmx_format.MAX_BYTES cap is enforced even if limits["binary"] is larger
        with patch.object(pmx_format, "MAX_BYTES", len(payload) - 1):
            with patch("builtins.open", side_effect=AssertionError("must not open PMX above pmx_format.MAX_BYTES")):
                with self.assertRaises(RefusalError) as ctx_pmx_cap:
                    io_spec._scan_pmx(good_pmx, 0, {**base_limits, "binary": 1024 * 1024 * 1024})
        self.assertEqual(ctx_pmx_cap.exception.code, "LIMIT_EXCEEDED")

        # 3. TOCTOU growth between stat() and read(): read is bounded to max_pmx + 1 and refused
        small_cap = 32
        read_args = []

        class _GrowingReader:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, n=-1):
                read_args.append(n)
                return b"X" * (small_cap + 1)

        fake_stat = SimpleNamespace(st_size=16)
        with patch.object(Path, "stat", return_value=fake_stat), patch("builtins.open", return_value=_GrowingReader()):
            with self.assertRaises(RefusalError) as ctx_grow:
                io_spec._scan_pmx(good_pmx, 16, {**base_limits, "binary": small_cap})
        self.assertEqual(ctx_grow.exception.code, "LIMIT_EXCEEDED")
        self.assertEqual(read_args, [small_cap + 1])

    def test_gltf_invoke_importer_passes_disable_bone_shape_and_morph_options(self):
        morph_glb = self.job / "morph.glb"
        morph_glb.write_bytes(_make_glb({
            "asset": {"version": "2.0"},
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "targets": [{"POSITION": 1}]}]}],
        }))
        plain_glb = self.job / "plain.glb"
        plain_glb.write_bytes(_make_glb({
            "asset": {"version": "2.0"},
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        }))
        recorded = []

        class _FakeGltfOp:
            def get_rna_type(self):
                props = {k: object() for k in (
                    "filepath", "import_pack_images", "import_scene_as_collection",
                    "disable_bone_shape", "merge_vertices",
                )}
                return SimpleNamespace(properties=props)

            def __call__(self, **kwargs):
                recorded.append(kwargs)
                return {"FINISHED"}

        fake_bpy = SimpleNamespace(ops=SimpleNamespace(import_scene=SimpleNamespace(gltf=_FakeGltfOp())))
        with patch.object(io_ops, "bpy", fake_bpy):
            io_ops._invoke_importer("GLTF", morph_glb)
            io_ops._invoke_importer("GLTF", plain_glb)
        self.assertTrue(recorded[0]["disable_bone_shape"])
        self.assertTrue(recorded[0]["merge_vertices"])
        self.assertTrue(recorded[1]["disable_bone_shape"])
        self.assertNotIn("merge_vertices", recorded[1])

    def test_v330_asset_io_spec_remains_no_numpy_ok(self):
        code = (
            "import sys\n"
            "for b in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[b] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.v330_asset_io_spec\n"
            "print('SPEC_PURE_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("SPEC_PURE_OK", proc.stdout)


class TestV400VersioningAndLiveImageIsolation(unittest.TestCase):
    def test_versioning_prefix_offset_source_id_and_utf8_truncation(self):
        self.assertEqual(imp_ver.version_label_for("v2_", "/tmp/hero.glb"), "v2")
        self.assertEqual(imp_ver.version_label_for("char-v3-", "/tmp/hero.glb"), "char-v3")
        self.assertEqual(imp_ver.version_label_for("___", "/tmp/hero_final.glb"), "hero_final")
        self.assertEqual(imp_ver.version_label_for(None, "/tmp/hero_v1.glb"), "hero_v1")

        # 63-byte UTF-8 RNA limit respected for long ASCII and multibyte Japanese names
        long_jp = imp_ver.truncate_rna_name("v2_", "初音ミク" * 10)
        self.assertLessEqual(len(long_jp.encode("utf-8")), 63)
        self.assertTrue(long_jp.startswith("v2_"))

        # Second import of Armature/Body (Blender created Armature.001 / Body.001 because v1 occupied names)
        arm = _FakeObj("Armature.001", "ARMATURE", location=(0.0, 0.0, 0.0))
        body = _FakeObj("Body.001", "MESH", parent=arm, location=(0.0, 0.0, 0.0))
        mesh_data = SimpleNamespace(name="Body.001")
        arm_data = SimpleNamespace(name="Armature.001")
        imp_state = {
            "obj_names": {"Armature", "Body"},
            "mesh_names": {"Body"},
            "arm_names": {"Armature"},
        }
        ver = imp_ver.apply_import_versioning(
            [arm, body], {"meshes": [mesh_data], "armatures": [arm_data]},
            imp_state, "v2_", [2.5, 0.0, 0.0], Path("/tmp/char.glb"),
        )
        self.assertEqual(ver, "v2")
        self.assertEqual(arm.name, "v2_Armature")
        self.assertEqual(body.name, "v2_Body")
        self.assertEqual(mesh_data.name, "v2_Body")
        self.assertEqual(arm_data.name, "v2_Armature")
        self.assertEqual(arm["angelo_source_id"], "Armature")
        self.assertEqual(body["angelo_source_id"], "Armature/Body")
        self.assertEqual(body["angelo_version_label"], "v2")
        # Offset moved root only (child stayed at local 0,0,0 -> never double-offset!)
        self.assertEqual(arm.location, (2.5, 0.0, 0.0))
        self.assertEqual(body.location, (0.0, 0.0, 0.0))

    def test_colliding_unpacked_live_image_rebound_without_mutating_live_image(self):
        with tempfile.TemporaryDirectory() as td:
            tex = Path(td).resolve() / "albedo.png"
            tex.write_bytes(b"\x89PNG\r\n\x1a\n")
            live_img = _FakeImage("albedo.png", 10, str(tex), packed=False, alpha_mode="STRAIGHT", colorspace="sRGB")
            loaded_copies = []

            class _FakeImages(list):
                def load(self, fp, check_existing=True):
                    c = _FakeImage("albedo.png.001", 20 + len(loaded_copies), fp, packed=False)
                    loaded_copies.append(c)
                    self.append(c)
                    return c

            images = _FakeImages([live_img])
            fake_bpy = SimpleNamespace(data=SimpleNamespace(images=images))
            existing_imgs = {10: (False, str(tex), str(tex))}
            scan_info = {"referenced_files": [str(tex)]}

            colliding = imp_ver.snapshot_colliding_gltf_images(fake_bpy, scan_info, existing_imgs)
            self.assertIn(10, colliding)

            # Simulate glTF importer attaching live_img and altering its alpha_mode & colorspace
            live_img.alpha_mode = "CHANNEL_PACKED"
            live_img.colorspace_settings.name = "Non-Color"
            tex_node = SimpleNamespace(type="TEX_IMAGE", image=live_img)
            new_mat = SimpleNamespace(node_tree=SimpleNamespace(nodes=[tex_node]))

            fresh = imp_ver.rebind_colliding_gltf_images(fake_bpy, colliding, {"materials": [new_mat], "images": []})
            imp_ver.restore_colliding_gltf_images(colliding)

            # Live image untouched and STILL unpacked!
            self.assertIsNone(live_img.packed_file)
            self.assertEqual(live_img.alpha_mode, "STRAIGHT")
            self.assertEqual(live_img.colorspace_settings.name, "sRGB")
            # New material bound to fresh packed copy with intended Non-Color space!
            self.assertEqual(len(fresh), 1)
            self.assertIs(tex_node.image, fresh[0])
            self.assertIsNotNone(fresh[0].packed_file)
            self.assertEqual(fresh[0].colorspace_settings.name, "Non-Color")


class TestV400Visual3DDiffMatching(unittest.TestCase):
    @staticmethod
    def _snap(objs, mats=None):
        return {"frame": 1, "objects": objs, "materials": mats or {}}

    @staticmethod
    def _mesh(verts, loc=(0, 0, 0), source_id=None, ver_label=None):
        entry = {
            "type": "MESH", "location": list(loc), "rotation_euler": [0, 0, 0], "scale": [1, 1, 1],
            "verts_co": np.asarray(verts, dtype=np.float32), "poly_count": 1, "keyframes": {},
        }
        if source_id is not None:
            entry["angelo_source_id"] = source_id
        if ver_label is not None:
            entry["angelo_version_label"] = ver_label
        return entry

    def test_matches_by_source_id_first_then_version_prefix_and_blender_suffix(self):
        v0 = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        v1 = [[0, 0, 0], [1, 0, 0.2], [0, 1, 0]]

        # 1. angelo_source_id matches arbitrary names & v1_Body vs v2_Body
        sa = self._snap({"v1_Body": self._mesh(v0, source_id="Armature/Body", ver_label="v1")})
        sb = self._snap({"v2_Body": self._mesh(v1, source_id="Armature/Body", ver_label="v2")})
        summary, disps = vdiff.compute_visual_3d_diff(sa, sb)
        self.assertEqual(summary["added_objects"], [])
        self.assertEqual(summary["removed_objects"], [])
        self.assertEqual(summary["matched_objects"], [{"before": "v1_Body", "after": "v2_Body", "match_by": "angelo_source_id"}])
        self.assertAlmostEqual(summary["geometry"][0]["vertices"]["max_disp_m"], 0.2, places=4)
        self.assertEqual(summary["geometry"][0]["object"], "v2_Body")
        self.assertEqual(summary["geometry"][0]["reference_object"], "v1_Body")
        self.assertIn("v2_Body", disps)

        # 2. Fallback without angelo_source_id: v1_Body vs v2_Body AND Body vs Body.001
        sa2 = self._snap({"v1_Head": self._mesh(v0), "Body": self._mesh(v0)})
        sb2 = self._snap({"v2_Head": self._mesh(v1), "Body.001": self._mesh(v1)})
        sum2, disps2 = vdiff.compute_visual_3d_diff(sa2, sb2)
        self.assertEqual(sum2["added_objects"], [])
        self.assertEqual(sum2["removed_objects"], [])
        paired = {(m["before"], m["after"]) for m in sum2["matched_objects"]}
        self.assertEqual(paired, {("v1_Head", "v2_Head"), ("Body", "Body.001")})
        self.assertIn("v2_Head", disps2)
        self.assertIn("Body.001", disps2)

        # 3. Exact match stays exact when Body & Body.001 exist on both sides
        sa3 = self._snap({"Body": self._mesh(v0), "Body.001": self._mesh(v1)})
        sb3 = self._snap({"Body": self._mesh(v0), "Body.001": self._mesh(v1)})
        sum3, _ = vdiff.compute_visual_3d_diff(sa3, sb3)
        self.assertFalse(sum3["has_changes"])
        self.assertEqual({(m["before"], m["after"]) for m in sum3["matched_objects"]}, {("Body", "Body"), ("Body.001", "Body.001")})

        # 4. Anatomical prefixes (r_arm vs l_arm) are NEVER falsely paired
        sa4 = self._snap({"r_arm": self._mesh(v0)})
        sb4 = self._snap({"l_arm": self._mesh(v0)})
        sum4, _ = vdiff.compute_visual_3d_diff(sa4, sb4)
        self.assertEqual(sum4["removed_objects"], ["r_arm"])
        self.assertEqual(sum4["added_objects"], ["l_arm"])

        # 5. Side-by-side offset alignment (ignore_translation=True) isolates shape delta from 2m placement offset
        v_shifted_edit = [[2.0, 0, 0], [3.0, 0, 0.05], [2.0, 1, 0]]
        sa5 = self._snap({"v1_Body": self._mesh(v0, loc=(0, 0, 0), source_id="Body")})
        sb5 = self._snap({"v2_Body": self._mesh(v_shifted_edit, loc=(2.0, 0, 0), source_id="Body")})
        sum5, _ = vdiff.compute_visual_3d_diff(sa5, sb5, ignore_translation=True)
        self.assertEqual(sum5["geometry"][0]["vertices"]["moved"], 1)
        self.assertAlmostEqual(sum5["geometry"][0]["vertices"]["max_disp_m"], 0.05, places=4)

        # 6. Suffixed material Skin vs Skin.001 diffs sockets instead of reporting add+remove
        sum6, _ = vdiff.compute_visual_3d_diff(
            self._snap({}, {"Skin": {"sockets": {"Roughness": 0.5}, "links": {}}}),
            self._snap({}, {"Skin.001": {"sockets": {"Roughness": 0.25}, "links": {}}}),
        )
        self.assertEqual(sum6["shaders"]["added"], [])
        self.assertEqual(sum6["shaders"]["removed"], [])
        self.assertEqual(sum6["shaders"]["modified"][0]["material"], "Skin.001")
        self.assertEqual(sum6["shaders"]["modified"][0]["reference_material"], "Skin")


class TestV400PmxWeldTwoSidedAndPostValidateNormals(unittest.TestCase):
    @staticmethod
    def _v(pos, nrm=(0.0, 0.0, 1.0), uv=(0.0, 0.0), weights=((0, 1.0),)):
        return {
            "position": tuple(pos), "normal": tuple(nrm), "uv": tuple(uv),
            "extra_uvs": [], "deform": "BDEF1", "weights": list(weights), "edge_scale": 1.0,
        }

    def test_two_sided_opposite_winding_skirt_survives_weld_with_opposing_and_same_normals(self):
        # Coincident front (+Z) & back (-Z) skirt quad with UV seam down the middle (x=0):
        # Front left (0,1,2,3) + front right (4,5,6,7) share x=0 seam (1/4, 3/5) -> front seam MUST weld.
        # Back left (8,9,10,11) + back right (12,13,14,15) share x=0 seam (9/12, 11/13) -> back seam MUST weld.
        # Front & back have opposite normals -> front/back MUST NEVER merge!
        front_n, back_n = (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)
        verts = [
            self._v((-1.0, 0.0, 0.0), front_n, (0.0, 0.0)), self._v((0.0, 0.0, 0.0), front_n, (0.4, 0.0)),
            self._v((-1.0, 1.0, 0.0), front_n, (0.0, 1.0)), self._v((0.0, 1.0, 0.0), front_n, (0.4, 1.0)),
            self._v((0.0, 0.0, 0.0), front_n, (0.6, 0.0)), self._v((0.0, 1.0, 0.0), front_n, (0.6, 1.0)),
            self._v((1.0, 0.0, 0.0), front_n, (1.0, 0.0)), self._v((1.0, 1.0, 0.0), front_n, (1.0, 1.0)),
            self._v((-1.0, 0.0, 0.0), back_n, (0.0, 0.0)), self._v((0.0, 0.0, 0.0), back_n, (0.4, 0.0)),
            self._v((-1.0, 1.0, 0.0), back_n, (0.0, 1.0)), self._v((0.0, 1.0, 0.0), back_n, (0.4, 1.0)),
            self._v((0.0, 0.0, 0.0), back_n, (0.6, 0.0)), self._v((0.0, 1.0, 0.0), back_n, (0.6, 1.0)),
            self._v((1.0, 0.0, 0.0), back_n, (1.0, 0.0)), self._v((1.0, 1.0, 0.0), back_n, (1.0, 1.0)),
        ]
        faces = [
            (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5),      # Front sheet
            (8, 11, 9), (8, 10, 11), (12, 15, 14), (12, 13, 15),  # Back sheet (opposite winding)
        ]
        prep = pmx_weld.prepare_pmx_mesh({"vertices": verts, "faces": faces, "bones": [{"name": "B0"}], "morphs": []})
        # Front seam welded (1==4, 3==5), back seam welded (9==12, 11==13), front != back -> 16 - 4 = 12 verts!
        self.assertEqual(prep["vertex_count"], 12)
        self.assertEqual(int(prep["remap"][1]), int(prep["remap"][4]))
        self.assertEqual(int(prep["remap"][9]), int(prep["remap"][12]))
        self.assertNotEqual(int(prep["remap"][1]), int(prep["remap"][9]))
        keys = [tuple(sorted(prep["welded_corners"][3 * i:3 * i + 3])) for i in range(len(faces))]
        self.assertEqual(len(set(keys)), 8)

        # Even if normals are IDENTICAL (author forgot to flip back-face normals), face-set conflict safety
        # guarantees NO two distinct source faces ever collide onto the same sorted 3-vertex set!
        same_n_verts = [
            self._v((0.0, 0.0, 0.0), front_n), self._v((1.0, 0.0, 0.0), front_n),
            self._v((1.0, 1.0, 0.0), front_n), self._v((0.0, 1.0, 0.0), front_n),
            self._v((0.0, 0.0, 0.0), front_n), self._v((1.0, 0.0, 0.0), front_n),
            self._v((1.0, 1.0, 0.0), front_n), self._v((0.0, 1.0, 0.0), front_n),
        ]
        same_n_faces = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6)]
        prep2 = pmx_weld.prepare_pmx_mesh(
            {"vertices": same_n_verts, "faces": same_n_faces, "bones": [{"name": "B0"}], "morphs": []},
        )
        keys2 = [tuple(sorted(prep2["welded_corners"][3 * i:3 * i + 3])) for i in range(4)]
        self.assertEqual(len(set(keys2)), 4)
        self.assertTrue(all(len(set(k)) == 3 for k in keys2))

        # Transitive normal-opposition guard: B=(1,0,0) merges with A=(0,1,0), then C=(0,-1,0) MUST NOT merge!
        trans_verts = [
            self._v((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),   # 0: B (90 deg to A and C)
            self._v((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),   # 1: A (+Y)
            self._v((0.0, 0.0, 0.0), (0.0, -1.0, 0.0)),  # 2: C (-Y, opposes A!)
        ]
        _, remap_t, _, _ = pmx_weld.weld_vertices(trans_verts, [], 1)
        self.assertEqual(int(remap_t[0]), int(remap_t[1]))
        self.assertNotEqual(int(remap_t[1]), int(remap_t[2]))

    def test_filter_valid_faces_and_post_validate_normal_alignment_and_order(self):
        # Face 0: degenerate (0,0,1), Face 1: valid (0,1,2), Face 2: exact duplicate (0,2,1), Face 3: valid (1,2,3)
        corners = [0, 0, 1, 0, 1, 2, 0, 2, 1, 1, 2, 3]
        normals = [
            (1, 0, 0), (1, 0, 0), (1, 0, 0),
            (0, 1, 0), (0, 0, 1), (1, 0, 0),
            (0, -1, 0), (0, -1, 0), (0, -1, 0),
            (0.6, 0.8, 0), (0, 0.6, 0.8), (0.8, 0, 0.6),
        ]
        uvs = np.arange(24, dtype=np.float32)
        mats = [0, 2, 0, 1]
        n_val, out_c, out_n, out_uv, out_m, fmap, dropped = pmx_weld.filter_valid_faces(corners, normals, uvs, mats, 4)
        self.assertEqual((n_val, dropped), (2, 2))
        self.assertEqual(out_c, [0, 1, 2, 1, 2, 3])
        self.assertEqual(out_m, [2, 1])
        self.assertEqual(out_n, [(0, 1, 0), (0, 0, 1), (1, 0, 0), (0.6, 0.8, 0), (0, 0.6, 0.8), (0.8, 0, 0.6)])
        self.assertEqual(out_uv.tolist(), list(range(6, 12)) + list(range(18, 24)))
        # Even if validate() reorders polys and rotates corner winding, align_post_validate_normals recovers exact normals
        aligned = pmx_weld.align_post_validate_normals([(3, 1, 2), (2, 0, 1)], fmap)
        self.assertEqual(aligned, [(0.8, 0, 0.6), (0.6, 0.8, 0), (0, 0.6, 0.8), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
        # Verify pmx_import.py calls mesh.validate BEFORE normals_split_custom_set
        src = (ADDON_PARENT / "angelo_agent" / "pmx_import.py").read_text(encoding="utf-8")
        self.assertLess(src.index("mesh.validate("), src.index("mesh.normals_split_custom_set("))


class TestV400Stream1LineLimitsAndSpdx(unittest.TestCase):
    def test_all_owned_and_created_addon_files_within_495_lines(self):
        addon = ADDON_PARENT / "angelo_agent"
        files = (
            "v330_asset_io_spec.py", "v330_asset_io_ops.py", "asset_import_versioning.py",
            "vrm_sandbox.py", "batch_pipeline_ops.py", "server_worker_ops.py",
            "semantic_asset_agent.py", "ref_sandbox_custom.py", "foliage_gen_build.py",
            "pmx_import.py", "pmx_weld.py", "visual_3d_diff.py", "visual_3d_diff_match.py",
        )
        for name in files:
            p = addon / name
            text = p.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 495, f"{name} has {len(lines)} lines (> 495)")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0], name)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1], name)
            py_compile.compile(str(p), doraise=True)


if __name__ == "__main__":
    unittest.main()
