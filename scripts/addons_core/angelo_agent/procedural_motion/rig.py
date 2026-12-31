# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Ported from Ajian Motion (MIT License, Copyright (c) 2026 Ajian Motion contributors / TY).
"""Pure-NumPy 51-joint neutral rig & kinematic helpers (+Y up, +Z forward, +X actor right, metres)."""

import numpy as np

from .math_np import Rotation as R, gaussian_filter1d as gf

I = np.eye(3, dtype=np.float64)
X, Y, Z = I[0], I[1], I[2]
rad = np.pi / 180.0


def _build_neutral_rig():
    ids_list = []
    labels_map = {}
    par_list = [-1] * 87
    T_arr = np.zeros((87, 3), dtype=np.float64)

    def joint(i, parent, name, offset):
        ids_list.append(i)
        labels_map[i] = name
        par_list[i] = parent
        T_arr[i] = T_arr[parent] + np.asarray(offset, dtype=np.float64)

    joint(1, 0, "hips", [0.0, 0.91, 0.0])
    joint(2, 1, "spine", [0.0, 0.155, 0.008])
    joint(3, 2, "chest", [0.0, 0.13, 0.009])
    joint(4, 3, "neck", [0.0, 0.148, 0.0])
    joint(5, 4, "head", [0.0, 0.105, 0.0])
    for s, j, side in [(-1, 6, "left"), (1, 32, "right")]:
        joint(j, 3, side + "Shoulder", [s * 0.024, 0.115, 0.0])
        joint(j + 1, j, side + "UpperArm", [s * 0.092, -0.029, 0.0])
        joint(j + 2, j + 1, side + "LowerArm", [s * 0.108, -0.207, 0.0])
        joint(j + 3, j + 2, side + "Hand", [s * 0.13, -0.155, 0.002])
        for f, digit in enumerate(["Index", "Middle", "Ring", "Little", "Thumb"]):
            k = j + 4 + 3 * f
            origin = [s * 0.044, -0.051, 0.029 - 0.017 * f] if f < 4 else [s * 0.002, -0.032, 0.03]
            joint(k, j + 3, side + digit + ("Proximal" if f < 4 else "Metacarpal"), origin)
            joint(
                k + 1,
                k,
                side + digit + ("Intermediate" if f < 4 else "Proximal"),
                [s * 0.025, -0.032, 0.002] if f < 4 else [s * 0.017, -0.026, 0.019],
            )
            joint(
                k + 2,
                k + 1,
                side + digit + "Distal",
                [s * 0.015, -0.018, 0.002] if f < 4 else [s * 0.012, -0.018, 0.011],
            )
    for s, j, side in [(-1, 69, "left"), (1, 83, "right")]:
        joint(j, 1, side + "UpperLeg", [s * 0.078, 0.0, 0.01])
        joint(j + 1, j, side + "LowerLeg", [s * 0.007, -0.415, 0.028])
        joint(j + 2, j + 1, side + "Foot", [s * 0.005, -0.42, -0.038])
        joint(j + 3, j + 2, side + "Toes", [s * 0.006, -0.05, 0.104])
    return ids_list, par_list, T_arr, np.tile(np.eye(3, dtype=np.float64), (len(T_arr), 1, 1)), labels_map


ids, par, T, B, labels = _build_neutral_rig()
JOINT_NAMES = tuple(labels[i] for i in ids)
ID_TO_COMPACT = {j: idx for idx, j in enumerate(ids)}
COMPACT_PARENTS = tuple(-1 if par[j] == 0 else ID_TO_COMPACT[par[j]] for j in ids)


def mag(v):
    return np.linalg.norm(v, axis=-1)


def unit(v):
    return v / np.maximum(mag(v)[..., None], 1e-10)


def dot(a, b):
    return np.sum(a * b, axis=-1)


def mv(a, b):
    return np.einsum("...ij,...j->...i", a, b)


def tr(a):
    return a.swapaxes(-1, -2)


def carry_digits(world, hand, previous):
    """Rotate all 15 world-space digit frames by the same change of palm (Ajian Motion PR #5)."""
    change = world[hand] @ tr(previous)
    for j in range(hand + 1, hand + 16):
        world[j] = change @ world[j]


def smooth(x, s):
    return gf(x, s, axis=0, mode="nearest")


def aim(x, y, z=0.0):
    x, y, z = np.broadcast_arrays(x, y, z)
    return np.stack([x, y, z], axis=-1)


def turn(x=0.0, y=0.0, z=0.0):
    """Intrinsic YZX Euler (yaw, sidebend, pitch) in degrees."""
    a = aim(y, z, x)
    return R.from_euler("YZX", a.reshape(-1, 3), degrees=True).as_matrix().reshape(a.shape[:-1] + (3, 3))


def spin(axis_vec, deg):
    a = np.asarray(deg, dtype=np.float64)[..., None] * unit(np.asarray(axis_vec, dtype=np.float64))
    return R.from_rotvec((a * rad).reshape(-1, 3)).as_matrix().reshape(a.shape[:-1] + (3, 3))


def align(x, y):
    x = unit(x)
    y = unit(y)
    a = np.cross(x, y)
    c = dot(x, y)
    v = np.concatenate([a, (1.0 + c)[..., None]], axis=-1)
    if np.min(1.0 + c) < 1e-8:
        bad = (1.0 + c) < 1e-8
        alt = np.broadcast_to(x, a.shape)[bad]
        v[bad, :3] = unit(np.cross(alt, I[np.argmin(np.abs(alt), axis=-1)]))
    return R.from_quat(v.reshape(-1, 4)).as_matrix().reshape(a.shape[:-1] + (3, 3))


def basis(z, hint):
    z = unit(z)
    y = unit(hint - dot(hint, z)[..., None] * z)
    x = np.cross(y, z)
    return np.stack([x, y, z], axis=-1)


def swing(a, b, c, d):
    return basis(c, d) @ tr(basis(a, b))


def blend(a, b, w):
    a, b = np.broadcast_arrays(a, b)
    r = R.from_matrix((tr(a) @ b).reshape(-1, 3, 3)).as_rotvec().reshape(a.shape[:-1])
    r = r * np.asarray(w, dtype=np.float64)[..., None]
    return a @ R.from_rotvec(r.reshape(-1, 3)).as_matrix().reshape(a.shape)


def unpack(body, q):
    body = np.asarray(body, dtype=np.float64)
    q_arr = np.asarray(q, dtype=np.float64)
    Q = R.from_quat(q_arr.reshape(-1, 4)).as_matrix().reshape(len(body), len(ids), 3, 3)
    p = {0: np.zeros_like(body), 1: body.copy()}
    D = {0: np.broadcast_to(I, (len(body), 3, 3)).copy()}
    for j, k in enumerate(ids):
        h = par[k]
        D[k] = D[h] @ B[h] @ Q[:, j] @ tr(B[k])
        if k != 1:
            p[k] = p[h] + mv(D[h], T[k] - T[h])
    return p, D


def pack(D, n):
    A = np.stack([tr(B[par[k]]) @ tr(D[par[k]]) @ D[k] @ B[k] for k in ids], axis=1)
    q = R.from_matrix(A.reshape(-1, 3, 3)).as_quat().reshape(n, len(ids), 4)
    if n > 1:
        q[1:] *= np.where(dot(q[1:], q[:-1]) < 0.0, -1.0, 1.0).cumprod(0)[:, :, None]
    return q


def chain(body, D):
    p = {1: body}
    for k in ids[1:]:
        h = par[k]
        p[k] = p[h] + mv(D[h], T[k] - T[h])
    return p


def vec(k):
    return T[k] - T[par[k]]


def flex(p, k):
    return np.arccos(np.clip(dot(unit(p[k] - p[k - 1]), unit(p[k + 1] - p[k])), -1.0, 1.0)) / rad


def sole(p, D, w):
    return np.stack(
        [
            p[w] + mv(D[w], np.array([0.0, -T[w, 1] + 0.002, -0.028])),
            p[w + 1] + mv(D[w + 1], np.array([0.0, -T[w + 1, 1] + 0.002, 0.012])),
        ],
        axis=1,
    )
