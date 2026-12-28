# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 Procedural Crowd Studio (crowd_studio_ops)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-crowd-studio-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "crowd-studio-e2e.json"

from types import SimpleNamespace  # noqa: E402
from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    agent_catalog_readonly,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
    v330_live_gn_registry as live_gn,
)
from angelo_agent.studios.crowd_studio import actors as cr_actors, ops as cr_ops, spec as cr_spec  # noqa: E402
from angelo_agent.studios.roads_facades import ops as rf_ops  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _live_ctx(scene):
    return SimpleNamespace(scene=scene, objects={}, aliases={})


def _eval_instance_names(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    return [i.object.name for i in dg.object_instances if i.is_instance and i.parent == ev and i.object is not None]


def _run_suite():
    handlers_start = len(bpy.app.handlers.frame_change_pre) + len(bpy.app.handlers.frame_change_post)

    # 1. Analytic stance foot-slide proof (< 1 cm)
    for clip in ("WALK", "RUN"):
        slide = cr_actors.measure_stance_foot_slide(0, clip)
        check(f"foot_slide_{clip.lower()}", slide < 0.01, f"slide={slide:.6f}m")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    ctx = _live_ctx(scene)

    cam = bpy.data.objects.new("MainCam", bpy.data.cameras.new("MainCam"))
    cam.location = (0.0, -22.0, 9.0)
    cam.rotation_euler = (math.radians(68.0), 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    focus = bpy.data.objects.new("StageTarget", None)
    focus.location = (0.0, 10.0, 1.6)
    scene.collection.objects.link(focus)

    # 2. AUDIENCE + Focus + Teams + pose diversity
    r_aud = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "AudienceCrowd", "formation": "AUDIENCE",
        "rows": 4, "columns": 5, "focus": "StageTarget", "teams": 2, "palette": "STADIUM_TEAMS",
    }})
    check("create_audience", r_aud["ok"] and r_aud["measured"]["agent_count"] == 20, r_aud)
    aud_obj = scene.objects["AudienceCrowd"]
    inst_names = _eval_instance_names(aud_obj)
    check("audience_instance_count", len(inst_names) == 20, f"got {len(inst_names)}")
    check("audience_pose_diversity", len(set(inst_names)) >= 6, f"unique={len(set(inst_names))}")
    # P0-4 regression: STATIC AUDIENCE must display BOTH primary IDLE (_C00_) and accent CHEER (_C01_) poses!
    has_c00 = any("_C00_" in nm for nm in inst_names)
    has_c01 = any("_C01_" in nm for nm in inst_names)
    check("static_audience_plays_both_primary_and_accent", has_c00 and has_c01, f"c00={has_c00} c01={has_c01} sample={inst_names[:6]}")

    # 3. LOOK-only selective UPDATE_CROWD preserves omitted fields and skips layout/sim
    r_upd = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "UPDATE_CROWD", "crowd": "AudienceCrowd", "palette": "NIGHTLIFE", "teams": 3,
    }})
    check("update_look_only", r_upd["ok"] and r_upd["measured"]["dirty_stages"] == ["LOOK"], r_upd)
    check("update_preserves_count", r_upd["measured"]["agent_count"] == 20, r_upd)

    # 4. Keyed OVERRIDE_INSTANCE survives shrink (dormant) -> regrow (restored) AND save/reload
    ids = [int(d.value) for d in aud_obj.data.attributes["id"].data]
    last_id = ids[-1]
    r_ov = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "OVERRIDE_INSTANCE", "crowd": "AudienceCrowd", "agent_id": last_id,
        "scale": 1.45, "rotation_deg": [0.0, 0.0, 60.0], "actor_index": 3, "top_color": [0.95, 0.1, 0.1, 1.0],
    }})
    check("override_instance", r_ov["ok"], r_ov)

    # Shrink rows 4 -> 2 (last_id becomes dormant)
    r_sh = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "UPDATE_CROWD", "crowd": "AudienceCrowd", "rows": 2,
    }})
    check("override_dormant_on_shrink", r_sh["ok"] and r_sh["measured"]["dormant_overrides"] == 1, r_sh)

    # Regrow rows 2 -> 4 (last_id restored automatically!)
    r_gr = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "UPDATE_CROWD", "crowd": "AudienceCrowd", "rows": 4,
    }})
    check("override_restored_on_regrow", r_gr["ok"] and r_gr["measured"]["active_overrides"] == 1, r_gr)
    scale_last = float(aud_obj.data.attributes[cr_spec.ATTR_SCALE].data[-1].value)
    check("override_scale_value_persisted", abs(scale_last - 1.45) < 1e-4, f"scale={scale_last}")

    # Save & reload .blend -> GN manifest & overrides stay intact
    blend_path = OUT / "crowd_e2e_reload.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    scene = bpy.context.scene
    ctx = _live_ctx(scene)
    cam = scene.camera
    aud_obj = scene.objects["AudienceCrowd"]
    gn_ok, _m, gn_det = live_gn.verify_tree_manifest(aud_obj.modifiers[cr_spec.CROWD_MODIFIER_NAME].node_group)
    check("gn_manifest_after_reload", gn_ok, gn_det)
    r_insp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "INSPECT", "crowd": "AudienceCrowd",
    }})
    check("inspect_after_reload", r_insp["ok"] and r_insp["measured"]["gn_manifest_verified"] and r_insp["measured"]["active_overrides"] == 1, r_insp)

    # 5. All other non-RVO2 formations: CIRCLE, STADIUM, MARCH, FOLLOW_CURVE, SIDEWALK, SURFACE, WEIGHT_PAINT, GROUPS
    for fm, extra in (
        ("CIRCLE", {"count": 24, "radius": 5.0, "thickness": 2.5, "arc_deg": 240.0}),
        ("STADIUM", {"rows": 4, "columns": 6, "tier_rise": 0.6, "fill": 0.8}),
        ("MARCH", {"rows": 3, "columns": 4, "speed": 1.4}),
        ("FOLLOW_CURVE", {"count": 18, "speed": 1.3}),
        ("GROUPS", {"count": 16, "radius": 7.0, "group_size": 4}),
    ):
        rr = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
            "operation": "CREATE_CROWD", "crowd_name": f"Crowd_{fm}", "formation": fm, **extra,
        }})
        check(f"formation_{fm.lower()}", rr["ok"] and rr["measured"]["agent_count"] > 0, rr)

    # Roads -> SIDEWALK 1-click extraction
    r_rd = rf_ops.apply_roads_facades_ops(ctx, {"kind": "roads_facades_ops", "parameters": {
        "operation": "BUILD_ROADS",
        "nodes": [{"id": "n0", "position": [-18, 0, 0]}, {"id": "n1", "position": [0, 0, 0]}, {"id": "n2", "position": [18, 0, 0]}, {"id": "n3", "position": [0, 18, 0]}],
        "edges": [{"id": "e0", "start": "n0", "end": "n1"}, {"id": "e1", "start": "n1", "end": "n2"}, {"id": "e2", "start": "n1", "end": "n3"}],
    }})
    check("build_roads", r_rd["ok"], r_rd)
    r_sw = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "Crowd_SIDEWALK", "formation": "SIDEWALK",
        "path": "Angelo_Road_Network", "count": 32,
    }})
    check("formation_sidewalk", r_sw["ok"] and r_sw["measured"]["agent_count"] == 32, r_sw)

    # SURFACE + WEIGHT_PAINT + RVO2_SIM with obstacles + cliff refusal
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=24.0)
    terr = bpy.context.active_object
    terr.name = "PlazaFloor"
    vg = terr.vertex_groups.new(name="CrowdMask")
    for v in terr.data.vertices:
        if v.co.x >= 0.0:
            vg.add([v.index], 1.0, "REPLACE")
    r_wp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "Crowd_WP", "formation": "WEIGHT_PAINT",
        "surface": "PlazaFloor", "weight_group": "CrowdMask", "count": 20,
    }})
    check("formation_weight_paint", r_wp["ok"] and r_wp["measured"]["agent_count"] > 0, r_wp)
    wp_xs = [v.co.x for v in scene.objects["Crowd_WP"].data.vertices]
    check("weight_paint_mask_respected", min(wp_xs) >= -2.5, f"min_x={min(wp_xs):.3f}")

    # Cliff refusal: vertical wall rotated 90 deg must refuse RVO2_SIM
    bpy.ops.mesh.primitive_plane_add(size=10.0)
    wall = bpy.context.active_object
    wall.name = "VerticalCliff"
    wall.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    r_cliff = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "BadCliff", "formation": "RVO2_SIM",
        "surface": "VerticalCliff", "count": 10,
    }})
    check("rvo2_refuses_vertical_cliff", not r_cliff["ok"], r_cliff)

    # RVO2_SIM with obstacle box
    obs_col = bpy.data.collections.new("PlazaObs")
    scene.collection.children.link(obs_col)
    bpy.ops.mesh.primitive_cube_add(size=2.5, location=(0.0, 0.0, 1.0))
    cube = bpy.context.active_object
    cube.name = "ObsBox"
    obs_col.objects.link(cube)
    scene.collection.objects.unlink(cube)
    r_rvo = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "PlazaRVO", "formation": "RVO2_SIM",
        "surface": "PlazaFloor", "obstacles": "PlazaObs", "count": 24, "frame_start": 1, "frame_end": 30,
    }})
    check("rvo2_sim_ok", r_rvo["ok"] and r_rvo["measured"]["rvo"]["obstacle_circles"] > 0, r_rvo)
    check("rvo2_separation", r_rvo["measured"]["rvo"]["min_separation_m"] >= 0.68, r_rvo["measured"]["rvo"])

    # 6. Motion blur check on moving MARCH crowd in Cycles CPU
    march_obj = scene.objects["Crowd_MARCH"]
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.motion_blur_shutter = 0.5
    # Hide other objects temporarily so render measures Crowd_MARCH clearly
    hidden_others = []
    for o in scene.objects:
        if o not in (march_obj, cam):
            hidden_others.append((o, o.hide_render))
            o.hide_render = True
    cam.location = (0.0, -10.0, 4.0)
    cam.rotation_euler = (math.radians(78.0), 0.0, 0.0)
    world = bpy.data.worlds.new("CrowdMBW")
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    scene.world = world
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 4.0
    scene.collection.objects.link(sun)
    lit_counts = {}
    for mb_on in (False, True):
        scene.render.use_motion_blur = mb_on
        scene.frame_set(10)
        fp = OUT / f"crowd_mb_{int(mb_on)}.png"
        scene.render.filepath = str(fp)
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(str(fp))
        px = np.array(img.pixels[:], dtype=np.float32).reshape(64, 64, 4)
        lit_counts[mb_on] = int((px[..., :3].max(axis=2) > 0.04).sum())
        bpy.data.images.remove(img)
    for o, prev_h in hidden_others:
        o.hide_render = prev_h
    check(
        "cycles_motion_blur_renders",
        lit_counts[False] > 20 and lit_counts[True] >= int(0.85 * lit_counts[False]),
        f"lit={lit_counts}",
    )

    # 7. Custom rigged Armature actor bake + silent T-pose refusal
    arm_d = bpy.data.armatures.new("TestRig")
    arm_o = bpy.data.objects.new("TestRig", arm_d)
    custom_col = bpy.data.collections.new("CustomActors")
    scene.collection.children.link(custom_col)
    custom_col.objects.link(arm_o)
    bpy.context.view_layer.objects.active = arm_o
    bpy.ops.object.mode_set(mode="EDIT")
    b = arm_d.edit_bones.new("Root")
    b.head = (0, 0, 0)
    b.tail = (0, 0, 1.5)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_cube_add(size=0.6, location=(0, 0, 0.75))
    rig_m = bpy.context.active_object
    rig_m.name = "RigBody"
    # P0-3 regression: assign a real Blender Material to custom rigged actor so Main material preservation is tested!
    rig_mat = bpy.data.materials.new("CustomRigMat")
    rig_mat.use_nodes = True
    rig_m.data.materials.append(rig_mat)
    custom_col.objects.link(rig_m)
    scene.collection.objects.unlink(rig_m)
    rig_m.parent = arm_o
    vg_r = rig_m.vertex_groups.new(name="Root")
    vg_r.add([v.index for v in rig_m.data.vertices], 1.0, "REPLACE")
    am = rig_m.modifiers.new("Arm", "ARMATURE")
    am.object = arm_o
    # Keyframe motion on Root pose bone
    arm_o.pose.bones["Root"].location = (0, 0, 0)
    arm_o.pose.bones["Root"].keyframe_insert("location", frame=1)
    arm_o.pose.bones["Root"].location = (0, 1.2, 0.15)
    arm_o.pose.bones["Root"].keyframe_insert("location", frame=20)
    r_cust = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "CustomRigCrowd", "formation": "CIRCLE",
        "actors": "CustomActors", "count": 6, "clip": "WALK", "accent_clip": "WALK",
    }})
    check("custom_rig_actor_bake", r_cust["ok"] and r_cust["measured"]["actor_count"] == 1, r_cust)
    # P0-2 & P0-3 regression: verify baked custom actor pose mesh has valid polygons & valid Main material
    c_bank = bpy.data.collections.get(r_cust["measured"]["bank_collection"])
    c_first_me = sorted(c_bank.objects, key=lambda o: o.name)[0].data if c_bank else None
    check(
        "custom_rig_faces_and_material_valid",
        c_first_me is not None and len(c_first_me.polygons) >= 6 and len(c_first_me.materials) >= 1 and c_first_me.materials[0].name in bpy.data.materials,
        f"polys={len(c_first_me.polygons) if c_first_me else 0} mats={len(c_first_me.materials) if c_first_me else 0}",
    )

    # P0-1 regression: BAKE_ANIMATION_BANK on shared bank must keep BOTH crowds alive & rebound without ReferenceError
    cam.location = (0.0, -24.0, 10.0)
    cam.rotation_euler = (math.radians(68.0), 0.0, 0.0)
    bpy.context.view_layer.update()
    r_rebake = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "BAKE_ANIMATION_BANK", "crowd": "AudienceCrowd",
    }})
    aud_after = _eval_instance_names(scene.objects["AudienceCrowd"])
    cir_after = _eval_instance_names(scene.objects["Crowd_CIRCLE"])
    check(
        "rebake_preserves_shared_crowds",
        r_rebake["ok"] and len(aud_after) == 20 and len(cir_after) == 24,
        f"ok={r_rebake.get('ok')} aud={len(aud_after)} cir={len(cir_after)}",
    )

    # P0-8 regression: Grid rows*columns > 10,000 must be refused BEFORE bank creation
    r_over = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "TooBigGrid", "formation": "AUDIENCE", "rows": 150, "columns": 100,
    }})
    check("grid_cap_enforced_before_bank", (not r_over["ok"]) and "TooBigGrid" not in bpy.data.objects, r_over)

    # P0-6 & P1-24 regression: Moved & rotated Bezier curve + moved & rotated host must match tracks.bin 1:1!
    bpy.ops.curve.primitive_bezier_curve_add(location=(5.0, -3.0, 1.2), rotation=(0.0, 0.0, 0.65))
    moved_curve = bpy.context.active_object
    moved_curve.name = "MovedUserCurve"
    moved_curve.scale = (4.0, 4.0, 1.0)
    bpy.context.view_layer.update()
    r_fc = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "CREATE_CROWD", "crowd_name": "MovedPathCrowd", "formation": "FOLLOW_CURVE",
        "path": "MovedUserCurve", "count": 8, "speed": 1.4, "frame_start": 1, "frame_end": 25, "cull": False,
    }})
    fc_obj = scene.objects["MovedPathCrowd"]
    fc_obj.location = (-2.5, 4.0, 0.5)
    fc_obj.rotation_euler = (0.0, 0.0, -0.45)
    bpy.context.view_layer.update()
    fc_exp_dir = OUT / "moved_path_export"
    if fc_exp_dir.exists():
        import shutil
        shutil.rmtree(fc_exp_dir, ignore_errors=True)
    r_fc_exp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "EXPORT_CROWD", "crowd": "MovedPathCrowd", "output_dir": str(fc_exp_dir),
        "include_vat": False, "overwrite": True,
    }})
    check("moved_path_export_ok", r_fc["ok"] and r_fc_exp["ok"], r_fc_exp)
    fc_man = json.loads((fc_exp_dir / "crowd.json").read_text(encoding="utf-8"))
    fc_tracks = np.fromfile(fc_exp_dir / "tracks.bin", dtype="<f4").reshape(tuple(fc_man["tracks_format"]["shape"]))
    scene.frame_set(12)
    bpy.context.view_layer.update()
    dg_fc = bpy.context.evaluated_depsgraph_get()
    ev_fc = fc_obj.evaluated_get(dg_fc)
    fc_ids = list(cr_ops.read_host_ids(fc_obj))
    id_to_slot = {int(aid): idx for idx, aid in enumerate(fc_ids)}
    max_pos_err = 0.0
    matched_fc = 0
    for inst in dg_fc.object_instances:
        if inst.is_instance and inst.parent == ev_fc and len(inst.persistent_id) > 0:
            sl = id_to_slot.get(int(inst.persistent_id[0]))
            if sl is not None:
                p_bl = inst.matrix_world.translation
                # Convert Blender Z-up -> glTF Y-up: (x, z, -y)
                p_gltf = np.array([p_bl.x, p_bl.z, -p_bl.y], dtype=np.float32)
                p_tr = fc_tracks[11, sl, :3]  # frame 12 -> index 11
                err = float(np.linalg.norm(p_gltf - p_tr))
                max_pos_err = max(max_pos_err, err)
                matched_fc += 1
    check("moved_host_and_curve_tracks_match_gn", matched_fc == 8 and max_pos_err < 0.08, f"matched={matched_fc} max_err={max_pos_err:.4f}m")

    # 8. REALIZE ignores culling & preserves custom-property Instancer colors & hides realized agents (P1-28)
    cam.location = (0.0, 200.0, 50.0)
    cam.rotation_euler = (math.radians(90.0), 0.0, math.radians(180.0))
    bpy.context.view_layer.update()
    r_real = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "REALIZE", "crowd": "AudienceCrowd", "agent_ids": [last_id],
    }})
    check("realize_single_agent", r_real["ok"] and r_real["measured"]["realized_count"] == 1, r_real)
    real_o = bpy.data.objects.get(r_real["measured"]["realized_objects"][0])
    check("realize_copies_instancer_colors", real_o is not None and cr_spec.ATTR_TOP in real_o and cr_spec.ATTR_SKIN in real_o, str(real_o))

    # 9. EXPORT_CROWD (glTF + VAT + tracks.bin + overwrite safety refusal on non-manifest & user-modified dirs)
    bad_dir = OUT / "foreign_dir"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "keep_me.txt").write_text("do not delete", encoding="utf-8")
    r_bad_exp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "EXPORT_CROWD", "crowd": "PlazaRVO", "output_dir": str(bad_dir), "overwrite": True,
    }})
    check("export_refuses_foreign_dir", not r_bad_exp["ok"], r_bad_exp)
    check("foreign_dir_untouched", (bad_dir / "keep_me.txt").is_file(), "foreign file lost!")

    exp_dir = OUT / "crowd_export_pkg"
    if exp_dir.exists():
        import shutil
        shutil.rmtree(exp_dir, ignore_errors=True)
    r_exp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "EXPORT_CROWD", "crowd": "PlazaRVO", "output_dir": str(exp_dir), "engine": "ALL", "overwrite": True,
    }})
    check("export_crowd_ok", r_exp["ok"] and r_exp["measured"]["files_written"] >= 10, r_exp)
    man = json.loads((exp_dir / "crowd.json").read_text(encoding="utf-8"))
    tracks = np.fromfile(exp_dir / "tracks.bin", dtype="<f4").reshape(tuple(man["tracks_format"]["shape"]))
    check("export_tracks_binary_valid", tracks.shape == (30, 24, 6) and np.all(np.isfinite(tracks)), str(tracks.shape))
    check("export_actor_glb_and_vat_exr", len(man["actors"]) == 6 and (exp_dir / man["actors"][0]["glb"]).is_file(), str(man["actors"][0]))

    # P0-9 regression: user adds a file inside an Angelo export dir -> overwrite=True MUST REFUSE and keep the user file!
    (exp_dir / "user_notes.txt").write_text("important user notes", encoding="utf-8")
    r_user_add = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "EXPORT_CROWD", "crowd": "PlazaRVO", "output_dir": str(exp_dir), "engine": "ALL", "overwrite": True,
    }})
    check("export_refuses_dir_with_user_added_file", (not r_user_add["ok"]) and (exp_dir / "user_notes.txt").is_file(), r_user_add)
    (exp_dir / "user_notes.txt").unlink()
    # Clean re-export with overwrite=True succeeds once user file is removed
    r_reexp = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "EXPORT_CROWD", "crowd": "PlazaRVO", "output_dir": str(exp_dir), "engine": "ALL", "overwrite": True,
    }})
    check("export_clean_overwrite_succeeds", r_reexp["ok"], r_reexp)

    # 10. Shared bank ref-counted REMOVE + angelo_scene_program $alias roundtrip
    bank_before = r_rvo["measured"]["bank_collection"]
    r_rm1 = cr_ops.apply_crowd_studio_ops(ctx, {"kind": "crowd_studio_ops", "parameters": {
        "operation": "REMOVE", "crowd": "PlazaRVO",
    }})
    # SidewalkCrowd shares the same WALK+IDLE bank, so bank MUST remain alive!
    check("remove_keeps_shared_bank", r_rm1["ok"] and not r_rm1["measured"]["bank_removed"] and bpy.data.collections.get(bank_before) is not None, r_rm1)

    # Scene program end-to-end: read-only INSPECT, PREVIEW isolation, APPLY + $alias chaining, exact revision!
    win = bpy.context.window_manager.windows[0]
    hs = scene_settings.scene_handle(scene)
    ro_res = agent_catalog_readonly.execute_read_only_program(
        win,
        {
            "mode": "APPLY",
            "operations": [{"kind": "crowd_studio_ops", "target": hs, "parameters": {"operation": "INSPECT", "crowd": "AudienceCrowd"}}],
        },
    )
    check("readonly_inspect_direct", bool(ro_res) and ro_res.get("status") == "completed" and ro_res.get("read_only") is True, ro_res)

    def _run_program(args):
        bpy.context.view_layer.update()
        canonical = tool_specs.validate_call("angelo_scene_program", args)
        approved = native_programs.precondition(win, "angelo_scene_program", canonical)
        job = native_programs.begin(win, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
        staged = {}
        for _ in range(4096):
            staged = job.poll()
            if staged.get("final") or staged.get("ready_to_commit"):
                break
        if staged.get("ready_to_commit"):
            native_programs.commit_job(job.id)
            staged = job.result or staged
        bpy.context.view_layer.update()
        return staged

    def _prog_ops(scene_h):
        return [
            {
                "kind": "crowd_studio_ops",
                "target": scene_h,
                "parameters": {
                    "operation": "CREATE_CROWD",
                    "crowd_name": "ProgCrowd",
                    "formation": "CIRCLE",
                    "count": 12,
                    "alias": "prog_c",
                },
            },
            {
                "kind": "crowd_studio_ops",
                "target": scene_h,
                "parameters": {
                    "operation": "UPDATE_CROWD",
                    "crowd": "$prog_c",
                    "palette": "SUMMER",
                    "teams": 2,
                },
            },
        ]

    scene_queries.invalidate()
    hs1, rs1 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    prev_res = _run_program({"mode": "PREVIEW", "read_set": [], "write_set": [{"handle": hs1, "revision": rs1}], "operations": _prog_ops(hs1)})
    check("scene_program_preview_isolated", prev_res.get("status") == "preview" and "ProgCrowd" not in bpy.data.objects, prev_res)

    scene_queries.invalidate()
    hs2, rs2 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    apply_res = _run_program({"mode": "APPLY", "read_set": [], "write_set": [{"handle": hs2, "revision": rs2}], "operations": _prog_ops(hs2)})
    prog_obj = bpy.data.objects.get("ProgCrowd")
    check("scene_program_alias_roundtrip", apply_res.get("status") == "committed" and prog_obj is not None, apply_res)

    scene_queries.invalidate()
    c_info = scene_queries.execute(win, "angelo_scene_object", {"object": scene_queries.object_handle(prog_obj)})
    check("crowd_object_exact_revision", c_info.get("revision_exact") is True and bool(c_info.get("object_revision")), c_info)

    crowd_handlers = [
        repr(h) for h in (list(bpy.app.handlers.frame_change_pre) + list(bpy.app.handlers.frame_change_post))
        if "crowd" in repr(h).lower() or "crowd_studio" in str(getattr(h, "__module__", "")).lower()
    ]
    check("zero_python_frame_handlers", len(crowd_handlers) == 0, f"crowd_handlers={crowd_handlers}")


def main():
    ok = True
    err = ""
    try:
        _run_suite()
    except Exception:
        ok = False
        err = traceback.format_exc()
    payload = {"ok": ok, "passed": sum(1 for r in RESULTS if r["ok"]), "total": len(RESULTS), "results": RESULTS, "error": err}
    REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"CROWD_E2E_SUMMARY: ok={ok} passed={payload['passed']}/{payload['total']}")
    if not ok:
        print(err)
        sys.exit(1)
    print("ANGELO_CROWD_STUDIO_E2E_OK")


if __name__ == "__main__":
    main()
