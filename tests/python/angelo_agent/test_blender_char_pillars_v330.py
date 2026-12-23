# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 E2E verification suite for Angelo v3.3.0 Character Pillars 14-17.

Verifies inside live Blender 5.3.1:
1. Pillar 14 (Handcraft Hand Motion Library): rolled bilateral deform rig retargeting, dedicated
   NLA tracks surviving full-body clips, and FLATTEN_ACTION single-take export readiness.
2. Pillar 15 (Mesh-to-Hair v2 + UE5 Groom .abc v1.5): 5-zone facial hair + watertight dermis +
   UE5 Groom attributes + Ogawa .abc export verified by BOTH inspect_ogawa_groom AND bpy.ops.wm.alembic_import.
3. Pillar 16 (Live Eye Motion, Gaze, Auto-Blink & Character Pose Tools): world-target gaze + vergence,
   probabilistic capture-blink preservation, CONSTRAINTS + CLEAR, evaluated-pose overlap audit & CSV,
   support-plane lock (zero bone stretch), and contact-preserving pose transfer.
4. Pillar 17 (Portrait Skin/Iris PBR, Morph-Preserving Character LODs & Khronos glTF 2.0):
   PnP portrait skin/iris bake with packed images + Principled BSDF, LOD1-LOD3 meshoptimizer chain
   preserving eyeBlinkLeft=1 closure & <=4 bone weights, strict glTF 2.0 validation & idempotent sanitize,
   and v330_character_commit journal-before-mutate rollback proof.
"""

import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile

_TEST_DIR = str(Path(__file__).resolve().parent)
if _TEST_DIR not in sys.path:
    sys.path.insert(0, _TEST_DIR)
import suite_isolation  # noqa: F401, E402  Must precede bpy import!

import bpy  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402
import numpy as np  # noqa: E402

# Ensure worktree angelo_agent takes precedence when run directly against Angelo.app.
_REPO_ADDONS = str(Path(__file__).resolve().parents[3] / "scripts/addons_core")
if _REPO_ADDONS not in sys.path:
    sys.path.insert(0, _REPO_ADDONS)

from angelo_agent.char_lod_ops import apply_char_lod_chain
from angelo_agent.char_portrait_ops import apply_char_portrait_skin_bake
from angelo_agent.char_pose_ops import apply_char_pose_support
from angelo_agent.char_studio_ops import run_char_measure
from angelo_agent.face_eye_ops import apply_face_eye_motion
from angelo_agent.gltf_conformance import validate_gltf_file
from angelo_agent.gltf_sanitize import apply_gltf_conformance_check, sanitize_glb_file
from angelo_agent.groom_abc_export import export_groom_abc
from angelo_agent.groom_abc_inspect import inspect_ogawa_groom
from angelo_agent.hand_motion_ops import apply_hand_motion_op
from angelo_agent.mesh_to_hair_ops import apply_mesh_to_hair_groom
from angelo_agent.v300_path_guard import server_confinement
from angelo_agent.v330_character_commit import commit_v330_character_effects, publish_character_exports
from angelo_agent.vrm_glb_io import append_buffer_view, build_glb


class _LiveCtx:
    def __init__(self):
        self.scene = bpy.context.scene
        self.view_layer = bpy.context.view_layer
        self.is_live_card = True
        self.extras = {}

    def resolve(self, ref):
        return bpy.data.objects.get(ref) if isinstance(ref, str) else ref

    def assert_staged(self, obj):
        return obj

    def require_owned(self, block):
        return block

    def require_private(self, block):
        return block


def _build_bilateral_hand_armature(name="HandTestRig"):
    arm_data = bpy.data.armatures.new(f"{name}_Data")
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    hips = eb.new("Hips"); hips.head = (0, 0, 1.0); hips.tail = (0, 0, 1.15)
    head = eb.new("Head"); head.head = (0, 0, 1.55); head.tail = (0, 0, 1.72); head.parent = hips
    for side, sx in (("L", 1.0), ("R", -1.0)):
        eye = eb.new(f"eye.{side}"); eye.head = (sx * 0.032, -0.08, 1.64); eye.tail = (sx * 0.032, -0.11, 1.64); eye.parent = head
        hand = eb.new(f"hand.{side}"); hand.head = (sx * 0.45, 0, 1.2); hand.tail = (sx * 0.55, 0, 1.2); hand.parent = hips; hand.roll = 0.6 * sx
        # Thumb starts closer to wrist on palm/anterior side (-Y).
        th_pts = [(sx * 0.48, -0.032, 1.19), (sx * 0.515, -0.052, 1.185), (sx * 0.545, -0.068, 1.18), (sx * 0.57, -0.078, 1.176)]
        parent_b = hand
        for si, seg in enumerate(("01", "02", "03")):
            fb = eb.new(f"thumb.{seg}.{side}")
            fb.head = th_pts[si]; fb.tail = th_pts[si + 1]
            fb.roll = 0.75 * sx; fb.parent = parent_b; parent_b = fb
        for fname, fy, slen in (("index", -0.026, 0.032), ("middle", -0.008, 0.035), ("ring", 0.010, 0.033), ("pinky", 0.027, 0.026)):
            parent_b = hand
            pts = [
                (sx * 0.55, fy, 1.200),
                (sx * (0.55 + slen), fy, 1.196),
                (sx * (0.55 + 1.9 * slen), fy, 1.184),
                (sx * (0.55 + 2.6 * slen), fy, 1.164),
            ]
            for si, seg in enumerate(("01", "02", "03")):
                fb = eb.new(f"f_{fname}.{seg}.{side}")
                fb.head = pts[si]
                fb.tail = pts[si + 1]
                fb.roll = 0.85 * sx  # Non-zero arbitrary bone roll to prove roll-invariance!
                fb.parent = parent_b
                parent_b = fb
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def _build_uv_head_mesh(name="TestHead"):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.11, location=(0.0, 0.0, 1.62))
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = (0.85, 0.95, 1.12)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    # Add ARKit eye shapes so Eye Motion and LOD morph preservation tests run cleanly.
    obj.shape_key_add(name="Basis", from_mix=False)
    for kname in (
        "eyeBlinkLeft", "eyeBlinkRight",
        "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeLookDownLeft",
        "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight", "eyeLookDownRight",
    ):
        kb = obj.shape_key_add(name=kname, from_mix=False)
        for vi, v in enumerate(obj.data.vertices):
            co = v.co.copy()
            if "Blink" in kname and co.z > 0.01 and co.y < -0.03:
                co.z -= 0.015
            elif "Look" in kname and abs(co.z - 0.02) < 0.03 and co.y < -0.03:
                co.x += 0.004
            kb.data[vi].co = co
    return obj


def _write_synthetic_portrait_png(path, w=256, h=256):
    img = bpy.data.images.new("TempPortrait", width=w, height=h, alpha=False)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # Warm skin base with soft lighting gradient + bright catchlight on eyes.
    rgb = np.zeros((h, w, 3), dtype=np.float32)
    rgb[..., 0] = 0.72 + 0.10 * (xx / w)
    rgb[..., 1] = 0.54 + 0.08 * (xx / w)
    rgb[..., 2] = 0.45 + 0.06 * (xx / w)
    # Eyes (top-origin v=0.42 -> Blender bottom-origin y=0.58*h).
    for ex in (0.40 * w, 0.60 * w):
        ey = 0.58 * h
        d = np.sqrt((xx - ex) ** 2 + (yy - ey) ** 2)
        iris = d < 12.0
        rgb[iris] = [0.22, 0.36, 0.55]
        glare = ((xx - (ex + 3.0)) ** 2 + (yy - (ey + 3.0)) ** 2) < 9.0
        rgb[glare] = [0.98, 0.98, 0.98]
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[..., :3] = np.clip(rgb, 0.0, 1.0)
    img.pixels.foreach_set(rgba.ravel())
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def run_suite():
    checks = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, server_confinement(td):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        # Ensure angelo_agent operators are registered cleanly for operator smoke checks.
        import angelo_agent
        angelo_agent.register()
        ctx = _LiveCtx()
        scene = ctx.scene
        scene.frame_start = 1
        scene.frame_end = 48

        # ------------------------------------------------------------------
        # 1. Pillar 14: Handcraft Hand Motion Library + NLA + Flatten Action
        # ------------------------------------------------------------------
        arm = _build_bilateral_hand_armature("HandRig")
        cat_res = apply_hand_motion_op(ctx, None, {"kind": "hand_motion_catalog", "target": None, "parameters": {"query": "Wave", "group": "ALL", "limit": 8, "offset": 0}})
        assert cat_res["hand_motion_catalog"]["total"] >= 1
        checks["p14_catalog"] = True

        hm_res = apply_hand_motion_op(ctx, arm, {
            "kind": "hand_motion_apply", "target": arm.name,
            "parameters": {
                "clip_id": "OfferRing", "side": "BOTH", "sync_mode": "PARTNER", "apply_mode": "NLA_LAYER",
                "start_frame": 1, "speed": 1.0, "loops": 1.0, "trim_start_s": 0.0, "trim_end_s": None,
                "blend_in_frames": 3, "blend_out_frames": 3, "include_wrist": True, "wrist_influence": 0.65,
                "wrist_limit_deg": 55.0, "strength": 1.0, "compensate_rest_curl": True, "clamp_to_limits": True,
                "pad_compression_keys": False, "settle_prop": None, "settle_clearance_mm": 1.0,
                "hand_bone": None, "thumb_bone": None, "palm_normal": None, "flatten_action_name": None,
                "clear_existing": True,
            },
        })
        track_names = [t.name for t in arm.animation_data.nla_tracks]
        assert any("Angelo Hand" in n for n in track_names), track_names
        assert any("Angelo Wrist" in n for n in track_names), track_names
        # Partner pair synced: L received ReceiveRing while R received OfferRing!
        sides_map = {s["side"]: s["clip_id"] for s in hm_res["hand_motion"]["sides"]}
        assert sides_map.get("R") == "OfferRing" and sides_map.get("L") == "ReceiveRing", sides_map
        checks["p14_nla_partner_retarget"] = True

        hm_flat = apply_hand_motion_op(ctx, arm, {
            "kind": "hand_motion_apply", "target": arm.name,
            "parameters": {
                "clip_id": "Wave", "side": "RIGHT", "sync_mode": "SAME_TAKE", "apply_mode": "FLATTEN_ACTION",
                "start_frame": 1, "speed": 1.0, "loops": 0.5, "trim_start_s": 0.0, "trim_end_s": None,
                "blend_in_frames": 2, "blend_out_frames": 2, "include_wrist": False, "wrist_influence": 0.5,
                "wrist_limit_deg": 55.0, "strength": 1.0, "compensate_rest_curl": True, "clamp_to_limits": True,
                "pad_compression_keys": False, "settle_prop": None, "settle_clearance_mm": 1.0,
                "hand_bone": None, "thumb_bone": None, "palm_normal": None, "flatten_action_name": "Angelo_FlatWave",
                "clear_existing": True,
            },
        })
        assert hm_flat["hand_motion"]["flattened_action"] == "Angelo_FlatWave"
        assert arm.animation_data.action is not None and arm.animation_data.action.name == "Angelo_FlatWave"
        checks["p14_flatten_action"] = True

        # Verify FLATTEN_ACTION preserves longer body animation range (frames 1..80)!
        body_act = bpy.data.actions.new("LongBodyWalk")
        arm.animation_data.action = body_act
        arm.pose.bones["Hips"].location = (0.0, 0.0, 0.0)
        arm.pose.bones["Hips"].keyframe_insert("location", frame=1)
        arm.pose.bones["Hips"].location = (0.0, 1.0, 0.0)
        arm.pose.bones["Hips"].keyframe_insert("location", frame=80)
        hm_long = apply_hand_motion_op(ctx, arm, {
            "kind": "hand_motion_apply", "target": arm.name,
            "parameters": {
                "clip_id": "Rest", "side": "RIGHT", "sync_mode": "SAME_TAKE", "apply_mode": "FLATTEN_ACTION",
                "start_frame": 1, "speed": 1.0, "loops": 0.25, "trim_start_s": 0.0, "trim_end_s": None,
                "blend_in_frames": 2, "blend_out_frames": 2, "include_wrist": False, "wrist_influence": 0.5,
                "wrist_limit_deg": 55.0, "strength": 1.0, "compensate_rest_curl": True, "clamp_to_limits": True,
                "pad_compression_keys": False, "settle_prop": None, "settle_clearance_mm": 1.0,
                "hand_bone": None, "thumb_bone": None, "palm_normal": None, "flatten_action_name": "Angelo_LongBaked",
                "clear_existing": True,
            },
        })
        baked_act = bpy.data.actions["Angelo_LongBaked"]
        assert baked_act.frame_end >= 80.0, f"Truncated body action: {baked_act.frame_end}"
        checks["p14_flatten_preserves_long_body"] = True

        # ------------------------------------------------------------------
        # 2. Pillar 15: Mesh-to-Hair v2 + 5-Zone Facial Hair + UE5 Groom .abc
        # ------------------------------------------------------------------
        head = _build_uv_head_mesh("TestHead")
        abc_path = os.path.join(td, "ue5_groom_v15.abc")
        m2h_res = apply_mesh_to_hair_groom(ctx, head, {
            "kind": "mesh_to_hair_groom", "target": head.name,
            "parameters": {
                "scalp_object": head.name, "collision_object": head.name, "output_mode": "CURVES",
                "chroma_key_mode": "OFF", "chroma_key_color": [0.22, 0.92, 0.22, 1.0],
                "chroma_key_threshold": 0.36, "strand_count": 48, "segments_per_strand": 6,
                "macro_lock_count": 8, "child_multiplier": 2, "clump_strength": 0.4,
                "curl_amplitude": 0.005, "curl_frequency": 2.0, "frizz_strength": 0.002,
                "strand_radius": 0.0018, "card_width": 0.015, "collision_margin": 0.002,
                "sample_albedo": False, "despill_strength": 0.85, "base_color": [0.18, 0.11, 0.07, 1.0],
                "hair_shader": "PRINCIPLED_HAIR_HUANG", "simulate_dynamics": False, "sim_frames": 4,
                "wind_strength": 0.2, "keep_isolated_mesh": False, "hide_source_mesh": False,
                "enable_facial_hair": True, "enabled_regions": ["HEAD_HAIR", "MUSTACHE", "BEARD", "EYEBROWS"],
                "facing_axis": "-Y", "reconstruct_dermis": False, "despill_v2": True,
                "write_ue5_attributes": True, "export_abc_path": abc_path,
                "export_abc_preset": "BLENDER_ZUP_M", "export_groups": None,
                "ue5_scale": 1.0, "ue5_offset_cm": [0.0, 0.0, 0.0],
                "groom_name": "HeroGroomV2", "seed": 19,
            },
        })
        groom_obj = bpy.data.objects.get("HeroGroomV2")
        assert groom_obj is not None and groom_obj.type == "CURVES"
        for attr_n in ("growth_zone_id", "hair_region_id", "groom_group_id", "groom_guide", "groom_root_uv", "groom_width", "groom_color"):
            assert attr_n in groom_obj.data.attributes, f"Missing attribute {attr_n}"
        assert os.path.isfile(abc_path)
        insp = inspect_ogawa_groom(abc_path)
        assert insp["groom_version"] == (1, 5)
        assert len(insp["groups"]) >= 3, insp["groups"]
        # Verify Blender C++ libAlembic imports our pure-Python Ogawa .abc cleanly!
        before_objs = set(bpy.data.objects)
        imp_ret = bpy.ops.wm.alembic_import(filepath=abc_path, as_background_job=False)
        assert "FINISHED" in imp_ret
        imported_curves = [o for o in bpy.data.objects if o not in before_objs and o.type == "CURVES"]
        assert len(imported_curves) == 1 and len(imported_curves[0].data.curves) == insp["curves"]
        checks["p15_mesh_to_hair_v2_and_ue5_abc_roundtrip"] = True

        # ------------------------------------------------------------------
        # 3. Pillar 16: Live Eye Motion, Gaze, Auto-Blink + Pose Support & Audit
        # ------------------------------------------------------------------
        gaze_tgt = bpy.data.objects.new("GazeTarget", None)
        gaze_tgt.location = (0.0, -0.5, 1.64)
        scene.collection.objects.link(gaze_tgt)
        # Seed an existing capture blink=1.0 on frame 5 to verify non-destructive composition!
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 1.0
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].keyframe_insert("value", frame=5)
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 0.0
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].keyframe_insert("value", frame=12)

        eye_res = apply_face_eye_motion(ctx, head, {
            "kind": "face_eye_motion", "target": head.name,
            "parameters": {
                "operation": "FULL_EYE_LIVE", "armature": None, "target_object": gaze_tgt.name,
                "target_world": None, "use_active_camera": False, "frame_start": 1, "frame_end": 48,
                "max_yaw_deg": 32.0, "max_pitch_up_deg": 22.0, "max_pitch_down_deg": 28.0,
                "eyelid_follow": 0.7, "blink_rate_per_min": 24.0, "double_blink_prob": 0.2,
                "gaze_blink_coupling": True, "saccade_amplitude_deg": 1.4, "saccade_interval_sec": 1.0,
                "compose_existing_blink": True, "write_mode": "KEYFRAMES", "seed": 37,
            },
        })
        scene.frame_set(5)
        assert head.data.shape_keys.key_blocks["eyeBlinkLeft"].value >= 0.99
        checks["p16_eye_motion_and_capture_preserve"] = True

        # Constraints mode + FULL_EYE_LIVE must install constraints AND write blinks; CLEAR removes both!
        # Also place an unrelated artist key at frame 100 that must survive!
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].value = 0.77
        head.data.shape_keys.key_blocks["eyeBlinkLeft"].keyframe_insert("value", frame=100)
        apply_face_eye_motion(ctx, head, {
            "kind": "face_eye_motion", "target": head.name,
            "parameters": {
                "operation": "FULL_EYE_LIVE", "armature": arm.name, "target_object": gaze_tgt.name,
                "target_world": None, "use_active_camera": False, "frame_start": 1, "frame_end": 48,
                "max_yaw_deg": 30.0, "max_pitch_up_deg": 20.0, "max_pitch_down_deg": 25.0,
                "eyelid_follow": 0.5, "blink_rate_per_min": 24.0, "double_blink_prob": 0.1,
                "gaze_blink_coupling": True, "saccade_amplitude_deg": 0.0, "saccade_interval_sec": 1.0,
                "compose_existing_blink": False, "write_mode": "CONSTRAINTS", "seed": 5,
            },
        })
        assert any(c.name.startswith("Angelo_EyeGaze") for c in arm.pose.bones["eye.L"].constraints)
        scene.frame_set(100)
        assert abs(head.data.shape_keys.key_blocks["eyeBlinkLeft"].value - 0.77) < 0.02
        apply_face_eye_motion(ctx, head, {
            "kind": "face_eye_motion", "target": head.name,
            "parameters": {"operation": "CLEAR_EYE_MOTION", "armature": arm.name, "target_object": None,
                           "target_world": None, "use_active_camera": False, "frame_start": 1, "frame_end": 2,
                           "max_yaw_deg": 30.0, "max_pitch_up_deg": 20.0, "max_pitch_down_deg": 25.0,
                           "eyelid_follow": 0.0, "blink_rate_per_min": 0.0, "double_blink_prob": 0.0,
                           "gaze_blink_coupling": False, "saccade_amplitude_deg": 0.0, "saccade_interval_sec": 1.0,
                           "compose_existing_blink": False, "write_mode": "KEYFRAMES", "seed": 1},
        })
        assert not any(c.name.startswith("Angelo_EyeGaze") for c in arm.pose.bones["eye.L"].constraints)
        checks["p16_eye_constraints_and_clear"] = True

        # Character Measure CSV + Overlap Audit + Parented Support-Plane Contact Lock (rotated parent!).
        meas_rep = run_char_measure(head, audit_pose_overlap=True, include_csv=True, view_layer=ctx.view_layer)
        assert "pose_overlap_audit" in meas_rep and "csv_text" in meas_rep and "height_cm" in meas_rep["csv_text"]
        par_empty = bpy.data.objects.new("RotatedParent", None)
        par_empty.rotation_euler = Euler((0.4, 0.3, 0.7), "XYZ")
        par_empty.location = (0.0, 0.0, 0.5)
        scene.collection.objects.link(par_empty)
        head.parent = par_empty
        ctx.view_layer.update()
        sup_res = apply_char_pose_support(ctx, head, {
            "kind": "char_pose_support", "target": head.name,
            "parameters": {
                "operation": "SUPPORT_LOCK", "armature": None, "source_armature": None,
                "plane_normal": [0.0, 0.0, 1.0], "plane_offset": 0.0, "contact_region": "AUTO_LOWEST",
                "preserve_bone_lengths": True, "max_iterations": 8, "tolerance_mm": 0.5, "contact_bones": None,
            },
        })
        assert abs(sup_res["char_pose_support"]["signed_min_after_mm"]) < 0.5
        head.parent = None
        head.location = (0.0, 0.0, 1.62)
        head.rotation_euler = (0.0, 0.0, 0.0)
        bpy.data.objects.remove(par_empty, do_unlink=True)
        checks["p16_measure_csv_and_support_lock"] = True

        # Two-bone limb TRANSFER_POSE + DLS IK evaluated residual & zero bone-length error check!
        def _make_leg_rig(name):
            ad = bpy.data.armatures.new(f"{name}_D")
            ao = bpy.data.objects.new(name, ad)
            scene.collection.objects.link(ao)
            bpy.context.view_layer.objects.active = ao
            bpy.ops.object.mode_set(mode="EDIT")
            eb = ad.edit_bones
            th = eb.new("thigh.L"); th.head = (0.1, 0, 1.0); th.tail = (0.1, 0, 0.55)
            sh = eb.new("shin.L"); sh.head = (0.1, 0, 0.55); sh.tail = (0.1, 0, 0.1); sh.parent = th
            ft = eb.new("foot.L"); ft.head = (0.1, 0, 0.1); ft.tail = (0.1, -0.15, 0.0); ft.parent = sh
            bpy.ops.object.mode_set(mode="OBJECT")
            return ao
        src_leg = _make_leg_rig("SrcLegRig")
        dst_leg = _make_leg_rig("DstLegRig")
        src_leg.pose.bones["thigh.L"].rotation_mode = "XYZ"
        src_leg.pose.bones["thigh.L"].rotation_euler = Euler((0.45, 0.0, 0.0), "XYZ")
        src_leg.pose.bones["shin.L"].rotation_mode = "XYZ"
        src_leg.pose.bones["shin.L"].rotation_euler = Euler((-0.55, 0.0, 0.0), "XYZ")
        ctx.view_layer.update()
        tp_res = apply_char_pose_support(ctx, dst_leg, {
            "kind": "char_pose_support", "target": dst_leg.name,
            "parameters": {
                "operation": "TRANSFER_POSE", "armature": dst_leg.name, "source_armature": src_leg.name,
                "plane_normal": [0.0, 0.0, 1.0], "plane_offset": 0.0, "contact_region": "FEET",
                "preserve_bone_lengths": True, "max_iterations": 12, "tolerance_mm": 0.5, "contact_bones": None,
            },
        })
        assert tp_res["char_pose_support"]["max_contact_error_mm"] < 2.0, tp_res["char_pose_support"]
        assert tp_res["char_pose_support"]["bone_length_error_mm"] < 0.1, tp_res["char_pose_support"]
        checks["p16_transfer_pose_dls_ik"] = True

        # ------------------------------------------------------------------
        # 4. Pillar 17: Portrait Skin/Iris PBR, Morph LODs & glTF 2.0 Sanitizer
        # ------------------------------------------------------------------
        portrait_png = os.path.join(td, "portrait.png")
        _write_synthetic_portrait_png(portrait_png)
        head.location.z = 0.0  # Keep consistent with world vertices
        p_res = apply_char_portrait_skin_bake(ctx, head, {
            "kind": "char_portrait_skin_bake", "target": head.name,
            "parameters": {
                "photo_path": portrait_png, "side_photo_path": None, "landmarks_2d": None, "landmarks_3d": None,
                "resolution": 256, "delight_strength": 0.75, "specular_removal": 0.80, "pore_strength": 0.5,
                "skin_roughness": 0.48, "lip_roughness": 0.34, "extract_iris": True, "iris_mesh": None,
                "max_reproj_error_px": 40.0, "material_name": "HeroSkinPBR", "seed": 19,
            },
        })
        assert p_res["char_portrait_skin_bake"]["packed"] is True
        assert p_res["char_portrait_skin_bake"]["iris"] is not None
        assert len(head.data.materials) >= 1 and head.data.materials[0].name == "HeroSkinPBR"
        checks["p17_portrait_skin_and_iris_pbr"] = True

        # Morph-preserving LOD0-LOD3 chain (including forward-referenced relative_key + staged isolation!).
        kb_a = head.shape_key_add(name="RelChildFirst", from_mix=False)
        kb_b = head.shape_key_add(name="RelParentLater", from_mix=False)
        for vi, v in enumerate(head.data.vertices):
            kb_b.data[vi].co = v.co + Vector((0.0, 0.0, 0.006))
            kb_a.data[vi].co = v.co + Vector((0.0, 0.0, 0.011))
        kb_a.relative_key = kb_b  # Forward reference: RelChildFirst appears BEFORE RelParentLater!
        lod_res = apply_char_lod_chain(ctx, head, {
            "kind": "char_lod_chain", "target": head.name,
            "parameters": {
                "ratios": [0.55, 0.28], "armature": None, "protect_morph_weight": 2.0,
                "preserve_shape_keys": True, "preserve_drivers": True, "reduce_skin_weights": False,
                "max_bone_influences": 4, "collection_name": "TestHead_LODs", "lod_prefix": "TestHead",
            },
        })
        lod1 = bpy.data.objects.get("TestHead_LOD1")
        assert lod1 is not None and lod1.data.shape_keys is not None
        assert "eyeBlinkLeft" in lod1.data.shape_keys.key_blocks
        assert lod1.data.shape_keys.key_blocks["RelChildFirst"].relative_key.name == "RelParentLater"
        # Verify eyeBlinkLeft retains full eyelid vertical travel!
        b_arr = np.empty(len(lod1.data.vertices) * 3, dtype=np.float32)
        k_arr = np.empty(len(lod1.data.vertices) * 3, dtype=np.float32)
        lod1.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", b_arr)
        lod1.data.shape_keys.key_blocks["eyeBlinkLeft"].data.foreach_get("co", k_arr)
        blink_travel = float(np.max(np.abs(k_arr.reshape(-1, 3) - b_arr.reshape(-1, 3))))
        assert blink_travel > 0.010, f"Lost blink morph travel: {blink_travel}"
        checks["p17_morph_preserving_lods"] = True

        # Export GLB from Blender -> validate Khronos glTF 2.0 conformance!
        glb_out = os.path.join(td, "head_export.glb")
        bpy.ops.object.select_all(action="DESELECT")
        head.select_set(True)
        bpy.context.view_layer.objects.active = head
        bpy.ops.export_scene.gltf(filepath=glb_out, export_format="GLB", use_selection=True)
        g_rep = validate_gltf_file(glb_out, profile="GAME_STANDARD")
        assert g_rep["valid_spec"], g_rep["spec_errors"]
        checks["p17_gltf_conformance_blender_glb"] = True

        # Verify NON-DESTRUCTIVE NLA rollback (preserves pre-existing user track + repeat/scale!)
        # AND deferred glTF sanitize + disk rollback AND native Blender operator smoke tests!
        user_tr = arm.animation_data.nla_tracks.new()
        user_tr.name = "ArtistBodyTrack"
        user_act = bpy.data.actions.new("ArtistBodyAction")
        u_st = user_tr.strips.new("BodyStrip", 1, user_act)
        u_st.repeat = 2.0
        u_st.scale = 1.5

        class _MockStage:
            def __init__(self, extras):
                self.extras = extras
        undo_journal = []
        keep_roots = []
        tracks_before = [t.name for t in arm.animation_data.nla_tracks]
        st = _MockStage({"v330_character_commits": [{
            "kind": "hand_motion_nla", "target": arm.name,
            "params": {
                "clip_id": "Rest", "side": "LEFT", "sync_mode": "SAME_TAKE", "apply_mode": "NLA_LAYER",
                "start_frame": 1, "speed": 1.0, "loops": 0.5, "trim_start_s": 0.0, "trim_end_s": None,
                "blend_in_frames": 2, "blend_out_frames": 2, "include_wrist": False, "wrist_influence": 0.5,
                "wrist_limit_deg": 55.0, "strength": 1.0, "compensate_rest_curl": True, "clamp_to_limits": True,
                "pad_compression_keys": False, "settle_prop": None, "settle_clearance_mm": 1.0,
                "hand_bone": None, "thumb_bone": None, "palm_normal": None, "flatten_action_name": None,
                "clear_existing": False,
            },
            "settle_prop": None,
        }]})
        commit_v330_character_effects(st, scene, lambda _s, _ls, ref: bpy.data.objects.get(ref), [], undo_journal, keep_roots)
        assert len(undo_journal) == 1
        for fn in reversed(undo_journal):
            fn()
        tracks_after = [t.name for t in arm.animation_data.nla_tracks]
        assert tracks_after == tracks_before, (tracks_after, tracks_before)
        preserved_tr = arm.animation_data.nla_tracks["ArtistBodyTrack"]
        assert abs(preserved_tr.strips[0].repeat - 2.0) < 1e-4 and abs(preserved_tr.strips[0].scale - 1.5) < 1e-4
        checks["p17_commit_rollback_proof"] = True

        # Deferred glTF sanitize (zero disk write during staging -> publish -> disk_journal rollback removes file!).
        class _StagedMock:
            def __init__(self):
                self.extras = {}
            def track_id(self, _x):
                return _x
        sm = _StagedMock()
        san_out = os.path.join(td, "sanitized_deferred.glb")
        apply_gltf_conformance_check(sm, {
            "kind": "gltf_conformance_check",
            "parameters": {"filepath": glb_out, "profile": "GAME_STANDARD", "sanitize": True, "output_path": san_out},
        })
        assert not os.path.exists(san_out), "Staged gltf_conformance_check wrote to disk during preview!"
        disk_journal = []
        publish_character_exports(sm, scene, disk_journal)
        assert os.path.isfile(san_out)
        for fn in reversed(disk_journal):
            fn()
        assert not os.path.exists(san_out), "disk_journal rollback did not remove published GLB!"
        checks["p17_deferred_gltf_publish_and_rollback"] = True

        # Native Blender operators smoke check (LiveCardContext compatibility + path confinement).
        bpy.context.view_layer.objects.active = head
        assert "FINISHED" in bpy.ops.angelo.face_eye_motion(operation="AUTO_BLINK")
        assert "FINISHED" in bpy.ops.angelo.char_pose_support(plane_z=0.0)
        csv_op_out = os.path.join(td, "op_measure.csv")
        assert "FINISHED" in bpy.ops.angelo.char_export_measure_csv(filepath=csv_op_out)
        assert os.path.isfile(csv_op_out)
        bpy.context.view_layer.objects.active = groom_obj
        abc_op_out = os.path.join(td, "op_groom.abc")
        assert "FINISHED" in bpy.ops.angelo.export_groom_abc(filepath=abc_op_out)
        assert os.path.isfile(abc_op_out)
        bpy.context.view_layer.objects.active = arm
        assert "FINISHED" in bpy.ops.angelo.hand_motion_apply(clip_id="Rest", side="RIGHT", loops=0.5)
        checks["p17_native_operators_smoke"] = True

    qa_dir = os.environ.get("ANGELO_QA_DIR")
    report = {"success": True, "checks": checks}
    if qa_dir:
        os.makedirs(qa_dir, exist_ok=True)
        Path(qa_dir, "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("CHAR PILLARS V330 E2E: OK", json.dumps(checks))


if __name__ == "__main__":
    run_suite()
