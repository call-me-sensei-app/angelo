# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-01 (PHOTON-ADJOINT): Reverse-mode differentiable PBR lookdev solver (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux; zero top-level ``bpy`` import.
Gated behind ``perf_flags.jupiter_photon_adjoint()`` (``ANGELO_JUPITER_PHOTON_ADJOINT``).
Dispatches to native C++17/Metal/CUDA silicon via ``jupiter_silicon_bridge`` when loaded,
with a mathematically equivalent NumPy / pure-Python path-replay adjoint fallback.
"""

from dataclasses import dataclass
import math, numbers, os, struct, time, zlib  # noqa: E401
from pathlib import Path

try:
    import numpy as np
except ImportError:  # pragma: no cover - NO_NUMPY_OK host import
    np = None

from . import jupiter_silicon_bridge as _jsb, perf_flags

PARAM_COUNT, MAX_PIXELS, MAX_STEPS = 16, 2_097_152, 2000
PARAM_SLICES = {
    "albedo": (0, 1, 2), "roughness": (3,), "metallic": (4,), "key_light_dir": (5, 6, 7),
    "key_light_rgb": (8, 9, 10), "env_rgb": (11, 12, 13), "exposure": (14,), "specular_ior_level": (15,),
}
_PARAM_BOUNDS = (
    (0.01, 0.99), (0.01, 0.99), (0.01, 0.99), (0.04, 0.99), (0.0, 1.0),
    (-1.0, 1.0), (-1.0, 1.0), (-1.0, 1.0), (0.0, 20.0), (0.0, 20.0), (0.0, 20.0),
    (0.0, 10.0), (0.0, 10.0), (0.0, 10.0), (0.05, 16.0), (0.0, 1.0),
)
_DEFAULT_VEC = (0.50, 0.50, 0.50, 0.45, 0.0, 0.45, -0.55, 0.70, 2.50, 2.35, 2.15, 0.18, 0.20, 0.24, 1.0, 0.50)

class PhotonAdjointError(ValueError): """Validation or numerical error in JUPITER-01 PHOTON-ADJOINT."""
class PhotonAdjointDisabledError(PhotonAdjointError): """Raised when JUPITER-01 is disabled via ``ANGELO_JUPITER_PHOTON_ADJOINT=0``."""

@dataclass(frozen=True)
class AdjointConfig:
    """Configuration for JUPITER-01 differentiable PBR evaluation and optimization."""
    spp: int = 1; seed: int = 42; steps: int = 50; lr: float = 0.06
    beta1: float = 0.9; beta2: float = 0.999; eps: float = 1e-8; backend: str = "AUTO"

def is_enabled(environ=None): return perf_flags.jupiter_photon_adjoint(environ=environ)
def _require_enabled(environ=None):
    if not perf_flags.jupiter_photon_adjoint(environ=environ):
        raise PhotonAdjointDisabledError("JUPITER-01 disabled via ANGELO_JUPITER_PHOTON_ADJOINT=0")
def _fin(v, label="value"):
    if isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v)):
        raise PhotonAdjointError(f"Non-finite {label}: {v!r}")
    return float(v)
def _norm3(x, y, z):
    n = math.sqrt(x * x + y * y + z * z)
    return (x / n, y / n, z / n) if n > 1e-12 else (0.0, 0.0, 1.0)
def _clamp_params(vec):
    out = [min(hi, max(lo, float(vec[i]))) for i, (lo, hi) in enumerate(_PARAM_BOUNDS)]
    out[5], out[6], out[7] = _norm3(out[5], out[6], out[7])
    return out
def default_params(): return _clamp_params(_DEFAULT_VEC)

def params_to_dict(params):
    """Convert a 16-float parameter vector into a structured PBR + lighting dictionary."""
    p = [_fin(x, f"params[{i}]") for i, x in enumerate(params)]
    if len(p) != PARAM_COUNT: raise PhotonAdjointError(f"Expected {PARAM_COUNT} parameters, got {len(p)}")
    lx, ly, lz = _norm3(p[5], p[6], p[7])
    return {"albedo": [round(p[0], 5), round(p[1], 5), round(p[2], 5)], "roughness": round(p[3], 5),
            "metallic": round(p[4], 5), "key_light_dir": [round(lx, 5), round(ly, 5), round(lz, 5)],
            "key_light_rgb": [round(p[8], 5), round(p[9], 5), round(p[10], 5)],
            "env_rgb": [round(p[11], 5), round(p[12], 5), round(p[13], 5)],
            "exposure": round(p[14], 5), "specular_ior_level": round(p[15], 5)}

def dict_to_params(params_or_dict):
    """Normalize a 16-float sequence or parameter dictionary into a validated 16-float list."""
    if params_or_dict is None: return default_params()
    if isinstance(params_or_dict, dict):
        out = default_params()
        for key, idxs in PARAM_SLICES.items():
            if key not in params_or_dict: continue
            val = params_or_dict[key]
            if len(idxs) == 1: out[idxs[0]] = _fin(val, key)
            else:
                if not hasattr(val, "__len__") or len(val) < len(idxs): raise PhotonAdjointError(f"{key!r} needs {len(idxs)} numbers")
                for k, idx in enumerate(idxs): out[idx] = _fin(val[k], f"{key}[{k}]")
        return out
    seq = [_fin(x, f"params[{i}]") for i, x in enumerate(params_or_dict)]
    if len(seq) != PARAM_COUNT: raise PhotonAdjointError(f"Expected {PARAM_COUNT} parameters, got {len(seq)}")
    return seq

def _build_optimize_mask(optimize_keys):
    if optimize_keys is None: return [1] * PARAM_COUNT
    mask = [0] * PARAM_COUNT
    for key in optimize_keys:
        if isinstance(key, int) and 0 <= key < PARAM_COUNT: mask[key] = 1
        elif key in PARAM_SLICES:
            for idx in PARAM_SLICES[key]: mask[idx] = 1
        else: raise PhotonAdjointError(f"Unknown optimize key: {key!r}")
    return mask

def _decode_png_rgb_stdlib(path):
    raw = Path(path).read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n": raise PhotonAdjointError(f"Invalid PNG file: {path}")
    pos, w, h, bd, ct, il, idat = 8, 0, 0, 0, 0, 0, bytearray()
    while pos + 8 <= len(raw):
        clen, ctype = struct.unpack_from(">I4s", raw, pos); cdata = raw[pos + 8:pos + 8 + clen]; pos += clen + 12
        if ctype == b"IHDR" and len(cdata) >= 13: w, h, bd, ct, _c, _f, il = struct.unpack_from(">IIBBBBB", cdata, 0)
        elif ctype == b"IDAT": idat.extend(cdata)
        elif ctype == b"IEND": break
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS or il != 0 or bd != 8 or ct not in (0, 2, 6):
        raise PhotonAdjointError(f"Unsupported PNG ({w}x{h}, bd={bd}, ct={ct})")
    ch = {0: 1, 2: 3, 6: 4}[ct]; stride, dec = w * ch, zlib.decompress(bytes(idat))
    if len(dec) < h * (stride + 1): raise PhotonAdjointError("Truncated PNG scanlines")
    prev, rows = bytearray(stride), []
    for y in range(h):
        off = y * (stride + 1); ft, row = dec[off], bytearray(dec[off + 1:off + 1 + stride])
        if ft == 1:
            for i in range(ch, stride): row[i] = (row[i] + row[i - ch]) & 0xFF
        elif ft == 2:
            for i in range(stride): row[i] = (row[i] + prev[i]) & 0xFF
        elif ft in (3, 4):
            for i in range(stride):
                a, b, c = (row[i - ch] if i >= ch else 0), prev[i], (prev[i - ch] if i >= ch else 0)
                if ft == 3: row[i] = (row[i] + ((a + b) >> 1)) & 0xFF
                else: p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c); row[i] = (row[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 0xFF
        elif ft != 0: raise PhotonAdjointError(f"Unsupported PNG filter {ft}")
        prev = row
        rows.extend(((row[x * ch] / 255.0,) * 3) if ch == 1 else (row[x * ch] / 255.0, row[x * ch + 1] / 255.0, row[x * ch + 2] / 255.0) for x in range(w))
    return rows

def _flatten_vec3(data, label):
    if np is not None and isinstance(data, np.ndarray):
        arr = np.asarray(data, dtype=np.float32)
        if arr.size == 0 or arr.size % 3 != 0: raise PhotonAdjointError(f"{label} must have non-empty 3-channel layout")
        arr = arr.reshape(-1, 3)
        if not np.isfinite(arr).all(): raise PhotonAdjointError(f"{label} contains NaN or Inf")
        return arr
    if isinstance(data, (list, tuple)) and data:
        if isinstance(data[0], (list, tuple)) and data[0] and isinstance(data[0][0], (list, tuple)):
            if any(len(px) != 3 for row in data for px in row): raise PhotonAdjointError(f"{label} rows must have exact length 3")
            flat = [tuple(_fin(c, label) for c in px) for row in data for px in row]
        elif isinstance(data[0], (list, tuple)):
            if any(len(px) != 3 for px in data): raise PhotonAdjointError(f"{label} rows must have exact length 3")
            flat = [tuple(_fin(c, label) for c in px) for px in data]
        elif len(data) % 3 == 0: flat = [(_fin(data[i], label), _fin(data[i + 1], label), _fin(data[i + 2], label)) for i in range(0, len(data), 3)]
        else: raise PhotonAdjointError(f"Invalid {label} shape")
        return np.asarray(flat, dtype=np.float32) if np is not None else flat
    raise PhotonAdjointError(f"{label} must be non-empty")

def _load_target_rgb(target_rgb, num_pixels):
    if target_rgb is None: return None
    t = (np.asarray(_decode_png_rgb_stdlib(target_rgb), dtype=np.float32) if np is not None else _decode_png_rgb_stdlib(target_rgb)) if isinstance(target_rgb, (str, os.PathLike)) else _flatten_vec3(target_rgb, "target_rgb")
    n = int(t.shape[0]) if (np is not None and isinstance(t, np.ndarray)) else len(t)
    if n != num_pixels: raise PhotonAdjointError(f"target_rgb count ({n}) != G-buffer count ({num_pixels})")
    return t

def _unpack_gbuffer(gbuf):
    if not isinstance(gbuf, dict): raise PhotonAdjointError("gbuf must be a dict")
    pos, nrm, view = _flatten_vec3(gbuf.get("pos_xyz"), "pos_xyz"), _flatten_vec3(gbuf.get("nrm_xyz"), "nrm_xyz"), _flatten_vec3(gbuf.get("view_xyz"), "view_xyz")
    if (raw_mask := gbuf.get("mask")) is None: raise PhotonAdjointError("gbuf missing 'mask'")
    if np is not None:
        m = np.asarray(raw_mask, dtype=np.float32).reshape(-1)
        if not np.isfinite(m).all(): raise PhotonAdjointError("mask contains NaN or Inf")
        n = int(pos.shape[0])
        if n == 0 or n > MAX_PIXELS or nrm.shape[0] != n or view.shape[0] != n or m.shape[0] != n: raise PhotonAdjointError(f"Invalid G-buffer dims (n={n})")
    else:
        m = [_fin(v, "mask") for row in raw_mask for v in row] if (isinstance(raw_mask, (list, tuple)) and raw_mask and isinstance(raw_mask[0], (list, tuple))) else [_fin(v, "mask") for v in raw_mask]
        n = len(pos)
        if n == 0 or n > MAX_PIXELS or len(nrm) != n or len(view) != n or len(m) != n: raise PhotonAdjointError(f"Invalid G-buffer dims (n={n})")
    return pos, nrm, view, m, n

def _pack_gbuf(pos, nrm, view, mask, w, h, active):
    if np is not None:
        return {"pos_xyz": np.asarray(pos, dtype=np.float32), "nrm_xyz": np.asarray(nrm, dtype=np.float32),
                "view_xyz": np.asarray(view, dtype=np.float32), "mask": np.asarray(mask, dtype=np.float32), "width": w, "height": h, "active_count": active}
    return {"pos_xyz": pos, "nrm_xyz": nrm, "view_xyz": view, "mask": mask, "width": w, "height": h, "active_count": active}

def synthesize_sphere_gbuffer(res=32, radius=1.0, cam_dist=3.0):
    """Generate a deterministic analytic ray-sphere G-buffer (camera at ``(0, -cam_dist, 0)``)."""
    r_i, rad, dist = int(res), _fin(radius, "radius"), _fin(cam_dist, "cam_dist")
    if r_i < 2 or r_i > 1024 or rad <= 0.0 or dist <= rad * 1.05: raise PhotonAdjointError("Invalid sphere G-buffer args")
    tan_half = (rad * 1.18) / math.sqrt(max(dist * dist - rad * rad, 1e-4))
    pos, nrm, view, mask, active = [], [], [], [], 0
    for iy in range(r_i):
        vn = 1.0 - 2.0 * (iy + 0.5) / r_i
        for ix in range(r_i):
            dx, dy, dz = _norm3((2.0 * (ix + 0.5) / r_i - 1.0) * tan_half, 1.0, vn * tan_half)
            b = -dist * dy; disc = b * b - (dist * dist - rad * rad)
            if disc >= 0.0 and (t := -b - math.sqrt(disc)) > 0.0:
                px, py, pz = t * dx, -dist + t * dy, t * dz
                pos.append((px, py, pz)); nrm.append(_norm3(px, py, pz)); view.append(_norm3(-px, -dist - py, -pz)); mask.append(1.0); active += 1
            else:
                pos.append((0.0, 0.0, 0.0)); nrm.append((0.0, 0.0, 1.0)); view.append((0.0, -1.0, 0.0)); mask.append(0.0)
    return _pack_gbuf(pos, nrm, view, mask, r_i, r_i, active)

def extract_mesh_gbuffer(verts, tris, cam_pos, cam_look_at, width=64, height=64, *, fov_deg=50.0):
    """Raycast a triangle mesh into a world-space G-buffer (NO_NUMPY_OK)."""
    w, h = int(width), int(height)
    if w < 1 or h < 1 or w * h > MAX_PIXELS: raise PhotonAdjointError(f"Invalid G-buffer resolution {w}x{h}")
    v_list, t_list = [tuple(_fin(c, "vert") for c in v[:3]) for v in verts], [tuple(int(i) for i in tri[:3]) for tri in tris]
    if not v_list or not t_list: raise PhotonAdjointError("verts and tris must be non-empty")
    nv, tri_data = len(v_list), []
    for a, b, c in t_list:
        if not (0 <= a < nv and 0 <= b < nv and 0 <= c < nv): raise PhotonAdjointError(f"Triangle index out of range: {(a, b, c)}")
        v0, v1, v2 = v_list[a], v_list[b], v_list[c]
        e1, e2 = (v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]), (v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2])
        nx, ny, nz = e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]
        if (nl := math.sqrt(nx * nx + ny * ny + nz * nz)) > 1e-12: tri_data.append((v0, e1, e2, (nx / nl, ny / nl, nz / nl)))
    cam, look = tuple(_fin(c, "cam_pos") for c in cam_pos), tuple(_fin(c, "cam_look_at") for c in cam_look_at)
    fwd = _norm3(look[0] - cam[0], look[1] - cam[1], look[2] - cam[2])
    uh = (0.0, 1.0, 0.0) if abs(fwd[2]) > 0.999 else (0.0, 0.0, 1.0)
    right = _norm3(fwd[1] * uh[2] - fwd[2] * uh[1], fwd[2] * uh[0] - fwd[0] * uh[2], fwd[0] * uh[1] - fwd[1] * uh[0])
    up = _norm3(right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2], right[0] * fwd[1] - right[1] * fwd[0])
    tan_hy = math.tan(math.radians(_fin(fov_deg, "fov_deg")) * 0.5); tan_hx = tan_hy * (w / float(h))
    pos, nrm, view, mask, active = [], [], [], [], 0
    for iy in range(h):
        vn = 1.0 - 2.0 * (iy + 0.5) / h
        for ix in range(w):
            un = 2.0 * (ix + 0.5) / w - 1.0
            dx, dy, dz = _norm3(*(fwd[k] + un * tan_hx * right[k] + vn * tan_hy * up[k] for k in range(3)))
            best_t, best_n = 1e30, None
            for v0, e1, e2, fn in tri_data:
                px, py, pz = dy * e2[2] - dz * e2[1], dz * e2[0] - dx * e2[2], dx * e2[1] - dy * e2[0]
                if abs(det := e1[0] * px + e1[1] * py + e1[2] * pz) < 1e-9: continue
                inv_d = 1.0 / det; tx, ty, tz = cam[0] - v0[0], cam[1] - v0[1], cam[2] - v0[2]
                if not (0.0 <= (u := (tx * px + ty * py + tz * pz) * inv_d) <= 1.0): continue
                qx, qy, qz = ty * e1[2] - tz * e1[1], tz * e1[0] - tx * e1[2], tx * e1[1] - ty * e1[0]
                v = (dx * qx + dy * qy + dz * qz) * inv_d
                if v < 0.0 or u + v > 1.0: continue
                if 1e-5 < (t := (e2[0] * qx + e2[1] * qy + e2[2] * qz) * inv_d) < best_t: best_t, best_n = t, fn
            if best_n is not None:
                nx, ny, nz = best_n
                if nx * (-dx) + ny * (-dy) + nz * (-dz) < 0.0: nx, ny, nz = -nx, -ny, -nz
                pos.append((cam[0] + best_t * dx, cam[1] + best_t * dy, cam[2] + best_t * dz))
                nrm.append((nx, ny, nz)); view.append((-dx, -dy, -dz)); mask.append(1.0); active += 1
            else:
                pos.append((0.0, 0.0, 0.0)); nrm.append((0.0, 0.0, 1.0)); view.append((-dx, -dy, -dz)); mask.append(0.0)
    return _pack_gbuf(pos, nrm, view, mask, w, h, active)

def _sample_light_dirs(lraw, spp, seed):
    out = []
    for s_idx in range(max(1, int(spp))):
        if s_idx == 0: jl = lraw
        else:
            h1 = ((seed * 747796405 + s_idx * 2891336453 + 1013904223) & 0xFFFFFFFF) / 4294967296.0
            h2 = ((seed * 277803737 + s_idx * 1664525 + 1013904223) & 0xFFFFFFFF) / 4294967296.0
            jl = (lraw[0] + (h1 - 0.5) * 0.06, lraw[1] + (h2 - 0.5) * 0.06, lraw[2] + (0.5 - 0.5 * (h1 + h2)) * 0.04)
        llen = math.sqrt(jl[0] * jl[0] + jl[1] * jl[1] + jl[2] * jl[2] + 1e-12)
        out.append(((jl[0] / llen, jl[1] / llen, jl[2] / llen), llen))
    return out

def _adjoint_eval_fallback(nrm, view, mask, target, params, spp=1, seed=42):
    """Exact reverse-mode adjoint PBR matching ``k_jupiter_photon_adjoint_eval`` (O(1) memory)."""
    use_np = np is not None and isinstance(nrm, np.ndarray)
    a0, a1, a2, raw_r, m = float(params[0]), float(params[1]), float(params[2]), float(params[3]), float(params[4])
    r, dr_dp3 = max(0.02, min(1.0, raw_r)), (1.0 if (0.02 < raw_r < 1.0) else 0.0)
    l_dirs = _sample_light_dirs((float(params[5]), float(params[6]), float(params[7])), spp, seed)
    il, ie = (float(params[8]), float(params[9]), float(params[10])), (float(params[11]), float(params[12]), float(params[13]))
    expo, spec_lvl, inv_pi = float(params[14]), float(params[15]), 1.0 / math.pi
    inv_spp, alpha2, k_g, dk_dr = 1.0 / len(l_dirs), (r * r) ** 2, ((r + 1.0) ** 2) * 0.125, (r + 1.0) * 0.25
    f_diel, spec_env_w = 0.08 * spec_lvl, 1.0 - 0.7 * r
    f0_t = (f_diel * (1.0 - m) + a0 * m, f_diel * (1.0 - m) + a1 * m, f_diel * (1.0 - m) + a2 * m)
    grads = [0.0] * PARAM_COUNT

    if use_np:
        n_pix, act = int(nrm.shape[0]), mask.astype(np.float64) > 0.0
        n_act, out_rgb = int(np.count_nonzero(act)), np.zeros((n_pix, 3), dtype=np.float64)
        if n_act == 0: return out_rgb.astype(np.float32), 0.0, np.zeros(PARAM_COUNT, dtype=np.float32)
        na, va = nrm.astype(np.float64)[act], view.astype(np.float64)[act]
        nv = np.maximum(np.sum(na * va, axis=1), 1e-4)
        uv5, whemi, dg_v = (1.0 - nv) ** 5, 0.5 + 0.5 * na[:, 2], nv * (1.0 - k_g) + k_g
        gv_all, alb, f0, il_v, ie_v = nv / dg_v, np.array([a0, a1, a2]), np.array(f0_t), np.array(il), np.array(ie)
        fv = f0[None, :] + (1.0 - f0[None, :]) * uv5[:, None]
        c_env = whemi[:, None] * ie_v[None, :] * ((1.0 - m) * alb[None, :] + spec_env_w * fv)
        rad_acc = np.zeros((n_act, 3), dtype=np.float64)
        for lv_t, _llen in l_dirs:
            lv = np.array(lv_t); nl = na @ lv; lit = nl > 0.0; c_dir = np.zeros((n_act, 3), dtype=np.float64)
            if np.any(lit):
                nl_l, nv_l, na_l, va_l, gv_l = nl[lit], nv[lit], na[lit], va[lit], gv_all[lit]
                hr = va_l + lv[None, :]; hv = hr / np.sqrt(np.sum(hr * hr, axis=1) + 1e-12)[:, None]
                nh, vh = np.sum(na_l * hv, axis=1), np.sum(va_l * hv, axis=1)
                dden = nh * nh * (alpha2 - 1.0) + 1.0
                ndf, gl = (alpha2 * inv_pi) / (dden * dden), nl_l / (nl_l * (1.0 - k_g) + k_g)
                fc, ss = f0[None, :] + (1.0 - f0[None, :]) * ((1.0 - vh) ** 5)[:, None], (ndf * gv_l * gl) / (4.0 * nv_l)
                c_dir[lit] = (((1.0 - fc) * (1.0 - m) * inv_pi) * alb[None, :] * nl_l[:, None] + ss[:, None] * fc) * il_v[None, :]
            rad_acc += (c_dir + c_env) * inv_spp
        pred = expo * rad_acc; out_rgb[act] = pred
        if target is None: return out_rgb.astype(np.float32), 0.0, np.zeros(PARAM_COUNT, dtype=np.float32)
        err = pred - target.astype(np.float64)[act]; loss = float(np.mean(err * err))
        dc = (2.0 / (3.0 * n_act)) * err; grads[14] = float(np.sum(dc * rad_acc)); dr = dc * (expo * inv_spp)
        g_alb, g_il, g_ie, g_f0, g_lraw, g_r, g_m = np.zeros(3), np.zeros(3), np.zeros(3), np.zeros(3), np.zeros(3), 0.0, 0.0
        for lv_t, llen in l_dirs:
            lv, w_ie = np.array(lv_t), whemi[:, None] * ie_v[None, :]
            g_ie += np.sum(dr * whemi[:, None] * ((1.0 - m) * alb[None, :] + spec_env_w * fv), axis=0)
            g_alb += np.sum(dr * w_ie * (1.0 - m), axis=0); g_m -= float(np.sum(dr * w_ie * alb[None, :]))
            g_r -= float(np.sum(dr * w_ie * (0.7 * fv))); g_f0 += np.sum(dr * w_ie * spec_env_w * (1.0 - uv5[:, None]), axis=0)
            nl = na @ lv; lit = nl > 0.0
            if np.any(lit):
                dr_l, nl_l, nv_l, na_l, va_l, gv_l, dgv_l = dr[lit], nl[lit], nv[lit], na[lit], va[lit], gv_all[lit], dg_v[lit]
                hr = va_l + lv[None, :]; hlen = np.sqrt(np.sum(hr * hr, axis=1) + 1e-12); hv = hr / hlen[:, None]
                nh, vh = np.sum(na_l * hv, axis=1), np.sum(va_l * hv, axis=1)
                dden = nh * nh * (alpha2 - 1.0) + 1.0; ndf, dgl = (alpha2 * inv_pi) / (dden * dden), nl_l * (1.0 - k_g) + k_g
                gl, u = nl_l / dgl, 1.0 - vh; u4 = u * u * u * u; u5, nl_pi = u4 * u, nl_l * inv_pi
                fc, ss = f0[None, :] + (1.0 - f0[None, :]) * u5[:, None], (ndf * gv_l * gl) / (4.0 * nv_l)
                g_il += np.sum(dr_l * (((1.0 - fc) * (1.0 - m)) * alb[None, :] * nl_pi[:, None] + ss[:, None] * fc), axis=0)
                db = dr_l * il_v[None, :]
                g_alb += np.sum(db * (1.0 - fc) * (1.0 - m) * nl_pi[:, None], axis=0); g_m -= float(np.sum(db * (1.0 - fc) * alb[None, :] * nl_pi[:, None]))
                d_nl = np.sum(db * (1.0 - fc) * alb[None, :], axis=1) * (1.0 - m) * inv_pi
                d_fc, d_ss = db * (ss[:, None] - (1.0 - m) * alb[None, :] * nl_pi[:, None]), np.sum(db * fc, axis=1)
                g_f0 += np.sum(d_fc * (1.0 - u5[:, None]), axis=0); d_vh = np.sum(d_fc * (1.0 - f0[None, :]), axis=1) * (-5.0 * u4)
                inv4nv, dden3 = 0.25 / nv_l, dden * dden * dden
                d_ndf, d_gv, d_gl = d_ss * gv_l * gl * inv4nv, d_ss * ndf * gl * inv4nv, d_ss * ndf * gv_l * inv4nv
                g_r += float(np.sum(d_ndf * ((1.0 - nh * nh * (alpha2 + 1.0)) * inv_pi / dden3) * (4.0 * r * r * r)))
                d_nh = d_ndf * (-4.0 * alpha2 * (alpha2 - 1.0) * nh * inv_pi / dden3)
                g_r += float(np.sum((d_gv * (nv_l * (nv_l - 1.0) / (dgv_l * dgv_l)) + d_gl * (nl_l * (nl_l - 1.0) / (dgl * dgl))) * dk_dr))
                d_nl += d_gl * (k_g / (dgl * dgl)); d_h = d_nh[:, None] * na_l + d_vh[:, None] * va_l
                d_lv = np.sum(d_nl[:, None] * na_l + (d_h - np.sum(d_h * hv, axis=1)[:, None] * hv) / hlen[:, None], axis=0)
                g_lraw += (d_lv - float(np.dot(d_lv, lv)) * lv) / llen
        g_alb += g_f0 * m; g_m += float(np.sum(g_f0 * (alb - f_diel)))
        grads[0:3], grads[3], grads[4], grads[5:8], grads[8:11], grads[11:14], grads[15] = g_alb.tolist(), g_r * dr_dp3, g_m, g_lraw.tolist(), g_il.tolist(), g_ie.tolist(), float(np.sum(g_f0)) * 0.08 * (1.0 - m)
        return out_rgb.astype(np.float32), loss, np.asarray(grads, dtype=np.float32)

    active_ids = [i for i, mv in enumerate(mask) if mv > 0.0]
    n_act, out_rgb = len(active_ids), [(0.0, 0.0, 0.0)] * len(nrm)
    if n_act == 0: return out_rgb, 0.0, grads
    alb, sq_err, g_f0, inv_3n = (a0, a1, a2), 0.0, [0.0, 0.0, 0.0], 2.0 / (3.0 * n_act)
    for idx in active_ids:
        nx, ny, nz = nrm[idx]; vx, vy, vz = view[idx]; nv = max(nx * vx + ny * vy + nz * vz, 1e-4)
        uv5, whemi, dg_v = (1.0 - nv) ** 5, 0.5 + 0.5 * nz, nv * (1.0 - k_g) + k_g
        gv, fv = nv / dg_v, tuple(f0_t[c] + (1.0 - f0_t[c]) * uv5 for c in range(3))
        env_c = tuple(whemi * ie[c] * ((1.0 - m) * alb[c] + spec_env_w * fv[c]) for c in range(3)); rad = [0.0, 0.0, 0.0]
        for (lx, ly, lz), _llen in l_dirs:
            nl, ct = nx * lx + ny * ly + nz * lz, [env_c[0], env_c[1], env_c[2]]
            if nl > 0.0:
                hx, hy, hz = vx + lx, vy + ly, vz + lz; hlen = math.sqrt(hx * hx + hy * hy + hz * hz + 1e-12); hx, hy, hz = hx / hlen, hy / hlen, hz / hlen
                nh, vh = nx * hx + ny * hy + nz * hz, vx * hx + vy * hy + vz * hz; dden = nh * nh * (alpha2 - 1.0) + 1.0
                ss, u5, nl_pi = ((alpha2 * inv_pi) / (dden * dden) * gv * (nl / (nl * (1.0 - k_g) + k_g))) / (4.0 * nv), (1.0 - vh) ** 5, nl * inv_pi
                for c in range(3): fc = f0_t[c] + (1.0 - f0_t[c]) * u5; ct[c] += ((1.0 - fc) * (1.0 - m) * alb[c] * nl_pi + ss * fc) * il[c]
            for c in range(3): rad[c] += ct[c] * inv_spp
        pred = (expo * rad[0], expo * rad[1], expo * rad[2]); out_rgb[idx] = pred
        if target is None: continue
        t = target[idx]; e = (pred[0] - t[0], pred[1] - t[1], pred[2] - t[2]); sq_err += e[0] * e[0] + e[1] * e[1] + e[2] * e[2]
        dc = (inv_3n * e[0], inv_3n * e[1], inv_3n * e[2]); grads[14] += dc[0] * rad[0] + dc[1] * rad[1] + dc[2] * rad[2]
        dr = (dc[0] * expo * inv_spp, dc[1] * expo * inv_spp, dc[2] * expo * inv_spp)
        for (lx, ly, lz), llen in l_dirs:
            for c in range(3):
                w_ie = whemi * ie[c]; grads[11 + c] += dr[c] * whemi * ((1.0 - m) * alb[c] + spec_env_w * fv[c])
                grads[c] += dr[c] * w_ie * (1.0 - m); grads[4] -= dr[c] * w_ie * alb[c]; grads[3] -= dr[c] * w_ie * 0.7 * fv[c]; g_f0[c] += dr[c] * w_ie * spec_env_w * (1.0 - uv5)
            if (nl := nx * lx + ny * ly + nz * lz) > 0.0:
                hx, hy, hz = vx + lx, vy + ly, vz + lz; hlen = math.sqrt(hx * hx + hy * hy + hz * hz + 1e-12); hx, hy, hz = hx / hlen, hy / hlen, hz / hlen
                nh, vh = nx * hx + ny * hy + nz * hz, vx * hx + vy * hy + vz * hz; dden = nh * nh * (alpha2 - 1.0) + 1.0
                ndf, dgl = (alpha2 * inv_pi) / (dden * dden), nl * (1.0 - k_g) + k_g; gl, inv4nv = nl / dgl, 0.25 / nv
                ss, u = ndf * gv * gl * inv4nv, 1.0 - vh; u4 = u * u * u * u; u5, nl_pi, d_nl, d_ss, d_vh = u4 * u, nl * inv_pi, 0.0, 0.0, 0.0
                for c in range(3):
                    fc = f0_t[c] + (1.0 - f0_t[c]) * u5; grads[8 + c] += dr[c] * ((1.0 - fc) * (1.0 - m) * alb[c] * nl_pi + ss * fc); db = dr[c] * il[c]
                    grads[c] += db * (1.0 - fc) * (1.0 - m) * nl_pi; grads[4] -= db * (1.0 - fc) * alb[c] * nl_pi; d_nl += db * (1.0 - fc) * alb[c] * (1.0 - m) * inv_pi
                    d_fc = db * (ss - (1.0 - m) * alb[c] * nl_pi); d_ss += db * fc; g_f0[c] += d_fc * (1.0 - u5); d_vh += d_fc * (1.0 - f0_t[c]) * (-5.0 * u4)
                d_ndf, d_gv, d_gl, dden3 = d_ss * gv * gl * inv4nv, d_ss * ndf * gl * inv4nv, d_ss * ndf * gv * inv4nv, dden * dden * dden
                grads[3] += d_ndf * ((1.0 - nh * nh * (alpha2 + 1.0)) * inv_pi / dden3) * (4.0 * r * r * r) + (d_gv * (nv * (nv - 1.0) / (dg_v * dg_v)) + d_gl * (nl * (nl - 1.0) / (dgl * dgl))) * dk_dr
                d_nh, d_nl = d_ndf * (-4.0 * alpha2 * (alpha2 - 1.0) * nh * inv_pi / dden3), d_nl + d_gl * (k_g / (dgl * dgl))
                dhx, dhy, dhz = d_nh * nx + d_vh * vx, d_nh * ny + d_vh * vy, d_nh * nz + d_vh * vz; dh_dot = dhx * hx + dhy * hy + dhz * hz
                dlx, dly, dlz = d_nl * nx + (dhx - dh_dot * hx) / hlen, d_nl * ny + (dhy - dh_dot * hy) / hlen, d_nl * nz + (dhz - dh_dot * hz) / hlen; dl_dot = dlx * lx + dly * ly + dlz * lz
                grads[5] += (dlx - dl_dot * lx) / llen; grads[6] += (dly - dl_dot * ly) / llen; grads[7] += (dlz - dl_dot * lz) / llen
    if target is not None:
        grads[3] *= dr_dp3
        for c in range(3): grads[c] += g_f0[c] * m; grads[4] += g_f0[c] * (alb[c] - f_diel); grads[15] += g_f0[c] * 0.08 * (1.0 - m)
    return out_rgb, (sq_err / (3.0 * n_act)) if target is not None else 0.0, grads

def eval_photon_adjoint(gbuf, params, target_rgb=None, *, spp=1, seed=42, backend="AUTO", environ=None):
    """Evaluate forward PBR image + MSE loss + exact reverse-mode gradients wrt ``params[16]``."""
    _require_enabled(environ); t0 = time.perf_counter()
    pos, nrm, view, mask, n_pix = _unpack_gbuffer(gbuf)
    p_vec, target, b_upper = dict_to_params(params), _load_target_rgb(target_rgb, n_pix), str(backend or "AUTO").upper()
    if b_upper not in ("PYTHON", "FALLBACK") and np is not None:
        if (nat := _jsb.photon_adjoint_eval(pos, nrm, view, mask, target, p_vec, spp=spp, seed=seed, backend=b_upper)) is not None:
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("jupiter_photon_adjoint", ms, extra={"op": "eval", "backend": nat["backend"], "pixels": n_pix}, environ=environ)
            return {**nat, "elapsed_ms": ms}
    rgb, loss, grads = _adjoint_eval_fallback(nrm, view, mask, target, p_vec, spp=spp, seed=seed)
    be = "NUMPY_ADJOINT" if (np is not None and isinstance(nrm, np.ndarray)) else "PYTHON_ADJOINT"
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_photon_adjoint", ms, extra={"op": "eval", "backend": be, "pixels": n_pix}, environ=environ)
    return {"rendered_rgb": rgb, "loss": float(loss), "grads": grads, "backend": be, "elapsed_ms": ms}

def _build_apvm_snippet(pdict):
    a, ld, lr, ev = pdict["albedo"], pdict["key_light_dir"], pdict["key_light_rgb"], pdict["env_rgb"]
    ke, es = max(0.05, round(max(lr), 4)), max(0.01, round(max(ev), 4))
    kc, ec = [round(c / ke, 4) for c in lr], [round(c / es, 4) for c in ev]
    elev, rot = round(math.degrees(math.asin(max(-1.0, min(1.0, ld[2])))), 2), round(math.degrees(math.atan2(ld[0], -ld[1])), 2)
    lp, ev_stops = [round(ld[i] * 5.0, 4) for i in range(3)], round(math.log2(max(float(pdict["exposure"]), 1e-4)), 4)
    return "\n".join([
        f'm_adjoint = mat("AdjointLookdev", color=({a[0]}, {a[1]}, {a[2]}, 1.0), rough={pdict["roughness"]}, metal={pdict["metallic"]}, specular={pdict["specular_ior_level"]})',
        f'light("AdjointKey", kind="SUN", energy={ke}, at=({lp[0]}, {lp[1]}, {lp[2]}), look_at=(0.0, 0.0, 0.0), color=({kc[0]}, {kc[1]}, {kc[2]}))',
        f'sky(elevation_deg={elev}, rotation_deg={rot}, strength={es}, color=({ec[0]}, {ec[1]}, {ec[2]}))',
        f'op("property_set", None, values={{"view_settings.exposure": {ev_stops}}})',
    ])

def _solve_result(p_final, l0, l1, backend, t0, steps, environ):
    pdict, ms = params_to_dict(p_final), round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_photon_adjoint", ms, extra={"op": "solve", "backend": backend, "steps": steps}, environ=environ)
    return {"params": p_final, "params_dict": pdict, "initial_loss": l0, "final_loss": l1,
            "psnr_db": round(10.0 * math.log10(1.0 / max(l1, 1e-12)), 3),
            "improvement_ratio": round(l0 / max(l1, 1e-12), 3),
            "backend": backend, "elapsed_ms": ms, "apvm_snippet": _build_apvm_snippet(pdict)}

def solve_adjoint_lookdev(gbuf, target_rgb, init_params=None, *, optimize_keys=None, steps=50, lr=0.06, spp=1, seed=42, backend="AUTO", environ=None):
    """Inverse-render PBR material, key light, environment, and exposure from a target RGB/PNG."""
    _require_enabled(environ); t0, n_steps, lr_f = time.perf_counter(), int(steps), _fin(lr, "lr")
    if n_steps < 1 or n_steps > MAX_STEPS or lr_f <= 0.0: raise PhotonAdjointError(f"Invalid solve args (steps={n_steps}, lr={lr_f})")
    pos, nrm, view, mask, n_pix = _unpack_gbuffer(gbuf)
    if (target := _load_target_rgb(target_rgb, n_pix)) is None: raise PhotonAdjointError("target_rgb is required")
    p_vec, opt_mask, b_upper = _clamp_params(dict_to_params(init_params)), _build_optimize_mask(optimize_keys), str(backend or "AUTO").upper()
    if b_upper not in ("PYTHON", "FALLBACK") and np is not None:
        if (nat := _jsb.photon_adjoint_optimize(pos, nrm, view, mask, target, p_vec, opt_mask, steps=n_steps, lr=lr_f, spp=spp, seed=seed, backend=b_upper)) is not None:
            return _solve_result(_clamp_params(nat["params"].tolist()), float(nat["initial_loss"]), float(nat["final_loss"]), nat["backend"], t0, n_steps, environ)
    m_adam, v_adam, best_p, best_loss, init_loss = [0.0] * PARAM_COUNT, [0.0] * PARAM_COUNT, list(p_vec), math.inf, None
    for step in range(1, n_steps + 1):
        _rgb, loss, grads = _adjoint_eval_fallback(nrm, view, mask, target, p_vec, spp=spp, seed=seed)
        if init_loss is None: init_loss = float(loss)
        if loss < best_loss: best_loss, best_p = float(loss), list(p_vec)
        lr_t = lr_f * (0.15 + 0.85 * 0.5 * (1.0 + math.cos(math.pi * (step - 1) / max(n_steps, 1))))
        bc1, bc2 = 1.0 - (0.9 ** step), 1.0 - (0.999 ** step)
        for i in range(PARAM_COUNT):
            if not opt_mask[i] or not math.isfinite(gi := float(grads[i])): continue
            m_adam[i], v_adam[i] = 0.9 * m_adam[i] + 0.1 * gi, 0.999 * v_adam[i] + 0.001 * gi * gi
            p_vec[i] -= lr_t * (m_adam[i] / bc1) / (math.sqrt(v_adam[i] / bc2) + 1e-8)
        p_vec = _clamp_params(p_vec)
    _rgb, final_eval, _g = _adjoint_eval_fallback(nrm, view, mask, target, p_vec, spp=spp, seed=seed)
    if final_eval < best_loss: best_loss, best_p = float(final_eval), list(p_vec)
    be = "NUMPY_ADJOINT" if (np is not None and isinstance(nrm, np.ndarray)) else "PYTHON_ADJOINT"
    return _solve_result(best_p, float(init_loss or 0.0), float(best_loss), be, t0, n_steps, environ)

def apply_adjoint_params_to_blender(params_dict, *, material_name=None, light_name=None, environ=None):
    """Apply solved PBR material, key light, world tint, and exposure to a live Blender scene."""
    _require_enabled(environ)
    try: import bpy  # Lazy import so module stays host-importable without Blender.
    except ImportError as exc: raise PhotonAdjointError("bpy is required to apply adjoint lookdev params to Blender") from exc
    p, applied = params_to_dict(dict_to_params(params_dict)), {"material": None, "light": None, "world": None, "exposure": None}
    mat = bpy.data.materials.get(material_name) if material_name else None
    if mat is None and material_name: mat = bpy.data.materials.new(name=str(material_name)); mat.use_nodes = True
    if mat is not None and getattr(mat, "node_tree", None) and (bsdf := next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)) is not None:
        bsdf.inputs["Base Color"].default_value = (*p["albedo"], 1.0)
        bsdf.inputs["Roughness"].default_value, bsdf.inputs["Metallic"].default_value = p["roughness"], p["metallic"]
        if "Specular IOR Level" in bsdf.inputs: bsdf.inputs["Specular IOR Level"].default_value = p["specular_ior_level"]
        applied["material"] = mat.name
    lobj = bpy.data.objects.get(light_name) if light_name else next((o for o in bpy.data.objects if o.type == "LIGHT"), None)
    if lobj is not None and getattr(lobj, "data", None):
        peak = max(max(p["key_light_rgb"]), 1e-3); lobj.data.color, lobj.data.energy = tuple(c / peak for c in p["key_light_rgb"]), peak
        try: from mathutils import Vector; lobj.rotation_euler = Vector(tuple(-c for c in p["key_light_dir"])).to_track_quat("-Z", "Y").to_euler()
        except Exception: pass
        applied["light"] = lobj.name
    if (scene := getattr(bpy.context, "scene", None)) is not None:
        if getattr(scene, "world", None) and getattr(scene.world, "node_tree", None) and (bg := next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)) is not None:
            ep = max(max(p["env_rgb"]), 1e-3); bg.inputs[0].default_value, bg.inputs[1].default_value = (*(c / ep for c in p["env_rgb"]), 1.0), ep; applied["world"] = scene.world.name
        if getattr(scene, "view_settings", None) is not None:
            scene.view_settings.exposure = math.log2(max(float(p["exposure"]), 1e-4)); applied["exposure"] = round(float(scene.view_settings.exposure), 4)
    return applied
