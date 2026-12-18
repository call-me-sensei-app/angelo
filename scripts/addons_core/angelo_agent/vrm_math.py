# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 4x4 matrix, 3x3 normal-matrix, and quaternion helpers for VRM GLB normalization (NO_NUMPY_OK)."""

import math


def mat4_identity():
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat4_rot_y(radians):
    c, s = math.cos(radians), math.sin(radians)
    return [[c, 0.0, s, 0.0], [0.0, 1.0, 0.0, 0.0], [-s, 0.0, c, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat4_translation(t):
    return [
        [1.0, 0.0, 0.0, float(t[0])],
        [0.0, 1.0, 0.0, float(t[1])],
        [0.0, 0.0, 1.0, float(t[2])],
        [0.0, 0.0, 0.0, 1.0],
    ]


def mat4_mul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def mat4_from_col_major(arr):
    return [[float(arr[c * 4 + r]) for c in range(4)] for r in range(4)]


def mat4_to_col_major(m):
    return [float(m[r][c]) for c in range(4) for r in range(4)]


def is_identity_mat4(m, tol=1e-6):
    ident = mat4_identity()
    return all(abs(m[r][c] - ident[r][c]) <= tol for r in range(4) for c in range(4))


def quat_to_mat3(q):
    x, y, z, w = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    x, y, z, w = x / n, y / n, z / n, w / n
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return [
        [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
        [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
        [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
    ]


def mat3_to_quat(r):
    tr = r[0][0] + r[1][1] + r[2][2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w, x, y, z = 0.25 * s, (r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(max(1e-12, 1.0 + r[0][0] - r[1][1] - r[2][2])) * 2.0
        w, x, y, z = (r[2][1] - r[1][2]) / s, 0.25 * s, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s
    elif r[1][1] > r[2][2]:
        s = math.sqrt(max(1e-12, 1.0 + r[1][1] - r[0][0] - r[2][2])) * 2.0
        w, x, y, z = (r[0][2] - r[2][0]) / s, (r[0][1] + r[1][0]) / s, 0.25 * s, (r[1][2] + r[2][1]) / s
    else:
        s = math.sqrt(max(1e-12, 1.0 + r[2][2] - r[0][0] - r[1][1])) * 2.0
        w, x, y, z = (r[1][0] - r[0][1]) / s, (r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, 0.25 * s
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    return [x / n, y / n, z / n, w / n]


def node_local_mat4(node):
    if "matrix" in node:
        return mat4_from_col_major(node["matrix"])
    t = node.get("translation", (0.0, 0.0, 0.0))
    q = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    s = node.get("scale", (1.0, 1.0, 1.0))
    r = quat_to_mat3(q)
    return [
        [r[0][0] * s[0], r[0][1] * s[1], r[0][2] * s[2], float(t[0])],
        [r[1][0] * s[0], r[1][1] * s[1], r[1][2] * s[2], float(t[1])],
        [r[2][0] * s[0], r[2][1] * s[1], r[2][2] * s[2], float(t[2])],
        [0.0, 0.0, 0.0, 1.0],
    ]


def mat3_det(m):
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def mat3_inv_transpose(m):
    det = mat3_det(m)
    if abs(det) < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    inv_d = 1.0 / det
    return [
        [(m[1][1] * m[2][2] - m[1][2] * m[2][1]) * inv_d,
         (m[1][2] * m[2][0] - m[1][0] * m[2][2]) * inv_d,
         (m[1][0] * m[2][1] - m[1][1] * m[2][0]) * inv_d],
        [(m[0][2] * m[2][1] - m[0][1] * m[2][2]) * inv_d,
         (m[0][0] * m[2][2] - m[0][2] * m[2][0]) * inv_d,
         (m[0][1] * m[2][0] - m[0][0] * m[2][1]) * inv_d],
        [(m[0][1] * m[1][2] - m[0][2] * m[1][1]) * inv_d,
         (m[0][2] * m[1][0] - m[0][0] * m[1][2]) * inv_d,
         (m[0][0] * m[1][1] - m[0][1] * m[1][0]) * inv_d],
    ]


def quat_mul(a, b):
    """Hamilton product of two ``[x, y, z, w]`` quaternions."""
    ax, ay, az, aw = float(a[0]), float(a[1]), float(a[2]), float(a[3])
    bx, by, bz, bw = float(b[0]), float(b[1]), float(b[2]), float(b[3])
    x = aw * bx + ax * bw + ay * bz - az * by
    y = aw * by - ax * bz + ay * bw + az * bx
    z = aw * bz + ax * by - ay * bx + az * bw
    w = aw * bw - ax * bx - ay * by - az * bz
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    return [x / n, y / n, z / n, w / n]


def mat3_inv(m):
    det = mat3_det(m)
    if abs(det) < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    inv_t = mat3_inv_transpose(m)
    return [[inv_t[c][r] for c in range(3)] for r in range(3)]


def mat4_inv(m):
    """Invert an affine 4x4 transform matrix (row-major)."""
    a = [[m[r][c] for c in range(3)] for r in range(3)]
    ai = mat3_inv(a)
    tx, ty, tz = m[0][3], m[1][3], m[2][3]
    itx = -(ai[0][0] * tx + ai[0][1] * ty + ai[0][2] * tz)
    ity = -(ai[1][0] * tx + ai[1][1] * ty + ai[1][2] * tz)
    itz = -(ai[2][0] * tx + ai[2][1] * ty + ai[2][2] * tz)
    return [
        [ai[0][0], ai[0][1], ai[0][2], itx],
        [ai[1][0], ai[1][1], ai[1][2], ity],
        [ai[2][0], ai[2][1], ai[2][2], itz],
        [0.0, 0.0, 0.0, 1.0],
    ]


def mat4_transform_point(m, p):
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def mat4_transform_vec(m, v):
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def decompose_mat4(m):
    t = [m[0][3], m[1][3], m[2][3]]
    sx = math.sqrt(m[0][0] ** 2 + m[1][0] ** 2 + m[2][0] ** 2) or 1.0
    sy = math.sqrt(m[0][1] ** 2 + m[1][1] ** 2 + m[2][1] ** 2) or 1.0
    sz = math.sqrt(m[0][2] ** 2 + m[1][2] ** 2 + m[2][2] ** 2) or 1.0
    if mat3_det([[m[r][c] for c in range(3)] for r in range(3)]) < 0.0:
        sx = -sx
    rot = [[m[r][0] / sx, m[r][1] / sy, m[r][2] / sz] for r in range(3)]
    return t, mat3_to_quat(rot), [sx, sy, sz]


def compute_world_matrices(doc):
    """Return ``(world_mats, parent_of)`` across all glTF nodes."""
    nodes = doc.get("nodes") or []
    parent_of = [-1] * len(nodes)
    for idx, node in enumerate(nodes):
        for child in node.get("children") or ():
            if 0 <= child < len(nodes):
                parent_of[child] = idx
    world = [None] * len(nodes)
    visiting = set()

    def resolve(i):
        if world[i] is not None:
            return world[i]
        if i in visiting:
            raise ValueError(f"Cyclic glTF node parent hierarchy involving node {i}")
        visiting.add(i)
        loc = node_local_mat4(nodes[i])
        p = parent_of[i]
        world[i] = mat4_mul(resolve(p), loc) if p >= 0 else loc
        visiting.discard(i)
        return world[i]

    for i in range(len(nodes)):
        resolve(i)
    return world, parent_of
