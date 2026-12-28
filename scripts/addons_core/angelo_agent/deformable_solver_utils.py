# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy utilities for Unified Deformable Physics: frame mapping, .npz neural optimizer,
rest-metric/hinge precomputation, CSR graphs, tet-cage skinning, and binary PointCache2 (.pc2).
"""

import hashlib
import math
import os
import struct
import zipfile
from pathlib import Path

import numpy as np

MIN_LOG_SCALE = -20.0


def cloth_prediction(pos, vel, prev_vz, gravity, damping, dt, mode, role):
    """Match the native inertial, adaptive and gravity warm starts."""
    if role != "CLOTH":
        target = pos + dt * vel * (1.0 - damping * dt * 8.0) + dt * dt * gravity
        return (pos + dt * dt * gravity if mode == "GRAVITY" else target.copy()), target
    velocity = vel * math.exp(-damping * dt * 8.0)
    inertial = pos + dt * velocity
    target = inertial + (dt * dt) * gravity
    if mode == "GRAVITY":
        return target.copy(), target
    if mode == "ADAPTIVE":
        dz = np.clip((prev_vz - velocity[:, 2]) * dt, 0.0, abs(gravity[2]) * dt * dt)
        inertial[:, 2] -= dz
    return inertial, target


def add_body_friction(grad, diag, x, prev, contact, radius, friction):
    """Quadratic normal load and smoothed Coulomb friction on the local contact plane."""
    points, normals, distances = contact
    gap = np.einsum("ij,ij->i", x - points, normals)
    hit = (gap < radius) & (np.abs(distances) < max(3 * radius, 0.02))
    if not np.any(hit):
        return
    normal = normals[hit]
    stiffness = 1.0e4  # NativeDeformableSession body stiffness
    load = stiffness * (radius - gap[hit]) ** 2 / radius
    delta = x[hit] - prev[hit]
    tangent = delta - normal * np.einsum("ij,ij->i", delta, normal)[:, None]
    length = np.linalg.norm(tangent, axis=1)
    ratio = np.minimum(length / 1e-3, 1.0)
    drag = friction * load * ratio * (2.0 - ratio) / np.maximum(length, 1e-10)
    grad[hit] += tangent * drag[:, None] - normal * load[:, None]
    diag[hit] += stiffness


MAX_WEIGHTS_BYTES = 16 * 1024 * 1024
DEFAULT_WEIGHTS_FILENAME = "deformable_opt_2026_12_08.npz"
DEFAULT_WEIGHTS_SHA256 = "10f8385b0ee25ba2c4fa0034c6d56a33a50c5b5d316dbc001b949437991db6ae"

FULL_NN_KEYS = (
    "input_encoder.0.weight", "input_encoder.0.bias",
    "input_encoder.2.weight", "input_encoder.2.bias",
    "blocks.0.norm1.weight", "blocks.0.norm1.bias",
    "blocks.0.projection.weight", "blocks.0.projection.bias",
    "blocks.0.norm2.weight", "blocks.0.norm2.bias",
    "blocks.0.mlp.0.weight", "blocks.0.mlp.0.bias",
    "blocks.0.mlp.2.weight", "blocks.0.mlp.2.bias",
    "output_norm.weight", "output_norm.bias",
    "direction_head.0.weight", "direction_head.0.bias",
    "direction_head.2.weight", "direction_head.2.bias",
    "scale_head.0.weight", "scale_head.0.bias",
    "scale_head.2.weight", "scale_head.2.bias",
)

_LEGACY_NN_KEYS = (
    "enc_w", "enc_b", "msg_w", "msg_b", "mlp1_w", "mlp1_b", "mlp2_w", "mlp2_b",
    "dir_w", "dir_b", "scale_w", "scale_b",
)

_CACHED_DEFAULT_WEIGHTS = None


def default_neural_weights_path():
    """Return path to the bundled verified Apache-2.0 learned-step optimizer checkpoint (.npz)."""
    return Path(__file__).resolve().parent / "assets" / DEFAULT_WEIGHTS_FILENAME


def load_default_neural_weights():
    """Load and cache the bundled verified 113,574-parameter learned-step optimizer weights."""
    global _CACHED_DEFAULT_WEIGHTS
    if _CACHED_DEFAULT_WEIGHTS is not None:
        return _CACHED_DEFAULT_WEIGHTS
    p = default_neural_weights_path()
    if not p.exists():
        return None
    _CACHED_DEFAULT_WEIGHTS = load_neural_step_weights(p, expected_sha256=DEFAULT_WEIGHTS_SHA256)
    return _CACHED_DEFAULT_WEIGHTS


def blender_to_yup(pts):
    """Exact orthogonal Z-up -> Y-up transform: (x, y, z) -> (x, z, -y)."""
    p = np.asarray(pts, dtype=np.float64)
    out = np.empty_like(p)
    out[..., 0], out[..., 1], out[..., 2] = p[..., 0], p[..., 2], -p[..., 1]
    return out


def yup_to_blender(pts):
    """Inverse orthogonal Y-up -> Z-up transform: (x, y, z) -> (x, -z, y)."""
    p = np.asarray(pts, dtype=np.float64)
    out = np.empty_like(p)
    out[..., 0], out[..., 1], out[..., 2] = p[..., 0], -p[..., 2], p[..., 1]
    return out


def _allowed_weights_roots(blend_dir=None):
    roots = [(Path(__file__).resolve().parent / "assets").resolve()]
    for env_key in ("ANGELO_LIBRARY_DIR", "ANGELO_STATE_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            roots.append(Path(raw).resolve())
    if blend_dir:
        roots.append(Path(blend_dir).resolve())
    return roots


def confine_weights_path(npz_path, *, blend_dir=None):
    """Ensure ``weights_npz_path`` resolves inside bundled assets, library/state dirs, or current .blend dir."""
    raw = str(npz_path or "").strip()
    if not raw:
        raise ValueError("Weights archive path must not be empty")
    resolved = Path(raw).resolve()
    from . import policy_deny_read
    if policy_deny_read.denies(resolved):
        raise policy_deny_read.Denied(f"Weights archive path {npz_path!r} is blocked by a deny-read policy")
    if not any(resolved.is_relative_to(root) for root in _allowed_weights_roots(blend_dir=blend_dir)):
        raise ValueError(f"Weights archive path {npz_path!r} is outside permitted directories")
    return resolved


def load_neural_step_weights(npz_path, *, expected_sha256=None, confined=True, blend_dir=None):
    """Load non-executable ``.npz`` learned step-optimizer weights (``allow_pickle=False`` + SHA-256 + shape check)."""
    p = confine_weights_path(npz_path, blend_dir=blend_dir) if confined else Path(npz_path)
    if not p.is_file():
        raise ValueError(f"Weights archive not found: {npz_path}")
    if p.suffix.lower() != ".npz":
        raise ValueError("Only non-executable .npz weight archives are permitted")
    if p.stat().st_size > MAX_WEIGHTS_BYTES:
        raise ValueError(f"Weights archive exceeds {MAX_WEIGHTS_BYTES // (1024 * 1024)} MB size limit")
    max_uncompressed = MAX_WEIGHTS_BYTES * 4
    try:
        with zipfile.ZipFile(p, "r") as zf:
            infos = zf.infolist()
            if len(infos) > 64:
                raise ValueError("Weights archive contains too many entries")
            total_uncompressed = 0
            for info in infos:
                if info.file_size < 0 or info.file_size > max_uncompressed:
                    raise ValueError(f"Weights archive member {info.filename!r} exceeds decoded size limit")
                total_uncompressed += info.file_size
                if total_uncompressed > max_uncompressed:
                    raise ValueError("Weights archive exceeds decoded size limit")
    except zipfile.BadZipFile as err:
        raise ValueError(f"Invalid weights archive: {err}") from err
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    if expected_sha256 and digest.lower() != str(expected_sha256).strip().lower():
        raise ValueError(f"Weights SHA-256 mismatch: expected {expected_sha256}, got {digest}")

    weights = {}
    with np.load(p, allow_pickle=False) as arc:
        files = set(arc.files)
        if all(k in files for k in FULL_NN_KEYS):
            schema, keys = "full_24", FULL_NN_KEYS
        elif all(k in files for k in _LEGACY_NN_KEYS):
            schema, keys = "legacy_12", _LEGACY_NN_KEYS
        else:
            missing = [k for k in FULL_NN_KEYS if k not in files]
            raise ValueError(f"Invalid weights archive; missing keys: {missing[:6]}")
        for k in keys:
            arr = np.ascontiguousarray(arc[k], dtype=np.float32)
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"Non-finite values in weight tensor {k!r}")
            weights[k] = arr

    if schema == "full_24":
        e0 = weights["input_encoder.0.weight"]
        if e0.ndim != 2 or int(e0.shape[0]) <= 0:
            raise ValueError("Incompatible 24-tensor learned step-optimizer weight dimensions")
        w = int(e0.shape[0])
        exp = {
            "input_encoder.0.weight": (w, 9), "input_encoder.0.bias": (w,),
            "input_encoder.2.weight": (w, w), "input_encoder.2.bias": (w,),
            "blocks.0.norm1.weight": (w,), "blocks.0.norm1.bias": (w,),
            "blocks.0.projection.weight": (w, w), "blocks.0.projection.bias": (w,),
            "blocks.0.norm2.weight": (w,), "blocks.0.norm2.bias": (w,),
            "blocks.0.mlp.0.weight": (4 * w, w), "blocks.0.mlp.0.bias": (4 * w,),
            "blocks.0.mlp.2.weight": (w, 4 * w), "blocks.0.mlp.2.bias": (w,),
            "output_norm.weight": (w,), "output_norm.bias": (w,),
            "direction_head.0.weight": (w, w), "direction_head.0.bias": (w,),
            "direction_head.2.weight": (3, w), "direction_head.2.bias": (3,),
            "scale_head.0.weight": (w, w), "scale_head.0.bias": (w,),
            "scale_head.2.weight": (3, w), "scale_head.2.bias": (3,),
        }
        weights["_width"] = w
    else:
        ew, m1 = weights["enc_w"], weights["mlp1_w"]
        if ew.ndim != 2 or m1.ndim != 2 or int(ew.shape[1]) <= 0 or int(m1.shape[1]) <= 0:
            raise ValueError("Incompatible learned step-optimizer weight dimensions")
        h, m = int(ew.shape[1]), int(m1.shape[1])
        exp = {
            "enc_w": (9, h), "enc_b": (h,), "msg_w": (h, h), "msg_b": (h,),
            "mlp1_w": (h, m), "mlp1_b": (m,), "mlp2_w": (m, h), "mlp2_b": (h,),
            "dir_w": (h, 3), "dir_b": (3,), "scale_w": (h, 3), "scale_b": (3,),
        }
        weights["_width"] = h
    for k, shape in exp.items():
        if weights[k].shape != shape:
            raise ValueError(f"Incompatible shape for {k!r}: got {weights[k].shape}, expected {shape}")
    weights["_schema"], weights["_sha256"] = schema, digest
    return weights


def _layer_norm(x, weight=None, bias=None, eps=1e-5):
    m = x.mean(axis=-1, keepdims=True)
    y = (x - m) / np.sqrt(np.mean((x - m) ** 2, axis=-1, keepdims=True) + eps)
    if weight is not None:
        y = y * weight
    return y + bias if bias is not None else y


def _silu(x):
    return x / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


def _gelu(x):
    # Exact erf GELU (0.5 * x * (1 + erf(x / sqrt(2)))) via vectorized Abramowitz-Stegun (max err < 1.5e-7).
    z = x * 0.7071067811865475
    az = np.abs(z)
    t = 1.0 / (1.0 + 0.3275911 * az)
    poly = (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t
    erf_v = np.sign(z) * (1.0 - poly * np.exp(-az * az))
    return 0.5 * x * (1.0 + erf_v)


def _free_rms(raw_grad_y, pinned_mask):
    free = (~pinned_mask) if pinned_mask is not None else np.ones(len(raw_grad_y), dtype=bool)
    vals = raw_grad_y[free]
    tiny = float(np.finfo(np.float32).tiny)
    if len(vals) == 0:
        return tiny
    peak = float(np.max(np.abs(vals)))
    if peak <= 0.0:
        return tiny
    scaled = vals / peak
    ms = float(np.mean(scaled * scaled))
    return max(peak * math.sqrt(max(ms, tiny)), tiny)


def build_csr_graph(num_verts, edges):
    """Build symmetric undirected CSR adjacency graph including self-loops for every vertex."""
    n = int(num_verts)
    rows = [[i] for i in range(n)]
    for a, b in edges:
        ia, ib = int(a), int(b)
        if 0 <= ia < n and 0 <= ib < n and ia != ib:
            rows[ia].append(ib)
            rows[ib].append(ia)
    row_ptr = np.zeros(n + 1, dtype=np.int32)
    flat = []
    for i, nbrs in enumerate(rows):
        flat.extend(nbrs)
        row_ptr[i + 1] = len(flat)
    return row_ptr, np.asarray(flat, dtype=np.int32)


def neural_step_forward(
    grad_cur, grad_prev, prev_dx, log_scale, adj_src, adj_dst, weights,
    *, pinned_mask=None, max_log_scale=None,
):
    """Evaluate 1 learned MeanGraphBlock optimization step in Y-up coordinates (exact 24-tensor or legacy 12-tensor)."""
    n = len(grad_cur)
    g_cur_y = blender_to_yup(grad_cur)
    g_prev_y = blender_to_yup(grad_prev)
    dx_y = blender_to_yup(prev_dx)
    if pinned_mask is not None and np.any(pinned_mask):
        g_cur_y = g_cur_y.copy()
        g_prev_y = g_prev_y.copy()
        dx_y = dx_y.copy()
        g_cur_y[pinned_mask] = 0.0
        g_prev_y[pinned_mask] = 0.0
        dx_y[pinned_mask] = 0.0

    rms = _free_rms(g_cur_y, pinned_mask)
    tiny = float(np.finfo(np.float32).tiny)
    s_exp = np.maximum(np.exp(np.clip(log_scale, MIN_LOG_SCALE, 2.0)), tiny)
    feats = np.concatenate([
        10.0 * np.tanh((g_cur_y / rms) / 10.0),
        10.0 * np.tanh((g_prev_y / rms) / 10.0),
        10.0 * np.tanh((dx_y / s_exp[None, :]) / 10.0),
    ], axis=1).astype(np.float32)

    if weights.get("_schema") == "full_24":
        h = _silu(feats @ weights["input_encoder.0.weight"].T + weights["input_encoder.0.bias"])
        h = h @ weights["input_encoder.2.weight"].T + weights["input_encoder.2.bias"]

        h_ln1 = _layer_norm(h, weights["blocks.0.norm1.weight"], weights["blocks.0.norm1.bias"])
        agg, cnt = h_ln1.copy(), np.ones((n, 1), dtype=np.float32)
        if len(adj_src):
            np.add.at(agg, adj_src, h_ln1[adj_dst])
            np.add.at(cnt, adj_src, 1.0)
        h = h + ((agg / cnt) @ weights["blocks.0.projection.weight"].T + weights["blocks.0.projection.bias"])

        h_ln2 = _layer_norm(h, weights["blocks.0.norm2.weight"], weights["blocks.0.norm2.bias"])
        mlp_h = _gelu(h_ln2 @ weights["blocks.0.mlp.0.weight"].T + weights["blocks.0.mlp.0.bias"])
        h = h + (mlp_h @ weights["blocks.0.mlp.2.weight"].T + weights["blocks.0.mlp.2.bias"])

        h_out = _layer_norm(h, weights["output_norm.weight"], weights["output_norm.bias"])
        d_h = _silu(h_out @ weights["direction_head.0.weight"].T + weights["direction_head.0.bias"])
        direction = np.tanh(d_h @ weights["direction_head.2.weight"].T + weights["direction_head.2.bias"]).astype(np.float64)

        pooled = h_out.mean(axis=0, dtype=np.float64).astype(np.float32)
        s_h = _silu(pooled @ weights["scale_head.0.weight"].T + weights["scale_head.0.bias"])
        raw_s = (s_h @ weights["scale_head.2.weight"].T + weights["scale_head.2.bias"]).astype(np.float64)
        ctrl = 2.0 * np.tanh(raw_s / 2.0) - 1.0
        new_log_scale = np.maximum(np.asarray(log_scale, dtype=np.float64) + ctrl, MIN_LOG_SCALE)
        if max_log_scale is not None:
            new_log_scale = np.minimum(new_log_scale, float(max_log_scale))
        upd_y = direction * np.exp(new_log_scale)[None, :]
    else:
        h = feats @ weights["enc_w"] + weights["enc_b"]
        h_ln = _layer_norm(h)
        agg, cnt = h_ln.copy(), np.ones((n, 1), dtype=np.float32)
        if len(adj_src):
            np.add.at(agg, adj_src, h_ln[adj_dst])
            np.add.at(cnt, adj_src, 1.0)
        h = h + ((agg / cnt) @ weights["msg_w"] + weights["msg_b"])
        h = h + (_gelu(_layer_norm(h) @ weights["mlp1_w"] + weights["mlp1_b"]) @ weights["mlp2_w"] + weights["mlp2_b"])
        h_out = _layer_norm(h)
        direction = np.tanh(h_out @ weights["dir_w"] + weights["dir_b"]).astype(np.float64)
        d_log_s = np.clip((h_out.mean(axis=0) @ weights["scale_w"] + weights["scale_b"]).astype(np.float64), -0.5, 0.5)
        new_log_scale = np.clip(np.asarray(log_scale, dtype=np.float64) + d_log_s, -12.0, 1.5)
        upd_y = direction * np.exp(new_log_scale)[None, :]

    if pinned_mask is not None and np.any(pinned_mask):
        upd_y[pinned_mask] = 0.0
    return yup_to_blender(upd_y), new_log_scale


def compute_triangle_rest_data(rest_pos, tris):
    """Precompute 2D rest inverse deformation matrices (dm_inv) and areas for Stable Neo-Hookean cloth."""
    p, t = np.asarray(rest_pos, dtype=np.float64), np.asarray(tris, dtype=np.int32)
    nt = len(t)
    dm_inv, areas = np.zeros((nt, 4), dtype=np.float32), np.zeros(nt, dtype=np.float32)
    if nt == 0:
        return dm_inv, areas
    e1, e2 = p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]
    l1 = np.linalg.norm(e1, axis=1)
    ok = l1 > 1e-8
    u = np.zeros_like(e1)
    u[ok] = e1[ok] / l1[ok, None]
    x2 = np.einsum("ij,ij->i", e2, u)
    y2 = np.linalg.norm(e2 - x2[:, None] * u, axis=1)
    det = l1 * y2
    valid = ok & (det > 1e-10)
    areas[valid] = (0.5 * det[valid]).astype(np.float32)
    inv_l1, inv_y2 = np.zeros_like(l1), np.zeros_like(y2)
    inv_l1[valid], inv_y2[valid] = 1.0 / l1[valid], 1.0 / y2[valid]
    # dm = [[l1, x2], [0, y2]] -> dm_inv = [[1/l1, -x2/(l1*y2)], [0, 1/y2]] stored row-major (00, 01, 10, 11)
    dm_inv[valid, 0] = inv_l1[valid].astype(np.float32)
    dm_inv[valid, 1] = (-x2[valid] * inv_l1[valid] * inv_y2[valid]).astype(np.float32)
    dm_inv[valid, 2], dm_inv[valid, 3] = 0.0, inv_y2[valid].astype(np.float32)
    return dm_inv, areas


def compute_dihedral_hinges(rest_pos, tris, preserve_rest_shape=True):
    """Build interior edge hinges (x0, x1, x2, x3) with rest angles and geometric bending weights."""
    p = np.asarray(rest_pos, dtype=np.float64)
    edge_map = {}
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v, opp in ((ia, ib, ic), (ib, ic, ia), (ic, ia, ib)):
            key = (min(u, v), max(u, v))
            edge_map.setdefault(key, []).append((u, v, opp))
    hinges, rest_angles, geom_weights = [], [], []
    for (u, v), adj in edge_map.items():
        if len(adj) != 2:
            continue
        x0, x1 = adj[0][2], adj[1][2]
        x3, x2 = adj[0][0], adj[0][1]  # positive angle = outer faces fold toward each other (outward lapel/collar fold)
        a, b = p[x2] - p[x0], p[x3] - p[x0]
        c, d = p[x3] - p[x1], p[x2] - p[x1]
        n1, n2 = np.cross(a, b), np.cross(c, d)
        al, bl = float(np.linalg.norm(n1)), float(np.linalg.norm(n2))
        e = p[x3] - p[x2]
        el = float(np.linalg.norm(e))
        if al < 1e-7 or bl < 1e-7 or el < 1e-7:
            continue
        area_sum = 0.5 * (al + bl)
        # Bridson/Grinspun hinge weight = 3 * |e|^2 / (A1 + A2) scaled by bend stiffness
        gw = (el * el) / max(area_sum, 1e-6)
        ang = 0.0
        if preserve_rest_shape:
            u1, u2, t_hat = n1 / al, n2 / bl, e / el
            ang = math.atan2(float(np.dot(t_hat, np.cross(u1, u2))), float(np.dot(u1, u2)))
        hinges.append((x0, x1, x2, x3))
        rest_angles.append(ang)
        geom_weights.append(gw)
    return (
        np.asarray(hinges, dtype=np.int32).reshape(-1, 4),
        np.asarray(rest_angles, dtype=np.float32),
        np.asarray(geom_weights, dtype=np.float32),
    )


def build_tet_cage(surface_verts, resolution=4, padding=0.015):
    """Wrap any 3D mesh in a volumetric 5-tetrahedra-per-voxel cage with exact barycentric skinning."""
    v = np.asarray(surface_verts, dtype=np.float64)
    res = max(2, min(10, int(resolution)))
    lo = v.min(axis=0) - float(padding)
    span = np.maximum((v.max(axis=0) + float(padding)) - lo, 0.04)
    xs = np.linspace(lo[0], lo[0] + span[0], res + 1)
    ys = np.linspace(lo[1], lo[1] + span[1], res + 1)
    zs = np.linspace(lo[2], lo[2] + span[2], res + 1)
    grid = np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), axis=-1).reshape(-1, 3)
    sy, sx = res + 1, (res + 1) * (res + 1)

    def _vid(i, j, k):
        return i * sx + j * sy + k

    tets = []
    for i in range(res):
        for j in range(res):
            for k in range(res):
                c000, c100 = _vid(i, j, k), _vid(i + 1, j, k)
                c010, c110 = _vid(i, j + 1, k), _vid(i + 1, j + 1, k)
                c001, c101 = _vid(i, j, k + 1), _vid(i + 1, j, k + 1)
                c011, c111 = _vid(i, j + 1, k + 1), _vid(i + 1, j + 1, k + 1)
                cells = (
                    (c000, c100, c110, c101), (c000, c110, c010, c011),
                    (c000, c001, c101, c011), (c111, c110, c101, c011), (c000, c110, c101, c011),
                ) if (i + j + k) % 2 == 0 else (
                    (c100, c110, c010, c111), (c000, c100, c010, c001),
                    (c100, c101, c001, c111), (c010, c011, c001, c111), (c100, c010, c001, c111),
                )
                for t in cells:
                    a, b, c, d = grid[t[0]], grid[t[1]], grid[t[2]], grid[t[3]]
                    tets.append((t[0], t[2], t[1], t[3]) if float(np.dot(np.cross(b - a, c - a), d - a)) < 0.0 else t)
    tets_arr = np.asarray(tets, dtype=np.int32)
    p0, p1, p2, p3 = grid[tets_arr[:, 0]], grid[tets_arr[:, 1]], grid[tets_arr[:, 2]], grid[tets_arr[:, 3]]
    dm = np.stack([p1 - p0, p2 - p0, p3 - p0], axis=-1)
    vols, dm_inv = np.abs(np.linalg.det(dm)) / 6.0, np.linalg.inv(dm)

    n_s = len(v)
    skin_tet, skin_bary = np.zeros(n_s, dtype=np.int32), np.zeros((n_s, 4), dtype=np.float64)
    cell_size = span / res
    for si, pt in enumerate(v):
        ci = min(res - 1, max(0, int((pt[0] - lo[0]) / cell_size[0])))
        cj = min(res - 1, max(0, int((pt[1] - lo[1]) / cell_size[1])))
        ck = min(res - 1, max(0, int((pt[2] - lo[2]) / cell_size[2])))
        base_t = ((ci * res + cj) * res + ck) * 5
        best_t, best_b, best_err = base_t, np.array([0.25, 0.25, 0.25, 0.25]), 1e9
        for k_off in range(5):
            ti = base_t + k_off
            w123 = dm_inv[ti] @ (pt - grid[tets_arr[ti, 0]])
            b = np.array([1.0 - float(w123.sum()), w123[0], w123[1], w123[2]], dtype=np.float64)
            err = float(np.maximum(0.0, -b).sum())
            if err < best_err:
                best_err, best_t, best_b = err, ti, b
        best_b = np.clip(best_b, 0.0, 1.0)
        best_b /= max(float(best_b.sum()), 1e-9)
        skin_tet[si], skin_bary[si] = best_t, best_b
    return {"verts": grid, "tets": tets_arr, "dm_inv": dm_inv, "vols": vols, "skin_tet": skin_tet, "skin_bary": skin_bary}


def eval_tet_skinning(tet_verts, tets, skin_tet, skin_bary):
    """Evaluate smooth surface vertex positions from deformed tetrahedral cage vertices."""
    return np.einsum("si,sij->sj", skin_bary, tet_verts[tets[skin_tet]])


def write_pc2_point_cache(filepath, frames_xyz, start_frame=1, sample_rate=1.0):
    """Write standard binary PointCache2 (``.pc2``) readable directly by Blender ``MESH_CACHE``."""
    arr = np.asarray(frames_xyz, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("frames_xyz must have shape (F, V, 3)")
    n_frames, n_verts, _ = arr.shape
    p = Path(filepath)
    p.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<12siiffi", b"POINTCACHE2\x00", 1, n_verts, float(start_frame), float(sample_rate), n_frames)
    with p.open("wb") as fh:
        fh.write(header)
        fh.write(arr.tobytes(order="C"))
    return {"filepath": str(p), "frames": n_frames, "verts": n_verts, "bytes": len(header) + arr.nbytes}
