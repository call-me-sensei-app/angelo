# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy GLR-Small (729-landmark face + tongue) OpenXR-68, gaze, head-pose & identity solver.

Zero ``bpy``, zero JAX, zero SciPy, zero TensorFlow: runs inside Angelo's isolated ``video_capture``
worker and directly in host unit tests.

Algorithm:
- Forward model over the 729 GLR landmarks (663 face/eye/oral + 66 tongue) indexed into
  ``gnm_openxr_head.npz``: ``X = T + beta*I + w*E``, exact LBS eye-joint rotation for 2D gaze,
  then rigid head ``(R, t)`` and pinhole projection ``(f, cx, cy)``.
- Two-stage calibration & tracking:
  1. Select 12-24 diverse low-sigma keyframes and jointly solve shared identity ``beta`` + focal
     length ``f`` via Schur complement elimination of per-frame unknowns.
  2. Freeze calibrated ``(beta, f)`` and solve each frame warm-started via Huber-weighted
     Gauss-Newton + active-set ``[0, 1]`` box projection over the 60 non-``EyesLook`` OpenXR
     weights, rigid head ``(R, t)`` and 2D gaze ``(yaw, pitch)``.
- ``EyesLook*`` (8 lid channels) are derived analytically from solved gaze (never solved directly).
- Tongue channels (5) are gated strictly on fitted 3D lip gap > 4 mm and low tongue sigma.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from ...gnm_head.model import _SNAKE_TO_OPENXR
from ...gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS, normalize_openxr_name
from ..blender.face_router import lid_follow_from_gaze

_OXR_INDEX = {nm: i for i, nm in enumerate(OPENXR_68_EXPRESSIONS)}
_EYES_LOOK_NAMES = frozenset({
    "EyesLookDownL", "EyesLookDownR", "EyesLookLeftL", "EyesLookLeftR",
    "EyesLookRightL", "EyesLookRightR", "EyesLookUpL", "EyesLookUpR",
})
_TONGUE_NAMES = ("TongueOut", "TongueLeft", "TongueRight", "TongueUp", "TongueDown")
_SOLVED_EXPR_INDICES = np.array(
    [i for i, nm in enumerate(OPENXR_68_EXPRESSIONS) if nm not in _EYES_LOOK_NAMES],
    dtype=np.int32,
)
_SOLVED_EXPR_NAMES = tuple(OPENXR_68_EXPRESSIONS[i] for i in _SOLVED_EXPR_INDICES)
_TONGUE_SOLVED_POS = np.array(
    [pos for pos, nm in enumerate(_SOLVED_EXPR_NAMES) if nm in _TONGUE_NAMES],
    dtype=np.int32,
)
_TONGUE_FULL_POS = np.array([_OXR_INDEX[nm] for nm in _TONGUE_NAMES], dtype=np.int32)
_BLINK_L_POS = _SOLVED_EXPR_NAMES.index("EyesClosedL")
_BLINK_R_POS = _SOLVED_EXPR_NAMES.index("EyesClosedR")
_JAW_DROP_POS = _SOLVED_EXPR_NAMES.index("JawDrop")


def _rodrigues(rvec: np.ndarray) -> np.ndarray:
    """3x3 rotation matrix from axis-angle vector ``rvec`` (float64)."""
    theta = float(np.linalg.norm(rvec))
    if theta < 1e-10:
        rx, ry, rz = float(rvec[0]), float(rvec[1]), float(rvec[2])
        return np.array(((1.0, -rz, ry), (rz, 1.0, -rx), (-ry, rx, 1.0)), dtype=np.float64)
    k = rvec / theta
    K = np.array(((0.0, -k[2], k[1]), (k[2], 0.0, -k[0]), (-k[1], k[0], 0.0)), dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def _rot_to_rodrigues(R: np.ndarray) -> np.ndarray:
    """Inverse Rodrigues ``3x3 -> 3`` axis-angle vector (singularity-safe near ``theta = pi``)."""
    tr = float(np.clip(0.5 * (np.trace(R) - 1.0), -1.0, 1.0))
    theta = math.acos(tr)
    skew = np.array((R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]), dtype=np.float64)
    if theta < 1e-8:
        return 0.5 * skew
    if theta > math.pi - 1e-4:
        # Near pi, 2*sin(theta) -> 0; extract unit axis from largest column of 0.5*(R + I) = k k^T
        M = 0.5 * (R + np.eye(3, dtype=np.float64))
        j = int(np.argmax(np.diag(M)))
        col = M[:, j]
        nrm = float(np.linalg.norm(col))
        k = (col / nrm) if nrm > 1e-12 else np.array((1.0, 0.0, 0.0), dtype=np.float64)
        if float(np.linalg.norm(skew)) > 1e-12 and float(np.dot(k, skew)) < 0.0:
            k = -k
        return theta * k
    s = theta / (2.0 * math.sin(theta))
    return s * skew


def _finite_median(vals: np.ndarray, default: float = 999.0) -> float:
    arr = np.asarray(vals, dtype=np.float64)
    ok = np.isfinite(arr) & (arr > 0.0)
    return float(np.median(arr[ok])) if np.any(ok) else float(default)


def _eye_rot_gnm(yaw: float, pitch: float) -> np.ndarray:
    """Eye rotation in GNM Y-up, +Z-forward coordinates (+yaw looks character's left +X, +pitch looks up +Y)."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    # R_y(yaw) @ R_x(-pitch): +Z vector rotates to (+sin(yaw)*cos(pitch), +sin(pitch), cos(yaw)*cos(pitch))
    Ry = np.array(((cy, 0.0, sy), (0.0, 1.0, 0.0), (-sy, 0.0, cy)), dtype=np.float64)
    Rx = np.array(((1.0, 0.0, 0.0), (0.0, cp, sp), (0.0, -sp, cp)), dtype=np.float64)
    return Ry @ Rx


def compute_square_face_roi(
    points_xy: np.ndarray,
    img_w: int,
    img_h: int,
    *,
    expansion_factor: float = 0.2,
    roi_size: int = 448,
) -> dict[str, Any]:
    """Compute square face ROI crop ``(x0, y0, side)`` with constant padding (exact GLR-Small preprocessing)."""
    pts = np.asarray(points_xy, dtype=np.float64)
    ok = np.all(np.isfinite(pts[:, :2]), axis=-1)
    if not np.any(ok):
        side = float(min(img_w, img_h))
        return {"x0": 0.0, "y0": 0.0, "side": side, "roi_size": int(roi_size), "scale": float(roi_size) / max(1.0, side)}
    xy = pts[ok, :2]
    x_min, y_min = float(xy[:, 0].min()), float(xy[:, 1].min())
    x_max, y_max = float(xy[:, 0].max()), float(xy[:, 1].max())
    cx = 0.5 * (x_min + x_max)
    cy = 0.5 * (y_min + y_max)
    side = max(16.0, max(x_max - x_min, y_max - y_min) * (1.0 + 2.0 * float(expansion_factor)))
    x0 = cx - 0.5 * side
    y0 = cy - 0.5 * side
    return {
        "x0": float(x0),
        "y0": float(y0),
        "side": float(side),
        "roi_size": int(roi_size),
        "scale": float(roi_size) / side,
    }


def roi_to_full_image(lm_roi_px: np.ndarray, var_roi_px2: np.ndarray, roi: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Map GLR crop-space pixel coordinates & variances back to full image pixel coordinates."""
    inv_s = 1.0 / max(1e-9, float(roi["scale"]))
    xy = np.empty_like(lm_roi_px, dtype=np.float64)
    xy[:, 0] = lm_roi_px[:, 0] * inv_s + float(roi["x0"])
    xy[:, 1] = lm_roi_px[:, 1] * inv_s + float(roi["y0"])
    sigma = np.sqrt(np.maximum(1e-6, np.asarray(var_roi_px2, dtype=np.float64))) * inv_s
    return xy, sigma


class GLRHeadRig:
    """Compact 729-landmark GNM OpenXR head rig for pure-NumPy GLR-Small fitting."""

    def __init__(
        self,
        *,
        landmark_indices: np.ndarray,
        template_lm: np.ndarray,
        id_basis_lm: np.ndarray,
        expr_basis_60_lm: np.ndarray,
        sw_left_eye: np.ndarray,
        sw_right_eye: np.ndarray,
        eye_center_l: np.ndarray,
        eye_center_r: np.ndarray,
        tongue_mask: np.ndarray,
        upper_lip_idx: np.ndarray,
        lower_lip_idx: np.ndarray,
        roi_size: int = 448,
        expansion_factor: float = 0.2,
    ):
        self.landmark_indices = np.asarray(landmark_indices, dtype=np.int32)
        self.T = np.asarray(template_lm, dtype=np.float64)              # (L, 3) GNM Y-up +Z-fwd
        self.I = np.asarray(id_basis_lm, dtype=np.float64)              # (K, L, 3)
        self.E = np.asarray(expr_basis_60_lm, dtype=np.float64)         # (60, L, 3)
        self.sw_l = np.asarray(sw_left_eye, dtype=np.float64)           # (L,)
        self.sw_r = np.asarray(sw_right_eye, dtype=np.float64)          # (L,)
        self.c_eye_l = np.asarray(eye_center_l, dtype=np.float64)       # (3,)
        self.c_eye_r = np.asarray(eye_center_r, dtype=np.float64)       # (3,)
        self.tongue_mask = np.asarray(tongue_mask, dtype=bool)          # (L,)
        self.face_mask = ~self.tongue_mask
        self.upper_lip_idx = np.asarray(upper_lip_idx, dtype=np.int32)
        self.lower_lip_idx = np.asarray(lower_lip_idx, dtype=np.int32)
        self.roi_size = int(roi_size)
        self.expansion_factor = float(expansion_factor)

        # Precompute static face-only landmark indices for rigid initialization
        self.rigid_mask = self.face_mask & (self.sw_l < 0.1) & (self.sw_r < 0.1)
        if np.count_nonzero(self.rigid_mask) < 12:
            self.rigid_mask = np.ones(len(self.T), dtype=bool)
        self.eye_l_idx = np.flatnonzero(self.sw_l > 0.2)
        self.eye_r_idx = np.flatnonzero(self.sw_r > 0.2)
        # Pre-transposed contiguous views for fast BLAS batched matmul in _linearize_frame
        self._E_lm3 = np.ascontiguousarray(self.E.transpose(1, 0, 2))  # (L, 60, 3)
        self._I_lk3 = np.ascontiguousarray(self.I.transpose(1, 0, 2))  # (L, K, 3)

    @classmethod
    def from_files(cls, gnm_openxr_head_npz: str | Path, glr_metadata_json: str | Path) -> "GLRHeadRig":
        """Load the 729-landmark slice from official ``gnm_openxr_head.npz`` + ``glr_head_small/metadata.json``."""
        meta = json.loads(Path(glr_metadata_json).read_text(encoding="utf-8"))
        roi = meta.get("roi_info") or {}
        roi_sz = int((roi.get("roi_size") or {}).get("width", 448))
        exp_f = float(roi.get("expansion_factor", 0.2))
        lm_idx = np.asarray(meta["signatures"][0]["tasks"][0]["landmarks"]["landmark_indices"], dtype=np.int32)

        with np.load(str(gnm_openxr_head_npz), allow_pickle=False) as d:
            tv = np.asarray(d["template_vertex_positions"], dtype=np.float64)
            ib = np.asarray(d["vertex_identity_basis"], dtype=np.float64)
            eb = np.asarray(d["expression_basis"], dtype=np.float64)
            enames = [str(n) for n in d["expression_names"].tolist()]
            jp = np.asarray(d["template_joint_positions"], dtype=np.float64)
            jnames = [str(n) for n in d["joint_names"].tolist()]
            sw = np.asarray(d["skinning_weights"], dtype=np.float64)
            vg_names = [str(n) for n in d["vertex_group_names"].tolist()]
            vg = np.asarray(d["vertex_groups"], dtype=np.float64)

        # Reorder expression basis into exact OPENXR_68_EXPRESSIONS order, then slice 60 non-EyesLook
        oxr_eb = np.zeros((68, len(lm_idx), 3), dtype=np.float64)
        for idx, raw_nm in enumerate(enames):
            canon = _SNAKE_TO_OPENXR.get(raw_nm.lower()) or normalize_openxr_name(raw_nm)
            if canon and canon in _OXR_INDEX:
                oxr_eb[_OXR_INDEX[canon]] = eb[idx, lm_idx, :]
        expr_60 = oxr_eb[_SOLVED_EXPR_INDICES]

        t_lm = tv[lm_idx]
        ib_lm = ib[:, lm_idx, :]
        le_j = jnames.index("left_eye")
        re_j = jnames.index("right_eye")
        sw_l = sw[le_j, lm_idx]
        sw_r = sw[re_j, lm_idx]
        tongue_m = (vg[vg_names.index("tongue"), lm_idx] > 0.5) if "tongue" in vg_names else np.zeros(len(lm_idx), dtype=bool)

        # Identify central upper/lower inner lip landmarks from JawDrop sensitivity & midline proximity
        jaw_disp = np.linalg.norm(expr_60[_JAW_DROP_POS], axis=-1)
        mid_mouth = (~tongue_m) & (np.abs(t_lm[:, 0]) < 0.015) & (t_lm[:, 2] > 0.06) & (t_lm[:, 1] > 0.16) & (t_lm[:, 1] < 0.24)
        mid_ids = np.flatnonzero(mid_mouth)
        if len(mid_ids) >= 6:
            # Lower lip moves strongly with JawDrop; upper lip moves minimally
            lo_cand = mid_ids[jaw_disp[mid_ids] > 0.008]
            hi_cand = mid_ids[jaw_disp[mid_ids] <= 0.004]
            if len(lo_cand) == 0 or len(hi_cand) == 0:
                order_y = mid_ids[np.argsort(t_lm[mid_ids, 1])]
                lo_cand = order_y[: max(2, len(order_y) // 3)]
                hi_cand = order_y[-max(2, len(order_y) // 3):]
            # Pick highest-Y lower lip & lowest-Y upper lip (closest inner lip gap!)
            lo_idx = lo_cand[np.argsort(-t_lm[lo_cand, 1])[: min(4, len(lo_cand))]]
            hi_idx = hi_cand[np.argsort(t_lm[hi_cand, 1])[: min(4, len(hi_cand))]]
        else:
            lo_idx = np.array([0], dtype=np.int32)
            hi_idx = np.array([0], dtype=np.int32)

        return cls(
            landmark_indices=lm_idx,
            template_lm=t_lm,
            id_basis_lm=ib_lm,
            expr_basis_60_lm=expr_60,
            sw_left_eye=sw_l,
            sw_right_eye=sw_r,
            eye_center_l=jp[le_j],
            eye_center_r=jp[re_j],
            tongue_mask=tongue_m,
            upper_lip_idx=hi_idx,
            lower_lip_idx=lo_idx,
            roi_size=roi_sz,
            expansion_factor=exp_f,
        )

    def _eval_base_landmarks(self, beta: np.ndarray, w60: np.ndarray) -> np.ndarray:
        """Evaluate 3D landmarks BEFORE eyeball gaze rotation: ``T + beta*I + w*E``."""
        X = self.T.copy()
        if beta is not None and len(beta) > 0:
            k = min(len(beta), self.I.shape[0])
            nz = np.flatnonzero(np.abs(beta[:k]) > 1e-8)
            if len(nz):
                X = X + np.tensordot(beta[nz], self.I[nz], axes=(0, 0))
        if w60 is not None and len(w60) == 60:
            nz_w = np.flatnonzero(np.abs(w60) > 1e-8)
            if len(nz_w):
                X = X + np.tensordot(w60[nz_w], self.E[nz_w], axes=(0, 0))
        return X

    def eval_local_landmarks(
        self,
        beta: np.ndarray,
        w60: np.ndarray,
        gaze: np.ndarray,
    ) -> np.ndarray:
        """Evaluate 3D landmarks in GNM head space: ``T + beta*I + w*E`` + LBS eye rotation."""
        X = self._eval_base_landmarks(beta, w60)
        if gaze is not None:
            yl, pl, yr, pr = float(gaze[0]), float(gaze[1]), float(gaze[2]), float(gaze[3])
            if len(self.eye_l_idx) and (abs(yl) > 1e-8 or abs(pl) > 1e-8):
                Rl = _eye_rot_gnm(yl, pl)
                rel = X[self.eye_l_idx] - self.c_eye_l[None, :]
                rot = rel @ Rl.T + self.c_eye_l[None, :]
                w_l = self.sw_l[self.eye_l_idx, None]
                X[self.eye_l_idx] = (1.0 - w_l) * X[self.eye_l_idx] + w_l * rot
            if len(self.eye_r_idx) and (abs(yr) > 1e-8 or abs(pr) > 1e-8):
                Rr = _eye_rot_gnm(yr, pr)
                rel = X[self.eye_r_idx] - self.c_eye_r[None, :]
                rot = rel @ Rr.T + self.c_eye_r[None, :]
                w_r = self.sw_r[self.eye_r_idx, None]
                X[self.eye_r_idx] = (1.0 - w_r) * X[self.eye_r_idx] + w_r * rot
        return X

    def project(
        self,
        X_local: np.ndarray,
        rvec: np.ndarray,
        tvec: np.ndarray,
        focal_px: float,
        cx: float,
        cy: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Project 3D head-space landmarks to 2D image pixels (right-handed OpenCV camera: +X right, +Y down, +Z forward)."""
        R = _rodrigues(rvec)
        Xc = X_local @ R.T + tvec[None, :]
        z = np.maximum(0.08, Xc[:, 2])
        inv_z = 1.0 / z
        u = focal_px * Xc[:, 0] * inv_z + cx
        v = focal_px * Xc[:, 1] * inv_z + cy
        return np.column_stack((u, v)), Xc

    def measure_lip_gap_m(self, X_local: np.ndarray) -> float:
        """Measure vertical inner-lip opening in meters on the fitted 3D head landmarks."""
        if len(self.upper_lip_idx) == 0 or len(self.lower_lip_idx) == 0:
            return 0.0
        y_hi = float(np.mean(X_local[self.upper_lip_idx, 1]))
        y_lo = float(np.mean(X_local[self.lower_lip_idx, 1]))
        return max(0.0, y_hi - y_lo)

    def _init_rigid_pose(
        self,
        obs_uv: np.ndarray,
        obs_sigma: np.ndarray,
        X_ref: np.ndarray,
        focal_px: float,
        cx: float,
        cy: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Weak-perspective Procrustes initialization for ``(rvec, tvec)`` from face landmarks."""
        m = self.rigid_mask & np.all(np.isfinite(obs_uv), axis=-1) & np.isfinite(obs_sigma) & (obs_sigma > 0.0)
        if np.count_nonzero(m) < 6:
            return np.array((math.pi, 0.0, 0.0), dtype=np.float64), np.array((0.0, 0.22, 0.65), dtype=np.float64)

        P = X_ref[m]
        uv = obs_uv[m]
        w = 1.0 / np.maximum(0.5, obs_sigma[m]) ** 2
        w /= float(w.sum())

        P_mean = (w[:, None] * P).sum(axis=0)
        uv_mean = (w[:, None] * uv).sum(axis=0)
        Pc = P - P_mean[None, :]
        # Right-handed OpenCV camera (+X right, +Y down, +Z forward): u ~ f*Xc_x/z + cx, v ~ f*Xc_y/z + cy
        Q = np.column_stack((uv[:, 0] - uv_mean[0], uv[:, 1] - uv_mean[1]))
        # Weak perspective solve: Q ~ s * Pc @ R_2x3.T
        A = Pc * np.sqrt(w)[:, None]
        B = Q * np.sqrt(w)[:, None]
        M, *_ = np.linalg.lstsq(A, B, rcond=None)  # (3, 2)
        r1 = M[:, 0]
        r2 = M[:, 1]
        s = max(1e-3, 0.5 * (float(np.linalg.norm(r1)) + float(np.linalg.norm(r2))))
        r1 /= max(1e-9, float(np.linalg.norm(r1)))
        r2 = r2 - float(np.dot(r2, r1)) * r1
        r2 /= max(1e-9, float(np.linalg.norm(r2)))
        r3 = np.cross(r1, r2)
        R = np.vstack((r1, r2, r3))
        if np.linalg.det(R) < 0.0:
            R[2] = -R[2]
        tz = max(0.25, min(6.0, focal_px / s))
        tx = (uv_mean[0] - cx) * tz / focal_px
        ty = (uv_mean[1] - cy) * tz / focal_px
        tvec = np.array((tx, ty, tz), dtype=np.float64) - R @ P_mean
        # Refine rigid 6-DoF with 5 quick Gauss-Newton steps
        rvec = _rot_to_rodrigues(R)
        for _ in range(5):
            rvec, tvec = self._step_rigid_only(X_ref, obs_uv, obs_sigma, rvec, tvec, focal_px, cx, cy, mask=m)
        return rvec, tvec

    def _step_rigid_only(
        self,
        X_local: np.ndarray,
        obs_uv: np.ndarray,
        obs_sigma: np.ndarray,
        rvec: np.ndarray,
        tvec: np.ndarray,
        focal_px: float,
        cx: float,
        cy: float,
        *,
        mask: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        R = _rodrigues(rvec)
        P = X_local[mask]
        XR = P @ R.T
        Xc = XR + tvec[None, :]
        z = np.maximum(0.08, Xc[:, 2])
        inv_z = 1.0 / z
        u_pred = focal_px * Xc[:, 0] * inv_z + cx
        v_pred = focal_px * Xc[:, 1] * inv_z + cy

        sig = np.maximum(0.5, obs_sigma[mask])
        du = (u_pred - obs_uv[mask, 0]) / sig
        dv = (v_pred - obs_uv[mask, 1]) / sig
        err = np.hypot(du, dv)
        huber_w = np.where(err <= 2.5, 1.0, 2.5 / np.maximum(1e-6, err))
        sw = np.sqrt(huber_w) / sig

        # Projection Jacobian d(u,v)/dXc (right-handed OpenCV pinhole)
        fx_z = focal_px * inv_z
        du_dx = fx_z
        du_dz = -focal_px * Xc[:, 0] * inv_z * inv_z
        dv_dy = fx_z
        dv_dz = -focal_px * Xc[:, 1] * inv_z * inv_z

        # Left perturbation d(exp([dw]_x) XR)/dw = dw x XR:
        # dXc = (0, -zR, +yR)*dw_x + (+zR, 0, -xR)*dw_y + (-yR, +xR, 0)*dw_z
        m_n = len(P)
        J = np.zeros((2 * m_n, 6), dtype=np.float64)
        xR, yR, zR = XR[:, 0], XR[:, 1], XR[:, 2]
        J[0::2, 0] = (du_dz * yR) * sw
        J[0::2, 1] = (du_dx * zR - du_dz * xR) * sw
        J[0::2, 2] = (du_dx * (-yR)) * sw
        J[0::2, 3] = du_dx * sw
        J[0::2, 5] = du_dz * sw

        J[1::2, 0] = (dv_dy * (-zR) + dv_dz * yR) * sw
        J[1::2, 1] = (dv_dz * (-xR)) * sw
        J[1::2, 2] = (dv_dy * xR) * sw
        J[1::2, 4] = dv_dy * sw
        J[1::2, 5] = dv_dz * sw

        r = np.empty(2 * m_n, dtype=np.float64)
        r[0::2] = (u_pred - obs_uv[mask, 0]) * sw
        r[1::2] = (v_pred - obs_uv[mask, 1]) * sw

        H = J.T @ J + 1e-3 * np.eye(6)
        g = J.T @ r
        try:
            delta = np.linalg.solve(H, -g)
        except np.linalg.LinAlgError:
            return rvec, tvec
        R_new = _rodrigues(np.clip(delta[:3], -0.4, 0.4)) @ R
        t_new = tvec + np.clip(delta[3:], -0.25, 0.25)
        t_new[2] = max(0.15, float(t_new[2]))
        return _rot_to_rodrigues(R_new), t_new

    def _linearize_frame(
        self,
        obs_uv: np.ndarray,
        obs_sigma: np.ndarray,
        beta: np.ndarray,
        w60: np.ndarray,
        gaze: np.ndarray,
        rvec: np.ndarray,
        tvec: np.ndarray,
        focal_px: float,
        cx: float,
        cy: float,
        *,
        include_beta: bool = False,
        n_beta_active: int = 32,
        include_focal: bool = False,
        w_prev: np.ndarray | None = None,
        temporal_lambda: float = 0.25,
    ) -> dict[str, Any]:
        """Compute Huber-weighted residual & exact Jacobian wrt frame unknowns (70: 6 pose + 60 w + 4 gaze) & optional (beta, f)."""
        X_base = self._eval_base_landmarks(beta, w60)
        X_loc = X_base.copy()
        yl, pl, yr, pr = float(gaze[0]), float(gaze[1]), float(gaze[2]), float(gaze[3])
        if len(self.eye_l_idx) and (abs(yl) > 1e-8 or abs(pl) > 1e-8):
            Rl = _eye_rot_gnm(yl, pl)
            rel_l = X_base[self.eye_l_idx] - self.c_eye_l[None, :]
            w_l = self.sw_l[self.eye_l_idx, None]
            X_loc[self.eye_l_idx] = (1.0 - w_l) * X_base[self.eye_l_idx] + w_l * (rel_l @ Rl.T + self.c_eye_l[None, :])
        if len(self.eye_r_idx) and (abs(yr) > 1e-8 or abs(pr) > 1e-8):
            Rr = _eye_rot_gnm(yr, pr)
            rel_r = X_base[self.eye_r_idx] - self.c_eye_r[None, :]
            w_r = self.sw_r[self.eye_r_idx, None]
            X_loc[self.eye_r_idx] = (1.0 - w_r) * X_base[self.eye_r_idx] + w_r * (rel_r @ Rr.T + self.c_eye_r[None, :])
        R = _rodrigues(rvec)
        XR = X_loc @ R.T
        Xc = XR + tvec[None, :]
        z = np.maximum(0.08, Xc[:, 2])
        inv_z = 1.0 / z
        u_pred = focal_px * Xc[:, 0] * inv_z + cx
        v_pred = focal_px * Xc[:, 1] * inv_z + cy

        ok = np.all(np.isfinite(obs_uv), axis=-1) & np.isfinite(obs_sigma) & (obs_sigma > 0.0)
        sig_safe = np.where(ok, obs_sigma, 1.0)
        sig = np.where(ok, np.maximum(0.5, sig_safe), 1.0)
        uv_safe = np.where(ok[:, None], obs_uv, 0.0)
        du_n = np.where(ok, (u_pred - uv_safe[:, 0]) / sig, 0.0)
        dv_n = np.where(ok, (v_pred - uv_safe[:, 1]) / sig, 0.0)
        err = np.hypot(du_n, dv_n)
        huber_w = np.where(ok, np.where(err <= 2.5, 1.0, 2.5 / np.maximum(1e-6, err)), 0.0)
        sw = np.where(ok, np.sqrt(huber_w) / sig, 0.0)  # (L,)

        n_lm = len(self.T)
        # d(u, v)/dX_local = d(u, v)/dX_cam @ R (right-handed OpenCV pinhole)
        fx_z = focal_px * inv_z
        du_dx_c = fx_z
        du_dz_c = -focal_px * Xc[:, 0] * inv_z * inv_z
        dv_dy_c = fx_z
        dv_dz_c = -focal_px * Xc[:, 1] * inv_z * inv_z

        # Weighted rows a_u, a_v in local space: (L, 3)
        au = (du_dx_c[:, None] * R[0:1, :] + du_dz_c[:, None] * R[2:3, :]) * sw[:, None]
        av = (dv_dy_c[:, None] * R[1:2, :] + dv_dz_c[:, None] * R[2:3, :]) * sw[:, None]

        # Frame Jacobian J_loc: (2*L, 70) -> [0..6): pose (dw, dt), [6..66): w60, [66..70): gaze (yl, pl, yr, pr)
        J_loc = np.zeros((2 * n_lm, 70), dtype=np.float64)
        xR, yR, zR = XR[:, 0], XR[:, 1], XR[:, 2]
        J_loc[0::2, 0] = (du_dz_c * yR) * sw
        J_loc[0::2, 1] = (du_dx_c * zR - du_dz_c * xR) * sw
        J_loc[0::2, 2] = (du_dx_c * (-yR)) * sw
        J_loc[0::2, 3] = du_dx_c * sw
        J_loc[0::2, 5] = du_dz_c * sw

        J_loc[1::2, 0] = (dv_dy_c * (-zR) + dv_dz_c * yR) * sw
        J_loc[1::2, 1] = (dv_dz_c * (-xR)) * sw
        J_loc[1::2, 2] = (dv_dy_c * xR) * sw
        J_loc[1::2, 4] = dv_dy_c * sw
        J_loc[1::2, 5] = dv_dz_c * sw

        # Expression Jacobian: (L, 60) via batched BLAS matmul on pre-transposed (L, 60, 3)
        J_loc[0::2, 6:66] = np.matmul(self._E_lm3, au[:, :, None])[..., 0]
        J_loc[1::2, 6:66] = np.matmul(self._E_lm3, av[:, :, None])[..., 0]

        # Gaze Jacobian strictly on the 8+8 eyeball vertices (exact central difference without re-evaluating 729 verts!)
        eps_g = 1e-4
        inv_2e = 0.5 / eps_g
        if len(self.eye_l_idx):
            e_idx = self.eye_l_idx
            rel = X_base[e_idx] - self.c_eye_l[None, :]
            we = self.sw_l[e_idx, None] * inv_2e
            au_e, av_e = au[e_idx], av[e_idx]
            dR_y = _eye_rot_gnm(yl + eps_g, pl) - _eye_rot_gnm(yl - eps_g, pl)
            dX_y = (rel @ dR_y.T) * we
            J_loc[2 * e_idx, 66] = np.sum(au_e * dX_y, axis=-1)
            J_loc[2 * e_idx + 1, 66] = np.sum(av_e * dX_y, axis=-1)
            dR_p = _eye_rot_gnm(yl, pl + eps_g) - _eye_rot_gnm(yl, pl - eps_g)
            dX_p = (rel @ dR_p.T) * we
            J_loc[2 * e_idx, 67] = np.sum(au_e * dX_p, axis=-1)
            J_loc[2 * e_idx + 1, 67] = np.sum(av_e * dX_p, axis=-1)
        if len(self.eye_r_idx):
            e_idx = self.eye_r_idx
            rel = X_base[e_idx] - self.c_eye_r[None, :]
            we = self.sw_r[e_idx, None] * inv_2e
            au_e, av_e = au[e_idx], av[e_idx]
            dR_y = _eye_rot_gnm(yr + eps_g, pr) - _eye_rot_gnm(yr - eps_g, pr)
            dX_y = (rel @ dR_y.T) * we
            J_loc[2 * e_idx, 68] = np.sum(au_e * dX_y, axis=-1)
            J_loc[2 * e_idx + 1, 68] = np.sum(av_e * dX_y, axis=-1)
            dR_p = _eye_rot_gnm(yr, pr + eps_g) - _eye_rot_gnm(yr, pr - eps_g)
            dX_p = (rel @ dR_p.T) * we
            J_loc[2 * e_idx, 69] = np.sum(au_e * dX_p, axis=-1)
            J_loc[2 * e_idx + 1, 69] = np.sum(av_e * dX_p, axis=-1)

        r = np.empty(2 * n_lm, dtype=np.float64)
        r[0::2] = np.where(ok, (u_pred - uv_safe[:, 0]) * sw, 0.0)
        r[1::2] = np.where(ok, (v_pred - uv_safe[:, 1]) * sw, 0.0)

        H_ll = J_loc.T @ J_loc
        g_l = J_loc.T @ r

        # Priors on w60 (sigma_w = 0.6), gaze (sigma_g = 0.35), pose damping, and optional temporal prior
        inv_w2 = 1.0 / (0.6 * 0.6)
        inv_g2 = 1.0 / (0.35 * 0.35)
        for i in range(6):
            H_ll[i, i] += 1e-3
        for i in range(60):
            H_ll[6 + i, 6 + i] += inv_w2
            g_l[6 + i] += inv_w2 * w60[i]
            if w_prev is not None and temporal_lambda > 1e-6:
                inv_t2 = 1.0 / (temporal_lambda * temporal_lambda)
                H_ll[6 + i, 6 + i] += inv_t2
                g_l[6 + i] += inv_t2 * (w60[i] - w_prev[i])
        for i in range(4):
            H_ll[66 + i, 66 + i] += inv_g2
            g_l[66 + i] += inv_g2 * gaze[i]

        out: dict[str, Any] = {"H_ll": H_ll, "g_l": g_l, "X_loc": X_loc, "reproj_px": float(np.median(np.hypot(u_pred[ok] - obs_uv[ok, 0], v_pred[ok] - obs_uv[ok, 1]))) if np.any(ok) else 999.0}

        if include_beta or include_focal:
            kb = min(int(n_beta_active), self.I.shape[0]) if include_beta else 0
            nf = 1 if include_focal else 0
            J_glob = np.zeros((2 * n_lm, kb + nf), dtype=np.float64)
            if kb > 0:
                J_glob[0::2, :kb] = np.matmul(self._I_lk3[:, :kb, :], au[:, :, None])[..., 0]
                J_glob[1::2, :kb] = np.matmul(self._I_lk3[:, :kb, :], av[:, :, None])[..., 0]
            if nf:
                # Parameterize focal in scaled units f_norm = focal / 1000 for good conditioning
                J_glob[0::2, kb] = (1000.0 * Xc[:, 0] * inv_z) * sw
                J_glob[1::2, kb] = (1000.0 * Xc[:, 1] * inv_z) * sw
            out["H_gg"] = J_glob.T @ J_glob
            out["H_gl"] = J_glob.T @ J_loc
            out["g_g"] = J_glob.T @ r
        return out

    def solve_frame(
        self,
        obs_uv: np.ndarray,
        obs_sigma: np.ndarray,
        *,
        beta: np.ndarray | None = None,
        focal_px: float,
        cx: float,
        cy: float,
        init_state: dict[str, Any] | None = None,
        w_prev: np.ndarray | None = None,
        n_iters: int = 8,
        temporal_lambda: float = 0.25,
    ) -> dict[str, Any]:
        """Solve one frame's OpenXR-68 weights, head pose, and 2D gaze via Huber Gauss-Newton + active-set box."""
        beta_v = np.zeros(self.I.shape[0], dtype=np.float64) if beta is None else np.asarray(beta, dtype=np.float64)
        if init_state is not None:
            rvec = np.asarray(init_state["rvec"], dtype=np.float64).copy()
            tvec = np.asarray(init_state["tvec"], dtype=np.float64).copy()
            w60 = np.clip(np.asarray(init_state["w60"], dtype=np.float64).copy(), 0.0, 1.0)
            gaze = np.clip(np.asarray(init_state["gaze"], dtype=np.float64).copy(), -0.65, 0.65)
        else:
            X0 = self.eval_local_landmarks(beta_v, np.zeros(60), np.zeros(4))
            rvec, tvec = self._init_rigid_pose(obs_uv, obs_sigma, X0, focal_px, cx, cy)
            w60 = np.zeros(60, dtype=np.float64)
            gaze = np.zeros(4, dtype=np.float64)

        reproj_px = 999.0
        for _ in range(max(1, int(n_iters))):
            lin = self._linearize_frame(
                obs_uv, obs_sigma, beta_v, w60, gaze, rvec, tvec, focal_px, cx, cy,
                w_prev=w_prev, temporal_lambda=temporal_lambda,
            )
            H = lin["H_ll"]
            g = lin["g_l"]
            reproj_px = lin["reproj_px"]

            # Active-set [0, 1] box projection on w60 (indices 6..66): freeze clamped variables moving outward
            free = np.ones(70, dtype=bool)
            for i in range(60):
                if (w60[i] <= 1e-7 and g[6 + i] > 0.0) or (w60[i] >= 1.0 - 1e-7 and g[6 + i] < 0.0):
                    free[6 + i] = False
            fidx = np.flatnonzero(free)
            delta = np.zeros(70, dtype=np.float64)
            try:
                delta[fidx] = np.linalg.solve(H[np.ix_(fidx, fidx)] + 1e-4 * np.eye(len(fidx)), -g[fidx])
            except np.linalg.LinAlgError:
                break

            R_new = _rodrigues(np.clip(delta[:3], -0.35, 0.35)) @ _rodrigues(rvec)
            rvec = _rot_to_rodrigues(R_new)
            tvec = tvec + np.clip(delta[3:6], -0.2, 0.2)
            tvec[2] = max(0.15, float(tvec[2]))
            w60 = np.clip(w60 + np.clip(delta[6:66], -0.5, 0.5), 0.0, 1.0)
            gaze = np.clip(gaze + np.clip(delta[66:70], -0.3, 0.3), -0.65, 0.65)
            if float(np.linalg.norm(delta)) < 1e-4:
                break

        # Evaluate final 3D landmarks & apply strict lip-gap (> 4 mm) + sigma tongue gate!
        X_final = self.eval_local_landmarks(beta_v, w60, gaze)
        lip_gap_m = self.measure_lip_gap_m(X_final)
        face_sig = _finite_median(obs_sigma[self.face_mask]) if np.any(self.face_mask) else 999.0
        tongue_sig = _finite_median(obs_sigma[self.tongue_mask]) if np.any(self.tongue_mask) else 999.0
        tongue_accepted = bool(lip_gap_m > 0.004 and tongue_sig <= max(10.0, 1.8 * face_sig))
        if not tongue_accepted:
            w60[_TONGUE_SOLVED_POS] = 0.0

        # Assemble full OpenXR-68 vector + analytic EyesLook* lid-follow from solved gaze
        oxr68 = np.zeros(68, dtype=np.float32)
        oxr68[_SOLVED_EXPR_INDICES] = w60.astype(np.float32)
        lids = lid_follow_from_gaze(
            float(gaze[0]), float(gaze[1]), float(gaze[2]), float(gaze[3]),
            blink_l=float(w60[_BLINK_L_POS]), blink_r=float(w60[_BLINK_R_POS]),
        )
        for nm, val in lids.items():
            oxr68[_OXR_INDEX[nm]] = float(val)

        return {
            "oxr68": oxr68,
            "w60": w60,
            "rvec": rvec,
            "R_gnm": _rodrigues(rvec),
            "tvec": tvec,
            "gaze": gaze,  # (yaw_l, pitch_l, yaw_r, pitch_r) in radians
            "lip_gap_m": float(lip_gap_m),
            "tongue_accepted": tongue_accepted,
            "face_sigma": face_sig,
            "reproj_px": float(reproj_px),
        }

    def calibrate_identity_and_focal(
        self,
        obs_uv_seq: np.ndarray,
        obs_sigma_seq: np.ndarray,
        *,
        img_w: int,
        img_h: int,
        focal_init: float | None = None,
        n_beta_active: int = 32,
        n_rounds: int = 4,
    ) -> tuple[np.ndarray, float]:
        """Calibrate shared identity ``beta`` + focal length ``f`` over 12-24 diverse low-sigma keyframes via Schur complement."""
        n_f = int(obs_uv_seq.shape[0])
        cx, cy = 0.5 * float(img_w), 0.5 * float(img_h)
        f_cur = float(focal_init) if (focal_init is not None and focal_init > 1.0) else (
            math.hypot(float(img_w), float(img_h)) / (2.0 * math.tan(math.radians(30.0)))
        )
        f_prior = f_cur
        kb = min(int(n_beta_active), self.I.shape[0])
        beta = np.zeros(self.I.shape[0], dtype=np.float64)

        # Pick 12-24 lowest-sigma temporally spread keyframes
        med_sig = np.array([_finite_median(obs_sigma_seq[t, self.face_mask]) for t in range(n_f)], dtype=np.float64)
        valid_t = np.flatnonzero(np.isfinite(med_sig) & (med_sig < 30.0))
        if len(valid_t) == 0:
            return beta, f_cur
        sig_thresh = float(np.percentile(med_sig[valid_t], 65))
        good_t = valid_t[med_sig[valid_t] <= max(sig_thresh, 4.0)]
        if len(good_t) == 0:
            good_t = valid_t
        k_frames = min(len(good_t), max(1, min(24, len(good_t))))
        pick = good_t[np.linspace(0, len(good_t) - 1, k_frames).round().astype(np.int32)]

        # Initialize per-keyframe states
        states: list[dict[str, Any]] = []
        for t in pick:
            st = self.solve_frame(obs_uv_seq[t], obs_sigma_seq[t], beta=beta, focal_px=f_cur, cx=cx, cy=cy, n_iters=6)
            states.append(st)

        # Schur complement rounds eliminating per-keyframe 70-dim blocks to update (beta[:kb], focal)
        n_glob = kb + 1
        for _ in range(max(1, int(n_rounds))):
            S = np.zeros((n_glob, n_glob), dtype=np.float64)
            rhs = np.zeros(n_glob, dtype=np.float64)
            # Gaussian prior on beta (sigma=1.0) & weak prior on focal (sigma=0.35 * f_prior)
            for i in range(kb):
                S[i, i] += 1.0
                rhs[i] += beta[i]
            f_sig_norm = max(0.2, 0.35 * f_prior / 1000.0)
            S[kb, kb] += 1.0 / (f_sig_norm * f_sig_norm)
            rhs[kb] += (f_cur - f_prior) / 1000.0 / (f_sig_norm * f_sig_norm)

            for idx_k, t in enumerate(pick):
                st = states[idx_k]
                lin = self._linearize_frame(
                    obs_uv_seq[t], obs_sigma_seq[t], beta, st["w60"], st["gaze"],
                    st["rvec"], st["tvec"], f_cur, cx, cy,
                    include_beta=True, n_beta_active=kb, include_focal=True,
                )
                # Respect active-set [0, 1] box bounds on w60 during Schur elimination
                g_l_full = lin["g_l"]
                w_st = st["w60"]
                free = np.ones(70, dtype=bool)
                for i in range(60):
                    if (w_st[i] <= 1e-7 and g_l_full[6 + i] > 0.0) or (w_st[i] >= 1.0 - 1e-7 and g_l_full[6 + i] < 0.0):
                        free[6 + i] = False
                fidx = np.flatnonzero(free)
                H_ll = lin["H_ll"][np.ix_(fidx, fidx)] + 1e-3 * np.eye(len(fidx))
                H_gl = lin["H_gl"][:, fidx]
                try:
                    H_ll_inv_lg = np.linalg.solve(H_ll, H_gl.T)
                    H_ll_inv_g = np.linalg.solve(H_ll, g_l_full[fidx])
                except np.linalg.LinAlgError:
                    continue
                S += lin["H_gg"] - H_gl @ H_ll_inv_lg
                rhs += lin["g_g"] - H_gl @ H_ll_inv_g

            try:
                step = np.linalg.solve(S + 1e-3 * np.eye(n_glob), -rhs)
            except np.linalg.LinAlgError:
                break
            beta[:kb] = np.clip(beta[:kb] + np.clip(step[:kb], -1.0, 1.0), -3.5, 3.5)
            f_cur = float(np.clip(f_cur + float(np.clip(step[kb] * 1000.0, -0.35 * f_cur, 0.35 * f_cur)), 0.35 * f_prior, 3.0 * f_prior))

            # Refresh keyframe poses/expressions with updated (beta, f_cur)
            for idx_k, t in enumerate(pick):
                states[idx_k] = self.solve_frame(
                    obs_uv_seq[t], obs_sigma_seq[t], beta=beta, focal_px=f_cur, cx=cx, cy=cy,
                    init_state=states[idx_k], n_iters=3,
                )

        return beta, f_cur

    def calibrate_multiview_photos(
        self,
        views: list[dict[str, Any]],
        *,
        n_beta_active: int = 48,
        n_rounds: int = 4,
        outlier_reproj_px: float = 20.0,
    ) -> dict[str, Any]:
        """Jointly solve one shared GNM identity ``beta`` across 1-5 portrait/profile photos with per-view cameras.

        Each view keeps its own ``(R_gnm, tvec, w60, gaze, focal_px)`` so mixed cameras/resolutions and
        slight expression changes across frontal + side profiles constrain jaw, chin, nose, and skull depth
        without contaminating identity. Outlier side views exceeding ``outlier_reproj_px`` are dropped while
        always preserving the primary frontal view (index 0).
        """
        if not views:
            return {
                "beta": np.zeros(self.I.shape[0], dtype=np.float64),
                "views": [],
                "accepted_count": 0,
                "rejected_indices": [],
            }

        kb = min(int(n_beta_active), self.I.shape[0])
        beta = np.zeros(self.I.shape[0], dtype=np.float64)
        n_v = len(views)

        v_data: list[dict[str, Any]] = []
        for idx, vw in enumerate(views):
            w = max(16, int(vw.get("img_w") or 512))
            h = max(16, int(vw.get("img_h") or 512))
            f0 = vw.get("focal_init")
            f_init = float(f0) if (f0 is not None and float(f0) > 1.0) else (
                math.hypot(float(w), float(h)) / (2.0 * math.tan(math.radians(30.0)))
            )
            obs_uv = np.asarray(vw["obs_uv"], dtype=np.float64)
            obs_sig = np.asarray(vw["obs_sigma"], dtype=np.float64)
            st = self.solve_frame(
                obs_uv, obs_sig, beta=beta, focal_px=f_init, cx=0.5 * w, cy=0.5 * h, n_iters=8,
            )
            v_data.append({
                "index": int(vw.get("orig_index", idx)),
                "obs_uv": obs_uv,
                "obs_sigma": obs_sig,
                "img_w": w,
                "img_h": h,
                "cx": 0.5 * float(w),
                "cy": 0.5 * float(h),
                "focal_prior": f_init,
                "focal_px": f_init,
                "state": st,
                "accepted": True,
            })

        # Pre-screen gross outlier secondary views BEFORE round 0 so corrupted photos never pollute beta/focal
        if n_v > 1:
            for vd in v_data[1:]:
                diag = math.hypot(float(vd["img_w"]), float(vd["img_h"]))
                pre_thresh = max(float(outlier_reproj_px) * 1.6, 0.032 * diag)
                rp = float(vd["state"].get("reproj_px", 1e9))
                if (not math.isfinite(rp)) or rp > pre_thresh:
                    vd["accepted"] = False

        # Multi-round Schur-complement bundle adjustment eliminating per-view (70 frame + 1 focal) blocks -> shared beta
        for rnd in range(max(1, int(n_rounds))):
            S = np.eye(kb, dtype=np.float64)  # Gaussian identity prior beta ~ N(0, I)
            rhs = beta[:kb].copy()
            view_updates: list[tuple[int, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []

            for vd in v_data:
                if not vd["accepted"]:
                    continue
                st = vd["state"]
                lin = self._linearize_frame(
                    vd["obs_uv"], vd["obs_sigma"], beta, st["w60"], st["gaze"],
                    st["rvec"], st["tvec"], vd["focal_px"], vd["cx"], vd["cy"],
                    include_beta=True, n_beta_active=kb, include_focal=True,
                )
                # Partition globals into shared beta (kb) and per-view focal (1) merged with local 70-dim block -> 71-dim
                g_l_full = lin["g_l"]
                w_st = st["w60"]
                free = np.ones(70, dtype=bool)
                for i in range(60):
                    if (w_st[i] <= 1e-7 and g_l_full[6 + i] > 0.0) or (w_st[i] >= 1.0 - 1e-7 and g_l_full[6 + i] < 0.0):
                        free[6 + i] = False
                fidx = np.flatnonzero(free)
                n_loc = len(fidx)

                H_gg = lin["H_gg"]
                H_gl = lin["H_gl"]
                g_g = lin["g_g"]

                # Assemble augmented per-view block [local_free (n_loc), focal (1)]
                H_bb = H_gg[:kb, :kb]
                g_b = g_g[:kb]

                H_uu = np.zeros((n_loc + 1, n_loc + 1), dtype=np.float64)
                H_uu[:n_loc, :n_loc] = lin["H_ll"][np.ix_(fidx, fidx)] + 1e-3 * np.eye(n_loc)
                H_uu[:n_loc, n_loc] = H_gl[kb, fidx]
                H_uu[n_loc, :n_loc] = H_gl[kb, fidx]
                f_sig_norm = max(0.2, 0.35 * vd["focal_prior"] / 1000.0)
                f_inv2 = 1.0 / (f_sig_norm * f_sig_norm)
                H_uu[n_loc, n_loc] = H_gg[kb, kb] + f_inv2 + 1e-3

                H_bu = np.zeros((kb, n_loc + 1), dtype=np.float64)
                H_bu[:, :n_loc] = H_gl[:kb, fidx]
                H_bu[:, n_loc] = H_gg[:kb, kb]

                g_u = np.zeros(n_loc + 1, dtype=np.float64)
                g_u[:n_loc] = g_l_full[fidx]
                g_u[n_loc] = g_g[kb] + ((vd["focal_px"] - vd["focal_prior"]) / 1000.0) * f_inv2

                try:
                    H_uu_inv_ub = np.linalg.solve(H_uu, H_bu.T)
                    H_uu_inv_gu = np.linalg.solve(H_uu, g_u)
                except np.linalg.LinAlgError:
                    continue

                # Slightly up-weight primary view on final rounds only if views disagree; otherwise equal precision weight
                S += H_bb - H_bu @ H_uu_inv_ub
                rhs += g_b - H_bu @ H_uu_inv_gu
                view_updates.append((vd["index"], H_uu_inv_ub[-1, :], np.array([H_uu_inv_gu[-1]]), np.empty(0), np.empty(0)))

            try:
                step_beta = np.linalg.solve(S + 1e-3 * np.eye(kb), -rhs)
            except np.linalg.LinAlgError:
                break
            d_beta = np.clip(step_beta, -1.0, 1.0)
            beta[:kb] = np.clip(beta[:kb] + d_beta, -3.5, 3.5)

            # Back-substitute per-view focal update & refresh pose/expression
            f_step_map = {idx: float(-(row @ d_beta + float(val[0]))) for idx, row, val, _, _ in view_updates}
            for vd in v_data:
                if not vd["accepted"]:
                    continue
                df_norm = f_step_map.get(vd["index"], 0.0)
                f_new = vd["focal_px"] + float(np.clip(df_norm * 1000.0, -0.35 * vd["focal_px"], 0.35 * vd["focal_px"]))
                vd["focal_px"] = float(np.clip(f_new, 0.35 * vd["focal_prior"], 3.0 * vd["focal_prior"]))
                vd["state"] = self.solve_frame(
                    vd["obs_uv"], vd["obs_sigma"], beta=beta,
                    focal_px=vd["focal_px"], cx=vd["cx"], cy=vd["cy"],
                    init_state=vd["state"], n_iters=4,
                )

            # Reject outlier secondary views after round 1 (never reject primary frontal view 0)
            if rnd == 1 and n_v > 1:
                for vd in v_data[1:]:
                    if vd["accepted"]:
                        diag = math.hypot(float(vd["img_w"]), float(vd["img_h"]))
                        norm_thresh = min(65.0, max(float(outlier_reproj_px), 0.020 * diag))
                        if not math.isfinite(vd["state"]["reproj_px"]) or vd["state"]["reproj_px"] > norm_thresh:
                            vd["accepted"] = False

        # Final high-iteration pose/expression solve per accepted view + yaw estimation
        R_cam_neutral = np.diag((1.0, -1.0, -1.0))
        out_views: list[dict[str, Any]] = []
        rejected: list[int] = []
        for vd in v_data:
            st = self.solve_frame(
                vd["obs_uv"], vd["obs_sigma"], beta=beta,
                focal_px=vd["focal_px"], cx=vd["cx"], cy=vd["cy"],
                init_state=vd["state"], n_iters=8,
            )
            R_rel = R_cam_neutral.T @ st["R_gnm"]
            # GNM Y-up +Z-fwd: head yaw around +Y maps +Z to (sin(yaw), 0, cos(yaw))
            yaw_deg = math.degrees(math.atan2(float(R_rel[0, 2]), float(R_rel[2, 2])))
            if not vd["accepted"]:
                rejected.append(vd["index"])
            out_views.append({
                "index": vd["index"],
                "accepted": bool(vd["accepted"]),
                "R_gnm": st["R_gnm"],
                "tvec": st["tvec"],
                "focal_px": float(vd["focal_px"]),
                "cx": float(vd["cx"]),
                "cy": float(vd["cy"]),
                "width": int(vd["img_w"]),
                "height": int(vd["img_h"]),
                "yaw_deg": round(yaw_deg, 2),
                "reproj_px": round(float(st["reproj_px"]), 2),
                "oxr68": st["oxr68"],
                "gaze": st["gaze"],
                "lip_gap_m": float(st["lip_gap_m"]),
                "tongue_accepted": bool(st["tongue_accepted"]),
            })

        return {
            "beta": beta,
            "views": out_views,
            "accepted_count": sum(1 for v in out_views if v["accepted"]),
            "rejected_indices": rejected,
        }

    def solve_sequence(
        self,
        obs_uv_seq: np.ndarray,
        obs_sigma_seq: np.ndarray,
        *,
        img_w: int,
        img_h: int,
        focal_init: float | None = None,
        calibrate: bool = True,
        n_beta_active: int = 32,
        warm_iters: int = 3,
        fps: float = 30.0,
        smoothing: str = "ADAPTIVE",
        smoothing_strength: float = 1.0,
    ) -> dict[str, Any]:
        """Calibrate identity + focal once, track warm-started, then apply zero-phase adaptive smoothing."""
        uv_arr = np.asarray(obs_uv_seq, dtype=np.float64)
        sig_arr = np.asarray(obs_sigma_seq, dtype=np.float64)
        n_f = int(uv_arr.shape[0])
        cx, cy = 0.5 * float(img_w), 0.5 * float(img_h)

        if calibrate and n_f >= 1:
            beta, focal_px = self.calibrate_identity_and_focal(
                uv_arr, sig_arr, img_w=img_w, img_h=img_h, focal_init=focal_init, n_beta_active=n_beta_active,
            )
        else:
            beta = np.zeros(self.I.shape[0], dtype=np.float64)
            focal_px = float(focal_init) if (focal_init is not None and focal_init > 1.0) else (
                math.hypot(float(img_w), float(img_h)) / (2.0 * math.tan(math.radians(30.0)))
            )

        # Clip-level sigma baseline for outlier frame rejection ("drop frame when median sigma doubles")
        frame_med_sig = np.array([_finite_median(sig_arr[t, self.face_mask]) for t in range(n_f)], dtype=np.float64)
        finite_s = frame_med_sig[np.isfinite(frame_med_sig) & (frame_med_sig > 0.0) & (frame_med_sig < 900.0)]
        clip_med_sig = float(np.median(finite_s)) if len(finite_s) else 3.0
        drop_sig_thresh = max(12.0, 2.0 * clip_med_sig)

        oxr_out = np.zeros((n_f, 68), dtype=np.float32)
        gaze_out = np.zeros((n_f, 2, 2), dtype=np.float32)
        R_head_bl = np.broadcast_to(np.eye(3, dtype=np.float64), (n_f, 3, 3)).copy()
        R_valid = np.zeros(n_f, dtype=bool)
        face_conf = np.zeros(n_f, dtype=np.float32)
        tongue_accepted_n = 0

        # GNM Y-up +Z-fwd -> Blender Z-up -Y-fwd basis change A
        A_gnm_to_bl = np.array(((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)), dtype=np.float64)
        # Right-handed OpenCV camera (+X right, +Y down, +Z fwd) facing GNM head (+X left=img right, +Y up=-Y_cam, +Z nose=-Z_cam):
        # neutral facing camera has R_cam_neutral = diag(+1, -1, -1) (180 deg around X, det=+1)
        R_cam_neutral = np.diag((1.0, -1.0, -1.0))

        prev_state = None
        for t in range(n_f):
            if not np.isfinite(frame_med_sig[t]) or frame_med_sig[t] > drop_sig_thresh:
                if prev_state is not None:
                    oxr_out[t] = prev_state["oxr68"]
                    g = prev_state["gaze"]
                    gaze_out[t] = [[g[0], g[1]], [g[2], g[3]]]
                face_conf[t] = 0.0
                continue

            st = self.solve_frame(
                uv_arr[t], sig_arr[t],
                beta=beta, focal_px=focal_px, cx=cx, cy=cy,
                init_state=prev_state,
                w_prev=prev_state["w60"] if prev_state is not None else None,
                n_iters=warm_iters if prev_state is not None else 8,
            )
            prev_state = st
            oxr_out[t] = st["oxr68"]
            g = st["gaze"]
            gaze_out[t] = [[g[0], g[1]], [g[2], g[3]]]
            # Convert relative head rotation from camera-facing neutral into Blender Z-up
            R_rel_gnm = R_cam_neutral.T @ st["R_gnm"]
            R_head_bl[t] = A_gnm_to_bl @ R_rel_gnm @ A_gnm_to_bl.T
            R_valid[t] = True
            face_conf[t] = float(np.clip(1.0 - (frame_med_sig[t] / max(1.0, drop_sig_thresh)) * 0.5, 0.2, 1.0))
            if st["tongue_accepted"]:
                tongue_accepted_n += 1

        # Zero-phase region-adaptive temporal stabilization (blink/wink/saccade/speech-preserving)
        smooth_mode = str(smoothing or "ADAPTIVE").strip().upper()
        smooth_st = float(np.clip(float(smoothing_strength), 0.0, 1.0))
        smooth_stats: dict[str, Any] = {
            "preset": "NONE",
            "jitter_before": 0.0,
            "jitter_after": 0.0,
            "jitter_reduction_pct": 0.0,
            "blink_peaks_total": 0,
            "blink_peaks_preserved": 0,
            "max_blink_peak_drift_frames": 0,
        }
        if n_f >= 3 and smooth_mode != "NONE" and smooth_st > 1e-6:
            from .face_smooth import compare_face_jitter, stabilize_gaze_rad, stabilize_head_rotations, stabilize_openxr68

            oxr_raw_copy = oxr_out.copy()
            oxr_out, smooth_stats = stabilize_openxr68(
                oxr_out, fps=fps, preset=smooth_mode, strength=smooth_st, confidence=face_conf,
            )
            gaze_out = stabilize_gaze_rad(
                gaze_out, fps=fps, preset=smooth_mode, strength=smooth_st, confidence=face_conf,
            )
            # Re-derive analytic EyesLook* lid-follow from stabilized gaze + blinks so lids & eyes stay locked
            bl_i = _OXR_INDEX["EyesClosedL"]
            br_i = _OXR_INDEX["EyesClosedR"]
            for t in range(n_f):
                lids = lid_follow_from_gaze(
                    float(gaze_out[t, 0, 0]), float(gaze_out[t, 0, 1]),
                    float(gaze_out[t, 1, 0]), float(gaze_out[t, 1, 1]),
                    blink_l=float(oxr_out[t, bl_i]), blink_r=float(oxr_out[t, br_i]),
                )
                for nm, val in lids.items():
                    oxr_out[t, _OXR_INDEX[nm]] = float(val)
            # Measure final telemetry AFTER lid-follow reconstruction
            raw_map = {OPENXR_68_EXPRESSIONS[j]: oxr_raw_copy[:, j].astype(np.float64) for j in range(68)}
            out_map = {OPENXR_68_EXPRESSIONS[j]: oxr_out[:, j].astype(np.float64) for j in range(68)}
            smooth_stats.update(compare_face_jitter(raw_map, out_map))
            R_head_bl = stabilize_head_rotations(
                R_head_bl, fps=fps, preset=smooth_mode, strength=smooth_st, valid=R_valid,
            )

        return {
            "oxr68": oxr_out,
            "gaze": gaze_out,
            "head_rot_bl": R_head_bl,
            "head_rot_valid": R_valid,
            "face_conf": face_conf,
            "beta": beta,
            "focal_px": float(focal_px),
            "tongue_status": "glr_small",
            "tongue_observed_pct": round(100.0 * float(tongue_accepted_n) / max(1, n_f), 1),
            "smoothing": str(smooth_stats.get("preset", smooth_mode)),
            "face_jitter_before": float(smooth_stats.get("jitter_before", 0.0)),
            "face_jitter_after": float(smooth_stats.get("jitter_after", 0.0)),
            "face_jitter_reduction_pct": float(smooth_stats.get("jitter_reduction_pct", 0.0)),
            "blink_peaks_total": int(smooth_stats.get("blink_peaks_total", 0)),
            "blink_peaks_preserved": int(smooth_stats.get("blink_peaks_preserved", 0)),
            "face_blink_peaks_total": int(smooth_stats.get("blink_peaks_total", 0)),
            "face_blink_peaks_preserved": int(smooth_stats.get("blink_peaks_preserved", 0)),
            "face_max_blink_peak_drift_frames": int(smooth_stats.get("max_blink_peak_drift_frames", 0)),
        }
