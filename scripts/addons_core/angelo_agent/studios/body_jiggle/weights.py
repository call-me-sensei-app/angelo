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
    # Cohesive yet rim-gentle C2 dome profile: fuller central soft-tissue bulk than (1 - rho) alone
    # while keeping rim gradient moderate so fitted garment hems never crease or fold over.
    ellip_w = 0.5 * (smootherstep(1.0 - rho) + smootherstep(1.0 - rho * rho))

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


def _idw_body_weights_spatial_hash(query_pts, body_pts, body_w, cand_b_idx, search_radius, k_neighbors=4):
    """Smooth inverse-distance-weighted K-nearest transfer within ``search_radius`` via O(N + M) 3D grid.

    Eliminates discontinuous 1-NN spikes on garment rims/cleavage bridges while staying exact when a garment
    vertex lies directly over a body surface point.
    """
    n_q = len(query_pts)
    out_w = np.zeros(n_q, dtype=np.float64)
    nearest_d = np.full(n_q, np.inf, dtype=np.float64)
    if n_q == 0 or len(cand_b_idx) == 0:
        return out_w, nearest_d

    cb_pts = body_pts[cand_b_idx]
    cb_w = body_w[cand_b_idx]
    eps2 = (0.002) ** 2  # 2 mm smoothing floor prevents single-vertex spikes across cleavage gaps

    def _eval_block(sub_q, pts_b, w_b):
        q_norm2 = np.einsum("ij,ij->i", sub_q, sub_q)[:, None]
        b_norm2 = np.einsum("ij,ij->i", pts_b, pts_b)[None, :]
        d2 = np.maximum(0.0, q_norm2 + b_norm2 - 2.0 * (sub_q @ pts_b.T))
        m_b = d2.shape[1]
        kk = min(int(k_neighbors), m_b)
        if kk == 1:
            idx = np.argmin(d2, axis=1)
            min_d2 = d2[np.arange(len(sub_q)), idx]
            return w_b[idx], np.sqrt(min_d2)
        if kk < m_b:
            part = np.argpartition(d2, kk - 1, axis=1)[:, :kk]
            row_i = np.arange(len(sub_q))[:, None]
            kd2 = d2[row_i, part]
            kw = w_b[part]
        else:
            kd2 = d2
            kw = np.broadcast_to(w_b[None, :], d2.shape)
        min_k = np.argmin(kd2, axis=1)
        min_d = np.sqrt(kd2[np.arange(len(sub_q)), min_k])
        inv_w = 1.0 / (kd2 + eps2)
        blended = np.sum(kw * inv_w, axis=1) / np.sum(inv_w, axis=1)
        # Preserve bit-exact weights for coincident/duplicated body vertices (d < 0.1 mm)
        coinc = min_d < 1e-4
        if np.any(coinc):
            blended[coinc] = kw[coinc, min_k[coinc]]
        return blended, min_d

    # Fast BLAS path when candidate set is small (<= 2500 vertices -> < 20 MB per chunk)
    if len(cand_b_idx) <= 2500:
        chunk = 1024
        for start in range(0, n_q, chunk):
            end = min(n_q, start + chunk)
            bw_blk, md_blk = _eval_block(query_pts[start:end], cb_pts, cb_w)
            out_w[start:end] = bw_blk
            nearest_d[start:end] = md_blk
        return out_w, nearest_d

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
        n_w = cb_w[n_local]
        q_idx = np.asarray(q_list, dtype=np.int64)
        for s in range(0, len(q_idx), 512):
            sub_qi = q_idx[s:s + 512]
            bw_blk, md_blk = _eval_block(query_pts[sub_qi], n_pts, n_w)
            out_w[sub_qi] = bw_blk
            nearest_d[sub_qi] = md_blk
    return out_w, nearest_d


def transfer_garment_weights(garment_verts, body_verts, body_region_weights, regions, *, chunk_size=1024):
    """Transfer region weights from nearest body surface points (smooth k=4 IDW) with distance fade over [0.5*R, 1.2*R].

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
        blended_w, nearest_d = _idw_body_weights_spatial_hash(g_pts[cand_g_idx], b_pts, bw, cand_b_idx, search_r, k_neighbors=4)
        valid = np.isfinite(nearest_d) & (nearest_d <= search_r)
        if not np.any(valid):
            continue
        v_g = cand_g_idx[valid]
        v_d = nearest_d[valid]
        fade = 1.0 - smoothstep(0.5 * r_m, 1.2 * r_m, v_d)
        copied = blended_w[valid] * fade
        copied[copied < 1e-5] = 0.0
        out[rkey][v_g] = copied

    total = sum(out.values())
    over = total > 1.0
    if np.any(over):
        inv = 1.0 / total[over]
        for rkey in REGION_KEYS:
            out[rkey][over] *= inv
    return out


def _anchor_cluster_tuple(val):
    """Normalize a region anchor entry (single bone name or iterable of rigid-frame siblings) to a non-empty tuple."""
    if not val:
        return ()
    if isinstance(val, str):
        return (val,)
    return tuple(str(x) for x in val if x)


def compute_bone_weight_redistribution(
    vertex_weights,
    region_weights,
    region_to_anchor,
    region_to_jiggle_bone,
    *,
    max_influences=4,
    deform_bone_set=None,
):
    """Redistribute skin weights from each region's anchor bone (or rigid-frame sibling cluster) to its jiggle bone.

    For each bone ``a`` in the region's rigid anchor cluster (e.g. ``('DEF-spine', 'DEF-pelvis.L', 'DEF-pelvis.R')``
    on Rigify, or ``'Chest'`` on standard rigs):
      w_jiggle += f(v) * w_a(v) ;  w_a' = (1 - f(v)) * w_a(v)

    When adding a jiggle bone pushes a vertex over ``max_influences``, first folds remaining secondary
    rigid-sibling weights into the primary anchor bone (zero geometric drift!), then prunes the smallest
    non-protected deform weight if still over cap, renormalizes, records the exact original weight dict in
    ``backup`` for lossless REMOVE, and reports ``static_delta_max``.
    """
    n_v = len(vertex_weights)
    new_weights = []
    backup = {}
    modified_indices = []
    truncated_count = 0
    static_delta_max = 0.0
    cap = max(1, int(max_influences))

    active_regions = []
    region_clusters = {}
    for rkey in REGION_KEYS:
        if rkey not in region_weights or rkey not in region_to_anchor or rkey not in region_to_jiggle_bone:
            continue
        jb = region_to_jiggle_bone[rkey]
        if not jb:
            continue
        cluster = tuple(a for a in _anchor_cluster_tuple(region_to_anchor[rkey]) if a != jb)
        if cluster:
            active_regions.append(rkey)
            region_clusters[rkey] = cluster

    for vi in range(n_v):
        orig = dict(vertex_weights[vi])
        # Gather region requests per bone in each region's rigid anchor cluster
        stolen_by_anchor = {}
        sibling_to_primary = {}
        primary_anchors = set()
        for rkey in active_regions:
            f = float(region_weights[rkey][vi])
            if f <= 1e-6:
                continue
            cluster = region_clusters[rkey]
            primary = cluster[0]
            jb = region_to_jiggle_bone[rkey]
            for idx_a, anc in enumerate(cluster):
                w_anc = float(orig.get(anc, 0.0))
                if w_anc <= 1e-6:
                    continue
                stolen_by_anchor.setdefault(anc, []).append((jb, f))
                if idx_a == 0:
                    primary_anchors.add(anc)
                else:
                    sibling_to_primary.setdefault(anc, primary)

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
                    if anc in primary_anchors:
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
        # Zero-drift slot consolidation: fold residual secondary rigid-sibling weights into primary anchor first
        if len(deform_keys) > cap and sibling_to_primary:
            for sib, prim in sorted(sibling_to_primary.items(), key=lambda kv: updated.get(kv[0], 0.0)):
                if len(deform_keys) <= cap:
                    break
                w_sib = float(updated.get(sib, 0.0))
                if w_sib > 1e-6 and prim != sib:
                    updated[prim] = float(updated.get(prim, 0.0)) + w_sib
                    updated.pop(sib, None)
                    protected.add(prim)
                    deform_keys = [
                        k for k, v in updated.items()
                        if v > 1e-6 and (deform_bone_set is None or k in deform_bone_set or k in protected)
                    ]

        if len(deform_keys) > cap:
            truncated_count += 1
            # Prefer keeping protected (jiggle/primary-anchor) weights and highest weights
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
    """Measure max residual ``f(v) * (1 - sum_{a in cluster} w_a(v))`` where a garment isn't weighted to the anchor cluster."""
    max_res = 0.0
    n_v = len(garment_weights)
    for rkey, anc in region_to_anchor.items():
        rw = garment_region_weights.get(rkey)
        cluster = _anchor_cluster_tuple(anc)
        if rw is None or not cluster:
            continue
        for vi in range(n_v):
            f = float(rw[vi])
            if f <= 1e-4:
                continue
            w_anc = sum(float(garment_weights[vi].get(a, 0.0)) for a in cluster)
            res = f * max(0.0, 1.0 - w_anc)
            if res > max_res:
                max_res = res
    return round(float(max_res), 4)
