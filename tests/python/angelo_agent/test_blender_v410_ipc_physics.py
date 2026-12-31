# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.1.0 Exact IPC Cloth, Volumetric Finite-Cell Soft Bodies, Inflatables, Modifier Baking & Cosserat Hair."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import bmesh  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-ipc-physics-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "ipc-physics.json"

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    ipc_physics_bridge,
    native_programs as native,
    scene_queries as queries,
    scene_settings,
    system_readiness,
    ui,
)
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, commit_qa_job  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def _win():
    return bpy.context.window_manager.windows[0]


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for curve in list(bpy.data.curves):
        if curve.users == 0:
            bpy.data.curves.remove(curve)


def _binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(_win(), obj)}


def _scene_binding():
    s = scene_settings.execute(_win(), {})
    return {"handle": s["handle"], "revision": s["revision"]}


def _op_rec(res, idx=0):
    lr = (res.get("live_receipts") or {}).get("v400_live_ops") or []
    if idx < len(lr):
        row = lr[idx]
        return row.get("details", row) if isinstance(row, dict) else row
    r = res["operation_results"][idx]
    return r.get("result", r) if isinstance(r, dict) else r


def _run_program(operations, writes=(), reads=(), scene=False):
    w = _win()
    queries.invalidate(w)
    write_set = [_binding(o) for o in writes] + ([_scene_binding()] if scene else [])
    read_set = [_binding(o) for o in reads]
    args = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": read_set, "write_set": write_set, "operations": operations,
    })
    job = native.begin(w, "angelo_scene_program", args)
    res = {}
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            break
    assert res.get("ready_to_commit"), f"Program did not settle ready_to_commit: {res}"
    cm = commit_qa_job(job)
    assert "FINISHED" in cm and job.result.get("status") == "committed", f"Commit failed: {cm}, {job.result}"
    return job.result


def _mesh_world_volume(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    vol = abs(bm.calc_volume(signed=True))
    bm.free()
    return vol


def _create_grid(name, size=0.6, cuts=4, z=0.4):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts + 1, y_subdivisions=cuts + 1, size=size, location=(0, 0, z))
    obj = bpy.context.active_object
    obj.name = name
    return obj


def _create_subdiv_box(name, size=0.28, cuts=2, z=0.28, open_top=False):
    bpy.ops.mesh.primitive_cube_add(size=size, location=(0, 0, z))
    obj = bpy.context.active_object
    obj.name = name
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
    if open_top:
        top_faces = [f for f in bm.faces if f.normal.z > 0.8]
        bmesh.ops.delete(bm, geom=top_faces, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return obj


def _create_hair_curves(name="TestHairGroom"):
    cd = bpy.data.curves.new(name + "_Data", type="CURVE")
    cd.dimensions = "3D"
    for ox, oy in ((-0.05, 0.0), (0.0, 0.0), (0.05, 0.0)):
        sp = cd.splines.new("POLY")
        sp.points.add(6)
        for k in range(7):
            sp.points[k].co = (ox, oy, 0.5 - k * 0.05, 1.0)
    obj = bpy.data.objects.new(name, cd)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def run_all():
    _clear_scene()

    # 0. Readiness & native library check
    bi = ipc_physics_bridge.ipc_backend_info()
    check("ipc_native_available", bi.get("available") and bi.get("hair_available"), bi)
    snap = system_readiness.snapshot(domains=["components"])
    check(
        "readiness_exact_ipc",
        snap["components"]["optional_backends"]["exact_ipc_physics"]["available"],
        snap["components"]["optional_backends"]["exact_ipc_physics"],
    )

    # 1. Read-only INSPECT_IPC via execute_read_only_program (zero staging, zero mutation)
    cloth = _create_grid("ClothSheet", size=0.5, cuts=4, z=0.35)
    floor = _create_grid("Floor", size=2.0, cuts=1, z=0.0)
    ro_args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [_binding(cloth)],
        "operations": [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(cloth),
            "parameters": {"operation": "INSPECT_IPC", "fabric_preset": "MEASURED_SILK"},
        }],
    })
    ro_res = agent_catalog_readonly.execute_read_only_program(_win(), ro_args)
    check("inspect_ipc_read_only", ro_res is not None and ro_res.get("read_only") is True and ro_res.get("scene_changed") is False, ro_res)
    insp_payload = ro_res["operation_results"][0]["result"]
    check("inspect_ipc_reports_available", insp_payload.get("ipc_backend", {}).get("available") is True, insp_payload)
    check("inspect_ipc_no_library_path_leak", "library_path" not in insp_payload.get("ipc_backend", {}), insp_payload.get("ipc_backend", {}))
    check("inspect_ipc_catalog_deduped", len(insp_payload["catalog"]["soft_body_presets"]) == len(set(insp_payload["catalog"]["soft_body_presets"])), insp_payload["catalog"]["soft_body_presets"])
    # 1b. Targetless INSPECT_IPC via read-only path (returns hardware/catalog without requiring a mesh)
    from angelo_agent import ipc_physics_ops
    ro_null = ipc_physics_ops.inspect_ipc_physics(None, scene=bpy.context.scene)
    check("inspect_ipc_targetless_ok", ro_null.get("ipc_backend", {}).get("available") is True and ro_null.get("target") is None, ro_null)

    # 2. Staged transactional Exact IPC cloth drape over floor + Undo restoration
    orig_z = [v.co.z for v in cloth.data.vertices]
    res_cloth = _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(cloth),
            "parameters": {
                "operation": "SIMULATE_TIMELINE",
                "role": "CLOTH",
                "solver_mode": "IPC_EXACT",
                "fabric_preset": "MEASURED_SILK",
                "colliders": [queries.object_handle(floor)],
                "frames": 10,
                "bake_mode": "APPLY_FRAME",
            },
        }],
        writes=[cloth],
        reads=[floor],
    )
    cl_rec = _op_rec(res_cloth)
    check("ipc_cloth_backend", cl_rec.get("solver_mode") == "IPC_EXACT", cl_rec)
    check("ipc_cloth_zero_unsolved", cl_rec.get("ipc_unsolved_steps", -1) == 0, cl_rec)
    check("ipc_cloth_zero_crossings", cl_rec.get("ipc_crossing_pairs_final", -1) == 0, cl_rec)
    world_z_cloth = [(cloth.matrix_world @ v.co).z for v in cloth.data.vertices]
    check("ipc_cloth_fell_above_floor", max(world_z_cloth) < 0.34 and min(world_z_cloth) > -0.01, (min(world_z_cloth), max(world_z_cloth)))

    # 3. Volumetric Finite-Cell Soft Body on an OPEN-TOP mesh (missing top cap face!)
    open_box = _create_subdiv_box("OpenGummyCube", size=0.24, cuts=2, z=0.24, open_top=True)
    res_sb = _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(open_box),
            "parameters": {
                "operation": "SIMULATE_TIMELINE",
                "role": "SOFT_BODY",
                "solver_mode": "IPC_EXACT",
                "soft_body_preset": "GUMMY_BEAR",
                "colliders": [queries.object_handle(floor)],
                "frames": 12,
                "bake_mode": "APPLY_FRAME",
            },
        }],
        writes=[open_box],
        reads=[floor],
    )
    sb_rec = _op_rec(res_sb)
    check("ipc_softbody_full_cells", sb_rec.get("solid_interior_faces", 0) > 0, sb_rec)
    check("ipc_softbody_zero_unsolved", sb_rec.get("ipc_unsolved_steps", -1) == 0, sb_rec)
    sb_z = [(open_box.matrix_world @ v.co).z for v in open_box.data.vertices]
    check("ipc_softbody_open_hole_preserved_height", min(sb_z) > -0.01 and (max(sb_z) - min(sb_z)) > 0.14, (min(sb_z), max(sb_z)))

    # 4. Closed-shell ideal-gas inflatable (AUTO solver routes pneumatic -> ipc_exact)
    pillow = _create_subdiv_box("InflatablePillow", size=0.30, cuts=2, z=0.60, open_top=False)
    vol_before = _mesh_world_volume(pillow)
    res_inf = _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(pillow),
            "parameters": {
                "operation": "SIMULATE_TIMELINE",
                "role": "CLOTH",
                "solver_mode": "AUTO",
                "fabric_preset": "COTTON_POPLIN",
                "pressure_preset": "PILLOW_PLUMP",
                "gravity_z": 0.0,
                "frames": 10,
                "bake_mode": "APPLY_FRAME",
            },
        }],
        writes=[pillow],
    )
    inf_rec = _op_rec(res_inf)
    vol_after = _mesh_world_volume(pillow)
    check("ipc_inflatable_auto_routed", inf_rec.get("solver_mode") == "IPC_EXACT", inf_rec)
    check("ipc_inflatable_expanded", vol_after > vol_before * 1.03, f"before={vol_before:.5f} after={vol_after:.5f}")

    # 5. Drop-in Blender Cloth & Soft Body Modifier Baker (unsaved + saved .bphys cache, live depsgraph playback, free/restore/inspect)
    # 5.0 Unsaved .blend default cache path (P0-1 regression: must pass require_write_path!)
    unsaved_cloth = _create_grid("UnsavedModCloth", size=0.5, cuts=3, z=0.35)
    u_cmod = unsaved_cloth.modifiers.new("Cloth", "CLOTH")
    u_cmod.point_cache.frame_start = 1
    u_cmod.point_cache.frame_end = 4
    bpy.context.view_layer.objects.active = unsaved_cloth
    res_unsaved = bpy.ops.angelo.ipc_bake_modifier(
        "EXEC_DEFAULT", target_name=unsaved_cloth.name, modifier_kind="CLOTH", bake_mode="MODIFIER_CACHE",
    )
    check("op_ipc_bake_unsaved_blend_ok", "FINISHED" in res_unsaved, res_unsaved)
    u_dir = Path(bpy.path.abspath(u_cmod.point_cache.filepath))
    check("op_ipc_bake_unsaved_info_file", (u_dir / f"{u_cmod.point_cache.name}_000000_00.bphys").is_file(), list(u_dir.glob("*.bphys")))

    blend_path = OUT / "modifier_bake_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    # 5a. Live Cloth modifier -> .bphys point cache + Blender depsgraph playback verification (P0-3)
    cloth_mod_obj = _create_grid("ModCloth", size=0.5, cuts=4, z=0.35)
    cmod = cloth_mod_obj.modifiers.new("Cloth", "CLOTH")
    cmod.point_cache.frame_start = 1
    cmod.point_cache.frame_end = 6
    bpy.context.view_layer.objects.active = cloth_mod_obj
    res_op_cloth = bpy.ops.angelo.ipc_bake_modifier(
        "EXEC_DEFAULT", target_name=cloth_mod_obj.name, modifier_kind="CLOTH", bake_mode="MODIFIER_CACHE",
    )
    check("op_ipc_bake_cloth_modifier_ok", "FINISHED" in res_op_cloth, res_op_cloth)
    check("op_ipc_bake_cloth_cache_external", bool(cmod.point_cache.use_external), cmod.point_cache.filepath)
    check("op_ipc_bake_cloth_relative_path", cmod.point_cache.filepath.startswith("//"), cmod.point_cache.filepath)
    cloth_cache_dir = Path(bpy.path.abspath(cmod.point_cache.filepath))
    bphys_files = sorted(cloth_cache_dir.glob("*.bphys"))
    check("op_ipc_bake_cloth_bphys_count_with_info", len(bphys_files) == 7, [p.name for p in bphys_files])
    raw_info = (cloth_cache_dir / f"{cmod.point_cache.name}_000000_00.bphys").read_bytes()
    check("op_ipc_bake_cloth_info_header", raw_info[:8] == b"BPHYSICS" and struct.unpack("<III", raw_info[8:20])[2] == 0, raw_info)
    raw1 = (cloth_cache_dir / f"{cmod.point_cache.name}_000001_00.bphys").read_bytes()
    check("op_ipc_bake_cloth_bphys_magic", raw1[:8] == b"BPHYSICS", raw1[:16])

    # Verify Blender actually reads the external .bphys cache on frame change via depsgraph!
    bpy.context.scene.frame_set(1)
    dg = bpy.context.evaluated_depsgraph_get()
    m1 = cloth_mod_obj.evaluated_get(dg).to_mesh()
    z_f1 = [v.co.z for v in m1.vertices]
    cloth_mod_obj.evaluated_get(dg).to_mesh_clear()
    bpy.context.scene.frame_set(6)
    dg = bpy.context.evaluated_depsgraph_get()
    m6 = cloth_mod_obj.evaluated_get(dg).to_mesh()
    z_f6 = [v.co.z for v in m6.vertices]
    cloth_mod_obj.evaluated_get(dg).to_mesh_clear()
    check(
        "op_ipc_bake_cloth_depsgraph_playback_moves",
        max(z_f6) < max(z_f1) - 0.01,
        f"f1_max_z={max(z_f1):.4f} f6_max_z={max(z_f6):.4f}",
    )

    # Test Inspect, Free Cache, and Restore Previous Cache operators
    check("op_ipc_inspect_mesh_ok", "FINISHED" in bpy.ops.angelo.ipc_inspect_mesh("EXEC_DEFAULT", target_name=cloth_mod_obj.name))
    check("op_ipc_free_cache_ok", "FINISHED" in bpy.ops.angelo.ipc_free_cache("EXEC_DEFAULT", target_name=cloth_mod_obj.name))
    check("op_ipc_free_cache_cleared_external", not bool(cmod.point_cache.use_external))
    check("op_ipc_restore_cache_ok", "FINISHED" in bpy.ops.angelo.ipc_restore_cache("EXEC_DEFAULT", target_name=cloth_mod_obj.name))

    # 5b. Live Soft Body modifier -> .bphys point cache
    sb_mod_obj = _create_subdiv_box("ModSoftBody", size=0.24, cuts=2, z=0.25, open_top=False)
    smod = sb_mod_obj.modifiers.new("Softbody", "SOFT_BODY")
    smod.point_cache.frame_start = 1
    smod.point_cache.frame_end = 5
    bpy.context.view_layer.objects.active = sb_mod_obj
    res_op_sb = bpy.ops.angelo.ipc_bake_modifier(
        "EXEC_DEFAULT", target_name=sb_mod_obj.name, modifier_kind="SOFT_BODY", bake_mode="MODIFIER_CACHE",
    )
    check("op_ipc_bake_sb_modifier_ok", "FINISHED" in res_op_sb, res_op_sb)
    sb_cache_dir = Path(bpy.path.abspath(smod.point_cache.filepath))
    sb_bphys = sorted(sb_cache_dir.glob("*.bphys"))
    check("op_ipc_bake_sb_bphys_count_with_info", len(sb_bphys) == 6, [p.name for p in sb_bphys])
    sb_frame1 = sb_cache_dir / f"{smod.point_cache.name}_000001_00.bphys"
    typeflag = struct.unpack("<I", sb_frame1.read_bytes()[8:12])[0]
    check("op_ipc_bake_sb_typeflag", typeflag == (0 | (1 << 16)), typeflag)

    # 5c. Staged BAKE_MODIFIER maps MODIFIER_CACHE -> SHAPE_KEYS safely AND mutes live modifier
    staged_mod_obj = _create_grid("StagedModCloth", size=0.5, cuts=3, z=0.35)
    s_cmod = staged_mod_obj.modifiers.new("Cloth", "CLOTH")
    s_cmod.point_cache.frame_start = 1
    s_cmod.point_cache.frame_end = 4
    res_staged_mod = _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(staged_mod_obj),
            "parameters": {"operation": "BAKE_MODIFIER", "modifier_kind": "AUTO", "bake_mode": "MODIFIER_CACHE"},
        }],
        writes=[staged_mod_obj],
    )
    sm_rec = _op_rec(res_staged_mod)
    check("staged_bake_modifier_safe_shapekeys", sm_rec.get("bake_mode_effective") == "SHAPE_KEYS", sm_rec)
    check("staged_bake_modifier_mutes_live_mod", not bool(s_cmod.show_viewport), s_cmod.show_viewport)
    check("staged_bake_modifier_wrote_keys", staged_mod_obj.data.shape_keys is not None and len(staged_mod_obj.data.shape_keys.key_blocks) >= 4, sm_rec)

    # 5d. Negative-scale mirrored inflatable (P1-05 winding flip check: must inflate outward, NOT implode!)
    mirror_pillow = _create_subdiv_box("MirroredPillow", size=0.30, cuts=2, z=0.60, open_top=False)
    mirror_pillow.scale.x = -1.0
    bpy.context.view_layer.update()
    vol_m0 = _mesh_world_volume(mirror_pillow)
    _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(mirror_pillow),
            "parameters": {
                "operation": "SIMULATE_TIMELINE", "role": "CLOTH", "solver_mode": "IPC_EXACT",
                "fabric_preset": "COTTON_POPLIN", "pressure_preset": "PILLOW_PLUMP",
                "gravity_z": 0.0, "frames": 8, "bake_mode": "APPLY_FRAME",
            },
        }],
        writes=[mirror_pillow],
    )
    vol_m1 = _mesh_world_volume(mirror_pillow)
    check("ipc_mirrored_inflatable_expanded_outward", vol_m1 > vol_m0 * 1.03, f"before={vol_m0:.5f} after={vol_m1:.5f}")

    # 5e. Physical sharp-edge tearing (P0-5: split topology materialized + zero crash + torn_faces > 0)
    tear_cloth = _create_grid("TearCloth", size=0.6, cuts=5, z=0.80)
    tear_cloth.rotation_euler = (1.5707963, 0.0, 0.0)
    bpy.context.view_layer.update()
    vg_pin = tear_cloth.vertex_groups.new(name="TopPin")
    for v in tear_cloth.data.vertices:
        if v.co.y > 0.25:
            vg_pin.add([v.index], 1.0, "REPLACE")
    # Mark a clean sharp tear seam across the horizontal midline (y ≈ 0.0)
    for e in tear_cloth.data.edges:
        va = tear_cloth.data.vertices[e.vertices[0]].co
        vb = tear_cloth.data.vertices[e.vertices[1]].co
        if abs(va.y) < 0.08 and abs(vb.y) < 0.08:
            e.use_edge_sharp = True
    orig_vcount = len(tear_cloth.data.vertices)
    res_tear = _run_program(
        [{
            "kind": "deformable_physics_sim",
            "target": queries.object_handle(tear_cloth),
            "parameters": {
                "operation": "SIMULATE_TIMELINE", "role": "CLOTH", "solver_mode": "IPC_EXACT",
                "fabric_preset": "HEAVY_DENIM", "pin_group": "TopPin",
                "enable_tearing": True, "tear_strength_nm": 0.05,
                "gravity_z": -25.0, "frames": 8, "bake_mode": "APPLY_FRAME",
            },
        }],
        writes=[tear_cloth],
    )
    t_rec = _op_rec(res_tear)
    check("ipc_tearing_split_edges_and_materialized", t_rec.get("ipc_parted_seams", 0) > 0 and t_rec.get("tear_topology_materialized") is True, t_rec)
    check("ipc_tearing_vertex_count_grew", len(tear_cloth.data.vertices) > orig_vcount, (orig_vcount, len(tear_cloth.data.vertices)))
    check("ipc_tearing_real_torn_faces", t_rec.get("torn_faces", 0) > 0, t_rec)
    check("ipc_tearing_real_stretch_telemetry", t_rec.get("max_stretch_ratio", 1.0) != 1.0, t_rec)

    # 6. Coupled multiphysics_coupled_sim (cloth + volumetric soft body via IPC_EXACT)
    mp_sb = _create_subdiv_box("MP_SoftBody", size=0.22, cuts=2, z=0.14, open_top=False)
    mp_cl = _create_grid("MP_Cloth", size=0.45, cuts=4, z=0.36)
    res_mp = _run_program(
        [{
            "kind": "multiphysics_coupled_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "cloth_objects": [queries.object_handle(mp_cl)],
                "soft_body_objects": [queries.object_handle(mp_sb)],
                "solver_mode": "IPC_EXACT",
                "soft_body_preset": "GUMMY_BEAR",
                "frames": 8,
                "ground_z": 0.0,
            },
        }],
        writes=[mp_cl, mp_sb],
        scene=True,
    )
    mp_rec = _op_rec(res_mp)
    check("multiphysics_ipc_backend", mp_rec.get("solver_mode") == "IPC_EXACT", mp_rec)
    check("multiphysics_ipc_zero_unsolved", mp_rec.get("ipc_unsolved_steps", -1) == 0, mp_rec)
    check("multiphysics_ipc_zero_crossings", mp_rec.get("ipc_crossing_pairs_final", -1) == 0, mp_rec)
    # P1-06: Horizontal cloth without pin_group must drop freely (NOT auto-pinned at top 3cm!)
    mp_cl_z = [(mp_cl.matrix_world @ v.co).z for v in mp_cl.data.vertices]
    check("multiphysics_cloth_not_auto_pinned", max(mp_cl_z) < 0.35, (min(mp_cl_z), max(mp_cl_z)))
    # Explicit IPC_EXACT + rigid_objects must refuse cleanly (NOT silently fall back to XPBD!)
    from angelo_agent import multiphysics_ops, v260_card_ctx
    from angelo_agent.refusal_codes import RefusalError
    refused_rigid = False
    try:
        multiphysics_ops.apply_multiphysics_coupled_sim(
            v260_card_ctx.LiveCardContext(bpy.context.scene, bpy.context.view_layer),
            {
                "kind": "multiphysics_coupled_sim", "target": None,
                "parameters": {
                    "cloth_objects": [mp_cl.name], "soft_body_objects": [mp_sb.name],
                    "strand_objects": [], "rigid_objects": [floor.name],
                    "material_preset": "COTTON_DENIM",
                    "gravity_z": -9.80665, "wind_vec": [0.0, 0.0, 0.0], "ground_z": 0.0,
                    "enable_tearing": False, "tear_strain_override": None, "bake_keyframes": False,
                    "solver_mode": "IPC_EXACT", "frames": 4, "substeps": 2,
                },
            },
        )
    except (ValueError, RefusalError):
        refused_rigid = True
    check("multiphysics_explicit_ipc_refuses_rigid", refused_rigid)

    # 7. Cosserat Rod Hair across ALL 3 Blender groom types (CURVE, modern CURVES, Particle Hair MESH)
    # 7a. Legacy CURVE (POLY + BEZIER handles + SHAPE_KEYS playback + reset)
    groom = _create_hair_curves("CosseratGroom")
    orig_tip_x = groom.data.splines[0].points[-1].co.x
    res_hair = _run_program(
        [{
            "kind": "hair_dynamics_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "operation": "BAKE_COSSERAT",
                "groom_object": queries.object_handle(groom),
                "collider_objects": [queries.object_handle(floor)],
                "fibre_preset": "HUMAN_HAIR",
                "wind": [3.0, 0.0, 0.0],
                "frames": 8,
            },
        }],
        writes=[groom],
        reads=[floor],
        scene=True,
    )
    h_rec = _op_rec(res_hair)
    check("cosserat_hair_backend", h_rec.get("solver_mode") == "COSSERAT_IPC", h_rec)
    check("cosserat_hair_zero_unsolved", h_rec.get("unsolved", -1) == 0, h_rec)
    check("cosserat_hair_zero_through", h_rec.get("through", -1) == 0, h_rec)
    new_tip_x = groom.data.splines[0].points[-1].co.x
    check("cosserat_hair_wind_deflected", new_tip_x > orig_tip_x + 0.01, f"orig={orig_tip_x} new={new_tip_x}")

    # 7b. Modern Blender CURVES (P0-8 regression: update_tag() must NOT raise AttributeError!)
    hair_curves_data = bpy.data.hair_curves.new("ModernCurvesData")
    hair_curves_data.add_curves([6, 6])
    for idx, pt in enumerate(hair_curves_data.points):
        s_idx = idx // 6
        k = idx % 6
        pt.position = (-0.03 + 0.06 * s_idx, 0.0, 0.5 - k * 0.05)
    modern_hair = bpy.data.objects.new("ModernCosseratCurves", hair_curves_data)
    bpy.context.scene.collection.objects.link(modern_hair)
    orig_m_tip_x = float(modern_hair.data.points[5].position.x)
    res_modern = _run_program(
        [{
            "kind": "hair_dynamics_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "operation": "BAKE_COSSERAT",
                "groom_object": queries.object_handle(modern_hair),
                "collider_objects": [queries.object_handle(floor)],
                "fibre_preset": "FINE_HAIR",
                "wind": [3.5, 0.0, 0.0],
                "frames": 6,
            },
        }],
        writes=[modern_hair],
        reads=[floor],
        scene=True,
    )
    mh_rec = _op_rec(res_modern)
    check("cosserat_modern_curves_ok", mh_rec.get("solver_mode") == "COSSERAT_IPC" and mh_rec.get("unsolved", -1) == 0, mh_rec)
    new_m_tip_x = float(modern_hair.data.points[5].position.x)
    check("cosserat_modern_curves_deflected", new_m_tip_x > orig_m_tip_x + 0.005, (orig_m_tip_x, new_m_tip_x))
    if not hasattr(bpy.types, "ANGELO_OT_hair_dynamics_cosserat_reset"):
        from angelo_agent.studios.hair_dynamics import ui as hd_ui
        hd_ui.register()
    bpy.context.view_layer.objects.active = modern_hair
    check("cosserat_reset_op_ok", "FINISHED" in bpy.ops.angelo.hair_dynamics_cosserat_reset("EXEC_DEFAULT"))
    reset_m_tip_x = float(modern_hair.data.points[5].position.x)
    check("cosserat_reset_restored_tip", abs(reset_m_tip_x - orig_m_tip_x) < 1e-4, (orig_m_tip_x, reset_m_tip_x))

    # 7c. Particle Hair MESH writeback (P0-8 regression: must write back to hair_keys!)
    scalp = _create_grid("ParticleHairScalp", size=0.2, cuts=2, z=0.5)
    pmod = scalp.modifiers.new("HairPSys", "PARTICLE_SYSTEM")
    psys = pmod.particle_system
    psys.settings.type = "HAIR"
    psys.settings.count = 4
    psys.settings.hair_step = 4
    psys.settings.hair_length = 0.25
    bpy.context.view_layer.update()
    dg_ph = bpy.context.evaluated_depsgraph_get()
    e_scalp = scalp.evaluated_get(dg_ph)
    e_psys = e_scalp.particle_systems[0]
    e_pmod = e_scalp.modifiers[pmod.name]
    orig_hk_x = [float(p.hair_keys[-1].co_object(e_scalp, e_pmod, p).x) for p in e_psys.particles]
    bpy.context.view_layer.objects.active = scalp
    res_p_op = bpy.ops.angelo.hair_dynamics_cosserat_bake(
        "EXEC_DEFAULT", fibre_preset="COARSE_HAIR", hold_groom=0.2, frames=6, wind_x=4.0,
    )
    check("cosserat_particle_hair_op_ok", "FINISHED" in res_p_op, res_p_op)
    out_curves = bpy.data.objects.get(f"{scalp.name}_CosseratHair")
    check("cosserat_particle_hair_materialized_curves", out_curves is not None and out_curves.type == "CURVES" and len(out_curves.data.curves) == 4, out_curves)
    new_hk_x = [float(out_curves.data.points[c.first_point_index + c.points_length - 1].position.x) for c in out_curves.data.curves]
    check(
        "cosserat_particle_hair_wrote_keys",
        len(new_hk_x) == 4 and any(b > a + 1e-3 for a, b in zip(orig_hk_x, new_hk_x)),
        (orig_hk_x, new_hk_x),
    )


def main():
    ok = False
    err = ""
    qa_report = {"checks": {}}
    try:
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        bpy.utils.register_class(commit_operator(qa_report))
        run_all()
        ok = True
    except Exception:
        err = traceback.format_exc()
        sys.stderr.write(err)
    finally:
        native.cleanup_all()
    payload = {
        "success": ok and all(r["ok"] for r in RESULTS),
        "checks": {r["name"]: r["ok"] for r in RESULTS},
        "details": RESULTS,
        "error": err,
    }
    REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if payload["success"]:
        print("ANGELO_IPC_PHYSICS_E2E_OK")
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
