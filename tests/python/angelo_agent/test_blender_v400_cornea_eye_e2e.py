# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3.1 E2E, graph-rule, GNM upgrade/restore, baking & EEVEE/Cycles optical calibration test for cornea_eye_ops."""

from __future__ import annotations

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from angelo_agent import action_catalog, node_graph_rules  # noqa: E402
from angelo_agent.studios.cornea_eye import (  # noqa: E402
    nodes as eye_nodes,
    optics as eye_optics,
    ops as eye_ops,
)

FAILS = []


def check(name: str, cond: bool, detail: str = ""):
    if not cond:
        msg = f"FAIL [{name}]: {detail}"
        print(msg)
        FAILS.append(msg)
    else:
        print(f"PASS [{name}] {detail}")


def _ctx():
    return SimpleNamespace(scene=bpy.context.scene, view_layer=bpy.context.view_layer, active_object=bpy.context.active_object)


def _run(**params):
    return eye_ops.apply_cornea_eye_ops(_ctx(), {"kind": "cornea_eye_ops", "parameters": params})


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scn = bpy.context.scene
    if scn.world is None:
        w = bpy.data.worlds.new("World")
        scn.world = w
    if scn.world.node_tree is None:
        scn.world.use_nodes = True
    bg = scn.world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Strength"].default_value = 0.0
    scn.view_settings.view_transform = "Standard"
    scn.view_settings.look = "None"
    scn.view_settings.exposure = 0.0


def _render_linear_exr(engine: str, out_path: Path, size: int = 128) -> np.ndarray:
    scn = bpy.context.scene
    scn.render.engine = engine
    scn.render.resolution_x = size
    scn.render.resolution_y = size
    scn.render.resolution_percentage = 100
    scn.render.image_settings.file_format = "OPEN_EXR"
    scn.render.image_settings.color_mode = "RGBA"
    scn.render.image_settings.color_depth = "32"
    scn.render.filepath = str(out_path)
    if engine == "CYCLES":
        scn.cycles.device = "CPU"
        scn.cycles.samples = 16
        scn.cycles.use_denoising = False
        scn.cycles.seed = 17
    else:
        if hasattr(scn.eevee, "taa_render_samples"):
            scn.eevee.taa_render_samples = 16
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(out_path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape(h, w, 4).copy()
    finally:
        bpy.data.images.remove(img)


def _add_camera(loc, target, lens=85.0):
    cd = bpy.data.cameras.new("Cam")
    cd.lens = lens
    cd.clip_start = 0.005
    cd.clip_end = 50.0
    co = bpy.data.objects.new("Cam", cd)
    bpy.context.scene.collection.objects.link(co)
    co.location = Vector(loc)
    co.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = co
    return co


def _add_light(ltype, loc, target=(0, 0, 0), energy=15.0, size=0.05):
    ld = bpy.data.lights.new(f"L_{ltype}", type=ltype)
    ld.energy = energy
    if ltype == "AREA":
        ld.size = size
    elif ltype == "SPOT":
        ld.spot_size = math.radians(65.0)
        ld.spot_blend = 0.25
    lo = bpy.data.objects.new(f"L_{ltype}", ld)
    bpy.context.scene.collection.objects.link(lo)
    lo.location = Vector(loc)
    if ltype in ("SUN", "SPOT", "AREA"):
        lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return lo


def _luminance(rgb: np.ndarray) -> np.ndarray:
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def _make_synthetic_gnm_head(name="Synth_GNM_Head"):
    """Build a synthetic dual-shell skinned head mesh matching GNM vertex-group & 5-slot layout."""
    bm = bmesh.new()
    # Head proxy cube behind eyes
    bmesh.ops.create_cube(bm, size=0.14)
    for v in bm.verts:
        v.co.y += 0.12
    head_vs = set(bm.verts)

    def _add_sphere(cx, r, mat_idx):
        res = bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=r)
        verts = set(res["verts"])
        for v in verts:
            v.co.x += cx
        for f in bm.faces:
            if set(f.verts) <= verts:
                f.material_index = mat_idx
                f.smooth = True
        return verts

    l_ext = _add_sphere(0.0315, 0.012, 4)
    l_int = _add_sphere(0.0315, 0.0112, 2)
    r_ext = _add_sphere(-0.0315, 0.012, 4)
    r_int = _add_sphere(-0.0315, 0.0112, 2)

    uv0 = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp in f.loops:
            lp[uv0].uv = (0.25, 0.25)

    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()

    slot_names = ("GNM_Skin", "GNM_Sclera", "GNM_Iris", "GNM_Pupil", "GNM_Cornea")
    for sn in slot_names:
        me.materials.append(bpy.data.materials.new(sn))
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)

    # Map vertex positions to vertex groups
    vg_l = ob.vertex_groups.new(name="left_eye")
    vg_r = ob.vertex_groups.new(name="right_eye")
    vg_ext = ob.vertex_groups.new(name="eye_exteriors")
    vg_int = ob.vertex_groups.new(name="eye_interiors")
    vg_ir = ob.vertex_groups.new(name="irises")

    for v in me.vertices:
        if v.co.y > 0.015:
            continue
        is_l = v.co.x > 0.0
        cx = 0.0315 if is_l else -0.0315
        rad = math.sqrt((v.co.x - cx) ** 2 + v.co.y ** 2 + v.co.z ** 2)
        (vg_l if is_l else vg_r).add([v.index], 1.0, "REPLACE")
        if rad >= 0.0116:
            vg_ext.add([v.index], 1.0, "REPLACE")
        else:
            vg_int.add([v.index], 1.0, "REPLACE")
            if v.co.y < -0.008:
                vg_ir.add([v.index], 1.0, "REPLACE")

    # Add dummy armature modifier so detector classifies it as skinned
    arm_d = bpy.data.armatures.new(f"{name}_Arm")
    arm_o = bpy.data.objects.new(f"{name}_Arm", arm_d)
    bpy.context.scene.collection.objects.link(arm_o)
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_o
    return ob


def test_mesh_graph_upgrade_bake_and_export(tmp: Path):
    _clear_scene()
    res = _run(operation="BUILD_PAIR", preset="HUMAN_BLUE", segments=36)
    check("build_pair_ok", res["ok"], str(res.get("message", "")))
    m = res["measured"]
    eye_l = bpy.data.objects[m["eye_objects"][0]]
    eye_r = bpy.data.objects[m["eye_objects"][1]]
    check("positive_scale_both", all(c > 0.99 for c in eye_l.scale) and all(c > 0.99 for c in eye_r.scale))
    check("uv_maps_present", "AngeloEye" in eye_l.data.uv_layers and "AngeloEyeGaze" in eye_l.data.uv_layers)

    # Check UV0 inside [0, 1] and analytic normal accuracy < 0.5 deg
    uv_lay = eye_l.data.uv_layers["AngeloEye"]
    uvs = [tuple(d.uv) for d in uv_lay.data]
    check("uv_in_unit_tile", all(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0 for u, v in uvs))

    anat = eye_optics.eye_anatomy_meters()
    max_n_err = 0.0
    for lp in eye_l.data.loops:
        co = eye_l.data.vertices[lp.vertex_index].co
        theta = math.atan2(math.hypot(co.x, co.z), -co.y)
        phi = math.atan2(co.z, co.x)
        _, n_ref = eye_optics.cornea_profile_point_and_normal(theta, phi, anat)
        dot_v = max(-1.0, min(1.0, float(Vector(lp.normal).normalized().dot(Vector(n_ref)))))
        max_n_err = max(max_n_err, math.degrees(math.acos(dot_v)))
    check("analytic_normals_accurate", max_n_err < 0.5, f"max_err={max_n_err:.4f} deg")

    # Flattened material graph contract check
    mat = eye_l.data.materials[0]
    flat = eye_nodes.export_flattened_material_graph(mat)
    outs = [n for n in flat["nodes"] if n["type"] == "ShaderNodeOutputMaterial"]
    targets = {n["settings"]["target"] for n in outs}
    check("dual_targeted_outputs", len(outs) == 2 and targets == {"EEVEE", "CYCLES"}, str(targets))
    check("no_shader_to_rgb", all(n["type"] != "ShaderNodeShaderToRGB" for n in flat["nodes"]))
    # Check single-refraction v2 DAG, acos clamp, EyeLightDir mode=COMMON & no Position link
    nt = mat.node_tree
    check("single_refract_shade_dag", nt.nodes.get("CorneaRefract") is not None and nt.nodes.get("CorneaShade") is not None and nt.nodes.get("CorneaCore") is None)
    le_dir = nt.nodes.get("EyeLightDir")
    check("eye_light_dir_diffuse_mode", le_dir is not None and le_dir.mode == "DIFFUSE")
    check("acos_clamp_present", nt.nodes.get("CausticAcosClamp") is not None)
    check("no_position_links", all(
        not nd.inputs["Position"].is_linked
        for nd in nt.nodes
        if nd.bl_idname in ("ShaderNodeLightEvaluation", "ShaderNodeShadowRaycast")
    ))
    bsdf = nt.nodes.get("CorneaPrincipled")
    check("specular_ior_level_zero", bsdf is not None and abs(bsdf.inputs["Specular IOR Level"].default_value) < 1e-6)
    gaze_lay = eye_l.data.uv_layers["AngeloEyeGaze"]
    check("gaze_uv1_packed_unit_tile", all(0.0 <= d.uv[0] <= 1.0 and 0.0 <= d.uv[1] <= 1.0 for d in gaze_lay.data))

    # Run node_graph_rules lighting-link validator on flattened graph
    n_map = {n["id"]: n for n in flat["nodes"]}
    # Compute topological postorder
    adj = {nid: [] for nid in n_map}
    for lk in flat["links"]:
        if lk["from_node"] in adj and lk["to_node"] in adj:
            adj[lk["from_node"]].append(lk["to_node"])
    seen, post = set(), []

    def _dfs(u):
        seen.add(u)
        for v in adj[u]:
            if v not in seen:
                _dfs(v)
        post.append(u)

    for nid in n_map:
        if nid not in seen:
            _dfs(nid)
    try:
        node_graph_rules._validate_shader_lighting_links(n_map, flat["links"], post)
        check("node_graph_rules_lighting_valid", True)
    except Exception as exc:  # noqa: BLE001
        check("node_graph_rules_lighting_valid", False, str(exc))

    # Idempotent APPLY_MATERIAL twice -> no .001 duplicates, plus partial update preservation!
    m_before = len(bpy.data.materials)
    ng_before = len(bpy.data.node_groups)
    r_a1 = _run(operation="APPLY_MATERIAL", target_object=eye_l.name, preset="FELINE")
    r_a2 = _run(operation="APPLY_MATERIAL", target_object=eye_l.name, pupil_dilation=0.55)
    mat_p = eye_nodes.read_cornea_material_params(eye_l.data.materials[0])
    check(
        "apply_idempotent_and_preserves_preset",
        r_a1["ok"] and r_a2["ok"] and len(bpy.data.materials) == m_before and len(bpy.data.node_groups) == ng_before
        and mat_p is not None and mat_p["preset"] == "FELINE" and mat_p["pupil_shape"] == "SLIT_V"
        and abs(mat_p["pupil_dilation"] - 0.55) < 1e-4,
        str(mat_p),
    )

    # Validated schema pipeline SET_IRIS_IMAGE (explicit None nullable keys!) + portrait stamp + mirror_iris clone
    img_test = bpy.data.images.new("Synth_Portrait_Iris", width=64, height=64, alpha=False)
    img_test.pixels.foreach_set([0.2, 0.5, 0.8, 1.0] * (64 * 64))
    img_test.pack()
    img_test["angelo_iris_pupil_r"] = 0.27
    val_op = action_catalog.validate_operation(
        {"kind": "cornea_eye_ops", "target": "s:00000001", "parameters": {"operation": "SET_IRIS_IMAGE", "target_object": eye_l.name, "iris_image": img_test.name}}
    )
    r_img = eye_ops.apply_cornea_eye_ops(_ctx(), val_op)
    mat_after_img = eye_nodes.read_cornea_material_params(eye_l.data.materials[0])
    check(
        "validated_set_iris_image_preserves_stamp_and_preset",
        r_img["ok"] and abs(img_test.get("angelo_iris_pupil_r", 0.0) - 0.27) < 1e-5
        and mat_after_img["preset"] == "FELINE" and mat_after_img["pupil_shape"] == "SLIT_V",
        str(r_img.get("measured") or r_img.get("message")),
    )
    # Mirroring iris on Eye_R alone must clone the shared material so Eye_L stays un-mirrored
    r_mir = _run(operation="SET_IRIS_IMAGE", target_object=eye_r.name, iris_image=img_test.name, mirror_iris=True)
    p_l = eye_nodes.read_cornea_material_params(eye_l.data.materials[0])
    p_r = eye_nodes.read_cornea_material_params(eye_r.data.materials[0])
    check("mirror_iris_clones_shared_mat", r_mir["ok"] and eye_l.data.materials[0] != eye_r.data.materials[0] and (not p_l["mirror_iris"]) and p_r["mirror_iris"])

    # BAKE_FALLBACK (verifies BakeView, engine, bake settings restore, concave N_eff normal map & ORM wiring)
    bpy.context.scene.render.engine = "BLENDER_EEVEE"
    bpy.context.scene.render.bake.use_selected_to_active = True
    bpy.context.scene.render.bake.margin = 7
    r_bake = _run(operation="BAKE_FALLBACK", target_object=eye_l.name, bake_size=128)
    check("bake_fallback_ok", r_bake["ok"], str(r_bake.get("message", "")))
    check(
        "bake_restored_engine_and_settings",
        bpy.context.scene.render.engine == "BLENDER_EEVEE"
        and bpy.context.scene.render.bake.use_selected_to_active is True
        and bpy.context.scene.render.bake.margin == 7,
    )
    val_bv = mat.node_tree.nodes.get("BakeView")
    check("bake_restored_bake_view", val_bv is not None and abs(val_bv.outputs["Value"].default_value) < 1e-6)
    fb_alb = bpy.data.images.get(r_bake["measured"]["images"][0])
    fb_nrm = bpy.data.images.get(r_bake["measured"]["images"][1])
    fb_orm = bpy.data.images.get(r_bake["measured"]["images"][2])
    px = np.empty(128 * 128 * 4, dtype=np.float32)
    fb_alb.pixels.foreach_get(px)
    check("bake_albedo_non_black", float(px.reshape(-1, 4)[:, :3].mean()) > 0.02)
    px_n = np.empty(128 * 128 * 4, dtype=np.float32)
    fb_nrm.pixels.foreach_get(px_n)
    n_rg = px_n.reshape(128, 128, 4)[:, :, :2]
    n_dev = float(np.max(np.abs(n_rg - 0.5)))
    check("bake_normal_has_concave_neff_deviation", n_dev > 0.08, f"max_rg_dev={n_dev:.4f}")
    px_o = np.empty(128 * 128 * 4, dtype=np.float32)
    fb_orm.pixels.foreach_get(px_o)
    g_ch = px_o.reshape(-1, 4)[:, 1]
    check("bake_orm_has_iris_and_sclera_roughness", float(g_ch.max()) > 0.12 and float(g_ch.min()) < 0.09, f"min={g_ch.min():.3f} max={g_ch.max():.3f}")
    fb_mat = bpy.data.materials.get(r_bake["measured"]["fallback_material"])
    check("bake_fb_mat_orm_and_uv_wired", fb_mat is not None and any(n.bl_idname == "ShaderNodeSeparateColor" for n in fb_mat.node_tree.nodes) and any(n.bl_idname == "ShaderNodeUVMap" for n in fb_mat.node_tree.nodes))

    # BUILD_PAIR(parent_bones=True) world-space placement with bone-tail compensation
    arm_d = bpy.data.armatures.new("TestHeadArm")
    arm_o = bpy.data.objects.new("TestHeadArm", arm_d)
    bpy.context.scene.collection.objects.link(arm_o)
    bpy.context.view_layer.objects.active = arm_o
    bpy.ops.object.mode_set(mode="EDIT")
    bl = arm_d.edit_bones.new("eye.L")
    bl.head = Vector((0.0315, -0.08, 1.62))
    bl.tail = Vector((0.0315, -0.105, 1.62))
    br = arm_d.edit_bones.new("eye.R")
    br.head = Vector((-0.0315, -0.08, 1.62))
    br.tail = Vector((-0.0315, -0.105, 1.62))
    bpy.ops.object.mode_set(mode="OBJECT")
    arm_o.location = Vector((0.5, -0.2, 0.1))
    bpy.context.view_layer.update()
    r_bp = _run(operation="BUILD_PAIR", head_object=arm_o.name, parent_bones=True, name_prefix="RigEye")
    bpy.context.view_layer.update()
    el_rig = bpy.data.objects[r_bp["measured"]["eye_objects"][0]]
    exp_world_l = arm_o.matrix_world @ Vector((0.0315, -0.08, 1.62))
    pos_err = (el_rig.matrix_world.translation - exp_world_l).length
    check("build_pair_parent_bones_world_pos", r_bp["ok"] and len(r_bp["measured"]["parented_bones"]) == 2 and pos_err < 1e-4, f"err={pos_err:.6f}m")

    # EXPORT_RUNTIME + SHA-256 verification
    exp_dir = tmp / "eye_runtime"
    r_exp = _run(operation="EXPORT_RUNTIME", preset="FELINE", output_dir=str(exp_dir))
    check("export_runtime_ok", r_exp["ok"], str(r_exp.get("message", "")))
    man = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    sha_ok = all(
        hashlib.sha256((exp_dir / rel).read_bytes()).hexdigest() == meta["sha256"]
        for rel, meta in man["files"].items()
    )
    check("export_runtime_sha256_verified", sha_ok and len(man["files"]) >= 6)

    # Synthetic GNM dual-shell skinned head UPGRADE & RESTORE
    head = _make_synthetic_gnm_head()
    orig_slots = [m.name for m in head.data.materials]
    r_det = _run(operation="DETECT", head_object=head.name)
    check("gnm_detect_dual_shell", r_det["ok"] and r_det["measured"]["topology"] == "DUAL_SHELL" and r_det["measured"]["recommended_frame"] == "UV", str(r_det["measured"]))
    r_up = _run(operation="UPGRADE", head_object=head.name, preset="HUMAN_BLUE")
    check("gnm_upgrade_ok", r_up["ok"] and r_up["measured"]["frame"] == "UV", str(r_up.get("message", "")))
    check("gnm_preserves_uv0", head.data.uv_layers.active.name == "UVMap" and head.data.uv_layers[0].name == "UVMap")
    r_insp = _run(operation="INSPECT", target_object=head.name)
    check("gnm_inspect_no_drift", r_insp["ok"] and not r_insp["measured"]["has_drift"])

    # Shared mesh refusal
    dup = bpy.data.objects.new("SharedDup", head.data)
    bpy.context.scene.collection.objects.link(dup)
    r_shared = _run(operation="UPGRADE", head_object=head.name)
    check("shared_mesh_refused", (not r_shared["ok"]) and r_shared.get("code") == "SHARED_MESH")
    bpy.data.objects.remove(dup, do_unlink=True)

    # Exact RESTORE
    r_res = _run(operation="RESTORE", target_object=head.name)
    check("gnm_restore_ok", r_res["ok"] and [m.name for m in head.data.materials] == orig_slots)
    check("gnm_restore_removed_added_uvs", "AngeloEye" not in head.data.uv_layers and "AngeloEyeGaze" not in head.data.uv_layers)

    # Real Tier-1 GNM layout (Eye.L / Eye.R + 8-slot Cornea/Sclera/Iris/Pupil) + Multi-material BAKE_FALLBACK
    head_t1 = _make_synthetic_gnm_head("Real_Tier1_GNM")
    head_t1.vertex_groups.clear()
    vg_el = head_t1.vertex_groups.new(name="Eye.L")
    vg_er = head_t1.vertex_groups.new(name="Eye.R")
    for v in head_t1.data.vertices:
        if v.co.y <= 0.015:
            (vg_el if v.co.x > 0.0 else vg_er).add([v.index], 1.0, "REPLACE")
    r_t1_det = _run(operation="DETECT", head_object=head_t1.name)
    check("tier1_gnm_detected", r_t1_det["ok"] and r_t1_det["measured"].get("found") and r_t1_det["measured"]["topology"] == "DUAL_SHELL", str(r_t1_det["measured"]))
    check("detect_summary_strips_poly_indices", all("poly_indices" not in r for r in r_t1_det["measured"].get("regions", ())))
    r_t1_up = _run(operation="UPGRADE", head_object=head_t1.name, preset="HUMAN_BLUE")
    r_t1_bake = _run(operation="BAKE_FALLBACK", target_object=head_t1.name, bake_size=128)
    check("multimat_head_bake_fallback_ok", r_t1_up["ok"] and r_t1_bake["ok"], str(r_t1_bake.get("message", "")))

    # VRoid SLOT_SPLIT with Eyelash/Eyebrow exclusion & 2-island split
    bm_v = bmesh.new()
    res_l = bmesh.ops.create_uvsphere(bm_v, u_segments=14, v_segments=10, radius=0.011)
    for v in res_l["verts"]:
        v.co.x += 0.032
    res_r = bmesh.ops.create_uvsphere(bm_v, u_segments=14, v_segments=10, radius=0.011)
    for v in res_r["verts"]:
        v.co.x -= 0.032
    res_lash = bmesh.ops.create_cube(bm_v, size=0.005)
    for v in res_lash["verts"]:
        v.co.z += 0.02
    for f in bm_v.faces:
        f.material_index = 1 if set(f.verts) <= set(res_lash["verts"]) else 0
    me_v = bpy.data.meshes.new("VRoid_Mesh")
    bm_v.to_mesh(me_v)
    bm_v.free()
    me_v.materials.append(bpy.data.materials.new("F00_000_00_EyeIris_00_EYE"))
    me_v.materials.append(bpy.data.materials.new("F00_000_00_EyeEyelash_00_FACE"))
    ob_v = bpy.data.objects.new("VRoid_Face", me_v)
    bpy.context.scene.collection.objects.link(ob_v)
    r_vdet = _run(operation="DETECT", head_object=ob_v.name)
    check(
        "vroid_slot_split_excludes_eyelash_and_splits_lr",
        r_vdet["ok"] and r_vdet["measured"]["topology"] == "SLOT_SPLIT"
        and r_vdet["measured"]["target_slots"] == [0]
        and len(r_vdet["measured"]["regions"]) == 2
        and {r["side"] for r in r_vdet["measured"]["regions"]} == {"L", "R"},
        str(r_vdet["measured"]),
    )

    # 0-slot sphere UPGRADE -> UPGRADE -> RESTORE returns to 0 slots
    bm_z = bmesh.new()
    bmesh.ops.create_uvsphere(bm_z, u_segments=16, v_segments=10, radius=0.012)
    me_z = bpy.data.meshes.new("ZeroSlot_Eye_Mesh")
    bm_z.to_mesh(me_z)
    bm_z.free()
    ob_z = bpy.data.objects.new("ZeroSlot_Eye_L", me_z)
    bpy.context.scene.collection.objects.link(ob_z)
    r_z1 = _run(operation="UPGRADE", target_object=ob_z.name)
    r_z2 = _run(operation="UPGRADE", target_object=ob_z.name, preset="ANIME")
    r_zr = _run(operation="RESTORE", target_object=ob_z.name)
    check("zero_slot_double_upgrade_restore_ok", r_z1["ok"] and r_z2["ok"] and r_zr["ok"] and len(ob_z.data.materials) == 0)

    # Real gnm_head_studio(GENERATE_HEAD) Tier-2 integration test
    from angelo_agent.studios.gnm_head import ops as gnm_ops
    r_gnm_gen = gnm_ops.apply_gnm_head_studio(_ctx(), {"kind": "gnm_head_studio", "parameters": {"operation": "GENERATE_HEAD", "head_name": "Live_GNM_Head"}})
    if r_gnm_gen.get("ok"):
        r_gdet = _run(operation="DETECT", head_object="Live_GNM_Head")
        r_gup = _run(operation="UPGRADE", head_object="Live_GNM_Head", preset="HUMAN_GREEN")
        r_gres = _run(operation="RESTORE", eye_objects=r_gup.get("measured", {}).get("upgraded_objects") or [])
        check("real_gnm_head_studio_detect_upgrade_restore", r_gdet["ok"] and r_gdet["measured"].get("found") and r_gup["ok"] and r_gres["ok"], str(r_gdet.get("measured")))

    # Linked-data refusal test via real external .blend
    lib_path = tmp / "linked_eye_src.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))
    _clear_scene()
    with bpy.data.libraries.load(str(lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["Angelo_Eye_L"]
    linked_ob = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked_ob)
    r_lnk = _run(operation="APPLY_MATERIAL", target_object=linked_ob.name, preset="CANINE")
    check("linked_object_refused", (not r_lnk["ok"]) and r_lnk.get("code") == "LINKED_DATA")


def test_eevee_la_calibration_and_optical_renders(tmp: Path):
    # 1. Calibration Test #6: EEVEE LA Lambert vs Diffuse BSDF for Point, Spot, Sun & Area lights
    for ltype, lenergy in (("POINT", 20.0), ("SPOT", 25.0), ("SUN", 3.0), ("AREA", 20.0)):
        vals = {}
        for mode in ("DIFFUSE", "LA"):
            _clear_scene()
            bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0, 0, 0))
            pl = bpy.context.active_object
            mat = bpy.data.materials.new(f"Cal_{mode}")
            if mat.node_tree is None:
                mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            if mode == "DIFFUSE":
                bsdf = nt.nodes.new("ShaderNodeBsdfDiffuse")
                bsdf.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
                nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            else:
                geom = nt.nodes.new("ShaderNodeNewGeometry")
                le = nt.nodes.new("ShaderNodeLightEvaluation")
                le.mode = "DIFFUSE"
                nt.links.new(geom.outputs["Normal"], le.inputs["Normal"])
                li = nt.nodes.new("ShaderNodeLightInfo")
                sr = nt.nodes.new("ShaderNodeShadowRaycast")
                bw = nt.nodes.new("ShaderNodeRGBToBW")
                nt.links.new(sr.outputs["Color"], bw.inputs["Color"])
                m1 = nt.nodes.new("ShaderNodeMath")
                m1.operation = "MULTIPLY"
                nt.links.new(li.outputs["Power"], m1.inputs[0])
                nt.links.new(le.outputs["Factor"], m1.inputs[1])
                m2 = nt.nodes.new("ShaderNodeMath")
                m2.operation = "MULTIPLY"
                nt.links.new(m1.outputs["Value"], m2.inputs[0])
                nt.links.new(le.outputs["Mask"], m2.inputs[1])
                m3 = nt.nodes.new("ShaderNodeMath")
                m3.operation = "MULTIPLY"
                nt.links.new(m2.outputs["Value"], m3.inputs[0])
                nt.links.new(bw.outputs["Val"], m3.inputs[1])
                sc = nt.nodes.new("ShaderNodeVectorMath")
                sc.operation = "SCALE"
                nt.links.new(li.outputs["Color"], sc.inputs[0])
                nt.links.new(m3.outputs["Value"], sc.inputs["Scale"])
                la = nt.nodes.new("ShaderNodeLightAccumulation")
                la.inputs["Diffuse Color"].default_value = (0.5, 0.5, 0.5, 1.0)
                nt.links.new(sc.outputs["Vector"], la.inputs["Diffuse Light"])
                nt.links.new(la.outputs["Shader"], out.inputs["Surface"])
            pl.data.materials.append(mat)
            _add_camera((0, 0, 2.0), (0, 0, 0), lens=50.0)
            _add_light(ltype, (0.4, -0.5, 1.5), (0, 0, 0), energy=lenergy, size=0.35)
            arr = _render_linear_exr("BLENDER_EEVEE", tmp / f"cal_{ltype}_{mode}.exr", size=64)
            vals[mode] = float(_luminance(arr[24:40, 24:40, :3]).mean())
        rel_err = abs(vals["LA"] - vals["DIFFUSE"]) / max(vals["DIFFUSE"], 1e-6)
        check(f"eevee_la_cal_{ltype}", rel_err < 0.02, f"LA={vals['LA']:.5f} DIFF={vals['DIFFUSE']:.5f} err={rel_err*100:.2f}%")

    # 2. Optical Verification in BOTH EEVEE & CYCLES (world strength = 0)
    iris_means = {}
    for eng in ("BLENDER_EEVEE", "CYCLES"):
        # (a) Front-lit pupil vs mid-iris vs limbal ring + mean iris luminance
        _clear_scene()
        res = _run(operation="BUILD_PAIR", preset="HUMAN_BLUE", ipd_mm=60.0, eyeshine_strength=0.0, caustic_strength=1.4, pupil_dilation=0.35)
        eye_l = bpy.data.objects[res["measured"]["eye_objects"][0]]
        eye_r = bpy.data.objects[res["measured"]["eye_objects"][1]]
        bpy.data.objects.remove(eye_r, do_unlink=True)
        eye_l.location = Vector((0.0, 0.0, 0.0))
        _add_camera((0.0, -0.055, 0.0), (0.0, -0.010, 0.0), lens=95.0)
        _add_light("POINT", (0.018, -0.070, 0.025), (0.0, -0.010, 0.0), energy=0.06)
        arr = _render_linear_exr(eng, tmp / f"front_{eng}.exr", size=128)
        lum = _luminance(arr[..., :3])
        c = 64
        pupil_l = float(lum[c - 4:c + 4, c - 4:c + 4].mean())
        # At 5.5 cm camera (4.24 cm to cornea apex, +dome refraction), 95 mm lens (36 mm sensor):
        # pupil spans r~0..15 px, mid-iris spans r~18..26 px, dark limbal ring sits at r~40..44 px.
        yy, xx = np.mgrid[0:128, 0:128]
        rr = np.sqrt((xx - c) ** 2 + (yy - c) ** 2)
        mid_iris_l = float(lum[(rr >= 18) & (rr <= 26)].mean())
        limbal_l = float(lum[(rr >= 40) & (rr <= 44)].mean())
        iris_means[eng] = mid_iris_l
        check(f"{eng}_pupil_darker_than_iris", pupil_l < mid_iris_l * 0.35, f"pupil={pupil_l:.4f} mid={mid_iris_l:.4f}")
        check(f"{eng}_limbal_darker_than_mid", limbal_l < mid_iris_l * 0.65, f"limbal={limbal_l:.4f} mid={mid_iris_l:.4f}")

        # (b) 60 deg side light -> opposite-side iris brighter (concave cornea caustic!)
        _clear_scene()
        res = _run(operation="BUILD_PAIR", preset="HUMAN_BLUE", ipd_mm=60.0, eyeshine_strength=0.0, caustic_strength=2.2, bowl_curvature=0.85, pupil_dilation=0.28)
        eye_l = bpy.data.objects[res["measured"]["eye_objects"][0]]
        bpy.data.objects.remove(bpy.data.objects[res["measured"]["eye_objects"][1]], do_unlink=True)
        eye_l.location = Vector((0.0, 0.0, 0.0))
        _add_camera((0.0, -0.055, 0.0), (0.0, -0.010, 0.0), lens=95.0)
        # Light on +X side (60 deg to right of gaze) -> opposite (-X) iris half should be brighter!
        _add_light("POINT", (0.12, -0.07, 0.0), (0.0, -0.010, 0.0), energy=3.5)
        arr_c = _render_linear_exr(eng, tmp / f"caustic_{eng}.exr", size=128)
        lum_c = _luminance(arr_c[..., :3])
        # Camera looks +Y from -Y, so image +X (cols > 64) is world +X (near light), cols < 64 is world -X (opposite light)
        near_half = float(lum_c[(rr >= 12) & (rr <= 24) & (xx > c + 4)].mean())
        opp_half = float(lum_c[(rr >= 12) & (rr <= 24) & (xx < c - 4)].mean())
        check(f"{eng}_caustic_opposite_brighter", opp_half > near_half * 1.15, f"opp={opp_half:.4f} near={near_half:.4f}")

        # (c) Retro-reflection: co-located light vs 45 deg offset light
        _clear_scene()
        res = _run(operation="BUILD_PAIR", preset="FELINE", pupil_shape="ROUND", pupil_dilation=0.55, eyeshine_strength=2.5, eyeshine_roughness=0.14, caustic_strength=0.0)
        eye_l = bpy.data.objects[res["measured"]["eye_objects"][0]]
        bpy.data.objects.remove(bpy.data.objects[res["measured"]["eye_objects"][1]], do_unlink=True)
        eye_l.location = Vector((0.0, 0.0, 0.0))
        _add_camera((0.0, -0.055, 0.0), (0.0, -0.010, 0.0), lens=95.0)
        l_co = _add_light("POINT", (0.0, -0.055, 0.0), (0.0, -0.010, 0.0), energy=1.0)
        arr_co = _render_linear_exr(eng, tmp / f"retro_co_{eng}.exr", size=128)
        p_co = float(_luminance(arr_co[c - 6:c + 6, c - 6:c + 6, :3]).mean())
        l_co.location = Vector((0.045, -0.045, 0.0))
        arr_off = _render_linear_exr(eng, tmp / f"retro_off_{eng}.exr", size=128)
        p_off = float(_luminance(arr_off[c - 6:c + 6, c - 6:c + 6, :3]).mean())
        ratio = p_co / max(p_off, 1e-6)
        check(f"{eng}_retro_eyeshine_ratio", ratio >= 5.0, f"co={p_co:.4f} off={p_off:.4f} ratio={ratio:.2f}x")

        # (d) 85 deg grazing camera -> zero NaN/Inf in float EXR
        _clear_scene()
        res = _run(operation="BUILD_PAIR", preset="REPTILE")
        eye_l = bpy.data.objects[res["measured"]["eye_objects"][0]]
        bpy.data.objects.remove(bpy.data.objects[res["measured"]["eye_objects"][1]], do_unlink=True)
        eye_l.location = Vector((0.0, 0.0, 0.0))
        ang85 = math.radians(85.0)
        _add_camera((0.055 * math.sin(ang85), -0.055 * math.cos(ang85), 0.0), (0.0, -0.005, 0.0), lens=85.0)
        _add_light("POINT", (0.06, -0.06, 0.04), (0.0, 0.0, 0.0), energy=2.0)
        arr_g = _render_linear_exr(eng, tmp / f"grazing_{eng}.exr", size=128)
        check(f"{eng}_grazing_zero_nan_inf", bool(np.all(np.isfinite(arr_g))), f"nan={int(np.isnan(arr_g).sum())} inf={int(np.isinf(arr_g).sum())}")

    # EEVEE vs Cycles mean iris luminance parity
    par_ratio = iris_means["BLENDER_EEVEE"] / max(iris_means["CYCLES"], 1e-6)
    check("eevee_cycles_iris_parity", 0.55 <= par_ratio <= 1.80, f"EEVEE={iris_means['BLENDER_EEVEE']:.4f} CYCLES={iris_means['CYCLES']:.4f} ratio={par_ratio:.2f}")

    # UV frame mode parity + +90 deg rotated UV-frame check in BOTH EEVEE & Cycles (verifies packed UV1 + signed tangents!)
    _clear_scene()
    res_uv = _run(operation="BUILD_PAIR", preset="HUMAN_BLUE", frame="UV", eyeshine_strength=0.0, caustic_strength=1.4, pupil_dilation=0.35)
    eye_uv = bpy.data.objects[res_uv["measured"]["eye_objects"][0]]
    bpy.data.objects.remove(bpy.data.objects[res_uv["measured"]["eye_objects"][1]], do_unlink=True)
    eye_uv.location = Vector((0.0, 0.0, 0.0))
    eye_uv.rotation_euler = (0.0, 0.0, math.radians(90.0))
    # Rotate camera & light by +90 deg around Z to look directly at the rotated eye's gaze (+X)
    _add_camera((0.055, 0.0, 0.0), (0.010, 0.0, 0.0), lens=95.0)
    _add_light("POINT", (0.070, 0.018, 0.025), (0.010, 0.0, 0.0), energy=1.2)
    yy, xx = np.mgrid[0:128, 0:128]
    rr = np.sqrt((xx - 64) ** 2 + (yy - 64) ** 2)
    for eng in ("BLENDER_EEVEE", "CYCLES"):
        arr_uv = _render_linear_exr(eng, tmp / f"front_uv_rot90_{eng}.exr", size=128)
        lum_uv = _luminance(arr_uv[..., :3])
        uv_pupil = float(lum_uv[60:68, 60:68].mean())
        uv_mid = float(lum_uv[(rr >= 14) & (rr <= 22)].mean())
        check(f"{eng}_uv_frame_rot90_pupil_darker", uv_mid > 0.01 and uv_pupil < uv_mid * 0.55, f"uv_pupil={uv_pupil:.4f} uv_mid={uv_mid:.4f}")

    # Optional visual proof renders when ANGELO_CORNEA_PROOF_DIR is set (physically calibrated close-up light powers)
    proof_dir = os.environ.get("ANGELO_CORNEA_PROOF_DIR")
    if proof_dir:
        pdir = Path(proof_dir)
        pdir.mkdir(parents=True, exist_ok=True)
        for tag, eng, preset, p_extra, l_pos, l_en in (
            ("blue_side_eevee", "BLENDER_EEVEE", "HUMAN_BLUE", {"caustic_strength": 1.6, "eyeshine_strength": 0.12, "pupil_dilation": 0.30}, (0.08, -0.055, 0.02), 0.14),
            ("blue_side_cycles", "CYCLES", "HUMAN_BLUE", {"caustic_strength": 1.6, "eyeshine_strength": 0.12, "pupil_dilation": 0.30}, (0.08, -0.055, 0.02), 0.14),
            ("feline_retro_eevee", "BLENDER_EEVEE", "FELINE", {"eyeshine_strength": 0.85, "eyeshine_roughness": 0.22, "pupil_dilation": 0.32}, (0.0, -0.090, 0.005), 0.08),
            ("reptile_slit_eevee", "BLENDER_EEVEE", "REPTILE", {"eyeshine_strength": 0.50, "pupil_dilation": 0.22}, (0.07, -0.070, 0.02), 0.12),
        ):
            _clear_scene()
            scn = bpy.context.scene
            scn.view_settings.view_transform = "AgX"
            _run(operation="BUILD_PAIR", preset=preset, ipd_mm=30.0, **p_extra)
            _add_camera((0.0, -0.095, 0.006), (0.0, -0.006, 0.0), lens=85.0)
            _add_light("POINT", l_pos, (0.0, -0.006, 0.0), energy=l_en)
            _add_light("AREA", (-0.06, -0.07, 0.05), (0.0, 0.0, 0.0), energy=0.025, size=0.04)
            scn.render.engine = eng
            scn.render.resolution_x = 512
            scn.render.resolution_y = 256
            scn.render.image_settings.file_format = "PNG"
            scn.render.filepath = str(pdir / f"{tag}.png")
            if eng == "CYCLES":
                scn.cycles.device = "CPU"
                scn.cycles.samples = 32
                scn.cycles.use_denoising = True
            bpy.ops.render.render(write_still=True)

    # Dilation monotonicity & SLIT_V vertical aspect ratio > 2.5
    _clear_scene()
    res = _run(operation="BUILD_PAIR", preset="HUMAN_BLUE", eyeshine_strength=0.0, caustic_strength=1.0, pupil_dilation=0.12)
    eye_l = bpy.data.objects[res["measured"]["eye_objects"][0]]
    bpy.data.objects.remove(bpy.data.objects[res["measured"]["eye_objects"][1]], do_unlink=True)
    eye_l.location = Vector((0.0, 0.0, 0.0))
    _add_camera((0.0, -0.055, 0.0), (0.0, -0.010, 0.0), lens=95.0)
    _add_light("POINT", (0.02, -0.07, 0.02), (0.0, -0.010, 0.0), energy=0.06)
    a_small = _render_linear_exr("BLENDER_EEVEE", tmp / "dil_small.exr", size=128)
    _run(operation="APPLY_MATERIAL", target_object=eye_l.name, preset="HUMAN_BLUE", eyeshine_strength=0.0, caustic_strength=1.0, pupil_dilation=0.78)
    a_large = _render_linear_exr("BLENDER_EEVEE", tmp / "dil_large.exr", size=128)
    yy, xx = np.mgrid[0:128, 0:128]
    rr = np.sqrt((xx - 64) ** 2 + (yy - 64) ** 2)
    inner = rr <= 26
    dark_s = int(((_luminance(a_small[..., :3]) < 0.02) & inner).sum())
    dark_l = int(((_luminance(a_large[..., :3]) < 0.02) & inner).sum())
    check("pupil_dilation_monotonic", dark_s > 10 and dark_l > dark_s * 1.8, f"dark_small={dark_s} dark_large={dark_l}")

    # SLIT_V aspect ratio
    _run(operation="APPLY_MATERIAL", target_object=eye_l.name, preset="FELINE", pupil_shape="SLIT_V", pupil_dilation=0.15, eyeshine_strength=0.0)
    a_slit = _render_linear_exr("BLENDER_EEVEE", tmp / "slit_v.exr", size=128)
    slit_mask = (_luminance(a_slit[..., :3]) < 0.025) & (rr <= 28)
    ys, xs = np.where(slit_mask)
    if len(xs) > 10:
        aspect = (float(ys.max() - ys.min()) + 1.0) / max(float(xs.max() - xs.min()) + 1.0, 1.0)
    else:
        aspect = 0.0
    check("slit_v_aspect_ratio", aspect > 2.5, f"aspect={aspect:.2f}")

    # SLIT_H (GOAT) horizontal aspect ratio (width / height > 2.2)
    _run(operation="APPLY_MATERIAL", target_object=eye_l.name, preset="GOAT", pupil_shape="SLIT_H", pupil_dilation=0.16, eyeshine_strength=0.0)
    a_slit_h = _render_linear_exr("BLENDER_EEVEE", tmp / "slit_h.exr", size=128)
    slit_h_mask = (_luminance(a_slit_h[..., :3]) < 0.025) & (rr <= 28)
    yh, xh = np.where(slit_h_mask)
    aspect_h = (float(xh.max() - xh.min()) + 1.0) / max(float(yh.max() - yh.min()) + 1.0, 1.0) if len(xh) > 10 else 0.0
    check("slit_h_aspect_ratio", aspect_h > 2.2, f"aspect_h={aspect_h:.2f}")

    # EEVEE DITHERED + direct light passes + RUNTIME_PREVIEW profile smoke check (Opus item #7)
    _clear_scene()
    res_rp = _run(operation="BUILD_PAIR", preset="HUMAN_HAZEL", shader_profile="RUNTIME_PREVIEW", eyeshine_strength=0.4)
    eye_rp = bpy.data.objects[res_rp["measured"]["eye_objects"][0]]
    bpy.data.objects.remove(bpy.data.objects[res_rp["measured"]["eye_objects"][1]], do_unlink=True)
    eye_rp.location = Vector((0.0, 0.0, 0.0))
    mat_rp = eye_rp.data.materials[0]
    if hasattr(mat_rp, "surface_render_method"):
        mat_rp.surface_render_method = "DITHERED"
    vl = bpy.context.view_layer
    vl.use_pass_diffuse_direct = True
    vl.use_pass_glossy_direct = True
    _add_camera((0.0, -0.055, 0.0), (0.0, -0.010, 0.0), lens=95.0)
    _add_light("POINT", (0.015, -0.070, 0.020), (0.0, -0.010, 0.0), energy=0.08)
    for eng in ("BLENDER_EEVEE", "CYCLES"):
        arr_rp = _render_linear_exr(eng, tmp / f"runtime_preview_{eng}.exr", size=64)
        rp_lum = float(_luminance(arr_rp[18:46, 18:46, :3]).mean())
        check(f"{eng}_runtime_preview_dithered_passes", bool(np.all(np.isfinite(arr_rp))) and rp_lum > 0.01, f"lum={rp_lum:.4f}")

    # Character Studio card eyes tab bridge smoke check
    from angelo_agent.studios.cornea_eye import card_bridge
    ok, _k, title, body = card_bridge.apply_eye_card_action(
        "eye_export_runtime", bpy.context.scene, bpy.context.view_layer, eye_rp, None, {"eye_preset": "FELINE"}, lambda _m: None,
    )
    check("char_studio_card_eyes_bridge", ok, f"{title}: {body}")


def main():
    with tempfile.TemporaryDirectory(prefix="angelo_cornea_eye_e2e_") as td:
        tmp = Path(td)
        test_mesh_graph_upgrade_bake_and_export(tmp)
        test_eevee_la_calibration_and_optical_renders(tmp)
    if FAILS:
        print(f"FAILED ({len(FAILS)}):")
        for f in FAILS:
            print(" ", f)
        sys.exit(1)
    print("ANGELO_CORNEA_EYE_E2E_OK")


if __name__ == "__main__":
    main()
