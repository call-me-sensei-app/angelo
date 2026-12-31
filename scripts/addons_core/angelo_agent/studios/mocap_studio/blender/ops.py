# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Master live Blender dispatch for ``mocap_studio_ops`` (compact <= 2 KB structured receipts)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import time

import numpy as np

from ..._shared.validation import make_error_receipt as _base_error_receipt, make_measured_receipt
from ....refusal_codes import RefusalError
from ....v300_path_guard import require_read_path, require_write_path


def _trim_receipt_payload(payload: dict, *, max_bytes: int = 900) -> dict:
    """Keep structured receipt payloads strictly compact so full receipt (measured + data + envelope) <= 2 KB."""
    def _sz(obj) -> int:
        return len(json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8"))

    if _sz(payload) <= max_bytes:
        return payload
    out = dict(payload)
    out.pop("per_actor", None)
    ct = out.get("cameras_tto")
    if isinstance(ct, dict):
        ct2 = {
            k: ct[k]
            for k in ("total", "used", "anchor_cam", "scale_cam", "scale_source", "scale_factor", "quarantined_cameras", "sync_offsets", "max_extrinsic_delta_deg", "max_extrinsic_delta_cm")
            if k in ct
        }
        if isinstance(ct2.get("quarantined_cameras"), list):
            ct2["quarantined_cameras"] = [
                {k: q[k] for k in ("cam_id", "reason", "frames") if k in q}
                for q in ct2["quarantined_cameras"][:8]
            ]
        out["cameras_tto"] = ct2
    for rk in ("reproj_px_before", "reproj_px_after"):
        if isinstance(out.get(rk), dict):
            out[rk] = {k: out[rk][k] for k in ("median", "p90") if k in out[rk]}
    if _sz(out) <= max_bytes:
        return out
    for opt_k in ("determinism", "params", "reproj_px_before", "interpenetration", "association"):
        out.pop(opt_k, None)
        if _sz(out) <= max_bytes:
            return out
    if isinstance(out.get("tto"), dict):
        out["tto"] = {k: out["tto"][k] for k in ("converged", "iterations", "observability_min_eig") if k in out["tto"]}
    if isinstance(out.get("warnings"), list) and len(out["warnings"]) > 4:
        out["warnings"] = out["warnings"][:4]
    if isinstance(out.get("actors"), list):
        out["actors"] = [
            {k: a[k] for k in ("actor_id", "target", "action", "frames", "bones_written", "shapes_written", "preview_gnm", "face_standard", "valid_ratio") if k in a}
            for a in out["actors"][:8]
        ]
    if _sz(out) <= max_bytes:
        return out
    out.pop("tto", None)
    if isinstance(out.get("warnings"), list):
        out["warnings"] = [{"code": w.get("code")} for w in out["warnings"][:4] if isinstance(w, dict)]
    if _sz(out) <= max_bytes:
        return out
    ct3 = out.get("cameras_tto")
    if isinstance(ct3, dict):
        out["cameras_tto"] = {
            k: ct3[k] for k in ("total", "used", "scale_source", "scale_factor", "quarantined_cameras", "sync_offsets") if k in ct3
        }
    out.pop("valid_ratio", None)
    out.pop("mean_reproj_px", None)
    if _sz(out) <= max_bytes:
        return out
    if isinstance(out.get("actors"), list):
        out["actors"] = [
            {k: a[k] for k in ("actor_id", "target", "action", "frames") if k in a}
            for a in out["actors"][:6]
        ]
    return out


def _ok_receipt(op: str, payload: dict, t0: float, *, scene_changed: bool = True, max_bytes: int | None = None):
    # Trim payload & avoid triple-mirroring (details + measured + data) when a byte budget is set
    body = _trim_receipt_payload(payload, max_bytes=min(800, max_bytes // 2)) if max_bytes else payload
    rec = make_measured_receipt(
        "mocap_studio_ops",
        op,
        measured=body,
        scene_changed=scene_changed,
        elapsed_ms=(time.monotonic() - t0) * 1000.0,
    )
    if max_bytes:
        rec["details"] = {"op": op, "status": body.get("status", "ok")}
    rec["data"] = rec["measured"]
    return rec


def _err_receipt(
    code: str,
    message: str,
    *,
    state: str = "unchanged",
    field: str = "",
    data: dict | None = None,
    suggested_call: dict | None = None,
):
    rec = _base_error_receipt(
        "mocap_studio_ops",
        code,
        message,
        state=state,
        field=field,
        suggested_call=suggested_call,
    )
    if data:
        rec["details"] = dict(data)
        rec["data"] = dict(data)
    return rec


def make_success_receipt(_kind, op, *, data=None, elapsed_ms=0.0, scene_changed: bool = True, max_bytes: int | None = None):
    payload = data or {}
    body = _trim_receipt_payload(payload, max_bytes=min(800, max_bytes // 2)) if max_bytes else payload
    rec = make_measured_receipt("mocap_studio_ops", op, measured=body, scene_changed=scene_changed, elapsed_ms=elapsed_ms)
    if max_bytes:
        rec["details"] = {"op": op, "status": body.get("status", "ok")}
    rec["data"] = rec["measured"]
    return rec


def make_error_receipt(_kind, code, message, *, state="unchanged", field="", data=None, suggested_call=None):
    return _err_receipt(code, message, state=state, field=field, data=data, suggested_call=suggested_call)
from ..capture.cameras import enumerate_cameras
from ..capture.gate import GrantDeniedError, default_gate
from ..capture.worker.video_worker import extract_video_motion, probe_video_backends
from ..formats.c3d import read_c3d
from ..solve.balance import apply_xcom_balance_pass
from ..solve.clocksync import fit_ntp_clock_model, resample_tracks_to_common_time
from ..solve.contacts import detect_surface_contacts, pin_limb_contacts
from ..solve.filters import one_euro_positions, one_euro_quaternions, savgol_positions, savgol_quaternions, unwrap_euler_curves
from ..solve.interact import mirror_quaternion_clip, solve_two_character_contact, solve_two_handed_prop_pin
from ..solve.lift import lift_mediapipe_holistic_sequence
from ..solve.loop import build_seamless_loop
from ..solve.markers import fill_marker_gaps, solve_markers_to_skeleton, solve_multi_actor_markers_to_skeletons
from ..solve.quat import ensure_continuity, q_conj, q_from_two_vectors, q_mul, q_normalize, q_rotate_vec, q_to_matrix
from ..solve.repair import detect_quaternion_pops, repair_quaternion_clip
from ..solve.triangulate import (
    CameraView,
    solve_multiview_multiperson_tto,
    triangulate_multi_actor_sequence,
    triangulate_sequence,
)
from ..spec import CLEAN_MODES, MOCAP_OP_HELP, MOCAP_STUDIO_OPS
from .apply import (
    apply_armature_delta_in_animated_pose,
    clean_face_mesh_action,
    duplicate_action_safely,
    find_animated_face_mesh,
    hash_action_fcurves,
    pose_bone_local_quat_to_armature_delta,
    read_armature_action_clip,
    resolve_armature_role_map,
    world_delta_to_pose_bone_local_quat,
    write_armature_action_clip,
    write_face_shape_keys_clip,
)
from .batch import run_batch_folder
from .layers import bake_offset_layer, create_offset_layer, list_offset_layers, toggle_offset_layer
from .stage import default_stage, default_vcam_stage
from .surfaces import build_scene_surface_callback, resolve_barycentric_anchor
from .vcam import default_vcam

CONTACT_STRIPS_PROP = "angelo_mocap_contact_strips_v1"


def _resolve_armature(scene, target_name: str | None):
    if target_name:
        obj = scene.objects.get(str(target_name))
        return obj if (obj is not None and obj.type == "ARMATURE") else None
    for obj in scene.objects:
        if obj.type == "ARMATURE":
            return obj
    return None


def _resolve_actor_armature(scene, actor_id: str, idx: int, target, args: dict):
    """Resolve target armature for actor ``(actor_id, idx)`` across explicit ``actor_targets``, ``targets[]`` or ``target``."""
    at_map = args.get("actor_targets")
    if isinstance(at_map, dict) and actor_id in at_map:
        obj = scene.objects.get(str(at_map[actor_id]))
        return obj if (obj is not None and obj.type == "ARMATURE") else None
    targets = args.get("targets")
    if isinstance(targets, (list, tuple)) and idx < len(targets) and targets[idx]:
        obj = scene.objects.get(str(targets[idx]))
        return obj if (obj is not None and obj.type == "ARMATURE") else None
    if idx == 0:
        return _resolve_armature(scene, target or args.get("target"))
    return None


def _resolve_actor_face_mesh(scene, actor_id: str, idx: int, args: dict):
    af_map = args.get("actor_face_targets")
    if isinstance(af_map, dict) and actor_id in af_map:
        obj = scene.objects.get(str(af_map[actor_id]))
        return obj if (obj is not None and obj.type == "MESH") else None
    f_list = args.get("face_meshes")
    if isinstance(f_list, (list, tuple)) and idx < len(f_list) and f_list[idx]:
        obj = scene.objects.get(str(f_list[idx]))
        return obj if (obj is not None and obj.type == "MESH") else None
    if idx == 0 and args.get("face_mesh"):
        obj = scene.objects.get(str(args["face_mesh"]))
        return obj if (obj is not None and obj.type == "MESH") else None
    return None


def _resolve_camera(scene, name: str | None):
    if name:
        obj = scene.objects.get(str(name))
        return obj if (obj is not None and obj.type == "CAMERA") else None
    if getattr(scene, "camera", None) is not None:
        return scene.camera
    for obj in scene.objects:
        if obj.type == "CAMERA":
            return obj
    return None


_ROLE_LANDMARK_IDS = {
    "hips": (23, 24),
    "spine": (11, 12, 23, 24),
    "chest": (11, 12),
    "head": (0, 11, 12),
    "leftUpperArm": (11, 13),
    "leftLowerArm": (13, 15),
    "rightUpperArm": (12, 14),
    "rightLowerArm": (14, 16),
    "leftUpperLeg": (23, 25),
    "leftLowerLeg": (25, 27),
    "leftFoot": (27, 31),
    "rightUpperLeg": (24, 26),
    "rightLowerLeg": (26, 28),
    "rightFoot": (28, 32),
}


def _breakdown_mask_by_bone(arm_obj, interp_mask: np.ndarray | None) -> dict[str, np.ndarray] | None:
    if interp_mask is None or not np.any(interp_mask):
        return None
    role_map = resolve_armature_role_map(arm_obj)
    n_j = interp_mask.shape[1]
    out: dict[str, np.ndarray] = {}
    for role, j_ids in _ROLE_LANDMARK_IDS.items():
        bname = role_map.get(role)
        if not bname:
            continue
        valid_ids = [j for j in j_ids if j < n_j]
        if valid_ids:
            m = np.any(interp_mask[:, valid_ids], axis=1)
            if np.any(m):
                out[bname] = m
    return out or None


def _apply_role_quats_to_armature(
    scene,
    arm_obj,
    frames,
    role_quats,
    root_pos,
    *,
    action_name: str,
    breakdown_frames=None,
):
    """Apply world-space per-role orientation trajectories onto ``arm_obj``'s exact bone hierarchy.

    Converts each bone's world-space rotation to a parent-local delta by walking ``pb.parent`` on
    ``arm_obj`` (handling arbitrary body + 42-joint finger hierarchies and rotated/scaled armatures).
    """
    role_map = resolve_armature_role_map(arm_obj)
    bname_to_role = {bn: role for role, bn in role_map.items() if role in role_quats}
    q_obj = arm_obj.matrix_world.to_quaternion()
    q_obj_inv = q_conj(np.array((float(q_obj.w), float(q_obj.x), float(q_obj.y), float(q_obj.z)), dtype=np.float64))

    b_quats = {}
    b_locs = {}
    hips_b = role_map.get("hips")
    for role, q_arr in role_quats.items():
        bname = role_map.get(role)
        if not bname or bname not in arm_obj.pose.bones:
            continue
        pb = arm_obj.pose.bones[bname]
        # Walk actual armature hierarchy to find nearest driven ancestor bone
        p_role = None
        cur_p = pb.parent
        while cur_p is not None:
            if cur_p.name in bname_to_role:
                p_role = bname_to_role[cur_p.name]
                break
            cur_p = cur_p.parent
        n_f = len(q_arr)
        local_q = np.empty((n_f, 4), dtype=np.float64)
        q_p_arr = role_quats[p_role] if p_role is not None else None
        for i in range(n_f):
            if q_p_arr is not None:
                # Child relative to driven parent (arm_obj world rotation cancels out identically)
                q_rel = q_normalize(q_mul(q_conj(q_p_arr[i]), q_arr[i]))
            else:
                # Root bone (no driven ancestor): express world rotation in armature object space
                q_rel = q_normalize(q_mul(q_obj_inv, q_arr[i]))
            local_q[i] = world_delta_to_pose_bone_local_quat(pb, q_rel)
        b_quats[bname] = ensure_continuity(local_q)
    if hips_b and hips_b in arm_obj.pose.bones and root_pos is not None and len(root_pos) == len(frames):
        pb = arm_obj.pose.bones[hips_b]
        rest_head = np.array(tuple(arm_obj.matrix_world @ pb.bone.head_local), dtype=np.float64)
        mat_inv = np.array((arm_obj.matrix_world @ pb.bone.matrix_local).to_3x3().inverted(), dtype=np.float64)
        rel = np.asarray(root_pos, dtype=np.float64) - rest_head[None, :]
        b_locs[hips_b] = (mat_inv @ rel.T).T
    act = write_armature_action_clip(
        arm_obj, frames, b_quats, b_locs or None,
        action_name=action_name, create_new_action=True,
        breakdown_frames=breakdown_frames,
    )
    return act, len(b_quats)


def _apply_two_bone_chain_deltas(
    arm,
    clip: dict,
    new_quats: dict[str, np.ndarray],
    ub: str,
    mb: str,
    u_pos: np.ndarray,
    m_pos: np.ndarray,
    e_pos: np.ndarray,
    m_new: np.ndarray,
    e_new: np.ndarray,
) -> None:
    """Apply exact sequential two-bone world-vector IK deltas in each bone's animated pose frame."""
    mw_inv = np.array(arm.matrix_world.inverted().to_3x3(), dtype=np.float64)
    n = len(clip["frames"])
    q_ub_out = np.empty((n, 4), dtype=np.float64)
    q_mb_out = np.empty((n, 4), dtype=np.float64)
    pb_mb = arm.pose.bones[mb]
    use_inherit = bool(pb_mb.bone.use_inherit_rotation)
    pose_ub = clip["arm_pose_quats"][ub]
    pose_mb = clip["arm_pose_quats"][mb]
    cur_ub = new_quats[ub]
    cur_mb = new_quats[mb]
    for fi in range(n):
        v_u_old = mw_inv @ (m_pos[fi] - u_pos[fi])
        v_u_new = mw_inv @ (m_new[fi] - u_pos[fi])
        dq_ub = q_from_two_vectors(v_u_old, v_u_new)
        q_ub_out[fi] = apply_armature_delta_in_animated_pose(pose_ub[fi], cur_ub[fi], dq_ub)

        # Lower bone inherits upper bone's rotation dq_ub: subtract dq_ub before computing residual lower delta!
        v_m_old = mw_inv @ (e_pos[fi] - m_pos[fi])
        v_m_after = q_rotate_vec(dq_ub, v_m_old) if use_inherit else v_m_old
        v_m_new = mw_inv @ (e_new[fi] - m_new[fi])
        dq_mb = q_from_two_vectors(v_m_after, v_m_new)
        q_mb_pose_after = q_normalize(q_mul(dq_ub, pose_mb[fi])) if use_inherit else pose_mb[fi]
        q_mb_out[fi] = apply_armature_delta_in_animated_pose(q_mb_pose_after, cur_mb[fi], dq_mb)
    new_quats[ub] = ensure_continuity(q_ub_out)
    new_quats[mb] = ensure_continuity(q_mb_out)


def _limb_triplets_from_roles(role_map: dict[str, str], requested: list[str] | None = None):
    all_triplets = {
        "LeftFoot": ("leftUpperLeg", "leftLowerLeg", "leftFoot"),
        "RightFoot": ("rightUpperLeg", "rightLowerLeg", "rightFoot"),
        "LeftHand": ("leftUpperArm", "leftLowerArm", "leftHand"),
        "RightHand": ("rightUpperArm", "rightLowerArm", "rightHand"),
    }
    wanted = requested or ["LeftFoot", "RightFoot"]
    out = []
    for label in wanted:
        trip = all_triplets.get(label)
        if trip and all(r in role_map for r in trip):
            out.append((label, role_map[trip[0]], role_map[trip[1]], role_map[trip[2]]))
    return out


def _fill_nan_frames_for_lift(pts3d: np.ndarray) -> np.ndarray:
    """Safely fill isolated NaN/long-gap frames by nearest valid hold ONLY for pose lifting (never writes NaN F-curves)."""
    arr = np.asarray(pts3d, dtype=np.float64).copy()
    if not np.any(~np.isfinite(arr)):
        return arr
    n_f, n_j, _ = arr.shape
    for j in range(n_j):
        ok = np.all(np.isfinite(arr[:, j, :]), axis=-1)
        if not np.any(ok):
            arr[:, j, :] = 0.0
            continue
        valid_idx = np.flatnonzero(ok)
        for f in range(n_f):
            if not ok[f]:
                nearest = valid_idx[int(np.argmin(np.abs(valid_idx - f)))]
                arr[f, j, :] = arr[nearest, j, :]
    return arr


def _normalize_detections_by_frame(raw_dbf, cams: list[CameraView]) -> list[list[list[dict]]]:
    """Accept either list-per-frame ``[cam_idx][det]`` or dict-per-frame ``{cam_id: [det]}``."""
    cam_index = {c.cam_id: i for i, c in enumerate(cams)}
    n_cams = len(cams)
    out: list[list[list[dict]]] = []
    for frame_entry in raw_dbf:
        if isinstance(frame_entry, dict):
            f_cams: list[list[dict]] = [[] for _ in range(n_cams)]
            for cid, dets in frame_entry.items():
                ci = cam_index.get(str(cid))
                if ci is not None and isinstance(dets, list):
                    f_cams[ci] = dets
            out.append(f_cams)
        elif isinstance(frame_entry, list):
            f_cams = [list(frame_entry[i]) if i < len(frame_entry) and isinstance(frame_entry[i], list) else [] for i in range(n_cams)]
            out.append(f_cams)
        else:
            out.append([[] for _ in range(n_cams)])
    return out


def apply_mocap_studio_ops(context, operation, *, gate=None, stage=None):
    """Execute one ``mocap_studio_ops`` action and return a compact v1 receipt."""
    import bpy

    t0 = time.monotonic()
    params = operation.get("parameters") or {}
    op = str(params.get("operation") or "STATUS").upper()
    target = params.get("target") or operation.get("target")
    args = dict(params.get("args") or {})
    scene = getattr(context, "scene", None) or bpy.context.scene
    active_gate = default_gate() if gate is None else gate
    active_stage = default_stage() if stage is None else stage

    if op not in MOCAP_STUDIO_OPS:
        return make_error_receipt("mocap_studio_ops", "UNSUPPORTED_OP", f"Unknown mocap_studio_ops operation: {op}", field="operation")

    # 1. HELP
    if op == "HELP":
        topic = str(args.get("topic") or "").upper()
        if topic:
            info = MOCAP_OP_HELP.get(topic)
            if info is None:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Unknown help topic: {topic}", field="args.topic")
            return make_success_receipt("mocap_studio_ops", op, data={"topic": topic, **info}, elapsed_ms=(time.monotonic() - t0) * 1000.0, scene_changed=False)
        return make_success_receipt(
            "mocap_studio_ops", op,
            data={"operations": list(MOCAP_STUDIO_OPS), "summaries": {k: v["summary"] for k, v in MOCAP_OP_HELP.items()}},
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
            scene_changed=False,
        )

    # 2. STATUS
    if op == "STATUS":
        from .... import mocap_backends
        cams = enumerate_cameras(include_browser_companion=True)
        vid = probe_video_backends()
        return make_success_receipt(
            "mocap_studio_ops", op,
            data={
                "live": active_stage.status(),
                "cameras": cams,
                "video_backends": vid,
                "stream_presets": [
                    {"port": p, "name": nm, "platforms": ["darwin", "win32", "linux"]}
                    for p, nm, _desc in mocap_backends.STREAM_PRESETS
                ],
                "active_grants": active_gate.active_grants(),
                "pending_grant_requests": active_gate.pending_requests(),
            },
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
            scene_changed=False,
        )

    # 3. IMPORT (C3D / AMCAP / BVH / FBX / KEYPOINTS_JSON)
    if op == "IMPORT":
        fp_raw = args.get("filepath")
        if not fp_raw:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "IMPORT requires args.filepath", field="args.filepath")
        try:
            fp = Path(require_read_path(fp_raw, forbid_symlinks=True))
        except RefusalError as exc:
            return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.filepath")
        if not fp.is_file():
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", f"File not found: {fp}", field="args.filepath")
        fmt = str(args.get("format") or "AUTO").upper()
        if fmt == "AUTO":
            ext = fp.suffix.lower()
            fmt = {".c3d": "C3D", ".amcap": "AMCAP", ".bvh": "BVH", ".fbx": "FBX", ".json": "KEYPOINTS_JSON"}.get(ext, "C3D")

        if fmt == "AMCAP":
            arm = _resolve_armature(scene, target or args.get("target"))
            res = active_stage.replay_capfile(
                scene, fp,
                target_name=arm.name if arm else "",
                targets=args.get("targets"),
                actor_targets=args.get("actor_targets"),
                start_frame=int(args.get("start_frame", 1)),
            )
            return make_success_receipt("mocap_studio_ops", op, data=res, elapsed_ms=(time.monotonic() - t0) * 1000.0)

        if fmt == "C3D":
            try:
                trial = read_c3d(fp)
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Failed to decode C3D: {exc}", field="args.filepath")
            pts, val = trial.points, trial.valid
            gap_rep = None
            if bool(args.get("gap_fill", True)):
                pts, val, gap_rep = fill_marker_gaps(
                    pts, val, labels=trial.labels, fps=trial.fps, max_gap_s=float(args.get("max_gap_s", 0.5)),
                )
            solved_by_actor = (
                solve_multi_actor_markers_to_skeletons(pts, val, trial.labels)
                if bool(args.get("solve_skeleton", True))
                else {}
            )
            scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
            frames = 1.0 + np.arange(len(pts), dtype=np.float64) * (scene_fps / max(1.0, trial.fps))
            actor_receipts = []
            primary_action = None
            total_bones = 0
            all_roles: set[str] = set()
            for idx, (aid, solved) in enumerate(solved_by_actor.items()):
                all_roles.update(solved.keys())
                arm = _resolve_actor_armature(scene, aid, idx, target, args)
                act_name = None
                bw = 0
                if arm is not None and solved:
                    role_quats = {r: q for r, (_p, q) in solved.items()}
                    root_p = solved["hips"][0] if "hips" in solved else None
                    suffix = f"_{aid}" if len(solved_by_actor) > 1 else ""
                    act, bw = _apply_role_quats_to_armature(
                        scene, arm, frames, role_quats, root_p, action_name=f"{fp.stem}{suffix}_C3D",
                    )
                    act_name = act.name
                    if primary_action is None:
                        primary_action = act_name
                    total_bones += bw
                actor_receipts.append({
                    "actor_id": aid,
                    "target": arm.name if arm is not None else None,
                    "action": act_name,
                    "bones_written": bw,
                    "solved_roles": sorted(solved.keys()),
                })
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={
                    "format": "C3D",
                    "processor": trial.processor,
                    "frames": int(len(pts)),
                    "markers": len(trial.labels),
                    "fps": trial.fps,
                    "solved_roles": sorted(all_roles),
                    "action": primary_action,
                    "bones_written": total_bones,
                    "actors": actor_receipts,
                    "rigid_gaps_filled": gap_rep.rigid_gaps_filled if gap_rep else 0,
                    "cubic_gaps_filled": gap_rep.cubic_gaps_filled if gap_rep else 0,
                    "flagged_long_gaps": gap_rep.flagged_long_gaps[:5] if gap_rep else [],
                },
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
            )

        if fmt == "KEYPOINTS_JSON":
            return apply_mocap_studio_ops(
                context,
                {"kind": "mocap_studio_ops", "target": target, "parameters": {"operation": "VIDEO", "target": target, "args": {**args, "backend": "KEYPOINTS_JSON"}}},
                gate=active_gate, stage=active_stage,
            )

        if fmt == "BVH":
            bpy.ops.import_anim.bvh(filepath=str(fp))
            return make_success_receipt("mocap_studio_ops", op, data={"format": "BVH", "filepath": str(fp)}, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if fmt == "FBX":
            bpy.ops.import_scene.fbx(filepath=str(fp))
            return make_success_receipt("mocap_studio_ops", op, data={"format": "FBX", "filepath": str(fp)}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

        return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Unsupported import format: {fmt}", field="args.format")

    # 4. VIDEO (Async isolated worker for real video -> rigid clip -> GNM preview / retarget -> face router -> finish; synchronous for KEYPOINTS_JSON)
    if op == "VIDEO":
        import tempfile
        from .... import job_manager, job_mocap_video, motion_install, motion_runtime
        from ..solve.mono_pose import build_rigid_motion_clip
        from .face_router import apply_face_clip_routed

        from ..spec import validate_video_args
        from .... import face_rig_spec, motion_clip, motion_models
        from ....job_motion import admit_rig, refuse_stretched_time
        from ...gnm_head.body_model import resolve_gnm_body_pack_status

        arg_err = validate_video_args(args, max_frames_limit=motion_clip.MAX_FRAMES)
        if arg_err is not None:
            ecode, emsg, efield = arg_err
            return make_error_receipt(
                "mocap_studio_ops",
                ecode,
                emsg,
                field=efield,
                suggested_call={"kind": "mocap_studio_ops", "parameters": {"operation": "HELP"}} if efield == "args" else None,
            )

        fp_raw = args.get("filepath")
        if not fp_raw:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "VIDEO requires args.filepath", field="args.filepath")
        try:
            fp_checked = Path(require_read_path(fp_raw, forbid_symlinks=True))
        except RefusalError as exc:
            return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.filepath")
        if not fp_checked.is_file():
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", f"Video or keypoints file not found: {fp_checked}", field="args.filepath")

        be = str(args.get("backend") or "AUTO").upper()
        is_json = fp_checked.suffix.lower() == ".json" or be == "KEYPOINTS_JSON"

        if is_json:
            try:
                extracted = extract_video_motion(
                    fp_checked,
                    backend="KEYPOINTS_JSON",
                    include_hands=bool(args.get("include_hands", True)),
                    include_face=bool(args.get("include_face", True)),
                    max_actors=int(args.get("max_actors", 2)),
                    gate=active_gate,
                )
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args.filepath")

            actors = extracted.get("actors") or []
            use_retarget_pipe = bool(args.get("gnm_preview", False) or args.get("use_retarget", False))
            if not use_retarget_pipe and actors and not any(bool(a.get("already_blender_space")) for a in actors):
                use_retarget_pipe = True

            if use_retarget_pipe and actors:
                src_fps = float(extracted.get("fps") or 30.0)
                with tempfile.TemporaryDirectory(prefix="angelo_vid_kp_") as tmp_dir:
                    clip_entries = []
                    for idx, actor in enumerate(actors):
                        aid = str(actor["actor_id"])
                        pw = actor["pose_world_33"]
                        if len(pw) < 2:
                            continue
                        # Convert optional face dict list -> [T, 68]
                        face_w = None
                        face_conf = None
                        f_frames = actor.get("face_frames") or []
                        if f_frames and bool(args.get("include_face", True)):
                            from ...gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS, arkit52_to_openxr68, normalize_openxr_name
                            oxr_idx = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}
                            _ambig_oxr = frozenset({"mouthleft", "mouthright", "tongueout"})
                            face_w = np.zeros((len(pw), 68), dtype=np.float32)
                            face_conf = np.zeros(len(pw), dtype=np.float32)
                            for fi, raw_f in enumerate(f_frames[: len(pw)]):
                                if not isinstance(raw_f, dict) or not raw_f:
                                    continue
                                oxr_u = 0
                                ark_u = 0
                                for k in raw_f.keys():
                                    kl = str(k).strip().lower().replace("_", "")
                                    if kl in _ambig_oxr:
                                        continue
                                    if normalize_openxr_name(k) is not None:
                                        oxr_u += 1
                                    elif face_rig_spec.canonical(k) is not None:
                                        ark_u += 1
                                hit = False
                                if ark_u > oxr_u:
                                    ark_in = {}
                                    for k, v in raw_f.items():
                                        fv = float(v)
                                        if math.isfinite(fv):
                                            ark_in[face_rig_spec.canonical(k) or k] = float(np.clip(fv, 0.0, 1.0))
                                    conv = arkit52_to_openxr68(ark_in)
                                    for nm, v in conv.items():
                                        if nm in oxr_idx:
                                            face_w[fi, oxr_idx[nm]] = float(v)
                                            hit = True
                                else:
                                    for k, v in raw_f.items():
                                        fv = float(v)
                                        if not math.isfinite(fv):
                                            continue
                                        nm = normalize_openxr_name(k)
                                        if nm in oxr_idx:
                                            face_w[fi, oxr_idx[nm]] = float(np.clip(fv, 0.0, 1.0))
                                            hit = True
                                    if not hit:
                                        ark_in = {}
                                        for k, v in raw_f.items():
                                            fv = float(v)
                                            if math.isfinite(fv):
                                                ark_in[face_rig_spec.canonical(k) or k] = float(np.clip(fv, 0.0, 1.0))
                                        conv = arkit52_to_openxr68(ark_in)
                                        for nm, v in conv.items():
                                            if nm in oxr_idx:
                                                face_w[fi, oxr_idx[nm]] = float(v)
                                                hit = True
                                if hit:
                                    face_conf[fi] = 0.9
                        header, arrays, meta = build_rigid_motion_clip(
                            pw,
                            pose_img_33=actor.get("pose_image_33"),
                            left_hand_21=actor.get("left_hand_21"),
                            right_hand_21=actor.get("right_hand_21"),
                            face_w_68=face_w,
                            face_conf=face_conf,
                            gaze_yaw_pitch=actor.get("gaze_frames"),
                            fps=src_fps,
                            actor_height_m=args.get("actor_height_m"),
                            root_motion=str(args.get("root_motion") or "KEEP"),
                            already_blender_space=bool(actor.get("already_blender_space", False)),
                            source_label="Angelo Keypoints JSON",
                        )
                        stem = Path(tmp_dir) / f"clip_{idx}"
                        np.savez_compressed(stem.with_suffix(".npz"), **arrays)
                        stem.with_suffix(".json").write_text(json.dumps(header), encoding="utf-8")
                        clip_entries.append({"actor_id": aid, "clip": str(stem), **meta})

                    raw_aud = extracted.get("audio_path")
                    checked_aud = None
                    if raw_aud and bool(args.get("include_audio_lipsync", True)):
                        try:
                            checked_aud = str(require_read_path(raw_aud, forbid_symlinks=True))
                        except RefusalError as exc:
                            return make_error_receipt(
                                "mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.filepath",
                            )
                    try:
                        res = job_mocap_video.apply_video_clips_to_scene(
                            context,
                            clip_entries,
                            target_name=target or args.get("target"),
                            args=args,
                            audio_path=checked_aud,
                            stem_name=fp_checked.stem,
                        )
                    except RuntimeError as exc:
                        emsg = str(exc)
                        ecode = "TARGET_MISSING" if ("NO_TARGET" in emsg or "TARGET_MISSING" in emsg) else "VIDEO_APPLY_FAILED"
                        return make_error_receipt("mocap_studio_ops", ecode, emsg, field="target")
                return _ok_receipt(
                    op,
                    {"backend": extracted["backend"], "fps": src_fps, **res},
                    t0,
                    scene_changed=True,
                    max_bytes=1900,
                )

            # Exact world-space blender_space=True keypoints path (preserves absolute world coordinates)
            applied_actors = []
            src_fps = float(extracted.get("fps") or 30.0)
            scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
            start_f = float(args.get("start_frame", 1))
            for idx, actor in enumerate(actors):
                n_f = int(actor["frames"])
                frames = start_f + np.arange(n_f, dtype=np.float64) * (scene_fps / max(1.0, src_fps))
                aid = str(actor["actor_id"])
                arm = _resolve_actor_armature(scene, aid, idx, target, args)
                face_obj = _resolve_actor_face_mesh(scene, aid, idx, args)
                act_name = None
                bones_n = 0
                shapes_n = 0
                if arm is not None:
                    act, bones_n = _apply_role_quats_to_armature(
                        scene, arm, frames, actor["role_quats"], actor["root_pos"],
                        action_name=f"{fp_checked.stem}_{aid}",
                    )
                    act_name = act.name
                    if bool(args.get("include_face", True)) and face_obj is not None and actor.get("face_frames"):
                        f_rows = actor["face_frames"]
                        g_arr = actor.get("gaze_frames")
                        f_sm = str(args.get("face_smoothing") or "ADAPTIVE").upper()
                        f_st = float(args.get("face_smoothing_strength", 1.0))
                        if f_sm != "NONE" and f_st > 1e-6 and len(f_rows) >= 3:
                            from ..solve.face_smooth import stabilize_face_curves, stabilize_gaze_rad
                            all_k = sorted({k for row in f_rows if isinstance(row, dict) for k in row.keys()})
                            if all_k:
                                raw_m = {k: np.array([float((row or {}).get(k, 0.0)) for row in f_rows], dtype=np.float64) for k in all_k}
                                cln_m, _fs = stabilize_face_curves(raw_m, fps=src_fps, preset=f_sm, strength=f_st)
                                f_rows = [{k: float(cln_m[k][i]) for k in all_k} for i in range(len(f_rows))]
                            if g_arr is not None and len(g_arr) >= 3:
                                g_arr = stabilize_gaze_rad(np.asarray(g_arr, dtype=np.float32), fps=src_fps, preset=f_sm, strength=f_st)
                        f_res = apply_face_clip_routed(
                            scene, face_obj, arm, frames, f_rows,
                            gaze_yaw_pitch=g_arr,
                            action_name=f"{act_name}_Face",
                        )
                        shapes_n = int(f_res["keys_written"])
                applied_actors.append({
                    "actor_id": aid,
                    "target": arm.name if arm is not None else None,
                    "frames": n_f,
                    "roles": len(actor["role_quats"]),
                    "action": act_name,
                    "bones_written": bones_n,
                    "shapes_written": shapes_n,
                })
            return _ok_receipt(
                op,
                {"backend": extracted["backend"], "fps": src_fps, "actors": applied_actors},
                t0,
                scene_changed=True,
                max_bytes=1900,
            )

        # Non-JSON real video file: handle remote/optional refusals first
        if be == "ANGELO_SERVER":
            try:
                active_gate.require("remote_upload")
            except GrantDeniedError as exc:
                req = active_gate.request_from_agent(exc.grant_class, reason=str(exc))
                return make_error_receipt("mocap_studio_ops", "GRANT_REQUIRED", str(exc), state="unchanged", data={"grant_request": req})
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "No angelo-server endpoint configured in preferences.", field="args.backend")
        if be == "RTMW3D_ONNX":
            return make_error_receipt(
                "mocap_studio_ops", "DETECTOR_MISSING",
                "RTMW3D ONNX weights are not installed. Install the Apache-2.0 Video Capture pack or supply a keypoints JSON.",
                field="args.backend",
            )

        base = motion_install.root()
        if base is None or not (
            motion_install.installed(base, job_mocap_video.VIDEO_PACK)
            and motion_runtime.installed(base, job_mocap_video.VIDEO_ENGINE)
        ):
            pack_mb = round(float(motion_models.pack_size("video_capture")) / 1e6, 1) if "video_capture" in motion_models.PACKS else 109.3
            dl_call = {"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "CAPTURE"}}
            return make_error_receipt(
                "mocap_studio_ops",
                "PACK_REQUIRED",
                f"Video Capture pack ({pack_mb} MB, Apache-2.0) and private runtime are not installed. "
                "Call gnm_head_studio(operation='DOWNLOAD_PACK', pack='CAPTURE') to request user approval, or download it in Animator Pack -> MoCap -> Video.",
                field="args.filepath",
                data={"pack": job_mocap_video.VIDEO_PACK, "suggested_call": dl_call},
                suggested_call=dl_call,
            )

        explicit_tgt = target or args.get("target")
        primary_arm = _resolve_armature(scene, explicit_tgt)
        if explicit_tgt and primary_arm is None:
            return make_error_receipt(
                "mocap_studio_ops", "NOT_FOUND",
                f"Target armature '{explicit_tgt}' not found in scene.",
                field="target",
            )
        if primary_arm is None:
            gnm_prev = bool(args.get("gnm_preview", False))
            bst = resolve_gnm_body_pack_status() if gnm_prev else {}
            if not (gnm_prev and bst.get("installed") and bst.get("ready_for_openxr")):
                return make_error_receipt(
                    "mocap_studio_ops", "NO_TARGET",
                    "No target armature is in the scene (and GNM Body preview is unavailable). "
                    "Add/select a humanoid rig or install GNM Body v4.0 with gnm_preview=True.",
                    field="target",
                )
        mgr = None
        try:
            from .... import job_ui
            mgr = job_ui.manager()
        except Exception:
            mgr = job_manager.shared()
        win = getattr(context, "window", None) or getattr(bpy.context, "window", None)
        if mgr is not None and win is not None:
            try:
                minutes_budget = max(1.0, float(args.get("minutes", float(args.get("timeout_s", 600.0)) / 60.0)))
                req = {
                    "kind": "MOCAP_VIDEO",
                    "filepath": str(fp_checked),
                    "minutes": minutes_budget,
                    "args": dict(args),
                    "queue": bool(args.get("queue", False)),
                }
                runner = job_mocap_video.VideoMocapRunner(win, req, str(fp_checked.parent), target=primary_arm, args=args)
                record = mgr.submit("mocap_studio_ops", "video", req, runner)
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", getattr(exc, "code", "VALIDATION") or "VALIDATION", str(exc), field="args.filepath")
            if record.get("status") == "failed":
                return make_error_receipt(
                    "mocap_studio_ops",
                    "JOB_START_FAILED",
                    str(record.get("reason") or "Video motion capture job failed to start"),
                    field="args.filepath",
                    data={"job_id": record.get("id")},
                )
            poll_call = {"kind": "mocap_studio_ops", "parameters": {"operation": "JOB", "args": {"action": "STATUS", "job_id": record["id"]}}}
            return _ok_receipt(
                op,
                {
                    "status": "JOB_STARTED",
                    "job_id": record["id"],
                    "kind": "MOCAP_VIDEO",
                    "target": primary_arm.name if primary_arm else None,
                    "suggested_call": poll_call,
                },
                t0,
                scene_changed=False,
                max_bytes=1900,
            )

        # Headless / direct execution fallback without a modal JobManager window timer (enforce same admission!)
        try:
            if primary_arm is not None:
                admit_rig(primary_arm)
            refuse_stretched_time(scene)
        except Exception as exc:
            return make_error_receipt("mocap_studio_ops", getattr(exc, "code", "VALIDATION") or "VALIDATION", str(exc), field="target")
        start_f_fixed = int(args["start_frame"]) if args.get("start_frame") is not None else max(1, int(scene.frame_current))
        import tempfile
        with tempfile.TemporaryDirectory(prefix="angelo_vid_run_") as tmp_dir:
            stem = Path(tmp_dir) / "capture"
            worker = motion_runtime.engine(base, job_mocap_video.VIDEO_ENGINE)
            pending = worker.request(
                "video_capture",
                filepath=str(fp_checked),
                out=str(stem),
                max_actors=int(args.get("max_actors", 2)),
                include_hands=bool(args.get("include_hands", True)),
                include_face=bool(args.get("include_face", True)),
                face_smoothing=str(args.get("face_smoothing") or "ADAPTIVE").upper(),
                face_smoothing_strength=float(args.get("face_smoothing_strength", 1.0)),
                actor_height_m=args.get("actor_height_m"),
                root_motion=str(args.get("root_motion") or "KEEP"),
                max_frames=min(motion_clip.MAX_FRAMES, max(2, int(args.get("max_frames") or motion_clip.MAX_FRAMES))),
            )
            ans = worker.wait(pending, timeout=float(args.get("timeout_s", 600.0)))
            if not ans.get("ok"):
                return make_error_receipt("mocap_studio_ops", str(ans.get("error") or "VIDEO_FAILED"), str(ans.get("detail") or "Video capture failed"), field="args.filepath")
            res = job_mocap_video.apply_video_clips_to_scene(
                context,
                ans.get("actors") or [],
                target_name=primary_arm.name if primary_arm else None,
                args=args,
                audio_path=fp_checked if bool(args.get("include_audio_lipsync", True)) else None,
                stem_name=fp_checked.stem,
                start_frame_override=start_f_fixed,
                extra_warnings=list(ans.get("warnings") or ()),
            )
        return _ok_receipt(
            op,
            {"backend": "video_capture_worker", "face_backend": ans.get("face_backend"), "fps": ans.get("fps"), "frames": ans.get("frames"), "truncated": bool(ans.get("truncated", False)), **res},
            t0,
            scene_changed=True,
            max_bytes=1900,
        )

    # 4b. PHOTO_TO_POSE (Single still image or single-frame keypoints JSON -> editable 3D body + 42-joint hand pose)
    if op == "PHOTO_TO_POSE":
        import tempfile
        from mathutils import Vector
        from .... import (
            job_mocap_video,
            motion_clip,
            motion_engine,
            motion_install,
            motion_models,
            motion_runtime,
            retarget as core_retarget,
            rig_pose_write,
        )
        from ...pose_library.pose_bank_apply import (
            _evaluated_lowest_mesh_z,
            inspect_armature_pose_quality,
            resolve_armature_roles,
        )
        from ...pose_library.pose_bank_guards import (
            clamp_armature_pose_rom,
            count_pose_rom_constraints,
            install_pose_rom_constraints,
            resolve_armature_collisions,
            set_rom_constraints_muted,
        )
        from ..solve.mono_pose import build_rigid_motion_clip

        fp = args.get("filepath")
        if not fp:
            return make_error_receipt(
                "mocap_studio_ops", "NOT_FOUND",
                "PHOTO_TO_POSE requires args.filepath (still photo .png/.jpg/.webp or keypoints .json)",
                field="args.filepath",
            )
        try:
            fp_checked = Path(require_read_path(fp, forbid_symlinks=True))
        except RefusalError as exc:
            return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.filepath")
        if not fp_checked.is_file():
            return make_error_receipt(
                "mocap_studio_ops", "NOT_FOUND",
                f"PHOTO_TO_POSE source file does not exist: {fp}",
                field="args.filepath",
            )

        max_actors = max(1, min(6, int(args.get("max_actors", 2))))
        include_hands = bool(args.get("include_hands", True))
        lock_ground = bool(args.get("lock_ground", True))
        ground_z = float(args.get("ground_z", 0.0))
        enforce_limits = bool(args.get("enforce_limits", True))
        avoid_collisions = bool(args.get("avoid_collisions", True))
        install_constraints = bool(args.get("install_constraints", True))
        spawn_mannequin = bool(args.get("spawn_mannequin", False))
        keyframe = bool(args.get("keyframe", False))
        gender = str(args.get("gender") or "FEMALE").upper()
        vl = getattr(context, "view_layer", None) or getattr(bpy.context, "view_layer", None)

        def _dup_single_frame(raw, expected_pts: int):
            if raw is None:
                return None
            arr = np.asarray(raw, dtype=np.float64)
            if arr.ndim == 2 and arr.shape[0] >= expected_pts and arr.shape[1] >= 3:
                f0 = arr[:expected_pts, :3]
                return np.stack([f0, f0], axis=0)
            if arr.ndim == 3 and arr.shape[0] >= 1 and arr.shape[1] >= expected_pts and arr.shape[2] >= 3:
                f0 = arr[0, :expected_pts, :3]
                return np.stack([f0, f0], axis=0)
            return None

        with tempfile.TemporaryDirectory(prefix="angelo_photo_pose_") as tmp_dir:
            clip_entries: list[dict] = []
            backend_name = "keypoints_json"
            if fp_checked.suffix.lower() == ".json":
                try:
                    doc = json.loads(fp_checked.read_text(encoding="utf-8"))
                except Exception as exc:
                    return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Invalid JSON: {exc}", field="args.filepath")
                raw_actors = doc.get("actors") if isinstance(doc, dict) and isinstance(doc.get("actors"), list) else None
                if not raw_actors:
                    raw_actors = [doc] if isinstance(doc, dict) else []
                img_w = int(doc.get("width") or 1280) if isinstance(doc, dict) else 1280
                img_h = int(doc.get("height") or 720) if isinstance(doc, dict) else 720
                for idx_a, a_doc in enumerate(raw_actors[:max_actors]):
                    if not isinstance(a_doc, dict):
                        continue
                    pw = _dup_single_frame(a_doc.get("pose_world_33") or a_doc.get("pose_world") or a_doc.get("landmarks_3d"), 33)
                    if pw is None:
                        continue
                    pi = _dup_single_frame(a_doc.get("pose_image_33") or a_doc.get("pose_img_33"), 33)
                    lh = _dup_single_frame(a_doc.get("left_hand_21"), 21) if include_hands else None
                    rh = _dup_single_frame(a_doc.get("right_hand_21"), 21) if include_hands else None
                    lh_v = np.array([True, True], dtype=bool) if lh is not None else None
                    rh_v = np.array([True, True], dtype=bool) if rh is not None else None
                    bl_space = bool(a_doc.get("already_blender_space", doc.get("already_blender_space", False) if isinstance(doc, dict) else False))
                    header, arrays, meta = build_rigid_motion_clip(
                        pw,
                        pose_img_33=pi,
                        left_hand_21=lh,
                        left_hand_valid=lh_v,
                        right_hand_21=rh,
                        right_hand_valid=rh_v,
                        width=int(a_doc.get("width") or img_w),
                        height=int(a_doc.get("height") or img_h),
                        fps=30.0,
                        actor_height_m=args.get("actor_height_m"),
                        root_motion="IN_PLACE",
                        already_blender_space=bl_space,
                        source_label="Angelo Photo-to-Pose Keypoints JSON",
                    )
                    stem = Path(tmp_dir) / f"photo_actor_{idx_a + 1}"
                    np.savez_compressed(f"{stem}.npz", **arrays)
                    Path(f"{stem}.json").write_text(json.dumps(header), encoding="utf-8")
                    obs = meta.get("observed") or {}
                    clip_entries.append({
                        "actor_id": str(a_doc.get("actor_id") or f"A{idx_a + 1}"),
                        "clip_stem": str(stem),
                        "hands_detected": {"left": lh is not None, "right": rh is not None},
                        "body_observed_pct": float(obs.get("body_pct", 100.0)),
                    })
                if not clip_entries:
                    return make_error_receipt(
                        "mocap_studio_ops", "VALIDATION",
                        "Keypoints JSON must contain pose_world_33 (shape [33,3] or [T,33,3]) or actors[].pose_world_33.",
                        field="args.filepath",
                    )
            else:
                backend_name = "video_capture_photo"
                base = motion_install.root()
                if base is None or not (
                    motion_install.installed(base, job_mocap_video.VIDEO_PACK)
                    and motion_runtime.installed(base, job_mocap_video.VIDEO_ENGINE)
                ):
                    pack_mb = round(float(motion_models.pack_size("video_capture")) / 1e6, 1) if "video_capture" in motion_models.PACKS else 109.3
                    dl_call = {"kind": "gnm_head_studio", "parameters": {"operation": "DOWNLOAD_PACK", "pack": "CAPTURE"}}
                    return make_error_receipt(
                        "mocap_studio_ops",
                        "PACK_REQUIRED",
                        f"Video Capture pack ({pack_mb} MB, Apache-2.0) and private runtime are required for Photo-to-Pose on images. "
                        "Call gnm_head_studio(operation='DOWNLOAD_PACK', pack='CAPTURE') to request user approval, or download it in Animator Pack -> MoCap -> Video.",
                        field="args.filepath",
                        data={"pack": job_mocap_video.VIDEO_PACK, "suggested_call": dl_call},
                        suggested_call=dl_call,
                    )
                try:
                    worker = motion_runtime.engine(base, job_mocap_video.VIDEO_ENGINE)
                    pending = worker.request(
                        "photo_pose",
                        filepath=str(fp_checked),
                        out=str(Path(tmp_dir) / "photo"),
                        max_actors=max_actors,
                        include_hands=include_hands,
                        actor_height_m=args.get("actor_height_m"),
                    )
                    ans = worker.wait(pending, timeout=float(args.get("timeout_s", 90.0)))
                except (motion_engine.EngineError, RuntimeError, OSError) as exc:
                    return make_error_receipt(
                        "mocap_studio_ops", "PHOTO_POSE_FAILED",
                        f"Photo-to-Pose worker failed: {exc}",
                        field="args.filepath",
                    )
                if not ans.get("ok"):
                    return make_error_receipt(
                        "mocap_studio_ops",
                        str(ans.get("error") or "PHOTO_POSE_FAILED").upper(),
                        str(ans.get("detail") or "Photo-to-Pose detection failed"),
                        field="args.filepath",
                    )
                clip_entries = list(ans.get("actors") or [])
                if not clip_entries:
                    return make_error_receipt(
                        "mocap_studio_ops", "NO_PERSON",
                        "No human pose detected in photo.",
                        field="args.filepath",
                    )

            explicit_primary = target or args.get("target")
            if explicit_primary:
                chk_arm = scene.objects.get(str(explicit_primary))
                if chk_arm is None or chk_arm.type != "ARMATURE":
                    return make_error_receipt(
                        "mocap_studio_ops", "NOT_FOUND",
                        f"Target armature '{explicit_primary}' not found in scene.",
                        field="target",
                    )

            cur_frame = int(scene.frame_current)
            applied_actors = []
            for idx_e, entry in enumerate(clip_entries):
                aid = str(entry.get("actor_id") or f"A{idx_e + 1}")
                arm_obj = _resolve_actor_armature(scene, aid, idx_e, target, args)
                if arm_obj is None and idx_e == 0 and not explicit_primary:
                    act_obj = getattr(context, "active_object", None) or getattr(bpy.context, "active_object", None)
                    if act_obj is not None and act_obj.type == "ARMATURE":
                        arm_obj = act_obj
                spawned = False
                if arm_obj is None and spawn_mannequin:
                    from ....ref_sandbox_build import spawn_studio_mannequin
                    cut = "WOMENS" if gender in ("FEMALE", "WOMENS") else "MENS"
                    arm_obj, _body_obj, _floor_obj = spawn_studio_mannequin(scene, cut=cut, mode="POSES")
                    if arm_obj is not None and idx_e > 0:
                        arm_obj.location.x += float(idx_e) * 0.85
                    spawned = arm_obj is not None
                if arm_obj is None:
                    if idx_e == 0:
                        return make_error_receipt(
                            "mocap_studio_ops", "NO_TARGET",
                            "No target armature found in scene. Select/add a humanoid rig or pass args.spawn_mannequin=True.",
                            field="target",
                        )
                    continue

                clip_stem = Path(str(entry["clip_stem"]))
                clip = motion_clip.read(clip_stem)
                motion_clip.settle_on_floor(clip)
                temp_source = None
                prev_ad = arm_obj.animation_data
                prev_act = prev_ad.action if prev_ad is not None else None
                created_tmp_act = None
                try:
                    temp_source = motion_clip.build_source(
                        clip, f"_angelo_photo_src_{idx_e}", scene.collection, scene, start_frame=cur_frame,
                    )
                    core_retarget.retarget(
                        temp_source,
                        arm_obj,
                        root_motion="IN_PLACE",
                        limbs="FK",
                        plant_feet=False,
                    )
                    if arm_obj.animation_data and arm_obj.animation_data.action and arm_obj.animation_data.action != prev_act:
                        created_tmp_act = arm_obj.animation_data.action
                    scene.frame_set(cur_frame)
                    if vl is not None:
                        vl.update()

                    # Snapshot solved pose transforms so we can cleanly drop temp action without losing pose
                    pose_snap = {}
                    for pb in arm_obj.pose.bones:
                        pose_snap[pb.name] = (
                            pb.location.copy(),
                            pb.rotation_mode,
                            pb.rotation_quaternion.copy(),
                            pb.rotation_euler.copy(),
                            tuple(pb.rotation_axis_angle),
                            pb.scale.copy(),
                        )
                finally:
                    if arm_obj.animation_data is not None:
                        arm_obj.animation_data.action = prev_act
                    if created_tmp_act is not None and created_tmp_act.users == 0:
                        try:
                            bpy.data.actions.remove(created_tmp_act)
                        except Exception:
                            pass
                    if temp_source is not None:
                        src_act = temp_source.animation_data.action if temp_source.animation_data else None
                        src_data = temp_source.data
                        try:
                            bpy.data.objects.remove(temp_source, do_unlink=True)
                        except Exception:
                            pass
                        if src_data is not None and src_data.users == 0:
                            try:
                                bpy.data.armatures.remove(src_data)
                            except Exception:
                                pass
                        if src_act is not None and src_act.users == 0:
                            try:
                                bpy.data.actions.remove(src_act)
                            except Exception:
                                pass

                # Write snapshotted static pose back onto target armature (muting any existing PoseROM constraints while solving)
                set_rom_constraints_muted(arm_obj, True)
                bones_written = 0
                rom_clamped: dict[str, float] = {}
                col_res = {"pushes": 0, "partner_shifted_mm": 0.0, "remaining_collisions": 0, "max_penetration_mm": 0.0}
                try:
                    for bname, (loc, rmode, rquat, reul, raa, scl) in pose_snap.items():
                        pb = arm_obj.pose.bones.get(bname)
                        if pb is None:
                            continue
                        pb.location = loc
                        pb.rotation_mode = rmode
                        if rmode == "QUATERNION":
                            pb.rotation_quaternion = rquat
                        elif rmode == "AXIS_ANGLE":
                            pb.rotation_axis_angle = raa
                        else:
                            pb.rotation_euler = reul
                        pb.scale = scl
                        bones_written += 1

                    if vl is not None:
                        vl.update()

                    roles_t, _ = resolve_armature_roles(arm_obj)
                    if enforce_limits and roles_t:
                        rom_clamped.update(clamp_armature_pose_rom(arm_obj, roles_t, view_layer=vl))
                    if avoid_collisions and roles_t:
                        col_res = resolve_armature_collisions(scene, arm_obj, roles_t, view_layer=vl)
                        if enforce_limits and col_res["pushes"] > 0:
                            rom_clamped.update(clamp_armature_pose_rom(arm_obj, roles_t, view_layer=vl))

                    # Ground cleanly to ground_z via Hips bone (or object Z fallback)
                    ground_gap_mm = 0.0
                    if lock_ground:
                        low_z = _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=vl)
                        if low_z is None:
                            mw = arm_obj.matrix_world
                            low_z = min(
                                min(float((mw @ pb.head).z), float((mw @ pb.tail).z))
                                for pb in arm_obj.pose.bones
                            )
                        dz = float(ground_z) - float(low_z)
                        if abs(dz) > 1e-4:
                            hips_bn = roles_t.get("Hips")
                            if hips_bn and hips_bn in arm_obj.pose.bones and hips_bn in arm_obj.data.bones:
                                mw_rot = arm_obj.matrix_world.to_3x3().normalized()
                                h_rest_w = (mw_rot @ arm_obj.data.bones[hips_bn].matrix_local.to_3x3()).normalized()
                                arm_obj.pose.bones[hips_bn].location += h_rest_w.inverted() @ Vector((0.0, 0.0, dz))
                            else:
                                arm_obj.location.z += dz
                        if vl is not None:
                            vl.update()
                        low_after = _evaluated_lowest_mesh_z(scene, arm_obj, view_layer=vl)
                        if low_after is not None:
                            ground_gap_mm = round((low_after - float(ground_z)) * 1000.0, 2)
                finally:
                    set_rom_constraints_muted(arm_obj, False)

                if install_constraints and roles_t:
                    install_pose_rom_constraints(arm_obj, roles_t)

                if keyframe:
                    for pb in arm_obj.pose.bones:
                        dp = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                        pb.keyframe_insert(data_path=dp, frame=cur_frame)
                        if pb.location.length > 1e-5:
                            pb.keyframe_insert(data_path="location", frame=cur_frame)

                qual = inspect_armature_pose_quality(scene, arm_obj, ground_z=ground_z, view_layer=vl)
                applied_actors.append({
                    "actor_id": aid,
                    "target": arm_obj.name,
                    "spawned_mannequin": spawned,
                    "bones_written": bones_written,
                    "hands_detected": entry.get("hands_detected"),
                    "body_observed_pct": entry.get("body_observed_pct"),
                    "ground_gap_mm": ground_gap_mm,
                    "is_balanced": qual["is_balanced"],
                    "rom_clean": qual["rom_clean"],
                    "rom_clamped_bones": rom_clamped,
                    "collision_pushes": col_res["pushes"],
                    "remaining_collisions": qual["total_collision_count"],
                    "constraints_installed": count_pose_rom_constraints(arm_obj),
                })

            return _ok_receipt(
                op,
                {
                    "backend": backend_name,
                    "source": fp_checked.name,
                    "actors": applied_actors,
                    "actor_count": len(applied_actors),
                    "keyframed": keyframe,
                },
                t0,
                scene_changed=True,
                max_bytes=1900,
            )

    # 5. TRIANGULATE (Multi-camera multi-person TTO: self-calibrating Schur BA + unlabeled epipolar tracking + pentadiagonal smoothing + capsule anti-interpenetration)
    if op == "TRIANGULATE":
        sp = args.get("session_path")
        if not sp:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "TRIANGULATE requires existing args.session_path JSON", field="args.session_path")
        try:
            sp_checked = Path(require_read_path(sp, forbid_symlinks=True))
        except RefusalError as exc:
            return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.session_path")
        if not sp_checked.is_file():
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "TRIANGULATE requires existing args.session_path JSON", field="args.session_path")
        try:
            doc = json.loads(sp_checked.read_text(encoding="utf-8"))
            cams = [
                CameraView(
                    cam_id=str(c.get("id", f"cam_{i}")),
                    K=np.asarray(c["K"], dtype=np.float64),
                    R=np.asarray(c["R"], dtype=np.float64),
                    t=np.asarray(c["t"], dtype=np.float64),
                    dist=tuple(float(v) for v in c.get("dist", (0, 0, 0, 0))),
                )
                for i, c in enumerate(doc["cameras"])
            ]
            fps = float(doc.get("fps") or 30.0)
            scene_fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
            edges = [tuple(e) for e in (doc.get("bone_edges") or [])] if bool(args.get("enforce_bone_lengths", True)) else []
            use_tto = bool(args.get("use_tto", True))
            diagnose = bool(args.get("diagnose", False))
            trust = str(args.get("trust") or "medium").lower()
            smoothing = str(args.get("smoothing") or "balanced").lower()
            min_ray_deg = float(args.get("min_ray_angle_deg", 5.0))
            max_actors = int(args.get("max_actors", 6))
            raw_ah = args.get("actor_height_m")
            if isinstance(raw_ah, dict):
                actor_height_m = {str(k): float(v) for k, v in raw_ah.items()}
            elif raw_ah is not None:
                actor_height_m = float(raw_ah)
            else:
                actor_height_m = None
            contact_anchors = args.get("contact_anchors") if isinstance(args.get("contact_anchors"), list) else None
            refine_extrinsics = bool(args.get("refine_extrinsics", True))
            detect_sync = bool(args.get("detect_sync", True))
            resolve_interpen = bool(args.get("resolve_interpenetration", True))
            time_budget_s = float(args.get("time_budget_s", 3.0))
            seed = int(args.get("seed", 0))

            has_unlabeled = isinstance(doc.get("detections_by_frame"), list) and len(doc["detections_by_frame"]) > 0
            if has_unlabeled or use_tto:
                dbf = _normalize_detections_by_frame(doc["detections_by_frame"], cams) if has_unlabeled else None
                pregrouped = None
                if not has_unlabeled:
                    actor_specs = (
                        [{"id": str(a.get("id", f"actor_{i}")), "tracks": a["tracks"]} for i, a in enumerate(doc["actors"])]
                        if isinstance(doc.get("actors"), list) and doc["actors"]
                        else [{"id": "actor_0", "tracks": doc["tracks"]}]
                    )
                    pregrouped = {}
                    for aspec in actor_specs:
                        tracks = aspec["tracks"]
                        synced_ts = []
                        for tr in tracks:
                            cm = fit_ntp_clock_model(tr.get("clock_samples") or [])
                            synced_ts.append(cm.to_host_time(np.asarray(tr["timestamps_s"], dtype=np.float64)))
                        t_start = max(float(ts[0]) for ts in synced_ts)
                        t_end = min(float(ts[-1]) for ts in synced_ts)
                        n_grid = max(2, int(round((t_end - t_start) * fps)) + 1)
                        common_t = np.linspace(t_start, t_end, n_grid, dtype=np.float64)
                        cam_uv, cam_cf = [], []
                        for ts, tr in zip(synced_ts, tracks):
                            u_r, c_r = resample_tracks_to_common_time(ts, np.asarray(tr["uv"]), np.asarray(tr["conf"]), common_t)
                            cam_uv.append(u_r)
                            cam_cf.append(c_r)
                        pregrouped[aspec["id"]] = (np.stack(cam_uv, axis=0), np.stack(cam_cf, axis=0), None)

                solved_tto, _refined_cams, tto_rec = solve_multiview_multiperson_tto(
                    cams,
                    detections_by_frame=dbf,
                    pregrouped_actors=pregrouped,
                    fps=fps,
                    trust=trust,
                    smoothing=smoothing,
                    bone_edges=edges if edges else None,
                    min_ray_angle_deg=min_ray_deg,
                    max_actors=max_actors,
                    actor_height_m=actor_height_m,
                    contact_anchors=contact_anchors,
                    diagnose=diagnose,
                    refine_extrinsics=refine_extrinsics,
                    detect_sync=detect_sync,
                    resolve_interpenetration=resolve_interpen,
                    time_budget_s=time_budget_s,
                    seed=seed,
                )
                interp_masks = tto_rec.pop("_interpolated_masks", {})
                tto_cams_summary = dict(tto_rec.get("cameras") or {})

                if diagnose:
                    diag_payload = {
                        **tto_rec,
                        "diagnose": True,
                        "cameras_tto": tto_cams_summary,
                        "cameras": len(cams),
                        "actors": [
                            {"actor_id": aid, "frames": int(pv[0].shape[0]), "joints": int(pv[0].shape[1])}
                            for aid, pv in solved_tto.items()
                        ],
                    }
                    diag_payload.pop("per_actor", None)
                    return _ok_receipt(op, diag_payload, t0, scene_changed=False, max_bytes=1900)

                if tto_rec.get("status") == "failed" or not solved_tto:
                    return make_error_receipt(
                        "mocap_studio_ops", "NO_ACTORS",
                        "Multi-camera triangulation found zero valid actors.",
                        state="unchanged", field="args.session_path",
                        data=_trim_receipt_payload({"cameras_tto": tto_cams_summary, "warnings": tto_rec.get("warnings") or []}),
                    )

                actor_results = []
                created_actions: list[str] = []
                primary_action = None
                primary_frames = 0
                primary_joints = 0
                primary_valid = 0.0
                for idx, (aid, (pts3d, val3d)) in enumerate(solved_tto.items()):
                    n_f = int(pts3d.shape[0])
                    n_j = int(pts3d.shape[1]) if pts3d.ndim >= 2 else 0
                    v_ratio = round(float(np.mean(val3d)), 4) if val3d.size else 0.0
                    if idx == 0:
                        primary_frames = n_f
                        primary_joints = n_j
                        primary_valid = v_ratio
                    act_name = None
                    arm = _resolve_actor_armature(scene, aid, idx, target, args)
                    if arm is not None and n_j >= 33 and n_f > 0:
                        try:
                            role_quats, root_pos, _ = lift_mediapipe_holistic_sequence(
                                pts3d,
                                already_blender_space=True,
                                ground_floor=False,
                                valid=val3d,
                            )
                            frames = 1.0 + np.arange(n_f, dtype=np.float64) * (scene_fps / max(1e-6, fps))
                            suffix = f"_{aid}" if len(solved_tto) > 1 else ""
                            b_masks = _breakdown_mask_by_bone(arm, interp_masks.get(aid))
                            act, _ = _apply_role_quats_to_armature(
                                scene, arm, frames, role_quats, root_pos,
                                action_name=f"{sp_checked.stem}{suffix}_Triangulated",
                                breakdown_frames=b_masks,
                            )
                            act_name = act.name
                            created_actions.append(act_name)
                            if primary_action is None:
                                primary_action = act_name
                        except Exception as exc:
                            return make_error_receipt(
                                "mocap_studio_ops", "WRITE_FAILED",
                                f"Failed writing triangulated action for {aid}: {exc}",
                                state="partial" if created_actions else "unchanged",
                                data={"created_actions": created_actions, "failed_actor": aid},
                            )
                    pa_info = (tto_rec.get("per_actor") or {}).get(aid) or {}
                    actor_results.append({
                        "actor_id": aid,
                        "target": arm.name if arm is not None else None,
                        "action": act_name,
                        "frames": n_f,
                        "joints": n_j,
                        "valid_ratio": v_ratio,
                        "height_m": pa_info.get("height_m"),
                        "gaps_filled": pa_info.get("gaps_filled", 0),
                    })

                payload = {
                    **tto_rec,
                    "cameras_tto": tto_cams_summary,
                    "frames": primary_frames,
                    "joints": primary_joints,
                    "cameras": len(cams),
                    "valid_ratio": primary_valid,
                    "mean_reproj_px": float((tto_rec.get("reproj_px_after") or {}).get("median", 0.0)),
                    "action": primary_action,
                    "actors": actor_results,
                }
                payload.pop("per_actor", None)
                return _ok_receipt(op, payload, t0, scene_changed=bool(primary_action), max_bytes=1900)

            # Explicit legacy path (use_tto=False with pre-grouped tracks)
            actor_specs = (
                [{"id": str(a.get("id", f"actor_{i}")), "tracks": a["tracks"]} for i, a in enumerate(doc["actors"])]
                if isinstance(doc.get("actors"), list) and doc["actors"]
                else [{"id": "actor_0", "tracks": doc["tracks"]}]
            )
            actors_per_cam: dict[str, tuple[np.ndarray, np.ndarray]] = {}
            for aspec in actor_specs:
                tracks = aspec["tracks"]
                synced_ts = []
                for tr in tracks:
                    cm = fit_ntp_clock_model(tr.get("clock_samples") or [])
                    synced_ts.append(cm.to_host_time(np.asarray(tr["timestamps_s"], dtype=np.float64)))
                t_start = max(float(ts[0]) for ts in synced_ts)
                t_end = min(float(ts[-1]) for ts in synced_ts)
                n_grid = max(2, int(round((t_end - t_start) * fps)) + 1)
                common_t = np.linspace(t_start, t_end, n_grid, dtype=np.float64)
                cam_uv, cam_cf = [], []
                for ts, tr in zip(synced_ts, tracks):
                    u_r, c_r = resample_tracks_to_common_time(ts, np.asarray(tr["uv"]), np.asarray(tr["conf"]), common_t)
                    cam_uv.append(u_r)
                    cam_cf.append(c_r)
                actors_per_cam[aspec["id"]] = (np.stack(cam_uv, axis=0), np.stack(cam_cf, axis=0))

            solved_map = triangulate_multi_actor_sequence(
                cams, actors_per_cam,
                bone_edges=edges if edges else None,
                min_ray_angle_deg=min_ray_deg,
            )
            actor_results = []
            primary_stats = {}
            primary_action = None
            for idx, (aid, (pts3d, val3d, stats)) in enumerate(solved_map.items()):
                if idx == 0:
                    primary_stats = stats
                act_name = None
                arm = _resolve_actor_armature(scene, aid, idx, target, args)
                if arm is not None and pts3d.shape[1] >= 33:
                    role_quats, root_pos, _ = lift_mediapipe_holistic_sequence(
                        pts3d, already_blender_space=True, ground_floor=False, valid=val3d,
                    )
                    frames = 1.0 + np.arange(len(pts3d), dtype=np.float64) * (scene_fps / max(1e-6, fps))
                    suffix = f"_{aid}" if len(solved_map) > 1 else ""
                    act, _ = _apply_role_quats_to_armature(
                        scene, arm, frames, role_quats, root_pos, action_name=f"{sp_checked.stem}{suffix}_Triangulated",
                    )
                    act_name = act.name
                    if primary_action is None:
                        primary_action = act_name
                actor_results.append({
                    "actor_id": aid,
                    "target": arm.name if arm is not None else None,
                    "action": act_name,
                    **stats,
                })
            return _ok_receipt(
                op,
                {**primary_stats, "action": primary_action, "actors": actor_results},
                t0,
                scene_changed=bool(primary_action),
                max_bytes=1900,
            )
        except Exception as exc:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Multi-phone triangulation failed: {exc}", field="args.session_path")

    # 6. CALIBRATE (T-pose / A-pose per-bone rest offset)
    if op == "CALIBRATE":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found", field="target")
        res = active_stage.calibrate_armature(
            arm,
            pose_type=str(args.get("pose_type") or "T_POSE"),
            reset=bool(args.get("reset", False)),
            actor_id=args.get("actor_id"),
        )
        return make_success_receipt("mocap_studio_ops", op, data={"target": arm.name, **res}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 7. RETARGET (Role-based + real post-retarget multi-surface CONTACTS pinning)
    if op == "RETARGET":
        src = _resolve_armature(scene, args.get("source"))
        tgt = _resolve_armature(scene, target or args.get("target"))
        if src is None or tgt is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "RETARGET requires both source and target armatures", field="args.source")
        from .... import retarget as core_retarget
        surf_objs = args.get("surface_objects")
        plant_feet = bool(args.get("plant_feet", True))
        receipt = core_retarget.retarget(
            src, tgt,
            root_motion=str(args.get("root_motion") or "KEEP"),
            limbs=str(args.get("limbs") or "IK"),
            plant_feet=plant_feet,
        )
        contacts_pinned = None
        if surf_objs and plant_feet:
            r_con = apply_mocap_studio_ops(
                context,
                {
                    "kind": "mocap_studio_ops",
                    "target": tgt.name,
                    "parameters": {
                        "operation": "CONTACTS",
                        "target": tgt.name,
                        "args": {"mode": "PIN", "surface_objects": list(surf_objs), "preserve_raw_action": False},
                    },
                },
                gate=active_gate,
                stage=active_stage,
            )
            contacts_pinned = r_con.get("data", {}).get("metrics") if r_con.get("ok") else None
        return _ok_receipt(
            op,
            {"source": src.name, "target": tgt.name, "retarget": str(receipt)[:400], "surface_contacts": contacts_pinned},
            t0,
            scene_changed=True,
            max_bytes=1900,
        )

    # 8. CLEAN (MoCap Doctor: Check / Fix / One-Euro / SavGol / Pop Repair / Unwrap / Face Adaptive / Revert Face)
    if op == "CLEAN":
        from .apply import (
            _resolve_face_anim_owner,
            find_animated_face_meshes,
            revert_face_to_raw,
        )
        mode = str(args.get("mode") or "FIX").upper()
        if mode not in CLEAN_MODES:
            return make_error_receipt(
                "mocap_studio_ops", "VALIDATION",
                f"Unknown CLEAN mode {mode!r}; expected one of {', '.join(CLEAN_MODES)}.",
                field="args.mode",
            )
        explicit_tgt = target or args.get("target")
        explicit_face = args.get("face_mesh")

        # Strict target resolution: an invalid explicit target NEVER silently falls back to another character!
        tgt_obj = None
        if explicit_tgt:
            tgt_obj = scene.objects.get(str(explicit_tgt))
            if tgt_obj is None:
                return make_error_receipt(
                    "mocap_studio_ops", "NOT_FOUND",
                    f"Explicit CLEAN target '{explicit_tgt}' not found in scene.",
                    field="target",
                )

        arm = None
        if tgt_obj is not None:
            if tgt_obj.type == "ARMATURE":
                arm = tgt_obj
        else:
            arm = _resolve_armature(scene, None)

        face_meshes: list = []
        if explicit_face:
            explicit_fm_obj = scene.objects.get(str(explicit_face))
            if explicit_fm_obj is None:
                return make_error_receipt(
                    "mocap_studio_ops", "NOT_FOUND",
                    f"Explicit args.face_mesh '{explicit_face}' not found in scene.",
                    field="args.face_mesh",
                )
            face_meshes = [explicit_fm_obj]
            if arm is None and explicit_fm_obj.parent is not None and explicit_fm_obj.parent.type == "ARMATURE":
                arm = explicit_fm_obj.parent
        elif tgt_obj is not None and tgt_obj.type != "ARMATURE":
            owner_chk, _idt, _tmd, _brd = _resolve_face_anim_owner(tgt_obj)
            if owner_chk is not None or (tgt_obj.type == "MESH" and getattr(tgt_obj.data, "shape_keys", None) is not None):
                face_meshes = [tgt_obj]
                if tgt_obj.parent is not None and tgt_obj.parent.type == "ARMATURE":
                    arm = tgt_obj.parent
            else:
                return make_error_receipt(
                    "mocap_studio_ops", "VALIDATION",
                    f"Target '{tgt_obj.name}' ({tgt_obj.type}) is neither an armature nor an animated face mesh / control board.",
                    field="target",
                )
        elif arm is not None and (mode in ("FACE_ADAPTIVE", "REVERT_FACE") or bool(args.get("include_face", True))):
            face_meshes = find_animated_face_meshes(scene, arm)
        elif arm is None and tgt_obj is None:
            act_o = getattr(context, "active_object", None)
            if act_o is not None:
                owner_chk, _idt, _tmd, _brd = _resolve_face_anim_owner(act_o)
                if owner_chk is not None or (act_o.type == "MESH" and getattr(act_o.data, "shape_keys", None) is not None):
                    face_meshes = [act_o]

        face_mesh = face_meshes[0] if face_meshes else None

        # Normalize canonical parameter aliases (face_preset <-> face_smoothing, face_strength <-> face_smoothing_strength)
        raw_face_preset = args.get("face_preset") if args.get("face_preset") is not None else args.get("face_smoothing")
        face_preset = str(raw_face_preset or "ADAPTIVE").upper()
        raw_face_strength = (
            args.get("face_strength")
            if args.get("face_strength") is not None
            else args.get("face_smoothing_strength", 1.0)
        )
        face_strength = float(raw_face_strength)
        face_source = str(args.get("source") or args.get("face_source") or "AUTO").upper()
        preserve_raw = bool(args.get("preserve_raw_action", True))
        want_face = mode in ("FACE_ADAPTIVE", "REVERT_FACE") or (
            bool(args.get("include_face", True)) and face_mesh is not None and mode in ("CHECK", "FIX")
        )

        # Standalone face target guard: refuse body-only CLEAN modes on non-armature targets
        is_standalone_face = (arm is None and face_mesh is not None) or (
            tgt_obj is not None and tgt_obj.type != "ARMATURE" and mode in ("CHECK", "FACE_ADAPTIVE", "REVERT_FACE")
        )
        if face_mesh is not None and (arm is None or (tgt_obj is not None and tgt_obj.type != "ARMATURE")) and mode not in ("CHECK", "FACE_ADAPTIVE", "REVERT_FACE"):
            return make_error_receipt(
                "mocap_studio_ops", "VALIDATION",
                f"Mode '{mode}' requires an armature target; on face mesh '{face_mesh.name}' use CHECK, FACE_ADAPTIVE, or REVERT_FACE.",
                field="args.mode",
            )

        # REVERT_FACE: restore preserved original raw facial Action(s) without recomputation
        if mode == "REVERT_FACE":
            if not face_meshes:
                return make_error_receipt(
                    "mocap_studio_ops", "NOT_FOUND",
                    "No face mesh or control board found for CLEAN(mode=REVERT_FACE).",
                    field="args.face_mesh",
                )
            reverted_list = []
            for idx_m, fm in enumerate(face_meshes):
                rv = revert_face_to_raw(fm, arm_obj=(arm if idx_m == 0 else None))
                if rv.get("ok"):
                    reverted_list.append(rv)
            if not reverted_list:
                return make_error_receipt(
                    "mocap_studio_ops", "NO_RAW_ACTION",
                    f"No preserved raw facial Action found on '{face_meshes[0].name}'.",
                    field="args.face_mesh",
                )
            primary_rv = reverted_list[0]
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={
                    "mode": "REVERT_FACE",
                    "reverted": True,
                    "target": primary_rv["face_mesh"],
                    "action": primary_rv["active_action"],
                    "raw_action": primary_rv["raw_action"],
                    "reverted_meshes": [r["face_mesh"] for r in reverted_list],
                    "face_metrics": primary_rv,
                    "next": ["CLEAN(mode=FACE_ADAPTIVE)"],
                },
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=True,
            )

        # Face-only path: FACE_ADAPTIVE mode OR standalone face mesh CHECK/FACE_ADAPTIVE
        if mode == "FACE_ADAPTIVE" or is_standalone_face:
            if not face_meshes:
                return make_error_receipt(
                    "mocap_studio_ops", "NOT_FOUND",
                    "No face mesh with animated shape keys or control board found for CLEAN(mode=FACE_ADAPTIVE).",
                    field="args.face_mesh",
                )
            mesh_results = []
            for idx_m, fm in enumerate(face_meshes):
                try:
                    fr_m = clean_face_mesh_action(
                        scene,
                        fm,
                        arm_obj=(arm if idx_m == 0 else None),
                        preset=face_preset,
                        strength=face_strength,
                        frame_start=args.get("frame_start"),
                        frame_end=args.get("frame_end"),
                        preserve_raw_action=preserve_raw,
                        preserve_arm_raw_action=preserve_raw,
                        check_only=(mode == "CHECK"),
                        source=face_source,
                    )
                except ValueError as exc:
                    return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args")
                if fr_m.get("has_animation"):
                    mesh_results.append(fr_m)
            if not mesh_results:
                return make_error_receipt(
                    "mocap_studio_ops", "NO_FACE_ANIMATION",
                    f"Face target '{face_meshes[0].name}' has no animated facial F-curves.",
                    field="args.face_mesh",
                )
            f_res = mesh_results[0]
            if len(mesh_results) > 1:
                f_res["additional_meshes"] = [r["face_mesh"] for r in mesh_results[1:]]
                f_res["channels_smoothed"] = sum(int(r.get("channels_smoothed") or 0) for r in mesh_results)
            next_list = []
            if mode == "CHECK":
                next_list.append("CLEAN(mode=FACE_ADAPTIVE)")
            else:
                b_tot = int(f_res.get("blink_peaks_total") or 0)
                b_kept = int(f_res.get("blink_peaks_preserved") or 0)
                if b_tot > 0 and b_kept < b_tot:
                    next_list.append("CLEAN(mode=FACE_ADAPTIVE, face_preset=LIGHT, source=RAW)")
                elif float(f_res.get("jitter_before") or 0.0) > 0.005 and float(f_res.get("jitter_reduction_pct") or 0.0) < 35.0 and face_preset != "STRONG":
                    next_list.append("CLEAN(mode=FACE_ADAPTIVE, face_preset=STRONG, source=RAW)")
                if f_res.get("can_revert"):
                    next_list.append("CLEAN(mode=REVERT_FACE)")
            unchanged = bool(f_res.get("unchanged", False))
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={
                    "mode": mode,
                    "target": f_res["face_mesh"],
                    "action": f_res.get("action") or f_res.get("active_action"),
                    "raw_action": f_res.get("raw_action"),
                    "frames": f_res.get("frames", [0, 0]),
                    "jitter_reduction_pct": f_res.get("jitter_reduction_pct", 0.0),
                    "blink_peaks_preserved": f_res.get("blink_peaks_preserved", 0),
                    "blink_peaks_total": f_res.get("blink_peaks_total", 0),
                    "can_revert": bool(f_res.get("can_revert", False)),
                    "face_metrics": f_res,
                    "next": next_list,
                },
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=(mode != "CHECK" and not unchanged),
            )

        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for CLEAN", field="target")
        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        frames = clip["frames"]
        fps = clip["fps"]
        bones = clip["bones"]
        q_stack = np.stack([clip["quats"][bn] for bn in bones], axis=1)  # (F, J, 4)

        pops_before = detect_quaternion_pops(q_stack, fps=fps, mad_sigma=float(args.get("pop_mad_sigma", 6.0)))
        worst = []
        for fi, ji in zip(*np.nonzero(pops_before)):
            if len(worst) < 8:
                worst.append({"frame": int(frames[fi]), "joint": bones[ji], "issue": "limb_pop"})

        if mode == "CHECK":
            face_check = None
            if want_face and face_mesh is not None:
                fc_res = clean_face_mesh_action(
                    scene, face_mesh, arm_obj=arm,
                    frame_start=args.get("frame_start"), frame_end=args.get("frame_end"),
                    check_only=True,
                )
                if fc_res.get("has_animation"):
                    face_check = fc_res
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={
                    "mode": "CHECK",
                    "target": arm.name,
                    "frames": [int(frames[0]), int(frames[-1])] if len(frames) else [0, 0],
                    "pops_found": int(np.sum(pops_before)),
                    "worst": worst,
                    **({"face_jitter_rms": face_check.get("jitter_rms", 0.0), "blink_peaks_total": face_check.get("blink_peaks_total", 0), "face_metrics": face_check} if face_check is not None else {}),
                    "next": ["CLEAN(mode=FIX)", "CONTACTS(mode=PIN)"],
                },
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=False,
            )

        raw_hash_before = hash_action_fcurves(arm)
        raw_action_name = arm.animation_data.action.name if (arm.animation_data and arm.animation_data.action) else None
        if preserve_raw and raw_action_name:
            duplicate_action_safely(arm, suffix="_Clean")

        # Strict pipeline order: repair pops FIRST, then velocity-aware filter!
        rep = None
        if mode in ("FIX", "POP_REPAIR"):
            q_stack, rep = repair_quaternion_clip(
                q_stack, joint_names=bones, fps=fps,
                mad_sigma=float(args.get("pop_mad_sigma", 6.0)),
                max_gap_s=float(args.get("max_gap_s", 0.5)),
            )
        if mode in ("FIX", "ONE_EURO"):
            q_stack = one_euro_quaternions(
                q_stack, fps=fps,
                min_cutoff_hz=float(args.get("min_cutoff_hz", 1.5)),
                beta=float(args.get("beta", 0.35)),
            )
        elif mode == "SAVGOL":
            q_stack = savgol_quaternions(q_stack, window=int(args.get("window", 7)), polyorder=int(args.get("polyorder", 3)))
        elif mode == "UNWRAP":
            q_stack = ensure_continuity(q_stack)

        # Never overwrite twist/helper bones driven by rotation drivers or unkeyed non-animated bones!
        from ..._shared.fcurve_io import iter_fcurves as _iter_fcs
        from .face_router import _find_eye_bones
        driven_rot_bones: set[str] = set()
        if arm.animation_data is not None and getattr(arm.animation_data, "drivers", None):
            for drv_fc in arm.animation_data.drivers:
                dp = str(getattr(drv_fc, "data_path", "") or "")
                if dp.startswith('pose.bones["') and '"].rotation_' in dp:
                    driven_rot_bones.add(dp.split('"', 2)[1])
        keyed_rot_bones: set[str] = set()
        for fc in _iter_fcs(arm):
            dp = str(getattr(fc, "data_path", "") or "")
            if dp.startswith('pose.bones["') and '"].rotation_' in dp:
                keyed_rot_bones.add(dp.split('"', 2)[1])

        # Always protect eye bones from body One-Euro smoothing (gaze saccades need face_smooth, never body filter!)
        el, er, _lim = _find_eye_bones(arm)
        eye_skip: set[str] = {b for b in (el, er) if b}

        new_quats = {
            bn: q_stack[:, j, :]
            for j, bn in enumerate(bones)
            if bn not in driven_rot_bones and bn not in eye_skip and bn in keyed_rot_bones
        }
        new_locs = {}
        hips_b = clip["role_map"].get("hips")
        if hips_b and hips_b in clip["locs"] and mode in ("FIX", "ONE_EURO", "SAVGOL"):
            loc_arr = clip["locs"][hips_b]
            new_locs[hips_b] = (
                savgol_positions(loc_arr, window=int(args.get("window", 7)))
                if mode == "SAVGOL"
                else one_euro_positions(loc_arr, fps=fps, min_cutoff_hz=float(args.get("min_cutoff_hz", 1.5)), beta=float(args.get("beta", 0.35)))
            )

        act = write_armature_action_clip(arm, frames, new_quats, new_locs or None)
        pops_after = int(np.sum(detect_quaternion_pops(q_stack, fps=fps, mad_sigma=float(args.get("pop_mad_sigma", 6.0)))))

        face_clean_res = None
        if want_face and face_meshes and face_preset != "NONE" and face_strength > 1e-6:
            f_outs = []
            for idx_m, fm in enumerate(face_meshes):
                try:
                    fc_out = clean_face_mesh_action(
                        scene,
                        fm,
                        arm_obj=(arm if idx_m == 0 else None),
                        preset=face_preset,
                        strength=face_strength,
                        frame_start=args.get("frame_start"),
                        frame_end=args.get("frame_end"),
                        preserve_raw_action=preserve_raw,
                        preserve_arm_raw_action=False,  # arm Action already duplicated above when preserve_raw=True
                        source=face_source,
                    )
                    if fc_out.get("has_animation"):
                        f_outs.append(fc_out)
                except ValueError:
                    pass
            if f_outs:
                face_clean_res = f_outs[0]
                if len(f_outs) > 1:
                    face_clean_res["additional_meshes"] = [r["face_mesh"] for r in f_outs[1:]]

        return make_success_receipt(
            "mocap_studio_ops", op,
            data={
                "mode": mode,
                "action": act.name,
                "raw_action": raw_action_name,
                "raw_action_sha256": raw_hash_before[:16],
                "frames": [int(frames[0]), int(frames[-1])] if len(frames) else [0, 0],
                "metrics": {
                    "pops_before": int(np.sum(pops_before)),
                    "pops_after": pops_after,
                    "pops_repaired": rep.pops_repaired if rep else 0,
                    "flagged_long_gaps": len(rep.flagged_long_gaps) if rep else 0,
                },
                **({
                    "jitter_reduction_pct": face_clean_res.get("jitter_reduction_pct", 0.0),
                    "blink_peaks_preserved": face_clean_res.get("blink_peaks_preserved", 0),
                    "blink_peaks_total": face_clean_res.get("blink_peaks_total", 0),
                    "face_metrics": face_clean_res,
                } if face_clean_res is not None else {}),
                "worst": worst,
                "next": ["BALANCE", "CONTACTS"],
            },
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
        )

    # 9. CONTACTS (Multi-surface BVHTree foot & hand pinning, barycentric anchors, soft reach IK)
    if op == "CONTACTS":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for CONTACTS", field="target")
        mode = str(args.get("mode") or "PIN").upper()
        if mode == "CLEAR":
            if CONTACT_STRIPS_PROP in arm:
                del arm[CONTACT_STRIPS_PROP]
            return make_success_receipt("mocap_studio_ops", op, data={"cleared": True, "target": arm.name}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        frames = clip["frames"]
        fps = clip["fps"]
        triplets = _limb_triplets_from_roles(clip["role_map"], args.get("limbs"))
        if not triplets:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "Armature missing recognizable limb bone chains for contact pinning", field="target")

        surf_cb = build_scene_surface_callback(scene, surface_objects=args.get("surface_objects"), exclude_objects={arm.name})
        all_strips = []
        metrics = {}
        new_quats = dict(clip["quats"])
        modified_bones: set[str] = set()

        if mode == "PIN" and bool(args.get("preserve_raw_action", True)) and arm.animation_data and arm.animation_data.action:
            if not arm.animation_data.action.name.endswith("_Clean"):
                duplicate_action_safely(arm, suffix="_Pinned")

        for label, ub, mb, eb in triplets:
            u_pos = clip["world_heads"][ub]
            m_pos = clip["world_heads"][mb]
            e_pos = clip["world_heads"][eb]
            leg_len = float(np.median(np.linalg.norm(m_pos - u_pos, axis=-1) + np.linalg.norm(e_pos - m_pos, axis=-1)))
            segs = detect_surface_contacts(
                e_pos,
                role=label,
                fps=fps,
                surface=surf_cb,
                leg_length=max(0.25, leg_len),
                enter_height_m=float(args.get("enter_height_m", 0.04)),
                exit_height_m=float(args.get("exit_height_m", 0.07)),
                rest_clearance_m=float(args.get("rest_clearance_m", 0.0)),
            )
            for s in segs:
                all_strips.append({
                    "role": s.role,
                    "start_frame": int(frames[s.start_frame]),
                    "end_frame": int(frames[s.end_frame]),
                    "surface": s.anchor.object_name,
                    "slide_before_mm": s.max_slide_before_mm,
                })

            if mode == "PIN" and segs:
                m_new, e_new, met = pin_limb_contacts(
                    u_pos, m_pos, e_pos, segs,
                    fps=fps,
                    soft_reach_ratio=float(args.get("soft_reach_ratio", 0.03)),
                    anchor_resolver=lambda anc, fi: resolve_barycentric_anchor(scene, anc, int(frames[fi])) if anc.object_name else anc.world_pos,
                )
                metrics[label] = met
                _apply_two_bone_chain_deltas(arm, clip, new_quats, ub, mb, u_pos, m_pos, e_pos, m_new, e_new)
                modified_bones.add(ub)
                modified_bones.add(mb)
                # Update strip after-slide metrics
                for st_d, seg in zip(all_strips[-len(segs):], segs):
                    st_d["slide_after_mm"] = seg.max_slide_after_mm

        if mode == "PIN":
            arm[CONTACT_STRIPS_PROP] = json.dumps(all_strips, separators=(",", ":"))
            if metrics and modified_bones:
                write_armature_action_clip(arm, frames, {bn: new_quats[bn] for bn in modified_bones})

        return make_success_receipt(
            "mocap_studio_ops", op,
            data={"mode": mode, "target": arm.name, "strips": all_strips[:12], "metrics": metrics},
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
            scene_changed=(mode == "PIN"),
        )

    # 10. BALANCE (XCoM support-polygon balance & landing compression)
    if op == "BALANCE":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for BALANCE", field="target")
        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        rmap = clip["role_map"]
        hips_b = rmap.get("hips")
        if not hips_b:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "Armature has no mapped hips bone", field="target")
        jpos = {role: clip["world_heads"][bn] for role, bn in rmap.items() if bn in clip["world_heads"]}
        surf = build_scene_surface_callback(scene, exclude_objects={arm.name}, fallback_floor_z=float(args.get("floor_z", 0.0)))
        n = len(clip["frames"])
        lc = np.zeros(n, dtype=bool)
        rc = np.zeros(n, dtype=bool)
        for role, arr in (("leftFoot", lc), ("rightFoot", rc)):
            if role in jpos:
                for seg in detect_surface_contacts(jpos[role], role=role, fps=clip["fps"], surface=surf):
                    arr[seg.start_frame:seg.end_frame + 1] = True
        hips_world = jpos["hips"]
        new_hips_w, met = apply_xcom_balance_pass(
            hips_world, jpos, lc, rc,
            fps=clip["fps"],
            strength=float(args.get("strength", 0.5)),
            static_speed_mps=float(args.get("static_speed_mps", 0.35)),
            floor_z=float(args.get("floor_z", 0.0)),
            landing_compression=bool(args.get("landing_compression", True)),
        )
        delta_w = new_hips_w - hips_world
        pb = arm.pose.bones[hips_b]
        mat_inv = np.array((arm.matrix_world @ pb.bone.matrix_local).to_3x3().inverted(), dtype=np.float64)
        new_loc = clip["locs"][hips_b] + (mat_inv @ delta_w.T).T
        write_armature_action_clip(arm, clip["frames"], {}, {hips_b: new_loc})
        return make_success_receipt("mocap_studio_ops", op, data={"target": arm.name, "metrics": met}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 11. PROPS (Single- or two-handed prop pinning with zero wrist drift)
    if op == "PROPS":
        arm = _resolve_armature(scene, target or args.get("target"))
        prop = scene.objects.get(str(args.get("prop_object") or ""))
        if arm is None or prop is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "PROPS requires target armature and args.prop_object", field="args.prop_object")
        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        rmap = clip["role_map"]
        frames = clip["frames"]
        n = len(frames)
        p_pos = np.zeros((n, 3), dtype=np.float64)
        p_q = np.zeros((n, 4), dtype=np.float64)
        orig_f = scene.frame_current
        try:
            for i, fr in enumerate(frames):
                scene.frame_set(int(round(fr)))
                t_v = prop.matrix_world.translation
                q_v = prop.matrix_world.to_quaternion()
                p_pos[i] = (t_v.x, t_v.y, t_v.z)
                p_q[i] = (q_v.w, q_v.x, q_v.y, q_v.z)
        finally:
            scene.frame_set(orig_f)

        req_roles = ("leftUpperArm", "leftLowerArm", "leftHand", "rightUpperArm", "rightLowerArm", "rightHand")
        if not all(r in rmap for r in req_roles):
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "Target rig missing arm chains for two-handed prop pinning", field="target")
        ul, ml, hl = clip["world_heads"][rmap["leftUpperArm"]], clip["world_heads"][rmap["leftLowerArm"]], clip["world_heads"][rmap["leftHand"]]
        ur, mr, hr = clip["world_heads"][rmap["rightUpperArm"]], clip["world_heads"][rmap["rightLowerArm"]], clip["world_heads"][rmap["rightHand"]]
        # Compute grip offsets in prop local frame at start frame (using p_q[0], not restored orig_f!)
        r0_inv = q_to_matrix(q_conj(p_q[0]))
        gl = r0_inv @ (hl[0] - p_pos[0])
        gr = r0_inv @ (hr[0] - p_pos[0])
        ml_n, hl_n, mr_n, hr_n, met = solve_two_handed_prop_pin(p_pos, p_q, gl, gr, ul, ml, hl, ur, mr, hr)
        # Apply exact sequential two-bone IK deltas in each bone's animated pose frame
        new_quats = dict(clip["quats"])
        _apply_two_bone_chain_deltas(arm, clip, new_quats, rmap["leftUpperArm"], rmap["leftLowerArm"], ul, ml, hl, ml_n, hl_n)
        _apply_two_bone_chain_deltas(arm, clip, new_quats, rmap["rightUpperArm"], rmap["rightLowerArm"], ur, mr, hr, mr_n, hr_n)
        write_armature_action_clip(
            arm, frames,
            {rmap[r]: new_quats[rmap[r]] for r in ("leftUpperArm", "leftLowerArm", "rightUpperArm", "rightLowerArm")},
        )
        return make_success_receipt("mocap_studio_ops", op, data={"target": arm.name, "prop": prop.name, "metrics": met}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 12. INTERACT (Two-character relative-contact-preserving retargeting)
    if op == "INTERACT":
        arm_a = _resolve_armature(scene, target or args.get("target"))
        arm_b = _resolve_armature(scene, args.get("partner"))
        if arm_a is None or arm_b is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "INTERACT requires target and args.partner armatures", field="args.partner")
        ca = read_armature_action_clip(scene, arm_a, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        cb = read_armature_action_clip(scene, arm_b, frame_start=ca["frame_start"], frame_end=ca["frame_end"])
        ra, rb = ca["role_map"], cb["role_map"]
        side_a = "left" if "left" in str(args.get("contact_bone_a") or "RightHand").lower() else "right"
        side_b = "left" if "left" in str(args.get("contact_bone_b") or "RightHand").lower() else "right"
        ua_r, ma_r, ea_r = f"{side_a}UpperArm", f"{side_a}LowerArm", f"{side_a}Hand"
        ub_r, mb_r, eb_r = f"{side_b}UpperArm", f"{side_b}LowerArm", f"{side_b}Hand"
        if not (all(k in ra for k in (ua_r, ma_r, ea_r)) and all(k in rb for k in (ub_r, mb_r, eb_r))):
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "Both rigs require mapped arm chains for INTERACT", field="args.partner")
        ua, ma, ea = ca["world_heads"][ra[ua_r]], ca["world_heads"][ra[ma_r]], ca["world_heads"][ra[ea_r]]
        ub, mb, eb = cb["world_heads"][rb[ub_r]], cb["world_heads"][rb[mb_r]], cb["world_heads"][rb[eb_r]]
        ma_n, ea_n, mb_n, eb_n, met = solve_two_character_contact(ua, ma, ea, ub, mb, eb, weight_a=float(args.get("weight_a", 0.5)))
        for arm_x, clip_x, rmap_x, u_r, m_r, u_p, m_p, e_p, m_np, e_np in (
            (arm_a, ca, ra, ua_r, ma_r, ua, ma, ea, ma_n, ea_n),
            (arm_b, cb, rb, ub_r, mb_r, ub, mb, eb, mb_n, eb_n),
        ):
            nq_all = dict(clip_x["quats"])
            _apply_two_bone_chain_deltas(arm_x, clip_x, nq_all, rmap_x[u_r], rmap_x[m_r], u_p, m_p, e_p, m_np, e_np)
            write_armature_action_clip(arm_x, clip_x["frames"], {rmap_x[u_r]: nq_all[rmap_x[u_r]], rmap_x[m_r]: nq_all[rmap_x[m_r]]})
        return make_success_receipt("mocap_studio_ops", op, data={"target": arm_a.name, "partner": arm_b.name, "metrics": met}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 13. LOOP (Seamless Locomotion Loop Maker)
    if op == "LOOP":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for LOOP", field="target")
        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        bones = clip["bones"]
        rmap = clip["role_map"]
        hips_b = rmap.get("hips") or bones[0]
        pb_hips = arm.pose.bones[hips_b]
        # Convert hips rotation & root translation into armature Z-up space before heading-free loop math
        hips_mat = np.array(pb_hips.bone.matrix_local.to_3x3(), dtype=np.float64)
        hips_mat_inv = np.array(pb_hips.bone.matrix_local.to_3x3().inverted(), dtype=np.float64)
        ordered = [hips_b] + [b for b in bones if b != hips_b]
        q_stack = np.stack([clip["quats"][bn] for bn in ordered], axis=1)
        q_stack[:, 0, :] = ensure_continuity(pose_bone_local_quat_to_armature_delta(pb_hips, q_stack[:, 0, :]))
        root_loc_local = clip["locs"].get(hips_b, np.zeros((len(clip["frames"]), 3), dtype=np.float64))
        root_pos_arm = (hips_mat @ root_loc_local.T).T

        # Detect foot contact parity when feet exist so loop seam enforces identical stance phase
        n_l = len(clip["frames"])
        lc_arr = None
        rc_arr = None
        lf_b, rf_b = rmap.get("leftFoot"), rmap.get("rightFoot")
        if lf_b in clip["world_heads"] or rf_b in clip["world_heads"]:
            surf_cb = build_scene_surface_callback(scene, exclude_objects={arm.name})
            if lf_b in clip["world_heads"]:
                lc_arr = np.zeros(n_l, dtype=bool)
                for seg in detect_surface_contacts(clip["world_heads"][lf_b], role="LeftFoot", fps=clip["fps"], surface=surf_cb):
                    lc_arr[seg.start_frame:seg.end_frame + 1] = True
            if rf_b in clip["world_heads"]:
                rc_arr = np.zeros(n_l, dtype=bool)
                for seg in detect_surface_contacts(clip["world_heads"][rf_b], role="RightFoot", fps=clip["fps"], surface=surf_cb):
                    rc_arr[seg.start_frame:seg.end_frame + 1] = True

        res = build_seamless_loop(
            q_stack, root_pos_arm,
            left_contact=lc_arr,
            right_contact=rc_arr,
            fps=clip["fps"],
            min_frames=int(args.get("min_frames", 20)),
            blend_frames=int(args.get("blend_frames", 10)),
            straighten_heading=bool(args.get("straighten_heading", True)),
            target_speed_mps=args.get("target_speed_mps"),
            in_place=bool(args.get("in_place", False)),
        )
        loop_frames = np.arange(1, len(res.quats) + 1, dtype=np.float64)
        out_q = {bn: res.quats[:, j, :] for j, bn in enumerate(ordered)}
        out_q[hips_b] = ensure_continuity(np.stack([world_delta_to_pose_bone_local_quat(pb_hips, res.quats[i, 0, :]) for i in range(len(res.quats))], axis=0))
        out_root_local = (hips_mat_inv @ res.root_pos.T).T
        act = write_armature_action_clip(
            arm, loop_frames, out_q, {hips_b: out_root_local},
            action_name=f"{arm.name}_Loop", create_new_action=True,
        )
        return make_success_receipt(
            "mocap_studio_ops", op,
            data={
                "action": act.name,
                "source_window": [int(clip["frames"][res.start_frame]), int(clip["frames"][res.end_frame])],
                "loop_frames": len(loop_frames),
                "stride_speed_mps": res.stride_speed_mps,
                "seam_pose_err_deg": res.seam_pose_err_deg,
                "planted_slide_cm_s": res.planted_slide_cm_s,
                "passed_slide_check": res.passed_slide_check,
            },
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
        )

    # 14. MIRROR
    if op == "MIRROR":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for MIRROR", field="target")
        clip = read_armature_action_clip(scene, arm, frame_start=args.get("frame_start"), frame_end=args.get("frame_end"))
        rmap = clip["role_map"]
        rev_map = {bn: role for role, bn in rmap.items()}
        hips_b = rmap.get("hips") or clip["bones"][0]
        pb_hips = arm.pose.bones[hips_b]
        hips_mat = np.array(pb_hips.bone.matrix_local.to_3x3(), dtype=np.float64)
        hips_mat_inv = np.array(pb_hips.bone.matrix_local.to_3x3().inverted(), dtype=np.float64)
        # Convert bone-local deltas -> armature Z-up space before mirroring across YZ/XZ plane!
        role_quats_arm = {}
        for bn, arr in clip["quats"].items():
            pb = arm.pose.bones.get(bn)
            key = rev_map.get(bn, bn)
            role_quats_arm[key] = ensure_continuity(pose_bone_local_quat_to_armature_delta(pb, arr)) if pb is not None else arr
        root_arm = (hips_mat @ clip["locs"][hips_b].T).T
        mir_q_arm, mir_root_arm = mirror_quaternion_clip(role_quats_arm, root_arm, axis=str(args.get("axis") or "X"))
        out_q = {}
        for k, v_arm in mir_q_arm.items():
            bn = rmap.get(k, k)
            pb = arm.pose.bones.get(bn)
            if pb is None:
                continue
            out_q[bn] = ensure_continuity(np.stack([world_delta_to_pose_bone_local_quat(pb, v_arm[i]) for i in range(len(v_arm))], axis=0))
        mir_root_local = (hips_mat_inv @ mir_root_arm.T).T
        act = write_armature_action_clip(
            arm, clip["frames"], out_q, {hips_b: mir_root_local},
            action_name=str(args.get("new_action_name") or f"{arm.name}_Mirrored"),
            create_new_action=True,
        )
        return make_success_receipt("mocap_studio_ops", op, data={"action": act.name, "bones": len(out_q)}, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 15. LAYER (Non-destructive Offset Layers using NLA COMBINE)
    if op == "LAYER":
        arm = _resolve_armature(scene, target or args.get("target"))
        if arm is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No target armature found for LAYER", field="target")
        mode = str(args.get("mode") or "CREATE_OFFSET").upper()
        try:
            if mode == "CREATE_OFFSET":
                res = create_offset_layer(arm, layer_name=str(args.get("layer_name") or "MoCap_Offset"), influence=float(args.get("influence", 1.0)))
            elif mode == "BAKE_OFFSET":
                res = bake_offset_layer(scene, arm, new_action_name=args.get("new_action_name"))
            elif mode == "TOGGLE_OFFSET":
                res = toggle_offset_layer(arm, influence=args.get("influence"))
            elif mode == "LIST":
                res = list_offset_layers(arm)
            else:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Unknown LAYER mode: {mode}", field="args.mode")
        except Exception as exc:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args.mode")
        return make_success_receipt("mocap_studio_ops", op, data=res, elapsed_ms=(time.monotonic() - t0) * 1000.0, scene_changed=(mode != "LIST"))

    # 16. VCAM (Phone / WebXR / OptiTrack 6-DoF Virtual Camera)
    if op == "VCAM":
        mode = str(args.get("mode") or "STATUS").upper()
        cam = _resolve_camera(scene, args.get("camera_object") or target)
        vcam = default_vcam()
        vcam_stage = default_vcam_stage()
        if mode == "STATUS":
            st = vcam_stage.status()
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={"camera": cam.name if cam else None, "recording": vcam.recording, "companion_running": st["running"], "companion": st.get("companion")},
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=False,
            )
        if mode == "REQUEST":
            req = active_gate.request_from_agent("lan_server", interface=str(args.get("host") or "0.0.0.0"), port=int(args.get("port") or 8765), reason="Start Phone Virtual Camera (VCam) LAN companion")
            return make_error_receipt("mocap_studio_ops", "GRANT_REQUIRED", "User click required to start LAN Phone Camera companion.", state="unchanged", data={"grant_request": req})
        if mode == "START":
            try:
                vcam_stage.gate = active_gate
                st = vcam_stage.start(
                    protocol="COMPANION_WEB",
                    host=str(args.get("host") or "0.0.0.0"),
                    port=int(args.get("port") or 0),
                    companion_mode="vcam",
                    lan_ips=args.get("lan_ips"),
                    camera_name=cam.name if cam is not None else "",
                )
            except GrantDeniedError as exc:
                req = active_gate.request_from_agent(exc.grant_class, interface=exc.interface, port=exc.port, reason=str(exc))
                return make_error_receipt("mocap_studio_ops", "GRANT_REQUIRED", str(exc), state="unchanged", data={"grant_request": req})
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args.host")
            return make_success_receipt("mocap_studio_ops", op, data=st, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if mode == "STOP":
            return make_success_receipt("mocap_studio_ops", op, data=vcam_stage.stop(), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if cam is None:
            return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No camera found in scene for VCAM", field="args.camera_object")
        if mode == "APPLY_FRAME":
            pose = args.get("pose") or {}
            res = vcam.apply_pose(
                scene, cam,
                pos=pose.get("pos"),
                quat_wxyz=pose.get("quat_wxyz"),
                focal_mm=pose.get("focal_mm"),
                focus_m=pose.get("focus_m"),
                t_sec=pose.get("t_sec"),
                min_cutoff_hz=args.get("min_cutoff_hz"),
                record_frame=pose.get("frame"),
            )
            return make_success_receipt("mocap_studio_ops", op, data=res, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if mode == "BAKE":
            return make_success_receipt("mocap_studio_ops", op, data=vcam.bake(scene, cam), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if mode == "REMOVE":
            return make_success_receipt("mocap_studio_ops", op, data=vcam.remove(scene, cam), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Unknown VCAM mode: {mode}", field="args.mode")

    # 17. BATCH (Headless folder pipeline)
    if op == "BATCH":
        in_dir = args.get("input_dir")
        out_dir = args.get("output_dir")
        arm = _resolve_armature(scene, target or args.get("target"))
        if not in_dir or not out_dir or arm is None:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", "BATCH requires args.input_dir, args.output_dir and target armature", field="args.input_dir")
        try:
            in_checked = require_read_path(in_dir)
            out_checked = require_write_path(out_dir)
            res = run_batch_folder(
                context,
                input_dir=in_checked,
                output_dir=out_checked,
                target_name=arm.name,
                clean=bool(args.get("clean", True)),
                pin_contacts=bool(args.get("pin_contacts", True)),
                make_loop=bool(args.get("make_loop", False)),
                export_format=str(args.get("export_format") or "GLB"),
            )
        except RefusalError as exc:
            return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.input_dir")
        except Exception as exc:
            return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args.input_dir")
        return make_success_receipt("mocap_studio_ops", op, data=res, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    # 18. JOB (Real JobManager status & Cancel — strictly scoped to MOCAP_VIDEO jobs & sanitized receipts)
    if op == "JOB":
        from .... import job_manager, job_store
        mgr = None
        try:
            from .... import job_ui
            mgr = job_ui.manager(create=False)
        except Exception:
            mgr = None
        if mgr is None:
            mgr = job_manager.shared()
        j_act = "CANCEL" if bool(args.get("cancel", False)) else str(args.get("action") or "STATUS").upper()
        jid = args.get("job_id")
        if mgr is None:
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={"job_id": jid, "status": "idle", "jobs": []},
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=False,
            )

        def _is_mocap_job(rec) -> bool:
            return isinstance(rec, dict) and rec.get("kind") == "MOCAP_VIDEO"

        def _sanitized(rec) -> dict:
            entry = job_store.context_entry(rec)
            entry["job_id"] = rec["id"]
            entry["kind"] = rec.get("kind")
            return entry

        if j_act == "CANCEL":
            if not jid:
                active = mgr.active()
                jid = active["id"] if _is_mocap_job(active) else None
            if not jid:
                return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "No active MOCAP_VIDEO job to cancel", field="args.job_id")
            rec_check = mgr.record(str(jid))
            if rec_check is None or not _is_mocap_job(rec_check):
                return make_error_receipt("mocap_studio_ops", "NOT_FOUND", f"No MOCAP_VIDEO job found with id '{jid}'", field="args.job_id")
            try:
                rec = mgr.cancel(str(jid), by="mocap_studio_ops")
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", getattr(exc, "code", "VALIDATION") or "VALIDATION", str(exc), field="args.job_id")
            return _ok_receipt(op, _sanitized(rec), t0, scene_changed=False, max_bytes=1900)

        if jid:
            rec = mgr.record(str(jid))
            if rec is None or not _is_mocap_job(rec):
                return make_error_receipt("mocap_studio_ops", "NOT_FOUND", f"No MOCAP_VIDEO job found with id '{jid}'", field="args.job_id")
            return _ok_receipt(op, _sanitized(rec), t0, scene_changed=False, max_bytes=1900)

        # No job_id: return active MOCAP_VIDEO job (if any) plus recent MOCAP_VIDEO jobs
        recent_mocap = [r for r in mgr.records() if _is_mocap_job(r)][-8:]
        active = mgr.active()
        active_mc = active if _is_mocap_job(active) else None
        if active_mc is None and not recent_mocap:
            return make_success_receipt(
                "mocap_studio_ops", op,
                data={"job_id": None, "status": "idle", "jobs": []},
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                scene_changed=False,
            )
        head = _sanitized(active_mc or recent_mocap[-1])
        head["jobs"] = [_sanitized(r) for r in reversed(recent_mocap)]
        return _ok_receipt(op, head, t0, scene_changed=False, max_bytes=1900)

    # 19. LIVE (Gated Live Performance Stage)
    if op == "LIVE":
        act = str(args.get("action") or "STATUS").upper()
        if act == "STATUS":
            return make_success_receipt("mocap_studio_ops", op, data=active_stage.status(), elapsed_ms=(time.monotonic() - t0) * 1000.0, scene_changed=False)
        if act == "STOP":
            return make_success_receipt("mocap_studio_ops", op, data=active_stage.stop(), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if act == "TICK":
            return make_success_receipt("mocap_studio_ops", op, data=active_stage.tick(scene), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if act == "REQUEST":
            proto = str(args.get("protocol") or "VMC").upper()
            gclass = "lan_server" if proto == "COMPANION_WEB" else "udp_listen"
            req = active_gate.request_from_agent(gclass, interface=str(args.get("host") or "127.0.0.1"), port=int(args.get("port") or 0), reason=f"Allow live MoCap stream ({proto})")
            return make_error_receipt("mocap_studio_ops", "GRANT_REQUIRED", f"User click required to enable {proto} live MoCap.", state="unchanged", data={"grant_request": req})
        if act == "REPLAY_CAPFILE":
            cp = args.get("capfile_path")
            if not cp:
                return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "REPLAY_CAPFILE requires existing args.capfile_path", field="args.capfile_path")
            try:
                cp_checked = Path(require_read_path(cp, forbid_symlinks=True))
            except RefusalError as exc:
                return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.capfile_path")
            if not cp_checked.is_file():
                return make_error_receipt("mocap_studio_ops", "NOT_FOUND", "REPLAY_CAPFILE requires existing args.capfile_path", field="args.capfile_path")
            arm = _resolve_armature(scene, target or args.get("target"))
            res = active_stage.replay_capfile(
                scene, cp_checked,
                target_name=arm.name if arm else "",
                targets=args.get("targets"),
                actor_targets=args.get("actor_targets"),
                start_frame=int(args.get("start_frame", 1)),
            )
            return make_success_receipt("mocap_studio_ops", op, data=res, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if act == "START":
            cap_arg = args.get("capfile_path")
            if cap_arg:
                try:
                    cap_arg = str(require_write_path(cap_arg))
                except RefusalError as exc:
                    return make_error_receipt("mocap_studio_ops", exc.code or "READ_ONLY", str(exc), field="args.capfile_path")
            try:
                st = active_stage.start(
                    protocol=str(args.get("protocol") or "VMC"),
                    host=str(args.get("host") or "127.0.0.1"),
                    port=args.get("port"),
                    target_name=str(target or args.get("target") or ""),
                    face_name=str(args.get("face_mesh") or ""),
                    targets=args.get("targets"),
                    face_targets=args.get("face_meshes"),
                    actor_targets=args.get("actor_targets"),
                    actor_face_targets=args.get("actor_face_targets"),
                    capfile_path=cap_arg,
                    companion_mode=str(args.get("companion_mode") or "webcam"),
                    lan_ips=args.get("lan_ips"),
                )
            except GrantDeniedError as exc:
                req = active_gate.request_from_agent(exc.grant_class, interface=exc.interface, port=exc.port, reason=str(exc))
                return make_error_receipt("mocap_studio_ops", "GRANT_REQUIRED", str(exc), state="unchanged", data={"grant_request": req})
            except Exception as exc:
                return make_error_receipt("mocap_studio_ops", "VALIDATION", str(exc), field="args.protocol")
            return make_success_receipt("mocap_studio_ops", op, data=st, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if act == "RECORD_START":
            st = active_stage.start_recording(
                start_frame=int(args.get("start_frame", scene.frame_current)),
                preroll_s=float(args.get("preroll_s", 0.0)),
                overdub_layer=bool(args.get("overdub_layer", False)),
                record_body=bool(args.get("record_body", True)),
                record_hands=bool(args.get("record_hands", True)),
                record_face=bool(args.get("record_face", True)),
                record_audio=bool(args.get("record_audio", False)),
            )
            return make_success_receipt("mocap_studio_ops", op, data=st, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        if act == "RECORD_STOP":
            return make_success_receipt("mocap_studio_ops", op, data=active_stage.stop_recording_and_bake(scene), elapsed_ms=(time.monotonic() - t0) * 1000.0)
        return make_error_receipt("mocap_studio_ops", "VALIDATION", f"Unknown LIVE action: {act}", field="args.action")

    return make_error_receipt("mocap_studio_ops", "UNSUPPORTED_OP", f"Unhandled op: {op}", field="operation")
