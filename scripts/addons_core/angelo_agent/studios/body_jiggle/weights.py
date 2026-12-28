# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy anatomical region falloff, garment lockstep transfer & zero-drift bone weight redistribution (no bpy)."""

import numpy as np

from .regions import ELLIPSOID_CENTER_T
from .spec import REGION_KEYS


def smoothstep(edge0, edge1, x):
    """Standard C1 cubic Hermite smoothstep."""
    e0, e1 = float(edge0), float(edge1)
    span = max(abs(e1 - e0), 1e-12)
    t = np.clip((np.asarray(x, dtype=np.float64) - e0) / (e1 - e0 if abs(e1 - e0) > 1e-12 else span), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def smootherstep(x):
    """Ken Perlin C2 quintic smootherstep on [0, 1]."""
    t = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def compute_vertex_normals(verts, faces):
    """Compute area-weighted unit vertex normals (M, 3) from ``verts`` (M, 3) and triangle/quad ``faces``."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    nrm = np.zeros_like(v)
    if faces is None or len(faces) == 0:
        return nrm
    for poly in faces:
        if len(poly) < 3:
            continue
        i0 = int(poly[0])
        p0 = v[i0]
        for k in range(1, len(poly) - 1):
            i1, i2 = int(poly[k]), int(poly[k + 1])
            fn = np.cross(v[i1] - p0, v[i2] - p0)
            nrm[i0] += fn
            nrm[i1] += fn
            nrm[i2] += fn
    lens = np.linalg.norm(nrm, axis=1, keepdims=True)
    return np.divide(nrm, np.maximum(lens, 1e-12))


def compute_region_falloff(verts, normals, region):
    """Compute smooth anatomical falloff ``f(v) in [0, 1]`` for one region.

    f = smootherstep(1 - rho) * smoothstep(-0.2, 0.35, N . n) * smoothstep(0, 0.5*ell, (P - B) . n)
    where C = 0.5 * (B + apex) is the ellipsoid center and rho = ||(P - C) / radii|| in the region frame.
    """
    pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n_v = len(pts)
    if n_v == 0 or not region.get("enabled", True):
        return np.zeros(n_v, dtype=np.float64)

    base = np.asarray(region["base_world"], dtype=np.float64).reshape(3)
    apex = np.asarray(region["apex_world"], dtype=np.float64).reshape(3)
    ax_x = np.asarray(region["axis_x_world"], dtype=np.float64).reshape(3)
    ax_y = np.asarray(region["axis_y_world"], dtype=np.float64).reshape(3)
    ax_z = np.asarray(region["axis_z_world"], dtype=np.float64).reshape(3)
    radii = np.maximum(np.asarray(region["radii"], dtype=np.float64).reshape(3), 1e-4)
    ell = max(float(region.get("lever_length", np.linalg.norm(apex - base))), 0.01)

    # Center sits near apex (85% along base->apex) so the apex achieves ~99% weight while base plane stays 0 via wall_w
    center = base + ELLIPSOID_CENTER_T * (apex - base)
    # Transform (P - C) into local region frame (X=lat, Y=outward, Z=up)
    basis = np.stack([ax_x, ax_y, ax_z], axis=1)  # columns are basis vectors
    rel_c = (pts - center[None, :]) @ basis
    # Allow generous outward reach (+Y) while tapering sharply back into the wall (-Y)
    eff_radii = radii.copy()
    eff_radii[1] = max(eff_radii[1], 1.25 * ell)
    q = rel_c / eff_radii[None, :]
    rho = np.linalg.norm(q, axis=1)
    ellip_w = smootherstep(1.0 - rho)

    # Chest-wall / pelvis-wall gate: zero behind base plane B so back of ribcage never moves
    ahead = (pts - base[None, :]) @ ax_y
    wall_w = smoothstep(0.0, 0.5 * ell, ahead)

    # Outward-facing surface normal gate (when normals are provided and non-zero)
    if normals is not None and len(normals) == n_v:
        nrm = np.asarray(normals, dtype=np.float64).reshape(n_v, 3)
        n_len = np.linalg.norm(nrm, axis=1)
        valid_n = n_len > 1e-6
        ndot = np.where(valid_n, (nrm @ ax_y) / np.maximum(n_len, 1e-12), 1.0)
        norm_w = smoothstep(-0.2, 0.35, ndot)
    else:
        norm_w = 1.0

    w = ellip_w * wall_w * norm_w
    w[w < 1e-5] = 0.0
    return np.clip(w, 0.0, 1.0)


def compute_body_weights(verts, normals, regions):
    """Compute per-region weights ``{region_key: (N,) float64}`` normalized so sum_r w_r <= 1 everywhere."""
    n_v = len(verts)
    out = {}
    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        if reg is not None and reg.get("enabled", False):
            out[rkey] = compute_region_falloff(verts, normals, reg)
        else:
            out[rkey] = np.zeros(n_v, dtype=np.float64)

    if n_v > 0:
        total = sum(out.values())
        over = total > 1.0
        if np.any(over):
            inv = 1.0 / total[over]
            for rkey in REGION_KEYS:
                out[rkey][over] *= inv
    return out


def _nearest_body_spatial_hash(query_pts, body_pts, cand_b_idx, search_radius):
    """Exact nearest neighbor within ``search_radius`` using an O(N + M) uniform 3D grid (zero O(N*M) RAM)."""
    n_q = len(query_pts)
    nearest_b = np.full(n_q, -1, dtype=np.int64)
    nearest_d = np.full(n_q, np.inf, dtype=np.float64)
    if n_q == 0 or len(cand_b_idx) == 0:
        return nearest_b, nearest_d

    cb_pts = body_pts[cand_b_idx]
    # Fast exact BLAS path when candidate set is small (<= 2500 vertices -> < 20 MB per chunk)
    if len(cand_b_idx) <= 2500:
        b_norm2 = np.einsum("ij,ij->i", cb_pts, cb_pts)
        chunk = 1024
        for start in range(0, n_q, chunk):
            end = min(n_q, start + chunk)
            sub_q = query_pts[start:end]
            q_norm2 = np.einsum("ij,ij->i", sub_q, sub_q)[:, None]
            d2 = np.maximum(0.0, q_norm2 + b_norm2[None, :] - 2.0 * (sub_q @ cb_pts.T))
            best = np.argmin(d2, axis=1)
            nearest_b[start:end] = cand_b_idx[best]
            nearest_d[start:end] = np.sqrt(d2[np.arange(len(sub_q)), best])
        return nearest_b, nearest_d

    # Uniform 3D spatial hash with cell size = search_radius (guaranteed exact within search_radius via 3x3x3 cells)
    cell = max(1e-4, float(search_radius))
    inv_cell = 1.0 / cell
    b_cells = np.floor(cb_pts * inv_cell).astype(np.int64)
    buckets = {}
    for local_i, (cx, cy, cz) in enumerate(b_cells):
        buckets.setdefault((int(cx), int(cy), int(cz)), []).append(local_i)
    bucket_arrs = {k: np.asarray(v, dtype=np.int64) for k, v in buckets.items()}

    q_cells = np.floor(query_pts * inv_cell).astype(np.int64)
    q_groups = {}
    for qi, (cx, cy, cz) in enumerate(q_cells):
        q_groups.setdefault((int(cx), int(cy), int(cz)), []).append(qi)

    offs = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    for cell_key, q_list in q_groups.items():
        cx, cy, cz = cell_key
        neigh_parts = [bucket_arrs[(cx + dx, cy + dy, cz + dz)] for dx, dy, dz in offs if (cx + dx, cy + dy, cz + dz) in bucket_arrs]
        if not neigh_parts:
            continue
        n_local = np.concatenate(neigh_parts)
        n_pts = cb_pts[n_local]
        n_norm2 = np.einsum("ij,ij->i", n_pts, n_pts)
        q_idx = np.asarray(q_list, dtype=np.int64)
        for s in range(0, len(q_idx), 512):
            sub_qi = q_idx[s:s + 512]
            sub_q = query_pts[sub_qi]
            q_norm2 = np.einsum("ij,ij->i", sub_q, sub_q)[:, None]
            d2 = np.maximum(0.0, q_norm2 + n_norm2[None, :] - 2.0 * (sub_q @ n_pts.T))
            best = np.argmin(d2, axis=1)
            nearest_b[sub_qi] = cand_b_idx[n_local[best]]
            nearest_d[sub_qi] = np.sqrt(d2[np.arange(len(sub_qi)), best])
    return nearest_b, nearest_d


def transfer_garment_weights(garment_verts, body_verts, body_region_weights, regions, *, chunk_size=1024):
    """Copy region weights from nearest body surface point with distance fade over [0.5*R, 1.2*R].

    Never uses garment normals so inner and outer cloth faces share the exact same motion field.
    Uses per-region tight candidate AABBs + O(N+M) spatial hashing so 150k-vert characters stay fast & low-RAM.
    """
    _ = chunk_size
    g_pts = np.asarray(garment_verts, dtype=np.float64).reshape(-1, 3)
    b_pts = np.asarray(body_verts, dtype=np.float64).reshape(-1, 3)
    n_g = len(g_pts)
    out = {rkey: np.zeros(n_g, dtype=np.float64) for rkey in REGION_KEYS}
    if n_g == 0 or len(b_pts) == 0:
        return out

    # Process per active region so tight AABBs never span the entire torso+pelvis!
    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        bw = body_region_weights.get(rkey)
        if not reg or not reg.get("enabled", False) or bw is None or len(bw) != len(b_pts):
            continue
        active_b = bw > 1e-5
        if not np.any(active_b):
            continue
        r_m = max(0.02, float(reg.get("radius_mean", 0.06)))
        search_r = 1.25 * r_m
        act_pts = b_pts[active_b]
        r_min = act_pts.min(axis=0) - search_r
        r_max = act_pts.max(axis=0) + search_r
        cand_g_idx = np.flatnonzero(np.all((g_pts >= r_min) & (g_pts <= r_max), axis=1))
        if len(cand_g_idx) == 0:
            continue
        # Include halo of zero-weight body vertices around the active lobe so garments outside the lobe fade to 0
        cand_b_idx = np.flatnonzero(np.all((b_pts >= r_min - 0.5 * r_m) & (b_pts <= r_max + 0.5 * r_m), axis=1))
        if len(cand_b_idx) == 0:
            continue
        nearest_b, nearest_d = _nearest_body_spatial_hash(g_pts[cand_g_idx], b_pts, cand_b_idx, search_r)
        valid = (nearest_b >= 0) & np.isfinite(nearest_d) & (nearest_d <= search_r)
        if not np.any(valid):
            continue
        v_g = cand_g_idx[valid]
        v_b = nearest_b[valid]
        v_d = nearest_d[valid]
        fade = 1.0 - smoothstep(0.5 * r_m, 1.2 * r_m, v_d)
        copied = bw[v_b] * fade
        copied[copied < 1e-5] = 0.0
        out[rkey][v_g] = copied

    total = sum(out.values())
    over = total > 1.0
    if np.any(over):
        inv = 1.0 / total[over]
        for rkey in REGION_KEYS:
            out[rkey][over] *= inv
    return out


def compute_bone_weight_redistribution(
    vertex_weights,
    region_weights,
    region_to_anchor,
    region_to_jiggle_bone,
    *,
    max_influences=4,
    deform_bone_set=None,
):
    """Redistribute skin weights strictly from each region's anchor bone to its jiggle bone (zero-drift invariant).

    w_jiggle = f(v) * w_anchor(v) ;  w_anchor' = (1 - f(v)) * w_anchor(v)

    When adding a jiggle bone pushes a vertex over ``max_influences``, prunes the smallest non-anchor/non-jiggle
    deform weight (or smallest overall if needed), renormalizes, records the exact original weight dict in
    ``backup`` for lossless REMOVE, and reports ``static_delta_max``.
    """
    n_v = len(vertex_weights)
    new_weights = []
    backup = {}
    modified_indices = []
    truncated_count = 0
    static_delta_max = 0.0
    cap = max(1, int(max_influences))

    active_regions = [
        rkey for rkey in REGION_KEYS
        if rkey in region_weights and rkey in region_to_anchor and rkey in region_to_jiggle_bone
        and region_to_anchor[rkey] and region_to_jiggle_bone[rkey]
        and region_to_anchor[rkey] != region_to_jiggle_bone[rkey]
    ]

    for vi in range(n_v):
        orig = dict(vertex_weights[vi])
        # Gather region requests for this vertex
        stolen_by_anchor = {}
        additions = {}
        for rkey in active_regions:
            f = float(region_weights[rkey][vi])
            if f <= 1e-6:
                continue
            anc = region_to_anchor[rkey]
            jb = region_to_jiggle_bone[rkey]
            w_anc = float(orig.get(anc, 0.0))
            if w_anc <= 1e-6:
                continue
            stolen_by_anchor.setdefault(anc, []).append((jb, f))

        if not stolen_by_anchor:
            new_weights.append(orig)
            continue

        updated = dict(orig)
        changed = False
        protected = set()
        for anc, pairs in stolen_by_anchor.items():
            w_anc = float(orig.get(anc, 0.0))
            f_sum = sum(f for _jb, f in pairs)
            scale = 1.0 / f_sum if f_sum > 1.0 else 1.0
            total_stolen = 0.0
            for jb, f in pairs:
                delta = w_anc * (f * scale)
                if delta > 1e-6:
                    updated[jb] = float(updated.get(jb, 0.0)) + delta
                    total_stolen += delta
                    protected.add(jb)
                    changed = True
            if total_stolen > 0.0:
                rem = max(0.0, w_anc - total_stolen)
                if rem > 1e-6:
                    updated[anc] = rem
                    protected.add(anc)
                else:
                    updated.pop(anc, None)

        if not changed:
            new_weights.append(orig)
            continue

        # Enforce max_influences cap on deform groups
        deform_keys = [
            k for k, v in updated.items()
            if v > 1e-6 and (deform_bone_set is None or k in deform_bone_set or k in protected)
        ]
        if len(deform_keys) > cap:
            truncated_count += 1
            # Prefer keeping protected (jiggle/anchor) weights and highest weights
            non_prot = sorted((updated[k], k) for k in deform_keys if k not in protected)
            drop_n = len(deform_keys) - cap
            dropped_sum = 0.0
            for w_drop, k_drop in non_prot[:drop_n]:
                dropped_sum += w_drop
                updated.pop(k_drop, None)
            if len([k for k in updated if updated[k] > 1e-6 and (deform_bone_set is None or k in deform_bone_set or k in protected)]) > cap:
                # Extreme case: even protected + remaining exceed cap -> keep top `cap`
                ranked = sorted(((updated[k], k) for k in updated if updated[k] > 1e-6), reverse=True)
                for w_drop, k_drop in ranked[cap:]:
                    dropped_sum += w_drop
                    updated.pop(k_drop, None)
            # Renormalize deform weights to original deform sum
            orig_sum = sum(v for k, v in orig.items() if deform_bone_set is None or k in deform_bone_set)
            cur_deform = [k for k in updated if updated[k] > 1e-6 and (deform_bone_set is None or k in deform_bone_set or k in protected)]
            cur_sum = sum(updated[k] for k in cur_deform)
            if cur_sum > 1e-8 and orig_sum > 1e-8:
                scale_n = orig_sum / cur_sum
                for k in cur_deform:
                    updated[k] *= scale_n
            static_delta_max = max(static_delta_max, dropped_sum)

        backup[str(vi)] = {k: float(np.float32(v)) for k, v in orig.items() if v > 1e-6}
        modified_indices.append(vi)
        new_weights.append(updated)

    return {
        "weights": new_weights,
        "backup": backup,
        "modified_indices": modified_indices,
        "truncated_count": truncated_count,
        "static_delta_max": round(float(static_delta_max), 6),
    }


def compute_lockstep_residual(garment_weights, garment_region_weights, region_to_anchor):
    """Measure max residual ``f(v) * (1 - w_anchor(v))`` where a garment isn't weighted to the chest/hips anchor."""
    max_res = 0.0
    n_v = len(garment_weights)
    for rkey, anc in region_to_anchor.items():
        rw = garment_region_weights.get(rkey)
        if rw is None or not anc:
            continue
        for vi in range(n_v):
            f = float(rw[vi])
            if f <= 1e-4:
                continue
            w_anc = float(garment_weights[vi].get(anc, 0.0))
            res = f * max(0.0, 1.0 - w_anc)
            if res > max_res:
                max_res = res
    return round(float(max_res), 4)
