# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 Wave 2A/2B/2C live Blender E2E, forced bundle hydration, rollback & security suite.

Exercises real ``native_programs`` staging, forced file-backed ``SuspendedStage`` hydration, commit,
fault-injected rollback (including settings-write disk rollback), confinement break-its (glTF ``data:``
and OBJ/MTL 4-way parser differentials), channel-scoped lossless drivers, zero-leak ``BOOLEAN(COLLECTION)``,
live GN spoof refusal, local-space ``VOXEL`` remesh bounds, ``mesh_loop_cut`` provenance, read-only
``frame_range`` unkeyed-edit refusal, and ``AngeloShim`` v2 human-edit conflict preservation.

Run in a disposable instance with the exact Angelo binary:
``--background --factory-startup --disable-autoexec --python-exit-code 1``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    measure_tool_ops,
    native_programs,
    scene_queries,
    scene_settings,
    script_angelo_shim,
    v300_path_guard,
    v330_commit_hooks,
    v330_live_gn_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from program_qa_helpers import commit_fixture_job, no_stages  # noqa: E402


def _reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _bind_obj(obj):
    win = bpy.context.window_manager.windows[0]
    return {"handle": scene_queries.object_handle(obj), "revision": scene_queries.object_revision(win, obj)}


def _run_program(args, *, force_hydrate=False, expect_fail=False):
    win = bpy.context.window_manager.windows[0]
    job = native_programs.begin(win, "angelo_scene_program", args)
    last = None
    for _ in range(256):
        last = job.poll()
        if last.get("ready_to_commit") or last.get("final") or last.get("status") in ("preview", "failed", "refused"):
            break
    if not last.get("ready_to_commit"):
        if expect_fail:
            return last
        raise RuntimeError(f"Program failed before commit: {last}")
    if force_hydrate:
        assert isinstance(job.stage, native_programs.SuspendedStage), f"Expected SuspendedStage, got {type(job.stage)}"
        assert no_stages(), "Expected zero resident stage scenes while suspended!"
    committed = commit_fixture_job(job)
    if expect_fail:
        assert not committed.get("success"), f"Expected commit failure, got: {committed}"
        return committed
    if not committed.get("success"):
        raise RuntimeError(f"Commit failed: {committed}")
    assert no_stages(), "Stage scene leaked after commit!"
    return committed


def _expect_refused(args, expected_codes=None):
    try:
        res = _run_program(args, expect_fail=True)
    except RefusalError as exc:
        if expected_codes is not None:
            assert exc.code in expected_codes, f"Expected code in {expected_codes}, got {exc.code!r} ({exc})"
        return {"success": False, "error_code": exc.code, "error": str(exc)}
    assert not res.get("success"), f"Expected refusal, got {res}"
    if expected_codes is not None:
        code = res.get("error_code") or res.get("refusal_code")
        assert code in expected_codes, f"Expected code in {expected_codes}, got {code!r} ({res})"
    return res


def test_1_asset_io_confinement_and_canonical_import():
    _reset()
    with tempfile.TemporaryDirectory(prefix="angelo_v330_e2e_io_") as td:
        job_dir = Path(td).resolve()
        outside = job_dir.parent / f"angelo_secret_{os.getpid()}.png"
        outside.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        try:
            with v300_path_guard.server_confinement(job_dir, allowed_input_roots=(job_dir,)):
                for i, bad_uri in enumerate([
                    f"DATA:/../../{outside.name}",
                    f" data:x/../../{outside.name}",
                    "data:x/../../../../etc/passwd",
                    "https://evil.invalid/a.bin",
                ]):
                    p = job_dir / f"bad_gltf_{i}.gltf"
                    p.write_text(json.dumps({
                        "asset": {"version": "2.0"},
                        "buffers": [{"uri": bad_uri, "byteLength": 16}],
                    }), encoding="utf-8")
                    _expect_refused({
                        "mode": "APPLY", "read_set": [], "write_set": [],
                        "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(p)}}],
                    }, expected_codes={"READ_ONLY"})

                (job_dir / "implicit.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
                (job_dir / "implicit.mtl").write_text(f"newmtl m\nmap_Kd {outside}\n", encoding="utf-8")
                _expect_refused({
                    "mode": "APPLY", "read_set": [], "write_set": [],
                    "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(job_dir / "implicit.obj")}}],
                }, expected_codes={"READ_ONLY"})

                mtl_payloads = [
                    f'newmtl m\nmap_Kd "{outside}"\n',
                    f"newmtl m\nmap_Kd -bm ../{outside.name}\n",
                    f"newmtl m\nmap_Kd -t 1 1 x {outside}\n",
                    f"newmtl m\nmap_Kd\x0b{outside}\n",
                ]
                for idx, mtl_text in enumerate(mtl_payloads):
                    mfile, ofile = job_dir / f"evil_{idx}.mtl", job_dir / f"evil_{idx}.obj"
                    mfile.write_text(mtl_text, encoding="utf-8")
                    ofile.write_text(f"mtllib {mfile.name}\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
                    _expect_refused({
                        "mode": "APPLY", "read_set": [], "write_set": [],
                        "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(ofile)}}],
                    }, expected_codes={"READ_ONLY"})

                qobj = job_dir / "quoted_mtllib.obj"
                qobj.write_text('mtllib "../outside.mtl"\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n', encoding="utf-8")
                _expect_refused({
                    "mode": "APPLY", "read_set": [], "write_set": [],
                    "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(qobj)}}],
                }, expected_codes={"READ_ONLY"})

                bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
                bpy.context.active_object.name = "PartA"
                bpy.ops.mesh.primitive_cube_add(size=1.0, location=(3, 0, 0))
                bpy.context.active_object.name = "PartB"
                multi_glb = job_dir / "multi.glb"
                bpy.ops.export_scene.gltf(filepath=str(multi_glb), export_format="GLB")

                _reset()
                r_unaliased = _run_program({
                    "mode": "APPLY", "read_set": [], "write_set": [],
                    "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(multi_glb)}}],
                }, force_hydrate=True)
                assert r_unaliased["success"]
                assert {"PartA", "PartB"}.issubset(set(bpy.context.scene.objects.keys()))

                _reset()
                r_col = _run_program({
                    "mode": "APPLY", "read_set": [], "write_set": [],
                    "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(multi_glb), "collection": "ImportedProps"}}],
                }, force_hydrate=True)
                assert r_col["success"]
                props_col = bpy.data.collections.get("ImportedProps")
                assert props_col is not None and {"PartA", "PartB"}.issubset(set(props_col.objects.keys()))
                assert "PartA" not in bpy.context.scene.collection.objects
                assert "PartB" not in bpy.context.scene.collection.objects
        finally:
            if outside.exists():
                outside.unlink()
    print("CHECK_1_ASSET_IO_CONFINEMENT_AND_IMPORT_OK")


def test_2_asset_export_scope_ordering_and_rollback():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    o1 = bpy.context.active_object
    o1.name = "OnlyMe"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(5, 0, 0))
    o2 = bpy.context.active_object
    o2.name = "LeaveOut"
    bpy.context.view_layer.update()

    with tempfile.TemporaryDirectory(prefix="angelo_v330_e2e_exp_") as td:
        job_dir = Path(td).resolve()
        with v300_path_guard.server_confinement(job_dir, allowed_input_roots=(job_dir,)):
            _expect_refused({
                "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(o1)],
                "operations": [{"kind": "asset_export", "target": scene_queries.object_handle(o1),
                                "parameters": {"path": str(job_dir / "addon.py"), "format": "OBJ"}}],
            }, expected_codes={"VALIDATION"})

            one_glb = job_dir / "only_o1.glb"
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(o1)],
                "operations": [{"kind": "asset_export", "target": scene_queries.object_handle(o1),
                                "parameters": {"path": str(one_glb), "format": "GLTF"}}],
            }, force_hydrate=True)
            assert one_glb.exists()
            _reset()
            bpy.ops.import_scene.gltf(filepath=str(one_glb))
            assert set(bpy.context.scene.objects.keys()) == {"OnlyMe"}

            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10, 0, 0))
            bpy.context.active_object.name = "Bystander"
            bpy.context.view_layer.update()
            alias_glb = job_dir / "new_alias.glb"
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [],
                "operations": [
                    {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "FreshBox", "alias": "fb", "size": 1.5}},
                    {"kind": "asset_export", "target": "$fb", "parameters": {"path": str(alias_glb), "format": "GLTF"}},
                ],
            }, force_hydrate=True)
            assert alias_glb.exists()
            _reset()
            bpy.ops.import_scene.gltf(filepath=str(alias_glb))
            assert set(bpy.context.scene.objects.keys()) == {"FreshBox"}

            _reset()
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            c = bpy.context.active_object
            c.name = "ExpCube"
            bpy.context.view_layer.update()
            orig_obj, orig_mtl = job_dir / "keep.obj", job_dir / "keep.mtl"
            orig_obj.write_bytes(b"# ORIGINAL OBJ\n")
            orig_mtl.write_bytes(b"# ORIGINAL MTL\n")
            new_sub = job_dir / "rollback_dir" / "nested.obj"

            real_pub = v330_commit_hooks.publish

            def _boom_after_publish(stage, originals, live_scene, view_layer, disk_journal, field_journal, keep_roots=None):
                real_pub(stage, originals, live_scene, view_layer, disk_journal, field_journal, keep_roots=keep_roots)
                assert orig_obj.read_bytes() != b"# ORIGINAL OBJ\n"
                assert new_sub.exists()
                raise RuntimeError("Injected post-publish fault")

            scn_h = scene_settings.scene_handle(bpy.context.scene)
            scn_bind = {"handle": scn_h, "revision": scene_settings.settings_revision(bpy.context.scene)}
            with patch.object(v330_commit_hooks, "publish", side_effect=_boom_after_publish):
                _run_program({
                    "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(c), scn_bind],
                    "operations": [
                        {"kind": "property_set", "target": scn_h, "parameters": {"values": {"frame_end": 120}}},
                        {"kind": "asset_export", "target": scene_queries.object_handle(c),
                         "parameters": {"path": str(orig_obj), "format": "OBJ", "overwrite": True}},
                        {"kind": "asset_export", "target": scene_queries.object_handle(c),
                         "parameters": {"path": str(new_sub), "format": "OBJ", "overwrite": True}},
                    ],
                }, force_hydrate=True, expect_fail=True)
            assert orig_obj.read_bytes() == b"# ORIGINAL OBJ\n"
            assert orig_mtl.read_bytes() == b"# ORIGINAL MTL\n"
            assert not new_sub.exists() and not new_sub.parent.exists()
    print("CHECK_2_ASSET_EXPORT_SCOPE_ORDER_AND_ROLLBACK_OK")


def test_3_texture_bake_hydration_empty_slot_and_rollback():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    cube = bpy.context.active_object
    cube.name = "EmptySlotCube"
    cube.data.materials.append(None)
    bpy.context.view_layer.update()

    with tempfile.TemporaryDirectory(prefix="angelo_v330_e2e_bake_") as td:
        job_dir = Path(td).resolve()
        out_png = job_dir / "baked_unpacked.png"
        with v300_path_guard.server_confinement(job_dir, allowed_input_roots=(job_dir,)):
            _expect_refused({
                "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(cube)],
                "operations": [{"kind": "texture_bake", "target": scene_queries.object_handle(cube),
                                "parameters": {"bake_type": "DIFFUSE", "pack_image": False}}],
            }, expected_codes={"VALIDATION"})

            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(cube)],
                "operations": [
                    {"kind": "uv_smart_project", "target": scene_queries.object_handle(cube), "parameters": {}},
                    {"kind": "texture_bake", "target": scene_queries.object_handle(cube),
                     "parameters": {"bake_type": "DIFFUSE", "image_name": "HydratedBake", "width": 64, "height": 64,
                                    "samples": 2, "pack_image": False, "save_path": str(out_png)}},
                ],
            }, force_hydrate=True)
            assert out_png.exists() and out_png.stat().st_size > 80
            bake_img = bpy.data.images.get("HydratedBake")
            assert bake_img is not None and bake_img.packed_file is None
            assert Path(bpy.path.abspath(bake_img.filepath)).resolve() == out_png.resolve()
            loaded = bpy.data.images.load(str(out_png), check_existing=False)
            assert max(loaded.pixels) > 0.0
            bpy.data.images.remove(loaded)

            pre_img_names = set(bpy.data.images.keys())
            sentinel_png = job_dir / "keep_bake.png"
            sentinel_png.write_bytes(b"SENTINEL_PNG_BYTES")
            real_pub = v330_commit_hooks.publish

            def _boom_bake(stage, originals, live_scene, view_layer, disk_journal, field_journal, keep_roots=None):
                real_pub(stage, originals, live_scene, view_layer, disk_journal, field_journal, keep_roots=keep_roots)
                raise RuntimeError("Injected bake rollback fault")

            with patch.object(v330_commit_hooks, "publish", side_effect=_boom_bake):
                _run_program({
                    "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(cube)],
                    "operations": [{"kind": "texture_bake", "target": scene_queries.object_handle(cube),
                                    "parameters": {"bake_type": "DIFFUSE", "image_name": "ShouldNotLeak", "width": 64, "height": 64,
                                                   "samples": 1, "pack_image": True, "save_path": str(sentinel_png)}}],
                }, force_hydrate=True, expect_fail=True)
            assert sentinel_png.read_bytes() == b"SENTINEL_PNG_BYTES"
            assert "ShouldNotLeak" not in bpy.data.images and set(bpy.data.images.keys()) == pre_img_names
    print("CHECK_3_TEXTURE_BAKE_HYDRATION_AND_ROLLBACK_OK")


def test_4_lossless_channel_scoped_drivers():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    cube = bpy.context.active_object
    cube.name = "DrivenCube"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2, 0, 0))
    ctrl = bpy.context.active_object
    ctrl.name = "CtrlCube"

    fc0 = cube.driver_add("location", 0)
    fc0.driver.type = "AVERAGE"
    fc0.driver.use_self = True
    v0 = fc0.driver.variables.new()
    v0.name, v0.type = "x", "TRANSFORMS"
    v0.targets[0].id = ctrl
    v0.targets[0].transform_type = "LOC_X"
    fc0.keyframe_points.insert(0.0, 0.0)
    kp1 = fc0.keyframe_points.insert(2.0, 5.0)
    kp1.interpolation = "LINEAR"
    nm = fc0.modifiers.new("NOISE")
    nm.scale, nm.strength = 3.5, 0.75
    bpy.context.view_layer.update()

    _expect_refused({
        "mode": "APPLY", "read_set": [_bind_obj(ctrl)], "write_set": [_bind_obj(cube)],
        "operations": [{"kind": "driver_set", "target": scene_queries.object_handle(cube),
                        "parameters": {"operation": "SET", "data_path": "location", "index": 1, "driver_type": "SCRIPTED",
                                       "expression": "a + " * 70 + "a",
                                       "variables": [{"name": "a", "type": "TRANSFORMS", "target": scene_queries.object_handle(ctrl), "transform_type": "LOC_X"}]}}],
    }, expected_codes={"VALIDATION"})

    _run_program({
        "mode": "APPLY", "read_set": [_bind_obj(ctrl)], "write_set": [_bind_obj(cube)],
        "operations": [{"kind": "driver_set", "target": scene_queries.object_handle(cube),
                        "parameters": {"operation": "SET", "data_path": "location", "index": 1, "driver_type": "AVERAGE",
                                       "scale": 2.0, "offset": 0.5, "clamp": [None, 10.0],
                                       "variables": [{"name": "d", "type": "LOC_DIFF",
                                                      "target": scene_queries.object_handle(ctrl),
                                                      "target2": scene_queries.object_handle(cube),
                                                      "transform_space": "LOCAL_SPACE"}]}}],
    }, force_hydrate=True)

    fc0_after = next(f for f in cube.animation_data.drivers if f.data_path == "location" and f.array_index == 0)
    assert fc0_after.driver.use_self is True and len(fc0_after.keyframe_points) == 3 and abs(fc0_after.keyframe_points[2].co.y - 5.0) < 1e-4
    noise_mods = [m for m in fc0_after.modifiers if m.type == "NOISE"]
    assert len(noise_mods) == 1 and abs(noise_mods[0].scale - 3.5) < 1e-4 and abs(noise_mods[0].strength - 0.75) < 1e-4
    fc1 = next(f for f in cube.animation_data.drivers if f.data_path == "location" and f.array_index == 1)
    assert fc1.driver.variables[0].targets[1].transform_space == "LOCAL_SPACE"

    _run_program({
        "mode": "APPLY", "read_set": [_bind_obj(ctrl)], "write_set": [_bind_obj(cube)],
        "operations": [{"kind": "driver_set", "target": scene_queries.object_handle(cube),
                        "parameters": {"operation": "SET", "data_path": "location", "index": 1, "driver_type": "SCRIPTED",
                                       "expression": "sin(x) * 2.0",
                                       "variables": [{"name": "x", "type": "TRANSFORMS", "target": scene_queries.object_handle(ctrl), "transform_type": "LOC_X"}]}}],
    }, force_hydrate=True)
    fc1_upd = next(f for f in cube.animation_data.drivers if f.data_path == "location" and f.array_index == 1)
    assert fc1_upd.driver.expression == "sin(x) * 2.0"

    with patch.object(v330_commit_hooks, "publish", side_effect=RuntimeError("Injected driver rollback fault")):
        _run_program({
            "mode": "APPLY", "read_set": [_bind_obj(ctrl)], "write_set": [_bind_obj(cube)],
            "operations": [{"kind": "driver_set", "target": scene_queries.object_handle(cube),
                            "parameters": {"operation": "SET", "data_path": "location", "index": 1, "driver_type": "SCRIPTED",
                                           "expression": "cos(x) * 9.0",
                                           "variables": [{"name": "x", "type": "TRANSFORMS", "target": scene_queries.object_handle(ctrl), "transform_type": "LOC_X"}]}}],
        }, force_hydrate=True, expect_fail=True)
    fc1_rb = next(f for f in cube.animation_data.drivers if f.data_path == "location" and f.array_index == 1)
    fc0_rb = next(f for f in cube.animation_data.drivers if f.data_path == "location" and f.array_index == 0)
    assert fc1_rb.driver.expression == "sin(x) * 2.0"
    assert fc0_rb.driver.use_self is True and len(fc0_rb.keyframe_points) == 3 and abs(fc0_rb.modifiers[0].scale - 3.5) < 1e-4
    print("CHECK_4_LOSSLESS_CHANNEL_SCOPED_DRIVERS_OK")


def test_5_boolean_collection_zero_leak_and_stale_refusal():
    _reset()
    cut_col = bpy.data.collections.new("LiveCutters")
    bpy.context.scene.collection.children.link(cut_col)
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(0.4, 0, 0))
    cutter = bpy.context.active_object
    cutter.name = "CutterA"
    for c in list(cutter.users_collection):
        c.objects.unlink(cutter)
    cut_col.objects.link(cutter)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    host = bpy.context.active_object
    host.name = "BoolHost"
    bpy.context.view_layer.update()

    _run_program({
        "mode": "APPLY", "read_set": [_bind_obj(cutter)], "write_set": [_bind_obj(host)],
        "operations": [{"kind": "modifier_add", "target": scene_queries.object_handle(host),
                        "parameters": {"type": "BOOLEAN", "name": "CutBool",
                                       "settings": {"operation": "DIFFERENCE", "operand_type": "COLLECTION", "collection": "LiveCutters"}}}],
    }, force_hydrate=True)
    assert host.modifiers["CutBool"].collection == cut_col
    assert not any(c.name.startswith("__angelo_bool_") for c in bpy.data.collections)
    assert not any(o.name.startswith("__angelo_bool_") for o in bpy.data.objects)

    _expect_refused({
        "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(host), _bind_obj(cutter)],
        "operations": [
            {"kind": "modifier_add", "target": scene_queries.object_handle(host),
             "parameters": {"type": "BOOLEAN", "name": "CutBool2",
                            "settings": {"operation": "DIFFERENCE", "operand_type": "COLLECTION", "collection": "LiveCutters"}}},
            {"kind": "modifier_add", "target": scene_queries.object_handle(cutter),
             "parameters": {"type": "BOOLEAN", "name": "SelfCut",
                            "settings": {"operation": "DIFFERENCE", "operand_type": "COLLECTION", "collection": "LiveCutters"}}},
        ],
    })

    win = bpy.context.window_manager.windows[0]
    job = native_programs.begin(win, "angelo_scene_program", {
        "mode": "APPLY", "read_set": [_bind_obj(cutter)], "write_set": [_bind_obj(host)],
        "operations": [{"kind": "transform", "target": scene_queries.object_handle(host), "parameters": {"location": [0, 0, 1]}}],
    })
    st = None
    for _ in range(64):
        st = job.poll()
        if st.get("ready_to_commit"):
            break
    assert st and st.get("ready_to_commit"), f"5c poll failed: {st}"
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(-0.3, 0, 0))
    extra = bpy.context.active_object
    extra.name = "ArtistExtraCutter"
    for c in list(extra.users_collection):
        c.objects.unlink(extra)
    cut_col.objects.link(extra)
    bpy.context.view_layer.update()
    assert not commit_fixture_job(job).get("success")
    print("CHECK_5_BOOLEAN_COLLECTION_ZERO_LEAK_AND_STALE_REFUSAL_OK")


def test_6_live_gn_voxel_array_loopcut_shapekey():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=100.0)
    big = bpy.context.active_object
    big.name = "CmAsset"
    big.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    _expect_refused({
        "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(big)],
        "operations": [{"kind": "mesh_remesh", "target": scene_queries.object_handle(big),
                        "parameters": {"mode": "VOXEL", "voxel_size": 0.01}}],
    }, expected_codes={"LIMIT_EXCEEDED"})

    _reset()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    cube.name = "CutCube"
    bpy.context.view_layer.update()
    r_lc = _run_program({
        "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(cube)],
        "operations": [
            {"kind": "mesh_loop_cut", "target": scene_queries.object_handle(cube),
             "parameters": {"edge_indices": [0], "cuts": 1, "offset": 0.0, "out": {"new_faces": "$split_faces"}}},
            {"kind": "mesh_extrude", "target": scene_queries.object_handle(cube),
             "parameters": {"selector": {"result_set": "$split_faces"}, "expect_count": 8, "translation": [0.0, 0.0, 0.1],
                            "index_scope": "CURRENT", "topology_step": 1}},
        ],
    }, force_hydrate=True)
    assert r_lc["success"]

    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    sk_obj = bpy.context.active_object
    sk_obj.name = "ExprHead"
    bpy.context.view_layer.update()
    rest_v0 = tuple(sk_obj.data.vertices[0].co)
    r_sk = _run_program({
        "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(sk_obj)],
        "operations": [
            {"kind": "shape_key_edit", "target": scene_queries.object_handle(sk_obj),
             "parameters": {"operation": "ADD", "name": "Smile"}},
            {"kind": "shape_key_edit", "target": scene_queries.object_handle(sk_obj),
             "parameters": {"operation": "SET_DELTAS", "name": "Smile", "mode": "SET", "deltas": [[0, 0.25, 0.0, 0.15]]}},
            {"kind": "shape_key_edit", "target": scene_queries.object_handle(sk_obj),
             "parameters": {"operation": "ADD", "name": "Blink"}},
            {"kind": "shape_key_edit", "target": scene_queries.object_handle(sk_obj),
             "parameters": {"operation": "SET_DELTAS", "name": "Blink", "mode": "SET", "deltas": [[0, -0.25, 0.0, -0.15]]}},
            {"kind": "shape_key_edit", "target": scene_queries.object_handle(sk_obj),
             "parameters": {"operation": "ADD", "name": "Half", "value": 0.4}},
        ],
    }, force_hydrate=True)
    assert r_sk["success"]
    kbs = sk_obj.data.shape_keys.key_blocks
    assert abs(kbs["Basis"].value) < 1e-6, f"Basis value should be 0.0, got {kbs['Basis'].value}"
    assert abs(kbs["Smile"].value) < 1e-6, f"Smile should start at 0.0, got {kbs['Smile'].value}"
    assert abs(kbs["Blink"].value) < 1e-6, f"Blink should start at 0.0, got {kbs['Blink'].value}"
    assert abs(kbs["Half"].value - 0.4) < 1e-6, f"Explicit value should stay 0.4, got {kbs['Half'].value}"
    deps = bpy.context.evaluated_depsgraph_get()
    eval_v0 = tuple(sk_obj.evaluated_get(deps).data.vertices[0].co)
    assert all(abs(a - b) < 1e-5 for a, b in zip(eval_v0, rest_v0)), f"Unkeyed expressions deformed rest mesh: {eval_v0} vs {rest_v0}"

    # Also verify raw Python Object.shape_key_add() and UI operator bpy.ops.object.shape_key_add() start at 0.0.
    raw_sk = sk_obj.shape_key_add(name="RawScriptExpr", from_mix=False)
    assert abs(raw_sk.value) < 1e-6, f"Raw shape_key_add should start at 0.0, got {raw_sk.value}"
    bpy.context.view_layer.objects.active = sk_obj
    bpy.ops.object.shape_key_add(from_mix=False)
    ui_sk = sk_obj.data.shape_keys.key_blocks[-1]
    assert abs(ui_sk.value) < 1e-6, f"UI object.shape_key_add should start at 0.0, got {ui_sk.value}"

    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    gn_obj = bpy.context.active_object
    gn_obj.name = "SpoofGN"
    ng = bpy.data.node_groups.new("SpoofTree", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi, go = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    sub = ng.nodes.new("GeometryNodeSubdivisionSurface")
    sub.inputs["Level"].default_value = 12
    ng.links.new(gi.outputs[0], sub.inputs["Mesh"])
    ng.links.new(sub.outputs["Mesh"], go.inputs[0])
    ng["angelo_generate_kit"] = "STAIRS"
    v330_live_gn_registry.stamp_verified_tree(ng, source_kind="generate_kit", generator="STAIRS")
    mod = gn_obj.modifiers.new("GN", "NODES")
    mod.node_group = ng
    bpy.context.view_layer.update()
    _expect_refused({
        "mode": "APPLY", "read_set": [], "write_set": [_bind_obj(gn_obj)],
        "operations": [{"kind": "transform", "target": scene_queries.object_handle(gn_obj), "parameters": {"location": [1, 0, 0]}}],
    })
    print("CHECK_6_LIVE_GN_VOXEL_LOOPCUT_OK")


def test_7_measure_frame_range_and_shim_human_edit():
    _reset()
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
    c = bpy.context.active_object
    c.name = "AnimCube"
    bpy.context.scene.frame_set(1)
    c.location = (0, 0, 0)
    c.keyframe_insert("location", frame=1)
    c.location = (4, 0, 0)
    c.keyframe_insert("location", frame=5)
    bpy.context.scene.frame_set(1)
    c.location = (9.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    win = bpy.context.window_manager.windows[0]
    m_res = measure_tool_ops.execute(win, {
        "measurements": [{"id": "fr", "kind": "DISTANCE", "target": scene_queries.object_handle(c),
                          "target_b": scene_queries.object_handle(c), "frame_range": {"start": 1, "end": 5, "step": 2}}],
    })
    assert not m_res.get("ok") and abs(c.location.x - 9.0) < 1e-4

    c["_angelo_assembly_id"] = "asm_1"
    c["_angelo_generated_fingerprint"] = "stale_original_fp_before_human_edit"
    shim = script_angelo_shim.AngeloShim(win, bpy.context.scene)
    with shim.raw(reason="inspect", touches=[c]):
        c.location.z += 0.5
    assert c["_angelo_generated_fingerprint"] == "stale_original_fp_before_human_edit"
    print("CHECK_7_MEASURE_AND_SHIM_OK")


if __name__ == "__main__":
    test_1_asset_io_confinement_and_canonical_import()
    test_2_asset_export_scope_ordering_and_rollback()
    test_3_texture_bake_hydration_empty_slot_and_rollback()
    test_4_lossless_channel_scoped_drivers()
    test_5_boolean_collection_zero_leak_and_stale_refusal()
    test_6_live_gn_voxel_array_loopcut_shapekey()
    test_7_measure_frame_range_and_shim_human_edit()
    print("ANGELO_V330_WAVE2_E2E_TEST_OK")
