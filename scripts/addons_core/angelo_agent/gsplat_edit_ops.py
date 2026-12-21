# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native 3D Gaussian Splatting (3DGS) Editing, Relighting, Compositing & Conversion (v3.2.0)."""

import gzip
import math
from pathlib import Path
import struct

import numpy as np

from .v300_path_guard import require_write_path

try:
    import bmesh
    import bpy
    from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty
except ImportError:
    bmesh = bpy = None

SH_C0 = 0.28209479177387814
_SPZ_MAGIC = 0x5053474E  # "NGSP" little-endian (Niantic SPZ v2)
_SPZ_VERSION = 2
_MAX_SPZ_POINTS = 10_000_000
_MAX_SPZ_BYTES = 512 * 1024 * 1024
_SH_DEG_TO_BANDS = {0: 0, 1: 3, 2: 8, 3: 15}


def crop_mask(positions, *, mode="BOX", bounds=None, center=(0.0, 0.0, 0.0), radius=1.0,
              plane_origin=(0.0, 0.0, 0.0), plane_normal=(0.0, 0.0, 1.0), invert=False):
    """Compute a boolean keep-mask over ``(N, 3)`` splat positions for BOX, SPHERE, or PLANE crop."""
    pts = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    if len(pts) == 0:
        return np.zeros(0, dtype=bool)
    m = str(mode or "BOX").upper()
    if m == "SPHERE":
        c = np.asarray(center, dtype=np.float64)
        d2 = np.sum((pts - c[None, :]) ** 2, axis=1)
        keep = d2 <= float(radius) ** 2
    elif m == "PLANE":
        orig = np.asarray(plane_origin, dtype=np.float64)
        nrm = np.asarray(plane_normal, dtype=np.float64)
        nl = float(np.linalg.norm(nrm)) or 1.0
        nrm = nrm / nl
        keep = ((pts - orig[None, :]) @ nrm) >= 0.0
    else:
        if bounds is None:
            mn = np.percentile(pts, 5, axis=0)
            mx = np.percentile(pts, 95, axis=0)
        else:
            mn, mx = np.asarray(bounds[0], dtype=np.float64), np.asarray(bounds[1], dtype=np.float64)
        keep = np.all((pts >= mn[None, :]) & (pts <= mx[None, :]), axis=1)
    return (~keep) if invert else keep


def quat_mul_wxyz(q_rot, quats):
    """Left-multiply an ``(N, 4)`` array of ``(w, x, y, z)`` quaternions by a single ``q_rot``."""
    w1, x1, y1, z1 = [float(v) for v in q_rot]
    q = np.asarray(quats, dtype=np.float64)
    w2, x2, y2, z2 = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    out = np.column_stack([
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    ])
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return (out / np.maximum(norms, 1e-12)).astype(np.float32)


def mat3_to_quat_wxyz(R):
    """Convert a 3x3 proper rotation matrix into a unit ``(w, x, y, z)`` quaternion."""
    m = np.asarray(R, dtype=np.float64)
    tr = m[0, 0] + m[1, 1] + m[2, 2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        q = (0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s)
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        q = ((m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s)
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        q = ((m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s)
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        q = ((m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s)
    n = math.sqrt(sum(v * v for v in q)) or 1.0
    return tuple(v / n for v in q)


def rotate_sh_band1(sh1_coeffs, rot_3x3):
    """Apply exact Wigner-D L1 real SH rotation to ``(N, 3, 3)`` band-1 coefficients ``[Y1,-1; Y1,0; Y1,1]``.

    Standard Condon-Shortley real SH order: ``sh_0 ~ -y``, ``sh_1 ~ +z``, ``sh_2 ~ -x``.
    Under orthogonal rotation ``R``, ``Y1(R d) = D1(R) Y1(d)`` with ``D1 = P R P^T`` where
    ``P = [[0, -1, 0], [0, 0, 1], [-1, 0, 0]]``.
    """
    arr = np.asarray(sh1_coeffs, dtype=np.float64)
    R = np.asarray(rot_3x3, dtype=np.float64)
    P = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]], dtype=np.float64)
    D1 = P @ R @ P.T
    return np.einsum("ij,njc->nic", D1, arr).astype(np.float32)


def estimate_planar_normals(scales, rotations_wxyz):
    """Estimate PGSR surface normals as the world-rotated shortest-scale axis of each Gaussian."""
    sc = np.asarray(scales, dtype=np.float64)
    q = np.asarray(rotations_wxyz, dtype=np.float64)
    q = q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)
    w, x, y, z = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    # Rotation matrix columns (local X, Y, Z axes in world space)
    ax0 = np.column_stack([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)])
    ax1 = np.column_stack([2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)])
    ax2 = np.column_stack([2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)])
    axes = np.stack([ax0, ax1, ax2], axis=1)  # (N, 3, 3)
    min_idx = np.argmin(sc, axis=1)
    nrms = axes[np.arange(len(sc)), min_idx]
    return (nrms / np.maximum(np.linalg.norm(nrms, axis=1, keepdims=True), 1e-12)).astype(np.float32)


def sample_mesh_to_splats(verts, faces, *, colors=None, target_splats=25000, seed=42):
    """Convert triangle/quad mesh ``(verts, faces)`` into surface-aligned planar 3D Gaussian Splats."""
    v = np.asarray(verts, dtype=np.float64)
    tris = []
    for f in faces:
        if len(f) == 3:
            tris.append(f)
        elif len(f) > 3:
            for k in range(1, len(f) - 1):
                tris.append((f[0], f[k], f[k + 1]))
    if not tris:
        raise ValueError("Mesh has no faces to convert to 3D Gaussian Splats.")
    t_idx = np.asarray(tris, dtype=np.int64)
    p0, p1, p2 = v[t_idx[:, 0]], v[t_idx[:, 1]], v[t_idx[:, 2]]
    e1, e2 = p1 - p0, p2 - p0
    cross = np.cross(e1, e2)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    total_area = float(areas.sum())
    if total_area <= 1e-12:
        raise ValueError("Mesh has zero surface area.")

    n = max(16, int(target_splats))
    rng = np.random.default_rng(seed)
    probs = areas / total_area
    chosen = rng.choice(len(t_idx), size=n, p=probs)
    u = rng.random(n)
    w_b = rng.random(n)
    flip = (u + w_b) > 1.0
    u[flip] = 1.0 - u[flip]
    w_b[flip] = 1.0 - w_b[flip]
    a_b = 1.0 - u - w_b

    c_idx = t_idx[chosen]
    pos = (a_b[:, None] * v[c_idx[:, 0]] + u[:, None] * v[c_idx[:, 1]] + w_b[:, None] * v[c_idx[:, 2]]).astype(np.float32)

    # Vectorized tangent frame per unique triangle -> gather by chosen (100x faster than Python loop)
    t_nrm = cross / np.maximum(2.0 * areas[:, None], 1e-12)
    t_tan = e1 / np.maximum(np.linalg.norm(e1, axis=1, keepdims=True), 1e-12)
    t_bit = np.cross(t_nrm, t_tan)
    m00, m01, m02 = t_tan[:, 0], t_bit[:, 0], t_nrm[:, 0]
    m10, m11, m12 = t_tan[:, 1], t_bit[:, 1], t_nrm[:, 1]
    m20, m21, m22 = t_tan[:, 2], t_bit[:, 2], t_nrm[:, 2]
    tr = m00 + m11 + m22
    nt = len(t_idx)
    tri_q = np.empty((nt, 4), dtype=np.float64)
    c0 = tr > 0.0
    c1 = (~c0) & (m00 > m11) & (m00 > m22)
    c2 = (~c0) & (~c1) & (m11 > m22)
    c3 = (~c0) & (~c1) & (~c2)
    if c0.any():
        s = np.sqrt(np.maximum(tr[c0] + 1.0, 1e-12)) * 2.0
        tri_q[c0] = np.column_stack([0.25 * s, (m21[c0] - m12[c0]) / s, (m02[c0] - m20[c0]) / s, (m10[c0] - m01[c0]) / s])
    if c1.any():
        s = np.sqrt(np.maximum(1.0 + m00[c1] - m11[c1] - m22[c1], 1e-12)) * 2.0
        tri_q[c1] = np.column_stack([(m21[c1] - m12[c1]) / s, 0.25 * s, (m01[c1] + m10[c1]) / s, (m02[c1] + m20[c1]) / s])
    if c2.any():
        s = np.sqrt(np.maximum(1.0 + m11[c2] - m00[c2] - m22[c2], 1e-12)) * 2.0
        tri_q[c2] = np.column_stack([(m02[c2] - m20[c2]) / s, (m01[c2] + m10[c2]) / s, 0.25 * s, (m12[c2] + m21[c2]) / s])
    if c3.any():
        s = np.sqrt(np.maximum(1.0 + m22[c3] - m00[c3] - m11[c3], 1e-12)) * 2.0
        tri_q[c3] = np.column_stack([(m10[c3] - m01[c3]) / s, (m02[c3] + m20[c3]) / s, (m12[c3] + m21[c3]) / s, 0.25 * s])
    tri_q /= np.maximum(np.linalg.norm(tri_q, axis=1, keepdims=True), 1e-12)
    nrms = t_nrm[chosen]
    quats = tri_q[chosen].astype(np.float32)

    # Disk radius derived from average area per splat
    r_disk = max(1e-4, math.sqrt(total_area / (math.pi * n)) * 1.45)
    scales = np.tile(np.array([r_disk, r_disk, r_disk * 0.15], dtype=np.float32), (n, 1))

    if colors is not None:
        col = np.asarray(colors, dtype=np.float32)
        if len(col) == len(v):
            rgb = a_b[:, None] * col[c_idx[:, 0], :3] + u[:, None] * col[c_idx[:, 1], :3] + w_b[:, None] * col[c_idx[:, 2], :3]
        else:
            rgb = np.full((n, 3), 0.72, dtype=np.float32)
    else:
        rgb = np.full((n, 3), 0.72, dtype=np.float32)
    sh0 = ((np.clip(rgb, 0.0, 1.0) - 0.5) / SH_C0).astype(np.float32)
    rad_base = np.column_stack([sh0, np.full(n, 0.96, dtype=np.float32)]).astype(np.float32)
    return {"positions": pos, "radiance_base": rad_base, "scales": scales, "rotations": quats, "normals": nrms.astype(np.float32)}


def write_spz_v2(filepath, positions, radiance_base, scales, rotations_wxyz, *, sh_bands=()):
    """Write a compact gzipped SPZ v2 binary 3DGS file (~7x smaller than binary PLY), preserving SH bands."""
    out_p = require_write_path(filepath)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    pos, base = np.asarray(positions, dtype=np.float32), np.asarray(radiance_base, dtype=np.float32)
    sc, rot = np.asarray(scales, dtype=np.float32), np.asarray(rotations_wxyz, dtype=np.float32)
    n, frac_bits = len(pos), 12
    qpos = np.clip(np.round(pos * float(1 << frac_bits)), -(1 << 23), (1 << 23) - 1).astype(np.int32)
    pos_bytes = np.stack([(qpos & 0xFF).astype(np.uint8), ((qpos >> 8) & 0xFF).astype(np.uint8), ((qpos >> 16) & 0xFF).astype(np.uint8)], axis=2).tobytes()
    alpha_u8 = np.clip(np.round(base[:, 3] * 255.0), 0, 255).astype(np.uint8).tobytes()
    col_u8 = np.clip(np.round(np.clip(0.5 + SH_C0 * base[:, :3], 0.0, 1.0) * 255.0), 0, 255).astype(np.uint8).tobytes()
    sc_u8 = np.clip(np.round((np.log(np.maximum(sc, 1e-6)) + 10.0) * 16.0), 0, 255).astype(np.uint8).tobytes()
    rn = rot / np.maximum(np.linalg.norm(rot, axis=1, keepdims=True), 1e-12)
    xyz = rn[:, 1:4] * np.where(rn[:, 0:1] < 0.0, -1.0, 1.0)
    rot_u8 = np.clip(np.round(xyz * 127.5 + 127.5), 0, 255).astype(np.uint8).tobytes()
    sh_deg, sh_bytes = 0, b""
    if sh_bands:
        nb = len(sh_bands)
        sh_deg = 3 if nb >= 15 else (2 if nb >= 8 else (1 if nb >= 3 else 0))
        keep_b = _SH_DEG_TO_BANDS[sh_deg]
        if keep_b > 0:
            sh_arr = np.stack([np.asarray(b, dtype=np.float32) for b in sh_bands[:keep_b]], axis=1)  # (N, B, 3)
            sh_bytes = np.clip(np.round(sh_arr * 128.0 + 128.0), 0, 255).astype(np.uint8).tobytes()
    header = struct.pack("<IIIBBBB", _SPZ_MAGIC, _SPZ_VERSION, n, sh_deg, frac_bits, 0, 0)
    with gzip.open(out_p, "wb", compresslevel=6) as gz:
        gz.write(header + pos_bytes + alpha_u8 + col_u8 + sc_u8 + rot_u8 + sh_bytes)
    return {"ok": True, "path": str(out_p), "count": n, "sh_degree": sh_deg, "bytes": out_p.stat().st_size}


def read_spz_v2(filepath):
    """Read an Angelo / Niantic SPZ v2 ``.spz`` file with bounded gzip decompression & SH band preservation."""
    with gzip.open(Path(filepath), "rb") as gz:
        hdr = gz.read(16)
        if len(hdr) < 16:
            raise ValueError("Truncated SPZ v2 header.")
        magic, ver, n, sh_deg, frac_bits, _flags, _res = struct.unpack_from("<IIIBBBB", hdr, 0)
        if magic != _SPZ_MAGIC or ver != _SPZ_VERSION or sh_deg not in _SH_DEG_TO_BANDS or frac_bits > 24:
            raise ValueError("Invalid SPZ v2 header.")
        if n > _MAX_SPZ_POINTS:
            raise ValueError(f"SPZ point count {n} exceeds limit {_MAX_SPZ_POINTS}.")
        sh_b = _SH_DEG_TO_BANDS[sh_deg]
        body_len = n * (19 + sh_b * 3)
        if 16 + body_len > _MAX_SPZ_BYTES:
            raise ValueError(f"SPZ decompressed size {16 + body_len} exceeds safety limit {_MAX_SPZ_BYTES}.")
        raw = gz.read(body_len + 1)
    if len(raw) < body_len:
        raise ValueError("Truncated SPZ v2 payload.")
    if len(raw) > body_len:
        raise ValueError("SPZ v2 payload exceeds declared point count.")
    off = 0
    pb = np.frombuffer(raw, dtype=np.uint8, count=n * 9, offset=off).reshape(n, 3, 3); off += n * 9
    vals = pb[:, :, 0].astype(np.int32) | (pb[:, :, 1].astype(np.int32) << 8) | (pb[:, :, 2].astype(np.int32) << 16)
    pos = np.where(vals >= (1 << 23), vals - (1 << 24), vals).astype(np.float32) / float(1 << frac_bits)
    alpha = np.frombuffer(raw, dtype=np.uint8, count=n, offset=off).astype(np.float32) / 255.0; off += n
    rgb = np.frombuffer(raw, dtype=np.uint8, count=n * 3, offset=off).reshape(n, 3).astype(np.float32) / 255.0; off += n * 3
    rad_base = np.column_stack([(rgb - 0.5) / SH_C0, alpha]).astype(np.float32)
    scales = np.exp(np.frombuffer(raw, dtype=np.uint8, count=n * 3, offset=off).reshape(n, 3).astype(np.float32) / 16.0 - 10.0).astype(np.float32); off += n * 3
    xyz = (np.frombuffer(raw, dtype=np.uint8, count=n * 3, offset=off).reshape(n, 3).astype(np.float32) - 127.5) / 127.5; off += n * 3
    rots = np.concatenate([np.sqrt(np.maximum(0.0, 1.0 - np.sum(xyz * xyz, axis=1, keepdims=True))), xyz], axis=1).astype(np.float32)
    sh_bands = []
    if sh_b > 0:
        sh_all = (np.frombuffer(raw, dtype=np.uint8, count=n * sh_b * 3, offset=off).reshape(n, sh_b, 3).astype(np.float32) - 128.0) / 128.0
        sh_bands = [sh_all[:, k, :] for k in range(sh_b)]
    return {"positions": pos, "radiance_base": rad_base, "scales": scales, "rotations": rots, "sh_bands": sh_bands}


def _write_pointcloud_splat(name, pos, rad_base, scales, rots, sh_bands=(), normals=None, scene=None):
    """Create a native Blender 5.3 ``PointCloud(type='GAUSSIAN_SPLAT')`` datablock & object."""
    pc = bpy.data.pointclouds.new(name)
    if hasattr(pc, "type"):
        try: pc.type = "GAUSSIAN_SPLAT"
        except Exception: pass
    n = len(pos)
    pc.resize(n) if hasattr(pc, "resize") else pc.points.add(n)
    pc.attributes["position"].data.foreach_set("vector", np.asarray(pos, dtype=np.float32).ravel())
    (pc.attributes.get("radiance:base") or pc.attributes.new("radiance:base", "FLOAT_COLOR", "POINT")).data.foreach_set("color", np.asarray(rad_base, dtype=np.float32).ravel())
    (pc.attributes.get("scale") or pc.attributes.new("scale", "FLOAT_VECTOR", "POINT")).data.foreach_set("vector", np.asarray(scales, dtype=np.float32).ravel())
    (pc.attributes.get("rotation") or pc.attributes.new("rotation", "QUATERNION", "POINT")).data.foreach_set("value", np.asarray(rots, dtype=np.float32).ravel())
    for idx, band in enumerate(sh_bands):
        pc.attributes.new(f"radiance:sh_{idx}", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", np.asarray(band, dtype=np.float32).ravel())
    if normals is not None:
        (pc.attributes.get("normal") or pc.attributes.new("normal", "FLOAT_VECTOR", "POINT")).data.foreach_set("vector", np.asarray(normals, dtype=np.float32).ravel())
    obj = bpy.data.objects.new(name, pc)
    (scene or bpy.context.scene).collection.objects.link(obj)
    return obj


def _extract_cloud_arrays(obj, *, include_sh=True):
    from . import splat_mesh as sm
    attrs = obj.data.attributes
    pos = sm.read_attribute(attrs["position"], 3)
    base = sm.read_attribute(attrs["radiance:base"], 4)
    sc = sm.read_attribute(attrs["scale"], 3)
    rot = sm.read_attribute(attrs["rotation"], 4) if "rotation" in attrs else np.tile([1.0, 0.0, 0.0, 0.0], (len(pos), 1)).astype(np.float32)
    bands = []
    if include_sh:
        i = 0
        while f"radiance:sh_{i}" in attrs:
            bands.append(sm.read_attribute(attrs[f"radiance:sh_{i}"], 3))
            i += 1
    return pos, base, sc, rot, bands


def crop_splat_object(obj, *, mode="BOX", bounds=None, center=(0.0, 0.0, 0.0), radius=1.0,
                      plane_origin=(0.0, 0.0, 0.0), plane_normal=(0.0, 0.0, 1.0), invert=False, prune_floaters=False):
    """Crop or prune floaters directly on a Blender 5.3 3DGS PointCloud, returning a new compact object."""
    from . import splat_mesh as sm
    pos, base, sc, rot, bands = _extract_cloud_arrays(obj)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    world_pos = pos @ mw[:3, :3].T + mw[:3, 3]
    keep = crop_mask(world_pos, mode=mode, bounds=bounds, center=center, radius=radius,
                     plane_origin=plane_origin, plane_normal=plane_normal, invert=invert)
    if prune_floaters and keep.any():
        r = 1.5 * sc[keep].max(axis=1)
        sub_keep = sm.keep_mask(world_pos[keep], base[keep, 3], r)
        idx = np.flatnonzero(keep)
        keep[:] = False
        keep[idx[sub_keep]] = True
    out = _write_pointcloud_splat(
        f"{obj.name}_Cropped", pos[keep], base[keep], sc[keep], rot[keep],
        [b[keep] for b in bands],
    )
    out.matrix_world = obj.matrix_world.copy()
    return out, {"kept": int(keep.sum()), "removed": int((~keep).sum())}


def composite_splat_objects(objs, name="Angelo_GSplat_Composite", scene=None):
    """Merge multiple 3DGS PointClouds into world space with exact quaternion + Wigner-D L1 SH rotation."""
    all_p, all_b, all_s, all_r, all_sh = [], [], [], [], []
    max_bands = 0
    extracted = []
    for o in objs:
        pos, base, sc, rot, bands = _extract_cloud_arrays(o)
        mw = np.array(o.matrix_world, dtype=np.float64)
        R_lin = mw[:3, :3]
        u_s, _sv, vt = np.linalg.svd(R_lin)
        R_orth = u_s @ vt
        if np.linalg.det(R_orth) < 0:
            u_s[:, -1] *= -1.0
            R_orth = u_s @ vt
        uni_s = float(np.cbrt(abs(np.linalg.det(R_lin))))
        w_pos = (pos @ R_lin.T + mw[:3, 3]).astype(np.float32)
        w_sc = (sc * uni_s).astype(np.float32)
        w_rot = quat_mul_wxyz(mat3_to_quat_wxyz(R_orth), rot)
        rot_bands = list(bands)
        if len(rot_bands) >= 3:
            sh1 = np.stack(rot_bands[:3], axis=1)
            sh1_rot = rotate_sh_band1(sh1, R_orth)
            rot_bands[0], rot_bands[1], rot_bands[2] = sh1_rot[:, 0, :], sh1_rot[:, 1, :], sh1_rot[:, 2, :]
        max_bands = max(max_bands, len(rot_bands))
        extracted.append((w_pos, base, w_sc, w_rot, rot_bands))
    for w_pos, base, w_sc, w_rot, rot_bands in extracted:
        all_p.append(w_pos); all_b.append(base); all_s.append(w_sc); all_r.append(w_rot)
        while len(rot_bands) < max_bands:
            rot_bands.append(np.zeros((len(w_pos), 3), dtype=np.float32))
        all_sh.append(rot_bands)
    merged_bands = [np.concatenate([e[k] for e in all_sh], axis=0) for k in range(max_bands)] if max_bands else []
    obj = _write_pointcloud_splat(
        name, np.concatenate(all_p, axis=0), np.concatenate(all_b, axis=0),
        np.concatenate(all_s, axis=0), np.concatenate(all_r, axis=0), merged_bands, scene=scene,
    )
    return obj, {"sources": len(objs), "splats": len(obj.data.points)}


def make_relightable_gsplat_material(obj, *, relight_strength=0.85, roughness=0.55, metallic=0.0, skip_normals=False):
    """Attach PGSR planar normals + native Cycles/EEVEE Principled BSDF relighting shader to a 3DGS cloud."""
    if not skip_normals:
        _pos, _base, sc, rot, _bands = _extract_cloud_arrays(obj, include_sh=False)
        nrms = estimate_planar_normals(sc, rot)
        an = obj.data.attributes.get("normal") or obj.data.attributes.new("normal", "FLOAT_VECTOR", "POINT")
        an.data.foreach_set("vector", nrms.ravel())

    mat = bpy.data.materials.new(f"{obj.name}_RelightPBR")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    n_rad = nt.nodes.new("ShaderNodeAttribute"); n_rad.attribute_name = "radiance"; n_rad.location = (-600, 120)
    n_nrm = nt.nodes.new("ShaderNodeAttribute"); n_nrm.attribute_name = "normal"; n_nrm.location = (-600, -140)
    n_bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); n_bsdf.location = (-220, 180)
    n_bsdf.inputs["Roughness"].default_value = float(roughness)
    n_bsdf.inputs["Metallic"].default_value = float(metallic)
    n_emit = nt.nodes.new("ShaderNodeEmission"); n_emit.location = (-220, -140)
    n_mix = nt.nodes.new("ShaderNodeMixShader"); n_mix.location = (120, 40)
    n_mix.inputs["Fac"].default_value = float(max(0.0, min(1.0, relight_strength)))
    n_out = nt.nodes.new("ShaderNodeOutputMaterial"); n_out.location = (360, 40)
    nt.links.new(n_rad.outputs["Color"], n_bsdf.inputs["Base Color"])
    nt.links.new(n_nrm.outputs["Vector"], n_bsdf.inputs["Normal"])
    nt.links.new(n_rad.outputs["Color"], n_emit.inputs["Color"])
    nt.links.new(n_emit.outputs["Emission"], n_mix.inputs[1])
    nt.links.new(n_bsdf.outputs["BSDF"], n_mix.inputs[2])
    nt.links.new(n_mix.outputs["Shader"], n_out.inputs["Surface"])
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return mat


def mesh_to_gsplat_object(mesh_obj, *, target_splats=25000, scene=None):
    """Convert any Blender Mesh object into a native relightable 3D Gaussian Splat PointCloud."""
    mesh = mesh_obj.data
    mw = mesh_obj.matrix_world
    verts = [tuple(mw @ v.co) for v in mesh.vertices]
    faces = [list(p.vertices) for p in mesh.polygons]
    colors = None
    ca = getattr(mesh, "color_attributes", None)
    if ca and ca.active_color and ca.active_color.domain == "POINT":
        flat = np.empty(len(mesh.vertices) * 4, dtype=np.float32)
        ca.active_color.data.foreach_get("color", flat)
        colors = flat.reshape(-1, 4)
    sampled = sample_mesh_to_splats(verts, faces, colors=colors, target_splats=target_splats)
    obj = _write_pointcloud_splat(
        f"{mesh_obj.name}_3DGS", sampled["positions"], sampled["radiance_base"],
        sampled["scales"], sampled["rotations"], normals=sampled["normals"], scene=scene,
    )
    make_relightable_gsplat_material(obj, relight_strength=0.85, skip_normals=True)
    return obj


if bpy is not None:
    from .ui_text import rpt_

    class ANGELO_OT_gsplat_crop(bpy.types.Operator):
        bl_idname = "angelo.gsplat_crop"
        bl_label = "Crop 3DGS Splats"
        bl_description = "Crop or prune floaters directly on a 3D Gaussian Splat cloud"
        bl_options = {"REGISTER", "UNDO"}
        mode: EnumProperty(name="Mode", items=(("BOX", "Box", ""), ("SPHERE", "Sphere", ""), ("PLANE", "Plane", "")), default="SPHERE")
        center: FloatVectorProperty(name="Center", default=(0.0, 0.0, 0.0), size=3)
        radius: FloatProperty(name="Radius", default=2.0, min=0.01)
        invert: BoolProperty(name="Invert", default=False)
        prune_floaters: BoolProperty(name="Prune Floaters", default=True)

        def execute(self, context):
            from . import splat_mesh as sm
            if not sm.is_splat_cloud(context.active_object):
                self.report({"ERROR"}, "Select a 3D Gaussian Splat PointCloud first.")
                return {"CANCELLED"}
            out, rep = crop_splat_object(context.active_object, mode=self.mode, center=tuple(self.center),
                                         radius=self.radius, invert=self.invert, prune_floaters=self.prune_floaters)
            self.report({"INFO"}, rpt_("{name}: kept {kept} splats (removed {removed}).", name=out.name, kept=rep["kept"], removed=rep["removed"]))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_relight(bpy.types.Operator):
        bl_idname = "angelo.gsplat_relight"
        bl_label = "Enable 3DGS PBR Relighting"
        bl_description = "Estimate planar normals and attach a Cycles/EEVEE Principled BSDF relighting shader"
        bl_options = {"REGISTER", "UNDO"}
        relight_strength: FloatProperty(name="Relight Strength", default=0.85, min=0.0, max=1.0)
        roughness: FloatProperty(name="Roughness", default=0.55, min=0.0, max=1.0)
        metallic: FloatProperty(name="Metallic", default=0.0, min=0.0, max=1.0)

        def execute(self, context):
            from . import splat_mesh as sm
            if not sm.is_splat_cloud(context.active_object):
                self.report({"ERROR"}, "Select a 3D Gaussian Splat PointCloud first.")
                return {"CANCELLED"}
            mat = make_relightable_gsplat_material(context.active_object, relight_strength=self.relight_strength,
                                                   roughness=self.roughness, metallic=self.metallic)
            self.report({"INFO"}, rpt_("Attached relightable shader '{name}'.", name=mat.name))
            return {"FINISHED"}

    class ANGELO_OT_gsplat_composite(bpy.types.Operator):
        bl_idname = "angelo.gsplat_composite"
        bl_label = "Composite 3DGS Captures"
        bl_description = "Merge selected 3D Gaussian Splat clouds in world space with SH band rotation"
        bl_options = {"REGISTER", "UNDO"}

        def execute(self, context):
            from . import splat_mesh as sm
            clouds = [o for o in context.selected_objects if sm.is_splat_cloud(o)]
            if len(clouds) < 2:
                self.report({"ERROR"}, "Select at least two 3D Gaussian Splat clouds to composite.")
                return {"CANCELLED"}
            out, rep = composite_splat_objects(clouds, scene=context.scene)
            self.report({"INFO"}, rpt_("Composited {sources} clouds into '{name}' ({splats} splats).", sources=rep["sources"], name=out.name, splats=rep["splats"]))
            return {"FINISHED"}

    class ANGELO_OT_mesh_to_gsplat(bpy.types.Operator):
        bl_idname = "angelo.mesh_to_gsplat"
        bl_label = "Mesh to 3DGS Splats"
        bl_description = "Convert the active mesh into a native relightable 3D Gaussian Splat cloud"
        bl_options = {"REGISTER", "UNDO"}
        target_splats: IntProperty(name="Splat Count", default=25000, min=100, max=1_000_000)

        def execute(self, context):
            obj = context.active_object
            if obj is None or obj.type != "MESH":
                self.report({"ERROR"}, "Select a Mesh object first.")
                return {"CANCELLED"}
            out = mesh_to_gsplat_object(obj, target_splats=self.target_splats, scene=context.scene)
            self.report({"INFO"}, rpt_("Created 3DGS cloud '{name}' ({splats} splats).", name=out.name, splats=len(out.data.points)))
            return {"FINISHED"}

    GSPLAT_EDIT_CLASSES = (ANGELO_OT_gsplat_crop, ANGELO_OT_gsplat_relight, ANGELO_OT_gsplat_composite, ANGELO_OT_mesh_to_gsplat)
else:
    GSPLAT_EDIT_CLASSES = ()
