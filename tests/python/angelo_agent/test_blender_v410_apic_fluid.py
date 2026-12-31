# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.1.0 Sparse 8x8x8-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json  # noqa: E402
from pathlib import Path  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-apic-fluid-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "apic-fluid.json"

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    gpu_sim_apic_fluid_bridge as apic_bridge,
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
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)


def _binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(_win(), obj)}


def _scene_binding():
    s = scene_settings.execute(_win(), {})
    return {"handle": s["handle"], "revision": s["revision"]}


def _run_program(operations, writes=(), reads=(), scene=True):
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


def run_all():
    _clear_scene()
    blend_path = OUT / "apic_fluid_e2e.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    cache_dir = OUT / "SimCache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    # 1. Native availability & system readiness
    summary = apic_bridge.apic_backend_summary()
    check("apic_native_available", summary.get("available") is True, summary)
    snap = system_readiness.snapshot(domains=["components"])
    opt = snap["components"]["optional_backends"]["sparse_apic_fluid"]
    check("readiness_sparse_apic", opt.get("available") is True and opt.get("max_particles") == 5000000, opt)

    # 2. Read-only INSPECT_APIC via execute_read_only_program (zero scene mutation)
    obj_count_before = len(bpy.data.objects)
    sb = _scene_binding()
    ro_args = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [sb],
        "operations": [{
            "kind": "fluid_liquid_sim",
            "target": sb["handle"],
            "parameters": {"operation": "INSPECT_APIC"},
        }],
    })
    ro_res = agent_catalog_readonly.execute_read_only_program(_win(), ro_args)
    check(
        "inspect_apic_read_only",
        ro_res is not None and ro_res.get("read_only") is True and ro_res.get("scene_changed") is False,
        ro_res,
    )
    check("inspect_apic_zero_objects_added", len(bpy.data.objects) == obj_count_before, len(bpy.data.objects))
    insp = ro_res["operation_results"][0]["result"]
    check("inspect_apic_has_presets", "ESPRESSO_POUR" in (insp.get("presets") or ()), insp)

    # 3. Staged Sparse-Tiled GPU APIC Espresso Pour + Animated .usdc + Container Mesh + GN PoolSmooth + Crema Shader
    res_liq = _run_program(
        [{
            "kind": "fluid_liquid_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "solver_mode": "APIC_SPARSE",
                "preset": "ESPRESSO_POUR",
                "emitter_mode": "POUR_STREAM",
                "container_profile": "ESPRESSO_CUP",
                "spawn_container": True,
                "particle_count": 32000,
                "cell_size_m": 0.0024,
                "frames": 10,
                "cache_sequence": True,
                "output_dir": str(cache_dir),
                "liquid_name": "Espresso_Shot",
                "backend": "AUTO",
            },
        }],
        scene=True,
    )
    liq_obj = bpy.data.objects.get("Espresso_Shot")
    cup_obj = bpy.data.objects.get("Espresso_Shot_Container")
    check("apic_liquid_created", liq_obj is not None and liq_obj.type == "MESH", res_liq)
    check("apic_container_spawned", cup_obj is not None and len(cup_obj.data.vertices) > 100, cup_obj)
    check("apic_liquid_meta", liq_obj.get("angelo_liquid_solver") == "APIC_SPARSE" and bool(liq_obj.get("angelo_apic_meta_json")), dict(liq_obj.items()))
    usdc_path = Path(str(liq_obj.get("angelo_sim_cache_path") or ""))
    check("apic_usdc_written", usdc_path.is_file() and usdc_path.suffix == ".usdc" and usdc_path.stat().st_size > 1024, usdc_path)
    mod_types = [m.type for m in liq_obj.modifiers]
    check("apic_has_mesh_cache_and_gn_smooth", "MESH_SEQUENCE_CACHE" in mod_types and "NODES" in mod_types, mod_types)
    check("apic_crema_material_wired", len(liq_obj.data.materials) >= 1 and any(n.type == "TEX_VORONOI" for n in liq_obj.data.materials[0].node_tree.nodes), liq_obj.data.materials)
    apic_receipts = (res_liq.get("live_receipts") or {}).get("v410_apic_liquid_builds") or []
    check("apic_receipt_particles_and_tiles", bool(apic_receipts) and apic_receipts[0]["particles"] > 500 and apic_receipts[0]["active_tiles"] > 0, apic_receipts)
    if summary.get("has_metal"):
        check("apic_used_metal_gpu", apic_receipts[0].get("backend") == "METAL", apic_receipts[0])

    # 4. Chained 3-Part Fresnel Surface Bubbles & Micro-Foam Specks (fluid_whitewater_sim bubble_mode=SURFACE_BUBBLES)
    res_bub = _run_program(
        [{
            "kind": "fluid_whitewater_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "liquid_object": liq_obj.name,
                "whitewater_name": "Espresso_Bubbles",
                "bubble_mode": "SURFACE_BUBBLES",
                "bubble_count": 48,
                "speck_count": 120,
                "cache_sequence": True,
                "output_dir": str(cache_dir),
            },
        }],
        scene=True,
    )
    bub_obj = bpy.data.objects.get("Espresso_Bubbles")
    check("surface_bubbles_created", bub_obj is not None and bub_obj.type == "MESH", res_bub)
    check("surface_bubbles_parented", bub_obj.parent == liq_obj, bub_obj.parent)
    bub_usdc = Path(str(bub_obj.get("angelo_sim_cache_path") or ""))
    check("surface_bubbles_usdc_written", bub_usdc.is_file() and bub_usdc.suffix == ".usdc", bub_usdc)
    check(
        "surface_bubbles_fresnel_shader",
        len(bub_obj.data.materials) >= 1 and any(n.type == "FRESNEL" for n in bub_obj.data.materials[0].node_tree.nodes),
        bub_obj.data.materials,
    )

    # 5. Chained Native GPU/CPU BFECC Steam Plume coupled to Espresso_Shot (fluid_vdb_sequence)
    res_stm = _run_program(
        [{
            "kind": "fluid_vdb_sequence",
            "target": _scene_binding()["handle"],
            "parameters": {
                "domain_name": "Espresso_Steam",
                "sim_mode": "STEAM_PLUME",
                "advection_mode": "BFECC",
                "grid_res": 24,
                "domain_size_m": 0.14,
                "frames": 5,
                "liquid_object": liq_obj.name,
                "stream_active": True,
                "fast_volume_shading": True,
                "output_dir": str(cache_dir),
                "backend": "AUTO",
            },
        }],
        scene=True,
    )
    stm_obj = bpy.data.objects.get("Espresso_Steam")
    check("bfecc_steam_created", stm_obj is not None, res_stm)
    vdb_receipts = (res_stm.get("live_receipts") or {}).get("v400_vdb_seq_builds") or []
    check(
        "bfecc_steam_receipt_ok",
        bool(vdb_receipts)
        and vdb_receipts[0].get("frame_count") == 5
        and int(vdb_receipts[0].get("total_active_voxels") or 0) > 0,
        vdb_receipts,
    )
    cyc = getattr(bpy.context.scene, "cycles", None)
    if cyc is not None and hasattr(cyc, "volume_bounces"):
        check("bfecc_steam_fast_volume_shading", int(cyc.volume_bounces) == 0, cyc.volume_bounces)

    # 6. SimCacheStore inspects BOTH .usdc liquid/bubble caches AND .vdb steam caches
    sb_cache = _scene_binding()
    ro_cache = validate_call("angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [sb_cache],
        "operations": [{
            "kind": "sim_cache_manage",
            "target": sb_cache["handle"],
            "parameters": {"operation": "INSPECT", "domain": "ALL", "cache_dir": str(cache_dir)},
        }],
    })
    cache_res = agent_catalog_readonly.execute_read_only_program(_win(), ro_cache)
    entries = (cache_res["operation_results"][0]["result"].get("details") or {}).get("entries") or []
    if not entries:
        entries = cache_res["operation_results"][0]["result"].get("entries") or []
    domains_seen = {e.get("domain") for e in entries}
    check("sim_cache_tracks_usdc_and_vdb", "LIQUID" in domains_seen and "SMOKE" in domains_seen, entries)

    # 7. Arbitrary Scene-Mesh Collider + APIC BLOCK Drop
    bpy.ops.mesh.primitive_cube_add(size=0.16, location=(0.4, 0.0, 0.02))
    plate = bpy.context.active_object
    plate.name = "ColliderPlate"
    plate.scale = (1.0, 1.0, 0.12)
    bpy.context.view_layer.update()
    _run_program(
        [{
            "kind": "fluid_liquid_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "solver_mode": "APIC_SPARSE",
                "preset": "WATER_SPLASH",
                "emitter_mode": "BLOCK",
                "domain_bounds": [0.32, -0.08, 0.0, 0.48, 0.08, 0.16],
                "collider_objects": [queries.object_handle(plate)],
                "particle_count": 2048,
                "cell_size_m": 0.006,
                "frames": 4,
                "cache_sequence": False,
                "liquid_name": "Water_Drop_APIC",
            },
        }],
        reads=[plate],
        scene=True,
    )
    w_obj = bpy.data.objects.get("Water_Drop_APIC")
    check("apic_mesh_collider_liquid_ok", w_obj is not None and len(w_obj.data.vertices) > 12, w_obj)

    # 8. Legacy PBF backward compatibility (solver_mode="PBF")
    _run_program(
        [{
            "kind": "fluid_liquid_sim",
            "target": _scene_binding()["handle"],
            "parameters": {
                "solver_mode": "PBF",
                "particle_count": 128,
                "frames": 4,
                "liquid_name": "Legacy_PBF_Liquid",
            },
        }],
        scene=True,
    )
    pbf_obj = bpy.data.objects.get("Legacy_PBF_Liquid")
    check("legacy_pbf_compatible", pbf_obj is not None and pbf_obj.type == "MESH", pbf_obj)

    # 9. UI Card Out-of-the-Box Espresso Pour (default Cube selected, opt-in extra collider=False) + auto Bubbles & white Steam
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 1.0))
    default_cube = bpy.context.active_object
    default_cube.name = "Cube"
    bpy.context.view_layer.update()
    from angelo_agent import v30_fluids_ui
    ui_cache_dir = OUT / "UiCardCache"
    ui_cache_dir.mkdir(parents=True, exist_ok=True)
    ui_src = v30_fluids_ui._V30FluidsSource()
    ok_ui, _lvl_ui, msg_ui, _body_ui = ui_src.apply(
        "liquid_sim",
        "ESPRESSO_POUR",
        params={
            "liquid_solver": "AUTO",
            "liquid_preset": "ESPRESSO_POUR",
            "quality_tier": "DRAFT",
            "container_profile": "ESPRESSO_CUP",
            "pour_stream": True,
            "use_extra_collider": False,
            "surface_bubbles": True,
            "chain_steam": True,
            "vdb_sequence": True,
            "particles": 16000,
            "sim_frames": 6,
            "grid_res": 16,
            "output_dir": str(ui_cache_dir),
        },
    )
    ui_liq = bpy.data.objects.get("Angelo_Liquid")
    ui_cup = bpy.data.objects.get("Angelo_Liquid_Container")
    ui_bub = bpy.data.objects.get("Angelo_Liquid_Bubbles")
    ui_stm = bpy.data.objects.get("Angelo_Liquid_Steam")
    bpy.context.scene.frame_set(6)
    deps_ui = bpy.context.evaluated_depsgraph_get()
    ui_eval = ui_liq.evaluated_get(deps_ui) if ui_liq is not None else None
    ui_eval_me = ui_eval.to_mesh() if ui_eval is not None else None
    ui_nverts = len(ui_eval_me.vertices) if ui_eval_me is not None else 0
    ui_dims = tuple(ui_eval.dimensions) if ui_eval is not None else (0.0, 0.0, 0.0)
    if ui_eval_me is not None:
        ui_eval.to_mesh_clear()
    check("ui_card_espresso_ok", ok_ui and ui_liq is not None and ui_nverts > 20, f"{msg_ui} (frame6 verts={ui_nverts})")
    # Bounding box must be centimetre cup-scale (<= 0.25 m), NOT 2.4 m empty room!
    check("ui_card_espresso_cm_scale", max(ui_dims) <= 0.25 and max(ui_dims) > 0.005, ui_dims)
    check("ui_card_cup_material", ui_cup is not None and len(ui_cup.data.materials) >= 1, ui_cup)
    check("ui_card_auto_bubbles_smooth", ui_bub is not None and any(m.type == "NODES" for m in ui_bub.modifiers), ui_bub)
    check("ui_card_auto_steam_white", ui_stm is not None and ui_stm.type == "VOLUME", ui_stm)
    if ui_stm and ui_stm.data.materials:
        pv_nodes = [n for n in ui_stm.data.materials[0].node_tree.nodes if n.bl_idname == "ShaderNodeVolumePrincipled"]
        bb_int = float(pv_nodes[0].inputs["Blackbody Intensity"].default_value) if pv_nodes else -1.0
        check("ui_card_steam_zero_blackbody", bb_int == 0.0, bb_int)

    # 10. Same-Program Atomic $alias Chaining + Hydrated Primary Receipt + USD velocity attribute
    _clear_scene()
    chain_dir = OUT / "ChainCache"
    chain_dir.mkdir(parents=True, exist_ok=True)
    cyc = getattr(bpy.context.scene, "cycles", None)
    if cyc is not None and hasattr(cyc, "volume_bounces"):
        cyc.volume_bounces = 4
    if cyc is not None and hasattr(cyc, "volume_step_rate"):
        cyc.volume_step_rate = 1.0
    bpy.ops.ed.undo_push(message="Pre_FastVol_Baseline")
    sb_chain = _scene_binding()["handle"]
    res_chain = _run_program(
        [
            {
                "kind": "fluid_liquid_sim",
                "target": sb_chain,
                "parameters": {
                    "preset": "ESPRESSO_POUR",
                    "quality_tier": "DRAFT",
                    "particle_count": 16000,
                    "cell_size_m": 0.0026,
                    "frames": 6,
                    "cache_sequence": True,
                    "output_dir": str(chain_dir),
                    "liquid_name": "Chained_Cup",
                    "alias": "shot",
                },
            },
            {
                "kind": "fluid_whitewater_sim",
                "target": sb_chain,
                "parameters": {
                    "liquid_object": "$shot",
                    "whitewater_name": "Chained_Bubbles",
                    "bubble_mode": "SURFACE_BUBBLES",
                    "bubble_count": 24,
                    "speck_count": 60,
                    "cache_sequence": True,
                    "output_dir": str(chain_dir),
                },
            },
            {
                "kind": "fluid_vdb_sequence",
                "target": sb_chain,
                "parameters": {
                    "domain_name": "Chained_Steam",
                    "sim_mode": "STEAM_PLUME",
                    "advection_mode": "BFECC",
                    "grid_res": 18,
                    "frames": 4,
                    "liquid_object": "$shot",
                    "stream_active": True,
                    "fast_volume_shading": True,
                    "output_dir": str(chain_dir),
                },
            },
        ],
        scene=True,
    )
    op0_raw = (res_chain.get("operation_results") or [{}])[0]
    op0_res = op0_raw.get("result") if isinstance(op0_raw.get("result"), dict) else op0_raw
    op1_raw = (res_chain.get("operation_results") or [{}, {}])[1]
    op1_det = op1_raw.get("details") if isinstance(op1_raw.get("details"), dict) else op1_raw
    check(
        "chained_primary_receipt_hydrated",
        bool(op0_res.get("usdc")) and not op0_res.get("planned") and int(op0_res.get("particle_count") or op0_res.get("particles") or 0) > 100 and bool(op1_det.get("usdc")),
        (op0_res, op1_det),
    )
    ch_liq = bpy.data.objects.get("Chained_Cup")
    ch_bub = bpy.data.objects.get("Chained_Bubbles")
    ch_stm = bpy.data.objects.get("Chained_Steam")
    check("chained_all_three_objects", ch_liq is not None and ch_bub is not None and ch_stm is not None, (ch_liq, ch_bub, ch_stm))
    check("chained_liquid_is_sequence_prop", bool(ch_liq.get("angelo_sim_is_sequence")), dict(ch_liq.items()))
    # Verify native USD velocities attr written on the .usdc stage (Blender Cycles motion blur contract).
    from pxr import Usd, UsdGeom
    ch_usdc = Path(str(ch_liq.get("angelo_sim_cache_path") or ""))
    st_usd = Usd.Stage.Open(str(ch_usdc))
    usd_meshes = [UsdGeom.Mesh(p) for p in st_usd.Traverse() if p.IsA(UsdGeom.Mesh)]
    check(
        "chained_usd_has_velocities_attr",
        bool(usd_meshes) and usd_meshes[0].GetVelocitiesAttr().HasAuthoredValue(),
        [str(m.GetPath()) for m in usd_meshes],
    )
    # 11. Undo rollback of fast_volume_shading restores scene.cycles.volume_bounces & volume_step_rate!
    cyc_now = getattr(bpy.context.scene, "cycles", None)
    if cyc_now is not None and hasattr(cyc_now, "volume_bounces"):
        check("chained_fast_vol_applied", int(cyc_now.volume_bounces) == 0, cyc_now.volume_bounces)
        bpy.ops.ed.undo()
        cyc_after = getattr(bpy.context.scene, "cycles", None)
        check(
            "chained_fast_vol_undo_restored",
            cyc_after is not None and int(cyc_after.volume_bounces) == 4 and abs(float(cyc_after.volume_step_rate) - 1.0) < 1e-3,
            (getattr(cyc_after, "volume_bounces", None), getattr(cyc_after, "volume_step_rate", None)),
        )

    # 12. Elevated cup world alignment + non-1 frame_start=101 VDB frame_offset=100
    _clear_scene()
    off_dir = OUT / "OffsetCache"
    off_dir.mkdir(parents=True, exist_ok=True)
    sb_off = _scene_binding()["handle"]
    _run_program(
        [
            {
                "kind": "fluid_liquid_sim",
                "target": sb_off,
                "parameters": {
                    "preset": "ESPRESSO_POUR",
                    "quality_tier": "DRAFT",
                    "domain_bounds": [0.362, -0.238, 0.75, 0.438, -0.162, 0.90],
                    "particle_count": 12000,
                    "cell_size_m": 0.0028,
                    "frames": 5,
                    "frame_start": 101,
                    "cache_sequence": True,
                    "output_dir": str(off_dir),
                    "liquid_name": "Elevated_Cup",
                    "alias": "elev",
                },
            },
            {
                "kind": "fluid_vdb_sequence",
                "target": sb_off,
                "parameters": {
                    "domain_name": "Elevated_Steam",
                    "sim_mode": "STEAM_PLUME",
                    "advection_mode": "BFECC",
                    "grid_res": 16,
                    "frames": 4,
                    "frame_start": 101,
                    "liquid_object": "$elev",
                    "output_dir": str(off_dir),
                },
            },
        ],
        scene=True,
    )
    elev_stm = bpy.data.objects.get("Elevated_Steam")
    check("elevated_steam_exists", elev_stm is not None and elev_stm.type == "VOLUME", elev_stm)
    loc = tuple(elev_stm.location)
    check(
        "elevated_steam_world_aligned",
        0.25 <= loc[0] <= 0.45 and -0.35 <= loc[1] <= -0.15 and 0.65 <= loc[2] <= 0.85,
        loc,
    )
    check(
        "elevated_steam_frame_101_offset",
        int(elev_stm.data.frame_start) == 101 and int(elev_stm.data.frame_offset) == 100,
        (elev_stm.data.frame_start, elev_stm.data.frame_offset),
    )

    # 13. mode="PREVIEW" writes ZERO disk files and mutates ZERO live scene objects
    prev_dir = OUT / "PreviewZeroDisk"
    prev_dir.mkdir(parents=True, exist_ok=True)
    objs_before_prev = set(bpy.data.objects.keys())
    w = _win()
    queries.invalidate(w)
    prev_sb = _scene_binding()
    prev_args = validate_call("angelo_scene_program", {
        "mode": "PREVIEW",
        "write_set": [prev_sb],
        "operations": [{
            "kind": "fluid_liquid_sim",
            "target": prev_sb["handle"],
            "parameters": {
                "preset": "ESPRESSO_POUR",
                "quality_tier": "DRAFT",
                "frames": 24,
                "cache_sequence": True,
                "output_dir": str(prev_dir),
                "liquid_name": "Preview_Only_Liquid",
            },
        }],
    })
    pjob = native.begin(w, "angelo_scene_program", prev_args)
    pres = {}
    for _ in range(400):
        pres = pjob.poll()
        if pres.get("final") or pres.get("ready_to_commit"):
            break
    native.cleanup_all()
    native.register()
    check("preview_zero_disk_files", list(prev_dir.rglob("*")) == [], list(prev_dir.rglob("*")))
    check("preview_zero_scene_mutation", set(bpy.data.objects.keys()) == objs_before_prev, set(bpy.data.objects.keys()) ^ objs_before_prev)

    # 14. Transactional RELOCATE remaps MESH_SEQUENCE_CACHE + safe CLEAR preserves unrelated files
    reloc_dir = OUT / "RelocatedCache"
    reloc_dir.mkdir(parents=True, exist_ok=True)
    elev_liq = bpy.data.objects.get("Elevated_Cup")
    _run_program(
        [{
            "kind": "sim_cache_manage",
            "target": _scene_binding()["handle"],
            "parameters": {
                "operation": "RELOCATE",
                "cache_dir": str(off_dir),
                "target_dir": str(reloc_dir),
                "domain": "ALL",
            },
        }],
        scene=True,
    )
    msc_mods = [m for m in elev_liq.modifiers if m.type == "MESH_SEQUENCE_CACHE"]
    msc_fp = Path(bpy.path.abspath(str(msc_mods[0].cache_file.filepath))).resolve() if msc_mods else Path("")
    check(
        "relocate_remaps_mesh_sequence_cache",
        bool(msc_mods) and msc_fp.is_file() and str(reloc_dir.resolve()) in str(msc_fp),
        (str(msc_fp), [m.cache_file.filepath for m in msc_mods]),
    )
    sentinel = reloc_dir / "keep_unrelated_user_file.txt"
    sentinel.write_text("do not delete", encoding="utf-8")
    _run_program(
        [{
            "kind": "sim_cache_manage",
            "target": _scene_binding()["handle"],
            "parameters": {
                "operation": "CLEAR",
                "cache_dir": str(reloc_dir),
                "domain": "ALL",
            },
        }],
        scene=True,
    )
    check("clear_preserves_unrelated_files", sentinel.is_file() and sentinel.read_text(encoding="utf-8") == "do not delete", sentinel)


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
        print("ANGELO_APIC_FLUID_E2E_OK")
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
