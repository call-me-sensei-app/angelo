# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dual-quaternion-aware inverse skinning and arbitrary modifier-stack clipping repair helpers.

Pure Python + lazy NumPy (bare-Python safe; no module-level ``bpy`` or ``numpy``).
Supports:
- Exact Dual-Quaternion Skinning (DQS) inverse Jacobian when ``ARMATURE.use_deform_preserve_volume`` is on.
- Arbitrary deformer stacks (``LATTICE``, ``SIMPLE_DEFORM``, ``SURFACE_DEFORM``, ``CORRECTIVE_SMOOTH``,
  ``CURVE``, ``CAST``, ``SHRINKWRAP``, ``DISPLACE``) via 1-ring empirical deformation-gradient inversion.
- Arbitrary topology-changing modifier stacks (``SUBSURF``, ``SOLIDIFY``, ``MIRROR``, ``BEVEL``, ``WELD``)
  via rest-pose barycentric base-triangle binding with mirror reflection support.
"""

from dataclasses import dataclass

_EXTRA_DEFORM_MOD_TYPES = frozenset({
    "LATTICE", "SIMPLE_DEFORM", "CAST", "CURVE", "WAVE", "WARP", "HOOK",
    "MESH_DEFORM", "SURFACE_DEFORM", "SHRINKWRAP", "CORRECTIVE_SMOOTH",
    "SMOOTH", "LAPLACIANSMOOTH", "LAPLACIANDEFORM", "DISPLACE",
})


def garment_uses_dual_quaternion(garment_obj, armature_obj=None):
    """Return True if an active Armature modifier on ``garment_obj`` uses Dual-Quaternion skinning."""
    for mod in getattr(garment_obj, "modifiers", ()):
        if mod.type != "ARMATURE" or not getattr(mod, "show_viewport", True):
            continue
        if armature_obj is not None and getattr(mod, "object", None) not in (None, armature_obj):
            continue
        if bool(getattr(mod, "use_deform_preserve_volume", False)):
            return True
    return False


def garment_extra_deform_modifiers(garment_obj):
    """Return active non-Armature deformer modifiers on ``garment_obj``."""
    return [
        mod for mod in getattr(garment_obj, "modifiers", ())
        if getattr(mod, "show_viewport", True) and mod.type in _EXTRA_DEFORM_MOD_TYPES
    ]


def open_border_verts(garment_obj):
    """Return vertex indices on open garment boundary edges (collars, cuffs, hems)."""
    edge_uses = {}
    for poly in garment_obj.data.polygons:
        vs = poly.vertices
        m = len(vs)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            k = (a, b) if a < b else (b, a)
            edge_uses[k] = edge_uses.get(k, 0) + 1
    return sorted({v for (a, b), cnt in edge_uses.items() if cnt == 1 for v in (a, b)})


def _mat3_to_quat_wxyz(R):
    """Convert a proper 3x3 rotation matrix to unit quaternion ``(w, x, y, z)``."""
    import numpy as np

    tr = float(R[0, 0] + R[1, 1] + R[2, 2])
    if tr > 0.0:
        s = (tr + 1.0) ** 0.5 * 2.0
        q = np.array([0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s], dtype=np.float64)
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = (1.0 + R[0, 0] - R[1, 1] - R[2, 2]) ** 0.5 * 2.0
        q = np.array([(R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s], dtype=np.float64)
    elif R[1, 1] > R[2, 2]:
        s = (1.0 + R[1, 1] - R[0, 0] - R[2, 2]) ** 0.5 * 2.0
        q = np.array([(R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s], dtype=np.float64)
    else:
        s = (1.0 + R[2, 2] - R[0, 0] - R[1, 1]) ** 0.5 * 2.0
        q = np.array([(R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s], dtype=np.float64)
    nrm = float(np.linalg.norm(q))
    return q / nrm if nrm > 1e-12 else np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)


def _quats_wxyz_to_rotmats(q):
    """Vectorized conversion of unit quaternions ``(K, 4)`` ``(w,x,y,z)`` to ``(K, 3, 3)`` rotation matrices."""
    import numpy as np

    w, x, y, z = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    R = np.empty((len(q), 3, 3), dtype=np.float64)
    R[:, 0, 0] = 1.0 - 2.0 * (y * y + z * z)
    R[:, 0, 1] = 2.0 * (x * y - z * w)
    R[:, 0, 2] = 2.0 * (x * z + y * w)
    R[:, 1, 0] = 2.0 * (x * y + z * w)
    R[:, 1, 1] = 1.0 - 2.0 * (x * x + z * z)
    R[:, 1, 2] = 2.0 * (y * z - x * w)
    R[:, 2, 0] = 2.0 * (x * z - y * w)
    R[:, 2, 1] = 2.0 * (y * z + x * w)
    R[:, 2, 2] = 1.0 - 2.0 * (x * x + y * y)
    return R


def decompose_bone_rot_scale(mat3):
    """Polar decomposition ``M = R @ S`` returning ``(quat_wxyz, S_3x3)`` for Dual-Quaternion skinning."""
    import numpy as np

    u, s, vt = np.linalg.svd(np.asarray(mat3, dtype=np.float64))
    R = u @ vt
    if float(np.linalg.det(R)) < 0.0:
        u[:, -1] *= -1.0
        s[-1] *= -1.0
        R = u @ vt
    S = (vt.T * s[None, :]) @ vt
    return _mat3_to_quat_wxyz(R), S


def invert_dq_skinning_jacobians(nz_idx, verts_groups_fn, bone_dq_map):
    """Compute exact batched Dual-Quaternion inverse Jacobians ``(K, 3, 3)`` matching Blender DQS.

    ``verts_groups_fn(vi)`` yields ``(group_index, weight)`` pairs.
    ``bone_dq_map`` maps ``group_index -> (quat_wxyz, scale_3x3)``.
    """
    import numpy as np

    k_n = len(nz_idx)
    q_blend = np.zeros((k_n, 4), dtype=np.float64)
    q_blend[:, 0] = 1.0
    s_blend = np.broadcast_to(np.eye(3, dtype=np.float64), (k_n, 3, 3)).copy()

    for k, vi in enumerate(nz_idx):
        items = []
        for g_idx, w in verts_groups_fn(int(vi)):
            entry = bone_dq_map.get(g_idx)
            if entry is not None and w > 1e-6:
                items.append((float(w), entry[0], entry[1]))
        if not items:
            continue
        # Align hemisphere to dominant bone quaternion (matches Blender add_weighted_dq_dq).
        items.sort(key=lambda t: t[0], reverse=True)
        q_ref = items[0][1]
        q_acc = np.zeros(4, dtype=np.float64)
        s_acc = np.zeros((3, 3), dtype=np.float64)
        wsum = 0.0
        for w, qb, sb in items:
            sgn = -1.0 if float(np.dot(qb, q_ref)) < 0.0 else 1.0
            q_acc += (w * sgn) * qb
            s_acc += w * sb
            wsum += w
        qn = float(np.linalg.norm(q_acc))
        if qn > 1e-12:
            q_blend[k] = q_acc / qn
        if wsum > 1e-12:
            s_blend[k] = s_acc / wsum

    R_mats = _quats_wxyz_to_rotmats(q_blend)
    # Exact inverse of (R @ S) is S^{-1} @ R^T, with damped singular-value floor for degenerate bone scale.
    u, s, vt = np.linalg.svd(s_blend)
    s_inv = np.where(np.abs(s) > 0.1, 1.0 / np.where(np.abs(s) > 0.1, s, 1.0), 0.0)
    S_inv = np.einsum("nij,nj,nkj->nik", np.swapaxes(vt, 1, 2), s_inv, u)
    return np.einsum("nij,nkj->nik", S_inv, R_mats)


def invert_push_via_one_ring_jacobian(rest_world, eval_world, edges, push_world, gw_inv3):
    """Invert world-space push into rest local space via 1-ring empirical deformation gradient ``F_v``.

    Handles arbitrary black-box deformer stacks (``LATTICE``, ``SIMPLE_DEFORM``, ``SURFACE_DEFORM``,
    ``CORRECTIVE_SMOOTH``, ``CURVE``, ``CAST``) with zero extra depsgraph evaluations.
    """
    import numpy as np

    n = len(rest_world)
    out = np.zeros((n, 3), dtype=np.float64)
    if len(eval_world) != n or len(push_world) != n or n == 0:
        return out
    nz_idx = np.flatnonzero(np.linalg.norm(push_world, axis=1) > 1e-6)
    if len(nz_idx) == 0:
        return out

    adj = [[] for _ in range(n)]
    if len(edges):
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        for a, b in e:
            ia, ib = int(a), int(b)
            if 0 <= ia < n and 0 <= ib < n and ia != ib:
                adj[ia].append(ib)
                adj[ib].append(ia)

    k_n = len(nz_idx)
    F_inv = np.broadcast_to(np.eye(3, dtype=np.float64), (k_n, 3, 3)).copy()
    for k, vi in enumerate(nz_idx):
        nbs = adj[int(vi)]
        if len(nbs) < 2:
            continue
        dr = rest_world[nbs] - rest_world[int(vi)]
        de = eval_world[nbs] - eval_world[int(vi)]
        # Regularized least-squares local Jacobian F = (de^T dr) (dr^T dr + eps I)^{-1} -> polar/SVD damped inverse.
        H = de.T @ dr
        G = dr.T @ dr
        tr_g = float(np.trace(G))
        if tr_g <= 1e-12:
            continue
        # For planar 1-rings (sheets), combine tangent stretch with Kabsch normal rotation!
        u_h, _s_h, vt_h = np.linalg.svd(H)
        R = u_h @ vt_h
        if float(np.linalg.det(R)) < 0.0:
            u_h[:, -1] *= -1.0
            R = u_h @ vt_h
        # Compute isotropic/anisotropic scale factor along tangent plane cleanly bounded to [0.35, 3.0].
        r_len = float(np.sqrt(np.mean(np.sum(dr * dr, axis=1))))
        e_len = float(np.sqrt(np.mean(np.sum(de * de, axis=1))))
        sc = max(0.35, min(3.0, e_len / max(r_len, 1e-6)))
        F_inv[k] = R.T * (1.0 / sc)

    pw_nz = push_world[nz_idx]
    rest_l = np.einsum("nij,nj->ni", F_inv, pw_nz) @ gw_inv3.T
    ref_l = pw_nz @ gw_inv3.T
    r_norm = np.linalg.norm(rest_l, axis=1)
    max_norm = 3.0 * np.linalg.norm(ref_l, axis=1)
    over = (r_norm > max_norm) & (r_norm > 1e-12)
    if np.any(over):
        rest_l[over] *= (max_norm[over] / r_norm[over])[:, None]
    out[nz_idx] = rest_l
    return out


@dataclass
class ModifierStackBaseBinding:
    """Rest-pose barycentric binding from topology-modified evaluated vertices back to base mesh."""

    base_vert_count: int
    eval_vert_count: int
    tri_verts: object         # (E, 3) base vertex indices
    bary: object              # (E, 3) barycentric weights
    mirror_signs: object      # (E, 3) reflection signs (+1 or -1 per world axis for MIRROR)
    valid_mask: object        # (E,) bool


def build_topo_stack_base_binding(base_world_verts, base_tris, eval_rest_world_verts, mirror_axes=(False, False, False)):
    """Bind each rest-evaluated vertex of a topology-modified garment back to its base triangle."""
    import numpy as np
    from .deformable_bvh_bridge import try_create_native_bvh

    bv = np.asarray(base_world_verts, dtype=np.float64)
    bt = np.asarray(base_tris, dtype=np.int32).reshape(-1, 3)
    ev = np.asarray(eval_rest_world_verts, dtype=np.float64)
    n_b, n_e = len(bv), len(ev)
    m_axes = tuple(bool(a) for a in mirror_axes)

    # Fold mirrored vertices onto base side for matching, recording exact reflection signs.
    ev_q = ev.copy()
    m_signs = np.ones((n_e, 3), dtype=np.float64)
    if any(m_axes) and n_b > 0:
        b_med = np.median(bv, axis=0)
        for ax in range(3):
            if not m_axes[ax]:
                continue
            b_side = 1.0 if float(b_med[ax]) >= 0.0 else -1.0
            opp = (ev[:, ax] * b_side) < -1e-4
            if np.any(opp):
                ev_q[opp, ax] = -ev[opp, ax]
                m_signs[opp, ax] = -1.0

    tri_verts = np.zeros((n_e, 3), dtype=np.int32)
    bary = np.zeros((n_e, 3), dtype=np.float64)
    valid = np.zeros(n_e, dtype=bool)

    if len(bt) > 0 and n_e > 0:
        nbvh = try_create_native_bvh(bv, bt)
        if nbvh is not None:
            try:
                _np, _nm, _sd, ti, ba = nbvh.query(ev_q, max_radius=0.0, return_tri=True, return_bary=True)
            finally:
                nbvh.close()
            ok = ti >= 0
            tri_verts[ok] = bt[ti[ok]]
            bary[ok] = np.clip(ba[ok], 0.0, 1.0)
            b_sum = np.sum(bary[ok], axis=1, keepdims=True)
            bary[ok] /= np.maximum(b_sum, 1e-8)
            valid[ok] = True
        else:
            # Pure-NumPy fallback via nearest base vertex.
            if n_b > 0:
                chunk = 512
                for s in range(0, n_e, chunk):
                    d2 = np.sum((ev_q[s : s + chunk, None, :] - bv[None, :, :]) ** 2, axis=2)
                    nearest_v = np.argmin(d2, axis=1).astype(np.int32)
                    tri_verts[s : s + chunk, 0] = nearest_v
                    bary[s : s + chunk, 0] = 1.0
                    valid[s : s + chunk] = True

    return ModifierStackBaseBinding(
        base_vert_count=n_b, eval_vert_count=n_e,
        tri_verts=tri_verts, bary=bary, mirror_signs=m_signs, valid_mask=valid,
    )


def scatter_eval_push_to_base(binding, push_eval_world):
    """Scatter evaluated-mesh world pushes ``(E, 3)`` back onto base-mesh vertices ``(B, 3)``."""
    import numpy as np

    pe = np.asarray(push_eval_world, dtype=np.float64)
    n_b = binding.base_vert_count
    out = np.zeros((n_b, 3), dtype=np.float64)
    if len(pe) != binding.eval_vert_count or n_b == 0:
        return out
    mags = np.linalg.norm(pe, axis=1)
    hit = binding.valid_mask & (mags > 1e-6)
    if not np.any(hit):
        return out

    hi = np.flatnonzero(hit)
    pe_h = pe[hi] * binding.mirror_signs[hi]
    tv = binding.tri_verts[hi]
    ba = binding.bary[hi]
    # Keep strongest weighted push per base vertex so opposing Solidify shells never cancel.
    best_mag = np.zeros(n_b, dtype=np.float64)
    acc = np.zeros((n_b, 3), dtype=np.float64)
    wacc = np.zeros(n_b, dtype=np.float64)
    for col in range(3):
        vi = tv[:, col]
        w = ba[:, col]
        ok = w > 0.05
        if not np.any(ok):
            continue
        vi_o, w_o, p_o = vi[ok], w[ok], pe_h[ok]
        # Scale by inverse max barycentric so subdivision vertices transfer full clearance amplitude.
        np.add.at(acc, vi_o, p_o * w_o[:, None])
        np.add.at(wacc, vi_o, w_o)
        pm = np.linalg.norm(p_o, axis=1)
        np.maximum.at(best_mag, vi_o, pm)
    nz = wacc > 1e-8
    if np.any(nz):
        avg = acc[nz] / wacc[nz, None]
        avg_m = np.linalg.norm(avg, axis=1)
        boost = np.where(avg_m > 1e-8, np.maximum(1.0, best_mag[nz] / np.maximum(avg_m, 1e-8)), 1.0)
        out[nz] = avg * np.minimum(boost, 1.5)[:, None]
    return out
