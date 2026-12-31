# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 Dynamic 360° Camera-Axis Perspective Flattening."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np
from mathutils import Euler, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-camera-flatten-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "camera-flatten.json"

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v400_registry as v4r,
    agent_catalog_readonly,
    anime_card_ops,
    anime_ui,
    card_scene,
    server_worker_ops,
    ui,
    v330_live_gn_registry as live_gn,
    worker_export,
)
from angelo_agent.studios.puppet_25d.camera_flatten_math import (  # noqa: E402
    CAMERA_FLATTEN_MASK_ATTR,
    CAMERA_FLATTEN_MASK_VG,
    CAMERA_FLATTEN_MOD_NAME,
    CAMERA_FLATTEN_NG_NAME,
    compute_effective_flatten,
    flatten_points_world,
)
from angelo_agent.studios.puppet_25d.camera_flatten_ops import (  # noqa: E402
    activate_mask_weight_paint,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _run_op(params, target=None):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "puppet_25d_ops", "target": target, "parameters": params})


def _set_camera_spherical(cam, target_pos, dist, yaw_deg, pitch_deg, *, lens=18.0, sensor_fit="AUTO"):
    cam.data.type = "PERSP"
    cam.data.lens = float(lens)
    cam.data.sensor_width = 36.0
    cam.data.sensor_height = 24.0
    cam.data.sensor_fit = sensor_fit
    yw = math.radians(yaw_deg)
    pt = math.radians(pitch_deg)
    offset = Vector((
        dist * math.sin(yw) * math.cos(pt),
        -dist * math.cos(yw) * math.cos(pt),
        dist * math.sin(pt),
    ))
    cam.location = Vector(target_pos) + offset
    direction = Vector(target_pos) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def _eval_world_verts_and_normals(obj):
    deps = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(deps)
    me = eo.to_mesh()
    n_v = len(me.vertices)
    co = np.empty(n_v * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(n_v, 3)
    mw = obj.matrix_world
    co_w = np.array([tuple(mw @ Vector(v)) for v in co], dtype=np.float64)
    n_l = len(me.loops)
    cn = np.empty(n_l * 3, dtype=np.float32)
    me.corner_normals.foreach_get("vector", cn)
    cn = cn.reshape(n_l, 3).copy()
    eo.to_mesh_clear()
    return co_w, cn


def _read_vgroup_weights(obj, vg_name):
    vg = obj.vertex_groups.get(vg_name)
    n_v = len(obj.data.vertices)
    out = np.zeros((n_v,), dtype=np.float64)
    if vg is None:
        return out
    idx = vg.index
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == idx:
                out[v.index] = float(g.weight)
                break
    return out


def _build_rigged_anime_bust(scene):
    """Build rigged anime character with Head + child Jaw/Eye bones + Spine collar + visible-face crown Hair, Eyes, Outerwear & Pants."""
    import bmesh
    from angelo_agent import anime_char_common, anime_char_head

    arm_data = bpy.data.armatures.new("HeroArmData")
    arm = bpy.data.objects.new("HeroArm", arm_data)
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
        # Child bones of Head (VRoid / Rigify pattern: Jaw & FaceEye MUST be included in head mask!)
        jaw = arm_data.edit_bones.new("DEF-jaw")
        jaw.head = (0.0, -0.02, 1.50)
        jaw.tail = (0.0, -0.08, 1.46)
        jaw.parent = hd
        eye_b = arm_data.edit_bones.new("J_Adj_L_FaceEye")
        eye_b.head = (-0.035, -0.05, 1.57)
        eye_b.tail = (-0.035, -0.09, 1.57)
        eye_b.parent = hd
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    base_op = action_catalog.validate_operation({
        "kind": "anime_character_base",
        "target": None,
        "parameters": {"name": "HeroHeadBody", "style": "GENSHIN_MEDIUM", "body_type": "FEMALE", "part": "HEAD_ONLY"},
    })
    prop = anime_char_common.compute_proportions(base_op["parameters"])
    me = bpy.data.meshes.new("HeroHeadBody_Mesh")
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    vg_sets = {
        "angelo_head": set(), "angelo_scalp": set(), "angelo_face": set(),
        "angelo_eye_socket_l": set(), "angelo_eye_socket_r": set(), "angelo_mouth": set(),
    }
    anime_char_head.build_anime_head(bm, prop, uv_l, vg_sets)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 0.0, 1.35))
    n_head_verts = len(bm.verts)

    ret_tor = bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=20,
        radius1=0.16, radius2=0.125, depth=0.68,
    )
    bmesh.ops.translate(bm, verts=ret_tor["verts"], vec=(0.0, 0.015, 1.15))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.shade_smooth()

    mat_skin = bpy.data.materials.new("HeroSkin")
    if mat_skin.node_tree and mat_skin.node_tree.nodes.get("Principled BSDF"):
        bsdf = mat_skin.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (0.98, 0.85, 0.78, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
    me.materials.append(mat_skin)

    head_obj = bpy.data.objects.new("HeroHeadBody", me)
    scene.collection.objects.link(head_obj)
    vg_h = head_obj.vertex_groups.new(name="Head")
    vg_jaw = head_obj.vertex_groups.new(name="DEF-jaw")
    vg_s = head_obj.vertex_groups.new(name="Spine")
    # Weight lower-front jaw/chin verts strictly to DEF-jaw (NOT Head!) to prove descendant bone summation!
    jaw_indices = [
        i for i in range(n_head_verts)
        if me.vertices[i].co.y < -0.02 and 1.48 <= me.vertices[i].co.z <= 1.54
    ]
    jaw_set = set(jaw_indices)
    pure_head_indices = [i for i in range(n_head_verts) if i not in jaw_set]
    vg_h.add(pure_head_indices, 1.0, "REPLACE")
    if jaw_indices:
        vg_jaw.add(jaw_indices, 1.0, "REPLACE")
    vg_s.add(list(range(n_head_verts, len(me.vertices))), 1.0, "REPLACE")
    amod = head_obj.modifiers.new("Armature", "ARMATURE")
    amod.object = arm

    mat_ink = bpy.data.materials.new("HeroInk")
    if mat_ink.node_tree and mat_ink.node_tree.nodes.get("Principled BSDF"):
        mat_ink.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.04, 0.03, 0.06, 1.0)
    mat_ink.use_backface_culling = True
    me.materials.append(mat_ink)
    smod = head_obj.modifiers.new("AngeloAnimeOutline", "SOLIDIFY")
    smod.thickness = 0.003
    smod.offset = 1.0
    smod.use_flip_normals = True
    smod.material_offset = 1

    # Hair cap sitting on the CROWN & BACK of the head (keeping face 100% visible in proof renders!)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=20, ring_count=12, radius=0.115, location=(0.0, 0.06, 1.65))
    hair_obj = bpy.context.active_object
    hair_obj.name = "HeroHair"
    hair_obj.data.shade_smooth()
    mat_hair = bpy.data.materials.new("HeroHairMat")
    if mat_hair.node_tree and mat_hair.node_tree.nodes.get("Principled BSDF"):
        mat_hair.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.14, 0.16, 0.28, 1.0)
    hair_obj.data.materials.append(mat_hair)
    hair_obj.vertex_groups.new(name="Head").add(list(range(len(hair_obj.data.vertices))), 1.0, "REPLACE")
    hair_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Separate Eyes weighted to descendant J_Adj_L_FaceEye (visible on front of face!)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=0.015, location=(-0.034, -0.095, 1.565))
    eyes_obj = bpy.context.active_object
    eyes_obj.name = "HeroEyes"
    eyes_obj.data.shade_smooth()
    mat_eye = bpy.data.materials.new("HeroEyeMat")
    if mat_eye.node_tree and mat_eye.node_tree.nodes.get("Principled BSDF"):
        mat_eye.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.18, 0.48, 0.90, 1.0)
    eyes_obj.data.materials.append(mat_eye)
    eyes_obj.vertex_groups.new(name="J_Adj_L_FaceEye").add(list(range(len(eyes_obj.data.vertices))), 1.0, "REPLACE")
    eyes_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Separate Outerwear jacket (contains 'ear' substring -> MUST NOT false-link!; sits below neck so face is unobstructed)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.17, depth=0.60, location=(0.0, 0.0, 1.06))
    jacket_obj = bpy.context.active_object
    jacket_obj.name = "HeroOuterwear"
    jacket_obj.vertex_groups.new(name="Spine").add(list(range(len(jacket_obj.data.vertices))), 1.0, "REPLACE")
    jacket_obj.modifiers.new("Armature", "ARMATURE").object = arm

    # Separate Angelo Stylized Hair root Empty + 2 child hair lock meshes (unparented Empty pattern!)
    hair_root = bpy.data.objects.new("HeroStylizedHair_Root", None)
    hair_root["angelo_hair_spec_json"] = json.dumps({"head_object": head_obj.name, "style": "HYBRID_SHEETS"})
    scene.collection.objects.link(hair_root)
    bpy.ops.mesh.primitive_cube_add(size=0.04, location=(0.05, 0.02, 1.68))
    lock1 = bpy.context.active_object
    lock1.name = "StylizedLock_01"
    lock1.parent = hair_root
    bpy.ops.mesh.primitive_cube_add(size=0.04, location=(-0.05, 0.02, 1.68))
    lock2 = bpy.context.active_object
    lock2.name = "StylizedLock_02"
    lock2.parent = hair_root

    bpy.context.view_layer.update()
    return arm, head_obj, hair_obj, eyes_obj, jacket_obj, lock1, lock2, n_head_verts, jaw_indices


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    work_blend = OUT / "camera_flatten_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(work_blend))

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    if world.node_tree and world.node_tree.nodes.get("Background"):
        world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.14, 0.16, 0.22, 1.0)
        world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.8

    light_d = bpy.data.lights.new("KeySun", type="SUN")
    light_d.energy = 2.8
    light = bpy.data.objects.new("KeySun", light_d)
    light.rotation_euler = (math.radians(40), 0.0, math.radians(-30))
    scene.collection.objects.link(light)

    arm, head_obj, hair_obj, eyes_obj, jacket_obj, lock1, lock2, n_head_verts, jaw_indices = _build_rigged_anime_bust(scene)

    cam_d = bpy.data.cameras.new("WideCam")
    cam = bpy.data.objects.new("WideCam", cam_d)
    scene.collection.objects.link(cam)
    scene.camera = cam
    head_focus = Vector((0.0, 0.0, 1.56))
    _set_camera_spherical(cam, head_focus, 0.52, 0.0, 0.0, lens=18.0)

    base_co_w, base_cn = _eval_world_verts_and_normals(head_obj)
    hair_base_w, hair_base_cn = _eval_world_verts_and_normals(hair_obj)

    scn_h = "scn:" + "0" * 32 + ":1"

    # 0. P0-8/P0-1: Refuse overwriting skinning vertex group 'Head' in HEAD mode!
    r_bad_vg = _run_op({
        "operation": "SETUP_CAMERA_FLATTEN",
        "target_object": head_obj.name,
        "region_mode": "HEAD",
        "mask_vertex_group": "Head",
    }, target=scn_h)
    check("refuses_overwriting_skinning_vgroup", not r_bad_vg.get("ok"), r_bad_vg)

    # 1. SETUP_CAMERA_FLATTEN with AUTO_FOV (85mm) & auto_link_parts=True
    bpy.context.view_layer.objects.active = head_obj
    r_setup = _run_op({
        "operation": "SETUP_CAMERA_FLATTEN",
        "flatten_mode": "AUTO_FOV",
        "target_focal_mm": 85.0,
        "region_mode": "HEAD",
        "auto_link_parts": True,
        "preserve_normals": True,
    }, target=scn_h)
    check("setup_camera_flatten_ok", r_setup.get("ok"), r_setup)
    m = r_setup["measured"]
    check("auto_linked_hair_eyes_and_stylized_locks",
          {"HeroHair", "HeroEyes", "StylizedLock_01", "StylizedLock_02"} <= set(m["linked_objects"]),
          m["linked_objects"])
    check("outerwear_not_false_linked_by_ear_substring", "HeroOuterwear" not in m["linked_objects"], m["linked_objects"])
    check("modifier_last_and_pinned",
          head_obj.modifiers[-1].name == CAMERA_FLATTEN_MOD_NAME and getattr(head_obj.modifiers[-1], "use_pin_to_last", True),
          [md.name for md in head_obj.modifiers])
    check("shadow_terminator_offset_bumped", float(getattr(head_obj, "shadow_terminator_geometry_offset", 0.0)) >= 0.15)
    check("auto_fov_18mm_to_85mm_exact", abs(m["effective_flatten"] - (1.0 - 18.0 / 85.0)) < 1e-3, m)

    # Verify descendant DEF-jaw verts get 1.0 mask while Spine collar stays strictly 0.0!
    vg_w = _read_vgroup_weights(head_obj, CAMERA_FLATTEN_MASK_VG)
    check("head_mask_reaches_one", float(vg_w[:n_head_verts].max()) > 0.99)
    check("descendant_jaw_bone_included_in_head_mask",
          bool(jaw_indices) and float(vg_w[jaw_indices].max()) > 0.90,
          float(vg_w[jaw_indices].max()) if jaw_indices else "no_jaw")
    check("spine_collar_stays_full_3d", float(vg_w[n_head_verts:].max()) < 1e-5, float(vg_w[n_head_verts:].max()))

    # 2. P0-1 / P0-2 (Neon) & P0-6 / P1-2 (Opus): Live-GN static budget bound & spoofed-tree refusal!
    fl_mod = head_obj.modifiers[CAMERA_FLATTEN_MOD_NAME]
    bound = live_gn.verify_and_bound_live_gn(bpy.context, head_obj, fl_mod, len(head_obj.data.vertices))
    check("live_gn_budget_bound_succeeds", bound == len(head_obj.data.vertices), bound)

    spoof_ng = bpy.data.node_groups.new("SpoofFlattenGN", "GeometryNodeTree")
    spoof_oi = spoof_ng.nodes.new("GeometryNodeObjectInfo")
    spoof_sub = spoof_ng.nodes.new("GeometryNodeSubdivisionSurface")
    spoof_ng.links.new(spoof_oi.outputs["Geometry"], spoof_sub.inputs["Mesh"])
    live_gn.stamp_verified_tree(spoof_ng, source_kind="camera_flatten")
    ok_sp, _, det_sp = live_gn.verify_tree_manifest(spoof_ng)
    check("spoofed_camera_flatten_tree_refused", not ok_sp, det_sp)
    bpy.data.node_groups.remove(spoof_ng)

    # 3. Verify 360° orbit math parity + 0.0-drift CORNER normals!
    piv_obj = scene.objects[m["pivot_object"]]
    piv_w = np.array(piv_obj.matrix_world.translation, dtype=np.float64)
    vg_eval_mask = np.concatenate([vg_w, vg_w]) if len(base_co_w) == 2 * len(vg_w) else vg_w
    hair_vg_w = _read_vgroup_weights(hair_obj, CAMERA_FLATTEN_MASK_VG)
    k_18 = compute_effective_flatten(flatten_mode="AUTO_FOV", target_focal_mm=85.0, camera_focal_mm=18.0)

    for yaw_d, pitch_d in ((0.0, 0.0), (45.0, 0.0), (90.0, 0.0), (180.0, 0.0), (-40.0, 28.0)):
        _set_camera_spherical(cam, head_focus, 0.52, yaw_d, pitch_d, lens=18.0)
        cam_fwd = np.array((cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized(), dtype=np.float64)
        cam_pos = np.array(cam.matrix_world.translation, dtype=np.float64)
        got_w, got_cn = _eval_world_verts_and_normals(head_obj)
        exp_w = flatten_points_world(base_co_w, piv_w, cam_pos, cam_fwd, vg_eval_mask, effective_flatten=k_18, axis_mode="CAMERA_Z")
        check(f"orbit_360_pos_parity_{yaw_d}_{pitch_d}", float(np.abs(got_w - exp_w).max()) < 5e-4)
        check(f"orbit_360_normal_zero_drift_{yaw_d}_{pitch_d}", float(np.abs(got_cn - base_cn).max()) < 1e-5)

        h_got_w, h_got_cn = _eval_world_verts_and_normals(hair_obj)
        h_exp_w = flatten_points_world(hair_base_w, piv_w, cam_pos, cam_fwd, hair_vg_w, effective_flatten=k_18, axis_mode="CAMERA_Z")
        check(f"hair_lockstep_{yaw_d}_{pitch_d}", float(np.abs(h_got_w - h_exp_w).max()) < 5e-4)
        check(f"hair_normal_zero_drift_{yaw_d}_{pitch_d}", float(np.abs(h_got_cn - hair_base_cn).max()) < 1e-5)

    # 4. P1-1: Portrait 9:16 + VERTICAL sensor fit + PANO camera + Deleted Pivot safety gate!
    scene.render.resolution_x = 1080
    scene.render.resolution_y = 1920
    _set_camera_spherical(cam, head_focus, 0.52, 0.0, 0.0, lens=18.0, sensor_fit="AUTO")
    port_w, _ = _eval_world_verts_and_normals(head_obj)
    cam_fwd = np.array((cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized(), dtype=np.float64)
    cam_pos = np.array(cam.matrix_world.translation, dtype=np.float64)
    exp_port = flatten_points_world(base_co_w, piv_w, cam_pos, cam_fwd, vg_eval_mask, effective_flatten=k_18, axis_mode="CAMERA_Z")
    check("portrait_9_16_matches_exact_long_edge_autofov", float(np.abs(port_w - exp_port).max()) < 5e-4)

    cam.data.type = "PANO"
    bpy.context.view_layer.update()
    pano_w, _ = _eval_world_verts_and_normals(head_obj)
    check("panoramic_camera_safe_noop", float(np.abs(pano_w - base_co_w).max()) < 1e-5)
    cam.data.type = "PERSP"
    scene.render.resolution_x = 320
    scene.render.resolution_y = 320

    # Deleted Pivot safety gate: deleting Pivot Empty MUST become 0% safe no-op (NOT squash toward world origin!)
    bpy.data.objects.remove(piv_obj, do_unlink=True)
    bpy.context.view_layer.update()
    nopiv_w, _ = _eval_world_verts_and_normals(head_obj)
    check("deleted_pivot_safe_noop", float(np.abs(nopiv_w - base_co_w).max()) < 1e-5)
    # Restore pivot automatically via SET_PARAMS
    r_heal = _run_op({"operation": "SET_PARAMS", "target_object": head_obj.name, "target_focal_mm": 85.0})
    check("set_params_rebuilds_deleted_pivot", r_heal.get("ok") and r_heal["measured"]["effective_flatten"] > 0.75, r_heal)
    piv_obj = scene.objects[json.loads(head_obj["angelo_camera_flatten_v1"])["pivot_object"]]

    # 5. P0-2 (Opus): Export-safe suppression! Exported GLB MUST NOT bake camera squash, and live modifier stays restored!
    exp_glb = OUT / "export_unflattened_check.glb"
    server_worker_ops.export_scene_file(bpy, "GLB", exp_glb, selection_only=False)
    check("export_glb_created_and_mod_restored",
          exp_glb.is_file() and head_obj.modifiers[CAMERA_FLATTEN_MOD_NAME].show_viewport and head_obj.modifiers[CAMERA_FLATTEN_MOD_NAME].show_render)
    before_objs = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(exp_glb))
    imported_heads = [o for o in bpy.data.objects if o not in before_objs and o.type == "MESH" and "HeroHeadBody" in o.name]
    check("imported_glb_head_found", bool(imported_heads))
    imp_w, _ = _eval_world_verts_and_normals(imported_heads[0])
    base_y_span = float(np.ptp(base_co_w[:n_head_verts, 1]))
    imp_y_span = float(np.ptp(imp_w[:, 1]))
    check("exported_glb_not_camera_squashed", imp_y_span > 0.75 * base_y_span, f"imp_y={imp_y_span:.4f}, base_y={base_y_span:.4f}")
    for o in list(bpy.data.objects):
        if o not in before_objs:
            bpy.data.objects.remove(o, do_unlink=True)

    # 6. P1-4 (Neon) / P1-11 (Opus): Adding Outline / FaceNormals AFTER Flatten keeps Angelo_CameraFlatten_GN strictly LAST!
    for _cls in anime_card_ops.CLASSES:
        if not hasattr(bpy.types, _cls.__name__):
            bpy.utils.register_class(_cls)
    bpy.context.view_layer.objects.active = head_obj
    for o in scene.objects:
        o.select_set(o == head_obj)
    bpy.ops.angelo.anime_outline("EXEC_DEFAULT", True, thickness=0.004)
    check("flatten_stays_last_after_anime_outline", head_obj.modifiers[-1].name == CAMERA_FLATTEN_MOD_NAME, [md.name for md in head_obj.modifiers])
    bpy.ops.angelo.anime_face_normals("EXEC_DEFAULT", True, apply_bake=False)
    check("flatten_stays_last_after_face_normals", head_obj.modifiers[-1].name == CAMERA_FLATTEN_MOD_NAME, [md.name for md in head_obj.modifiers])

    # 7. P0-5 (Neon) / P0-4 (Opus): Setup on an ALREADY-POSED character places pivot at exact posed head center!
    arm.pose.bones["Spine"].rotation_mode = "XYZ"
    arm.pose.bones["Spine"].rotation_euler = Euler((math.radians(30.0), 0.0, math.radians(25.0)), "XYZ")
    bpy.context.view_layer.update()
    r_posed = _run_op({"operation": "SETUP_CAMERA_FLATTEN", "target_object": head_obj.name, "flatten_mode": "AUTO_FOV", "target_focal_mm": 85.0})
    check("setup_on_posed_character_ok", r_posed.get("ok"), r_posed)
    piv_posed = scene.objects[r_posed["measured"]["pivot_object"]]
    piv_posed_name = piv_posed.name
    eval_head_posed, _ = _eval_world_verts_and_normals(head_obj)
    posed_head_mean = eval_head_posed[:n_head_verts].mean(axis=0)
    piv_dist_to_head = float(np.linalg.norm(np.array(piv_posed.matrix_world.translation) - posed_head_mean))
    check("posed_setup_pivot_tracks_posed_head_not_rest_air", piv_dist_to_head < 0.12, f"dist={piv_dist_to_head:.4f}")
    arm.pose.bones["Spine"].rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    # 8. P1-2 (Neon) / P0-3 (Opus): FBX +90° X & 0.01 scale unapplied mesh gets upright world mask (NOT front-to-back sliced!)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=14.0, location=(2.0, 0.0, 1.5))
    fbx_head = bpy.context.active_object
    fbx_head.name = "FBX_YUp_Head"
    fbx_head.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    fbx_head.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    r_fbx = _run_op({"operation": "SETUP_CAMERA_FLATTEN", "target_object": fbx_head.name, "region_mode": "HEAD", "auto_link_parts": False})
    check("fbx_yup_001_scale_setup_ok", r_fbx.get("ok"), r_fbx)
    fbx_w_verts = np.array([tuple(fbx_head.matrix_world @ v.co) for v in fbx_head.data.vertices], dtype=np.float64)
    fbx_mask = _read_vgroup_weights(fbx_head, CAMERA_FLATTEN_MASK_VG)
    top_m = fbx_mask[fbx_w_verts[:, 2] > 1.56].mean()
    bot_m = fbx_mask[fbx_w_verts[:, 2] < 1.38].mean()
    check("fbx_yup_mask_runs_vertically_not_front_to_back", top_m > 0.95 and bot_m < 0.15, f"top={top_m:.3f}, bot={bot_m:.3f}")
    _run_op({"operation": "REMOVE", "target_object": fbx_head.name})
    bpy.data.objects.remove(fbx_head, do_unlink=True)

    # 9. P1-9 & P0-9: Rename immunity + Shift+D duplicate safety!
    head_obj.name = "Alice_HeadBody"
    hair_obj.name = "Alice_Hair"
    r_ren_tog = _run_op({"operation": "TOGGLE_CAMERA_FLATTEN", "target_object": hair_obj.name})
    check("rename_immune_toggle_via_linked_hair", r_ren_tog.get("ok") and r_ren_tog["measured"]["enabled"] is False, r_ren_tog)
    _run_op({"operation": "TOGGLE_CAMERA_FLATTEN", "target_object": head_obj.name})

    dup = head_obj.copy()
    dup.data = head_obj.data.copy()
    dup.name = "Alice_HeadBody.001"
    scene.collection.objects.link(dup)
    r_rem_dup = _run_op({"operation": "REMOVE", "target_object": dup.name})
    check("remove_on_duplicate_preserves_original_character",
          r_rem_dup.get("ok")
          and CAMERA_FLATTEN_MOD_NAME in head_obj.modifiers
          and CAMERA_FLATTEN_MOD_NAME in hair_obj.modifiers
          and piv_posed.name in scene.objects,
          r_rem_dup)
    bpy.data.objects.remove(dup, do_unlink=True)

    # 10. Cycles visible-face proof render (After vs Before) + Paint Mask 1-click toggle!
    # Hide the raw EEVEE-only Solidify test stub so Cycles renders the true backface-transparent AnimeOutline + skin!
    if "AngeloAnimeOutline" in head_obj.modifiers:
        head_obj.modifiers["AngeloAnimeOutline"].show_render = False
    _set_camera_spherical(cam, head_focus, 0.44, 18.0, 6.0, lens=18.0)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = False
    after_png = OUT / "proof_wide_18mm_after_flatten.png"
    scene.render.filepath = str(after_png)
    bpy.ops.render.render(write_still=True)
    check("render_after_flatten_exists", after_png.is_file() and after_png.stat().st_size > 2000)

    r_off = _run_op({"operation": "TOGGLE_CAMERA_FLATTEN", "target_object": head_obj.name})
    check("toggle_off_ok", r_off.get("ok") and r_off["measured"]["enabled"] is False)
    before_png = OUT / "proof_wide_18mm_before_raw.png"
    scene.render.filepath = str(before_png)
    bpy.ops.render.render(write_still=True)
    check("render_before_raw_exists", before_png.is_file() and before_png.stat().st_size > 2000)
    _run_op({"operation": "TOGGLE_CAMERA_FLATTEN", "target_object": head_obj.name})

    # 1-click Paint Mask toggle
    wp_on = activate_mask_weight_paint(bpy.context, head_obj)
    check("paint_mask_enters_weight_paint", wp_on["mode"] == "WEIGHT_PAINT" and wp_on["vertex_group"] == CAMERA_FLATTEN_MASK_VG, wp_on)
    wp_off = activate_mask_weight_paint(bpy.context, head_obj)
    check("paint_mask_exits_to_object_mode", wp_off["mode"] == "OBJECT", wp_off)

    # 11. Coexistence with SETUP_3D_VIEW_CHEAT, ambiguous SET_PARAMS refusal, param_scope, FBX shape-key analysis & MIT export!
    r_vc = _run_op({"operation": "SETUP_3D_VIEW_CHEAT", "target_object": head_obj.name, "style": "ANIME_2D", "camera_object": cam.name})
    check("coexists_with_3d_view_cheat", r_vc.get("ok") and head_obj.data.shape_keys is not None, r_vc)
    # FBX shape-key modifier analysis ignores Angelo_CameraFlatten_GN!
    for _m in list(head_obj.modifiers):
        if _m.type != "ARMATURE" and _m.name != CAMERA_FLATTEN_MOD_NAME:
            head_obj.modifiers.remove(_m)
    apply_fbx, _, non_arm = worker_export._analyze_export_modifiers_and_shape_keys(bpy, "FBX")
    check("fbx_shape_key_analysis_ignores_camera_flatten",
          apply_fbx is True and all(CAMERA_FLATTEN_MOD_NAME not in item["modifiers"] for item in non_arm),
          (apply_fbx, non_arm))

    r_ambig = _run_op({"operation": "SET_PARAMS", "target_object": head_obj.name, "strength": 0.6})
    check("ambiguous_set_params_refused_without_scope", not r_ambig.get("ok"), r_ambig)
    r_scoped = _run_op({"operation": "SET_PARAMS", "target_object": head_obj.name, "param_scope": "CAMERA_FLATTEN", "strength": 0.75})
    check("scoped_set_params_succeeds", r_scoped.get("ok") and abs(r_scoped["measured"]["updated"]["strength"] - 0.75) < 1e-4, r_scoped)

    # Read-only INSPECT & Armature-selected AnimeCard snapshot
    ro = agent_catalog_readonly.execute_read_only_program(
        bpy.context,
        {"operations": [{"kind": "puppet_25d_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}}]},
    )
    ro_m = ro["operation_results"][0]["result"]["measured"] if ro else {}
    check("readonly_inspect_reports_camera_flatten", bool(ro) and ro.get("read_only") and ro_m.get("camera_flatten_count") == 1, ro_m)

    bpy.context.view_layer.objects.active = arm
    for o in scene.objects:
        o.select_set(o == arm)
    live_src = anime_ui.Live([], scope=card_scene.resolve(bpy.context))
    snap_arm = live_src.snapshot()
    check("anime_card_resolves_flatten_from_armature_selection",
          snap_arm.flatten_name == head_obj.name and snap_arm.flatten_camera_focal == 18.0, snap_arm)

    # EXPORT_ENGINE_SCRIPTS writes 4 view-cheat scripts + 7 MIT flatten shaders/drivers/manifest + syncs POINT attribute!
    r_exp = _run_op({"operation": "EXPORT_ENGINE_SCRIPTS", "target_object": head_obj.name, "overwrite": True})
    check("export_writes_all_shaders_and_syncs_point_attr",
          r_exp.get("ok")
          and r_exp["measured"]["includes_camera_flatten_shaders"]
          and len(r_exp["measured"]["files"]) == 11
          and CAMERA_FLATTEN_MASK_ATTR in head_obj.data.attributes,
          r_exp)

    # 12. Scoped REMOVE restores shadow terminator & cleans up cleanly while preserving 2D-Look Cheat!
    r_rem_fl = _run_op({"operation": "REMOVE", "target_object": head_obj.name, "remove_scope": "CAMERA_FLATTEN"})
    check("scoped_remove_flatten_restores_all",
          r_rem_fl.get("ok")
          and CAMERA_FLATTEN_MOD_NAME not in head_obj.modifiers
          and CAMERA_FLATTEN_MOD_NAME not in hair_obj.modifiers
          and CAMERA_FLATTEN_MASK_VG not in head_obj.vertex_groups
          and piv_posed_name not in scene.objects
          and CAMERA_FLATTEN_NG_NAME not in bpy.data.node_groups
          and float(getattr(head_obj, "shadow_terminator_geometry_offset", 0.0)) <= 0.11
          and head_obj.data.shape_keys is not None,
          r_rem_fl)

    r_rem_vc = _run_op({"operation": "REMOVE", "target_object": head_obj.name})
    check("final_remove_view_cheat_ok", r_rem_vc.get("ok") and head_obj.data.shape_keys is None, r_rem_vc)

    REPORT.write_text(json.dumps({"ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print(f"ANGELO_CAMERA_FLATTEN_E2E_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"ok": False, "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
