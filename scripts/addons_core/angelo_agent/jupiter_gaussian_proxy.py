# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-03 (GAUSSIAN-HYBRID-PROXY): Bidirectional Mesh <-> Relightable Surfel Proxy & LOD (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux; zero top-level ``bpy`` import.
Gated behind ``perf_flags.jupiter_gaussian_proxy()`` (``ANGELO_JUPITER_GAUSSIAN_PROXY``).
Wraps native ``angelo_jupiter_mesh_to_surfels``, ``angelo_jupiter_splat_lod_cut``,
``angelo_jupiter_splat_render``, and ``angelo_jupiter_surfels_to_sdf`` with pure-Python /
NumPy parity fallbacks, watertight SDF->mesh reconstruction, stdlib PNG output, and 3DGS ``.ply`` I/O.
"""

import ctypes, math, numbers, struct, time, zlib  # noqa: E401
from dataclasses import dataclass, field
from pathlib import Path

try:
    import numpy as np
except ImportError:  # pragma: no cover - NO_NUMPY_OK host import
    np = None

from . import jupiter_silicon_bridge as _jsb, mars_silicon_bridge as _msb, perf_flags

MAX_SURFELS, MAX_RENDER_DIM, _SH_C0 = 250_000, 2048, 0.28209479177387814
_KUHN_TETS = ((0, 1, 3, 7), (0, 1, 7, 5), (0, 2, 7, 3), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 7, 6))
_PLY_PROPS = ("x", "y", "z", "nx", "ny", "nz", "f_dc_0", "f_dc_1", "f_dc_2", "opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3", "roughness", "metallic", "area")

class GaussianProxyError(ValueError): """Validation or geometry error in JUPITER-03 GAUSSIAN-HYBRID-PROXY."""
class GaussianProxyDisabledError(GaussianProxyError): """Raised when JUPITER-03 is disabled via ``ANGELO_JUPITER_GAUSSIAN_PROXY=0``."""

def is_enabled(environ=None): return perf_flags.jupiter_gaussian_proxy(environ=environ)
def _require_enabled(environ=None):
    if not perf_flags.jupiter_gaussian_proxy(environ=environ):
        raise GaussianProxyDisabledError("JUPITER-03 disabled via ANGELO_JUPITER_GAUSSIAN_PROXY=0")
def _fin(v, label="value"):
    if isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v)):
        raise GaussianProxyError(f"Non-finite {label}: {v!r}")
    return float(v)
def _norm3(x, y, z):
    n = math.sqrt(x * x + y * y + z * z)
    return (x / n, y / n, z / n) if n > 1e-12 else (0.0, 0.0, 1.0)

@dataclass
class GaussianSurfelCloud:
    """Relightable 2D/3D Gaussian surfels (16 floats/surfel matching ``SurfelC``)."""
    data: object
    metadata: dict = field(default_factory=dict)

    @property
    def count(self): return int(self.data.shape[0]) if (np is not None and isinstance(self.data, np.ndarray)) else len(self.data)
    def __len__(self): return self.count
    def rows(self): return self.data.tolist() if (np is not None and isinstance(self.data, np.ndarray)) else self.data
    def bounds(self):
        if not (rs := self.rows()): raise GaussianProxyError("Cannot compute bounds of empty surfel cloud")
        return tuple(min(r[i] for r in rs) for i in range(3)), tuple(max(r[i] for r in rs) for i in range(3))

    def to_ctypes_array(self):
        if np is not None and isinstance(self.data, np.ndarray):
            self.data = np.ascontiguousarray(self.data, dtype=np.float32).reshape(-1, 16)
            return (_jsb.SurfelC * int(self.data.shape[0])).from_buffer(self.data)
        rs = self.rows(); arr = (_jsb.SurfelC * len(rs))()
        for i, r in enumerate(rs):
            arr[i] = _jsb.SurfelC(pos=(ctypes.c_float * 3)(r[0], r[1], r[2]), normal=(ctypes.c_float * 3)(r[3], r[4], r[5]),
                                  scale=(ctypes.c_float * 2)(r[6], r[7]), albedo=(ctypes.c_float * 3)(r[8], r[9], r[10]),
                                  roughness=r[11], metallic=r[12], opacity=r[13], area=r[14], pad=r[15])
        return arr

    @classmethod
    def from_ctypes_array(cls, c_arr, count, metadata=None):
        n = int(count)
        if np is not None and n > 0:
            raw = np.frombuffer(c_arr, dtype=np.float32, count=n * 16).reshape(n, 16).copy()
            return cls(data=raw, metadata=dict(metadata or {}))
        rows = [(float(c_arr[i].pos[0]), float(c_arr[i].pos[1]), float(c_arr[i].pos[2]), float(c_arr[i].normal[0]), float(c_arr[i].normal[1]), float(c_arr[i].normal[2]),
                 float(c_arr[i].scale[0]), float(c_arr[i].scale[1]), float(c_arr[i].albedo[0]), float(c_arr[i].albedo[1]), float(c_arr[i].albedo[2]),
                 float(c_arr[i].roughness), float(c_arr[i].metallic), float(c_arr[i].opacity), float(c_arr[i].area), float(c_arr[i].pad)) for i in range(n)]
        return cls.from_rows(rows, metadata=metadata)

    @classmethod
    def from_rows(cls, rows, metadata=None):
        has_rows = (rows.size > 0) if (np is not None and isinstance(rows, np.ndarray)) else bool(rows)
        data = (np.ascontiguousarray(rows, dtype=np.float32).reshape(-1, 16) if has_rows else np.empty((0, 16), dtype=np.float32)) if np is not None else [tuple(float(x) for x in r) for r in rows]
        return cls(data=data, metadata=dict(metadata or {}))

def _ensure_cloud(cloud):
    if not isinstance(cloud, GaussianSurfelCloud): raise GaussianProxyError(f"Expected GaussianSurfelCloud, got {type(cloud).__name__}")
    return cloud

def compile_mesh_to_surfels(verts, tris, *, albedo=(0.7, 0.7, 0.7), roughness=0.45, metallic=0.0, target_surfels=2048, seed=42, backend="AUTO", environ=None):
    """Compile a triangle mesh into area-proportional oriented relightable Gaussian surfels."""
    _require_enabled(environ); t0, tgt = time.perf_counter(), int(target_surfels)
    if not (1 <= tgt <= MAX_SURFELS): raise GaussianProxyError(f"target_surfels must be in [1, {MAX_SURFELS}]")
    alb = tuple(max(0.01, min(0.99, _fin(c, "albedo"))) for c in albedo)
    if len(alb) != 3: raise GaussianProxyError("albedo must be a 3-float RGB sequence")
    r_f, m_f = max(0.04, min(0.99, _fin(roughness, "roughness"))), max(0.0, min(1.0, _fin(metallic, "metallic")))
    if np is not None and isinstance(verts, np.ndarray) and isinstance(tris, np.ndarray) and str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK") and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_mesh_to_surfels"):
        if not np.issubdtype(tris.dtype, np.integer): raise GaussianProxyError("tris must have integer dtype")
        va, ta64 = np.ascontiguousarray(verts, dtype=np.float32).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3)
        nv, nt = int(va.shape[0]), int(ta64.shape[0])
        if nv == 0 or nt == 0 or not np.isfinite(va).all(): raise GaussianProxyError("Invalid verts or tris")
        if int(ta64.min()) < 0 or int(ta64.max()) >= nv: raise GaussianProxyError("Triangle index out of range")
        ta = np.ascontiguousarray(ta64, dtype=np.int32)
        out_c = (_jsb.SurfelC * tgt)()
        nw = int(lib.angelo_jupiter_mesh_to_surfels(_msb._f32_ptr(va), nv, _msb._i32_ptr(ta), nt, _jsb._vec3(alb), float(r_f), float(m_f), tgt, int(seed) & 0xFFFFFFFF, out_c, tgt))
        if nw > 0:
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "mesh_to_surfels", "backend": "NATIVE", "count": nw}, environ=environ)
            return GaussianSurfelCloud.from_ctypes_array(out_c, nw, {"backend": "NATIVE", "source_tris": nt, "elapsed_ms": ms})
    v_list, t_list = [tuple(_fin(c, "vert") for c in v[:3]) for v in verts], [tuple(int(i) for i in tri[:3]) for tri in tris]
    if not v_list or not t_list: raise GaussianProxyError("verts and tris must be non-empty")
    nv = len(v_list)
    for a, b, c in t_list:
        if not (0 <= a < nv and 0 <= b < nv and 0 <= c < nv): raise GaussianProxyError(f"Triangle index out of range: {(a, b, c)}")
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK") and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_mesh_to_surfels"):
        va, ta, out_c = np.ascontiguousarray(v_list, dtype=np.float32), np.ascontiguousarray(t_list, dtype=np.int32), (_jsb.SurfelC * tgt)()
        nw = int(lib.angelo_jupiter_mesh_to_surfels(_msb._f32_ptr(va), nv, _msb._i32_ptr(ta), len(t_list), _jsb._vec3(alb), float(r_f), float(m_f), tgt, int(seed) & 0xFFFFFFFF, out_c, tgt))
        if nw > 0:
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "mesh_to_surfels", "backend": "NATIVE", "count": nw}, environ=environ)
            return GaussianSurfelCloud.from_ctypes_array(out_c, nw, {"backend": "NATIVE", "source_tris": len(t_list), "elapsed_ms": ms})
    tri_info, cdf, total_area = [], [], 0.0
    for a, b, c in t_list:
        v0, v1, v2 = v_list[a], v_list[b], v_list[c]
        e1, e2 = (v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]), (v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2])
        cx, cy, cz = e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]
        if (area := 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)) > 1e-12:
            total_area += area; tri_info.append((v0, v1, v2, (cx / (2.0 * area), cy / (2.0 * area), cz / (2.0 * area)))); cdf.append(total_area)
    if total_area <= 1e-12: raise GaussianProxyError("Mesh has zero surface area")
    sa, rad, rows, st, ti, n_tri = total_area / tgt, math.sqrt((total_area / tgt) / math.pi) * 1.45, [], (int(seed) & 0xFFFFFFFF) or 1, 0, len(cdf)
    for k in range(tgt):
        u_area = ((k + 0.5) / tgt) * total_area
        while ti < n_tri - 1 and cdf[ti] < u_area: ti += 1
        v0, v1, v2, nrm = tri_info[ti]
        st = (st * 1664525 + 1013904223) & 0xFFFFFFFF; r1 = math.sqrt(st / 4294967296.0)
        st = (st * 1664525 + 1013904223) & 0xFFFFFFFF; r2 = st / 4294967296.0
        w0, w1, w2 = 1.0 - r1, r1 * (1.0 - r2), r1 * r2
        rows.append((w0 * v0[0] + w1 * v1[0] + w2 * v2[0], w0 * v0[1] + w1 * v1[1] + w2 * v2[1], w0 * v0[2] + w1 * v1[2] + w2 * v2[2],
                     nrm[0], nrm[1], nrm[2], rad, rad, alb[0], alb[1], alb[2], r_f, m_f, 1.0, sa, 0.0))
    be, ms = ("NUMPY_SURFEL" if np is not None else "PYTHON_SURFEL"), round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "mesh_to_surfels", "backend": be, "count": len(rows)}, environ=environ)
    return GaussianSurfelCloud.from_rows(rows, {"backend": be, "source_tris": len(t_list), "total_area": round(total_area, 6), "elapsed_ms": ms})

def select_hierarchical_lod(cloud, cam_pos, *, pixel_error_threshold=1.5, target_budget=512, backend="AUTO", environ=None):
    """Select an energy-conserving hierarchical LOD surfel cut bounded by ``target_budget``."""
    _require_enabled(environ); t0, c, budget, thresh = time.perf_counter(), _ensure_cloud(cloud), int(target_budget), _fin(pixel_error_threshold, "pixel_error_threshold")
    cam = tuple(_fin(v, "cam_pos") for v in cam_pos)
    if len(cam) != 3 or budget < 1 or thresh <= 0.0: raise GaussianProxyError("Invalid LOD cut arguments")
    if c.count == 0: return GaussianSurfelCloud.from_rows([], {"backend": "EMPTY", "budget": budget})
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK") and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_splat_lod_cut"):
        out_c = (_jsb.SurfelC * budget)()
        if (nw := int(lib.angelo_jupiter_splat_lod_cut(c.to_ctypes_array(), c.count, _jsb._vec3(cam), float(thresh), budget, out_c, budget))) > 0:
            ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "lod_cut", "backend": "NATIVE", "in": c.count, "out": nw}, environ=environ)
            return GaussianSurfelCloud.from_ctypes_array(out_c, nw, {"backend": "NATIVE", "input_count": c.count, "elapsed_ms": ms})
    rs, (lo, hi) = c.rows(), c.bounds()
    diag = max(math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))), 1e-4)
    cell, buckets = max(diag / max(math.pow(budget, 1.0 / 3.0) * 2.2, 1.0), 1e-4), {}
    for _ in range(6):
        buckets.clear(); inv_c = 1.0 / cell
        for r in rs:
            buckets.setdefault((int(math.floor((r[0] - lo[0]) * inv_c)), int(math.floor((r[1] - lo[1]) * inv_c)), int(math.floor((r[2] - lo[2]) * inv_c)),
                                int(r[3] >= 0.0), int(r[4] >= 0.0), int(r[5] >= 0.0)), []).append(r)
        if len(buckets) <= budget: break
        cell *= 1.45
    merged = []
    for grp in buckets.values():
        ws = [max(r[14], 1e-6) for r in grp]; wsum = sum(ws)
        px, py, pz = (sum(r[k] * w for r, w in zip(grp, ws)) / wsum for k in range(3))
        nx, ny, nz = _norm3(*(sum(r[k] * w for r, w in zip(grp, ws)) for k in range(3, 6)))
        a0, a1, a2, rf, mf = (sum(r[k] * w for r, w in zip(grp, ws)) / wsum for k in (8, 9, 10, 11, 12))
        rad, dist = math.sqrt(wsum / math.pi) * 1.45, max(math.sqrt((px - cam[0]) ** 2 + (py - cam[1]) ** 2 + (pz - cam[2]) ** 2), 1e-3)
        merged.append((rad / dist, (px, py, pz, nx, ny, nz, rad, rad, a0, a1, a2, rf, mf, min(1.0, max(r[13] for r in grp)), wsum, 0.0)))
    if len(merged) > budget: merged.sort(key=lambda it: it[0], reverse=True); merged = merged[:budget]
    out_rows = [it[1] for it in merged]
    be, ms = ("NUMPY_LOD" if np is not None else "PYTHON_LOD"), round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "lod_cut", "backend": be, "in": c.count, "out": len(out_rows)}, environ=environ)
    return GaussianSurfelCloud.from_rows(out_rows, {"backend": be, "input_count": c.count, "elapsed_ms": ms})

def save_rgb_png(rgb, path):
    """Write a float ``[0, 1]`` or uint8 ``(H, W, 3)`` RGB image to an 8-bit PNG (pure stdlib)."""
    is_int = (np is not None and isinstance(rgb, np.ndarray) and np.issubdtype(rgb.dtype, np.integer))
    rows_2d = rgb.tolist() if (np is not None and isinstance(rgb, np.ndarray)) else rgb
    if not rows_2d or not rows_2d[0]: raise GaussianProxyError("Cannot save empty RGB image")
    h, w, raw = len(rows_2d), len(rows_2d[0]), bytearray()
    is_byte = is_int or any(isinstance(px[ch], int) and not isinstance(px[ch], bool) for row in rows_2d for px in row for ch in range(3)) or any(float(px[ch]) > 1.0001 for row in rows_2d for px in row for ch in range(3))
    scale = 1.0 if is_byte else 255.0
    for y in range(h):
        raw.append(0)
        for x in range(w):
            px = rows_2d[y][x]
            for ch in range(3):
                raw.append(int(max(0.0, min(255.0, round(float(px[ch]) * scale)))))
    ck = lambda tag, data: struct.pack(">I4s", len(data), tag) + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    out_p = Path(path); out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(b"\x89PNG\r\n\x1a\n" + ck(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ck(b"IDAT", zlib.compress(bytes(raw), 6)) + ck(b"IEND", b""))
    return str(out_p)

def render_relightable_surfels(cloud, cam_pos, cam_look_at, *, width=128, height=128, fov_deg=50.0, light_dir=(0.4, -0.5, 0.8), light_rgb=(2.5, 2.3, 2.0), env_rgb=(0.15, 0.18, 0.24), output_png=None, backend="AUTO", environ=None):
    """Render relightable Gaussian surfels under live key + env lighting with depth output."""
    _require_enabled(environ); t0, c, w, h = time.perf_counter(), _ensure_cloud(cloud), int(width), int(height)
    if not (1 <= w <= MAX_RENDER_DIM and 1 <= h <= MAX_RENDER_DIM): raise GaussianProxyError(f"Invalid render dimensions {w}x{h}")
    cam, look = tuple(_fin(v, "cam_pos") for v in cam_pos), tuple(_fin(v, "cam_look_at") for v in cam_look_at)
    fwd = _norm3(look[0] - cam[0], look[1] - cam[1], look[2] - cam[2])
    uh = (0.0, 1.0, 0.0) if abs(fwd[2]) > 0.999 else (0.0, 0.0, 1.0)
    right = _norm3(fwd[1] * uh[2] - fwd[2] * uh[1], fwd[2] * uh[0] - fwd[0] * uh[2], fwd[0] * uh[1] - fwd[1] * uh[0])
    up = _norm3(right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2], right[0] * fwd[1] - right[1] * fwd[0])
    tan_hy = math.tan(math.radians(_fin(fov_deg, "fov_deg")) * 0.5); tan_hx = tan_hy * (w / float(h))
    ld = _norm3(*(_fin(v, "light_dir") for v in light_dir))
    lrgb, ergb = tuple(max(0.0, _fin(v, "light_rgb")) for v in light_rgb), tuple(max(0.0, _fin(v, "env_rgb")) for v in env_rgb)
    b_upper = str(backend or "AUTO").upper()
    if b_upper not in ("PYTHON", "FALLBACK") and c.count > 0 and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_splat_render"):
        out_rgb, out_dep = np.zeros((h, w, 3), dtype=np.float32), np.zeros((h, w), dtype=np.float32)
        rc = int(lib.angelo_jupiter_splat_render(c.to_ctypes_array(), c.count, _jsb._vec3(cam), _jsb._vec3(fwd), _jsb._vec3(right), _jsb._vec3(up), float(tan_hx), float(tan_hy), _jsb._vec3(ld), _jsb._vec3(lrgb), _jsb._vec3(ergb), w, h, _msb._f32_ptr(out_rgb), _msb._f32_ptr(out_dep), _jsb._bcode(b_upper)))
        if rc >= 0:
            be, png_out, ms = _jsb.BACKEND_NAMES.get(rc, "CPU"), (save_rgb_png(out_rgb, output_png) if output_png else None), round((time.perf_counter() - t0) * 1000.0, 3)
            vis_n = c.count if float(out_dep.max()) > 0.0 else 0
            perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "splat_render", "backend": be, "w": w, "h": h}, environ=environ)
            return {"rgb": out_rgb, "depth": out_dep, "width": w, "height": h, "rendered_surfels": vis_n, "backend": be, "output_png": png_out, "elapsed_ms": ms}
    img_r, img_g, img_b, trans, acc_d, acc_w, proj, inv_pi = [0.0] * (w * h), [0.0] * (w * h), [0.0] * (w * h), [1.0] * (w * h), [0.0] * (w * h), [0.0] * (w * h), [], 1.0 / math.pi
    for r in c.rows():
        rx, ry, rz = r[0] - cam[0], r[1] - cam[1], r[2] - cam[2]
        if (zc := rx * fwd[0] + ry * fwd[1] + rz * fwd[2]) <= 1e-3: continue
        px_f = ((rx * right[0] + ry * right[1] + rz * right[2]) / (zc * tan_hx) + 1.0) * 0.5 * w
        py_f = (1.0 - (rx * up[0] + ry * up[1] + rz * up[2]) / (zc * tan_hy)) * 0.5 * h
        rad_px = max(1.0, min(20.0, (max(r[6], r[7]) / (zc * tan_hy)) * (0.5 * h)))
        if px_f + rad_px * 2.0 < 0 or px_f - rad_px * 2.0 >= w or py_f + rad_px * 2.0 < 0 or py_f - rad_px * 2.0 >= h: continue
        vx, vy, vz = _norm3(-rx, -ry, -rz); nx, ny, nz = r[3], r[4], r[5]
        if (nv := nx * vx + ny * vy + nz * vz) <= 0.0: continue
        rough, metal, nl, whemi = max(r[11], 0.04), r[12], max(0.0, nx * ld[0] + ny * ld[1] + nz * ld[2]), 0.5 + 0.5 * nz
        hx, hy, hz = _norm3(vx + ld[0], vy + ld[1], vz + ld[2])
        nh, vh, a2, k_g = max(0.0, nx * hx + ny * hy + nz * hz), max(0.0, vx * hx + vy * hy + vz * hz), (rough * rough) ** 2, ((rough + 1.0) ** 2) * 0.125
        dden = nh * nh * (a2 - 1.0) + 1.0
        ss = ((a2 * inv_pi) / (dden * dden) * (nv / (nv * (1.0 - k_g) + k_g)) * (nl / (nl * (1.0 - k_g) + k_g + 1e-6))) / (4.0 * nv) if nl > 0.0 else 0.0
        u5, sc = (1.0 - vh) ** 5, []
        for ch in range(3):
            ac = r[8 + ch]; f0 = 0.04 * (1.0 - metal) + ac * metal; fc = f0 + (1.0 - f0) * u5
            rc_v = ((1.0 - fc) * (1.0 - metal) * inv_pi * ac * nl + ss * fc) * lrgb[ch] + ((1.0 - metal) * ac + (1.0 - 0.7 * rough) * f0) * ergb[ch] * whemi
            sc.append(rc_v / (1.0 + rc_v))
        proj.append((zc, px_f, py_f, rad_px, r[13], sc[0], sc[1], sc[2]))
    proj.sort(key=lambda it: it[0])
    for zc, px_f, py_f, rad_px, op, cr, cg, cb in proj:
        inv_2s2, span = 0.5 / max(rad_px * rad_px, 0.25), int(math.ceil(rad_px * 2.2))
        for iy in range(max(0, int(py_f) - span), min(h, int(py_f) + span + 1)):
            dy2, row = ((iy + 0.5) - py_f) ** 2, iy * w
            for ix in range(max(0, int(px_f) - span), min(w, int(px_f) + span + 1)):
                idx = row + ix
                if (t_val := trans[idx]) < 1e-4 or (pw := (((ix + 0.5) - px_f) ** 2 + dy2) * inv_2s2) > 4.0: continue
                if (a := min(0.99, op * math.exp(-pw))) < (1.0 / 255.0): continue
                wc = t_val * a; img_r[idx] += wc * cr; img_g[idx] += wc * cg; img_b[idx] += wc * cb
                acc_d[idx] += wc * zc; acc_w[idx] += wc; trans[idx] = t_val * (1.0 - a)
    rgb_2d = [[(img_r[y * w + x], img_g[y * w + x], img_b[y * w + x]) for x in range(w)] for y in range(h)]
    dep_2d = [[(acc_d[y * w + x] / acc_w[y * w + x]) if acc_w[y * w + x] > 1e-6 else 0.0 for x in range(w)] for y in range(h)]
    out_rgb, out_dep = (np.asarray(rgb_2d, dtype=np.float32), np.asarray(dep_2d, dtype=np.float32)) if np is not None else (rgb_2d, dep_2d)
    png_out = save_rgb_png(out_rgb, output_png) if output_png else None
    be, ms = ("NUMPY_SPLAT" if np is not None else "PYTHON_SPLAT"), round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "splat_render", "backend": be, "w": w, "h": h}, environ=environ)
    return {"rgb": out_rgb, "depth": out_dep, "width": w, "height": h, "rendered_surfels": len(proj), "backend": be, "output_png": png_out, "elapsed_ms": ms}

def _marching_tets_watertight(field, bmin, bmax, nx, ny, nz, iso=0.0):
    """Guaranteed closed 2-manifold Kuhn Marching Tetrahedra on ``(nz, ny, nx)`` C-order field."""
    f = [float(v) - float(iso) for v in (field.ravel().tolist() if (np is not None and isinstance(field, np.ndarray)) else field)]
    s_z, s_y = ny * nx, nx
    for iz in range(nz):
        for iy in range(ny):
            for ix in range(nx):
                if ix in (0, nx - 1) or iy in (0, ny - 1) or iz in (0, nz - 1):
                    idx = iz * s_z + iy * s_y + ix
                    if f[idx] < 1e-4: f[idx] = 1e-4
    dx, dy, dz = (bmax[0] - bmin[0]) / max(nx - 1, 1), (bmax[1] - bmin[1]) / max(ny - 1, 1), (bmax[2] - bmin[2]) / max(nz - 1, 1)
    pt = lambda idx: (bmin[0] + (idx % nx) * dx, bmin[1] + ((idx % s_z) // nx) * dy, bmin[2] + (idx // s_z) * dz)
    edge_v, verts, tris = {}, [], []
    def _ve(u, v):
        k = (u, v) if u < v else (v, u)
        if (vid := edge_v.get(k)) is not None: return vid
        fu, fv = f[u], f[v]; t = min(1.0 - 1e-4, max(1e-4, fu / (fu - fv) if abs(fu - fv) > 1e-10 else 0.5))
        pu, pv = pt(u), pt(v); vid = len(verts)
        verts.append((pu[0] + t * (pv[0] - pu[0]), pu[1] + t * (pv[1] - pu[1]), pu[2] + t * (pv[2] - pu[2]))); edge_v[k] = vid; return vid
    def _tri(a, b, c, od):
        pa, pb, pc = verts[a], verts[b], verts[c]
        ux, uy, uz, vx, vy, vz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2], pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        tris.append((a, b, c) if ((uy * vz - uz * vy) * od[0] + (uz * vx - ux * vz) * od[1] + (ux * vy - uy * vx) * od[2]) >= 0.0 else (a, c, b))
    for iz in range(nz - 1):
        for iy in range(ny - 1):
            for ix in range(nx - 1):
                b0 = iz * s_z + iy * s_y + ix
                cids = (b0, b0 + 1, b0 + s_y, b0 + s_y + 1, b0 + s_z, b0 + s_z + 1, b0 + s_z + s_y, b0 + s_z + s_y + 1)
                if sum(1 for cid in cids if f[cid] < 0.0) in (0, 8): continue
                for t0, t1, t2, t3 in _KUHN_TETS:
                    tv = (cids[t0], cids[t1], cids[t2], cids[t3])
                    ins, outs = [v for v in tv if f[v] < 0.0], [v for v in tv if f[v] >= 0.0]
                    if (ni := len(ins)) in (0, 4): continue
                    pi, po = [pt(v) for v in ins], [pt(v) for v in outs]
                    od = tuple(sum(p[k] for p in po) / len(po) - sum(p[k] for p in pi) / len(pi) for k in range(3))
                    if ni == 1: _tri(_ve(ins[0], outs[0]), _ve(ins[0], outs[1]), _ve(ins[0], outs[2]), od)
                    elif ni == 3: _tri(_ve(ins[0], outs[0]), _ve(ins[1], outs[0]), _ve(ins[2], outs[0]), od)
                    else:
                        q0, q1, q2, q3 = _ve(ins[0], outs[0]), _ve(ins[0], outs[1]), _ve(ins[1], outs[1]), _ve(ins[1], outs[0])
                        _tri(q0, q1, q2, od); _tri(q0, q2, q3, od)
    return verts, tris

def reconstruct_mesh_from_surfels(cloud, *, resolution=24, padding=0.15, iso=0.0, backend="AUTO", environ=None):
    """Bidirectional Surfel -> TSDF -> Watertight Mesh reconstruction."""
    _require_enabled(environ); t0, c = time.perf_counter(), _ensure_cloud(cloud)
    if c.count == 0: raise GaussianProxyError("Cannot reconstruct mesh from empty surfel cloud")
    res, pad = max(6, min(96, int(resolution))), max(0.01, _fin(padding, "padding"))
    lo, hi = c.bounds(); span = [max(1e-3, hi[i] - lo[i]) for i in range(3)]; ep = max(pad, max(span) * 0.12)
    bmin, bmax = tuple(lo[i] - ep for i in range(3)), tuple(hi[i] + ep for i in range(3))
    b_upper, sdf_field, sdf_be = str(backend or "AUTO").upper(), None, None
    if b_upper not in ("PYTHON", "FALLBACK") and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_surfels_to_sdf"):
        fld = np.empty((res, res, res), dtype=np.float32)
        if (rc := int(lib.angelo_jupiter_surfels_to_sdf(c.to_ctypes_array(), c.count, _jsb._vec3(bmin), _jsb._vec3(bmax), res, res, res, _msb._f32_ptr(fld), _jsb._bcode(b_upper)))) >= 0:
            sdf_field, sdf_be = fld, _jsb.BACKEND_NAMES.get(rc, "CPU")
    if sdf_field is None:
        rs = c.rows(); sigma = max(max(span) / max(res - 1, 1) * 1.4, sum(max(r[6], r[7]) for r in rs) / len(rs) * 1.6); inv_2s2 = 0.5 / (sigma * sigma)
        if np is not None:
            pts, nrms = np.asarray([[r[0], r[1], r[2]] for r in rs], dtype=np.float32), np.asarray([[r[3], r[4], r[5]] for r in rs], dtype=np.float32)
            gz, gy, gx = np.meshgrid(*(np.linspace(bmin[k], bmax[k], res, dtype=np.float32) for k in (2, 1, 0)), indexing="ij")
            q, out_f = np.stack((gx, gy, gz), axis=-1).reshape(-1, 3), np.empty(res * res * res, dtype=np.float32)
            for s0 in range(0, q.shape[0], 512):
                diff = q[s0:s0 + 512, None, :] - pts[None, :, :]; d2 = np.sum(diff * diff, axis=2)
                w = np.exp(-(d2 - np.min(d2, axis=1, keepdims=True)) * np.float32(inv_2s2))
                out_f[s0:s0 + 512] = np.sum(w * np.sum(diff * nrms[None, :, :], axis=2), axis=1) / np.maximum(np.sum(w, axis=1), np.float32(1e-8))
            sdf_field, sdf_be = out_f.reshape(res, res, res), "NUMPY_TSDF"
        else:
            inv_c, grid = 1.0 / max(sigma * 2.0, 1e-3), {}
            for r in rs: grid.setdefault((int(math.floor(r[0] * inv_c)), int(math.floor(r[1] * inv_c)), int(math.floor(r[2] * inv_c))), []).append(r)
            dx, dy, dz, out_f = (bmax[0] - bmin[0]) / max(res - 1, 1), (bmax[1] - bmin[1]) / max(res - 1, 1), (bmax[2] - bmin[2]) / max(res - 1, 1), [0.0] * (res * res * res)
            for iz in range(res):
                vz = bmin[2] + iz * dz; cz = int(math.floor(vz * inv_c))
                for iy in range(res):
                    vy = bmin[1] + iy * dy; cy = int(math.floor(vy * inv_c))
                    for ix in range(res):
                        vx = bmin[0] + ix * dx; cx = int(math.floor(vx * inv_c))
                        cands = [r for oz in (-1, 0, 1) for oy in (-1, 0, 1) for ox in (-1, 0, 1) for r in grid.get((cx + ox, cy + oy, cz + oz), ())]
                        vals = [((vx - r[0]) ** 2 + (vy - r[1]) ** 2 + (vz - r[2]) ** 2, (vx - r[0]) * r[3] + (vy - r[1]) * r[4] + (vz - r[2]) * r[5]) for r in (cands or rs)]
                        bd2 = min(v[0] for v in vals); num = den = 0.0
                        for d2, phi in vals:
                            if (d2 - bd2) * inv_2s2 < 12.0: w = math.exp(-(d2 - bd2) * inv_2s2); num += w * phi; den += w
                        out_f[(iz * res + iy) * res + ix] = num / max(den, 1e-8)
            sdf_field, sdf_be = out_f, "PYTHON_TSDF"
    verts, tris, mc_be = None, None, None
    if b_upper not in ("PYTHON", "FALLBACK") and np is not None:
        if callable(mc_fn := getattr(_msb, "marching_cubes_native", None)):
            if (mr := mc_fn(sdf_field, bmin, bmax, iso=iso)) is not None: verts, tris, mc_be = mr["verts"], mr["tris"], "NATIVE_MC"
        elif (mlib := _msb._load_library()) is not None and hasattr(mlib, "angelo_mars_marching_cubes"):
            mv = mt = max(8192, res * res * res * 2)
            ov, ot, nvc, ntc = np.empty((mv, 3), dtype=np.float32), np.empty((mt, 3), dtype=np.int32), ctypes.c_int32(0), ctypes.c_int32(0)
            rc = int(mlib.angelo_mars_marching_cubes(_msb._f32_ptr(np.ascontiguousarray(sdf_field, dtype=np.float32)), _jsb._vec3(bmin), _jsb._vec3(bmax), res, res, res, float(iso), 1, mv, mt, _msb._f32_ptr(ov), _msb._i32_ptr(ot), ctypes.POINTER(ctypes.c_float)(), ctypes.byref(nvc), ctypes.byref(ntc)))
            if rc == 0 and int(ntc.value) > 0: verts, tris, mc_be = ov[:int(nvc.value)].copy(), ot[:int(ntc.value)].copy(), "NATIVE_MC"
    if verts is None:
        vp, tp = _marching_tets_watertight(sdf_field, bmin, bmax, res, res, res, iso=iso)
        verts, tris, mc_be = (np.asarray(vp, dtype=np.float32) if (np is not None and vp) else vp), (np.asarray(tp, dtype=np.int32) if (np is not None and tp) else tp), "MT_WATERTIGHT"
    t_iter, edges = (tris.tolist() if (np is not None and isinstance(tris, np.ndarray)) else tris), {}
    for a, b, ci in t_iter:
        for u, v in ((a, b), (b, ci), (ci, a)): k = (u, v) if u < v else (v, u); edges[k] = edges.get(k, 0) + 1
    wt, be, ms = bool(len(t_iter) >= 4 and all(cnt == 2 for cnt in edges.values())), f"{sdf_be}+{mc_be}", round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_gaussian_proxy", ms, extra={"op": "reconstruct_mesh", "backend": be, "tris": len(t_iter), "watertight": wt}, environ=environ)
    return {"verts": verts, "tris": tris, "watertight": wt, "sdf_bounds": (bmin, bmax), "resolution": res, "backend": be, "elapsed_ms": ms}

def _surfel_to_ply_tuple(r):
    op, dot = max(1e-4, min(1.0 - 1e-4, r[13])), max(-1.0, min(1.0, r[5]))
    if dot < -0.99999: qw, qx, qy, qz = 0.0, 1.0, 0.0, 0.0
    else: w = 1.0 + dot; n = math.sqrt(w * w + r[3] * r[3] + r[4] * r[4]); qw, qx, qy, qz = w / n, -r[4] / n, r[3] / n, 0.0
    return (r[0], r[1], r[2], r[3], r[4], r[5], (r[8] - 0.5) / _SH_C0, (r[9] - 0.5) / _SH_C0, (r[10] - 0.5) / _SH_C0,
            math.log(op / (1.0 - op)), math.log(max(r[6], 1e-6)), math.log(max(r[7], 1e-6)), math.log(1e-4), qw, qx, qy, qz, r[11], r[12], r[14])

def export_surfels_ply(cloud, path, *, binary=False):
    """Export ``GaussianSurfelCloud`` to standard 3DGS-compatible ASCII or binary ``.ply``."""
    rs, fmt = _ensure_cloud(cloud).rows(), ("binary_little_endian 1.0" if binary else "ascii 1.0")
    hdr = "\n".join(["ply", f"format {fmt}", f"element vertex {len(rs)}"] + [f"property float {p}" for p in _PLY_PROPS] + ["end_header"]) + "\n"
    out_p = Path(path); out_p.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        buf, pack = bytearray(hdr.encode("ascii")), struct.Struct("<20f").pack
        for r in rs: buf.extend(pack(*_surfel_to_ply_tuple(r)))
        out_p.write_bytes(bytes(buf))
    else:
        out_p.write_text(hdr + "\n".join(" ".join(f"{v:.6g}" for v in _surfel_to_ply_tuple(r)) for r in rs) + ("\n" if rs else ""), encoding="ascii")
    return str(out_p)

def import_surfels_ply(path):
    """Import a 3DGS-compatible ASCII or binary little-endian ``.ply`` into ``GaussianSurfelCloud``."""
    raw_path = str(path)
    if not raw_path.strip() or any(ch in raw_path for ch in ("\x00", "\r", "\n")) or ".." in raw_path.replace("\\", "/").split("/"):
        raise GaussianProxyError(f"Unsafe PLY path: {raw_path!r}")
    try: raw = Path(raw_path).read_bytes()
    except OSError as exc: raise GaussianProxyError(f"Cannot read PLY: {exc}") from exc
    marker = b"end_header\n" if b"end_header\n" in raw else b"end_header\r\n"
    if (idx := raw.find(marker)) < 0 or not raw.startswith(b"ply"): raise GaussianProxyError(f"Invalid PLY header: {path}")
    fmt, n_verts, props, in_v = "", -1, [], False
    for ln in raw[:idx].decode("ascii", errors="replace").splitlines():
        if not (toks := ln.strip().split()): continue
        if toks[0] == "format" and len(toks) >= 2: fmt = toks[1]
        elif toks[0] == "element":
            in_v = (len(toks) >= 3 and toks[1] == "vertex")
            if in_v:
                try: n_verts = int(toks[2])
                except ValueError as exc: raise GaussianProxyError(f"Invalid PLY vertex count: {toks[2]!r}") from exc
        elif toks[0] == "property" and in_v and len(toks) >= 3: props.append((toks[1], toks[2]))
    if not (0 <= n_verts <= MAX_SURFELS) or not props: raise GaussianProxyError(f"Invalid PLY vertex count/props: {n_verts}")
    payload, pmap, records = raw[idx + len(marker):], {n: i for i, (_t, n) in enumerate(props)}, []
    if fmt == "ascii":
        for line in payload.decode("ascii", errors="replace").splitlines():
            if len(records) >= n_verts: break
            if not (toks := line.split()): continue
            if len(toks) < len(props): raise GaussianProxyError("Truncated ASCII PLY row")
            try: vals = [_fin(float(toks[i]), "ply") for i in range(len(props))]
            except (ValueError, GaussianProxyError) as exc: raise GaussianProxyError(f"Malformed ASCII PLY value: {exc}") from exc
            records.append(vals)
        if len(records) != n_verts: raise GaussianProxyError(f"Truncated ASCII PLY: expected {n_verts}, got {len(records)}")
    elif fmt == "binary_little_endian":
        tmap = {"float": "f", "float32": "f", "double": "d", "float64": "d", "uchar": "B", "uint8": "B", "char": "b", "int8": "b", "short": "h", "int16": "h", "ushort": "H", "uint16": "H", "int": "i", "int32": "i", "uint": "I", "uint32": "I"}
        if any(tp not in tmap for tp, _n in props):
            raise GaussianProxyError(f"Unsupported binary PLY property type in {[tp for tp, _n in props]}")
        st, off = struct.Struct("<" + "".join(tmap[tp] for tp, _n in props)), 0
        for _ in range(n_verts):
            if off + st.size > len(payload): raise GaussianProxyError("Truncated binary PLY payload")
            vals = list(st.unpack_from(payload, off)); off += st.size
            for v in vals: _fin(v, "ply")
            records.append(vals)
    else: raise GaussianProxyError(f"Unsupported PLY format: {fmt!r}")
    rows = []
    for rec in records:
        g = lambda name, default=0.0: _fin(rec[pmap[name]], name) if name in pmap else default
        nx, ny, nz = _norm3(g("nx"), g("ny"), g("nz", 1.0))
        a = (0.5 + _SH_C0 * g("f_dc_0"), 0.5 + _SH_C0 * g("f_dc_1"), 0.5 + _SH_C0 * g("f_dc_2")) if "f_dc_0" in pmap else (g("red", 180.0) / 255.0, g("green", 180.0) / 255.0, g("blue", 180.0) / 255.0)
        s0, s1 = math.exp(max(-12.0, min(6.0, g("scale_0", -3.0)))), math.exp(max(-12.0, min(6.0, g("scale_1", -3.0))))
        op = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, g("opacity", 8.0)))))
        rows.append((g("x"), g("y"), g("z"), nx, ny, nz, s0, s1, max(0.0, min(1.0, a[0])), max(0.0, min(1.0, a[1])), max(0.0, min(1.0, a[2])),
                     max(0.04, min(0.99, g("roughness", 0.45))), max(0.0, min(1.0, g("metallic"))), op, max(1e-8, g("area", math.pi * s0 * s1)), 0.0))
    return GaussianSurfelCloud.from_rows(rows, {"source_ply": str(path), "format": fmt})
