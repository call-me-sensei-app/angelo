# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 Translucent Anime ('Toumeikan'), Through-Bangs & Bone-Radial GN."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import traceback
import uuid

import addon_utils
import bmesh
import bpy
import numpy as np
from mathutils import Euler, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-toumeikan-anime-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "toumeikan-anime.json"

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v400_registry as v4r,
    agent_catalog_readonly,
    anime_bone_normals,
    anime_card_ops,
    anime_npr_shader_group,
    anime_ui,
    card_scene,
    engine_export_state,
    native_programs,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
    v330_live_gn_registry as live_gn,
)
from program_qa_helpers import commit_fixture_job  # noqa: E402
from angelo_agent.action_kernels import StagedActionContext, apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.studios.puppet_25d import card_bridge as p25_bridge  # noqa: E402
from angelo_agent.studios.puppet_25d.camera_flatten_math import CAMERA_FLATTEN_MOD_NAME  # noqa: E402
from angelo_agent.studios.puppet_25d.through_bangs_math import (  # noqa: E402
    THROUGH_BANGS_ALPHA_ATTR,
    THROUGH_BANGS_META_PROP,
    THROUGH_BANGS_MOD_NAME,
    THROUGH_BANGS_NG_NAME,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
bpy.ops.wm.read_factory_settings(use_empty=True)
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
if not hasattr(bpy.types, "ANGELO_OT_anime_face_normals"):
    anime_ui.register()
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _run_p25(params, target=None):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "puppet_25d_ops", "target": target, "parameters": params})


def _set_camera_orbit(cam, target_pos, dist, yaw_deg, pitch_deg=0.0, lens=50.0):
    cam.data.type = "PERSP"
    cam.data.lens = float(lens)
    yw, pt = math.radians(yaw_deg), math.radians(pitch_deg)
    offset = Vector((dist * math.sin(yw) * math.cos(pt), -dist * math.cos(yw) * math.cos(pt), dist * math.sin(pt)))
    cam.location = Vector(target_pos) + offset
    cam.rotation_euler = (Vector(target_pos) - cam.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def _eval_mesh_snapshot(obj):
    deps = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(deps)
    me = eo.to_mesh()
    n_v = len(me.vertices)
    n_p = len(me.polygons)
    co = np.empty(n_v * 3, dtype=np.float32)
    if n_v:
        me.vertices.foreach_get("co", co)
    co = co.reshape(n_v, 3)
    mw = obj.matrix_world
    co_w = np.array([tuple(mw @ Vector(v)) for v in co], dtype=np.float64) if n_v else np.zeros((0, 3))
    alpha = None
    if THROUGH_BANGS_ALPHA_ATTR in me.attributes and n_v:
        a = np.empty(n_v, dtype=np.float32)
        me.attributes[THROUGH_BANGS_ALPHA_ATTR].data.foreach_get("value", a)
        alpha = a.copy()
    smooth_n = None
    if anime_bone_normals.BONE_NORMALS_ATTR_NAME in me.attributes and len(me.loops):
        sn = np.empty(len(me.loops) * 3, dtype=np.float32)
        me.attributes[anime_bone_normals.BONE_NORMALS_ATTR_NAME].data.foreach_get("vector", sn)
        smooth_n = sn.reshape(len(me.loops), 3).copy()
    cn = np.empty(len(me.loops) * 3, dtype=np.float32)
    if len(me.loops):
        me.corner_normals.foreach_get("vector", cn)
    cn = cn.reshape(len(me.loops), 3).copy() if len(me.loops) else np.zeros((0, 3))
    eo.to_mesh_clear()
    return co_w, n_p, alpha, smooth_n, cn


def _build_rigged_anime_scene(scene):
    """Build a rigged anime character with Head Armature, Head mesh, Eye/Lash/Brow mesh, and Bangs covering the right eye."""
    # Armature with Spine + Head
    arm_data = bpy.data.armatures.new("ToumeikanArmData")
    arm = bpy.data.objects.new("ToumeikanArm", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        sp = arm_data.edit_bones.new("Spine")
        sp.head = (0.0, 0.0, 0.0)
        sp.tail = (0.0, 0.0, 1.42)
        hd = arm_data.edit_bones.new("Head")
        hd.head = (0.0, 0.0, 1.42)
        hd.tail = (0.0, 0.0, 1.72)
        hd.parent = sp
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    # Head mesh (sphere centered at (0, 0, 1.56), radius 0.105)
    head_mesh = bpy.data.meshes.new("HeroHeadMesh")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=0.105)
    for v in bm.verts:
        v.co.z += 1.56
    bm.to_mesh(head_mesh)
    bm.free()
    head_mesh.shade_smooth()
    head_obj = bpy.data.objects.new("HeroHead", head_mesh)
    scene.collection.objects.link(head_obj)
    vg_h = head_obj.vertex_groups.new(name="Head")
    vg_h.add(list(range(len(head_mesh.vertices))), 1.0, "REPLACE")
    head_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Eye + Lashes + Eyebrows mesh on front of face (y = -0.108), two sides: X < 0 (right eye, covered by bangs) & X > 0 (left eye, clear)
    eye_mesh = bpy.data.meshes.new("HeroEyesMesh")
    bm = bmesh.new()
    verts_r = []
    verts_l = []
    # Right lash+brow quad strip at x in [-0.055, -0.015], y = -0.108, z in [1.565, 1.605]
    for x0, x1, z0, z1, bucket in (
        (-0.055, -0.015, 1.570, 1.582, verts_r),  # Right lash
        (-0.055, -0.015, 1.592, 1.602, verts_r),  # Right brow
        (0.015, 0.055, 1.570, 1.582, verts_l),    # Left lash
        (0.015, 0.055, 1.592, 1.602, verts_l),    # Left brow
    ):
        v0 = bm.verts.new((x0, -0.108, z0))
        v1 = bm.verts.new((x1, -0.108, z0))
        v2 = bm.verts.new((x1, -0.108, z1))
        v3 = bm.verts.new((x0, -0.108, z1))
        bm.faces.new((v0, v1, v2, v3))
        bucket.extend([v0, v1, v2, v3])
    bm.to_mesh(eye_mesh)
    bm.free()
    eye_obj = bpy.data.objects.new("HeroEyes", eye_mesh)
    scene.collection.objects.link(eye_obj)
    vg_eh = eye_obj.vertex_groups.new(name="Head")
    vg_eh.add(list(range(len(eye_mesh.vertices))), 1.0, "REPLACE")
    vg_lash = eye_obj.vertex_groups.new(name="Eyelash")
    vg_lash.add([0, 1, 2, 3, 8, 9, 10, 11], 1.0, "REPLACE")
    vg_brow = eye_obj.vertex_groups.new(name="Eyebrow")
    vg_brow.add([4, 5, 6, 7, 12, 13, 14, 15], 1.0, "REPLACE")
    eye_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Add Shape Key (eyeBlinkLeft) + alpha-cutout textured lash material to verify SK driver & texture preservation!
    sk_basis = eye_obj.shape_key_add(name="Basis", from_mix=False)
    sk_blink = eye_obj.shape_key_add(name="eyeBlinkLeft", from_mix=False)
    for vi in range(4):  # Move right lash down by 1.2 cm when blinking
        sk_blink.data[vi].co.z -= 0.012
    sk_blink.value = 0.0

    lash_img = bpy.data.images.new("LashCutoutTex", width=4, height=4, alpha=True)
    lash_img.pixels[:] = [0.06, 0.04, 0.08, 0.90] * 16
    lash_img.pack()
    lash_mat = bpy.data.materials.new("HeroLashTexMat")
    lash_mat.use_nodes = True
    ltree = lash_mat.node_tree
    l_bsdf = next(n for n in ltree.nodes if n.type == "BSDF_PRINCIPLED")
    l_tex = ltree.nodes.new("ShaderNodeTexImage")
    l_tex.image = lash_img
    ltree.links.new(l_tex.outputs["Color"], l_bsdf.inputs["Base Color"])
    ltree.links.new(l_tex.outputs["Alpha"], l_bsdf.inputs["Alpha"])
    eye_obj.data.materials.append(lash_mat)

    # Front Hair / Bangs sheet clearly covering ONLY the right eye/brow (x in [-0.085, 0.002], y = -0.132, z in [1.53, 1.66])
    hair_mesh = bpy.data.meshes.new("HeroHairMesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=6, y_segments=6, size=0.06)
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for v in bm.verts:
        # Map local grid (x in [-0.06, 0.06], y in [-0.06, 0.06]) to vertical front bangs sheet covering x=[-0.09, 0.002], z=[1.53, 1.66]
        u_n = (v.co.x + 0.06) / 0.12
        v_n = (v.co.y + 0.06) / 0.12
        v.co.x = -0.090 + u_n * 0.092
        v.co.z = 1.530 + v_n * 0.130
        v.co.y = -0.132 - 0.008 * math.sin(u_n * math.pi)
    for f in bm.faces:
        for lp in f.loops:
            u_c = (lp.vert.co.x + 0.090) / 0.092
            v_c = (lp.vert.co.z - 1.530) / 0.130
            lp[uv_layer].uv = (u_c, v_c)
    bm.to_mesh(hair_mesh)
    bm.free()
    hair_mesh.shade_smooth()
    hair_obj = bpy.data.objects.new("HeroHair_Bangs", hair_mesh)
    scene.collection.objects.link(hair_obj)
    vg_hair_h = hair_obj.vertex_groups.new(name="Head")
    vg_hair_h.add(list(range(len(hair_mesh.vertices))), 1.0, "REPLACE")
    hair_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Camera + 3-point Key/Rim Sun Lights
    cam_data = bpy.data.cameras.new("MainCam")
    cam = bpy.data.objects.new("MainCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    _set_camera_orbit(cam, (0.0, 0.0, 1.57), dist=0.85, yaw_deg=0.0, pitch_deg=0.0, lens=50.0)

    sun_data = bpy.data.lights.new("KeySun", type="SUN")
    sun_data.energy = 2.6
    sun = bpy.data.objects.new("KeySun", sun_data)
    sun.rotation_euler = Euler((math.radians(38.0), 0.0, math.radians(-35.0)), "XYZ")
    scene.collection.objects.link(sun)

    bpy.context.view_layer.update()
    return arm, head_obj, eye_obj, hair_obj, cam, sun


def _run_staged_op(scene, target_obj, kind, parameters, extra_objs=()):
    """Execute one staged scene-program operation directly on ``scene`` via StagedActionContext."""
    sh = scene_settings.scene_handle(scene)
    handles = {}
    all_objs = [o for o in (target_obj, *extra_objs) if o is not None]
    for idx, o in enumerate(all_objs, start=1):
        handles[f"o{idx}"] = o
    ctx = StagedActionContext(scene, scene.collection, objects=handles, scene_handles=(sh,))
    target_h = "o1" if target_obj is not None else sh
    op = action_catalog.validate_operation({"kind": kind, "target": target_h, "parameters": parameters})
    res = apply_operation(ctx, op)
    bpy.context.view_layer.update()
    return res, ctx


def run():
    scene = bpy.context.scene
    arm, head_obj, eye_obj, hair_obj, cam, _sun = _build_rigged_anime_scene(scene)
    scn_h = scene_settings.scene_handle(scene)

    # =========================================================================
    # TRACK 1: Native Through-Bangs Transparency (GN Raycast + MIT Shaders)
    # =========================================================================
    r_tb = _run_p25({
        "operation": "SETUP_THROUGH_BANGS",
        "target_object": head_obj.name,
        "hair_object": hair_obj.name,
        "eye_object": eye_obj.name,
        "through_bangs_parts": "LASHES_BROWS",
        "through_bangs_opacity": 0.55,
        "through_bangs_offset_mm": 1.5,
        "profile_fade_start_deg": 45.0,
        "profile_fade_end_deg": 78.0,
    })
    check("track1_setup_through_bangs_ok", r_tb.get("ok"), r_tb)
    tb_m = r_tb["measured"]
    ov_obj = scene.objects.get(tb_m["overlay_object"])
    check("track1_overlay_created_and_shadowless",
          ov_obj is not None
          and THROUGH_BANGS_MOD_NAME in ov_obj.modifiers
          and not getattr(ov_obj, "visible_shadow", True),
          tb_m)

    # Verify compiled GN tree manifest & policy via v330_live_gn_registry
    tb_ng = bpy.data.node_groups.get(THROUGH_BANGS_NG_NAME)
    ok_mf, mf, mf_reason = live_gn.verify_tree_manifest(tb_ng)
    check("track1_gn_manifest_verified", ok_mf and mf.get("source") == "through_bangs", (ok_mf, mf, mf_reason))

    # Front view (0 deg): occluded right lash+brow faces kept & pulled along camera ray with ~0.0 px screen shift;
    # unoccluded left eye faces deleted! Coarse 4-quad cards get Angelo_ThroughBangs_Subdiv (level 1 -> 2*4=8 quads, 18 verts).
    tb_mod = ov_obj.modifiers[THROUGH_BANGS_MOD_NAME]
    tb_mod.show_viewport = False
    bpy.context.view_layer.update()
    co_subdiv_all, np_subdiv_all, _, _, _ = _eval_mesh_snapshot(ov_obj)
    tb_mod.show_viewport = True
    bpy.context.view_layer.update()
    orig_right_w = co_subdiv_all[co_subdiv_all[:, 0] < 0.0]

    co_front, np_front, alpha_front, _, _ = _eval_mesh_snapshot(ov_obj)
    check("track1_front_keeps_only_occluded_faces",
          np_front == (np_subdiv_all // 2) and len(co_front) == len(orig_right_w) and len(co_front) >= 8,
          (np_front, np_subdiv_all, len(co_front), len(orig_right_w)))
    check("track1_front_alpha_matches_opacity",
          alpha_front is not None and float(alpha_front.min()) > 0.50 and float(alpha_front.max()) <= 0.56,
          alpha_front)

    # Verify Shape Key blink tracks live on overlay via pure-C AVERAGE driver!
    z_before_blink = float(co_front[:, 2].mean())
    eye_obj.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 1.0
    bpy.context.view_layer.update()
    co_blink, _, _, _, _ = _eval_mesh_snapshot(ov_obj)
    z_after_blink = float(co_blink[:, 2].mean())
    check("track1_overlay_tracks_shape_key_blink",
          ov_obj.data.shape_keys is not None
          and "eyeBlinkLeft" in ov_obj.data.shape_keys.key_blocks
          and (z_before_blink - z_after_blink) > 0.003,
          f"z_before={z_before_blink:.5f} z_after={z_after_blink:.5f}")
    eye_obj.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 0.0
    bpy.context.view_layer.update()

    # Verify source Base Color & Alpha cutout textures preserved in cloned overlay material!
    ov_mat = ov_obj.data.materials[0]
    ov_tex_nodes = [n for n in ov_mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image is not None]
    check("track1_overlay_preserves_source_lash_textures",
          len(ov_tex_nodes) >= 1 and ov_tex_nodes[0].image.name == "LashCutoutTex",
          [n.image.name for n in ov_tex_nodes])

    # Verify Orthographic camera Through-Bangs projection (0.0 px ortho shift!)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 0.6
    bpy.context.view_layer.update()
    co_ortho, np_ortho, alpha_ortho, _, _ = _eval_mesh_snapshot(ov_obj)
    ortho_xz_err = max(float(np.abs(co_ortho[:, 0] - orig_right_w[:, 0]).max()),
                       float(np.abs(co_ortho[:, 2] - orig_right_w[:, 2]).max()))
    check("track1_orthographic_camera_zero_shift",
          np_ortho == (np_subdiv_all // 2) and ortho_xz_err < 1e-4 and float(co_ortho[:, 1].max()) < -0.130,
          f"np_ortho={np_ortho} xz_err={ortho_xz_err:.6f}")
    cam.data.type = "PERSP"
    bpy.context.view_layer.update()

    # Verify pulled vertices are STRICTLY in front of hair (closer to camera than y=-0.132) AND exact 0.0 px screen-space ray match!
    cam_pos = np.array(cam.matrix_world.translation, dtype=np.float64)
    cam_mat = np.array(cam.matrix_world.to_3x3(), dtype=np.float64)
    cam_right = cam_mat[:, 0]
    cam_up = cam_mat[:, 1]
    cam_fwd = -cam_mat[:, 2]

    rel_o = orig_right_w - cam_pos[None, :]
    rel_n = co_front - cam_pos[None, :]
    uo = 50.0 * ((rel_o @ cam_right) / (rel_o @ cam_fwd))
    vo = 50.0 * ((rel_o @ cam_up) / (rel_o @ cam_fwd))
    un = 50.0 * ((rel_n @ cam_right) / (rel_n @ cam_fwd))
    vn = 50.0 * ((rel_n @ cam_up) / (rel_n @ cam_fwd))
    max_screen_err = max(float(np.abs(un - uo).max()), float(np.abs(vn - vo).max()))
    check("track1_zero_px_screen_space_shift", max_screen_err < 1e-4, f"max_screen_err={max_screen_err}")
    check("track1_pulled_in_front_of_bangs", float(co_front[:, 1].max()) < -0.130, f"max_y={co_front[:, 1].max()}")

    # Side profile view (85 deg): profile fade drops alpha to 0 -> all overlay faces cleanly deleted!
    _set_camera_orbit(cam, (0.0, 0.0, 1.57), dist=0.85, yaw_deg=85.0, pitch_deg=0.0, lens=50.0)
    _, np_profile, _, _, _ = _eval_mesh_snapshot(ov_obj)
    check("track1_profile_angle_fades_out_completely", np_profile == 0, f"np_profile={np_profile}")

    # Return camera to front view & test TOGGLE_THROUGH_BANGS + SET_PARAMS(THROUGH_BANGS)
    _set_camera_orbit(cam, (0.0, 0.0, 1.57), dist=0.85, yaw_deg=0.0, pitch_deg=0.0, lens=50.0)
    r_tog_off = _run_p25({"operation": "TOGGLE_THROUGH_BANGS", "target_object": head_obj.name})
    check("track1_toggle_off_ok", r_tog_off.get("ok") and r_tog_off["measured"]["enabled"] is False, r_tog_off)
    _, np_off, _, _, _ = _eval_mesh_snapshot(ov_obj)
    check("track1_toggle_off_hides_overlay", np_off == 0, np_off)

    r_tog_on = _run_p25({"operation": "TOGGLE_THROUGH_BANGS", "target_object": head_obj.name})
    check("track1_toggle_on_ok", r_tog_on.get("ok") and r_tog_on["measured"]["enabled"] is True, r_tog_on)
    r_set = _run_p25({
        "operation": "SET_PARAMS", "param_scope": "THROUGH_BANGS",
        "target_object": head_obj.name, "through_bangs_opacity": 0.72,
    })
    check("track1_set_params_ok", r_set.get("ok") and abs(r_set["measured"]["updated"]["opacity"] - 0.72) < 1e-4, r_set)

    # Read-only INSPECT & AnimeCard Live snapshot
    ro = agent_catalog_readonly.execute_read_only_program(
        bpy.context,
        {"operations": [{"kind": "puppet_25d_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}}]},
    )
    ro_m = ro["operation_results"][0]["result"]["measured"] if ro else {}
    check("track1_readonly_inspect_reports_through_bangs", bool(ro) and ro_m.get("through_bangs_count") == 1, ro_m)

    live_src = anime_ui.Live([head_obj], scope=card_scene.resolve(bpy.context))
    snap = live_src.snapshot()
    check("track1_anime_card_snapshot_reads_through_bangs",
          snap.tb_name == head_obj.name and abs(snap.tb_opacity - 0.72) < 1e-3, snap)

    # Coexistence with Camera Flatten (TB -> CF order): overlay must sync CameraFlatten BEFORE ThroughBangs last!
    r_fl = _run_p25({"operation": "SETUP_CAMERA_FLATTEN", "target_object": head_obj.name, "flatten_mode": "MANUAL", "flatten_amount": 0.45})
    ov_mods = [m.name for m in ov_obj.modifiers]
    check("track1_coexists_with_camera_flatten_and_stack_order",
          r_fl.get("ok")
          and CAMERA_FLATTEN_MOD_NAME in head_obj.modifiers
          and CAMERA_FLATTEN_MOD_NAME in ov_mods
          and THROUGH_BANGS_MOD_NAME in ov_mods
          and ov_mods.index(CAMERA_FLATTEN_MOD_NAME) < ov_mods.index(THROUGH_BANGS_MOD_NAME)
          and not ov_obj.modifiers[CAMERA_FLATTEN_MOD_NAME].use_pin_to_last,
          ov_mods)

    # Export suppression hides Through-Bangs overlay & mutes Angelo_ThroughBangs_GN, then restores cleanly!
    with engine_export_state.suppress_camera_flatten(scene):
        sup_hide_vp = ov_obj.hide_viewport
        sup_hide_rn = ov_obj.hide_render
        sup_muted = not ov_obj.modifiers[THROUGH_BANGS_MOD_NAME].show_viewport
    check("track1_export_suppression_hides_and_restores_overlay",
          sup_hide_vp and sup_hide_rn and sup_muted
          and (not ov_obj.hide_viewport) and (not ov_obj.hide_render)
          and ov_obj.modifiers[THROUGH_BANGS_MOD_NAME].show_viewport,
          (sup_hide_vp, sup_hide_rn, sup_muted, ov_obj.hide_viewport, ov_obj.hide_render))

    # Multi-character UI bridge safety: selecting unrelated Character B must NEVER hijack Character A's Through-Bangs!
    other_mesh = bpy.data.meshes.new("CharBMesh")
    bmo = bmesh.new()
    bmesh.ops.create_cube(bmo, size=0.2)
    bmo.to_mesh(other_mesh)
    bmo.free()
    other_obj = bpy.data.objects.new("CharB", other_mesh)
    other_obj.location = (2.0, 0.0, 1.5)
    scene.collection.objects.link(other_obj)
    for o in scene.objects:
        o.select_set(o == other_obj)
    bpy.context.view_layer.objects.active = other_obj
    tb_b, _ = p25_bridge.find_active_through_bangs(scene, bpy.context.view_layer, [other_obj])
    check("track1_ui_bridge_selection_scoped_no_cross_char_hijack", tb_b is None, tb_b)
    bpy.data.objects.remove(other_obj, do_unlink=True)
    bpy.data.meshes.remove(other_mesh)
    for o in scene.objects:
        o.select_set(o == head_obj)
    bpy.context.view_layer.objects.active = head_obj

    # Shift+D duplicate safety: removing a duplicate primary must NEVER delete the original's overlay or pivot!
    dup_head = head_obj.copy()
    dup_head.data = head_obj.data.copy()
    dup_head.name = "HeroHead_Dup"
    scene.collection.objects.link(dup_head)
    r_dup_rem = _run_p25({"operation": "REMOVE", "target_object": dup_head.name, "remove_scope": "THROUGH_BANGS"})
    check("track1_duplicate_remove_preserves_original_overlay",
          r_dup_rem.get("ok")
          and ov_obj.name in scene.objects
          and tb_m["pivot_object"] in scene.objects,
          r_dup_rem)
    dup_mesh = dup_head.data
    bpy.data.objects.remove(dup_head, do_unlink=True)
    bpy.data.meshes.remove(dup_mesh)

    # Multi-lock Hair Empty root (Hair Collection) + Single-mesh VRoid material-slot split!
    multi_root = bpy.data.objects.new("MultiHairRoot", None)
    scene.collection.objects.link(multi_root)
    lock_copy = hair_obj.copy()
    lock_copy.data = hair_obj.data.copy()
    lock_copy.name = "Lock_Bangs_01"
    lock_copy.parent = multi_root
    scene.collection.objects.link(lock_copy)
    r_multi = _run_p25({
        "operation": "SETUP_THROUGH_BANGS",
        "target_object": head_obj.name,
        "hair_object": multi_root.name,
        "eye_object": eye_obj.name,
        "through_bangs_parts": "LASHES_BROWS",
        "through_bangs_opacity": 0.55,
    })
    check("track1_multilock_hair_empty_collection_ok",
          r_multi.get("ok") and bool(r_multi["measured"].get("hair_collection")),
          r_multi.get("measured"))
    # Restore direct hair_obj binding & clean up extra lock
    _run_p25({
        "operation": "SETUP_THROUGH_BANGS",
        "target_object": head_obj.name,
        "hair_object": hair_obj.name,
        "eye_object": eye_obj.name,
        "through_bangs_parts": "LASHES_BROWS",
        "through_bangs_opacity": 0.55,
    })
    ov_obj = scene.objects.get(tb_m["overlay_object"])
    lock_mesh = lock_copy.data
    bpy.data.objects.remove(lock_copy, do_unlink=True)
    bpy.data.meshes.remove(lock_mesh)
    bpy.data.objects.remove(multi_root, do_unlink=True)

    # Single-mesh VRoid (one mesh holding Hair + Eyelash material slots!)
    vroid_mesh = bpy.data.meshes.new("VRoidSingleMesh")
    bmv = bmesh.new()
    # Face 0: lash quad at y=-0.108, Face 1: hair quad in front at y=-0.132
    f0 = bmv.faces.new((
        bmv.verts.new((-0.04, -0.108, 1.57)), bmv.verts.new((0.04, -0.108, 1.57)),
        bmv.verts.new((0.04, -0.108, 1.59)), bmv.verts.new((-0.04, -0.108, 1.59)),
    ))
    f0.material_index = 0
    f1 = bmv.faces.new((
        bmv.verts.new((-0.06, -0.132, 1.55)), bmv.verts.new((0.06, -0.132, 1.55)),
        bmv.verts.new((0.06, -0.132, 1.62)), bmv.verts.new((-0.06, -0.132, 1.62)),
    ))
    f1.material_index = 1
    bmv.to_mesh(vroid_mesh)
    bmv.free()
    vroid_mesh.materials.append(bpy.data.materials.new("F00_000_00_FaceEyelash_00_FACE"))
    vroid_mesh.materials.append(bpy.data.materials.new("F00_000_Hair_00_HAIR"))
    vroid_obj = bpy.data.objects.new("VRoidAvatar", vroid_mesh)
    scene.collection.objects.link(vroid_obj)
    r_vroid = _run_p25({
        "operation": "SETUP_THROUGH_BANGS",
        "target_object": vroid_obj.name,
        "hair_object": vroid_obj.name,
        "eye_object": vroid_obj.name,
        "through_bangs_parts": "LASHES_BROWS",
    })
    check("track1_single_mesh_vroid_hair_proxy_split_ok",
          r_vroid.get("ok") and bool(r_vroid["measured"].get("hair_proxy_object")),
          r_vroid)
    _run_p25({"operation": "REMOVE", "target_object": vroid_obj.name, "remove_scope": "THROUGH_BANGS"})
    bpy.data.objects.remove(vroid_obj, do_unlink=True)
    bpy.data.meshes.remove(vroid_mesh)

    exp_dir = OUT / "mit_through_bangs_export"
    r_exp = _run_p25({
        "operation": "EXPORT_ENGINE_SCRIPTS", "target_object": head_obj.name,
        "output_dir": str(exp_dir), "overwrite": True, "include_through_bangs_shaders": True,
    })
    check("track1_mit_shader_export_ok",
          r_exp.get("ok")
          and r_exp["measured"].get("includes_through_bangs_shaders")
          and (exp_dir / "AngeloThroughBangs_UnityURP.shader").is_file()
          and (exp_dir / "AngeloThroughBangs_UE5.hlsl").is_file()
          and (exp_dir / "angelo_through_bangs.gdshader").is_file()
          and (exp_dir / "angeloThroughBangs.js").is_file(),
          r_exp)

    # Remove Camera Flatten first so rest of E2E inspects clean unflattened geometry, keeping Through-Bangs active for render!
    _run_p25({"operation": "REMOVE", "target_object": head_obj.name, "remove_scope": "CAMERA_FLATTEN"})

    # =========================================================================
    # TRACK 2: Deformation-Immune Bone-Radial GN Normals & Ridge-Safe Rim
    # =========================================================================
    # Real transactional angelo_scene_program stage -> ProgramCommitMixin.commit() test for Bone-Radial GN!
    win = bpy.context.window
    scene_queries.invalidate()
    hair_bind = {"handle": scene_queries.object_handle(hair_obj), "revision": scene_queries.object_revision(win, hair_obj)}
    arm_bind = {"handle": scene_queries.object_handle(arm), "revision": scene_queries.object_revision(win, arm)}
    sp_args = {
        "mode": "APPLY",
        "read_set": [arm_bind],
        "write_set": [hair_bind],
        "operations": [{
            "kind": "anime_face_normals",
            "target": hair_bind["handle"],
            "parameters": {"mode": "BONE_RADIAL", "armature": arm_bind["handle"], "bone_name": "Head", "store_smooth_rim": True},
        }],
    }
    bpy.ops.ed.undo_push(message="before bone radial commit")
    canonical = tool_specs.validate_call("angelo_scene_program", sp_args)
    approved = native_programs.precondition(win, "angelo_scene_program", canonical)
    job = native_programs.begin(win, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        commit_fixture_job(job)
        staged = job.result or staged
    bpy.context.view_layer.update()
    hair_bn_mod = hair_obj.modifiers.get(anime_bone_normals.BONE_NORMALS_MOD_NAME)
    _, _, _, sn_committed, _ = _eval_mesh_snapshot(hair_obj)
    check("track2_scene_program_commit_transfers_bone_radial_inputs",
          staged.get("status") == "committed"
          and hair_bn_mod is not None
          and anime_bone_normals.find_owned_bone_normal_origin(hair_obj) is not None
          and sn_committed is not None and len(sn_committed) > 0 and float(np.linalg.norm(sn_committed, axis=1).min()) > 0.98,
          (staged.get("status"), staged.get("error"), hair_bn_mod))

    # Refuse contradictory mode='BONE_RADIAL' + apply=True cleanly
    refused_apply = False
    try:
        _run_staged_op(scene, hair_obj, "anime_face_normals", {"mode": "BONE_RADIAL", "apply": True})
    except Exception as exc:
        refused_apply = "BONE_RADIAL" in str(exc) or "apply=True" in str(exc)
    check("track2_bone_radial_apply_true_refused", refused_apply, "Expected refusal for mode=BONE_RADIAL + apply=True")

    res_bn, _ = _run_staged_op(
        scene, hair_obj, "anime_face_normals",
        {"mode": "BONE_RADIAL", "armature": "o2", "bone_name": "Head", "store_smooth_rim": True},
        extra_objs=(arm,),
    )
    check("track2_staged_bone_radial_ok",
          res_bn.get("mode") == "BONE_RADIAL"
          and anime_bone_normals.BONE_NORMALS_MOD_NAME in hair_obj.modifiers
          and res_bn.get("smooth_rim_attribute") == anime_bone_normals.BONE_NORMALS_ATTR_NAME,
          res_bn)

    bn_ng = bpy.data.node_groups.get(anime_bone_normals.BONE_NORMALS_NG_NAME)
    ok_bn_mf, bn_mf, bn_reason = live_gn.verify_tree_manifest(bn_ng)
    check("track2_bone_radial_gn_manifest_verified",
          ok_bn_mf and bn_mf.get("source") == "bone_radial_normals", (ok_bn_mf, bn_mf, bn_reason))

    _, _, _, sn_rest, cn_rest = _eval_mesh_snapshot(hair_obj)
    check("track2_smooth_normal_attr_populated_rest",
          sn_rest is not None and len(sn_rest) > 0 and float(np.linalg.norm(sn_rest, axis=1).min()) > 0.98,
          None if sn_rest is None else sn_rest.shape)

    # Rotate Head pose bone by 45 deg yaw (bone local Y is head up-axis!) -> verify smooth normals rotate coherently
    pb_head = arm.pose.bones["Head"]
    pb_head.rotation_mode = "XYZ"
    pb_head.rotation_euler = Euler((0.0, math.radians(45.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    _, _, _, sn_posed, cn_posed = _eval_mesh_snapshot(hair_obj)
    vec_delta = float(np.linalg.norm(sn_posed - sn_rest, axis=1).mean())
    check("track2_bone_radial_updates_smoothly_under_head_rotation",
          sn_posed is not None and vec_delta > 0.30 and float(np.linalg.norm(sn_posed, axis=1).min()) > 0.98,
          f"mean_vec_delta={vec_delta:.4f}")

    # Reset Head pose back to rest & also verify live interactive operator mode='BONE_RADIAL' on head_obj
    pb_head.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    for o in scene.objects:
        o.select_set(o == head_obj)
    bpy.context.view_layer.objects.active = head_obj
    op_ret = bpy.ops.angelo.anime_face_normals("EXEC_DEFAULT", True, normal_mode="BONE_RADIAL")
    bn_orig_before = anime_bone_normals.find_owned_bone_normal_origin(head_obj)
    check("track2_live_operator_bone_radial_ok",
          "FINISHED" in op_ret
          and anime_bone_normals.BONE_NORMALS_MOD_NAME in head_obj.modifiers
          and bn_orig_before is not None,
          anime_card_ops.last_result())
    # Switching BONE_RADIAL -> DATA_TRANSFER -> BONE_RADIAL leaves zero orphaned BoneNormalOrigin or NormalProxy!
    bn_orig_name = bn_orig_before.name
    bpy.ops.angelo.anime_face_normals("EXEC_DEFAULT", True, normal_mode="DATA_TRANSFER")
    check("track2_mode_switch_cleans_bone_origin",
          bn_orig_name not in bpy.data.objects and "AnimeFaceNormals" in head_obj.modifiers,
          bn_orig_name)
    dt_proxy_name = head_obj.modifiers["AnimeFaceNormals"].object.name
    bpy.ops.angelo.anime_face_normals("EXEC_DEFAULT", True, normal_mode="BONE_RADIAL")
    check("track2_mode_switch_cleans_normal_proxy",
          dt_proxy_name not in bpy.data.objects and anime_bone_normals.BONE_NORMALS_MOD_NAME in head_obj.modifiers,
          dt_proxy_name)

    # =========================================================================
    # TRACK 3: TOUMEIKAN Cel Look, TOUMEIKAN_POM Hair Luster, 3-Elev RGB SDF
    # =========================================================================
    # 3A: TOUMEIKAN Cel Shader (head/body) -> AngeloNPRStylized v2 + SmoothRimNormalAttr + Cycles Translucent
    res_cel, _ = _run_staged_op(
        scene, head_obj, "anime_cel_shader",
        {"style": "TOUMEIKAN", "bands": 3, "ridge_safe_rim": True, "backlit_strength": 0.45},
    )
    head_mat = head_obj.data.materials[0]
    head_nodes = {n.name: n for n in head_mat.node_tree.nodes}
    npr_ng = bpy.data.node_groups.get(anime_npr_shader_group.NPR_GROUP_NAME)
    check("track3_toumeikan_cel_and_npr_v2",
          head_mat.get("angelo_toumeikan_look") is True
          and "SmoothRimNormalAttr" in head_nodes
          and npr_ng is not None
          and int(npr_ng.get("angelo_npr_version", 0)) >= 2
          and any(s.name == "Rim Ridge Guard" for s in npr_ng.interface.items_tree)
          and any(s.name == "Backlit Strength" for s in npr_ng.interface.items_tree),
          (res_cel, list(head_nodes.keys())))

    # 3B: TOUMEIKAN_POM Hair Highlight -> POM tangent nodes + HairTipSkinBleed + ridge-safe rim
    res_hair, _ = _run_staged_op(
        scene, hair_obj, "stylized_hair_highlight",
        {"preset": "TOUMEIKAN_POM", "parallax_depth": 0.05, "skin_bleed_strength": 0.38},
    )
    hair_mat = hair_obj.data.materials[0]
    hair_nodes = {n.name: n for n in hair_mat.node_tree.nodes}
    check("track3_toumeikan_pom_hair_nodes",
          res_hair.get("preset") == "TOUMEIKAN_POM"
          and "HairPomTangent" in hair_nodes
          and "HairTipSkinBleed" in hair_nodes
          and "HairBacklitTranslucent" in hair_nodes
          and "SmoothRimNormalAttr" in hair_nodes,
          (res_hair, list(hair_nodes.keys())))

    # 3C: 3-Elevation RGB Face SDF + look_preset='TOUMEIKAN' on a VRoid-style multi-material rigged head!
    face_mesh = bpy.data.meshes.new("HeroFaceSDFMesh")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=14, radius=0.095)
    for idx_f, f in enumerate(bm.faces):
        f.material_index = 1 if idx_f < 8 else 0
    bm.to_mesh(face_mesh)
    bm.free()
    face_mesh.materials.append(bpy.data.materials.new("F00_000_00_Face_00_SKIN"))
    eye_keep_mat = bpy.data.materials.new("F00_000_00_EyeIris_00_EYE")
    face_mesh.materials.append(eye_keep_mat)
    face_obj = bpy.data.objects.new("HeroFaceSDF", face_mesh)
    face_obj.location = (0.35, 0.0, 1.56)
    scene.collection.objects.link(face_obj)
    vg_fh = face_obj.vertex_groups.new(name="Head")
    vg_fh.add(list(range(len(face_mesh.vertices))), 1.0, "REPLACE")
    face_obj.modifiers.new("Armature", "ARMATURE").object = arm
    res_sdf, _ = _run_staged_op(
        scene, face_obj, "anime_face_sdf_shader",
        {"multi_elevation": True, "look_preset": "TOUMEIKAN", "sdf_resolution": 128},
    )
    sdf_mat = face_obj.data.materials[0]
    sdf_group_node = next((n for n in sdf_mat.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None and "ElevationSDFChannels" in n.node_tree.nodes), None)
    check("track3_3_elevation_rgb_face_sdf_preserves_vroid_eye_slot_and_head_drivers",
          res_sdf.get("multi_elevation") is True
          and res_sdf.get("look_preset") == "TOUMEIKAN"
          and sdf_group_node is not None
          and len(face_obj.data.materials) == 2
          and face_obj.data.materials[1] == eye_keep_mat
          and res_sdf.get("head_bone_driven") is True,
          (res_sdf, [m.name if m else None for m in face_obj.data.materials]))

    # Live operator angelo.anime_face_sdf works Undoably too
    for o in scene.objects:
        o.select_set(o == face_obj)
    bpy.context.view_layer.objects.active = face_obj
    op_sdf_ret = bpy.ops.angelo.anime_face_sdf("EXEC_DEFAULT", True, look_preset="TOUMEIKAN", multi_elevation=True)
    check("track3_live_operator_face_sdf_ok",
          "FINISHED" in op_sdf_ret and face_obj.data.materials[1] == eye_keep_mat,
          anime_card_ops.last_result())
    sdf_mat = face_obj.data.materials[0]
    sdf_group_node = next((n for n in sdf_mat.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None and "ElevationSDFChannels" in n.node_tree.nodes), None)

    # Verify every link across all 5 shader graphs & AngeloNPRStylized v2 is valid (zero broken links)
    for label, tree in (
        ("npr_v2_group", npr_ng),
        ("toumeikan_cel", head_mat.node_tree),
        ("toumeikan_pom_hair", hair_mat.node_tree),
        ("rgb_face_sdf_mat", sdf_mat.node_tree),
        ("rgb_face_sdf_group", sdf_group_node.node_tree),
        ("through_bangs_mat", ov_obj.data.materials[0].node_tree),
    ):
        bad_links = [lk for lk in tree.links if not lk.is_valid]
        check(f"shader_links_valid_{label}", len(bad_links) == 0, f"{len(bad_links)} invalid links")

    # =========================================================================
    # REAL HEADLESS RENDERS: Cycles CPU (always) + EEVEE Next (when GPU present)
    # =========================================================================
    scene.render.resolution_x = 128
    scene.render.resolution_y = 128
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    # Cycles CPU render (works on all CI & headless machines)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    cycles_png = OUT / "render_toumeikan_cycles.png"
    scene.render.filepath = str(cycles_png)
    bpy.ops.render.render(write_still=True)
    check("render_cycles_succeeded", cycles_png.is_file() and cycles_png.stat().st_size > 500, cycles_png)

    # EEVEE Next render (needs_opengl=True: verifies real Metal/Vulkan/OpenGL shader compilation & pixel output)
    eevee_eng = "BLENDER_EEVEE" if "BLENDER_EEVEE" in [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE_NEXT"
    scene.render.engine = eevee_eng
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 8
    eevee_png = OUT / "render_toumeikan_eevee.png"
    scene.render.filepath = str(eevee_png)
    bpy.ops.render.render(write_still=True)
    check("render_eevee_next_succeeded", eevee_png.is_file() and eevee_png.stat().st_size > 500, eevee_png)
    eevee_img = bpy.data.images.load(str(eevee_png))
    px = np.array(eevee_img.pixels[:], dtype=np.float32).reshape(-1, 4)[:, :3]
    bpy.data.images.remove(eevee_img)
    check("render_eevee_next_finite_and_visible",
          bool(np.all(np.isfinite(px))) and float(px.max() - px.min()) > 0.05,
          f"min={float(px.min()):.3f} max={float(px.max()):.3f}")

    # Clean scoped REMOVE of Through-Bangs
    r_rem = _run_p25({"operation": "REMOVE", "target_object": head_obj.name, "remove_scope": "THROUGH_BANGS"})
    check("track1_scoped_remove_clean",
          r_rem.get("ok")
          and THROUGH_BANGS_META_PROP not in head_obj
          and tb_m["overlay_object"] not in scene.objects
          and eye_obj.name in scene.objects
          and hair_obj.name in scene.objects,
          r_rem)

    REPORT.write_text(json.dumps({"ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print(f"ANGELO_TOUMEIKAN_ANIME_E2E_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"ok": False, "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
