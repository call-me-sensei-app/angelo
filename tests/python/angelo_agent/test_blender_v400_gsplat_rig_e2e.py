# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio."""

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
from mathutils import Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-gsplat-rig-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "gsplat-rig-e2e.json"

from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    agent_catalog_readonly,
    gsplat_edit_ops as gops,
    native_programs,
    scene_queries,
    scene_settings,
    splat_mesh as smesh,
    tool_specs,
    ui,
)
from angelo_agent.studios.gsplat_rig import ops as gs_ops, sampler_math as sm  # noqa: E402
from angelo_agent.studios.gsplat_rig.spec import RIG_MODIFIER_NAME  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _build_textured_armature_mesh():
    """Build a UV-mapped mesh with high-contrast brow/freckle stripes, Shape Key & 2-bone sharp-bending elbow Armature."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 12
    scene.frame_set(1)

    bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=6, size=2.0)
    mesh_obj = bpy.context.active_object
    mesh_obj.name = "HeroArmFace"

    # Packed UV texture: left half flat skin tone, right half dense dark brow/freckle stripes
    img = bpy.data.images.new("HeroTex", width=64, height=64, alpha=True)
    px = np.zeros((64, 64, 4), dtype=np.float32)
    px[:, :, :] = [0.88, 0.72, 0.62, 1.0]
    for y in range(4, 60, 4):
        px[y:y + 2, 36:62, :3] = [0.10, 0.05, 0.03]
    img.pixels.foreach_set(px.ravel())
    img.pack()

    mat = bpy.data.materials.new("HeroMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF") or nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    mesh_obj.data.materials.append(mat)

    # Shape key expression / warp
    mesh_obj.shape_key_add(name="Basis")
    sk = mesh_obj.shape_key_add(name="SmileWarp")
    for v in sk.data:
        x, y, z = v.co
        v.co = (x, y, z + 0.25 * math.sin(y * 2.5))
    sk.value = 0.0
    sk.keyframe_insert("value", frame=1)
    sk.value = 1.0
    sk.keyframe_insert("value", frame=6)

    # 2-bone Armature bending cleanly at x=0 (simulating a sharp 135-deg elbow bend!)
    arm_data = bpy.data.armatures.new("HeroArm")
    arm_obj = bpy.data.objects.new("HeroArm", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b0 = arm_data.edit_bones.new("UpperArm")
    b0.head = (-1.0, 0.0, 0.0)
    b0.tail = (0.0, 0.0, 0.0)
    b1 = arm_data.edit_bones.new("ForeArm")
    b1.head = (0.0, 0.0, 0.0)
    b1.tail = (1.0, 0.0, 0.0)
    b1.parent = b0
    bpy.ops.object.mode_set(mode="OBJECT")

    vg0 = mesh_obj.vertex_groups.new(name="UpperArm")
    vg1 = mesh_obj.vertex_groups.new(name="ForeArm")
    for v in mesh_obj.data.vertices:
        t = max(0.0, min(1.0, (v.co.x + 0.25) / 0.5))
        if 1.0 - t > 1e-4:
            vg0.add([v.index], 1.0 - t, "REPLACE")
        if t > 1e-4:
            vg1.add([v.index], t, "REPLACE")

    arm_mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = arm_obj

    pb1 = arm_obj.pose.bones["ForeArm"]
    pb1.rotation_mode = "XYZ"
    pb1.rotation_euler = (0.0, 0.0, 0.0)
    pb1.keyframe_insert("rotation_euler", frame=1)
    pb1.rotation_euler = (0.0, math.radians(-135.0), 0.0)  # Sharp 135-deg elbow bend at frame 6!
    pb1.keyframe_insert("rotation_euler", frame=6)
    pb1.rotation_euler = (0.0, math.radians(-60.0), math.radians(35.0))
    pb1.keyframe_insert("rotation_euler", frame=12)

    scene.frame_set(1)
    bpy.context.view_layer.update()
    return scene, mesh_obj, arm_obj


def _eval_mesh_verts(mesh_obj, dg):
    ev_m = mesh_obj.evaluated_get(dg)
    tm = ev_m.to_mesh()
    try:
        arr = np.empty(len(tm.vertices) * 3, dtype=np.float32)
        tm.vertices.foreach_get("co", arr)
        return arr.reshape(-1, 3)
    finally:
        ev_m.to_mesh_clear()


def run():
    scene, mesh_obj, arm_obj = _build_textured_armature_mesh()

    # 1. Read-only INSPECT: both targeted AND scene-wide (no target_object!)
    scn_h = scene_settings.scene_handle(scene)
    win_stub = type("W", (), {"scene": scene, "view_layer": bpy.context.view_layer})()
    ro = agent_catalog_readonly.execute_read_only_program(win_stub, {
        "operations": [{"kind": "gsplat_rig_ops", "target": scn_h, "parameters": {"operation": "INSPECT", "target_object": "HeroArmFace"}}],
    })
    check("readonly_inspect_mesh", ro and ro["success"] and not ro["scene_changed"] and ro["operation_results"][0]["result"]["measured"]["has_armature"], ro)
    ro_scn = gs_ops.apply_gsplat_rig_ops(
        type("C", (), {"scene": scene, "active_object": None, "selected_objects": []})(),
        {"kind": "gsplat_rig_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}},
    )
    check("scene_wide_inspect_ok", ro_scn["ok"] and ro_scn["measured"]["scene_summary"] and len(ro_scn["measured"]["candidate_meshes"]) >= 1, ro_scn)

    # 2. MESH_TO_ANIMATED_SPLATS with UV texture sampling + adaptive clustering + live GN rig
    rec = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {
            "operation": "MESH_TO_ANIMATED_SPLATS",
            "target_object": "HeroArmFace",
            "target_splats": 3200,
            "sampling_mode": "ADAPTIVE",
            "silhouette_sharpness": 0.8,
            "deform_scale_mode": "ANISOTROPIC",
            "min_stretch": 0.45,
            "max_stretch": 2.2,
            "attach_rig": True,
            "relight": True,
        },
    })
    check("mesh_to_animated_ok", rec.get("ok") and rec["measured"]["has_uv_textures"], rec)
    sp_obj = bpy.data.objects[rec["measured"]["splat_object"]]
    check("gsplat_type_native", sp_obj.data.type == "GAUSSIAN_SPLAT" and len(sp_obj.data.points) == 3200, sp_obj.data.type)
    check("rig_modifier_present", RIG_MODIFIER_NAME in sp_obj.modifiers, list(sp_obj.modifiers.keys()))

    # Verify UV colors & adaptive clustering on textured right half vs flat left half
    pos1, base1, sc1, rot1, _ = gops._extract_cloud_arrays(sp_obj, include_sh=False)
    rgb1 = np.clip(0.5 + sm.SH_C0 * base1[:, :3], 0.0, 1.0)
    right_share = float(np.mean(pos1[:, 0] > 0.12))
    left_share = float(np.mean(pos1[:, 0] < -0.12))
    check("adaptive_clustering", right_share > left_share * 1.4, f"right={right_share:.3f} left={left_share:.3f}")
    # Flat left region should match warm skin color (~0.88, 0.72, 0.62); right region contains dark stripe splats
    left_rgb = rgb1[pos1[:, 0] < -0.2]
    right_dark = float(np.mean(rgb1[pos1[:, 0] > 0.2, 0] < 0.35))
    check("uv_texture_color_fidelity", float(np.mean(left_rgb[:, 0])) > 0.80 and right_dark > 0.25,
          f"left_r={float(np.mean(left_rgb[:, 0])):.3f} right_dark={right_dark:.3f}")

    # 3. Scrub to Frame 6 (135-degree sharp elbow bend + Shape Key) and verify exact GN vs NumPy parity!
    scene.frame_set(6)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev_sp = sp_obj.evaluated_get(dg)
    check("eval_preserves_gsplat_type", ev_sp.data.type == "GAUSSIAN_SPLAT", ev_sp.data.type)
    # SH0 cloud MUST NOT allocate 3 zero radiance:sh_0..2 attributes!
    check("sh0_cloud_no_zero_sh_bloat", "radiance:sh_0" not in ev_sp.data.attributes, list(ev_sp.data.attributes.keys()))
    gn_pos, gn_base, gn_sc, gn_rot, _ = gops._extract_cloud_arrays(ev_sp, include_sh=False)
    gn_nrm = smesh.read_attribute(ev_sp.data.attributes["normal"], 3)
    dv6 = _eval_mesh_verts(mesh_obj, dg)

    attrs = sp_obj.data.attributes
    n = len(sp_obj.data.points)
    v0 = np.empty(n, dtype=np.int32); attrs["gs_v0"].data.foreach_get("value", v0)
    v1 = np.empty(n, dtype=np.int32); attrs["gs_v1"].data.foreach_get("value", v1)
    v2 = np.empty(n, dtype=np.int32); attrs["gs_v2"].data.foreach_get("value", v2)
    ref6 = sm.evaluate_triangle_bound_splats(
        dv6, v0, v1, v2,
        smesh.read_attribute(attrs["gs_bary"], 3),
        smesh.read_attribute(attrs["gs_local_offset"], 3),
        smesh.read_attribute(attrs["gs_local_rot"], 4),
        smesh.read_attribute(attrs["gs_rest_scale"], 3),
        smesh.read_attribute(attrs["gs_rest_metric"], 3),
        smesh.read_attribute(attrs["gs_local_normal"], 3),
        deform_scale_mode="ANISOTROPIC", min_stretch=0.45, max_stretch=2.2,
    )
    pos_err = float(np.max(np.linalg.norm(gn_pos - ref6["positions"], axis=1)))
    sc_err = float(np.max(np.abs(gn_sc - ref6["scales"])))
    nrm_err = float(np.max(np.linalg.norm(gn_nrm - ref6["normals"], axis=1)))
    q_err = float(np.max(1.0 - np.clip(np.abs(np.sum(gn_rot * ref6["rotations"], axis=1)), 0.0, 1.0)))
    # Also confirm actual displacement occurred during elbow bend & stretch is clamped cleanly
    disp = float(np.max(np.linalg.norm(gn_pos - pos1, axis=1)))
    sc_ratio = gn_sc / np.maximum(sc1, 1e-7)
    check("gn_vs_numpy_elbow_parity",
          pos_err < 1e-4 and sc_err < 1e-4 and nrm_err < 1e-4 and q_err < 1e-4 and disp > 0.8,
          f"pos={pos_err:.2e} sc={sc_err:.2e} nrm={nrm_err:.2e} q={q_err:.2e} disp={disp:.3f}")
    check("elbow_stretch_clamped_finite",
          np.isfinite(gn_sc).all() and float(sc_ratio.min()) >= 0.45 - 1e-3 and float(sc_ratio.max()) <= 2.2 + 1e-3,
          f"min_ratio={float(sc_ratio.min()):.3f} max_ratio={float(sc_ratio.max()):.3f}")

    # 4. UPDATE_RIG_PARAMS (switch to RIGID + scale mult 1.5 + opacity mult 0.5)
    rec_upd = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {
            "operation": "UPDATE_RIG_PARAMS",
            "target_object": sp_obj.name,
            "deform_scale_mode": "RIGID",
            "splat_scale_mult": 1.5,
            "opacity_mult": 0.5,
        },
    })
    check("update_rig_params_ok", rec_upd.get("ok") and rec_upd["measured"]["rig_params"]["deform_scale_mode"] == "RIGID", rec_upd)
    bpy.context.view_layer.update()
    ev_u = sp_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    _pu, bu, su, _ru, _ = gops._extract_cloud_arrays(ev_u, include_sh=False)
    check("rigid_scale_and_opacity_live",
          float(np.max(np.abs(su - sc1 * 1.5))) < 1e-4 and float(np.max(np.abs(bu[:, 3] - base1[:, 3] * 0.5))) < 1e-4,
          f"sc_diff={float(np.max(np.abs(su - sc1 * 1.5))):.2e}")

    # Verify partial UPDATE_RIG_PARAMS does NOT clobber omitted fields or wipe material!
    orig_relight_mat = sp_obj.data.materials[0].name
    rec_part = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "UPDATE_RIG_PARAMS", "target_object": sp_obj.name, "opacity_mult": 0.75},
    })
    rp_part = rec_part["measured"]["rig_params"]
    check("partial_update_no_clobber",
          rec_part["ok"] and rp_part["deform_scale_mode"] == "RIGID" and abs(rp_part["splat_scale_mult"] - 1.5) < 1e-4
          and abs(rp_part["opacity_mult"] - 0.75) < 1e-4
          and len(sp_obj.data.materials) == 1 and sp_obj.data.materials[0].name == orig_relight_mat,
          f"rp={rp_part} mats={[m.name for m in sp_obj.data.materials]}")

    # Verify relight material transforms object-space normal -> world-space normal
    relight_nt = sp_obj.data.materials[0].node_tree
    vec_xfs = [n for n in relight_nt.nodes if n.type == "VECT_TRANSFORM" and n.vector_type == "NORMAL"
               and n.convert_from == "OBJECT" and n.convert_to == "WORLD"]
    check("relight_normal_world_transform", len(vec_xfs) == 1, [n.type for n in relight_nt.nodes])

    # Restore ANISOTROPIC 1.0
    gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "UPDATE_RIG_PARAMS", "target_object": sp_obj.name,
                       "deform_scale_mode": "ANISOTROPIC", "splat_scale_mult": 1.0, "opacity_mult": 1.0},
    })

    # 5. DENSITY_HEATMAP toggle on & off (restores original relight material)
    orig_mat = sp_obj.data.materials[0].name
    h_on = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops", "parameters": {"operation": "DENSITY_HEATMAP", "target_object": sp_obj.name, "enabled": True},
    })
    h_off = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops", "parameters": {"operation": "DENSITY_HEATMAP", "target_object": sp_obj.name, "enabled": False},
    })
    check("density_heatmap_roundtrip",
          h_on["ok"] and h_on["measured"]["heatmap_enabled"] and h_off["ok"] and not h_off["measured"]["heatmap_enabled"]
          and sp_obj.data.materials[0].name == orig_mat,
          f"on={h_on['measured']} off={h_off['measured']}")

    # 6. OPTIMIZE_SPLATS (50% reduction) preserves live rig and prefers high-detail splats
    opt_rec = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "OPTIMIZE_SPLATS", "target_object": sp_obj.name, "reduction_ratio": 0.5, "preserve_detail_weight": 0.85},
    })
    check("optimize_splats_ok",
          opt_rec["ok"] and opt_rec["measured"]["splats_after"] == 1600 and opt_rec["measured"]["rig_preserved"],
          opt_rec["measured"])
    opt_obj = bpy.data.objects[opt_rec["measured"]["splat_object"]]
    ev_opt = opt_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check("optimized_rig_evaluates", ev_opt.data.type == "GAUSSIAN_SPLAT" and len(ev_opt.data.points) == 1600, len(ev_opt.data.points))

    # 7. BIND_CAPTURED_SPLATS with off-surface offsets + L1 SH bands + real-time Wigner-D SH rotation!
    scene.frame_set(1)
    bpy.context.view_layer.update()
    rng = np.random.default_rng(77)
    n_cap = 250
    cap_pos = np.column_stack([np.linspace(-0.85, 0.85, n_cap), rng.uniform(-0.6, 0.6, n_cap), np.full(n_cap, 0.12)]).astype(np.float32)
    cap_base = np.tile([0.1, -0.1, 0.2, 0.92], (n_cap, 1)).astype(np.float32)
    cap_sc = np.tile([0.04, 0.04, 0.01], (n_cap, 1)).astype(np.float32)
    cap_rot = np.tile([1.0, 0.0, 0.0, 0.0], (n_cap, 1)).astype(np.float32)
    cap_sh = [rng.normal(0.0, 0.35, (n_cap, 3)).astype(np.float32) for _ in range(3)]
    cap_obj = gops._write_pointcloud_splat("CapturedAvatar", cap_pos, cap_base, cap_sc, cap_rot, sh_bands=cap_sh, scene=scene)

    b_rec = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "BIND_CAPTURED_SPLATS", "target_object": "CapturedAvatar", "source_mesh": "HeroArmFace", "rotate_sh_l1": True},
    })
    check("bind_captured_ok", b_rec["ok"] and b_rec["measured"]["sh_l1_rotation_active"], b_rec["measured"])

    scene.frame_set(12)
    bpy.context.view_layer.update()
    dg12 = bpy.context.evaluated_depsgraph_get()
    ev_cap = cap_obj.evaluated_get(dg12)
    c_pos12, _, _, _, c_sh12 = gops._extract_cloud_arrays(ev_cap, include_sh=True)
    dv12 = _eval_mesh_verts(mesh_obj, dg12)
    m_rel = np.array(cap_obj.matrix_world.inverted() @ mesh_obj.matrix_world, dtype=np.float64)
    dv12_rel = dv12 @ m_rel[:3, :3].T + m_rel[:3, 3]
    ca = cap_obj.data.attributes
    cv0 = np.empty(n_cap, dtype=np.int32); ca["gs_v0"].data.foreach_get("value", cv0)
    cv1 = np.empty(n_cap, dtype=np.int32); ca["gs_v1"].data.foreach_get("value", cv1)
    cv2 = np.empty(n_cap, dtype=np.int32); ca["gs_v2"].data.foreach_get("value", cv2)
    ref12 = sm.evaluate_triangle_bound_splats(
        dv12_rel, cv0, cv1, cv2,
        smesh.read_attribute(ca["gs_bary"], 3),
        smesh.read_attribute(ca["gs_local_offset"], 3),
        smesh.read_attribute(ca["gs_local_rot"], 4),
        smesh.read_attribute(ca["gs_rest_scale"], 3),
        smesh.read_attribute(ca["gs_rest_metric"], 3),
        smesh.read_attribute(ca["gs_local_normal"], 3),
        rest_tri_rot_inv=smesh.read_attribute(ca["gs_rest_tri_rot_inv"], 4),
        rest_sh_bands=cap_sh, rotate_sh_l1=True,
    )
    cap_pos_err = float(np.max(np.linalg.norm(c_pos12 - ref12["positions"], axis=1)))
    cap_sh_err = max(float(np.max(np.abs(c_sh12[k] - ref12["sh_l1"][k]))) for k in range(3))
    check("captured_bind_and_sh_l1_parity", cap_pos_err < 1e-4 and cap_sh_err < 1e-4,
          f"pos_err={cap_pos_err:.2e} sh_l1_err={cap_sh_err:.2e}")

    # 8. BAKE_4DGS_SEQUENCE in both SPZ_V2 and PLY + read-back verification + playhead restoration
    spz_dir = str(OUT / "seq_spz")
    ply_dir = str(OUT / "seq_ply")
    scene.frame_set(3)
    b_spz = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": opt_obj.name, "output_dir": spz_dir,
                       "export_format": "SPZ_V2", "frame_start": 1, "frame_end": 6, "frame_step": 5, "overwrite": True},
    })
    b_ply = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": opt_obj.name, "output_dir": ply_dir,
                       "export_format": "PLY", "frame_start": 1, "frame_end": 6, "frame_step": 5, "overwrite": True},
    })
    check("bake_4dgs_frame_restored", scene.frame_current == 3, scene.frame_current)
    check("bake_4dgs_spz_and_ply",
          b_spz["ok"] and b_ply["ok"] and b_spz["measured"]["frame_count"] == 2 and b_ply["measured"]["frame_count"] == 2
          and b_spz["measured"]["total_bytes"] < b_ply["measured"]["total_bytes"] * 0.45,
          f"spz_bytes={b_spz['measured']['total_bytes']} ply_bytes={b_ply['measured']['total_bytes']}")
    spz_f1 = gops.read_spz_v2(b_spz["measured"]["first_file"])
    spz_f6 = gops.read_spz_v2(b_spz["measured"]["last_file"])
    spz_motion = float(np.max(np.linalg.norm(spz_f6["positions"] - spz_f1["positions"], axis=1)))
    check("spz_4dgs_readback_motion", len(spz_f1["positions"]) == 1600 and spz_motion > 0.8, f"motion={spz_motion:.3f}")

    # 8B. Verify Blender 5.3 native C++ SPZ importer (bpy.ops.wm.spz_import) reads our SPZ v2 with exact parity!
    if hasattr(bpy.ops.wm, "spz_import"):
        before_objs = set(bpy.data.objects)
        imp_res = bpy.ops.wm.spz_import(filepath=b_spz["measured"]["first_file"])
        added_spz = [o for o in bpy.data.objects if o not in before_objs and smesh.is_splat_cloud(o)]
        check("blender_cpp_spz_import_ok", imp_res == {"FINISHED"} and len(added_spz) == 1, f"res={imp_res} added={added_spz}")
        imp_obj = added_spz[0]
        ip, ib, isc, irot, _ = gops._extract_cloud_arrays(imp_obj, include_sh=False)
        pos_diff = float(np.max(np.abs(ip - spz_f1["positions"])))
        col_diff = float(np.max(np.abs(ib[:, :3] - spz_f1["radiance_base"][:, :3])))
        sc_diff = float(np.max(np.abs(isc - spz_f1["scales"])))
        q_dot = float(np.min(np.abs(np.sum(irot * spz_f1["rotations"], axis=1))))
        check("blender_cpp_spz_roundtrip_parity",
              pos_diff < 1e-3 and col_diff < 0.03 and sc_diff < 5e-3 and q_dot > 0.99,
              f"pos={pos_diff:.2e} col={col_diff:.3f} sc={sc_diff:.2e} q_dot={q_dot:.4f}")
        bpy.data.objects.remove(imp_obj, do_unlink=True)

    # 8C. Pre-flight overwrite=False leaves zero partial files & refuses symlink trap!
    no_ov_dir = OUT / "seq_no_overwrite"
    no_ov_dir.mkdir(parents=True, exist_ok=True)
    # Plant frame 6 only; pre-flight MUST fail BEFORE writing frame 1!
    prefix_ov = "guard_test"
    (no_ov_dir / f"{prefix_ov}_0006.spz").write_bytes(b"existing")
    f1_cand = no_ov_dir / f"{prefix_ov}_0001.spz"
    if f1_cand.exists():
        f1_cand.unlink()
    refused_ov = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "BAKE_4DGS_SEQUENCE", "target_object": opt_obj.name,
                       "output_dir": str(no_ov_dir), "file_prefix": prefix_ov,
                       "frame_start": 1, "frame_end": 6, "frame_step": 5, "overwrite": False},
    })
    check("bake_4dgs_preflight_zero_partials", (not refused_ov["ok"]) and (not f1_cand.exists()), refused_ov)

    # 8D. Topology-change & deleted-source GN passthrough safety + Subsurf viewport/render warning!
    sub_mod = mesh_obj.modifiers.new("SubsurfMismatch", "SUBSURF")
    sub_mod.levels = 1
    sub_mod.render_levels = 2
    bpy.context.view_layer.update()
    insp_mm = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops", "parameters": {"operation": "INSPECT", "target_object": sp_obj.name},
    })
    # Because Subsurf changed vertex count, topology_ok is False, warning emitted, AND GN passes rest pose through!
    ev_mm = sp_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mm_pos, _, _, _, _ = gops._extract_cloud_arrays(ev_mm, include_sh=False)
    check("subsurf_topology_mismatch_guard",
          (not insp_mm["measured"]["topology_ok"]) and len(insp_mm["warnings"]) >= 1
          and float(np.max(np.linalg.norm(mm_pos - pos1, axis=1))) < 1e-4,
          f"topo_ok={insp_mm['measured']['topology_ok']} warns={insp_mm['warnings']}")
    mesh_obj.modifiers.remove(sub_mod)
    bpy.context.view_layer.update()

    # 8E. Unbound splats with max_bind_distance & prune_unbound=False stay frozen in live GN!
    scene.frame_set(1)
    bpy.context.view_layer.update()
    mix_pos = np.array([[0.5, 0.5, 0.05], [0.5, 0.5, 5.0]], dtype=np.float32)
    mix_base = np.tile([0.0, 0.0, 0.0, 0.95], (2, 1)).astype(np.float32)
    mix_sc = np.tile([0.03, 0.03, 0.01], (2, 1)).astype(np.float32)
    mix_rot = np.tile([1.0, 0.0, 0.0, 0.0], (2, 1)).astype(np.float32)
    mix_obj = gops._write_pointcloud_splat("MixBoundCloud", mix_pos, mix_base, mix_sc, mix_rot, scene=scene)
    mb_rec = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops",
        "parameters": {"operation": "BIND_CAPTURED_SPLATS", "target_object": "MixBoundCloud",
                       "source_mesh": "HeroArmFace", "max_bind_distance": 0.5, "prune_unbound": False},
    })
    scene.frame_set(6)
    bpy.context.view_layer.update()
    ev_mix = mix_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mix_p6, _, _, _, _ = gops._extract_cloud_arrays(ev_mix, include_sh=False)
    check("unbound_splat_frozen_live_gn",
          mb_rec["ok"] and mb_rec["measured"]["unbound_count"] == 1
          and float(np.linalg.norm(mix_p6[0] - mix_pos[0])) > 0.3
          and float(np.linalg.norm(mix_p6[1] - mix_pos[1])) < 1e-5,
          f"p0_disp={float(np.linalg.norm(mix_p6[0] - mix_pos[0])):.3f} p1_disp={float(np.linalg.norm(mix_p6[1] - mix_pos[1])):.2e}")
    bpy.data.objects.remove(mix_obj, do_unlink=True)

    # 8F. Live _GameDevSource card test (verifies P0-1 LiveCardContext.active_object crash is dead!)
    from angelo_agent import card_scene, game_dev_ui
    bpy.context.view_layer.objects.active = mesh_obj
    for o in bpy.context.view_layer.objects:
        o.select_set(o == mesh_obj)
    gd_src = game_dev_ui._GameDevSource(card_scene.resolve(bpy.context))
    gd_snap0 = gd_src.snapshot()
    check("gamedev_card_snapshot_uv", gd_snap0.mesh_name == "HeroArmFace" and gd_snap0.mesh_has_uv and gd_snap0.mesh_tex_count >= 1, gd_snap0)
    ok_c, _k_c, t_c, b_c = gd_src.apply("gs_mesh_to_anim", {"gs_target_splats": 400, "gs_sampling": "ADAPTIVE", "gs_attach_rig": True, "gs_relight": True})
    check("gamedev_card_live_convert_no_crash", ok_c and "400" in t_c, f"ok={ok_c} title={t_c} body={b_c}")
    gd_snap1 = gd_src.snapshot()
    check("gamedev_card_auto_selected_splat", bool(gd_snap1.splat_name) and gd_snap1.splat_has_rig, gd_snap1)
    ok_rm, _, _, _ = gd_src.apply("gs_remove", {})
    check("gamedev_card_live_remove", ok_rm, ok_rm)

    # 9. UNBIND_RIG (bake_current_pose=True), REMOVE, and upgraded angelo.mesh_to_gsplat operator
    scene.frame_set(6)
    bpy.context.view_layer.update()
    ub = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops", "parameters": {"operation": "UNBIND_RIG", "target_object": opt_obj.name, "bake_current_pose": True},
    })
    check("unbind_bakes_pose", ub["ok"] and RIG_MODIFIER_NAME not in opt_obj.modifiers, ub["measured"])
    pos_baked, _, _, _, _ = gops._extract_cloud_arrays(opt_obj, include_sh=False)
    check("unbind_kept_deformed_positions", float(np.max(np.abs(pos_baked[:, 2]))) > 0.3, float(np.max(np.abs(pos_baked[:, 2]))))

    opt_name = opt_obj.name
    rm = gs_ops.apply_gsplat_rig_ops(bpy.context, {
        "kind": "gsplat_rig_ops", "parameters": {"operation": "REMOVE", "target_object": opt_name},
    })
    check("remove_cleans_up", rm["ok"] and opt_name not in bpy.data.objects, rm["measured"])

    # Upgraded legacy operator angelo.mesh_to_gsplat
    bpy.context.view_layer.objects.active = mesh_obj
    res_op = bpy.ops.angelo.mesh_to_gsplat(target_splats=500, attach_rig=True)
    check("upgraded_mesh_to_gsplat_op", res_op == {"FINISHED"} and "HeroArmFace_3DGS" in bpy.data.objects, res_op)

    # 10. Full transactional angelo_scene_program PREVIEW -> APPLY on REAL UV-TEXTURED MESH AND EXISTING POINTCLOUD!
    def _run_program(win, args):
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
            bpy.ops.ed.undo_push(message="angelo gsplat_rig_ops commit")
            staged = job.result or staged
        bpy.context.view_layer.update()
        return staged

    bpy.context.preferences.edit.use_global_undo = True
    # Reset frame to 1 so HeroArmFace is in rest pose and test REAL UV-textured mesh in angelo_scene_program!
    scene.frame_set(1)
    bpy.context.view_layer.update()
    win = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    hero_info = scene_queries.execute(win, "angelo_scene_object", {"object": scene_queries.object_handle(mesh_obj)})
    check("uv_textured_mesh_has_exact_revision",
          hero_info.get("revision_exact") is True and bool(hero_info.get("object_revision")),
          f"limits={hero_info.get('revision_limitations')} reason={hero_info.get('uncertain_reason')}")

    # Also verify existing rigged POINTCLOUD has an EXACT object_revision!
    sp_info = scene_queries.execute(win, "angelo_scene_object", {"object": scene_queries.object_handle(sp_obj)})
    check("existing_rigged_pointcloud_exact_revision",
          sp_info.get("revision_exact") is True and bool(sp_info.get("object_revision")),
          f"limits={sp_info.get('revision_limitations')} reason={sp_info.get('uncertain_reason')}")

    bpy.ops.ed.undo_push(message="before gsplat_rig_ops program")

    def _make_prog_ops(scene_h, mesh_h):
        return [
            {
                "kind": "gsplat_rig_ops",
                "target": scene_h,
                "parameters": {
                    "operation": "MESH_TO_ANIMATED_SPLATS",
                    "target_object": mesh_h,
                    "splat_name": "ProgAnimSplat",
                    "target_splats": 600,
                    "alias": "prog_splat",
                },
            },
            {
                "kind": "gsplat_rig_ops",
                "target": scene_h,
                "parameters": {
                    "operation": "UPDATE_RIG_PARAMS",
                    "target_object": "$prog_splat",
                    "splat_scale_mult": 1.25,
                    "deform_scale_mode": "ISOTROPIC",
                },
            },
        ]

    scene_queries.invalidate()
    hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    hm, rm_rev = scene_queries.object_handle(mesh_obj), scene_queries.object_revision(win, mesh_obj)
    ha, ra_rev = scene_queries.object_handle(arm_obj), scene_queries.object_revision(win, arm_obj)
    prev_res = _run_program(
        win,
        {
            "mode": "PREVIEW",
            "read_set": [{"handle": hm, "revision": rm_rev}, {"handle": ha, "revision": ra_rev}],
            "write_set": [{"handle": hs, "revision": rs}],
            "operations": _make_prog_ops(hs, hm),
        },
    )
    check("scene_program_preview_isolated",
          prev_res.get("status") == "preview" and "ProgAnimSplat" not in bpy.data.objects,
          prev_res)

    scene_queries.invalidate()
    hs2, rs2 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    hm2, rm_rev2 = scene_queries.object_handle(mesh_obj), scene_queries.object_revision(win, mesh_obj)
    ha2, ra_rev2 = scene_queries.object_handle(arm_obj), scene_queries.object_revision(win, arm_obj)
    apply_res = _run_program(
        win,
        {
            "mode": "APPLY",
            "read_set": [{"handle": hm2, "revision": rm_rev2}, {"handle": ha2, "revision": ra_rev2}],
            "write_set": [{"handle": hs2, "revision": rs2}],
            "operations": _make_prog_ops(hs2, hm2),
        },
    )
    prog_obj = bpy.data.objects.get("ProgAnimSplat")
    check("scene_program_apply_alias_wiring",
          apply_res.get("status") == "committed" and prog_obj is not None
          and prog_obj.data.type == "GAUSSIAN_SPLAT" and RIG_MODIFIER_NAME in prog_obj.modifiers,
          apply_res)
    from angelo_agent.studios.gsplat_rig import gn_rig_builder as gn
    rp = gn.read_rig_modifier_params(prog_obj.modifiers[RIG_MODIFIER_NAME])
    check("scene_program_alias_params_applied",
          abs(float(rp["splat_scale_mult"]) - 1.25) < 1e-4 and rp["deform_scale_mode"] == "ISOTROPIC",
          rp)

    # Also run a follow-up APPLY directly on the existing rigged POINTCLOUD (sp_obj)!
    scene_queries.invalidate()
    hs3, rs3 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    hsp, rsp = scene_queries.object_handle(sp_obj), scene_queries.object_revision(win, sp_obj)
    hm3, rm3 = scene_queries.object_handle(mesh_obj), scene_queries.object_revision(win, mesh_obj)
    ha3, ra3 = scene_queries.object_handle(arm_obj), scene_queries.object_revision(win, arm_obj)
    pc_apply = _run_program(
        win,
        {
            "mode": "APPLY",
            "read_set": [{"handle": hm3, "revision": rm3}, {"handle": ha3, "revision": ra3}],
            "write_set": [{"handle": hs3, "revision": rs3}, {"handle": hsp, "revision": rsp}],
            "operations": [{
                "kind": "gsplat_rig_ops",
                "target": hs3,
                "parameters": {"operation": "UPDATE_RIG_PARAMS", "target_object": hsp, "opacity_mult": 0.85},
            }],
        },
    )
    check("scene_program_mutate_existing_pointcloud",
          pc_apply.get("status") == "committed"
          and abs(gn.read_rig_modifier_params(sp_obj.modifiers[RIG_MODIFIER_NAME])["opacity_mult"] - 0.85) < 1e-4,
          pc_apply)

    bpy.ops.ed.undo()
    bpy.ops.ed.undo()
    check("scene_program_undo_rollback", "ProgAnimSplat" not in bpy.data.objects, list(bpy.data.objects.keys()))

    REPORT.write_text(json.dumps({"success": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print("ANGELO_GSPLAT_RIG_E2E_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"success": False, "error": str(exc), "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
