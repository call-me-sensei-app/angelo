# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit & security tests for Wave 2C-1: Managed Asset I/O + Managed texture_bake (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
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

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    scene_binding,
    v300_path_guard as path_guard,
    v330_asset_io_commit as io_commit,
    v330_asset_io_ops as io_ops,
    v330_asset_io_scan as io_scan,
    v330_asset_io_spec as io_spec,
    v330_commit_hooks as commit_hooks,
    v330_texture_bake_ops as bake_ops,
    v330_texture_bake_spec as bake_spec,
)
from angelo_agent.action_schema_types import _validate  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

PURE_MODULES = (
    "angelo_agent.v330_asset_io_scan",
    "angelo_agent.v330_asset_io_spec",
    "angelo_agent.v330_texture_bake_spec",
)
OWNED_LIMITS = (
    (ADDON_PARENT / "angelo_agent" / "v330_asset_io_scan.py", 300),
    (ADDON_PARENT / "angelo_agent" / "v330_asset_io_spec.py", 350),
    (ADDON_PARENT / "angelo_agent" / "v330_asset_io_commit.py", 300),
    (ADDON_PARENT / "angelo_agent" / "v330_asset_io_ops.py", 420),
    (ADDON_PARENT / "angelo_agent" / "v330_texture_bake_spec.py", 260),
    (ADDON_PARENT / "angelo_agent" / "v330_texture_bake_ops.py", 380),
    (ADDON_PARENT / "angelo_agent" / "program_commit.py", 500),
    (ADDON_PARENT / "angelo_agent" / "v330_commit_hooks.py", 500),
)


def _make_glb(doc, bin_payload=b"\x00\x00\x00\x00"):
    json_bytes = json.dumps(doc).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "
    bin_bytes = bytes(bin_payload)
    while len(bin_bytes) % 4 != 0:
        bin_bytes += b"\x00"
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    c_json = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    c_bin = struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
    return header + c_json + c_bin


class TestHygieneAndRegistry(unittest.TestCase):
    def test_no_numpy_and_no_blender_in_spec_modules(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            + "".join(f"import {m}\n" for m in PURE_MODULES)
            + "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_line_limits_py_compile_and_no_star_imports(self):
        for path, limit in OWNED_LIMITS:
            text_data = path.read_text(encoding="utf-8")
            lines = text_data.splitlines()
            self.assertLessEqual(len(lines), limit, f"{path.name} has {len(lines)} lines (> {limit})")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            py_compile.compile(str(path), doraise=True)
            tree = ast.parse(text_data, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")

    def test_asset_io_registry_tables_and_schemas(self):
        self.assertEqual(set(io_spec.V330_ASSET_IO_SCHEMAS), {"asset_import", "asset_export"})
        self.assertEqual(io_spec.V330_ASSET_IO_CREATE_KINDS, frozenset({"asset_import"}))
        self.assertEqual(io_spec.V330_ASSET_IO_SCENE_KINDS, frozenset({"asset_export"}))
        self.assertIn("asset_import", io_spec.V330_ASSET_IO_MUTATIONS)
        self.assertIn("asset_export", io_spec.V330_ASSET_IO_MUTATIONS)
        self.assertIn("asset_import", io_spec.V330_ASSET_IO_NOTES)
        self.assertIn("asset_export", io_spec.V330_ASSET_IO_NOTES)
        self.assertEqual(io_spec.V330_ASSET_IO_GEOMETRY_KEEPS, frozenset({"asset_import", "asset_export"}))

        imp = _validate({"path": "models/hero.glb"}, io_spec.ASSET_IMPORT_SCHEMA, "asset_import")
        self.assertEqual(imp["scale"], 1.0)
        self.assertFalse(imp["merge_objects"])
        self.assertEqual(imp["max_objects"], 64)
        self.assertEqual(imp["max_vertices"], 250000)
        rules = io_spec.v330_asset_io_spec_rules()
        op_imp = {"kind": "asset_import", "target": None, "parameters": imp}
        rules["asset_import"](op_imp, op_imp)
        self.assertEqual(op_imp["parameters"]["format"], "GLTF")

        exp = _validate({"path": "out/scene.obj", "targets": ["o1", "$hero"]}, io_spec.ASSET_EXPORT_SCHEMA, "asset_export")
        self.assertTrue(exp["selection_only"])
        self.assertTrue(exp["apply_modifiers"])
        self.assertEqual(exp["export_materials"], "EXPORT")
        self.assertFalse(exp["draco"])
        self.assertTrue(exp["overwrite"])
        op_exp = {"kind": "asset_export", "target": "scn:0", "parameters": exp}
        rules["asset_export"](op_exp, op_exp)
        self.assertEqual(op_exp["parameters"]["format"], "OBJ")
        self.assertEqual(io_spec.v330_asset_io_references(op_exp), ["o1", "$hero"])
        self.assertEqual(io_spec.v330_asset_io_references(op_imp), [])
        self.assertEqual(io_spec.v330_asset_io_work_counts("asset_import", imp, (8, 12, 6)), (8, 12, 6))
        self.assertIsNone(io_spec.v330_asset_io_work_counts("other_kind", {}, (8, 12, 6)))

        with self.assertRaises(ValueError):
            _validate({"path": "models/x.glb", "max_objects": 16385}, io_spec.ASSET_IMPORT_SCHEMA, "asset_import")
        with self.assertRaises(ValueError):
            bad_std = {"kind": "asset_import", "target": None, "parameters": _validate({"path": "models/x.glb", "max_objects": 129}, io_spec.ASSET_IMPORT_SCHEMA, "asset_import")}
            rules["asset_import"](bad_std, bad_std)
        arch_op = {"kind": "asset_import", "target": None, "parameters": _validate({"path": "models/revit.glb", "profile": "ARCH_ASSEMBLY"}, io_spec.ASSET_IMPORT_SCHEMA, "asset_import")}
        rules["asset_import"](arch_op, {"kind": "asset_import", "target": None, "parameters": {"path": "models/revit.glb", "profile": "ARCH_ASSEMBLY"}})
        self.assertEqual(arch_op["parameters"]["max_objects"], 8192)
        self.assertEqual(arch_op["parameters"]["max_vertices"], 10_000_000)
        with self.assertRaises(RefusalError) as ctx:
            bad = {"kind": "asset_import", "target": None, "parameters": {"path": "https://evil.example/a.glb"}}
            rules["asset_import"](bad, bad)
        self.assertEqual(ctx.exception.code, "READ_ONLY")
        with self.assertRaises(RefusalError) as ctx2:
            bad2 = {"kind": "asset_export", "target": "o1", "parameters": {"path": "../escape.glb"}}
            rules["asset_export"](bad2, bad2)
        self.assertEqual(ctx2.exception.code, "READ_ONLY")

    def test_texture_bake_registry_tables_and_budget_guard(self):
        self.assertEqual(set(bake_spec.V330_TEXTURE_BAKE_SCHEMAS), {"texture_bake"})
        self.assertEqual(bake_spec.V330_TEXTURE_BAKE_CREATE_KINDS, frozenset())
        self.assertEqual(bake_spec.V330_TEXTURE_BAKE_SCENE_KINDS, frozenset())
        self.assertIn("texture_bake", bake_spec.V330_TEXTURE_BAKE_MUTATIONS)
        self.assertIn("texture_bake", bake_spec.V330_TEXTURE_BAKE_NOTES)
        self.assertEqual(bake_spec.V330_TEXTURE_BAKE_GEOMETRY_KEEPS, frozenset({"texture_bake"}))

        params = _validate(
            {"bake_type": "DIFFUSE", "source_object": {"object": "o2"}, "save_path": "bakes/diff.png"},
            bake_spec.TEXTURE_BAKE_SCHEMA, "texture_bake",
        )
        self.assertEqual(params["image_name"], "Angelo_Bake")
        self.assertEqual(params["width"], 1024)
        self.assertEqual(params["height"], 1024)
        self.assertEqual(params["samples"], 16)
        self.assertEqual(params["margin"], 16)
        self.assertEqual(params["source_object"], "o2")
        self.assertTrue(params["pack_image"])

        op = {"kind": "texture_bake", "target": "o1", "parameters": params}
        rules = bake_spec.v330_texture_bake_spec_rules()
        rules["texture_bake"](op, op)
        self.assertEqual(bake_spec.v330_texture_bake_references(op), ["o2"])
        self.assertEqual(bake_spec.v330_texture_bake_work_counts("texture_bake", params, (8, 12, 6)), (8, 12, 6))
        self.assertIsNone(bake_spec.v330_texture_bake_work_counts("other", {}, (1, 1, 1)))

        # Heavy-bake guard must refuse with LIMIT_EXCEEDED and advise angelo_job_start
        self.assertEqual(bake_spec.check_bake_budget(4096, 4096, 4), 4096 * 4096 * 4)
        for w, h, s in ((4096, 4096, 32), (4096, 4096, 16), (2048, 2048, 64)):
            with self.assertRaises(RefusalError) as ctx:
                bake_spec.check_bake_budget(w, h, s)
            self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")
            self.assertIn("angelo_job_start", str(ctx.exception))

        # Traversal save_path rejected at canonicalization
        with self.assertRaises(RefusalError) as ctx_p:
            bad_p = _validate({"bake_type": "AO", "save_path": "../../evil.png"}, bake_spec.TEXTURE_BAKE_SCHEMA, "texture_bake")
            rules["texture_bake"]({"kind": "texture_bake", "target": "o1", "parameters": bad_p}, {})
        self.assertEqual(ctx_p.exception.code, "READ_ONLY")


class TestReferencedUriSandboxing(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.job = self.root / "job"
        self.outside = self.root / "outside"
        self.job.mkdir()
        self.outside.mkdir()
        (self.outside / "secret.bin").write_bytes(b"TOP_SECRET_DATA")
        (self.outside / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.outside / "evil.mtl").write_text("newmtl Secret\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_gltf_valid_local_and_data_uri(self):
        tex_dir = self.job / "textures"
        tex_dir.mkdir()
        (self.job / "mesh.bin").write_bytes(b"\x00" * 16)
        (tex_dir / "albedo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        gltf = self.job / "hero.gltf"
        gltf.write_text(json.dumps({
            "asset": {"version": "2.0"},
            "buffers": [
                {"uri": "mesh.bin", "byteLength": 16},
                {"uri": "data:application/octet-stream;base64,AAAA", "byteLength": 3},
            ],
            "images": [{"uri": "textures/albedo.png"}],
        }), encoding="utf-8")
        with path_guard.server_confinement(self.job):
            info = io_spec.scan_referenced_uris(gltf, "GLTF")
        self.assertEqual(info["format"], "GLTF")
        self.assertEqual(info["embedded_data_uris"], 1)
        self.assertEqual(len(info["referenced_files"]), 2)

    def test_gltf_rejects_schemes_traversal_absolute_nul_and_symlinks(self):
        bad_uris = [
            "http://evil.example/buf.bin",
            "https://evil.example/buf.bin",
            "file:///etc/passwd",
            "ftp://evil.example/buf.bin",
            "FILE:/etc/passwd",
            "//evil.example/buf.bin",
            "../../../etc/passwd",
            "..%2f..%2fetc%2fpasswd",
            "..\\..\\outside\\secret.bin",
            "/etc/passwd",
            "mesh.bin%00.png",
            "mesh\x00.bin",
        ]
        for idx, uri in enumerate(bad_uris):
            gltf = self.job / f"bad_{idx}.gltf"
            gltf.write_text(json.dumps({
                "asset": {"version": "2.0"},
                "buffers": [{"uri": uri, "byteLength": 4}],
            }), encoding="utf-8")
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError, msg=f"Should reject glTF URI {uri!r}") as ctx:
                    io_spec.scan_referenced_uris(gltf, "GLTF")
            self.assertEqual(ctx.exception.code, "READ_ONLY", f"Wrong code for {uri!r}: {ctx.exception.code}")

        # Symlinked buffer file inside job_dir
        link_bin = self.job / "linked.bin"
        os.symlink(self.outside / "secret.bin", link_bin)
        gltf_sym = self.job / "sym_buf.gltf"
        gltf_sym.write_text(json.dumps({
            "asset": {"version": "2.0"},
            "buffers": [{"uri": "linked.bin", "byteLength": 15}],
        }), encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as ctx_sym:
                io_spec.scan_referenced_uris(gltf_sym, "GLTF")
        self.assertEqual(ctx_sym.exception.code, "READ_ONLY")

        # Symlinked texture directory
        os.symlink(self.outside, self.job / "symdir")
        gltf_dir = self.job / "sym_dir.gltf"
        gltf_dir.write_text(json.dumps({
            "asset": {"version": "2.0"},
            "images": [{"uri": "symdir/secret.png"}],
        }), encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as ctx_dir:
                io_spec.scan_referenced_uris(gltf_dir, "GLTF")
        self.assertEqual(ctx_dir.exception.code, "READ_ONLY")

    def test_glb_json_chunk_external_uri_rejected(self):
        ok_glb = self.job / "self_contained.glb"
        ok_glb.write_bytes(_make_glb({"asset": {"version": "2.0"}, "buffers": [{"byteLength": 4}]}))
        with path_guard.server_confinement(self.job):
            info = io_spec.scan_referenced_uris(ok_glb)
        self.assertEqual(info["format"], "GLTF")
        self.assertEqual(info["referenced_files"], [])

        evil_glb = self.job / "evil.glb"
        evil_glb.write_bytes(_make_glb({
            "asset": {"version": "2.0"},
            "images": [{"uri": "https://evil.example/exfil.png"}],
        }))
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as ctx:
                io_spec.scan_referenced_uris(evil_glb)
        self.assertEqual(ctx.exception.code, "READ_ONLY")

        trav_glb = self.job / "trav.glb"
        trav_glb.write_bytes(_make_glb({
            "asset": {"version": "2.0"},
            "buffers": [{"uri": "../outside/secret.bin", "byteLength": 15}],
        }))
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as ctx2:
                io_spec.scan_referenced_uris(trav_glb)
        self.assertEqual(ctx2.exception.code, "READ_ONLY")

    def test_obj_and_mtl_valid_and_malicious_textures(self):
        tex = self.job / "tex"
        tex.mkdir()
        (tex / "albedo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (tex / "bump.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (tex / "rough.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.job / "good.mtl").write_text(
            "newmtl Body\n"
            "map_Kd -s 2 2 1 -o 0.5 0.5 tex/albedo.png\n"
            "map_Bump -bm 0.75 tex/bump.png\n"
            "map_Pr -clamp on -mm 0.0 1.0 tex/rough.png\n",
            encoding="utf-8",
        )
        good_obj = self.job / "good.obj"
        good_obj.write_text("mtllib good.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            info = io_spec.scan_referenced_uris(good_obj)
        self.assertEqual(info["format"], "OBJ")
        self.assertEqual(len(info["referenced_files"]), 4)

        # Malicious mtllib traversal
        bad_obj_1 = self.job / "bad_mtl_trav.obj"
        bad_obj_1.write_text("mtllib ../outside/evil.mtl\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c1:
                io_spec.scan_referenced_uris(bad_obj_1)
        self.assertEqual(c1.exception.code, "READ_ONLY")

        # Multi-token mtllib smuggling traversal
        bad_obj_multi = self.job / "bad_mtl_multi.obj"
        bad_obj_multi.write_text("mtllib good.mtl ../../../etc/passwd\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_m:
                io_spec.scan_referenced_uris(bad_obj_multi)
        self.assertEqual(c_m.exception.code, "READ_ONLY")

        # Symlinked .mtl file
        os.symlink(self.outside / "evil.mtl", self.job / "link.mtl")
        bad_obj_sym = self.job / "bad_mtl_sym.obj"
        bad_obj_sym.write_text("mtllib link.mtl\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_s:
                io_spec.scan_referenced_uris(bad_obj_sym)
        self.assertEqual(c_s.exception.code, "READ_ONLY")

        # Malicious MTL texture escape behind -s/-o/-bm flags
        (self.job / "escape_tex.mtl").write_text(
            "newmtl Bad\nmap_Kd -s 1 1 1 -o 0 0 -bm 0.5 ../outside/secret.png\n", encoding="utf-8",
        )
        bad_obj_tex = self.job / "bad_tex.obj"
        bad_obj_tex.write_text("mtllib escape_tex.mtl\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_t:
                io_spec.scan_referenced_uris(bad_obj_tex)
        self.assertEqual(c_t.exception.code, "READ_ONLY")

        # Malicious MTL remote scheme & symlink texture
        (self.job / "remote_tex.mtl").write_text("newmtl Bad\nmap_Bump -bm 1.0 https://evil.example/n.png\n", encoding="utf-8")
        bad_obj_http = self.job / "bad_http.obj"
        bad_obj_http.write_text("mtllib remote_tex.mtl\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_h:
                io_spec.scan_referenced_uris(bad_obj_http)
        self.assertEqual(c_h.exception.code, "READ_ONLY")

        os.symlink(self.outside / "secret.png", tex / "linked_tex.png")
        (self.job / "sym_tex.mtl").write_text("newmtl Bad\nnorm tex/linked_tex.png\n", encoding="utf-8")
        bad_obj_st = self.job / "bad_sym_tex.obj"
        bad_obj_st.write_text("mtllib sym_tex.mtl\nv 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_st:
                io_spec.scan_referenced_uris(bad_obj_st)
        self.assertEqual(c_st.exception.code, "READ_ONLY")

    def test_stl_fbx_confinement_symlink_and_size_cap(self):
        stl = self.job / "part.stl"
        stl.write_bytes(b"solid test\nendsolid test\n")
        fbx = self.job / "rig.fbx"
        fbx.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00")
        with path_guard.server_confinement(self.job):
            self.assertEqual(io_spec.scan_referenced_uris(stl)["format"], "STL")
            self.assertEqual(io_spec.scan_referenced_uris(fbx)["format"], "FBX")

        # Outside workspace rejected
        out_stl = self.outside / "out.stl"
        out_stl.write_bytes(b"solid out\nendsolid out\n")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_out:
                io_spec.scan_referenced_uris(out_stl)
        self.assertEqual(c_out.exception.code, "READ_ONLY")

        # Top-level symlink rejected
        sym_stl = self.job / "sym.stl"
        os.symlink(out_stl, sym_stl)
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_sym:
                io_spec.scan_referenced_uris(sym_stl)
        self.assertEqual(c_sym.exception.code, "READ_ONLY")

        # File size limit enforced
        orig_cap = io_spec.MAX_BINARY_BYTES
        try:
            io_spec.MAX_BINARY_BYTES = 10
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError) as c_sz:
                    io_spec.scan_referenced_uris(stl)
            self.assertEqual(c_sz.exception.code, "LIMIT_EXCEEDED")
        finally:
            io_spec.MAX_BINARY_BYTES = orig_cap


class TestAuditHardeningRegressions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.job = self.root / "job"
        self.outside = self.root / "outside"
        self.job.mkdir()
        self.outside.mkdir()
        (self.outside / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.outside / "evil.mtl").write_text("newmtl E\nmap_Kd secret.png\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_gltf_strict_data_uri_and_json_budget_prechecks(self):
        # Malformed/smuggled data: URIs MUST all be refused with READ_ONLY
        for idx, bad_uri in enumerate((
            "DATA:/../../x",
            " data:x/../../y",
            "data:x/../../../../etc/passwd",
            "data:../..;base64,AAAA",
            "data:a/b/c;base64,AAAA",
            "data:application/octet-stream,raw_no_base64",
        )):
            g = self.job / f"bad_data_{idx}.gltf"
            g.write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": bad_uri, "byteLength": 4}]}), encoding="utf-8")
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError, msg=f"Must reject {bad_uri!r}") as ctx:
                    io_spec.scan_referenced_uris(g, "GLTF")
            self.assertEqual(ctx.exception.code, "READ_ONLY", f"Wrong code for {bad_uri!r}: {ctx.exception.code}")

        # Oversized declared buffer byteLength sum rejected with LIMIT_EXCEEDED
        big_buf = self.job / "big_buf.gltf"
        big_buf.write_text(json.dumps({
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": 100 * 1024 * 1024}, {"byteLength": 50 * 1024 * 1024}],
        }), encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_b:
                io_spec.scan_referenced_uris(big_buf, "GLTF")
        self.assertEqual(c_b.exception.code, "LIMIT_EXCEEDED")

        # Oversized mesh POSITION accessor count rejected with LIMIT_EXCEEDED
        big_acc = self.job / "big_acc.gltf"
        big_acc.write_text(json.dumps({
            "asset": {"version": "2.0"},
            "accessors": [{"count": 5000, "type": "VEC3", "componentType": 5126}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        }), encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_v:
                io_spec.scan_referenced_uris(big_acc, "GLTF", max_vertices=1000)
        self.assertEqual(c_v.exception.code, "LIMIT_EXCEEDED")

    def test_obj_mtl_four_way_confinement_bypasses_blocked(self):
        # 1. Auto-loaded implicit sibling <stem>.mtl (regular file with bad texture)
        (self.job / "implicit_bad.mtl").write_text("newmtl M\nmap_Kd ../outside/secret.png\n", encoding="utf-8")
        obj_imp = self.job / "implicit_bad.obj"
        obj_imp.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c1:
                io_spec.scan_referenced_uris(obj_imp)
        self.assertEqual(c1.exception.code, "READ_ONLY")

        # 1b. Auto-loaded implicit sibling <stem>.mtl symlink
        os.symlink(self.outside / "evil.mtl", self.job / "implicit_sym.mtl")
        obj_sym = self.job / "implicit_sym.obj"
        obj_sym.write_text("v 0 0 0\n", encoding="utf-8")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c1b:
                io_spec.scan_referenced_uris(obj_sym)
        self.assertEqual(c1b.exception.code, "READ_ONLY")

        # 2. Quoted mtllib traversal & missing mtllib
        for idx, content in enumerate((
            'mtllib "../outside/evil.mtl"\nv 0 0 0\n',
            'mtllib ".."/"outside"/"evil.mtl"\nv 0 0 0\n',
            "mtllib missing_nonexistent.mtl\nv 0 0 0\n",
            "mtllib \\\n../outside/evil.mtl\nv 0 0 0\n",
            "# comment\x0bmtllib ../outside/evil.mtl\nv 0 0 0\n",
            "# comment\x0cmtllib ../outside/evil.mtl\nv 0 0 0\n",
            "# comment\rmtllib ../outside/evil.mtl\nv 0 0 0\n",
        )):
            fobj = self.job / f"bad_obj_{idx}.obj"
            fobj.write_text(content, encoding="utf-8")
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError, msg=f"Must reject OBJ {content!r}") as cx:
                    io_spec.scan_referenced_uris(fobj)
            self.assertEqual(cx.exception.code, "READ_ONLY")

        # 3. MTL parser quirks: quoted abs path, -bm 0-arg, -t 3-arg unconditional, ctrl chars, continuation, fallbacks
        tex = self.job / "tex"
        tex.mkdir()
        os.symlink(self.outside / "secret.png", tex / "my secret.png")
        os.symlink(self.outside / "secret.png", self.job / "base_sym.png")
        mtl_cases = (
            'newmtl M\nmap_Kd "/abs/secret.png"\n',
            "newmtl M\nmap_Kd -bm ../../../secret.png\n",
            "newmtl M\nmap_Kd -t 1 1 x /abs/secret.png\n",
            "newmtl M\nmap_Kd -unknown ../outside/secret.png\n",
            "newmtl M\n# c\x0bmap_Kd ../outside/secret.png\n",
            "newmtl M\n# c\x0cmap_Kd ../outside/secret.png\n",
            "newmtl M\nmap_Kd \\\r\n../outside/secret.png\n",
            "newmtl M\nmap_Kd tex/my_secret.png\n",
            "newmtl M\nmap_Kd nonexistent_dir/base_sym.png\n",
        )
        for idx, mtl_txt in enumerate(mtl_cases):
            mfile = self.job / f"m_{idx}.mtl"
            mfile.write_text(mtl_txt, encoding="utf-8")
            ofile = self.job / f"o_{idx}.obj"
            ofile.write_text(f"mtllib {mfile.name}\nv 0 0 0\n", encoding="utf-8")
            with path_guard.server_confinement(self.job):
                with self.assertRaises(RefusalError, msg=f"Must reject MTL {mtl_txt!r}") as cm:
                    io_spec.scan_referenced_uris(ofile)
            self.assertEqual(cm.exception.code, "READ_ONLY")

        # Exact _extract_mtl_texture_path checks
        self.assertEqual(io_scan._extract_mtl_texture_path("-bm ../../../secret.png"), "../../../secret.png")
        self.assertEqual(io_scan._extract_mtl_texture_path("-bm 0.5 tex/a.png"), "tex/a.png")
        self.assertEqual(io_scan._extract_mtl_texture_path("-t 1 1 x /abs/secret.png"), "/abs/secret.png")

    def test_asset_export_extension_mismatch_and_scope_contradictions(self):
        rules = io_spec.v330_asset_io_spec_rules()
        for bad_path, fmt in (("addon.py", "OBJ"), ("project.blend", "STL"), ("mesh.obj", "GLTF"), ("noext", "FBX")):
            with self.assertRaises(RefusalError, msg=f"Must reject {bad_path}/{fmt}") as ctx:
                io_spec.infer_asset_format(bad_path, fmt)
            self.assertEqual(ctx.exception.code, "VALIDATION")
        for bad_params in (
            {"path": "out/a.glb", "targets": []},
            {"path": "out/a.glb", "targets": ["o1"], "collection": "Props"},
            {"path": "out/a.glb", "targets": ["o1"], "selection_only": False},
            {"path": "out/a.glb", "collection": "Props", "selection_only": False},
        ):
            val = _validate(bad_params, io_spec.ASSET_EXPORT_SCHEMA, "asset_export")
            op = {"kind": "asset_export", "target": "scn:0", "parameters": val}
            with self.assertRaises(RefusalError) as ctx:
                rules["asset_export"](op, op)
            self.assertEqual(ctx.exception.code, "VALIDATION")

    def test_asset_export_dispatch_and_scene_only_idempotence(self):
        scene_h = "scn:" + "a" * 32 + ":34"
        table = SimpleNamespace(scene_handle=scene_h)
        cases = (
            ({"kind": "asset_export", "target": None, "parameters": {"path": "out.glb", "selection_only": False}}, True),
            ({"kind": "asset_export", "target": None, "parameters": {"path": "out.glb", "collection": "Props"}}, True),
            ({"kind": "asset_export", "target": None, "parameters": {"path": "out.glb", "targets": ["o1"]}}, True),
            ({"kind": "asset_export", "target": "o2", "parameters": {"path": "out.glb", "selection_only": True}}, False),
        )
        for op, expected in cases:
            self.assertEqual(scene_binding.scene_only(op), expected)
            rewritten = scene_binding.implicit_targets({"operations": [op]}, table)["operations"][0]
            self.assertEqual(scene_binding.scene_only(rewritten), expected, f"scene_only not idempotent for {op}")
            if expected:
                self.assertEqual(rewritten["target"], scene_h)
            else:
                self.assertEqual(rewritten["target"], "o2")

        # Explicit object target MUST return None from scene dispatcher so object dispatcher runs
        ctx = SimpleNamespace(scene_handles=frozenset({scene_h}), extras={}, scene=SimpleNamespace(objects=[]), objects={})
        obj_op = {"kind": "asset_export", "target": "o1", "parameters": {"path": "out.glb", "selection_only": True}}
        self.assertIsNone(io_ops.apply_asset_io_scene_op(ctx, obj_op))

    def test_fbx_call_op_refuses_missing_required_security_kwargs(self):
        class _FakeOp:
            def __init__(self, prop_names):
                self._props = {n: object() for n in prop_names}
                self.called = False

            def get_rna_type(self):
                return SimpleNamespace(properties=self._props)

            def __call__(self, **kwargs):
                self.called = True
                return {"FINISHED"}

        bad_op = _FakeOp(["filepath", "use_image_search"])
        with self.assertRaises(RefusalError) as ctx:
            io_commit._call_op(
                bad_op, required_keys=("angelo_texture_access", "angelo_texture_root"),
                filepath="a.fbx", angelo_texture_access="FOLDER", angelo_texture_root="/tmp",
            )
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")
        self.assertFalse(bad_op.called)

        good_op = _FakeOp(["filepath", "angelo_texture_access", "angelo_texture_root"])
        res = io_commit._call_op(
            good_op, required_keys=("angelo_texture_access", "angelo_texture_root"),
            filepath="a.fbx", angelo_texture_access="FOLDER", angelo_texture_root="/tmp", dropped_opt=123,
        )
        self.assertEqual(res, {"FINISHED"})
        self.assertTrue(good_op.called)

    def test_asset_export_atomic_multifile_disk_journal_and_rollback(self):
        fake_obj = SimpleNamespace(
            name="Hero", session_uid=101, type="MESH", location=(0, 0, 0),
            rotation_euler=(0, 0, 0), scale=(1, 1, 1), hide_viewport=False, hide_select=False,
            hide_get=lambda view_layer=None: False, visible_get=lambda view_layer=None: True,
        )
        live_scene = SimpleNamespace(objects=[fake_obj], view_layers=[SimpleNamespace()])
        vl = SimpleNamespace()
        dest = self.job / "nested" / "exports" / "hero.obj"
        disk_journal = []

        def _fake_exporter(fmt, tmp_target, use_sel, params):
            self.assertEqual(fmt, "OBJ")
            self.assertTrue(use_sel)
            tmp_target.write_bytes(b"v 0 0 0\n")
            tmp_target.with_suffix(".mtl").write_bytes(b"newmtl Hero\n")
            (tmp_target.parent / "tex").mkdir()
            (tmp_target.parent / "tex" / "a.png").write_bytes(b"PNG")
            return {"FINISHED"}

        with path_guard.server_confinement(self.job):
            res = io_commit.run_export_now(
                live_scene, vl, [fake_obj],
                {"path": str(dest), "format": "OBJ", "selection_only": True, "overwrite": True},
                disk_journal=disk_journal, use_selection=True, exporter_fn=_fake_exporter,
            )
        self.assertTrue(dest.is_file())
        self.assertTrue(dest.with_suffix(".mtl").is_file())
        self.assertTrue((dest.parent / "tex" / "a.png").is_file())
        self.assertEqual(len(res["written_files"]), 3)
        # No temp dirs left behind
        self.assertEqual([p.name for p in dest.parent.iterdir() if p.name.startswith(".angelo_exp_")], [])

        # Rollback deletes primary + sidecars + newly created nested directories!
        errs = commit_hooks.rollback_disk(disk_journal)
        self.assertEqual(errs, [])
        self.assertFalse(dest.exists())
        self.assertFalse((self.job / "nested").exists())

        # Overwrite=False refuses BEFORE touching existing file; mid-write failure rolls back prior files!
        existing = self.job / "keep.obj"
        existing.write_bytes(b"ORIGINAL_OBJ")
        sidecar = self.job / "keep.mtl"
        sidecar.write_bytes(b"ORIGINAL_MTL")
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_ov:
                io_commit.run_export_now(
                    live_scene, vl, [fake_obj],
                    {"path": str(existing), "format": "OBJ", "selection_only": True, "overwrite": False},
                    disk_journal=[], use_selection=True, exporter_fn=_fake_exporter,
                )
        self.assertEqual(c_ov.exception.code, "VALIDATION")
        self.assertEqual(existing.read_bytes(), b"ORIGINAL_OBJ")

        # Simulate mid-write os.replace failure on 2nd file: 1st file must roll back cleanly!
        fail_journal = []
        real_replace = os.replace
        calls = {"n": 0}

        def _flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated disk full")
            return real_replace(src, dst)

        with path_guard.server_confinement(self.job), patch("os.replace", side_effect=_flaky_replace):
            with self.assertRaises(OSError):
                io_commit.run_export_now(
                    live_scene, vl, [fake_obj],
                    {"path": str(existing), "format": "OBJ", "selection_only": True, "overwrite": True},
                    disk_journal=fail_journal, use_selection=True, exporter_fn=_fake_exporter,
                )
        self.assertEqual(commit_hooks.rollback_disk(fail_journal), [])
        self.assertEqual(existing.read_bytes(), b"ORIGINAL_OBJ")
        self.assertEqual(sidecar.read_bytes(), b"ORIGINAL_MTL")

        # Hidden or unresolved target raises STALE_DEPENDENCY, NEVER flips use_sel to False
        hidden_obj = SimpleNamespace(name="Hidden", session_uid=102, hide_viewport=True, hide_select=False)
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_hid:
                io_commit.run_export_now(
                    SimpleNamespace(objects=[hidden_obj]), vl, [hidden_obj],
                    {"path": str(self.job / "h.obj"), "format": "OBJ", "selection_only": True},
                    disk_journal=[], use_selection=True, exporter_fn=_fake_exporter,
                )
        self.assertEqual(c_hid.exception.code, "STALE_DEPENDENCY")

    def test_texture_bake_spec_hydration_unpack_and_disk_rollback(self):
        # 1. Spec refuses pack_image=False + save_path=None and declares "materials" in mutations
        self.assertIn("materials", bake_spec.V330_TEXTURE_BAKE_MUTATIONS["texture_bake"])
        rules = bake_spec.v330_texture_bake_spec_rules()
        bad_bake = _validate({"bake_type": "DIFFUSE", "pack_image": False}, bake_spec.TEXTURE_BAKE_SCHEMA, "texture_bake")
        with self.assertRaises(RefusalError) as ctx:
            rules["texture_bake"]({"kind": "texture_bake", "target": "o1", "parameters": bad_bake}, {})
        self.assertEqual(ctx.exception.code, "VALIDATION")

        # 2. Publish resolves strictly via stage scene anchor, saves, unpacks when requested_pack=False, and rolls back
        class _FakeImg:
            def __init__(self, name="BakeImg"):
                self.name = name
                self.session_uid = 777
                self.size = (4, 4)
                self.pixels = [1.0] * 64
                self.use_fake_user = False
                self.filepath = ""
                self.filepath_raw = ""
                self.file_format = "PNG"
                self.source = "GENERATED"
                self.packed_file = object()

            def save(self):
                Path(self.filepath_raw).write_bytes(b"\x89PNG_BAKED_DATA")

            def unpack(self, method="REMOVE"):
                self.packed_file = None

        img = _FakeImg()
        save_fp = self.job / "bakes" / "diff.png"
        stage = SimpleNamespace(
            scene={"_angelo_v330_bake_img_0": img},
            extras={
                "v330_keep_images": ["_angelo_v330_bake_img_0"],
                "v330_pending_image_saves": [{
                    "image_name": img.name,
                    "scene_anchor_key": "_angelo_v330_bake_img_0",
                    "save_path": str(save_fp),
                    "file_format": "PNG",
                    "requested_pack": False,
                    "overwrite": True,
                }],
            },
        )
        disk_journal, field_journal, keep_roots = [], [], []
        # Test _apply_keep_images journals use_fake_user BEFORE mutating
        commit_hooks._apply_keep_images(stage, field_journal, keep_roots)
        self.assertTrue(img.use_fake_user)
        self.assertIn((img, "use_fake_user", False), field_journal)
        img.use_fake_user = False
        field_journal.clear()

        with path_guard.server_confinement(self.job):
            saved = bake_ops.publish_texture_bake_saves(stage, None, disk_journal, field_journal=field_journal, keep_roots=keep_roots)
        self.assertEqual(len(saved), 1)
        self.assertTrue(save_fp.is_file())
        self.assertIsNone(img.packed_file)
        self.assertEqual(img.filepath, str(save_fp))
        self.assertEqual(img.filepath_raw, str(save_fp))
        self.assertEqual(img.source, "FILE")
        self.assertIn((img, "use_fake_user", False), field_journal)

        # Rollback deletes baked file and created parent dir
        self.assertEqual(commit_hooks.rollback_disk(disk_journal), [])
        self.assertFalse(save_fp.exists())
        self.assertFalse((self.job / "bakes").exists())

        # Missing anchor refuses with STALE_DEPENDENCY (no global name fallback!)
        broken_stage = SimpleNamespace(
            scene={},
            extras={"v330_pending_image_saves": [{
                "image_name": img.name, "scene_anchor_key": "_missing", "save_path": str(save_fp),
            }]},
        )
        with path_guard.server_confinement(self.job):
            with self.assertRaises(RefusalError) as c_miss:
                bake_ops.publish_texture_bake_saves(broken_stage, None, [], field_journal=[])
        self.assertEqual(c_miss.exception.code, "STALE_DEPENDENCY")

    def test_collection_export_bystander_drift_refused_and_tracked_attrs_expanded(self):
        # Verify _TRACKED_ATTRS covers all required writable bpy.data ID collections
        for attr in ("objects", "meshes", "materials", "images", "textures", "collections",
                     "actions", "armatures", "cameras", "lights", "curves", "node_groups",
                     "worlds", "speakers", "lightprobes", "lattices", "grease_pencils",
                     "texts", "fonts", "sounds", "volumes", "libraries", "shape_keys"):
            self.assertIn(attr, io_ops._TRACKED_ATTRS)

        # Verify collection export uses col.all_objects scoped to live_scene and refuses bystander mutation
        bystander = SimpleNamespace(
            name="Chair", session_uid=201, type="MESH", location=(0.0, 0.0, 0.0),
            rotation_euler=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), hide_viewport=False, hide_select=False,
            data=SimpleNamespace(vertices=[1, 2, 3], polygons=[1]),
        )
        other_scene_obj = SimpleNamespace(
            name="OtherScene", session_uid=202, type="MESH", location=(0.0, 0.0, 0.0),
            rotation_euler=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), hide_viewport=False, hide_select=False,
            data=SimpleNamespace(vertices=[1], polygons=[1]),
        )
        props_col = SimpleNamespace(name="Props", session_uid=301, children=[], all_objects=[bystander, other_scene_obj], objects=[bystander])
        master_col = SimpleNamespace(name="Scene Collection", session_uid=300, children=[props_col])
        live_scene = SimpleNamespace(name="Live", collection=master_col, objects=[bystander])
        ctx = SimpleNamespace(
            scene=SimpleNamespace(name="__angelo_stage_1", objects=[]),
            controller=SimpleNamespace(scene=live_scene),
            scene_handles=frozenset({"scn:0"}), originals={}, objects={}, aliases={}, extras={},
        )
        with path_guard.server_confinement(self.job):
            out = io_ops.apply_asset_export(
                ctx, None,
                {"kind": "asset_export", "target": "scn:0", "parameters": {"path": "out/props.obj", "collection": "Props"}},
            )
        self.assertTrue(out["deferred_to_commit"])
        self.assertTrue(out["target_read_only"])
        self.assertEqual(out["exported_objects"], ["Chair"])  # Scoped strictly to live_scene (excludes other_scene_obj!)
        pending = ctx.extras["v330_pending_exports"][0]
        self.assertEqual(pending["scope_mode"], "COLLECTION")
        self.assertEqual(pending["target_specs"], [])
        self.assertIn("201", pending["bound_collection_members"])

        # Mutating bystander between staging and commit triggers STALE_DEPENDENCY
        bystander.location = (5.0, 0.0, 0.0)
        stage = SimpleNamespace(extras=ctx.extras, originals={}, objects={}, scene=ctx.scene, context=ctx)
        with self.assertRaises(RefusalError) as c_drift:
            io_commit._resolve_export_live_targets(stage, {}, live_scene, pending)
        self.assertEqual(c_drift.exception.code, "STALE_DEPENDENCY")

        # Verify _charge_work_counts charges both context.work_counts and extras
        ctx_wc = SimpleNamespace(work_counts={"vertices": 10, "edges": 20, "faces": 5}, action_budget={"vertices": 10, "faces": 5}, extras={})
        io_ops._charge_work_counts(ctx_wc, 100, 200, 50, [])
        self.assertEqual(ctx_wc.work_counts, {"vertices": 110, "edges": 220, "faces": 55})
        self.assertEqual(ctx_wc.action_budget, {"vertices": 110, "faces": 55})

    def test_program_commit_runs_rollback_disk_before_writes_reraise(self):
        src = (ADDON_PARENT / "angelo_agent" / "program_commit.py").read_text(encoding="utf-8")
        publish_idx = src.index("v330_commit_hooks.publish(")
        verify_idx = src.index("program_preimages.verify_live(")
        except_idx = src.index("except BaseException as error:")
        rb_disk_idx = src.index("v330_commit_hooks.rollback_disk(disk_journal)")
        writes_idx = src.index("if writes:\n                raise", except_idx)
        self.assertLess(verify_idx, publish_idx)
        self.assertLess(publish_idx, except_idx)
        self.assertLess(except_idx, rb_disk_idx)
        self.assertLess(rb_disk_idx, writes_idx)


if __name__ == "__main__":
    unittest.main()
