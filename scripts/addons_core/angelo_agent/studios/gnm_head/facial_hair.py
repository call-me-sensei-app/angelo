# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy standalone biometric 3D facial hair generator & barycentric Darboux-frame refitter (zero bpy).

Generates editable 3D strands for ``eyebrows``, ``eyelashes``, ``mustache``, ``beard``, and ``stubble``
directly on any GNM / CC0 / quad head mesh (zero sculpted hair shell required) with exact triangle-vertex
barycentric + local Darboux-frame anchoring so strands stay 0.00 mm locked to the skin surface across every
``UPDATE_IDENTITY``, ``EDIT_SLIDERS_MM``, ``HISTORY_REVERT``, or ``STITCH_NECK_SEAM`` deformation.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .facial_hair_spec import (
    FACIAL_HAIR_REGION_IDS,
    FACIAL_HAIR_REGIONS,
    resolve_facial_hair_config,
)
from .sliders_mm import _measure_head_frame


def _faces_to_tris(faces: Any) -> np.ndarray:
    """Triangulate quad/polygon faces deterministically into ``(T, 3)`` int32 array."""
    if isinstance(faces, np.ndarray) and faces.ndim == 2:
        if faces.shape[1] == 3:
            return faces.astype(np.int32)
        if faces.shape[1] == 4:
            t0 = faces[:, (0, 1, 2)]
            t1 = faces[:, (0, 2, 3)]
            return np.vstack((t0, t1)).astype(np.int32)
    tris = []
    for f in faces:
        nf = len(f)
        if nf == 3:
            tris.append((int(f[0]), int(f[1]), int(f[2])))
        elif nf >= 4:
            a = int(f[0])
            for i in range(1, nf - 1):
                tris.append((a, int(f[i]), int(f[i + 1])))
    return np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris else np.zeros((0, 3), dtype=np.int32)


def _tri_geom(verts: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    centroids = (p0 + p1 + p2) / 3.0
    cr = np.cross(p1 - p0, p2 - p0)
    dbl = np.linalg.norm(cr, axis=1)
    areas = 0.5 * dbl
    normals = cr / np.maximum(dbl[:, None], 1e-12)
    return centroids, normals, areas


def _darboux_frames(verts: np.ndarray, vidx: np.ndarray, bary: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute orthonormal Darboux frames ``(root, T, B, N)`` per anchored triangle ``(M, 3)``."""
    p0 = verts[vidx[:, 0]]
    p1 = verts[vidx[:, 1]]
    p2 = verts[vidx[:, 2]]
    root = bary[:, 0:1] * p0 + bary[:, 1:2] * p1 + bary[:, 2:3] * p2
    e1 = p1 - p0
    e2 = p2 - p0
    cr = np.cross(e1, e2)
    nlen = np.linalg.norm(cr, axis=1, keepdims=True)
    N = np.where(nlen > 1e-10, cr / np.maximum(nlen, 1e-10), np.array((0.0, -1.0, 0.0)))
    t_raw = e1 - np.sum(e1 * N, axis=1, keepdims=True) * N
    tlen = np.linalg.norm(t_raw, axis=1, keepdims=True)
    # Degenerate edge fallback
    alt = np.where(np.abs(N[:, 2:3]) < 0.9, np.array((0.0, 0.0, 1.0)), np.array((1.0, 0.0, 0.0)))
    alt_t = np.cross(alt, N)
    alt_t /= np.maximum(np.linalg.norm(alt_t, axis=1, keepdims=True), 1e-10)
    T = np.where(tlen > 1e-10, t_raw / np.maximum(tlen, 1e-10), alt_t)
    B = np.cross(N, T)
    B /= np.maximum(np.linalg.norm(B, axis=1, keepdims=True), 1e-10)
    return root, T, B, N


def encode_barycentric_anchors(
    verts: np.ndarray,
    strands: np.ndarray,
    anchor_vidx: np.ndarray,
    anchor_bary: np.ndarray,
) -> np.ndarray:
    """Encode world-space ``strands (M, K, 3)`` into local Darboux offsets ``(M, K, 3)`` relative to host triangles."""
    v = np.asarray(verts, dtype=np.float64)
    st = np.asarray(strands, dtype=np.float64)
    if len(st) == 0:
        return np.zeros_like(st)
    root, T, B, N = _darboux_frames(v, anchor_vidx, anchor_bary)
    rel = st - root[:, None, :]  # (M, K, 3)
    lx = np.sum(rel * T[:, None, :], axis=-1)
    ly = np.sum(rel * B[:, None, :], axis=-1)
    lz = np.sum(rel * N[:, None, :], axis=-1)
    return np.stack((lx, ly, lz), axis=-1)


def refit_strands_from_anchors(
    verts_new: np.ndarray,
    anchor_vidx: np.ndarray,
    anchor_bary: np.ndarray,
    local_offsets: np.ndarray,
) -> np.ndarray:
    """Reconstruct deformed 3D strand control points ``(M, K, 3)`` locked to ``verts_new`` via Darboux frames."""
    v = np.asarray(verts_new, dtype=np.float64)
    loc = np.asarray(local_offsets, dtype=np.float64)
    if len(loc) == 0:
        return np.zeros_like(loc)
    vidx = np.asarray(anchor_vidx, dtype=np.int32)
    bary = np.asarray(anchor_bary, dtype=np.float64)
    root, T, B, N = _darboux_frames(v, vidx, bary)
    return (
        root[:, None, :]
        + loc[..., 0:1] * T[:, None, :]
        + loc[..., 1:2] * B[:, None, :]
        + loc[..., 2:3] * N[:, None, :]
    )


def _fue_dir(tangent: np.ndarray, normal: np.ndarray, emergence_deg: float) -> np.ndarray:
    t_proj = tangent - float(np.dot(tangent, normal)) * normal
    tn = float(np.linalg.norm(t_proj))
    t_unit = (t_proj / tn) if tn > 1e-8 else np.array((0.0, 0.0, -1.0))
    th = math.radians(float(np.clip(emergence_deg, 8.0, 78.0)))
    d = math.cos(th) * t_unit + math.sin(th) * normal
    dn = float(np.linalg.norm(d))
    return (d / dn) if dn > 1e-8 else normal


def _classify_standalone_regions(
    verts: np.ndarray,
    tris: np.ndarray,
    frame: dict[str, Any],
    *,
    goatee_only: bool = False,
) -> dict[str, np.ndarray]:
    """Select candidate skin triangles per facial hair region with strict oral/lip/eyeball/nostril barriers."""
    centroids, normals, areas = _tri_geom(verts, tris)
    nv = len(verts)
    nt = len(tris)
    if nt == 0:
        empty = {r: np.zeros(0, dtype=np.int32) for r in FACIAL_HAIR_REGIONS}
        empty["_normals"] = np.zeros((0, 3), dtype=np.float64)
        empty["_areas"] = np.zeros(0, dtype=np.float64)
        return empty

    # Ensure normals point outward from head centroid
    head_ctr = np.array((frame["cx"], frame["cy"], 0.5 * (frame["z_min"] + frame["z_max"])), dtype=np.float64)
    rad = centroids - head_ctr[None, :]
    rad_n = rad / np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-8)
    skin_tri = np.all(frame["skin_ext"][tris] > 0.5, axis=1)
    if np.any(skin_tri) and float(np.mean(np.sum(normals[skin_tri] * rad_n[skin_tri], axis=1))) < 0.0:
        normals = -normals

    x = centroids[:, 0] - frame["cx"]
    y = centroids[:, 1] - frame["cy"]
    z = centroids[:, 2]
    hw, hh, hd = frame["head_w"], frame["head_h"], frame["head_d"]
    ez, ex, ey = frame["eye_z"], frame["eye_x"], frame["eye_y"]
    nz = frame["nose_z"]
    mz, mhw = frame["mouth_z"], frame["mouth_half_w"]
    cz = frame["chin_z"]

    valid = (areas > 1e-10) & skin_tri
    inward = np.sum(normals * rad_n, axis=1) < -0.15

    # Strict barriers: vermilion lips, oral interior, nostril underside, eyeball interior
    lip_vg = np.any((frame["ul_m"][tris] > 0.45) | (frame["ll_m"][tris] > 0.45), axis=1)
    lip_geom = (np.abs(z - mz) <= 0.036 * hh) & (np.abs(x) <= 1.12 * mhw) & (y < -0.10 * hd)
    lip_barrier = lip_vg | lip_geom
    nostril_barrier = (z >= nz - 0.045 * hh) & (z <= nz + 0.015 * hh) & (np.abs(x) <= 0.11 * hw) & (y < -0.18 * hd) & (normals[:, 2] < -0.30)
    eye_opening = (np.abs(z - ez) <= 0.036 * hh) & (np.abs(np.abs(x) - ex) <= 0.095 * hw) & (y < -0.12 * hd)
    oral_in = inward & (z >= cz - 0.05 * hh) & (z <= nz) & (y < 0.0)
    front_face = y < -0.06 * hd

    # 1. Eyebrows: supra-orbital arch above eyes
    brow_vg = np.any((frame["brow_l"][tris] > 0.35) | (frame["brow_r"][tris] > 0.35), axis=1)
    brow_arch_z = ez + 0.088 * hh + 0.016 * hh * np.cos((np.abs(x) - ex) / max(0.01, 0.14 * hw) * math.pi * 0.65)
    brow_geom = (
        (np.abs(z - brow_arch_z) <= 0.028 * hh)
        & (np.abs(x) >= 0.055 * hw)
        & (np.abs(x) <= 0.36 * hw)
        & front_face
        & (~eye_opening)
    )
    brow_mask = valid & (~inward) & (brow_geom if not np.any(brow_vg) else (brow_geom & (brow_vg | (np.abs(z - brow_arch_z) <= 0.022 * hh))))
    if int(np.count_nonzero(brow_mask)) < 6:
        brow_mask = valid & (np.abs(z - (ez + 0.09 * hh)) <= 0.045 * hh) & (np.abs(x) >= 0.04 * hw) & (np.abs(x) <= 0.38 * hw) & (y < 0.0)

    # 2. Eyelashes: thin eyelid-margin rim around left & right eyes (upper & lower rims)
    eye_dx = (np.abs(x) - ex) / max(0.01, 0.105 * hw)
    eye_dz = (z - ez) / max(0.006, 0.036 * hh)
    eye_r = np.hypot(eye_dx, eye_dz)
    lash_geom = (eye_r >= 0.62) & (eye_r <= 1.28) & front_face & (normals[:, 1] < -0.15)
    eye_sock_vg = np.any(frame["eye_sock"][tris] > 0.25, axis=1)
    lash_mask = valid & (lash_geom & eye_sock_vg if np.any(lash_geom & eye_sock_vg) else lash_geom)
    if int(np.count_nonzero(lash_mask)) < 6:
        lash_mask = valid & (eye_r >= 0.45) & (eye_r <= 1.55) & (y < 0.0)

    # 3. Mustache: philtrum & upper lip above vermilion lip barrier and below nose tip
    must_mask = (
        valid
        & (~lip_barrier)
        & (~nostril_barrier)
        & (~oral_in)
        & (z >= mz + 0.020 * hh)
        & (z <= nz - 0.010 * hh)
        & (np.abs(x) <= 1.32 * mhw)
        & front_face
        & (normals[:, 2] > -0.60)
    )
    if int(np.count_nonzero(must_mask)) < 4:
        must_mask = (
            valid
            & (~lip_barrier)
            & (~nostril_barrier)
            & (~oral_in)
            & (z >= mz + 0.010 * hh)
            & (z <= nz + 0.010 * hh)
            & (np.abs(x) <= 0.28 * hw)
            & (y < 0.0)
        )

    # 4. Beard: chin, mandibular jaw, lower cheeks, under-jaw (or narrow chin band if goatee_only)
    x_lim = (1.35 * mhw) if goatee_only else (0.48 * hw)
    y_lim = (-0.12 * hd) if goatee_only else (0.14 * hd)
    beard_upper = (mz - 0.02 * hh) if goatee_only else (mz + 0.075 * hh + 0.10 * hh * np.clip((np.abs(x) - 0.22 * hw) / (0.20 * hw), 0.0, 1.0))
    nose_excl = (z > mz + 0.035 * hh) & (np.abs(x) < 0.17 * hw) & (y < -0.14 * hd)
    beard_mask = (
        valid
        & (~lip_barrier)
        & (~nostril_barrier)
        & (~oral_in)
        & (~eye_opening)
        & (~nose_excl)
        & (z >= cz - 0.09 * hh)
        & (z <= beard_upper)
        & (np.abs(x) <= x_lim)
        & (y <= y_lim)
        & (normals[:, 2] > -0.96)
    )
    if int(np.count_nonzero(beard_mask)) < 6:
        beard_mask = (
            valid
            & (~lip_barrier)
            & (~nostril_barrier)
            & (~oral_in)
            & (~eye_opening)
            & (z >= cz - 0.08 * hh)
            & (z <= mz + 0.04 * hh)
            & (y <= 0.05 * hd)
        )

    # 5. Stubble: lower cheeks, jaw, chin & upper front neck
    stubble_mask = (
        valid
        & (~lip_barrier)
        & (~nostril_barrier)
        & (~oral_in)
        & (~eye_opening)
        & (~nose_excl)
        & (z >= cz - 0.08 * hh)
        & (z <= mz + 0.11 * hh)
        & (y <= 0.14 * hd)
        & (normals[:, 2] > -0.95)
    )
    if int(np.count_nonzero(stubble_mask)) < 6:
        stubble_mask = beard_mask

    return {
        "eyebrows": np.flatnonzero(brow_mask).astype(np.int32),
        "eyelashes": np.flatnonzero(lash_mask).astype(np.int32),
        "mustache": np.flatnonzero(must_mask).astype(np.int32),
        "beard": np.flatnonzero(beard_mask).astype(np.int32),
        "stubble": np.flatnonzero(stubble_mask).astype(np.int32),
        "_normals": normals,
        "_areas": areas,
    }


def generate_anchored_facial_hair(
    verts: np.ndarray,
    faces: Any,
    *,
    vgroups: dict[str, np.ndarray] | None = None,
    preset: str = "BROWS_LASHES",
    region_overrides: dict[str, Any] | None = None,
    global_color: tuple[float, float, float] | list[float] | None = None,
    segments: int = 6,
    seed: int = 23,
) -> dict[str, Any]:
    """Generate standalone 3D facial hair strands anchored via barycentric Darboux frames onto head mesh."""
    v = np.asarray(verts, dtype=np.float64)
    tris = _faces_to_tris(faces)
    seg = max(3, min(12, int(segments)))
    cfg = resolve_facial_hair_config(preset=preset, region_overrides=region_overrides, global_color=global_color)
    frame = _measure_head_frame(v, vgroups=vgroups)

    goatee_only = bool(cfg["beard"].get("goatee_only", False))
    reg_info = _classify_standalone_regions(v, tris, frame, goatee_only=goatee_only)
    normals = reg_info["_normals"]
    areas = reg_info["_areas"]

    all_strands: list[np.ndarray] = []
    all_vidx: list[np.ndarray] = []
    all_bary: list[np.ndarray] = []
    all_rids: list[np.ndarray] = []
    all_radii: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []
    region_counts: dict[str, int] = {r: 0 for r in FACIAL_HAIR_REGIONS}

    right = np.array((1.0, 0.0, 0.0), dtype=np.float64)
    fwd = np.array((0.0, -1.0, 0.0), dtype=np.float64)
    up = np.array((0.0, 0.0, 1.0), dtype=np.float64)
    hw, hh = frame["head_w"], frame["head_h"]
    ez, ex, mz, cz = frame["eye_z"], frame["eye_x"], frame["mouth_z"], frame["chin_z"]

    for rname in FACIAL_HAIR_REGIONS:
        rc = cfg[rname]
        if not rc.get("enabled", False):
            continue
        density = float(rc.get("density", 1.0))
        if density <= 1e-4:
            continue
        tri_idx = reg_info[rname]
        if len(tri_idx) == 0:
            continue

        cnt = max(8, min(2000, int(round(float(rc["strand_count_base"]) * density))))
        rid = FACIAL_HAIR_REGION_IDS[rname]
        rng = np.random.default_rng(int(seed) + rid * 131 + 17)

        r_areas = areas[tri_idx]
        cdf = np.cumsum(r_areas)
        cdf /= max(float(cdf[-1]), 1e-12)
        picks = tri_idx[np.minimum(np.searchsorted(cdf, (np.arange(cnt) + rng.random(cnt)) / float(cnt)), len(tri_idx) - 1)]

        # Stratified uniform barycentric coordinates on chosen triangles
        s1 = np.sqrt(rng.random(cnt))
        s2 = rng.random(cnt)
        w0 = 1.0 - s1
        w1 = s1 * (1.0 - s2)
        w2 = s1 * s2
        bary = np.column_stack((w0, w1, w2))
        vidx = tris[picks]
        roots = bary[:, 0:1] * v[vidx[:, 0]] + bary[:, 1:2] * v[vidx[:, 1]] + bary[:, 2:3] * v[vidx[:, 2]]
        rnrms = normals[picks]

        len_m = float(rc["length_mm"]) * 0.001
        rad_m = float(rc["thickness_mm"]) * 0.0005  # diameter_mm -> radius_m
        sweep_r = math.radians(float(rc.get("sweep_deg", 0.0)))
        lift_r = math.radians(float(rc.get("lift_deg", 0.0)))
        base_col = np.clip(np.asarray(rc["color"][:3], dtype=np.float64), 0.0, 1.0)

        strands = np.zeros((cnt, seg, 3), dtype=np.float64)
        radii = np.full(cnt, rad_m, dtype=np.float64)
        colors = np.zeros((cnt, 3), dtype=np.float64)

        for i in range(cnt):
            root = roots[i]
            nrm = rnrms[i]
            x = float(root[0] - frame["cx"])
            z = float(root[2])
            sx = 1.0 if x >= 0.0 else -1.0

            if rname == "eyebrows":
                lat_t = float(np.clip((abs(x) - 0.06 * hw) / max(0.01, 0.28 * hw), 0.0, 1.0))
                up_mix = 0.72 * (1.0 - lat_t) - 0.26 * lat_t + 0.35 * math.sin(lift_r)
                tang = (right * sx) * (0.58 + 0.38 * lat_t) + up * up_mix + (right * math.sin(sweep_r) * 0.35)
                l_i = len_m * (0.82 + 0.28 * (1.0 - abs(lat_t - 0.42))) * rng.uniform(0.84, 1.16)
                d0 = _fue_dir(tang, nrm, emergence_deg=16.0 + 6.0 * max(0.0, math.sin(lift_r)))
                curl_dir = -up * 0.06
                submerge = 0.0006

            elif rname == "eyelashes":
                is_upper = z >= ez - 0.004 * hh
                lat_t = float(np.clip((abs(x) - (ex - 0.08 * hw)) / max(0.01, 0.16 * hw), 0.0, 1.0))
                if is_upper:
                    tang = fwd * 0.85 + up * (0.35 + 0.35 * math.sin(lift_r)) + (right * sx) * (0.28 * lat_t + 0.25 * math.sin(sweep_r))
                    l_i = len_m * (0.78 + 0.35 * lat_t) * rng.uniform(0.88, 1.12)
                    curl_dir = up * 0.55 - fwd * 0.10
                else:
                    tang = fwd * 0.85 - up * 0.38 + (right * sx) * (0.20 * lat_t)
                    l_i = len_m * 0.52 * rng.uniform(0.85, 1.15)
                    curl_dir = -up * 0.35
                d0 = _fue_dir(tang, nrm, emergence_deg=52.0)
                submerge = 0.0004

            elif rname == "mustache":
                row_t = float(np.clip((frame["nose_z"] - z) / max(0.008, frame["nose_z"] - mz), 0.0, 1.0))
                splay = math.radians(34.0 * min(1.0, abs(x) / max(0.01, 1.25 * frame["mouth_half_w"]))) + sweep_r * 0.5
                tang = -up * math.cos(splay) + (right * sx) * math.sin(splay) + fwd * (0.18 * math.sin(lift_r))
                l_i = len_m * (0.55 + 0.55 * row_t) * rng.uniform(0.84, 1.16)
                d0 = _fue_dir(tang, nrm, emergence_deg=22.0 + 10.0 * row_t + 8.0 * math.sin(lift_r))
                curl_dir = -up * 0.35
                submerge = 0.0008

            elif rname == "beard":
                jaw_t = float(np.clip((mz + 0.05 * hh - z) / max(0.02, mz + 0.05 * hh - cz), 0.0, 1.0))
                tang = -up * 0.84 + fwd * (0.12 + 0.30 * math.sin(lift_r)) + (right * sx) * (0.16 + 0.45 * math.sin(sweep_r))
                l_i = len_m * (0.62 + 0.48 * jaw_t) * rng.uniform(0.82, 1.18)
                d0 = _fue_dir(tang, nrm, emergence_deg=24.0 + 12.0 * jaw_t + 10.0 * math.sin(lift_r))
                curl_dir = -up * 0.52
                submerge = 0.0009

            else:  # stubble
                tang = -up * 0.72 + (right * sx) * 0.25 + fwd * 0.10
                l_i = len_m * rng.uniform(0.75, 1.25)
                d0 = _fue_dir(tang, nrm, emergence_deg=46.0)
                curl_dir = -up * 0.05
                submerge = 0.0003

            p = root - nrm * submerge
            ds = l_i / float(max(1, seg - 1))
            strands[i, 0] = p
            cur_d = d0.copy()
            for k in range(1, seg):
                frac = k / float(seg - 1)
                jitter = rng.normal(0.0, 0.055 * frac, size=3)
                nxt_d = cur_d + curl_dir * frac + jitter
                nd = float(np.linalg.norm(nxt_d))
                cur_d = (nxt_d / nd) if nd > 1e-8 else cur_d
                p = p + cur_d * ds
                strands[i, k] = p
            # Subtle per-strand melanin variation
            shade = float(rng.uniform(0.86, 1.14))
            colors[i] = np.clip(base_col * shade, 0.0, 1.0)

        all_strands.append(strands)
        all_vidx.append(vidx)
        all_bary.append(bary)
        all_rids.append(np.full(cnt, rid, dtype=np.int32))
        all_radii.append(radii)
        all_colors.append(colors)
        region_counts[rname] = int(cnt)

    if not all_strands:
        empty_s = np.zeros((0, seg, 3), dtype=np.float64)
        return {
            "preset": str(preset).upper(),
            "strands": empty_s,
            "anchor_vidx": np.zeros((0, 3), dtype=np.int32),
            "anchor_bary": np.zeros((0, 3), dtype=np.float64),
            "local_offsets": empty_s,
            "region_ids": np.zeros(0, dtype=np.int32),
            "strand_radii": np.zeros(0, dtype=np.float64),
            "strand_colors": np.zeros((0, 3), dtype=np.float64),
            "region_counts": region_counts,
            "total_strands": 0,
            "segments": seg,
            "config": cfg,
        }

    strands_cat = np.concatenate(all_strands, axis=0)
    vidx_cat = np.concatenate(all_vidx, axis=0)
    bary_cat = np.concatenate(all_bary, axis=0)
    local_offsets = encode_barycentric_anchors(v, strands_cat, vidx_cat, bary_cat)

    return {
        "preset": str(preset).upper(),
        "strands": strands_cat,
        "anchor_vidx": vidx_cat,
        "anchor_bary": bary_cat,
        "local_offsets": local_offsets,
        "region_ids": np.concatenate(all_rids, axis=0),
        "strand_radii": np.concatenate(all_radii, axis=0),
        "strand_colors": np.concatenate(all_colors, axis=0),
        "region_counts": region_counts,
        "total_strands": int(len(strands_cat)),
        "segments": seg,
        "config": cfg,
    }


def build_strand_ribbon_mesh(
    strands: np.ndarray,
    strand_radii: np.ndarray,
    head_center: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert 3D strands ``(M, K, 3)`` into tapered quad-ribbon mesh ``(verts, quads, uvs)`` for GLB/FBX/USDZ export."""
    st = np.asarray(strands, dtype=np.float64)
    m, k, _ = st.shape
    if m == 0 or k < 2:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 4), dtype=np.int32), np.zeros((0, 2), dtype=np.float32)

    ctr = np.asarray(head_center, dtype=np.float64) if head_center is not None else np.mean(st[:, 0, :], axis=0)
    rad = np.asarray(strand_radii, dtype=np.float64)
    t_prof = np.linspace(0.0, 1.0, k, dtype=np.float64)
    taper = np.maximum(1.0 - 0.82 * (t_prof ** 1.3), 0.14)  # (K,)

    # Tangent along strand + parallel-transported side axis (prevents X-aligned ribbon collapse & twist flips!)
    tang = np.empty_like(st)
    tang[:, :-1, :] = st[:, 1:, :] - st[:, :-1, :]
    tang[:, -1, :] = tang[:, -2, :]
    tang /= np.maximum(np.linalg.norm(tang, axis=-1, keepdims=True), 1e-9)

    out_dir = st - ctr[None, None, :]
    out_dir /= np.maximum(np.linalg.norm(out_dir, axis=-1, keepdims=True), 1e-9)
    side = np.empty_like(st)
    # Stable initial orthogonal basis at root (k=0)
    s0 = np.cross(tang[:, 0, :], out_dir[:, 0, :])
    l0 = np.linalg.norm(s0, axis=-1, keepdims=True)
    # Choose guaranteed non-parallel fallback axis per strand (Z if |t_z| < 0.85 else X)
    alt = np.where(np.abs(tang[:, 0, 2:3]) < 0.85, np.array((0.0, 0.0, 1.0)), np.array((1.0, 0.0, 0.0)))
    s0_alt = np.cross(tang[:, 0, :], alt)
    s0_alt /= np.maximum(np.linalg.norm(s0_alt, axis=-1, keepdims=True), 1e-9)
    side[:, 0, :] = np.where(l0 > 1e-5, s0 / np.maximum(l0, 1e-5), s0_alt)
    # Parallel transport along each strand segment
    for idx_k in range(1, k):
        prev_s = side[:, idx_k - 1, :]
        tk = tang[:, idx_k, :]
        # Project previous side onto plane orthogonal to current tangent
        proj = prev_s - np.sum(prev_s * tk, axis=-1, keepdims=True) * tk
        pl = np.linalg.norm(proj, axis=-1, keepdims=True)
        cand = np.cross(tk, out_dir[:, idx_k, :])
        cl = np.linalg.norm(cand, axis=-1, keepdims=True)
        # Align fallback sign with prev_s
        cand = np.where(np.sum(cand * prev_s, axis=-1, keepdims=True) < 0.0, -cand, cand)
        side[:, idx_k, :] = np.where(pl > 1e-5, proj / np.maximum(pl, 1e-5), np.where(cl > 1e-5, cand / np.maximum(cl, 1e-5), prev_s))

    half_w = rad[:, None, None] * taper[None, :, None] * 1.35
    v_l = st - side * half_w
    v_r = st + side * half_w
    # Interleave left/right vertices per strand -> (M, K, 2, 3) -> (M*K*2, 3)
    verts = np.stack((v_l, v_r), axis=2).reshape(-1, 3).astype(np.float32)

    # UVs: u in {0, 1}, v in [0, 1] root->tip
    uv_l = np.stack((np.zeros_like(t_prof), t_prof), axis=-1)
    uv_r = np.stack((np.ones_like(t_prof), t_prof), axis=-1)
    uv_one = np.stack((uv_l, uv_r), axis=1)  # (K, 2, 2)
    uvs = np.broadcast_to(uv_one[None, ...], (m, k, 2, 2)).reshape(-1, 2).astype(np.float32)

    # Quads per segment
    base_s = (np.arange(m, dtype=np.int32) * (2 * k))[:, None]
    seg_i = (np.arange(k - 1, dtype=np.int32) * 2)[None, :]
    q0 = base_s + seg_i
    q1 = q0 + 1
    q2 = q0 + 3
    q3 = q0 + 2
    quads = np.stack((q0, q1, q2, q3), axis=-1).reshape(-1, 4).astype(np.int32)
    return verts, quads, uvs
