# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender regression tests for the v4.0.0 production crash fixes.

Run against a built Angelo binary::

    <Angelo> --background --factory-startup --disable-autoexec \\
        --python-exit-code 1 --python tests/python/angelo_agent/test_blender_v400_crash_fixes.py
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import ctypes
import subprocess
import tempfile
import unittest
from pathlib import Path

import bpy
import imbuf

ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = ROOT / "scripts/addons_core"


class V400CrashFixesTests(unittest.TestCase):
    def test_1_status_text_set_with_null_window_or_screen_does_not_crash(self):
        """Regression for Windows 0x1e7 crash in WM_window_status_area_find / WorkspaceStatus."""
        ws = bpy.context.workspace
        self.assertIsNotNone(ws)
        ws.status_text_set("Angelo v4.0.0 status check")
        ws.status_text_set(None)
        ws.status_text_set(lambda header, ctx: None)
        ws.status_text_set(None)
        with bpy.context.temp_override(window=None, screen=None, area=None, region=None):
            ws.status_text_set("Null window/screen status")
            ws.status_text_set(None)

    def test_2_assetshelf_registration_and_properties_roundtrip(self):
        """Regression for AssetShelf.bl_idname / type-> NULL dereference in rna_ui.cc."""
        class VIEW3D_AST_v400_crash_test(bpy.types.AssetShelf):
            bl_idname = "VIEW3D_AST_v400_crash_test"
            bl_space_type = 'VIEW_3D'
            bl_options = {'NO_ASSET_DRAG'}
            bl_default_preview_size = 64
            bl_activate_operator = "object.select_all"
            bl_drag_operator = ""

            @classmethod
            def poll(cls, context):
                return True

        bpy.utils.register_class(VIEW3D_AST_v400_crash_test)
        try:
            self.assertEqual(VIEW3D_AST_v400_crash_test.bl_rna.identifier, "VIEW3D_AST_v400_crash_test")
            self.assertEqual(VIEW3D_AST_v400_crash_test.bl_idname, "VIEW3D_AST_v400_crash_test")
            self.assertEqual(VIEW3D_AST_v400_crash_test.bl_space_type, 'VIEW_3D')
            self.assertEqual(VIEW3D_AST_v400_crash_test.bl_default_preview_size, 64)
            self.assertEqual(VIEW3D_AST_v400_crash_test.bl_activate_operator, "object.select_all")
            self.assertIn("bl_idname", bpy.types.AssetShelf.bl_rna.properties)
        finally:
            bpy.utils.unregister_class(VIEW3D_AST_v400_crash_test)

        # Read bl_idname across all screens' asset shelves if any exist (including unregistered types).
        for screen in bpy.data.screens:
            for area in screen.areas:
                for region in area.regions:
                    shelf = getattr(region, "active_asset_shelf", None)
                    if shelf is not None:
                        _ = shelf.bl_idname
                        _ = shelf.bl_space_type
                        _ = shelf.bl_options
                        _ = shelf.bl_default_preview_size
                        _ = shelf.bl_activate_operator
                        _ = shelf.bl_drag_operator

    def test_3_openimageio_malformed_images_fail_cleanly_without_abort(self):
        """Regression for uncaught OpenImageIO / libheif C++ exceptions in openimageio_support.cc."""
        malformed_samples = {
            "corrupt.heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic\x00\x00\x00\xffmeta\xff\xff\xff\xff",
            "corrupt.heif": b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00mif1heic\x00\x00\x00\x10meta\x00\x00\x00\x00",
            "corrupt.avif": b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1miaf\x00\x00\x00\x08meta",
            "corrupt.exr": b"\x76\x2f\x31\x01\x02\x00\x00\x00" + b"\xff" * 48,
            "corrupt.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10\x08\x06\x00\x00\x00",
            "corrupt.tif": b"II*\x00\x08\x00\x00\x00\xff\xff\xff\xff",
            "corrupt.webp": b"RIFF\x20\x00\x00\x00WEBPVP8 \x10\x00\x00\x00\xff\xff\xff\xff",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, payload in malformed_samples.items():
                path = Path(tmp) / name
                path.write_bytes(payload)
                with self.subTest(sample=name):
                    try:
                        img = imbuf.load(str(path))
                        if img is not None:
                            img.free()
                    except Exception:
                        pass
                    try:
                        bl_img = bpy.data.images.load(str(path), check_existing=False)
                        _ = list(bl_img.size)
                        bpy.data.images.remove(bl_img)
                    except Exception:
                        pass

    def test_4_live_shader_state_and_context_guards(self):
        """Regression for _angelo_live.shader_state cache/null safety and live_draw GPU context guard."""
        import _bpy
        live = getattr(_bpy, "_angelo_live", None)
        if live is None:
            self.skipTest("_angelo_live not present")
        depsgraph = bpy.context.evaluated_depsgraph_get()
        res1 = live.shader_state(depsgraph)
        self.assertIsNotNone(res1)
        self.assertIsInstance(res1, tuple)

        # Create a material, evaluate, query, remove, re-evaluate, query again (no stale pointer).
        mat = bpy.data.materials.new("V400CrashTestMat")
        mat.use_nodes = True
        cube = bpy.data.objects.get("Cube")
        if cube is not None and cube.type == 'MESH':
            cube.data.materials.append(mat)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        res2 = live.shader_state(depsgraph, world=True)
        self.assertIsNotNone(res2)
        if cube is not None and cube.type == 'MESH':
            cube.data.materials.clear()
        bpy.data.materials.remove(mat)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        res3 = live.shader_state(depsgraph, world=True)
        self.assertIsNotNone(res3)

    def test_5_headless_background_eevee_render_never_initializes_nsapp(self):
        """Regression for macOS HIServices!_RegisterApplication SIGABRT in background renders."""
        scene = bpy.context.scene
        scene.render.engine = 'BLENDER_EEVEE'
        scene.render.resolution_x = 64
        scene.render.resolution_y = 64
        scene.render.resolution_percentage = 100
        scene.eevee.taa_render_samples = 1
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "headless_eevee.png"
            scene.render.filepath = str(out_path)
            scene.render.image_settings.file_format = 'PNG'
            bpy.ops.render.render(write_still=True)
            self.assertTrue(out_path.is_file(), "Headless EEVEE render did not write output PNG")
            self.assertGreater(out_path.stat().st_size, 100)

        if sys.platform == "darwin":
            # Verify [NSApplication sharedApplication] was never called (NSApp global must stay NULL).
            appkit = ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
            nsapp = ctypes.c_void_p.in_dll(appkit, "NSApp")
            self.assertIsNone(
                nsapp.value,
                "NSApp was initialized during --background EEVEE render (would abort under headless HIServices)!",
            )

    def _run_fresh_blender_expr(self, expr, timeout=90):
        """Spawn a brand-new Angelo subprocess so process-global lazy init bugs (e.g. OpenVDB) are never masked."""
        cmd = [
            bpy.app.binary_path,
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python-expr",
            expr,
        ]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

    def test_6_openvdb_lazy_init_fresh_process_all_entry_points(self):
        """Regression for GitHub Issue #14: OpenVDB entry points crashing before BKE_volumes_init()."""
        if not bpy.app.build_options.openvdb:
            self.skipTest("Build compiled with WITH_OPENVDB=OFF")

        addons_core_str = str(_ADDONS_CORE)
        cases = {
            "mesh_to_volume_modifier": """
import bpy
cube = bpy.data.objects['Cube']
vol = bpy.data.volumes.new('V')
vo = bpy.data.objects.new('V', vol)
bpy.context.collection.objects.link(vo)
m = vo.modifiers.new('M2V', 'MESH_TO_VOLUME')
m.object = cube
dg = bpy.context.evaluated_depsgraph_get()
ev = vo.evaluated_get(dg)
ev.data.grids.load()
assert len(ev.data.grids) >= 1, f'Expected >=1 grid, got {len(ev.data.grids)}'
print('OK_MESH_TO_VOLUME_MOD')
""",
            "geonodes_mesh_to_volume": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_M2V', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi = nt.nodes.new('NodeGroupInput')
go = nt.nodes.new('NodeGroupOutput')
m2v = nt.nodes.new('GeometryNodeMeshToVolume')
v2m = nt.nodes.new('GeometryNodeVolumeToMesh')
nt.links.new(gi.outputs[0], m2v.inputs['Mesh'])
nt.links.new(m2v.outputs['Volume'], v2m.inputs['Volume'])
nt.links.new(v2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'MeshToVolume->VolumeToMesh produced 0 vertices'
print('OK_GN_MESH_TO_VOLUME')
""",
            "geonodes_mesh_to_sdf_grid": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_M2SDF', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi = nt.nodes.new('NodeGroupInput')
go = nt.nodes.new('NodeGroupOutput')
m2s = nt.nodes.new('GeometryNodeMeshToSDFGrid')
g2m = nt.nodes.new('GeometryNodeGridToMesh')
nt.links.new(gi.outputs[0], m2s.inputs['Mesh'])
nt.links.new(m2s.outputs['SDF Grid'], g2m.inputs['Grid'])
nt.links.new(g2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'MeshToSDFGrid->GridToMesh produced 0 vertices'
print('OK_GN_MESH_TO_SDF_GRID')
""",
            "geonodes_points_to_volume": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_P2V', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi = nt.nodes.new('NodeGroupInput')
go = nt.nodes.new('NodeGroupOutput')
m2p = nt.nodes.new('GeometryNodeMeshToPoints')
p2v = nt.nodes.new('GeometryNodePointsToVolume')
v2m = nt.nodes.new('GeometryNodeVolumeToMesh')
nt.links.new(gi.outputs[0], m2p.inputs['Mesh'])
nt.links.new(m2p.outputs['Points'], p2v.inputs['Points'])
nt.links.new(p2v.outputs['Volume'], v2m.inputs['Volume'])
nt.links.new(v2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'PointsToVolume->VolumeToMesh produced 0 vertices'
print('OK_GN_POINTS_TO_VOLUME')
""",
            "geonodes_points_to_sdf_grid": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_P2SDF', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi = nt.nodes.new('NodeGroupInput')
go = nt.nodes.new('NodeGroupOutput')
m2p = nt.nodes.new('GeometryNodeMeshToPoints')
p2s = nt.nodes.new('GeometryNodePointsToSDFGrid')
g2m = nt.nodes.new('GeometryNodeGridToMesh')
nt.links.new(gi.outputs[0], m2p.inputs['Mesh'])
nt.links.new(m2p.outputs['Points'], p2s.inputs['Points'])
nt.links.new(p2s.outputs['SDF Grid'], g2m.inputs['Grid'])
nt.links.new(g2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'PointsToSDFGrid->GridToMesh produced 0 vertices'
print('OK_GN_POINTS_TO_SDF_GRID')
""",
            "geonodes_volume_cube": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_VCube', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
go = nt.nodes.new('NodeGroupOutput')
vc = nt.nodes.new('GeometryNodeVolumeCube')
vc.inputs['Resolution X'].default_value = 8
vc.inputs['Resolution Y'].default_value = 8
vc.inputs['Resolution Z'].default_value = 8
v2m = nt.nodes.new('GeometryNodeVolumeToMesh')
nt.links.new(vc.outputs['Volume'], v2m.inputs['Volume'])
nt.links.new(v2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'VolumeCube->VolumeToMesh produced 0 vertices'
print('OK_GN_VOLUME_CUBE')
""",
            "geonodes_cube_grid_topology": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_CubeGridTopo', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
go = nt.nodes.new('NodeGroupOutput')
cgt = nt.nodes.new('GeometryNodeCubeGridTopology')
cgt.inputs['Resolution X'].default_value = 6
cgt.inputs['Resolution Y'].default_value = 6
cgt.inputs['Resolution Z'].default_value = 6
g2p = nt.nodes.new('GeometryNodeGridToPoints')
nt.links.new(cgt.outputs['Topology'], g2p.inputs['Grid'])
nt.links.new(g2p.outputs['Points'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert ev is not None
print('OK_GN_CUBE_GRID_TOPOLOGY')
""",
            "geonodes_grid_solve_poisson": """
import bpy
cube = bpy.data.objects['Cube']
nt = bpy.data.node_groups.new('GN_Poisson', 'GeometryNodeTree')
nt.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
nt.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi = nt.nodes.new('NodeGroupInput')
go = nt.nodes.new('NodeGroupOutput')
m2s = nt.nodes.new('GeometryNodeMeshToSDFGrid')
m2s.inputs['Voxel Size'].default_value = 0.25
ps = nt.nodes.new('GeometryNodeGridSolvePoisson')
ps.inputs['Max Iterations'].default_value = 5
g2m = nt.nodes.new('GeometryNodeGridToMesh')
nt.links.new(gi.outputs[0], m2s.inputs['Mesh'])
nt.links.new(m2s.outputs['SDF Grid'], ps.inputs['Grid'])
nt.links.new(ps.outputs['Solution'], g2m.inputs['Grid'])
nt.links.new(g2m.outputs['Mesh'], go.inputs[0])
mod = cube.modifiers.new('GN', 'NODES')
mod.node_group = nt
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert ev is not None
print('OK_GN_POISSON')
""",
            "voxel_remesh_fresh_process": """
import bpy
cube = bpy.data.objects['Cube']
rem = cube.modifiers.new('Remesh', 'REMESH')
rem.mode = 'VOXEL'
rem.voxel_size = 0.2
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 20, 'Voxel remesh produced too few vertices'
print('OK_VOXEL_REMESH')
""",
            "volume_save_fresh_process": """
import tempfile, bpy
from pathlib import Path
vol = bpy.data.volumes.new('EmptyVol')
with tempfile.TemporaryDirectory() as td:
    vdb_path = Path(td) / 'empty.vdb'
    vol.grids.save(str(vdb_path))
    assert vdb_path.is_file(), 'Volume.grids.save did not create VDB file'
print('OK_VOLUME_SAVE')
""",
            "fracture_edge_damage_fresh_process": f"""
import sys, bpy
if {addons_core_str!r} not in sys.path:
    sys.path.insert(0, {addons_core_str!r})
from angelo_agent.fracture_damage_ops import run_fracture_edge_damage
cube = bpy.data.objects['Cube']
res = run_fracture_edge_damage(
    cube,
    {{'operation': 'APPLY', 'preset': 'CONCRETE_BLOCK', 'edge_damage': True, 'chip_depth': 0.025}},
    activate_gizmo=False,
)
assert isinstance(res, dict) and res.get('applied') is not False, f'fracture_edge_damage failed: {{res}}'
dg = bpy.context.evaluated_depsgraph_get()
ev = cube.evaluated_get(dg)
assert len(ev.data.vertices) > 0, 'fracture_edge_damage evaluated to 0 vertices'
print('OK_FRACTURE_EDGE_DAMAGE')
""",
        }

        if bpy.app.build_options.cycles:
            cases["cycles_heterogeneous_volume_sdf_fresh_process"] = """
import tempfile, bpy
from pathlib import Path
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x = 32
scene.render.resolution_y = 32
cube = bpy.data.objects['Cube']
mat = bpy.data.materials.new('HetVolMat')
mat.use_nodes = True
nt = mat.node_tree
nt.nodes.clear()
out = nt.nodes.new('ShaderNodeOutputMaterial')
vol = nt.nodes.new('ShaderNodeVolumePrincipled')
noise = nt.nodes.new('ShaderNodeTexNoise')
nt.links.new(noise.outputs['Fac'], vol.inputs['Density'])
nt.links.new(vol.outputs['Volume'], out.inputs['Volume'])
cube.data.materials.clear()
cube.data.materials.append(mat)
with tempfile.TemporaryDirectory() as td:
    fp = Path(td) / 'hetvol.png'
    scene.render.filepath = str(fp)
    bpy.ops.render.render(write_still=True)
    assert fp.is_file() and fp.stat().st_size > 50
print('OK_CYCLES_HET_VOL')
"""

        for name, expr in cases.items():
            with self.subTest(openvdb_entry=name):
                proc = self._run_fresh_blender_expr(expr)
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"Fresh-process OpenVDB case '{name}' crashed/failed (rc={proc.returncode}):\n"
                    f"STDOUT:\n{proc.stdout[-1200:]}\nSTDERR:\n{proc.stderr[-1200:]}",
                )

    def test_7_openimageio_python_handle_lifecycle_does_not_crash(self):
        """Regression for prod crash c4e7826e: PNG_pvt::write_rows NULL deref via OpenImageIO Python."""
        import addon_utils
        import numpy as np

        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
        import OpenImageIO as oiio

        spec = oiio.ImageSpec(4, 4, 3, "uint8")
        pixels = np.zeros((4, 4, 3), dtype=np.uint8)
        pixels[..., 0] = 200
        scanline = np.zeros((4, 3), dtype=np.uint8)

        with tempfile.TemporaryDirectory() as tmp:
            bad_path = str(Path(tmp) / "missing_dir" / "cannot_open.png")
            good_path = str(Path(tmp) / "valid_roundtrip.png")

            # 1) ImageOutput before open(), after failed open(), and after close() must return False cleanly.
            out_unopened = oiio.ImageOutput.create(good_path)
            self.assertIsNotNone(out_unopened)
            self.assertFalse(out_unopened.write_image(pixels))
            self.assertFalse(out_unopened.write_scanline(0, 0, scanline))
            self.assertFalse(out_unopened.write_scanlines(0, 2, 0, pixels[:2]))
            self.assertFalse(out_unopened.write_tile(0, 0, 0, pixels))
            self.assertFalse(out_unopened.write_tiles(0, 4, 0, 4, 0, 1, pixels))
            self.assertFalse(out_unopened.set_thumbnail(oiio.ImageBuf()))
            self.assertTrue(out_unopened.close())

            out_failed = oiio.ImageOutput.create(bad_path)
            self.assertIsNotNone(out_failed)
            self.assertFalse(out_failed.open(bad_path, spec))
            self.assertFalse(out_failed.write_image(pixels))
            self.assertFalse(out_failed.write_scanline(0, 0, scanline))
            self.assertTrue(out_failed.close())

            # 2) Valid write -> close -> redundant close -> post-close write must succeed then safely return False.
            out_ok = oiio.ImageOutput.create(good_path)
            self.assertTrue(out_ok.open(good_path, spec))
            self.assertTrue(out_ok.write_image(pixels))
            self.assertTrue(out_ok.close())
            self.assertTrue(out_ok.close())
            self.assertFalse(out_ok.write_image(pixels))
            self.assertTrue(Path(good_path).is_file())

            # 3) ImageInput valid read -> close -> post-close reads/seek must safely return None/False.
            inp = oiio.ImageInput.open(good_path)
            self.assertIsNotNone(inp)
            arr = inp.read_image("uint8")
            self.assertIsNotNone(arr)
            self.assertEqual(arr.shape, (4, 4, 3))
            self.assertEqual(int(arr[0, 0, 0]), 200)
            self.assertTrue(inp.close())
            self.assertTrue(inp.close())
            self.assertIsNone(inp.read_image())
            self.assertIsNone(inp.read_scanline(0))
            self.assertIsNone(inp.read_scanlines(0, 2))
            self.assertIsNone(inp.read_tile(0, 0, 0))
            self.assertIsNone(inp.read_tiles(0, 4, 0, 4, 0, 1))
            self.assertFalse(inp.seek_subimage(0, 0))

            # 4) Unopened ImageInput.create() and copy_image with closed input must not crash.
            inp_unopened = oiio.ImageInput.create(good_path)
            self.assertIsNotNone(inp_unopened)
            self.assertIsNone(inp_unopened.read_image())
            self.assertFalse(inp_unopened.seek_subimage(0, 0))
            self.assertTrue(inp_unopened.close())

            out_copy = oiio.ImageOutput.create(str(Path(tmp) / "copy.png"))
            self.assertTrue(out_copy.open(str(Path(tmp) / "copy.png"), spec))
            self.assertFalse(out_copy.copy_image(inp))
            self.assertFalse(out_copy.copy_image(arg0=inp))
            self.assertTrue(out_copy.close())

            # 5) Weakref tracker GC churn check (no leaks or stale pointer hits).
            for i in range(40):
                p = str(Path(tmp) / f"churn_{i}.png")
                w = oiio.ImageOutput.create(p)
                self.assertTrue(w.open(p, spec))
                self.assertTrue(w.write_image(pixels))
                self.assertTrue(w.close())
                del w

    def test_8_cycles_openimageio_malformed_textures_do_not_crash(self):
        """Regression for uncaught C++ OIIO exceptions in Cycles image_metadata.cpp / image_oiio.cpp."""
        if not bpy.app.build_options.cycles:
            self.skipTest("Build compiled with WITH_CYCLES=OFF")

        malformed = {
            "bad.heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic\x00\x00\x00\xffmeta\xff\xff\xff\xff",
            "bad.avif": b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1miaf\x00\x00\x00\x08meta",
            "bad.exr": b"\x76\x2f\x31\x01\x02\x00\x00\x00" + b"\xff" * 48,
            "bad.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10\x08\x06\x00\x00\x00",
            "bad.tif": b"II*\x00\x08\x00\x00\x00\xff\xff\xff\xff",
        }
        scene = bpy.context.scene
        old_engine = scene.render.engine
        old_x, old_y = scene.render.resolution_x, scene.render.resolution_y
        try:
            scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 1
            scene.cycles.use_denoising = False
            scene.render.resolution_x = 32
            scene.render.resolution_y = 32
            cube = bpy.data.objects.get("Cube")
            with tempfile.TemporaryDirectory() as tmp:
                for fname, payload in malformed.items():
                    tex_path = Path(tmp) / fname
                    tex_path.write_bytes(payload)
                    mat = bpy.data.materials.new(f"BadTex_{fname}")
                    mat.use_nodes = True
                    nt = mat.node_tree
                    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
                    tex = nt.nodes.new("ShaderNodeTexImage")
                    img = bpy.data.images.new(f"Img_{fname}", width=4, height=4)
                    img.source = "FILE"
                    img.filepath = str(tex_path)
                    tex.image = img
                    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
                    if cube is not None:
                        cube.data.materials.clear()
                        cube.data.materials.append(mat)
                    out_png = Path(tmp) / f"render_{fname}.png"
                    scene.render.filepath = str(out_png)
                    bpy.ops.render.render(write_still=True)
                    self.assertTrue(out_png.is_file())
                    if cube is not None:
                        cube.data.materials.clear()
                    bpy.data.materials.remove(mat)
                    bpy.data.images.remove(img)
        finally:
            scene.render.engine = old_engine
            scene.render.resolution_x = old_x
            scene.render.resolution_y = old_y

    def test_9_object_select_all_null_context_overrides_do_not_crash(self):
        """Regression for prod crash 16dcd1bc: base_deselect_all_ex NULL deref with null view_layer/scene."""
        overrides = [
            {"view_layer": None},
            {"scene": None},
            {"view_layer": None, "scene": None},
        ]
        for ov in overrides:
            with self.subTest(override=ov):
                with bpy.context.temp_override(**ov):
                    self.assertFalse(bpy.ops.object.select_all.poll())
                    try:
                        res = bpy.ops.object.select_all(action="DESELECT")
                        self.assertEqual(res, {"CANCELLED"})
                    except RuntimeError:
                        pass
                    try:
                        res = bpy.ops.object.select_all(action="TOGGLE")
                        self.assertEqual(res, {"CANCELLED"})
                    except RuntimeError:
                        pass
                    self.assertFalse(bpy.ops.object.select_by_type.poll())
                    self.assertFalse(bpy.ops.object.select_random.poll())

        # Normal selection still works cleanly.
        self.assertTrue(bpy.ops.object.select_all.poll())
        bpy.ops.object.select_all(action="DESELECT")
        self.assertEqual(len(bpy.context.selected_objects), 0)
        bpy.ops.object.select_all(action="SELECT")
        self.assertGreater(len(bpy.context.selected_objects), 0)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(V400CrashFixesTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_V400_CRASH_FIXES_OK")
