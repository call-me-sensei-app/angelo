# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 E2E suite for v4.1.0 Weighted Cinematic Camera Studio (Full 3-Track Scope).

Verifies inside live headless Blender/Angelo:
1. ``LIST_CATALOG`` & ``COMPILE_SHOT`` with ``preset='STREET_HANDOFF'`` (5-support mid-shot handoffs:
   SHOULDER -> VEHICLE -> CRANE -> FPV -> STABILIZER), ``lens_kit='ANAMORPHIC_2X'``, ``emit_footsteps=True``,
   and ``spawn_gear_proxy=True`` — verifying non-destructive ``Angelo_CineRig_*`` parent Empty, continuous
   gimbal-safe F-Curves, 43.9 mm anamorphic gate, 2.0 bokeh ratio, Timeline footstep markers, and viewport-only proxy.
2. Live ``TRAIL`` following an animated moving Hero mesh + dynamic ``pulls`` (``target_object``) + overshooting
   ``whips`` + log-focal ``zooms`` on ``CINE_ZOOM``.
3. Native Blender ``BVHTree`` swept mesh collision (``set.touch`` naming ``BlockerWall``) + ``frame.leaves`` +
   ``frame.soft`` detection in ``AUDIT_CAMERA``, plus verified bisection ``AUTO_FIX`` clearing a rushed DOLLY shot.
4. ``APPLY_LENS_KIT`` with ``VINTAGE_FF`` focal snapping (34 -> 35 mm), T-stop clamping (1.0 -> 1.3), 15 bokeh
   blades, and chaining cleanly into Angelo's native ``camera_look`` + focus breathing driver.
5. ``AUDIT_STORYBOARD`` bridge auditing a multi-shot ``storyboard_previs_ops`` timeline end-to-end.
6. Standalone ``BAKE_SHOT`` (exact pose preservation + rig detachment) and lossless ``REMOVE_SHOT`` restoring
   the camera's exact pre-rig transform, lens, and cleaning up proxies & ``Angelo_CamStep_*`` markers.
7. Audit P0/P1 regressions: empty-scene ``dry_run=True`` zero allocation, explicit missing camera ``NOT_FOUND``,
   lossless optical Action/F-Curve restoration, parented ``BAKE_SHOT``, ``Angelo_CharStep_*`` marker coexistence,
   and ``FOLLOW`` ``AUTO_FIX`` metadata preservation.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import math  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cine-camera-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import ui  # noqa: E402
from angelo_agent.studios._shared.fcurve_io import write_fcurve_samples  # noqa: E402
from angelo_agent.studios.cine_camera import ops as cc_ops, spec as cc_spec  # noqa: E402
from angelo_agent.studios.storyboard_previs import ops as sb_ops  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_box(scene, name, location, size=(1.0, 1.0, 1.0)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= size[0]
        v.co.y *= size[1]
        v.co.z *= size[2]
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    obj = bpy.data.objects.new(name, me)
    obj.location = location
    scene.collection.objects.link(obj)
    return obj


def _make_camera(scene, name, location=(0.0, -6.0, 1.6)):
    cdata = bpy.data.cameras.new(name)
    cobj = bpy.data.objects.new(name, cdata)
    cobj.location = location
    cobj.rotation_euler = (0.5 * math.pi, 0.0, 0.0)
    scene.collection.objects.link(cobj)
    return cobj


def _ctx(scene):
    return SimpleNamespace(
        scene=scene,
        view_layer=bpy.context.view_layer,
        evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get,
        is_live_card=True,
    )


def _call(ctx, **params):
    rec = cc_ops.apply_cine_camera_ops(ctx, {"kind": "cine_camera_ops", "target": None, "parameters": params})
    assert rec.get("ok"), f"cine_camera_ops({params.get('operation')}) failed: {rec}"
    return rec["measured"]


def run_suite():
    report = {"tests": []}

    # --- Test 1: Multi-rig STREET_HANDOFF preset + Anamorphic 2x kit + Footsteps + Rig Proxy ---
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.frame_start = 1
    scene.frame_end = 289
    hero = _make_box(scene, "HeroSphere", (0.0, 0.0, 1.0), (0.6, 0.6, 0.6))
    cam = _make_camera(scene, "MainCam", (0.0, -8.0, 1.8))
    scene.camera = cam
    ctx = _ctx(scene)

    cat = _call(ctx, operation="LIST_CATALOG")
    assert len(cat["supports"]) == 18
    assert len(cat["lens_kits"]) == 7
    assert len(cat["framing_sizes"]) == 8

    res1 = _call(
        ctx,
        operation="COMPILE_SHOT",
        camera_object="MainCam",
        preset="STREET_HANDOFF",
        target_object="HeroSphere",
        emit_footsteps=True,
        spawn_gear_proxy=True,
        viewport_only_proxy=True,
    )
    assert len(res1["legs"]) == 5, f"Expected 5 handoff legs, got {res1['legs']}"
    assert cam.parent is not None and cc_spec.CINE_RIG_PROP in cam.parent
    assert abs(cam.data.sensor_width - 43.9) < 1e-3
    assert abs(cam.data.dof.aperture_ratio - 2.0) < 1e-3
    assert res1["footstep_markers_added"] >= 1
    assert any(m.name.startswith("Angelo_CamStep_") for m in scene.timeline_markers)
    proxy_obj = bpy.data.objects.get(res1["proxy"]["proxy_object"])
    assert proxy_obj is not None and proxy_obj.hide_render is True

    insp = _call(ctx, operation="INSPECT", camera_object="MainCam")
    assert insp["has_cine_rig"] is True
    assert insp["lens_kit_meta"]["lens_kit"] == "ANAMORPHIC_2X"
    report["tests"].append({"name": "street_handoff_preset", "passed": True, "legs": len(res1["legs"]), "footsteps": res1["footstep_count"]})

    # --- Test 2: Live TRAIL tracking + dynamic focus pull + overshooting whip + CINE_ZOOM ---
    write_fcurve_samples(hero, "location", 0, [(1, 0.0), (48, 0.0), (96, 6.0)], interpolation="LINEAR")
    write_fcurve_samples(hero, "location", 1, [(1, 0.0), (48, 6.0), (96, 6.0)], interpolation="LINEAR")
    prop = _make_box(scene, "PullProp", (4.0, 2.0, 1.2), (0.5, 0.5, 0.5))
    cam_t = _make_camera(scene, "TrailCam", (0.0, -5.0, 1.6))
    res2 = _call(
        ctx,
        operation="COMPILE_SHOT",
        camera_object="TrailCam",
        support="STABILIZER",
        follow_mode="TRAIL",
        target_object="HeroSphere",
        follow_offset=[0.0, -4.5, 1.4],
        frame_start=1,
        frame_end=96,
        lens_kit="CINE_ZOOM",
        focal_mm=30.0,
        zooms=[{"at_s": 1.0, "duration_s": 2.0, "focal_mm": 120.0}],
        pulls=[{"at_s": 1.2, "duration_s": 1.0, "target_object": "PullProp"}],
        whips=[{"at_s": 2.2, "duration_s": 0.35, "look_at": [4.0, 2.0, 1.2], "kind": "WHIP", "overshoot_deg": 1.0, "settle_s": 0.5}],
    )
    assert res2["lens_animated"] is True
    assert res2["focus_animated"] is True
    scene.frame_set(1)
    f_start_mm = float(cam_t.data.lens)
    p_start = cam_t.matrix_world.translation.copy()
    scene.frame_set(49)
    f_mid_mm = float(cam_t.data.lens)
    scene.frame_set(96)
    f_end_mm = float(cam_t.data.lens)
    p_end = cam_t.matrix_world.translation.copy()
    assert abs(f_start_mm - 30.0) < 0.5
    assert abs(f_mid_mm - 60.0) < 2.5, f"Log zoom midpoint expected ~60 mm (sqrt(30*120)), got {f_mid_mm}"
    assert abs(f_end_mm - 120.0) < 0.8
    assert (p_end - p_start).length > 4.0
    report["tests"].append({"name": "trail_whip_zoom_pull", "passed": True, "mid_focal_mm": round(f_mid_mm, 2)})

    # --- Test 3: Real Blender BVHTree wall collision + framing/CoC + verified bisection AUTO_FIX ---
    wall = _make_box(scene, "BlockerWall", (0.0, -5.0, 1.6), (6.0, 0.2, 4.0))
    cam_rush = _make_camera(scene, "DollyCam", (0.0, -10.0, 1.6))
    _call(
        ctx,
        operation="COMPILE_SHOT",
        camera_object="DollyCam",
        support="DOLLY",
        frame_start=1,
        marks=[
            {"t": 0.0, "position": [0.0, -10.0, 1.6], "look_at": [0.0, 0.0, 1.6], "focus_m": 1.0},
            {"t": 0.75, "position": [0.0, -1.0, 1.6], "look_at": [0.0, 0.0, 1.6], "focus_m": 1.0},
        ],
        check_collisions=True,
    )
    offscreen = _make_box(scene, "OffscreenCube", (40.0, 0.0, 1.6), (0.5, 0.5, 0.5))
    aud_bad = _call(
        ctx,
        operation="AUDIT_CAMERA",
        camera_object="DollyCam",
        support="DOLLY",
        keep_objects=["HeroSphere", "OffscreenCube"],
        fstop=1.4,
        check_collisions=True,
        check_framing=True,
    )
    f_codes = {f["code"] for f in aud_bad["faults"]}
    l_codes = {lk["code"] for lk in aud_bad["looks"]}
    assert "set.touch" in f_codes, f"Expected BVH set.touch fault, got {f_codes}"
    assert any(f.get("hit_object") == "BlockerWall" for f in aud_bad["faults"] if f["code"] == "set.touch")
    assert "travel.speed" in f_codes
    assert "frame.leaves" in l_codes
    assert "frame.soft" in l_codes

    # Move wall out of the way and verify AUTO_FIX clears kinematic faults cleanly!
    wall.location = (0.0, 50.0, 1.6)
    bpy.context.view_layer.update()
    fix_out = _call(ctx, operation="AUTO_FIX", camera_object="DollyCam", support="DOLLY", check_collisions=True, max_fix_rounds=8)
    assert fix_out["fixed"] is True
    assert fix_out["verified"] is True
    assert fix_out["after_faults"] == 0
    assert fix_out["scale_applied"] > 1.8
    report["tests"].append({"name": "bvh_collision_and_autofix", "passed": True, "scale": fix_out["scale_applied"], "trials": fix_out["trials"]})

    # --- Test 4: APPLY_LENS_KIT + Camera Look focus breathing driver ---
    cam_prime = _make_camera(scene, "PrimeCam", (0.0, -4.0, 1.6))
    lens_out = _call(
        ctx,
        operation="APPLY_LENS_KIT",
        camera_object="PrimeCam",
        lens_kit="VINTAGE_FF",
        focal_mm=34.0,
        fstop=1.0,
        snap_focal=True,
        apply_camera_look=True,
        enable_breathing=True,
    )
    assert abs(lens_out["focal_mm"] - 35.0) < 1e-3
    assert abs(lens_out["t_stop"] - 1.3) < 1e-3
    assert cam_prime.data.dof.aperture_blades == 15
    assert lens_out["camera_look_applied"] is True
    assert lens_out["breathing_applied"] is True
    report["tests"].append({"name": "lens_kit_camera_look_breathing", "passed": True})

    # --- Test 5: AUDIT_STORYBOARD bridge across two bound shots ---
    # SH010 covers frames 1..48 (clean DollyCam); SH020 covers frames 49..72 (TeleportCam jumps 25 m in 1 frame at f59!)
    cam_bad_sb = _make_camera(scene, "TeleportCam", (0.0, -3.0, 1.6))
    write_fcurve_samples(cam_bad_sb, "location", 0, [(49, 0.0), (58, 0.0), (59, 25.0), (72, 25.0)], interpolation="LINEAR")
    sb_ops.apply_storyboard_previs_ops(ctx, {"kind": "storyboard_previs_ops", "target": None, "parameters": {"operation": "SHOT", "shot_action": "ADD", "shot_id": "SH010", "title": "Clean Dolly", "duration_frames": 48, "camera_name": "DollyCam"}})
    sb_ops.apply_storyboard_previs_ops(ctx, {"kind": "storyboard_previs_ops", "target": None, "parameters": {"operation": "SHOT", "shot_action": "ADD", "shot_id": "SH020", "title": "Teleport Cut", "duration_frames": 24, "camera_name": "TeleportCam"}})
    sb_aud = _call(ctx, operation="AUDIT_STORYBOARD", check_collisions=False, check_continuity=True, subject_object="HeroSphere")
    assert sb_aud["audited_shots"] == 2
    assert sb_aud["passed"] is False
    assert "continuity" in sb_aud and sb_aud["continuity"]["cut_count"] == 1
    by_id = {s["shot_id"]: s for s in sb_aud["shots"]}
    assert by_id["SH010"]["passed"] is True
    assert by_id["SH020"]["passed"] is False
    report["tests"].append({"name": "storyboard_batch_audit", "passed": True, "total_faults": sb_aud["total_faults"]})

    # --- Test 5b: Shot-size framing (CLOSE_UP) + TRINITY rig proxy ---
    cam_tr = _make_camera(scene, "TrinityCam", (0.0, -6.0, 1.6))
    tr_out = _call(
        ctx,
        operation="COMPILE_SHOT",
        camera_object="TrinityCam",
        support="TRINITY",
        target_object="HeroSphere",
        framing="CLOSE_UP",
        lens_kit="CLASSIC_S35",
        focal_mm=50.0,
        duration_s=2.0,
        spawn_gear_proxy=True,
    )
    assert tr_out["support"] == "TRINITY" and tr_out["proxy"] is not None
    report["tests"].append({"name": "trinity_and_closeup_framing", "passed": True})

    # --- Test 6: BAKE_SHOT exact pose preservation & lossless REMOVE_SHOT restore ---
    scene.frame_set(20)
    pre_bake_loc = cam_t.matrix_world.translation.copy()
    bake_out = _call(ctx, operation="BAKE_SHOT", camera_object="TrailCam", frame_start=1, frame_end=96)
    assert bake_out["baked"] is True and bake_out["rig_detached"] is True
    assert cam_t.parent is None
    scene.frame_set(20)
    post_bake_loc = cam_t.matrix_world.translation.copy()
    assert (post_bake_loc - pre_bake_loc).length < 1e-3, f"Bake drift: {(post_bake_loc - pre_bake_loc).length}"

    # Lossless REMOVE_SHOT on MainCam restores exact original location (0, -8, 1.8), removes proxy & markers
    rem_out = _call(ctx, operation="REMOVE_SHOT", camera_object="MainCam")
    assert rem_out["removed"] is True and rem_out["restored_original_state"] is True
    assert cam.parent is None
    assert (cam.location - Vector((0.0, -8.0, 1.8))).length < 1e-4
    assert not any(m.name.startswith("Angelo_CamStep_") for m in scene.timeline_markers)
    assert bpy.data.objects.get(res1["proxy"]["proxy_object"]) is None
    report["tests"].append({"name": "bake_and_lossless_remove", "passed": True})

    # --- Test 7: P0-03 Empty-scene dry_run=True creates 0 cameras & missing explicit camera returns NOT_FOUND ---
    scene.camera = None
    cam_cnt_before = len([o for o in bpy.data.objects if o.type == "CAMERA"])
    dry_empty = _call(ctx, operation="COMPILE_SHOT", support="SHOULDER", duration_s=2.0, dry_run=True)
    assert dry_empty["dry_run"] is True
    assert scene.camera is None
    assert len([o for o in bpy.data.objects if o.type == "CAMERA"]) == cam_cnt_before
    missing_rec = cc_ops.apply_cine_camera_ops(ctx, {
        "kind": "cine_camera_ops",
        "target": None,
        "parameters": {"operation": "COMPILE_SHOT", "camera_object": "NoSuchCamera999"},
    })
    assert missing_rec.get("ok") is False and missing_rec.get("code") == "NOT_FOUND"
    report["tests"].append({"name": "empty_dry_run_and_missing_camera", "passed": True})

    # --- Test 8: P0-04 Lossless optical Action/F-Curve restore across APPLY_LENS_KIT + COMPILE_SHOT + REMOVE_SHOT ---
    cam_opt = _make_camera(scene, "LosslessCam", (1.0, -5.0, 1.7))
    cam_opt.data.lens = 24.0
    write_fcurve_samples(cam_opt.data, "lens", 0, [(1, 24.0), (24, 85.0)], interpolation="LINEAR", action_name="OrigOpticsAct")
    assert cam_opt.data.animation_data and cam_opt.data.animation_data.action.name == "OrigOpticsAct"
    _call(ctx, operation="APPLY_LENS_KIT", camera_object="LosslessCam", lens_kit="CLASSIC_S35", focal_mm=50.0)
    _call(ctx, operation="COMPILE_SHOT", camera_object="LosslessCam", support="DOLLY", duration_s=2.0, lens_kit="ANAMORPHIC_2X", focal_mm=40.0)
    _call(ctx, operation="REMOVE_SHOT", camera_object="LosslessCam")
    assert cam_opt.data.animation_data is not None and cam_opt.data.animation_data.action is not None
    assert cam_opt.data.animation_data.action.name == "OrigOpticsAct"
    scene.frame_set(1)
    assert abs(float(cam_opt.data.lens) - 24.0) < 1e-2, f"Expected restored lens 24 mm at f1, got {cam_opt.data.lens}"
    scene.frame_set(24)
    assert abs(float(cam_opt.data.lens) - 85.0) < 1e-2, f"Expected restored lens 85 mm at f24, got {cam_opt.data.lens}"
    report["tests"].append({"name": "lossless_optical_action_restore", "passed": True})

    # --- Test 9: P0-05 Parented BAKE_SHOT preserves external parent AND exact world pose ---
    mount = bpy.data.objects.new("ParentMount", None)
    mount.location = (5.0, 0.0, 0.5)
    scene.collection.objects.link(mount)
    cam_par = _make_camera(scene, "MountedCam", (0.0, -3.0, 1.2))
    cam_par.parent = mount
    bpy.context.view_layer.update()
    scene.frame_set(10)
    pre_par_world = cam_par.matrix_world.translation.copy()
    bake_par = _call(ctx, operation="BAKE_SHOT", camera_object="MountedCam", frame_start=1, frame_end=24)
    assert bake_par["preserved_external_parent"] == "ParentMount"
    assert cam_par.parent == mount
    scene.frame_set(10)
    bpy.context.view_layer.update()
    post_par_world = cam_par.matrix_world.translation.copy()
    assert (post_par_world - pre_par_world).length < 1e-3, f"Parented bake drift: {pre_par_world} -> {post_par_world}"
    report["tests"].append({"name": "parented_bake_shot_world_pose", "passed": True})

    # --- Test 10: P0-06 Marker namespace coexistence + P1-10 FOLLOW AUTO_FIX metadata persistence ---
    char_mk = scene.timeline_markers.new("Angelo_CharStep_RunnerRig_001", frame=12)
    cam_f = _make_camera(scene, "FollowFixCam", (0.0, -5.0, 1.6))
    _call(
        ctx,
        operation="COMPILE_SHOT",
        camera_object="FollowFixCam",
        support="SHOULDER",
        follow_mode="FOLLOW",
        target_object="HeroSphere",
        follow_offset=[0.0, -4.0, 1.4],
        frame_start=1,
        frame_end=48,
        emit_footsteps=True,
    )
    _call(ctx, operation="AUTO_FIX", camera_object="FollowFixCam", check_collisions=False, max_fix_rounds=4)
    insp_f = _call(ctx, operation="INSPECT", camera_object="FollowFixCam")
    assert insp_f["shot_spec"]["follow_mode"] == "FOLLOW"
    assert insp_f["shot_spec"]["target_object"] == "HeroSphere"
    _call(ctx, operation="REMOVE_SHOT", camera_object="FollowFixCam")
    assert any(m.name == char_mk.name for m in scene.timeline_markers), "Character footstep marker was deleted by camera REMOVE_SHOT!"
    assert not any(m.name.startswith("Angelo_CamStep_") for m in scene.timeline_markers)
    report["tests"].append({"name": "marker_coexistence_and_follow_autofix", "passed": True})

    report["success"] = True
    out_path = OUT / "cine-camera.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("CINE_CAMERA_E2E_OK")


if __name__ == "__main__":
    try:
        run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
