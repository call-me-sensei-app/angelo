# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end S0-S8 clean-room multi-view multi-person TTO MoCap solver (pure float64 NumPy).

Stages:
- S0: Undistort all 2D detections to normalized rays with Jacobian sigma scaling.
- S1: Permutation-free E-RANSAC pose sanity & empirical coarse ``sigma_calib``.
- S2: Per-camera integer + parabolic subframe sync offset recovery (for pre-tracked streams).
- S3: Coarse heteroscedastic Sampson multi-view association (wide ``sigma_calib``).
- S4: Keyframe Schur-complement GNC-LM Bundle Adjustment + per-camera 15-frame window quarantine
      (with leave-one-out PnP resection check). If ``diagnose=True``, stops here and returns receipt.
- S5: Tight re-association over full joint set with refined extrinsics & track-first Kalman tracker.
- S6: Final warm-started Tukey Schur-complement BA (5-10 iters) + posterior covariance & observability.
- S7: Per-actor sigma-weighted anisotropic triangulation + O(F) block-pentadiagonal smoothing + soft bones.
- S8: Multi-person 14-capsule anti-interpenetration (with contact exemptions & reprojection veto)
      + final smoothing pass + optional ``actor_height_m`` similarity scale.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from typing import Any

import numpy as np

from .association import (
    Detection2D,
    associate_multiview_sequence,
    prepare_detection,
    run_stage_s1_pose_sanity,
)
from .capsules import CapsuleSpec, resolve_multiperson_capsule_interpenetration
from .triangulate import CameraView, _project_undistorted_px
from .tto_ba import (
    _compute_reproj_residuals,
    build_ba_observations,
    build_ba_observations_detailed,
    estimate_camera_sync_offsets,
    evaluate_camera_quarantine,
    run_schur_tto_ba,
    select_keyframes_fps,
    so3_log,
)
from .tto_smooth import (
    apply_soft_bone_lengths_step_c,
    smooth_trajectory_block_pentadiagonal,
    triangulate_actor_with_information,
)

# Standard MediaPipe 33-joint bone edges for soft constant-length TTO when bone_edges not supplied
DEFAULT_MP33_BONE_EDGES: tuple[tuple[int, int], ...] = (
    (11, 12), (23, 24), (11, 23), (12, 24),
    (11, 13), (13, 15), (12, 14), (14, 16),
    (23, 25), (25, 27), (24, 26), (26, 28),
    (27, 31), (28, 32),
)
DEFAULT_MP33_SYMMETRY_PAIRS: tuple[tuple[tuple[int, int], tuple[int, int]], ...] = (
    ((11, 13), (12, 14)),
    ((13, 15), (14, 16)),
    ((23, 25), (24, 26)),
    ((25, 27), (26, 28)),
)


def _compute_reproj_summary(
    cameras: list[CameraView],
    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]],
    actor_pts: dict[str, np.ndarray],
    actor_val: dict[str, np.ndarray],
    *,
    quarantine_mask: np.ndarray | None = None,
    sigma_calib_px: float = 3.0,
) -> tuple[dict, float]:
    all_px: list[float] = []
    all_z: list[float] = []
    per_cam: dict[str, list[float]] = {c.cam_id: [] for c in cameras}

    for aid, frame_map in actor_assignments.items():
        if aid not in actor_pts:
            continue
        pts_seq = actor_pts[aid]
        val_seq = actor_val[aid]
        for f, mem in frame_map.items():
            if f >= len(pts_seq):
                continue
            for c, det in mem.items():
                if quarantine_mask is not None and quarantine_mask[c, f]:
                    continue
                cam = cameras[c]
                for j in range(min(pts_seq.shape[1], len(det.conf))):
                    if not val_seq[f, j] or det.conf[j] < 0.25 or not np.all(np.isfinite(pts_seq[f, j])):
                        continue
                    pred, zc = _project_undistorted_px(cam, pts_seq[f, j])
                    if zc <= 1e-4:
                        continue
                    uv_u = np.array((
                        cam.K[0, 0] * det.xy_norm[j, 0] + cam.K[0, 2],
                        cam.K[1, 1] * det.xy_norm[j, 1] + cam.K[1, 2],
                    ), dtype=np.float64)
                    err_px = float(np.linalg.norm(pred - uv_u))
                    sig = math.hypot(float(det.sigma_px[j]), float(sigma_calib_px))
                    all_px.append(err_px)
                    all_z.append(err_px / max(0.5, sig))
                    per_cam[cam.cam_id].append(err_px)

    if not all_px:
        return {"median": 0.0, "p90": 0.0, "per_cam": {c.cam_id: 0.0 for c in cameras}}, 0.0
    arr = np.asarray(all_px, dtype=np.float64)
    z_arr = np.asarray(all_z, dtype=np.float64)
    return {
        "median": round(float(np.median(arr)), 3),
        "p90": round(float(np.percentile(arr, 90.0)), 3),
        "per_cam": {cid: round(float(np.median(vals)), 3) if vals else 0.0 for cid, vals in per_cam.items()},
    }, round(float(np.mean(z_arr < 3.0)), 4)


def _estimate_actor_height_m(pts: np.ndarray, val: np.ndarray) -> float:
    """Estimate standing actor height from ankle-to-nose span (immune to overhead arm raises)."""
    spans = []
    n_j = pts.shape[1] if pts.ndim >= 2 else 0
    for f in range(len(pts)):
        if n_j >= 29 and val[f, 0] and (val[f, 27] or val[f, 28]):
            ankles = [pts[f, j] for j in (27, 28) if val[f, j] and np.all(np.isfinite(pts[f, j]))]
            if ankles and np.all(np.isfinite(pts[f, 0])):
                ank_mid = np.mean(ankles, axis=0)
                d = float(np.linalg.norm(pts[f, 0] - ank_mid))
                if d > 0.2:
                    spans.append(d * 1.09)  # nose-to-ankle is ~0.917 of standing crown-to-sole height
                    continue
        if int(np.sum(val[f])) >= 4:
            p = pts[f, val[f]]
            if np.all(np.isfinite(p)):
                spans.append(float(np.max(p[:, 2]) - np.min(p[:, 2])))
    if not spans:
        return 1.75
    return round(float(np.percentile(spans, 75.0)), 3)


def _input_hash_digest(
    cameras: list[CameraView],
    per_frame_dets: list[list[list[Detection2D]]],
    n_frames: int,
    n_dets: int,
    seed: int,
) -> str:
    h = hashlib.sha256()
    h.update(f"{seed}:{n_frames}:{n_dets}:".encode("utf-8"))
    for cam in cameras:
        h.update(cam.cam_id.encode("utf-8"))
        h.update(np.asarray(cam.K, dtype=np.float64).tobytes())
        h.update(np.asarray(cam.R, dtype=np.float64).tobytes())
        h.update(np.asarray(cam.t, dtype=np.float64).tobytes())
        h.update(np.asarray(cam.dist, dtype=np.float64).tobytes())
    # Order-invariant digest of detection payloads (sorted per-camera checksums so shuffle invariance keeps same hash!)
    step = max(1, n_frames // 16)
    for f in range(0, n_frames, step):
        for c_dets in per_frame_dets[f]:
            det_hashes = sorted(
                hashlib.sha256(np.round(d.uv, 2).tobytes() + np.round(d.conf, 2).tobytes()).digest()[:8]
                for d in c_dets
            )
            for dh in det_hashes:
                h.update(dh)
    return "sha256:" + h.hexdigest()[:16]


def solve_multiview_multiperson_tto(
    cameras: list[CameraView],
    *,
    detections_by_frame: list[list[list[dict[str, Any]]]] | None = None,
    pregrouped_actors: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray | None]] | None = None,
    fps: float = 30.0,
    trust: str = "medium",
    smoothing: str = "balanced",
    bone_edges: list[tuple[int, int]] | None = None,
    min_ray_angle_deg: float = 5.0,
    max_actors: int = 6,
    actor_height_m: float | None = None,
    contact_anchors: list[dict] | None = None,
    custom_capsules: list[CapsuleSpec] | None = None,
    diagnose: bool = False,
    refine_extrinsics: bool = True,
    detect_sync: bool = True,
    resolve_interpenetration: bool = True,
    time_budget_s: float = 3.0,
    seed: int = 0,
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], list[CameraView], dict]:
    """Run clean-room S0-S8 multi-view multi-person TTO solver.

    Inputs (supply either ``detections_by_frame`` OR ``pregrouped_actors``):
      - ``detections_by_frame``: ``[frame][cam_idx] -> [{"uv": (J,2), "conf": (J,), "sigma_px"?: (J,)}, ...]``
      - ``pregrouped_actors``: ``{actor_id: (per_cam_uv (C,F,J,2), per_cam_conf (C,F,J), optional sigma (C,F,J))}``

    Returns:
      - ``solved_actors``: ``{actor_id: (pts_F_J_3, valid_F_J)}``
      - ``refined_cameras``: list of ``CameraView``
      - ``receipt``: JSON-stable diagnostic & metric receipt.
    """
    t_all = time.monotonic()
    wall_ms: dict[str, int] = {}
    n_cams = len(cameras)
    warnings: list[dict] = []
    sync_offsets: dict[str, dict] = {}
    init_cameras = list(cameras)

    # S0 (+ S2 sync when pregrouped tracks are supplied)
    t_s0 = time.monotonic()
    per_frame_dets: list[list[list[Detection2D]]] = []
    n_frames = 0
    n_joints = 0
    total_det_count = 0
    pregrouped_mode = False

    if pregrouped_actors:
        pregrouped_mode = True
        aids_in = sorted(pregrouped_actors.keys())
        first_uv = np.asarray(pregrouped_actors[aids_in[0]][0], dtype=np.float64)
        n_frames = int(first_uv.shape[1])
        n_joints = int(first_uv.shape[2])

        if detect_sync and n_cams >= 3 and n_frames >= 8:
            uv0, cf0, sig0 = pregrouped_actors[aids_in[0]]
            uv0_s, cf0_s, sync_offsets = estimate_camera_sync_offsets(
                cameras, uv0, cf0, min_ray_angle_deg=min_ray_angle_deg,
            )
            sig0_s = None if sig0 is None else np.asarray(sig0, dtype=np.float64).copy()
            if sig0_s is not None and sync_offsets:
                for c_idx, cam in enumerate(cameras):
                    if cam.cam_id in sync_offsets:
                        sub = float(sync_offsets[cam.cam_id]["subframe"])
                        src_idx = np.clip(np.arange(n_frames, dtype=np.float64) + sub, 0.0, float(n_frames - 1))
                        for j in range(n_joints):
                            sig0_s[c_idx, :, j] = np.interp(src_idx, np.arange(n_frames, dtype=np.float64), sig0_s[c_idx, :, j])
            shifted_pregrouped[aids_in[0]] = (uv0_s, cf0_s, sig0_s)
            # Apply same detected camera sync shifts (validity-aware!) to remaining actors
            for aid in aids_in[1:]:
                uva, cfa, siga = pregrouped_actors[aid]
                uva_s = np.asarray(uva, dtype=np.float64).copy()
                cfa_s = np.asarray(cfa, dtype=np.float64).copy()
                siga_s = None if siga is None else np.asarray(siga, dtype=np.float64).copy()
                for c_idx, cam in enumerate(cameras):
                    if cam.cam_id in sync_offsets:
                        sub = float(sync_offsets[cam.cam_id]["subframe"])
                        src_idx = np.arange(n_frames, dtype=np.float64) + sub
                        lo = np.floor(src_idx).astype(np.int64)
                        hi = np.ceil(src_idx).astype(np.int64)
                        alpha = src_idx - lo
                        in_b = (lo >= 0) & (hi < n_frames)
                        lo_c = np.clip(lo, 0, n_frames - 1)
                        hi_c = np.clip(hi, 0, n_frames - 1)
                        valid_c = (cfa_s[c_idx] > 0.25) & np.all(np.isfinite(uva_s[c_idx]), axis=-1)
                        for j in range(n_joints):
                            v_lo = valid_c[lo_c, j]
                            v_hi = valid_c[hi_c, j]
                            use_m = (in_b & v_lo & v_hi) | (in_b & v_lo & (alpha < 1e-6)) | (in_b & v_hi & ((1.0 - alpha) < 1e-6))
                            for ax in range(2):
                                v_i = (1.0 - alpha) * uva_s[c_idx, lo_c, j, ax] + alpha * uva_s[c_idx, hi_c, j, ax]
                                uva_s[c_idx, :, j, ax] = np.where(use_m, v_i, 0.0)
                            cfa_s[c_idx, :, j] = np.where(use_m, np.minimum(cfa_s[c_idx, lo_c, j], cfa_s[c_idx, hi_c, j]), 0.0)
                            if siga_s is not None:
                                siga_s[c_idx, :, j] = np.where(use_m, np.maximum(siga_s[c_idx, lo_c, j], siga_s[c_idx, hi_c, j]), 3.0)
                shifted_pregrouped[aid] = (uva_s, cfa_s, siga_s)
        else:
            shifted_pregrouped = dict(pregrouped_actors)

        # Build Detection2D containers ONLY where >= 4 joints are valid (never inflate quarantine view counts with empty frames!)
        per_frame_dets = [[[] for _ in range(n_cams)] for _ in range(n_frames)]
        actor_assignments: dict[str, dict[int, dict[int, Detection2D]]] = {aid: {} for aid in aids_in}
        for aid_idx, aid in enumerate(aids_in):
            uva, cfa, siga = shifted_pregrouped[aid]
            for f in range(n_frames):
                mem: dict[int, Detection2D] = {}
                for c in range(n_cams):
                    valid_j_cnt = int(np.sum((cfa[c, f] >= 0.25) & np.all(np.isfinite(uva[c, f]), axis=-1)))
                    if valid_j_cnt < min(4, n_joints):
                        continue
                    sig_c = None if siga is None else siga[c, f]
                    det = prepare_detection(c, aid_idx, cameras[c], uva[c, f], cfa[c, f], sig_c)
                    per_frame_dets[f][c].append(det)
                    mem[c] = det
                    total_det_count += 1
                if mem:
                    actor_assignments[aid][f] = mem
    elif detections_by_frame is not None:
        n_frames = len(detections_by_frame)
        for f in range(n_frames):
            f_cams: list[list[Detection2D]] = []
            for c in range(n_cams):
                c_raw = detections_by_frame[f][c] if c < len(detections_by_frame[f]) else []
                c_dets: list[Detection2D] = []
                for di, d in enumerate(c_raw):
                    uv = np.asarray(d["uv"], dtype=np.float64)
                    cf = np.asarray(d["conf"], dtype=np.float64)
                    sig = d.get("sigma_px")
                    n_joints = max(n_joints, len(cf))
                    c_dets.append(prepare_detection(c, di, cameras[c], uv, cf, sig))
                    total_det_count += 1
                f_cams.append(c_dets)
            per_frame_dets.append(f_cams)
        actor_assignments = {}
    else:
        raise ValueError("Must supply either detections_by_frame or pregrouped_actors")

    wall_ms["S0"] = int(round((time.monotonic() - t_s0) * 1000.0))

    # Default edges for MP33 when none provided
    use_edges = list(bone_edges) if bone_edges is not None else (
        list(DEFAULT_MP33_BONE_EDGES) if n_joints >= 33 else []
    )
    sym_pairs = list(DEFAULT_MP33_SYMMETRY_PAIRS) if n_joints >= 33 else None
    torso_subset = [0, 11, 12, 23, 24] if n_joints >= 25 else list(range(n_joints))
    ba_joint_subset = [0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28] if n_joints >= 29 else None
    min_shared = min(5, max(2, n_joints))

    # Stage S1: Pose sanity & empirical coarse sigma_calib (only reposes when refine_extrinsics=True)
    t_s1 = time.monotonic()
    cur_cams, sigma_calib_coarse, s1_info = run_stage_s1_pose_sanity(
        init_cameras, per_frame_dets, torso_joints=torso_subset, seed=seed, allow_repose=refine_extrinsics,
    )
    reposed_cam_ids: set[str] = set(s1_info.get("reposed_cameras") or [])
    wall_ms["S1"] = int(round((time.monotonic() - t_s1) * 1000.0))

    # Stage S3: Coarse cross-view association (if unlabeled) or initial triangulation (if pregrouped)
    t_s3 = time.monotonic()
    if not pregrouped_mode:
        # Use wider coarse gate when extrinsics are rough
        coarse_gate = 6.0 if sigma_calib_coarse > 15.0 else 4.5
        actor_assignments, actor_init_3d, assoc_stats = associate_multiview_sequence(
            cur_cams, per_frame_dets,
            fps=fps,
            sigma_calib_px=sigma_calib_coarse,
            gate=coarse_gate,
            joint_subset=torso_subset if n_joints >= 25 else None,
            bone_edges=use_edges,
            min_ray_angle_deg=min_ray_angle_deg,
            min_shared_joints=min(min_shared, len(torso_subset)),
            max_actors=max_actors,
            confirm_hits=1 if n_frames < 4 else 2,
            verify_max_z=4.5 if sigma_calib_coarse > 15.0 else 3.5,
        )
    else:
        actor_init_3d = {}
        for aid, f_map in actor_assignments.items():
            X_a, _L_a, V_a = triangulate_actor_with_information(
                cur_cams, f_map, n_frames, n_joints,
                sigma_calib_px=sigma_calib_coarse, min_ray_angle_deg=min_ray_angle_deg,
            )
            actor_init_3d[aid] = (X_a, V_a)
        assoc_stats = {
            "actors_matched": len(actor_assignments),
            "actor_ids": sorted(actor_assignments.keys()),
            "ambiguous_frames": 0,
            "orphan_detections": 0,
            "id_switch_suspects": 0,
            "reid_events": 0,
        }
    wall_ms["S3"] = int(round((time.monotonic() - t_s3) * 1000.0))

    # Compute reproj_before against initial unrefined cameras
    pts_before = {aid: pv[0] for aid, pv in actor_init_3d.items()}
    val_before = {aid: pv[1] for aid, pv in actor_init_3d.items()}
    reproj_before, _inl_before = _compute_reproj_summary(
        init_cameras, actor_assignments, pts_before, val_before, sigma_calib_px=sigma_calib_coarse,
    )

    # Stage S4: Coarse Keyframe Schur-LM TTO-BA + Camera Quarantine (per 15-frame window + LOO PnP check)
    t_s4 = time.monotonic()
    quarantine_mask = np.zeros((n_cams, n_frames), dtype=bool)
    cam_weights = np.ones(n_cams, dtype=np.float64)
    quarantined_records: list[dict] = []
    s4_ba_warnings: list[dict] = []
    ba_info: dict = {
        "converged": True, "termination_reason": "skipped", "iterations": 0,
        "cost_before": 0.0, "cost_after": 0.0,
        "anchor_cam": cur_cams[0].cam_id if cur_cams else "",
        "scale_cam": cur_cams[1].cam_id if n_cams > 1 else "",
        "extrinsic_delta": {c.cam_id: {"deg": 0.0, "cm": 0.0} for c in cur_cams},
        "extrinsic_sigma": {}, "warnings": [], "observability_min_eig": 0.0,
    }

    if actor_assignments and n_cams >= 2:
        if refine_extrinsics:
            # Run GNC Schur-LM BA FIRST so rough cameras converge to < 3 px while GNC ignores corrupted streams!
            kfs = select_keyframes_fps(actor_init_3d, n_frames, max_keyframes=20)
            X_kf, o_pt, o_cam, o_uv, o_w, o_sig, o_vis, _meta = build_ba_observations_detailed(
                cur_cams, actor_assignments, actor_init_3d, kfs,
                sigma_calib_px=2.0, quarantine_mask=quarantine_mask, cam_weights=cam_weights,
                joint_subset=ba_joint_subset,
            )
            if len(X_kf) >= 4:
                s4_priors = [
                    cur_cams[i] if cur_cams[i].cam_id in reposed_cam_ids else init_cameras[i]
                    for i in range(n_cams)
                ]
                cur_cams, _X_kf_ref, ba_s4 = run_schur_tto_ba(
                    cur_cams, X_kf, o_pt, o_cam, o_uv, o_w,
                    prior_cameras=s4_priors,
                    trust=trust,
                    robust_mode="gnc",
                    max_iters=45,
                    time_budget_s=min(1.5, 0.55 * time_budget_s),
                    obs_sig=o_sig,
                    obs_vis=o_vis,
                )
                ba_info = ba_s4
                s4_ba_warnings = list(ba_s4.get("warnings") or [])

                # Re-triangulate coarse 3D with refined cameras before evaluating quarantine
                for aid, f_map in actor_assignments.items():
                    X_a, _L_a, V_a = triangulate_actor_with_information(
                        cur_cams, f_map, n_frames, n_joints,
                        sigma_calib_px=3.0, min_ray_angle_deg=min_ray_angle_deg,
                        quarantine_mask=quarantine_mask, cam_weights=cam_weights,
                    )
                    actor_init_3d[aid] = (X_a, V_a)

        # Evaluate 15-frame window quarantine + LOO PnP check (now real cameras are aligned < 3 px, corrupt cams stand out!)
        cur_cams, q_mask2, cw2, q_rec2, q_warn2 = evaluate_camera_quarantine(
            cur_cams, actor_assignments, actor_init_3d, n_frames,
            sigma_eff_px=3.5 if refine_extrinsics else max(4.0, sigma_calib_coarse * 0.5),
            window_frames=15,
            allow_repose=refine_extrinsics,
        )
        quarantine_mask = quarantine_mask | q_mask2
        cam_weights = np.minimum(cam_weights, cw2)
        quarantined_records.extend(q_rec2)
        warnings.extend(q_warn2)
        for qr in q_rec2:
            if qr.get("reason") == "REPOSED":
                reposed_cam_ids.add(str(qr["cam_id"]))

        # Also catch corrupted camera windows that S3's outlier trimmer already rejected from actor_assignments
        # (checks ALL remaining unquarantined frames per camera with strict min-2-views guardrail!)
        if not pregrouped_mode and actor_init_3d and n_cams >= 3:
            rec_by_cam = {r["cam_id"]: r for r in quarantined_records}
            for c_idx, cam in enumerate(cur_cams):
                unq_frames = [f for f in range(n_frames) if not quarantine_mask[c_idx, f] and per_frame_dets[f][c_idx]]
                if not unq_frames:
                    continue
                # Evaluate in 15-frame windows (matching evaluate_camera_quarantine) so partial & full corruption both merge cleanly
                win_len = 15
                bad_wins: list[tuple[int, int, float, float]] = []
                for w0 in range(0, n_frames, win_len):
                    w1 = min(n_frames, w0 + win_len)
                    w_frames = [f for f in range(w0, w1) if not quarantine_mask[c_idx, f] and per_frame_dets[f][c_idx]]
                    if len(w_frames) < max(2, int(0.35 * (w1 - w0))):
                        continue
                    best_errs = []
                    for f in w_frames:
                        f_best = float("inf")
                        for aid, (pts_a, val_a) in actor_init_3d.items():
                            if f >= len(pts_a) or not np.any(val_a[f]):
                                continue
                            for det in per_frame_dets[f][c_idx]:
                                ok = val_a[f] & (det.conf >= 0.25)
                                if int(np.sum(ok)) < 3:
                                    continue
                                xc = (cam.R @ pts_a[f, ok].T).T + cam.t[None, :]
                                pos = xc[:, 2] > 1e-4
                                if not np.any(pos):
                                    continue
                                zs = np.maximum(xc[pos, 2], 1e-4)
                                pu = cam.K[0, 0] * (xc[pos, 0] / zs) + cam.K[0, 2]
                                pv = cam.K[1, 1] * (xc[pos, 1] / zs) + cam.K[1, 2]
                                du = cam.K[0, 0] * det.xy_norm[ok][pos, 0] + cam.K[0, 2]
                                dv = cam.K[1, 1] * det.xy_norm[ok][pos, 1] + cam.K[1, 2]
                                med_e = float(np.median(np.hypot(pu - du, pv - dv)))
                                if med_e < f_best:
                                    f_best = med_e
                        if math.isfinite(f_best):
                            best_errs.append(f_best)
                    if best_errs:
                        med_w = float(np.median(best_errs))
                        inl_w = float(np.mean(np.asarray(best_errs) < 15.0))
                        if med_w > 25.0 and inl_w < 0.25:
                            bad_wins.append((w0, w1 - 1, med_w, inl_w))
                if bad_wins:
                    rem_global = sum(1 for k in range(n_cams) if k != c_idx and not bool(np.all(quarantine_mask[k])))
                    if rem_global >= 2:
                        for w0, w1_end, _mw, _iw in bad_wins:
                            quarantine_mask[c_idx, w0:w1_end + 1] = True
                        # Merge contiguous ranges cleanly
                        q_idx = np.flatnonzero(quarantine_mask[c_idx])
                        merged_ranges: list[list[int]] = []
                        if len(q_idx):
                            rs = int(q_idx[0]); pe = int(q_idx[0])
                            for fi in q_idx[1:]:
                                fi_i = int(fi)
                                if fi_i <= pe + 1:
                                    pe = fi_i
                                else:
                                    merged_ranges.append([rs, pe])
                                    rs = pe = fi_i
                            merged_ranges.append([rs, pe])
                        med_all = float(np.median([bw[2] for bw in bad_wins]))
                        inl_all = float(np.mean([bw[3] for bw in bad_wins]))
                        if cam.cam_id in rec_by_cam and rec_by_cam[cam.cam_id].get("reason") == "CORRUPT":
                            rec_by_cam[cam.cam_id]["frames"] = merged_ranges
                        else:
                            new_rec = {
                                "cam_id": cam.cam_id,
                                "frames": merged_ranges,
                                "reason": "CORRUPT",
                                "median_reproj_px": round(med_all, 2),
                                "inlier_ratio": round(inl_all, 3),
                            }
                            quarantined_records.append(new_rec)
                            rec_by_cam[cam.cam_id] = new_rec
                    else:
                        cam_weights[c_idx] = 0.1
                        warnings.append({"code": "CAMERA_DOWNWEIGHTED_MIN_VIEWS", "cam_id": cam.cam_id})

    wall_ms["S4"] = int(round((time.monotonic() - t_s4) * 1000.0))

    # Empirical tight sigma_calib post-S4
    pts_s4 = {aid: pv[0] for aid, pv in actor_init_3d.items()}
    val_s4 = {aid: pv[1] for aid, pv in actor_init_3d.items()}
    reproj_s4, inl_s4 = _compute_reproj_summary(
        cur_cams, actor_assignments, pts_s4, val_s4, quarantine_mask=quarantine_mask, sigma_calib_px=2.0,
    )
    sigma_calib_tight = float(max(1.5, min(6.0, 1.4826 * float(reproj_s4["median"] or 3.0))))

    if diagnose:
        wall_ms["total"] = int(round((time.monotonic() - t_all) * 1000.0))
        ex_deltas = ba_info.get("extrinsic_delta") or {c.cam_id: {"deg": 0.0, "cm": 0.0} for c in cur_cams}
        max_deg = max((d["deg"] for d in ex_deltas.values()), default=0.0)
        max_cm = max((d["cm"] for d in ex_deltas.values()), default=0.0)
        used_cams = sum(1 for c in range(n_cams) if not bool(np.all(quarantine_mask[c])))
        receipt = {
            "status": "degraded" if (quarantined_records or warnings) else "ok",
            "diagnose_only": True,
            "determinism": {"seed": int(seed), "input_hash": _input_hash_digest(init_cameras, per_frame_dets, n_frames, total_det_count, seed), "numpy": np.__version__},
            "cameras": {
                "total": n_cams, "used": used_cams,
                "anchor_cam": ba_info.get("anchor_cam", ""),
                "scale_cam": ba_info.get("scale_cam", ""),
                "scale_source": "extrinsic_baseline", "scale_factor": 1.0,
                "quarantined_cameras": quarantined_records,
                "sync_offsets": sync_offsets,
                "extrinsic_delta": ex_deltas,
                "extrinsic_sigma": ba_info.get("extrinsic_sigma") or {},
                "max_extrinsic_delta_deg": round(max_deg, 3),
                "max_extrinsic_delta_cm": round(max_cm, 3),
            },
            "reproj_px_before": reproj_before,
            "reproj_px_after": reproj_s4,
            "inlier_ratio_after": inl_s4,
            "association": {
                **assoc_stats,
                "sigma_calib_px": {"coarse": round(sigma_calib_coarse, 3), "tight": round(sigma_calib_tight, 3)},
            },
            "tto": {
                "converged": bool(ba_info.get("converged", False)),
                "termination_reason": ba_info.get("termination_reason", "diagnose"),
                "iterations": int(ba_info.get("iterations", 0)),
                "cost_before": float(ba_info.get("cost_before", 0.0)),
                "cost_after": float(ba_info.get("cost_after", 0.0)),
                "wall_ms": wall_ms,
                "observability_min_eig": float(ba_info.get("observability_min_eig", 0.0)),
            },
            "per_actor": {},
            "interpenetration": {
                "penetrations_before": 0, "penetrations_after": 0, "penetrations_resolved": 0,
                "max_depth_cm_before": 0.0, "max_depth_cm_after": 0.0,
                "exempt_pairs": 0, "capsule_radius_backoffs": 0,
            },
            "params": {"trust": trust, "smoothing": smoothing, "sigma_det_px": 3.0},
            "warnings": warnings + s4_ba_warnings,
        }
        return actor_init_3d, cur_cams, receipt

    # Stage S5: Tight full-joint re-association using refined extrinsics & quarantine mask
    t_s5 = time.monotonic()
    if not pregrouped_mode and actor_assignments:
        active_masks = [[not bool(quarantine_mask[c, f]) for c in range(n_cams)] for f in range(n_frames)]
        actor_assignments, actor_init_3d, assoc_stats = associate_multiview_sequence(
            cur_cams, per_frame_dets,
            fps=fps,
            sigma_calib_px=sigma_calib_tight,
            gate=4.0,
            joint_subset=None,
            bone_edges=use_edges,
            min_ray_angle_deg=min_ray_angle_deg,
            min_shared_joints=min_shared,
            active_cam_masks=active_masks,
            max_actors=max_actors,
            confirm_hits=1 if n_frames < 4 else 2,
        )
    wall_ms["S5"] = int(round((time.monotonic() - t_s5) * 1000.0))

    # Stage S6: Final warm-started Tukey Schur-LM BA (with REPOSED cameras anchored to their reposed poses!)
    t_s6 = time.monotonic()
    if refine_extrinsics and actor_assignments and n_cams >= 2:
        kfs = select_keyframes_fps(actor_init_3d, n_frames, max_keyframes=20)
        X_kf, o_pt, o_cam, o_uv, o_w, o_sig, o_vis, _meta = build_ba_observations_detailed(
            cur_cams, actor_assignments, actor_init_3d, kfs,
            sigma_calib_px=1.0, quarantine_mask=quarantine_mask, cam_weights=cam_weights,
            joint_subset=ba_joint_subset,
        )
        if len(X_kf) >= 4:
            # Never revert S1/S4 REPOSED cameras back to broken init_cameras!
            s6_priors = [
                cur_cams[i] if cur_cams[i].cam_id in reposed_cam_ids else init_cameras[i]
                for i in range(n_cams)
            ]
            s6_excluded = {c for c in range(n_cams) if bool(np.all(quarantine_mask[c]))}
            cur_cams, _X_kf_f, ba_s6 = run_schur_tto_ba(
                cur_cams, X_kf, o_pt, o_cam, o_uv, o_w,
                prior_cameras=s6_priors,
                trust=trust,
                robust_mode="tukey",
                max_iters=12,
                time_budget_s=max(0.25, time_budget_s - (time.monotonic() - t_all)),
                obs_sig=o_sig,
                obs_vis=o_vis,
                excluded_cams=s6_excluded,
            )
            ba_s6["iterations"] = int(ba_info.get("iterations", 0)) + int(ba_s6.get("iterations", 0))
            if ba_info.get("cost_before", 0.0) > 0.0:
                ba_s6["cost_before"] = ba_info["cost_before"]
            ba_info = ba_s6
            warnings.extend(ba_s6.get("warnings") or [])
            s4_ba_warnings = []
    if s4_ba_warnings:
        warnings.extend(s4_ba_warnings)
    wall_ms["S6"] = int(round((time.monotonic() - t_s6) * 1000.0))

    # Compute exact extrinsic deltas BEFORE similarity height scaling (pure extrinsic refinement vs init_cameras)
    ex_deltas: dict[str, dict] = {}
    for c_init, c_ref in zip(init_cameras, cur_cams):
        ang_deg = math.degrees(float(np.linalg.norm(so3_log(c_ref.R @ c_init.R.T))))
        pos_cm = float(np.linalg.norm(c_ref.center_world - c_init.center_world)) * 100.0
        ex_deltas[c_ref.cam_id] = {"deg": round(ang_deg, 3), "cm": round(pos_cm, 3)}

    # Stage S7: Per-actor sigma-weighted anisotropic triangulation + block-pentadiagonal smoothing + soft bones
    t_s7 = time.monotonic()
    actors_pts: dict[str, np.ndarray] = {}
    actors_val: dict[str, np.ndarray] = {}
    actors_lam: dict[str, np.ndarray] = {}
    actors_interp_masks: dict[str, np.ndarray] = {}
    per_actor_stats: dict[str, dict] = {}
    actors_height: dict[str, float] = {}

    for aid in sorted(actor_assignments.keys()):
        f_map = actor_assignments[aid]
        X_hat, Lam, val = triangulate_actor_with_information(
            cur_cams, f_map, n_frames, n_joints,
            sigma_calib_px=sigma_calib_tight,
            min_ray_angle_deg=min_ray_angle_deg,
            quarantine_mask=quarantine_mask,
            cam_weights=cam_weights,
        )
        X_sm, val_sm, sm_stat = smooth_trajectory_block_pentadiagonal(
            X_hat, Lam, val, fps=fps, preset=smoothing, irls_iters=4,
        )
        interp_m = sm_stat.pop("interpolated_mask", np.zeros_like(val_sm))
        actors_interp_masks[aid] = interp_m
        # Populate gentle 100*I anchor on interpolated valid frames so S8/post-smooth never wipes them out!
        if np.any(interp_m):
            eye_anc = 100.0 * np.eye(3, dtype=np.float64)
            Lam = Lam.copy()
            Lam[interp_m] = eye_anc
        cv_b, cv_a = 0.0, 0.0
        if use_edges:
            rem_budget = max(0.25, float(time_budget_s) - (time.monotonic() - t_all))
            X_sm, _blens, cv_b, cv_a = apply_soft_bone_lengths_step_c(
                X_sm, Lam, val_sm, use_edges, sigma_L_m=0.01, symmetrize_pairs=sym_pairs,
                time_budget_s=rem_budget,
            )
        actors_pts[aid] = X_sm
        actors_val[aid] = val_sm
        actors_lam[aid] = Lam
        est_h = _estimate_actor_height_m(X_sm, val_sm)
        actors_height[aid] = est_h
        views_counts = [sum(1 for c in mem if not quarantine_mask[c, f]) for f, mem in f_map.items()]
        per_actor_stats[aid] = {
            "coverage": round(float(np.mean(val_sm)), 4) if val_sm.size else 0.0,
            "mean_views_per_joint": round(float(np.mean(views_counts)), 2) if views_counts else 0.0,
            **sm_stat,
            "bone_cv_before": cv_b,
            "bone_cv_after": cv_a,
            "height_m": est_h,
        }
    wall_ms["S7"] = int(round((time.monotonic() - t_s7) * 1000.0))

    # Optional metric similarity scale about anchor camera if actor_height_m (float or {aid: m}) is supplied
    scale_source = "extrinsic_baseline"
    scale_factor = 1.0
    if actor_height_m is not None and actors_height:
        s_ratios = []
        if isinstance(actor_height_m, dict):
            for k_aid, h_tgt in actor_height_m.items():
                if k_aid in actors_height and actors_height[k_aid] > 0.2 and float(h_tgt) > 0.5:
                    s_ratios.append(float(h_tgt) / actors_height[k_aid])
        elif float(actor_height_m) > 0.5:
            med_h = float(np.median(list(actors_height.values())))
            if med_h > 0.2:
                s_ratios.append(float(actor_height_m) / med_h)
        if s_ratios:
            s_val = float(np.median(s_ratios))
            scale_source = "actor_height"
            scale_factor = round(s_val, 5)
            anchor_id = ba_info.get("anchor_cam", "")
            anchor_c = next((c.center_world for c in cur_cams if c.cam_id == anchor_id), cur_cams[0].center_world)
            inv_s2 = 1.0 / max(1e-6, s_val * s_val)
            for aid in actors_pts:
                actors_pts[aid] = anchor_c[None, None, :] + (actors_pts[aid] - anchor_c[None, None, :]) * s_val
                actors_lam[aid] = actors_lam[aid] * inv_s2  # Information units m^-2 scale by 1 / s^2!
                actors_height[aid] = round(actors_height[aid] * s_val, 3)
                per_actor_stats[aid]["height_m"] = actors_height[aid]
            cur_cams = [
                CameraView(
                    c.cam_id, c.K, c.R,
                    -c.R @ (anchor_c + (c.center_world - anchor_c) * s_val),
                    c.dist,
                )
                for c in cur_cams
            ]
            if abs(s_val - 1.0) > 0.10:
                warnings.append({"code": "SCALE_DEVIATION_GT_10PCT", "scale_factor": scale_factor})

    # Run SCALE_SUSPECT check AFTER optional height scaling so user-calibrated takes aren't falsely degraded
    for aid, est_h in actors_height.items():
        if n_joints >= 25 and (est_h < 1.2 or est_h > 2.2):
            warnings.append({"code": "SCALE_SUSPECT", "actor_id": aid, "height_m": est_h})

    # Stage S8: Multi-person capsule anti-interpenetration (+ light smooth + final projection so geometry matches stats!)
    t_s8 = time.monotonic()
    interpen_stats = {
        "penetrations_before": 0, "penetrations_after": 0, "penetrations_resolved": 0,
        "max_depth_cm_before": 0.0, "max_depth_cm_after": 0.0,
        "exempt_pairs": 0, "capsule_radius_backoffs": 0,
    }
    if resolve_interpenetration and len(actors_pts) >= 2:
        actors_pts, interpen_stats = resolve_multiperson_capsule_interpenetration(
            actors_pts, actors_val,
            actors_lambda=actors_lam,
            actors_height_m=actors_height,
            custom_capsules=custom_capsules,
            contact_anchors=contact_anchors,
            cameras=cur_cams,
            actor_assignments=actor_assignments,
            sigma_calib_px=sigma_calib_tight,
        )
        if interpen_stats["penetrations_resolved"] > 0:
            for aid in actors_pts:
                actors_pts[aid], actors_val[aid], _ = smooth_trajectory_block_pentadiagonal(
                    actors_pts[aid], actors_lam[aid], actors_val[aid],
                    fps=fps, preset="tight", irls_iters=1,
                )
            # Final light capsule re-projection + bone polish so returned geometry matches interpen_stats!
            actors_pts, interpen_post = resolve_multiperson_capsule_interpenetration(
                actors_pts, actors_val,
                actors_lambda=actors_lam,
                actors_height_m=actors_height,
                custom_capsules=custom_capsules,
                contact_anchors=contact_anchors,
                cameras=cur_cams,
                actor_assignments=actor_assignments,
                sigma_calib_px=sigma_calib_tight,
                iterations=3,
            )
            interpen_stats["penetrations_after"] = interpen_post["penetrations_after"]
            interpen_stats["max_depth_cm_after"] = interpen_post["max_depth_cm_after"]
            interpen_stats["penetrations_resolved"] = max(0, interpen_stats["penetrations_before"] - interpen_post["penetrations_after"])
    wall_ms["S8"] = int(round((time.monotonic() - t_s8) * 1000.0))
    wall_ms["total"] = int(round((time.monotonic() - t_all) * 1000.0))

    # Final reprojection summary
    reproj_after, inl_after = _compute_reproj_summary(
        cur_cams, actor_assignments, actors_pts, actors_val,
        quarantine_mask=quarantine_mask, sigma_calib_px=sigma_calib_tight,
    )

    max_deg = max((d["deg"] for d in ex_deltas.values()), default=0.0)
    max_cm = max((d["cm"] for d in ex_deltas.values()), default=0.0)
    used_cams = sum(1 for c in range(n_cams) if not bool(np.all(quarantine_mask[c])))

    status = "ok"
    if not actors_pts:
        status = "failed"
    elif quarantined_records or warnings or not ba_info.get("converged", True):
        status = "degraded"

    receipt = {
        "status": status,
        "determinism": {
            "seed": int(seed),
            "input_hash": _input_hash_digest(init_cameras, per_frame_dets, n_frames, total_det_count, seed),
            "numpy": np.__version__,
        },
        "cameras": {
            "total": n_cams,
            "used": used_cams,
            "anchor_cam": ba_info.get("anchor_cam", cur_cams[0].cam_id if cur_cams else ""),
            "scale_cam": ba_info.get("scale_cam", cur_cams[1].cam_id if n_cams > 1 else ""),
            "scale_source": scale_source,
            "scale_factor": scale_factor,
            "quarantined_cameras": quarantined_records,
            "sync_offsets": sync_offsets,
            "extrinsic_delta": ex_deltas,
            "extrinsic_sigma": ba_info.get("extrinsic_sigma") or {},
            "max_extrinsic_delta_deg": round(max_deg, 3),
            "max_extrinsic_delta_cm": round(max_cm, 3),
        },
        "reproj_px_before": reproj_before,
        "reproj_px_after": reproj_after,
        "inlier_ratio_after": inl_after,
        "association": {
            **assoc_stats,
            "sigma_calib_px": {"coarse": round(sigma_calib_coarse, 3), "tight": round(sigma_calib_tight, 3)},
        },
        "tto": {
            "converged": bool(ba_info.get("converged", False)),
            "termination_reason": ba_info.get("termination_reason", "ok"),
            "iterations": int(ba_info.get("iterations", 0)),
            "cost_before": float(ba_info.get("cost_before", 0.0)),
            "cost_after": float(ba_info.get("cost_after", 0.0)),
            "wall_ms": wall_ms,
            "observability_min_eig": float(ba_info.get("observability_min_eig", 0.0)),
        },
        "per_actor": per_actor_stats,
        "interpenetration": interpen_stats,
        "params": {"trust": str(trust), "smoothing": str(smoothing), "sigma_det_px": 3.0},
        "warnings": warnings,
        "_interpolated_masks": actors_interp_masks,
    }

    solved_actors = {aid: (actors_pts[aid], actors_val[aid]) for aid in sorted(actors_pts.keys())}
    return solved_actors, cur_cams, receipt
