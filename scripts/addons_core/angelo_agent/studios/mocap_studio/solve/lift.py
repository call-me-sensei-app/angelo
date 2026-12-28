# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Commercial-safe 3D skeletal keypoint lifter, gravity floor grounding & multi-actor tracker.

Supports Apache-2.0 MediaPipe Tasks Holistic (33 Pose + 21 Left Hand + 21 Right Hand = 75 pts) and
optional RTMW3D / COCO-WholeBody 133-keypoint 3D output — zero SMPL/SMPL-X/MANO dependencies.
Never invents synthetic motion from pixels: converts actual detected 3D keypoints into canonical
Blender RH Z-up skeleton bone rotations and grounded root positions.
"""

from __future__ import annotations

import numpy as np

from .quat import ensure_continuity, q_from_matrix, q_from_two_vectors

# MediaPipe Pose 33 landmark indices (Apache-2.0 BlazePose GHUM 3D world landmarks).
MP_POSE = {
    "nose": 0,
    "leftShoulder": 11,
    "rightShoulder": 12,
    "leftElbow": 13,
    "rightElbow": 14,
    "leftWrist": 15,
    "rightWrist": 16,
    "leftHip": 23,
    "rightHip": 24,
    "leftKnee": 25,
    "rightKnee": 26,
    "leftAnkle": 27,
    "rightAnkle": 28,
    "leftHeel": 29,
    "rightHeel": 30,
    "leftFootIndex": 31,
    "rightFootIndex": 32,
}

# MediaPipe Hand 21 landmark indices -> finger bone (proximal, intermediate, distal) joint pairs.
MP_HAND_CHAINS = {
    "Thumb": ((1, 2), (2, 3), (3, 4)),
    "Index": ((5, 6), (6, 7), (7, 8)),
    "Middle": ((9, 10), (10, 11), (11, 12)),
    "Ring": ((13, 14), (14, 15), (15, 16)),
    "Little": ((17, 18), (18, 19), (19, 20)),
}

# Canonical rest T-pose bone directions in Blender RH Z-up (+X character left, -Y forward, +Z up).
CANONICAL_REST_DIRS = {
    "spine": np.array((0.0, 0.0, 1.0)),
    "chest": np.array((0.0, 0.0, 1.0)),
    "neck": np.array((0.0, 0.0, 1.0)),
    "head": np.array((0.0, 0.0, 1.0)),
    "leftUpperArm": np.array((1.0, 0.0, 0.0)),
    "leftLowerArm": np.array((1.0, 0.0, 0.0)),
    "rightUpperArm": np.array((-1.0, 0.0, 0.0)),
    "rightLowerArm": np.array((-1.0, 0.0, 0.0)),
    "leftUpperLeg": np.array((0.0, 0.0, -1.0)),
    "leftLowerLeg": np.array((0.0, 0.0, -1.0)),
    "leftFoot": np.array((0.0, -1.0, 0.0)),
    "rightUpperLeg": np.array((0.0, 0.0, -1.0)),
    "rightLowerLeg": np.array((0.0, 0.0, -1.0)),
    "rightFoot": np.array((0.0, -1.0, 0.0)),
}


def _orthonormal_frame(x_hint: np.ndarray, z_hint: np.ndarray) -> np.ndarray:
    """Construct right-handed 3x3 basis ``[X, Y, Z]`` from orthogonalized ``x_hint`` and ``z_hint``."""
    z = np.asarray(z_hint, dtype=np.float64)
    zn = float(np.linalg.norm(z))
    z = z / zn if zn > 1e-9 else np.array((0.0, 0.0, 1.0))
    x = np.asarray(x_hint, dtype=np.float64)
    x = x - float(np.dot(x, z)) * z
    xn = float(np.linalg.norm(x))
    if xn < 1e-9:
        fb = np.array((1.0, 0.0, 0.0)) if abs(z[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
        x = fb - float(np.dot(fb, z)) * z
        xn = float(np.linalg.norm(x))
    x = x / max(1e-9, xn)
    y = np.cross(z, x)
    return np.column_stack((x, y, z))


def mediapipe_world_to_blender(pts_mp: np.ndarray) -> np.ndarray:
    """Convert MediaPipe 3D world landmarks (X right, Y down, Z back) -> Blender RH Z-up (X right, -Y fwd, +Z up)."""
    p = np.asarray(pts_mp, dtype=np.float64)
    out = np.empty_like(p)
    out[..., 0] = p[..., 0]
    out[..., 1] = p[..., 2]
    out[..., 2] = -p[..., 1]
    return out


def _hold_fill_quats(q_arr: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """Hold last valid quaternion across missing frames (back-fill leading missing; identity if never valid)."""
    n_f = len(q_arr)
    out = q_arr.copy()
    ok_idx = np.flatnonzero(valid_mask)
    if len(ok_idx) == 0:
        out[:] = (1.0, 0.0, 0.0, 0.0)
        return out
    first = int(ok_idx[0])
    if first > 0:
        out[:first] = out[first]
    last_q = out[first]
    for f in range(first + 1, n_f):
        if valid_mask[f]:
            last_q = out[f]
        else:
            out[f] = last_q
    return out


def _hold_fill_positions(pos_arr: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """Hold nearest/last valid 3D position on invalid frames (zeros only if never observed)."""
    n_f = len(pos_arr)
    out = pos_arr.copy()
    ok_idx = np.flatnonzero(valid_mask)
    if len(ok_idx) == 0:
        out[:] = 0.0
        return out
    first = int(ok_idx[0])
    if first > 0:
        out[:first] = out[first]
    last_p = out[first]
    for f in range(first + 1, n_f):
        if valid_mask[f]:
            last_p = out[f]
        else:
            out[f] = last_p
    return out


def lift_mediapipe_holistic_sequence(
    pose_world_33: np.ndarray,
    *,
    left_hand_21: np.ndarray | None = None,
    right_hand_21: np.ndarray | None = None,
    floor_z: float = 0.0,
    already_blender_space: bool = False,
    ground_floor: bool | None = None,
    valid: np.ndarray | None = None,
) -> tuple[dict[str, np.ndarray], np.ndarray, dict[str, np.ndarray]]:
    """Lift MediaPipe Holistic 3D world landmarks ``(F, 33, 3)`` + optional 21-pt hands to Blender rig.

    Returns ``(role_quats_wxyz, root_pos_F3, joint_positions_dict)``.
    When ``ground_floor`` is omitted, grounds monocular sequences (``already_blender_space=False``)
    to ``floor_z`` while preserving calibrated multi-camera elevations (``already_blender_space=True``).
    Invalid or non-finite landmarks hold the nearest valid frame rotation (or identity if never valid)
    rather than aiming limbs toward the origin.
    """
    pts = np.asarray(pose_world_33, dtype=np.float64)
    if pts.ndim != 3 or pts.shape[1] < 33 or pts.shape[2] != 3:
        raise ValueError("pose_world_33 must have shape (F, >=33, 3)")
    if not already_blender_space:
        pts = mediapipe_world_to_blender(pts)
    n_frames = pts.shape[0]
    pt_ok = np.all(np.isfinite(pts), axis=-1)
    if valid is not None:
        v_in = np.asarray(valid, dtype=bool)
        if v_in.shape[:2] == pts.shape[:2]:
            pt_ok = pt_ok & v_in

    pts = pts.copy()
    do_ground = (not already_blender_space) if ground_floor is None else bool(ground_floor)
    if do_ground:
        # Gravity floor grounding: shift entire trajectory Z so lowest valid foot stance touches floor_z
        foot_ids = (
            MP_POSE["leftAnkle"], MP_POSE["rightAnkle"],
            MP_POSE["leftHeel"], MP_POSE["rightHeel"],
            MP_POSE["leftFootIndex"], MP_POSE["rightFootIndex"],
        )
        foot_zs = np.concatenate([pts[pt_ok[:, j], j, 2] for j in foot_ids if np.any(pt_ok[:, j])]) if n_frames else np.empty(0)
        z_shift = (float(floor_z) - float(np.percentile(foot_zs, 5))) if len(foot_zs) else 0.0
        pts[:, :, 2] = np.where(pt_ok, pts[:, :, 2] + z_shift, pts[:, :, 2])

    li_h, ri_h = MP_POSE["leftHip"], MP_POSE["rightHip"]
    li_s, ri_s = MP_POSE["leftShoulder"], MP_POSE["rightShoulder"]
    hips_ok = pt_ok[:, li_h] & pt_ok[:, ri_h]
    chest_ok = pt_ok[:, li_s] & pt_ok[:, ri_s]
    torso_ok = hips_ok & chest_ok

    hips_p = np.where(hips_ok[:, None], 0.5 * (pts[:, li_h] + pts[:, ri_h]), np.nan)
    hips_p = _hold_fill_positions(hips_p, hips_ok)
    chest_p = np.where(chest_ok[:, None], 0.5 * (pts[:, li_s] + pts[:, ri_s]), np.nan)
    chest_p = _hold_fill_positions(chest_p, chest_ok)
    spine_p = 0.5 * (hips_p + chest_p)
    head_p = pts[:, MP_POSE["nose"]]

    jpos: dict[str, np.ndarray] = {
        "hips": hips_p,
        "spine": spine_p,
        "chest": chest_p,
        "head": head_p,
        "leftUpperArm": pts[:, MP_POSE["leftShoulder"]],
        "leftLowerArm": pts[:, MP_POSE["leftElbow"]],
        "leftHand": pts[:, MP_POSE["leftWrist"]],
        "rightUpperArm": pts[:, MP_POSE["rightShoulder"]],
        "rightLowerArm": pts[:, MP_POSE["rightElbow"]],
        "rightHand": pts[:, MP_POSE["rightWrist"]],
        "leftUpperLeg": pts[:, MP_POSE["leftHip"]],
        "leftLowerLeg": pts[:, MP_POSE["leftKnee"]],
        "leftFoot": pts[:, MP_POSE["leftAnkle"]],
        "leftToes": pts[:, MP_POSE["leftFootIndex"]],
        "rightUpperLeg": pts[:, MP_POSE["rightHip"]],
        "rightLowerLeg": pts[:, MP_POSE["rightKnee"]],
        "rightFoot": pts[:, MP_POSE["rightAnkle"]],
        "rightToes": pts[:, MP_POSE["rightFootIndex"]],
    }
    jok: dict[str, np.ndarray] = {
        "hips": hips_ok,
        "spine": torso_ok,
        "chest": chest_ok,
        "head": pt_ok[:, MP_POSE["nose"]],
        "leftUpperArm": pt_ok[:, MP_POSE["leftShoulder"]],
        "leftLowerArm": pt_ok[:, MP_POSE["leftElbow"]],
        "leftHand": pt_ok[:, MP_POSE["leftWrist"]],
        "rightUpperArm": pt_ok[:, MP_POSE["rightShoulder"]],
        "rightLowerArm": pt_ok[:, MP_POSE["rightElbow"]],
        "rightHand": pt_ok[:, MP_POSE["rightWrist"]],
        "leftUpperLeg": pt_ok[:, MP_POSE["leftHip"]],
        "leftLowerLeg": pt_ok[:, MP_POSE["leftKnee"]],
        "leftFoot": pt_ok[:, MP_POSE["leftAnkle"]],
        "leftToes": pt_ok[:, MP_POSE["leftFootIndex"]],
        "rightUpperLeg": pt_ok[:, MP_POSE["rightHip"]],
        "rightLowerLeg": pt_ok[:, MP_POSE["rightKnee"]],
        "rightFoot": pt_ok[:, MP_POSE["rightAnkle"]],
        "rightToes": pt_ok[:, MP_POSE["rightFootIndex"]],
    }

    role_quats: dict[str, np.ndarray] = {}
    # Pelvis / spine / chest full 3D frames (spine interpolates lateral twist so it never counter-yaws!)
    hips_q = np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n_frames, 1))
    spine_q = hips_q.copy()
    chest_q = hips_q.copy()
    for f in range(n_frames):
        if not torso_ok[f]:
            continue
        x_hips = pts[f, li_h] - pts[f, ri_h]
        x_chest = pts[f, li_s] - pts[f, ri_s]
        z_torso = chest_p[f] - hips_p[f]
        r_hips = _orthonormal_frame(x_hips, z_torso)
        r_chest = _orthonormal_frame(x_chest, chest_p[f] - spine_p[f])
        # Interpolate normalized lateral axes for smooth torso twist distribution
        xh_n = x_hips / max(1e-9, float(np.linalg.norm(x_hips)))
        xc_n = x_chest / max(1e-9, float(np.linalg.norm(x_chest)))
        r_spine = _orthonormal_frame(0.5 * (xh_n + xc_n), z_torso)
        hips_q[f] = q_from_matrix(r_hips)
        spine_q[f] = q_from_matrix(r_spine)
        chest_q[f] = q_from_matrix(r_chest)
    role_quats["hips"] = ensure_continuity(_hold_fill_quats(hips_q, torso_ok))
    role_quats["spine"] = ensure_continuity(_hold_fill_quats(spine_q, torso_ok))
    role_quats["chest"] = ensure_continuity(_hold_fill_quats(chest_q, torso_ok))

    # Limb & head directional rotations (strict validity check — never aim toward (0,0,0)!)
    segment_pairs = (
        ("head", "chest", "head"),
        ("leftUpperArm", "leftUpperArm", "leftLowerArm"),
        ("leftLowerArm", "leftLowerArm", "leftHand"),
        ("rightUpperArm", "rightUpperArm", "rightLowerArm"),
        ("rightLowerArm", "rightLowerArm", "rightHand"),
        ("leftUpperLeg", "leftUpperLeg", "leftLowerLeg"),
        ("leftLowerLeg", "leftLowerLeg", "leftFoot"),
        ("leftFoot", "leftFoot", "leftToes"),
        ("rightUpperLeg", "rightUpperLeg", "rightLowerLeg"),
        ("rightLowerLeg", "rightLowerLeg", "rightFoot"),
        ("rightFoot", "rightFoot", "rightToes"),
    )
    for role, a_key, b_key in segment_pairs:
        rest_d = CANONICAL_REST_DIRS[role]
        q_arr = np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n_frames, 1))
        seg_ok = np.zeros(n_frames, dtype=bool)
        ok_ab = jok[a_key] & jok[b_key]
        for f in range(n_frames):
            if not ok_ab[f]:
                continue
            v = jpos[b_key][f] - jpos[a_key][f]
            if np.all(np.isfinite(v)) and float(np.linalg.norm(v)) > 1e-6:
                q_arr[f] = q_from_two_vectors(rest_d, v)
                seg_ok[f] = True
        role_quats[role] = ensure_continuity(_hold_fill_quats(q_arr, seg_ok))

    # Optional 42-joint finger lifting (left_hand_21 / right_hand_21)
    for side, h_raw, rest_sign in (("left", left_hand_21, 1.0), ("right", right_hand_21, -1.0)):
        if h_raw is None:
            continue
        hp = np.asarray(h_raw, dtype=np.float64)
        if hp.ndim != 3 or hp.shape[0] != n_frames or hp.shape[1] < 21:
            continue
        if not already_blender_space:
            hp = mediapipe_world_to_blender(hp)
        rest_f = np.array((rest_sign, 0.0, 0.0), dtype=np.float64)
        for fname, segs in MP_HAND_CHAINS.items():
            for seg_label, (i0, i1) in zip(("Proximal", "Intermediate", "Distal"), segs):
                rname = f"{side}{fname}{seg_label}"
                q_arr = np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n_frames, 1))
                f_ok = np.zeros(n_frames, dtype=bool)
                for f in range(n_frames):
                    v = hp[f, i1] - hp[f, i0]
                    if np.all(np.isfinite(v)) and float(np.linalg.norm(v)) > 1e-6:
                        q_arr[f] = q_from_two_vectors(rest_f, v)
                        f_ok[f] = True
                role_quats[rname] = ensure_continuity(_hold_fill_quats(q_arr, f_ok))

    return role_quats, hips_p.copy(), jpos


def track_multi_actor_detections(
    per_frame_detections: list[list[np.ndarray]],
    *,
    max_actors: int = 4,
    max_jump_m: float = 1.2,
) -> dict[int, list[tuple[int, np.ndarray]]]:
    """Associate multi-person 3D detections across frames with greedy minimum-cost matching.

    Prevents actor identity swaps in dialogue/combat scenes. Returns ``{track_id: [(frame, pts)]}``.
    """
    tracks: dict[int, list[tuple[int, np.ndarray]]] = {}
    last_centroid: dict[int, np.ndarray] = {}
    next_id = 0

    for fi, dets in enumerate(per_frame_detections):
        if not dets:
            continue
        centroids = [np.nanmean(np.asarray(d, dtype=np.float64), axis=0) for d in dets]
        used_tracks: set[int] = set()
        used_dets: set[int] = set()

        # Build sorted pairwise distance list
        pairs = []
        for tid, lc in last_centroid.items():
            for di, c in enumerate(centroids):
                dist = float(np.linalg.norm(c - lc))
                if dist <= float(max_jump_m):
                    pairs.append((dist, tid, di))
        pairs.sort(key=lambda item: item[0])

        for _dist, tid, di in pairs:
            if tid in used_tracks or di in used_dets:
                continue
            tracks[tid].append((fi, np.asarray(dets[di], dtype=np.float64)))
            last_centroid[tid] = centroids[di]
            used_tracks.add(tid)
            used_dets.add(di)

        for di, det in enumerate(dets):
            if di in used_dets or len(tracks) >= int(max_actors):
                continue
            tid = next_id
            next_id += 1
            tracks[tid] = [(fi, np.asarray(det, dtype=np.float64))]
            last_centroid[tid] = centroids[di]

    return tracks
