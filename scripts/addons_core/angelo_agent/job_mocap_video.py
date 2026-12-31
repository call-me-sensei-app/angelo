# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Async Video-to-Character MoCap job runner (``VideoMocapRunner``) & unified clip-to-rig applier.

Pipeline (macOS, Windows, Linux):
1. Isolated ``video_capture`` worker extracts multi-person pose, wrist-anchored 42-joint hands,
   and GLR-Small (729-pt OpenXR-68 + gaze + tongue) or MediaPipe face -> rigid FK ``angelo-motion-clip``.
2. Main-thread time-sliced apply (``motion_steps.Slices``) builds a temporary ``motion_clip.build_source_steps``
   armature and ALWAYS retargets the hero directly from it via ``retarget.retarget_steps`` (never via the
   preview mannequin, so preview ON vs OFF yields identical hero poses).
3. When ``gnm_preview=True``, spawns a real green GNM Body v4.0 mannequin beside the hero and drives it
   through ``retarget.retarget_steps`` from the same ``temp_source`` so its rest pose is accurately matched too.
4. Speech-gated convex audio+visual mouth fusion (``face_fuse``) + single-standard face/gaze router (``face_router``).
5. Optional finish chain in strict order: ``CLEAN -> CONTACTS -> BALANCE -> SPRINGS`` with explicit per-step status.
6. Hand-over waits for Object/Pose mode (never corrupting Edit Mode Undo), preserves previous body & face Actions
   with fake users, commits in one Undo step, and on Cancel or failure rolls back every object, mesh, armature,
   material, and Action so the scene is completely unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any

import numpy as np

from . import motion_clip, motion_install, motion_job_safety as safety, motion_runtime, motion_steps, owned_paths
from .job_manager import JobStartError
from .job_motion import admit_rig, refusal, refuse_stretched_time
from .job_runners import CANCELLED_NOTHING, Runner
from .job_spec import JobRequestError
from .ui_text import n_

VIDEO_PACK = "video_capture"
VIDEO_ENGINE = "video_capture"
VIDEO_NOT_INSTALLED = n_(
    "Video Capture isn't set up on this computer yet: open Animator Pack -> MoCap -> Video to download it (Apache-2.0)"
)
VIDEO_FAILED = n_("Video motion capture stopped without a result")


def _preserve_previous_action(arm_obj) -> str | None:
    ad = getattr(arm_obj, "animation_data", None)
    if ad is not None and ad.action is not None:
        ad.action.use_fake_user = True
        return ad.action.name
    return None


def _remove_temp_source(arm_obj) -> None:
    import bpy

    if arm_obj is None:
        return
    ad = getattr(arm_obj, "animation_data", None)
    act = ad.action if ad is not None else None
    arm_data = arm_obj.data
    try:
        bpy.data.objects.remove(arm_obj, do_unlink=True)
    except Exception:
        pass
    if arm_data is not None and arm_data.users == 0:
        try:
            bpy.data.armatures.remove(arm_data)
        except Exception:
            pass
    if act is not None and act.users == 0:
        try:
            bpy.data.actions.remove(act)
        except Exception:
            pass


def _count_keyed_bones(arm_obj) -> int:
    from .studios._shared.fcurve_io import iter_fcurves

    bones = set()
    for fc in iter_fcurves(arm_obj):
        dp = fc.data_path
        if dp.startswith('pose.bones["'):
            bones.add(dp.split('"', 2)[1])
    return len(bones)


def _find_child_face_mesh(scene, arm_obj):
    """Auto-discover a child mesh with shape keys (or VRM expressions) driven by ``arm_obj``."""
    if arm_obj is None:
        return None
    best = None
    best_keys = 0
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        driven = obj.parent == arm_obj or any(
            m.type == "ARMATURE" and getattr(m, "object", None) == arm_obj for m in obj.modifiers
        )
        if not driven:
            continue
        sk = getattr(obj.data, "shape_keys", None)
        nk = len(sk.key_blocks) if (sk is not None and sk.key_blocks) else 0
        if nk > best_keys:
            best_keys = nk
            best = obj
    return best


def _spawn_gnm_preview_mannequin_steps(
    scene,
    temp_source,
    clip: motion_clip.Clip,
    *,
    stem_name: str,
    start_frame: int,
    x_offset: float,
    root_motion: str,
    face_w: np.ndarray | None,
    gaze: np.ndarray | None,
):
    """Spawn a green GNM Body v4.0 mannequin and drive it cleanly via ``retarget_steps`` from ``temp_source``."""
    from mathutils import Vector
    from . import retarget as core_retarget
    from .studios.gnm_head.body_model import build_gnm_body_data
    from .studios.gnm_head.body_rig import materialize_gnm_body
    from .studios.mocap_studio.blender.face_router import apply_face_clip_routed

    rest = clip.rest_positions()
    est_h = float(np.clip(float(np.ptp(rest[:, 2])) + 0.16, 1.35, 2.15))
    body_data = build_gnm_body_data({"body": {"height_m": est_h, "preview_green": True, "twist_rig": True}})
    if body_data is None:
        return None, None
    body_name = f"{stem_name}_GNM_Preview"
    info = materialize_gnm_body(
        scene,
        {
            "body_object": body_name,
            "shape_standard": "OPENXR_68",
            "body": {"height_m": est_h, "preview_green": True, "twist_rig": True},
        },
        body_data,
    )
    body_obj = scene.objects.get(info["body_name"])
    arm_obj = scene.objects.get(info["armature"])
    if arm_obj is None:
        return None, None
    arm_obj.location = Vector((float(x_offset), 0.0, 0.0))
    yield

    # Drive mannequin via role retargeting from the exact clip source (fixes 16-24 deg arm / 39-45 deg thumb rest mismatch!)
    p_root = "IN_PLACE" if str(root_motion).upper() == "IN_PLACE" else "KEEP"
    yield from core_retarget.retarget_steps(
        temp_source,
        arm_obj,
        root_motion=p_root,
        limbs="FK",
        plant_feet=False,
    )
    if arm_obj.animation_data and arm_obj.animation_data.action:
        arm_obj.animation_data.action.name = f"{body_name}_Action"

    scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    frames = float(start_frame) + np.arange(clip.frames, dtype=np.float64) * (scene_fps / max(1.0, clip.fps))
    if body_obj is not None and face_w is not None and len(face_w) == clip.frames:
        apply_face_clip_routed(
            scene, body_obj, arm_obj, frames, face_w,
            gaze_yaw_pitch=gaze, action_name=f"{body_name}_Face",
        )
    yield
    return arm_obj, body_obj


def _snapshot_scene_for_rollback(scene):
    """Capture existing datablocks & target/face action assignments so failure or cancel restores everything."""
    import bpy

    arm_actions = []
    face_actions = []
    for obj in scene.objects:
        if obj.type == "ARMATURE":
            ad = getattr(obj, "animation_data", None)
            act = ad.action if ad is not None else None
            arm_actions.append((obj.name, ad is not None, act, bool(act.use_fake_user) if act is not None else False))
        elif obj.type == "MESH":
            sk = getattr(obj.data, "shape_keys", None)
            if sk is not None:
                ad = getattr(sk, "animation_data", None)
                act = ad.action if ad is not None else None
                face_actions.append((obj.name, ad is not None, act, bool(act.use_fake_user) if act is not None else False))
    return {
        "objects": set(bpy.data.objects.keys()),
        "actions": set(bpy.data.actions.keys()),
        "meshes": set(bpy.data.meshes.keys()),
        "armatures": set(bpy.data.armatures.keys()),
        "materials": set(bpy.data.materials.keys()),
        "arm_actions": arm_actions,
        "face_actions": face_actions,
    }


def _rollback_scene_snapshot(scene, snap: dict) -> None:
    """Undo all scene additions & restore every armature and shape-key Action assignment + fake-user state."""
    import bpy

    for oname in list(set(bpy.data.objects.keys()) - snap["objects"]):
        obj = bpy.data.objects.get(oname)
        if obj is not None:
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception:
                pass
    for oname, had_ad, prev_act, prev_fake in snap["arm_actions"]:
        obj = bpy.data.objects.get(oname)
        if obj is None or obj.type != "ARMATURE":
            continue
        try:
            if not had_ad:
                if obj.animation_data is not None:
                    obj.animation_data_clear()
            else:
                ad = obj.animation_data_create()
                ad.action = prev_act if (prev_act is not None and prev_act.name in bpy.data.actions) else None
            if prev_act is not None and prev_act.name in bpy.data.actions:
                prev_act.use_fake_user = prev_fake
        except Exception:
            pass
    for oname, had_ad, prev_act, prev_fake in snap["face_actions"]:
        obj = bpy.data.objects.get(oname)
        sk = getattr(getattr(obj, "data", None), "shape_keys", None) if obj is not None else None
        if sk is None:
            continue
        try:
            if not had_ad:
                if sk.animation_data is not None:
                    sk.animation_data_clear()
            else:
                ad = sk.animation_data_create()
                ad.action = prev_act if (prev_act is not None and prev_act.name in bpy.data.actions) else None
            if prev_act is not None and prev_act.name in bpy.data.actions:
                prev_act.use_fake_user = prev_fake
        except Exception:
            pass
    for pool_name, pool in (
        ("meshes", bpy.data.meshes),
        ("armatures", bpy.data.armatures),
        ("materials", bpy.data.materials),
        ("actions", bpy.data.actions),
    ):
        for dname in list(set(pool.keys()) - snap[pool_name]):
            item = pool.get(dname)
            if item is not None and item.users == 0:
                try:
                    pool.remove(item)
                except Exception:
                    pass


def apply_video_clips_to_scene_steps(
    context,
    clip_entries: list[dict[str, Any]],
    *,
    target_name: str | None = None,
    args: dict[str, Any] | None = None,
    audio_path: str | Path | None = None,
    stem_name: str = "VideoMoCap",
    start_frame_override: int | None = None,
    extra_warnings: list[str] | None = None,
):
    """Step generator applying solved rigid ``angelo-motion-clip`` tracks onto targets + optional green GNM preview.

    Yields progress values in ``[0, 1]`` between small slices so ``motion_steps.Slices`` keeps Blender responsive.
    """
    import bpy
    from . import retarget as core_retarget
    from . import vrm_spring_bake
    from .studios.gnm_head.body_model import resolve_gnm_body_pack_status
    from .studios.mocap_studio.blender.face_router import apply_face_clip_routed
    from .studios.mocap_studio.solve.face_fuse import (
        decode_media_audio_mono,
        extract_audio_mouth_openxr,
        fuse_visual_and_audio_face,
    )

    scene = getattr(context, "scene", None) or bpy.context.scene
    a = dict(args or {})
    if start_frame_override is not None:
        start_frame = int(start_frame_override)
    elif a.get("start_frame") is not None:
        start_frame = int(a["start_frame"])
    else:
        start_frame = max(1, int(scene.frame_current))
    root_motion = str(a.get("root_motion") or "KEEP").upper()
    if root_motion not in ("KEEP", "IN_PLACE", "ROOT"):
        root_motion = "KEEP"
    limbs = str(a.get("limbs") or "FK").upper()
    plant_feet = bool(a.get("plant_feet", True))
    include_face = bool(a.get("include_face", True))
    include_audio = bool(a.get("include_audio_lipsync", True))
    gnm_preview = bool(a.get("gnm_preview", False))
    finish_steps = [str(s).upper() for s in (a.get("finish") or [])]
    scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))

    # Decode shared audio track once (if enabled, path-guarded, & include_face)
    decoded_audio = None
    if include_face and include_audio and audio_path:
        from .v300_path_guard import require_read_path
        safe_audio = require_read_path(audio_path, forbid_symlinks=True)
        decoded_audio = decode_media_audio_mono(safe_audio)
    yield 0.05

    # Check GNM Body pack availability once when preview requested
    gnm_pack_ok = False
    if gnm_preview:
        bst = resolve_gnm_body_pack_status()
        gnm_pack_ok = bool(bst.get("installed") and bst.get("ready_for_openxr"))

    actor_receipts = []
    warnings: list[str] = list(extra_warnings or ())
    if gnm_preview and not gnm_pack_ok:
        warnings.append("GNM_BODY_PACK_MISSING_PREVIEW_SKIPPED")

    # Track whether caller explicitly named a target (if it disappeared mid-job, fail closed!)
    explicit_primary = target_name or a.get("target")

    def _resolve_target(actor_id: str, idx: int):
        at_map = a.get("actor_targets")
        if isinstance(at_map, dict) and actor_id in at_map:
            want = str(at_map[actor_id])
            o = scene.objects.get(want)
            if o is None or o.type != "ARMATURE":
                raise RuntimeError(f"TARGET_MISSING: Target armature '{want}' for {actor_id} no longer exists.")
            return o
        t_list = a.get("targets")
        if isinstance(t_list, (list, tuple)) and idx < len(t_list) and t_list[idx]:
            want = str(t_list[idx])
            o = scene.objects.get(want)
            if o is None or o.type != "ARMATURE":
                raise RuntimeError(f"TARGET_MISSING: Target armature '{want}' no longer exists.")
            return o
        if idx == 0:
            if explicit_primary:
                o = scene.objects.get(str(explicit_primary))
                if o is None or o.type != "ARMATURE":
                    raise RuntimeError(f"TARGET_MISSING: Target armature '{explicit_primary}' was deleted or renamed.")
                return o
            for o in scene.objects:
                if o.type == "ARMATURE":
                    return o
        return None

    def _resolve_face_mesh(actor_id: str, idx: int, arm_obj):
        af_map = a.get("actor_face_targets")
        if isinstance(af_map, dict) and actor_id in af_map:
            o = scene.objects.get(str(af_map[actor_id]))
            return o if (o is not None and o.type == "MESH") else None
        f_list = a.get("face_meshes")
        if isinstance(f_list, (list, tuple)) and idx < len(f_list) and f_list[idx]:
            o = scene.objects.get(str(f_list[idx]))
            return o if (o is not None and o.type == "MESH") else None
        if idx == 0 and a.get("face_mesh"):
            o = scene.objects.get(str(a["face_mesh"]))
            return o if (o is not None and o.type == "MESH") else None
        return _find_child_face_mesh(scene, arm_obj)

    n_actors = max(1, len(clip_entries))
    for idx, entry in enumerate(clip_entries):
        base_p = 0.05 + 0.90 * (idx / n_actors)
        span_p = 0.90 / n_actors
        aid = str(entry.get("actor_id") or f"actor_{idx}")
        clip_stem = Path(str(entry["clip"]))
        clip = motion_clip.read(clip_stem)
        motion_clip.settle_on_floor(clip)
        motion_clip.keep_on_floor(clip)

        # Read optional sidecar face/gaze/breakdown arrays using Path(f"{clip_stem}.npz") (safe for dotted stems!)
        face_w = face_conf = gaze = None
        npz_path = Path(f"{clip_stem}.npz")
        with np.load(npz_path, allow_pickle=False) as npz_d:
            if "face_w" in npz_d:
                face_w = np.asarray(npz_d["face_w"], dtype=np.float32)
            if "face_conf" in npz_d:
                face_conf = np.asarray(npz_d["face_conf"], dtype=np.float32)
            if "gaze" in npz_d:
                gaze = np.asarray(npz_d["gaze"], dtype=np.float32)

        # Single-pass facial smoothing: skip if worker already applied smoothing at capture rate!
        worker_fs = entry.get("face_smoothing_applied") if isinstance(entry.get("face_smoothing_applied"), dict) else None
        face_smooth_telemetry = dict(worker_fs) if worker_fs else None
        req_f_sm = str(a.get("face_smoothing") or "ADAPTIVE").upper()
        req_f_st = float(a.get("face_smoothing_strength", 1.0))
        if include_face and face_w is not None and len(face_w) >= 3 and worker_fs is None:
            if req_f_sm != "NONE" and req_f_st > 1e-6:
                from .studios.mocap_studio.solve.face_smooth import stabilize_gaze_rad, stabilize_openxr68
                face_w, fs_stats = stabilize_openxr68(
                    face_w, fps=clip.fps, preset=req_f_sm, strength=req_f_st, confidence=face_conf,
                )
                if gaze is not None and len(gaze) == len(face_w):
                    gaze = stabilize_gaze_rad(
                        gaze, fps=clip.fps, preset=req_f_sm, strength=req_f_st, confidence=face_conf,
                    )
                face_smooth_telemetry = {
                    "preset": str(fs_stats.get("preset", req_f_sm)),
                    "strength": req_f_st,
                    "applied": True,
                    "jitter_before": float(fs_stats.get("jitter_before", 0.0)),
                    "jitter_after": float(fs_stats.get("jitter_after", 0.0)),
                    "jitter_reduction_pct": float(fs_stats.get("jitter_reduction_pct", 0.0)),
                    "blink_peaks_total": int(fs_stats.get("blink_peaks_total", 0)),
                    "blink_peaks_preserved": int(fs_stats.get("blink_peaks_preserved", 0)),
                }

        # Speech-gated convex audio+visual mouth fusion BEFORE keying preview or target
        audio_fused = False
        if include_face and face_w is not None and decoded_audio is not None:
            c_lip = face_conf if (face_conf is not None and len(face_conf) == clip.frames) else np.zeros(clip.frames, dtype=np.float32)
            if bool(np.any(c_lip > 1e-4)):
                sr_a, samples_a, _aback = decoded_audio
                aud_oxr, aud_cl = extract_audio_mouth_openxr(samples_a, sr_a, fps=clip.fps, n_frames=clip.frames)
                face_w = fuse_visual_and_audio_face(face_w, c_lip, aud_oxr, aud_cl)
                audio_fused = True

        target_arm = _resolve_target(aid, idx)
        if target_arm is None and not (gnm_preview and gnm_pack_ok):
            if idx == 0:
                raise RuntimeError(
                    "NO_TARGET: No target armature is in the scene and GNM Body preview is unavailable. "
                    "Add/select a humanoid rig or install GNM Body v4.0 with gnm_preview=True."
                )
            warnings.append(f"ACTOR_SKIPPED_NO_TARGET:{aid}")
            continue

        prev_action = _preserve_previous_action(target_arm) if target_arm is not None else None
        eff_root = str(entry.get("root_motion") or root_motion).upper()
        if eff_root not in ("KEEP", "IN_PLACE", "ROOT"):
            eff_root = "KEEP"
        for w in entry.get("warnings") or ():
            if str(w) not in warnings:
                warnings.append(str(w))

        preview_arm = preview_body = None
        temp_source = None
        action_name = None
        bones_written = 0
        face_res: dict[str, Any] = {"standard": "NO_FACE_TARGET", "keys_written": 0, "gaze_mode": "NONE", "eye_bones_written": 0}
        finish_ran: list[str] = []
        finish_details: dict[str, str] = {}

        try:
            # ALWAYS build the canonical clip source armature (time-sliced) — hero ALWAYS retargets from this!
            temp_source = yield from motion_steps.scaled(
                motion_clip.build_source_steps(
                    clip, f"_angelo_vid_src_{idx}", scene.collection, scene, start_frame=start_frame,
                ),
                base_p, base_p + 0.25 * span_p, clip.frames + 8,
            )

            # Drive hero target directly from temp_source (NEVER from the GNM preview mannequin!)
            if target_arm is not None:
                yield from motion_steps.scaled(
                    core_retarget.retarget_steps(
                        temp_source,
                        target_arm,
                        root_motion=eff_root,
                        limbs=limbs,
                        plant_feet=plant_feet,
                    ),
                    base_p + 0.25 * span_p, base_p + 0.65 * span_p, max(4, clip.frames),
                )
                if target_arm.animation_data and target_arm.animation_data.action:
                    target_arm.animation_data.action.name = f"{stem_name}_{aid}"
                    action_name = target_arm.animation_data.action.name
                bones_written = _count_keyed_bones(target_arm)

                # Route face & gaze onto target's face mesh + eye bones (single standard!)
                frames = float(start_frame) + np.arange(clip.frames, dtype=np.float64) * (scene_fps / max(1.0, clip.fps))
                if include_face and face_w is not None and (np.any(face_w > 1e-4) or (gaze is not None and np.any(np.abs(gaze) > 1e-4))):
                    fmesh = _resolve_face_mesh(aid, idx, target_arm)
                    face_res = apply_face_clip_routed(
                        scene,
                        fmesh,
                        target_arm,
                        frames,
                        face_w,
                        gaze_yaw_pitch=gaze,
                        action_name=f"{action_name or stem_name}_Face",
                    )
                yield base_p + 0.72 * span_p

                # Finish chain in strict order: CLEAN -> CONTACTS -> BALANCE -> SPRINGS (report every skip/failure!)
                if finish_steps:
                    from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops

                    for step in ("CLEAN", "CONTACTS", "BALANCE", "SPRINGS"):
                        if step not in finish_steps:
                            continue
                        if step == "CLEAN":
                            # Finish CLEAN is strictly body-only: facial data was either already smoothed once
                            # at capture rate (never double-smooth!) or explicitly disabled (never touch existing face!).
                            cl_args = {"mode": "FIX", "preserve_raw_action": False, "include_face": False}
                            r_c = apply_mocap_studio_ops(
                                context,
                                {"kind": "mocap_studio_ops", "target": target_arm.name,
                                 "parameters": {"operation": "CLEAN", "target": target_arm.name,
                                                "args": cl_args}},
                            )
                            if r_c.get("ok"):
                                finish_ran.append("CLEAN")
                                finish_details["CLEAN"] = "ok"
                            else:
                                why = str(r_c.get("message") or r_c.get("error") or "failed")
                                finish_details["CLEAN"] = f"failed: {why}"
                                warnings.append(f"FINISH_CLEAN_FAILED:{why[:80]}")
                        elif step == "CONTACTS":
                            c_args: dict[str, Any] = {"mode": "PIN", "preserve_raw_action": False}
                            if a.get("surface_objects"):
                                c_args["surface_objects"] = a["surface_objects"]
                            r_p = apply_mocap_studio_ops(
                                context,
                                {"kind": "mocap_studio_ops", "target": target_arm.name,
                                 "parameters": {"operation": "CONTACTS", "target": target_arm.name, "args": c_args}},
                            )
                            if r_p.get("ok"):
                                finish_ran.append("CONTACTS")
                                finish_details["CONTACTS"] = "ok"
                            else:
                                why = str(r_p.get("message") or r_p.get("error") or "failed")
                                finish_details["CONTACTS"] = f"failed: {why}"
                                warnings.append(f"FINISH_CONTACTS_FAILED:{why[:80]}")
                        elif step == "BALANCE":
                            r_b = apply_mocap_studio_ops(
                                context,
                                {"kind": "mocap_studio_ops", "target": target_arm.name,
                                 "parameters": {"operation": "BALANCE", "target": target_arm.name, "args": {}}},
                            )
                            if r_b.get("ok"):
                                finish_ran.append("BALANCE")
                                finish_details["BALANCE"] = "ok"
                            else:
                                why = str(r_b.get("message") or r_b.get("error") or "failed")
                                finish_details["BALANCE"] = f"failed: {why}"
                                warnings.append(f"FINISH_BALANCE_FAILED:{why[:80]}")
                        elif step == "SPRINGS":
                            s_res = vrm_spring_bake.bake_vrm_springs(scene, target_arm)
                            if s_res.get("baked"):
                                finish_ran.append("SPRINGS")
                                finish_details["SPRINGS"] = f"ok ({s_res.get('spring_bones', 0)} bones)"
                            else:
                                reason = str(s_res.get("reason") or "no_vrm_springs")
                                finish_details["SPRINGS"] = f"skipped: {reason}"
                                warnings.append(f"FINISH_SPRINGS_SKIPPED:{reason}")
                        yield base_p + 0.80 * span_p

            # Spawn optional green GNM Body mannequin beside the hero, driven cleanly through retarget_steps!
            if gnm_preview and gnm_pack_ok:
                preview_arm, preview_body = yield from _spawn_gnm_preview_mannequin_steps(
                    scene,
                    temp_source,
                    clip,
                    stem_name=f"{stem_name}_{aid}",
                    start_frame=start_frame,
                    x_offset=-1.1 * (idx + 1) if target_arm is not None else 0.0,
                    root_motion=eff_root,
                    face_w=face_w if include_face else None,
                    gaze=gaze if include_face else None,
                )
                if target_arm is None and preview_arm is not None:
                    action_name = preview_arm.animation_data.action.name if (preview_arm.animation_data and preview_arm.animation_data.action) else None
                    bones_written = _count_keyed_bones(preview_arm)
        finally:
            if temp_source is not None:
                _remove_temp_source(temp_source)

        actor_receipts.append({
            "actor_id": aid,
            "target": target_arm.name if target_arm is not None else (preview_arm.name if preview_arm is not None else None),
            "preview_gnm": preview_body.name if preview_body is not None else None,
            "action": action_name,
            "previous_action": prev_action,
            "frames": int(clip.frames),
            "bones_written": int(bones_written),
            "shapes_written": int(face_res["keys_written"]),
            "face_standard": face_res["standard"],
            "gaze_mode": face_res["gaze_mode"],
            **({"face_smoothing": face_smooth_telemetry} if face_smooth_telemetry else {}),
            "audio_fused": audio_fused,
            "observed": entry.get("observed") or {},
            "finish_ran": finish_ran,
            "finish_details": finish_details,
        })
        yield base_p + span_p

    if not actor_receipts:
        raise RuntimeError("NO_TARGET_WRITTEN: No actors were applied to any target armature or GNM Body preview.")

    return {
        "actors": actor_receipts,
        "warnings": warnings,
        "gnm_preview_kept": any(ar.get("preview_gnm") for ar in actor_receipts),
    }


def apply_video_clips_to_scene(
    context,
    clip_entries: list[dict[str, Any]],
    *,
    target_name: str | None = None,
    args: dict[str, Any] | None = None,
    audio_path: str | Path | None = None,
    stem_name: str = "VideoMoCap",
    start_frame_override: int | None = None,
    extra_warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper draining ``apply_video_clips_to_scene_steps`` for headless & keypoints callers."""
    return motion_steps.drain(
        apply_video_clips_to_scene_steps(
            context,
            clip_entries,
            target_name=target_name,
            args=args,
            audio_path=audio_path,
            stem_name=stem_name,
            start_frame_override=start_frame_override,
            extra_warnings=extra_warnings,
        )
    )


class VideoMocapRunner(Runner):
    """Async JobManager runner for isolated video-to-character MoCap (time-sliced apply, Edit-Mode safe, Cancel safe, one Undo step)."""

    job_type = "MOCAP_VIDEO"
    publishes = "file"
    UNDO_STEP = "Video Motion Capture"
    uses_worker = True

    def __init__(self, window, request, workspace, target=None, *, args=None):
        super().__init__(window, request, workspace)
        # Never retain raw bpy.types.Object across modal ticks (avoids ReferenceError if user deletes rig)
        self.target_name: str | None = target.name if target is not None else None
        self.args = dict(args or request.get("args") or {})
        self.filepath = str(request.get("filepath") or self.args.get("filepath") or "")
        # Capture start_frame at submit time so playhead scrubbing during capture doesn't shift the clip!
        if self.args.get("start_frame") is not None:
            self.start_frame = int(self.args["start_frame"])
        elif self.scene is not None:
            self.start_frame = max(1, int(self.scene.frame_current))
        else:
            self.start_frame = 1
        self.pending = None
        self.worker = None
        self.worker_answer = None
        self.apply_slices = None
        self.rollback_snap = None
        self.clip_prefix: Path | None = None
        self.base: Path | None = None
        self.stage = "capture"
        self.stopping = False
        self.start_error = ""
        self.admit(target_obj=target)

    def admit(self, *, target_obj=None):
        from .v300_path_guard import require_read_path
        from .refusal_codes import RefusalError
        from .studios.gnm_head.body_model import resolve_gnm_body_pack_status

        t_obj = target_obj
        if t_obj is None and self.target_name and self.scene is not None:
            t_obj = self.scene.objects.get(self.target_name)
        if t_obj is not None:
            admit_rig(t_obj)
        else:
            # No target armature: allow ONLY when gnm_preview=True AND GNM Body pack is installed & ready!
            gnm_prev = bool(self.args.get("gnm_preview", False))
            bst = resolve_gnm_body_pack_status() if gnm_prev else {}
            if not (gnm_prev and bst.get("installed") and bst.get("ready_for_openxr")):
                raise JobRequestError(
                    "No target armature is selected/present in the scene (and GNM Body preview pack is not enabled/installed). "
                    "Add a humanoid rig or install GNM Body v4.0 and enable Green GNM Preview.",
                    code="NO_TARGET",
                )
        try:
            checked = Path(require_read_path(self.filepath, forbid_symlinks=True))
        except RefusalError as exc:
            raise JobRequestError(str(exc), code=exc.code or "READ_ONLY") from None
        if not checked.is_file():
            raise JobRequestError(f"Video file not found: {self.filepath}", code="NOT_FOUND")
        self.filepath = str(checked)
        if self.args.get("max_frames") is not None:
            mf = int(self.args["max_frames"])
            if mf < 2 or mf > motion_clip.MAX_FRAMES:
                raise JobRequestError(
                    f"max_frames={mf} is outside the supported clip range [2, {motion_clip.MAX_FRAMES}].",
                    code="VALIDATION",
                )
        base = motion_install.root()
        if base is None or not (
            motion_install.installed(base, VIDEO_PACK) and motion_runtime.installed(base, VIDEO_ENGINE)
        ):
            raise refusal(VIDEO_NOT_INSTALLED, "UNSUPPORTED")
        refuse_stretched_time(self.scene)
        self.base = base

    def describe(self):
        return {
            "objects": [self.target_name] if self.target_name else [],
            "file": Path(self.filepath).name,
            "gnm_preview": bool(self.args.get("gnm_preview", False)),
            "start_frame": self.start_frame,
        }

    def _start(self):
        safety.sweep_clips(self.base)
        stem = self.base / "clips" / f"video-{self.identity or 'job'}-{int(time.time())}"
        os.makedirs(owned_paths.require_writable(stem.parent), exist_ok=True)
        self.clip_prefix = stem
        try:
            self.worker = motion_runtime.engine(self.base, VIDEO_ENGINE)
            self.pending = self.worker.request(
                "video_capture",
                filepath=self.filepath,
                out=str(stem),
                max_actors=int(self.args.get("max_actors", 2)),
                include_hands=bool(self.args.get("include_hands", True)),
                include_face=bool(self.args.get("include_face", True)),
                face_smoothing=str(self.args.get("face_smoothing") or "ADAPTIVE").upper(),
                face_smoothing_strength=float(self.args.get("face_smoothing_strength", 1.0)),
                actor_height_m=self.args.get("actor_height_m"),
                root_motion=str(self.args.get("root_motion") or "KEEP"),
                max_frames=min(motion_clip.MAX_FRAMES, max(2, int(self.args.get("max_frames") or motion_clip.MAX_FRAMES))),
            )
        except Exception as err:
            raise JobStartError(safety.path_free(f"Video capture worker failed to start: {err}", self.base)) from None

    def _start_apply_slices(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        import bpy

        if self.scene is None:
            self.stage = "failed"
            return
        self.rollback_snap = _snapshot_scene_for_rollback(self.scene)
        ctx = SimpleNamespace(scene=self.scene, view_layer=self.layer, is_live_card=False)
        ans = self.worker_answer or {}

        def _slice_ctx():
            live_wins = getattr(getattr(bpy.context, "window_manager", None), "windows", ())
            if self.window is not None and self.window in live_wins and self.scene is not None:
                return bpy.context.temp_override(window=self.window, scene=self.scene, view_layer=self.layer)
            return nullcontext()

        steps = apply_video_clips_to_scene_steps(
            ctx,
            ans.get("actors") or [],
            target_name=self.target_name,
            args=self.args,
            audio_path=self.filepath if bool(self.args.get("include_audio_lipsync", True)) else None,
            stem_name=Path(self.filepath).stem,
            start_frame_override=self.start_frame,
            extra_warnings=list(ans.get("warnings") or ()),
        )
        self.apply_slices = motion_steps.Slices(steps, scene=self.scene, context=_slice_ctx).start()
        self.stage = "apply"

    def poll(self):
        from . import job_motion_apply

        if self.stopping or self.stage == "failed":
            return None
        if self.stage == "capture":
            if self.pending is None:
                return None
            ans = self.pending.poll()
            if ans is None:
                done, total = self.pending.progress
                prog = min(0.70, 0.05 + 0.65 * (done / total)) if total else 0.05
                return {"progress": prog, "frames_done": done, "frames_total": total}
            self.worker_answer = ans
            if not ans.get("ok"):
                return None
            if self.scene is None:
                return None
            if job_motion_apply.mode_blocked() is not None:
                self.stage = "waiting_mode"
                return {"progress": 0.70}
            self._start_apply_slices()
            return {"progress": 0.72}

        if self.stage == "waiting_mode":
            if job_motion_apply.mode_blocked() is not None:
                return {"progress": 0.70}
            self._start_apply_slices()
            return {"progress": 0.72}

        if self.stage == "apply":
            if self.apply_slices is None:
                return None
            if not self.apply_slices.done:
                prog = 0.72 + 0.26 * float(self.apply_slices.progress)
                return {"progress": min(0.98, prog)}
            if job_motion_apply.hand_over_waits(self.apply_slices):
                return {"progress": 0.99}
            return None
        return None

    def stop(self):
        self.stopping = True
        if self.apply_slices is not None and not self.apply_slices.done:
            self.apply_slices.cancel()
        if self.worker is not None:
            self.worker.stop()

    def abandon(self):
        Runner.abandon(self)
        self.stopping = True
        if self.apply_slices is not None and not self.apply_slices.done:
            self.apply_slices.cancel()
        if self.rollback_snap is not None and self.scene is not None:
            _rollback_scene_snapshot(self.scene, self.rollback_snap)
            self.rollback_snap = None
        if self.worker is not None:
            self.worker.stop()
        self._cleanup_clips()

    def quit_cleanup(self):
        self.abandon()

    def _cleanup_clips(self):
        if self.clip_prefix is None:
            return
        parent = self.clip_prefix.parent
        pref = self.clip_prefix.name
        if parent.is_dir():
            for f in parent.glob(f"{pref}*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
        self.clip_prefix = None

    def _finish(self, stopped):
        import bpy

        ans = self.worker_answer if self.worker_answer is not None else (self.pending.answer if self.pending is not None else None)
        if stopped or self.stopping or ans is None:
            if self.apply_slices is not None and not self.apply_slices.done:
                self.apply_slices.cancel()
            if self.rollback_snap is not None and self.scene is not None:
                _rollback_scene_snapshot(self.scene, self.rollback_snap)
                self.rollback_snap = None
            return "cancelled", "", {"note": CANCELLED_NOTHING, "scene_changed": False}
        if not ans.get("ok"):
            code = str(ans.get("error") or "failed")
            detail = safety.path_free(str(ans.get("detail") or ""), self.base)[:300]
            return "failed", f"{code}: {detail}", {"note": VIDEO_FAILED, "error": code, "scene_changed": False}
        if self.scene is None:
            return "cancelled", "", {"note": CANCELLED_NOTHING, "scene_changed": False}

        # Fallback for synchronous/headless tests that invoke _finish directly without driving poll() through apply
        if self.apply_slices is None:
            from contextlib import nullcontext
            from types import SimpleNamespace

            live_wins = getattr(getattr(bpy.context, "window_manager", None), "windows", ())
            override = (
                bpy.context.temp_override(window=self.window, scene=self.scene, view_layer=self.layer)
                if (self.window is not None and self.window in live_wins)
                else nullcontext()
            )
            ctx = SimpleNamespace(scene=self.scene, view_layer=self.layer, is_live_card=False)
            self.rollback_snap = _snapshot_scene_for_rollback(self.scene)
            try:
                with override:
                    res = apply_video_clips_to_scene(
                        ctx,
                        ans.get("actors") or [],
                        target_name=self.target_name,
                        args=self.args,
                        audio_path=self.filepath if bool(self.args.get("include_audio_lipsync", True)) else None,
                        stem_name=Path(self.filepath).stem,
                        start_frame_override=self.start_frame,
                        extra_warnings=list(ans.get("warnings") or ()),
                    )
                    try:
                        bpy.ops.ed.undo_push(message=self.UNDO_STEP)
                    except Exception:
                        pass
            except Exception as err:
                if self.rollback_snap is not None:
                    _rollback_scene_snapshot(self.scene, self.rollback_snap)
                    self.rollback_snap = None
                detail = safety.path_free(str(err), self.base)[:300]
                return "failed", f"apply_failed: {detail}", {"note": VIDEO_FAILED, "error": "apply_failed", "scene_changed": False}
            self.rollback_snap = None
        else:
            if self.apply_slices.error is not None:
                if self.rollback_snap is not None:
                    _rollback_scene_snapshot(self.scene, self.rollback_snap)
                    self.rollback_snap = None
                detail = safety.path_free(str(self.apply_slices.error), self.base)[:300]
                return "failed", f"apply_failed: {detail}", {"note": VIDEO_FAILED, "error": "apply_failed", "scene_changed": False}
            res = self.apply_slices.result or {}
            try:
                live_wins = getattr(getattr(bpy.context, "window_manager", None), "windows", ())
                if self.window is not None and self.window in live_wins:
                    with bpy.context.temp_override(window=self.window):
                        bpy.ops.ed.undo_push(message=self.UNDO_STEP)
                else:
                    bpy.ops.ed.undo_push(message=self.UNDO_STEP)
            except Exception:
                pass
            self.rollback_snap = None

        return "done", "", {
            "backend": "video_capture_worker",
            "face_backend": ans.get("face_backend"),
            "fps": ans.get("fps"),
            "frames": ans.get("frames"),
            "truncated": bool(ans.get("truncated", False)),
            "scene_changed": True,
            **res,
        }

    def finish(self, stopped):
        try:
            return super().finish(stopped)
        finally:
            self._cleanup_clips()
