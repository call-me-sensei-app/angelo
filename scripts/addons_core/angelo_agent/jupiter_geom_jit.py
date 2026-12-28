# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER-05 NVRTC-METAL-GEOM-JIT: Sandboxed Python-AST to Fused-SSA Geometry Compiler (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux with zero top-level ``bpy`` imports.
Compiles strictly whitelisted math/noise expressions into a 3-address fused-SSA IR
(with CSE, constant folding, and FMA fusion) executed via live Metal MSL (macOS),
runtime NVRTC CUDA (NVIDIA), C++17 SIMD, or a fast pure-Python/NumPy parity VM.
"""

import ast, ctypes, hashlib, math, struct, threading, time

from . import jupiter_silicon_bridge as _jb
from . import perf_flags

try:
    import numpy as _np
except Exception:
    _np = None

_OP = _jb.JSSA_OPCODES
_INPUT_REGS = {"u": 0, "v": 1, "x": 2, "y": 3, "z": 4, "idx": 5}
_CONSTS = {"pi": math.pi, "tau": math.tau, "e": math.e}
_BIN_OPS = {ast.Add: _OP["add"], ast.Sub: _OP["sub"], ast.Mult: _OP["mul"], ast.Div: _OP["div"], ast.Pow: _OP["pow"]}
_FN1_OPS = {"abs": 21, "sin": 22, "cos": 23, "sqrt": 24, "exp": 25, "log": 26, "floor": 27, "clamp01": 28}
_FN2_OPS = {"min": 16, "max": 17, "pow": 15, "noise2d": 30, "fbm2d": 31}
_COMMUTATIVE = frozenset({10, 12, 16, 17})
_MAX_INSTRS, _MAX_REGS, _MAX_EXPR_LEN, _MAX_DEPTH = 256, 64, 2048, 40

_CACHE_LOCK = threading.Lock()
_PY_KERNEL_CACHE = {}
_PY_CACHE_HITS = 0


class GeomJitError(RuntimeError):
    """Base error for JUPITER-05 Geometry JIT operations."""


class GeomJitDisabledError(GeomJitError):
    """Raised when ``ANGELO_JUPITER_GEOM_JIT`` is disabled."""


class GeomJitSecurityError(GeomJitError):
    """Raised when an expression violates the JUPITER-05 AST/SSA security sandbox."""


def _require_enabled(environ=None):
    if not perf_flags.jupiter_geom_jit(environ=environ):
        raise GeomJitDisabledError("JUPITER-05 Geometry JIT is disabled (ANGELO_JUPITER_GEOM_JIT=0)")


def _noise2d(x, y):
    def _h(ix, iy):
        h = ((ix * 374761393) + (iy * 668265263)) & 0xFFFFFFFF
        h = (((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF)
        return float((h ^ (h >> 16)) & 0x00FFFFFF) / 16777216.0
    ix, iy = math.floor(x), math.floor(y)
    fx, fy = x - ix, y - iy
    ux, uy = fx * fx * (3.0 - 2.0 * fx), fy * fy * (3.0 - 2.0 * fy)
    n0 = _h(ix, iy) + ux * (_h(ix + 1, iy) - _h(ix, iy))
    n1 = _h(ix, iy + 1) + ux * (_h(ix + 1, iy + 1) - _h(ix, iy + 1))
    return n0 + uy * (n1 - n0)


def _fbm2d(x, y):
    return 0.5 * _noise2d(x, y) + 0.25 * _noise2d(x * 2.0, y * 2.0) + 0.125 * _noise2d(x * 4.0, y * 4.0) + 0.0625 * _noise2d(x * 8.0, y * 8.0)


def _fold_unary(op, a):
    if op == 20: return -a
    if op == 21: return abs(a)
    if op == 22: return math.sin(a)
    if op == 23: return math.cos(a)
    if op == 24: return math.sqrt(a) if a > 0.0 else 0.0
    if op == 25: return math.exp(max(-20.0, min(20.0, a)))
    if op == 26: return math.log(max(1e-6, a))
    if op == 27: return float(math.floor(a))
    if op == 28: return max(0.0, min(1.0, a))
    return None


def _fold_binary(op, a, b):
    if op == 10: return a + b
    if op == 11: return a - b
    if op == 12: return a * b
    if op == 13: return (a / b) if abs(b) > 1e-12 else 0.0
    if op == 15: return math.pow(abs(a), max(-16.0, min(16.0, b))) if abs(a) > 1e-12 or b >= 0.0 else 0.0
    if op == 16: return a if a < b else b
    if op == 17: return a if a > b else b
    if op == 30: return _noise2d(a, b)
    if op == 31: return _fbm2d(a, b)
    return None


def compile_expr_to_ssa(x_expr, y_expr, z_expr):
    """Compile three sandboxed expressions ``(x, y, z)`` into fused 3-address SSA IR with CSE & FMA."""
    trees = []
    for label, expr in (("x_expr", x_expr), ("y_expr", y_expr), ("z_expr", z_expr)):
        if not isinstance(expr, str) or not expr.strip() or len(expr) > _MAX_EXPR_LEN or "\x00" in expr:
            raise GeomJitSecurityError(f"{label} must be a non-empty string <= {_MAX_EXPR_LEN} chars")
        try:
            trees.append(ast.parse(expr.strip(), mode="eval").body)
        except SyntaxError as exc:
            raise GeomJitSecurityError(f"Disallowed or invalid syntax in {label}: {exc}") from None

    instrs, cse, reg_const, next_reg = [], {}, {}, 6
    stats = {"fma_fused": 0, "const_folded": 0, "cse_eliminated": 0}

    def _alloc(op, a=0, b=0, c=0, imm=0.0, const_val=None):
        nonlocal next_reg
        if op == 0:
            key = ("c", struct.pack("!d", 0.0 if float(imm) == 0.0 else float(imm)))
        elif op == 14:
            ra, rb = (a, b) if a <= b else (b, a)
            key = (14, ra, rb, c)
        elif op in _COMMUTATIVE:
            ra, rb = (a, b) if a <= b else (b, a)
            key = (op, ra, rb)
        else:
            key = (op, a, b, c)
        if key in cse:
            stats["cse_eliminated"] += 1
            return cse[key]
        if next_reg >= _MAX_REGS or len(instrs) >= _MAX_INSTRS:
            raise GeomJitSecurityError(f"SSA sandbox limit exceeded (max {_MAX_REGS} regs, {_MAX_INSTRS} instrs)")
        dst = next_reg; next_reg += 1
        instrs.append((int(op), int(dst), int(a), int(b), int(c), float(imm)))
        cse[key] = dst
        if const_val is not None:
            reg_const[dst] = float(const_val)
        return dst

    def _emit_const(val):
        fval = float(val)
        if not math.isfinite(fval):
            raise GeomJitSecurityError(f"Non-finite constant in expression: {val!r}")
        return _alloc(0, imm=fval, const_val=fval)

    def _lower(node, depth=0):
        if depth > _MAX_DEPTH:
            raise GeomJitSecurityError(f"AST recursion depth exceeds {_MAX_DEPTH}")
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise GeomJitSecurityError(f"Disallowed constant type: {type(node.value).__name__}")
            return _emit_const(float(node.value))
        if isinstance(node, ast.Name):
            if "__" in node.id:
                raise GeomJitSecurityError(f"Disallowed dunder identifier: {node.id!r}")
            if node.id in _INPUT_REGS:
                return _INPUT_REGS[node.id]
            if node.id in _CONSTS:
                return _emit_const(_CONSTS[node.id])
            raise GeomJitSecurityError(f"Disallowed identifier: {node.id!r}")
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.UAdd):
                return _lower(node.operand, depth + 1)
            if isinstance(node.op, ast.USub):
                r = _lower(node.operand, depth + 1)
                if r in reg_const:
                    stats["const_folded"] += 1; return _emit_const(-reg_const[r])
                return _alloc(20, a=r)
            raise GeomJitSecurityError(f"Disallowed unary operator: {type(node.op).__name__}")
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _BIN_OPS:
                raise GeomJitSecurityError(f"Disallowed binary operator: {type(node.op).__name__}")
            if isinstance(node.op, ast.Add):
                mul_s, add_s = ((node.left, node.right) if isinstance(node.left, ast.BinOp) and isinstance(node.left.op, ast.Mult) else ((node.right, node.left) if isinstance(node.right, ast.BinOp) and isinstance(node.right.op, ast.Mult) else (None, None)))
                if mul_s is not None:
                    ra, rb, rc = _lower(mul_s.left, depth + 1), _lower(mul_s.right, depth + 1), _lower(add_s, depth + 1)
                    if ra in reg_const and rb in reg_const and rc in reg_const:
                        stats["const_folded"] += 1; return _emit_const(reg_const[ra] * reg_const[rb] + reg_const[rc])
                    stats["fma_fused"] += 1; return _alloc(14, a=ra, b=rb, c=rc)
            if isinstance(node.op, ast.Sub) and isinstance(node.left, ast.BinOp) and isinstance(node.left.op, ast.Mult):
                ra, rb, rc = _lower(node.left.left, depth + 1), _lower(node.left.right, depth + 1), _lower(node.right, depth + 1)
                if ra in reg_const and rb in reg_const and rc in reg_const:
                    stats["const_folded"] += 1; return _emit_const(reg_const[ra] * reg_const[rb] - reg_const[rc])
                if rc in reg_const:
                    stats["fma_fused"] += 1; return _alloc(14, a=ra, b=rb, c=_emit_const(-reg_const[rc]))
                return _alloc(11, a=_alloc(12, a=ra, b=rb), b=rc)
            ra, rb, op = _lower(node.left, depth + 1), _lower(node.right, depth + 1), _BIN_OPS[type(node.op)]
            if ra in reg_const and rb in reg_const:
                folded = _fold_binary(op, reg_const[ra], reg_const[rb])
                if folded is not None and math.isfinite(folded):
                    stats["const_folded"] += 1; return _emit_const(folded)
            return _alloc(op, a=ra, b=rb)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.keywords:
                raise GeomJitSecurityError("Only direct whitelisted calls without keywords are allowed")
            fn = node.func.id
            if "__" in fn:
                raise GeomJitSecurityError(f"Disallowed dunder call: {fn!r}")
            if fn in _FN1_OPS and len(node.args) == 1:
                ra, op = _lower(node.args[0], depth + 1), _FN1_OPS[fn]
                if ra in reg_const and (folded := _fold_unary(op, reg_const[ra])) is not None and math.isfinite(folded):
                    stats["const_folded"] += 1; return _emit_const(folded)
                return _alloc(op, a=ra)
            if fn in _FN2_OPS and len(node.args) == 2:
                ra, rb, op = _lower(node.args[0], depth + 1), _lower(node.args[1], depth + 1), _FN2_OPS[fn]
                if ra in reg_const and rb in reg_const and (folded := _fold_binary(op, reg_const[ra], reg_const[rb])) is not None and math.isfinite(folded):
                    stats["const_folded"] += 1; return _emit_const(folded)
                return _alloc(op, a=ra, b=rb)
            raise GeomJitSecurityError(f"Disallowed function or invalid arity: {fn!r}({len(node.args)} args)")
        raise GeomJitSecurityError(f"Disallowed AST construct: {type(node).__name__}")

    out_rx, out_ry, out_rz = _lower(trees[0]), _lower(trees[1]), _lower(trees[2])
    if not instrs:
        out_rx = _alloc(1, a=out_rx)
    ir_hash = hashlib.sha256(repr((instrs, out_rx, out_ry, out_rz)).encode("utf-8")).hexdigest()[:24]
    return {
        "instrs": instrs, "out_regs": (int(out_rx), int(out_ry), int(out_rz)),
        "num_instrs": len(instrs), "num_regs": next_reg,
        "fma_fused": stats["fma_fused"], "const_folded": stats["const_folded"],
        "cse_eliminated": stats["cse_eliminated"], "ir_hash": ir_hash,
    }


def _eval_ssa_one(instrs, out_regs, regs, u, v, x, y, z, idx_norm):
    regs[0], regs[1], regs[2], regs[3], regs[4], regs[5] = u, v, x, y, z, idx_norm
    sin_, cos_, sqrt_, exp_, log_, floor_ = math.sin, math.cos, math.sqrt, math.exp, math.log, math.floor
    for op, dst, a, b, c, imm in instrs:
        if op == 0: val = imm
        elif op == 1: val = regs[a]
        elif op == 10: val = regs[a] + regs[b]
        elif op == 11: val = regs[a] - regs[b]
        elif op == 12: val = regs[a] * regs[b]
        elif op == 13: val = regs[a] / regs[b] if abs(regs[b]) > 1e-12 else 0.0
        elif op == 14: val = regs[a] * regs[b] + regs[c]
        elif op == 15:
            ra, rb = abs(regs[a]), max(-16.0, min(16.0, regs[b]))
            val = math.pow(ra, rb) if (ra > 1e-12 or rb >= 0.0) else 0.0
        elif op == 16: val = regs[a] if regs[a] < regs[b] else regs[b]
        elif op == 17: val = regs[a] if regs[a] > regs[b] else regs[b]
        elif op == 20: val = -regs[a]
        elif op == 21: val = abs(regs[a])
        elif op == 22: val = sin_(regs[a])
        elif op == 23: val = cos_(regs[a])
        elif op == 24: val = sqrt_(regs[a]) if regs[a] > 0.0 else 0.0
        elif op == 25: val = exp_(max(-20.0, min(20.0, regs[a])))
        elif op == 26: val = log_(regs[a] if regs[a] > 1e-6 else 1e-6)
        elif op == 27: val = float(floor_(regs[a]))
        elif op == 28: val = 0.0 if regs[a] < 0.0 else (1.0 if regs[a] > 1.0 else regs[a])
        elif op == 30: val = _noise2d(regs[a], regs[b])
        elif op == 31: val = _fbm2d(regs[a], regs[b])
        else: val = 0.0
        regs[dst] = val if math.isfinite(val) else 0.0
    rx, ry, rz = out_regs
    return [regs[rx], regs[ry], regs[rz]]


def _eval_ssa_numpy(instrs, out_regs, u, v, x, y, z, idx_norm):
    n, regs = u.shape[0], [None] * _MAX_REGS
    regs[0], regs[1], regs[2], regs[3], regs[4], regs[5] = u, v, x, y, z, idx_norm
    for op, dst, a, b, c, imm in instrs:
        if op == 0: val = _np.full(n, imm, dtype=_np.float64)
        elif op == 1: val = regs[a]
        elif op == 10: val = regs[a] + regs[b]
        elif op == 11: val = regs[a] - regs[b]
        elif op == 12: val = regs[a] * regs[b]
        elif op == 13: val = _np.where(_np.abs(regs[b]) > 1e-12, regs[a] / _np.where(_np.abs(regs[b]) > 1e-12, regs[b], 1.0), 0.0)
        elif op == 14: val = regs[a] * regs[b] + regs[c]
        elif op == 15:
            ra, rb = _np.abs(regs[a]), _np.clip(regs[b], -16.0, 16.0)
            ok = (ra > 1e-12) | (rb >= 0.0)
            val = _np.where(ok, _np.power(_np.where(ok, ra, 1.0), rb), 0.0)
        elif op == 16: val = _np.minimum(regs[a], regs[b])
        elif op == 17: val = _np.maximum(regs[a], regs[b])
        elif op == 20: val = -regs[a]
        elif op == 21: val = _np.abs(regs[a])
        elif op == 22: val = _np.sin(regs[a])
        elif op == 23: val = _np.cos(regs[a])
        elif op == 24: val = _np.sqrt(_np.maximum(regs[a], 0.0))
        elif op == 25: val = _np.exp(_np.clip(regs[a], -20.0, 20.0))
        elif op == 26: val = _np.log(_np.maximum(regs[a], 1e-6))
        elif op == 27: val = _np.floor(regs[a])
        elif op == 28: val = _np.clip(regs[a], 0.0, 1.0)
        elif op == 30: val = _np.array([_noise2d(float(ai), float(bi)) for ai, bi in zip(regs[a], regs[b])], dtype=_np.float64)
        elif op == 31: val = _np.array([_fbm2d(float(ai), float(bi)) for ai, bi in zip(regs[a], regs[b])], dtype=_np.float64)
        else: val = _np.zeros(n, dtype=_np.float64)
        regs[dst] = _np.where(_np.isfinite(val), val, 0.0)
    rx, ry, rz = out_regs
    return _np.column_stack((regs[rx], regs[ry], regs[rz])).tolist()


class CompiledGeomKernel:
    """Handle to a compiled JUPITER-05 fused-SSA geometry kernel (Metal/NVRTC/SIMD/Python)."""

    def __init__(self, ssa, *, handle=0, backend="PYTHON", cache_hit=False, lib=None):
        self.ssa, self._handle, self._lib, self.backend, self.cache_hit = dict(ssa), int(handle), lib, str(backend), bool(cache_hit)
        self.num_ssa_instrs, self.fma_fused = int(ssa["num_instrs"]), int(ssa["fma_fused"])
        self.const_folded, self.cse_eliminated, self.ir_hash = int(ssa["const_folded"]), int(ssa["cse_eliminated"]), str(ssa["ir_hash"])
        self._released, self._lock, self.last_eval_backend = False, threading.RLock(), str(backend)

    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb): self.release(); return False

    def release(self):
        with self._lock:
            if self._released:
                return
            self._released = True
            if self._handle > 0:
                try:
                    lib = self._lib or _jb.get_lib()
                    if lib is not None and hasattr(lib, "angelo_jupiter_jit_release"):
                        lib.angelo_jupiter_jit_release(self._handle)
                except Exception:
                    pass
                self._handle = 0
                self._lib = None

    close = release

    def __del__(self):
        try: self.release()
        except Exception: pass

    def eval_grid(self, nu, nv, u0=0.0, u1=1.0, v0=0.0, v1=1.0, *, environ=None):
        _require_enabled(environ=environ)
        if self._released:
            raise GeomJitError("Cannot evaluate a released CompiledGeomKernel")
        nu_i, nv_i = int(nu), int(nv)
        if nu_i < 2 or nv_i < 2 or nu_i * nv_i > 262144:
            raise GeomJitError(f"Grid dimensions out of range: ({nu_i}, {nv_i})")
        count, u0_f, u1_f, v0_f, v1_f = nu_i * nv_i, float(u0), float(u1), float(v0), float(v1)
        with self._lock:
            if self._released:
                raise GeomJitError("Cannot evaluate a released CompiledGeomKernel")
            if self._handle > 0:
                lib = self._lib or _jb.get_lib()
                if lib is not None and hasattr(lib, "angelo_jupiter_jit_eval"):
                    if _np is not None:
                        out = _np.empty((count, 3), dtype=_np.float32)
                        if lib.angelo_jupiter_jit_eval(self._handle, ctypes.POINTER(ctypes.c_float)(), nu_i, nv_i, u0_f, u1_f, v0_f, v1_f, out.ctypes.data_as(ctypes.POINTER(ctypes.c_float))) >= 0:
                            self.last_eval_backend = self.backend
                            return out.astype(_np.float64).tolist()
                    else:
                        out = (ctypes.c_float * (count * 3))()
                        if lib.angelo_jupiter_jit_eval(self._handle, ctypes.POINTER(ctypes.c_float)(), nu_i, nv_i, u0_f, u1_f, v0_f, v1_f, out) >= 0:
                            self.last_eval_backend = self.backend
                            return [[float(out[i * 3]), float(out[i * 3 + 1]), float(out[i * 3 + 2])] for i in range(count)]
        self.last_eval_backend = "NUMPY" if _np is not None else "PYTHON"
        instrs, out_regs = self.ssa["instrs"], self.ssa["out_regs"]
        if _np is not None:
            uu, vv = _np.meshgrid(_np.linspace(u0_f, u1_f, nu_i, dtype=_np.float64), _np.linspace(v0_f, v1_f, nv_i, dtype=_np.float64), indexing="xy")
            uf, vf = uu.ravel(), vv.ravel()
            return _eval_ssa_numpy(instrs, out_regs, uf, vf, uf, vf, _np.zeros(count, dtype=_np.float64), _np.linspace(0.0, 1.0, count, dtype=_np.float64))
        du, dv, inv_c, regs, verts, idx = (u1_f - u0_f) / (nu_i - 1), (v1_f - v0_f) / (nv_i - 1), 1.0 / max(count - 1, 1), [0.0] * _MAX_REGS, [], 0
        for iv in range(nv_i):
            vv = v0_f + iv * dv
            for iu in range(nu_i):
                uu = u0_f + iu * du
                verts.append(_eval_ssa_one(instrs, out_regs, regs, uu, vv, uu, vv, 0.0, idx * inv_c))
                idx += 1
        return verts

    def eval_points(self, in_xyz, *, environ=None):
        _require_enabled(environ=environ)
        if self._released:
            raise GeomJitError("Cannot evaluate a released CompiledGeomKernel")
        pts = [[float(p[0]), float(p[1]), float(p[2])] for p in in_xyz]
        n = len(pts)
        if n == 0:
            return []
        if self._handle > 0:
            lib = _jb.get_lib()
            if lib is not None and hasattr(lib, "angelo_jupiter_jit_eval"):
                if _np is not None:
                    inp = _np.ascontiguousarray(pts, dtype=_np.float32)
                    out = _np.empty((n, 3), dtype=_np.float32)
                    if lib.angelo_jupiter_jit_eval(self._handle, inp.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), n, 1, 0.0, 1.0, 0.0, 1.0, out.ctypes.data_as(ctypes.POINTER(ctypes.c_float))) >= 0:
                        return out.astype(_np.float64).tolist()
                else:
                    inp = (ctypes.c_float * (n * 3))(*[c for p in pts for c in p])
                    out = (ctypes.c_float * (n * 3))()
                    if lib.angelo_jupiter_jit_eval(self._handle, inp, n, 1, 0.0, 1.0, 0.0, 1.0, out) >= 0:
                        return [[float(out[i * 3]), float(out[i * 3 + 1]), float(out[i * 3 + 2])] for i in range(n)]
        instrs, out_regs = self.ssa["instrs"], self.ssa["out_regs"]
        if _np is not None:
            arr, idx_n = _np.asarray(pts, dtype=_np.float64), _np.linspace(0.0, 1.0, n, dtype=_np.float64)
            return _eval_ssa_numpy(instrs, out_regs, idx_n, _np.zeros(n, dtype=_np.float64), arr[:, 0], arr[:, 1], arr[:, 2], idx_n)
        inv_n, regs = 1.0 / max(n - 1, 1), [0.0] * _MAX_REGS
        return [_eval_ssa_one(instrs, out_regs, regs, i * inv_n, 0.0, p[0], p[1], p[2], i * inv_n) for i, p in enumerate(pts)]


def compile_geom_kernel(x_expr, y_expr, z_expr, *, backend="AUTO", environ=None):
    """Compile ``(x_expr, y_expr, z_expr)`` into a cached ``CompiledGeomKernel``."""
    global _PY_CACHE_HITS
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    ssa = compile_expr_to_ssa(x_expr, y_expr, z_expr)
    if str(backend or "AUTO").upper() not in ("PYTHON", "FALLBACK"):
        lib = _jb.get_lib()
        if lib is not None and all(hasattr(lib, s) for s in ("angelo_jupiter_jit_compile", "angelo_jupiter_jit_eval", "angelo_jupiter_jit_release")):
            n_ins = len(ssa["instrs"])
            arr = (_jb.SsaInstrC * n_ins)(*(_jb.SsaInstrC(op, dst, a, b, c, float(imm)) for op, dst, a, b, c, imm in ssa["instrs"]))
            b_used, c_hit = ctypes.c_int32(0), ctypes.c_int32(0)
            rx, ry, rz = ssa["out_regs"]
            handle = int(lib.angelo_jupiter_jit_compile(arr, n_ins, rx, ry, rz, _jb._bcode(backend), ctypes.byref(b_used), ctypes.byref(c_hit)))
            if handle > 0:
                bname = _jb.BACKEND_NAMES.get(int(b_used.value), "CPU")
                perf_flags.record_trace("jupiter_geom_jit_compile", (time.perf_counter() - t0) * 1000.0, extra={"instrs": n_ins, "fma": ssa["fma_fused"], "cache_hit": bool(c_hit.value), "backend": bname}, environ=environ)
                return CompiledGeomKernel(ssa, handle=handle, backend=bname, cache_hit=bool(c_hit.value), lib=lib)
    with _CACHE_LOCK:
        hit = ssa["ir_hash"] in _PY_KERNEL_CACHE
        if hit: _PY_CACHE_HITS += 1
        else: _PY_KERNEL_CACHE[ssa["ir_hash"]] = ssa
    bname = "NUMPY" if _np is not None else "PYTHON"
    perf_flags.record_trace("jupiter_geom_jit_compile", (time.perf_counter() - t0) * 1000.0, extra={"instrs": ssa["num_instrs"], "fma": ssa["fma_fused"], "cache_hit": hit, "backend": bname}, environ=environ)
    return CompiledGeomKernel(ssa, handle=0, backend=bname, cache_hit=hit)


def clear_jit_cache():
    """Clear the Python-fallback JIT cache (useful in deterministic tests)."""
    global _PY_CACHE_HITS
    with _CACHE_LOCK:
        _PY_KERNEL_CACHE.clear(); _PY_CACHE_HITS = 0


def _grid_quad_faces(nu_i, nv_i):
    if _np is not None:
        base = (_np.arange(nv_i - 1, dtype=_np.int32)[:, None] * nu_i + _np.arange(nu_i - 1, dtype=_np.int32)[None, :]).ravel()
        return _np.column_stack((base, base + 1, base + nu_i + 1, base + nu_i)).tolist()
    return [[iv * nu_i + iu, iv * nu_i + iu + 1, (iv + 1) * nu_i + iu + 1, (iv + 1) * nu_i + iu] for iv in range(nv_i - 1) for iu in range(nu_i - 1)]


def jit_parametric_surface(x_expr, y_expr, z_expr, *, nu=64, nv=64, u_range=(0.0, 6.283185), v_range=(0.0, 3.141593), backend="AUTO", environ=None):
    """Compile and evaluate a parametric surface ``(x, y, z)(u, v)`` into an APVM-ready quad mesh."""
    _require_enabled(environ=environ)
    t0 = time.perf_counter()
    nu_i, nv_i = int(nu), int(nv)
    with compile_geom_kernel(x_expr, y_expr, z_expr, backend=backend, environ=environ) as kernel:
        verts = kernel.eval_grid(nu_i, nv_i, float(u_range[0]), float(u_range[1]), float(v_range[0]), float(v_range[1]), environ=environ)
        faces = _grid_quad_faces(nu_i, nv_i)
        ms = (time.perf_counter() - t0) * 1000.0
        perf_flags.record_trace("jupiter_geom_jit_surface", ms, extra={"verts": len(verts), "faces": len(faces), "instrs": kernel.num_ssa_instrs, "fma": kernel.fma_fused, "cache_hit": kernel.cache_hit, "backend": kernel.backend}, environ=environ)
        return {"verts": verts, "faces": faces, "backend": kernel.last_eval_backend, "eval_backend": kernel.last_eval_backend, "cache_hit": kernel.cache_hit, "num_ssa_instrs": kernel.num_ssa_instrs, "fma_fused": kernel.fma_fused, "elapsed_ms": ms}
