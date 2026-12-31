# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for refine rollback."""

import suite_isolation  # noqa: F401

import bmesh
import bpy
import json
import numpy as np
from angelo_agent import deformable_solver_ops
from v410_live_fixture import _make_grid_mesh


def verify_refine_rollback(layer, scene):
    from types import SimpleNamespace as _SNS
    from angelo_agent.studios.ipc_refine.backup import _mesh_digest
    from unittest.mock import patch as _mock_patch
    from angelo_agent.garment_darts import filter_weldable_seam_pairs
    from angelo_agent.studios.ipc_refine.anim_backup import iter_action_fcurves
    from angelo_agent.studios.ipc_refine.ops import refine_shells_from_animation
    from angelo_agent.studios.ipc_refine.ops import restore_coarse_mesh_op
    from angelo_agent.studios.ipc_refine.anim_backup import restore_sk_anim
    from angelo_agent.studios.ipc_refine.ops import run_multipass_ipc_refinement
    from angelo_agent.studios.ipc_refine.anim_backup import serialize_sk_anim
    # Round 5 P0-08: Failure during 2nd transfer (when COARSE_BACKUP_PROP ALREADY exists!) MUST roll back AND keep Pass-0 backup!
    from angelo_agent.studios.ipc_refine import ops as _ipc_ref_ops
    sh_rb2 = _make_grid_mesh("RollbackSecondTransfer", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_rb2, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=6.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    r1_ok = refine_shells_from_animation(sh_rb2, max_increase=2.0, contact_gap_mm=1.0)
    assert r1_ok["refined"] is True
    v_after_r1 = len(sh_rb2.data.vertices)
    def _boom_after_clear(o, _sub, **_kw):
        o.data.clear_geometry()
        raise RuntimeError("injected failure on 2nd transfer")
    rb2_raised = False
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_boom_after_clear):
            refine_shells_from_animation(
                sh_rb2, max_increase=3.0, contact_gap_mm=1.0,
                frames_pos=[
                    np.array([list(v.co) for v in sh_rb2.data.vertices], dtype=np.float64),
                    np.array([[v.co.x, v.co.y, v.co.z + (0.15 if v.co.x > 0.0 else 0.0)] for v in sh_rb2.data.vertices], dtype=np.float64),
                ],
            )
    except RuntimeError:
        rb2_raised = True
    assert rb2_raised and len(sh_rb2.data.vertices) == v_after_r1, "2nd transfer failure MUST roll back mutated mesh!"
    # R6-01: if restore_fn ITSELF fails during rollback, Pass-0 COARSE_BACKUP_PROP MUST still be preserved!
    from angelo_agent.studios.ipc_refine.spec import COARSE_BACKUP_PROP
    orig_bkp_rb2 = str(sh_rb2.data[COARSE_BACKUP_PROP])
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_boom_after_clear), \
             _mock_patch.object(_ipc_ref_ops, "restore_coarse_mesh", side_effect=RuntimeError("rollback crash")):
            refine_shells_from_animation(
                sh_rb2, max_increase=3.0, contact_gap_mm=1.0,
                frames_pos=[
                    np.array([list(v.co) for v in sh_rb2.data.vertices], dtype=np.float64),
                    np.array([[v.co.x, v.co.y, v.co.z + (0.15 if v.co.x > 0.0 else 0.0)] for v in sh_rb2.data.vertices], dtype=np.float64),
                ],
            )
    except RuntimeError:
        pass
    assert str(sh_rb2.data[COARSE_BACKUP_PROP]) == orig_bkp_rb2, "Failed rollback MUST NEVER destroy Pass-0 backup!"
    # Restore coarse mesh after our intentional failed-rollback crash test using force=True.
    rst_rb2 = restore_coarse_mesh_op(sh_rb2, force=True)
    assert rst_rb2["restored_coarse"] is True and rst_rb2["verts"] == 16
    bpy.data.objects.remove(sh_rb2, do_unlink=True)

    # R6-02: animated SHAPE_KEYS re-refine failure with another user holding the Action MUST still allow non-forced restore!
    sh_anim_rb = _make_grid_mesh("AnimRbRef", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_anim_rb, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=6.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    assert refine_shells_from_animation(sh_anim_rb, max_increase=2.0, contact_gap_mm=1.0)["refined"] is True
    # Add post-refine animated SHAPE_KEYS and keep a fake user so Blender would rename any recreated Action to .001!
    deformable_solver_ops.run_deformable_simulation(
        sh_anim_rb, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=3, wind_strength=4.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    from angelo_agent.studios.ipc_refine.spec import REFINE_META_PROP
    rm_ar = json.loads(str(sh_anim_rb.data[REFINE_META_PROP]))
    rm_ar["post_refine_digest"] = _mesh_digest(sh_anim_rb)
    sh_anim_rb.data[REFINE_META_PROP] = json.dumps(rm_ar, sort_keys=True)
    sh_anim_rb.data.shape_keys.animation_data.action.use_fake_user = True
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_boom_after_clear):
            refine_shells_from_animation(sh_anim_rb, max_increase=3.0, contact_gap_mm=1.0)
    except RuntimeError:
        pass
    assert restore_coarse_mesh_op(sh_anim_rb, force=False)["restored_coarse"] is True
    bpy.data.objects.remove(sh_anim_rb, do_unlink=True)

    # R6-03: coupled-target pre-existing AngeloSim_F0001 & AngeloSim_F0040 survive Pass-2 transfer failure!
    sh_c1 = _make_grid_mesh("CoupledMainRb", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    sh_c2 = _make_grid_mesh("CoupledPeerRb", nx=3, ny=3, sx=0.4, sy=0.4, z=0.6, pin_row=True)
    for co_rb in (sh_c1, sh_c2):
        co_rb.shape_key_add(name="Basis", from_mix=False)
        co_rb.shape_key_add(name="AngeloSim_F0001", from_mix=False)
        co_rb.shape_key_add(name="AngeloSim_F0040", from_mix=False)
    orig_apply_tr = _ipc_ref_ops.apply_refined_mesh_with_transfer
    tr_calls = {"n": 0}
    def _fail_on_second_pass(o, sub_arg, **kw_a):
        tr_calls["n"] += 1
        if tr_calls["n"] == 2:
            o.data.clear_geometry()
            raise RuntimeError("injected Pass-2 transfer failure with coupled target")
        return orig_apply_tr(o, sub_arg, **kw_a)
    c_rb_exc = False
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_fail_on_second_pass):
            run_multipass_ipc_refinement(
                sh_c1, scene, passes=3, max_increase=3.0, contact_gap_mm=1.0,
                sim_runner=deformable_solver_ops.run_deformable_simulation,
                sim_kwargs={
                    "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_c2],
                    "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                    "frames": 4, "wind_strength": 7.0, "bake_mode": "APPLY_FRAME", "view_layer": layer,
                },
            )
    except RuntimeError:
        c_rb_exc = True
    assert c_rb_exc and tr_calls["n"] == 2, f"Expected failure on Pass-2 transfer (calls={tr_calls['n']})"
    assert "AngeloSim_F0001" in sh_c2.data.shape_keys.key_blocks and "AngeloSim_F0040" in sh_c2.data.shape_keys.key_blocks
    # R6-03: coupled target's angelo_deformable_sim metadata must ALSO roll back cleanly!
    sh_c2.data["angelo_deformable_sim"] = json.dumps({"frames": 40, "bake_mode": "SHAPE_KEYS"})
    tr_calls["n"] = 0
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_fail_on_second_pass):
            run_multipass_ipc_refinement(
                sh_c1, scene, passes=3, max_increase=3.0, contact_gap_mm=1.0,
                sim_runner=deformable_solver_ops.run_deformable_simulation,
                sim_kwargs={
                    "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_c2],
                    "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                    "frames": 2, "wind_strength": 7.0, "bake_mode": "APPLY_FRAME", "view_layer": layer,
                },
            )
    except RuntimeError:
        pass
    assert json.loads(str(sh_c2.data["angelo_deformable_sim"]))["frames"] == 40, "R6-03: coupled angelo_deformable_sim not rolled back!"

    # Round 8 P0-01: FIRST refine transfer failure + rollback failure MUST preserve pre_blob & raise explicitly!
    sh_first_rb = _make_grid_mesh("FirstRefineRollbackCrash", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5)
    first_rb_exc = None
    try:
        with _mock_patch.object(_ipc_ref_ops, "apply_refined_mesh_with_transfer", side_effect=_boom_after_clear), \
             _mock_patch.object(_ipc_ref_ops, "restore_coarse_mesh", side_effect=RuntimeError("rollback crash")):
            refine_shells_from_animation(
                sh_first_rb, max_increase=2.0, contact_gap_mm=1.0,
                frames_pos=[
                    np.array([list(v.co) for v in sh_first_rb.data.vertices], dtype=np.float64),
                    np.array([[v.co.x, v.co.y, v.co.z + (0.15 if v.co.x > 0.0 else 0.0)] for v in sh_first_rb.data.vertices], dtype=np.float64),
                ],
            )
    except RuntimeError as exc_rb1:
        first_rb_exc = str(exc_rb1)
    assert first_rb_exc and "automatic rollback failed" in first_rb_exc
    assert COARSE_BACKUP_PROP in sh_first_rb.data, "P0-01: first-refine failed rollback MUST keep recovery backup!"
    assert restore_coarse_mesh_op(sh_first_rb, force=True)["verts"] == 9
    bpy.data.objects.remove(sh_first_rb, do_unlink=True)

    # Round 8 P1-03: 2-pass SHAPE_KEYS on already-refined mesh with 0 extra subdivision MUST refresh post_refine_digest!
    sh_p3 = _make_grid_mesh("EarlyExitDigestRefresh", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_p3, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=6.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    assert refine_shells_from_animation(sh_p3, max_increase=2.0, contact_gap_mm=1.0)["refined"] is True
    run_multipass_ipc_refinement(
        sh_p3, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
            "fabric_preset": "SILK_CHIFFON", "frames": 2, "bake_mode": "SHAPE_KEYS", "view_layer": layer,
        },
    )
    assert restore_coarse_mesh_op(sh_p3, force=False)["restored_coarse"] is True, "P1-03: post_refine_digest went stale!"
    bpy.data.objects.remove(sh_p3, do_unlink=True)

    # R6-04, Round 8 P1-04 & P1-05: fold crash with remove_loose_edges=True AND ArtistLift.relative_key -> AngeloSim_F0040!
    sh_fex = _make_grid_mesh("FoldCrashRb", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    bm_le = bmesh.new(); bm_le.from_mesh(sh_fex.data); bm_le.verts.ensure_lookup_table()
    bm_le.edges.new((bm_le.verts[0], bm_le.verts[8]))  # loose sewing edge across diagonal
    bm_le.to_mesh(sh_fex.data); bm_le.free(); sh_fex.data.update()
    edges_before_fex = len(sh_fex.data.edges)
    sh_fex.shape_key_add(name="Basis", from_mix=False)
    sk_f40x = sh_fex.shape_key_add(name="AngeloSim_F0040", from_mix=False)
    sk_f40x.value = 0.5; sk_f40x.keyframe_insert("value", frame=40)
    sk_art_rel = sh_fex.shape_key_add(name="ArtistLift", from_mix=False)
    sk_art_rel.relative_key = sk_f40x
    orig_fex_act = sh_fex.data.shape_keys.animation_data.action
    fold_exc = False
    try:
        with _mock_patch.object(_ipc_ref_ops, "compute_fold_indicators", side_effect=RuntimeError("injected fold crash")):
            run_multipass_ipc_refinement(
                sh_fex, scene, passes=2, max_increase=2.0,
                sim_runner=deformable_solver_ops.run_deformable_simulation,
                sim_kwargs={
                    "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
                    "fabric_preset": "SILK_CHIFFON", "frames": 2, "start_frame": -2,
                    "remove_loose_edges": True, "bake_mode": "APPLY_FRAME", "view_layer": layer,
                },
            )
    except RuntimeError:
        fold_exc = True
    assert fold_exc and "AngeloSim_F0040" in sh_fex.data.shape_keys.key_blocks
    assert "AngeloSim_F-002" not in sh_fex.data.shape_keys.key_blocks
    assert sh_fex.data.shape_keys.animation_data.action == orig_fex_act
    assert len(sh_fex.data.edges) == edges_before_fex, "P1-04: loose sewing edge lost on scratch fold crash!"
    assert sh_fex.data.shape_keys.key_blocks["ArtistLift"].relative_key.name == "AngeloSim_F0040", "P1-05: ArtistLift.relative_key reset to Basis!"
    bpy.data.objects.remove(sh_fex, do_unlink=True)
    bpy.data.objects.remove(sh_c1, do_unlink=True)
    bpy.data.objects.remove(sh_c2, do_unlink=True)

    # Round 9 P1-04: early exit with remove_loose_edges=True removes loose sewing edges in BOTH SHAPE_KEYS (2f) & APPLY_FRAME (1f)!
    def _make_two_tri_loose(name):
        bm_t = bmesh.new()
        va = [bm_t.verts.new(c) for c in ((0.0, 0.0, 0.5), (0.0, 0.2, 0.5), (-0.2, 0.1, 0.5))]
        vb = [bm_t.verts.new(c) for c in ((0.02, 0.0, 0.5), (0.02, 0.2, 0.5), (0.22, 0.1, 0.5))]
        bm_t.faces.new((va[0], va[1], va[2])); bm_t.faces.new((vb[1], vb[0], vb[2]))
        bm_t.edges.new((va[0], vb[0]))  # 1 loose sewing edge -> 7 edges total
        me_t = bpy.data.meshes.new(name + "_Mesh"); bm_t.to_mesh(me_t); bm_t.free()
        o_t = bpy.data.objects.new(name, me_t); scene.collection.objects.link(o_t)
        vg_t = o_t.vertex_groups.new(name="angelo_pin"); vg_t.add([0, 3], 1.0, "REPLACE")
        return o_t
    for p4_mode, p4_frames in (("SHAPE_KEYS", 2), ("APPLY_FRAME", 1)):
        o_p4 = _make_two_tri_loose(f"P104_{p4_mode}_{p4_frames}")
        assert len(o_p4.data.edges) == 7
        p4_res = run_multipass_ipc_refinement(
            o_p4, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
            sim_runner=deformable_solver_ops.run_deformable_simulation,
            sim_kwargs={
                "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
                "fabric_preset": "SILK_CHIFFON", "frames": p4_frames, "remove_loose_edges": True,
                "bake_mode": p4_mode, "view_layer": layer,
            },
        )
        assert len(o_p4.data.edges) == 6 and p4_res.get("loose_edges_removed", 0) >= 1, (
            f"Round 9 P1-04: loose edge not removed on {p4_mode}/{p4_frames}f early exit (edges={len(o_p4.data.edges)})"
        )
        bpy.data.objects.remove(o_p4, do_unlink=True)

    # Round 9 P1-07: dict-only ZIPPER seams read by _read_seam_pairs, duplicate plain [3,0] blocked by filter_weldable_seam_pairs,
    # AND Tailor Seam Modal _commit_pairs preserves 3-elem & dict typed seam_pairs without ValueError!
    from angelo_agent.studios.ipc_refine.ops_helpers import _read_seam_pairs
    o_p7 = _make_grid_mesh("P107DictSeam", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5)
    o_p7.data["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [{"a": 0, "b": 3, "kind": "ZIPPER"}, {"a": 1, "b": 4, "kind": "ZIPPER"}],
    })
    sp_p7 = set(_read_seam_pairs(o_p7))
    assert (0, 3) in sp_p7 and (1, 4) in sp_p7, f"Round 9 P1-07: _read_seam_pairs missed dict seams: {sp_p7}"
    w_dup, _ = filter_weldable_seam_pairs({"seam_pairs": [[0, 3, "ZIPPER"], [3, 0], [1, 4]]})
    assert [0, 3] not in w_dup and [3, 0] not in w_dup and [1, 4] in w_dup, f"Round 9 P1-07: duplicate [3,0] leaked: {w_dup}"
    o_p7.data["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [[0, 3, "ZIPPER"], {"a": 1, "b": 4, "kind": "BUTTON"}],
    })
    from angelo_agent.garment_tailor_seam_modal import ANGELO_OT_garment_tailor_seam_modal
    fake_modal = _SNS()
    ANGELO_OT_garment_tailor_seam_modal._commit_pairs(fake_modal, o_p7, [(2, 5)])
    sp_after_m = json.loads(str(o_p7.data["angelo_garment_pattern"]))["seam_pairs"]
    assert [0, 3, "ZIPPER"] in sp_after_m and {"a": 1, "b": 4, "kind": "BUTTON"} in sp_after_m and [2, 5] in sp_after_m
    bpy.data.objects.remove(o_p7, do_unlink=True)

    # Round 9 R9-01: coupled garment with animated ArtistLift retains ArtistLift FCurve in BOTH early-exit & full 2-pass SHAPE_KEYS
    # WITHOUT mutating original Action!
    for r91_gap, r91_exp_passes in ((90.0, 1), (1.0, 2)):
        sh_m91 = _make_grid_mesh(f"R901Main_{int(r91_gap)}", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
        sh_c91 = _make_grid_mesh(f"R901Coupled_{int(r91_gap)}", nx=3, ny=3, sx=0.3, sy=0.3, z=0.6, pin_row=True)
        sh_c91.shape_key_add(name="Basis", from_mix=False)
        sk_al91 = sh_c91.shape_key_add(name="ArtistLift", from_mix=False)
        sk_al91.value = 0.2; sk_al91.keyframe_insert("value", frame=1)
        sk_al91.value = 0.8; sk_al91.keyframe_insert("value", frame=4)
        orig_act91 = sh_c91.data.shape_keys.animation_data.action
        orig_slot91_h = getattr(getattr(sh_c91.data.shape_keys.animation_data, "action_slot", None), "handle", None)
        r91_res = run_multipass_ipc_refinement(
            sh_m91, scene, passes=2, max_increase=2.0, contact_gap_mm=r91_gap,
            sim_runner=deformable_solver_ops.run_deformable_simulation,
            sim_kwargs={
                "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_c91],
                "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                "frames": 4, "wind_strength": 6.0, "bake_mode": "SHAPE_KEYS", "view_layer": layer,
            },
        )
        assert r91_res["multipass_refinement"]["passes_executed"] == r91_exp_passes
        ad91_after = sh_c91.data.shape_keys.animation_data
        slot91_after_h = getattr(getattr(ad91_after, "action_slot", None), "handle", None)
        dp_after = [fc.data_path for fc in iter_action_fcurves(ad91_after.action, slot_handle=slot91_after_h)]
        assert any("ArtistLift" in dp for dp in dp_after), f"Round 9 R9-01 ({r91_exp_passes}p): ArtistLift FCurve lost! {dp_after}"
        dp_orig = [fc.data_path for fc in iter_action_fcurves(orig_act91, slot_handle=orig_slot91_h)]
        assert not any("AngeloSim_F" in dp for dp in dp_orig), f"Round 9 R9-01 ({r91_exp_passes}p): orig Action mutated! {dp_orig}"
        bpy.data.objects.remove(sh_m91, do_unlink=True); bpy.data.objects.remove(sh_c91, do_unlink=True)

    # Round 9 R9-02: failure during rollback of coupled garment #1 MUST NOT prevent coupled garment #2 (or #1 metadata!) from rolling back!
    sh_m92 = _make_grid_mesh("R902Main", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    sh_ca92 = _make_grid_mesh("R902CoupledA", nx=3, ny=3, sx=0.3, sy=0.3, z=0.6, pin_row=True)
    sh_cb92 = _make_grid_mesh("R902CoupledB", nx=3, ny=3, sx=0.3, sy=0.3, z=0.7, pin_row=True)
    sh_ca92.data["angelo_deformable_sim"] = json.dumps({"frames": 40, "bake_mode": "SHAPE_KEYS"})
    sh_cb92.data["angelo_deformable_sim"] = json.dumps({"frames": 40, "bake_mode": "SHAPE_KEYS"})
    orig_rlsp = _ipc_ref_ops._restore_local_start_pose
    def _fail_first_coupled_restore(o, *a, **k):
        if o == sh_ca92:
            raise RuntimeError("injected rollback failure on coupled garment A")
        return orig_rlsp(o, *a, **k)
    r92_exc = False
    try:
        with _mock_patch.object(_ipc_ref_ops, "compute_fold_indicators", side_effect=RuntimeError("injected fold crash")), \
             _mock_patch.object(_ipc_ref_ops, "_restore_local_start_pose", side_effect=_fail_first_coupled_restore):
            run_multipass_ipc_refinement(
                sh_m92, scene, passes=2, max_increase=2.0,
                sim_runner=deformable_solver_ops.run_deformable_simulation,
                sim_kwargs={
                    "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sh_ca92, sh_cb92],
                    "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
                    "frames": 2, "bake_mode": "APPLY_FRAME", "view_layer": layer,
                },
            )
    except RuntimeError:
        r92_exc = True
    assert r92_exc
    assert json.loads(str(sh_ca92.data["angelo_deformable_sim"]))["frames"] == 40, "Round 9 R9-02: coupled A metadata not restored!"
    assert json.loads(str(sh_cb92.data["angelo_deformable_sim"]))["frames"] == 40, "Round 9 R9-02: coupled B not rolled back after A failed!"
    bpy.data.objects.remove(sh_m92, do_unlink=True); bpy.data.objects.remove(sh_ca92, do_unlink=True); bpy.data.objects.remove(sh_cb92, do_unlink=True)

    # Round 10 P1-07 + P2#1: dict-form sim_stitches exclusion blocks Finished View merge + solver readers handle dict/3-elem seams!
    from angelo_agent.deformable_ortho_cloth import read_mesh_seam_data
    from angelo_agent.studios.tailor.finished_view_seams import _compute_authorized_seam_merge_classes
    bm_r10p7 = bmesh.new()
    vp_a = [bm_r10p7.verts.new(c) for c in ((0.0, 0.0, 0.0), (0.0, 0.2, 0.0), (-0.2, 0.1, 0.0))]
    vp_b = [bm_r10p7.verts.new(c) for c in ((0.0005, 0.0, 0.0), (0.0005, 0.2, 0.0), (0.2, 0.1, 0.0))]
    bm_r10p7.faces.new(vp_a); bm_r10p7.faces.new(vp_b)
    me_r10p7 = bpy.data.meshes.new("R10P107_Mesh"); bm_r10p7.to_mesh(me_r10p7); bm_r10p7.free()
    o_r10p7 = bpy.data.objects.new("R10P107", me_r10p7); scene.collection.objects.link(o_r10p7)
    o_r10p7.data["angelo_garment_pattern"] = json.dumps({
        "sim_stitches": [{"a": 0, "b": 3}, [1, 4, "STITCH"]],
        "stitch_kinds": ["ZIPPER", "STITCH"],
        "seam_pairs": [[3, 0], [1, 4]],
    })
    cls_p7 = _compute_authorized_seam_merge_classes(o_r10p7, closure_tol_m=0.015)
    assert not bool(cls_p7["merge_sel"][0]) and not bool(cls_p7["merge_sel"][3]), "R10 P1-07: dict sim_stitches ZIPPER merged in FV!"
    assert bool(cls_p7["merge_sel"][1]) and bool(cls_p7["merge_sel"][4]), "R10 P1-07: valid seam [1,4] should merge in FV!"
    pairs_doc, _, _ = read_mesh_seam_data(o_r10p7.data, len(o_r10p7.data.vertices))
    assert (0, 3) in pairs_doc and (1, 4) in pairs_doc, f"R10 P2#1: read_mesh_seam_data dropped dict/3-elem seam: {pairs_doc}"
    bpy.data.objects.remove(o_r10p7, do_unlink=True)

    # Round 10 R10-02: ELASTIC keyframe back/amplitude/period invalidate _mesh_digest & round-trip bit-for-bit!
    d_el = _make_grid_mesh("ElasticProbe", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_el.shape_key_add(name="Basis", from_mix=False)
    sk_el = d_el.shape_key_add(name="ElKey", from_mix=False)
    sk_el.value = 0.0; sk_el.keyframe_insert("value", frame=1)
    sk_el.value = 1.0; sk_el.keyframe_insert("value", frame=10)
    ad_el = d_el.data.shape_keys.animation_data
    fc_el = iter_action_fcurves(ad_el.action, slot_handle=getattr(getattr(ad_el, "action_slot", None), "handle", None))[0]
    kp_el = fc_el.keyframe_points[0]
    kp_el.interpolation = "ELASTIC"; kp_el.back = 1.25; kp_el.amplitude = 0.7; kp_el.period = 0.4
    dig_el1 = _mesh_digest(d_el)
    ser_el = serialize_sk_anim(d_el.data.shape_keys)
    kp_el.period = 0.8
    assert _mesh_digest(d_el) != dig_el1, "R10-02: changing ELASTIC period MUST invalidate _mesh_digest!"
    d_el2 = _make_grid_mesh("ElasticProbe2", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_el2.shape_key_add(name="Basis", from_mix=False); d_el2.shape_key_add(name="ElKey", from_mix=False)
    restore_sk_anim(d_el2.data.shape_keys, ser_el)
    ad_el2 = d_el2.data.shape_keys.animation_data
    fc_el2 = iter_action_fcurves(ad_el2.action, slot_handle=getattr(getattr(ad_el2, "action_slot", None), "handle", None))[0]
    kp_el2 = fc_el2.keyframe_points[0]
    assert abs(kp_el2.period - 0.4) < 1e-5 and abs(kp_el2.amplitude - 0.7) < 1e-5 and abs(kp_el2.back - 1.25) < 1e-5
    bpy.data.objects.remove(d_el, do_unlink=True); bpy.data.objects.remove(d_el2, do_unlink=True)
    return _boom_after_clear, _make_two_tri_loose
