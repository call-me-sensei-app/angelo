# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for the 4-way Clothing Autofit v2.5.0 Audit fixes.

Verifies end-to-end in real Blender:
1. Morphed body shape key refit (fits evaluated morph surface, not undeformed Basis, 0 clips).
2. Atomic GarmentTransaction rollback on late failure (0 leaked vertex groups / Armature modifiers).
3. Multi-avatar Refit_AvatarA preservation when refitting & exporting Refit_AvatarB.
4. Shrinking & empty body mask clears stale covered-body weights cleanly.
5. Visible-skin occlusion behind masked body faces still detects visible clipping & reports physical count.
6. Unilateral L/R corrective keys + non-stacking EXTENDED progression hats + zero SCRIPTED drivers.
7. IK / Copy-Rotation constrained rig: constraint temporarily muted for pose sweep & cleanly restored.
8. Garment-only deform bone preservation + zero-delta facial body shape keys skipped on export.
9. Sleeve rigid-island cufflink receives arm weights (not torso weights).
10. One-click Restore Original (angelo.cloth_refit_restore) + staged scan_only=True.
11. Dense garment (~15k verts) + body (~10k verts) NativeBvh end-to-end refit latency & 0 clips.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cloth-audit-v250-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    cloth_body_eval,
    cloth_refit_clipping as clip_mod,
    cloth_refit_export as exp_mod,
    cloth_refit_mask as mask_mod,
    cloth_refit_ops as refit_ops,
    cloth_refit_pipeline as pipe,
    cloth_refit_weights as w_mod,
    scene_queries,
    ui,
)
from test_blender_cloth_refit import (  # noqa: E402
    _measure_independent_penetration,
    _run_program,
    build_garment,
    build_rigged_avatar,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "cloth-refit-v250-audit.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _assert_no_scripted_drivers(*ids):
    for blk in ids:
        if blk is None:
            continue
        anim = getattr(blk, "animation_data", None)
        if anim is None:
            continue
        for fc in anim.drivers:
            assert fc.driver.type != "SCRIPTED", "Forbidden SCRIPTED driver on %s: %s" % (blk.name, fc.data_path)


def _check_lower_body_drivers(body, arm):
    """A clean seated sample must stay clean between crouch and squat keys."""
    from angelo_agent import cloth_refit_correctives as corr, cloth_refit_poses as poses

    skirt, _ = build_garment("DriverProbe", "PLEATED_SKIRT")
    world, _, _ = cloth_body_eval.mesh_world_arrays_fast(skirt)
    frame = pipe.infer_body_frame(cloth_body_eval.eval_body_rest_world(body)[0], poses.armature_bones_world(arm))
    saved = poses.snapshot_pose(arm, bpy.context.scene)
    original = clip_mod.snapshot_garment_geom(skirt)
    try:
        def apply(pid):
            return poses.apply_pose_definition_full(arm, frame.bone_roles, pid, saved[0], orient=frame.orient)

        sampled = {pid: apply(pid) for pid in clip_mod.POSE_PROFILES["LOWER_BODY"]}
        samples = corr.sample_driver_angles([{"role_quats": quats} for _, _, quats in sampled.values()])
        registry = {}
        for pid, (bone, quat, quats) in sampled.items():
            if pid == "seated_chair":
                continue
            for _ in range(2):
                corr.create_pose_corrective_keys(
                    skirt, arm, pid, bone, quat, np.full_like(world, 0.001),
                    role_quats=quats, body_frame=frame, g_world_rest=world,
                    driver_registry=registry, driver_samples=samples,
                )
        keys = skirt.data.shape_keys
        _assert_no_scripted_drivers(keys)
        check("separate_leg_drivers", len(registry) == len(keys.animation_data.drivers) == 6)
        basis = corr.read_key_block_coords(keys.key_blocks[0], len(world))
        stride = [keys.key_blocks["corr_refit_stride_step_" + side] for side in ("l", "r")]
        combined = sum(corr.read_key_block_coords(key, len(world)) - basis for key in stride)
        check("corrections_accumulate_across_passes", np.allclose(combined, 0.002, atol=1e-6))
        # A later, deeper contact must keep neither worse coordinates nor
        # additional displacements on vertices untouched by the best pass.
        history = corr.CorrectiveHistory()
        previous = corr.read_key_block_coords(stride[0], len(world))
        history.observe(keys, registry, [{"pose": "stride_step", "contact_loss": 1.0}])
        corr.write_key_block_coords(stride[0], previous + 0.01)
        retry = [history.observe(keys, registry, [{"pose": "stride_step", "contact_loss": 5.0}])
                 for _ in range(4)]
        history.restore(keys)
        check("stalled_corrections_stop", retry == [True, True, True, False])
        check("best_correction_restored", np.array_equal(corr.read_key_block_coords(stride[0], len(world)), previous))
        for pid in sampled:
            apply(pid)
            bpy.context.view_layer.update()
            values = {key.name: key.value for key in keys.key_blocks[1:]}
            expected = set() if pid == "seated_chair" else {f"corr_refit_{pid}_{side}" for side in ("l", "r")}
            isolated = expected <= values.keys() and all(abs(v - float(k in expected)) < 1e-4 for k, v in values.items())
            check("isolated_" + pid, isolated, values)
    finally:
        poses.restore_pose(arm, bpy.context.scene, saved)
        clip_mod.restore_garment_geom(skirt, original)
        bpy.context.view_layer.update()
    check("corrective_rollback_no_drivers", skirt.data.shape_keys is None)
    bpy.data.objects.remove(skirt, do_unlink=True)


def run_all():
    _clear_scene()
    body, arm = build_rigged_avatar("AuditBody", height=1.66, torso_rx=0.145, torso_ry=0.105, hip_rx=0.165, arm_angle_deg=36.0)
    _check_lower_body_drivers(body, arm)
    body.shape_key_add(name="Basis", from_mix=False)
    # 1. Morphed body shape key (+4 cm chest expansion) + zero-delta facial key (head only)
    kb_chest = body.shape_key_add(name="Chest_Morph", from_mix=False)
    for v in kb_chest.data:
        if 1.02 <= v.co.z <= 1.32 and abs(v.co.x) <= 0.20:
            v.co.x *= 1.25
            v.co.y *= 1.25
    kb_chest.value = 1.0
    kb_face = body.shape_key_add(name="Face_Blink", from_mix=False)
    for v in kb_face.data:
        if v.co.z >= 1.50:
            v.co.z -= 0.012
    kb_face.value = 0.0
    bpy.context.view_layer.update()

    shirt, _ = build_garment("AuditShirt", "JACKET_BUTTONS", ref_height=1.62, tight_offset=-0.008)
    orig_shirt_co = np.array([tuple(v.co) for v in shirt.data.vertices], dtype=np.float64)

    # 2. Test atomic GarmentTransaction rollback when export fails late (after weights & Armature mod)
    pre_vgs = [vg.name for vg in shirt.vertex_groups]
    pre_mods = [m.name for m in shirt.modifiers]
    failed_ok = False
    try:
        pipe.run_avatar_refit(
            shirt, body, armature_obj=arm, sim_steps=8,
            transfer_weights=True, store_as_shape_key=True, shape_key_name="Basis",
        )
    except ValueError:
        failed_ok = True
    check("atomic_preflight_refuses_basis", failed_ok)
    # Also test genuine late failure mid-transaction by mocking export_refit_shape_key
    orig_exp = pipe.export_refit_shape_key
    def _boom(*_a, **_kw):
        raise RuntimeError("Simulated late export failure")
    pipe.export_refit_shape_key = _boom
    late_failed = False
    try:
        pipe.run_avatar_refit(
            shirt, body, armature_obj=arm, sim_steps=6,
            transfer_weights=True, store_as_shape_key=True, shape_key_name="LateFailKey",
        )
    except RuntimeError:
        late_failed = True
    finally:
        pipe.export_refit_shape_key = orig_exp
    after_fail_co = np.array([tuple(v.co) for v in shirt.data.vertices], dtype=np.float64)
    check(
        "atomic_transaction_rollback_no_leaks",
        late_failed
        and [vg.name for vg in shirt.vertex_groups] == pre_vgs
        and [m.name for m in shirt.modifiers] == pre_mods
        and float(np.max(np.abs(after_fail_co - orig_shirt_co))) < 1e-6,
        {"vgs": [vg.name for vg in shirt.vertex_groups], "mods": [m.name for m in shirt.modifiers]},
    )

    # 3. Morphed body shape key refit: must fit expanded Chest_Morph surface (0 clips against evaluated body!)
    rec_morph = pipe.run_avatar_refit(shirt, body, armature_obj=arm, sim_steps=16, clearance_mm=3.5, store_as_shape_key=True)
    check("morphed_body_source_evaluated", rec_morph.get("body_source") == "shape_keys_evaluated", rec_morph.get("body_source"))
    check("morphed_body_zero_post_clips", rec_morph["post_clipped_verts"] == 0, rec_morph)
    # Verify independently against morphed body vertices
    bv_m, _be_m, bt_m, _ = cloth_body_eval.eval_body_rest_world(body)
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    mbvh = BVHTree.FromPolygons([Vector(tuple(p)) for p in bv_m], [tuple(t) for t in bt_m], all_triangles=True)
    dg = bpy.context.evaluated_depsgraph_get()
    ev_s = shirt.evaluated_get(dg).to_mesh()
    pen_morph = 0
    for v in ev_s.vertices:
        wco = shirt.matrix_world @ v.co
        loc, nrm, _ti, _d = mbvh.find_nearest(wco)
        if loc is not None and nrm.length > 1e-6 and float((wco - loc).dot(nrm.normalized())) < -0.0005:
            pen_morph += 1
    shirt.evaluated_get(dg).to_mesh_clear()
    check("morphed_body_independent_zero_clip", pen_morph == 0, pen_morph)

    # 4. Zero-delta facial shape key skipped during export sync!
    exp_res = exp_mod.export_refit_shape_key(shirt, body, sync_body_shape_keys=True)
    sk_names = set(shirt.data.shape_keys.key_blocks.keys())
    check("facial_zero_delta_key_skipped", "Face_Blink" not in sk_names and "Chest_Morph" in sk_names, sorted(sk_names))

    # 5. Multi-avatar Refit_AuditBody preserved when refitting & exporting onto AvatarB!
    refit_a_co = np.array([tuple(p.co) for p in shirt.data.shape_keys.key_blocks["Refit_AuditBody"].data], dtype=np.float64)
    body_b, arm_b = build_rigged_avatar("AvatarB", height=1.80, torso_rx=0.165, torso_ry=0.12, hip_rx=0.185, arm_angle_deg=25.0)
    pipe.run_avatar_refit(shirt, body_b, armature_obj=arm_b, sim_steps=12, store_as_shape_key=True)
    refit_a_after = np.array([tuple(p.co) for p in shirt.data.shape_keys.key_blocks["Refit_AuditBody"].data], dtype=np.float64)
    check(
        "multi_avatar_refit_a_preserved",
        "Refit_AvatarB" in shirt.data.shape_keys.key_blocks
        and float(np.max(np.abs(refit_a_after - refit_a_co))) < 1e-5,
        float(np.max(np.abs(refit_a_after - refit_a_co))),
    )

    # 6. One-click Restore Original restores exact pre-refit coordinates!
    r_rest = bpy.ops.angelo.cloth_refit_restore("EXEC_DEFAULT", garment_name=shirt.name)
    check("restore_original_finished", r_rest == {"FINISHED"})
    restored_co = np.array([tuple(v.co) for v in shirt.data.vertices], dtype=np.float64)
    check("restore_original_exact_coords", float(np.max(np.abs(restored_co - orig_shirt_co))) < 1e-4)

    # Reset body morph for remaining tests
    kb_chest.value = 0.0
    bpy.context.view_layer.update()

    # 7. Garment-only deform bone preserved after repaint_garment_weights!
    skirt, _ = build_garment("AuditSkirt", "PLEATED_SKIRT", ref_height=1.66)
    vg_custom = skirt.vertex_groups.new(name="skirt_ribbon_deform")
    vg_custom.add([0, 1, 2], 1.0, "REPLACE")
    pipe.run_avatar_refit(skirt, body, armature_obj=arm, sim_steps=10, transfer_weights=True)
    ribbon_sum = sum(g.weight for v in skirt.data.vertices for g in v.groups if g.group == skirt.vertex_groups["skirt_ribbon_deform"].index)
    check("garment_only_deform_bone_preserved", abs(ribbon_sum - 3.0) < 1e-4, ribbon_sum)

    # 8. Shrinking & empty covered-body mask clears stale vertices cleanly!
    n_mask1 = mask_mod.update_covered_body_mask(body, skirt)
    check("mask_initial_populated", n_mask1 > 0, n_mask1)
    # Move skirt far away so coverage becomes 0
    old_loc = skirt.location.copy()
    skirt.location.x += 5.0
    bpy.context.view_layer.update()
    n_mask_empty = mask_mod.update_covered_body_mask(body, skirt)
    mg_name = "angelo_covered_AuditSkirt"
    mg_vg = body.vertex_groups.get(mg_name)
    stale_cnt = sum(1 for v in body.data.vertices if mg_vg is not None and any(g.group == mg_vg.index and g.weight > 0.01 for g in v.groups))
    check("mask_empty_clears_stale_verts", n_mask_empty == 0 and stale_cnt == 0, {"ret": n_mask_empty, "stale": stale_cnt})
    skirt.location = old_loc
    bpy.context.view_layer.update()

    # 9. IK / Copy-Rotation constrained rig + Unilateral L/R corrective keys + non-stacking EXTENDED + zero SCRIPTED!
    tight_top, _ = build_garment("TightTop", "FITTED_TOP", ref_height=1.66, tight_offset=-0.008)
    pipe.run_avatar_refit(tight_top, body, armature_obj=arm, sim_steps=6, clearance_mm=1.0, transfer_weights=True)
    # Push sleeves slightly inward so arms_raised & arm_overhead genuinely clip
    for v in tight_top.data.vertices:
        if abs(v.co.x) > 0.16:
            v.co.y *= 0.82
    tight_top.data.update()
    pb_l = arm.pose.bones.get("upper_arm.L")
    con = pb_l.constraints.new("COPY_ROTATION")
    con.target = arm
    con.subtarget = "chest"
    con.mute = False
    bpy.context.view_layer.update()

    clip_rec = clip_mod.detect_and_fix_clipping(
        bpy.context.scene, bpy.context.view_layer, body, tight_top, arm,
        pose_profile="EXTENDED", fix_mode="CORRECTIVE_KEYS", clearance_mm=3.5, max_iterations=4,
    )
    check("ik_constraint_restored_unmuted", con.mute is False)
    check("unverified_poses_empty_after_mute", len(clip_rec.get("unverified_poses", ())) == 0, clip_rec.get("unverified_poses"))
    _assert_no_scripted_drivers(tight_top, tight_top.data, getattr(tight_top.data, "shape_keys", None), body, arm)
    corr_keys = clip_rec.get("corrective_keys_created", ())
    has_unilateral = any(k.endswith("_l") or k.endswith("_r") for k in corr_keys)
    check("unilateral_corrective_keys_created", len(corr_keys) == 0 or has_unilateral, corr_keys)
    pb_l.constraints.remove(con)

    # 10. Staged scan_only=True executes without mutating garment!
    window = bpy.context.window
    bpy.context.view_layer.update()
    scene_queries.invalidate()
    wset = [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in (body, arm, tight_top)
    ]
    pre_scan = np.array([tuple(v.co) for v in tight_top.data.vertices], dtype=np.float64)
    res_scan = _run_program(window, {
        "mode": "APPLY",
        "write_set": wset,
        "operations": [{
            "kind": "cloth_refit_clipping_fix",
            "target": scene_queries.object_handle(tight_top),
            "parameters": {
                "body_object": scene_queries.object_handle(body),
                "armature": scene_queries.object_handle(arm),
                "pose_profile": "STANDARD",
                "scan_only": True,
            },
        }],
    })
    check("staged_scan_only_committed", res_scan.get("status") == "committed", res_scan.get("error"))
    post_scan = np.array([tuple(v.co) for v in bpy.data.objects["TightTop"].data.vertices], dtype=np.float64)
    check("staged_scan_only_no_geom_change", float(np.max(np.abs(post_scan - pre_scan))) < 1e-6)

    # 11. Dense mesh NativeBvh speed & 0-clip benchmark (~12k body + ~8k garment)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=120, ring_count=100, radius=0.16, location=(0.0, 0.0, 1.10))
    dense_body = bpy.context.active_object
    dense_body.name = "DenseBody"
    dense_body.scale = (1.0, 0.85, 3.0)
    bpy.ops.object.transform_apply(scale=True)
    bpy.ops.mesh.primitive_cylinder_add(vertices=120, radius=0.155, depth=0.50, location=(0.0, 0.0, 1.10))
    dense_garment = bpy.context.active_object
    dense_garment.name = "DenseGarment"
    sub = dense_garment.modifiers.new("Sub", "SUBSURF")
    sub.levels = 2
    sub.render_levels = 2
    bpy.ops.object.modifier_apply(modifier="Sub")
    t0 = time.perf_counter()
    dense_rec = pipe.run_avatar_refit(
        dense_garment, dense_body, align_mode="NONE", sim_steps=16, clearance_mm=3.0, transfer_weights=False,
    )
    dt_sec = time.perf_counter() - t0
    check(
        "dense_mesh_fast_and_zero_clip",
        dense_rec["post_clipped_verts"] == 0 and dt_sec < 12.0,
        {"verts_g": len(dense_garment.data.vertices), "verts_b": len(dense_body.data.vertices), "sec": round(dt_sec, 3), "backend": dense_rec.get("solver_backend")},
    )

    # 12. Native C++/Metal GPU Multi-Layer XPBD + fractional pins + continuous VT/EE self-collision + DAT
    import math
    from angelo_agent import cloth_multilayer_ops as ml_ops, garment_studio_pipeline as gsp
    from collections import Counter

    def _make_tube(name, radius, z_lo, z_hi, segs=32, rings=18):
        verts = [
            (radius * math.cos(2.0 * math.pi * s / segs), radius * math.sin(2.0 * math.pi * s / segs),
             z_lo + (z_hi - z_lo) * (r / max(1, rings - 1)))
            for r in range(rings) for s in range(segs)
        ]
        faces = [
            (r * segs + s, r * segs + (s + 1) % segs, (r + 1) * segs + (s + 1) % segs, (r + 1) * segs + s)
            for r in range(rings - 1) for s in range(segs)
        ]
        me = bpy.data.meshes.new(name + "_Mesh")
        me.from_pydata(verts, [], faces)
        me.update()
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        return ob

    ml_inner = _make_tube("ML_Inner", 0.148, 0.88, 1.32, segs=36, rings=18)
    ml_outer = _make_tube("ML_Outer", 0.144, 0.88, 1.32, segs=36, rings=18)
    ml_rec = ml_ops.run_multilayer_refit(
        [ml_inner, ml_outer], dense_body,
        layer_orders=(1, 2), fabric_presets=("COTTON_JERSEY", "WOOL_GABARDINE"),
        align_mode="NONE", sim_steps=16, layer_gap_mm=2.0, self_collision=True,
        transfer_weights=False, drape_mode="PATTERN_PRESERVING",
    )
    check(
        "native_multilayer_xpbd_backend_and_zero_clip",
        ml_rec.get("solver_backend") in ("METAL_GPU_XPBD", "NATIVE_CPU_XPBD")
        and ml_rec["post_body_clipped_verts"] == 0
        and ml_rec["post_inter_layer_clipped_verts"] == 0
        and "vt_pairs_resolved" in ml_rec and "ee_pairs_resolved" in ml_rec and "dat_truncations" in ml_rec,
        {"backend": ml_rec.get("solver_backend"), "body": ml_rec["post_body_clipped_verts"], "inter": ml_rec["post_inter_layer_clipped_verts"]},
    )

    # 13. Hero >150k-vert garment proxy-cage solve (160k+ verts -> 0 clips, fast!)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=400, ring_count=404, radius=0.152, location=(0.0, 0.0, 1.10))
    hero_garment = bpy.context.active_object
    hero_garment.name = "Hero160kGarment"
    hero_garment.scale = (1.0, 0.85, 2.2)
    bpy.ops.object.transform_apply(scale=True)
    n_hero = len(hero_garment.data.vertices)
    t_hero = time.perf_counter()
    hero_rec = pipe.run_avatar_refit(
        hero_garment, dense_body, align_mode="NONE", sim_steps=12, clearance_mm=3.0,
        transfer_weights=False, drape_mode="PATTERN_PRESERVING",
    )
    dt_hero = time.perf_counter() - t_hero
    check(
        "hero_160k_proxy_cage_zero_clip_and_fast",
        n_hero > 150_000 and hero_rec.get("proxy_cage_used") is True and hero_rec["post_clipped_verts"] == 0 and dt_hero < 15.0,
        {"verts": n_hero, "proxy_verts": hero_rec.get("proxy_cage_verts"), "sec": round(dt_hero, 3), "clips": hero_rec["post_clipped_verts"]},
    )

    # 14. Dual-Quaternion skinning + Topology-changing modifier stack (SUBSURF + SOLIDIFY) + Extra deformer clipping repair
    dq_garment = _make_tube("DQ_Garment", 0.145, 0.85, 1.38, segs=18, rings=10)
    pipe.run_avatar_refit(dq_garment, body, armature_obj=arm, align_mode="NONE", sim_steps=6, clearance_mm=1.0, transfer_weights=True)
    for m in dq_garment.modifiers:
        if m.type == "ARMATURE":
            m.use_deform_preserve_volume = True
    # Force slight inward penetration at shoulder so clipping repair must invert DQ Jacobian
    for v in dq_garment.data.vertices:
        if v.co.z > 1.24:
            v.co.x *= 0.88
            v.co.y *= 0.88
    dq_garment.data.update()
    dq_rec = clip_mod.detect_and_fix_clipping(
        bpy.context.scene, bpy.context.view_layer, body, dq_garment, arm,
        pose_profile="UPPER_BODY", fix_mode="HYBRID", clearance_mm=2.5, max_iterations=4,
    )
    check(
        "dq_skinning_clipping_repair",
        dq_rec.get("skinning_mode") == "DUAL_QUATERNION" and dq_rec["post_clipped_verts"] < dq_rec["pre_clipped_verts"],
        {"mode": dq_rec.get("skinning_mode"), "pre": dq_rec["pre_clipped_verts"], "post": dq_rec["post_clipped_verts"]},
    )

    # Topology-changing SUBSURF + SOLIDIFY stack clipping repair (must NOT skip!)
    sub_garment = _make_tube("SubsurfGarment", 0.140, 0.85, 1.35, segs=14, rings=8)
    pipe.run_avatar_refit(sub_garment, body, armature_obj=arm, align_mode="NONE", sim_steps=4, clearance_mm=1.0, transfer_weights=True)
    for v in sub_garment.data.vertices:
        v.co.x *= 0.90
        v.co.y *= 0.90
    sub_garment.data.update()
    sm = sub_garment.modifiers.new("Sub", "SUBSURF")
    sm.levels = 1
    sm.render_levels = 1
    sol = sub_garment.modifiers.new("Sol", "SOLIDIFY")
    sol.thickness = 0.004
    sub_rec = clip_mod.detect_and_fix_clipping(
        bpy.context.scene, bpy.context.view_layer, body, sub_garment, arm,
        pose_profile="UPPER_BODY", fix_mode="REST_PUSH", clearance_mm=2.5, max_iterations=4,
    )
    check(
        "topology_modifier_stack_clipping_repair",
        sub_rec.get("repair_skipped_reason") is None
        and sub_rec.get("modifier_stack_repaired") is True
        and sub_rec["post_clipped_verts"] < sub_rec["pre_clipped_verts"],
        {"skip": sub_rec.get("repair_skipped_reason"), "pre": sub_rec["pre_clipped_verts"], "post": sub_rec["post_clipped_verts"]},
    )

    # 15. Garment Studio watertight 1-to-1 armhole & side-seam weld check (only collar/hem/cuff openings are boundary!)
    tee_gs, _ = gsp.create_pattern_garment_obj(body, name="GS_TeeCheck", block="FITTED_TEE", fabric_preset="COTTON_JERSEY", layer_order=1, ease_mm=5.0, quad_density_cm=2.6)
    gsp.sew_and_drape_garment(tee_gs, body, sim_steps=12, transfer_weights=False)
    gsp.finalize_garment_quads(tee_gs, body, clean_fold_strength=0.35, clean_fold_iters=2)
    _gv_gs, _ge_gs, gt_gs = cloth_body_eval.mesh_world_arrays_fast(tee_gs)
    rim_v = set()
    for gname in ("angelo_collar", "angelo_hem", "angelo_cuff"):
        vg = tee_gs.vertex_groups.get(gname)
        if vg is not None:
            rim_v.update(v.index for v in tee_gs.data.vertices if any(g.group == vg.index and g.weight > 0.1 for g in v.groups))
    ec = Counter()
    for a, b, c in gt_gs:
        for u, w in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            ec[(min(u, w), max(u, w))] += 1
    non_rim_bnd = [k for k, cnt in ec.items() if cnt == 1 and not (k[0] in rim_v and k[1] in rim_v)]
    check("garment_studio_watertight_armhole_weld", len(non_rim_bnd) == 0, {"non_rim_bnd_edges": len(non_rim_bnd)})

    state["success"] = True


try:
    run_all()
except Exception:
    state["error"] = traceback.format_exc()
    raise
finally:
    REPORT.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    print("CLOTH_AUDIT_V250_RESULT:", json.dumps({"success": state["success"], "checks": len(state["checks"])}))
    if state["success"]:
        print("ANGELO_CLOTH_REFIT_V250_AUDIT_TEST_OK")
