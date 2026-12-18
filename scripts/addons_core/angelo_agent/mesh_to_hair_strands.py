# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy mesh-guided hair strand tracing, bust collision push-out, and hair-card ribbon geometry."""

import math

import numpy as np

from .mesh_to_hair_field import _tri_geometry, cluster_macro_locks
from .mesh_to_hair_split import SpatialGrid3D, despill_rgb


# ---------------------------------------------------------------------------
# Volume-Guided Strand Tracing, Clumping & Smooth Bust Collision Push-Out
# ---------------------------------------------------------------------------

def _resample_polyline(pts, n_out):
    """Arc-length resample a 3D polyline ``(M, 3)`` to ``(n_out, 3)`` points."""
    p = np.asarray(pts, dtype=np.float64)
    if len(p) == 0:
        return np.zeros((n_out, 3), dtype=np.float64)
    if len(p) == 1:
        return np.repeat(p, n_out, axis=0)
    seg = np.linalg.norm(p[1:] - p[:-1], axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total < 1e-9:
        return np.repeat(p[:1], n_out, axis=0)
    targets = np.linspace(0.0, total, n_out)
    out = np.empty((n_out, 3), dtype=np.float64)
    for axis in range(3):
        out[:, axis] = np.interp(targets, cum, p[:, axis])
    return out


def _smooth_strands_interior(strands, weight=0.35, passes=2):
    """Gentle 3-point Laplacian curve smoothing on interior vertices (keeps roots pinned, eliminates kinks)."""
    out = strands.copy()
    if out.shape[1] < 3:
        return out
    w = float(np.clip(weight, 0.0, 0.6))
    for _ in range(int(passes)):
        mid = 0.5 * (out[:, :-2, :] + out[:, 2:, :])
        out[:, 1:-1, :] = (1.0 - w) * out[:, 1:-1, :] + w * mid
    return out


def _compute_vertex_normals(verts, tris):
    """Area-weighted vertex normals for fast signed-distance collision checks."""
    nv = len(verts)
    if nv == 0 or len(tris) == 0:
        return np.zeros((nv, 3), dtype=np.float64)
    p0, p1, p2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    cross = np.cross(p1 - p0, p2 - p0)
    vn = np.zeros((nv, 3), dtype=np.float64)
    np.add.at(vn, tris[:, 0], cross)
    np.add.at(vn, tris[:, 1], cross)
    np.add.at(vn, tris[:, 2], cross)
    ln = np.linalg.norm(vn, axis=1)
    ok = ln > 1e-10
    vn[ok] /= ln[ok, None]
    vn[~ok] = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return vn


def resolve_bust_collisions(strands, col_verts, col_tris, collision_margin=0.004,
                            cranial_center=None, passes=3):
    """Push non-root strand points smoothly out of the head/neck/bust collider without shoulder kinks."""
    if len(strands) == 0 or len(col_verts) == 0 or len(col_tris) == 0 or collision_margin <= 0.0:
        return strands, 0

    cv = np.asarray(col_verts, dtype=np.float64)
    ct = np.asarray(col_tris, dtype=np.int32)
    vn = _compute_vertex_normals(cv, ct)
    if cranial_center is not None:
        rad = cv - np.asarray(cranial_center, dtype=np.float64)[None, :]
        if float(np.mean(np.einsum("ij,ij->i", vn, rad))) < 0.0:
            vn = -vn

    t_cent, t_nrm, _ = _tri_geometry(cv, ct)
    if cranial_center is not None:
        rad_t = t_cent - np.asarray(cranial_center, dtype=np.float64)[None, :]
        if float(np.mean(np.einsum("ij,ij->i", t_nrm, rad_t))) < 0.0:
            t_nrm = -t_nrm
    col_pts = np.vstack([cv, t_cent])
    col_nrms = np.vstack([vn, t_nrm])

    c_span = float(np.linalg.norm(cv.max(axis=0) - cv.min(axis=0)))
    max_pen = max(0.14 * c_span, collision_margin * 12.0)
    grid = SpatialGrid3D(col_pts)

    out = strands.copy()
    rest_lens = np.linalg.norm(out[:, 1:, :] - out[:, :-1, :], axis=2)
    pushed_count = 0
    n_s, n_p, _ = out.shape

    for p_idx in range(max(1, int(passes))):
        flat_pts = out[:, 1:, :].reshape(-1, 3)
        near_i, near_d = grid.query_batch_nearest(flat_pts)
        q_pts = col_pts[near_i]
        q_nrms = col_nrms[near_i]
        diff = flat_pts - q_pts
        signed = np.einsum("ij,ij->i", diff, q_nrms)
        hit = (near_d < max_pen) & (signed < collision_margin)
        if np.any(hit):
            pushed_count += int(np.count_nonzero(hit))
            push = (collision_margin - signed[hit])[:, None] * q_nrms[hit]
            flat_pts[hit] = flat_pts[hit] + push
            out[:, 1:, :] = flat_pts.reshape(n_s, n_p - 1, 3)
            # Gentle curve smooth between passes prevents abrupt shoulder-ledge hooks!
            if p_idx < passes - 1:
                out = _smooth_strands_interior(out, weight=0.28, passes=1)
            for k in range(1, n_p):
                dv = out[:, k, :] - out[:, k - 1, :]
                dl = np.linalg.norm(dv, axis=1)
                ok = dl > 1e-9
                out[ok, k, :] = out[ok, k - 1, :] + dv[ok] * (rest_lens[ok, k - 1] / dl[ok])[:, None]
        else:
            break

    # Final micro push-out pass (without re-shortening) guarantees zero grazing intersections.
    flat_pts = out[:, 1:, :].reshape(-1, 3)
    near_i, near_d = grid.query_batch_nearest(flat_pts)
    q_pts = col_pts[near_i]
    q_nrms = col_nrms[near_i]
    signed = np.einsum("ij,ij->i", flat_pts - q_pts, q_nrms)
    hit = (near_d < max_pen) & (signed < collision_margin * 0.85)
    if np.any(hit):
        flat_pts[hit] = flat_pts[hit] + (collision_margin * 0.85 - signed[hit])[:, None] * q_nrms[hit]
        out[:, 1:, :] = flat_pts.reshape(n_s, n_p - 1, 3)

    return out, pushed_count


def trace_mesh_guided_strands(hair_verts, hair_tris, gz_info, geo_dist, flow_dirs, tip_reach,
                              hair_tri_rgb=None, segments_per_strand=12, macro_lock_count=28,
                              clump_strength=0.55, curl_amplitude=0.008, curl_frequency=2.5,
                              frizz_strength=0.005, collision_verts=None, collision_tris=None,
                              collision_margin=0.004, sample_albedo=True, despill_strength=0.85,
                              key_rgb=(0.22, 0.92, 0.22), base_color=(0.18, 0.11, 0.07), seed=19):
    """Trace volume-guided hair strands from Growth Zone roots through the hair mesh flow field."""
    hv = np.asarray(hair_verts, dtype=np.float64)
    ht = np.asarray(hair_tris, dtype=np.int32)
    roots = gz_info["roots"]
    root_nrms = gz_info["normals"]
    zone_ids = gz_info["zone_ids"]
    head_w = float(gz_info["head_width"])
    center = gz_info["cranial_center"]
    n_strands = len(roots)
    n_pts = max(4, int(segments_per_strand))

    vert_rgb = None
    if sample_albedo and hair_tri_rgb is not None and len(hair_tri_rgb) == len(ht):
        clean_tri_rgb = despill_rgb(hair_tri_rgb, key_rgb=key_rgb, strength=despill_strength)
        vert_rgb = np.zeros((len(hv), 3), dtype=np.float64)
        v_cnt = np.zeros(len(hv), dtype=np.float64)
        for ci in range(3):
            np.add.at(vert_rgb, ht[:, ci], clean_tri_rgb)
            np.add.at(v_cnt, ht[:, ci], 1.0)
        vert_rgb /= np.maximum(v_cnt[:, None], 1.0)

    h_grid = SpatialGrid3D(hv)
    h_span = float(np.linalg.norm(hv.max(axis=0) - hv.min(axis=0)))
    shell_tol = max(0.042 * head_w, 0.009)
    min_strand_len = max(0.04 * head_w, 0.015)
    max_strand_len = max(1.15 * h_span, 0.15)

    root_flows = np.zeros((n_strands, 3), dtype=np.float64)
    target_lens = np.zeros(n_strands, dtype=np.float64)
    root_shell_dists = np.zeros(n_strands, dtype=np.float64)
    for i in range(n_strands):
        ii, dd = h_grid.query_k(roots[i], k=6)
        w = 1.0 / (dd + 1e-4)
        w /= w.sum()
        fv = (flow_dirs[ii] * w[:, None]).sum(axis=0)
        fn = float(np.linalg.norm(fv))
        root_flows[i] = fv / fn if fn > 1e-7 else root_nrms[i]
        root_shell_dists[i] = float(dd[0])
        # Remaining geodesic reach from this root entry point to the lock's free tip.
        local_reach = float(np.max(tip_reach[ii] - geo_dist[ii]))
        local_thick = float(np.max(dd)) + 0.03 * head_w
        target_lens[i] = float(np.clip(max(local_reach, local_thick), min_strand_len, max_strand_len))

    lock_ids, lock_reps = cluster_macro_locks(roots, root_flows, zone_ids, macro_lock_count, seed=seed)

    rng = np.random.default_rng(int(seed) + 101)
    raw_strands = np.zeros((n_strands, n_pts, 3), dtype=np.float64)
    strand_colors = np.zeros((n_strands, 3), dtype=np.float64)
    base_rgb = np.clip(np.asarray(base_color, dtype=np.float64)[:3], 0.0, 1.0)
    trace_steps = max(n_pts * 2, 20)

    for i in range(n_strands):
        # Start cleanly at the follicle seated slightly above scalp clearance.
        p = roots[i] + root_nrms[i] * max(collision_margin * 0.75, 0.002)
        L = target_lens[i] * float(rng.uniform(0.92, 1.05))
        ds = L / float(trace_steps)
        # Tangent departure: project flow onto scalp tangent plane so short and long hair both
        # emerge combed cleanly along the skull instead of sticking radially out like spikes!
        r_flow = root_flows[i]
        proj_n = float(np.dot(r_flow, root_nrms[i]))
        tang_flow = r_flow - proj_n * root_nrms[i]
        tf_len = float(np.linalg.norm(tang_flow))
        if tf_len > 1e-6:
            tang_flow /= tf_len
        else:
            # Fallback natural downward/parting comb direction tangent to skull.
            down_c = np.array([0.0, 0.0, -1.0])
            tang_flow = down_c - float(np.dot(down_c, root_nrms[i])) * root_nrms[i]
            tf_len = float(np.linalg.norm(tang_flow))
            tang_flow = tang_flow / tf_len if tf_len > 1e-6 else np.array([0.0, -1.0, 0.0])

        is_short_strand = L < (0.68 * head_w)
        lift_w = 0.08 if is_short_strand else 0.06
        d_prev = lift_w * root_nrms[i] + (1.0 - lift_w) * tang_flow
        dn = float(np.linalg.norm(d_prev))
        d_prev = d_prev / dn if dn > 1e-7 else tang_flow

        # Adaptive shell clearance: thick hair volumes sit 1-4 cm outside the skull; honor that
        # clearance near the root so follicles comb smoothly into the shell without horizontal bridges
        # or radial forehead spikes!
        r_clear = min(root_shell_dists[i], 0.30 * head_w)

        poly = [p.copy()]
        prev_geo = 0.0
        prev_dist_shell = r_clear
        col_acc = np.zeros(3, dtype=np.float64)
        col_n = 0
        stall_steps = 0
        outside_steps = 0
        silhouette_limit = max(shell_tol * 1.45, r_clear + 0.065 * head_w)

        for step in range(1, trace_steps + 1):
            frac = step / float(trace_steps)
            ii, dd = h_grid.query_k(p, k=6)
            w = 1.0 / (dd + 1e-4)
            w /= w.sum()
            f_loc = (flow_dirs[ii] * w[:, None]).sum(axis=0)
            fn = float(np.linalg.norm(f_loc))
            f_loc = f_loc / fn if fn > 1e-7 else d_prev

            # Keep early cranial steps and short-hair layers combed tangentially over the skull
            # (damp excessive radial outward flow that would poke straight at the viewer).
            if is_short_strand or frac < 0.35:
                out_v = p - center
                on = float(np.linalg.norm(out_v))
                if on > 1e-6:
                    out_n = out_v / on
                    rad_comp = float(np.dot(f_loc, out_n))
                    max_rad = 0.22 if is_short_strand else 0.35
                    if rad_comp > max_rad:
                        f_loc = f_loc - (rad_comp - max_rad) * out_n
                        fn2 = float(np.linalg.norm(f_loc))
                        if fn2 > 1e-7:
                            f_loc /= fn2

            if float(np.dot(f_loc, d_prev)) < -0.25:
                f_loc = d_prev

            d_cur = 0.42 * d_prev + 0.58 * f_loc
            dn = float(np.linalg.norm(d_cur))
            d_cur = d_cur / dn if dn > 1e-7 else d_prev
            p_next = p + ds * d_cur

            # Volume containment: gently guide strands into the hair silhouette forward along flow,
            # removing backward/perpendicular jumps so thick bangs and temple curtains never bridge!
            nearest_shell = hv[ii[0]]
            dist_shell = float(dd[0])
            local_tol = max(shell_tol, r_clear * (1.08 - 0.52 * frac))
            if dist_shell > local_tol:
                root_ramp = min(1.0, step / 5.0)
                pull = min(0.45, (dist_shell - local_tol) / max(local_tol * 2.0, 1e-4)) * root_ramp
                to_shell = nearest_shell - p_next
                back_proj = float(np.dot(to_shell, d_cur))
                if back_proj < 0.0:
                    to_shell = to_shell - back_proj * d_cur
                # Cap per-step lateral correction so roots never leap sideways across a gap.
                ts_len = float(np.linalg.norm(to_shell))
                max_lat = ds * (0.45 if is_short_strand else 0.75)
                if ts_len * pull > max_lat and ts_len > 1e-9:
                    to_shell = to_shell * (max_lat / (ts_len * pull))
                p_next = p_next + to_shell * pull

            # Sculpted-silhouette hemline termination: if a strand steps cleanly past the sculpted
            # fringe/hemline boundary into empty space (e.g. eyebrow bangs above an open face),
            # terminate cleanly at the sculpted haircut edge!
            if step >= 4 and dist_shell > silhouette_limit and dist_shell > prev_dist_shell + 0.15 * ds:
                outside_steps += 1
                if outside_steps >= 2:
                    break
            else:
                outside_steps = 0
            prev_dist_shell = dist_shell

            cur_geo = float((geo_dist[ii] * w).sum())
            if step > 5 and cur_geo < prev_geo - 0.15 * ds and dist_shell > local_tol * 1.45:
                stall_steps += 1
                if stall_steps >= 2:
                    break
            else:
                stall_steps = 0
            prev_geo = max(prev_geo, cur_geo)

            p = p_next
            d_prev = d_cur
            poly.append(p.copy())

            if vert_rgb is not None and (step == 1 or step % 3 == 0):
                col_acc += (vert_rgb[ii] * w[:, None]).sum(axis=0)
                col_n += 1

        raw_strands[i] = _resample_polyline(poly, n_pts)
        if col_n > 0:
            jitter = float(rng.uniform(0.88, 1.12))
            strand_colors[i] = np.clip((col_acc / float(col_n)) * jitter, 0.0, 1.0)
        else:
            jitter = float(rng.uniform(0.86, 1.14))
            strand_colors[i] = np.clip(base_rgb * jitter, 0.0, 1.0)

    # Hierarchical Macro-Lock Clumping (length-adaptive so short crops keep full scalp coverage
    # without sparse spikes, while long hair sweeps into rich coherent macro-locks).
    clump_s = float(np.clip(clump_strength, 0.0, 1.0))
    t_param = np.linspace(0.0, 1.0, n_pts)
    if clump_s > 1e-4:
        guide_copies = raw_strands[lock_reps].copy()
        for i in range(n_strands):
            li = int(lock_ids[i])
            if i == int(lock_reps[li]):
                continue
            len_ratio = float(np.clip(target_lens[i] / max(0.65 * head_w, 1e-4), 0.18, 1.0))
            w_prof = (clump_s * len_ratio) * (t_param ** 1.45)
            g_pts = guide_copies[li]
            root_delta = raw_strands[i, 0] - g_pts[0]
            target_curve = g_pts + root_delta[None, :] * (1.0 - 0.68 * w_prof)[:, None]
            raw_strands[i] = raw_strands[i] * (1.0 - w_prof)[:, None] + target_curve * w_prof[:, None]

    # Organic Curl & Flyaway Frizz (lock-coherent wave phase + smooth tip-weighted flyaway).
    curl_a = float(max(0.0, curl_amplitude))
    curl_f = float(max(0.0, curl_frequency))
    frizz = float(max(0.0, frizz_strength))
    if curl_a > 1e-6 or frizz > 1e-6:
        lock_phases = rng.uniform(0.0, 2.0 * math.pi, size=len(lock_reps))
        for i in range(n_strands):
            tang = raw_strands[i, -1] - raw_strands[i, 0]
            tn = float(np.linalg.norm(tang))
            tang = tang / tn if tn > 1e-7 else np.array([0.0, 0.0, -1.0])
            up = np.array([0.0, 1.0, 0.0]) if abs(tang[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
            b1 = np.cross(tang, up)
            b1 /= max(float(np.linalg.norm(b1)), 1e-9)
            b2 = np.cross(tang, b1)
            phase = float(lock_phases[int(lock_ids[i])]) + float(rng.uniform(-0.35, 0.35))
            if curl_a > 1e-6:
                ang = phase + t_param * curl_f * 2.0 * math.pi
                env = curl_a * (t_param ** 1.25)
                raw_strands[i, 1:] += (
                    b1[None, :] * (np.cos(ang[1:]) * env[1:])[:, None]
                    + b2[None, :] * (np.sin(ang[1:]) * env[1:])[:, None]
                )
            if frizz > 1e-6:
                noise = rng.normal(0.0, 1.0, size=(n_pts - 1, 3)) * (frizz * (t_param[1:] ** 1.2))[:, None]
                raw_strands[i, 1:] += noise

    # Smooth curves slightly before & during head+bust collision push-out.
    raw_strands = _smooth_strands_interior(raw_strands, weight=0.32, passes=2)
    col_v = gz_info["scalp_verts"] if collision_verts is None else np.asarray(collision_verts, dtype=np.float64)
    col_t = gz_info["scalp_tris"] if collision_tris is None else np.asarray(collision_tris, dtype=np.int32)
    strands, pushed = resolve_bust_collisions(
        raw_strands, col_v, col_t, collision_margin=collision_margin, cranial_center=center, passes=3,
    )

    lengths = np.sum(np.linalg.norm(strands[:, 1:, :] - strands[:, :-1, :], axis=2), axis=1)
    return {
        "strands": strands,
        "macro_lock_ids": lock_ids,
        "macro_lock_reps": lock_reps,
        "zone_ids": zone_ids,
        "strand_colors": strand_colors,
        "strand_lengths": lengths,
        "collision_pushes": int(pushed),
        "unique_locks": int(len(np.unique(lock_ids))),
    }


# ---------------------------------------------------------------------------
# Real-Time Game Hair Cards Tessellation (from Macro-Locks & Sub-Strands)
# ---------------------------------------------------------------------------

def build_hair_cards_geometry(strands, macro_lock_ids, cranial_center, card_width=0.018,
                              strand_colors=None, max_cards=256):
    """Build clean UV-mapped, root-to-tip tapered curved quad ribbons for game engines."""
    n_s, n_p, _ = strands.shape
    if n_s == 0 or n_p < 2:
        return np.zeros((0, 3)), np.zeros((0, 4), dtype=np.int32), np.zeros((0, 2)), np.zeros((0, 3))

    k_pick = min(n_s, max(4, int(max_cards)))
    if k_pick < n_s:
        step = n_s / float(k_pick)
        pick = [int(i * step) for i in range(k_pick)]
    else:
        pick = list(range(n_s))

    center = np.asarray(cranial_center, dtype=np.float64)
    w_base = float(max(0.001, card_width))
    t_arr = np.linspace(0.0, 1.0, n_p)
    w_prof = w_base * (0.75 + 0.35 * np.sin(math.pi * t_arr)) * (1.0 - 0.82 * (t_arr ** 2.0))
    w_prof = np.maximum(w_prof, w_base * 0.08)

    verts_list = []
    quads_list = []
    uvs_list = []
    fcol_list = []
    v_offset = 0

    for idx in pick:
        pts = strands[idx]
        col = strand_colors[idx] if strand_colors is not None else np.array([0.18, 0.11, 0.07])
        tangs = np.zeros_like(pts)
        tangs[0] = pts[1] - pts[0]
        tangs[-1] = pts[-1] - pts[-2]
        if n_p > 2:
            tangs[1:-1] = pts[2:] - pts[:-2]
        tn = np.linalg.norm(tangs, axis=1)
        tangs = np.divide(tangs, np.maximum(tn[:, None], 1e-8))

        # Compute consistent outward radial axis from the horizontal (XY) cranial axis to prevent crown twist!
        sides = np.zeros((n_p, 3), dtype=np.float64)
        prev_side = None
        for k in range(n_p):
            out_v = pts[k] - center
            on = float(np.linalg.norm(out_v))
            out_v = out_v / on if on > 1e-7 else np.array([0.0, -1.0, 0.0])
            side = np.cross(tangs[k], out_v)
            sn = float(np.linalg.norm(side))
            if sn < 0.15:
                # Near crown/pole where tangent aligns with radial vector: use smooth fallback axis.
                alt = prev_side if prev_side is not None else np.array([1.0, 0.0, 0.0])
                side = alt - float(np.dot(alt, tangs[k])) * tangs[k]
                sn = float(np.linalg.norm(side))
                if sn < 1e-6:
                    side = np.cross(tangs[k], np.array([0.0, 1.0, 0.0]))
                    sn = max(float(np.linalg.norm(side)), 1e-9)
            side /= sn
            if prev_side is not None:
                if float(np.dot(side, prev_side)) < 0.0:
                    side = -side
                # Smooth ribbon twist across segments.
                side = 0.65 * side + 0.35 * prev_side
                side -= float(np.dot(side, tangs[k])) * tangs[k]
                side /= max(float(np.linalg.norm(side)), 1e-9)
            prev_side = side
            sides[k] = side

        for k in range(n_p):
            hw = 0.5 * float(w_prof[k])
            verts_list.append(pts[k] - sides[k] * hw)
            verts_list.append(pts[k] + sides[k] * hw)

        for k in range(n_p - 1):
            a = v_offset + 2 * k
            b = a + 1
            c = a + 3
            d = a + 2
            quads_list.append((a, b, c, d))
            v0, v1 = float(t_arr[k]), float(t_arr[k + 1])
            uvs_list.extend([(0.0, v0), (1.0, v0), (1.0, v1), (0.0, v1)])
            fcol_list.append(col)
        v_offset += 2 * n_p

    return (
        np.asarray(verts_list, dtype=np.float64),
        np.asarray(quads_list, dtype=np.int32),
        np.asarray(uvs_list, dtype=np.float64),
        np.asarray(fcol_list, dtype=np.float64),
    )
