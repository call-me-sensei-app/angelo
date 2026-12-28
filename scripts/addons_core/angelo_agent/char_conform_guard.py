# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vertex-ID-Safe Broken-Mesh Guard for Character Conform (Faceform Wrap parity).

Audits disconnected floating shells, loose vertices, non-manifold edges, degenerate faces, and
closed-shell signed-volume inversions without EVER mutating source topology, vertex count, or
vertex ID order. Provides exact Kabsch rigid alignment for floating shells and OS-independent
little-endian SHA-256 topology hashes.
"""

from __future__ import annotations

from collections import deque
import math

from .char_conform_spec import BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY
from .studios._shared.fingerprint import topology_hash_from_blender_mesh


def kabsch_rigid_transform_np(src_pts, dst_pts, *, allow_uniform_scale: bool = False):
    """Exact SVD Kabsch / Umeyama fit ``dst ~ s * R @ src + t`` with proper rotation ``det(R) = +1``."""
    import numpy as np

    P = np.asarray(src_pts, dtype=np.float64).reshape(-1, 3)
    Q = np.asarray(dst_pts, dtype=np.float64).reshape(-1, 3)
    if len(P) < 3 or len(P) != len(Q):
        return (1.0, np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64)) if allow_uniform_scale else (np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64))
    cP = P.mean(axis=0)
    cQ = Q.mean(axis=0)
    Pc = P - cP[None, :]
    Qc = Q - cQ[None, :]
    H = Pc.T @ Qc
    U, svals, Vt = np.linalg.svd(H)
    d = np.ones(3, dtype=np.float64)
    if np.linalg.det(Vt.T @ U.T) < 0.0:
        d[-1] = -1.0
        Vt[-1, :] *= -1.0
    R = Vt.T @ U.T
    if allow_uniform_scale:
        var_p = float(np.sum(Pc * Pc))
        scale = float(np.sum(svals * d) / var_p) if var_p > 1e-12 else 1.0
        scale = max(0.25, min(4.0, scale))
        t = cQ - scale * (R @ cP)
        return scale, R, t
    t = cQ - R @ cP
    return R, t


def _extract_welded_shells(mesh):
    """Build connected polygon shells over a position-welded graph so UV/hard-edge splits (glTF/VRM) stay unified."""
    import numpy as np

    n_v = len(mesh.vertices)
    n_p = len(mesh.polygons)
    if n_v == 0:
        return [], [], [], 0.0, 0, 0, 0, np.zeros((0, 3), dtype=np.float64)

    co = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    v_arr = co.reshape(n_v, 3).astype(np.float64)
    bbox_diag = float(np.linalg.norm(v_arr.max(axis=0) - v_arr.min(axis=0))) if n_v else 0.0
    weld_eps = max(1e-6, 1e-5 * max(bbox_diag, 1.0))
    deg_area_thresh = 1e-10 * max(bbox_diag * bbox_diag, 1.0)

    adj: list[list[int]] = [[] for _ in range(n_v)]
    edge_face_cnt: dict[tuple[int, int], int] = {}
    in_face = [False] * n_v
    degenerate_faces = 0

    for poly in mesh.polygons:
        if poly.area < deg_area_thresh:
            degenerate_faces += 1
        vs = poly.vertices
        m = len(vs)
        for k in range(m):
            a, b = int(vs[k]), int(vs[(k + 1) % m])
            in_face[a] = True
            adj[a].append(b)
            adj[b].append(a)
            ek = (a, b) if a < b else (b, a)
            edge_face_cnt[ek] = edge_face_cnt.get(ek, 0) + 1

    # Spatial-hash position welding links UV-split/hard-edge seam duplicates without mutating vertex IDs!
    q_coords = np.floor(v_arr / weld_eps + 0.5).astype(np.int64)
    buckets: dict[tuple[int, int, int], int] = {}
    for vi in range(n_v):
        if not in_face[vi]:
            continue
        key = (int(q_coords[vi, 0]), int(q_coords[vi, 1]), int(q_coords[vi, 2]))
        rep = buckets.get(key)
        if rep is None:
            buckets[key] = vi
        else:
            adj[rep].append(vi)
            adj[vi].append(rep)

    loose_verts = [i for i in range(n_v) if not in_face[i]]
    boundary_edges = sum(1 for c in edge_face_cnt.values() if c == 1)
    non_manifold_edges = sum(1 for c in edge_face_cnt.values() if c > 2)

    visited = [False] * n_v
    shells = []
    for i in range(n_v):
        if visited[i] or not in_face[i]:
            continue
        q = deque([i])
        visited[i] = True
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for nb in adj[u]:
                if not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
        shells.append(comp)
    shells.sort(key=len, reverse=True)

    # Only truly small detached accessories/eyeballs/teeth are rigid floating shells; large secondary body shells conform normally.
    floating_shells = []
    if len(shells) > 1:
        prim_len = len(shells[0])
        prim_pts = v_arr[np.asarray(shells[0], dtype=np.int64)]
        prim_diag = max(float(np.linalg.norm(prim_pts.max(axis=0) - prim_pts.min(axis=0))), 1e-6)
        for sh in shells[1:]:
            sh_pts = v_arr[np.asarray(sh, dtype=np.int64)]
            sh_diag = float(np.linalg.norm(sh_pts.max(axis=0) - sh_pts.min(axis=0)))
            is_small_count = (len(sh) <= max(64, int(0.15 * n_v))) and (len(sh) < prim_len)
            is_small_span = sh_diag < 0.45 * prim_diag
            if is_small_count and is_small_span:
                floating_shells.append(sh)

    return shells, floating_shells, loose_verts, bbox_diag, boundary_edges, non_manifold_edges, degenerate_faces, v_arr


def audit_mesh_topology_guard(mesh_obj) -> dict:
    """Read-only Faceform-Wrap-grade topology diagnostics on ``mesh_obj`` (zero source mutation)."""
    import numpy as np

    mesh = mesh_obj.data
    n_v = len(mesh.vertices)
    n_e = len(mesh.edges)
    n_p = len(mesh.polygons)

    shells, floating_shells, loose_verts, _bbox_diag, boundary_edges, non_manifold_edges, degenerate_faces, v_arr = _extract_welded_shells(mesh)

    # Vectorized per-shell closed signed-volume check so inverted floating eyeballs inside an open/normal head are caught
    inverted_closed_shells = 0
    if shells and n_p >= 4:
        vert_to_shell = np.full(n_v, -1, dtype=np.int32)
        for si, sh in enumerate(shells):
            vert_to_shell[np.asarray(sh, dtype=np.int64)] = si
        shell_edge_cnt: list[dict[tuple[int, int], int]] = [{} for _ in shells]
        for poly in mesh.polygons:
            vs = poly.vertices
            if not vs:
                continue
            si = int(vert_to_shell[int(vs[0])])
            if si < 0:
                continue
            m = len(vs)
            d = shell_edge_cnt[si]
            for k in range(m):
                a, b = int(vs[k]), int(vs[(k + 1) % m])
                ek = (a, b) if a < b else (b, a)
                d[ek] = d.get(ek, 0) + 1
        closed_shells = {
            si for si, d in enumerate(shell_edge_cnt)
            if d and all(cnt == 2 for cnt in d.values())
        }
        if closed_shells:
            mesh.calc_loop_triangles()
            n_lt = len(mesh.loop_triangles)
            if n_lt > 0:
                tri_vi = np.empty(n_lt * 3, dtype=np.int32)
                mesh.loop_triangles.foreach_get("vertices", tri_vi)
                tri_vi = tri_vi.reshape(n_lt, 3)
                tri_sh = vert_to_shell[tri_vi[:, 0]]
                p0, p1, p2 = v_arr[tri_vi[:, 0]], v_arr[tri_vi[:, 1]], v_arr[tri_vi[:, 2]]
                vol6_tri = np.einsum("ij,ij->i", p0, np.cross(p1, p2))
                for si in closed_shells:
                    if float(vol6_tri[tri_sh == si].sum()) < -1e-9:
                        inverted_closed_shells += 1

    topo_hash = topology_hash_from_blender_mesh(mesh, ignore_shape_keys=("Basis", BACKUP_SHAPE_KEY, CONFORM_SHAPE_KEY))
    needs_proxy = bool(floating_shells or loose_verts)
    return {
        "mesh": mesh_obj.name,
        "vertex_count": n_v,
        "edge_count": n_e,
        "face_count": n_p,
        "shell_count": len(shells),
        "primary_shell_verts": len(shells[0]) if shells else 0,
        "floating_shell_count": len(floating_shells),
        "floating_shell_verts": sum(len(s) for s in floating_shells),
        "loose_verts": len(loose_verts),
        "boundary_edges": int(boundary_edges),
        "non_manifold_edges": int(non_manifold_edges),
        "degenerate_faces": int(degenerate_faces),
        "inverted_closed_shells": int(inverted_closed_shells),
        "needs_proxy_guard": needs_proxy,
        "topology_hash": topo_hash,
    }


def apply_rigid_shell_preservation(source_obj, pre_world_verts, post_world_verts, audit_info):
    """Drive detached floating shells rigidly from surrounding primary-shell k-NN (Umeyama/Kabsch) & rebind loose verts."""
    import numpy as np

    if not audit_info.get("needs_proxy_guard"):
        return post_world_verts, {"shells_rigid": 0, "loose_bound": 0}
    pre = np.asarray(pre_world_verts, dtype=np.float64)
    post = np.asarray(post_world_verts, dtype=np.float64).copy()
    mesh = source_obj.data
    n_v = len(mesh.vertices)
    if len(pre) != n_v or len(post) != n_v:
        return post, {"shells_rigid": 0, "loose_bound": 0}

    shells, floating_shells, loose_idx, _bbox_diag, _be, _nme, _df, _va = _extract_welded_shells(mesh)
    if not shells:
        return post, {"shells_rigid": 0, "loose_bound": 0}

    prim = np.asarray(shells[0], dtype=np.int64)
    prim_pre = pre[prim]
    prim_post = post[prim]
    prim_disp = prim_post - prim_pre
    prim_moved = float(np.max(np.linalg.norm(prim_disp, axis=1))) > 1e-6 if len(prim) else False

    shells_rigid = 0
    for sh in floating_shells:
        if len(sh) < 3:
            continue
        idx = np.asarray(sh, dtype=np.int64)
        if prim_moved and len(prim) >= 4:
            # Fit rigid+uniform-scale (Umeyama) transform from surrounding primary-shell socket vertices so
            # projected/squashed eyeballs follow the head cleanly without inheriting projection distortion!
            sh_cent = pre[idx].mean(axis=0)
            d2 = np.sum((prim_pre - sh_cent[None, :]) ** 2, axis=1)
            k = min(max(12, len(idx)), len(prim), 64)
            knn = np.argpartition(d2, k - 1)[:k]
            scale_u, R, t = kabsch_rigid_transform_np(prim_pre[knn], prim_post[knn], allow_uniform_scale=True)
            post[idx] = scale_u * (pre[idx] @ R.T) + t[None, :]
        else:
            R, t = kabsch_rigid_transform_np(pre[idx], post[idx])
            post[idx] = (pre[idx] @ R.T) + t[None, :]
        shells_rigid += 1

    # Rebind loose vertices by nearest primary-shell vertex displacement using KDTree when available
    loose_bound = 0
    if loose_idx and len(prim):
        try:
            from mathutils.kdtree import KDTree

            kd = KDTree(len(prim))
            for ki, pt in enumerate(prim_pre):
                kd.insert((float(pt[0]), float(pt[1]), float(pt[2])), ki)
            kd.balance()
            for li in loose_idx:
                _co, nearest, _dist = kd.find((float(pre[li, 0]), float(pre[li, 1]), float(pre[li, 2])))
                post[li] = pre[li] + prim_disp[int(nearest)]
                loose_bound += 1
        except Exception:
            for li in loose_idx:
                d2 = np.sum((prim_pre - pre[li][None, :]) ** 2, axis=1)
                nearest = int(np.argmin(d2))
                post[li] = pre[li] + prim_disp[nearest]
                loose_bound += 1

    return post, {"shells_rigid": shells_rigid, "loose_bound": loose_bound}


__all__ = (
    "apply_rigid_shell_preservation",
    "audit_mesh_topology_guard",
    "kabsch_rigid_transform_np",
)
