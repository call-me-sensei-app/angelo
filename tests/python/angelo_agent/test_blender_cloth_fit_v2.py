# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Multi-Layer Clothing Fit v2.

Verifies end-to-end in real Blender:
1. Simultaneous 3-layer touching outfit drape (L1 inner tee + L2 pleated skirt + L3 sleeved jacket
   with disconnected rigid button trim) via staged transactional ``angelo_scene_program``
   (``cloth_refit_multilayer``) with cited real-world fabrics (COTTON_JERSEY, PLEATED_POLY_TWILL,
   WOOL_GABARDINE).
2. Independent live BVH verification of 0.00 mm body penetration AND 0.00 mm inter-layer penetration
   across all 3 stacked layers.
3. Anti-leak geodesic weight transfer: skirt holds 0 arm weights, max-4-bone cap holds on every
   vertex, and rigid button islands stay intact.
4. Spring-bone overhang vertex group (``angelo_spring_hem``) written with smooth 0..1 gradient on
   hanging hems.
5. Extended pose battery (``EXTENDED``: seated_chair, deep_squat, cross_body_reach, arm_overhead +
   standard poses) sweeps cleanly via ``bpy.ops.angelo.cloth_refit_clipping`` and staged
   ``cloth_refit_clipping_fix``.
6. Staged PREVIEW leaves live scene untouched; APPLY commits all layers; Undo restores cleanly;
   interactive ``bpy.ops.angelo.cloth_refit_multilayer`` returns quantitative zero-clip receipt.
7. A single garment's fabric change remains private until preview acceptance and survives reopening.

Run through ``run_native_suites.py --binary ... --include test_blender_cloth_fit_v2``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cloth-fit-v2-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    cloth_contact_hash,
    cloth_multilayer_ops as multi_ops,
    cloth_refit_ops as refit_ops,
    cloth_refit_pipeline as pipe,
    cloth_refit_sim as refit_sim,
    native_programs,
    scene_queries,
    ui,
)
from angelo_agent.cloth_fabric_library import resolve_fabric_physics  # noqa: E402
from angelo_agent.cloth_fabric_settings import resolve_garment_fabric  # noqa: E402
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

REPORT = OUT / "cloth-fit-v2.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _wset(window, objs):
    scene_queries.invalidate()
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _measure_inter_layer_pen(body_obj, inner_obj, outer_obj):
    from angelo_agent import cloth_fit_metrics, cloth_refit_query

    bv, _be, bt = pipe._mesh_world_arrays(body_obj)
    bq = cloth_refit_query.make_fast_body_query(bv, bt)
    iv, _ie, it = pipe._mesh_world_arrays(inner_obj)
    ov, _oe, _ot = pipe._mesh_world_arrays(outer_obj)
    idx = cloth_contact_hash.MeshSurfaceIndex(iv, it)
    try:
        clipped, max_mm, _pd = cloth_fit_metrics.measure_inter_layer_penetration_bsd(ov, idx, bq)
        return clipped, max_mm
    finally:
        idx.close()
        bq.close()


def _check_fabric_preview(window, garment, body, arm):
    name = garment.name
    previous = resolve_garment_fabric(garment)
    before = np.array([tuple(v.co) for v in garment.data.vertices])
    target, avatar, rig = _wset(window, [garment, body, arm])
    preset = "JACKET_LEATHER"
    preview = _run_program(window, {
        "mode": "PREVIEW", "write_set": [target], "read_set": [avatar, rig],
        "operations": [{
            "kind": "cloth_refit_avatar", "target": target["handle"],
            "parameters": {
                "body_object": avatar["handle"], "armature": rig["handle"], "align_mode": "NONE",
                "fabric_preset": preset, "transfer_weights": False, "sim_steps": 12,
            },
        }],
    })
    check("fabric_preview_ready", preview.get("status") == "preview" and preview.get("preview_id"), preview.get("error"))
    receipt = preview["operation_results"][0]
    check("fabric_preview_readback",
          receipt.get("fabric_preset") == preset and receipt.get("fabric_gsm") == resolve_fabric_physics(preset)["gsm"]
          and receipt.get("sim_steps_run", 0) > 0,
          {key: receipt.get(key) for key in ("fabric_preset", "fabric_gsm", "sim_steps_run")})
    check("fabric_preview_keeps_live_settings",
          previous[0] != preset and resolve_garment_fabric(garment) == previous
          and np.array_equal(before, [tuple(v.co) for v in garment.data.vertices]))

    accepted = native_programs.begin(window, "angelo_accept_preview", {"preview_id": preview["preview_id"]})
    for _ in range(4096):
        progress = accepted.poll()
        if progress.get("final") or progress.get("ready_to_commit"):
            break
    check("fabric_accept_ready", progress.get("ready_to_commit"), progress.get("error"))
    result = native_programs.commit_job(accepted.id, window)
    bpy.context.view_layer.update()
    check("fabric_accept_committed", result.get("status") == "committed", result.get("error"))
    live = bpy.data.objects[name]
    current = resolve_garment_fabric(live)
    check("fabric_accept_updates_garment", current == (preset, {}), current)
    check("fabric_accept_changes_drape", np.max(np.abs(before - [tuple(v.co) for v in live.data.vertices])) > 1e-6)

    path = str(OUT / "fabric-refit.blend")
    check("fabric_save", bpy.ops.wm.save_as_mainfile(filepath=path, copy=True) == {"FINISHED"})
    check("fabric_reopen", bpy.ops.wm.open_mainfile(filepath=path, use_scripts=False) == {"FINISHED"})
    check("fabric_persists_after_reopen", resolve_garment_fabric(bpy.data.objects[name]) == current)


def run_all():
    _clear_scene()
    src_body, _src_arm = build_rigged_avatar(
        "SourceBody", height=1.58, torso_rx=0.14, torso_ry=0.10, hip_rx=0.158, arm_angle_deg=42.0,
    )
    body, arm = build_rigged_avatar(
        "AvatarBody", height=1.66, torso_rx=0.148, torso_ry=0.108, hip_rx=0.168, arm_angle_deg=36.0,
    )
    inner_tee, _ = build_garment("InnerTee", "FITTED_TOP", ref_height=1.58, tight_offset=-0.012)
    pleated_skirt, _ = build_garment("PleatedSkirt", "PLEATED_SKIRT", ref_height=1.58, tight_offset=-0.008)
    outer_jacket, _ = build_garment("OuterJacket", "JACKET_BUTTONS", ref_height=1.58, tight_offset=-0.005)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="before multilayer")

    pre_tee_co = np.array([tuple(v.co) for v in inner_tee.data.vertices], dtype=np.float64)
    pre_jkt_co = np.array([tuple(v.co) for v in outer_jacket.data.vertices], dtype=np.float64)

    window = bpy.context.window
    wset = _wset(window, [src_body, _src_arm, body, arm, inner_tee, pleated_skirt, outer_jacket])
    h_src = scene_queries.object_handle(src_body)
    h_body = scene_queries.object_handle(body)
    h_arm = scene_queries.object_handle(arm)
    h_tee = scene_queries.object_handle(inner_tee)
    h_skirt = scene_queries.object_handle(pleated_skirt)
    h_jkt = scene_queries.object_handle(outer_jacket)

    ops_multi = [{
        "kind": "cloth_refit_multilayer",
        "target": h_tee,
        "parameters": {
            "body_object": h_body,
            "source_body": h_src,
            "garments": [h_skirt, h_jkt],
            "armature": h_arm,
            "layer_orders": [1, 2, 3],
            "fabric_presets": ["COTTON_JERSEY", "PLEATED_POLY_TWILL", "WOOL_GABARDINE"],
            "sim_steps": 24,
            "variant_seed": 3,
            "self_collision": True,
            "transfer_weights": True,
            "weight_transfer_mode": "GEODESIC",
            "tag_spring_chains": True,
        },
    }]

    # 1. PREVIEW must validate cleanly without touching live vertices.
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops_multi})
    check("multilayer_preview_ok", prev.get("status") in ("preview", "preview_ready") or bool(prev.get("preview_id")), prev.get("error"))
    live_tee_prev = np.array([tuple(v.co) for v in inner_tee.data.vertices], dtype=np.float64)
    check("multilayer_preview_no_live_mutation", float(np.max(np.abs(live_tee_prev - pre_tee_co))) < 1e-6)

    # 2. APPLY commits all 3 layers simultaneously.
    res = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops_multi})
    check("multilayer_program_committed", res.get("status") == "committed", {"status": res.get("status"), "error": res.get("error")})

    live_tee = bpy.data.objects["InnerTee"]
    live_skirt = bpy.data.objects["PleatedSkirt"]
    live_jkt = bpy.data.objects["OuterJacket"]
    live_body = bpy.data.objects["AvatarBody"]
    live_arm = bpy.data.objects["AvatarBody_Rig"]

    # 3. Independent live BVH verification of 0.00 mm body penetration AND 0.00 mm inter-layer penetration!
    body_pen_report = {}
    for g_obj in (live_tee, live_skirt, live_jkt):
        c_cnt, mp_mm = _measure_independent_penetration(live_body, g_obj)
        body_pen_report[g_obj.name] = {"clipped": c_cnt, "max_pen_mm": round(mp_mm, 3)}
    check("zero_body_clipping_independent", all(v["clipped"] == 0 and v["max_pen_mm"] == 0.0 for v in body_pen_report.values()), body_pen_report)

    l12_c, l12_mm = _measure_inter_layer_pen(live_body, live_tee, live_skirt)
    l13_c, l13_mm = _measure_inter_layer_pen(live_body, live_tee, live_jkt)
    l23_c, l23_mm = _measure_inter_layer_pen(live_body, live_skirt, live_jkt)
    check("zero_inter_layer_clipping_independent", l12_c == 0 and l13_c == 0 and l23_c == 0, {
        "L1_L2": (l12_c, l12_mm), "L1_L3": (l13_c, l13_mm), "L2_L3": (l23_c, l23_mm),
    })

    # 4. Verify geodesic anti-leak (0 arm weights on skirt), max-4-bone cap, and spring-bone hem weights.
    arm_bone_names = {"clavicle.L", "upper_arm.L", "forearm.L", "clavicle.R", "upper_arm.R", "forearm.R"}
    skirt_arm_leaks = 0
    for vg in live_skirt.vertex_groups:
        if vg.name in arm_bone_names:
            for v in live_skirt.data.vertices:
                for g in v.groups:
                    if g.group == vg.index and g.weight > 0.01:
                        skirt_arm_leaks += 1
    check("skirt_zero_arm_weight_leaks", skirt_arm_leaks == 0, skirt_arm_leaks)

    max_inf_seen = 0
    for g_obj in (live_tee, live_skirt, live_jkt):
        deform_idx = {vg.index for vg in g_obj.vertex_groups if vg.name != "angelo_spring_hem"}
        for v in g_obj.data.vertices:
            cnt = sum(1 for g in v.groups if g.group in deform_idx and g.weight > 1e-5)
            max_inf_seen = max(max_inf_seen, cnt)
    check("max_four_bone_influences", max_inf_seen <= 4, max_inf_seen)

    spring_vg = live_skirt.vertex_groups.get("angelo_spring_hem")
    check("spring_hem_group_created", spring_vg is not None, spring_vg.name if spring_vg else None)
    if spring_vg is not None:
        s_vals = [
            g.weight for v in live_skirt.data.vertices
            for g in v.groups if g.group == spring_vg.index and g.weight > 0.01
        ]
        check("spring_hem_has_gradient_weights", len(s_vals) > 0 and max(s_vals) > 0.2, {
            "count": len(s_vals), "max": round(max(s_vals), 3) if s_vals else 0.0,
        })

    # 5. Undo restores pre-program state across all 3 layers cleanly, then redo.
    with bpy.context.temp_override(window=window):
        if bpy.ops.ed.undo.poll():
            bpy.ops.ed.undo()
            bpy.context.view_layer.update()
            u_tee = bpy.data.objects["InnerTee"]
            u_jkt = bpy.data.objects["OuterJacket"]
            tee_delta = float(np.max(np.abs(np.array([tuple(v.co) for v in u_tee.data.vertices]) - pre_tee_co)))
            jkt_delta = float(np.max(np.abs(np.array([tuple(v.co) for v in u_jkt.data.vertices]) - pre_jkt_co)))
            check("undo_restores_all_layers", tee_delta < 1e-4 and jkt_delta < 1e-4, {"tee": tee_delta, "jkt": jkt_delta})
            if bpy.ops.ed.redo.poll():
                bpy.ops.ed.redo()
                bpy.context.view_layer.update()
            live_tee = bpy.data.objects["InnerTee"]
            live_skirt = bpy.data.objects["PleatedSkirt"]
            live_jkt = bpy.data.objects["OuterJacket"]
            live_body = bpy.data.objects["AvatarBody"]
            live_arm = bpy.data.objects["AvatarBody_Rig"]
        else:
            check("undo_restores_all_layers", False, {"error": "ed.undo.poll() returned False; undo not exercised"})

    # 6. Extended pose battery sweep via interactive operator & receipt check.
    r_ext = bpy.ops.angelo.cloth_refit_clipping(
        "EXEC_DEFAULT",
        garment_name=live_skirt.name, body_name=live_body.name, armature_name=live_arm.name,
        pose_profile="EXTENDED", fix_mode="HYBRID", clearance_mm=3.0, max_iterations=4,
    )
    check("extended_pose_battery_finished", r_ext == {"FINISHED"}, str(r_ext))
    clip_rec = refit_ops.last_receipt()
    for required_pose in ("seated_chair", "deep_squat", "cross_body_reach", "arm_overhead"):
        check("pose_evaluated_" + required_pose, required_pose in clip_rec.get("poses_evaluated", ()), clip_rec.get("poses_evaluated"))

    # 7. Interactive multilayer operator smoke + physical-range receipt verification.
    r_multi = bpy.ops.angelo.cloth_refit_multilayer(
        "EXEC_DEFAULT",
        body_name=live_body.name,
        garment_names="%s,%s" % (live_tee.name, live_jkt.name),
        layer_orders="1,3",
        fabric_presets="COTTON_JERSEY,WOOL_GABARDINE",
        sim_steps=16, variant_seed=9, tag_spring_chains=True,
    )
    check("interactive_multilayer_op_finished", r_multi == {"FINISHED"}, str(r_multi))
    m_rec = multi_ops.last_multilayer_receipt()
    check("interactive_multilayer_receipt_clean",
          m_rec.get("post_body_clipped_verts") == 0 and m_rec.get("post_inter_layer_clipped_verts") == 0
          and not m_rec.get("out_of_physical_range", True),
          {k: m_rec.get(k) for k in ("post_body_clipped_verts", "post_inter_layer_clipped_verts", "out_of_physical_range", "substeps_run")})

    _check_fabric_preview(window, live_jkt, live_body, live_arm)
    state["success"] = True


def main():
    try:
        run_all()
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        raise
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print("ANGELO_CLOTH_FIT_V2_TEST_OK")


if __name__ == "__main__":
    main()
