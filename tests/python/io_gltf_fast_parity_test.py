# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Comprehensive parity & safety tests for the glTF/GLB fast export path vs stock Python."""

import json
import math
import os
import pathlib
import struct
import sys
import tempfile
import unittest

import bpy
import bmesh
from mathutils import Vector

from io_scene_gltf2.blender.exp import primitive_extract
from io_scene_gltf2.io.exp import export as gltf_io_export
from io_scene_gltf2.blender.exp.exporter import GlTF2Exporter
from io_scene_gltf2.io.com import gltf2_io


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _cold_meshes():
    """Drop every mesh's cached normals and triangulation, so an export starts as a fresh one does: the export
    before it never warms the caches the next one reads (a cached face normal can change a concave face's
    triangulation)."""
    for mesh in bpy.data.meshes:
        mesh.update()
    bpy.context.view_layer.update()


def _export_glb_now(filepath, **kwargs):
    _cold_meshes()
    params = dict(
        filepath=str(filepath),
        export_format='GLB',
        export_yup=True,
        export_normals=True,
        export_texcoords=True,
        export_materials='EXPORT',
    )
    params.update(kwargs)
    res = bpy.ops.export_scene.gltf(**params)
    assert res == {'FINISHED'}, f"Export failed: {res}"


def _read_glb_json_and_bin(filepath):
    data = pathlib.Path(filepath).read_bytes()
    magic, version, total_len = struct.unpack_from('<3I', data, 0)
    assert magic == 0x46546C67, f"Bad GLB magic: {magic:#x}"
    assert version == 2
    assert total_len == len(data)
    json_len, json_type = struct.unpack_from('<2I', data, 12)
    assert json_type == 0x4E4F534A
    json_bytes = data[20:20 + json_len]
    gltf = json.loads(json_bytes.decode('utf-8'))
    bin_bytes = b''
    bin_offset = 20 + json_len
    if bin_offset < len(data):
        bin_len, bin_type = struct.unpack_from('<2I', data, bin_offset)
        assert bin_type == 0x004E4942
        bin_bytes = data[bin_offset + 8:bin_offset + 8 + bin_len]
    return gltf, bin_bytes


def _extract_triangles_from_glb(filepath):
    """Parse triangle soup (sorted per primitive by position/normal/uvs) directly from GLB."""
    gltf, bin_bytes = _read_glb_json_and_bin(filepath)
    accessors = gltf.get('accessors', [])
    buffer_views = gltf.get('bufferViews', [])

    comp_fmt = {
        5120: ('b', 1),
        5121: ('B', 1),
        5122: ('h', 2),
        5123: ('H', 2),
        5125: ('I', 4),
        5126: ('f', 4),
    }
    type_cnt = {
        'SCALAR': 1,
        'VEC2': 2,
        'VEC3': 3,
        'VEC4': 4,
    }

    def read_accessor(acc_idx):
        acc = accessors[acc_idx]
        bv = buffer_views[acc['bufferView']]
        fmt_ch, comp_sz = comp_fmt[acc['componentType']]
        cnt = type_cnt[acc['type']]
        base = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        stride = bv.get('byteStride', comp_sz * cnt)
        out = []
        s = struct.Struct(f'<{cnt}{fmt_ch}')
        for i in range(acc['count']):
            vals = s.unpack_from(bin_bytes, base + i * stride)
            out.append(vals[0] if cnt == 1 else vals)
        return out

    prims_out = []
    for mesh in gltf.get('meshes', []):
        for prim in mesh.get('primitives', []):
            attrs = prim['attributes']
            pos = read_accessor(attrs['POSITION'])
            nor = read_accessor(attrs['NORMAL']) if 'NORMAL' in attrs else None
            uvs = []
            uv_i = 0
            while f'TEXCOORD_{uv_i}' in attrs:
                uvs.append(read_accessor(attrs[f'TEXCOORD_{uv_i}']))
                uv_i += 1
            indices = read_accessor(prim['indices']) if 'indices' in prim else list(range(len(pos)))
            tris = []
            for t in range(0, len(indices), 3):
                tri = []
                for k in range(3):
                    vi = indices[t + k]
                    v_tuple = [tuple(round(c, 5) for c in pos[vi])]
                    if nor is not None:
                        v_tuple.append(tuple(round(c, 4) for c in nor[vi]))
                    for uv in uvs:
                        v_tuple.append(tuple(round(c, 5) for c in uv[vi]))
                    tri.append(tuple(v_tuple))
                # Canonicalize cyclic rotation of triangle vertices to keep orientation.
                rot0 = tuple(tri)
                rot1 = (tri[1], tri[2], tri[0])
                rot2 = (tri[2], tri[0], tri[1])
                tris.append(min(rot0, rot1, rot2))
            tris.sort()
            prims_out.append({
                'material': prim.get('material'),
                'index_component_type': accessors[prim['indices']]['componentType'] if 'indices' in prim else None,
                'tris': tris,
            })
    prims_out.sort(key=lambda p: (p['material'] if p['material'] is not None else -1, len(p['tris']), p['tris'][0] if p['tris'] else ()))
    return gltf, prims_out


def _assert_fast_vs_stock_parity(testcase, tmp_dir, name, export_kwargs=None, expect_fast=True, build=None):
    """Exports twice (native, then stock) and compares. With ``build``, each export gets a scene built afresh by it,
    so no cache of the first export (a mesh's triangulation, say) is there for the second."""
    export_kwargs = export_kwargs or {}

    def _export_glb(filepath, **kwargs):
        if build is not None:
            _clear_scene()
            build()
        _export_glb_now(filepath, **kwargs)

    fast_path = pathlib.Path(tmp_dir) / f'{name}_fast.glb'
    stock_path = pathlib.Path(tmp_dir) / f'{name}_stock.glb'

    old_env = os.environ.get('ANGELO_GLTF_DISABLE_FAST_PATH')
    try:
        os.environ.pop('ANGELO_GLTF_DISABLE_FAST_PATH', None)
        primitive_extract._LAST_FAST_PATH_USED = None
        _export_glb(fast_path, **export_kwargs)
        testcase.assertEqual(
            primitive_extract._LAST_FAST_PATH_USED,
            expect_fast,
            f"Expected _LAST_FAST_PATH_USED={expect_fast} for {name}",
        )

        os.environ['ANGELO_GLTF_DISABLE_FAST_PATH'] = '1'
        primitive_extract._LAST_FAST_PATH_USED = None
        _export_glb(stock_path, **export_kwargs)
        testcase.assertFalse(primitive_extract._LAST_FAST_PATH_USED)
    finally:
        if old_env is None:
            os.environ.pop('ANGELO_GLTF_DISABLE_FAST_PATH', None)
        else:
            os.environ['ANGELO_GLTF_DISABLE_FAST_PATH'] = old_env

    # The native extractor writes the stock exporter's file, byte for byte: same vertex order, indices, bounds (and
    # where it falls back, both are the stock exporter's).
    testcase.assertEqual(fast_path.read_bytes(), stock_path.read_bytes(), f"{name}: native file differs from stock")

    fast_gltf, fast_prims = _extract_triangles_from_glb(fast_path)
    stock_gltf, stock_prims = _extract_triangles_from_glb(stock_path)

    testcase.assertEqual(len(fast_prims), len(stock_prims), f"Primitive count mismatch for {name}")
    for idx, (fp, sp) in enumerate(zip(fast_prims, stock_prims)):
        testcase.assertEqual(fp['material'], sp['material'], f"Material mismatch on prim {idx}")
        testcase.assertEqual(
            fp['index_component_type'],
            sp['index_component_type'],
            f"Index componentType mismatch on prim {idx}",
        )
        testcase.assertEqual(len(fp['tris']), len(sp['tris']), f"Tri count mismatch on prim {idx}")
        for ti, (ft, st) in enumerate(zip(fp['tris'], sp['tris'])):
            for vi in range(3):
                testcase.assertEqual(len(ft[vi]), len(st[vi]))
                for ai in range(len(ft[vi])):
                    for ci in range(len(ft[vi][ai])):
                        testcase.assertAlmostEqual(
                            ft[vi][ai][ci],
                            st[vi][ai][ci],
                            delta=1e-4,
                            msg=f"{name} prim {idx} tri {ti} vert {vi} attr {ai} comp {ci}",
                        )
    return fast_gltf, stock_gltf


# Run in a fresh Blender: exports the default scene's cube and prints which extractor the export used. primitive_extract
# is imported after the export, so it reads the very module the exporter ran.
_DEFAULT_PROBE = """
import json, os, sys, tempfile, bpy
bpy.ops.preferences.addon_enable(module="io_scene_gltf2")
from io_scene_gltf2.blender.exp import primitive_extract
primitive_extract._LAST_FAST_PATH_USED = "not extracted"   # a sentinel: an export that never extracts keeps it
with tempfile.TemporaryDirectory() as tmp:
    result = bpy.ops.export_scene.gltf(filepath=os.path.join(tmp, "probe.glb"), export_format="GLB")
assert result == {"FINISHED"}, result
print("__DEFAULT__" + json.dumps({"native": primitive_extract._GLTF_FAST is not None,
                                  "used": primitive_extract._LAST_FAST_PATH_USED}))
"""


def _fresh_export(disable):
    """Which extractor a fresh process's export used with ANGELO_GLTF_DISABLE_FAST_PATH set to ``disable`` (None:
    unset)."""
    import subprocess
    env = dict(os.environ)
    env.pop("ANGELO_GLTF_DISABLE_FAST_PATH", None)
    if disable is not None:
        env["ANGELO_GLTF_DISABLE_FAST_PATH"] = disable
    done = subprocess.run(
        [bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "1",
         "--python-expr", _DEFAULT_PROBE],
        env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise AssertionError("the probe failed (exit %d):\n%s\n%s" % (done.returncode, done.stdout, done.stderr))
    for line in done.stdout.splitlines():
        if line.startswith("__DEFAULT__"):
            return json.loads(line[len("__DEFAULT__"):])
    raise AssertionError("the probe printed no result (exit %d):\n%s\n%s" % (done.returncode, done.stdout, done.stderr))


class GltfFastDefaultTest(unittest.TestCase):
    """The default as a person's process sees it, never a test's assignment to the module (which GltfFastParityTest
    makes for itself): the native extractor, whose files are the stock exporter's byte for byte, unless the environment
    turns it off."""

    def test_unset_exports_through_the_native_extractor(self):
        self.assertEqual(_fresh_export(None), {"native": True, "used": True})

    def test_disabled_exports_through_the_stock_extractor(self):
        self.assertEqual(_fresh_export("1"), {"native": True, "used": False})


class GltfFastParityTest(unittest.TestCase):
    def setUp(self):
        _clear_scene()
        # Each case runs on the native module itself, whatever the process's environment says.
        self._stock_fast = primitive_extract._GLTF_FAST
        primitive_extract._GLTF_FAST = primitive_extract._native_fast()

    def tearDown(self):
        primitive_extract._GLTF_FAST = self._stock_fast

    def test_khr_materials_unlit_export(self):
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        mat = bpy.data.materials.new("UnlitMat")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        bg = nt.nodes.new('ShaderNodeBackground')
        bg.inputs['Color'].default_value = (0.2, 0.7, 0.4, 1.0)
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        nt.links.new(bg.outputs['Background'], out.inputs['Surface'])
        obj.data.materials.append(mat)

        with tempfile.TemporaryDirectory() as tmp:
            fast_gltf, stock_gltf = _assert_fast_vs_stock_parity(self, tmp, "unlit")
            self.assertIn("KHR_materials_unlit", fast_gltf.get("extensionsUsed", []))
            self.assertEqual(fast_gltf["materials"][0]["extensions"]["KHR_materials_unlit"], {})
            self.assertEqual(
                fast_gltf["materials"][0]["extensions"],
                stock_gltf["materials"][0]["extensions"],
            )

    def test_high_valence_pole_multi_uv_and_yup_false(self):
        # 64-segment UV sphere creates a 64-valence pole (>16 chain spillover) with distinct UVs.
        bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=16)
        obj = bpy.context.active_object
        mesh = obj.data
        uv2 = mesh.uv_layers.new(name="UVMap2")
        for li, loop in enumerate(mesh.loops):
            uv2.data[li].uv = (math.sin(li * 0.13) * 0.5 + 0.5, math.cos(li * 0.07) * 0.5 + 0.5)
        # Mix smooth and flat faces to stress split normal deduplication at poles.
        for pi, poly in enumerate(mesh.polygons):
            poly.use_smooth = (pi % 3 != 0)

        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "pole_yup_true", {'export_yup': True})
            _assert_fast_vs_stock_parity(self, tmp, "pole_yup_false", {'export_yup': False})

    def test_u16_and_u32_index_boundary(self):
        # Construct meshes right at 65535 (u16 max) and 65536 (u32) unique vertices.
        for verts_x, verts_y, expected_comp in [(255, 257, 5123), (256, 256, 5125)]:
            _clear_scene()
            # Grid has verts_x * verts_y vertices (255*257 = 65535, 256*256 = 65536).
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=verts_x - 1, y_subdivisions=verts_y - 1)
            obj = bpy.context.active_object
            for poly in obj.data.polygons:
                poly.use_smooth = True
            self.assertEqual(len(obj.data.vertices), verts_x * verts_y)

            with tempfile.TemporaryDirectory() as tmp:
                fast_gltf, _ = _assert_fast_vs_stock_parity(
                    self, tmp, f"boundary_{verts_x}x{verts_y}", {'export_texcoords': False}
                )
                idx_acc = fast_gltf['meshes'][0]['primitives'][0]['indices']
                self.assertEqual(fast_gltf['accessors'][idx_acc]['componentType'], expected_comp)

    def test_multi_material_many_small_buckets_and_none_mode(self):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=25, y_subdivisions=25)
        obj = bpy.context.active_object
        mesh = obj.data
        # Create 280 materials (>256) so both small-bucket Map path and large-bucket TLS path run.
        for i in range(280):
            m = bpy.data.materials.new(f"Mat_{i:03d}")
            m.diffuse_color = ((i % 7) / 7.0, ((i // 7) % 7) / 7.0, 0.5, 1.0)
            mesh.materials.append(m)
        for pi, poly in enumerate(mesh.polygons):
            if pi < 279:
                poly.material_index = pi
            else:
                poly.material_index = 279

        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "multimat_280", {'export_materials': 'EXPORT'})
            _assert_fast_vs_stock_parity(self, tmp, "multimat_none", {'export_materials': 'NONE'})

    def test_dense_multi_material_buckets_share_vertices(self):
        # Over 4,096 triangles, so material buckets are extracted in parallel; neighbouring faces take different
        # materials, so the buckets share vertices (each worker's table must start clean for every bucket).
        def build():
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=80, y_subdivisions=80)
            mesh = bpy.context.active_object.data
            for i in range(6):
                mesh.materials.append(bpy.data.materials.new(f"Dense_{i}"))
            for pi, poly in enumerate(mesh.polygons):
                poly.material_index = (pi * 5 + pi // 80) % 6
                poly.use_smooth = pi % 4 != 0
            self.assertGreater(len(mesh.polygons) * 2, 4096)
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "dense_multimat", {'export_materials': 'EXPORT'}, build=build)
            _assert_fast_vs_stock_parity(self, tmp, "dense_multimat_shared",
                                         {'export_materials': 'EXPORT', 'export_shared_accessors': True}, build=build)

    def test_concave_face_with_a_reversed_face_normal(self):
        # A concave pentagon whose custom face normal points down: the stock exporter reads normals before it
        # triangulates, and so must the native one (the face normal cache steers a concave face's triangulation).
        def build():
            mesh = bpy.data.meshes.new("Concave")
            mesh.from_pydata([(0, 0, 0), (2, 0, 0), (2, 2, 0), (1, 0.6, 0), (0, 2, 0)], [], [(0, 1, 2, 3, 4)])
            mesh.update()
            attribute = mesh.attributes.new("custom_normal", 'FLOAT_VECTOR', 'FACE')
            attribute.data[0].vector = (0.0, 0.0, -1.0)
            bpy.context.scene.collection.objects.link(bpy.data.objects.new("Concave", mesh))
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "concave_reversed", build=build)

    def test_overflowing_normal_length(self):
        # A corner normal whose squared length overflows: stock divides by the infinite length and makes the zero
        # vector +Z; the native path writes the same.
        def build():
            bpy.ops.mesh.primitive_plane_add()
            attribute = bpy.context.active_object.data.attributes.new("custom_normal", 'FLOAT_VECTOR', 'CORNER')
            for corner in attribute.data:
                corner.vector = (1e20, 0.0, 0.0)
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "overflowing_normal", build=build)

    def test_game_physics_keeps_the_native_path_and_the_same_file(self):
        # The exporter's own game-physics extension is added to every export: a marked mesh exports natively, and
        # its physics comes out the same either way.
        def build():
            bpy.ops.mesh.primitive_cube_add()
            obj = bpy.context.active_object
            obj.angelo_physics.body = "RIGID"
            obj.angelo_physics.shape = "BOX"
        with tempfile.TemporaryDirectory() as tmp:
            fast_gltf, _ = _assert_fast_vs_stock_parity(self, tmp, "physics_marked", build=build)
            # The cube moves (dynamic) and collides through a box shape (OMI physics).
            shapes = fast_gltf.get("extensions", {}).get("OMI_physics_shape", {}).get("shapes", [])
            self.assertEqual([shape.get("type") for shape in shapes], ["box"])
            # The cube's own node moves (dynamic), and the box collider is the cube's: on that node or on a node the
            # exporter adds directly under it.
            nodes = fast_gltf.get("nodes", [])
            cube, = (node for node in nodes if node.get("name") == "Cube")
            body = cube.get("extensions", {}).get("OMI_physics_body", {})
            self.assertEqual(body.get("motion", {}).get("type"), "dynamic", cube)
            owned = [cube] + [nodes[child] for child in cube.get("children", [])]
            colliders = [node["extensions"]["OMI_physics_body"]["collider"].get("shape") for node in owned
                         if "collider" in node.get("extensions", {}).get("OMI_physics_body", {})]
            self.assertEqual(colliders, [0], owned)
            others = [node for node in nodes if node not in owned and node.get("extensions", {}).get("OMI_physics_body")]
            self.assertEqual(others, [])
            # The cube is the only node that moves (a child the exporter adds carries the collider, never motion).
            moving = [node.get("name") for node in nodes
                      if "motion" in node.get("extensions", {}).get("OMI_physics_body", {})]
            self.assertEqual(moving, ["Cube"], moving)
            # Physics bodies sit only on the cube and on the node holding its collider; a child holder carries the
            # collider alone.
            holders = [node for node in owned if "collider" in node.get("extensions", {}).get("OMI_physics_body", {})]
            with_body = [node for node in nodes if node.get("extensions", {}).get("OMI_physics_body")]
            self.assertEqual(sorted(id(node) for node in with_body), sorted({id(cube), *(id(h) for h in holders)}),
                             [node.get("name") for node in with_body])
            for holder in holders:
                if holder is not cube:
                    self.assertEqual(set(holder["extensions"]["OMI_physics_body"]), {"collider"}, holder)

    def test_an_outside_extension_sends_the_export_to_the_stock_path(self):
        # An extension from outside the exporter can change what extraction reads (here a material hook): the export
        # takes the stock path, and the hook's effect reaches the file.
        import io_scene_gltf2.angelo_physics as physics

        class OutsideExtension:
            def gather_material_hook(self, gltf2_material, blender_material, export_settings):
                gltf2_material.extras = {"outside_hook": True}

        bpy.ops.mesh.primitive_cube_add()
        bpy.context.active_object.data.materials.append(bpy.data.materials.new("Hooked"))
        disable = os.environ.pop('ANGELO_GLTF_DISABLE_FAST_PATH', None)
        real = physics.export_extension
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # The same cube exports natively without the outside extension...
                primitive_extract._LAST_FAST_PATH_USED = None
                _export_glb_now(pathlib.Path(tmp) / "inside.glb")
                self.assertIs(primitive_extract._LAST_FAST_PATH_USED, True)
                # ...and through the stock path with it.
                physics.export_extension = OutsideExtension
                path = pathlib.Path(tmp) / "outside.glb"
                primitive_extract._LAST_FAST_PATH_USED = None
                _export_glb_now(path)
                self.assertIs(primitive_extract._LAST_FAST_PATH_USED, False)
                gltf, _ = _read_glb_json_and_bin(path)
                self.assertEqual(gltf["materials"][0].get("extras"), {"outside_hook": True})
        finally:
            physics.export_extension = real
            if disable is not None:
                os.environ['ANGELO_GLTF_DISABLE_FAST_PATH'] = disable

    def test_a_subnormal_y_goes_through_the_stock_path(self):
        # Y-up negates Y; stock does it with a multiply, which reads a subnormal as zero where Blender flushes
        # subnormals: the native path leaves such a mesh to stock, so the file is stock's either way.
        def build():
            bpy.ops.mesh.primitive_plane_add()
            mesh = bpy.context.active_object.data
            # Written as raw float32 bits (a Python float would pass through flushing arithmetic), then read back.
            import numpy as np
            coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", coords)
            coords.view(np.uint32)[1] = 0x00400000   # vertex 0's Y
            mesh.vertices.foreach_set("co", coords)
            stored = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", stored)
            self.assertEqual(int(stored.view(np.uint32)[1]), 0x00400000)
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "subnormal_y", expect_fast=False, build=build)

    def test_a_subnormal_y_on_a_loose_vertex_goes_through_the_stock_path(self):
        # The check covers every position, not only those an emitted triangle reads: here the plane's faces are
        # ordinary and only a loose vertex (not exported: loose points are off) holds the subnormal Y.
        def build():
            bpy.ops.mesh.primitive_plane_add()
            mesh = bpy.context.active_object.data
            import numpy as np
            mesh.vertices.add(1)
            coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", coords)
            loose = len(mesh.vertices) - 1
            coords[loose * 3:loose * 3 + 3] = (2.0, 0.0, 0.5)
            coords.view(np.uint32)[loose * 3 + 1] = 0x00400000
            mesh.vertices.foreach_set("co", coords)
            mesh.update()
            stored = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", stored)
            self.assertEqual(int(stored.view(np.uint32)[loose * 3 + 1]), 0x00400000)
            self.assertEqual(len(mesh.polygons), 1)
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "subnormal_loose_y", expect_fast=False, build=build)

    def test_a_subnormal_y_on_a_mesh_with_no_faces_goes_through_the_stock_path(self):
        # A mesh of loose vertices only (none exported: loose points and edges are off) is judged by the same scan.
        def build():
            import numpy as np
            mesh = bpy.data.meshes.new("Loose")
            mesh.from_pydata([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], [], [])
            coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", coords)
            coords.view(np.uint32)[4] = 0x00400000   # vertex 1's Y
            mesh.vertices.foreach_set("co", coords)
            mesh.update()
            stored = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", stored)
            self.assertEqual(int(stored.view(np.uint32)[4]), 0x00400000)
            self.assertEqual(len(mesh.polygons), 0)
            obj = bpy.data.objects.new("Loose", mesh)
            bpy.context.scene.collection.objects.link(obj)
        with tempfile.TemporaryDirectory() as tmp:
            _assert_fast_vs_stock_parity(self, tmp, "subnormal_no_faces", expect_fast=False, build=build)

    def test_fallback_eligibility_skips_native_extraction(self):
        _gltf_fast = primitive_extract._GLTF_FAST
        self.assertIsNotNone(_gltf_fast)

        # Case 1: Vertex color attribute -> must skip native extraction completely.
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        obj.data.color_attributes.new(name="Col", type='BYTE_COLOR', domain='CORNER')

        orig_extract = _gltf_fast.extract_mesh_primitives
        called = {'count': 0}

        class _Proxy:
            def get_used_material_indices(self, m):
                return _gltf_fast.get_used_material_indices(m)

            def extract_mesh_primitives(self, *args, **kwargs):
                called['count'] += 1
                return orig_extract(*args, **kwargs)

        old_mod = primitive_extract._GLTF_FAST
        primitive_extract._GLTF_FAST = _Proxy()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                _assert_fast_vs_stock_parity(
                    self, tmp, "vc_fallback", {'export_vertex_color': 'MATERIAL'}, expect_fast=False
                )
            self.assertEqual(called['count'], 0, "Native extraction must not run when VC falls back")
        finally:
            primitive_extract._GLTF_FAST = old_mod

    def test_nonfinite_and_negative_material_index_and_reentrant_iterable(self):
        _gltf_fast = primitive_extract._GLTF_FAST
        self.assertIsNotNone(_gltf_fast)

        # Non-finite coordinate -> extract_mesh_primitives returns None (safe fallback).
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.active_object
        mesh = obj.data
        mesh.vertices[0].co.x = float('nan')
        res = _gltf_fast.extract_mesh_primitives(mesh, True, [], True, True, False)
        self.assertIsNone(res)

        mesh.vertices[0].co.x = float('inf')
        res_inf = _gltf_fast.extract_mesh_primitives(mesh, True, [], True, True, False)
        self.assertIsNone(res_inf)

        # Restore finite coordinate and test reentrant uv_names iterable mutating mesh during arg parse.
        mesh.vertices[0].co.x = 1.0

        class MutatingIterable:
            def __iter__(self):
                bm = bmesh.new()
                bm.to_mesh(mesh)
                bm.free()
                yield "UVMap"

        # Mesh was cleared to 0 vertices during arg parsing BEFORE Mesh* fetch -> must safely
        # return empty primitive list ([], None) rather than crashing or reading stale mesh spans.
        res_mut = _gltf_fast.extract_mesh_primitives(
            mesh, True, MutatingIterable(), True, True, False
        )
        self.assertEqual(res_mut, ([], None))

        # Negative material index -> extract_mesh_primitives returns None (safe fallback).
        _clear_scene()
        bpy.ops.mesh.primitive_cube_add()
        mesh2 = bpy.context.active_object.data
        mat_attr = mesh2.attributes.new("material_index", 'INT', 'FACE')
        mat_attr.data.foreach_set("value", [-1] + [0] * (len(mesh2.polygons) - 1))
        self.assertIsNone(_gltf_fast.get_used_material_indices(mesh2))
        self.assertIsNone(
            _gltf_fast.extract_mesh_primitives(mesh2, True, [], True, True, False)
        )

    def test_glb_atomic_write_and_chunk_overflow_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = pathlib.Path(tmp) / "existing.glb"
            sentinel = b"EXISTING_VALID_GLB_SENTINEL"
            out_path.write_bytes(sentinel)

            # Oversized length (> 0xFFFFFFFF) must raise ValueError before touching target file.
            class FakeHugeBytes(bytes):
                def __len__(self):
                    return 0x1_0000_0000

            with self.assertRaises(ValueError):
                gltf_io_export.save_gltf(
                    {"asset": {"version": "2.0"}},
                    {
                        "gltf_format": "GLB",
                        "gltf_filepath": str(out_path),
                        "gltf_user_extensions": [],
                    },
                    None,
                    FakeHugeBytes(b"abcd"),
                )
            self.assertEqual(out_path.read_bytes(), sentinel)
            self.assertEqual(list(pathlib.Path(tmp).iterdir()), [out_path])

    def test_exporter_lookup_sync_after_finalize_buffer(self):
        from io_scene_gltf2.io.exp.binary_data import BinaryData

        exporter = GlTF2Exporter({
            'gltf_copyright': '',
            'gltf_format': 'GLB',
            'gltf_filepath': '/tmp/dummy.glb',
            'gltf_filedirectory': '/tmp',
            'gltf_binaryfilename': 'dummy.bin',
            'gltf_user_extensions': [],
            'gltf_meshopt_compression': False,
            'gltf_meshopt_extension': None,
            'gltf_trs_w_animation_pointer': False,
        })
        # Add a BufferView backed by BinaryData through add_scene/buffer so finalize_buffer
        # appends a Buffer directly to exporter.glTF.buffers.
        acc = gltf2_io.Accessor(
            buffer_view=BinaryData(b'\x00' * 16),
            byte_offset=None,
            component_type=5126,
            count=4,
            extensions=None,
            extras=None,
            max=[0.0],
            min=[0.0],
            name="test_acc",
            normalized=None,
            sparse=None,
            type="SCALAR",
        )
        node = gltf2_io.Node(
            camera=None,
            children=None,
            extensions={'TEST_acc': {'acc': acc}},
            extras=None,
            matrix=None,
            mesh=None,
            name="test_node",
            rotation=None,
            scale=None,
            skin=None,
            translation=None,
            weights=None,
        )
        scene = gltf2_io.Scene(extensions=None, extras=None, name="S", nodes=[node])
        exporter.add_scene(scene, active=True)
        exporter.finalize_buffer('/tmp', is_glb=True)
        self.assertEqual(len(exporter.glTF.buffers), 1)
        # An extension referencing the buffer created during finalize_buffer must resolve to index
        # 0 via the synced lookup rather than appending a duplicate Buffer at index 1.
        exporter.glTF.extensions['TEST_ext'] = {'buf': exporter.glTF.buffers[0]}
        exporter.traverse_extensions()
        self.assertEqual(exporter.glTF.extensions['TEST_ext']['buf'], 0)
        self.assertEqual(len(exporter.glTF.buffers), 1)


def _make_pattern_image(name, width, height, *, seed=0, alpha=True, float_buffer=False,
                        colorspace='sRGB', alpha_val=1.0, save_path=None):
    import numpy as np
    img = bpy.data.images.new(name, width=width, height=height, alpha=alpha, float_buffer=float_buffer)
    img.colorspace_settings.name = colorspace
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    r = ((xs * (1.0 / max(1, width)) + 0.13 * seed) % 1.0)
    g = ((ys * (1.0 / max(1, height)) + 0.29 * seed) % 1.0)
    b = (((xs + ys) * (0.5 / max(1, width + height)) + 0.47 * seed) % 1.0)
    if callable(alpha_val):
        a = alpha_val(xs, ys)
    else:
        a = np.full((height, width), float(alpha_val), dtype=np.float32)
    buf = np.stack([r, g, b, a], axis=-1).astype(np.float32).ravel()
    img.pixels.foreach_set(buf)
    if save_path is not None:
        img.filepath_raw = str(save_path)
        img.file_format = 'PNG'
        img.save()
    return img


def _build_pbr_textured_scene(tmp_dir, *, save_on_disk=False, mismatch_sizes=False,
                              transparent_alpha=False, rgb2bw_alpha=False, float_tex=False,
                              duplicate_images=False):
    import numpy as np
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8)
    obj = bpy.context.active_object
    mat = bpy.data.materials.new("TexMat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]

    def add_tex(img, loc):
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.location = loc
        return node

    a_fn = (lambda xs, ys: np.clip(xs / 64.0, 0.0, 1.0)) if transparent_alpha else 1.0
    alb = _make_pattern_image(
        "Alb", 64, 64, seed=1, alpha=True, float_buffer=float_tex,
        alpha_val=a_fn, save_path=(pathlib.Path(tmp_dir) / "alb.png") if save_on_disk else None,
    )
    alb_node = add_tex(alb, (-400, 300))
    nt.links.new(alb_node.outputs["Color"], bsdf.inputs["Base Color"])
    if transparent_alpha:
        nt.links.new(alb_node.outputs["Alpha"], bsdf.inputs["Alpha"])
    elif rgb2bw_alpha:
        mask = _make_pattern_image(
            "Mask", 64, 64, seed=7, alpha=True,
            alpha_val=lambda xs, ys: np.clip(ys / 64.0, 0.0, 1.0),
        )
        mask.alpha_mode = 'STRAIGHT'
        mask_node = add_tex(mask, (-400, 180))
        nt.links.new(mask_node.outputs["Color"], bsdf.inputs["Alpha"])

    met_sz = (32, 32) if mismatch_sizes else (64, 64)
    met = _make_pattern_image(
        "Met", met_sz[0], met_sz[1], seed=2, alpha=False, colorspace='Non-Color',
        save_path=(pathlib.Path(tmp_dir) / "met.png") if save_on_disk else None,
    )
    rgh = _make_pattern_image(
        "Rgh", 64, 64, seed=3, alpha=False, colorspace='Non-Color',
        save_path=(pathlib.Path(tmp_dir) / "rgh.png") if save_on_disk else None,
    )
    nrm = _make_pattern_image(
        "Nrm", 64, 64, seed=4, alpha=False, colorspace='Non-Color',
        save_path=(pathlib.Path(tmp_dir) / "nrm.png") if save_on_disk else None,
    )
    nt.links.new(add_tex(met, (-400, 50)).outputs["Color"], bsdf.inputs["Metallic"])
    nt.links.new(add_tex(rgh, (-400, -100)).outputs["Color"], bsdf.inputs["Roughness"])
    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nt.links.new(add_tex(nrm, (-600, -250)).outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    obj.data.materials.append(mat)

    if duplicate_images:
        # Second object/material referencing a distinct Image datablock with identical pixels & base name.
        bpy.ops.mesh.primitive_cube_add(location=(3.0, 0.0, 0.0))
        obj2 = bpy.context.active_object
        mat2 = bpy.data.materials.new("TexMatDup")
        mat2.use_nodes = True
        nt2 = mat2.node_tree
        bsdf2 = nt2.nodes["Principled BSDF"]
        dup_img = _make_pattern_image("Alb.png", 64, 64, seed=1, alpha=True, alpha_val=1.0)
        n2 = nt2.nodes.new("ShaderNodeTexImage")
        n2.image = dup_img
        nt2.links.new(n2.outputs["Color"], bsdf2.inputs["Base Color"])
        obj2.data.materials.append(mat2)


class GltfFastImageParityTest(unittest.TestCase):
    """Byte-for-byte parity tests for native parallel glTF texture encoding vs stock Python."""

    def _assert_tex_parity(self, name, build_fn, export_kwargs):
        from io_scene_gltf2.blender.exp.material import encode_image
        with tempfile.TemporaryDirectory() as tmp:
            fast_path = pathlib.Path(tmp) / f"{name}_fast.glb"
            stock_path = pathlib.Path(tmp) / f"{name}_stock.glb"
            old_env = os.environ.get("ANGELO_GLTF_DISABLE_FAST_PATH")
            try:
                os.environ.pop("ANGELO_GLTF_DISABLE_FAST_PATH", None)
                encode_image._LAST_IMAGE_FAST_PATH_USED = None
                _clear_scene()
                build_fn(tmp)
                _export_glb_now(fast_path, **export_kwargs)
                self.assertTrue(
                    encode_image._LAST_IMAGE_FAST_PATH_USED,
                    f"Expected native image fast path to run for {name}",
                )

                os.environ["ANGELO_GLTF_DISABLE_FAST_PATH"] = "1"
                encode_image._LAST_IMAGE_FAST_PATH_USED = None
                _clear_scene()
                build_fn(tmp)
                _export_glb_now(stock_path, **export_kwargs)
                self.assertFalse(encode_image._LAST_IMAGE_FAST_PATH_USED)
            finally:
                if old_env is None:
                    os.environ.pop("ANGELO_GLTF_DISABLE_FAST_PATH", None)
                else:
                    os.environ["ANGELO_GLTF_DISABLE_FAST_PATH"] = old_env

            self.assertEqual(
                fast_path.read_bytes(),
                stock_path.read_bytes(),
                f"{name}: native textured GLB differs from stock",
            )

    def test_dirty_pbr_png_parity(self):
        self._assert_tex_parity(
            "dirty_pbr_png",
            lambda tmp: _build_pbr_textured_scene(tmp),
            {"export_image_format": "AUTO"},
        )

    def test_dirty_pbr_webp_parity(self):
        self._assert_tex_parity(
            "dirty_pbr_webp",
            lambda tmp: _build_pbr_textured_scene(tmp),
            {"export_image_format": "WEBP", "export_image_quality": 75},
        )

    def test_dirty_pbr_webp_lossless_parity(self):
        self._assert_tex_parity(
            "dirty_pbr_webp_lossless",
            lambda tmp: _build_pbr_textured_scene(tmp),
            {"export_image_format": "WEBP", "export_image_quality": 100},
        )

    def test_dirty_pbr_jpeg_parity(self):
        self._assert_tex_parity(
            "dirty_pbr_jpeg",
            lambda tmp: _build_pbr_textured_scene(tmp),
            {"export_image_format": "JPEG", "export_image_quality": 82},
        )

    def test_mismatched_orm_sizes_parity(self):
        self._assert_tex_parity(
            "mismatched_orm_sizes",
            lambda tmp: _build_pbr_textured_scene(tmp, mismatch_sizes=True),
            {"export_image_format": "AUTO"},
        )

    def test_transparent_and_rgb2bw_alpha_parity(self):
        self._assert_tex_parity(
            "transparent_alpha",
            lambda tmp: _build_pbr_textured_scene(tmp, transparent_alpha=True),
            {"export_image_format": "AUTO"},
        )
        self._assert_tex_parity(
            "rgb2bw_alpha",
            lambda tmp: _build_pbr_textured_scene(tmp, rgb2bw_alpha=True),
            {"export_image_format": "AUTO"},
        )

    def test_saved_on_disk_passthrough_and_reencode_parity(self):
        self._assert_tex_parity(
            "saved_png_passthrough",
            lambda tmp: _build_pbr_textured_scene(tmp, save_on_disk=True),
            {"export_image_format": "AUTO"},
        )
        self._assert_tex_parity(
            "saved_png_to_webp",
            lambda tmp: _build_pbr_textured_scene(tmp, save_on_disk=True),
            {"export_image_format": "WEBP", "export_image_quality": 80},
        )
        self._assert_tex_parity(
            "saved_png_to_jpeg",
            lambda tmp: _build_pbr_textured_scene(tmp, save_on_disk=True),
            {"export_image_format": "JPEG", "export_image_quality": 85},
        )

    def test_float_texture_and_duplicate_dedup_parity(self):
        self._assert_tex_parity(
            "float_tex_png",
            lambda tmp: _build_pbr_textured_scene(tmp, float_tex=True),
            {"export_image_format": "AUTO"},
        )
        self._assert_tex_parity(
            "duplicate_dedup",
            lambda tmp: _build_pbr_textured_scene(tmp, duplicate_images=True),
            {"export_image_format": "AUTO"},
        )

    def test_gltf_separate_and_unused_images_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            fast_dir = pathlib.Path(tmp) / "fast"
            stock_dir = pathlib.Path(tmp) / "stock"
            fast_dir.mkdir()
            stock_dir.mkdir()
            old_env = os.environ.get("ANGELO_GLTF_DISABLE_FAST_PATH")
            try:
                os.environ.pop("ANGELO_GLTF_DISABLE_FAST_PATH", None)
                _clear_scene()
                _build_pbr_textured_scene(tmp)
                _make_pattern_image("UnusedTex", 32, 32, seed=9, alpha=False)
                _export_glb_now(
                    fast_dir / "scene.gltf",
                    export_format="GLTF_SEPARATE",
                    export_unused_images=True,
                )

                os.environ["ANGELO_GLTF_DISABLE_FAST_PATH"] = "1"
                _clear_scene()
                _build_pbr_textured_scene(tmp)
                _make_pattern_image("UnusedTex", 32, 32, seed=9, alpha=False)
                _export_glb_now(
                    stock_dir / "scene.gltf",
                    export_format="GLTF_SEPARATE",
                    export_unused_images=True,
                )
            finally:
                if old_env is None:
                    os.environ.pop("ANGELO_GLTF_DISABLE_FAST_PATH", None)
                else:
                    os.environ["ANGELO_GLTF_DISABLE_FAST_PATH"] = old_env

            fast_files = sorted(p.name for p in fast_dir.iterdir())
            stock_files = sorted(p.name for p in stock_dir.iterdir())
            self.assertEqual(fast_files, stock_files)
            for fname in fast_files:
                self.assertEqual(
                    (fast_dir / fname).read_bytes(),
                    (stock_dir / fname).read_bytes(),
                    f"GLTF_SEPARATE file {fname} differs from stock",
                )


def main():
    argv = [sys.argv[0]]
    if '--' in sys.argv:
        argv += sys.argv[sys.argv.index('--') + 1:]
    unittest.main(argv=argv)


if __name__ == "__main__":
    main()
