# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared math, quad-cap topology, proportion & landmark helpers for Wave 4 anime characters."""

import json
import math

import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .anime_char_spec import STYLE_PROPORTIONS

N_SEG = 32  # 4 * 8 circumferential loop matching 8x8 quad-grid caps & 1-to-1 head-torso stitching.
LANDMARK_PROP = 'angelo_anime_landmarks'


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _lerp(a, b, t):
    return a + (b - a) * t


def _smoothstep(edge0, edge1, x):
    span = edge1 - edge0
    if abs(span) < 1e-8:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def compute_proportions(params):
    """Compute exact deterministic dimensional & landmark specification from params."""
    style = params['style']
    body_type = params['body_type']
    part = params['part']
    heads_ratio, default_h = STYLE_PROPORTIONS[style]
    total_h = float(params['height_m']) if params['height_m'] is not None else float(default_h)
    head_h = total_h / heads_ratio
    chibi_t = _clamp((4.5 - heads_ratio) / 1.7, 0.0, 1.0)

    head_rx = head_h * _lerp(0.405, 0.485, chibi_t)
    head_ry = head_h * _lerp(0.445, 0.485, chibi_t)
    head_rz = 0.5 * head_h

    if body_type == 'MALE':
        head_rx *= 1.02
        neck_rx = head_h * _lerp(0.162, 0.158, chibi_t)
        shoulder_base, waist_base, hip_base, bust_base = 0.78, 0.46, 0.50, 0.06
    elif body_type == 'NEUTRAL':
        neck_rx = head_h * _lerp(0.144, 0.150, chibi_t)
        shoulder_base, waist_base, hip_base, bust_base = 0.69, 0.41, 0.52, 0.14
    else:  # FEMALE
        neck_rx = head_h * _lerp(0.138, 0.148, chibi_t)
        shoulder_base, waist_base, hip_base, bust_base = 0.60, 0.355, 0.545, 0.35

    neck_ry = neck_rx * 0.96
    shoulder_w = head_h * _lerp(shoulder_base, 0.46, chibi_t) * float(params['shoulder_width'])
    waist_rx = head_h * _lerp(waist_base, 0.34, chibi_t) * float(params['waist_ratio'])
    waist_ry = waist_rx * _lerp(0.74, 0.85, chibi_t)
    hip_rx = head_h * _lerp(hip_base, 0.39, chibi_t) * float(params['hip_ratio'])
    hip_ry = hip_rx * _lerp(0.70, 0.84, chibi_t)

    if part == 'HEAD_ONLY':
        neck_h = head_h * _lerp(0.32, 0.14, chibi_t)
        neck_base_z = 0.0
        chin_z = neck_h
        crown_z = chin_z + head_h
        shoulder_z = crotch_z = hip_z = waist_z = bust_z = knee_z = ankle_z = 0.0
    else:
        crown_z = total_h
        chin_z = total_h - head_h
        body_h = chin_z
        neck_h = head_h * _lerp(0.30, 0.12, chibi_t)
        neck_base_z = chin_z - neck_h
        shoulder_z = neck_base_z - head_h * _lerp(0.11, 0.06, chibi_t)
        crotch_z = body_h * _clamp(_lerp(0.57, 0.44, chibi_t) * float(params['leg_ratio']), 0.34, 0.67)
        torso_span = max(shoulder_z - crotch_z, 0.12 * head_h)
        hip_z = crotch_z + 0.11 * torso_span
        waist_z = crotch_z + 0.44 * torso_span
        bust_z = crotch_z + 0.72 * torso_span
        knee_z = crotch_z * 0.525
        ankle_z = crotch_z * 0.095

    head_center_z = chin_z + head_rz
    eye_z = chin_z + head_h * _lerp(0.450, 0.415, chibi_t)
    eye_x = head_rx * _lerp(0.398, 0.428, chibi_t)
    eye_scale = float(params['eye_scale'])
    eye_w = (2.0 * head_rx / 4.20) * eye_scale
    eye_h = eye_w * _lerp(0.76, 0.86, chibi_t)
    return {
        'style': style, 'body_type': body_type, 'part': part, 'pose': params['pose'],
        'heads_ratio': heads_ratio, 'chibi_t': chibi_t,
        'total_height': total_h if part == 'FULL_BODY' else crown_z, 'head_height': head_h,
        'head_rx': head_rx, 'head_ry': head_ry, 'head_rz': head_rz, 'head_center_z': head_center_z,
        'crown_z': crown_z, 'chin_z': chin_z, 'neck_base_z': neck_base_z,
        'neck_rx': neck_rx, 'neck_ry': neck_ry, 'shoulder_z': shoulder_z, 'shoulder_w': shoulder_w,
        'bust_z': bust_z, 'waist_z': waist_z, 'waist_rx': waist_rx, 'waist_ry': waist_ry,
        'hip_z': hip_z, 'hip_rx': hip_rx, 'hip_ry': hip_ry, 'crotch_z': crotch_z,
        'knee_z': knee_z, 'ankle_z': ankle_z,
        'bust_size': float(params['bust_size']) if body_type != 'MALE' else bust_base,
        'eye_x': eye_x, 'eye_z': eye_z, 'eye_w': eye_w, 'eye_h': eye_h, 'eye_scale': eye_scale,
        'brow_z': eye_z + eye_h * 0.82,
        'nose_z': chin_z + head_h * _lerp(0.340, 0.305, chibi_t),
        'mouth_z': chin_z + head_h * _lerp(0.218, 0.185, chibi_t),
        'chin_sharpness': float(params['chin_sharpness']),
        'cheek_fullness': float(params['cheek_fullness']),
        'nose_height': float(params['nose_height']),
    }


def cap_ring_with_quad_grid(bm, ring, center_fn, uv_layer, uv_fn, reverse=False):
    """Close any ``4*M``-vertex ring with an ``(M+1)x(M+1)`` 100%-quad dome/flat grid (zero poles/tris)."""
    n = len(ring)
    if n < 4 or n % 4 != 0:
        raise ValueError(f'Quad-grid cap requires 4*M ring vertices, got {n}')
    m = n // 4
    grid = [[None] * (m + 1) for _ in range(m + 1)]
    idx = 0
    for i in range(m + 1):
        grid[0][i] = ring[idx]
        idx += 1
    for j in range(1, m + 1):
        grid[j][m] = ring[idx]
        idx += 1
    for i in range(m - 1, -1, -1):
        grid[m][i] = ring[idx]
        idx += 1
    for j in range(m - 1, 0, -1):
        grid[j][0] = ring[idx]
        idx += 1

    for j in range(1, m):
        v = j / m
        for i in range(1, m):
            u = i / m
            coons = (
                (1.0 - v) * grid[0][i].co + v * grid[m][i].co
                + (1.0 - u) * grid[j][0].co + u * grid[j][m].co
                - (1.0 - u) * (1.0 - v) * grid[0][0].co - u * (1.0 - v) * grid[0][m].co
                - (1.0 - u) * v * grid[m][0].co - u * v * grid[m][m].co
            )
            grid[j][i] = bm.verts.new(center_fn(u, v, coons))

    faces = []
    for j in range(m):
        for i in range(m):
            quad = (grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i])
            if reverse:
                quad = tuple(reversed(quad))
            f = bm.faces.new(quad)
            for loop in f.loops:
                loop[uv_layer].uv = uv_fn(loop.vert.co)
            faces.append(f)
    return faces, [grid[j][i] for j in range(1, m) for i in range(1, m)]


def read_landmarks(target_obj):
    """Read stored ``angelo_anime_landmarks`` JSON on ``target_obj`` or infer clean fallback from bounds."""
    raw = target_obj.get(LANDMARK_PROP)
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and 'head_center' in data:
                return data
        except (ValueError, TypeError):
            pass

    coords = [v.co for v in target_obj.data.vertices]
    if not coords:
        return {
            'head_center': [0.0, 0.0, 0.0], 'head_radius': 0.12, 'head_radii': [0.10, 0.11, 0.12],
            'eye_l': [0.042, -0.10, 0.0], 'eye_r': [-0.042, -0.10, 0.0], 'eye_size': [0.044, 0.030],
            'brow_l': [0.042, -0.10, 0.03], 'brow_r': [-0.042, -0.10, 0.03],
            'nose_tip': [0.0, -0.12, -0.025], 'mouth_center': [0.0, -0.10, -0.055],
            'chin': [0.0, -0.09, -0.12], 'crown': [0.0, 0.0, 0.12], 'neck_base': [0.0, 0.01, -0.16],
            'shoulder_l': [0.16, 0.01, -0.19], 'shoulder_r': [-0.16, 0.01, -0.19],
            'hip_center': [0.0, 0.01, -0.60], 'waist_z': -0.45, 'bust_z': -0.32, 'crotch_z': -0.66,
            'knee_z': -1.0, 'ankle_z': -1.35, 'total_height': 0.24, 'head_height': 0.24,
            'style': 'CUSTOM', 'part': 'HEAD_ONLY', 'pose': 'A_POSE',
        }
    lo = [min(c[i] for c in coords) for i in range(3)]
    hi = [max(c[i] for c in coords) for i in range(3)]
    span = [max(hi[i] - lo[i], 1e-3) for i in range(3)]
    cx, cy, total_h = 0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), span[2]
    is_full = total_h > span[0] * 1.65
    head_h = total_h / 6.0 if is_full else total_h
    cz = hi[2] - 0.5 * head_h
    rx = 0.42 * head_h if is_full else 0.5 * span[0]
    ry = 0.44 * head_h if is_full else 0.5 * span[1]
    rz = 0.5 * head_h
    ex, ez = 0.43 * rx, cz - 0.08 * rz
    ew = (2.0 * rx) / 4.25
    eh = ew * 0.68
    return {
        'head_center': [cx, cy, cz], 'head_radius': (rx + ry + rz) / 3.0, 'head_radii': [rx, ry, rz],
        'eye_l': [cx + ex, cy - ry * 0.92, ez], 'eye_r': [cx - ex, cy - ry * 0.92, ez],
        'eye_size': [ew, eh],
        'brow_l': [cx + ex, cy - ry * 0.94, ez + eh * 0.85], 'brow_r': [cx - ex, cy - ry * 0.94, ez + eh * 0.85],
        'nose_tip': [cx, cy - ry * 1.05, cz - 0.34 * rz], 'mouth_center': [cx, cy - ry * 0.92, cz - 0.58 * rz],
        'chin': [cx, cy - ry * 0.80, hi[2] - head_h], 'crown': [cx, cy, hi[2]],
        'neck_base': [cx, cy + 0.1 * ry, hi[2] - 1.3 * head_h],
        'shoulder_l': [cx + 0.65 * head_h, cy, hi[2] - 1.42 * head_h],
        'shoulder_r': [cx - 0.65 * head_h, cy, hi[2] - 1.42 * head_h],
        'hip_center': [cx, cy, lo[2] + 0.52 * total_h],
        'waist_z': lo[2] + 0.61 * total_h, 'bust_z': lo[2] + 0.72 * total_h, 'crotch_z': lo[2] + 0.48 * total_h,
        'knee_z': lo[2] + 0.25 * total_h, 'ankle_z': lo[2] + 0.05 * total_h,
        'total_height': total_h, 'head_height': head_h, 'style': 'CUSTOM',
        'part': 'FULL_BODY' if is_full else 'HEAD_ONLY', 'pose': 'A_POSE',
    }


def build_local_bvh(mesh_obj):
    """Build a BVHTree of ``mesh_obj`` in its own local space."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh_obj.data)
        bm.normal_update()
        return BVHTree.FromBMesh(bm)
    finally:
        bm.free()
