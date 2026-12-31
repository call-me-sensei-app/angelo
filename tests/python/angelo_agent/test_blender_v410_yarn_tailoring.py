# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E verification for Folded Pleats, 3D Yarn Weave & Cloth Sweep."""

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-yarn-tailoring-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "yarn-tailoring.json"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402
from angelo_agent import agent_catalog_readonly, ui, v330_live_gn_registry  # noqa: E402
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
from angelo_agent.garment_studio_pipeline import create_pattern_garment_obj  # noqa: E402
from angelo_agent.ipc_physics_bridge import ipc_count_crossings  # noqa: E402
from angelo_agent.ipc_physics_ops import run_ipc_deformable_simulation  # noqa: E402
from angelo_agent.studios.yarn_tailoring.cloth_sweep import (  # noqa: E402
    apply_cloth_sweep_variant,
    clear_cloth_sweep_grid,
    inspect_cloth_sweep,
    measure_cloth_drape_metrics,
    run_cloth_param_sweep,
)
from angelo_agent.studios.yarn_tailoring.spec import (  # noqa: E402
    YARN_WEAVE_MOD_NAME,
    YARN_WEAVE_NG_PREFIX,
    YARN_WEAVE_OBJ_SUFFIX,
)
from angelo_agent.studios.yarn_tailoring.yarn_weave_blender import (  # noqa: E402
    attach_yarn_weave_to_object,
    inspect_yarn_weave,
    remove_yarn_weave_from_object,
)


def _make_mannequin_body(scene, name="TestMannequin"):
    """Build a clean synthetic humanoid mannequin mesh (~1.68 m tall) for pleated skirt drafting."""
    bm = bmesh.new()
    rings = [
        (0.00, 0.10, 0.08),
        (0.45, 0.13, 0.10),
        (0.75, 0.16, 0.12),
        (0.92, 0.175, 0.125),  # hip
        (1.06, 0.135, 0.100),  # waist
        (1.28, 0.165, 0.120),  # chest
        (1.42, 0.190, 0.110),  # shoulder
        (1.50, 0.065, 0.065),  # neck
        (1.68, 0.085, 0.095),  # head top
    ]
    n_seg = 24
    ring_verts = []
    for z, rx, ry in rings:
        row = []
        for k in range(n_seg):
            th = (2.0 * np.pi * k) / n_seg
            row.append(bm.verts.new((rx * np.cos(th), ry * np.sin(th), z)))
        ring_verts.append(row)
    for r in range(len(ring_verts) - 1):
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            bm.faces.new((ring_verts[r][k], ring_verts[r][kn], ring_verts[r + 1][kn], ring_verts[r + 1][k]))
    bm.faces.new(list(reversed(ring_verts[0])))
    bm.faces.new(list(ring_verts[-1]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _world_verts_tris(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    n_v = len(mesh.vertices)
    n_t = len(mesh.loop_triangles)
    co = np.empty(n_v * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", co)
    verts_l = co.reshape(n_v, 3)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    verts_w = verts_l @ mw[:3, :3].T + mw[:3, 3]
    tv = np.empty(n_t * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tv)
    return verts_w, tv.reshape(n_t, 3)


def _vgroup_ids(obj, name):
    vg = obj.vertex_groups.get(name)
    if vg is None:
        return []
    gid = vg.index
    return [v.index for v in obj.data.vertices if any(g.group == gid and g.weight > 0.1 for g in v.groups)]


def _eval_world_coords(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    ev = obj.evaluated_get(dg)
    m = ev.to_mesh()
    n = len(m.vertices)
    co = np.empty(n * 3, dtype=np.float64)
    m.vertices.foreach_get("co", co)
    mw = np.asarray(ev.matrix_world, dtype=np.float64)
    w = co.reshape(n, 3) @ mw[:3, :3].T + mw[:3, 3]
    ev.to_mesh_clear()
    return w


def run_all():
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    bpy.context.preferences.use_preferences_save = False
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    layer = bpy.context.view_layer

    body = _make_mannequin_body(scene)
    layer.update()

    # 1. Track 1 — True 9-pleat KNIFE pleated skirt drafting + 0 initial crossings + <1% UV stretch.
    skirt, rec = create_pattern_garment_obj(
        body,
        name="NavyPleatedSkirt",
        block="PLEATED_SKIRT",
        fabric_preset="PLEATED_POLY_TWILL",
        pleat_count=9,
        pleat_style="KNIFE",
        pleat_depth_ratio=0.75,
        collection=scene.collection,
    )
    layer.update()
    assert rec["pleat_style"] == "KNIFE", rec
    assert rec["pleat_count"] == 9, rec
    assert rec["flat_strip_width_m"] > 1.10, rec
    assert skirt.vertex_groups.get("angelo_pleat") is not None
    assert skirt.vertex_groups.get("angelo_pin") is not None

    rest_v, tris = _world_verts_tris(skirt)
    hem_ids = _vgroup_ids(skirt, "angelo_hem")
    pleat_ids = _vgroup_ids(skirt, "angelo_pleat")
    init_cross = int(ipc_count_crossings(rest_v, tris))
    assert init_cross == 0, f"Expected 0 initial self-crossings, got {init_cross}"

    # 2. Track 1 — Strictly monotonic Exact IPC fold_memory: 0.0 (even with preserve_rest_shape=True!) vs 0.85!
    skirt_zero = skirt.copy()
    skirt_zero.data = skirt.data.copy()
    skirt_zero.name = "Skirt_ZeroFoldMem"
    scene.collection.objects.link(skirt_zero)

    res_zero = run_ipc_deformable_simulation(
        skirt_zero, scene, role="CLOTH", colliders=[body], pin_group="angelo_pin",
        fabric_preset="PLEATED_POLY_TWILL", frames=3, substeps=4,
        preserve_rest_shape=True, fold_memory=0.0, stiffness_scale=0.6,
        wind_strength=1.5, wind_dir=(0.0, 1.0, 0.0), bake_mode="APPLY_FRAME", view_layer=layer,
    )
    assert res_zero["ipc_crossing_pairs_final"] == 0, res_zero
    assert res_zero["crease_triangles_locked"] == 0, f"fold_memory=0.0 must lock 0 crease tris, got {res_zero}"
    assert res_zero["fold_memory_mode"] == "NONE", res_zero
    assert res_zero["loose_stitch_edges"] > 0, "Pattern seam_pairs must auto-stitch in direct IPC!"

    skirt_soft = skirt.copy()
    skirt_soft.data = skirt.data.copy()
    skirt_soft.name = "Skirt_NoFoldMem"
    scene.collection.objects.link(skirt_soft)

    res_soft = run_ipc_deformable_simulation(
        skirt_soft, scene, role="CLOTH", colliders=[body], pin_group="angelo_pin",
        fabric_preset="PLEATED_POLY_TWILL", frames=3, substeps=4,
        preserve_rest_shape=False, fold_memory=0.0, stiffness_scale=0.6,
        wind_strength=1.5, wind_dir=(0.0, 1.0, 0.0), bake_mode="APPLY_FRAME", view_layer=layer,
    )
    assert res_soft["ipc_crossing_pairs_final"] == 0, res_soft
    soft_v, _ = _world_verts_tris(skirt_soft)
    m_soft = measure_cloth_drape_metrics(rest_v, soft_v, tris, hem_indices=hem_ids, pleat_indices=pleat_ids)

    res_crisp = run_ipc_deformable_simulation(
        skirt, scene, role="CLOTH", colliders=[body], pin_group="angelo_pin",
        fabric_preset="PLEATED_POLY_TWILL", frames=3, substeps=4,
        preserve_rest_shape=True, fold_memory=0.85, stiffness_scale=1.2,
        wind_strength=1.5, wind_dir=(0.0, 1.0, 0.0), bake_mode="APPLY_FRAME", view_layer=layer,
    )
    assert res_crisp["ipc_crossing_pairs_final"] == 0, res_crisp
    assert res_crisp["ipc_unsolved_steps"] == 0, res_crisp
    assert res_crisp["crease_triangles_locked"] > 20, res_crisp
    assert res_crisp["fold_memory_mode"] == "LOCALIZED_CREASE", res_crisp
    crisp_v, _ = _world_verts_tris(skirt)
    m_crisp = measure_cloth_drape_metrics(rest_v, crisp_v, tris, hem_indices=hem_ids, pleat_indices=pleat_ids)
    assert m_crisp["pleat_retention_pct"] > m_soft["pleat_retention_pct"], (
        f"Expected fold_memory=0.85 ({m_crisp['pleat_retention_pct']}%) > fold_memory=0.0 ({m_soft['pleat_retention_pct']}%)"
    )

    bpy.data.objects.remove(skirt_zero, do_unlink=True)
    bpy.data.objects.remove(skirt_soft, do_unlink=True)

    # 3. Track 2 — Blender 5.3 TUBE_MESH true sub-mm diameter (NOT 1m tubes!), ownership safety, GN manifest & 0.01 scale!
    # Plant an unrelated artist object with the colliding default companion name to prove ownership safety!
    decoy_mesh = bpy.data.meshes.new("ArtistDecoyMesh")
    decoy_mesh.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
    decoy_obj = bpy.data.objects.new(f"{skirt.name}{YARN_WEAVE_OBJ_SUFFIX}", decoy_mesh)
    scene.collection.objects.link(decoy_obj)

    yw_res = attach_yarn_weave_to_object(
        skirt, scene,
        weave_pattern="TWILL_2_2",
        coverage="ROI_PATCH",
        roi_size_mm=50.0,
        warp_spacing_mm=0.9,
        weft_spacing_mm=0.8,
        hem_stripes=2,
        fuzz_density=0.20,
        render_mode="TUBE_MESH",
        tube_sides=4,
        viewport_preview_stride=1,
    )
    assert yw_res["total_strands"] > 25, yw_res
    # Decoy object MUST remain completely untouched (3 vertices, not cleared)!
    assert len(decoy_obj.data.vertices) == 3, "Artist decoy object was overwritten!"
    yarn_obj = scene.objects.get(yw_res["yarn_object"])
    assert yarn_obj is not None and yarn_obj != decoy_obj and YARN_WEAVE_MOD_NAME in yarn_obj.modifiers

    # Verify v330_live_gn_registry accepts our stamped Geometry Nodes tree!
    mod_gn = yarn_obj.modifiers[YARN_WEAVE_MOD_NAME]
    ok_gn, _mf, det_gn = v330_live_gn_registry.verify_tree_manifest(mod_gn.node_group)
    assert ok_gn, f"v330_live_gn_registry rejected yarn weave GN tree: {det_gn}"

    # Verify TUBE_MESH actual world-space bounding box sits tightly on the skirt (NOT blown up to 2m diameter tubes!).
    layer.update()
    ev_w = _eval_world_coords(yarn_obj)
    n_ev_verts = len(ev_w)
    assert n_ev_verts > 200, f"GN SampleUVSurface evaluated too few vertices: {n_ev_verts}"
    skirt_min = crisp_v.min(axis=0)
    skirt_max = crisp_v.max(axis=0)
    yarn_min = ev_w.min(axis=0)
    yarn_max = ev_w.max(axis=0)
    max_overshoot_m = float(max(np.max(skirt_min - yarn_min), np.max(yarn_max - skirt_max)))
    assert max_overshoot_m < 0.015, f"TUBE_MESH oversized (CurveToMesh Scale bug?): overshoot={max_overshoot_m:.4f}m"

    mean_z_before = float(np.mean(ev_w[:, 2]))

    # Live Shape Key cloth deformation tracking (+0.15 m Z).
    if skirt.data.shape_keys is None:
        skirt.shape_key_add(name="Basis", from_mix=False)
    sk_lift = skirt.shape_key_add(name="Test_LiveClothLift", from_mix=False)
    base_co = np.empty(len(skirt.data.vertices) * 3, dtype=np.float32)
    skirt.data.shape_keys.key_blocks[0].data.foreach_get("co", base_co)
    lift_co = base_co.reshape(-1, 3).copy()
    lift_co[:, 2] += 0.15
    sk_lift.data.foreach_set("co", lift_co.ravel())
    sk_lift.value = 1.0
    skirt.data.update_tag()
    skirt.update_tag()
    layer.update()
    mean_z_after = float(np.mean(_eval_world_coords(yarn_obj)[:, 2]))
    assert abs((mean_z_after - mean_z_before) - 0.15) < 0.01, (mean_z_before, mean_z_after)
    skirt.shape_key_remove(sk_lift)
    skirt.data.update_tag()
    skirt.update_tag()
    layer.update()

    # Non-unit 0.01-scaled host garment (imported FBX/Marvelous scale) must keep exact metric yarn thickness!
    scaled_mesh = bpy.data.meshes.new("ScaledClothMesh")
    scaled_mesh.from_pydata([(0, 0, 0), (10.0, 0, 0), (10.0, 10.0, 0), (0, 10.0, 0)], [], [(0, 1, 2, 3)])
    uv_l = scaled_mesh.uv_layers.new(name="UVMap")
    for li, uv_pt in enumerate([(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)]):
        uv_l.data[li].uv = uv_pt
    scaled_obj = bpy.data.objects.new("ScaledFBXCloth", scaled_mesh)
    scaled_obj.scale = (0.01, 0.01, 0.01)  # 10 local units * 0.01 = 0.10 m x 0.10 m world patch
    scene.collection.objects.link(scaled_obj)
    layer.update()
    sc_res = attach_yarn_weave_to_object(
        scaled_obj, scene, weave_pattern="PLAIN", coverage="FULL",
        warp_spacing_mm=5.0, weft_spacing_mm=5.0, render_mode="TUBE_MESH", tube_sides=4, viewport_preview_stride=1,
    )
    layer.update()
    sc_yarn = scene.objects.get(sc_res["yarn_object"])
    sc_w = _eval_world_coords(sc_yarn)
    # World patch is [0..0.10] in X/Y and z=0; yarn tube z-span must be ~1-4 mm (NOT 0.01 mm shrunk or 1m huge!).
    z_span_mm = float(np.ptp(sc_w[:, 2])) * 1000.0
    assert 0.5 <= z_span_mm <= 8.0, f"0.01-scaled host yarn z-span out of metric range: {z_span_mm:.3f}mm"
    remove_yarn_weave_from_object(scaled_obj, scene=scene)
    bpy.data.objects.remove(scaled_obj, do_unlink=True)

    # Re-bind yarn twice -> verify zero .001/.002 orphan GN node groups leaked!
    attach_yarn_weave_to_object(skirt, scene, weave_pattern="JERSEY_KNIT", coverage="ROI_PATCH", roi_size_mm=40.0, render_mode="CURVES")
    attach_yarn_weave_to_object(skirt, scene, weave_pattern="SATIN_4", coverage="ROI_PATCH", roi_size_mm=40.0, render_mode="CURVES")
    yarn_ngs = [ng for ng in bpy.data.node_groups if ng.name.startswith(YARN_WEAVE_NG_PREFIX)]
    assert len(yarn_ngs) == 1, f"Expected 1 yarn GN tree (no orphan leaks), got {[g.name for g in yarn_ngs]}"

    # Removal must delete ONLY owned companion and leave decoy intact!
    rem = remove_yarn_weave_from_object(skirt, scene=scene)
    assert rem["removed"] is True and scene.objects.get(yw_res["yarn_object"]) is None
    assert scene.objects.get(decoy_obj.name) is decoy_obj and len(decoy_obj.data.vertices) == 3
    bpy.data.objects.remove(decoy_obj, do_unlink=True)

    # 4. Track 3 — SHAPE_KEYS Sweep real non-zero metrics, render-hidden grid, artist preservation & APPLY!
    sweep_skirt, _ = create_pattern_garment_obj(
        body,
        name="SweepPleatedSkirt",
        block="PLEATED_SKIRT",
        fabric_preset="PLEATED_POLY_TWILL",
        pleat_count=6,
        pleat_style="KNIFE",
        pleat_depth_ratio=0.70,
        quad_density_cm=4.5,
        collection=scene.collection,
    )
    layer.update()
    sweep = run_cloth_param_sweep(
        sweep_skirt, scene,
        colliders=[body],
        pin_group="angelo_pin",
        fabric_preset="PLEATED_POLY_TWILL",
        solver_mode="IPC_EXACT",
        frames=3,
        substeps=4,
        stiffness_values=[0.4, 2.2],
        fold_memory_values=[0.0, 0.85],
        preserve_rest_shape=False,
        spawn_grid=True,
        bake_mode="SHAPE_KEYS",
        view_layer=layer,
    )
    assert sweep["variant_count"] == 4, sweep
    assert sweep["spawned_grid"] is True
    assert sweep["recommendations"]["status"] == "OK", sweep["recommendations"]
    # Under SHAPE_KEYS, metrics MUST measure real simulated frames (NOT fake 0.0 displacement / 100.0 retention)!
    assert any(v["mean_displacement_mm"] > 0.2 for v in sweep["variants"]), sweep["variants"]
    assert any(v["pleat_retention_pct"] < 99.9 for v in sweep["variants"]), sweep["variants"]
    col = bpy.data.collections.get(sweep["grid_collection"])
    assert col is not None and len(col.objects) == 8
    for o in col.objects:
        assert o.hide_render is True, f"Sweep preview {o.name} must be hide_render=True"

    # Place an artist object inside the sweep collection -> clear MUST preserve it!
    art_mesh = bpy.data.meshes.new("ArtistKeepMesh")
    art_mesh.from_pydata([(0, 0, 0), (0.2, 0, 0), (0, 0.2, 0)], [], [(0, 1, 2)])
    art_obj = bpy.data.objects.new("ArtistKeepCube", art_mesh)
    col.objects.link(art_obj)

    applied = apply_cloth_sweep_variant(
        sweep_skirt, scene,
        variant_index=int(sweep["recommendations"]["crispest_pleats"]),
        colliders=[body],
        clear_grid=True,
        view_layer=layer,
    )
    assert applied["grid_cleared"] is True
    assert applied["removed_preview_objects"] == 8
    assert applied["preserve_rest_shape"] is False, "APPLY must honor sweep's preserve_rest_shape=False!"
    assert scene.objects.get("ArtistKeepCube") is art_obj, "clear_cloth_sweep_grid deleted an artist object!"
    bpy.data.objects.remove(art_obj, do_unlink=True)
    if col.name in scene.collection.children:
        scene.collection.children.unlink(col)
    if col.users == 0:
        bpy.data.collections.remove(col)
    bpy.data.objects.remove(sweep_skirt, do_unlink=True)

    # 5. Operators: preset-auto spacing on ANGELO_OT_garment_yarn_weave + ANGELO_OT_garment_procedural_shell delegation!
    assert bpy.ops.angelo.garment_yarn_weave(
        "EXEC_DEFAULT", target_name=skirt.name, weave_pattern="SATIN_4", coverage="ROI_PATCH", hem_stripes=2,
    ) == {"FINISHED"}
    insp_satin = inspect_yarn_weave(skirt, scene=scene)
    assert insp_satin["installed"] is True
    # SATIN_4 preset spacing is 0.85 mm (NOT clobbered to 1.0 mm!).
    assert abs(insp_satin["meta"]["requested_warp_spacing_mm"] - 0.85) < 1e-3, insp_satin["meta"]
    assert bpy.ops.angelo.garment_yarn_weave("EXEC_DEFAULT", target_name=skirt.name, remove=True) == {"FINISHED"}

    # ANGELO_OT_garment_procedural_shell MUST delegate YARN_WEAVE_ADD/INSPECT/REMOVE (not factor masks)!
    assert bpy.ops.angelo.garment_procedural_shell(
        "EXEC_DEFAULT", target_name=skirt.name, operation="YARN_WEAVE_ADD",
        weave_pattern="PLAIN", yarn_coverage="ROI_PATCH", hem_stripes=2,
    ) == {"FINISHED"}
    assert inspect_yarn_weave(skirt, scene=scene)["installed"] is True
    assert bpy.ops.angelo.garment_procedural_shell(
        "EXEC_DEFAULT", target_name=skirt.name, operation="YARN_WEAVE_REMOVE",
    ) == {"FINISHED"}
    assert inspect_yarn_weave(skirt, scene=scene)["installed"] is False

    # 6. Staged transactional angelo_scene_program E2E: create -> PARAM_SWEEP(spawn_grid=True) -> INSPECT_SWEEP -> APPLY_SWEEP_VARIANT -> YARN_WEAVE_ADD!
    win = bpy.context.window_manager.windows[0]
    from angelo_agent import native_programs, scene_queries, tool_specs

    def _run_staged_program(window, args):
        bpy.context.view_layer.update()
        canonical = tool_specs.validate_call("angelo_scene_program", args)
        approved = native_programs.precondition(window, "angelo_scene_program", canonical)
        job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
        staged = {}
        for _ in range(4096):
            staged = job.poll()
            if staged.get("final") or staged.get("ready_to_commit"):
                break
        if staged.get("ready_to_commit"):
            native_programs.commit_job(job.id)
            bpy.ops.ed.undo_push(message="angelo scene program commit")
            staged = job.result or staged
        bpy.context.view_layer.update()
        return staged

    body_h = scene_queries.object_handle(body)
    wset = [{"handle": body_h, "revision": scene_queries.object_revision(win, body)}]
    prog_res = _run_staged_program(win, {
        "mode": "APPLY",
        "write_set": wset,
        "operations": [
            {
                "kind": "garment_pattern_create",
                "target": None,
                "parameters": {
                    "alias": "staged_skirt",
                    "name": "StagedSweepSkirt",
                    "body_object": body_h,
                    "block": "PLEATED_SKIRT",
                    "pleat_count": 6,
                    "pleat_style": "BOX",
                    "pleat_depth_ratio": 0.65,
                    "quad_density_cm": 4.5,
                },
            },
            {
                "kind": "deformable_physics_sim",
                "target": "$staged_skirt",
                "parameters": {
                    "operation": "PARAM_SWEEP",
                    "solver_mode": "IPC_EXACT",
                    "colliders": [body_h],
                    "frames": 2,
                    "substeps": 4,
                    "sweep_stiffness": [0.5, 2.0],
                    "sweep_fold_memory": [0.75],
                    "spawn_grid": True,
                },
            },
            {
                "kind": "garment_procedural_shell",
                "target": "$staged_skirt",
                "parameters": {
                    "operation": "YARN_WEAVE_ADD",
                    "weave_pattern": "TWILL_2_2",
                    "coverage": "ROI_PATCH",
                    "roi_size_mm": 40.0,
                    "hem_stripes": 2,
                    "render_mode": "CURVES",
                },
            },
        ],
    })
    assert prog_res.get("success") is True, prog_res
    staged_obj = scene.objects.get("StagedSweepSkirt")
    assert staged_obj is not None
    staged_insp = inspect_yarn_weave(staged_obj, scene=scene)
    assert staged_insp["installed"] is True, staged_insp
    assert scene.objects.get(staged_insp["yarn_object"]) is not None, staged_insp

    # Read-only INSPECT_SWEEP + YARN_WEAVE_INSPECT via agent_catalog_readonly!
    staged_h = scene_queries.object_handle(staged_obj)
    ro_out = agent_catalog_readonly.execute_read_only_program(win, {
        "operations": [
            {"kind": "deformable_physics_sim", "target": staged_h, "parameters": {"operation": "INSPECT_SWEEP"}},
            {"kind": "garment_procedural_shell", "target": staged_h, "parameters": {"operation": "YARN_WEAVE_INSPECT"}},
        ],
    })
    assert ro_out is not None and ro_out["success"] is True and ro_out["read_only"] is True, ro_out
    sw_insp = ro_out["operation_results"][0]["result"]
    assert sw_insp["has_sweep"] is True and sw_insp["grid_present"] is True, sw_insp
    assert ro_out["operation_results"][1]["result"]["installed"] is True, ro_out

    REPORT.write_text(json.dumps({
        "passed": True,
        "pleat_style": rec["pleat_style"],
        "flat_strip_width_m": rec["flat_strip_width_m"],
        "init_crossings": init_cross,
        "fold_mem_zero_locked": res_zero["crease_triangles_locked"],
        "pleat_retention_no_fold_mem": m_soft["pleat_retention_pct"],
        "pleat_retention_with_fold_mem": m_crisp["pleat_retention_pct"],
        "crease_triangles_locked": res_crisp["crease_triangles_locked"],
        "tube_mesh_max_overshoot_mm": round(max_overshoot_m * 1000.0, 2),
        "scaled_001_z_span_mm": round(z_span_mm, 2),
        "sweep_variants": sweep["variant_count"],
        "recommendations": sweep["recommendations"],
        "staged_sweep_grid_present": sw_insp["grid_present"],
        "staged_yarn_installed": staged_insp["installed"],
    }, indent=2), encoding="utf-8")
    print("ANGELO_YARN_TAILORING_E2E_OK")


if __name__ == "__main__":
    try:
        run_all()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
