# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 31-slider millimeter anatomical deformation & coupled decoupling solver (zero bpy/SciPy).

Computes smooth C1/C2 mesh-Laplacian harmonic deformation fields calibrated in exact physical millimeters
directly on Google GNM v4.0 (17.8K verts + anatomical vertex groups), bundled CC0 Realistic Head, or
fallback quad head meshes across macOS, Windows, and Linux:
- 31 base anatomical sliders across skull, eyes, ears, nose, cheeks/mouth, and jaw/chin/neck;
- 10 unilateral sliders supporting independent ``_left`` / ``_right`` asymmetric shaping;
- Exact millimeter gauge normalization (``+6 mm`` moves the anatomical feature gauge by ``+0.006 m``);
- Coupled cross-influence ``link`` matrix solve so ``keep_sliders`` holds neighboring anatomy steady;
- Rigid eyeball translation (preserving spherical corneas + eye-bone alignment) & oral-cavity safety damping;
- Step-halving fold/sharpness guard preventing inverted triangles or pinched seams.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .sliders_spec import (
    SLIDER_BY_NAME,
    normalize_slider_name,
    validate_keep_sliders,
    validate_sliders_mm,
)


def _extract_edges(faces: Any, n_verts: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build vectorized undirected edge list ``(e0, e1, deg)`` from quads or tris."""
    if faces is None or len(faces) == 0 or n_verts <= 0:
        return np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32), np.ones(n_verts, dtype=np.float64)
    a0: list[np.ndarray] = []
    a1: list[np.ndarray] = []
    if isinstance(faces, np.ndarray) and faces.ndim == 2 and faces.shape[1] in (3, 4):
        k = faces.shape[1]
        for i in range(k):
            j = (i + 1) % k
            a0.append(faces[:, i].astype(np.int32))
            a1.append(faces[:, j].astype(np.int32))
            a0.append(faces[:, j].astype(np.int32))
            a1.append(faces[:, i].astype(np.int32))
    else:
        u_l, v_l = [], []
        for f in faces:
            nf = len(f)
            for i in range(nf):
                p, q = int(f[i]), int(f[(i + 1) % nf])
                u_l.append(p)
                v_l.append(q)
                u_l.append(q)
                v_l.append(p)
        a0.append(np.asarray(u_l, dtype=np.int32))
        a1.append(np.asarray(v_l, dtype=np.int32))
    e0 = np.concatenate(a0) if a0 else np.zeros(0, dtype=np.int32)
    e1 = np.concatenate(a1) if a1 else np.zeros(0, dtype=np.int32)
    deg = np.maximum(np.bincount(e0, minlength=n_verts).astype(np.float64), 1.0)
    return e0, e1, deg


def _harmonic_smooth_weights(
    w_init: np.ndarray,
    free_mask: np.ndarray,
    e0: np.ndarray,
    e1: np.ndarray,
    deg: np.ndarray,
    *,
    iters: int = 10,
    handle_pin: np.ndarray | None = None,
) -> np.ndarray:
    """Relax scalar weights via vectorized Jacobi umbrella Laplacian inside ``free_mask`` for C1/C2 smoothness."""
    w = np.clip(np.asarray(w_init, dtype=np.float64), 0.0, 1.0).copy()
    if len(e0) == 0 or iters <= 0:
        return w
    nv = len(w)
    free = np.asarray(free_mask, dtype=bool)
    pin = np.asarray(handle_pin, dtype=bool) if handle_pin is not None else np.zeros(nv, dtype=bool)
    for _ in range(int(iters)):
        avg = np.bincount(e0, weights=w[e1], minlength=nv) / deg
        w = np.where(free, 0.35 * w + 0.65 * avg, 0.0)
        if np.any(pin):
            w[pin] = np.maximum(w[pin], w_init[pin])
    return np.clip(w, 0.0, 1.0)


def _vg_arr(vgroups: dict[str, np.ndarray] | None, name: str, nv: int) -> np.ndarray:
    if not vgroups or name not in vgroups:
        return np.zeros(nv, dtype=np.float64)
    arr = np.asarray(vgroups[name], dtype=np.float64)
    if len(arr) != nv:
        return np.zeros(nv, dtype=np.float64)
    return np.clip(arr, 0.0, 1.0)


def _measure_head_frame(
    verts: np.ndarray,
    vgroups: dict[str, np.ndarray] | None = None,
    *,
    eye_centers: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, Any]:
    """Measure key anatomical anchors in Blender head space (Z-up, -Y-forward, +X character left)."""
    v = np.asarray(verts, dtype=np.float64)
    nv = len(v)
    skin_m = _vg_arr(vgroups, "skin", nv)
    has_skin = bool(np.any(skin_m > 0.5))
    ext = v[skin_m > 0.5] if has_skin else v
    if len(ext) < 8:
        ext = v

    x, y, z = v[:, 0], v[:, 1], v[:, 2]
    z_min, z_max = float(ext[:, 2].min()), float(ext[:, 2].max())
    # If full body or long neck/collar mesh is passed, isolate cranial region from crown downward for head width/height
    raw_span_z = max(0.12, z_max - z_min)
    upper_probe = ext[ext[:, 2] >= z_max - min(0.24, 0.22 * raw_span_z if raw_span_z > 0.6 else raw_span_z)]
    if len(upper_probe) < 8:
        upper_probe = ext
    x_min, x_max = float(upper_probe[:, 0].min()), float(upper_probe[:, 0].max())
    y_min, y_max = float(upper_probe[:, 1].min()), float(upper_probe[:, 1].max())
    head_w = max(0.08, x_max - x_min)
    head_d = max(0.10, y_max - y_min)
    # Cap cranial/facial height relative to head width so long neck collars never drag eye_z/mouth_z downward!
    head_h = max(0.12, min(raw_span_z, 1.48 * head_w))
    z_face_bot = z_max - head_h
    cx = 0.5 * (x_min + x_max)
    cy = 0.5 * (y_min + y_max)

    # Eye centers (prefer GNM left_eye/right_eye vertex groups, then explicit child eye centers, else crown-anchored ratios)
    le_m = _vg_arr(vgroups, "left_eye", nv)
    re_m = _vg_arr(vgroups, "right_eye", nv)
    if np.any(le_m > 0.5) and np.any(re_m > 0.5):
        eye_l = np.mean(v[le_m > 0.5], axis=0)
        eye_r = np.mean(v[re_m > 0.5], axis=0)
        eye_z = 0.5 * float(eye_l[2] + eye_r[2])
        eye_x = 0.5 * float(abs(eye_l[0] - cx) + abs(eye_r[0] - cx))
        eye_y = 0.5 * float(eye_l[1] + eye_r[1])
    elif eye_centers is not None and len(eye_centers) == 2:
        eye_l = np.asarray(eye_centers[0], dtype=np.float64).reshape(3)
        eye_r = np.asarray(eye_centers[1], dtype=np.float64).reshape(3)
        eye_z = 0.5 * float(eye_l[2] + eye_r[2])
        eye_x = max(0.018, 0.5 * float(abs(eye_l[0] - cx) + abs(eye_r[0] - cx)))
        eye_y = 0.5 * float(eye_l[1] + eye_r[1])
    else:
        # Anchor off cranial crown z_max (immune to neck length!)
        eye_z = z_max - 0.43 * head_h
        eye_x = 0.21 * head_w
        eye_y = y_min + 0.14 * head_d
        eye_l = np.array((cx + eye_x, eye_y, eye_z), dtype=np.float64)
        eye_r = np.array((cx - eye_x, eye_y, eye_z), dtype=np.float64)

    # Nose tip (prefer nose_region frontmost point)
    nose_m = _vg_arr(vgroups, "nose_region", nv)
    if np.any(nose_m > 0.5):
        n_pts = v[nose_m > 0.5]
        tip_i = int(np.argmin(n_pts[:, 1]))
        nose_tip = n_pts[tip_i]
    else:
        mid = ext[(np.abs(ext[:, 0] - cx) < 0.12 * head_w) & (ext[:, 2] > z_face_bot + 0.30 * head_h) & (ext[:, 2] < eye_z - 0.02 * head_h)]
        nose_tip = mid[int(np.argmin(mid[:, 1]))] if len(mid) else np.array((cx, y_min, eye_z - 0.14 * head_h))

    # Mouth center
    ul_m = _vg_arr(vgroups, "upper_lip", nv)
    ll_m = _vg_arr(vgroups, "lower_lip", nv)
    if np.any(ul_m > 0.5) and np.any(ll_m > 0.5):
        lip_pts = v[(ul_m > 0.5) | (ll_m > 0.5)]
        mouth_z = float(np.median(lip_pts[:, 2]))
        mouth_y = float(np.percentile(lip_pts[:, 1], 15))
        mouth_half_w = max(0.018, 0.5 * float(lip_pts[:, 0].max() - lip_pts[:, 0].min()))
    else:
        mouth_z = eye_z - 0.27 * head_h
        mouth_y = float(nose_tip[1]) + 0.012
        mouth_half_w = 0.17 * head_w

    # Chin bottom/front
    chin_band = ext[
        (np.abs(ext[:, 0] - cx) < 0.16 * head_w)
        & (ext[:, 1] < cy - 0.10 * head_d)
        & (ext[:, 2] < mouth_z - 0.01)
        & (ext[:, 2] >= z_face_bot - 0.04 * head_h)
    ]
    if len(chin_band) >= 4:
        chin_z = float(np.percentile(chin_band[:, 2], 12))
        chin_y = float(np.percentile(chin_band[:, 1], 15))
    else:
        chin_z = mouth_z - 0.16 * head_h
        chin_y = mouth_y + 0.008

    # Ears
    ear_m = _vg_arr(vgroups, "ears", nv)
    if np.any(ear_m > 0.5):
        ep = v[ear_m > 0.5]
        ear_z = float(np.median(ep[:, 2]))
        ear_y = float(np.median(ep[:, 1]))
        ear_x = float(np.percentile(np.abs(ep[:, 0] - cx), 75))
    else:
        ear_z = eye_z - 0.06 * head_h
        ear_y = cy + 0.04 * head_d
        ear_x = 0.48 * head_w

    # Internal anatomy protection masks (distinguish lower mandible teeth+tongue vs immovable maxilla/upper teeth!)
    eye_all = np.clip(
        le_m + re_m + _vg_arr(vgroups, "eye_interiors", nv) + _vg_arr(vgroups, "eye_exteriors", nv),
        0.0, 1.0,
    )
    oral_lower = np.clip(
        _vg_arr(vgroups, "lower_teeth_and_gums", nv) + 0.5 * _vg_arr(vgroups, "tongue", nv),
        0.0, 1.0,
    )
    oral_all = np.clip(
        _vg_arr(vgroups, "teeth", nv)
        + _vg_arr(vgroups, "gums", nv)
        + _vg_arr(vgroups, "upper_teeth_and_gums", nv)
        + _vg_arr(vgroups, "lower_teeth_and_gums", nv)
        + _vg_arr(vgroups, "tongue", nv)
        + _vg_arr(vgroups, "mouth_sock", nv),
        0.0, 1.0,
    )
    skin_ext = np.clip(skin_m * (1.0 - oral_all) if has_skin else (1.0 - eye_all) * (1.0 - oral_all), 0.0, 1.0)

    return {
        "nv": nv,
        "cx": cx, "cy": cy,
        "x_min": x_min, "x_max": x_max,
        "y_min": y_min, "y_max": y_max,
        "z_min": z_face_bot, "z_max": z_max, "z_mesh_min": z_min,
        "head_w": head_w, "head_h": head_h, "head_d": head_d,
        "eye_l": eye_l, "eye_r": eye_r, "eye_z": eye_z, "eye_x": eye_x, "eye_y": eye_y,
        "oral_lower": oral_lower,
        "nose_tip": nose_tip, "nose_z": float(nose_tip[2]), "nose_y": float(nose_tip[1]),
        "mouth_z": mouth_z, "mouth_y": mouth_y, "mouth_half_w": mouth_half_w,
        "chin_z": chin_z, "chin_y": chin_y,
        "ear_x": ear_x, "ear_y": ear_y, "ear_z": ear_z,
        "skin_ext": skin_ext, "eye_all": eye_all, "oral_all": oral_all,
        "le_m": le_m, "re_m": re_m, "ear_m": ear_m, "nose_m": nose_m,
        "ul_m": ul_m, "ll_m": ll_m,
        "brow_l": _vg_arr(vgroups, "left_brow_region", nv),
        "brow_r": _vg_arr(vgroups, "right_brow_region", nv),
        "cheek_l": _vg_arr(vgroups, "left_cheek_region", nv),
        "cheek_r": _vg_arr(vgroups, "right_cheek_region", nv),
        "eye_sock": _vg_arr(vgroups, "eye_sockets", nv),
    }


def _side_mask(x_rel: np.ndarray, side: str, half_w: float) -> np.ndarray:
    """Smooth left (+X) / right (-X) weighting avoiding hard centerline creases."""
    if side == "BOTH":
        return np.ones_like(x_rel)
    band = max(0.012, 0.14 * half_w)
    if side == "LEFT":
        return np.clip((x_rel + 0.15 * band) / band, 0.0, 1.0)
    return np.clip((-x_rel + 0.15 * band) / band, 0.0, 1.0)


def _build_slider_unit_field(
    verts: np.ndarray,
    frame: dict[str, Any],
    base_name: str,
    side: str,
    e0: np.ndarray,
    e1: np.ndarray,
    deg: np.ndarray,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Build a unit-mm displacement field ``D (N, 3)`` (in meters per 1 mm) and gauge descriptor."""
    v = np.asarray(verts, dtype=np.float64)
    nv = len(v)
    x = v[:, 0] - frame["cx"]
    y = v[:, 1] - frame["cy"]
    z = v[:, 2]
    hw, hh, hd = frame["head_w"], frame["head_h"], frame["head_d"]
    skin = frame["skin_ext"]
    front = np.clip(-(v[:, 1] - frame["cy"]) / max(0.03, 0.35 * hd), 0.0, 1.0)
    sx = np.sign(x)
    sx = np.where(np.abs(x) < 1e-5, 0.0, sx)
    s_mask = _side_mask(x, side, hw)

    def _gauss(val: np.ndarray, mu: float, sig: float) -> np.ndarray:
        return np.exp(-0.5 * ((val - mu) / max(1e-4, sig)) ** 2)

    # Compute raw spatial weight & unit direction vector per slider
    disp = np.zeros((nv, 3), dtype=np.float64)
    eye_l_d = np.zeros(3, dtype=np.float64)
    eye_r_d = np.zeros(3, dtype=np.float64)
    gauge_kind = "mean_dir"
    gauge_dir = np.array((0.0, -1.0, 0.0), dtype=np.float64)
    w_raw = np.zeros(nv, dtype=np.float64)

    ez, ex, ey = frame["eye_z"], frame["eye_x"], frame["eye_y"]
    nz, ny = frame["nose_z"], frame["nose_y"]
    mz, my, mhw = frame["mouth_z"], frame["mouth_y"], frame["mouth_half_w"]
    cz, cy_c = frame["chin_z"], frame["chin_y"]
    ear_x, ear_y, ear_z = frame["ear_x"], frame["ear_y"], frame["ear_z"]

    if base_name == "head_height":
        w_raw = np.clip((z - ez) / max(0.04, frame["z_max"] - ez), 0.0, 1.0) ** 1.3 * skin
        disp[:, 2] = w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, 1.0))

    elif base_name == "head_width":
        z_m = np.clip((z - (cz + 0.05 * hh)) / (0.28 * hh), 0.0, 1.0)
        lat = np.clip(np.abs(x) / max(0.03, 0.45 * hw), 0.0, 1.0)
        w_raw = z_m * lat * s_mask * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "head_depth":
        z_m = np.clip((z - (cz + 0.08 * hh)) / (0.25 * hh), 0.0, 1.0)
        back = np.clip((v[:, 1] - frame["cy"]) / max(0.03, 0.40 * hd), 0.0, 1.0)
        w_raw = z_m * back * skin
        disp[:, 1] = w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 1.0, 0.0))

    elif base_name == "forehead_forward":
        w_raw = _gauss(z, ez + 0.22 * hh, 0.11 * hh) * _gauss(x, 0.0, 0.34 * hw) * front * skin
        disp[:, 1] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "brow_forward":
        brow_vg = np.clip(frame["brow_l"] + frame["brow_r"], 0.0, 1.0)
        geom = _gauss(z, ez + 0.095 * hh, 0.045 * hh) * _gauss(x, 0.0, 0.32 * hw) * front
        w_raw = (0.55 * brow_vg + 0.45 * geom if np.any(brow_vg > 0.5) else geom) * skin
        disp[:, 1] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "temple_width":
        w_raw = _gauss(z, ez + 0.11 * hh, 0.09 * hh) * _gauss(np.abs(x), 0.40 * hw, 0.14 * hw) * _gauss(y, -0.08 * hd, 0.26 * hd) * s_mask * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "eye_size":
        w_l = _gauss(z, ez, 0.055 * hh) * _gauss(x, ex, 0.11 * hw) * front * skin
        w_r = _gauss(z, ez, 0.055 * hh) * _gauss(x, -ex, 0.11 * hw) * front * skin
        w_raw = np.maximum(w_l, w_r)
        # Radial expansion around each eye center
        rl = np.column_stack((x - ex, np.zeros(nv), z - ez))
        rr = np.column_stack((x + ex, np.zeros(nv), z - ez))
        rl /= np.maximum(np.linalg.norm(rl, axis=1, keepdims=True), 1e-4)
        rr /= np.maximum(np.linalg.norm(rr, axis=1, keepdims=True), 1e-4)
        disp = rl * w_l[:, None] + rr * w_r[:, None]
        gauge_kind = "radial_eye"

    elif base_name == "eye_open":
        eye_band = _gauss(np.abs(x), ex, 0.10 * hw) * _gauss(z, ez, 0.045 * hh) * front * skin
        w_raw = eye_band
        lid_sign = np.tanh((z - ez) / max(0.003, 0.015 * hh))
        disp[:, 2] = lid_sign * w_raw
        gauge_kind = "eye_open_z"

    elif base_name == "eye_distance":
        w_l = _gauss(z, ez, 0.08 * hh) * _gauss(x, ex, 0.13 * hw) * front * skin
        w_r = _gauss(z, ez, 0.08 * hh) * _gauss(x, -ex, 0.13 * hw) * front * skin
        w_raw = np.maximum(w_l, w_r)
        disp[:, 0] = w_l - w_r
        # Exact physical target per +1.0 mm IPD change: +0.5 mm left (+X), -0.5 mm right (-X)
        eye_l_d[0] = 0.0005
        eye_r_d[0] = -0.0005
        gauge_kind = "bilateral_x"

    elif base_name == "eye_height":
        w_l = _gauss(z, ez, 0.08 * hh) * _gauss(x, ex, 0.13 * hw) * front * skin
        w_r = _gauss(z, ez, 0.08 * hh) * _gauss(x, -ex, 0.13 * hw) * front * skin
        if side == "LEFT":
            w_raw = w_l
            eye_l_d[2] = 0.001
        elif side == "RIGHT":
            w_raw = w_r
            eye_r_d[2] = 0.001
        else:
            w_raw = np.maximum(w_l, w_r)
            eye_l_d[2] = 0.001
            eye_r_d[2] = 0.001
        disp[:, 2] = w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, 1.0))

    elif base_name in ("ear_size", "ear_flare", "ear_height"):
        ear_vg = frame["ear_m"]
        geom = _gauss(z, ear_z, 0.13 * hh) * _gauss(np.abs(x), ear_x, 0.15 * hw) * _gauss(v[:, 1], ear_y, 0.18 * hd)
        w_raw = (np.maximum(ear_vg, 0.45 * geom) if np.any(ear_vg > 0.5) else geom) * s_mask * skin
        if base_name == "ear_size":
            rad = np.column_stack((sx * np.maximum(0.0, np.abs(x) - 0.80 * ear_x), v[:, 1] - ear_y, z - ear_z))
            rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-4)
            disp = rad * w_raw[:, None]
            gauge_kind = "radial_ear"
        elif base_name == "ear_flare":
            disp[:, 0] = sx * w_raw
            gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"
        else:  # ear_height
            disp[:, 2] = w_raw
            gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, 1.0))

    elif base_name == "nose_width":
        geom = _gauss(z, nz - 0.01 * hh, 0.055 * hh) * _gauss(x, 0.0, 0.14 * hw) * front
        w_raw = (np.maximum(0.75 * frame["nose_m"] * _gauss(z, nz, 0.065 * hh), geom) if np.any(frame["nose_m"] > 0.5) else geom) * s_mask * skin
        disp[:, 0] = sx * np.clip(np.abs(x) / max(0.008, 0.07 * hw), 0.0, 1.0) * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "nose_forward":
        geom = _gauss(z, nz + 0.03 * hh, 0.08 * hh) * _gauss(x, 0.0, 0.11 * hw) * front
        w_raw = (0.65 * frame["nose_m"] + 0.35 * geom if np.any(frame["nose_m"] > 0.5) else geom) * skin
        disp[:, 1] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "nose_tip_up":
        w_raw = _gauss(z, nz, 0.048 * hh) * _gauss(x, 0.0, 0.095 * hw) * front * skin
        disp[:, 2] = w_raw
        disp[:, 1] = 0.25 * w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, 1.0))

    elif base_name == "nose_tip_width":
        w_raw = _gauss(z, nz, 0.040 * hh) * _gauss(x, 0.0, 0.095 * hw) * front * skin
        disp[:, 0] = sx * np.clip(np.abs(x) / max(0.006, 0.055 * hw), 0.0, 1.0) * w_raw
        gauge_kind = "bilateral_x"

    elif base_name == "nose_length":
        w_raw = _gauss(z, nz, 0.058 * hh) * _gauss(x, 0.0, 0.11 * hw) * front * skin
        disp[:, 2] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, -1.0))

    elif base_name == "nose_bridge":
        w_raw = _gauss(z, 0.5 * (nz + ez) + 0.015 * hh, 0.060 * hh) * _gauss(x, 0.0, 0.085 * hw) * front * skin
        disp[:, 1] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "cheekbone_width":
        w_raw = _gauss(z, ez - 0.10 * hh, 0.085 * hh) * _gauss(np.abs(x), 0.36 * hw, 0.14 * hw) * _gauss(y, -0.18 * hd, 0.24 * hd) * s_mask * skin
        disp[:, 0] = sx * w_raw
        disp[:, 1] = -0.35 * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "cheek_width":
        chk_vg = np.clip(frame["cheek_l"] + frame["cheek_r"], 0.0, 1.0)
        geom = _gauss(z, mz + 0.06 * hh, 0.10 * hh) * _gauss(np.abs(x), 0.34 * hw, 0.15 * hw) * _gauss(y, -0.16 * hd, 0.24 * hd)
        w_raw = (0.45 * chk_vg + 0.55 * geom if np.any(chk_vg > 0.5) else geom) * s_mask * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "cheek_fullness":
        w_raw = _gauss(z, mz + 0.05 * hh, 0.095 * hh) * _gauss(np.abs(x), 0.27 * hw, 0.13 * hw) * front * skin
        disp[:, 0] = 0.45 * sx * w_raw
        disp[:, 1] = -0.88 * w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "mouth_width":
        w_raw = _gauss(z, mz, 0.055 * hh) * _gauss(np.abs(x), mhw, 0.11 * hw) * front * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x"

    elif base_name == "upper_lip":
        geom = _gauss(z, mz + 0.025 * hh, 0.028 * hh) * _gauss(x, 0.0, 1.15 * mhw) * front
        seam_guard = np.clip((z - (mz + 0.001)) / max(0.003, 0.015 * hh), 0.0, 1.0)
        w_raw = (frame["ul_m"] if np.any(frame["ul_m"] > 0.5) else geom) * seam_guard * skin
        disp[:, 1] = -0.75 * w_raw
        disp[:, 2] = 0.65 * w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -0.75, 0.65))

    elif base_name == "lower_lip":
        geom = _gauss(z, mz - 0.025 * hh, 0.028 * hh) * _gauss(x, 0.0, 1.10 * mhw) * front
        seam_guard = np.clip(((mz - 0.001) - z) / max(0.003, 0.015 * hh), 0.0, 1.0)
        w_raw = (frame["ll_m"] if np.any(frame["ll_m"] > 0.5) else geom) * seam_guard * skin
        disp[:, 1] = -0.75 * w_raw
        disp[:, 2] = -0.65 * w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -0.75, -0.65))

    elif base_name == "jaw_width":
        w_raw = _gauss(z, cz + 0.11 * hh, 0.105 * hh) * _gauss(np.abs(x), 0.34 * hw, 0.15 * hw) * _gauss(y, -0.05 * hd, 0.28 * hd) * s_mask * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x" if side == "BOTH" else "unilateral_x"

    elif base_name == "chin_width":
        w_raw = _gauss(z, cz + 0.04 * hh, 0.075 * hh) * _gauss(np.abs(x), 0.14 * hw, 0.11 * hw) * front * skin
        disp[:, 0] = sx * w_raw
        gauge_kind = "bilateral_x"

    elif base_name == "chin_length":
        w_raw = _gauss(z, cz + 0.03 * hh, 0.085 * hh) * _gauss(x, 0.0, 0.24 * hw) * front * skin
        disp[:, 2] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, 0.0, -1.0))

    elif base_name == "chin_forward":
        w_raw = _gauss(z, cz + 0.04 * hh, 0.075 * hh) * _gauss(x, 0.0, 0.22 * hw) * front * skin
        disp[:, 1] = -w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -1.0, 0.0))

    elif base_name == "double_chin":
        # Submental fullness beneath chin & upper front neck
        w_raw = _gauss(z, cz - 0.045 * hh, 0.075 * hh) * _gauss(x, 0.0, 0.26 * hw) * _gauss(y, -0.12 * hd, 0.22 * hd) * skin
        disp[:, 2] = -0.82 * w_raw
        disp[:, 1] = -0.55 * w_raw
        gauge_kind, gauge_dir = "mean_dir", np.array((0.0, -0.55, -0.82))

    elif base_name == "neck_width":
        w_raw = np.clip((cz + 0.02 * hh - z) / max(0.03, 0.16 * hh), 0.0, 1.0) * skin
        radial = np.column_stack((x, y, np.zeros(nv)))
        rlen = np.linalg.norm(radial, axis=1, keepdims=True)
        radial /= np.maximum(rlen, 1e-4)
        disp[:, 0] = radial[:, 0] * w_raw
        disp[:, 1] = 0.65 * radial[:, 1] * w_raw
        gauge_kind = "bilateral_x"

    # Harmonic Laplacian diffusion of field weights inside active neighborhood for C1/C2 surface smoothness
    active_free = (w_raw > 0.02) & (skin > 0.2)
    if len(e0) > 0 and np.any(active_free):
        # Expand free boundary 2 rings around active region for gentle taper
        for _ in range(2):
            hit = np.bincount(e0, weights=active_free[e1].astype(np.float64), minlength=nv) > 0.5
            active_free = (active_free | hit) & (skin > 0.2)
        w_sm = _harmonic_smooth_weights(w_raw, active_free, e0, e1, deg, iters=8, handle_pin=(w_raw > 0.72))
        nonzero_mag = np.linalg.norm(disp, axis=1)
        if np.any(nonzero_mag > 1e-8):
            # Propagate normalized displacement direction smoothly into the 2-ring collar WITHOUT discarding w_sm or handle_pin!
            unit_d = np.where(nonzero_mag[:, None] > 1e-8, disp / np.maximum(nonzero_mag[:, None], 1e-8), 0.0)
            has_dir = nonzero_mag > 1e-8
            for _ in range(2):
                missing = active_free & (~has_dir)
                if not np.any(missing):
                    break
                cnt = np.bincount(e0, weights=has_dir[e1].astype(np.float64), minlength=nv)
                fill = missing & (cnt > 0.5)
                if not np.any(fill):
                    break
                for ax in range(3):
                    s_ax = np.bincount(e0, weights=(unit_d[:, ax] * has_dir)[e1], minlength=nv)
                    unit_d[fill, ax] = s_ax[fill] / cnt[fill]
                ul = np.linalg.norm(unit_d[fill], axis=1, keepdims=True)
                unit_d[fill] = np.where(ul > 1e-8, unit_d[fill] / np.maximum(ul, 1e-8), 0.0)
                has_dir = has_dir | fill
            scale_factor = np.where(w_raw > 1e-5, nonzero_mag / np.maximum(w_raw, 1e-5), 1.0)
            scale_factor = np.clip(scale_factor, 0.0, 2.0)
            disp = unit_d * (w_sm * scale_factor)[:, None]
        w_eval = w_sm
    else:
        w_eval = w_raw

    # Internal oral anatomy protection: keep maxilla/upper teeth fixed; only gently follow lower mandible teeth & tongue
    if np.any(frame["oral_all"] > 0.5):
        ob = frame["oral_all"] > 0.5
        disp[ob] = 0.0
        oral_lo = frame.get("oral_lower")
        if oral_lo is not None and np.any(oral_lo > 0.25) and base_name in ("chin_length", "chin_forward", "jaw_width"):
            oral_shift = np.mean(disp[w_eval > 0.5], axis=0) * 0.25 if np.any(w_eval > 0.5) else np.zeros(3)
            disp += (oral_lo[:, None] * oral_shift[None, :])

    # Define gauge measurement patch & normalize so +1.0 slider unit == exactly +0.001 m (+1.0 mm) on gauge!
    thresh = max(0.35 * float(np.max(w_eval)), 1e-4)
    g_idx = np.flatnonzero((w_eval >= thresh) & (skin > 0.5))
    if len(g_idx) == 0:
        g_idx = np.flatnonzero(skin > 0.5)[:16]
    g_w = w_eval[g_idx]
    g_w_sum = max(float(np.sum(g_w)), 1e-8)

    gauge_desc = {
        "kind": gauge_kind,
        "dir": gauge_dir,
        "idx": g_idx,
        "w": g_w / g_w_sum,
        "side": side,
        "x_sign": np.sign(x[g_idx]),
        "eye_l": frame["eye_l"],
        "eye_r": frame["eye_r"],
        "ear_y": ear_y,
        "ear_z": ear_z,
        "ear_x": ear_x,
        "eye_z": ez,
        "base_verts_g": v[g_idx],
    }

    raw_mm = _eval_gauge_mm(disp, gauge_desc)
    if raw_mm > 1e-6:
        scale = float(np.clip(1.0 / raw_mm, 0.0, 0.025))
    else:
        scale = 0.001
    disp_unit = disp * scale
    # Apply exact 1:1 physical millimeter rigid eyeball translation AFTER gauge normalization (zero +102-139% overshoot!)
    eye_l_unit = eye_l_d.copy()
    eye_r_unit = eye_r_d.copy()
    if np.any(frame["le_m"] > 0.5):
        disp_unit[frame["le_m"] > 0.5] = eye_l_unit[None, :]
    if np.any(frame["re_m"] > 0.5):
        disp_unit[frame["re_m"] > 0.5] = eye_r_unit[None, :]
    gauge_desc["eye_l_unit"] = eye_l_unit
    gauge_desc["eye_r_unit"] = eye_r_unit
    return disp_unit, gauge_desc


def _eval_gauge_mm(delta_v: np.ndarray, g: dict[str, Any]) -> float:
    """Measure the exact anatomical displacement in millimeters produced by ``delta_v`` (meters)."""
    idx = g["idx"]
    if len(idx) == 0:
        return 0.0
    dv = delta_v[idx]
    w = g["w"]
    kind = g["kind"]
    if kind == "bilateral_x":
        # Total bilateral span change: left (+X) outward + right (-X) outward
        l_m = g["x_sign"] > 0
        r_m = g["x_sign"] < 0
        dl = float(np.sum(dv[l_m, 0] * w[l_m]) / max(np.sum(w[l_m]), 1e-8)) if np.any(l_m) else 0.0
        dr = float(np.sum(-dv[r_m, 0] * w[r_m]) / max(np.sum(w[r_m]), 1e-8)) if np.any(r_m) else 0.0
        return (dl + dr) * 1000.0
    if kind == "unilateral_x":
        sgn = 1.0 if g["side"] == "LEFT" else -1.0
        return float(np.sum((sgn * dv[:, 0]) * w)) * 1000.0
    if kind == "eye_open_z":
        up_m = g["base_verts_g"][:, 2] >= g["eye_z"]
        lo_m = ~up_m
        du = float(np.sum(dv[up_m, 2] * w[up_m]) / max(np.sum(w[up_m]), 1e-8)) if np.any(up_m) else 0.0
        dl = float(np.sum(-dv[lo_m, 2] * w[lo_m]) / max(np.sum(w[lo_m]), 1e-8)) if np.any(lo_m) else 0.0
        return (du + dl) * 1000.0
    if kind == "radial_eye":
        pts = g["base_verts_g"]
        ctrs = np.where(pts[:, 0:1] >= 0.0, g["eye_l"][None, :], g["eye_r"][None, :])
        rad = pts - ctrs
        rad[:, 1] = 0.0
        rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-6)
        return float(np.sum(np.sum(dv * rad, axis=1) * w)) * 1000.0
    if kind == "radial_ear":
        pts = g["base_verts_g"]
        rad = np.column_stack((np.sign(pts[:, 0]) * np.maximum(0.0, np.abs(pts[:, 0]) - 0.80 * g["ear_x"]),
                               pts[:, 1] - g["ear_y"], pts[:, 2] - g["ear_z"]))
        rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-6)
        return float(np.sum(np.sum(dv * rad, axis=1) * w)) * 1000.0
    d = np.asarray(g["dir"], dtype=np.float64)
    d /= max(float(np.linalg.norm(d)), 1e-8)
    return float(np.sum((dv @ d) * w)) * 1000.0


def _faces_to_tris(faces: Any) -> np.ndarray:
    """Fan-triangulate homogeneous or mixed tri/quad/ngon face lists into an ``(T, 3)`` int32 array."""
    if isinstance(faces, np.ndarray) and faces.ndim == 2 and faces.shape[1] == 3:
        return faces.astype(np.int32, copy=False)
    tris: list[tuple[int, int, int]] = []
    for poly in faces:
        m = len(poly)
        if m == 3:
            tris.append((int(poly[0]), int(poly[1]), int(poly[2])))
        elif m == 4:
            p0, p1, p2, p3 = int(poly[0]), int(poly[1]), int(poly[2]), int(poly[3])
            tris.append((p0, p1, p2))
            tris.append((p0, p2, p3))
        elif m > 4:
            p0 = int(poly[0])
            for k in range(1, m - 1):
                tris.append((p0, int(poly[k]), int(poly[k + 1])))
    if not tris:
        return np.empty((0, 3), dtype=np.int32)
    return np.asarray(tris, dtype=np.int32)


def _has_excessive_fold(base_v: np.ndarray, cand_v: np.ndarray, faces: Any) -> bool:
    """Guard against flipped face normals or severe local mesh collapse strictly over affected triangles."""
    if faces is None or len(faces) == 0:
        return False
    f_arr = _faces_to_tris(faces)
    if f_arr.ndim != 2 or f_arr.shape[0] == 0 or f_arr.shape[1] < 3:
        return False
    a, b, c = f_arr[:, 0], f_arr[:, 1], f_arr[:, 2]
    # Focus strictly on triangles that actually moved (> 0.15 mm) so local lip/lid flips aren't diluted by 35K static tris!
    moved = np.linalg.norm(cand_v - base_v, axis=1) > 1.5e-4
    aff = moved[a] | moved[b] | moved[c]
    if not np.any(aff):
        return False
    aa, bb, cc = a[aff], b[aff], c[aff]
    n0 = np.cross(base_v[bb] - base_v[aa], base_v[cc] - base_v[aa])
    n1 = np.cross(cand_v[bb] - cand_v[aa], cand_v[cc] - cand_v[aa])
    l0 = np.linalg.norm(n0, axis=1)
    l1 = np.linalg.norm(n1, axis=1)
    valid = l0 > 1e-9
    if not np.any(valid):
        return False
    dots = np.sum(n0[valid] * n1[valid], axis=1) / np.maximum(l0[valid] * l1[valid], 1e-12)
    area_ratio = l1[valid] / np.maximum(l0[valid], 1e-12)
    inverted_cnt = int(np.count_nonzero(dots < 0.0))
    collapsed_cnt = int(np.count_nonzero(area_ratio < 0.12))
    severe_frac = float(np.mean(dots < 0.17))
    return inverted_cnt >= 2 or collapsed_cnt >= 3 or severe_frac > 0.03


def apply_millimeter_sliders(
    base_verts: np.ndarray,
    sliders_mm: dict[str, Any] | None,
    *,
    keep_sliders: list[str] | tuple[str, ...] | None = None,
    keep_targets_mm: dict[str, float] | None = None,
    faces: Any | None = None,
    vgroups: dict[str, np.ndarray] | None = None,
    eye_centers: tuple[np.ndarray, np.ndarray] | None = None,
) -> dict[str, Any]:
    """Apply calibrated millimeter anatomical sliders with coupled ``keep_sliders`` decoupling & fold guard.

    Returns ``verts`` (float32), ``delta`` (float32), ``eye_l_delta`` (float32[3]), ``eye_r_delta`` (float32[3]),
    ``applied_sliders_mm``, ``effective_coeffs_mm``, ``achieved_mm``, ``keep_drift_mm``, ``max_vertex_shift_mm``,
    and ``sharpness_guarded``.
    """
    v0 = np.asarray(base_verts, dtype=np.float64)
    nv = len(v0)
    clean_sliders = validate_sliders_mm(sliders_mm)
    clean_keep = [k for k in validate_keep_sliders(keep_sliders) if k not in clean_sliders]
    keep_tgt_map = {k: float((keep_targets_mm or {}).get(k, 0.0)) for k in clean_keep}

    if not clean_sliders or nv == 0:
        return {
            "verts": v0.astype(np.float32),
            "delta": np.zeros((nv, 3), dtype=np.float32),
            "eye_l_delta": np.zeros(3, dtype=np.float32),
            "eye_r_delta": np.zeros(3, dtype=np.float32),
            "applied_sliders_mm": dict(clean_sliders),
            "effective_coeffs_mm": {},
            "achieved_mm": {},
            "keep_drift_mm": {},
            "max_vertex_shift_mm": 0.0,
            "sharpness_guarded": False,
        }

    frame = _measure_head_frame(v0, vgroups=vgroups, eye_centers=eye_centers)
    e0, e1, deg = _extract_edges(faces, nv)

    all_keys = list(clean_sliders.keys()) + clean_keep
    fields: list[np.ndarray] = []
    gauges: list[dict[str, Any]] = []
    bounds: list[tuple[float, float]] = []
    for k in all_keys:
        _canon, base, side = normalize_slider_name(k)
        spec = SLIDER_BY_NAME[base]
        f_mat, g_desc = _build_slider_unit_field(v0, frame, base, side, e0, e1, deg)
        fields.append(f_mat)
        gauges.append(g_desc)
        bounds.append((float(spec["min_mm"]) * 1.5, float(spec["max_mm"]) * 1.5))

    m = len(all_keys)
    want = np.array(
        [clean_sliders[k] if k in clean_sliders else keep_tgt_map.get(k, 0.0) for k in all_keys],
        dtype=np.float64,
    )

    # Coupled cross-influence solve L[i, j] = gauge_i(field_j)
    if m == 1:
        coeffs = want.copy()
    else:
        L = np.zeros((m, m), dtype=np.float64)
        for i in range(m):
            for j in range(m):
                L[i, j] = _eval_gauge_mm(fields[j], gauges[i])
        lam = 1e-3
        A = L.T @ L + lam * np.eye(m, dtype=np.float64)
        b_rhs = L.T @ want
        try:
            coeffs = np.linalg.solve(A, b_rhs)
        except np.linalg.LinAlgError:
            coeffs = want.copy()
        for j in range(m):
            lo, hi = bounds[j]
            coeffs[j] = float(np.clip(coeffs[j], lo, hi))

    delta = np.zeros((nv, 3), dtype=np.float64)
    eye_l_d = np.zeros(3, dtype=np.float64)
    eye_r_d = np.zeros(3, dtype=np.float64)
    for j in range(m):
        c_j = float(coeffs[j])
        if abs(c_j) > 1e-7:
            delta += c_j * fields[j]
            eye_l_d += c_j * gauges[j]["eye_l_unit"]
            eye_r_d += c_j * gauges[j]["eye_r_unit"]

    # Step-halving sharpness/fold guard (verify final candidate too; never commit an unresolved folded mesh!)
    guarded = False
    cand = v0 + delta
    if faces is not None and len(faces) > 0:
        for _ in range(5):
            if not _has_excessive_fold(v0, cand, faces):
                break
            delta *= 0.5
            eye_l_d *= 0.5
            eye_r_d *= 0.5
            coeffs *= 0.5
            cand = v0 + delta
            guarded = True
        if _has_excessive_fold(v0, cand, faces):
            # Final safety backstop: zero displacement rather than committing inverted geometry
            delta[:] = 0.0
            eye_l_d[:] = 0.0
            eye_r_d[:] = 0.0
            coeffs[:] = 0.0
            cand = v0.copy()
            guarded = True

    achieved = {all_keys[i]: round(_eval_gauge_mm(delta, gauges[i]), 3) for i in range(len(clean_sliders))}
    keep_drift = {
        all_keys[i]: round(_eval_gauge_mm(delta, gauges[i]) - keep_tgt_map.get(all_keys[i], 0.0), 3)
        for i in range(len(clean_sliders), m)
    }
    max_shift_mm = float(np.max(np.linalg.norm(delta, axis=1))) * 1000.0 if nv else 0.0

    return {
        "verts": cand.astype(np.float32),
        "delta": delta.astype(np.float32),
        "eye_l_delta": eye_l_d.astype(np.float32),
        "eye_r_delta": eye_r_d.astype(np.float32),
        "applied_sliders_mm": dict(clean_sliders),
        "effective_coeffs_mm": {all_keys[i]: round(float(coeffs[i]), 3) for i in range(m) if abs(float(coeffs[i])) > 1e-4},
        "achieved_mm": achieved,
        "keep_drift_mm": keep_drift,
        "max_vertex_shift_mm": round(max_shift_mm, 3),
        "sharpness_guarded": guarded,
    }
