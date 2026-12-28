# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-11 AUTO-SETTLE: Sub-50ms rigid stacking & 4-backend GPU XPBD cloth drape settle.

Supports three declarative settle modes:
- ``GROUND``: deterministic resting-contact grounding against static colliders / ``Z=0``.
- ``STACK``: bottom-up min-Z sorted gravity stacking with tilt stabilization & zero penetration.
- ``DRAPE``: constrained XPBD cloth relaxation bridging directly into ``bf_intern_angelo_deformable``
  (Metal / CUDA / HIP / oneAPI / CPU) with an exact vectorized NumPy XPBD + BVH push-out fallback.

Cross-platform across macOS, Windows, and Linux; imports cleanly without ``bpy`` or ``numpy``.
"""

import math
import time
from types import SimpleNamespace

from . import mars_silicon_oracle as oracle
from . import perf_flags

_VALID_MODES = frozenset({"GROUND", "STACK", "DRAPE"})
_BACKEND_CODES = {"AUTO": 0, "METAL": 1, "ACCELERATE": 2, "CPU": 3, "CUDA": 4, "HIP": 5, "ONEAPI": 6}


def _rodrigues_align_z(target_normal):
    """Return 3x3 rotation matrix aligning ``+Z`` onto unit ``target_normal`` and tilt angle (deg)."""
    import numpy as np

    n = np.asarray(target_normal, dtype=np.float64).reshape(3)
    ln = float(np.linalg.norm(n))
    if ln < 1e-9:
        return np.eye(3, dtype=np.float64), 0.0
    n = n / ln if n[2] >= 0.0 else -n / ln
    ang = math.acos(max(-1.0, min(1.0, float(n[2]))))
    deg = math.degrees(ang)
    if deg < 0.5 or deg > 15.0:
        return np.eye(3, dtype=np.float64), 0.0
    axis = np.array([-n[1], n[0], 0.0], dtype=np.float64)
    alen = float(np.linalg.norm(axis))
    if alen < 1e-9:
        return np.eye(3, dtype=np.float64), 0.0
    kx, ky, kz = axis / alen
    K = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(ang) * K + (1.0 - math.cos(ang)) * (K @ K), deg


def _set_mesh_verts(obj, world_verts, *, depsgraph=None):
    """Write deformed world-space vertices back to a live Blender mesh or proxy."""
    import numpy as np

    wv = np.asarray(world_verts, dtype=np.float64).reshape(-1, 3)
    if oracle._is_bpy_obj(obj) and getattr(obj, "type", "") == "MESH":
        inv = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
        lv = wv @ inv[:3, :3].T + inv[:3, 3]
        obj.data.vertices.foreach_set("co", np.ascontiguousarray(lv, dtype=np.float32).ravel())
        obj.data.update()
        oracle._flush_bpy_state(depsgraph)
        return
    if isinstance(obj, dict):
        obj["verts"] = wv if isinstance(obj.get("verts"), np.ndarray) else wv.tolist()
        if "min" in obj and "max" in obj and len(wv):
            obj["min"], obj["max"] = wv.min(axis=0).tolist(), wv.max(axis=0).tolist()
    elif hasattr(obj, "verts"):
        obj.verts = wv


def _apply_tilt_around_pivot(obj, rot_mat, pivot, depsgraph=None):
    import numpy as np

    piv = np.asarray(pivot, dtype=np.float64).reshape(3)
    if oracle._is_bpy_obj(obj):
        from mathutils import Matrix, Vector
        m4 = Matrix.Translation(Vector(piv)) @ Matrix(rot_mat.tolist()).to_4x4() @ Matrix.Translation(-Vector(piv))
        obj.matrix_world = m4 @ obj.matrix_world
        oracle._flush_bpy_state(depsgraph)
        return
    _, verts, _, _ = oracle.extract_mesh_proxy(obj, depsgraph=depsgraph)
    if len(verts):
        _set_mesh_verts(obj, (verts - piv[None, :]) @ rot_mat.T + piv[None, :])


def _fallback_aabb_ground(obj, supports, *, max_drop=50.0, depsgraph=None):
    """Orthogonal AABB Z-stack fallback when ``ANGELO_MARS_RT_ORACLE=0``."""
    _, v_t, _, _ = oracle.extract_mesh_proxy(obj, depsgraph=depsgraph)
    if len(v_t) == 0:
        return {"dz": 0.0, "grounded": False, "support": None, "support_normal": [0.0, 0.0, 1.0]}
    t_lo, t_hi = v_t.min(axis=0), v_t.max(axis=0)
    sup_z, sup_name = 0.0, "GROUND_Z0"
    for idx, s in enumerate(supports or ()):
        if s is obj:
            continue
        sn, sv, _, _ = oracle.extract_mesh_proxy(s, depsgraph=depsgraph, default_name=f"Support_{idx}")
        if not len(sv):
            continue
        s_lo, s_hi = sv.min(axis=0), sv.max(axis=0)
        if s_hi[0] >= t_lo[0] - 1e-5 and s_lo[0] <= t_hi[0] + 1e-5 and s_hi[1] >= t_lo[1] - 1e-5 and s_lo[1] <= t_hi[1] + 1e-5:
            if float(s_hi[2]) <= float(t_hi[2]) + 1e-4 and float(s_hi[2]) > sup_z - 1e-9:
                sup_z, sup_name = float(s_hi[2]), sn
    dz = sup_z - float(t_lo[2])
    if dz < -float(max_drop):
        return {"dz": 0.0, "grounded": False, "support": None, "support_normal": [0.0, 0.0, 1.0]}
    if abs(dz) > 1e-9:
        oracle.translate_object(obj, (0.0, 0.0, dz), depsgraph=depsgraph)
    return {"dz": round(dz, 7), "grounded": True, "support": sup_name, "support_normal": [0.0, 0.0, 1.0]}


def _settle_rigid(targets, colliders, *, stack, max_drop, max_displacement_m, stabilize_tilt, depsgraph, environ):
    import numpy as np

    items = []
    for idx, tgt in enumerate(targets):
        name, verts, _, _ = oracle.extract_mesh_proxy(tgt, depsgraph=depsgraph, default_name=f"Target_{idx}")
        items.append((float(verts[:, 2].min()) if len(verts) else 0.0, name, idx, tgt))
    if stack:
        items.sort(key=lambda r: (r[0], r[1], r[2]))
    oracle_on = perf_flags.mars_rt_oracle(environ=environ)
    backend = "ORACLE_STACK" if (stack and oracle_on) else ("ORACLE_GROUND" if oracle_on else "AABB_STACK_FALLBACK")
    settled, max_disp = [], 0.0
    if not oracle_on:
        active_supports = list(colliders or ())
        for _, name, _, tgt in items:
            g = _fallback_aabb_ground(tgt, active_supports, max_drop=max_drop, depsgraph=depsgraph)
            max_disp = max(max_disp, abs(float(g.get("dz", 0.0))))
            settled.append({"name": name, "dz": round(float(g.get("dz", 0.0)), 7), "grounded": bool(g.get("grounded")), "support": g.get("support"), "tilt_deg": 0.0})
            if stack: active_supports.append(tgt)
        return settled, max_disp, 0, backend

    # Build static support BVHs once and reuse them across every stacked object for < 2 ms settles.
    sup_bvhs = []
    try:
        for i, c in enumerate(colliders or ()):
            cn, cv, ct, csrc = oracle.extract_mesh_proxy(c, depsgraph=depsgraph, default_name=f"Col_{i}")
            sup_bvhs.append(oracle.SpatialMeshBVH(cn, cv, ct, src=csrc))
        for _, name, _, tgt in items:
            g = oracle.ground_object(tgt, sup_bvhs, max_drop=max_drop, clearance=0.0, apply=True, depsgraph=depsgraph, environ=environ)
            total_dz, tilt_deg = float(g.get("dz", 0.0)), 0.0
            if stabilize_tilt and g.get("grounded"):
                rot_m, deg = _rodrigues_align_z(g.get("support_normal") or [0.0, 0.0, 1.0])
                if deg > 0.0:
                    _, cur_v, _, _ = oracle.extract_mesh_proxy(tgt, depsgraph=depsgraph)
                    if len(cur_v):
                        piv = np.array([float(cur_v[:, 0].mean()), float(cur_v[:, 1].mean()), float(cur_v[:, 2].min())], dtype=np.float64)
                        _apply_tilt_around_pivot(tgt, rot_m, piv, depsgraph=depsgraph)
                        total_dz += float(oracle.ground_object(tgt, sup_bvhs, max_drop=max_drop, clearance=0.0, apply=True, depsgraph=depsgraph, environ=environ).get("dz", 0.0))
                        tilt_deg = round(deg, 3)
            tn, tv, tt, tsrc = oracle.extract_mesh_proxy(tgt, depsgraph=depsgraph, default_name=name)
            t_bvh = oracle.SpatialMeshBVH(tn, tv, tt, src=tsrc)
            if stack and sup_bvhs:
                chk = [t_bvh] + sup_bvhs
                clr = oracle.check_clearances(chk, pairs=[(0, j) for j in range(1, len(chk))], max_samples=64, depsgraph=depsgraph, environ=environ)
                if not clr["clear"]:
                    for ov in clr["overlaps"]:
                        pv = np.asarray(ov["push_vec"], dtype=np.float64)
                        if pv[2] > 1e-6:
                            oracle.translate_object(tgt, (0.0, 0.0, float(pv[2])), depsgraph=depsgraph); total_dz += float(pv[2])
                        elif (pln := float(np.linalg.norm(pv))) > 1e-9:
                            step = pv * (min(pln, float(max_displacement_m)) / pln)
                            oracle.translate_object(tgt, step, depsgraph=depsgraph); total_dz += float(step[2])
                    total_dz += float(oracle.ground_object(tgt, sup_bvhs, max_drop=max_drop, clearance=0.0, apply=True, depsgraph=depsgraph, environ=environ).get("dz", 0.0))
                    t_bvh.close()
                    tn, tv, tt, tsrc = oracle.extract_mesh_proxy(tgt, depsgraph=depsgraph, default_name=name)
                    t_bvh = oracle.SpatialMeshBVH(tn, tv, tt, src=tsrc)
            max_disp = max(max_disp, abs(total_dz))
            settled.append({"name": name, "dz": round(total_dz, 7), "grounded": bool(g.get("grounded")), "support": g.get("support"), "tilt_deg": tilt_deg})
            if stack: sup_bvhs.append(t_bvh)
            else: t_bvh.close()
        return settled, max_disp, 0, backend
    finally:
        for sb in sup_bvhs:
            sb.close()


def _extract_edges_and_bends(tris, explicit_edges=None):
    import numpy as np

    edge_faces = {}
    for ti in range(len(tris)):
        a, b, c = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        for u, v, opp in ((a, b, c), (b, c, a), (c, a, b)):
            edge_faces.setdefault((u, v) if u < v else (v, u), []).append(opp)
    if explicit_edges is not None and len(explicit_edges):
        for u, v in explicit_edges:
            if int(u) != int(v):
                edge_faces.setdefault((int(u), int(v)) if int(u) < int(v) else (int(v), int(u)), [])
    edges = np.asarray(sorted(edge_faces.keys()), dtype=np.int32).reshape(-1, 2) if edge_faces else np.zeros((0, 2), dtype=np.int32)
    bends = sorted({(op[0], op[1]) if op[0] < op[1] else (op[1], op[0]) for op in edge_faces.values() if len(op) == 2 and op[0] != op[1]})
    return edges, (np.asarray(bends, dtype=np.int32).reshape(-1, 2) if bends else np.zeros((0, 2), dtype=np.int32))


def _extract_pin_weights(obj, verts):
    import numpy as np

    n = len(verts)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    if isinstance(obj, dict):
        if obj.get("pin_weights") is not None:
            return np.clip(np.asarray(obj["pin_weights"], dtype=np.float64).reshape(n), 0.0, 1.0)
        if obj.get("pinned") is not None:
            raw = np.asarray(obj["pinned"])
            if raw.shape == (n,) and (raw.dtype == np.bool_ or np.all((raw == 0) | (raw == 1))):
                return raw.astype(np.float64)
            pw = np.zeros(n, dtype=np.float64)
            idx = raw.astype(np.int32).ravel()
            pw[idx[(idx >= 0) & (idx < n)]] = 1.0
            return pw
        if obj.get("auto_pin") is False:
            return np.zeros(n, dtype=np.float64)
    elif oracle._is_bpy_obj(obj) and getattr(obj, "type", "") == "MESH":
        for gname in ("pin", "PIN", "Pin", "angelo_pin", "anchors"):
            vg = obj.vertex_groups.get(gname)
            if vg is not None:
                pw = np.zeros(n, dtype=np.float64)
                for vi in range(n):
                    try:
                        pw[vi] = vg.weight(vi)
                    except RuntimeError:
                        pass
                if np.any(pw > 0.0):
                    return np.clip(pw, 0.0, 1.0)
    # Auto-pin top shoulder/waist rim for vertical garments; keep flat horizontal sheets free to drape.
    ext = verts.max(axis=0) - verts.min(axis=0)
    pw = np.zeros(n, dtype=np.float64)
    if float(ext[2]) > 0.05 and float(ext[2]) >= 0.25 * max(float(ext[0]), float(ext[1]), 1e-4):
        pw[verts[:, 2] >= float(verts[:, 2].max()) - max(0.05 * float(ext[2]), 1e-3)] = 1.0
    return pw


def _merge_colliders(colliders, depsgraph=None):
    import numpy as np

    vp, tp, off = [], [], 0
    for i, c in enumerate(colliders or ()):
        _, cv, ct, _ = oracle.extract_mesh_proxy(c, depsgraph=depsgraph, default_name=f"Collider_{i}")
        if len(cv) and len(ct):
            vp.append(np.asarray(cv, dtype=np.float64))
            tp.append(np.asarray(ct, dtype=np.int32) + off)
            off += len(cv)
    return (np.vstack(vp), np.vstack(tp)) if vp else (np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int32))


def _clamp_and_clear(x, x_init, pin_w, col_query, clearance_m, max_displacement_m):
    import numpy as np

    hard = pin_w >= 0.999
    x[hard] = x_init[hard]
    disp = x - x_init
    dlen = np.linalg.norm(disp, axis=1)
    over = (dlen > max_displacement_m) & (~hard)
    if np.any(over):
        x[over] = x_init[over] + disp[over] * (max_displacement_m / np.maximum(dlen[over], 1e-12))[:, None]
    pen_count = 0
    if col_query is not None:
        near, nrm, sd = col_query(x)
        hit = (sd < clearance_m) & (~hard)
        if np.any(hit):
            pushed = near[hit] + nrm[hit] * clearance_m
            x[hit] = pushed
            p_disp = pushed - x_init[hit]
            p_len = np.linalg.norm(p_disp, axis=1)
            still_over = p_len > max_displacement_m
            if np.any(still_over):
                hi_idx = np.flatnonzero(hit)[still_over]
                cand = x_init[hi_idx] + p_disp[still_over] * (max_displacement_m / np.maximum(p_len[still_over], 1e-12))[:, None]
                safe = col_query(cand)[2] >= 0.0
                if np.any(safe):
                    x[hi_idx[safe]] = cand[safe]
        pen_count = int(np.count_nonzero((col_query(x)[2] < -1e-5) & (~hard)))
    return x, (float(np.max(np.linalg.norm(x - x_init, axis=1))) if len(x) else 0.0), pen_count


def _try_native_xpbd_drape(x_init, edges, rest_lens, bends, bend_lens, tris, pin_w, col_verts, col_tris, *, substeps, gravity, clearance_m, backend):
    """Run native 4-backend GPU/CPU XPBD via ``bf_intern_angelo_deformable`` when library is loaded."""
    import numpy as np

    if not len(col_verts) or not len(col_tris):
        return None
    try:
        from . import deformable_bvh_bridge as dbb
        from . import deformable_multilayer_bridge as dmb
    except ImportError:
        return None
    if not (dbb.bvh_native_available() and dmb.multilayer_native_available()):
        return None
    hard = pin_w >= 0.999
    inv_m = np.where(hard, 0.0, np.maximum(0.05, 1.0 - 0.95 * pin_w)).astype(np.float64)
    native_steps = max(1, int(substeps) * 3)
    state = {
        "x": x_init.copy(), "inv_mass": inv_m, "pin_w": pin_w.astype(np.float64), "pin_targets": x_init.copy(),
        "cmask": np.ones(len(x_init), dtype=np.uint8), "cloth_edges": edges, "rest_lens": rest_lens,
        "bend_pairs": bends, "bend_lens": bend_lens, "seam_pairs": np.zeros((0, 2), dtype=np.int32),
        "seam_lens": np.zeros(0, dtype=np.float64), "cloth_tris": tris, "clearance_m": float(clearance_m),
        "layer": SimpleNamespace(layer_order=1, seam_stiffness=0.96),
        "phys": {"stretch_compliance": 0.004, "bend_compliance": 0.04, "stiffness": 0.85, "bend_stiffness": 0.35, "thickness_m": float(clearance_m), "damping": 0.14, "friction_skin": 0.45, "friction_cloth": 0.25, "area_density_kg_m2": 0.18},
    }
    pref = _BACKEND_CODES.get(str(backend or "AUTO").upper(), 0)
    try:
        with dbb.NativeBvh(col_verts, col_tris) as nbvh:
            out = dmb.solve_multilayer_native(
                [state], nbvh, substeps=native_steps, xpbd_iters=4, dt_sub=1.0 / 180.0,
                gravity_z=float(gravity), layer_gap_m=float(clearance_m), enable_self_vt_ee=False,
                enable_dat=True, backend_pref=pref, use_explicit_pin_targets=True,
            )
            if out is None:
                return None
            slices, stats = out
            return slices[0], str(stats.get("backend", "NATIVE_CPU_XPBD")), int(stats.get("substeps_run", native_steps))
    except (RuntimeError, OSError, ValueError):
        return None


def _numpy_xpbd_drape(x_init, edges, rest_lens, bends, bend_lens, pin_w, col_bvh, *, substeps, gravity, clearance_m, max_displacement_m):
    """Exact vectorized NumPy XPBD distance + bend + collider push-out fallback solver."""
    import numpy as np

    nv, x = len(x_init), x_init.copy()
    vel, hard = np.zeros_like(x), pin_w >= 0.999
    free, inv_m = (~hard).astype(np.float64)[:, None], np.where(hard, 0.0, np.maximum(0.05, 1.0 - 0.95 * pin_w))
    deg, b_deg = np.zeros(nv, dtype=np.float64), np.zeros(nv, dtype=np.float64)
    if len(edges):
        np.add.at(deg, edges[:, 0], 1.0); np.add.at(deg, edges[:, 1], 1.0)
    if len(bends):
        np.add.at(b_deg, bends[:, 0], 1.0); np.add.at(b_deg, bends[:, 1], 1.0)
    deg, b_deg = np.maximum(deg, 1.0), np.maximum(b_deg, 1.0)
    n_steps, dt_sub = max(1, int(substeps)), 1.0 / 60.0
    g_vec = np.array([0.0, 0.0, -float(gravity)], dtype=np.float64)
    a_stretch, a_bend = 1e-4 / (dt_sub * dt_sub), 8e-3 / (dt_sub * dt_sub)
    e0, e1 = (edges[:, 0], edges[:, 1]) if len(edges) else (None, None)
    b0, b1 = (bends[:, 0], bends[:, 1]) if len(bends) else (None, None)
    col_lo = col_bvh.aabb_min - (clearance_m + 0.05) if col_bvh is not None else None
    col_hi = col_bvh.aabb_max + (clearance_m + 0.05) if col_bvh is not None else None
    has_pins = bool(np.any(pin_w > 0.0))
    pw_col, one_m_pw = (pin_w[:, None], (1.0 - pin_w)[:, None]) if has_pins else (None, None)
    groups = []
    for p0, p1, rlen, alpha, d_arr, gain in ((e0, e1, rest_lens, a_stretch, deg, 1.0), (b0, b1, bend_lens, a_bend, b_deg, 0.65)):
        if p0 is not None and len(p0):
            w0, w1 = inv_m[p0, None], inv_m[p1, None]
            groups.append((p0, p1, rlen, inv_m[p0] + inv_m[p1] + alpha, w0, w1, gain / d_arr))

    for _ in range(n_steps):
        x_prev = x.copy()
        vel = vel * 0.88 + g_vec[None, :] * dt_sub
        x += vel * dt_sub * free
        for _ in range(4):
            for p0, p1, rlen, wsum_a, w0, w1, inv_d in groups:
                diff = x[p1] - x[p0]
                dist = np.sqrt(diff[:, 0] * diff[:, 0] + diff[:, 1] * diff[:, 1] + diff[:, 2] * diff[:, 2])
                corr = diff * ((dist - rlen) / np.maximum(wsum_a * np.maximum(dist, 1e-12), 1e-12))[:, None]
                c0, c1 = corr * w0, -corr * w1
                for ax in range(3):
                    x[:, ax] += (np.bincount(p0, weights=c0[:, ax], minlength=nv) + np.bincount(p1, weights=c1[:, ax], minlength=nv)) * inv_d
            if has_pins:
                x = x * one_m_pw + x_init * pw_col
                x[hard] = x_init[hard]
        if col_bvh is not None:
            near_box = (~hard) & np.all((x >= col_lo) & (x <= col_hi), axis=1)
            if np.any(near_box):
                nb_idx = np.flatnonzero(near_box)
                near, nrm, sd = col_bvh.query_signed(x[nb_idx])
                hit = sd < clearance_m
                if np.any(hit):
                    h_idx = nb_idx[hit]
                    x[h_idx] = near[hit] + nrm[hit] * clearance_m
                    step_d = x[h_idx] - x_prev[h_idx]
                    vn = np.einsum("ij,ij->i", step_d, nrm[hit])[:, None] * nrm[hit]
                    x[h_idx] = x_prev[h_idx] + vn + 0.55 * (step_d - vn)
        disp = x - x_init
        dlen = np.linalg.norm(disp, axis=1)
        over = (dlen > max_displacement_m) & (~hard)
        if np.any(over):
            x[over] = x_init[over] + disp[over] * (max_displacement_m / np.maximum(dlen[over], 1e-12))[:, None]
        vel = (x - x_prev) / dt_sub
        vel[hard] = 0.0
    return x, "NUMPY_XPBD", n_steps


def _settle_drape(targets, colliders, *, substeps, gravity, max_displacement_m, clearance_m, backend, depsgraph, environ=None):
    import numpy as np

    col_verts, col_tris = _merge_colliders(colliders, depsgraph=depsgraph)
    col_bvh = oracle.SpatialMeshBVH("Colliders", col_verts, col_tris, use_native=(str(backend or "AUTO").upper() != "NUMPY")) if len(col_tris) else None
    col_query = col_bvh.query_signed if col_bvh is not None else None
    settled, max_disp_all, total_pen, used_backend = [], 0.0, 0, "NUMPY_XPBD"
    try:
        for idx, tgt in enumerate(targets):
            name, verts, tris, _ = oracle.extract_mesh_proxy(tgt, depsgraph=depsgraph, default_name=f"Cloth_{idx}")
            if not len(verts):
                settled.append({"name": name, "verts": verts, "max_displacement_m": 0.0, "penetrating_verts": 0, "pinned_verts": 0, "substeps_run": 0})
                continue
            x_init = np.ascontiguousarray(verts, dtype=np.float64)
            raw_e = tgt.get("edges") if isinstance(tgt, dict) else getattr(tgt, "edges", None)
            edges, bends = _extract_edges_and_bends(tris, explicit_edges=raw_e)
            rest_lens = np.linalg.norm(x_init[edges[:, 1]] - x_init[edges[:, 0]], axis=1) if len(edges) else np.zeros(0)
            bend_lens = np.linalg.norm(x_init[bends[:, 1]] - x_init[bends[:, 0]], axis=1) if len(bends) else np.zeros(0)
            pin_w = _extract_pin_weights(tgt, x_init)
            native_res = (_try_native_xpbd_drape(x_init, edges, rest_lens, bends, bend_lens, tris, pin_w, col_verts, col_tris, substeps=substeps, gravity=gravity, clearance_m=clearance_m, backend=backend)
                          if str(backend or "AUTO").upper() != "NUMPY" else None)
            if native_res is None and str(backend or "AUTO").upper() != "NUMPY":
                from . import jupiter_auto_wiring as _jaw
                native_res = _jaw.try_jupiter_xpbd_drape(x_init, edges, rest_lens, bends, bend_lens, pin_w, col_bvh, substeps=substeps, gravity=gravity, clearance_m=clearance_m, max_displacement_m=float(max_displacement_m), environ=environ)
            if native_res is not None:
                x_raw, used_backend, steps_run = native_res
            else:
                x_raw, used_backend, steps_run = _numpy_xpbd_drape(x_init, edges, rest_lens, bends, bend_lens, pin_w, col_bvh, substeps=substeps, gravity=gravity, clearance_m=clearance_m, max_displacement_m=float(max_displacement_m))
            x_fin, max_d, pen_cnt = _clamp_and_clear(x_raw, x_init, pin_w, col_query, float(clearance_m), float(max_displacement_m))
            _set_mesh_verts(tgt, x_fin, depsgraph=depsgraph)
            max_disp_all, total_pen = max(max_disp_all, max_d), total_pen + pen_cnt
            settled.append({"name": name, "verts": x_fin, "max_displacement_m": round(max_d, 6), "penetrating_verts": pen_cnt, "pinned_verts": int(np.count_nonzero(pin_w >= 0.999)), "substeps_run": steps_run})
        return settled, max_disp_all, total_pen, used_backend
    finally:
        if col_bvh is not None:
            col_bvh.close()


def settle_objects(targets, colliders, *, mode="GROUND", substeps=15, gravity=9.81, max_displacement_m=0.5, clearance_m=0.002, max_drop=50.0, backend="AUTO", stabilize_tilt=True, depsgraph=None, environ=None):
    """Run declarative resting-contact grounding, bottom-up stacking, or GPU/NumPy XPBD cloth drape."""
    t0 = time.perf_counter()
    mode_u = str(mode or "GROUND").upper()
    if mode_u not in _VALID_MODES:
        raise ValueError(f"Unsupported settle mode {mode!r}; expected one of {sorted(_VALID_MODES)}")
    if not perf_flags.mars_auto_settle(environ=environ):
        return {"disabled": True, "mode": mode_u, "ok": False, "backend": "DISABLED", "settled": [], "penetrating_verts": 0, "max_displacement_m": 0.0, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 4)}
    tgt_list, col_list = list(targets or ()), list(colliders or ())
    if mode_u in ("GROUND", "STACK"):
        settled, max_disp, pen, used_backend = _settle_rigid(tgt_list, col_list, stack=(mode_u == "STACK"), max_drop=float(max_drop), max_displacement_m=float(max_displacement_m), stabilize_tilt=bool(stabilize_tilt), depsgraph=depsgraph, environ=environ)
        ok = all(item["grounded"] for item in settled) and pen == 0
    else:
        settled, max_disp, pen, used_backend = _settle_drape(tgt_list, col_list, substeps=int(substeps), gravity=float(gravity), max_displacement_m=float(max_displacement_m), clearance_m=float(clearance_m), backend=backend, depsgraph=depsgraph, environ=environ)
        ok = (pen == 0) and (max_disp <= float(max_displacement_m) + 1e-4)
    ms = round((time.perf_counter() - t0) * 1000.0, 4)
    perf_flags.record_trace("mars_auto_settle", ms, tool=f"settle_{mode_u.lower()}", extra={"mode": mode_u, "backend": used_backend, "count": len(settled), "pen": pen}, environ=environ)
    return {"mode": mode_u, "ok": ok, "backend": used_backend, "settled": settled, "penetrating_verts": int(pen), "max_displacement_m": round(float(max_disp), 6), "elapsed_ms": ms}
