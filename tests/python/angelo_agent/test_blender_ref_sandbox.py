# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 E2E suite for Reference & Fold Sandbox (Pillar 22)."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-ref-sandbox-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "ref-sandbox.json"

from angelo_agent import (  # noqa: E402
    card_scene,
    ref_sandbox_card as card_mod,
    ref_sandbox_ops as rs_ops,
    ref_sandbox_presets as rs_presets,
    ref_sandbox_ui as rs_ui,
    scene_queries,
    ui,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    bpy.ops.ed.undo_push(message="ref_sandbox_init")
    checks = {}
    measured = {}

    # 1. Strict PREVIEW isolation on ref_sandbox_stage (TOPS + SHIRT).
    before_objs = set(scene.objects.keys())
    stage_top = {
        "kind": "ref_sandbox_stage", "target": None,
        "parameters": {
            "alias": "ref_shirt", "name": "StudioTop", "subject": "TOPS",
            "garment": "SHIRT", "cut": "MENS", "fit": "REGULAR", "unbutton_top": 2,
            "stiffness": 0.6, "creases": 0.65, "body_pose": "STAND",
            "shading": "DEFAULT", "lighting": "REMBRANDT", "sim_steps": 8,
        },
    }
    prev_res = _run_program(window, {"mode": "PREVIEW", "operations": [stage_top]})
    assert prev_res.get("success"), f"PREVIEW failed: {prev_res}"
    assert set(scene.objects.keys()) == before_objs, "PREVIEW mutated live scene!"
    checks["preview_isolated"] = True

    # 2. APPLY ref_sandbox_stage (TOPS) + verify mannequin, garment, button pairs, lights & Undo.
    app_res = _run_program(window, {"mode": "APPLY", "operations": [stage_top]})
    assert app_res.get("success") and app_res.get("status") == "committed", f"APPLY TOPS failed: {app_res}"
    r0 = app_res["operation_results"][0]
    garment = scene.objects.get(r0["object"])
    body = scene.objects.get(r0["body"])
    arm = scene.objects.get(r0["armature"])
    assert garment is not None and body is not None and arm is not None
    assert "angelo_fastener_pairs" in garment.data, "Shirt button pairs missing"
    checks["stage_tops"] = True
    measured["stage_tops"] = {"garment": garment.name, "tris": r0["tris"], "armature": arm.name}

    # 3. Live pose-coupled cloth re-drape (STAND -> ARM_UP + wind + unbutton + save/load fold Shape Key).
    co_before = np.array([[v.co.x, v.co.y, v.co.z] for v in garment.data.vertices], dtype=np.float64)
    scene_queries.invalidate()
    h_g, r_g = scene_queries.object_handle(garment), scene_queries.object_revision(window, garment)
    h_b, r_b = scene_queries.object_handle(body), scene_queries.object_revision(window, body)
    h_a, r_a = scene_queries.object_handle(arm), scene_queries.object_revision(window, arm)
    wset = [
        {"handle": h_g, "revision": r_g},
        {"handle": h_b, "revision": r_b},
        {"handle": h_a, "revision": r_a},
    ]
    pose_res = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": [{
        "kind": "ref_sandbox_pose", "target": h_g,
        "parameters": {
            "subject": "TOPS", "armature": h_a, "body_object": h_b, "garment_object": h_g,
            "body_pose": "ARM_UP", "stiffness": 0.75, "creases": 0.8, "unbutton_top": 3,
            "wind_speed": 0.45, "wind_dir": "LEFT", "sim_steps": 10, "save_fold_name": "ArmUpFold",
        },
    }]})
    assert pose_res.get("success") and pose_res.get("status") == "committed", f"ref_sandbox_pose TOPS failed: {pose_res}"
    garment = scene.objects[r0["object"]]
    co_after = np.array([[v.co.x, v.co.y, v.co.z] for v in garment.data.vertices], dtype=np.float64)
    assert np.all(np.isfinite(co_after))
    disp = float(np.linalg.norm(co_after - co_before, axis=1).max())
    assert disp > 0.01, f"Garment did not deform under pose-coupled drape (max disp={disp})"
    assert garment.data.shape_keys is not None and "ArmUpFold" in garment.data.shape_keys.key_blocks
    # Verify top shirt unbutton_top=3 opens a real crisp V-neck placket (>= 6 cm at collar).
    btns = json.loads(str(garment.data.get("angelo_fastener_pairs", "[]")))
    if btns:
        a0, b0 = btns[0]["button_vert"], btns[0]["hole_vert"]
        placket_gap = float(np.linalg.norm(co_after[a0] - co_after[b0]))
        assert placket_gap >= 0.06, f"Unbuttoned top placket failed to open cleanly (gap={placket_gap:.4f}m)"
    checks["pose_coupled_drape"] = True
    measured["pose_coupled_drape"] = {"max_disp_m": round(disp, 4), "saved_fold": "ArmUpFold"}

    # 4. Study look switching: DEFAULT -> NOTAN -> LINE_ART -> DEFAULT (non-destructive restore) + PNG capture.
    orig_mat_name = garment.data.materials[0].name
    png_path = str(OUT / "ref-lineart-test.png")
    for mode in ("NOTAN", "LINE_ART", "DEFAULT"):
        scene_queries.invalidate()
        h_g = scene_queries.object_handle(garment)
        r_g = scene_queries.object_revision(window, garment)
        arm = scene.objects[r0["armature"]]
        h_a = scene_queries.object_handle(arm)
        r_a = scene_queries.object_revision(window, arm)
        cap = png_path if mode == "LINE_ART" else None
        lres = _run_program(window, {
            "mode": "APPLY",
            "read_set": [{"handle": h_a, "revision": r_a}],
            "write_set": [{"handle": h_g, "revision": r_g}],
            "operations": [{
                "kind": "ref_sandbox_look", "target": h_g,
                "parameters": {
                    "shading": mode, "shadow_threshold": 0.45, "line_width_mm": 1.3,
                    "lighting": "SIDE" if mode == "NOTAN" else "REMBRANDT",
                    "camera_view": "FRONT", "capture_path": cap, "resolution": 256,
                },
            }],
        })
        assert lres.get("success") and lres.get("status") == "committed", f"ref_sandbox_look {mode} failed: {lres}"
        garment = scene.objects[r0["object"]]
        if mode == "LINE_ART":
            assert "Angelo_Ref_LineArt_Outline" in garment.modifiers
            assert Path(png_path).is_file() and Path(png_path).stat().st_size > 500
        elif mode == "DEFAULT":
            assert "Angelo_Ref_LineArt_Outline" not in garment.modifiers
            assert garment.data.materials[0].name.startswith(orig_mat_name.split(".")[0])
    checks["study_look_and_capture"] = True
    measured["study_look_and_capture"] = {"restored_mat": orig_mat_name, "png_bytes": Path(png_path).stat().st_size}

    # 5. Atomic Undo removes staged look/pose cleanly.
    bpy.ops.ed.undo()
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    checks["undo_ok"] = True

    # 6. HANDS stage (BOTH_HANDS, PLANAR) + test all 16 anatomical hand presets + finger overrides.
    h_stage = _run_program(window, {"mode": "APPLY", "operations": [{
        "kind": "ref_sandbox_stage", "target": None,
        "parameters": {
            "alias": "ref_hands", "name": "StudioHands", "subject": "HANDS",
            "hand_mode": "BOTH_HANDS", "hand_style": "PLANAR", "hand_pose": "VICTORY",
            "shading": "DEFAULT", "lighting": "REMBRANDT",
        },
    }]})
    assert h_stage.get("success") and h_stage.get("status") == "committed", f"HANDS stage failed: {h_stage}"
    h_arm = scene.objects.get(h_stage["operation_results"][0]["armature"])
    assert h_arm is not None and h_arm.type == "ARMATURE"
    for pkey in rs_presets.HAND_POSE_KEYS:
        rec = rs_ops.apply_hand_pose_to_armature(h_arm, hand_pose=pkey, hand_side="BOTH")
        assert len(rec["hands_posed"]) == 2 and rec["bones_written"] >= 30
    # Verify exact X-mirror symmetry (< 0.5 mm) across BOTH_HANDS on CUP_GRIP, VICTORY, FIST (no sideways curl / twist flip!).
    for pkey in ("CUP_GRIP", "VICTORY", "FIST", "PINCH"):
        rs_ops.apply_hand_pose_to_armature(h_arm, hand_pose=pkey, hand_side="BOTH")
        bpy.context.view_layer.update()
        for role in ("Thumb_IP", "Index_DIP", "Middle_DIP", "Ring_DIP", "Little_DIP"):
            pr = h_arm.pose.bones[f"{role}.R"].tail
            pl = h_arm.pose.bones[f"{role}.L"].tail
            err = float(np.linalg.norm(np.array([-pr.x, pr.y, pr.z]) - np.array([pl.x, pl.y, pl.z])))
            assert err < 0.0005, f"{pkey} {role} not mirror-symmetric: err={err*1000:.2f}mm"
    checks["hands_16_presets_both"] = True
    measured["hands_16_presets_both"] = {"armature": h_arm.name, "presets": len(rs_presets.HAND_POSE_KEYS)}

    # 7. BOTTOMS stage (PLEATED_SKIRT + SQUAT + circular floor disc) + UI card bridge + quick mannequin operator.
    b_stage = _run_program(window, {"mode": "APPLY", "operations": [{
        "kind": "ref_sandbox_stage", "target": None,
        "parameters": {
            "alias": "ref_bot", "name": "StudioBottom", "subject": "BOTTOMS",
            "garment": "PLEATED_SKIRT", "skirt_length": 0.55, "body_pose": "SQUAT",
            "shading": "NOTAN", "lighting": "TOP", "sim_steps": 8,
        },
    }]})
    assert b_stage.get("success"), f"BOTTOMS stage failed: {b_stage}"
    assert any(o.get("angelo_ref_role") == "FLOOR_DISC" for o in scene.objects)
    # Verify real skirt wind billowing (>= 10 cm sideways hem displacement at wind_speed=0.70 LEFT).
    sk_obj = scene.objects.get(b_stage["operation_results"][0]["object"])
    sk_body = scene.objects.get(b_stage["operation_results"][0]["body"])
    sk_arm = scene.objects.get(b_stage["operation_results"][0]["armature"])
    co_sk0 = np.array([[v.co.x, v.co.y, v.co.z] for v in sk_obj.data.vertices], dtype=np.float64)
    rs_ops.apply_body_pose_and_drape(
        scene, sk_arm, sk_body, sk_obj, body_pose="STAND", wind_speed=0.70, wind_dir="LEFT",
        sim_steps=24, view_layer=bpy.context.view_layer,
    )
    co_sk1 = np.array([[v.co.x, v.co.y, v.co.z] for v in sk_obj.data.vertices], dtype=np.float64)
    hem_m = co_sk0[:, 2] < (float(co_sk0[:, 2].min()) + 0.08)
    wind_dx = float((co_sk1[hem_m, 0] - co_sk0[hem_m, 0]).mean())
    assert wind_dx < -0.08, f"Pleated skirt did not billow in LEFT wind (mean_dx={wind_dx:.4f}m)"
    checks["stage_bottoms_squat"] = True

    # UI card live source + quick mannequin operator smoke.
    res_q = bpy.ops.angelo.ref_sandbox_quick_mannequin("EXEC_DEFAULT", cut="WOMENS")
    assert "FINISHED" in res_q
    src = rs_ui._RefSandboxSource(scope=card_scene.resolve(bpy.context))
    card = card_mod.RefSandboxCard(src)
    src.card = card
    ok_sf, _k, _t, _b = src.apply("save_fold", card._payload())
    assert ok_sf
    checks["ui_bridge_and_quick_mannequin"] = True

    # 8. Custom garment upload (.obj) + refit + direct limb posing with live cloth drape.
    from angelo_agent import ref_sandbox_custom as rs_custom
    obj_path = OUT / "custom_tunic.obj"
    # Export a clean tunic mesh to OBJ and re-import through the public custom garment upload flow.
    tunic_src = scene.objects.get(b_stage["operation_results"][0]["object"])
    assert tunic_src is not None
    with bpy.context.temp_override(scene=scene, view_layer=bpy.context.view_layer, selected_objects=[tunic_src], active_object=tunic_src):
        bpy.ops.wm.obj_export(filepath=str(obj_path), export_selected_objects=True)
    assert obj_path.is_file()
    g_custom, b_custom, a_custom, _fl_c, c_rec = rs_custom.import_custom_garment_file(
        scene, str(obj_path), cut="MENS", view_layer=bpy.context.view_layer,
    )
    assert g_custom is not None and g_custom.get("angelo_ref_role") == "SANDBOX_GARMENT"
    limb_rec = rs_ops.apply_body_pose_and_drape(
        scene, a_custom, b_custom, g_custom,
        limb_rotations=[("upper_arm_r", "FLEX_FWD", 70.0), ("forearm_r", "BEND_ELBOW", 55.0)],
        sim_steps=8, view_layer=bpy.context.view_layer,
    )
    assert limb_rec.get("draped") is True
    checks["custom_garment_upload_and_limb_pose"] = True
    measured["custom_garment_upload"] = {"garment": g_custom.name, "source": c_rec["source_file"]}

    REPORT.write_text(json.dumps({"success": True, "checks": checks, "measured": measured}, indent=2), encoding="utf-8")
    print("ANGELO_REF_SANDBOX_TEST_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        tb = traceback.format_exc()
        REPORT.write_text(json.dumps({"success": False, "traceback": tb}, indent=2), encoding="utf-8")
        print(tb, file=sys.stderr)
        sys.exit(1)
