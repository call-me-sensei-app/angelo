# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform automatic wiring adapters for JUPITER-01..10 (NO_NUMPY_OK; zero bpy).

Connects flag-gated Jupitershot silicon engines seamlessly into existing Angelo v4.0.0
pipelines so agents automatically receive latency, cost, and quality wins without
explicit Jupiter calls, while ``ANGELO_JUPITER_*=0`` reverts cleanly to baseline.
"""

import ast, copy, ctypes, time

from . import perf_flags

try:
    import numpy as _np
except ImportError:  # pragma: no cover - NO_NUMPY_OK host import
    _np = None

_RPN_TO_JIT_FN = {"noise": "noise2d", "value_noise2d": "noise2d", "fbm": "fbm2d"}
_JIT_OK_FN = frozenset({"abs", "sin", "cos", "sqrt", "exp", "log", "floor", "clamp01", "min", "max", "pow", "noise2d", "fbm2d"})
_JIT_WARM_MIN_VERTS = 1024
_JIT_COLD_MIN_VERTS = 16384
_JIT_COMPILED_KEYS = set()


class _HeightfieldExprRewriter(ast.NodeTransformer):
    """Rewrite ``x``, ``y``, and MARS RPN noise aliases into JUPITER-05 fused-SSA AST."""

    def __init__(self, sx=None, sy=None):
        self.sx, self.sy = sx, sy
        self.supported = True

    def visit_Name(self, node):
        if node.id in ("i", "j"):
            self.supported = False
            return node
        if node.id == "x" and self.sx is not None:
            return ast.parse(f"((u - 0.5) * {self.sx!r})", mode="eval").body
        if node.id == "y" and self.sy is not None:
            return ast.parse(f"((v - 0.5) * {self.sy!r})", mode="eval").body
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, (ast.Mod, ast.Pow)):
            # Keep MARS RPN exact parity for modulo and negative-base power edge cases.
            self.supported = False
        return node

    def visit_Call(self, node):
        self.generic_visit(node)
        if not isinstance(node.func, ast.Name):
            self.supported = False
            return node
        mapped = _RPN_TO_JIT_FN.get(node.func.id, node.func.id)
        if mapped not in _JIT_OK_FN or mapped == "pow":
            self.supported = False
            return node
        node.func.id = mapped
        return node


def _rewrite_for_jit(expr_str, *, sx=None, sy=None):
    try:
        tree = ast.parse(str(expr_str).strip(), mode="eval")
    except SyntaxError:
        return None
    rw = _HeightfieldExprRewriter(sx=sx, sy=sy)
    new_tree = rw.visit(tree)
    if not rw.supported:
        return None
    ast.fix_missing_locations(new_tree)
    try:
        return ast.unparse(new_tree)
    except Exception:
        return None


def try_jit_surface_mesh(x_expr, y_expr, z_expr, nu, nv, u0, u1, v0, v1, *, heightfield_size=None, environ=None):
    """Auto-route large or already-warm ``parametric_mesh`` / ``heightfield_mesh`` grids to JUPITER-05 Metal/NVRTC JIT."""
    if not perf_flags.jupiter_geom_jit(environ=environ):
        return None
    n_verts = int(nu) * int(nv)
    if n_verts < _JIT_WARM_MIN_VERTS:
        return None
    try:
        from . import jupiter_geom_jit as _jgj, jupiter_silicon_bridge as _jb
    except ImportError:
        return None
    lib = _jb.get_lib()
    if not all(hasattr(lib, s) for s in ("angelo_jupiter_jit_compile", "angelo_jupiter_jit_eval", "angelo_jupiter_jit_release")):
        return None
    if heightfield_size is not None:
        sx, sy = float(heightfield_size[0]), float(heightfield_size[1])
        zx = f"((u - 0.5) * {sx!r})"
        zy = f"((v - 0.5) * {sy!r})"
        zz = _rewrite_for_jit(z_expr, sx=sx, sy=sy)
        if zz is None:
            return None
    else:
        zx = _rewrite_for_jit(x_expr)
        zy = _rewrite_for_jit(y_expr)
        zz = _rewrite_for_jit(z_expr)
        if zx is None or zy is None or zz is None:
            return None
    jit_key = (zx, zy, zz)
    # Avoid cold Metal/NVRTC shader-compile latency on small one-shot grids (<16K verts) where pre-compiled MARS RPN is <3ms.
    if n_verts < _JIT_COLD_MIN_VERTS and jit_key not in _JIT_COMPILED_KEYS:
        return None
    try:
        res = _jgj.jit_parametric_surface(
            zx, zy, zz, nu=int(nu), nv=int(nv),
            u_range=(float(u0), float(u1)), v_range=(float(v0), float(v1)),
            backend="AUTO", environ=environ,
        )
    except Exception:
        return None
    bname = str(res.get("eval_backend") or res.get("backend") or "")
    if bname not in ("METAL", "CUDA", "CPU"):
        return None
    _JIT_COMPILED_KEYS.add(jit_key)
    return res["verts"], res["faces"], f"JUPITER_JIT_{bname}"


def try_jupiter_xpbd_drape(
    x_init, edges, rest_lens, bends, bend_lens, pin_w, col_bvh,
    *, substeps, gravity, clearance_m, max_displacement_m, environ=None,
):
    """Auto-accelerate ``mars_auto_settle`` DRAPE via JUPITER-07 native C++17/GPU XPBD silicon."""
    if _np is None or not perf_flags.jupiter_diff_xpbd(environ=environ):
        return None
    try:
        from . import jupiter_silicon_bridge as _jb
    except ImportError:
        return None
    lib = _jb.get_lib()
    if lib is None or not hasattr(lib, "angelo_jupiter_diff_xpbd_step_adjoint"):
        return None

    x_arr = _np.asarray(x_init, dtype=_np.float64)
    pw_arr = _np.asarray(pin_w, dtype=_np.float64).reshape(-1)
    if x_arr.ndim != 2 or x_arr.shape[1] != 3 or x_arr.shape[0] == 0 or pw_arr.shape[0] != x_arr.shape[0] or not _np.isfinite(x_arr).all():
        return None
    nv = int(x_arr.shape[0])
    e_parts, rl_parts = [], []
    for e_arr, rl_arr in ((edges, rest_lens), (bends, bend_lens)):
        if len(e_arr):
            ea, rla = _np.asarray(e_arr, dtype=_np.int64), _np.asarray(rl_arr, dtype=_np.float64).reshape(-1)
            if ea.ndim != 2 or ea.shape[1] != 2 or ea.shape[0] != rla.shape[0] or int(ea.min()) < 0 or int(ea.max()) >= nv or not _np.isfinite(rla).all():
                return None
            e_parts.append(ea); rl_parts.append(rla)
    all_e = _np.vstack(e_parts) if e_parts else _np.zeros((0, 2), dtype=_np.int64)
    all_rl = _np.concatenate(rl_parts) if rl_parts else _np.zeros(0, dtype=_np.float64)
    ne = int(len(all_e))
    hard = pw_arr >= 0.999
    inv_m = _np.where(hard, 0.0, _np.maximum(0.05, 1.0 - 0.95 * pw_arr)).astype(_np.float32)
    c_ed = _np.ascontiguousarray(all_e if ne else _np.zeros((1, 2), dtype=_np.int32), dtype=_np.int32)
    c_rl = _np.ascontiguousarray(_np.maximum(all_rl, 1e-6) if ne else _np.ones(1, dtype=_np.float32), dtype=_np.float32)
    null_f = ctypes.POINTER(ctypes.c_float)()
    f_ptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
    i_ptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_int32))

    n_steps, dt_sub = max(1, int(substeps)), 1.0 / 60.0
    x_init_f64 = x_arr
    x = _np.ascontiguousarray(x_arr, dtype=_np.float32).copy()
    x_out = _np.empty((nv, 3), dtype=_np.float32)
    out_loss, out_gc = ctypes.c_float(0.0), ctypes.c_float(0.0)
    col_lo = col_bvh.aabb_min - (clearance_m + 0.05) if col_bvh is not None else None
    col_hi = col_bvh.aabb_max + (clearance_m + 0.05) if col_bvh is not None else None
    floor_z = -1.0e5 if col_bvh is not None else 0.0
    used_code = 3

    if col_bvh is None:
        rc = lib.angelo_jupiter_diff_xpbd_step_adjoint(
            f_ptr(x), f_ptr(inv_m), nv, i_ptr(c_ed), f_ptr(c_rl), ne,
            1e-4, -float(gravity), float(floor_z), 0.12, float(dt_sub * n_steps),
            n_steps, 4, null_f, null_f, f_ptr(x_out),
            ctypes.byref(out_loss), ctypes.byref(out_gc), null_f, null_f, 0,
        )
        if rc < 0:
            return None
        used_code = rc
        x64 = x_out.astype(_np.float64)
        disp = x64 - x_init_f64
        dlen = _np.linalg.norm(disp, axis=1)
        over = (dlen > max_displacement_m) & (~hard)
        if _np.any(over):
            x64[over] = x_init_f64[over] + disp[over] * (max_displacement_m / _np.maximum(dlen[over], 1e-12))[:, None]
        x64[hard] = x_init_f64[hard]
        return x64, f"JUPITER_XPBD_{_jb.BACKEND_NAMES.get(used_code, 'CPU')}", n_steps
    else:
        for _ in range(n_steps):
            x_prev = x.astype(_np.float64, copy=True)
            rc = lib.angelo_jupiter_diff_xpbd_step_adjoint(
                f_ptr(x), f_ptr(inv_m), nv, i_ptr(c_ed), f_ptr(c_rl), ne,
                1e-4, -float(gravity), float(floor_z), 0.12, float(dt_sub),
                1, 4, null_f, null_f, f_ptr(x_out),
                ctypes.byref(out_loss), ctypes.byref(out_gc), null_f, null_f, 0,
            )
            if rc < 0:
                return None
            used_code = rc
            x64 = x_out.astype(_np.float64)
            near_box = (~hard) & _np.all((x64 >= col_lo) & (x64 <= col_hi), axis=1)
            if _np.any(near_box):
                nb_idx = _np.flatnonzero(near_box)
                near, nrm, sd = col_bvh.query_signed(x64[nb_idx])
                hit = sd < clearance_m
                if _np.any(hit):
                    h_idx = nb_idx[hit]
                    x64[h_idx] = near[hit] + nrm[hit] * clearance_m
                    step_d = x64[h_idx] - x_prev[h_idx]
                    vn = _np.einsum("ij,ij->i", step_d, nrm[hit])[:, None] * nrm[hit]
                    x64[h_idx] = x_prev[h_idx] + vn + 0.55 * (step_d - vn)
            disp = x64 - x_init_f64
            dlen = _np.linalg.norm(disp, axis=1)
            over = (dlen > max_displacement_m) & (~hard)
            if _np.any(over):
                x64[over] = x_init_f64[over] + disp[over] * (max_displacement_m / _np.maximum(dlen[over], 1e-12))[:, None]
            x64[hard] = x_init_f64[hard]
            x = _np.ascontiguousarray(x64, dtype=_np.float32)

    bname = f"JUPITER_XPBD_{_jb.BACKEND_NAMES.get(used_code, 'CPU')}"
    return x.astype(_np.float64), bname, n_steps


def try_adjoint_material_fit(target_rgb_or_image, gbuffer, *, material_hint=None, steps=35, lr=0.07, environ=None):
    """Auto-route ``mars_diff_lookdev.fit_principled_material`` to JUPITER-01 native reverse-mode adjoint when ``gbuffer`` is supplied."""
    if gbuffer is None or not perf_flags.jupiter_photon_adjoint(environ=environ):
        return None
    try:
        from . import jupiter_photon_adjoint as _jpa
    except ImportError:
        return None
    t0 = time.perf_counter()
    try:
        sol = _jpa.solve_adjoint_lookdev(
            gbuffer, target_rgb_or_image,
            optimize_keys=("albedo", "roughness", "metallic", "specular_ior_level"),
            steps=int(steps), lr=float(lr), environ=environ,
        )
    except (_jpa.PhotonAdjointError, ValueError, TypeError):
        return None
    pd = sol["params_dict"]
    alb = pd["albedo"]
    rmse = float(max(sol["final_loss"], 0.0) ** 0.5)
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    params = {
        "Base Color": [round(float(alb[0]), 4), round(float(alb[1]), 4), round(float(alb[2]), 4), 1.0],
        "Roughness": round(float(pd["roughness"]), 4),
        "Metallic": round(float(pd["metallic"]), 4),
        "IOR": 1.48,
        "Specular IOR Level": round(float(pd["specular_ior_level"]), 4),
        "Coat Weight": 0.0,
        "Noise Scale": 12.0,
    }
    return {
        "disabled": False, "params": params, "rmse": round(rmse, 6), "material_hint": material_hint,
        "analysis": {"mode": "jupiter_photon_adjoint", "backend": sol["backend"], "psnr_db": sol["psnr_db"],
                     "improvement_ratio": sol["improvement_ratio"], "apvm_snippet": sol["apvm_snippet"]},
        "elapsed_ms": ms,
    }


def build_apvm_grammar_constraint(environ=None):
    """Return JUPITER-08 llama.cpp APVM-Lite GBNF grammar string when enabled, else None."""
    if not perf_flags.jupiter_grammar_rlvr(environ=environ):
        return None
    try:
        from . import jupiter_grammar_rlvr as _jgr
        return _jgr.AngeloGrammarCompiler(environ=environ).export_gbnf("APVM_LITE")
    except Exception:
        return None


def merge_zone_crdt_ops(zones, *, environ=None):
    """Merge optional ``crdt_ops`` streams across MYCELIUM zones via JUPITER-10 SwarmSceneCRDT."""
    if not perf_flags.jupiter_swarm_crdt(environ=environ):
        return None
    streams = []
    for idx, z in enumerate(zones or ()):
        if isinstance(z, dict) and z.get("crdt_ops"):
            streams.append((str(z.get("name") or f"zone_{idx}"), z["crdt_ops"]))
    if not streams:
        return None
    try:
        from . import jupiter_swarm_crdt as _jsc
    except ImportError:
        return None
    merged = _jsc.SwarmSceneCRDT("mycelium_merger", environ=environ)
    applied = 0
    for _zname, ops in streams:
        applied += merged.merge(ops)
    return {
        "operations": merged.compile_to_apvm_ops(environ=environ),
        "state_hash": merged.state_hash(),
        "acyclic": merged.verify_acyclic(),
        "object_count": len(merged.live_object_ids()),
        "applied_ops": applied,
    }
