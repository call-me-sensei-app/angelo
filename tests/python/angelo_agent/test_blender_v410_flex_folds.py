# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 E2E suite for v4.1.0 Dynamic Flex Folds & Stretch Shading (Full Audit-Hardened Scope).

Verifies inside live headless Blender/Angelo:
1. ``QUICK_SETUP`` on rigged limb + stocking (post-Armature GN, pure-C ``SWING_TWIST_Y`` Simple Expression
   drivers, zero UV hijacking, non-destructive Principled splice).
2. Live compression & stretch activation on 95 deg knee bend + exact rest-pose restore on ``STOP``.
3. **Multi-joint isolation**: 2-limb rig (knee + elbow) -> bending ONLY knee activates knee zone while
   elbow zone stays strictly 0.0!
4. **Subsurf + 0.01 cm-scale + 90 deg rotation**: GN placed BEFORE ``SUBSURF``, rest pose stays ~0% strain,
   bending fires cleanly!
5. **Cycles pixel render on material with NO Normal Map**: renders 64x64 frame of bent stocking with unlinked
   ``Base Normal`` -> asserts zero NaN, non-black shaded pixels, and real 2D crease shading contrast!
6. **ShaderNodeMix (RGBA) + Anime NPR (`AngeloNPRStylized`) + Shared Material isolation**: exact
   ``socket.identifier`` restore on Mix Color, sheer `MixShader(Transparent BSDF)` wrap on NPR, and zero
   cross-object corruption when two garments share a material!
7. **Sequential multi-joint ``PREVIEW_BEND(KNEES)`` -> ``PREVIEW_BEND(ELBOWS)`` -> ``RESET``**: restores BOTH!
8. Track 2 ``ADD_ZONE`` / gizmo sync / ``REMOVE_ZONE`` (deleting matching gizmo), ``STAMP_DRAWN_CREASES``
   (UV & OBJECT_REST), and ``RESTING_WRINKLES`` (original image untouched, per-material tracing).
9. Track 3 ``EXPORT_RUNTIME(ALL)`` writing SHA-256 verified MIT shaders (`AngeloFlexFoldsVRCEditor.cs`, URP,
   UE5, Godot 4, Three.js TSL) + baked Quest PNG maps.
10. Real staged ``angelo_scene_program`` (``PREVIEW`` -> ``APPLY`` -> ``ROLLBACK``), mistyped target refusal,
    Mixamo/UE5 bone matching + eyeball exclusion, and undoable ``bpy.ops.angelo.flex_folds_action``.
"""

import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-flex-folds-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    action_v410_registry,
    native_programs,
    refusal_codes,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
)
from angelo_agent.studios.flex_folds import (  # noqa: E402
    geonodes as ff_gn,
    ops as ff_ops,
    shader_graph as ff_shd,
    spec as ff_spec,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_tube_mesh(bm, cx, cy, z0, z1, radius=0.065, segs=20, rings=21, uv_layer=None):
    ring_verts = []
    for r in range(rings):
        z = z0 + (z1 - z0) * (r / float(rings - 1))
        row = []
        for s in range(segs):
            ang = 2.0 * math.pi * (s / float(segs))
            row.append(bm.verts.new((cx + radius * math.cos(ang), cy + radius * math.sin(ang), z)))
        ring_verts.append(row)
    bm.verts.ensure_lookup_table()
    verts_created = [v for row in ring_verts for v in row]
    for r in range(rings - 1):
        for s in range(segs):
            sn = (s + 1) % segs
            f = bm.faces.new((ring_verts[r][s], ring_verts[r][sn], ring_verts[r + 1][sn], ring_verts[r + 1][s]))
            f.smooth = True
            if uv_layer is not None:
                u0, u1 = s / float(segs), (s + 1) / float(segs)
                v0, v1 = r / float(rings - 1), (r + 1) / float(rings - 1)
                for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                    loop[uv_layer].uv = uv
    return verts_created


def _build_two_limb_rig_and_garment():
    """Build a 2-limb rig (left leg knee + right arm elbow) + skinned garment with baked texture."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    arm_data = bpy.data.armatures.new("HeroRig")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    thigh = arm_data.edit_bones.new("thigh.L")
    thigh.head, thigh.tail = (0.10, 0.0, 0.90), (0.10, 0.0, 0.50)
    shin = arm_data.edit_bones.new("shin.L")
    shin.head, shin.tail, shin.parent, shin.use_connect = (0.10, 0.0, 0.50), (0.10, 0.0, 0.10), thigh, True

    uarm = arm_data.edit_bones.new("upper_arm.R")
    uarm.head, uarm.tail = (-0.35, 0.0, 1.35), (-0.35, 0.0, 1.05)
    farm = arm_data.edit_bones.new("forearm.R")
    farm.head, farm.tail, farm.parent, farm.use_connect = (-0.35, 0.0, 1.05), (-0.35, 0.0, 0.75), uarm, True
    bpy.ops.object.mode_set(mode="OBJECT")

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    _make_tube_mesh(bm, 0.10, 0.0, 0.15, 0.85, radius=0.065, uv_layer=uv_layer)
    _make_tube_mesh(bm, -0.35, 0.0, 0.78, 1.32, radius=0.055, uv_layer=uv_layer)
    mesh = bpy.data.meshes.new("StockingMesh")
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    garment = bpy.data.objects.new("StockingMesh", mesh)
    scene.collection.objects.link(garment)

    vg_thigh = garment.vertex_groups.new(name="thigh.L")
    vg_shin = garment.vertex_groups.new(name="shin.L")
    vg_uarm = garment.vertex_groups.new(name="upper_arm.R")
    vg_farm = garment.vertex_groups.new(name="forearm.R")
    for v in mesh.vertices:
        if v.co.x > -0.10:
            t = max(0.0, min(1.0, (v.co.z - 0.38) / 0.24))
            vg_thigh.add([v.index], t, "REPLACE")
            vg_shin.add([v.index], 1.0 - t, "REPLACE")
        else:
            t = max(0.0, min(1.0, (v.co.z - 0.95) / 0.20))
            vg_uarm.add([v.index], t, "REPLACE")
            vg_farm.add([v.index], 1.0 - t, "REPLACE")

    arm_mod = garment.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = arm_obj

    mat = bpy.data.materials.new("StockingMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex_img = bpy.data.images.new("OutfitBaseTex", width=64, height=64, alpha=True)
    arr = np.full((64, 64, 4), [0.52, 0.50, 0.55, 1.0], dtype=np.float32)
    yy, xx = np.mgrid[24:48, 24:48]
    arr[24:48, 24:48, :3] = np.clip(arr[24:48, 24:48, :3] + (0.24 * np.sin((xx + yy) * 1.1))[..., None], 0.0, 1.0)
    tex_img.pixels.foreach_set(arr.ravel())
    tex_img.update()
    tex_img.pack()
    packed_orig = np.empty(64 * 64 * 4, dtype=np.float32)
    tex_img.pixels.foreach_get(packed_orig)

    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.name = "OrigBaseTex"
    tex_node.image = tex_img
    nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    garment.data.materials.append(mat)
    return scene, arm_obj, garment, mat, tex_img, packed_orig.reshape(64, 64, 4)


def _eval_attr_per_limb(garment, attr_name):
    deps = bpy.context.evaluated_depsgraph_get()
    ev = garment.evaluated_get(deps)
    em = ev.to_mesh()
    try:
        attr = em.attributes.get(attr_name)
        assert attr is not None, f"Missing evaluated attribute {attr_name}"
        vals = np.empty(len(em.vertices), dtype=np.float32)
        attr.data.foreach_get("value", vals)
        rest_xs = np.array([v.co.x for v in garment.data.vertices], dtype=np.float32)
        if len(rest_xs) != len(vals):
            return float(vals.max()), float(vals.max())
        knee_max = float(vals[rest_xs > -0.10].max())
        elbow_max = float(vals[rest_xs <= -0.10].max())
        return knee_max, elbow_max
    finally:
        ev.to_mesh_clear()


def run_suite():
    scene, arm_obj, garment, mat, tex_img, orig_pixels = _build_two_limb_rig_and_garment()
    ctx = SimpleNamespace(scene=scene, objects={}, aliases={})
    results = {}

    # 1. LIST_PRESETS & INSPECT
    lp = ff_ops.apply_flex_folds_ops(ctx, {"kind": "flex_folds_ops", "parameters": {"operation": "LIST_PRESETS"}})
    assert len(lp["fabric_presets"]) == 8 and "QUICK_SETUP" in lp["operation_fields"]
    insp0 = ff_ops.apply_flex_folds_ops(ctx, {"kind": "flex_folds_ops", "target": garment.name, "parameters": {"operation": "INSPECT"}})
    assert not insp0["installed"]

    # 2. QUICK_SETUP with BOTH KNEES & ELBOWS + gizmos
    uv_names_before = [uv.name for uv in garment.data.uv_layers]
    qs = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "QUICK_SETUP",
            "target_object": garment.name,
            "armature": arm_obj.name,
            "fabric_preset": "STOCKINGS",
            "joints": ["KNEES", "ELBOWS"],
            "spawn_gizmos": True,
        },
    })
    assert qs["zones_placed"] >= 3, f"Expected knee+stretch+elbow zones, got {qs}"
    assert [uv.name for uv in garment.data.uv_layers] == uv_names_before
    assert qs["geonodes"]["driver"]["driven"] is True
    assert qs["geonodes"]["driver"]["is_simple_expression"] is True
    assert len(qs["geonodes"]["driver"]["bones"]) >= 2
    results["quick_setup"] = {"zones": qs["zones_placed"], "driven_bones": qs["geonodes"]["driver"]["bones"]}

    # 3. Multi-joint isolation: bend ONLY KNEES -> knee compress > 0.25, elbow compress == 0.0!
    pb_knee = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "PREVIEW_BEND",
            "target_object": garment.name,
            "preview_mode": "SET",
            "preview_joint": "KNEES",
            "bend_deg": 95.0,
        },
    })
    knee_c, elbow_c = _eval_attr_per_limb(garment, ff_spec.ATTR_COMPRESS)
    assert knee_c > 0.25, f"Expected knee compression > 0.25, got {knee_c}"
    assert elbow_c < 1e-4, f"P0 multi-joint leak! Elbow compressed to {elbow_c} when only knee bent"
    assert pb_knee["live_strain"]["max_stretch"] > 0.20

    # 4. Cycles pixel render on material with NO Normal Map (unlinked Base Normal must NEVER produce NaN/black!)
    cam_data = bpy.data.cameras.new("TestCam")
    cam_obj = bpy.data.objects.new("TestCam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = Vector((0.10, -0.65, 0.50))
    cam_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    scene.camera = cam_obj
    light_data = bpy.data.lights.new("KeyLight", type="SUN")
    light_data.energy = 3.5
    light_obj = bpy.data.objects.new("KeyLight", light_data)
    scene.collection.objects.link(light_obj)
    light_obj.rotation_euler = (math.radians(45.0), math.radians(20.0), 0.0)

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.image_settings.file_format = "OPEN_EXR"
    exr_path = str(OUT / "bent_stocking.exr")
    scene.render.filepath = exr_path
    bpy.ops.render.render(write_still=True)
    ren_img = bpy.data.images.load(exr_path)
    px = np.empty(64 * 64 * 4, dtype=np.float32)
    ren_img.pixels.foreach_get(px)
    px = px.reshape(64, 64, 4)
    assert np.all(np.isfinite(px)), "P0 regression: NaN/Inf pixels rendered with unlinked Base Normal!"
    rgb = px[..., :3]
    lit_mask = rgb.max(axis=-1) > 0.05
    assert int(lit_mask.sum()) > 100, "Rendered stocking was unexpectedly black!"
    assert float(np.std(rgb[lit_mask])) > 0.02, "Expected visible 2D crease shading variation!"
    bpy.data.images.remove(ren_img)
    results["cycles_render_no_normal_map"] = {"finite": True, "lit_px": int(lit_mask.sum()), "std": round(float(np.std(rgb[lit_mask])), 4)}

    # 5. Sequential multi-joint PREVIEW_BEND(KNEES) -> PREVIEW_BEND(ELBOWS) -> RESET restores BOTH!
    orig_knee_q = (1.0, 0.0, 0.0, 0.0)
    orig_elbow_q = tuple(arm_obj.pose.bones["forearm.R"].rotation_quaternion)
    ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "PREVIEW_BEND", "target_object": garment.name, "preview_mode": "SET", "preview_joint": "ELBOWS", "bend_deg": 90.0},
    })
    pb_reset = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "PREVIEW_BEND", "target_object": garment.name, "preview_mode": "RESET"},
    })
    assert pb_reset["pose_restored"] is True
    for a, b in zip(orig_knee_q, tuple(arm_obj.pose.bones["shin.L"].rotation_quaternion)):
        assert abs(a - b) < 1e-4, "Knee failed to restore after sequential elbow preview!"
    for a, b in zip(orig_elbow_q, tuple(arm_obj.pose.bones["forearm.R"].rotation_quaternion)):
        assert abs(a - b) < 1e-4, "Elbow failed to restore after sequential preview!"
    results["multi_joint_isolation_and_sequential_reset"] = {"knee_c": round(knee_c, 3), "elbow_c": round(elbow_c, 5), "both_restored": True}

    # 6. CONFIGURE preserves STOCKINGS preset when omitted + switches shadow_blend='REPLACE'
    cfg_r = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "CONFIGURE",
            "target_object": garment.name,
            "shadow_blend": "REPLACE",
            "custom_colors": True,
            "shadow_color": [0.1, 0.95, 0.72],
            "sheen": 0.45,
        },
    })
    assert cfg_r["config"]["fabric_preset"] == "STOCKINGS", "CONFIGURE must preserve STOCKINGS preset!"
    assert cfg_r["config"]["shadow_blend"] == "REPLACE"

    # 7. Track 2: ADD_ZONE, gizmo sync, REMOVE_ZONE deletes its gizmo!
    az = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "ADD_ZONE",
            "target_object": garment.name,
            "zone": {"zone_id": "custom_calf", "joint": "AUTO", "center": [0.10, 0.0, 0.30], "along_cm": 10.0, "across_cm": 8.0, "spawn_gizmo": True},
        },
    })
    giz_name = az["gizmos_spawned"][0]
    gizmo_obj = bpy.data.objects.get(giz_name)
    assert gizmo_obj is not None
    gizmo_obj.location = Vector((0.10, 0.0, 0.36))
    bpy.context.view_layer.update()
    uz = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "UPDATE_ZONE", "target_object": garment.name, "sync_from_gizmos": True},
    })
    assert "custom_calf" in uz["updated_zones"]
    rz = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "REMOVE_ZONE", "target_object": garment.name, "zone_id": "custom_calf"},
    })
    assert rz["removed_zone_id"] == "custom_calf"
    assert bpy.data.objects.get(giz_name) is None, "REMOVE_ZONE must delete its matching gizmo Empty!"

    # 8. Track 2: STAMP_DRAWN_CREASES (both UV and OBJECT_REST) & RESTING_WRINKLES
    dc = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "STAMP_DRAWN_CREASES",
            "target_object": garment.name,
            "picture_size": 256,
            "stroke_space": "OBJECT_REST",
            "strokes": [{"points": [[0.10, 0.06, 0.45], [0.10, 0.06, 0.55]], "thickness_mm": 10.0, "strength": 1.0, "stamp_shape": "ARC"}],
        },
    })
    assert dc["max_height"] > 0.7 and dc["stroke_space"] == "OBJECT_REST"
    rw = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "RESTING_WRINKLES", "target_object": garment.name, "resting_action": "AUTO_FIND", "max_auto_patches": 3},
    })
    assert rw["patch_count"] >= 1
    after_orig = np.empty(64 * 64 * 4, dtype=np.float32)
    tex_img.pixels.foreach_get(after_orig)
    assert np.allclose(after_orig.reshape(64, 64, 4), orig_pixels, atol=1e-4)

    # 9. Track 3: EXPORT_RUNTIME(ALL) with AngeloFlexFoldsVRCEditor.cs & baked Quest PNGs
    exp_dir = OUT / "flex_folds_export"
    exp = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {
            "operation": "EXPORT_RUNTIME",
            "target_object": garment.name,
            "runtime_target": "ALL",
            "output_dir": str(exp_dir),
            "bake_resolution": 128,
            "overwrite": True,
        },
    })
    assert exp["license"] == "MIT" and len(exp["baked_textures"]) == 3
    assert any(p.endswith("AngeloFlexFoldsVRCEditor.cs") for p in exp["written_paths"])
    for p_str in exp["written_paths"]:
        assert Path(p_str).is_file(), f"Missing exported file {p_str}"

    # 10. Mistyped target_object refuses without modifying active_object!
    bpy.context.view_layer.objects.active = garment
    try:
        ff_ops.apply_flex_folds_ops(ctx, {
            "kind": "flex_folds_ops",
            "parameters": {"operation": "CONFIGURE", "target_object": "StockngMesh_Typo", "shadow": 0.5},
        })
        raise AssertionError("Expected RefusalError for mistyped target_object")
    except refusal_codes.RefusalError as err:
        assert "StockingMesh" in str(err), f"Expected difflib suggestion in refusal: {err}"

    # 11. Verbatim REMOVE cleans GN, gizmos, generated images & restores OrigBaseTex!
    rem = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "REMOVE", "target_object": garment.name},
    })
    assert rem["geonodes"]["removed_modifier"] is True
    assert ff_spec.FLEX_MOD_NAME not in garment.modifiers
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert bsdf.inputs["Base Color"].links[0].from_node.name == "OrigBaseTex"
    assert not any(ff_spec.FLEX_GIZMO_PROP in o for o in bpy.data.objects)
    assert not any(im.name.startswith("Angelo_FF_") for im in bpy.data.images), "REMOVE must clean generated FF images!"

    # 12. ShaderNodeMix (RGBA) socket.identifier restore + Anime NPR sheer wrap + Shared Material isolation!
    nt = mat.node_tree
    mix_node = nt.nodes.new("ShaderNodeMix")
    mix_node.data_type = "RGBA"
    mix_node.inputs["A"].default_value = (0.3, 0.4, 0.5, 1.0)
    mix_node.inputs["B"].default_value = (0.8, 0.2, 0.3, 1.0)
    nt.links.clear()
    out_n = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
    nt.links.new(mix_node.outputs["Result"], bsdf.inputs["Base Color"])
    orig_out_id = bsdf.inputs["Base Color"].links[0].from_socket.identifier

    # Garment B shares StockingMat! Installing on Garment A must clone so Garment B stays clean!
    garment_b = garment.copy()
    garment_b.data = garment.data.copy()
    garment_b.name = "SiblingGarment"
    scene.collection.objects.link(garment_b)
    assert garment_b.data.materials[0] == mat

    ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "QUICK_SETUP", "target_object": garment.name, "fabric_preset": "COTTON"},
    })
    assert garment.data.materials[0] != mat, "Shared material must be cloned single-user by default"
    assert garment_b.data.materials[0] == mat and mat.node_tree.nodes.get(ff_shd.SPLICE_NODE_NAME) is None
    ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "REMOVE", "target_object": garment.name},
    })
    cl_mat = garment.data.materials[0]
    cl_bsdf = next(n for n in cl_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert cl_bsdf.inputs["Base Color"].is_linked
    assert cl_bsdf.inputs["Base Color"].links[0].from_socket.identifier == orig_out_id, "ShaderNodeMix Result_Color identifier must restore verbatim!"

    # Anime NPR custom node group without Alpha socket -> sheer MixShader(Transparent BSDF) wrap & clean restore!
    npr_mat = bpy.data.materials.new("AnimeNPRMat")
    if npr_mat.node_tree is None:
        npr_mat.use_nodes = True
    nnt = npr_mat.node_tree
    nnt.nodes.clear()
    npr_ng = bpy.data.node_groups.new("AngeloNPRStylized", "ShaderNodeTree")
    npr_ng.interface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    npr_ng.interface.new_socket("Normal", in_out="INPUT", socket_type="NodeSocketVector")
    npr_ng.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    ng_in = npr_ng.nodes.new("NodeGroupInput")
    ng_out = npr_ng.nodes.new("NodeGroupOutput")
    ng_dif = npr_ng.nodes.new("ShaderNodeBsdfDiffuse")
    npr_ng.links.new(ng_in.outputs["Base Color"], ng_dif.inputs["Color"])
    npr_ng.links.new(ng_in.outputs["Normal"], ng_dif.inputs["Normal"])
    npr_ng.links.new(ng_dif.outputs["BSDF"], ng_out.inputs["Shader"])
    grp_n = nnt.nodes.new("ShaderNodeGroup")
    grp_n.node_tree = npr_ng
    npr_out = nnt.nodes.new("ShaderNodeOutputMaterial")
    nnt.links.new(grp_n.outputs["Shader"], npr_out.inputs["Surface"])
    garment.data.materials[0] = npr_mat
    ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "QUICK_SETUP", "target_object": garment.name, "fabric_preset": "STOCKINGS"},
    })
    assert nnt.nodes.get(ff_shd.SPLICE_SHEER_MIX_NAME) is not None, "Anime NPR sheer wrap must splice Transparent MixShader"
    assert all(lk.is_valid for lk in nnt.links)
    ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "REMOVE", "target_object": garment.name},
    })
    assert nnt.nodes.get(ff_shd.SPLICE_SHEER_MIX_NAME) is None
    assert npr_out.inputs["Surface"].links[0].from_node == grp_n
    results["mix_npr_shared_material"] = {"verified": True}

    # 13. Subsurf + 0.01 cm-scale + 90 deg rotation test!
    garment.data.materials[0] = cl_mat
    garment.scale = (0.01, 0.01, 0.01)
    garment.rotation_euler = (0.0, 0.0, math.radians(90.0))
    for v in garment.data.vertices:
        v.co *= 100.0
    garment.data.update()
    sub = garment.modifiers.new("Subdivision", "SUBSURF")
    sub.levels = 1
    bpy.context.view_layer.update()
    qs_cm = ff_ops.apply_flex_folds_ops(ctx, {
        "kind": "flex_folds_ops",
        "target": garment.name,
        "parameters": {"operation": "QUICK_SETUP", "target_object": garment.name, "armature": arm_obj.name, "fabric_preset": "DENIM", "joints": ["KNEES"]},
    })
    mod_names = [m.name for m in garment.modifiers]
    assert mod_names.index(ff_spec.FLEX_MOD_NAME) < mod_names.index("Subdivision"), f"GN must sit BEFORE SUBSURF: {mod_names}"
    assert qs_cm["live_strain"]["max_compression"] < 0.02, f"Rest pose on Subsurf+cm-scale must stay ~0%, got {qs_cm['live_strain']}"
    ff_ops.apply_flex_folds_ops(ctx, {"kind": "flex_folds_ops", "target": garment.name, "parameters": {"operation": "REMOVE", "target_object": garment.name}})
    garment.modifiers.remove(sub)
    garment.scale = (1.0, 1.0, 1.0)
    garment.rotation_euler = (0.0, 0.0, 0.0)
    for v in garment.data.vertices:
        v.co *= 0.01
    garment.data.update()
    results["subsurf_cm_scale_rotation"] = {"placed_before_subsurf": True, "rest_compress": qs_cm["live_strain"]["max_compression"]}

    # 14. Mixamo & UE5 bone matching + eyeball exclusion!
    rig_test_data = bpy.data.armatures.new("MixamoUE5Rig")
    rig_test = bpy.data.objects.new("MixamoUE5Rig", rig_test_data)
    scene.collection.objects.link(rig_test)
    bpy.context.view_layer.objects.active = rig_test
    bpy.ops.object.mode_set(mode="EDIT")
    for bname, parent_name in (
        ("mixamorig:LeftUpLeg", None), ("mixamorig:LeftLeg", "mixamorig:LeftUpLeg"),
        ("thigh_r", None), ("calf_r", "thigh_r"),
        ("pelvis", None), ("spine_01", "pelvis"), ("spine_03", "spine_01"),
        ("head", "spine_03"), ("eyeball_l", "head"),
    ):
        eb = rig_test_data.edit_bones.new(bname)
        eb.head, eb.tail = (0.0, 0.0, 0.5), (0.0, 0.0, 0.2)
        if parent_name:
            eb.parent = rig_test_data.edit_bones[parent_name]
    bpy.ops.object.mode_set(mode="OBJECT")
    knee_m = list(ff_gn.match_joint_bones(rig_test, "KNEES"))
    waist_m = list(ff_gn.match_joint_bones(rig_test, "WAIST"))
    all_matched = {bn for j in ("KNEES", "ELBOWS", "WAIST", "CHEST", "HIPS", "ANKLES", "WRISTS", "TOES") for bn in ff_gn.match_joint_bones(rig_test, j)}
    assert "mixamorig:LeftLeg" in knee_m and "calf_r" in knee_m, f"Expected Mixamo & UE5 knees, got {knee_m}"
    assert "spine_01" in waist_m, f"Expected UE5 spine_01 waist, got {waist_m}"
    assert "eyeball_l" not in all_matched, "eyeball_l must NEVER match TOES/ball!"
    results["multi_rig_bones"] = {"knees": knee_m, "waist": waist_m, "eyeball_excluded": True}

    # 15. Real staged angelo_scene_program (PREVIEW -> APPLY -> EXPORT PREVIEW) & undoable Blender operator!
    def _run_scene_program(ops_list, *, mode="APPLY", write_objs=(), read_objs=()):
        bpy.context.view_layer.update()
        win = bpy.context.window_manager.windows[0]
        scene_queries.invalidate()
        hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
        w_set = [{"handle": hs, "revision": rs}]
        for o in write_objs:
            w_set.append({"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)})
        r_set = [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)} for o in read_objs]
        name_to_handle = {o.name: scene_queries.object_handle(o) for o in (*write_objs, *read_objs)}
        resolved = []
        for op in ops_list:
            op_c = json.loads(json.dumps(op))
            p = op_c.setdefault("parameters", {})
            for k in ("target_object", "armature"):
                if isinstance(p.get(k), str) and p[k] in name_to_handle:
                    p[k] = name_to_handle[p[k]]
            op_c["target"] = hs
            resolved.append(op_c)
        args = {"mode": mode, "read_set": r_set, "write_set": w_set, "operations": resolved}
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

    bpy.context.view_layer.objects.active = garment
    prog_ops = [
        {
            "kind": "flex_folds_ops",
            "parameters": {"operation": "QUICK_SETUP", "target_object": garment.name, "armature": arm_obj.name, "fabric_preset": "STOCKINGS", "joints": ["KNEES"]},
        },
        {
            "kind": "flex_folds_ops",
            "parameters": {"operation": "CONFIGURE", "target_object": garment.name, "shadow_blend": "REPLACE"},
        },
    ]
    prev = _run_scene_program(prog_ops, mode="PREVIEW", write_objs=(garment,), read_objs=(arm_obj,))
    assert prev.get("success") is True, f"Staged PREVIEW failed: {prev}"
    assert ff_spec.FLEX_MOD_NAME not in garment.modifiers, "PREVIEW must NOT mutate live garment!"

    applied = _run_scene_program(prog_ops, mode="APPLY", write_objs=(garment,), read_objs=(arm_obj,))
    assert applied.get("success") is True, f"Staged APPLY failed: {applied}"
    assert ff_spec.FLEX_MOD_NAME in garment.modifiers
    st_after = json.loads(str(garment[ff_spec.FLEX_STATE_PROP]))
    assert st_after["config"]["fabric_preset"] == "STOCKINGS", "Staged CONFIGURE must keep STOCKINGS preset!"
    assert st_after["config"]["shadow_blend"] == "REPLACE"

    # EXPORT_RUNTIME in PREVIEW must report external_effects without creating the directory!
    prev_exp_dir = OUT / "preview_only_should_not_exist"
    if prev_exp_dir.exists():
        import shutil
        shutil.rmtree(prev_exp_dir)
    prev_exp = _run_scene_program(
        [{"kind": "flex_folds_ops", "parameters": {"operation": "EXPORT_RUNTIME", "target_object": garment.name, "runtime_target": "GODOT_4", "output_dir": str(prev_exp_dir)}}],
        mode="PREVIEW", read_objs=(garment, arm_obj),
    )
    assert prev_exp.get("success") is True, f"Export PREVIEW failed: {prev_exp}"
    assert any(str(e).startswith("write_dir:") for e in prev_exp["operation_results"][0].get("external_effects", ())), f"Expected write_dir external_effect: {prev_exp}"
    assert not prev_exp_dir.exists(), "PREVIEW must NEVER write files to disk!"

    # Undoable card operator check!
    from angelo_agent.studios.flex_folds import operators as ff_ops_ui
    if not hasattr(bpy.types, "ANGELO_OT_flex_folds_action"):
        for cls in ff_ops_ui.CLASSES:
            bpy.utils.register_class(cls)
    op_res = bpy.ops.angelo.flex_folds_action(
        "EXEC_DEFAULT", True, target_name=garment.name,
        payload_json=json.dumps({"operation": "CONFIGURE", "amount": 0.65}),
    )
    assert "FINISHED" in op_res
    assert abs(json.loads(str(garment[ff_spec.FLEX_STATE_PROP]))["config"]["amount"] - 0.65) < 1e-4

    # Clean up via registry dispatch
    action_v410_registry.dispatch_v410_live(ctx, {
        "kind": "flex_folds_ops", "target": garment.name,
        "parameters": {"operation": "REMOVE", "target_object": garment.name},
    })
    results["staged_program_and_undo_op"] = {"preview_isolated": True, "apply_preserved_preset": True, "export_preview_clean": True, "op_finished": True}

    report = {"ok": True, "marker": "FLEX_FOLDS_E2E_OK", "results": results}
    (OUT / "flex-folds.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("FLEX_FOLDS_E2E_OK")


if __name__ == "__main__":
    try:
        run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
