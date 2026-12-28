# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy PMX vertex welding for smooth morph deformation without seam cracks.

Welds vertices that match within ``pos_tol`` (default ``1e-6`` m) in post-scale rest
position, canonical quantized skinning weights (``weight_tol = 1e-4``), and every
vertex morph delta across all vertex morph targets, while keeping per-loop UVs and
per-loop split custom normals intact. Preserves two-sided opposite-winding geometry
by never merging opposing normals (``dot(n_a, n_b) < -0.5``) and preventing any
merge that would collapse a face or map two distinct faces onto the same 3 vertices.
"""

import numpy as np

# Irrational unit direction for Cauchy-Schwarz 1D sweep-and-prune:
# |u . (p_a - p_b)| <= ||p_a - p_b|| <= pos_tol for any two points within pos_tol,
# without collapsing axis-aligned planes (like X = 0 symmetry seams) onto one scalar.
_SWEEP_AXIS = np.array((0.6180339887498949, 0.5257311121191336, 0.5847859891224276), dtype=np.float64)
_SWEEP_AXIS = _SWEEP_AXIS / float(np.linalg.norm(_SWEEP_AXIS))


def _axes(vector, scale):
    x, y, z = vector
    return (x * scale, z * scale, y * scale)


def _aggregate_weights(vertex, bone_count):
    acc = {}
    for b_idx, w in vertex["weights"]:
        if 0 <= b_idx < bone_count and w > 0.0:
            acc[b_idx] = acc.get(b_idx, 0.0) + float(w)
    return acc


def _skin_signature(vertex, bone_count, inv_weight_tol):
    acc = _aggregate_weights(vertex, bone_count)
    if not acc:
        return ()
    items = []
    for b_idx, w in acc.items():
        q = int(round(w * inv_weight_tol))
        if q > 0:
            items.append((b_idx, q))
    items.sort()
    return tuple(items)


def _build_vertex_morph_map(morphs, n_verts, scale):
    """Map ``vertex_index -> {morph_index: (dx, dy, dz)}`` in post-scale Blender metres."""
    v_morphs = {}
    for m_idx, morph in enumerate(morphs):
        if morph.get("kind") != "vertex":
            continue
        offsets = morph.get("offsets") or ()
        if not offsets:
            continue
        local = {}
        for off in offsets:
            vi = off["vertex"]
            if 0 <= vi < n_verts:
                dx, dy, dz = _axes(off["offset"], scale)
                if vi in local:
                    px, py, pz = local[vi]
                    local[vi] = (px + dx, py + dy, pz + dz)
                else:
                    local[vi] = (dx, dy, dz)
        for vi, delta in local.items():
            if delta[0] * delta[0] + delta[1] * delta[1] + delta[2] * delta[2] > 1e-18:
                v_morphs.setdefault(vi, {})[m_idx] = delta
    return v_morphs


def _morphs_match(ma, mb, tol_sq):
    if ma is None and mb is None:
        return True
    if ma is None:
        return all(d[0] * d[0] + d[1] * d[1] + d[2] * d[2] <= tol_sq for d in mb.values())
    if mb is None:
        return all(d[0] * d[0] + d[1] * d[1] + d[2] * d[2] <= tol_sq for d in ma.values())
    for m_idx, da in ma.items():
        db = mb.get(m_idx)
        if db is None:
            if da[0] * da[0] + da[1] * da[1] + da[2] * da[2] > tol_sq:
                return False
        else:
            dx, dy, dz = da[0] - db[0], da[1] - db[1], da[2] - db[2]
            if dx * dx + dy * dy + dz * dz > tol_sq:
                return False
    for m_idx, db in mb.items():
        if m_idx not in ma:
            if db[0] * db[0] + db[1] * db[1] + db[2] * db[2] > tol_sq:
                return False
    return True


def _tri_key(a, b, c):
    if a > b:
        a, b = b, a
    if b > c:
        b, c = c, b
    if a > b:
        a, b = b, a
    return (a, b, c)


def _normalize_normals(vertices, normals=None):
    """Return unit float64 normals shape ``(N, 3)`` (zero vector preserved for zero-length inputs)."""
    n_verts = len(vertices)
    if n_verts == 0:
        return np.empty((0, 3), dtype=np.float64)
    if normals is None:
        arr = np.fromiter(
            (c for v in vertices for c in _axes(v["normal"], 1.0)),
            dtype=np.float64,
            count=n_verts * 3,
        ).reshape((n_verts, 3))
    else:
        arr = np.asarray(normals, dtype=np.float64).reshape((n_verts, 3)).copy()
    lens = np.linalg.norm(arr, axis=1, keepdims=True)
    valid = lens > 1e-12
    np.divide(arr, lens, out=arr, where=valid)
    arr[~valid.ravel()] = 0.0
    return arr


def _normals_oppose(norms_a, norms_b, threshold=-0.5):
    for ax, ay, az in norms_a:
        for bx, by, bz in norms_b:
            if ax * bx + ay * by + az * bz < threshold:
                return True
    return False


def weld_vertices(vertices, morphs, bone_count, scale=0.08, *, pos_tol=1e-6, weight_tol=1e-4,
                  faces=None, normals=None, normal_dot_min=-0.5):
    """Compute canonical welded vertex mapping for PMX ``vertices``.

    Returns ``(keep_indices, remap, pos_m, v_morphs)`` where:
    - ``keep_indices`` is ``int32`` shape ``(M,)`` (canonical original vertex index per welded vertex)
    - ``remap`` is ``int32`` shape ``(N,)`` (maps each original vertex index to ``0..M-1``)
    - ``pos_m`` is ``float64`` shape ``(N, 3)`` (post-scale Blender rest positions)
    - ``v_morphs`` is ``{orig_v_idx: {morph_idx: (dx, dy, dz)}}`` in Blender metres
    """
    n_verts = len(vertices)
    if n_verts == 0:
        empty_i = np.empty(0, dtype=np.int32)
        return empty_i, empty_i, np.empty((0, 3), dtype=np.float64), {}

    pos_m = np.fromiter(
        (c for v in vertices for c in _axes(v["position"], scale)),
        dtype=np.float64,
        count=n_verts * 3,
    ).reshape((n_verts, 3))
    n_arr = _normalize_normals(vertices, normals)
    unit_n = [(float(n_arr[i, 0]), float(n_arr[i, 1]), float(n_arr[i, 2])) for i in range(n_verts)]
    v_morphs = _build_vertex_morph_map(morphs, n_verts, scale)

    proj = pos_m @ _SWEEP_AXIS
    order = np.argsort(proj, kind="mergesort")
    proj_s = proj[order]
    hi = np.searchsorted(proj_s, proj_s + pos_tol, side="right")

    parent = list(range(n_verts))
    canon = list(range(n_verts))
    group_norms = {}
    tol_sq = float(pos_tol) * float(pos_tol)
    inv_weight_tol = 1.0 / float(weight_tol)
    skin_cache = {}

    has_faces = bool(faces)
    if has_faces:
        fa, fb, fc = [], [], []
        group_faces = [[] for _ in range(n_verts)]
        active_keys = {}
        for a_v, b_v, c_v in faces:
            if (0 <= a_v < n_verts and 0 <= b_v < n_verts and 0 <= c_v < n_verts
                    and a_v != b_v and b_v != c_v and a_v != c_v):
                fi = len(fa)
                fa.append(a_v)
                fb.append(b_v)
                fc.append(c_v)
                group_faces[a_v].append(fi)
                group_faces[b_v].append(fi)
                group_faces[c_v].append(fi)
                k_tri = _tri_key(a_v, b_v, c_v)
                active_keys[k_tri] = active_keys.get(k_tri, 0) + 1

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def skin_of(i):
        sig = skin_cache.get(i)
        if sig is None:
            sig = _skin_signature(vertices[i], bone_count, inv_weight_tol)
            skin_cache[i] = sig
        return sig

    order_list = order.tolist()
    hi_list = hi.tolist()
    px_arr, py_arr, pz_arr = pos_m[:, 0], pos_m[:, 1], pos_m[:, 2]

    for k in range(n_verts):
        end = hi_list[k]
        if end <= k + 1:
            continue
        a = order_list[k]
        span = end - (k + 1)
        if span <= 16:
            ax, ay, az = float(px_arr[a]), float(py_arr[a]), float(pz_arr[a])
            candidates = []
            for j in range(k + 1, end):
                b = order_list[j]
                dx = float(px_arr[b]) - ax
                dy = float(py_arr[b]) - ay
                dz = float(pz_arr[b]) - az
                if dx * dx + dy * dy + dz * dz <= tol_sq:
                    candidates.append(b)
        else:
            sl = order[k + 1:end]
            diffs = pos_m[sl] - pos_m[a]
            mask = np.einsum("ij,ij->i", diffs, diffs) <= tol_sq
            candidates = sl[mask].tolist()

        for b in candidates:
            ra, rb = find(a), find(b)
            if ra == rb:
                continue
            if has_faces:
                if len(group_faces[ra]) < len(group_faces[rb]):
                    ra, rb = rb, ra
            elif canon[ra] > canon[rb]:
                ra, rb = rb, ra
            ca, cb = canon[ra], canon[rb]
            dx = float(px_arr[ca]) - float(px_arr[cb])
            dy = float(py_arr[ca]) - float(py_arr[cb])
            dz = float(pz_arr[ca]) - float(pz_arr[cb])
            if dx * dx + dy * dy + dz * dz > tol_sq:
                continue
            if skin_of(ca) != skin_of(cb):
                continue
            if not _morphs_match(v_morphs.get(ca), v_morphs.get(cb), tol_sq):
                continue
            ga = group_norms.get(ra)
            gb = group_norms.get(rb)
            if ga is None and gb is None:
                na, nb = unit_n[ra], unit_n[rb]
                if na[0] * nb[0] + na[1] * nb[1] + na[2] * nb[2] < normal_dot_min:
                    continue
            else:
                vals_a = ga.values() if ga is not None else (unit_n[ra],)
                vals_b = gb.values() if gb is not None else (unit_n[rb],)
                if _normals_oppose(vals_a, vals_b, normal_dot_min):
                    continue
            if has_faces:
                rb_faces = group_faces[rb]
                if rb_faces:
                    pending = []
                    conflict = False
                    for fi in rb_faces:
                        v0, v1, v2 = fa[fi], fb[fi], fc[fi]
                        if v0 == ra or v1 == ra or v2 == ra:
                            conflict = True
                            break
                        nv0 = ra if v0 == rb else v0
                        nv1 = ra if v1 == rb else v1
                        nv2 = ra if v2 == rb else v2
                        nk = _tri_key(nv0, nv1, nv2)
                        if nk in active_keys:
                            conflict = True
                            break
                        pending.append((fi, _tri_key(v0, v1, v2), nv0, nv1, nv2, nk))
                    if conflict:
                        continue
                    for fi, ok, nv0, nv1, nv2, nk in pending:
                        cnt = active_keys[ok] - 1
                        if cnt > 0:
                            active_keys[ok] = cnt
                        else:
                            del active_keys[ok]
                        fa[fi], fb[fi], fc[fi] = nv0, nv1, nv2
                        active_keys[nk] = active_keys.get(nk, 0) + 1
                    group_faces[ra].extend(rb_faces)
                    group_faces[rb] = ()
            if ga is None:
                na = unit_n[ra]
                ga = {(round(na[0], 4), round(na[1], 4), round(na[2], 4)): na}
                group_norms[ra] = ga
            if gb is None:
                nb = unit_n[rb]
                ga.setdefault((round(nb[0], 4), round(nb[1], 4), round(nb[2], 4)), nb)
            else:
                for k_n, v_n in gb.items():
                    ga.setdefault(k_n, v_n)
                del group_norms[rb]
            parent[rb] = ra
            if cb < ca:
                canon[ra] = cb

    roots = [canon[find(i)] for i in range(n_verts)]
    root_to_new = {}
    keep = []
    remap_list = [0] * n_verts
    for i, r in enumerate(roots):
        new_idx = root_to_new.get(r)
        if new_idx is None:
            new_idx = len(keep)
            root_to_new[r] = new_idx
            keep.append(r)
        remap_list[i] = new_idx

    return (
        np.asarray(keep, dtype=np.int32),
        np.asarray(remap_list, dtype=np.int32),
        pos_m,
        v_morphs,
    )


def filter_valid_faces(welded_corners, loop_normals, loop_uvs, material_index, n_verts):
    """Drop degenerate or duplicate-vertex-set triangles before Blender mesh creation.

    Returns ``(n_valid, corners, normals, uvs, mat_indices, face_normal_map, dropped)`` where
    ``face_normal_map`` maps each kept face's sorted 3-vertex key to ``{vert_idx: normal}``.
    """
    n_faces = len(welded_corners) // 3
    if n_faces == 0:
        return 0, [], [], np.empty(0, dtype=np.float32), [], {}, 0
    seen = set()
    keep_faces = []
    face_normal_map = {}
    for fi in range(n_faces):
        base = fi * 3
        v0, v1, v2 = welded_corners[base], welded_corners[base + 1], welded_corners[base + 2]
        if (v0 == v1 or v1 == v2 or v0 == v2
                or not (0 <= v0 < n_verts and 0 <= v1 < n_verts and 0 <= v2 < n_verts)):
            continue
        key = _tri_key(v0, v1, v2)
        if key in seen:
            continue
        seen.add(key)
        keep_faces.append(fi)
        face_normal_map[key] = {
            v0: loop_normals[base],
            v1: loop_normals[base + 1],
            v2: loop_normals[base + 2],
        }
    n_valid = len(keep_faces)
    dropped = n_faces - n_valid
    if dropped == 0:
        return n_valid, welded_corners, loop_normals, loop_uvs, material_index, face_normal_map, 0
    out_corners, out_normals, out_mats, out_uv_idx = [], [], [], []
    uv_2d = loop_uvs.reshape((-1, 2))
    for fi in keep_faces:
        base = fi * 3
        out_corners.extend((welded_corners[base], welded_corners[base + 1], welded_corners[base + 2]))
        out_normals.extend((loop_normals[base], loop_normals[base + 1], loop_normals[base + 2]))
        out_uv_idx.extend((base, base + 1, base + 2))
        out_mats.append(material_index[fi])
    out_uvs = uv_2d[out_uv_idx].astype(np.float32, copy=False).ravel() if out_uv_idx else np.empty(0, dtype=np.float32)
    return n_valid, out_corners, out_normals, out_uvs, out_mats, face_normal_map, dropped


def align_post_validate_normals(poly_vertex_tuples, face_normal_map):
    """Map surviving post-``mesh.validate()`` polygons back to their exact source corner normals."""
    aligned = []
    for verts in poly_vertex_tuples:
        if len(verts) == 3:
            nmap = face_normal_map.get(_tri_key(verts[0], verts[1], verts[2]))
            if nmap is not None:
                for vi in verts:
                    aligned.append(nmap.get(vi, (0.0, 0.0, 0.0)))
                continue
        for _ in verts:
            aligned.append((0.0, 0.0, 0.0))
    return aligned


def prepare_pmx_mesh(data, scale=0.08, *, weld_vertices_flag=True, pos_tol=1e-6, weight_tol=1e-4):
    """Build welded (or unwelded) positions, corners, per-loop UVs/normals, weights, and morphs."""
    vertices = data["vertices"]
    faces = data["faces"]
    morphs = data["morphs"]
    bone_count = len(data["bones"])
    n_verts = len(vertices)

    if weld_vertices_flag and n_verts > 0:
        unit_normals = _normalize_normals(vertices)
        keep_indices, remap, pos_m, v_morphs = weld_vertices(
            vertices, morphs, bone_count, scale=scale, pos_tol=pos_tol, weight_tol=weight_tol,
            faces=faces, normals=unit_normals,
        )
    else:
        keep_indices = np.arange(n_verts, dtype=np.int32)
        remap = keep_indices
        pos_m = np.fromiter(
            (c for v in vertices for c in _axes(v["position"], scale)),
            dtype=np.float64,
            count=n_verts * 3,
        ).reshape((n_verts, 3)) if n_verts else np.empty((0, 3), dtype=np.float64)
        v_morphs = _build_vertex_morph_map(morphs, n_verts, scale)

    welded_count = int(len(keep_indices))
    positions = pos_m[keep_indices].astype(np.float32, copy=False).ravel() if welded_count else np.empty(0, dtype=np.float32)

    orig_corners = [i for a, b, c in faces for i in (a, c, b)]
    if orig_corners:
        remap_list = remap.tolist()
        welded_corners = [remap_list[i] for i in orig_corners]
        loop_normals = [_axes(vertices[i]["normal"], 1.0) for i in orig_corners]
        loop_uvs = np.fromiter(
            (val for i in orig_corners for val in (vertices[i]["uv"][0], 1.0 - vertices[i]["uv"][1])),
            dtype=np.float32,
            count=len(orig_corners) * 2,
        )
    else:
        welded_corners, loop_normals, loop_uvs = [], [], np.empty(0, dtype=np.float32)

    sdef_qdef_count = sum(1 for v in vertices if v["deform"] in ("SDEF", "QDEF"))
    weighted_bones = set()
    weight_batches = {}
    for w_idx, orig_idx in enumerate(keep_indices.tolist()):
        for b_idx, w in _aggregate_weights(vertices[orig_idx], bone_count).items():
            weighted_bones.add(b_idx)
            key = (b_idx, round(float(w), 6))
            weight_batches.setdefault(key, []).append(w_idx)

    # Remap vertex morphs using canonical representative per welded group so deltas NEVER double.
    per_morph = {}
    for w_idx, orig_idx in enumerate(keep_indices.tolist()):
        m_map = v_morphs.get(orig_idx)
        if m_map:
            for m_idx, delta in m_map.items():
                per_morph.setdefault(m_idx, []).append((w_idx, delta))

    vertex_morph_arrays = {}
    for m_idx, pairs in per_morph.items():
        vertex_morph_arrays[m_idx] = (
            np.asarray([p[0] for p in pairs], dtype=np.int32),
            np.asarray([p[1] for p in pairs], dtype=np.float32),
        )

    return {
        "positions": positions,
        "vertex_count": welded_count,
        "raw_vertex_count": n_verts,
        "welded_removed": n_verts - welded_count,
        "keep_indices": keep_indices,
        "remap": remap,
        "orig_corners": orig_corners,
        "welded_corners": welded_corners,
        "loop_normals": loop_normals,
        "loop_uvs": loop_uvs,
        "weighted_bones": weighted_bones,
        "weight_batches": weight_batches,
        "sdef_qdef_count": sdef_qdef_count,
        "vertex_morph_arrays": vertex_morph_arrays,
    }
