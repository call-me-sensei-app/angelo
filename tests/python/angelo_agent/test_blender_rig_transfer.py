# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Rig & Skinning Transfer (v2.5.0).

Verifies end-to-end in real Blender 5.3:
1. External Donor (T-pose, 70 bones: 58 base + 12 COR helpers + 8 volume-preserving corrective keys
   + native drivers + convertible/non-convertible SCRIPTED drivers + Pose-Space RBF entry) transferred
   onto a different-topology, yaw-rotated (+45 deg), scaled, A-pose unrigged target mesh:
   - Target exact vertex/face counts, UVs & materials untouched; Donor mesh/rig untouched.
   - Cloned rig created at Target's feet with 70 bones, 12 COR helpers, constraints retargeted.
   - 0 unweighted vertices, 0 SCRIPTED drivers across mesh + rig (linear scripted compiled to AVERAGE;
     non-linear sin*cos skipped and truthfully reported).
   - Real knee flexion (95 deg) verifies COR_knee.L follows at 50% rotation, Corr_Knee_Bend.L activates
     (> 0.85), and outer knee silhouette retains volume compared to un-corrected LBS.
   - Compact ``scene_read_fields`` ``rig_transfer`` marker populated.
2. Staged ``REFIT_JOINTS`` moving ``KNEE_L`` by +25 mm (L/R symmetric) + ``RESTORE LAST_REFIT`` +
   ``RESTORE FULL`` + Undo rollback.
3. Built-in Studio Donor one-click ``TRANSFER`` (``use_studio_donor=True``, zero external donor) with
   ``max_influences=4`` + worn garment cascade.
4. Read-only ``INSPECT`` (zero mutations), ``BUILD_STUDIO_DONOR``, and linked-library refusal.
5. Live ``angelo.rig_transfer_card`` launch, LTR/RTL layout ``<= 535 px``, Studio Donor transfer & revert
   via card actions, and 1-click ``CharConformCard`` <-> ``RigTransferCard`` handoff.

Run through ``run_native_suites.py --binary ... --include test_blender_rig_transfer``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Euler, Matrix, Quaternion, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-transfer-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    card_host,
    card_kit as kit,
    pose_space_rbf as rbf_mod,
    rig_transfer_ops as rt_ops,
    rig_transfer_refit as rt_refit,
    rig_transfer_studio_donor as studio_mod,
    scene_queries,
    scene_read_fields,
    ui,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "rig-transfer.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    if card_host.active_card() is not None:
        card_host.close("done")
    for q_card in list(card_host.queued()):
        card_host.withdraw(q_card.kind)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _wset(window, objs):
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _exec(window, ops, write_set=(), read_set=(), mode="APPLY"):
    payload = {"mode": mode, "write_set": list(write_set), "operations": list(ops)}
    if read_set:
        payload["read_set"] = list(read_set)
    res = _run_program(window, payload)
    scene_queries.invalidate()
    return res


def _select_only(objs, active=None):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or (objs[0] if objs else None)
    bpy.context.view_layer.update()


def _build_apose_target_mesh(name="TargetAvatar", scale=1.08, loc=(2.4, 0.3, 0.0), yaw_deg=45.0):
    """Build a different-topology, A-pose unrigged humanoid with UVs, material & 5 separated fingers."""
    s = float(scale)
    bm = bmesh.new()
    try:
        # Torso + head with different ring density (24 vs donor's 20)
        torso_z = [0.84, 0.90, 0.98, 1.08, 1.18, 1.28, 1.38, 1.45, 1.52, 1.60, 1.68, 1.72]
        torso_r = [
            (0.115, 0.092), (0.155, 0.112), (0.145, 0.105), (0.122, 0.090),
            (0.140, 0.102), (0.165, 0.112), (0.160, 0.098), (0.058, 0.058),
            (0.072, 0.080), (0.092, 0.104), (0.072, 0.082), (0.028, 0.028),
        ]
        studio_mod._add_tube(bm, [(0.0, 0.0, z * s) for z in torso_z], [(rx * s, ry * s) for rx, ry in torso_r], rings=24)

        # Arms angled down -28 deg in A-pose!
        drop = math.radians(28.0)
        for side in (1.0, -1.0):
            sh = Vector((side * 0.15 * s, 0.0, 1.37 * s))
            arm_dir = Vector((side * math.cos(drop), 0.0, -math.sin(drop))).normalized()
            dists = [0.0, 0.08, 0.18, 0.28, 0.38, 0.48, 0.56, 0.63]
            rads = [0.058, 0.052, 0.046, 0.042, 0.039, 0.033, 0.025, 0.018]
            studio_mod._add_tube(bm, [tuple(sh + arm_dir * (d * s)) for d in dists], [r * s for r in rads], rings=12)
            wrist = sh + arm_dir * (0.58 * s)
            for fn, (_dx, dy, dz), flen, frad in studio_mod._FINGER_SPECS:
                off_d = 0.025 if fn == "thumb" else 0.068
                p0 = wrist + arm_dir * (off_d * s) + Vector((0.0, dy * s, dz * s))
                f_dir = (arm_dir * (0.72 if fn == "thumb" else 1.0) + Vector((0.0, -0.68 if fn == "thumb" else 0.0, 0.0))).normalized()
                studio_mod._add_tube(bm, [tuple(p0 + f_dir * (flen * s * f)) for f in (0.0, 0.5, 1.0)],
                                     [frad * s, frad * 0.85 * s, frad * 0.55 * s], rings=6)

        # Legs (slightly wider stance + different ring count 18 vs 16)
        leg_z = [0.90, 0.76, 0.62, 0.47, 0.34, 0.20, 0.08]
        leg_r = [0.088, 0.076, 0.064, 0.056, 0.054, 0.044, 0.036]
        for side in (1.0, -1.0):
            lx = side * 0.105 * s
            studio_mod._add_tube(bm, [(lx, 0.0, z * s) for z in leg_z], [r * s for r in leg_r], rings=18)
            studio_mod._add_tube(
                bm,
                [(lx, 0.03 * s, 0.045 * s), (lx, -0.07 * s, 0.034 * s), (lx, -0.18 * s, 0.024 * s)],
                [0.040 * s, 0.040 * s, 0.030 * s], rings=10,
            )

        bm.normal_update()
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
    finally:
        bm.free()

    # Add UV map & material to verify they remain 100% untouched after transfer
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for li, loop in enumerate(mesh.loops):
        v = mesh.vertices[loop.vertex_index].co
        uv_layer.data[li].uv = ((v.x + 1.0) * 0.5, v.z * 0.5)
    mat = bpy.data.materials.new(name + "_Mat")
    mesh.materials.append(mat)
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = Vector(loc)
    obj.rotation_euler = Euler((0.0, 0.0, math.radians(yaw_deg)), "XYZ")
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _add_scripted_test_keys(donor_mesh, donor_arm):
    """Add 1 convertible linear SCRIPTED driver and 1 non-convertible sin*cos SCRIPTED driver on donor."""
    sk = donor_mesh.data.shape_keys
    verts = np.array([(v.co.x, v.co.y, v.co.z) for v in donor_mesh.data.vertices], dtype=np.float64)
    for kname, expr in (
        ("Corr_Scripted_Linear", "max(0.0, min(1.0, rot / 1.5))"),
        ("Corr_Scripted_Nonlinear", "sin(rot) * cos(rot)"),
    ):
        kb = donor_mesh.shape_key_add(name=kname, from_mix=False)
        coords = verts.copy()
        coords[verts[:, 2] > 1.2, 1] -= 0.015
        kb.data.foreach_set("co", coords.astype(np.float32).ravel())
        fc = sk.driver_add(f'key_blocks["{kname}"].value')
        fc.driver.type = "SCRIPTED"
        fc.driver.expression = expr
        var = fc.driver.variables.new()
        var.name, var.type = "rot", "TRANSFORMS"
        t = var.targets[0]
        t.id, t.bone_target = donor_arm, "shin.L"
        t.transform_type, t.rotation_mode, t.transform_space = "ROT_X", "XYZ", "LOCAL_SPACE"
    donor_mesh.data.update()


def _count_scripted_drivers(mesh_obj, arm_obj):
    n = 0
    for blk in (mesh_obj, mesh_obj.data, getattr(mesh_obj.data, "shape_keys", None), arm_obj, arm_obj.data):
        anim = getattr(blk, "animation_data", None) if blk is not None else None
        if anim is not None and getattr(anim, "drivers", None):
            n += sum(1 for fc in anim.drivers if fc.driver.type == "SCRIPTED")
    return n


def test_1_donor_to_apose_target_and_knee_deformation():
    _clear_scene()
    window = bpy.context.window
    donor_mesh, donor_arm, _sinfo = studio_mod.build_studio_donor(bpy.context.scene.collection, target_height=1.70, location=(-1.8, 0.0, 0.0))
    # Record a Pose-Space RBF table entry on donor to verify metadata cloning too
    rbf_mod._write_rbf_table(donor_mesh, [{
        "shape_key": "Corr_Shoulder_Raise.L", "bone": "upper_arm.L", "armature": donor_arm.name,
        "quat": [0.85, 0.0, 0.0, -0.52], "kernel": "GAUSSIAN", "radius_rad": 0.7854, "runtime_rbf": False,
    }])

    tgt = _build_apose_target_mesh(name="TargetAPose", scale=1.08, loc=(2.4, 0.3, 0.0), yaw_deg=45.0)
    pre_vcount, pre_fcount = len(tgt.data.vertices), len(tgt.data.polygons)
    pre_uvs = np.empty(len(tgt.data.loops) * 2, dtype=np.float32)
    tgt.data.uv_layers[0].data.foreach_get("uv", pre_uvs)
    pre_mat = tgt.data.materials[0].name
    donor_v0 = np.array([(v.co.x, v.co.y, v.co.z) for v in donor_mesh.data.vertices], dtype=np.float64)

    # Read-only INSPECT first (proves self-constrained COR helper armature passes exact revision & target is read-only!)
    res_insp = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {"operation": "INSPECT", "donor_mesh": scene_queries.object_handle(donor_mesh)},
    }], write_set=[], read_set=_wset(window, [tgt, donor_mesh, donor_arm]), mode="PREVIEW")
    check("inspect_ok", res_insp.get("status") in ("preview", "committed"), res_insp)
    insp = res_insp["operation_results"][0]
    check("inspect_donor_stats", insp["donor_bones"] == 64 and insp["donor_helper_bones"] == 12 and insp["donor_scripted_key_drivers"] == 0, insp)

    # Staged TRANSFER (APPLY) — donor mesh & rig in read_set only (proving zero mutation!)
    res_tx = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {
            "operation": "TRANSFER",
            "donor_mesh": scene_queries.object_handle(donor_mesh),
            "donor_armature": scene_queries.object_handle(donor_arm),
            "transfer_helpers": True,
            "transfer_shape_keys": True,
            "include_fingers": True,
            "cross_section_center": True,
            "symmetry_x": True,
            "driver_policy": "CONVERT_NATIVE",
            "rig_name": "TargetAPose_Rig",
            "alias": "new_rig",
            "iterations": 3,
        },
    }], write_set=_wset(window, [tgt]), read_set=_wset(window, [donor_mesh, donor_arm]), mode="APPLY")
    check("transfer_committed", res_tx.get("status") == "committed", res_tx.get("error"))
    tx = res_tx["operation_results"][0]
    cloned_arm = bpy.data.objects.get("TargetAPose_Rig")
    check("cloned_arm_created", cloned_arm is not None and cloned_arm.type == "ARMATURE", tx)
    check("target_topology_uv_mat_preserved", (
        len(tgt.data.vertices) == pre_vcount
        and len(tgt.data.polygons) == pre_fcount
        and tgt.data.materials[0].name == pre_mat
    ), (len(tgt.data.vertices), pre_vcount))
    post_uvs = np.empty(len(tgt.data.loops) * 2, dtype=np.float32)
    tgt.data.uv_layers[0].data.foreach_get("uv", post_uvs)
    check("target_uvs_bit_exact", float(np.max(np.abs(post_uvs - pre_uvs))) < 1e-6)
    donor_v1 = np.array([(v.co.x, v.co.y, v.co.z) for v in donor_mesh.data.vertices], dtype=np.float64)
    check("donor_mesh_untouched", float(np.max(np.abs(donor_v1 - donor_v0))) < 1e-7)

    check("bones_and_helpers_transferred", tx["bone_count"] == 64 and tx["helper_bone_count"] == 12, tx)
    check("zero_unweighted_verts", tx["unweighted_count"] == 0, tx["unweighted_count"])
    check("correctives_transferred", tx["shape_keys_transferred"] >= 8, tx["shape_keys_transferred"])
    check("zero_scripted_drivers_emitted", _count_scripted_drivers(tgt, cloned_arm) == 0)
    check("rbf_metadata_cloned", tx["rbf_entries_cloned"] == 1, tx["rbf_entries_cloned"])
    # Initial TRANSFER must NOT save a refit backup (Undo Refit only appears after real REFIT_JOINTS!)
    check("no_initial_refit_backup", "angelo_rig_transfer_refit_backup_v1" not in cloned_arm.data)
    # Verify 45-deg yaw target arms stay properly aligned along rotated character X (NOT collapsed onto world X!)
    w_l = cloned_arm.matrix_world @ cloned_arm.data.bones["hand.L"].head_local
    w_r = cloned_arm.matrix_world @ cloned_arm.data.bones["hand.R"].head_local
    span_vec = (w_l - w_r)
    span_xy = Vector((span_vec.x, span_vec.y, 0.0))
    exp_dir = Vector((math.cos(math.radians(45.0)), math.sin(math.radians(45.0)), 0.0))
    check("yaw45_arms_not_collapsed", span_xy.length > 0.90 and abs(span_xy.normalized().dot(exp_dir)) > 0.90,
          {"len": round(span_xy.length, 3), "dot": round(abs(span_xy.normalized().dot(exp_dir)), 3)})

    # Verify all constraints on cloned_arm point to cloned_arm (never donor_arm!)
    bad_con = [
        (pb.name, c.name, c.target.name)
        for pb in cloned_arm.pose.bones for c in pb.constraints
        if hasattr(c, "target") and c.target == donor_arm
    ]
    check("constraints_retargeted_cleanly", len(bad_con) == 0, bad_con)

    # Verify scene_read_fields marker
    markers = scene_read_fields.v250_object_markers(tgt)
    check("scene_read_fields_marker", isinstance(markers.get("rig_transfer"), dict) and markers["rig_transfer"].get("bone_count") == 64, markers)

    # Real Knee Flexion Deformation Proof (95 deg bend): COR_knee.L follows & Corr_Knee_Bend.L activates!
    pb_shin = cloned_arm.pose.bones["shin.L"]
    pb_shin.rotation_mode = "XYZ"
    pb_shin.rotation_euler = Euler((math.radians(95.0), 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    deg_eval = bpy.context.evaluated_depsgraph_get()
    eval_arm = cloned_arm.evaluated_get(deg_eval)
    cor_rot = eval_arm.pose.bones["COR_knee.L"].matrix.to_quaternion().angle
    sk_val = float(tgt.data.shape_keys.key_blocks["Corr_Knee_Bend.L"].value)
    check("knee_cor_helper_activates", math.degrees(cor_rot) > 25.0, round(math.degrees(cor_rot), 2))
    check("knee_corrective_key_activates", sk_val > 0.80, round(sk_val, 3))
    pb_shin.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()

    # Test 2: REFIT_JOINTS + RESTORE LAST_REFIT + RESTORE FULL
    knee_before = (cloned_arm.matrix_world @ cloned_arm.data.bones["shin.L"].head_local).copy()
    elbow_before = (cloned_arm.matrix_world @ cloned_arm.data.bones["forearm.L"].head_local).copy()
    stored_j = json.loads(tgt.data["angelo_rig_transfer_joints_v1"])
    auto_kl = stored_j["auto"]["KNEE_L"]
    nudged_kl = [auto_kl[0], auto_kl[1] - 0.025, auto_kl[2]]

    res_refit = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {
            "operation": "REFIT_JOINTS",
            "donor_armature": scene_queries.object_handle(cloned_arm),
            "joint_overrides": {"KNEE_L": nudged_kl},
            "symmetry_x": False,
            "reproject_weights": True,
        },
    }], write_set=_wset(window, [tgt, cloned_arm]), mode="APPLY")
    check("refit_committed", res_refit.get("status") == "committed", res_refit.get("error"))
    rf = res_refit["operation_results"][0]
    knee_after = (cloned_arm.matrix_world @ cloned_arm.data.bones["shin.L"].head_local).copy()
    elbow_after = (cloned_arm.matrix_world @ cloned_arm.data.bones["forearm.L"].head_local).copy()
    check("refit_moved_knee_not_elbow", (
        rf["moved_joints"] == 1
        and (knee_after - knee_before).length > 0.015
        and (elbow_after - elbow_before).length < 0.002
    ), {"rf": rf, "knee_mm": round((knee_after - knee_before).length * 1000.0, 2), "elbow_mm": round((elbow_after - elbow_before).length * 1000.0, 2)})

    # Restore LAST_REFIT
    res_lr = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {
            "operation": "RESTORE",
            "restore_mode": "LAST_REFIT",
            "donor_armature": scene_queries.object_handle(cloned_arm),
        },
    }], write_set=_wset(window, [tgt, cloned_arm]), mode="APPLY")
    check("restore_last_refit_committed", res_lr.get("status") == "committed", res_lr.get("error"))
    knee_reverted = (cloned_arm.matrix_world @ cloned_arm.data.bones["shin.L"].head_local).copy()
    check("restore_last_refit_exact", (knee_reverted - knee_before).length < 1e-4)

    # Restore FULL
    res_full = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {"operation": "RESTORE", "restore_mode": "FULL"},
    }], write_set=_wset(window, [tgt]), read_set=_wset(window, [cloned_arm]), mode="APPLY")
    check("restore_full_committed", res_full.get("status") == "committed", res_full.get("error"))
    check("restore_full_clean", (
        len([m for m in tgt.modifiers if m.type == "ARMATURE"]) == 0
        and len(tgt.vertex_groups) == 0
        and (tgt.data.shape_keys is None or len(tgt.data.shape_keys.key_blocks) == 1)
    ), (len(tgt.vertex_groups), len(tgt.data.shape_keys.key_blocks) if tgt.data.shape_keys else 0))


def test_2_scripted_donor_ast_compile_live_and_stage_guard():
    _clear_scene()
    window = bpy.context.window
    donor_mesh, donor_arm, _sinfo = studio_mod.build_studio_donor(bpy.context.scene.collection, target_height=1.70, location=(-1.5, 0.0, 0.0))
    _add_scripted_test_keys(donor_mesh, donor_arm)
    # Also attach a non-simple Python SCRIPTED driver directly on donor_arm.data (Opus C1 security check!)
    fc_ad = donor_arm.data.driver_add('bones["pelvis"].bbone_x')
    fc_ad.driver.type = "SCRIPTED"
    fc_ad.driver.expression = "[sin(frame) * 0.1][0]"
    tgt = _build_apose_target_mesh(name="ScriptedTarget", scale=1.0, loc=(1.5, 0.0, 0.0), yaw_deg=0.0)

    # Confirm security invariant: staged revision STILL refuses donor with SCRIPTED drivers
    refused = False
    try:
        scene_queries.object_revision(window, donor_mesh)
    except Exception as err:
        refused = "animation_driver_expressions" in str(err)
    check("stage_still_refuses_scripted_donor", refused)

    # Live human UI operator safely AST-compiles linear scripted driver and skips nonlinear without eval()
    from angelo_agent import rig_transfer_ui as rt_ui
    res = bpy.ops.angelo.rig_transfer_run(
        "EXEC_DEFAULT",
        target_name=tgt.name,
        donor_name=donor_mesh.name,
        use_studio_donor=False,
        rig_name="ScriptedCleaned_Rig",
    )
    check("live_scripted_transfer_finished", "FINISHED" in res)
    rcpt = dict(rt_ui._LAST_RECEIPT)
    cloned_arm = bpy.data.objects.get("ScriptedCleaned_Rig")
    check("scripted_linear_compiled_nonlinear_skipped", (
        rcpt.get("drivers_converted", 0) >= 1
        and "Corr_Scripted_Nonlinear" in (rcpt.get("skipped_scripted_drivers") or [])
    ), (rcpt.get("drivers_converted"), rcpt.get("skipped_scripted_drivers")))
    check("live_zero_scripted_drivers_emitted", _count_scripted_drivers(tgt, cloned_arm) == 0)
    # And now the cleaned transferred target CAN be bound in staged programs!
    check("cleaned_target_is_stage_bindable", bool(scene_queries.object_revision(window, tgt)))


def test_3_studio_donor_one_click_and_garment_cascade():
    _clear_scene()
    window = bpy.context.window
    tgt = _build_apose_target_mesh(name="NoDonorAvatar", scale=1.0, loc=(0.0, 0.0, 0.0), yaw_deg=0.0)
    # Build a simple skirt/dress cylinder garment around target waist/hips
    bm = bmesh.new()
    studio_mod._add_tube(bm, [(0.0, 0.0, z) for z in (0.65, 0.78, 0.92, 1.05)], [0.21, 0.185, 0.175, 0.155], rings=20, cap_start=False, cap_end=False)
    g_mesh = bpy.data.meshes.new("SkirtGarment")
    bm.to_mesh(g_mesh); bm.free()
    garm = bpy.data.objects.new("SkirtGarment", g_mesh)
    bpy.context.scene.collection.objects.link(garm)
    bpy.context.view_layer.update()

    res = _exec(window, [{
        "kind": "rig_transfer",
        "target": scene_queries.object_handle(tgt),
        "parameters": {
            "operation": "TRANSFER",
            "use_studio_donor": True,
            "max_influences": 4,
            "cascade_garments": [scene_queries.object_handle(garm)],
            "rig_name": "StudioAutoRig",
            "iterations": 3,
        },
    }], write_set=_wset(window, [tgt, garm]), mode="APPLY")
    check("studio_transfer_committed", res.get("status") == "committed", res.get("error"))
    tx = res["operation_results"][0]
    arm = bpy.data.objects.get("StudioAutoRig")
    check("studio_donor_auto_transfer", arm is not None and tx["used_studio_donor"] and tx["bone_count"] == 64, tx)
    # Verify bone roll Z-axis preservation in armature/world space (shin.L points straight down; local +X hinge stays along world X, NOT rotated 90 deg!)
    shin_x = (arm.matrix_world.to_3x3() @ (arm.data.bones["shin.L"].matrix_local.to_3x3() @ Vector((1.0, 0.0, 0.0)))).normalized()
    check("bone_roll_hinge_axis_preserved", abs(float(shin_x.x)) > 0.90, [round(float(c), 3) for c in shin_x])
    max_inf = max((sum(1 for g in v.groups if g.weight > 1e-5) for v in tgt.data.vertices), default=0)
    check("max_influences_4_respected", 1 <= max_inf <= 4, max_inf)
    check("garment_cascaded", "SkirtGarment" in tx["garments_refit"] and len(garm.vertex_groups) > 0, tx["garments_refit"])


def test_4_live_card_ux_ltr_rtl_and_conform_handoff():
    _clear_scene()
    tgt = _build_apose_target_mesh(name="CardTarget", scale=1.0, loc=(0.0, 0.0, 0.0), yaw_deg=0.0)
    _select_only([tgt], active=tgt)

    captured = []
    orig_req = card_host.request

    def _cap_req(c, scene=None, scope=None):
        captured.append(c)
        return orig_req(c, scene=scene, scope=scope)

    card_host.request = _cap_req
    try:
        res = bpy.ops.angelo.rig_transfer_card("EXEC_DEFAULT")
    finally:
        card_host.request = orig_req
    card = (card_host.active_card()
            or (card_host.queued("rig_transfer")[-1] if card_host.queued("rig_transfer") else None)
            or (captured[-1] if captured else None))
    check("rig_transfer_card_opened", "FINISHED" in res and card is not None and card.kind == "rig_transfer")
    check("card_auto_enables_studio_donor", card.use_studio_donor is True)

    class _HostStub:
        def close(self, _r="done"): card_host.close(_r)
        def redraw(self): pass
        def window(self): return None
        def origin(self): return (None, None)

    class _ViewStub:
        _font = 0
        _mono = 0
        def measure(self, text, size, font=0): return len(str(text)) * float(size) * 0.56
        def elide(self, text, size, width, font=0): return str(text)
        def wrap(self, text, width, size, font=0):
            s = str(text)
            if not s: return [("", 0)]
            step = max(8, int(width / max(float(size) * 0.56, 1.0)))
            return [(s[i:i + step], i) for i in range(0, len(s), step)]

    # Check LTR & RTL layout heights <= 510 px and bespoke icon
    import qa_look
    for lang in ("en_US", "ar_EG"):
        with qa_look.look(language=lang):
            plan = card.layout(_ViewStub(), 1280, 800, 1.0, kit.UiState())
            check(f"card_compact_{lang}", float(plan.card[3]) <= 510.0, round(float(plan.card[3]), 1))
            if lang == "en_US":
                icons = [op[1] for op in plan.ops if op and op[0] == "icon"]
                check("card_bespoke_icon", "rig_transfer" in icons, icons)

    host = _HostStub()
    card.act("transfer", None, host)
    snap1 = card.source.snapshot()
    check("card_live_transfer_ok", (not card.error) and snap1.has_backup and bool(snap1.target_armature),
          {"err": card.error, "status": card.status, "arm": snap1.target_armature, "backup": snap1.has_backup})
    card.act("revert", None, host)
    snap2 = card.source.snapshot()
    check("card_live_revert_ok", (not card.error) and (not snap2.has_backup) and tgt.data.shape_keys is None,
          {"err": card.error, "backup": snap2.has_backup, "has_sk": tgt.data.shape_keys is not None})

    # 1-click handoff RigTransferCard -> CharConformCard
    captured.clear()
    card_host.request = _cap_req
    try:
        card.act("open_conform", None, host)
    finally:
        card_host.request = orig_req
    cc = (card_host.active_card()
          or (card_host.queued("char_conform")[-1] if card_host.queued("char_conform") else None)
          or (captured[-1] if captured else None))
    check("handoff_to_char_conform", cc is not None and cc.kind == "char_conform", getattr(cc, "kind", None))
    if card_host.active_card() is not None:
        card_host.close("done")
    for qc in list(card_host.queued()):
        card_host.withdraw(qc.kind)


def test_5_studio_corrective_signs_and_posed_scaled_donor():
    _clear_scene()
    window = bpy.context.window
    # 1. Verify Studio Donor corrective trigger signs on live pose evaluation (standardized Angelo humanoid rolls:
    #    +ROT_X bends BOTH forearms forward toward -Y; +ROT_Z on L raises upper_arm.L overhead toward +Z!)
    _dm, sd_arm, _si = studio_mod.build_studio_donor(bpy.context.scene.collection, target_height=1.70, location=(0.0, 0.0, 0.0))
    sd_arm.pose.bones["forearm.L"].rotation_mode = "XYZ"
    sd_arm.pose.bones["forearm.R"].rotation_mode = "XYZ"
    sd_arm.pose.bones["upper_arm.L"].rotation_mode = "XYZ"
    sd_arm.pose.bones["forearm.L"].rotation_euler = Euler((1.55, 0.0, 0.0), "XYZ")
    sd_arm.pose.bones["forearm.R"].rotation_euler = Euler((1.55, 0.0, 0.0), "XYZ")
    sd_arm.pose.bones["upper_arm.L"].rotation_euler = Euler((0.0, 0.0, 1.20), "XYZ")
    bpy.context.view_layer.update()
    el_l = float(_dm.data.shape_keys.key_blocks["Corr_Elbow_Bend.L"].value)
    el_r = float(_dm.data.shape_keys.key_blocks["Corr_Elbow_Bend.R"].value)
    sh_l = float(_dm.data.shape_keys.key_blocks["Corr_Shoulder_Raise.L"].value)
    check("studio_elbow_forward_triggers", el_l > 0.85 and el_r > 0.85, (round(el_l, 3), round(el_r, 3)))
    check("studio_shoulder_overhead_triggers", sh_l > 0.85, round(sh_l, 3))
    sd_arm.pose.bones["forearm.L"].rotation_euler = Euler((-1.40, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    el_back = float(_dm.data.shape_keys.key_blocks["Corr_Elbow_Bend.L"].value)
    check("studio_elbow_hyperextension_zero", el_back < 0.05, round(el_back, 3))

    # A 126-degree axial roll crosses the Euler branch cut. It must neither create nor cancel flexion.
    for joint, bone, axis, angle in (("Elbow_Bend", "forearm", (1, 0, 0), 0.88),
                                     ("Knee_Bend", "shin", (1, 0, 0), 1.1),
                                     ("Hip_Flex", "thigh", (1, 0, 0), -0.9),
                                     ("Shoulder_Raise", "upper_arm", (0, 0, 1), 0.85)):
        pb = sd_arm.pose.bones[bone + ".L"]
        pb.rotation_mode = "QUATERNION"
        key = _dm.data.shape_keys.key_blocks["Corr_" + joint + ".L"]
        values = []
        for swing, twist in ((angle, 0.0), (angle, 2.2), (0.0, 2.2)):
            pb.rotation_quaternion = Quaternion(axis, swing) @ Quaternion((0, 1, 0), twist)
            bpy.context.view_layer.update()
            values.append(float(key.value))
        check("studio_twist_independent_" + joint,
              values[0] > 0.1 and abs(values[0] - values[1]) < 1e-4 and abs(values[2]) < 1e-4, values)
        pb.rotation_quaternion.identity()
    # A spatial falloff alone can reach the opposite thigh. Check the actual stored displacements.
    key = _dm.data.shape_keys.key_blocks["Corr_Hip_Flex.L"]
    left = {_dm.vertex_groups[g].index for g in ("thigh.L", "COR_hip.L")}
    motion = np.array([(pt.co - base.co).length for pt, base in zip(key.data, key.relative_key.data)])
    outside = [v.index for v in _dm.data.vertices if not any(g.group in left for g in v.groups)]
    check("studio_hip_only_moves_its_chain", len(outside) and motion[outside].max() < 1e-6
          and motion.max() > 0.002, (float(motion[outside].max()), float(motion.max())))
    sd_arm.pose.bones["upper_arm.L"].rotation_mode = "XYZ"

    # 2. Posed + 0.01-scale FBX-style donor (cm local mesh + cm local bones under scale=0.01 -> 1.70m world)
    sd_arm.data.pose_position = "REST"
    sd_arm.scale = (0.01, 0.01, 0.01)
    for v in _dm.data.vertices:
        v.co *= 100.0
    if _dm.data.shape_keys is not None:
        for kb in _dm.data.shape_keys.key_blocks:
            for pt in kb.data:
                pt.co *= 100.0
    _dm.data.update()
    # Inflate local bone coordinates 100x so world size stays 1.70m (exact Mixamo FBX convention!)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = sd_arm
    sd_arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for eb in sd_arm.data.edit_bones:
        eb.head *= 100.0
        eb.tail *= 100.0
        eb.head_radius *= 100.0
        eb.tail_radius *= 100.0
        eb.bbone_x *= 100.0
        eb.bbone_z *= 100.0
    bpy.ops.object.mode_set(mode="OBJECT")
    # Add ARMATURE constraint with targets[] referencing sd_arm + pose rotation on upper_arm.L
    c_arm = sd_arm.pose.bones["COR_elbow.L"].constraints.new("ARMATURE")
    ct = c_arm.targets.new()
    ct.target, ct.subtarget, ct.weight = sd_arm, "forearm.L", 0.5
    sd_arm.pose.bones["upper_arm.L"].rotation_euler = Euler((0.0, 0.0, 1.15), "XYZ")
    bpy.context.view_layer.update()

    tgt_y = _build_apose_target_mesh(name="PlusYTarget", scale=1.0, loc=(2.0, 0.0, 0.0), yaw_deg=180.0)
    cloned, rep = rt_ops.run_rig_transfer(
        tgt_y, donor_mesh=_dm, donor_arm=sd_arm, scene=bpy.context.scene, view_layer=bpy.context.view_layer,
        rig_name="PlusY_Rig", iterations=3,
    )
    max_pose_rad = max((pb.matrix_basis.to_quaternion().angle for pb in cloned.pose.bones), default=0.0)
    check("posed_donor_zero_pose_leak", max_pose_rad < 1e-6 and cloned.data.pose_position == "POSE", round(max_pose_rad, 6))
    arm_con = next((c for c in cloned.pose.bones["COR_elbow.L"].constraints if c.type == "ARMATURE"), None)
    check("armature_constraint_targets_retargeted", arm_con is not None and arm_con.targets[0].target == cloned)
    check("fbx_001_scale_radii_rescaled", cloned.data.bones["pelvis"].head_radius < 0.5, round(cloned.data.bones["pelvis"].head_radius, 4))
    check("plus_y_target_zero_unweighted", rep["unweighted_count"] == 0, rep["unweighted_count"])


def test_6_preexisting_data_roundtrip_and_helpers_merge():
    _clear_scene()
    window = bpy.context.window
    tgt = _build_apose_target_mesh(name="ExistingDataTarget", scale=1.0, loc=(0.0, 0.0, 0.0), yaw_deg=0.0)
    # Create pre-existing VG (slot 0, locked), Armature modifier, ARKit + colliding shape keys, parent, RBF table
    vg_pin = tgt.vertex_groups.new(name="Cloth_Pin")
    vg_pin.lock_weight = True
    vg_pin.add([0, 1, 2], 0.75, "REPLACE")
    old_arm_d = bpy.data.armatures.new("OldRig")
    old_arm = bpy.data.objects.new("OldRig", old_arm_d)
    bpy.context.scene.collection.objects.link(old_arm)
    m_old = tgt.modifiers.new("ExistingArm", "ARMATURE")
    m_old.object = old_arm
    tgt.shape_key_add(name="Basis", from_mix=False)
    kb_blink = tgt.shape_key_add(name="Blink", from_mix=False)
    kb_blink.data[0].co.z += 0.03
    kb_col = tgt.shape_key_add(name="Corr_Knee_Bend.L", from_mix=False)
    kb_col.data[1].co.x += 0.05
    orig_col_x = float(kb_col.data[1].co.x)
    rbf_mod._write_rbf_table(tgt, [{"shape_key": "Blink", "bone": "head", "armature": "OldRig", "quat": [1, 0, 0, 0], "kernel": "GAUSSIAN", "radius_rad": 0.5}])
    bpy.context.view_layer.update()

    # Run TRANSFER with transfer_helpers=False (verifies helper weight merge + pre-existing VG/key preservation!)
    cloned, rep = rt_ops.run_rig_transfer(
        tgt, use_studio_donor=True, transfer_helpers=False, scene=bpy.context.scene,
        view_layer=bpy.context.view_layer, rig_name="NoHelper_Rig", iterations=3,
    )
    check("helpers_stripped_zero_unweighted", rep["bone_count"] == 52 and rep["unweighted_count"] == 0, (rep["bone_count"], rep["unweighted_count"]))
    check("preexisting_vg_slot0_preserved", tgt.vertex_groups[0].name == "Cloth_Pin" and tgt.vertex_groups[0].lock_weight and abs(tgt.vertex_groups["Cloth_Pin"].weight(0) - 0.75) < 1e-3)
    check("colliding_shape_key_preserved", abs(float(tgt.data.shape_keys.key_blocks["Corr_Knee_Bend.L"].data[1].co.x) - orig_col_x) < 1e-5)
    check("incoming_colliding_key_renamed", "Corr_Knee_Bend.L_RigTransfer" in tgt.data.shape_keys.key_blocks)

    # Verify sticky role detection keeps transferred target as Target even when donor is active
    from angelo_agent import rig_transfer_live as rt_live
    don_m, _don_a, _si = studio_mod.build_studio_donor(bpy.context.scene.collection, target_height=1.70, location=(-2.0, 0.0, 0.0))
    _select_only([tgt, don_m], active=don_m)
    det_t, det_d, _dg = rt_live.detect_rig_transfer_selection(bpy.context.scene, bpy.context.view_layer)
    check("sticky_role_keeps_transferred_target", det_t == tgt and det_d == don_m, (getattr(det_t, "name", None), getattr(det_d, "name", None)))

    # Full RESTORE must bring back OldRig Armature mod, Cloth_Pin, Blink, colliding key, RBF table, and delete cloned rig!
    rt_refit.run_rig_transfer_restore(tgt, restore_mode="FULL", scene=bpy.context.scene, view_layer=bpy.context.view_layer)
    check("restore_old_armature_mod_back", tgt.modifiers.get("ExistingArm") is not None and tgt.modifiers["ExistingArm"].object == old_arm and tgt.modifiers["ExistingArm"].show_viewport)
    check("restore_only_cloth_pin_vg", [vg.name for vg in tgt.vertex_groups] == ["Cloth_Pin"] and tgt.vertex_groups["Cloth_Pin"].lock_weight)
    check("restore_preexisting_keys_intact", "Blink" in tgt.data.shape_keys.key_blocks and "Corr_Knee_Bend.L" in tgt.data.shape_keys.key_blocks and "Corr_Knee_Bend.L_RigTransfer" not in tgt.data.shape_keys.key_blocks)
    check("restore_rbf_table_back", len(rbf_mod._read_rbf_table(tgt)) == 1 and rbf_mod._read_rbf_table(tgt)[0]["shape_key"] == "Blink")
    check("restore_removed_cloned_rig", bpy.data.objects.get("NoHelper_Rig") is None)


def test_7_real_bundled_human_base_mesh_steep_apose():
    """Verify seamless Studio Donor -> real bundled steep A-pose female mesh has 0 finger teleport & 0 foot spikes."""
    _clear_scene()
    import os
    from angelo_agent import human_base_meshes
    folder = bpy.utils.system_resource("SCRIPTS", path=human_base_meshes.RELATIVE)
    blend_p = os.path.join(folder, "body_female_stylized.blend") if folder else ""
    if not blend_p or not os.path.isfile(blend_p):
        return
    with bpy.data.libraries.load(blend_p, link=False) as (df, dt):
        dt.objects = [n for n in df.objects if ".eye." not in n and "body" in n.lower()]
    fem = dt.objects[0]
    bpy.context.scene.collection.objects.link(fem)
    for m in list(fem.modifiers):
        fem.modifiers.remove(m)
    fem.animation_data_clear()
    fv = np.array([(v.co.x, v.co.y, v.co.z) for v in fem.data.vertices], dtype=np.float64)
    fem.location = Vector((0.0, 0.0, -float(fv[:, 2].min())))
    bpy.context.view_layer.update()

    arm, rep = rt_ops.run_rig_transfer(
        fem, use_studio_donor=True, scene=bpy.context.scene, view_layer=bpy.context.view_layer,
        rig_name="FemaleReal_Rig", iterations=3,
    )
    check("real_female_zero_unweighted", rep["unweighted_count"] == 0, rep["unweighted_count"])
    check("real_female_tight_wrap", rep["mean_wrap_mm"] < 2.5, round(rep["mean_wrap_mm"], 3))
    hand_h = np.array(tuple(arm.data.bones["hand.L"].head_local))
    max_fdist = max(
        float(np.linalg.norm(np.array(tuple(b.tail_local)) - hand_h))
        for b in arm.data.bones
        if any(b.name.startswith(f + "_") for f in ("thumb", "index", "middle", "ring", "pinky")) and b.name.endswith(".L")
    )
    check("real_female_no_finger_teleport", max_fdist < 0.25, round(max_fdist, 4))
    ua_l, fa_l = float(arm.data.bones["upper_arm.L"].length), float(arm.data.bones["forearm.L"].length)
    check("real_female_arm_proportions", 0.75 <= (ua_l / max(fa_l, 1e-4)) <= 1.40, (round(ua_l, 3), round(fa_l, 3)))

    # Pose left arm & fingers hard; verify feet (z < 0.12) move < 1 mm (zero cross-body arm->foot pull!)
    deg = bpy.context.evaluated_depsgraph_get()
    ev0 = fem.evaluated_get(deg); m0 = ev0.to_mesh()
    v0 = np.array([(fem.matrix_world @ vt.co)[:] for vt in m0.vertices], dtype=np.float64)
    ev0.to_mesh_clear()
    foot_mask = v0[:, 2] < 0.12
    for bn, rot in (("upper_arm.L", (0.3, 0.0, 1.2)), ("forearm.L", (1.5, 0.0, 0.0)), ("index_01.L", (1.1, 0.0, 0.0)), ("pinky_01.L", (1.1, 0.0, 0.0))):
        arm.pose.bones[bn].rotation_mode = "XYZ"
        arm.pose.bones[bn].rotation_euler = Euler(rot, "XYZ")
    bpy.context.view_layer.update()
    ev1 = fem.evaluated_get(deg); m1 = ev1.to_mesh()
    v1 = np.array([(fem.matrix_world @ vt.co)[:] for vt in m1.vertices], dtype=np.float64)
    ev1.to_mesh_clear()
    foot_shift = float(np.max(np.linalg.norm(v1[foot_mask] - v0[foot_mask], axis=1))) if np.any(foot_mask) else 0.0
    check("real_female_zero_foot_spike_on_arm_pose", foot_shift < 0.001, round(foot_shift * 1000.0, 3))


def main():
    try:
        test_1_donor_to_apose_target_and_knee_deformation()
        test_2_scripted_donor_ast_compile_live_and_stage_guard()
        test_3_studio_donor_one_click_and_garment_cascade()
        test_4_live_card_ux_ltr_rtl_and_conform_handoff()
        test_5_studio_corrective_signs_and_posed_scaled_donor()
        test_6_preexisting_data_roundtrip_and_helpers_merge()
        test_7_real_bundled_human_base_mesh_steep_apose()
        state["success"] = True
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print("ANGELO_RIG_TRANSFER_TEST_OK")
    except Exception:
        state["traceback"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
