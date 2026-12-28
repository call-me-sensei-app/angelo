# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for v3.0.0 Flesh Inertia/Sliding, Slotted-Action Time Editor, Heavy Proxy/Sparse Undo, Deep EXR Exchange & v2.7/v3.0 Cards."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v30-anim-comp-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "v30-anim-comp.json"

from angelo_agent import card_host, scene_queries, scene_settings, ui  # noqa: E402
from angelo_agent.time_editor_ops import _get_action_fcurves, _new_slotted_action  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_animated_armature_and_clips(scene):
    arm_data = bpy.data.armatures.new("HeroArmData")
    arm_obj = bpy.data.objects.new("HeroArm", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    root = arm_data.edit_bones.new("Root")
    root.head, root.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 0.9)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Author ClipA (frames 1..10): root moves Y 0->2.0m and yaws 0->0.5 rad
    act_a, _s1, fcs_a = _new_slotted_action("ClipWalkA", arm_obj)
    for idx, vals in ((0, [(1, 0.0), (10, 0.0)]), (1, [(1, 0.0), (10, 2.0)]), (2, [(1, 0.0), (10, 0.0)])):
        fc = fcs_a.new(data_path='pose.bones["Root"].location', index=idx)
        fc.keyframe_points.add(len(vals))
        for k, (f, v) in enumerate(vals):
            fc.keyframe_points[k].co = (f, v)
        fc.update()
    fc_ya = fcs_a.new(data_path='pose.bones["Root"].rotation_euler', index=2)
    fc_ya.keyframe_points.add(2)
    fc_ya.keyframe_points[0].co = (1, 0.0)
    fc_ya.keyframe_points[1].co = (10, 0.5)
    fc_ya.update()

    # Author ClipB (frames 1..9): starts at origin (0,0,0), moves Y 0->1.6m
    act_b, _s2, fcs_b = _new_slotted_action("ClipTurnB", arm_obj)
    for idx, vals in ((0, [(1, 0.0), (9, 0.0)]), (1, [(1, 0.0), (9, 1.6)]), (2, [(1, 0.0), (9, 0.0)])):
        fc = fcs_b.new(data_path='pose.bones["Root"].location', index=idx)
        fc.keyframe_points.add(len(vals))
        for k, (f, v) in enumerate(vals):
            fc.keyframe_points[k].co = (f, v)
        fc.update()
    fc_yb = fcs_b.new(data_path='pose.bones["Root"].rotation_euler', index=2)
    fc_yb.keyframe_points.add(2)
    fc_yb.keyframe_points[0].co = (1, 0.0)
    fc_yb.keyframe_points[1].co = (9, 0.25)
    fc_yb.update()
    return arm_obj, act_a, act_b


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 2
    arm_obj, _act_a, _act_b = _make_animated_armature_and_clips(scene)

    # Soft-tissue flesh sphere animated rapidly along X so real acceleration induces viscoelastic lag
    flesh_me = bpy.data.meshes.new("FleshMesh")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.35)
    bm.to_mesh(flesh_me)
    bm.free()
    flesh_obj = bpy.data.objects.new("FleshBody", flesh_me)
    scene.collection.objects.link(flesh_obj)
    for f, x in ((1, 0.0), (4, 0.0), (7, 0.8), (10, 0.8)):
        flesh_obj.location = (x, 0.0, 0.45)
        flesh_obj.keyframe_insert("location", frame=f)

    # Dense background icosphere (> 500 faces) for Heavy-Scene Proxy + Sparse Undo
    dense_me = bpy.data.meshes.new("DensePropMesh")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=3, radius=0.6)
    bm.to_mesh(dense_me)
    bm.free()
    dense_obj = bpy.data.objects.new("DenseProp", dense_me)
    dense_obj.location = (0.0, 0.0, 0.0)
    scene.collection.objects.link(dense_obj)

    # Second overlapping plane directly behind DenseProp along camera Z so Deep EXR gets >= 2 hits/pixel!
    back_me = bpy.data.meshes.new("BackPlateMesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=2.0)
    bm.to_mesh(back_me)
    bm.free()
    back_obj = bpy.data.objects.new("BackPlate", back_me)
    back_obj.location = (0.0, 2.0, 0.0)
    back_obj.rotation_euler = (1.5707963, 0.0, 0.0)
    scene.collection.objects.link(back_obj)

    # 3D Null locator & Camera
    null_obj = bpy.data.objects.new("TrackNull", None)
    null_obj.location = (0.2, 0.5, 0.1)
    scene.collection.objects.link(null_obj)

    cam_data = bpy.data.cameras.new("MainCamData")
    cam_obj = bpy.data.objects.new("MainCam", cam_data)
    cam_obj.location = (0.0, -4.0, 0.0)
    cam_obj.rotation_euler = (1.5707963, 0.0, 0.0)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    bpy.ops.ed.undo_push(message="v30_ac_init")

    import shutil
    deep_dir = OUT / "deep_exr_out"
    if deep_dir.exists():
        shutil.rmtree(deep_dir)
    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_arm, r_arm = scene_queries.object_handle(arm_obj), scene_queries.object_revision(window, arm_obj)
    h_fl, r_fl = scene_queries.object_handle(flesh_obj), scene_queries.object_revision(window, flesh_obj)
    h_dn, r_dn = scene_queries.object_handle(dense_obj), scene_queries.object_revision(window, dense_obj)
    h_nu, r_nu = scene_queries.object_handle(null_obj), scene_queries.object_revision(window, null_obj)
    h_s, r_s = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_arm, "revision": r_arm},
        {"handle": h_fl, "revision": r_fl},
        {"handle": h_dn, "revision": r_dn},
        {"handle": h_nu, "revision": r_nu},
        {"handle": h_s, "revision": r_s},
    ]

    ops = [
        {"kind": "flesh_dynamic_sim", "target": h_fl, "parameters": {
            "armature": h_arm, "tissue_preset": "ADIPOSE_SOFT", "frames": 10, "substeps": 2,
            "inertia_scale": 1.2, "slide_strength": 0.6, "bake_shape_key": True,
        }},
        {"kind": "time_editor_clips", "target": h_s, "parameters": {
            "operation": "STITCH_ROOT_MOTION", "armature": h_arm,
            "clip_a_action": "ClipWalkA", "clip_b_action": "ClipTurnB",
            "root_bone": "Root", "blend_frames": 4, "output_action": "StitchedHeroRun",
        }},
        {"kind": "heavy_scene_perf", "target": h_s, "parameters": {
            "operation": "PROXY_OPTIMIZE", "poly_threshold": 200, "active_object": h_fl,
        }},
        {"kind": "deep_exr_exchange", "target": h_s, "parameters": {
            "operation": "EXPORT_DEEP_AND_COMP", "output_dir": str(deep_dir),
            "frame_start": 1, "frame_end": 2, "width": 48, "height": 32,
            "depth_slices": 4, "include_null_objects": [h_nu],
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert flesh_obj.data.shape_keys is None, "PREVIEW mutated flesh shape keys!"
    assert "StitchedHeroRun" not in bpy.data.actions, "PREVIEW created stitched Action!"
    assert dense_obj.display_type != "BOUNDS", "PREVIEW switched dense object to proxy!"
    assert not (deep_dir / "compositor_exchange.json").exists(), "PREVIEW wrote Deep EXR files!"

    bpy.ops.ed.undo_push(message="before_v30_ac_apply")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    live_flesh = bpy.data.objects["FleshBody"]
    assert live_flesh.data.shape_keys is not None and "Angelo_FleshDynamic" in live_flesh.data.shape_keys.key_blocks
    sk_basis = live_flesh.data.shape_keys.key_blocks["Basis"]
    sk_dyn = live_flesh.data.shape_keys.key_blocks["Angelo_FleshDynamic"]
    max_sk_disp = max((sk_dyn.data[i].co - sk_basis.data[i].co).length for i in range(len(sk_basis.data)))
    assert max_sk_disp > 1e-4, f"Flesh dynamic shape key showed zero viscoelastic lag: {max_sk_disp}"

    # Verify Blender 5.3 Slotted Action Time Editor root-motion stitching
    stitched = bpy.data.actions.get("StitchedHeroRun")
    assert stitched is not None
    fcs_out = _get_action_fcurves(stitched)
    assert len(fcs_out) >= 4
    # Frame 14 (end of stitched clip) should continue forward in rotated world direction beyond ClipA's Y=2.0,
    # and velocity across the blend seam (frames 6..10) must be smooth without a 2x root-motion lurch!
    y_fc = next(fc for fc in fcs_out if fc.data_path.endswith("location") and fc.array_index == 1)
    assert y_fc.evaluate(14.0) > 2.5, f"Root motion stitching did not advance past ClipA end: {y_fc.evaluate(14.0)}"
    steps_y = [abs(y_fc.evaluate(float(fr + 1)) - y_fc.evaluate(float(fr))) for fr in range(2, 13)]
    max_jump = max(abs(steps_y[i + 1] - steps_y[i]) for i in range(len(steps_y) - 1))
    assert max_jump < 0.15, f"Root-motion blend seam lurch too high: max_jump={max_jump:.4f}, steps={steps_y}"

    # Verify Heavy-Scene Proxy worked on dense prop while keeping active flesh mesh intact
    assert bpy.data.objects["DenseProp"].display_type == "BOUNDS"
    assert bpy.data.objects["FleshBody"].display_type != "BOUNDS"

    # Verify Deep EXR multi-hit strata + OPEN_EXR_MULTILAYER + .chan + JSON
    comp_man = json.loads((deep_dir / "compositor_exchange.json").read_text(encoding="utf-8"))
    assert comp_man["max_deep_samples_per_pixel"] >= 2, f"Expected >=2 deep hits/px: {comp_man}"
    assert Path(comp_man["camera_chan"]).is_file()
    assert Path(comp_man["multilayer_exr"]).is_file() and Path(comp_man["multilayer_exr"]).stat().st_size > 100
    assert "TrackNull" in comp_man["null_locators"] and len(comp_man["null_locators"]["TrackNull"]) == 2
    npz = np.load(comp_man["deep_sample_files"][0])
    assert int(npz["sample_counts"].max()) >= 2

    # Verify Sparse Incremental Undo roundtrip (save base -> move 3 verts -> save sparse delta -> revert!)
    scene_queries.invalidate()
    h_dn2, r_dn2 = scene_queries.object_handle(bpy.data.objects["DenseProp"]), scene_queries.object_revision(window, bpy.data.objects["DenseProp"])
    h_s2, r_s2 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    w2 = [{"handle": h_dn2, "revision": r_dn2}, {"handle": h_s2, "revision": r_s2}]
    r_sv1 = _run_program(window, {"mode": "APPLY", "write_set": w2, "operations": [
        {"kind": "heavy_scene_perf", "target": h_s2, "parameters": {"operation": "INCREMENTAL_UNDO_SAVE", "target_object": h_dn2}},
    ]})
    assert r_sv1["status"] == "committed"
    from angelo_agent.v30_anim_comp_spec import INC_UNDO_PROP
    from angelo_agent.perf_deep_exr_helpers import unpack_inc_undo_state
    _base_u1, _deltas_u1 = unpack_inc_undo_state(bpy.data.objects["DenseProp"][INC_UNDO_PROP])
    assert _base_u1 is not None and len(_deltas_u1) == 0, (
        f"Expected 0 deltas after base checkpoint APPLY (no staged double-push): {len(_deltas_u1)}"
    )
    orig_v0 = bpy.data.objects["DenseProp"].data.vertices[0].co.copy()
    for vi in range(3):
        bpy.data.objects["DenseProp"].data.vertices[vi].co.z += 0.25
    bpy.data.objects["DenseProp"].data.update()
    scene_queries.invalidate()
    h_dn3, r_dn3 = scene_queries.object_handle(bpy.data.objects["DenseProp"]), scene_queries.object_revision(window, bpy.data.objects["DenseProp"])
    h_s3, r_s3 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    w3 = [{"handle": h_dn3, "revision": r_dn3}, {"handle": h_s3, "revision": r_s3}]
    r_sv2 = _run_program(window, {"mode": "APPLY", "write_set": w3, "operations": [
        {"kind": "heavy_scene_perf", "target": h_s3, "parameters": {"operation": "INCREMENTAL_UNDO_SAVE", "target_object": h_dn3}},
        {"kind": "heavy_scene_perf", "target": h_s3, "parameters": {"operation": "INCREMENTAL_UNDO_REVERT", "target_object": h_dn3}},
    ]})
    assert r_sv2["status"] == "committed"
    assert (bpy.data.objects["DenseProp"].data.vertices[0].co - orig_v0).length < 1e-5, "Sparse incremental undo did not restore vertex!"

    # Verify all 4 new v2.7/v3.0 corner card operators open, execute live actions, & close cleanly in Blender 5.3!
    from angelo_agent import card_scene, v27_char_ui, v27_physics_ui, v30_fluids_ui, v30_pipeline_ui
    bpy.context.view_layer.objects.active = bpy.data.objects["DenseProp"]
    bpy.data.objects["DenseProp"].select_set(True)
    scope = card_scene.resolve(bpy.context)
    assert v27_physics_ui._V27PhysicsSource(scope).apply("sculpt", "CONCRETE_RUBBLE")[0]
    assert v27_char_ui._V27CharSource(scope).apply("creature_rig", "QUADRUPED")[0]
    assert v30_fluids_ui._V30FluidsSource(scope).apply("smoke_sim", "SMOKE")[0]
    assert v30_pipeline_ui._V30PipelineSource(scope).apply("restore_full", "ALL")[0]
    opened_cards = []
    for op_name in ("v27_physics_card", "v27_char_card", "v30_fluids_card", "v30_pipeline_card"):
        res_op = getattr(bpy.ops.angelo, op_name)()
        assert "FINISHED" in res_op, f"Card operator angelo.{op_name} failed: {res_op}"
        opened_cards.append(op_name)
        card_host.close("done")

    return {
        "flesh_max_disp_mm": round(max_sk_disp * 1000.0, 3),
        "stitched_channels": len(fcs_out),
        "deep_max_samples_per_px": comp_man["max_deep_samples_per_pixel"],
        "exr_bytes": Path(comp_man["multilayer_exr"]).stat().st_size,
        "sparse_undo_verified": True,
        "cards_opened": opened_cards,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_V30_ANIM_COMP_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
