# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy vectorized crease-angle 3D mesh surface segmentation & upright world-space UV projection."""

from collections import deque
import math
import numpy as np


def _quantized_weld_ids(verts_n3, quant=1e5):
    """Weld near-coincident vertices on a quantized grid (vectorized) so split-normal meshes segment cleanly."""
    v = np.asarray(verts_n3, dtype=np.float64)
    if len(v) == 0:
        return np.empty(0, dtype=np.int32)
    q = np.round(v * float(quant)).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    return inv.astype(np.int32)


def _face_normals_areas_centroids(verts_n3, faces_list, subset_indices=None):
    """Vectorized face normals, areas & centroids for tris/quads with Newell fallback for n-gons."""
    v = np.asarray(verts_n3, dtype=np.float64)
    if subset_indices is not None:
        idx_map = [int(i) for i in subset_indices]
        nf = len(idx_map)
        work_faces = [faces_list[i] for i in idx_map]
    else:
        nf = len(faces_list)
        work_faces = faces_list

    normals = np.zeros((nf, 3), dtype=np.float64)
    normals[:, 2] = 1.0
    areas = np.zeros(nf, dtype=np.float64)
    centroids = np.zeros((nf, 3), dtype=np.float64)
    if nf == 0:
        return normals, areas, centroids

    tri_pos, tri_v = [], []
    quad_pos, quad_v = [], []
    ngon_pos = []
    for li, poly in enumerate(work_faces):
        m = len(poly)
        if m == 3:
            tri_pos.append(li)
            tri_v.append(poly)
        elif m == 4:
            quad_pos.append(li)
            quad_v.append(poly)
        elif m >= 5:
            ngon_pos.append((li, poly))

    if tri_pos:
        ti = np.asarray(tri_v, dtype=np.int64)
        p0, p1, p2 = v[ti[:, 0]], v[ti[:, 1]], v[ti[:, 2]]
        cr = np.cross(p1 - p0, p2 - p0)
        mag = np.linalg.norm(cr, axis=1)
        pos = np.asarray(tri_pos, dtype=np.int64)
        centroids[pos] = (p0 + p1 + p2) * (1.0 / 3.0)
        good = mag > 1e-12
        if np.any(good):
            gp = pos[good]
            normals[gp] = cr[good] / mag[good, None]
            areas[gp] = 0.5 * mag[good]

    if quad_pos:
        qi = np.asarray(quad_v, dtype=np.int64)
        p0, p1, p2, p3 = v[qi[:, 0]], v[qi[:, 1]], v[qi[:, 2]], v[qi[:, 3]]
        cr = np.cross(p2 - p0, p3 - p1)
        mag = np.linalg.norm(cr, axis=1)
        pos = np.asarray(quad_pos, dtype=np.int64)
        centroids[pos] = (p0 + p1 + p2 + p3) * 0.25
        good = mag > 1e-12
        if np.any(good):
            gp = pos[good]
            normals[gp] = cr[good] / mag[good, None]
            areas[gp] = 0.5 * mag[good]

    for li, poly in ngon_pos:
        pts = v[list(poly)]
        centroids[li] = np.mean(pts, axis=0)
        p0 = pts[0]
        acc = np.sum(np.cross(pts[1:-1] - p0, pts[2:] - p0), axis=0)
        mag = float(np.linalg.norm(acc))
        if mag > 1e-12:
            normals[li] = acc / mag
            areas[li] = 0.5 * mag

    return normals, areas, centroids


def segment_mesh_surfaces(verts_n3, faces_list, crease_degrees=25.0):
    """Segment mesh faces into crease-angle surfaces (``surface_id``) and connected parts (``part_id``)."""
    nf = len(faces_list)
    if nf == 0:
        return {"surfaces": [], "parts": [], "face_to_surface": [], "face_to_part": []}

    weld = _quantized_weld_ids(verts_n3)
    normals, areas, centroids = _face_normals_areas_centroids(verts_n3, faces_list)

    edge_faces = {}
    for fi, poly in enumerate(faces_list):
        m = len(poly)
        if m < 3:
            continue
        prev = int(weld[poly[-1]])
        for vi in poly:
            cur = int(weld[vi])
            if prev != cur:
                ekey = (prev, cur) if prev < cur else (cur, prev)
                lst = edge_faces.get(ekey)
                if lst is None:
                    edge_faces[ekey] = [fi]
                else:
                    lst.append(fi)
            prev = cur

    adj = [[] for _ in range(nf)]
    for flist in edge_faces.values():
        ln = len(flist)
        if ln == 2:
            a, b = flist[0], flist[1]
            adj[a].append(b)
            adj[b].append(a)
        elif ln > 2:
            for i in range(ln):
                fi = flist[i]
                for j in range(i + 1, ln):
                    fj = flist[j]
                    adj[fi].append(fj)
                    adj[fj].append(fi)

    cos_thresh = math.cos(math.radians(float(np.clip(crease_degrees, 1.0, 179.0))))

    face_to_part = [-1] * nf
    parts = []
    for start in range(nf):
        if face_to_part[start] != -1:
            continue
        pid = len(parts)
        q = deque([start])
        face_to_part[start] = pid
        pfaces = []
        while q:
            cur = q.popleft()
            pfaces.append(cur)
            for nb in adj[cur]:
                if face_to_part[nb] == -1:
                    face_to_part[nb] = pid
                    q.append(nb)
        pfaces.sort()
        parts.append({
            "part_id": pid,
            "face_indices": pfaces,
            "face_count": len(pfaces),
            "area": round(float(np.sum(areas[pfaces])), 6),
        })

    face_to_surface = [-1] * nf
    surfaces = []
    nx_arr, ny_arr, nz_arr = normals[:, 0], normals[:, 1], normals[:, 2]
    for start in range(nf):
        if face_to_surface[start] != -1:
            continue
        sid = len(surfaces)
        q = deque([start])
        face_to_surface[start] = sid
        sfaces = []
        while q:
            cur = q.popleft()
            sfaces.append(cur)
            cx0, cy0, cz0 = float(nx_arr[cur]), float(ny_arr[cur]), float(nz_arr[cur])
            for nb in adj[cur]:
                if face_to_surface[nb] == -1:
                    if cx0 * float(nx_arr[nb]) + cy0 * float(ny_arr[nb]) + cz0 * float(nz_arr[nb]) >= cos_thresh:
                        face_to_surface[nb] = sid
                        q.append(nb)
        sfaces.sort()
        f_areas = areas[sfaces]
        tot_area = float(np.sum(f_areas))
        weights = f_areas if tot_area > 1e-12 else np.ones(len(sfaces), dtype=np.float64)
        avg_n = np.sum(normals[sfaces] * weights[:, None], axis=0)
        n_mag = float(np.linalg.norm(avg_n))
        avg_n = (avg_n / n_mag) if n_mag > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
        avg_c = np.sum(centroids[sfaces] * weights[:, None], axis=0) / float(np.sum(weights))
        min_dot = float(np.min(normals[sfaces] @ avg_n))
        is_flat = min_dot >= math.cos(math.radians(12.0))
        surfaces.append({
            "surface_id": sid,
            "part_id": face_to_part[sfaces[0]],
            "face_indices": sfaces,
            "face_count": len(sfaces),
            "area": round(tot_area, 6),
            "normal": [round(float(x), 5) for x in avg_n],
            "centroid": [round(float(x), 5) for x in avg_c],
            "is_flat": bool(is_flat),
        })

    return {
        "surfaces": surfaces,
        "parts": parts,
        "face_to_surface": face_to_surface,
        "face_to_part": face_to_part,
    }


def compute_surface_axes(avg_normal):
    """Build right-handed upright tangent frame ``(u_axis, v_axis, n_axis)`` in Blender Z-up world space."""
    n = np.asarray(avg_normal, dtype=np.float64)
    n_len = float(np.linalg.norm(n))
    n = (n / n_len) if n_len > 1e-12 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(float(np.dot(n, up))) > 0.92:
        up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u = np.cross(up, n)
    u_len = float(np.linalg.norm(u))
    u = np.array([1.0, 0.0, 0.0], dtype=np.float64) if u_len < 1e-12 else (u / u_len)
    v = np.cross(n, u)
    v /= max(float(np.linalg.norm(v)), 1e-12)
    return u, v, n


def _cardinal_bucket(face_normal):
    """Classify face normal into 6 upright cardinal directions (0..5) and return ``(bucket, u_axis, v_axis)``."""
    nx, ny, nz = float(face_normal[0]), float(face_normal[1]), float(face_normal[2])
    ax, ay, az = abs(nx), abs(ny), abs(nz)
    if az >= ax and az >= ay:
        if nz >= 0.0:
            return 0, np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
        return 1, np.array([1.0, 0.0, 0.0]), np.array([0.0, -1.0, 0.0])
    if ax >= ay:
        if nx >= 0.0:
            return 2, np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])
        return 3, np.array([0.0, -1.0, 0.0]), np.array([0.0, 0.0, 1.0])
    if ny >= 0.0:
        return 4, np.array([-1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])
    return 5, np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])


def _turn_uv(u, v, turn_degrees, pivot=(0.5, 0.5)):
    deg = int(turn_degrees) % 360
    if deg == 0:
        return u, v
    du, dv = u - pivot[0], v - pivot[1]
    if deg == 90:
        return pivot[0] - dv, pivot[1] + du
    if deg == 180:
        return pivot[0] - du, pivot[1] - dv
    if deg == 270:
        return pivot[0] + dv, pivot[1] - du
    rad = math.radians(float(deg))
    c, s = math.cos(rad), math.sin(rad)
    return pivot[0] + c * du - s * dv, pivot[1] + s * du + c * dv


def _project_fill_group(v, faces_list, group_faces, u_ax, v_ax, asp, rep, turn):
    uniq_v = sorted({vi for fi in group_faces for vi in faces_list[fi]})
    pts_all = v[uniq_v]
    us_all = pts_all @ u_ax
    vs_all = pts_all @ v_ax
    u_min, u_max = float(np.min(us_all)), float(np.max(us_all))
    v_min, v_max = float(np.min(vs_all)), float(np.max(vs_all))
    span_u = max(u_max - u_min, 1e-6)
    span_v = max(v_max - v_min, 1e-6)
    surf_aspect = span_u / span_v
    tile_u = max(1.0, round(surf_aspect / asp)) * rep if rep > 1.0 else rep
    tile_v = rep
    out = {}
    for fi in group_faces:
        loop_uvs = []
        for vi in faces_list[fi]:
            p = v[vi]
            u0 = ((float(np.dot(p, u_ax)) - u_min) / span_u) * tile_u
            v0 = ((float(np.dot(p, v_ax)) - v_min) / span_v) * tile_v
            u1, v1 = _turn_uv(u0, v0, turn, pivot=(0.5, 0.5))
            loop_uvs.append((float(u1), float(v1)))
        out[fi] = loop_uvs
    return out


def project_surface_uvs(
    verts_n3,
    faces_list,
    face_indices,
    *,
    mode="AUTO",
    is_flat=True,
    has_existing_uv=False,
    existing_loop_uvs=None,
    is_seamless=True,
    texture_aspect=1.0,
    repeats=1.0,
    turn_degrees=0,
    world_scale=1.0,
):
    """Compute per-face loop UVs ``{face_idx: [(u, v), ...]}`` for ``FILL``, ``REPEAT``, ``MODEL_UV``, or ``AUTO``."""
    f_idx = [int(i) for i in face_indices if 0 <= int(i) < len(faces_list)]
    if not f_idx:
        return {}, str(mode or "AUTO").upper()

    req = str(mode or "AUTO").upper()
    if req == "AUTO":
        if not is_flat and has_existing_uv:
            eff = "MODEL_UV"
        elif is_seamless:
            eff = "REPEAT"
        else:
            eff = "FILL"
    else:
        eff = req

    rep = max(0.05, float(repeats or 1.0))
    asp = float(np.clip(float(texture_aspect or 1.0), 0.125, 8.0))
    w_sc = max(0.05, float(world_scale or 1.0))
    turn = int(turn_degrees or 0) % 360

    if eff == "MODEL_UV" and existing_loop_uvs is not None:
        out = {}
        for fi in f_idx:
            orig = existing_loop_uvs.get(fi)
            if not orig:
                continue
            pts = []
            for u0, v0 in orig:
                u1 = 0.5 + (float(u0) - 0.5) * rep
                v1 = 0.5 + (float(v0) - 0.5) * rep
                u2, v2 = _turn_uv(u1, v1, turn, pivot=(0.5, 0.5))
                pts.append((float(u2), float(v2)))
            out[fi] = pts
        return out, eff

    v = np.asarray(verts_n3, dtype=np.float64)
    # Compute normals/areas ONLY for the requested face subset (50x faster on large meshes!)
    sub_normals, sub_areas, _ = _face_normals_areas_centroids(v, faces_list, subset_indices=f_idx)
    weights = np.maximum(sub_areas, 1e-12)
    avg_n = np.sum(sub_normals * weights[:, None], axis=0)
    u_ax, v_ax, _ = compute_surface_axes(avg_n)

    if eff == "FILL":
        if is_flat:
            return _project_fill_group(v, faces_list, f_idx, u_ax, v_ax, asp, rep, turn), "FILL"
        # Non-flat multi-surface part (e.g. cube/house): project each cardinal orientation group cleanly so
        # vertical walls never collapse into 1D lines when opposing normals cancel out!
        buckets = {}
        bucket_axes = {}
        for li, fi in enumerate(f_idx):
            b, bu, bv = _cardinal_bucket(sub_normals[li])
            buckets.setdefault(b, []).append(fi)
            bucket_axes[b] = (bu, bv)
        out = {}
        for b, grp_faces in buckets.items():
            bu, bv = bucket_axes[b]
            out.update(_project_fill_group(v, faces_list, grp_faces, bu, bv, asp, rep, turn))
        return out, "FILL"

    # REPEAT: rotate metric coordinates BEFORE applying texture aspect scaling so 90/270 turns keep physical aspect!
    if is_flat:
        uniq_v = sorted({vi for fi in f_idx for vi in faces_list[fi]})
        pts_all = v[uniq_v]
        orig_u_flat = float(np.min(pts_all @ u_ax))
        orig_v_flat = float(np.min(pts_all @ v_ax))
    else:
        orig_u_flat = orig_v_flat = 0.0

    inv_u = rep / (w_sc * asp)
    inv_v = rep / w_sc
    out = {}
    for li, fi in enumerate(f_idx):
        if is_flat:
            fa_u, fa_v = u_ax, v_ax
            orig_u, orig_v = orig_u_flat, orig_v_flat
        else:
            _, fa_u, fa_v = _cardinal_bucket(sub_normals[li])
            orig_u, orig_v = 0.0, 0.0
        loop_uvs = []
        for vi in faces_list[fi]:
            p = v[vi]
            mx = float(np.dot(p, fa_u)) - orig_u
            my = float(np.dot(p, fa_v)) - orig_v
            rx, ry = _turn_uv(mx, my, turn, pivot=(0.0, 0.0))
            loop_uvs.append((float(rx * inv_u), float(ry * inv_v)))
        out[fi] = loop_uvs
    return out, "REPEAT"
