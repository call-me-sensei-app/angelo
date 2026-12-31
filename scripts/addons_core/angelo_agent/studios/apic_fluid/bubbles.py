# SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural 3-part non-spherical Surface Bubbles & Micro-Foam Specks solver (pure NumPy, cross-platform).

Generates animated or static surface bubble meshes riding on rising liquid surfaces:
  - ``part == 0``: Crema / foam collar meniscus ring at liquid interface
  - ``part == 1``: Concave wet bowl underneath bubble
  - ``part == 2``: Translucent spherical-cap Fresnel bubble dome (clear glossy film)
With radial outward advection from stream impact, wall meniscus attraction, gentle azimuthal
swirl, pairwise non-overlap repulsion, smooth growth easing, and stochastic pop/respawn.
"""

import math
import numpy as np


def _smoothstep(a, b, x):
    denom = b - a
    if abs(denom) < 1e-12:
        return np.where(x >= b, 1.0, 0.0).astype(np.float32)
    t = np.clip((x - a) / denom, 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def _vessel_inner_radius(z_m, container_rings, fallback_radius_m):
    if not container_rings or len(container_rings) < 2:
        return float(fallback_radius_m)
    if z_m <= container_rings[0][2]:
        return float(container_rings[0][0])
    if z_m >= container_rings[-1][2]:
        return float(container_rings[-1][0])
    for idx in range(len(container_rings) - 1):
        r0, _ro0, z0 = container_rings[idx]
        r1, _ro1, z1 = container_rings[idx + 1]
        if z0 <= z_m <= z1:
            t = (z_m - z0) / max(1e-7, z1 - z0)
            return float(r0 + t * (r1 - r0))
    return float(fallback_radius_m)


def _bubble_unit_template(segments=12, include_dome=True):
    """Build unit-radius 3-part bubble template (part 0 collar, part 1 bowl, part 2 spherical-cap dome)."""
    seg = max(6, int(segments))
    ang = np.linspace(0.0, 2.0 * math.pi, seg, endpoint=False, dtype=np.float32)
    ca, sa = np.cos(ang), np.sin(ang)

    verts = []
    parts = []
    tris = []

    def _add_ring(r_val, z_val):
        start = len(verts)
        for i in range(seg):
            verts.append((float(r_val * ca[i]), float(r_val * sa[i]), float(z_val)))
        return start

    def _stitch_rings(r_a, r_b, part_id, flip=False):
        # Outward/upward (+Z / +r) CCW winding consistent with apex & bowl fans.
        for i in range(seg):
            j = (i + 1) % seg
            a0, a1 = r_a + i, r_a + j
            b0, b1 = r_b + i, r_b + j
            if flip:
                tris.append((a0, b0, b1))
                tris.append((a0, b1, a1))
            else:
                tris.append((a0, a1, b1))
                tris.append((a0, b1, b0))
            parts.extend((part_id, part_id))

    # Part 0: outer crema/foam meniscus collar (r=1.22 -> 1.00, z=-0.04 -> +0.08)
    r0 = _add_ring(1.22, -0.04)
    r1 = _add_ring(1.06, 0.04)
    r2 = _add_ring(0.96, 0.08)
    _stitch_rings(r0, r1, 0)
    _stitch_rings(r1, r2, 0)

    # Part 1: inner wet concave depression bowl (upward-facing +Z normals)
    r3 = _add_ring(0.60, -0.04)
    center_bowl = len(verts)
    verts.append((0.0, 0.0, -0.10))
    _stitch_rings(r2, r3, 1)
    for i in range(seg):
        j = (i + 1) % seg
        tris.append((r3 + i, r3 + j, center_bowl))
        parts.append(1)

    # Part 2: translucent spherical-cap Fresnel dome (only for large hero bubbles)
    if include_dome:
        d0 = _add_ring(0.95, 0.06)
        d1 = _add_ring(0.84, 0.42)
        d2 = _add_ring(0.56, 0.72)
        d3 = _add_ring(0.24, 0.88)
        apex = len(verts)
        verts.append((0.0, 0.0, 0.94))
        _stitch_rings(d0, d1, 2)
        _stitch_rings(d1, d2, 2)
        _stitch_rings(d2, d3, 2)
        for i in range(seg):
            j = (i + 1) % seg
            tris.append((d3 + i, d3 + j, apex))
            parts.append(2)

    v_arr = np.asarray(verts, dtype=np.float32)
    t_arr = np.asarray(tris, dtype=np.int32)
    p_face = np.asarray(parts, dtype=np.int32)
    # Derive per-vertex part ID (highest part index touching vertex -> crisp dome/collar boundary).
    p_vert = np.zeros((len(verts),), dtype=np.int32)
    for tri, pid in zip(t_arr, p_face):
        for vi in tri:
            if pid > p_vert[vi]:
                p_vert[vi] = pid
    return v_arr, t_arr, p_vert


def simulate_surface_bubbles_sequence(
    pool_levels_z,
    *,
    fps=24.0,
    center_xy=(0.0, 0.0),
    impact_xy=(0.0, 0.0),
    pool_radius_m=0.025,
    container_rings=(),
    large_count=95,
    speck_count=320,
    min_level_z=None,
    pool_valid_mask=None,
    seed=41,
):
    """Simulate animated 3-part surface bubbles & fine specks riding on ``pool_levels_z[f]``.

    Returns list of per-frame dicts with ``verts``, ``tris``, ``part``, ``rad``, ``tone``, ``dark``, ``fresh``.
    """
    levels = [float(z) for z in pool_levels_z]
    if not levels:
        return []
    rng = np.random.default_rng(int(seed))
    dt = 1.0 / max(1.0, float(fps))
    cx, cy = float(center_xy[0]), float(center_xy[1])
    ix, iy = float(impact_xy[0]), float(impact_xy[1])
    n_large = max(4, min(400, int(large_count)))
    n_speck = max(0, min(1200, int(speck_count)))
    n_tot = n_large + n_speck

    # Stationary or single-frame pools emit immediately; rising pours wait until liquid forms a pool.
    z_span = max(levels) - min(levels)
    if min_level_z is not None:
        spawn_thresh = float(min_level_z)
    elif z_span > 0.001:
        spawn_thresh = min(levels) + 0.0005
    else:
        spawn_thresh = min(levels) - 1e-6

    # Target radii scaled cleanly to container size (at r=25mm -> large 0.3..2.2mm, specks 0.12..0.30mm).
    scale_ref = max(0.005, float(pool_radius_m)) / 0.025
    target_r = np.empty(n_tot, dtype=np.float32)
    target_r[:n_large] = np.clip(rng.lognormal(mean=-0.35, sigma=0.52, size=n_large), 0.30, 2.35) * 0.001 * scale_ref
    if n_speck > 0:
        target_r[n_large:] = rng.uniform(0.11, 0.30, size=n_speck) * 0.001 * scale_ref

    # State arrays
    bx = np.zeros(n_tot, dtype=np.float32)
    by = np.zeros(n_tot, dtype=np.float32)
    cur_r = np.zeros(n_tot, dtype=np.float32)
    alive = np.zeros(n_tot, dtype=bool)
    life = np.zeros(n_tot, dtype=np.float32)
    max_life = (rng.exponential(scale=8.5, size=n_tot) + 2.0).astype(np.float32)
    tone = rng.uniform(0.25, 0.95, size=n_tot).astype(np.float32)
    dark = rng.uniform(0.05, 0.55, size=n_tot).astype(np.float32)
    swirl_dir = rng.choice(np.array([-1.0, 1.0], dtype=np.float32), size=n_tot)

    tpl_lv, tpl_lt, tpl_lp = _bubble_unit_template(segments=12, include_dome=True)
    tpl_sv, tpl_st, tpl_sp = _bubble_unit_template(segments=8, include_dome=False)

    def _spawn(mask_idx, z_now):
        cnt = int(len(mask_idx))
        if cnt == 0:
            return
        w_r = max(0.004, _vessel_inner_radius(z_now, container_rings, pool_radius_m))
        ang = rng.uniform(0.0, 2.0 * math.pi, size=cnt).astype(np.float32)
        rad = (rng.uniform(0.08, 0.42, size=cnt) * w_r).astype(np.float32)
        bx[mask_idx] = ix + rad * np.cos(ang)
        by[mask_idx] = iy + rad * np.sin(ang)
        cur_r[mask_idx] = target_r[mask_idx] * 0.15
        alive[mask_idx] = True
        life[mask_idx] = 0.0
        max_life[mask_idx] = (rng.exponential(scale=8.5, size=cnt) + 2.0).astype(np.float32)

    frames_out = []
    for fi, z_now in enumerate(levels):
        w_r = max(0.004, _vessel_inner_radius(z_now, container_rings, pool_radius_m))
        frame_has_pool = (
            bool(pool_valid_mask[fi])
            if (pool_valid_mask is not None and fi < len(pool_valid_mask))
            else (z_now >= spawn_thresh)
        )

        if frame_has_pool:
            dead_idx = np.nonzero(~alive)[0]
            if len(dead_idx) > 0:
                # Single-frame pools spawn full bubble layer immediately; multi-frame pours stagger organically.
                if len(levels) == 1:
                    quota = len(dead_idx)
                else:
                    quota = max(4, len(dead_idx) // max(1, 10 - min(9, fi)))
                _spawn(dead_idx[:quota], z_now)

        act = np.nonzero(alive)[0]
        if len(act) > 0:
            # 1. Radial outward flow from impact point + wall meniscus attraction + azimuthal swirl.
            dx_i = bx[act] - ix
            dy_i = by[act] - iy
            q = np.sqrt(dx_i * dx_i + dy_i * dy_i) + 1e-6
            ux_i, uy_i = dx_i / q, dy_i / q
            out_spd = (0.024 * scale_ref) * np.exp(-q / max(0.003, 0.009 * scale_ref))

            dx_c = bx[act] - cx
            dy_c = by[act] - cy
            rc = np.sqrt(dx_c * dx_c + dy_c * dy_c) + 1e-6
            ux_c, uy_c = dx_c / rc, dy_c / rc
            wall_gap = np.maximum(0.0, w_r - rc)
            wall_pull = (0.005 * scale_ref) * _smoothstep(0.011 * scale_ref, 0.001 * scale_ref, wall_gap)
            swirl_spd = (0.004 * scale_ref) * swirl_dir[act]

            bx[act] += dt * (ux_i * out_spd + ux_c * wall_pull - uy_c * swirl_spd)
            by[act] += dt * (uy_i * out_spd + uy_c * wall_pull + ux_c * swirl_spd)

            # 2. Pairwise non-overlap repulsion among live hero bubbles (3 iterations).
            act_l = act[act < n_large]
            if len(act_l) > 1:
                px_l = bx[act_l]
                py_l = by[act_l]
                rr_l = cur_r[act_l]
                for _ in range(3):
                    ddx = px_l[:, None] - px_l[None, :]
                    ddy = py_l[:, None] - py_l[None, :]
                    dist = np.sqrt(ddx * ddx + ddy * ddy) + 1e-7
                    min_d = (rr_l[:, None] + rr_l[None, :]) * 1.08
                    ov = np.maximum(0.0, min_d - dist)
                    np.fill_diagonal(ov, 0.0)
                    push_x = np.sum((ddx / dist) * ov * 0.35, axis=1)
                    push_y = np.sum((ddy / dist) * ov * 0.35, axis=1)
                    px_l += push_x
                    py_l += push_y
                bx[act_l] = px_l
                by[act_l] = py_l

            # 3. Clamp smoothly inside vessel inner wall (collar extends to 1.22*r) & ease growth.
            dx_c = bx[act] - cx
            dy_c = by[act] - cy
            rc = np.sqrt(dx_c * dx_c + dy_c * dy_c) + 1e-6
            lim_r = np.maximum(0.001, w_r - cur_r[act] * 1.25)
            over = rc > lim_r
            if np.any(over):
                sc = lim_r[over] / rc[over]
                bx[act[over]] = cx + dx_c[over] * sc
                by[act[over]] = cy + dy_c[over] * sc

            cur_r[act] += (target_r[act] - cur_r[act]) * min(1.0, dt * 6.5)
            life[act] += dt
            popped = act[life[act] >= max_life[act]]
            if len(popped) > 0:
                alive[popped] = False
                cur_r[popped] = 0.0

        # Assemble combined triangle mesh + primvars for this frame.
        act = np.nonzero(alive & (cur_r > 1e-5))[0]
        if len(act) == 0:
            frames_out.append({
                "verts": np.zeros((0, 3), dtype=np.float32),
                "tris": np.zeros((0, 3), dtype=np.int32),
                "part": np.zeros((0,), dtype=np.int32),
                "rad": np.zeros((0,), dtype=np.float32),
                "tone": np.zeros((0,), dtype=np.float32),
                "dark": np.zeros((0,), dtype=np.float32),
                "fresh": np.zeros((0,), dtype=np.float32),
                "bubble_count": 0,
            })
            continue

        act_l = act[act < n_large]
        act_s = act[act >= n_large]
        v_chunks, t_chunks, p_chunks = [], [], []
        r_chunks, tone_chunks, dark_chunks, fresh_chunks = [], [], [], []
        v_off = 0

        def _append_group(ids, tv, tt, tp):
            nonlocal v_off
            if len(ids) == 0:
                return
            m = len(ids)
            nv = len(tv)
            r_g = cur_r[ids][:, None, None]
            centers = np.stack([bx[ids], by[ids], np.full(m, z_now, dtype=np.float32)], axis=-1)[:, None, :]
            v_world = (tv[None, :, :] * r_g + centers).reshape((-1, 3)).astype(np.float32)
            t_idx = (tt[None, :, :] + (np.arange(m, dtype=np.int32) * nv + v_off)[:, None, None]).reshape((-1, 3))
            v_off += m * nv
            v_chunks.append(v_world)
            t_chunks.append(t_idx)
            p_chunks.append(np.tile(tp, m))
            r_chunks.append(np.repeat(cur_r[ids], nv))
            tone_chunks.append(np.repeat(tone[ids], nv))
            dark_chunks.append(np.repeat(dark[ids], nv))
            dist_imp = np.hypot(bx[ids] - ix, by[ids] - iy)
            fr = np.exp(-dist_imp / max(0.004, w_r * 0.65)).astype(np.float32)
            fresh_chunks.append(np.repeat(fr, nv))

        _append_group(act_l, tpl_lv, tpl_lt, tpl_lp)
        _append_group(act_s, tpl_sv, tpl_st, tpl_sp)

        frames_out.append({
            "verts": np.concatenate(v_chunks, axis=0),
            "tris": np.concatenate(t_chunks, axis=0),
            "part": np.concatenate(p_chunks, axis=0),
            "rad": np.concatenate(r_chunks, axis=0),
            "tone": np.concatenate(tone_chunks, axis=0),
            "dark": np.concatenate(dark_chunks, axis=0),
            "fresh": np.concatenate(fresh_chunks, axis=0),
            "bubble_count": int(len(act)),
        })

    return frames_out
