# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-02 (NEURAL-RADIANCE-CACHE + ReSTIR): Online hash-grid GI cache & spatial resampling (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux; zero top-level ``bpy`` import.
Gated behind ``perf_flags.jupiter_nrc()`` (``ANGELO_JUPITER_NRC``).
Wraps native ``angelo_jupiter_nrc_*`` and ``angelo_jupiter_restir_spatial_reuse`` handles
with leak-free lifecycle management and a clean multiresolution hash-grid + 2-layer MLP fallback.
"""

import ctypes, math, numbers, threading, time  # noqa: E401

try:
    import numpy as np
except ImportError:  # pragma: no cover - NO_NUMPY_OK host import
    np = None

from . import jupiter_silicon_bridge as _jsb, mars_silicon_bridge as _msb, perf_flags

MAX_BATCH_SAMPLES, _HASH_P2, _HASH_P3 = 2_097_152, 2654435761, 805459861
_CORNER_OFFSETS = ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, 1, 1))

class RadianceCacheError(ValueError): """Validation or runtime error in JUPITER-02 NEURAL-RADIANCE-CACHE / ReSTIR."""
class RadianceCacheDisabledError(RadianceCacheError): """Raised when JUPITER-02 is disabled via ``ANGELO_JUPITER_NRC=0``."""

def is_enabled(environ=None): return perf_flags.jupiter_nrc(environ=environ)
def _require_enabled(environ=None):
    if not perf_flags.jupiter_nrc(environ=environ):
        raise RadianceCacheDisabledError("JUPITER-02 NRC/ReSTIR disabled via ANGELO_JUPITER_NRC=0")
def _fin(v, label="value"):
    if isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v)):
        raise RadianceCacheError(f"Non-finite {label}: {v!r}")
    return float(v)
def _softplus(z): return z if z > 20.0 else (0.0 if z < -20.0 else max(z, 0.0) + math.log1p(math.exp(-abs(z))))
def _sigmoid(z): return 1.0 if z > 20.0 else (0.0 if z < -20.0 else 1.0 / (1.0 + math.exp(-z)))

def _vec3_list(data, label, *, allow_empty=False):
    if np is not None and isinstance(data, np.ndarray):
        arr = np.asarray(data, dtype=np.float32)
        if arr.size == 0:
            if allow_empty: return np.empty((0, 3), dtype=np.float32), 0
            raise RadianceCacheError(f"{label} must be non-empty")
        if arr.size % 3 != 0: raise RadianceCacheError(f"{label} must have 3-channel layout")
        arr = np.ascontiguousarray(arr.reshape(-1, 3), dtype=np.float32)
        if arr.shape[0] > MAX_BATCH_SAMPLES or not np.isfinite(arr).all(): raise RadianceCacheError(f"{label} invalid")
        return arr, int(arr.shape[0])
    if not isinstance(data, (list, tuple)): raise RadianceCacheError(f"{label} must be a sequence or ndarray")
    if not data:
        if allow_empty: return (np.empty((0, 3), dtype=np.float32) if np is not None else []), 0
        raise RadianceCacheError(f"{label} must be non-empty")
    if isinstance(data[0], (list, tuple)): rows = [(_fin(r[0], label), _fin(r[1], label), _fin(r[2], label)) for r in data]
    elif len(data) % 3 == 0: rows = [(_fin(data[i], label), _fin(data[i + 1], label), _fin(data[i + 2], label)) for i in range(0, len(data), 3)]
    else: raise RadianceCacheError(f"Invalid {label} layout")
    if len(rows) > MAX_BATCH_SAMPLES: raise RadianceCacheError(f"{label} exceeds safety cap ({MAX_BATCH_SAMPLES})")
    return (np.ascontiguousarray(rows, dtype=np.float32) if np is not None else rows), len(rows)

def _lcg_floats(count, seed, scale):
    state, out = (int(seed) & 0xFFFFFFFF) or 1, []
    for _ in range(count):
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        out.append(((state / 4294967296.0) * 2.0 - 1.0) * scale)
    return out, state

class NeuralRadianceCache:
    """Online multiresolution hash-grid + 2-layer MLP radiance cache with leak-free handle lifecycle."""

    def __init__(self, bmin=(-4.0, -4.0, -4.0), bmax=(4.0, 4.0, 4.0), *, num_levels=6, hashmap_size_log2=12, hidden_dim=32, seed=42, use_native=True, environ=None):
        _require_enabled(environ)
        self._lib, self._handle, self._closed, self._lock = None, 0, False, threading.RLock()
        b0, b1 = tuple(_fin(c, "bmin") for c in bmin), tuple(_fin(c, "bmax") for c in bmax)
        if len(b0) != 3 or len(b1) != 3 or any(b1[i] <= b0[i] for i in range(3)): raise RadianceCacheError("Invalid bmin/bmax")
        nl, hm_log2, hd = int(num_levels), int(hashmap_size_log2), int(hidden_dim)
        if not (1 <= nl <= 16) or not (6 <= hm_log2 <= 20) or not (8 <= hd <= 128): raise RadianceCacheError("Invalid NRC architecture")
        self.bmin, self.bmax, self._inv_ext = b0, b1, tuple(1.0 / max(b1[i] - b0[i], 1e-6) for i in range(3))
        self.num_levels, self.hashmap_size_log2, self.hashmap_size, self.hidden_dim = nl, hm_log2, 1 << hm_log2, hd
        self.seed = int(seed) & 0xFFFFFFFF
        self._resolutions = [int(round(4.0 * ((64.0 / 4.0) ** (lv / max(nl - 1, 1))))) for lv in range(nl)]
        self._train_steps = self._total_samples = self._total_queries = 0
        self._last_loss, self._backend = None, ("NUMPY_NRC" if np is not None else "PYTHON_NRC")
        if use_native and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_nrc_create") and hasattr(lib, "angelo_jupiter_nrc_destroy"):
            if (h := int(lib.angelo_jupiter_nrc_create(_jsb._vec3(b0), _jsb._vec3(b1), nl, hm_log2, hd, self.seed))) > 0:
                self._lib, self._handle, self._backend = lib, h, "NATIVE_NRC"
        self._fb_ready = False
        if self._handle == 0:
            self._init_fallback_weights(self.seed)

    def _init_fallback_weights(self, seed):
        in_dim, hd, s = self.num_levels * 2 + 6, self.hidden_dim, int(seed) & 0xFFFFFFFF
        if np is not None:
            rng = np.random.default_rng(s)
            self._table = rng.uniform(-1e-2, 1e-2, size=(self.num_levels, self.hashmap_size, 2)).astype(np.float32)
            self._w0 = (rng.standard_normal((in_dim, hd)) * math.sqrt(2.0 / in_dim)).astype(np.float32); self._b0 = np.zeros(hd, dtype=np.float32)
            self._w1 = (rng.standard_normal((hd, hd)) * math.sqrt(2.0 / hd)).astype(np.float32); self._b1 = np.zeros(hd, dtype=np.float32)
            self._w2 = (rng.standard_normal((hd, 3)) * math.sqrt(1.0 / hd)).astype(np.float32); self._b2 = np.zeros(3, dtype=np.float32)
            self._m = [np.zeros_like(a) for a in (self._w0, self._b0, self._w1, self._b1, self._w2, self._b2)]
            self._v = [np.zeros_like(a) for a in (self._w0, self._b0, self._w1, self._b1, self._w2, self._b2)]
            self._tm, self._tv = np.zeros_like(self._table), np.zeros_like(self._table)
        else:
            self._table_py = []
            for _ in range(self.num_levels): vals, s = _lcg_floats(self.hashmap_size * 2, s, 1e-2); self._table_py.append(vals)
            self._w0_py, s = _lcg_floats(in_dim * hd, s, math.sqrt(2.0 / in_dim))
            self._w1_py, s = _lcg_floats(hd * hd, s, math.sqrt(2.0 / hd))
            self._w2_py, s = _lcg_floats(hd * 3, s, math.sqrt(1.0 / hd))
            self._b0_py, self._b1_py, self._b2_py = [0.0] * hd, [0.0] * hd, [0.0, 0.0, 0.0]
            self._m_py = [[0.0] * len(a) for a in (self._w0_py, self._b0_py, self._w1_py, self._b1_py, self._w2_py, self._b2_py)]
            self._v_py = [[0.0] * len(a) for a in (self._w0_py, self._b0_py, self._w1_py, self._b1_py, self._w2_py, self._b2_py)]
            self._tm_py = [[0.0] * (self.hashmap_size * 2) for _ in range(self.num_levels)]
            self._tv_py = [[0.0] * (self.hashmap_size * 2) for _ in range(self.num_levels)]
        self._adam_t, self._fb_ready = 0, True

    def close(self):
        """Release native NRC handle cleanly (idempotent)."""
        with self._lock:
            if self._handle > 0 and self._lib is not None and hasattr(self._lib, "angelo_jupiter_nrc_destroy"):
                h, self._handle = self._handle, 0; self._lib.angelo_jupiter_nrc_destroy(h)
            self._lib = None
            self._closed = True

    def __enter__(self): return self
    def __exit__(self, _et, _ev, _tb): self.close(); return False
    def __del__(self):
        try: self.close()
        except Exception: pass
    def _ensure_open(self):
        if self._closed: raise RadianceCacheError("NeuralRadianceCache handle is closed")

    def reset(self, seed=42, *, environ=None):
        """Deterministically reset hash-grid & MLP weights."""
        _require_enabled(environ)
        with self._lock:
            self._ensure_open(); self.seed = int(seed) & 0xFFFFFFFF
            if self._handle > 0 and self._lib is not None and hasattr(self._lib, "angelo_jupiter_nrc_reset"):
                if (rc := int(self._lib.angelo_jupiter_nrc_reset(self._handle, self.seed))) < 0: raise RadianceCacheError(f"nrc_reset failed (rc={rc})")
            else:
                self._init_fallback_weights(self.seed)
            self._train_steps = self._total_samples = self._total_queries = 0; self._last_loss = None
            return {"seed": self.seed, "backend": self._backend}

    def _encode_np(self, pos, dirs, nrms):
        n, mask = int(pos.shape[0]), self.hashmap_size - 1
        u = np.clip((pos - np.asarray(self.bmin, dtype=np.float32)) * np.asarray(self._inv_ext, dtype=np.float32), 0.0, 0.999999)
        feats, cache = np.empty((n, self.num_levels * 2 + 6), dtype=np.float32), []
        for lv, res in enumerate(self._resolutions):
            sc = u * float(res); i0 = np.floor(sc).astype(np.int64); f = sc - i0
            wx, wy, wz = (1.0 - f[:, 0], f[:, 0]), (1.0 - f[:, 1], f[:, 1]), (1.0 - f[:, 2], f[:, 2])
            acc, lv_idx, lv_w, tbl = np.zeros((n, 2), dtype=np.float32), [], [], self._table[lv]
            for ox, oy, oz in _CORNER_OFFSETS:
                hi = ((i0[:, 0] + ox) ^ ((i0[:, 1] + oy) * _HASH_P2) ^ ((i0[:, 2] + oz) * _HASH_P3)) & mask
                w = (wx[ox] * wy[oy] * wz[oz]).astype(np.float32)
                acc += tbl[hi] * w[:, None]; lv_idx.append(hi); lv_w.append(w)
            feats[:, lv * 2:lv * 2 + 2] = acc; cache.append((lv_idx, lv_w))
        off = self.num_levels * 2; feats[:, off:off + 3], feats[:, off + 3:off + 6] = dirs, nrms
        return feats, cache

    def _forward_np(self, pos, dirs, nrms):
        x, hcache = self._encode_np(pos, dirs, nrms)
        z0 = x @ self._w0 + self._b0; a0 = np.where(z0 > 0.0, z0, 0.05 * z0)
        z1 = a0 @ self._w1 + self._b1; a1 = np.where(z1 > 0.0, z1, 0.05 * z1)
        z2 = a1 @ self._w2 + self._b2
        return np.maximum(z2, 0.0) + np.log1p(np.exp(-np.abs(np.clip(z2, -20.0, 20.0)))), (x, hcache, z0, a0, z1, a1, z2)

    def _train_step_np(self, pos, dirs, nrms, tgt, lr):
        n = int(pos.shape[0])
        y, (x, hcache, z0, a0, z1, a1, z2) = self._forward_np(pos, dirs, nrms)
        err = y - tgt; loss = float(np.mean(err * err))
        dz2 = (2.0 / (3.0 * n)) * err / (1.0 + np.exp(-np.clip(z2, -20.0, 20.0)))
        gw2, gb2 = a1.T @ dz2, np.sum(dz2, axis=0)
        dz1 = (dz2 @ self._w2.T) * np.where(z1 > 0.0, 1.0, 0.05)
        gw1, gb1 = a0.T @ dz1, np.sum(dz1, axis=0)
        dz0 = (dz1 @ self._w1.T) * np.where(z0 > 0.0, 1.0, 0.05)
        gw0, gb0, dx = x.T @ dz0, np.sum(dz0, axis=0), dz0 @ self._w0.T
        self._adam_t += 1; bc1, bc2 = 1.0 - (0.9 ** self._adam_t), 1.0 - (0.999 ** self._adam_t)
        for idx, (p, g) in enumerate(zip((self._w0, self._b0, self._w1, self._b1, self._w2, self._b2), (gw0, gb0, gw1, gb1, gw2, gb2))):
            self._m[idx] = 0.9 * self._m[idx] + 0.1 * g; self._v[idx] = 0.999 * self._v[idx] + 0.001 * (g * g)
            p -= np.float32(lr) * (self._m[idx] / bc1) / (np.sqrt(self._v[idx] / bc2) + 1e-8)
        for lv, (lv_idx, lv_w) in enumerate(hcache):
            g_feat, gtbl = dx[:, lv * 2:lv * 2 + 2], np.zeros_like(self._table[lv])
            for hi, w in zip(lv_idx, lv_w): np.add.at(gtbl, hi, g_feat * w[:, None])
            self._tm[lv] = 0.9 * self._tm[lv] + 0.1 * gtbl; self._tv[lv] = 0.999 * self._tv[lv] + 0.001 * (gtbl * gtbl)
            self._table[lv] -= np.float32(lr * 2.5) * (self._tm[lv] / bc1) / (np.sqrt(self._tv[lv] / bc2) + 1e-8)
        return loss

    def _encode_py_one(self, p, d, n):
        ux, uy, uz = (min(0.999999, max(0.0, (p[i] - self.bmin[i]) * self._inv_ext[i])) for i in range(3))
        mask, x, refs = self.hashmap_size - 1, [], []
        for lv, res in enumerate(self._resolutions):
            sx, sy, sz = ux * res, uy * res, uz * res; ix, iy, iz = int(sx), int(sy), int(sz)
            wx, wy, wz = (1.0 - (sx - ix), sx - ix), (1.0 - (sy - iy), sy - iy), (1.0 - (sz - iz), sz - iz)
            tbl, f0, f1, lvr = self._table_py[lv], 0.0, 0.0, []
            for ox, oy, oz in _CORNER_OFFSETS:
                hi = (((ix + ox) ^ ((iy + oy) * _HASH_P2) ^ ((iz + oz) * _HASH_P3)) & mask) * 2
                w = wx[ox] * wy[oy] * wz[oz]; f0 += tbl[hi] * w; f1 += tbl[hi + 1] * w; lvr.append((hi, w))
            x.append(f0); x.append(f1); refs.append(lvr)
        x.extend((d[0], d[1], d[2], n[0], n[1], n[2])); return x, refs

    def _forward_py_one(self, x):
        hd, w0, b0, w1, b1, w2, b2 = self.hidden_dim, self._w0_py, self._b0_py, self._w1_py, self._b1_py, self._w2_py, self._b2_py
        z0 = list(b0)
        for i, xi in enumerate(x):
            base = i * hd
            for j in range(hd): z0[j] += xi * w0[base + j]
        a0 = [v if v > 0.0 else 0.05 * v for v in z0]; z1 = list(b1)
        for i, ai in enumerate(a0):
            base = i * hd
            for j in range(hd): z1[j] += ai * w1[base + j]
        a1 = [v if v > 0.0 else 0.05 * v for v in z1]; z2 = [b2[0], b2[1], b2[2]]
        for i, ai in enumerate(a1):
            base = i * 3; z2[0] += ai * w2[base]; z2[1] += ai * w2[base + 1]; z2[2] += ai * w2[base + 2]
        return [_softplus(v) for v in z2], z0, a0, z1, a1, z2

    def _train_step_py(self, pos, dirs, nrms, tgt, lr):
        n, hd, in_d, h_dim = len(pos), self.hidden_dim, self.num_levels * 2 + 6, self.num_levels * 2
        gw0, gb0, gw1, gb1, gw2, gb2 = [0.0] * (in_d * hd), [0.0] * hd, [0.0] * (hd * hd), [0.0] * hd, [0.0] * (hd * 3), [0.0, 0.0, 0.0]
        sq_err, inv_3n, tbl_step = 0.0, 2.0 / (3.0 * n), lr * 2.5
        gtbl_py = [{} for _ in range(self.num_levels)]
        for k in range(n):
            x, refs = self._encode_py_one(pos[k], dirs[k], nrms[k]); y, z0, a0, z1, a1, z2 = self._forward_py_one(x)
            t = tgt[k]; e = (y[0] - t[0], y[1] - t[1], y[2] - t[2]); sq_err += e[0] * e[0] + e[1] * e[1] + e[2] * e[2]
            dy = (inv_3n * e[0] * _sigmoid(z2[0]), inv_3n * e[1] * _sigmoid(z2[1]), inv_3n * e[2] * _sigmoid(z2[2]))
            gb2[0] += dy[0]; gb2[1] += dy[1]; gb2[2] += dy[2]; dz1 = [0.0] * hd
            for i in range(hd):
                base = i * 3
                gw2[base] += a1[i] * dy[0]; gw2[base + 1] += a1[i] * dy[1]; gw2[base + 2] += a1[i] * dy[2]
                da = self._w2_py[base] * dy[0] + self._w2_py[base + 1] * dy[1] + self._w2_py[base + 2] * dy[2]
                dz1[i] = da if z1[i] > 0.0 else 0.05 * da; gb1[i] += dz1[i]
            dz0 = [0.0] * hd
            for i in range(hd):
                ai, base, acc = a0[i], i * hd, 0.0
                for j in range(hd): gw1[base + j] += ai * dz1[j]; acc += self._w1_py[base + j] * dz1[j]
                dz0[i] = acc if z0[i] > 0.0 else 0.05 * acc; gb0[i] += dz0[i]
            dx_h = [0.0] * h_dim
            for i in range(in_d):
                xi, base, acc = x[i], i * hd, 0.0
                for j in range(hd):
                    gw0[base + j] += xi * dz0[j]
                    if i < h_dim: acc += self._w0_py[base + j] * dz0[j]
                if i < h_dim: dx_h[i] = acc
            for lv, lvr in enumerate(refs):
                g0, g1, gmap = dx_h[lv * 2], dx_h[lv * 2 + 1], gtbl_py[lv]
                for hi, w in lvr:
                    gmap[hi] = gmap.get(hi, 0.0) + g0 * w
                    gmap[hi + 1] = gmap.get(hi + 1, 0.0) + g1 * w
        self._adam_t += 1; bc1, bc2 = 1.0 - (0.9 ** self._adam_t), 1.0 - (0.999 ** self._adam_t)
        for idx, (p, g) in enumerate(zip((self._w0_py, self._b0_py, self._w1_py, self._b1_py, self._w2_py, self._b2_py), (gw0, gb0, gw1, gb1, gw2, gb2))):
            mp, vp = self._m_py[idx], self._v_py[idx]
            for i, gi in enumerate(g):
                mp[i] = 0.9 * mp[i] + 0.1 * gi; vp[i] = 0.999 * vp[i] + 0.001 * gi * gi
                p[i] -= lr * (mp[i] / bc1) / (math.sqrt(vp[i] / bc2) + 1e-8)
        for lv, gmap in enumerate(gtbl_py):
            tbl, mp, vp = self._table_py[lv], self._tm_py[lv], self._tv_py[lv]
            for hi, gi in gmap.items():
                mp[hi] = 0.9 * mp[hi] + 0.1 * gi; vp[hi] = 0.999 * vp[hi] + 0.001 * gi * gi
                tbl[hi] -= tbl_step * (mp[hi] / bc1) / (math.sqrt(vp[hi] / bc2) + 1e-8)
        return sq_err / (3.0 * n)

    def train_batch(self, pos_xyz, dir_xyz, nrm_xyz, target_rgb, *, lr=0.02, backend="AUTO", environ=None):
        """Run one online Adam training step on ``(pos, dir, nrm -> target_rgb)`` samples."""
        _require_enabled(environ); self._ensure_open(); t0, lr_f = time.perf_counter(), _fin(lr, "lr")
        if lr_f <= 0.0: raise RadianceCacheError(f"lr must be positive, got {lr_f}")
        pos, n = _vec3_list(pos_xyz, "pos_xyz"); dirs, nd = _vec3_list(dir_xyz, "dir_xyz")
        nrms, nn = _vec3_list(nrm_xyz, "nrm_xyz"); tgt, nt = _vec3_list(target_rgb, "target_rgb")
        if not (n == nd == nn == nt): raise RadianceCacheError("Mismatched train_batch sizes")
        b_upper = str(backend or "AUTO").upper()
        if b_upper not in ("PYTHON", "FALLBACK") and self._handle > 0 and self._lib is not None and hasattr(self._lib, "angelo_jupiter_nrc_train_batch") and np is not None:
            out_loss = ctypes.c_float(0.0)
            rc = int(self._lib.angelo_jupiter_nrc_train_batch(self._handle, _msb._f32_ptr(pos), _msb._f32_ptr(dirs), _msb._f32_ptr(nrms), _msb._f32_ptr(tgt), n, float(lr_f), ctypes.byref(out_loss), _jsb._bcode(b_upper)))
            if rc >= 0:
                be, loss = _jsb.BACKEND_NAMES.get(rc, "CPU"), float(out_loss.value)
                self._train_steps += 1; self._total_samples += n; self._last_loss, self._backend = loss, be
                ms = round((time.perf_counter() - t0) * 1000.0, 3)
                perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "train_batch", "backend": be, "n": n}, environ=environ)
                return {"loss": loss, "num_samples": n, "step": self._train_steps, "backend": be, "elapsed_ms": ms}
        if not self._fb_ready:
            self._init_fallback_weights(self.seed)
        loss = self._train_step_np(pos, dirs, nrms, tgt, lr_f) if np is not None else self._train_step_py(pos, dirs, nrms, tgt, lr_f)
        be = "NUMPY_NRC" if np is not None else "PYTHON_NRC"
        self._train_steps += 1; self._total_samples += n; self._last_loss, self._backend = float(loss), be
        ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "train_batch", "backend": be, "n": n}, environ=environ)
        return {"loss": float(loss), "num_samples": n, "step": self._train_steps, "backend": be, "elapsed_ms": ms}

    def query_batch(self, pos_xyz, dir_xyz, nrm_xyz, *, backend="AUTO", environ=None):
        """Query cached indirect radiance for a batch of ``(pos, dir, nrm)`` points."""
        _require_enabled(environ); self._ensure_open(); t0 = time.perf_counter()
        pos, n = _vec3_list(pos_xyz, "pos_xyz", allow_empty=True)
        dirs, nd = _vec3_list(dir_xyz, "dir_xyz", allow_empty=True); nrms, nn = _vec3_list(nrm_xyz, "nrm_xyz", allow_empty=True)
        if not (n == nd == nn): raise RadianceCacheError("Mismatched query_batch sizes")
        if n == 0: return {"rgb": (np.empty((0, 3), dtype=np.float32) if np is not None else []), "num_queries": 0, "backend": self._backend, "elapsed_ms": 0.0}
        b_upper = str(backend or "AUTO").upper()
        if b_upper not in ("PYTHON", "FALLBACK") and self._handle > 0 and self._lib is not None and hasattr(self._lib, "angelo_jupiter_nrc_query_batch") and np is not None:
            out_rgb = np.empty((n, 3), dtype=np.float32)
            rc = int(self._lib.angelo_jupiter_nrc_query_batch(self._handle, _msb._f32_ptr(pos), _msb._f32_ptr(dirs), _msb._f32_ptr(nrms), n, _msb._f32_ptr(out_rgb), _jsb._bcode(b_upper)))
            if rc >= 0:
                be = _jsb.BACKEND_NAMES.get(rc, "CPU"); self._total_queries += n; self._backend = be
                ms = round((time.perf_counter() - t0) * 1000.0, 3)
                perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "query_batch", "backend": be, "n": n}, environ=environ)
                return {"rgb": np.maximum(out_rgb, 0.0), "num_queries": n, "backend": be, "elapsed_ms": ms}
        if not self._fb_ready:
            self._init_fallback_weights(self.seed)
        out, be = (self._forward_np(pos, dirs, nrms)[0].astype(np.float32), "NUMPY_NRC") if np is not None else ([tuple(self._forward_py_one(self._encode_py_one(pos[k], dirs[k], nrms[k])[0])[0]) for k in range(n)], "PYTHON_NRC")
        self._total_queries += n; self._backend = be; ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "query_batch", "backend": be, "n": n}, environ=environ)
        return {"rgb": out, "num_queries": n, "backend": be, "elapsed_ms": ms}

    def stats(self):
        return {"closed": bool(self._closed), "native_handle": int(self._handle), "backend": self._backend,
                "num_levels": self.num_levels, "hashmap_size": self.hashmap_size, "hidden_dim": self.hidden_dim,
                "bmin": list(self.bmin), "bmax": list(self.bmax), "train_steps": self._train_steps,
                "total_samples_trained": self._total_samples, "total_queries": self._total_queries, "last_loss": self._last_loss}

def restir_spatial_resample(pos_xyz, nrm_xyz, cand_rgb, cand_weight, width, height, *, radius=4, num_neighbors=6, seed=42, backend="AUTO", environ=None):
    """Spatial ReSTIR reservoir resampling with normal & plane-depth edge preservation."""
    _require_enabled(environ); t0 = time.perf_counter()
    w, h, rad, n_nb = int(width), int(height), int(radius), int(num_neighbors)
    if w < 1 or h < 1 or w * h > MAX_BATCH_SAMPLES or rad < 1 or n_nb < 1: raise RadianceCacheError("Invalid ReSTIR args")
    n_pix = w * h
    pos, np_n = _vec3_list(pos_xyz, "pos_xyz"); nrm, nn_n = _vec3_list(nrm_xyz, "nrm_xyz"); rgb, nc_n = _vec3_list(cand_rgb, "cand_rgb")
    if np is not None and isinstance(cand_weight, np.ndarray):
        cw = np.ascontiguousarray(cand_weight, dtype=np.float32).reshape(-1)
        if not np.isfinite(cw).all(): raise RadianceCacheError("cand_weight contains NaN or Inf")
        nw = int(cw.shape[0])
    else:
        cw_l = [_fin(v, "cand_weight") for v in cand_weight]
        cw, nw = (np.ascontiguousarray(cw_l, dtype=np.float32) if np is not None else cw_l), len(cw_l)
    if not (np_n == nn_n == nc_n == nw == n_pix): raise RadianceCacheError(f"ReSTIR sizes must equal {n_pix}")
    b_upper = str(backend or "AUTO").upper()
    if b_upper not in ("PYTHON", "FALLBACK") and np is not None and (lib := _jsb.get_lib()) is not None and hasattr(lib, "angelo_jupiter_restir_spatial_reuse"):
        out_rgb, out_w = np.empty((n_pix, 3), dtype=np.float32), np.empty(n_pix, dtype=np.float32)
        rc = int(lib.angelo_jupiter_restir_spatial_reuse(_msb._f32_ptr(pos), _msb._f32_ptr(nrm), _msb._f32_ptr(rgb), _msb._f32_ptr(cw), w, h, rad, n_nb, int(seed) & 0xFFFFFFFF, _msb._f32_ptr(out_rgb), _msb._f32_ptr(out_w), _jsb._bcode(b_upper)))
        if rc >= 0:
            be, ms = _jsb.BACKEND_NAMES.get(rc, "CPU"), round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "restir_spatial", "backend": be, "pixels": n_pix}, environ=environ)
            return {"rgb": out_rgb, "weight": out_w, "width": w, "height": h, "backend": be, "elapsed_ms": ms}
    p_l, n_l, c_l, w_l = (pos.tolist(), nrm.tolist(), rgb.tolist(), cw.tolist()) if np is not None else (pos, nrm, rgb, cw)
    out_rgb_py, out_w_py, s_u, span = [(0.0, 0.0, 0.0)] * n_pix, [0.0] * n_pix, int(seed) & 0xFFFFFFFF, 2 * rad + 1
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x; px, py, pz = p_l[i]; nx, ny, nz = n_l[i]; wi0 = max(w_l[i], 1e-4)
            a0, a1, a2, wsum, valid = c_l[i][0] * wi0, c_l[i][1] * wi0, c_l[i][2] * wi0, wi0, 1
            st = (s_u ^ (i * 747796405 + 2891336453)) & 0xFFFFFFFF
            for _ in range(n_nb):
                st = (st * 1664525 + 1013904223) & 0xFFFFFFFF; dx = (st % span) - rad
                st = (st * 1664525 + 1013904223) & 0xFFFFFFFF; dy = (st % span) - rad
                qx, qy = x + dx, y + dy
                if qx < 0 or qx >= w or qy < 0 or qy >= h or (dx == 0 and dy == 0): continue
                j = qy * w + qx
                if (ndot := nx * n_l[j][0] + ny * n_l[j][1] + nz * n_l[j][2]) < 0.85: continue
                ddx, ddy, ddz = p_l[j][0] - px, p_l[j][1] - py, p_l[j][2] - pz
                pd, d2 = abs(ddx * nx + ddy * ny + ddz * nz), ddx * ddx + ddy * ddy + ddz * ddz
                if pd > 0.15 or d2 > 4.0: continue
                wj = max(w_l[j], 1e-4) * (ndot ** 8) * math.exp(-pd * 8.0 - d2 * 0.25)
                a0 += c_l[j][0] * wj; a1 += c_l[j][1] * wj; a2 += c_l[j][2] * wj; wsum += wj; valid += 1
            iw = 1.0 / max(wsum, 1e-8); out_rgb_py[i], out_w_py[i] = (a0 * iw, a1 * iw, a2 * iw), wsum / valid
    be, ms = ("NUMPY_RESTIR" if np is not None else "PYTHON_RESTIR"), round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "restir_spatial", "backend": be, "pixels": n_pix}, environ=environ)
    return {"rgb": (np.asarray(out_rgb_py, dtype=np.float32) if np is not None else out_rgb_py),
            "weight": (np.asarray(out_w_py, dtype=np.float32) if np is not None else out_w_py),
            "width": w, "height": h, "backend": be, "elapsed_ms": ms}

def cache_scene_preview_gi(scene_samples, query_points, *, train_steps=40, lr=0.025, num_levels=6, hashmap_size_log2=12, hidden_dim=32, seed=42, backend="AUTO", environ=None):
    """Train an ephemeral NRC on sparse scene GI samples and query preview points (AETHER/HYDRA)."""
    _require_enabled(environ); t0 = time.perf_counter()
    if not isinstance(scene_samples, dict) or "pos_xyz" not in scene_samples: raise RadianceCacheError("scene_samples needs pos_xyz and rgb")
    s_pos, ns = _vec3_list(scene_samples["pos_xyz"], "scene_samples.pos_xyz")
    s_tgt, nt = _vec3_list(scene_samples.get("rgb", scene_samples.get("target_rgb")), "scene_samples.rgb")
    if ns != nt: raise RadianceCacheError("scene_samples pos_xyz and rgb lengths must match")
    def_v = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (ns, 1)) if np is not None else [(0.0, 0.0, 1.0)] * ns
    s_dir, s_nrm = scene_samples.get("dir_xyz", def_v), scene_samples.get("nrm_xyz", def_v)
    if isinstance(query_points, dict):
        q_pos, nq = _vec3_list(query_points.get("pos_xyz"), "query_points.pos_xyz", allow_empty=True)
        qd = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (nq, 1)) if np is not None else [(0.0, 0.0, 1.0)] * nq
        q_dir, q_nrm = query_points.get("dir_xyz", qd), query_points.get("nrm_xyz", qd)
    else:
        q_pos, nq = _vec3_list(query_points, "query_points", allow_empty=True)
        q_dir = q_nrm = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (nq, 1)) if np is not None else [(0.0, 0.0, 1.0)] * nq
    pts_all = (s_pos.tolist() + (q_pos.tolist() if nq else [])) if np is not None else (list(s_pos) + list(q_pos))
    bmin, bmax = tuple(min(p[i] for p in pts_all) - 0.25 for i in range(3)), tuple(max(p[i] for p in pts_all) + 0.25 for i in range(3))
    steps = max(1, min(1000, int(train_steps)))
    with NeuralRadianceCache(bmin=bmin, bmax=bmax, num_levels=num_levels, hashmap_size_log2=hashmap_size_log2, hidden_dim=hidden_dim, seed=seed, environ=environ) as cache:
        init_loss = final_loss = 0.0
        for st in range(steps):
            tr = cache.train_batch(s_pos, s_dir, s_nrm, s_tgt, lr=float(lr) * (0.35 + 0.65 * (1.0 - st / max(steps, 1))), backend=backend, environ=environ)
            if st == 0: init_loss = tr["loss"]
            final_loss = tr["loss"]
        qres = cache.query_batch(q_pos, q_dir, q_nrm, backend=backend, environ=environ)
    st_snap = cache.stats()
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    perf_flags.record_trace("jupiter_nrc", ms, extra={"op": "cache_scene_preview_gi", "steps": steps}, environ=environ)
    return {"predicted_rgb": qres["rgb"], "initial_loss": init_loss, "final_loss": final_loss,
            "loss_ratio": round(init_loss / max(final_loss, 1e-12), 3), "train_steps": steps,
            "stats": st_snap, "backend": qres["backend"], "elapsed_ms": ms}
