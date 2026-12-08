# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic heads for Face Expressions' tests (numpy only): a closed or open ellipsoid head with a nose, lips, chin
and brow, optional eye and mouth openings, optional eyeballs and inner parts, at any size, proportion and turn.

Development cases only: the held-out set is real meshes the code was never developed on
(test_blender_face_rig.py), so nothing here can be what a rule was tuned to.
"""

import numpy as np


def _bump(x, z, cx, cz, sx, sz):
    return np.exp(-0.5 * (((x - cx) / sx) ** 2 + ((z - cz) / sz) ** 2))


def _sphere(centre, radius, rings=10, segments=16):
    th = np.linspace(0.0, np.pi, rings + 1)
    ph = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    t, p = np.meshgrid(th, ph, indexing="ij")
    pts = np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], axis=-1).reshape(-1, 3)
    tris = []
    for i in range(rings):
        for j in range(segments):
            a, b = i * segments + j, i * segments + (j + 1) % segments
            c, d = a + segments, b + segments
            tris += [(a, c, b), (b, c, d)]
    return pts * radius + centre, np.array(tris)


def head(size=1.0, eye_spacing=0.063, mouth_half=0.025, eye_radius=0.012, openings=True, eyeballs=True,
         teeth=False, tongue=False, turn=None, offset=(0.0, 0.0, 0.0), rings=120, segments=160, nose=0.022):
    """(points, triangles, truth landmarks {name: point}, parts {"EYE_L"...: indices}). Metres at size 1, facing
    -Y with +Z up before ``turn`` (a 3x3 rotation) and ``offset``."""
    rx, ry, rz = 0.078, 0.098, 0.115
    th = np.linspace(0.02, np.pi - 0.02, rings + 1)
    ph = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    t, p = np.meshgrid(th, ph, indexing="ij")
    x = rx * np.sin(t) * np.cos(p)
    y = ry * np.sin(t) * np.sin(p)
    z = rz * np.cos(t)
    ex, ez, mz, cz = 0.5 * eye_spacing, 0.022, -0.052, -0.088
    front = np.clip(-y / ry, 0.0, 1.0) ** 2
    push = (nose * _bump(x, z, 0.0, -0.012, 0.009, 0.014)
            + 0.006 * _bump(x, z, 0.0, mz + 0.007, mouth_half * 0.8, 0.0045)
            + 0.006 * _bump(x, z, 0.0, mz - 0.008, mouth_half * 0.8, 0.0050)
            + 0.008 * _bump(x, z, 0.0, cz, 0.016, 0.008)
            + 0.005 * _bump(x, z, ex, ez + 0.016, 0.014, 0.004) + 0.005 * _bump(x, z, -ex, ez + 0.016, 0.014, 0.004)
            - 0.006 * _bump(x, z, ex, ez, 0.011, 0.008) - 0.006 * _bump(x, z, -ex, ez, 0.011, 0.008))
    y = y - push * front
    pts = np.stack([x, y, z], axis=-1).reshape(-1, 3)
    tris = []
    quarter = segments // 4
    for i in range(rings):
        for j in range(segments):
            a, b = i * (segments) + j, i * segments + (j + 1) % segments
            c, d = a + segments, b + segments
            # Diagonals mirror across x = 0 (quad j mirrors quad segments/2 - 1 - j), so the head is symmetric.
            if (j // quarter) % 2 == 0:
                tris += [(a, b, c), (b, d, c)]
            else:
                tris += [(a, b, d), (a, d, c)]
    tris = np.array(tris)
    centre = pts[tris].mean(axis=1)
    if openings:
        cx, cy, czz = centre[:, 0], centre[:, 1], centre[:, 2]
        frontish = cy < -0.3 * ry
        eye_hole = (((cx - ex) / (1.2 * eye_radius)) ** 2 + ((czz - ez) / (0.45 * eye_radius)) ** 2 < 1.0) | \
                   (((cx + ex) / (1.2 * eye_radius)) ** 2 + ((czz - ez) / (0.45 * eye_radius)) ** 2 < 1.0)
        mouth_hole = ((cx / mouth_half) ** 2 + ((czz - mz) / 0.0035) ** 2) < 1.0
        tris = tris[~(frontish & (eye_hole | mouth_hole))]
    used = np.unique(tris)
    remap = -np.ones(len(pts), int)
    remap[used] = np.arange(len(used))
    pts, tris = pts[used], remap[tris]

    def front_y(px, pz):
        k = np.argmin((pts[:, 0] - px) ** 2 + (pts[:, 2] - pz) ** 2 + 10.0 * np.maximum(pts[:, 1], 0.0) ** 2)
        return pts[k, 1]

    eye_y = front_y(ex, ez + 0.6 * eye_radius) + 0.85 * eye_radius
    truth = {"EYE_L": (ex, eye_y, ez), "EYE_R": (-ex, eye_y, ez),
             "NOSE_TIP": (0.0, front_y(0.0, -0.012), -0.012),
             "MOUTH_L": (mouth_half, front_y(mouth_half, mz), mz), "MOUTH_R": (-mouth_half, front_y(-mouth_half, mz), mz),
             "LIP_UPPER": (0.0, front_y(0.0, mz + 0.007), mz + 0.007), "LIP_LOWER": (0.0, front_y(0.0, mz - 0.008), mz - 0.008),
             "CHIN": (0.0, front_y(0.0, cz), cz)}
    parts = {}
    blocks = [pts]
    tri_blocks = [tris]
    count = len(pts)

    def add(block, block_tris, key):
        nonlocal count
        blocks.append(block)
        tri_blocks.append(block_tris + count)
        parts.setdefault(key, []).append(np.arange(count, count + len(block)))
        count += len(block)

    if eyeballs:
        for tag, sx in (("EYE_L", ex), ("EYE_R", -ex)):
            ball, ball_tris = _sphere(np.array([sx, eye_y, ez]), eye_radius)
            add(ball, ball_tris, tag)
    if teeth:
        for zz in (mz + 0.004, mz - 0.004):
            ball, ball_tris = _sphere(np.array([0.0, front_y(0.0, mz) + 0.012, zz]), 0.006, 4, 8)
            ball[:, 0] *= mouth_half / 0.006 * 0.8
            add(ball, ball_tris, "RIGID")
    if tongue:
        ball, ball_tris = _sphere(np.array([0.0, front_y(0.0, mz) + 0.02, mz - 0.006]), 0.008, 6, 10)
        ball[:, 2] = mz - 0.006 + (ball[:, 2] - (mz - 0.006)) * 0.4
        add(ball, ball_tris, "TONGUE")
        truth["TONGUE"] = (0.0, front_y(0.0, mz) + 0.02, mz - 0.006)
    pts = np.concatenate(blocks)
    tris = np.concatenate(tri_blocks)
    turn = np.eye(3) if turn is None else np.asarray(turn, float)
    move = lambda q: (np.asarray(q, float) * size) @ turn.T + np.asarray(offset, float)  # noqa: E731
    flat = {k: (v if k == "RIGID" else np.concatenate(v)) for k, v in parts.items()}
    return move(pts), tris, {k: tuple(move(v)) for k, v in truth.items()}, flat


def rotation(axis, angle):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k
