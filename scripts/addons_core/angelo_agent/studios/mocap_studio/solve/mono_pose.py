# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy monocular video pose tracker, camera-space root solver, full-roll orientation & rigid FK clip builder.

Zero ``bpy`` dependency: runs both inside Angelo's isolated ``video_capture`` worker and in host unit tests.
Outputs standard ``angelo-motion-clip`` v1 headers/arrays (0.000% bone stretch via rigid FK on canonical
GNM/Rigify 54-joint proportions) plus facial OpenXR-68 weights, gaze, gap-fill ``BREAKDOWN`` masks, and
per-region observed ratios.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .association import linear_sum_assignment
from .filters import one_euro_positions
from .lift import MP_HAND_CHAINS, MP_POSE, mediapipe_world_to_blender
from .quat import ensure_continuity, q_from_matrix, q_normalize, q_slerp, q_to_matrix

# ---------------------------------------------------------------------------
# Canonical 54-joint Rigify/GNM humanoid hierarchy (Blender Z-up, facing -Y, meters, soles at Z=0)
# Exact bone names match GNM_TO_BLENDER_BONE and map 54/54 roles via skeleton_roles.map_roles!
# ---------------------------------------------------------------------------

_CANONICAL_SPEC: list[tuple[str, str | None, tuple[float, float, float]]] = [
    ("hips", None, (0.0, 0.0, 0.94)),
    ("spine", "hips", (0.0, 0.0, 0.11)),
    ("spine.001", "spine", (0.0, 0.0, 0.13)),
    ("spine.002", "spine.001", (0.0, 0.0, 0.14)),
    ("neck", "spine.002", (0.0, 0.0, 0.12)),
    ("head", "neck", (0.0, 0.0, 0.10)),
    ("eye.L", "head", (0.032, -0.080, 0.068)),
    ("eye.R", "head", (-0.032, -0.080, 0.068)),
    # Arms (A-pose ~30 deg downward slope, +X left, -X right)
    ("shoulder.L", "spine.002", (0.055, 0.0, 0.085)),
    ("upper_arm.L", "shoulder.L", (0.125, 0.0, 0.015)),
    ("forearm.L", "upper_arm.L", (0.242, 0.0, -0.140)),
    ("hand.L", "forearm.L", (0.216, 0.0, -0.125)),
    ("shoulder.R", "spine.002", (-0.055, 0.0, 0.085)),
    ("upper_arm.R", "shoulder.R", (-0.125, 0.0, 0.015)),
    ("forearm.R", "upper_arm.R", (-0.242, 0.0, -0.140)),
    ("hand.R", "forearm.R", (-0.216, 0.0, -0.125)),
    # Legs (vertical downward, feet forward -Y)
    ("thigh.L", "hips", (0.095, 0.0, -0.045)),
    ("shin.L", "thigh.L", (0.0, 0.0, -0.425)),
    ("foot.L", "shin.L", (0.0, 0.0, -0.405)),
    ("toe.L", "foot.L", (0.0, -0.135, -0.065)),
    ("thigh.R", "hips", (-0.095, 0.0, -0.045)),
    ("shin.R", "thigh.R", (0.0, 0.0, -0.425)),
    ("foot.R", "shin.R", (0.0, 0.0, -0.405)),
    ("toe.R", "foot.R", (0.0, -0.135, -0.065)),
]

# Add 30 canonical finger bones (15 left + 15 right, VRM 1.0 thumb Metacarpal/Proximal/Distal)
for _side_sign, _sfx in ((1.0, "L"), (-1.0, "R")):
    _hand = f"hand.{_sfx}"
    # Finger rest direction along A-pose arm vector (+-0.866, 0, -0.5)
    _ax, _az = _side_sign * 0.8660254, -0.5
    _fspecs = [
        ("thumb", (0.032 * _ax, -0.032, 0.032 * _az), (0.030 * _ax, -0.018, 0.030 * _az), (0.025 * _ax, -0.010, 0.025 * _az)),
        ("f_index", (0.075 * _ax, -0.025, 0.075 * _az), (0.036 * _ax, 0.0, 0.036 * _az), (0.024 * _ax, 0.0, 0.024 * _az)),
        ("f_middle", (0.080 * _ax, -0.005, 0.080 * _az), (0.040 * _ax, 0.0, 0.040 * _az), (0.026 * _ax, 0.0, 0.026 * _az)),
        ("f_ring", (0.075 * _ax, 0.015, 0.075 * _az), (0.036 * _ax, 0.0, 0.036 * _az), (0.024 * _ax, 0.0, 0.024 * _az)),
        ("f_pinky", (0.068 * _ax, 0.032, 0.068 * _az), (0.028 * _ax, 0.0, 0.028 * _az), (0.020 * _ax, 0.0, 0.020 * _az)),
    ]
    for _fname, _o1, _o2, _o3 in _fspecs:
        _CANONICAL_SPEC.append((f"{_fname}.01.{_sfx}", _hand, _o1))
        _CANONICAL_SPEC.append((f"{_fname}.02.{_sfx}", f"{_fname}.01.{_sfx}", _o2))
        _CANONICAL_SPEC.append((f"{_fname}.03.{_sfx}", f"{_fname}.02.{_sfx}", _o3))

CANONICAL_JOINTS: list[str] = [row[0] for row in _CANONICAL_SPEC]
_NAME_TO_IDX: dict[str, int] = {nm: i for i, nm in enumerate(CANONICAL_JOINTS)}
CANONICAL_PARENTS: list[int] = [-1 if row[1] is None else _NAME_TO_IDX[row[1]] for row in _CANONICAL_SPEC]
CANONICAL_REST_OFFSETS: np.ndarray = np.array([row[2] for row in _CANONICAL_SPEC], dtype=np.float64)
CANONICAL_REST_HEIGHT_M: float = 1.7083  # Matches Google GNM Body v4.0 template height!

# Exact rest bone directions in Blender Z-up for each joint (matches _CANONICAL_SPEC)
def _compute_canonical_rest_dirs() -> dict[str, np.ndarray]:
    dirs: dict[str, np.ndarray] = {}
    children: dict[int, list[int]] = {i: [] for i in range(len(CANONICAL_JOINTS))}
    for j, p in enumerate(CANONICAL_PARENTS):
        if p >= 0:
            children[p].append(j)
    for i, nm in enumerate(CANONICAL_JOINTS):
        ch = children[i]
        if nm in ("eye.L", "eye.R", "toe.L", "toe.R"):
            v = np.array((0.0, -1.0, 0.0), dtype=np.float64)
        elif nm == "head":
            v = np.array((0.0, 0.0, 1.0), dtype=np.float64)
        elif nm == "hips":
            v = np.array((0.0, 0.0, 1.0), dtype=np.float64)
        elif nm in ("hand.L", "hand.R"):
            s = 1.0 if nm.endswith(".L") else -1.0
            v = np.array((s * 0.8660254, 0.0, -0.5), dtype=np.float64)
        elif ch:
            v = np.mean([CANONICAL_REST_OFFSETS[c] for c in ch], axis=0)
        else:
            v = CANONICAL_REST_OFFSETS[i].copy()
        n = float(np.linalg.norm(v))
        dirs[nm] = (v / n) if n > 1e-9 else np.array((0.0, 0.0, 1.0), dtype=np.float64)
    return dirs


CANONICAL_REST_DIRS: dict[str, np.ndarray] = _compute_canonical_rest_dirs()


# ---------------------------------------------------------------------------
# 1. Image-space multi-actor tracking (IoU + torso color hist + limb ratio)
# ---------------------------------------------------------------------------

def pose_bbox_from_image_landmarks(pose_img_33: np.ndarray, vis_33: np.ndarray | None = None) -> np.ndarray:
    """Compute normalized ``[x1, y1, x2, y2]`` bbox from 2D image pose landmarks ``(33, >=2)``."""
    pts = np.asarray(pose_img_33, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 25 or pts.shape[1] < 2:
        return np.array((0.0, 0.0, 0.0, 0.0), dtype=np.float64)
    mask = np.all(np.isfinite(pts[:, :2]), axis=-1)
    if vis_33 is not None:
        v = np.asarray(vis_33, dtype=np.float64)
        if len(v) == len(pts):
            m_vis = mask & (v >= 0.25)
            if np.count_nonzero(m_vis) >= 4:
                mask = m_vis
    if not np.any(mask):
        return np.array((0.0, 0.0, 0.0, 0.0), dtype=np.float64)
    xy = pts[mask, :2]
    x1, y1 = float(xy[:, 0].min()), float(xy[:, 1].min())
    x2, y2 = float(xy[:, 0].max()), float(xy[:, 1].max())
    pad_x = max(0.02, 0.06 * (x2 - x1))
    pad_y = max(0.02, 0.06 * (y2 - y1))
    return np.array((x1 - pad_x, y1 - pad_y, x2 + pad_x, y2 + pad_y), dtype=np.float64)


def bbox_iou(a: np.ndarray, b: np.ndarray) -> float:
    ax1, ay1, ax2, ay2 = float(a[0]), float(a[1]), float(a[2]), float(a[3])
    bx1, by1, bx2, by2 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = area_a + area_b - inter
    return float(inter / denom) if denom > 1e-12 else 0.0


def compute_torso_histogram(rgb_frame: np.ndarray | None, pose_img_33: np.ndarray, bins: int = 8) -> np.ndarray:
    """Compute L1-normalized 3*bins RGB color histogram inside the torso quad (shoulders + hips)."""
    dim = bins * 3
    if rgb_frame is None or rgb_frame.ndim != 3 or rgb_frame.shape[2] < 3:
        return np.full(dim, 1.0 / dim, dtype=np.float64)
    pts = np.asarray(pose_img_33, dtype=np.float64)
    if pts.shape[0] < 25:
        return np.full(dim, 1.0 / dim, dtype=np.float64)
    h_img, w_img = int(rgb_frame.shape[0]), int(rgb_frame.shape[1])
    torso_ids = (11, 12, 23, 24)
    xy = pts[list(torso_ids), :2]
    if not np.all(np.isfinite(xy)):
        return np.full(dim, 1.0 / dim, dtype=np.float64)
    xs = np.clip(np.round(xy[:, 0] * w_img).astype(np.int32), 0, max(0, w_img - 1))
    ys = np.clip(np.round(xy[:, 1] * h_img).astype(np.int32), 0, max(0, h_img - 1))
    x1, x2 = int(xs.min()), int(xs.max())
    y1, y2 = int(ys.min()), int(ys.max())
    if x2 <= x1 + 2 or y2 <= y1 + 2:
        return np.full(dim, 1.0 / dim, dtype=np.float64)
    crop = rgb_frame[y1:y2, x1:x2, :3]
    hist_parts = []
    for ch in range(3):
        h_ch, _ = np.histogram(crop[:, :, ch], bins=bins, range=(0, 256))
        hist_parts.append(h_ch.astype(np.float64))
    h_vec = np.concatenate(hist_parts)
    s = float(h_vec.sum())
    return (h_vec / s) if s > 1e-9 else np.full(dim, 1.0 / dim, dtype=np.float64)


def compute_limb_ratios(pose_img_33: np.ndarray, vis_33: np.ndarray | None = None) -> np.ndarray:
    """Compute scale-invariant 4-vector ``[shoulder_w/torso, upper_arm/torso, thigh/torso, hip_w/torso]``."""
    pts = np.asarray(pose_img_33, dtype=np.float64)
    if pts.shape[0] < 29 or not np.all(np.isfinite(pts[[11, 12, 23, 24], :2])):
        return np.array((0.65, 0.55, 0.80, 0.45), dtype=np.float64)
    sh_mid = 0.5 * (pts[11, :2] + pts[12, :2])
    hp_mid = 0.5 * (pts[23, :2] + pts[24, :2])
    torso = max(1e-4, float(np.linalg.norm(sh_mid - hp_mid)))
    sh_w = float(np.linalg.norm(pts[11, :2] - pts[12, :2])) / torso
    hp_w = float(np.linalg.norm(pts[23, :2] - pts[24, :2])) / torso
    ua = 0.5 * (
        float(np.linalg.norm(pts[11, :2] - pts[13, :2])) + float(np.linalg.norm(pts[12, :2] - pts[14, :2]))
    ) / torso
    th = 0.5 * (
        float(np.linalg.norm(pts[23, :2] - pts[25, :2])) + float(np.linalg.norm(pts[24, :2] - pts[26, :2]))
    ) / torso
    return np.clip(np.array((sh_w, ua, th, hp_w), dtype=np.float64), 0.05, 3.0)


def _hist_dist(h1: np.ndarray | None, h2: np.ndarray | None) -> float:
    if h1 is None or h2 is None or len(h1) != len(h2) or len(h1) == 0:
        return 0.0
    # Normalized L1 histogram distance in [0, 1]
    return float(0.5 * np.sum(np.abs(h1 - h2)))


def _ratio_dist(r1: np.ndarray | None, r2: np.ndarray | None) -> float:
    if r1 is None or r2 is None or len(r1) != len(r2) or len(r1) == 0:
        return 0.0
    return float(np.mean(np.abs(r1 - r2)))


def track_actors_image_space(
    frames_detections: list[list[dict[str, Any]]],
    *,
    fps: float = 30.0,
    max_actors: int = 2,
    max_gap_s: float = 1.0,
    reentry_hist_max: float = 0.35,
    reentry_ratio_max: float = 0.25,
) -> dict[int, list[tuple[int, dict[str, Any]]]]:
    """Track multiple people in image space with Hungarian assignment + appearance & ratio re-entry gate.

    Cost = ``(1 - IoU) + 0.5 * torso_hist_dist + 0.3 * limb_ratio_dist``.
    A track expires after ``max_gap_s`` (default 1.0 s). A person entering after expiry or far from
    an active track must pass both color-histogram and limb-ratio gates to re-attach, else starts a
    new track ID so a different person never inherits an expired actor's track.
    """
    max_gap_frames = max(1, int(round(max_gap_s * max(1.0, float(fps)))))
    next_tid = 0
    # Active & recently-expired tracks
    active: dict[int, dict[str, Any]] = {}
    tracks: dict[int, list[tuple[int, dict[str, Any]]]] = {}

    for fi, raw_dets in enumerate(frames_detections):
        # Retire tracks missing for > max_gap_frames
        for tid in list(active.keys()):
            if fi - active[tid]["last_frame"] > max_gap_frames:
                del active[tid]

        dets = []
        for d in raw_dets or ():
            img_lm = np.asarray(d["pose_img_33"], dtype=np.float64)
            vis = np.asarray(d["vis_33"], dtype=np.float64) if d.get("vis_33") is not None else None
            bb = np.asarray(d["bbox"], dtype=np.float64) if d.get("bbox") is not None else pose_bbox_from_image_landmarks(img_lm, vis)
            hist = np.asarray(d["torso_hist"], dtype=np.float64) if d.get("torso_hist") is not None else None
            ratios = np.asarray(d["limb_ratios"], dtype=np.float64) if d.get("limb_ratios") is not None else compute_limb_ratios(img_lm, vis)
            dets.append({**d, "_bbox": bb, "_hist": hist, "_ratios": ratios})

        if not dets:
            continue

        tids = sorted(active.keys())
        used_dets: set[int] = set()
        if tids:
            cost = np.full((len(tids), len(dets)), 1e6, dtype=np.float64)
            for ti, tid in enumerate(tids):
                tr = active[tid]
                gap = fi - tr["last_frame"]
                for di, det in enumerate(dets):
                    iou = bbox_iou(tr["bbox"], det["_bbox"])
                    hd = _hist_dist(tr["hist"], det["_hist"])
                    rd = _ratio_dist(tr["ratios"], det["_ratios"])
                    # Enforce appearance/ratio gate whenever gap > 1 frame or IoU is tiny
                    if (gap > 2 or iou < 0.05) and (hd > reentry_hist_max or rd > reentry_ratio_max):
                        continue
                    c = (1.0 - iou) + 0.5 * hd + 0.3 * rd
                    if c <= 1.25:
                        cost[ti, di] = c
            rows, cols = linear_sum_assignment(cost)
            for r, c in zip(rows.tolist(), cols.tolist()):
                if cost[r, c] < 1e5:
                    tid = tids[r]
                    det = dets[c]
                    used_dets.add(c)
                    tracks[tid].append((fi, det))
                    tr = active[tid]
                    tr["last_frame"] = fi
                    tr["bbox"] = det["_bbox"]
                    if det["_hist"] is not None:
                        tr["hist"] = det["_hist"] if tr["hist"] is None else (0.85 * tr["hist"] + 0.15 * det["_hist"])
                    if det["_ratios"] is not None:
                        tr["ratios"] = det["_ratios"] if tr["ratios"] is None else (0.85 * tr["ratios"] + 0.15 * det["_ratios"])

        for di, det in enumerate(dets):
            if di in used_dets:
                continue
            tid = next_tid
            next_tid += 1
            active[tid] = {
                "last_frame": fi,
                "bbox": det["_bbox"],
                "hist": det["_hist"],
                "ratios": det["_ratios"],
            }
            tracks[tid] = [(fi, det)]

    # Re-link tracks broken by temporary occlusions (up to 2.5 s) using non-overlapping spans + appearance/ratios
    relink_max_gap = max(max_gap_frames, int(round(2.5 * float(fps))))
    if len(tracks) > 1:
        def _track_summary(samps):
            hists = [d["_hist"] for _, d in samps if d.get("_hist") is not None]
            rats = [d["_ratios"] for _, d in samps if d.get("_ratios") is not None]
            return {
                "start": samps[0][0],
                "end": samps[-1][0],
                "start_bb": samps[0][1]["_bbox"],
                "end_bb": samps[-1][1]["_bbox"],
                "hist": np.mean(hists, axis=0) if hists else None,
                "ratios": np.mean(rats, axis=0) if rats else None,
            }

        ordered_tids = sorted(tracks.keys(), key=lambda t: (tracks[t][0][0], t))
        merged_tracks: dict[int, list[tuple[int, dict[str, Any]]]] = {}
        merged_meta: dict[int, dict[str, Any]] = {}
        for tid in ordered_tids:
            samps = tracks[tid]
            if not samps:
                continue
            cur = _track_summary(samps)
            best_host = None
            best_score = 1e9
            for h_tid, h_meta in merged_meta.items():
                gap = cur["start"] - h_meta["end"]
                if gap <= 0 or gap > relink_max_gap:
                    continue
                hd = _hist_dist(h_meta["hist"], cur["hist"])
                rd = _ratio_dist(h_meta["ratios"], cur["ratios"])
                if hd > reentry_hist_max or rd > reentry_ratio_max:
                    continue
                dx = abs(0.5 * (cur["start_bb"][0] + cur["start_bb"][2]) - 0.5 * (h_meta["end_bb"][0] + h_meta["end_bb"][2]))
                if dx > 0.65:
                    continue
                score = 0.5 * hd + 0.3 * rd + 0.25 * dx + 0.002 * gap
                if score < best_score:
                    best_score = score
                    best_host = h_tid
            if best_host is not None:
                merged_tracks[best_host].extend(samps)
                merged_meta[best_host] = _track_summary(merged_tracks[best_host])
            else:
                merged_tracks[tid] = list(samps)
                merged_meta[tid] = cur
        tracks = merged_tracks

    # Drop short phantom/ghost tracks when the clip has enough frames; keep longest track if all are short
    n_total_frames = len(frames_detections)
    min_track_len = max(2, min(12, int(round(0.25 * float(fps))))) if n_total_frames >= 10 else 1
    kept = [kv for kv in tracks.items() if len(kv[1]) >= min_track_len]
    if not kept:
        kept = list(tracks.items())

    # Rank actors by observed frame count descending (actor 0 = primary dancer, never a 1-frame ghost!)
    ranked = sorted(
        kept,
        key=lambda kv: (-len(kv[1]), float(kv[1][0][1]["_bbox"][0]), kv[0]),
    )[: max(1, int(max_actors))]
    return {new_i: samples for new_i, (_old_tid, samples) in enumerate(ranked)}


# ---------------------------------------------------------------------------
# 2. Camera-space root solver (WLS + 2 Gauss-Newton steps + floor leveling)
# ---------------------------------------------------------------------------

def solve_camera_space_root(
    pose_world_33: np.ndarray,
    pose_img_33: np.ndarray,
    *,
    width: int = 1280,
    height: int = 720,
    vis_33: np.ndarray | None = None,
    fps: float = 30.0,
    actor_height_m: float | None = None,
    focal_px: float | None = None,
    root_motion: str = "KEEP",
    background_motion_px: float = 0.0,
    already_blender_space: bool = False,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Solve per-frame metric root translation in Blender Z-up from hip-centered 3D + 2D image landmarks.

    Solves ``f*(X_i + t)_xy / (Z_i + t_z) + c = u_i`` via weighted linear least squares followed by
    two Gauss-Newton refinement steps, smooths depth harder than lateral motion, levels planted-foot
    floor height, and scales to ``actor_height_m`` when supplied.
    """
    pw = np.asarray(pose_world_33, dtype=np.float64)
    pi = np.asarray(pose_img_33, dtype=np.float64)
    n_f = int(pw.shape[0])
    w_px = float(max(16, int(width)))
    h_px = float(max(16, int(height)))
    f = float(focal_px) if (focal_px is not None and focal_px > 1.0) else (math.hypot(w_px, h_px) / (2.0 * math.tan(math.radians(30.0))))
    cx, cy = 0.5 * w_px, 0.5 * h_px

    vis = np.ones((n_f, 33), dtype=np.float64) if vis_33 is None else np.clip(np.asarray(vis_33, dtype=np.float64), 0.0, 1.0)
    # Core high-stability body landmarks (shoulders, elbows, wrists, hips, knees, ankles, nose)
    core_ids = np.array([0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32], dtype=np.int32)

    t_cam = np.zeros((n_f, 3), dtype=np.float64)
    valid_t = np.zeros(n_f, dtype=bool)
    last_t = np.array((0.0, 0.0, 3.0), dtype=np.float64)

    for fi in range(n_f):
        X = pw[fi, core_ids, :3]
        uv_norm = pi[fi, core_ids, :2]
        w = vis[fi, core_ids]
        ok = np.all(np.isfinite(X), axis=-1) & np.all(np.isfinite(uv_norm), axis=-1) & (w >= 0.2)
        if np.count_nonzero(ok) < 4:
            t_cam[fi] = last_t
            continue
        Xk = X[ok]
        u = uv_norm[ok, 0] * w_px - cx
        v = uv_norm[ok, 1] * h_px - cy
        wk = np.sqrt(np.maximum(0.05, w[ok]))
        m = len(Xk)

        # Linear WLS:
        #   -f * tx + 0 * ty + u_i * tz = f * X_i - u_i * Z_i
        #    0 * tx - f * ty + v_i * tz = f * Y_i - v_i * Z_i
        A = np.zeros((2 * m, 3), dtype=np.float64)
        b = np.zeros(2 * m, dtype=np.float64)
        A[0::2, 0] = -f * wk
        A[0::2, 2] = u * wk
        b[0::2] = (f * Xk[:, 0] - u * Xk[:, 2]) * wk
        A[1::2, 1] = -f * wk
        A[1::2, 2] = v * wk
        b[1::2] = (f * Xk[:, 1] - v * Xk[:, 2]) * wk

        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
        tx, ty, tz = float(sol[0]), float(sol[1]), float(max(0.45, min(25.0, sol[2])))

        # Two Gauss-Newton steps directly on 2D pixel reprojection error
        for _ in range(2):
            zp = np.maximum(0.25, Xk[:, 2] + tz)
            inv_z = 1.0 / zp
            px_pred = f * (Xk[:, 0] + tx) * inv_z
            py_pred = f * (Xk[:, 1] + ty) * inv_z
            rx = (px_pred - u) * wk
            ry = (py_pred - v) * wk
            r = np.empty(2 * m, dtype=np.float64)
            r[0::2] = rx
            r[1::2] = ry

            J = np.zeros((2 * m, 3), dtype=np.float64)
            J[0::2, 0] = f * inv_z * wk
            J[0::2, 2] = -px_pred * inv_z * wk
            J[1::2, 1] = f * inv_z * wk
            J[1::2, 2] = -py_pred * inv_z * wk
            H = J.T @ J + 1e-4 * np.eye(3)
            g = J.T @ r
            try:
                step = np.linalg.solve(H, -g)
            except np.linalg.LinAlgError:
                break
            tx += float(np.clip(step[0], -1.0, 1.0))
            ty += float(np.clip(step[1], -1.0, 1.0))
            tz = float(max(0.45, min(25.0, tz + float(np.clip(step[2], -1.5, 1.5)))))

        t_cam[fi] = (tx, ty, tz)
        last_t = t_cam[fi].copy()
        valid_t[fi] = True

    # Back-fill leading invalid frames
    if np.any(valid_t):
        first_v = int(np.flatnonzero(valid_t)[0])
        if first_v > 0:
            t_cam[:first_v] = t_cam[first_v]

    # Measure raw skeleton height (nose-to-heel + 0.14m crown offset) for metric scale
    pw_bl = pw if already_blender_space else mediapipe_world_to_blender(pw)
    heights = []
    for fi in range(n_f):
        if np.all(np.isfinite(pw_bl[fi, [0, 27, 28, 29, 30]])):
            foot_z = min(float(pw_bl[fi, 27, 2]), float(pw_bl[fi, 28, 2]), float(pw_bl[fi, 29, 2]), float(pw_bl[fi, 30, 2]))
            heights.append(float(pw_bl[fi, 0, 2]) - foot_z + 0.14)
    measured_h = float(np.median(heights)) if heights else CANONICAL_REST_HEIGHT_M
    measured_h = max(0.8, min(2.4, measured_h))
    height_estimated = actor_height_m is None
    target_h = float(actor_height_m) if actor_height_m is not None else measured_h
    scale = target_h / max(0.5, measured_h)

    # Convert camera-space translation -> Blender RH Z-up: (X_bl=+tx, Y_bl=+tz, Z_bl=-ty)
    root_bl = np.empty((n_f, 3), dtype=np.float64)
    root_bl[:, 0] = t_cam[:, 0] * scale
    root_bl[:, 1] = t_cam[:, 2] * scale
    root_bl[:, 2] = -t_cam[:, 1] * scale

    # Center horizontal start near origin (frame 0 at XY=0)
    if n_f > 0:
        root_bl[:, 0] -= root_bl[0, 0]
        root_bl[:, 1] -= root_bl[0, 1]

    # Smooth depth (Y) harder than lateral X and vertical Z
    if n_f >= 4:
        xy_smooth = one_euro_positions(root_bl[:, [0, 2, 2]], fps=fps, min_cutoff_hz=1.6, beta=0.35)
        depth_smooth = one_euro_positions(root_bl[:, [1, 1, 1]], fps=fps, min_cutoff_hz=0.7, beta=0.12)
        root_bl[:, 0] = xy_smooth[:, 0]
        root_bl[:, 1] = depth_smooth[:, 0]
        root_bl[:, 2] = xy_smooth[:, 1]

    # Ground root height using planted-foot world Z relative to hips (Z=0 floor)
    hip_heights = []
    for fi in range(n_f):
        if np.all(np.isfinite(pw_bl[fi, [23, 24, 27, 28, 31, 32]])):
            hips_z = 0.5 * (float(pw_bl[fi, 23, 2]) + float(pw_bl[fi, 24, 2]))
            foot_z = min(float(pw_bl[fi, 27, 2]), float(pw_bl[fi, 28, 2]), float(pw_bl[fi, 31, 2]), float(pw_bl[fi, 32, 2]))
            hip_heights.append((hips_z - foot_z) * scale)
    rest_hip_z = float(np.percentile(hip_heights, 85)) if hip_heights else (0.55 * target_h)
    # Level floor drift on vertical root using lowest 10th-percentile foot contact level
    foot_world_z = []
    for fi in range(n_f):
        if np.all(np.isfinite(pw_bl[fi, [23, 24, 27, 28]])):
            hips_local_z = 0.5 * (float(pw_bl[fi, 23, 2]) + float(pw_bl[fi, 24, 2]))
            min_f_local_z = min(float(pw_bl[fi, 27, 2]), float(pw_bl[fi, 28, 2]))
            foot_world_z.append(root_bl[fi, 2] + (min_f_local_z - hips_local_z) * scale)
    if foot_world_z:
        z_floor_off = float(np.percentile(foot_world_z, 8))
        root_bl[:, 2] -= z_floor_off
    else:
        root_bl[:, 2] = rest_hip_z

    warnings: list[str] = []
    effective_root_motion = str(root_motion or "KEEP").upper()
    bg_thresh = max(1.5, 0.002 * min(w_px, h_px))
    if float(background_motion_px) > bg_thresh and effective_root_motion != "IN_PLACE":
        effective_root_motion = "IN_PLACE"
        warnings.append("CAMERA_MOTION_DETECTED")
    if effective_root_motion == "IN_PLACE" and n_f > 0:
        root_bl[:, 0] = 0.0
        root_bl[:, 1] = 0.0

    meta = {
        "focal_px": round(f, 2),
        "scale": round(scale, 4),
        "measured_height_m": round(measured_h, 3),
        "target_height_m": round(target_h, 3),
        "height_estimated": bool(height_estimated),
        "root_motion": effective_root_motion,
        "warnings": warnings,
    }
    return root_bl, meta


# ---------------------------------------------------------------------------
# 3. Full bone orientation solver (hinge-plane limb roll, palm basis, head/neck/shoulders/toes)
# ---------------------------------------------------------------------------

def _norm(v: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return (v / n) if n > 1e-8 else fallback.copy()


def _orthonormal_from_yz(y_dir: np.ndarray, z_hint: np.ndarray) -> np.ndarray:
    """Build right-handed 3x3 rotation matrix whose +Y column is ``y_dir`` and +Z aligns toward ``z_hint``."""
    y = _norm(y_dir, np.array((0.0, 1.0, 0.0), dtype=np.float64))
    z = z_hint - float(np.dot(z_hint, y)) * y
    if float(np.linalg.norm(z)) < 1e-6:
        fb = np.array((0.0, 0.0, 1.0)) if abs(y[2]) < 0.9 else np.array((1.0, 0.0, 0.0))
        z = fb - float(np.dot(fb, y)) * y
    z = _norm(z, np.array((0.0, 0.0, 1.0), dtype=np.float64))
    x = np.cross(y, z)
    return np.column_stack((x, y, z))


def _rot_between_frames(rest_basis: np.ndarray, cur_basis: np.ndarray) -> np.ndarray:
    """Exact world rotation delta taking rest basis ``B_rest`` to animated basis ``B_cur``: ``R = B_cur @ B_rest^T``."""
    return cur_basis @ rest_basis.T


def _min_arc_matrix(v_from: np.ndarray, v_to: np.ndarray) -> np.ndarray:
    a = _norm(v_from, np.array((0.0, 0.0, 1.0)))
    b = _norm(v_to, np.array((0.0, 0.0, 1.0)))
    c = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if c > 1.0 - 1e-8:
        return np.eye(3, dtype=np.float64)
    if c < -1.0 + 1e-8:
        ortho = np.array((1.0, 0.0, 0.0)) if abs(a[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
        axis = _norm(np.cross(a, ortho), np.array((0.0, 0.0, 1.0)))
        return 2.0 * np.outer(axis, axis) - np.eye(3, dtype=np.float64)
    v = np.cross(a, b)
    K = np.array(((0.0, -v[2], v[1]), (v[2], 0.0, -v[0]), (-v[1], v[0], 0.0)), dtype=np.float64)
    return np.eye(3, dtype=np.float64) + K + (K @ K) * (1.0 / (1.0 + c))


def _axis_angle_rot(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    a = _norm(axis, np.array((0.0, 0.0, 1.0)))
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    K = np.array(((0.0, -a[2], a[1]), (a[2], 0.0, -a[0]), (-a[1], a[0], 0.0)), dtype=np.float64)
    return np.eye(3, dtype=np.float64) + s * K + (1.0 - c) * (K @ K)


def fill_rotation_gaps(
    rots: np.ndarray,
    observed: np.ndarray,
    *,
    fps: float = 30.0,
    parents: list[int] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Fill missing frames per joint in **parent-relative** space (unseen children follow their parent cleanly):

    - Completely unseen child joint: inherits parent world rotation ``R[:, parent]`` (0 deg drift during turns!).
    - ``<= 0.25 s``: SLERP interpolation across the gap in parent-relative space (marked ``BREAKDOWN``).
    - ``<= 1.0 s``: hold last observed parent-relative pose, then smooth cosine ease over ``0.3 s`` to rest (``BREAKDOWN``).
    - ``> 1.0 s``: smooth ease over ``0.3 s`` at boundaries, parent-relative rest pose inside (``BREAKDOWN``).
    """
    R = np.asarray(rots, dtype=np.float64).copy()
    obs = np.asarray(observed, dtype=bool)
    n_f, n_j = R.shape[0], R.shape[1]
    breakdown = np.zeros((n_f, n_j), dtype=bool)
    short_max = max(1, int(round(0.25 * fps)))
    med_max = max(short_max + 1, int(round(1.0 * fps)))
    ease_len = max(1, int(round(0.3 * fps)))
    q_id = np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64)

    if parents is not None and len(parents) == n_j:
        par = [int(p) for p in parents]
    elif n_j == len(CANONICAL_PARENTS):
        par = CANONICAL_PARENTS
    else:
        par = [-1] * n_j

    def _rel_quat(frame_i: int, joint_i: int, p_idx: int) -> np.ndarray:
        if 0 <= p_idx < n_j:
            r_rel = R[frame_i, p_idx].T @ R[frame_i, joint_i]
        else:
            r_rel = R[frame_i, joint_i]
        q = q_from_matrix(r_rel)
        return -q if q[0] < 0.0 else q

    # Walk joints in parent-before-child topological order so parent R[:, p_idx] is already filled!
    for j in range(n_j):
        oj = obs[:, j]
        p_idx = par[j]
        if np.all(oj):
            continue
        if not np.any(oj):
            if 0 <= p_idx < n_j:
                R[:, j] = R[:, p_idx]
            else:
                R[:, j] = np.eye(3, dtype=np.float64)
            breakdown[:, j] = True
            continue

        # Walk contiguous unobserved spans [s, e), converting only boundary observed frames to parent-relative quats!
        t = 0
        while t < n_f:
            if oj[t]:
                t += 1
                continue
            s = t
            while t < n_f and not oj[t]:
                t += 1
            e = t
            gap = e - s
            breakdown[s:e, j] = True
            has_left = s > 0
            has_right = e < n_f
            ql = _rel_quat(s - 1, j, p_idx) if has_left else q_id
            qr = _rel_quat(e, j, p_idx) if has_right else q_id
            if has_left and has_right and float(np.dot(ql, qr)) < 0.0:
                qr = -qr

            span_q = np.empty((gap, 4), dtype=np.float64)
            if has_left and has_right and gap <= short_max:
                for k in range(gap):
                    u = float(k + 1) / float(gap + 1)
                    span_q[k] = q_slerp(ql, qr, u)
            elif gap <= med_max:
                for k in range(gap):
                    if has_left:
                        hold_end = max(0, gap - ease_len)
                        if k < hold_end:
                            span_q[k] = ql
                        else:
                            u = 0.5 * (1.0 - math.cos(math.pi * float(k - hold_end + 1) / float(max(1, gap - hold_end))))
                            target_q = qr if has_right else q_id
                            span_q[k] = q_slerp(ql, target_q, u)
                    else:
                        ramp_start = max(0, gap - ease_len)
                        if k < ramp_start:
                            span_q[k] = q_id
                        else:
                            u = 0.5 * (1.0 - math.cos(math.pi * float(k - ramp_start + 1) / float(max(1, gap - ramp_start))))
                            span_q[k] = q_slerp(q_id, qr, u)
            else:
                # Long gap (> 1.0 s): ease out from left -> parent-relative rest -> ease in to right
                ql_id = -ql if ql[0] < 0.0 else ql
                qr_id = -qr if qr[0] < 0.0 else qr
                for k in range(gap):
                    if has_left and k < ease_len:
                        u = 0.5 * (1.0 - math.cos(math.pi * float(k + 1) / float(ease_len)))
                        span_q[k] = q_slerp(ql_id, q_id, u)
                    elif has_right and (gap - 1 - k) < ease_len:
                        d_r = gap - 1 - k
                        u = 0.5 * (1.0 - math.cos(math.pi * float(ease_len - d_r) / float(ease_len)))
                        span_q[k] = q_slerp(q_id, qr_id, u)
                    else:
                        span_q[k] = q_id

            for k in range(gap):
                r_rel = q_to_matrix(q_normalize(span_q[k]))
                R[s + k, j] = (R[s + k, p_idx] @ r_rel) if (0 <= p_idx < n_j) else r_rel

    return R, breakdown


def solve_full_body_rotations(
    pose_world_33: np.ndarray,
    *,
    pose_valid: np.ndarray | None = None,
    left_hand_21: np.ndarray | None = None,
    left_hand_valid: np.ndarray | None = None,
    right_hand_21: np.ndarray | None = None,
    right_hand_valid: np.ndarray | None = None,
    head_rot_mats: np.ndarray | None = None,
    head_rot_valid: np.ndarray | None = None,
    gaze_yaw_pitch: np.ndarray | None = None,
    already_blender_space: bool = False,
    fps: float = 30.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, float]]:
    """Solve full 3x3 world rotation matrices ``[T, J, 3, 3]`` (with limb roll, palm basis, fingers, eyes).

    Returns ``(rotations_TJ33, observed_TJ, breakdown_TJ, observed_pct_dict)``.
    """
    pts = np.asarray(pose_world_33, dtype=np.float64)
    if not already_blender_space:
        pts = mediapipe_world_to_blender(pts)
    n_f = int(pts.shape[0])
    n_j = len(CANONICAL_JOINTS)

    pt_ok = np.all(np.isfinite(pts), axis=-1)
    if pose_valid is not None:
        pv = np.asarray(pose_valid, dtype=bool)
        if pv.shape == pt_ok.shape:
            pt_ok = pt_ok & pv

    R = np.broadcast_to(np.eye(3, dtype=np.float64), (n_f, n_j, 3, 3)).copy()
    obs = np.zeros((n_f, n_j), dtype=bool)

    # Precompute rest bases for hinge limbs
    rest_fwd = np.array((0.0, -1.0, 0.0), dtype=np.float64)
    rest_up = np.array((0.0, 0.0, 1.0), dtype=np.float64)
    rest_arm_l = _orthonormal_from_yz(CANONICAL_REST_DIRS["upper_arm.L"], rest_up)
    rest_arm_r = _orthonormal_from_yz(CANONICAL_REST_DIRS["upper_arm.R"], rest_up)
    rest_leg_l = _orthonormal_from_yz(CANONICAL_REST_DIRS["thigh.L"], rest_fwd)
    rest_leg_r = _orthonormal_from_yz(CANONICAL_REST_DIRS["thigh.R"], rest_fwd)

    # Temporal hinge normal memory so straight limbs hold roll instead of flipping
    last_hinge: dict[str, np.ndarray] = {
        "arm_L": rest_up.copy(),
        "arm_R": rest_up.copy(),
        "leg_L": np.array((1.0, 0.0, 0.0), dtype=np.float64),
        "leg_R": np.array((1.0, 0.0, 0.0), dtype=np.float64),
    }
    sin_bend_min = math.sin(math.radians(12.0))

    for fi in range(n_f):
        p = pts[fi]
        ok = pt_ok[fi]

        # 1. Hips & Spine / Chest (also derive upper-body torso + hips yaw from shoulders in waist-up shots!)
        hips_ok = bool(ok[23] and ok[24])
        sh_ok = bool(ok[11] and ok[12])

        def _torso_rot(x_axis, z_axis):
            z = _norm(z_axis, rest_up)
            x = x_axis - float(np.dot(x_axis, z)) * z
            x = _norm(x, np.array((1.0, 0.0, 0.0)))
            y = np.cross(z, x)
            return np.column_stack((x, y, z))

        if hips_ok and sh_ok:
            hips_c = 0.5 * (p[23] + p[24])
            sh_c = 0.5 * (p[11] + p[12])
            up_torso = _norm(sh_c - hips_c, rest_up)
            # Character left = +X (leftHip - rightHip)
            x_hips = _norm(p[23] - p[24], np.array((1.0, 0.0, 0.0)))
            x_sh = _norm(p[11] - p[12], x_hips)
            R_hips = _torso_rot(x_hips, up_torso)
            R_chest = _torso_rot(x_sh, up_torso)
            q_h = q_from_matrix(R_hips)
            q_c = q_from_matrix(R_chest)
            R[fi, _NAME_TO_IDX["hips"]] = R_hips
            R[fi, _NAME_TO_IDX["spine"]] = q_to_matrix(q_slerp(q_h, q_c, 0.33))
            R[fi, _NAME_TO_IDX["spine.001"]] = q_to_matrix(q_slerp(q_h, q_c, 0.67))
            R[fi, _NAME_TO_IDX["spine.002"]] = R_chest
            for nm in ("hips", "spine", "spine.001", "spine.002"):
                obs[fi, _NAME_TO_IDX[nm]] = True
        elif sh_ok:
            # Waist-up video (hips out of frame): derive chest orientation from shoulders and carry yaw to hips
            sh_c = 0.5 * (p[11] + p[12])
            up_sh = _norm(p[0] - sh_c, rest_up) if ok[0] else rest_up
            if float(np.dot(up_sh, rest_up)) < 0.3:
                up_sh = rest_up
            x_sh = _norm(p[11] - p[12], np.array((1.0, 0.0, 0.0)))
            R_chest = _torso_rot(x_sh, up_sh)
            # Horizontal yaw-only root so unobserved lower body turns cleanly with the torso
            x_yaw = _norm(np.array((x_sh[0], x_sh[1], 0.0), dtype=np.float64), np.array((1.0, 0.0, 0.0)))
            R_hips_yaw = _torso_rot(x_yaw, rest_up)
            q_h = q_from_matrix(R_hips_yaw)
            q_c = q_from_matrix(R_chest)
            R[fi, _NAME_TO_IDX["hips"]] = R_hips_yaw
            R[fi, _NAME_TO_IDX["spine"]] = q_to_matrix(q_slerp(q_h, q_c, 0.33))
            R[fi, _NAME_TO_IDX["spine.001"]] = q_to_matrix(q_slerp(q_h, q_c, 0.67))
            R[fi, _NAME_TO_IDX["spine.002"]] = R_chest
            obs[fi, _NAME_TO_IDX["hips"]] = True
            obs[fi, _NAME_TO_IDX["spine"]] = True
            obs[fi, _NAME_TO_IDX["spine.001"]] = True
            obs[fi, _NAME_TO_IDX["spine.002"]] = True
        else:
            R_chest = np.eye(3, dtype=np.float64)

        # 2. Head & Neck (prefer face solver R_head when observed, else ears/eyes/nose)
        R_head = None
        if head_rot_mats is not None and head_rot_valid is not None and fi < len(head_rot_valid) and bool(head_rot_valid[fi]):
            R_head = np.asarray(head_rot_mats[fi], dtype=np.float64)
        elif sh_ok and ok[0]:
            sh_c = 0.5 * (p[11] + p[12])
            if ok[7] and ok[8]:
                ear_c = 0.5 * (p[7] + p[8])
                x_h = _norm(p[7] - p[8], R_chest[:, 0])
                fwd_h = _norm(p[0] - ear_c, -R_chest[:, 1])
                z_h = _norm(np.cross(fwd_h, x_h), R_chest[:, 2])
                # Re-orthogonalize x_h against z_h so collinear nose/ear fallback stays strictly orthonormal
                x_h = _norm(x_h - float(np.dot(x_h, z_h)) * z_h, R_chest[:, 0])
                y_h = _norm(np.cross(z_h, x_h), R_chest[:, 1])
                x_h = np.cross(y_h, z_h)
                R_head = np.column_stack((x_h, y_h, z_h))
            else:
                z_h = _norm(p[0] - sh_c, rest_up)
                x_h = _norm(R_chest[:, 0] - float(np.dot(R_chest[:, 0], z_h)) * z_h, np.array((1.0, 0.0, 0.0)))
                R_head = np.column_stack((x_h, np.cross(z_h, x_h), z_h))
        if R_head is not None:
            q_c = q_from_matrix(R_chest)
            q_hd = q_from_matrix(R_head)
            R[fi, _NAME_TO_IDX["neck"]] = q_to_matrix(q_slerp(q_c, q_hd, 0.5))
            R[fi, _NAME_TO_IDX["head"]] = R_head
            obs[fi, _NAME_TO_IDX["neck"]] = True
            obs[fi, _NAME_TO_IDX["head"]] = True

        # 3. Eyes from gaze_yaw_pitch [T, 2, 2] (yaw, pitch in radians) relative to head
        if gaze_yaw_pitch is not None and fi < len(gaze_yaw_pitch) and np.all(np.isfinite(gaze_yaw_pitch[fi])):
            R_hd_cur = R[fi, _NAME_TO_IDX["head"]]
            for ei, enm in enumerate(("eye.L", "eye.R")):
                yaw = float(np.clip(gaze_yaw_pitch[fi, ei, 0], -0.65, 0.65))
                pitch = float(np.clip(gaze_yaw_pitch[fi, ei, 1], -0.55, 0.55))
                # Forward is -Y: R_z(+yaw) turns toward +X (left); R_x(-pitch) turns -Y upward toward +Z
                R_gaze = _axis_angle_rot(np.array((0.0, 0.0, 1.0)), yaw) @ _axis_angle_rot(np.array((1.0, 0.0, 0.0)), -pitch)
                R[fi, _NAME_TO_IDX[enm]] = R_hd_cur @ R_gaze
                obs[fi, _NAME_TO_IDX[enm]] = True

        # 4. Shoulders + Arms with elbow hinge-plane roll (NEVER minimal arc)
        for side, s_id, e_id, w_id, idx_id, pnk_id, sfx, rest_b in (
            ("L", 11, 13, 15, 19, 17, "L", rest_arm_l),
            ("R", 12, 14, 16, 20, 18, "R", rest_arm_r),
        ):
            if ok[s_id] and ok[e_id]:
                u_dir = _norm(p[e_id] - p[s_id], CANONICAL_REST_DIRS[f"upper_arm.{sfx}"])
                # Subtle shoulder follow (25% toward upper-arm deviation from chest)
                if sh_ok:
                    rest_u_w = R_chest @ CANONICAL_REST_DIRS[f"upper_arm.{sfx}"]
                    q_sh = q_slerp(np.array((1.0, 0.0, 0.0, 0.0)), q_from_matrix(_min_arc_matrix(rest_u_w, u_dir)), 0.25)
                    R[fi, _NAME_TO_IDX[f"shoulder.{sfx}"]] = q_to_matrix(q_sh) @ R_chest
                    obs[fi, _NAME_TO_IDX[f"shoulder.{sfx}"]] = True

                hinge_key = f"arm_{sfx}"
                if ok[w_id]:
                    l_dir = _norm(p[w_id] - p[e_id], u_dir)
                    # Anatomical elbow bends forward (-Y): cross(l_dir, u_dir) points +Z for L, cross(u_dir, l_dir) for R
                    raw_n = np.cross(l_dir, u_dir) if side == "L" else np.cross(u_dir, l_dir)
                    sin_ang = float(np.linalg.norm(raw_n))
                    if sin_ang >= sin_bend_min:
                        n_hinge = raw_n / sin_ang
                        if float(np.dot(n_hinge, last_hinge[hinge_key])) < -0.5:
                            n_hinge = -n_hinge
                        last_hinge[hinge_key] = n_hinge
                    else:
                        n_hinge = last_hinge[hinge_key]
                    cur_u = _orthonormal_from_yz(u_dir, n_hinge)
                    cur_l = _orthonormal_from_yz(l_dir, n_hinge)
                    R[fi, _NAME_TO_IDX[f"upper_arm.{sfx}"]] = _rot_between_frames(rest_b, cur_u)
                    R[fi, _NAME_TO_IDX[f"forearm.{sfx}"]] = _rot_between_frames(rest_b, cur_l)
                    obs[fi, _NAME_TO_IDX[f"upper_arm.{sfx}"]] = True
                    obs[fi, _NAME_TO_IDX[f"forearm.{sfx}"]] = True

                    # Pose-level palm fallback when hand landmarks aren't available
                    if ok[idx_id] and ok[pnk_id]:
                        palm_mid = 0.5 * (p[idx_id] + p[pnk_id])
                        h_dir = _norm(palm_mid - p[w_id], l_dir)
                        across = _norm(p[idx_id] - p[pnk_id], n_hinge)
                        # Back-of-hand normal points +Z in palm-down T-pose (across=-Y, h_dir=+X for L / -X for R)
                        palm_n = np.cross(across, h_dir) if side == "L" else np.cross(h_dir, across)
                        cur_h = _orthonormal_from_yz(h_dir, palm_n if float(np.linalg.norm(palm_n)) > 1e-4 else n_hinge)
                        R[fi, _NAME_TO_IDX[f"hand.{sfx}"]] = _rot_between_frames(rest_b, cur_h)
                        obs[fi, _NAME_TO_IDX[f"hand.{sfx}"]] = True
                else:
                    cur_u = _orthonormal_from_yz(u_dir, last_hinge[hinge_key])
                    R[fi, _NAME_TO_IDX[f"upper_arm.{sfx}"]] = _rot_between_frames(rest_b, cur_u)
                    obs[fi, _NAME_TO_IDX[f"upper_arm.{sfx}"]] = True

        # 5. Legs with knee hinge-plane roll + Foot + Toe
        for side, h_id, k_id, a_id, hl_id, ti_id, sfx, rest_b in (
            ("L", 23, 25, 27, 29, 31, "L", rest_leg_l),
            ("R", 24, 26, 28, 30, 32, "R", rest_leg_r),
        ):
            if ok[h_id] and ok[k_id]:
                u_dir = _norm(p[k_id] - p[h_id], CANONICAL_REST_DIRS[f"thigh.{sfx}"])
                hinge_key = f"leg_{sfx}"
                if ok[a_id]:
                    l_dir = _norm(p[a_id] - p[k_id], u_dir)
                    # Anatomical knee bends backward: cross(u_dir, l_dir) points roughly +X (medial/lateral axis)
                    raw_n = np.cross(u_dir, l_dir)
                    sin_ang = float(np.linalg.norm(raw_n))
                    if sin_ang >= sin_bend_min:
                        n_axis = raw_n / sin_ang
                        if float(np.dot(n_axis, last_hinge[hinge_key])) < -0.5:
                            n_axis = -n_axis
                        last_hinge[hinge_key] = n_axis
                    else:
                        # Use hips +X when leg is straight so knees always face forward!
                        n_axis = R[fi, _NAME_TO_IDX["hips"], :, 0] if obs[fi, _NAME_TO_IDX["hips"]] else last_hinge[hinge_key]
                        last_hinge[hinge_key] = n_axis
                    # Forward hint perpendicular to leg direction and knee hinge axis
                    fwd_u = _norm(np.cross(u_dir, n_axis), rest_fwd)
                    fwd_l = _norm(np.cross(l_dir, n_axis), rest_fwd)
                    if obs[fi, _NAME_TO_IDX["hips"]]:
                        hip_fwd = -R[fi, _NAME_TO_IDX["hips"], :, 1]
                        if float(np.dot(fwd_u, hip_fwd)) < 0.0:
                            fwd_u = -fwd_u
                        if float(np.dot(fwd_l, hip_fwd)) < 0.0:
                            fwd_l = -fwd_l
                    cur_u = _orthonormal_from_yz(u_dir, fwd_u)
                    cur_l = _orthonormal_from_yz(l_dir, fwd_l)
                    R[fi, _NAME_TO_IDX[f"thigh.{sfx}"]] = _rot_between_frames(rest_b, cur_u)
                    R[fi, _NAME_TO_IDX[f"shin.{sfx}"]] = _rot_between_frames(rest_b, cur_l)
                    obs[fi, _NAME_TO_IDX[f"thigh.{sfx}"]] = True
                    obs[fi, _NAME_TO_IDX[f"shin.{sfx}"]] = True

                    # Foot + Toe
                    if ok[ti_id]:
                        heel_p = p[hl_id] if ok[hl_id] else p[a_id]
                        f_dir = _norm(p[ti_id] - heel_p, rest_fwd)
                        f_up = _norm(-l_dir, rest_up)
                        rest_foot = _orthonormal_from_yz(rest_fwd, rest_up)
                        cur_foot = _orthonormal_from_yz(f_dir, f_up)
                        R_foot = _rot_between_frames(rest_foot, cur_foot)
                        R[fi, _NAME_TO_IDX[f"foot.{sfx}"]] = R_foot
                        R[fi, _NAME_TO_IDX[f"toe.{sfx}"]] = R_foot
                        obs[fi, _NAME_TO_IDX[f"foot.{sfx}"]] = True
                        obs[fi, _NAME_TO_IDX[f"toe.{sfx}"]] = True

    # 6. Detailed 21-point hands (full palm basis + 15 fingers per side, VRM 1.0 thumb naming)
    def _solve_hand_side(hand_arr, hand_val, sfx, rest_b):
        if hand_arr is None:
            return
        h_pts = np.asarray(hand_arr, dtype=np.float64)
        if h_pts.ndim != 3 or h_pts.shape[1] < 21:
            return
        if not already_blender_space:
            h_pts = mediapipe_world_to_blender(h_pts)
        h_ok = np.all(np.isfinite(h_pts), axis=(-1, -2))
        if hand_val is not None:
            hv = np.asarray(hand_val, dtype=bool)
            if len(hv) == len(h_ok):
                h_ok = h_ok & hv
        # Hand finger chain mapping -> canonical Rigify bone prefixes
        chain_map = {
            "Thumb": "thumb",
            "Index": "f_index",
            "Middle": "f_middle",
            "Ring": "f_ring",
            "Little": "f_pinky",
        }
        for fi in range(min(n_f, len(h_pts))):
            if not bool(h_ok[fi]):
                continue
            hp = h_pts[fi]
            wrist = hp[0]
            mid_mcp = hp[9]
            idx_mcp = hp[5]
            pnk_mcp = hp[17]
            h_dir = _norm(mid_mcp - wrist, CANONICAL_REST_DIRS[f"hand.{sfx}"])
            across = _norm(idx_mcp - pnk_mcp, np.array((0.0, -1.0, 0.0)))
            # Back-of-hand normal points +Z in palm-down T-pose (across=-Y, h_dir=+X for L / -X for R)
            palm_n = np.cross(across, h_dir) if sfx == "L" else np.cross(h_dir, across)
            palm_n = _norm(palm_n, rest_up)
            cur_hand = _orthonormal_from_yz(h_dir, palm_n)
            R_hand = _rot_between_frames(rest_b, cur_hand)
            R[fi, _NAME_TO_IDX[f"hand.{sfx}"]] = R_hand
            obs[fi, _NAME_TO_IDX[f"hand.{sfx}"]] = True

            for mp_fname, rig_prefix in chain_map.items():
                segs = MP_HAND_CHAINS[mp_fname]
                for seg_i, (a_i, b_i) in enumerate(segs, start=1):
                    bn = f"{rig_prefix}.0{seg_i}.{sfx}"
                    f_dir = _norm(hp[b_i] - hp[a_i], h_dir)
                    rest_f = _orthonormal_from_yz(CANONICAL_REST_DIRS[bn], rest_up)
                    cur_f = _orthonormal_from_yz(f_dir, palm_n)
                    R[fi, _NAME_TO_IDX[bn]] = _rot_between_frames(rest_f, cur_f)
                    obs[fi, _NAME_TO_IDX[bn]] = True

    _solve_hand_side(left_hand_21, left_hand_valid, "L", rest_arm_l)
    _solve_hand_side(right_hand_21, right_hand_valid, "R", rest_arm_r)

    # Compute per-region observed percentages BEFORE gap filling (truthful evidence reporting!)
    def _pct(names: list[str]) -> float:
        idxs = [_NAME_TO_IDX[nm] for nm in names if nm in _NAME_TO_IDX]
        if not idxs or n_f == 0:
            return 0.0
        return round(100.0 * float(np.mean(obs[:, idxs])), 1)

    body_names = ["hips", "spine", "spine.002", "upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R", "thigh.L", "shin.L", "thigh.R", "shin.R"]
    lh_names = [nm for nm in CANONICAL_JOINTS if nm.endswith(".L") and (nm.startswith("f_") or nm.startswith("thumb."))]
    rh_names = [nm for nm in CANONICAL_JOINTS if nm.endswith(".R") and (nm.startswith("f_") or nm.startswith("thumb."))]
    obs_stats = {
        "body_pct": _pct(body_names),
        "left_hand_pct": _pct(lh_names),
        "right_hand_pct": _pct(rh_names),
    }

    R_filled, breakdown = fill_rotation_gaps(R, obs, fps=fps)
    return R_filled, obs, breakdown, obs_stats


# ---------------------------------------------------------------------------
# 4. Rigid Forward Kinematics & angelo-motion-clip v1 assembly
# ---------------------------------------------------------------------------

def rigid_forward_kinematics(
    root_pos: np.ndarray,
    rotations: np.ndarray,
    *,
    offsets: np.ndarray = CANONICAL_REST_OFFSETS,
    parents: list[int] = CANONICAL_PARENTS,
) -> np.ndarray:
    """Exact rigid FK ``p[t, j] = p[t, parent] + R[t, parent] @ offset[j]`` (zero bone stretch)."""
    rp = np.asarray(root_pos, dtype=np.float64)
    R = np.asarray(rotations, dtype=np.float64)
    off = np.asarray(offsets, dtype=np.float64)
    n_f, n_j = R.shape[0], R.shape[1]
    pos = np.zeros((n_f, n_j, 3), dtype=np.float64)
    for j, p_idx in enumerate(parents):
        if p_idx < 0:
            pos[:, j, :] = rp
        else:
            pos[:, j, :] = pos[:, p_idx, :] + np.einsum("tab,b->ta", R[:, p_idx], off[j])
    return pos


def detect_clip_foot_contacts(positions: np.ndarray, *, fps: float = 30.0) -> np.ndarray:
    """Detect ``[T, 2]`` boolean ground contacts for ``(foot.L, foot.R)`` from height and speed."""
    n_f = int(positions.shape[0])
    contacts = np.zeros((n_f, 2), dtype=bool)
    if n_f < 2:
        return contacts
    for ci, nm in enumerate(("foot.L", "foot.R")):
        ji = _NAME_TO_IDX[nm]
        fp = positions[:, ji, :]
        z_floor = float(np.percentile(fp[:, 2], 10))
        vel = np.zeros(n_f, dtype=np.float64)
        vel[1:] = np.linalg.norm(np.diff(fp, axis=0), axis=-1) * float(fps)
        vel[0] = vel[1]
        contacts[:, ci] = (fp[:, 2] <= z_floor + 0.055) & (vel <= 0.35)
    return contacts


def build_rigid_motion_clip(
    pose_world_33: np.ndarray,
    *,
    pose_img_33: np.ndarray | None = None,
    pose_valid: np.ndarray | None = None,
    vis_33: np.ndarray | None = None,
    left_hand_21: np.ndarray | None = None,
    left_hand_valid: np.ndarray | None = None,
    right_hand_21: np.ndarray | None = None,
    right_hand_valid: np.ndarray | None = None,
    head_rot_mats: np.ndarray | None = None,
    head_rot_valid: np.ndarray | None = None,
    face_w_68: np.ndarray | None = None,
    face_conf: np.ndarray | None = None,
    gaze_yaw_pitch: np.ndarray | None = None,
    tongue_status: str = "unavailable",
    tongue_observed_pct: float = 0.0,
    width: int = 1280,
    height: int = 720,
    fps: float = 30.0,
    actor_height_m: float | None = None,
    root_motion: str = "KEEP",
    background_motion_px: float = 0.0,
    already_blender_space: bool = False,
    source_label: str = "Angelo Video Capture (MediaPipe Tasks)",
) -> tuple[dict[str, Any], dict[str, np.ndarray], dict[str, Any]]:
    """Build a verified ``angelo-motion-clip`` v1 header + arrays + sidecar metadata for one actor."""
    pw = np.asarray(pose_world_33, dtype=np.float64)
    n_f = int(pw.shape[0])
    if n_f < 2:
        raise ValueError("Video clip requires at least 2 frames")

    if pose_img_33 is not None:
        root_pos, root_meta = solve_camera_space_root(
            pw,
            pose_img_33,
            width=width,
            height=height,
            vis_33=vis_33,
            fps=fps,
            actor_height_m=actor_height_m,
            root_motion=root_motion,
            background_motion_px=background_motion_px,
            already_blender_space=already_blender_space,
        )
    else:
        # Keypoints JSON without 2D image coordinates: use grounded hip position
        pw_bl = pw if already_blender_space else mediapipe_world_to_blender(pw)
        hips = 0.5 * (pw_bl[:, 23] + pw_bl[:, 24])
        foot_z = np.minimum(pw_bl[:, 27, 2], pw_bl[:, 28, 2])
        ok = np.isfinite(foot_z) & np.all(np.isfinite(hips), axis=-1)
        z_shift = -float(np.percentile(foot_z[ok], 5)) if np.any(ok) else 0.94
        root_pos = np.where(np.isfinite(hips), hips, 0.0)
        root_pos[:, 2] += z_shift
        if str(root_motion or "KEEP").upper() == "IN_PLACE":
            root_pos[:, 0] = 0.0
            root_pos[:, 1] = 0.0
        root_meta = {
            "focal_px": 0.0,
            "scale": 1.0,
            "measured_height_m": CANONICAL_REST_HEIGHT_M,
            "target_height_m": float(actor_height_m or CANONICAL_REST_HEIGHT_M),
            "height_estimated": actor_height_m is None,
            "root_motion": str(root_motion or "KEEP").upper(),
            "warnings": [],
        }

    rotations, _obs, breakdown, obs_stats = solve_full_body_rotations(
        pw,
        pose_valid=pose_valid,
        left_hand_21=left_hand_21,
        left_hand_valid=left_hand_valid,
        right_hand_21=right_hand_21,
        right_hand_valid=right_hand_valid,
        head_rot_mats=head_rot_mats,
        head_rot_valid=head_rot_valid,
        gaze_yaw_pitch=gaze_yaw_pitch,
        already_blender_space=already_blender_space,
        fps=fps,
    )

    h_scale = float(root_meta["target_height_m"]) / CANONICAL_REST_HEIGHT_M
    offsets = CANONICAL_REST_OFFSETS * h_scale
    positions = rigid_forward_kinematics(root_pos, rotations, offsets=offsets, parents=CANONICAL_PARENTS)
    contacts = detect_clip_foot_contacts(positions, fps=fps)

    # Sidecar face & gaze arrays
    if face_w_68 is not None and len(face_w_68) == n_f:
        fw = np.clip(np.asarray(face_w_68, dtype=np.float32), 0.0, 1.0)
    else:
        fw = np.zeros((n_f, 68), dtype=np.float32)
    if face_conf is not None and len(face_conf) == n_f:
        fc = np.clip(np.asarray(face_conf, dtype=np.float32), 0.0, 1.0)
    else:
        fc = np.zeros(n_f, dtype=np.float32)
    has_gaze = gaze_yaw_pitch is not None and len(gaze_yaw_pitch) == n_f
    gz = np.asarray(gaze_yaw_pitch, dtype=np.float32) if has_gaze else None

    obs_stats["face_pct"] = round(100.0 * float(np.mean(fc > 0.15)), 1) if n_f else 0.0
    obs_stats["gaze_observed"] = bool(has_gaze)
    obs_stats["tongue"] = str(tongue_status)
    obs_stats["tongue_pct"] = round(float(tongue_observed_pct), 1) if tongue_status != "unavailable" else 0.0

    header = {
        "format": "angelo-motion-clip",
        "version": 1,
        "joints": list(CANONICAL_JOINTS),
        "parents": list(CANONICAL_PARENTS),
        "fps": float(fps),
        "up": "Z",
        "forward": "-Y",
        "units_per_meter": 1.0,
        "contacts": ["foot.L", "foot.R"],
        "source": str(source_label)[:200],
    }
    arrays = {
        "positions": positions.astype(np.float32),
        "rotations": rotations.astype(np.float32),
        "contacts": contacts.astype(bool),
        "face_w": fw,
        "face_conf": fc,
        "breakdown_mask": breakdown.astype(bool),
    }
    if gz is not None:
        arrays["gaze"] = gz
    meta = {
        **root_meta,
        "frames": n_f,
        "observed": obs_stats,
    }
    return header, arrays, meta
