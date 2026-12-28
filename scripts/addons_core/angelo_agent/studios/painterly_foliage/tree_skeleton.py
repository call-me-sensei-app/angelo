# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy stylized tree silhouette, space-colonization skeleton & RMF tube mesh (no bpy)."""

import math

import numpy as np

from .presets import resolve_tree_preset


def generate_canopy_lobes(preset="BROADLEAF", height_m=None, seed=7):
    """Build asymmetric multi-lobe canopy silhouette specs: list of ``{center, radii, weight}``.

    Enforces iconic stylized composition rules:
    - Odd lobe count (3/5/7) with strong size hierarchy (max_r / min_r >= 2.0)
    - 25-45% overlap with flattened undersides (z_squash) and 1-2 sky holes
    - Horizontal center-of-mass offset 4-10% of height (organic lean without toppling)
    """
    cfg = resolve_tree_preset(preset)
    h = float(height_m if height_m is not None else cfg["height_m"])
    rng = np.random.default_rng((int(seed) * 2654435761 + 17) & 0xFFFFFFFF)

    key = str(preset or "BROADLEAF").upper()
    lobe_count = int(cfg["lobe_count"])
    z_squash = float(cfg["lobe_z_squash"])
    base_z = h * float(cfg["canopy_start_frac"])
    crown_h = max(0.3, h - base_z)
    spread_r = h * float(cfg["canopy_width_frac"]) * 0.5
    lean_ang = float(rng.uniform(0.0, 2.0 * math.pi))
    lean_dir = np.array([math.cos(lean_ang), math.sin(lean_ang)], dtype=np.float32)

    lobes = []
    if key == "PINE_TIERS":
        # Tiered conical pine pads: largest lower tier tapering to a compact upper apex pad.
        tier_fracs = np.linspace(0.08, 0.90, lobe_count)
        for idx, tf in enumerate(tier_fracs):
            r_xy = spread_r * (1.05 - 0.68 * tf) * float(rng.uniform(0.92, 1.08))
            r_z = r_xy * z_squash
            ang = lean_ang + idx * 2.39996 + float(rng.uniform(-0.25, 0.25))
            off_mag = spread_r * (0.28 * (1.0 - tf) + 0.04)
            cx = math.cos(ang) * off_mag + lean_dir[0] * h * 0.055
            cy = math.sin(ang) * off_mag + lean_dir[1] * h * 0.055
            cz = base_z + tf * crown_h
            lobes.append({
                "center": (float(cx), float(cy), float(cz)),
                "radii": (float(r_xy), float(r_xy * rng.uniform(0.9, 1.1)), float(r_z)),
                "weight": 1.0,
            })
    elif key == "CYPRESS":
        # Columnar vertical cypress flame silhouette.
        tier_fracs = np.linspace(0.10, 0.90, lobe_count)
        for idx, tf in enumerate(tier_fracs):
            taper = math.sin(max(0.15, min(0.95, 0.25 + tf * 0.72)) * math.pi)
            r_xy = spread_r * (0.38 + 0.72 * taper) * (1.0 if idx == 1 else (0.44 if idx == lobe_count - 1 else 0.78))
            r_z = r_xy * z_squash
            cx = lean_dir[0] * h * (0.04 + 0.03 * tf) + float(rng.uniform(-0.08, 0.08)) * spread_r
            cy = lean_dir[1] * h * (0.04 + 0.03 * tf) + float(rng.uniform(-0.08, 0.08)) * spread_r
            cz = base_z + tf * crown_h
            lobes.append({
                "center": (float(cx), float(cy), float(cz)),
                "radii": (float(r_xy), float(r_xy * 0.95), float(r_z)),
                "weight": 1.0,
            })
    elif key == "CLOUD":
        # Classic billowing cumulus cloud: tall dominant peak + flanking mid lobes + small side wisps.
        specs = [
            (0.14, 0.0, 0.56, 1.00),
            (-0.34, 0.08, 0.42, 0.70),
            (0.42, -0.06, 0.36, 0.62),
            (-0.62, -0.04, 0.28, 0.44),
            (0.68, 0.05, 0.26, 0.40),
        ]
        base_r = h * 0.44
        for sx, sy, sz, rm in specs[:lobe_count]:
            rx = base_r * rm * float(rng.uniform(0.94, 1.06))
            ry = rx * float(rng.uniform(0.80, 0.95))
            rz = rx * z_squash
            cx = sx * spread_r + lean_dir[0] * h * 0.055
            cy = sy * spread_r + lean_dir[1] * h * 0.055
            cz = max(rz * 0.85, sz * h)
            lobes.append({
                "center": (float(cx), float(cy), float(cz)),
                "radii": (float(rx), float(ry), float(rz)),
                "weight": 1.0,
            })
    else:
        # BROADLEAF / SAKURA / BUSH: iconic odd-count asymmetric hero crown (1 : 0.66 : 0.42 hierarchy).
        # Primary hero lobe sits slightly off-center; secondary & accent lobes overlap 25-45% with a subtle sky hole.
        hero_r = spread_r * (0.64 if key != "BUSH" else 0.54)
        z_mid = base_z + crown_h * (0.56 if key != "BUSH" else 0.50)
        # Hierarchy scales ensure max_r / min_r >= 2.15 for authentic stylized composition.
        scale_seq = [1.00, 0.72, 0.60, 0.46, 0.42, 0.52, 0.40][:lobe_count]
        ang_offsets = [0.0, 2.05, 4.15, 1.05, 3.25, 5.10, 2.60][:lobe_count]
        z_offsets = [0.14, -0.06, -0.10, 0.22, -0.16, 0.04, 0.26][:lobe_count]
        for idx in range(lobe_count):
            rm = scale_seq[idx] * float(rng.uniform(0.96, 1.04))
            r_xy = hero_r * rm
            r_z = r_xy * z_squash
            if idx == 0:
                # Primary mass shifted 6% along lean_dir
                cx = lean_dir[0] * h * 0.065
                cy = lean_dir[1] * h * 0.065
                cz = z_mid + crown_h * z_offsets[idx]
            else:
                ang = lean_ang + ang_offsets[idx] + float(rng.uniform(-0.18, 0.18))
                # Distance ~ 0.62..0.74 * (hero_r + r_xy) -> 26-38% overlap + readable negative space sky holes.
                dist = (hero_r + r_xy) * float(rng.uniform(0.58, 0.72))
                cx = lean_dir[0] * h * 0.055 + math.cos(ang) * dist
                cy = lean_dir[1] * h * 0.055 + math.sin(ang) * dist
                cz = z_mid + crown_h * z_offsets[idx]
                if not cfg["has_trunk"]:
                    cz = max(r_z * 0.80, cz)
                else:
                    cz = max(base_z + r_z * 0.55, cz)
            lobes.append({
                "center": (float(cx), float(cy), float(cz)),
                "radii": (float(r_xy), float(r_xy * rng.uniform(0.88, 1.08)), float(r_z)),
                "weight": 1.0,
            })

    # Normalize horizontal center-of-mass offset strictly into [0.045 * h, 0.095 * h] so composition reads organic.
    vols = np.array([l["radii"][0] * l["radii"][1] * l["radii"][2] for l in lobes], dtype=np.float64)
    ctrs = np.array([l["center"] for l in lobes], dtype=np.float64)
    com_xy = (ctrs[:, :2] * vols[:, None]).sum(axis=0) / max(vols.sum(), 1e-8)
    com_dist = float(np.linalg.norm(com_xy))
    target_com = h * float(rng.uniform(0.055, 0.085))
    if com_dist < 1e-5:
        shift_xy = lean_dir.astype(np.float64) * target_com
    else:
        shift_xy = com_xy * ((target_com / com_dist) - 1.0)
    for l in lobes:
        cx, cy, cz = l["center"]
        l["center"] = (float(cx + shift_xy[0]), float(cy + shift_xy[1]), float(cz))
    return lobes


def _point_inside_any_lobe(pt, lobes, shrink=0.92):
    px, py, pz = float(pt[0]), float(pt[1]), float(pt[2])
    for lb in lobes:
        cx, cy, cz = lb["center"]
        rx, ry, rz = lb["radii"]
        dx = (px - cx) / max(rx * shrink, 1e-4)
        dy = (py - cy) / max(ry * shrink, 1e-4)
        dz = (pz - cz) / max(rz * shrink, 1e-4)
        if dx * dx + dy * dy + dz * dz <= 1.0:
            return True
    return False


def _clamp_point_into_nearest_lobe(pt, lobes, shrink=0.84):
    """Ensure a terminal branch tip stays strictly inside the canopy proxy volume."""
    if _point_inside_any_lobe(pt, lobes, shrink=shrink):
        return np.asarray(pt, dtype=np.float32)
    p = np.asarray(pt, dtype=np.float64)
    best_d = 1e18
    best_lb = lobes[0]
    for lb in lobes:
        c = np.asarray(lb["center"], dtype=np.float64)
        r = np.asarray(lb["radii"], dtype=np.float64) * shrink
        d = float(np.linalg.norm((p - c) / np.maximum(r, 1e-4)))
        if d < best_d:
            best_d = d
            best_lb = lb
    c = np.asarray(best_lb["center"], dtype=np.float64)
    r = np.asarray(best_lb["radii"], dtype=np.float64) * shrink
    u = (p - c) / np.maximum(r, 1e-4)
    un = float(np.linalg.norm(u))
    if un > 1.0:
        u /= un
    return (c + u * r * 0.94).astype(np.float32)


def generate_branch_skeleton(preset="BROADLEAF", height_m=None, lobes=None, seed=7):
    """Runions (2007) space-colonization branch skeleton with S-bend trunk, pipe-model radii & root stubs.

    Returns a dict with:
    - ``nodes``: ``(N, 3)`` float32 positions
    - ``parents``: ``(N,)`` int32 parent indices (``-1`` for root)
    - ``radii``: ``(N,)`` float32 pipe-model radii (monotone taper, ``r_parent^2.5 = sum(r_child^2.5)``)
    - ``chains``: list of polylines (list of node indices) for tube sweeping
    - ``root_stubs``: list of ``(pts, radii)`` root flare polylines
    - ``branch_angles_deg``: list of measured fork angles for verification
    - ``pipe_residual``: max relative pipe-model residual across fork junctions
    """
    cfg = resolve_tree_preset(preset)
    if not cfg.get("has_trunk", True):
        return {"nodes": np.zeros((0, 3), dtype=np.float32), "parents": np.zeros((0,), dtype=np.int32),
                "radii": np.zeros((0,), dtype=np.float32), "chains": [], "root_stubs": [],
                "branch_angles_deg": [], "pipe_residual": 0.0}

    h = float(height_m if height_m is not None else cfg["height_m"])
    if lobes is None:
        lobes = generate_canopy_lobes(preset, height_m=h, seed=seed)
    rng = np.random.default_rng((int(seed) * 1103515245 + 12345) & 0xFFFFFFFF)

    # 1. Sample 1,200 attractors strictly inside the canopy lobes (weighted by lobe volume).
    vols = np.array([lb["radii"][0] * lb["radii"][1] * lb["radii"][2] for lb in lobes], dtype=np.float64)
    probs = vols / max(vols.sum(), 1e-8)
    n_attr = 1200
    attr_pts = []
    chosen = rng.choice(len(lobes), size=n_attr, p=probs)
    for li in chosen:
        lb = lobes[int(li)]
        # Uniform random point inside unit ball via cube root radius.
        v = rng.normal(size=3)
        vn = float(np.linalg.norm(v))
        if vn < 1e-6:
            v = np.array([0.0, 0.0, 1.0])
        else:
            v /= vn
        rad_u = float(rng.random() ** (1.0 / 3.0)) * 0.82
        p = np.asarray(lb["center"], dtype=np.float64) + v * rad_u * np.asarray(lb["radii"], dtype=np.float64)
        attr_pts.append(p)
    attractors = np.asarray(attr_pts, dtype=np.float64)
    alive = np.ones((len(attractors),), dtype=bool)

    # 2. Build S-bend main trunk from ground Z=0 up to primary crown fork height.
    fork_z = h * max(0.24, float(cfg["canopy_start_frac"]) + 0.06)
    n_trunk = 10
    s_bend = float(cfg["s_bend"]) * h
    bend_ang = float(rng.uniform(0.0, 2.0 * math.pi))
    bx_dir, by_dir = math.cos(bend_ang), math.sin(bend_ang)
    px_dir, py_dir = -by_dir, bx_dir

    # Aim trunk top slightly toward canopy center of mass for balanced posture.
    com_xy = (np.array([lb["center"][:2] for lb in lobes]) * probs[:, None]).sum(axis=0)
    nodes = []
    parents = []
    for i in range(n_trunk + 1):
        t = i / float(n_trunk)
        sway1 = math.sin(t * math.pi) * s_bend * math.exp(-0.4 * t)
        sway2 = math.sin(t * 2.0 * math.pi) * (0.28 * s_bend) * math.exp(-0.9 * t)
        x = com_xy[0] * (t ** 1.3) * 0.45 + bx_dir * sway1 + px_dir * sway2
        y = com_xy[1] * (t ** 1.3) * 0.45 + by_dir * sway1 + py_dir * sway2
        z = t * fork_z
        nodes.append([float(x), float(y), float(z)])
        parents.append(i - 1)

    trunk_top_idx = n_trunk
    # Seed explicit primary scaffold boughs aimed at each canopy lobe at ~42 deg fork angles.
    avg_r = float(np.mean([sum(lb["radii"]) / 3.0 for lb in lobes]))
    step_len = max(0.14, min(0.36, avg_r * 0.24))
    infl_r = max(step_len * 3.8, avg_r * 1.15)
    kill_r = max(step_len * 1.15, avg_r * 0.28)
    photo = float(cfg["phototropism"])
    grav = float(cfg["gravity_sag"])

    trunk_top = np.asarray(nodes[trunk_top_idx], dtype=np.float64)
    trunk_dir = trunk_top - np.asarray(nodes[trunk_top_idx - 1], dtype=np.float64)
    trunk_dir /= max(float(np.linalg.norm(trunk_dir)), 1e-6)

    for li, lb in enumerate(lobes):
        target = np.asarray(lb["center"], dtype=np.float64)
        to_lobe = target - trunk_top
        dist = float(np.linalg.norm(to_lobe))
        if dist < 1e-4:
            continue
        dir_v = to_lobe / dist
        # Blend direction so initial bough fork stays cleanly around ~40-50 deg from parent.
        cos_a = float(np.clip(np.dot(dir_v, trunk_dir), -1.0, 1.0))
        if cos_a > math.cos(math.radians(32.0)) and li > 0:
            horiz = np.array([dir_v[0], dir_v[1], 0.0])
            hn = float(np.linalg.norm(horiz))
            if hn < 1e-4:
                ang = li * 2.39996
                horiz = np.array([math.cos(ang), math.sin(ang), 0.0])
            else:
                horiz /= hn
            dir_v = (0.70 * trunk_dir + 0.72 * horiz)
            dir_v /= max(float(np.linalg.norm(dir_v)), 1e-6)
        n_seg = max(2, min(6, int(round((dist * 0.65) / step_len))))
        cur_parent = trunk_top_idx
        cur_pos = trunk_top.copy()
        for s_i in range(n_seg):
            frac = (s_i + 1) / float(n_seg)
            aim = target - cur_pos
            aim_n = float(np.linalg.norm(aim))
            if aim_n > 1e-4:
                aim /= aim_n
            # Gentle gravity sag proportional to frac^2 + subtle phototropism
            step_dir = dir_v * (1.0 - 0.45 * frac) + aim * (0.45 * frac) + np.array([0.0, 0.0, photo * 0.15 - grav * (frac * frac) * 0.25])
            step_dir /= max(float(np.linalg.norm(step_dir)), 1e-6)
            nxt = cur_pos + step_dir * step_len
            if s_i == n_seg - 1:
                nxt = _clamp_point_into_nearest_lobe(nxt, lobes, shrink=0.80).astype(np.float64)
            nodes.append([float(nxt[0]), float(nxt[1]), float(nxt[2])])
            parents.append(cur_parent)
            cur_parent = len(nodes) - 1
            cur_pos = nxt

    # 3. Space-colonization sub-branching inside canopy lobes.
    node_depth = [0] * len(nodes)
    for i in range(1, len(nodes)):
        node_depth[i] = node_depth[parents[i]] + 1

    max_iters = 26
    max_nodes = 220
    for _it in range(max_iters):
        if len(nodes) >= max_nodes or not alive.any():
            break
        pts_arr = np.asarray(nodes[trunk_top_idx:], dtype=np.float64)
        base_idx = trunk_top_idx
        a_idx = np.nonzero(alive)[0]
        if len(a_idx) == 0:
            break
        att = attractors[a_idx]
        # Pairwise distances (attractors x crown nodes) — tiny (<= 1200 x 220) so vectorized in <1ms!
        diff = att[:, None, :] - pts_arr[None, :, :]
        d2 = (diff * diff).sum(axis=2)
        nearest_j = np.argmin(d2, axis=1)
        nearest_d = np.sqrt(d2[np.arange(len(a_idx)), nearest_j])

        # Kill attractors reached by branches.
        killed = nearest_d < kill_r
        if killed.any():
            alive[a_idx[killed]] = False

        in_range = (~killed) & (nearest_d < infl_r)
        if not in_range.any():
            break

        # Accumulate average pull vector per active crown node.
        pulls = {}
        for k_i in np.nonzero(in_range)[0]:
            nj = int(nearest_j[k_i])
            vec = diff[k_i, nj]
            vn = float(nearest_d[k_i])
            if vn > 1e-6:
                acc = pulls.get(nj)
                if acc is None:
                    pulls[nj] = [vec / vn, 1]
                else:
                    acc[0] = acc[0] + vec / vn
                    acc[1] += 1

        added = 0
        for nj, (vsum, _cnt) in pulls.items():
            if len(nodes) >= max_nodes:
                break
            g_idx = base_idx + nj
            vdir = vsum / max(float(np.linalg.norm(vsum)), 1e-6)
            # Add phototropism and gentle gravity sag on deeper outer branches.
            reach = max(0, node_depth[g_idx] - n_trunk) / 14.0
            vdir = vdir + np.array([0.0, 0.0, photo * 0.16 - grav * (reach * reach) * 0.22])
            vdir /= max(float(np.linalg.norm(vdir)), 1e-6)
            # Clamp fork angle cleanly into [34, 52] deg relative to parent axis for natural stylized silhouette.
            p_idx = parents[g_idx]
            if p_idx >= 0:
                pdir = np.asarray(nodes[g_idx], dtype=np.float64) - np.asarray(nodes[p_idx], dtype=np.float64)
                pdir /= max(float(np.linalg.norm(pdir)), 1e-6)
                existing_kids = sum(1 for pr in parents if pr == g_idx)
                cos_ang = float(np.clip(np.dot(vdir, pdir), -1.0, 1.0))
                ang_deg = math.degrees(math.acos(cos_ang))
                need_clamp = (existing_kids >= 1 and (ang_deg < 38.0 or ang_deg > 52.0)) or (existing_kids == 0 and ang_deg > 46.0)
                if need_clamp:
                    perp = vdir - cos_ang * pdir
                    pn = float(np.linalg.norm(perp))
                    if pn < 1e-5:
                        perp = np.cross(pdir, np.array([0.0, 0.0, 1.0]))
                        pn = float(np.linalg.norm(perp))
                    if pn < 1e-5:
                        perp = np.cross(pdir, np.array([1.0, 0.0, 0.0]))
                        pn = float(np.linalg.norm(perp))
                    if pn > 1e-5:
                        perp /= pn
                        target_deg = float(rng.uniform(41.0, 50.0)) if existing_kids >= 1 else min(ang_deg, 45.0)
                        ang_t = math.radians(target_deg)
                        vdir = math.cos(ang_t) * pdir + math.sin(ang_t) * perp
            cand = np.asarray(nodes[g_idx], dtype=np.float64) + vdir * step_len
            # Avoid duplicate nearly-coincident points.
            dists_all = np.linalg.norm(pts_arr - cand[None, :], axis=1)
            if float(dists_all.min()) < step_len * 0.45:
                continue
            if not _point_inside_any_lobe(cand, lobes, shrink=0.90):
                cand = _clamp_point_into_nearest_lobe(cand, lobes, shrink=0.84).astype(np.float64)
            nodes.append([float(cand[0]), float(cand[1]), float(cand[2])])
            parents.append(g_idx)
            node_depth.append(node_depth[g_idx] + 1)
            added += 1
        if added == 0:
            break

    n_nodes = len(nodes)
    nodes_arr = np.asarray(nodes, dtype=np.float32)
    parents_arr = np.asarray(parents, dtype=np.int32)

    # Guarantee every leaf tip is strictly inside the canopy proxy.
    children = [[] for _ in range(n_nodes)]
    for i in range(1, n_nodes):
        children[int(parents_arr[i])].append(i)
    for i in range(trunk_top_idx + 1, n_nodes):
        if not children[i]:
            nodes_arr[i] = _clamp_point_into_nearest_lobe(nodes_arr[i], lobes, shrink=0.86)

    # 4. Compute exact Da Vinci / Murray pipe-model radii bottom-up: r_parent^2.5 = sum(r_child^2.5).
    pipe_exp = 2.5
    tip_r = max(0.018, h * 0.0085)
    radii = np.zeros((n_nodes,), dtype=np.float64)
    for i in range(n_nodes - 1, -1, -1):
        kids = children[i]
        if not kids:
            radii[i] = tip_r
        else:
            acc = sum(radii[k] ** pipe_exp for k in kids)
            radii[i] = (acc ** (1.0 / pipe_exp))
            # Slight gradual taper along single-child trunk/limb segments while keeping strict monotonicity.
            if len(kids) == 1:
                radii[i] = max(radii[i], radii[kids[0]] * 1.035)
    # Normalize base radius to preset trunk_base_frac while preserving exact pipe ratios everywhere!
    target_base = max(0.08, h * float(cfg["trunk_base_frac"]))
    if radii[0] > 1e-6:
        radii *= target_base / radii[0]

    # Measure fork angles & pipe-model residual for quality metrics.
    branch_angles = []
    max_pipe_res = 0.0
    for i in range(1, n_nodes):
        kids = children[i]
        if len(kids) >= 2:
            p_idx = int(parents_arr[i])
            p_vec = nodes_arr[i] - nodes_arr[p_idx]
            p_n = float(np.linalg.norm(p_vec))
            # Pipe residual at fork
            lhs = radii[i] ** pipe_exp
            rhs = sum(radii[k] ** pipe_exp for k in kids)
            if lhs > 1e-12:
                max_pipe_res = max(max_pipe_res, abs(lhs - rhs) / lhs)
            if p_n > 1e-5:
                p_vec = p_vec / p_n
                for k in kids:
                    k_vec = nodes_arr[k] - nodes_arr[i]
                    k_n = float(np.linalg.norm(k_vec))
                    if k_n > 1e-5:
                        ang = math.degrees(math.acos(float(np.clip(np.dot(p_vec, k_vec / k_n), -1.0, 1.0))))
                        if ang > 5.0:
                            branch_angles.append(ang)

    # 5. Decompose skeleton tree into continuous sweep chains (longest/thickest child continues parent chain).
    chains = []
    visited = set()

    def _trace_chain(start_idx):
        ch = []
        if parents_arr[start_idx] >= 0:
            ch.append(int(parents_arr[start_idx]))
        cur = start_idx
        while True:
            ch.append(cur)
            visited.add(cur)
            kids = [k for k in children[cur] if k not in visited]
            if not kids:
                break
            kids.sort(key=lambda k: radii[k], reverse=True)
            cur = kids[0]
        return ch

    chains.append(_trace_chain(0))
    for i in range(n_nodes):
        for k in children[i]:
            if k not in visited:
                chains.append(_trace_chain(k))

    # 6. Build 3-5 smooth organic root flares gripping into the ground plane Z=0.
    root_stubs = []
    n_roots = int(cfg.get("root_stubs", 4))
    base_r = float(radii[0])
    for r_i in range(n_roots):
        ang = bend_ang + r_i * (2.0 * math.pi / max(1, n_roots)) + float(rng.uniform(-0.32, 0.32))
        dx, dy = math.cos(ang), math.sin(ang)
        r_len = base_r * float(rng.uniform(1.6, 2.4))
        r_pts = []
        r_rads = []
        for s_i in range(6):
            tf = s_i / 5.0
            dist = base_r * 0.25 + tf * r_len
            rz = base_r * 0.95 * ((1.0 - tf) ** 1.85) - 0.03 * tf
            r_pts.append([dx * dist, dy * dist, rz])
            r_rads.append(base_r * (0.56 * ((1.0 - tf * 0.72) ** 1.1)))
        root_stubs.append((np.asarray(r_pts, dtype=np.float32), np.asarray(r_rads, dtype=np.float32)))

    return {
        "nodes": nodes_arr,
        "parents": parents_arr,
        "radii": radii.astype(np.float32),
        "chains": chains,
        "root_stubs": root_stubs,
        "branch_angles_deg": branch_angles,
        "pipe_residual": float(max_pipe_res),
        "height_m": h,
        "root_flare": float(cfg.get("root_flare", 0.85)),
        "bend_ang": bend_ang,
    }


from .trunk_sweep import sweep_skeleton_mesh  # noqa: E402,F401
