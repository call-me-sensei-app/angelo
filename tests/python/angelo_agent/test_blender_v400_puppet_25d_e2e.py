# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 2.5D Layered Puppet, Hybrid Head & 2D-Look Camera Cheats."""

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
from mathutils import Euler, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-puppet-25d-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "puppet-25d-e2e.json"

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v400_registry as v4r,
    agent_catalog_readonly,
    anime_ui,
    ui,
)
from angelo_agent.studios.puppet_25d.view_cheat_math import VIEW_CHEAT_KEYS, camera_angle_cheat_weights  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _set_camera_spherical(cam, target_pos, dist, yaw_deg, pitch_deg):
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


def _run_op(params, target=None):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "puppet_25d_ops", "target": target, "parameters": params})


def _build_genshin_head(scene, name, location=(0.0, 0.0, 0.0)):
    import bmesh
    from angelo_agent import anime_char_common, anime_char_head
    base_op = action_catalog.validate_operation({
        "kind": "anime_character_base",
        "target": None,
        "parameters": {"name": name, "style": "GENSHIN_MEDIUM", "body_type": "FEMALE", "part": "HEAD_ONLY"},
    })
    prop = anime_char_common.compute_proportions(base_op["parameters"])
    head_me = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    vg_sets = {
        "angelo_head": set(), "angelo_scalp": set(), "angelo_face": set(),
        "angelo_eye_socket_l": set(), "angelo_eye_socket_r": set(), "angelo_mouth": set(),
    }
    anime_char_head.build_anime_head(bm, prop, uv_l, vg_sets)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(head_me)
    bm.free()
    head_me.shade_smooth()
    head_mat = bpy.data.materials.new(f"{name}_Skin")
    bsdf = head_mat.node_tree.nodes.get("Principled BSDF") if head_mat.node_tree else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.98, 0.85, 0.78, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
    head_me.materials.append(head_mat)
    obj = bpy.data.objects.new(name, head_me)
    scene.collection.objects.link(obj)
    obj.location = location
    bpy.context.view_layer.update()
    return obj


def _make_rigged_body_armature(scene, name, location, *, bone_roll=0.6, scale=1.25):
    """Build a 3D body armature with non-zero bone roll and scale to stress-test upright bone parenting."""
    arm_data = bpy.data.armatures.new(f"{name}_Data")
    arm = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm)
    arm.location = location
    arm.scale = (scale, scale, scale)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        sp = arm_data.edit_bones.new("Spine")
        sp.head = (0.0, 0.0, 0.0)
        sp.tail = (0.0, 0.0, 0.95)
        hd = arm_data.edit_bones.new("Head")
        hd.head = (0.0, 0.0, 0.95)
        hd.tail = (0.0, 0.02, 1.18)
        hd.roll = bone_roll
        hd.parent = sp
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return arm


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    work_blend = OUT / "puppet_25d_test.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(work_blend))

    cam_data = bpy.data.cameras.new("MainCam")
    cam = bpy.data.objects.new("MainCam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    _set_camera_spherical(cam, (0.0, 0.0, 1.0), 2.2, 0.0, 0.0)

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    bg = world.node_tree.nodes.get("Background") if world.node_tree else None
    if bg:
        bg.inputs["Color"].default_value = (0.14, 0.16, 0.22, 1.0)
        bg.inputs["Strength"].default_value = 0.7

    light_data = bpy.data.lights.new("KeyLight", type="SUN")
    light_data.energy = 2.6
    light = bpy.data.objects.new("KeyLight", light_data)
    light.rotation_euler = (math.radians(42), 0.0, math.radians(-28))
    scene.collection.objects.link(light)

    # 1. BUILD_PUPPET from built-in anime portrait preset
    r_build = _run_op({
        "operation": "BUILD_PUPPET",
        "puppet_name": "HeroPuppet",
        "preset": "ANIME_PORTRAIT",
        "resolution": 512,
        "shading_mode": "CEL_LIT",
        "camera_coupling": "HEAD_TURN_DRIVER",
        "shadow_proxy": True,
    })
    check("build_puppet_ok", r_build.get("ok"), r_build)
    arm_name = r_build["measured"]["armature"]
    arm = scene.objects[arm_name]
    check("puppet_layers_created", r_build["measured"]["layer_count"] >= 14, r_build["measured"])
    check("puppet_drivers_wired", r_build["measured"]["drivers_wired"] >= 40, r_build["measured"])
    sp = scene.objects[r_build["measured"]["shadow_proxy"]]
    check("shadow_proxy_visibility", (not sp.visible_camera) and sp.visible_shadow)
    # ShadowProxy is NOT parented under arm so hierarchy glTF export never leaks it!
    check("shadow_proxy_not_child_of_arm", sp.parent is None and any(c.type == "CHILD_OF" for c in sp.constraints))
    # New puppet is left active!
    check("new_puppet_left_active", bpy.context.view_layer.objects.active == arm)

    # P0-1 regression lock: live anime_ui.Live.snapshot() runs cleanly without NameError!
    from angelo_agent import card_scene
    live_src = anime_ui.Live([], scope=card_scene.resolve(bpy.context))
    snap = live_src.snapshot()
    check("anime_ui_live_snapshot_ok", snap.puppet_name == arm_name and snap.puppet_layers >= 14 and snap.has_camera, snap)

    # Verify dynamic sclera-anchored eye-iris clipping uses TEX_COORD(object=eye_sclera_L) + MAP_RANGE + 2 TEX_IMAGE!
    iris_obj = scene.objects["HeroPuppet_eye_iris_L"]
    sclera_obj = scene.objects["HeroPuppet_eye_sclera_L"]
    iris_nodes = iris_obj.data.materials[0].node_tree.nodes
    check("iris_shader_clip_2_textures", sum(1 for n in iris_nodes if n.type == "TEX_IMAGE") == 2)
    tc_nodes = [n for n in iris_nodes if n.type == "TEX_COORD" and n.object == sclera_obj]
    check("iris_dynamic_sclera_anchored_clip", len(tc_nodes) == 1 and any(n.type == "MAP_RANGE" for n in iris_nodes))
    check("iris_has_arkit_keys", "eyeBlinkLeft" in iris_obj.data.shape_keys.key_blocks)

    # Verify live C Simple Expression camera drivers on HeroPuppet_head_base
    head_card = scene.objects["HeroPuppet_head_base"]
    hc = Vector(json.loads(arm["angelo_puppet_25d_v1"])["head_center"])
    all_simple = all(fc.driver.is_simple_expression for fc in head_card.data.shape_keys.animation_data.drivers)
    check("puppet_drivers_are_c_simple_expressions", all_simple)

    _set_camera_spherical(cam, hc, 2.0, 0.0, 0.0)
    check("puppet_front_zero_turn", head_card.data.shape_keys.key_blocks["HeadTurn_L"].value < 0.05)
    _set_camera_spherical(cam, hc, 2.0, 35.0, 0.0)
    val_l = head_card.data.shape_keys.key_blocks["HeadTurn_L"].value
    check("puppet_left_turn_responds", val_l > 0.65 and head_card.data.shape_keys.key_blocks["HeadTurn_R"].value < 0.02, val_l)
    _set_camera_spherical(cam, hc, 2.0, -35.0, 0.0)
    val_r = head_card.data.shape_keys.key_blocks["HeadTurn_R"].value
    check("puppet_right_turn_responds", val_r > 0.65 and head_card.data.shape_keys.key_blocks["HeadTurn_L"].value < 0.02, val_r)
    _set_camera_spherical(cam, hc, 2.0, 0.0, 22.0)
    check("puppet_pitch_up_responds", head_card.data.shape_keys.key_blocks["HeadPitch_Up"].value > 0.55)
    _set_camera_spherical(cam, hc, 2.0, 180.0, 0.0)
    val_back = head_card.data.shape_keys.key_blocks["HeadTurn_L"].value + head_card.data.shape_keys.key_blocks["HeadTurn_R"].value
    check("puppet_back_clamped_no_explosion", val_back < 0.05, val_back)

    # 2. P0-2 regression lock: Default-path EXPORT_PSD (NO output_path!) + roundtrip + second puppet CamRef isolation
    r_psd_def = _run_op({"operation": "EXPORT_PSD", "target_object": arm_name, "overwrite": True})
    check("export_psd_default_path_ok", r_psd_def.get("ok") and Path(r_psd_def["measured"]["path"]).is_file(), r_psd_def)
    psd_out = Path(r_psd_def["measured"]["path"])

    r_dup = _run_op({
        "operation": "BUILD_PUPPET",
        "puppet_name": "HeroPuppet",  # Intentional duplicate name to test unique CamRef naming!
        "psd_path": str(psd_out),
        "camera_coupling": "HEAD_TURN_DRIVER",
    })
    check("second_puppet_camref_isolated", r_dup.get("ok") and r_dup["measured"]["cam_ref"] != r_build["measured"]["cam_ref"], r_dup)
    dup_arm = scene.objects[r_dup["measured"]["armature"]]
    dup_arm.location = (-3.2, 0.0, 0.0)

    # 3. BAKE_TURN_PREVIEW bone axis check (Head yaw = index 1, SideHair_L sway = index 2!)
    r_bake = _run_op({"operation": "BAKE_TURN_PREVIEW", "target_object": arm_name, "frame_start": 1, "frame_end": 36})
    check("bake_turn_preview_ok", r_bake.get("ok") and "Head.rot_y" in r_bake["measured"]["baked_channels"], r_bake)
    act = arm.animation_data.action
    fcurves = list(act.layers[0].strips[0].channelbag(arm.animation_data.action_slot).fcurves)
    fc_pairs = {(fc.data_path, fc.array_index) for fc in fcurves}
    check("puppet_bake_correct_bone_axes",
          ('pose.bones["Head"].rotation_euler', 1) in fc_pairs and ('pose.bones["SideHair_L"].rotation_euler', 2) in fc_pairs,
          fc_pairs)

    # Render EEVEE proof of 2.5D Puppet at 3/4 left angle
    scene.frame_set(1)
    _set_camera_spherical(cam, (0.0, 0.0, 0.92), 1.95, 24.0, 5.0)
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    scene.render.film_transparent = False
    render_puppet = OUT / "proof_puppet_25d_3q.png"
    scene.render.filepath = str(render_puppet)
    bpy.ops.render.render(write_still=True)
    check("render_puppet_proof_exists", render_puppet.is_file() and render_puppet.stat().st_size > 2000)

    # P0-2 regression lock: DECOMPOSE_IMAGE with default output_dir + also_export_psd on the rendered PNG!
    r_dec = _run_op({"operation": "DECOMPOSE_IMAGE", "image_path": str(render_puppet), "also_export_psd": True, "overwrite": True})
    check("decompose_default_path_ok",
          r_dec.get("ok") and Path(r_dec["measured"]["manifest_path"]).is_file() and Path(r_dec["measured"]["psd"]["path"]).is_file(),
          r_dec)

    # Export 2.5D Puppet as standard GLB
    glb_puppet = OUT / "hero_puppet.glb"
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    for n in r_build["measured"]["layer_objects"]:
        scene.objects[n].select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(glb_puppet), export_format="GLB", use_selection=True)
    check("glb_puppet_export_ok", glb_puppet.is_file() and glb_puppet.stat().st_size > 10000)

    # 4. P0-4 regression lock: ATTACH_TO_BODY on a RIGGED, ROLLED (0.6 rad), SCALED (1.25x) 3D Armature!
    rigged_body_arm = _make_rigged_body_armature(scene, "RiggedBodyArm", location=(0.0, 3.0, 0.0), bone_roll=0.6, scale=1.25)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.14, depth=1.15, location=(0.0, 3.0, 0.58))
    body_mesh = bpy.context.active_object
    body_mesh.name = "RiggedBodyMesh"
    body_mat = bpy.data.materials.new("BodyJacket")
    if body_mat.node_tree and body_mat.node_tree.nodes.get("Principled BSDF"):
        body_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.18, 0.24, 0.42, 1.0)
    body_mesh.data.materials.append(body_mat)
    r_att_bad = _run_op({"operation": "ATTACH_TO_BODY", "body_armature": rigged_body_arm.name, "head_bone": "NoSuchBone"})
    check("attach_bad_head_bone_refuses", not r_att_bad.get("ok"), r_att_bad)

    r_att = _run_op({
        "operation": "ATTACH_TO_BODY",
        "body_object": body_mesh.name,
        "body_armature": rigged_body_arm.name,
        "puppet_name": "HybridRiggedHead",
        "resolution": 256,
    })
    check("attach_rigged_body_ok", r_att.get("ok") and r_att["measured"]["head_bone"] == "Head", r_att)
    hyb_arm = scene.objects[r_att["measured"]["puppet_armature"]]
    world_up = (hyb_arm.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    check("attach_rigged_head_strictly_upright", world_up.dot(Vector((0.0, 0.0, 1.0))) > 0.99, f"world_up={tuple(world_up)}")

    # Render Hybrid 2.5D-Head-on-3D-Body proof!
    _set_camera_spherical(cam, Vector((0.0, 3.0, 1.15)), 1.65, 22.0, 6.0)
    render_hybrid = OUT / "proof_hybrid_rigged_body_3q.png"
    scene.render.filepath = str(render_hybrid)
    bpy.ops.render.render(write_still=True)
    check("render_hybrid_proof_exists", render_hybrid.is_file() and render_hybrid.stat().st_size > 2000)

    # 5. P0-3 + P0-5 + P2-1 regression lock: Skinned 3D Genshin Head with POSED Head bone + combined (yaw=50°, pitch=25°)!
    head_arm = _make_rigged_body_armature(scene, "AnimeHeadArm", location=(2.8, 0.0, 0.0), bone_roll=0.4, scale=1.0)
    head_3d = _build_genshin_head(scene, "HeroAnimeHead3D", location=(2.8, 0.0, 0.0))
    vg_h = head_3d.vertex_groups.new(name="Head")
    vg_h.add(list(range(len(head_3d.data.vertices))), 1.0, "REPLACE")
    amod = head_3d.modifiers.new(name="Armature", type="ARMATURE")
    amod.object = head_arm
    bpy.context.view_layer.objects.active = head_3d
    bpy.context.view_layer.update()

    # Pass scn:... handle as target to prove P0-3 never copies scn: into target_object!
    scn_h = "scn:" + "0" * 32 + ":1"
    r_cheat = _run_op({
        "operation": "SETUP_3D_VIEW_CHEAT",
        "style": "ANIME_2D",
        "strength": 1.0,
        "depth_flatten": 0.15,
        "camera_object": cam.name,
    }, target=scn_h)
    check("setup_3d_view_cheat_via_scn_handle_ok", r_cheat.get("ok"), r_cheat)
    check("cheat_all_6_c_simple_drivers", r_cheat["measured"]["simple_expression_drivers"] == 6, r_cheat["measured"])
    check("cheat_created_head_pivot", r_cheat["measured"]["head_pivot"] in scene.objects, r_cheat["measured"])

    # Verify analytical parity across pure yaw, pure pitch, BACK (180°), AND COMBINED (50°, 25°) / (-45°, -20°)!
    head_world_c = head_3d.matrix_world @ Vector(json.loads(head_3d["angelo_2d_view_cheat_v1"])["head_center"])
    for yaw_d, pitch_d in ((0.0, 0.0), (50.0, 0.0), (-50.0, 0.0), (0.0, 28.0), (0.0, -28.0), (50.0, 25.0), (-45.0, -20.0), (180.0, 0.0)):
        _set_camera_spherical(cam, head_world_c, 0.95, yaw_d, pitch_d)
        expected = camera_angle_cheat_weights(math.radians(yaw_d), math.radians(pitch_d), strength=1.0, depth_flatten=0.15)
        for k in VIEW_CHEAT_KEYS:
            got = float(head_3d.data.shape_keys.key_blocks[k].value)
            exp = expected[k]
            check(f"cheat_parity_{yaw_d}_{pitch_d}_{k}", abs(got - exp) < 0.03, f"got={got:.4f}, exp={exp:.4f}")

    # P0-5 live POSED Head bone test: keep camera fixed in front (0°), rotate posed Head bone 40° -> cheat responds!
    _set_camera_spherical(cam, head_world_c, 0.95, 0.0, 0.0)
    pb_head = head_arm.pose.bones["Head"]
    pb_head.rotation_mode = "XYZ"
    pb_head.rotation_euler = Euler((0.0, math.radians(40.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    posed_yaw_w = max(
        float(head_3d.data.shape_keys.key_blocks["Angelo2D_YawLeft"].value),
        float(head_3d.data.shape_keys.key_blocks["Angelo2D_YawRight"].value),
    )
    check("cheat_tracks_live_posed_head_bone", posed_yaw_w > 0.55, f"posed_yaw_w={posed_yaw_w:.4f}")
    pb_head.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    # P1 partial SET_PARAMS preserves depth_flatten=0.15 when only strength is updated + live style swap!
    r_set = _run_op({"operation": "SET_PARAMS", "target_object": head_3d.name, "strength": 0.5})
    check("set_params_partial_ok", r_set.get("ok") and r_set["measured"]["updated"] == {"strength": 0.5}, r_set)
    check("set_params_preserved_flatten", abs(float(head_3d["angelo_2d_depth_flatten"]) - 0.15) < 1e-5)
    r_style = _run_op({"operation": "SET_PARAMS", "target_object": head_3d.name, "style": "EXPRESSIVE_CEL"})
    check("set_params_live_style_swap_ok", r_style.get("ok") and r_style["measured"]["updated"].get("style") == "EXPRESSIVE_CEL")

    # P2-3 non-destructive PreviewCam: MainCam stays completely un-keyframed!
    r_orb = _run_op({"operation": "BAKE_TURN_PREVIEW", "target_object": head_3d.name, "preview_mode": "ORBIT_360", "frame_start": 1, "frame_end": 24})
    check("cheat_bake_preview_cam_nondestructive",
          r_orb.get("ok") and r_orb["measured"]["preview_camera"] != cam.name and cam.animation_data is None,
          r_orb)

    # P0-2 default-path EXPORT_ENGINE_SCRIPTS (NO output_dir!)
    r_eng = _run_op({"operation": "EXPORT_ENGINE_SCRIPTS", "target_object": head_3d.name, "overwrite": True})
    check("export_engine_scripts_default_dir_ok", r_eng.get("ok") and len(r_eng["measured"]["files"]) == 4, r_eng)

    # P0-3 read-only program INSPECT via agent_catalog_readonly!
    ro = agent_catalog_readonly.execute_read_only_program(
        bpy.context,
        {"operations": [{"kind": "puppet_25d_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}}]},
    )
    ro_m = ro["operation_results"][0]["result"]["measured"] if ro else {}
    check("readonly_inspect_via_scn_handle_ok",
          bool(ro) and ro.get("success") and ro.get("read_only") and ro_m.get("puppet_count", 0) >= 3 and ro_m.get("view_cheat_count") == 1,
          ro)

    # Render 3D Anime Head with 2D-Look Cheat at 3/4 view + export GLB
    _run_op({"operation": "SET_PARAMS", "target_object": head_3d.name, "strength": 1.0, "camera_object": cam.name})
    _set_camera_spherical(cam, head_world_c, 0.52, 42.0, 5.0)
    render_head = OUT / "proof_3d_view_cheat_3q.png"
    scene.render.filepath = str(render_head)
    bpy.ops.render.render(write_still=True)
    check("render_3d_cheat_proof_exists", render_head.is_file() and render_head.stat().st_size > 1500)

    glb_head = OUT / "hero_3d_view_cheat.glb"
    bpy.ops.object.select_all(action="DESELECT")
    head_3d.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(glb_head), export_format="GLB", use_selection=True)
    check("glb_3d_cheat_export_ok", glb_head.is_file() and glb_head.stat().st_size > 8000)

    # Complete REMOVE cleanup checks (view cheat single-Basis cleared + puppet datablocks purged!)
    r_rem_vc = _run_op({"operation": "REMOVE", "target_object": head_3d.name})
    check("remove_cheat_clears_basis_and_helpers",
          r_rem_vc.get("ok") and head_3d.data.shape_keys is None and "angelo_2d_view_cheat_v1" not in head_3d,
          r_rem_vc)

    dup_arm_name = dup_arm.name
    r_rem_p = _run_op({"operation": "REMOVE", "target_object": dup_arm_name})
    check("remove_puppet_purges_armature_and_cards",
          r_rem_p.get("ok") and dup_arm_name not in scene.objects and r_rem_p["measured"]["target"] == dup_arm_name,
          r_rem_p)

    # Launch AnimeCard operator on puppet_25d and view_cheat tabs
    check("anime_card_launches_puppet_tab", "FINISHED" in bpy.ops.angelo.anime_card("EXEC_DEFAULT", target_tab="puppet_25d"))
    check("anime_card_switches_view_cheat_tab", "FINISHED" in bpy.ops.angelo.anime_card("EXEC_DEFAULT", target_tab="view_cheat"))

    REPORT.write_text(json.dumps({"ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print(f"ANGELO_PUPPET_25D_E2E_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"ok": False, "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
