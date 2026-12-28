# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform NavMesh + Dijkstra Flow Field + GPU/CPU RVO2 Crowd Simulation Engine.

Upgrades over v2.7 ``crowd_navmesh_sim``:
- Evaluates terrain modifiers & refuses when zero walkable faces exist (never walks on cliffs).
- Rasterizes scene obstacles in the agent height band and feeds boundary circles into ``obstacles_xyr``.
- Shares one Dijkstra flow field per goal instead of O(N) A* searches.
- Steps native Metal/CUDA/HIP/oneAPI/C++17 RVO2 with true scene FPS and per-agent pace scaling.
- Replaces O(N^2) Python separation with an O(N) NumPy spatial hash grid.
- Projects Z via local step-height downward BVH raycasts against walkable faces only (bridge-safe).
- Applies symmetric heading smoothing + phase unwrapping for artifact-free GN linear interpolation.
"""

from __future__ import annotations

import heapq
import math
import numpy as np

from ...gpu_sim_ext_bridge import run_crowd_rvo_native
from ...refusal_codes import RefusalError
from .formations import _surface_dart_throwing, make_agent_id
from .look import hash_keys_float01_vec, stable_hash_u32
from .spec import MAX_RVO_AGENTS, MAX_TRAJ_SAMPLES


def _numpy_grid_separation(pos_xy, radius, passes=3):
    """O(N) spatial-hash hard separation projection in NumPy (zero O(N^2) Python loop)."""
    n = len(pos_xy)
    if n < 2:
        return pos_xy
    min_d = 2.0 * float(radius)
    min_d2 = min_d * min_d
    cell = max(0.25, min_d)
    inv_cell = 1.0 / cell
    out = pos_xy.copy()
    for _ in range(int(passes)):
        gx = np.floor(out[:, 0] * inv_cell).astype(np.int32)
        gy = np.floor(out[:, 1] * inv_cell).astype(np.int32)
        buckets: dict[tuple[int, int], list[int]] = {}
        for i in range(n):
            buckets.setdefault((int(gx[i]), int(gy[i])), []).append(i)
        for (cx, cy), members in buckets.items():
            # Same-cell pairs + 4 forward neighbor cells to test each pair exactly once
            for idx_a, i in enumerate(members):
                for j in members[idx_a + 1:]:
                    dx = float(out[i, 0] - out[j, 0])
                    dy = float(out[i, 1] - out[j, 1])
                    d2 = dx * dx + dy * dy
                    if d2 < min_d2:
                        if d2 > 1e-10:
                            d = math.sqrt(d2)
                            nx, ny = dx / d, dy / d
                        else:
                            ang = ((i * 131 + j * 17) & 255) * (2.0 * math.pi / 256.0)
                            d = 0.0
                            nx, ny = math.cos(ang), math.sin(ang)
                        corr = 0.5 * (min_d - d) + 1e-3
                        out[i, 0] += nx * corr
                        out[i, 1] += ny * corr
                        out[j, 0] -= nx * corr
                        out[j, 1] -= ny * corr
            for ox, oy in ((1, 0), (0, 1), (1, 1), (-1, 1)):
                nb = buckets.get((cx + ox, cy + oy))
                if not nb:
                    continue
                for i in members:
                    for j in nb:
                        dx = float(out[i, 0] - out[j, 0])
                        dy = float(out[i, 1] - out[j, 1])
                        d2 = dx * dx + dy * dy
                        if d2 < min_d2:
                            if d2 > 1e-10:
                                d = math.sqrt(d2)
                                nx, ny = dx / d, dy / d
                            else:
                                ang = ((i * 131 + j * 17) & 255) * (2.0 * math.pi / 256.0)
                                d = 0.0
                                nx, ny = math.cos(ang), math.sin(ang)
                            corr = 0.5 * (min_d - d) + 1e-3
                            out[i, 0] += nx * corr
                            out[i, 1] += ny * corr
                            out[j, 0] -= nx * corr
                            out[j, 1] -= ny * corr
    return out


def _compute_min_separation(pos_xy, radius):
    """Exact minimum pairwise separation over nearby spatial-hash cells."""
    n = len(pos_xy)
    if n < 2:
        return 0.0
    cell = max(1.0, 4.0 * float(radius))
    inv_cell = 1.0 / cell
    gx = np.floor(pos_xy[:, 0] * inv_cell).astype(np.int32)
    gy = np.floor(pos_xy[:, 1] * inv_cell).astype(np.int32)
    buckets: dict[tuple[int, int], list[int]] = {}
    for i in range(n):
        buckets.setdefault((int(gx[i]), int(gy[i])), []).append(i)
    best = 1e9
    for (cx, cy), members in buckets.items():
        for ia, i in enumerate(members):
            for j in members[ia + 1:]:
                d = math.hypot(float(pos_xy[i, 0] - pos_xy[j, 0]), float(pos_xy[i, 1] - pos_xy[j, 1]))
                if d < best:
                    best = d
        for ox, oy in ((1, 0), (0, 1), (1, 1), (-1, 1)):
            nb = buckets.get((cx + ox, cy + oy))
            if not nb:
                continue
            for i in members:
                for j in nb:
                    d = math.hypot(float(pos_xy[i, 0] - pos_xy[j, 0]), float(pos_xy[i, 1] - pos_xy[j, 1]))
                    if d < best:
                        best = d
    if best >= 1e8:
        # Sparse agents farther than one cell apart
        diff = pos_xy[:, None, :] - pos_xy[None, :, :]
        dmat = np.linalg.norm(diff, axis=2)
        np.fill_diagonal(dmat, 1e9)
        best = float(dmat.min())
    return float(best)


def smooth_and_unwrap_headings(vel_xy, init_yaws, window=5):
    """Symmetric moving-average smoothing on unit velocity vectors + temporal phase unwrap.

    Uses Angelo's +Y-forward convention: yaw = atan2(-vx, vy) so yaw=0 faces +Y.
    """
    n_frames, n_agents, _ = vel_xy.shape
    raw_dir = np.zeros((n_frames, n_agents, 2), dtype=np.float32)
    for ai in range(n_agents):
        last_vx = -math.sin(float(init_yaws[ai]))
        last_vy = math.cos(float(init_yaws[ai]))
        for fi in range(n_frames):
            vx, vy = float(vel_xy[fi, ai, 0]), float(vel_xy[fi, ai, 1])
            sp = math.hypot(vx, vy)
            if sp > 0.08:
                last_vx, last_vy = vx / sp, vy / sp
            raw_dir[fi, ai, 0] = last_vx
            raw_dir[fi, ai, 1] = last_vy

    half = max(0, int(window) // 2)
    if half > 0 and n_frames > 2:
        pad = np.pad(raw_dir, ((half, half), (0, 0), (0, 0)), mode="edge")
        kern = np.ones(2 * half + 1, dtype=np.float32) / float(2 * half + 1)
        sm = np.empty_like(raw_dir)
        for fi in range(n_frames):
            sm[fi] = np.tensordot(kern, pad[fi:fi + 2 * half + 1], axes=(0, 0))
    else:
        sm = raw_dir

    yaws = np.arctan2(-sm[:, :, 0], sm[:, :, 1]).astype(np.float64)
    yaws_unwrapped = np.unwrap(yaws, axis=0).astype(np.float32)
    return yaws_unwrapped


def _dijkstra_flow_field(adj, goal_idx, centers):
    """Run one Dijkstra backwards from ``goal_idx`` returning ``next_hop[face_idx]`` and ``dist[face_idx]``."""
    n = len(adj)
    dist = [1e18] * n
    next_hop = [-1] * n
    dist[goal_idx] = 0.0
    next_hop[goal_idx] = goal_idx
    pq = [(0.0, goal_idx)]
    while pq:
        d_u, u = heapq.heappop(pq)
        if d_u > dist[u] + 1e-9:
            continue
        for v, cost in adj[u]:
            nd = d_u + cost
            if nd < dist[v]:
                dist[v] = nd
                next_hop[v] = u
                heapq.heappush(pq, (nd, v))
    return next_hop, dist


def _pt_in_tri_or_near_2d(px, py, ax, ay, bx, by, cx, cy, margin):
    """Return True if 2D point (px, py) lies inside triangle (a,b,c) or within ``margin`` of any edge."""
    # Barycentric / signed-area test
    v0x, v0y = cx - ax, cy - ay
    v1x, v1y = bx - ax, by - ay
    v2x, v2y = px - ax, py - ay
    dot00 = v0x * v0x + v0y * v0y
    dot01 = v0x * v1x + v0y * v1y
    dot02 = v0x * v2x + v0y * v2y
    dot11 = v1x * v1x + v1y * v1y
    dot12 = v1x * v2x + v1y * v2y
    denom = dot00 * dot11 - dot01 * dot01
    if abs(denom) > 1e-12:
        inv_d = 1.0 / denom
        u = (dot11 * dot02 - dot01 * dot12) * inv_d
        v = (dot00 * dot12 - dot01 * dot02) * inv_d
        if u >= -1e-6 and v >= -1e-6 and (u + v) <= 1.0 + 1e-6:
            return True
    # Distance to each of the 3 edges
    m2 = margin * margin
    for ex0, ey0, ex1, ey1 in ((ax, ay, bx, by), (bx, by, cx, cy), (cx, cy, ax, ay)):
        dx, dy = ex1 - ex0, ey1 - ey0
        l2 = dx * dx + dy * dy
        if l2 < 1e-12:
            d2 = (px - ex0) ** 2 + (py - ey0) ** 2
        else:
            t = max(0.0, min(1.0, ((px - ex0) * dx + (py - ey0) * dy) / l2))
            qx, qy = ex0 + t * dx, ey0 + t * dy
            d2 = (px - qx) ** 2 + (py - qy) ** 2
        if d2 <= m2:
            return True
    return False


def _rasterize_obstacle_circles(
    obstacle_objs,
    depsgraph,
    terrain_bvh,
    terrain_bounds,
    agent_radius,
    focus_xy=(0.0, 0.0),
):
    """Extract 2D circular obstacle proxies ``(K, 3) = (x, y, r)`` within each cell's local agent height band."""
    import bmesh
    from mathutils import Vector

    if not obstacle_objs:
        return np.zeros((0, 3), dtype=np.float32), set(), 1.0, []

    tx0, tx1, ty0, ty1, tz_min, tz_max = terrain_bounds
    cell = max(0.45, float(agent_radius) * 1.45)
    inv_c = 1.0 / cell
    c_tx0, c_tx1 = int(math.floor((tx0 - cell) * inv_c)), int(math.floor((tx1 + cell) * inv_c))
    c_ty0, c_ty1 = int(math.floor((ty0 - cell) * inv_c)), int(math.floor((ty1 + cell) * inv_c))
    occupied = set()
    local_z_cache: dict[tuple[int, int], float | None] = {}
    warns = []

    def _local_terrain_z(ix, iy):
        key = (ix, iy)
        if key in local_z_cache:
            return local_z_cache[key]
        cx, cy = (ix + 0.5) * cell, (iy + 0.5) * cell
        loc, _n, _i, _d = terrain_bvh.ray_cast(Vector((cx, cy, tz_max + 20.0)), Vector((0.0, 0.0, -1.0)), (tz_max - tz_min) + 40.0)
        z_val = float(loc.z) if loc is not None else None
        local_z_cache[key] = z_val
        return z_val

    for obj in obstacle_objs:
        if obj is None or obj.type != "MESH":
            continue
        eval_o = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
        me = eval_o.to_mesh()
        try:
            bm = bmesh.new()
            bm.from_mesh(me)
            bmesh.ops.transform(bm, matrix=eval_o.matrix_world, verts=bm.verts)
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
            for f in bm.faces:
                if len(f.verts) != 3:
                    continue
                a, b, c = f.verts[0].co, f.verts[1].co, f.verts[2].co
                fz_min = min(a.z, b.z, c.z)
                fz_max = max(a.z, b.z, c.z)
                if fz_max < tz_min + 0.10 or fz_min > tz_max + 1.90:
                    continue
                ix0 = max(c_tx0, int(math.floor(min(a.x, b.x, c.x) * inv_c)))
                ix1 = min(c_tx1, int(math.floor(max(a.x, b.x, c.x) * inv_c)))
                iy0 = max(c_ty0, int(math.floor(min(a.y, b.y, c.y) * inv_c)))
                iy1 = min(c_ty1, int(math.floor(max(a.y, b.y, c.y) * inv_c)))
                if ix0 > ix1 or iy0 > iy1:
                    continue
                margin = 0.58 * cell
                for ix in range(ix0, ix1 + 1):
                    cx = (ix + 0.5) * cell
                    for iy in range(iy0, iy1 + 1):
                        if (ix, iy) in occupied:
                            continue
                        cy = (iy + 0.5) * cell
                        if not _pt_in_tri_or_near_2d(cx, cy, a.x, a.y, b.x, b.y, c.x, c.y, margin):
                            continue
                        lz = _local_terrain_z(ix, iy)
                        if lz is None:
                            continue
                        # Compare triangle Z interval strictly against the local terrain height band [lz + 0.12, lz + 1.85]
                        if fz_max >= lz + 0.12 and fz_min <= lz + 1.85:
                            occupied.add((ix, iy))
            bm.free()
        finally:
            eval_o.to_mesh_clear()

    if not occupied:
        return np.zeros((0, 3), dtype=np.float32), occupied, cell, warns

    boundary = []
    for ix, iy in occupied:
        if (
            (ix + 1, iy) not in occupied
            or (ix - 1, iy) not in occupied
            or (ix, iy + 1) not in occupied
            or (ix, iy - 1) not in occupied
        ):
            boundary.append(((ix + 0.5) * cell, (iy + 0.5) * cell, 0.58 * cell))
    if len(boundary) > 512:
        fx, fy = float(focus_xy[0]), float(focus_xy[1])
        boundary.sort(key=lambda item: (item[0] - fx) ** 2 + (item[1] - fy) ** 2)
        warns.append(f"Obstacle proxy exceeded 512 circles ({len(boundary)}); kept the 512 closest to the walkable center.")
        boundary = boundary[:512]
    return np.asarray(boundary, dtype=np.float32).reshape((-1, 3)), occupied, cell, warns


def _numpy_avoid_obstacles(pos_xy, vel_xy, obs_xyr, radius, dt):
    """Apply smooth tangential obstacle avoidance + hard clearance for the pure-NumPy fallback solver."""
    if obs_xyr is None or len(obs_xyr) == 0:
        return pos_xy, vel_xy
    out_p = pos_xy.copy()
    out_v = vel_xy.copy()
    rad = float(radius)
    ox = obs_xyr[:, 0]
    oy = obs_xyr[:, 1]
    orad = obs_xyr[:, 2] + rad
    influence = orad + max(0.6, rad * 2.0)
    for ai in range(len(out_p)):
        dx = out_p[ai, 0] - ox
        dy = out_p[ai, 1] - oy
        d2 = dx * dx + dy * dy
        near = np.where(d2 < influence * influence)[0]
        if len(near) == 0:
            continue
        for oi in near:
            d = math.sqrt(float(d2[oi]))
            if d < 1e-5:
                nx, ny = 1.0, 0.0
            else:
                nx, ny = float(dx[oi]) / d, float(dy[oi]) / d
            min_r = float(orad[oi])
            if d < min_r:
                out_p[ai, 0] = float(ox[oi]) + nx * (min_r + 1e-3)
                out_p[ai, 1] = float(oy[oi]) + ny * (min_r + 1e-3)
            # Remove inward radial velocity component and add gentle tangential slide
            vn = float(out_v[ai, 0]) * nx + float(out_v[ai, 1]) * ny
            if vn < 0.0:
                w = max(0.0, min(1.0, (float(influence[oi]) - d) / max(1e-4, float(influence[oi]) - min_r)))
                out_v[ai, 0] -= nx * vn * (0.4 + 0.6 * w)
                out_v[ai, 1] -= ny * vn * (0.4 + 0.6 * w)
    return out_p, out_v


def run_rvo2_navmesh_simulation(
    terrain_obj,
    params,
    *,
    scene=None,
    depsgraph=None,
    goal_objs=(),
    obstacle_objs=(),
):
    """Run full NavMesh + Dijkstra flow field + GPU/CPU RVO2 + BVH ground snapping simulation.

    Returns dict containing ``ids``, ``traj_pos`` ``(F_out, N, 3)``, ``traj_yaw`` ``(F_out, N)``,
    ``traj_dist`` ``(F_out, N)``, ``traj_rest`` ``(F_out, N)``, ``frame_step``, ``walkable_faces``,
    ``obstacle_circles``, ``min_separation_m``, ``backend``, ``warnings``.
    """
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if terrain_obj is None or terrain_obj.type != "MESH":
        raise RefusalError("RVO2_SIM requires a valid terrain surface mesh ('surface').", code="VALIDATION")

    n_agents = max(1, int(params.get("count", 80)))
    if n_agents > MAX_RVO_AGENTS:
        raise RefusalError(
            f"RVO2_SIM supports at most {MAX_RVO_AGENTS} agents (requested {n_agents}). "
            "Reduce 'count' or use a non-RVO2 formation (up to 10,000 agents).",
            code="LIMIT_EXCEEDED",
        )

    f_start = int(params.get("frame_start", 1))
    f_end = max(f_start + 1, int(params.get("frame_end", 120)))
    n_frames = f_end - f_start + 1
    total_samples = n_agents * n_frames
    if total_samples > 4 * MAX_TRAJ_SAMPLES:
        raise RefusalError(
            f"RVO2_SIM requires {total_samples:,} simulation samples ({n_agents} agents x {n_frames} frames), "
            f"exceeding the {4 * MAX_TRAJ_SAMPLES:,} budget. Reduce count or frame range.",
            code="LIMIT_EXCEEDED",
        )
    frame_step = max(1, int(math.ceil(float(total_samples) / float(MAX_TRAJ_SAMPLES))))
    rem = (n_frames - 1) % frame_step
    sim_frames = n_frames + ((frame_step - rem) if rem else 0)
    n_stored = 1 + (sim_frames - 1) // frame_step
    fps = float(getattr(getattr(scene, "render", None), "fps", 24) or 24) / float(
        getattr(getattr(scene, "render", None), "fps_base", 1.0) or 1.0
    )
    dt = 1.0 / max(1.0, fps)
    base_speed = max(0.05, float(params.get("speed", 1.35)))
    rad = max(0.15, float(params.get("agent_radius", 0.35)))
    max_slope_deg = float(params.get("max_slope_deg", 28.0))
    seed = int(params.get("seed", 42))
    jitter = max(0.0, min(1.0, float(params.get("jitter", 0.25))))
    warnings = []
    if frame_step > 1:
        warnings.append(
            f"Trajectory exceeds {MAX_TRAJ_SAMPLES:,} samples; storing every {frame_step} frames ({n_stored} keyframes) with GN interpolation."
        )

    # 1. Build evaluated terrain BMesh in world space; subdivide coarse faces (> 2.5m) so simple planes navigate cleanly
    eval_t = terrain_obj.evaluated_get(depsgraph) if depsgraph is not None else terrain_obj
    t_mesh = eval_t.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(t_mesh)
        bmesh.ops.transform(bm, matrix=eval_t.matrix_world, verts=bm.verts)
        if eval_t.matrix_world.determinant() < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    finally:
        eval_t.to_mesh_clear()

    if len(bm.verts) == 0:
        bm.free()
        raise RefusalError("RVO2_SIM terrain mesh has zero vertices.", code="VALIDATION")

    max_edge_len = max(2.5, rad * 6.0)
    for _ in range(5):
        if len(bm.faces) >= 4096:
            break
        long_edges = [e for e in bm.edges if e.calc_length() > max_edge_len]
        if not long_edges:
            break
        bmesh.ops.subdivide_edges(bm, edges=long_edges, cuts=1, use_grid_fill=True)

    bm.faces.ensure_lookup_table()
    bm.normal_update()
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    terrain_bounds = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))
    focus_xy = (0.5 * (terrain_bounds[0] + terrain_bounds[1]), 0.5 * (terrain_bounds[2] + terrain_bounds[3]))
    terrain_bvh = BVHTree.FromBMesh(bm)

    # 2. Rasterize obstacles strictly against each cell's local terrain height band
    obs_xyr, obs_cells, obs_cell_sz, obs_warns = _rasterize_obstacle_circles(
        obstacle_objs, depsgraph, terrain_bvh, terrain_bounds, rad, focus_xy=focus_xy,
    )
    warnings.extend(obs_warns)

    # 3. Extract walkable faces strictly (REFUSE if none — never fall back to cliffs!)
    max_cos = math.cos(math.radians(max_slope_deg))
    inv_oc = 1.0 / max(1e-4, obs_cell_sz)
    walk_faces = []
    for f in bm.faces:
        if f.normal.z < max_cos:
            continue
        if obs_cells:
            c = f.calc_center_median()
            if (int(math.floor(c.x * inv_oc)), int(math.floor(c.y * inv_oc))) in obs_cells:
                continue
        walk_faces.append(f)

    if len(walk_faces) < 1:
        bm.free()
        raise RefusalError(
            f"RVO2_SIM refused: terrain '{terrain_obj.name}' has zero walkable faces within {max_slope_deg:.1f}° slope "
            "(after obstacle masking).",
            code="VALIDATION",
        )

    f_to_idx = {f: i for i, f in enumerate(walk_faces)}
    centers = [f.calc_center_median() for f in walk_faces]
    centers_np = np.array([(c.x, c.y, c.z) for c in centers], dtype=np.float32)
    adj = [[] for _ in range(len(walk_faces))]
    for i, f in enumerate(walk_faces):
        for e in f.edges:
            for nf in e.link_faces:
                j = f_to_idx.get(nf)
                if j is not None and j != i:
                    adj[i].append((j, (centers[i] - centers[j]).length))

    # Connected walkable components
    comp_id = [-1] * len(walk_faces)
    comp_nodes = {}
    cid = 0
    for start in range(len(walk_faces)):
        if comp_id[start] != -1:
            continue
        stack = [start]
        comp_id[start] = cid
        members = [start]
        while stack:
            u = stack.pop()
            for v, _c in adj[u]:
                if comp_id[v] == -1:
                    comp_id[v] = cid
                    stack.append(v)
                    members.append(v)
        comp_nodes[cid] = members
        cid += 1
    largest_comp = max(comp_nodes.values(), key=len)

    # Build walkable-only BVH AND spawn triangles strictly from largest_comp (never snaps to disconnected islands!)
    bm_walk = bmesh.new()
    vert_map = {}
    tri_v0_list, tri_v1_list, tri_v2_list, tri_w_list = [], [], [], []
    for fi in largest_comp:
        f = walk_faces[fi]
        fverts = []
        fcos = []
        for v in f.verts:
            fcos.append((v.co.x, v.co.y, v.co.z))
            nv = vert_map.get(v.index)
            if nv is None:
                nv = bm_walk.verts.new(v.co)
                vert_map[v.index] = nv
            fverts.append(nv)
        try:
            bm_walk.faces.new(fverts)
        except ValueError:
            pass
        for ti in range(1, len(fcos) - 1):
            p0, p1, p2 = fcos[0], fcos[ti], fcos[ti + 1]
            e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            area = 0.5 * math.sqrt(
                (e1y * e2z - e1z * e2y) ** 2 + (e1z * e2x - e1x * e2z) ** 2 + (e1x * e2y - e1y * e2x) ** 2
            )
            if area > 1e-6:
                tri_v0_list.append(p0)
                tri_v1_list.append(p1)
                tri_v2_list.append(p2)
                tri_w_list.append(area)
    walk_bvh = BVHTree.FromBMesh(bm_walk)
    bm_walk.free()
    bm.free()

    # 4. Determine goal faces & build one shared Dijkstra flow field per goal
    goal_face_indices = []
    if goal_objs:
        for go in goal_objs:
            if go is None:
                continue
            gp = go.matrix_world.translation
            best_fi = min(
                largest_comp,
                key=lambda fi: (centers[fi].x - gp.x) ** 2 + (centers[fi].y - gp.y) ** 2 + (centers[fi].z - gp.z) ** 2,
            )
            if best_fi not in goal_face_indices:
                goal_face_indices.append(best_fi)
    if not goal_face_indices:
        c_pts = centers_np[largest_comp]
        cx, cy = float(c_pts[:, 0].mean()), float(c_pts[:, 1].mean())
        for dx, dy in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            scores = (c_pts[:, 0] - cx) * dx + (c_pts[:, 1] - cy) * dy
            fi = largest_comp[int(np.argmax(scores))]
            if fi not in goal_face_indices:
                goal_face_indices.append(fi)

    flow_fields = []
    for gfi in goal_face_indices:
        nh, _dist = _dijkstra_flow_field(adj, gfi, centers)
        flow_fields.append((gfi, nh))

    # Build fast face lookup grid on largest_comp centers
    walk_cell = max(1.0, float(rad) * 3.0)
    walk_grid: dict[tuple[int, int], list[int]] = {}
    for fi in largest_comp:
        c = centers[fi]
        walk_grid.setdefault((int(math.floor(c.x / walk_cell)), int(math.floor(c.y / walk_cell))), []).append(fi)

    def _nearest_walk_face(x, y, z, hint_fi):
        best_fi = hint_fi
        hc = centers[hint_fi]
        best_d2 = (hc.x - x) ** 2 + (hc.y - y) ** 2 + 0.5 * (hc.z - z) ** 2
        for nb_fi, _ in adj[hint_fi]:
            c = centers[nb_fi]
            d2 = (c.x - x) ** 2 + (c.y - y) ** 2 + 0.5 * (c.z - z) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_fi = nb_fi
        if best_d2 < walk_cell * walk_cell:
            return best_fi
        gx, gy = int(math.floor(x / walk_cell)), int(math.floor(y / walk_cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for fi in walk_grid.get((gx + dx, gy + dy), ()):
                    c = centers[fi]
                    d2 = (c.x - x) ** 2 + (c.y - y) ** 2 + 0.5 * (c.z - z) ** 2
                    if d2 < best_d2:
                        best_d2 = d2
                        best_fi = fi
        return best_fi

    # 5. Area-weighted Poisson-disk spawn across largest_comp so even coarse planes start evenly distributed
    n_flows = len(flow_fields)
    ids = np.empty(n_agents, dtype=np.int32)
    agent_flow = np.empty(n_agents, dtype=np.int32)
    agent_face = np.empty(n_agents, dtype=np.int32)
    pos_xy = np.empty((n_agents, 2), dtype=np.float32)
    pos_z = np.empty(n_agents, dtype=np.float32)
    vel_xy = np.zeros((n_agents, 2), dtype=np.float32)

    spawn_pts = np.zeros((0, 3), dtype=np.float32)
    if tri_v0_list:
        _sp_ids, spawn_pts, _sp_y = _surface_dart_throwing(
            np.asarray(tri_v0_list, dtype=np.float32),
            np.asarray(tri_v1_list, dtype=np.float32),
            np.asarray(tri_v2_list, dtype=np.float32),
            np.asarray(tri_w_list, dtype=np.float64),
            count=n_agents,
            min_dist=max(0.3, 2.05 * rad),
            seed=seed + 313,
            formation_name="RVO2_SIM",
        )

    for ai in range(n_agents):
        fl_i = ai % n_flows
        ord_i = ai // n_flows
        aid = make_agent_id("RVO2_SIM", fl_i, ord_i)
        ids[ai] = aid
        agent_flow[ai] = fl_i
        if ai < len(spawn_pts):
            px, py, pz = float(spawn_pts[ai, 0]), float(spawn_pts[ai, 1]), float(spawn_pts[ai, 2])
            s_idx = _nearest_walk_face(px, py, pz, largest_comp[0])
            pos_xy[ai, 0], pos_xy[ai, 1], pos_z[ai] = px, py, pz
        else:
            s_idx = largest_comp[stable_hash_u32(seed, aid, 101) % len(largest_comp)]
            jx = (float(stable_hash_u32(seed, aid, 102) & 0xFFFF) / 65535.0 - 0.5) * rad * 1.4
            jy = (float(stable_hash_u32(seed, aid, 103) & 0xFFFF) / 65535.0 - 0.5) * rad * 1.4
            pos_xy[ai, 0] = centers[s_idx].x + jx
            pos_xy[ai, 1] = centers[s_idx].y + jy
            pos_z[ai] = centers[s_idx].z
        agent_face[ai] = s_idx

    pos_xy = _numpy_grid_separation(pos_xy, rad, passes=4)
    u_pace = hash_keys_float01_vec(seed, ids.astype(np.uint64), salt=202)
    pace_scale = (1.0 - 0.30 * max(0.15, jitter) * u_pace).astype(np.float32)

    # 6. Frame-by-frame RVO2 simulation storing ONLY n_stored uniform keyframes (zero full-res RAM spike!)
    traj_pos = np.empty((n_stored, n_agents, 3), dtype=np.float32)
    traj_vel = np.empty((n_stored, n_agents, 2), dtype=np.float32)
    traj_dist = np.zeros((n_stored, n_agents), dtype=np.float32)
    traj_rest = np.zeros((n_stored, n_agents), dtype=np.float32)

    goals_xy = np.empty((n_agents, 2), dtype=np.float32)
    init_yaws = np.zeros(n_agents, dtype=np.float32)
    rvo_backend = "NUMPY"
    min_sep = 1e9
    step_up = 0.65
    step_down = 1.60
    obs_arg = obs_xyr if len(obs_xyr) > 0 else None

    prev_xy = pos_xy.copy()
    cum_dist = np.zeros(n_agents, dtype=np.float64)
    resting_state = np.zeros(n_agents, dtype=bool)
    vel_ema = np.zeros((n_agents, 2), dtype=np.float32)
    store_idx = 0

    for fi in range(sim_frames):
        for ai in range(n_agents):
            cur_f = _nearest_walk_face(float(pos_xy[ai, 0]), float(pos_xy[ai, 1]), float(pos_z[ai]), int(agent_face[ai]))
            agent_face[ai] = cur_f
            gfi, next_hop = flow_fields[int(agent_flow[ai])]
            hop = next_hop[cur_f] if 0 <= cur_f < len(next_hop) else gfi
            if hop < 0:
                hop = gfi
            hop2 = next_hop[hop] if 0 <= hop < len(next_hop) else hop
            if hop2 >= 0:
                hop = hop2
            g_pos = centers[gfi]
            if not goal_objs and math.hypot(pos_xy[ai, 0] - g_pos.x, pos_xy[ai, 1] - g_pos.y) < max(1.2, rad * 3.0):
                agent_flow[ai] = (int(agent_flow[ai]) + 1) % n_flows
                gfi, next_hop = flow_fields[int(agent_flow[ai])]
                hop = next_hop[cur_f] if (0 <= cur_f < len(next_hop) and next_hop[cur_f] >= 0) else gfi
            tgt = centers[hop]
            goals_xy[ai, 0] = tgt.x
            goals_xy[ai, 1] = tgt.y
            if fi == 0:
                dx, dy = tgt.x - pos_xy[ai, 0], tgt.y - pos_xy[ai, 1]
                init_yaws[ai] = math.atan2(-dx, dy) if (dx * dx + dy * dy) > 1e-6 else 0.0

        if fi > 0:
            step_d = np.linalg.norm(pos_xy - prev_xy, axis=1)
            cum_dist += step_d
            inst_speed = step_d / max(1e-4, dt)
            # Hysteresis prevents walk/idle flickering near threshold
            resting_state = np.where(resting_state, inst_speed < 0.22, inst_speed < 0.08)
            vel_ema = vel_ema * 0.65 + vel_xy * 0.35
        else:
            vel_ema = vel_xy.copy()
        prev_xy = pos_xy.copy()

        if fi % frame_step == 0 and store_idx < n_stored:
            traj_pos[store_idx, :, 0] = pos_xy[:, 0]
            traj_pos[store_idx, :, 1] = pos_xy[:, 1]
            traj_pos[store_idx, :, 2] = pos_z
            traj_vel[store_idx] = vel_ema if frame_step > 1 else vel_xy
            traj_dist[store_idx] = cum_dist.astype(np.float32)
            traj_rest[store_idx] = resting_state.astype(np.float32)
            store_idx += 1

        cur_sep = _compute_min_separation(pos_xy, rad)
        if cur_sep < min_sep:
            min_sep = cur_sep

        if fi == sim_frames - 1:
            break

        rvo_res = run_crowd_rvo_native(
            pos_xy, vel_xy, goals_xy,
            frames=1, dt=dt, radius=rad,
            max_speed=base_speed,
            neighbor_dist=max(2.2, rad * 6.5),
            time_horizon=2.2,
            obstacles_xyr=obs_arg,
            record_traj=False,
        )
        if rvo_res is not None:
            _new_p, new_v, _tr, _viol, rvo_backend = rvo_res
            vel_xy = (new_v * pace_scale[:, None]).astype(np.float32)
            pos_xy = (pos_xy + vel_xy * dt).astype(np.float32)
        else:
            rvo_backend = "NUMPY"
            to_g = goals_xy - pos_xy
            gd = np.linalg.norm(to_g, axis=1, keepdims=True)
            pref = np.where(gd > 1e-4, to_g / np.maximum(gd, 1e-4), 0.0) * (base_speed * pace_scale[:, None])
            vel_xy = (vel_xy * 0.35 + pref * 0.65).astype(np.float32)
            pos_xy, vel_xy = _numpy_avoid_obstacles(pos_xy, vel_xy, obs_arg, rad, dt)
            pos_xy = (pos_xy + vel_xy * dt).astype(np.float32)

        pos_xy = _numpy_grid_separation(pos_xy, rad, passes=3)
        if obs_arg is not None:
            pos_xy, vel_xy = _numpy_avoid_obstacles(pos_xy, vel_xy, obs_arg, rad, dt)
        for ai in range(n_agents):
            ox, oy, oz = float(pos_xy[ai, 0]), float(pos_xy[ai, 1]), float(pos_z[ai])
            loc, _hn, _hi, _d = walk_bvh.ray_cast(Vector((ox, oy, oz + step_up)), Vector((0.0, 0.0, -1.0)), step_up + step_down)
            if loc is not None:
                pos_z[ai] = loc.z
            else:
                c_loc, _cn, _ci, _cd = walk_bvh.find_nearest(Vector((ox, oy, oz)))
                if c_loc is not None:
                    pos_xy[ai, 0] = c_loc.x
                    pos_xy[ai, 1] = c_loc.y
                    pos_z[ai] = c_loc.z

    # 7. Smooth & unwrap headings on stored frames so GN linear mix across subframes never spins 360°
    traj_yaw = smooth_and_unwrap_headings(traj_vel, init_yaws, window=(3 if frame_step > 1 else 5))

    return {
        "ids": ids,
        "traj_pos": traj_pos,
        "traj_yaw": traj_yaw,
        "traj_dist": traj_dist,
        "traj_rest": traj_rest,
        "frame_step": int(frame_step),
        "walkable_faces": len(walk_faces),
        "obstacle_circles": int(len(obs_xyr)),
        "min_separation_m": round(float(min_sep if min_sep < 1e8 else 0.0), 4),
        "backend": rvo_backend,
        "fps": fps,
        "warnings": warnings,
    }
