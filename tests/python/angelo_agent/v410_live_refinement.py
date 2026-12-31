# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for refinement."""

import suite_isolation  # noqa: F401

import bpy
import json
import numpy as np
import tempfile
from pathlib import Path
from angelo_agent import deformable_solver_ops
from v410_live_fixture import _clear_scene, _make_grid_mesh


def verify_refinement():
    from angelo_agent.studios.ipc_refine.anim_backup import iter_action_fcurves
    # =========================================================================
    # TRACK 3: Multi-Pass Adaptive Exact IPC Refinement & Exact Coarse Restore
    # =========================================================================
    _clear_scene()
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    sheet = _make_grid_mesh("RefineCloth", nx=5, ny=5, sx=0.6, sy=0.6, z=0.5, pin_row=True)
    # P0-07 & Round 5 P0: add FACE custom attribute (angelo_panel_id), .sculpt_face_set, .pn.UVMap, edge seam flag, trim tack & artist keys!
    pid_attr = sheet.data.attributes.new(name="angelo_panel_id", type="INT", domain="FACE")
    pid_attr.data.foreach_set("value", [7] * len(sheet.data.polygons))
    fs_attr = sheet.data.attributes.new(name=".sculpt_face_set", type="INT", domain="FACE")
    fs_init = [1 if (i % 2 == 0) else 2 for i in range(len(sheet.data.polygons))]
    fs_attr.data.foreach_set("value", fs_init)
    pn_attr = sheet.data.attributes.new(name=".pn.UVMap", type="BOOLEAN", domain="CORNER")
    pn_init = [bool(i % 3 == 0) for i in range(len(sheet.data.loops))]
    pn_attr.data.foreach_set("value", pn_init)
    sheet.data.edges[0].use_seam = True
    from angelo_agent.studios.tailor.allowance import add_rigid_trim_tack
    add_rigid_trim_tack(sheet, tack_id="ref_btn", mass_grams=4.0, anchor_tri=0, barycentric=(0.5, 0.25, 0.25))
    sheet.shape_key_add(name="Basis", from_mix=False)
    sk_art = sheet.shape_key_add(name="ArtistLift", from_mix=False)
    for v in sk_art.data:
        v.co.z += 0.05
    sk_fl = sheet.shape_key_add(name="Angelo_Flare", from_mix=False)
    sk_fl.slider_min = -1.0
    sk_fl.slider_max = 2.0
    sk_fl.value = -0.4
    for v in sk_fl.data:
        v.co.x += 0.01
    # R6-06: non-scalar angelo_custom array property MUST survive refine & coarse restore!
    sheet.data["angelo_custom"] = [1, 2, 3]
    layer.update()

    orig_v_cnt = len(sheet.data.vertices)
    orig_f_cnt = len(sheet.data.polygons)
    orig_co = np.empty(orig_v_cnt * 3, dtype=np.float32)
    sheet.data.vertices.foreach_get("co", orig_co)

    from angelo_agent.studios.ipc_refine.ops import (
        _extract_sim_crossings,
        resolve_refine_thickness_mm,
        restore_coarse_mesh_op,
        run_multipass_ipc_refinement,
    )
    # R2-NEW-05: negative crossing sentinel (-1) maps to None, never -1.
    assert _extract_sim_crossings({"ipc_crossing_pairs_final": -1}) is None
    assert _extract_sim_crossings({"ipc_crossing_pairs_final": 0}) == 0
    # P0-06: thickness resolves actual IPC fabric thickness (Leather = 0.96 mm, Rubber = 1.0 mm).
    assert abs(resolve_refine_thickness_mm(sheet, fabric_preset="MEASURED_LEATHER") - 0.96) < 1e-3
    assert abs(resolve_refine_thickness_mm(sheet, fabric_preset="MEASURED_RUBBER") - 1.0) < 1e-3

    # P0-07 & Round 5: Preflight refuses bogus .uv_select_pin / .uv_select_pin.UVMap AND driven Angelo_Flare!
    from angelo_agent.studios.ipc_refine.transfer import preflight_refine_target
    for bad_name, bad_dt, bad_dom in (
        ("artist_edge_weight", "FLOAT", "EDGE"), ("label", "STRING", "EDGE"), ("UVMap", "FLOAT", "EDGE"),
        (".panel", "STRING", "EDGE"), (".seam", "FLOAT", "CORNER"), (".uv_seam", "BOOLEAN", "EDGE"),
        (".uv_select_pin", "BOOLEAN", "CORNER"), (".uv_select_pin.UVMap", "BOOLEAN", "CORNER"),
    ):
        edge_test = _make_grid_mesh(f"EdgeAttr_{bad_name.strip('.').replace('.', '_')}", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5)
        edge_test.data.attributes.new(name=bad_name, type=bad_dt, domain=bad_dom)
        edge_refused = False
        try:
            preflight_refine_target(edge_test)
        except ValueError:
            edge_refused = True
        assert edge_refused, f"Expected preflight refusal for {bad_dom}/{bad_dt} attribute {bad_name!r}"
        bpy.data.objects.remove(edge_test, do_unlink=True)

    # Round 5 P0: driven artist shape key "Angelo_Flare" MUST be refused by preflight (never silently dropped)!
    drv_test = _make_grid_mesh("DrivenFlare", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5)
    drv_test.shape_key_add(name="Basis", from_mix=False)
    sk_df = drv_test.shape_key_add(name="Angelo_Flare", from_mix=False)
    fc_drv = sk_df.driver_add("value")
    fc_drv.driver.expression = "0.5"
    drv_refused = False
    try:
        preflight_refine_target(drv_test)
    except ValueError:
        drv_refused = True
    assert drv_refused, "Expected preflight refusal for driven artist key Angelo_Flare!"
    bpy.data.objects.remove(drv_test, do_unlink=True)

    # P0-09 & Round 5: pre-existing Angelo_SimRest, AngeloSim_F0001 AND AngeloSim_F0040 MUST survive 2-frame early exit!
    sh_rest = _make_grid_mesh("KeepSimRest", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    sh_rest.shape_key_add(name="Basis", from_mix=False)
    sk_sr = sh_rest.shape_key_add(name="Angelo_SimRest", from_mix=False)
    sk_f1 = sh_rest.shape_key_add(name="AngeloSim_F0001", from_mix=False)
    sk_f40 = sh_rest.shape_key_add(name="AngeloSim_F0040", from_mix=False)
    for v in sk_sr.data:
        v.co.x += 0.04
    for v in sk_f1.data:
        v.co.y += 0.07
    for v in sk_f40.data:
        v.co.z += 0.11
    n_r3 = len(sh_rest.data.vertices) * 3
    sr_before, f1_before, f40_before = np.empty(n_r3, dtype=np.float32), np.empty(n_r3, dtype=np.float32), np.empty(n_r3, dtype=np.float32)
    sk_sr.data.foreach_get("co", sr_before)
    sk_f1.data.foreach_get("co", f1_before)
    sk_f40.data.foreach_get("co", f40_before)
    run_multipass_ipc_refinement(
        sh_rest, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
            "fabric_preset": "SILK_CHIFFON", "frames": 2, "start_frame": 1, "bake_mode": "APPLY_FRAME", "view_layer": layer,
        },
    )
    sr_after, f1_after, f40_after = np.empty(n_r3, dtype=np.float32), np.empty(n_r3, dtype=np.float32), np.empty(n_r3, dtype=np.float32)
    sh_rest.data.shape_keys.key_blocks["Angelo_SimRest"].data.foreach_get("co", sr_after)
    assert "AngeloSim_F0001" in sh_rest.data.shape_keys.key_blocks and "AngeloSim_F0040" in sh_rest.data.shape_keys.key_blocks
    assert "AngeloSim_F0002" not in sh_rest.data.shape_keys.key_blocks
    sh_rest.data.shape_keys.key_blocks["AngeloSim_F0001"].data.foreach_get("co", f1_after)
    sh_rest.data.shape_keys.key_blocks["AngeloSim_F0040"].data.foreach_get("co", f40_after)
    assert float(np.max(np.abs(sr_after - sr_before))) < 1e-5, "Early termination overwrote pre-existing Angelo_SimRest!"
    assert float(np.max(np.abs(f1_after - f1_before))) < 1e-5, "Early termination overwrote pre-existing AngeloSim_F0001!"
    assert float(np.max(np.abs(f40_after - f40_before))) < 1e-5, "Early termination lost/corrupted pre-existing AngeloSim_F0040!"
    # R6-04 & R6-12: negative start_frame=-2 early exit cleans AngeloSim_F-002/F-001, preserves AngeloSim_Flare,
    # AND preserves shared Action + CYCLES FCurve modifier with ZERO temporary keyframes leaked onto shared Action!
    sk_sflare = sh_rest.shape_key_add(name="AngeloSim_Flare", from_mix=False)
    sk_sflare.slider_min = -1.0; sk_sflare.value = -0.35
    sh_rest.data.shape_keys.key_blocks["AngeloSim_F0001"].value = 0.5
    sh_rest.data.shape_keys.key_blocks["AngeloSim_F0001"].keyframe_insert("value", frame=1)
    ad_sr = sh_rest.data.shape_keys.animation_data
    orig_sr_act = ad_sr.action
    fc_sr0 = iter_action_fcurves(orig_sr_act, slot_handle=getattr(getattr(ad_sr, "action_slot", None), "handle", None))[0]
    fc_sr0.modifiers.new(type="CYCLES")
    fc_count_before = len(iter_action_fcurves(orig_sr_act, slot_handle=getattr(getattr(ad_sr, "action_slot", None), "handle", None)))
    run_multipass_ipc_refinement(
        sh_rest, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
            "fabric_preset": "SILK_CHIFFON", "frames": 2, "start_frame": -2, "bake_mode": "APPLY_FRAME", "view_layer": layer,
        },
    )
    assert "AngeloSim_F-002" not in sh_rest.data.shape_keys.key_blocks and "AngeloSim_F-001" not in sh_rest.data.shape_keys.key_blocks
    assert "AngeloSim_Flare" in sh_rest.data.shape_keys.key_blocks and abs(sh_rest.data.shape_keys.key_blocks["AngeloSim_Flare"].value - (-0.35)) < 1e-4
    assert sh_rest.data.shape_keys.animation_data.action == orig_sr_act
    fcs_sr_after = iter_action_fcurves(orig_sr_act, slot_handle=getattr(getattr(sh_rest.data.shape_keys.animation_data, "action_slot", None), "handle", None))
    assert len(fcs_sr_after) == fc_count_before and any(m.type == "CYCLES" for m in fcs_sr_after[0].modifiers)
    bpy.data.objects.remove(sh_rest, do_unlink=True)

    # P0-09: 2-frame APPLY_FRAME early termination MUST produce bit-identical pose to direct 2-frame APPLY_FRAME!
    sh_direct = _make_grid_mesh("Apply2Direct", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    sh_early2 = _make_grid_mesh("Apply2Early", nx=3, ny=3, sx=0.3, sy=0.3, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_direct, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=2, start_frame=1, bake_mode="APPLY_FRAME", view_layer=layer,
    )
    run_multipass_ipc_refinement(
        sh_early2, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
            "fabric_preset": "SILK_CHIFFON", "frames": 2, "start_frame": 1, "bake_mode": "APPLY_FRAME", "view_layer": layer,
        },
    )
    co_d = np.empty(len(sh_direct.data.vertices) * 3, dtype=np.float32)
    co_e = np.empty(len(sh_early2.data.vertices) * 3, dtype=np.float32)
    sh_direct.data.vertices.foreach_get("co", co_d)
    sh_early2.data.vertices.foreach_get("co", co_e)
    assert float(np.max(np.abs(co_d - co_e))) < 1e-5, f"2-frame APPLY_FRAME early termination mismatch: {np.max(np.abs(co_d - co_e))}"
    bpy.data.objects.remove(sh_direct, do_unlink=True)
    bpy.data.objects.remove(sh_early2, do_unlink=True)

    # P1-12 & Round 5: duplicate parent (0,3) with BUTTON then STITCH + (1,4) STITCH -> (6,7) inherits BUTTON & NEVER enters weldable_stitches!
    from angelo_agent.studios.ipc_refine.transfer import _update_garment_metadata
    me_m = bpy.data.meshes.new("SeamInheritMesh")
    me_m["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [[0, 3], [1, 4]], "seam_pair_ids": ["placket_s", "side_s"],
        "weldable_stitches": [[0, 3], [1, 4]], "weldable_seam_ids": ["side_s", "side_s"],
        "sim_stitches": [[0, 3], [0, 3], [1, 4]], "stitch_kinds": ["BUTTON", "STITCH", "STITCH"],
        "stitch_rest": [0.02, 0.0, 0.0], "stitch_scale": [0.7, 1.0, 1.0], "stitch_seam_ids": ["placket_s", "side_s", "side_s"],
    })
    _update_garment_metadata(me_m, [(6, 0, 1), (7, 3, 4)], [(6, 7)], [[0, 1, 2]], [[0, 6, 2]], [0])
    gm_after = json.loads(str(me_m["angelo_garment_pattern"]))
    assert gm_after["stitch_kinds"][-1] == "BUTTON" and abs(gm_after["stitch_rest"][-1] - 0.02) < 1e-6
    assert [6, 7] not in gm_after["weldable_stitches"], "Duplicate BUTTON+STITCH parent must NOT leak into weldable_stitches"
    # R6-13: explicit button_pairs / zipper_pairs / closure_pairs exclusions propagate to midpoint (6,7) & block welding!
    for ex_key in ("button_pairs", "zipper_pairs", "closure_pairs"):
        me_m["angelo_garment_pattern"] = json.dumps({
            "seam_pairs": [[0, 3], [1, 4]], "weldable_stitches": [[0, 3], [1, 4]],
            "sim_stitches": [[0, 3], [1, 4]], "stitch_kinds": ["STITCH", "STITCH"],
            ex_key: [[0, 3]],
        })
        _update_garment_metadata(me_m, [(6, 0, 1), (7, 3, 4)], [(6, 7)], [[0, 1, 2]], [[0, 6, 2]], [0])
        gm_ex = json.loads(str(me_m["angelo_garment_pattern"]))
        assert [6, 7] in gm_ex[ex_key] and [6, 7] not in gm_ex["weldable_stitches"], f"{ex_key} leaked through midpoint!"
    # R6-13: dictionary-form closure_pairs [{"a": 0, "b": 3, "kind": "BUTTON"}] MUST propagate & block filter_weldable_seam_pairs!
    from angelo_agent.garment_darts import filter_weldable_seam_pairs
    me_m["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [[0, 3], [1, 4]], "weldable_stitches": [[0, 3], [1, 4]],
        "sim_stitches": [[0, 3], [1, 4]], "stitch_kinds": ["STITCH", "STITCH"],
        "closure_pairs": [{"a": 0, "b": 3, "kind": "BUTTON"}],
    })
    _update_garment_metadata(me_m, [(6, 0, 1), (7, 3, 4)], [(6, 7)], [[0, 1, 2]], [[0, 6, 2]], [0])
    gm_dc = json.loads(str(me_m["angelo_garment_pattern"]))
    assert [6, 7] not in gm_dc["weldable_stitches"]
    w_filt, _ = filter_weldable_seam_pairs(gm_dc)
    assert [6, 7] not in w_filt and [7, 6] not in w_filt, "Dict-form closure_pairs leaked through filter_weldable_seam_pairs!"
    # Round 8 P1-07: typed ZIPPER seam_pairs (no stitch_kinds) AND dict-form button_pairs MUST both block welding!
    for meta_case in (
        {"seam_pairs": [[0, 3, "ZIPPER"], [1, 4, "ZIPPER"]]},
        {"seam_pairs": [[0, 3], [1, 4]], "button_pairs": [{"a": 0, "b": 3}]},
    ):
        me_m["angelo_garment_pattern"] = json.dumps(meta_case)
        _update_garment_metadata(me_m, [(6, 0, 1), (7, 3, 4)], [(6, 7)], [[0, 1, 2]], [[0, 6, 2]], [0])
        gm_p7 = json.loads(str(me_m["angelo_garment_pattern"]))
        w_p7, _ = filter_weldable_seam_pairs(gm_p7)
        assert [6, 7] not in w_p7 and [7, 6] not in w_p7, f"P1-07 leaked through filter_weldable_seam_pairs: {meta_case}"
    bpy.data.meshes.remove(me_m)

    # P0-09: early termination with coupled_targets + POINT_CACHE_PC2 cleanly unpacks 3-tuple & finalizes ALL targets!
    sheet_early = _make_grid_mesh("RefineEarly", nx=4, ny=4, sx=0.4, sy=0.4, z=0.5, pin_row=True)
    sheet_early_2 = _make_grid_mesh("RefineEarlyCoupled", nx=4, ny=4, sx=0.4, sy=0.4, z=0.6, pin_row=True)
    early_z0 = float(np.mean([v.co.z for v in sheet_early.data.vertices]))
    early_res = run_multipass_ipc_refinement(
        sheet_early, scene, passes=3, max_increase=2.0, contact_gap_mm=90.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "coupled_targets": [sheet_early_2],
            "solver_mode": "IPC_EXACT", "fabric_preset": "SILK_CHIFFON",
            "frames": 4, "bake_mode": "APPLY_FRAME", "view_layer": layer,
        },
    )
    early_z1 = float(np.mean([v.co.z for v in sheet_early.data.vertices]))
    assert early_res["multipass_refinement"]["passes_executed"] == 1
    assert early_res["multipass_refinement"]["coarse_backup_saved"] is False
    assert early_res["bake_mode"] == "APPLY_FRAME" and early_z1 < early_z0 - 0.005
    for e_obj in (sheet_early, sheet_early_2):
        if e_obj.data.shape_keys is not None:
            assert not any(k.name.startswith("AngeloSim_F") for k in e_obj.data.shape_keys.key_blocks)
    # Also verify POINT_CACHE_PC2 early termination tuple unpack!
    with tempfile.TemporaryDirectory() as pc2_td:
        pc2_res = run_multipass_ipc_refinement(
            sheet_early, scene, passes=2, max_increase=2.0, contact_gap_mm=90.0,
            sim_runner=deformable_solver_ops.run_deformable_simulation,
            sim_kwargs={
                "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
                "fabric_preset": "SILK_CHIFFON", "frames": 3, "bake_mode": "POINT_CACHE_PC2",
                "cache_dir": pc2_td, "view_layer": layer,
            },
        )
        assert pc2_res["bake_mode"] == "POINT_CACHE_PC2" and Path(pc2_res["cache_path"]).is_file()
        from angelo_agent.deformable_pc2 import remove_owned
        remove_owned(sheet_early)
        assert sheet_early.modifiers.get("Angelo_SimCache") is None

    mp_res = run_multipass_ipc_refinement(
        sheet, scene, passes=2, max_increase=2.0, contact_gap_mm=1.0,
        sim_runner=deformable_solver_ops.run_deformable_simulation,
        sim_kwargs={
            "role": "CLOTH", "pin_group": "angelo_pin", "solver_mode": "IPC_EXACT",
            "fabric_preset": "SILK_CHIFFON", "frames": 6, "wind_strength": 6.0,
            "wind_dir": (0.0, 1.0, 0.2), "bake_mode": "APPLY_FRAME", "view_layer": layer,
        },
    )
    mpr = mp_res["multipass_refinement"]
    assert mpr["passes_executed"] == 2
    assert mpr["final_tris"] > orig_f_cnt, f"Expected refinement increase, got {mpr['final_tris']} vs {orig_f_cnt}"
    assert mpr["final_tris"] <= int(orig_f_cnt * 2.0 + 1)
    assert sheet.data.uv_layers.get("UVMap") is not None
    assert sheet.vertex_groups.get("angelo_pin") is not None
    assert sheet.data.shape_keys is not None and "ArtistLift" in sheet.data.shape_keys.key_blocks and "Angelo_Flare" in sheet.data.shape_keys.key_blocks
    # R6-10: extended negative shape-key value (-0.4 with slider_min=-1.0) MUST NOT be clamped to 0.0!
    assert abs(sheet.data.shape_keys.key_blocks["Angelo_Flare"].value - (-0.4)) < 1e-4
    assert abs(sheet.data.shape_keys.key_blocks["Angelo_Flare"].slider_min - (-1.0)) < 1e-4
    # P0-07 & Round 5: FACE custom attribute angelo_panel_id, .sculpt_face_set & .pn.UVMap preserved across refinement!
    pid_ref = sheet.data.attributes.get("angelo_panel_id")
    assert pid_ref is not None and pid_ref.domain == "FACE"
    pid_vals = np.empty(len(sheet.data.polygons), dtype=np.int32)
    pid_ref.data.foreach_get("value", pid_vals)
    assert int(pid_vals.min()) == 7 and int(pid_vals.max()) == 7
    fs_ref = sheet.data.attributes.get(".sculpt_face_set")
    assert fs_ref is not None and fs_ref.domain == "FACE"
    fs_ref_vals = np.empty(len(sheet.data.polygons), dtype=np.int32)
    fs_ref.data.foreach_get("value", fs_ref_vals)
    assert set(int(x) for x in fs_ref_vals) == {1, 2}, f"Expected both sculpt face sets {{1,2}} preserved, got {set(fs_ref_vals)}"
    pn_ref = sheet.data.attributes.get(".pn.UVMap")
    assert pn_ref is not None and pn_ref.domain == "CORNER"
    pn_ref_vals = np.empty(len(sheet.data.loops), dtype=np.bool_)
    pn_ref.data.foreach_get("value", pn_ref_vals)
    assert bool(np.any(pn_ref_vals)) and bool(np.any(~pn_ref_vals))
    assert any(e.use_seam for e in sheet.data.edges)
    # P1-12: trim tack remapped cleanly onto valid child triangle!
    tacks_after = json.loads(str(sheet.data["angelo_trim_tacks_v1"]))
    assert 0 <= tacks_after[0]["anchor_tri"] < len(sheet.data.polygons)
    assert abs(sum(tacks_after[0]["barycentric"]) - 1.0) < 1e-4

    # P0-08: post-refinement STRING POINT attr addition & FCurve interpolation edit MUST invalidate _mesh_digest!
    sheet.data.attributes.new(name="post_tag", type="STRING", domain="POINT")
    str_tamper_blocked = False
    try:
        restore_coarse_mesh_op(sheet, force=False)
    except ValueError:
        str_tamper_blocked = True
    assert str_tamper_blocked, "Expected _mesh_digest to block restore after post-refinement STRING POINT attr addition"
    sheet.data.attributes.remove(sheet.data.attributes["post_tag"])

    sk_al = sheet.data.shape_keys.key_blocks["ArtistLift"]
    sk_al.keyframe_insert("value", frame=1)
    anim_tamper_blocked = False
    try:
        restore_coarse_mesh_op(sheet, force=False)
    except ValueError:
        anim_tamper_blocked = True
    assert anim_tamper_blocked, "Expected _mesh_digest to block restore after post-refinement shape-key animation edit"
    # Verify SHAPE_KEYS playback animation survives coarse backup -> refine -> RESTORE_COARSE_MESH!
    sh_anim = _make_grid_mesh("RefineAnimPlayback", nx=4, ny=4, sx=0.5, sy=0.5, z=0.5, pin_row=True)
    deformable_solver_ops.run_deformable_simulation(
        sh_anim, scene, role="CLOTH", pin_group="angelo_pin", solver_mode="IPC_EXACT",
        fabric_preset="SILK_CHIFFON", frames=4, wind_strength=5.0, bake_mode="SHAPE_KEYS", view_layer=layer,
    )
    from angelo_agent.studios.ipc_refine.ops import refine_shells_from_animation
    ref_a = refine_shells_from_animation(sh_anim, max_increase=2.0, contact_gap_mm=1.0)
    assert ref_a["refined"] is True
    restore_coarse_mesh_op(sh_anim, force=True)
    ad_rst = getattr(sh_anim.data.shape_keys, "animation_data", None)
    assert ad_rst is not None and ad_rst.action is not None, "RESTORE_COARSE_MESH must restore SHAPE_KEYS Action!"
    fcs_rst = iter_action_fcurves(ad_rst.action, slot_handle=getattr(getattr(ad_rst, "action_slot", None), "handle", None))
    assert len(fcs_rst) >= 2, f"Expected restored SHAPE_KEYS playback FCurves, got {len(fcs_rst)}"
    bpy.data.objects.remove(sh_anim, do_unlink=True)
    # Also verify slider_max tamper check & consecutive refinement refusal.
    sheet.data.shape_keys.key_blocks["ArtistLift"].slider_max = 2.5
    tamper_blocked = False
    try:
        restore_coarse_mesh_op(sheet, force=False)
    except ValueError:
        tamper_blocked = True
    assert tamper_blocked, "Expected _mesh_digest to block restore after shape-key slider_max edit"
    consec_blocked = False
    try:
        run_multipass_ipc_refinement(
            sheet, scene, passes=2, max_increase=2.0,
            sim_runner=deformable_solver_ops.run_deformable_simulation,
            sim_kwargs={"role": "CLOTH", "solver_mode": "IPC_EXACT", "frames": 2, "view_layer": layer},
        )
    except ValueError:
        consec_blocked = True
    assert consec_blocked, "Expected consecutive refinement refusal on modified refined mesh"
    assert mpr["pass_receipts"][0]["crossings"] == 0

    # Round 5 P0-08: FREE Bézier handle move AND driver target retarget MUST invalidate _mesh_digest!
    from angelo_agent.studios.ipc_refine.backup import _mesh_digest
    d_obj = _make_grid_mesh("DigestProbe", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_obj.shape_key_add(name="Basis", from_mix=False)
    sk_dp = d_obj.shape_key_add(name="K", from_mix=False)
    sk_dp.value = 0.0; sk_dp.keyframe_insert("value", frame=1)
    sk_dp.value = 1.0; sk_dp.keyframe_insert("value", frame=10)
    ad_dp = d_obj.data.shape_keys.animation_data
    fc_dp = iter_action_fcurves(ad_dp.action, slot_handle=getattr(getattr(ad_dp, "action_slot", None), "handle", None))[0]
    kp0 = fc_dp.keyframe_points[0]
    kp0.handle_right_type = "FREE"
    kp0.handle_right = (3.0, 0.2)
    dig_h1 = _mesh_digest(d_obj)
    kp0.handle_right = (6.0, 0.9)
    dig_h2 = _mesh_digest(d_obj)
    assert dig_h1 != dig_h2, "Moving FREE Bézier handle MUST invalidate _mesh_digest!"
    # R6-02 / R6-04: FNGENERATOR (COS, amplitude=4.0), NOISE roughness, ENVELOPE reference_value digest & round-trip,
    # PLUS animated kb.value scrubbing MUST NOT falsely invalidate _mesh_digest!
    dig_scrub1 = _mesh_digest(d_obj)
    sk_dp.value = 0.777  # evaluated value changes when scrubbing animated key
    dig_scrub2 = _mesh_digest(d_obj)
    assert dig_scrub1 == dig_scrub2, "Scrubbing evaluated value of an animated shape key must NOT invalidate _mesh_digest!"
    fn_mod = fc_dp.modifiers.new(type="FNGENERATOR")
    fn_mod.function_type = "COS"
    fn_mod.amplitude = 2.0
    dig_fn1 = _mesh_digest(d_obj)
    fn_mod.amplitude = 4.0
    dig_fn2 = _mesh_digest(d_obj)
    assert dig_fn1 != dig_fn2, "FNGENERATOR amplitude edit MUST invalidate _mesh_digest!"
    ns_mod = fc_dp.modifiers.new(type="NOISE")
    ns_mod.roughness = 0.2
    dig_ns1 = _mesh_digest(d_obj)
    ns_mod.roughness = 0.8
    dig_ns2 = _mesh_digest(d_obj)
    assert dig_ns1 != dig_ns2, "NOISE roughness edit MUST invalidate _mesh_digest!"
    from angelo_agent.studios.ipc_refine.anim_backup import restore_sk_anim, serialize_sk_anim
    ser_fn = serialize_sk_anim(d_obj.data.shape_keys)
    d_obj2 = _make_grid_mesh("DigestProbe2", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_obj2.shape_key_add(name="Basis", from_mix=False); d_obj2.shape_key_add(name="K", from_mix=False)
    restore_sk_anim(d_obj2.data.shape_keys, ser_fn)
    ad_dp2 = d_obj2.data.shape_keys.animation_data
    fc_dp2 = iter_action_fcurves(ad_dp2.action, slot_handle=getattr(getattr(ad_dp2, "action_slot", None), "handle", None))[0]
    fn_rt = next(m for m in fc_dp2.modifiers if m.type == "FNGENERATOR")
    ns_rt = next(m for m in fc_dp2.modifiers if m.type == "NOISE")
    assert fn_rt.function_type == "COS" and abs(fn_rt.amplitude - 4.0) < 1e-5
    assert abs(ns_rt.roughness - 0.8) < 1e-5
    # Round 8 P1-01: tiny cubic GENERATOR coefficient 0 -> 1e-6 MUST invalidate _mesh_digest!
    gen_m = fc_dp.modifiers.new(type="GENERATOR")
    gen_m.poly_order = 3
    gen_m.coefficients[3] = 0.0
    dig_g1 = _mesh_digest(d_obj)
    gen_m.coefficients[3] = 1e-6
    dig_g2 = _mesh_digest(d_obj)
    assert dig_g1 != dig_g2, "P1-01: cubic GENERATOR coefficient 0 -> 1e-6 MUST invalidate _mesh_digest!"
    # Round 8 P1-02: sampled FCurve (convert_to_samples) MUST affect digest AND round-trip through serialize/restore!
    d_smp = _make_grid_mesh("SampledProbe", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_smp.shape_key_add(name="Basis", from_mix=False)
    sk_sp = d_smp.shape_key_add(name="K", from_mix=False)
    sk_sp.value = 0.0; sk_sp.keyframe_insert("value", frame=1)
    sk_sp.value = 1.0; sk_sp.keyframe_insert("value", frame=5)
    ad_sp = d_smp.data.shape_keys.animation_data
    fc_sp = iter_action_fcurves(ad_sp.action, slot_handle=getattr(getattr(ad_sp, "action_slot", None), "handle", None))[0]
    fc_sp.convert_to_samples(1, 5)
    # Round 9 P1-02: fractional sampled_points timings (1.0 - 2**-15) MUST invalidate digest & round-trip bit-for-bit!
    fc_sp.sampled_points[0].co = (1.0 - 2.0 ** -15, 0.25 + 2.0 ** -16)
    orig_spts_exact = [(float(sp.co[0]), float(sp.co[1])) for sp in fc_sp.sampled_points]
    dig_s1 = _mesh_digest(d_smp)
    ser_s = serialize_sk_anim(d_smp.data.shape_keys)
    fc_sp.sampled_points[0].co = (1.0, 0.25 + 2.0 ** -16)
    assert _mesh_digest(d_smp) != dig_s1, "Round 9 P1-02: sub-milliframe sampled_points timing edit MUST invalidate _mesh_digest!"
    d_smp2 = _make_grid_mesh("SampledProbe2", nx=2, ny=2, sx=0.2, sy=0.2, z=0.2)
    d_smp2.shape_key_add(name="Basis", from_mix=False); d_smp2.shape_key_add(name="K", from_mix=False)
    restore_sk_anim(d_smp2.data.shape_keys, ser_s)
    ad_sp2 = d_smp2.data.shape_keys.animation_data
    fc_sp2 = iter_action_fcurves(ad_sp2.action, slot_handle=getattr(getattr(ad_sp2, "action_slot", None), "handle", None))[0]
    rst_spts_exact = [(float(sp.co[0]), float(sp.co[1])) for sp in fc_sp2.sampled_points]
    assert rst_spts_exact == orig_spts_exact, f"Round 9 P1-02: exact sampled_points mismatch after round-trip: {rst_spts_exact} vs {orig_spts_exact}"
    bpy.data.objects.remove(d_smp, do_unlink=True); bpy.data.objects.remove(d_smp2, do_unlink=True)
    bpy.data.objects.remove(d_obj2, do_unlink=True)
    tgt_a = bpy.data.objects.new("DrvTgtA", None); tgt_b = bpy.data.objects.new("DrvTgtB", None)
    scene.collection.objects.link(tgt_a); scene.collection.objects.link(tgt_b)
    sk_dp2 = d_obj.shape_key_add(name="D", from_mix=False)
    fdrv = sk_dp2.driver_add("value")
    fdrv.driver.expression = "x"
    dvar = fdrv.driver.variables.new(); dvar.name = "x"; dvar.type = "SINGLE_PROP"
    dvar.targets[0].id = tgt_a; dvar.targets[0].data_path = "location.x"
    dig_d1 = _mesh_digest(d_obj)
    dvar.targets[0].id = tgt_b
    dig_d2 = _mesh_digest(d_obj)
    assert dig_d1 != dig_d2, "Retargeting driver variable target ID MUST invalidate _mesh_digest!"
    bpy.data.objects.remove(d_obj, do_unlink=True)
    bpy.data.objects.remove(tgt_a, do_unlink=True); bpy.data.objects.remove(tgt_b, do_unlink=True)
    return fs_init, layer, mpr, orig_co, orig_f_cnt, orig_v_cnt, pn_init, scene, sheet
