# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized NumPy ``foreach_set`` mesh builder with BMesh fallback for procedural kernels."""

import itertools
import math

import bmesh

try:
    import numpy as _np
except ImportError:
    _np = None

from .action_context import _check_counts
from .refusal_codes import RefusalError

_CHAIN = itertools.chain.from_iterable
# Blender's RNA foreach_set/foreach_get C++ fast path requires format 'i' (C int = np.intc).
# On Windows LLP64, np.int32 has format 'l' (C long) and silently falls back to a Python loop.
_INT_DTYPE = _np.intc if _np is not None else None
_UV_SLAB = 65_536


def apply_shading_bm(bm, shade, smooth_angle_deg=35.0):
    """Apply FLAT, SMOOTH, or dihedral-angle AUTO_SMOOTH shading in pure BMesh."""
    mode = str(shade or "AUTO_SMOOTH").upper()
    if mode == "FLAT":
        for face in bm.faces:
            face.smooth = False
        for edge in bm.edges:
            edge.smooth = False
        return
    if mode == "SMOOTH":
        for face in bm.faces:
            face.smooth = True
        for edge in bm.edges:
            edge.smooth = True
        return
    thresh = math.radians(float(smooth_angle_deg)) + 1e-6
    for face in bm.faces:
        face.smooth = True
    for edge in bm.edges:
        edge.smooth = (edge.calc_face_angle(0.0) <= thresh) if edge.is_manifold else True


def apply_box_uv_bm(bm, uv_name="UVMap"):
    """Assign deterministic triplanar box-projected UVs directly on a BMesh."""
    uv_layer = bm.loops.layers.uv.get(uv_name) or bm.loops.layers.uv.new(uv_name)
    for face in bm.faces:
        n = face.normal
        ax = max(range(3), key=lambda idx: abs(n[idx]))
        u_idx, v_idx = ((1, 2), (0, 2), (0, 1))[ax]
        for loop in face.loops:
            co = loop.vert.co
            loop[uv_layer].uv = (float(co[u_idx]), float(co[v_idx]))
    return uv_name


def _canonical_face_key(face):
    """Return BM_face_exists-equivalent canonical cyclic vertex tuple, or None if degenerate."""
    m = len(face)
    if m < 3:
        return None
    if m == 3:
        a, b, c = face
        if a == b or b == c or a == c:
            return None
        return (a, b, c) if a < b < c else tuple(sorted(face))
    if m == 4:
        a, b, c, d = face
        if a == b or a == c or a == d or b == c or b == d or c == d:
            return None
        min_v = a
        min_i = 0
        if b < min_v:
            min_v, min_i = b, 1
        if c < min_v:
            min_v, min_i = c, 2
        if d < min_v:
            min_i = 3
        rot = (face[min_i], face[(min_i + 1) & 3], face[(min_i + 2) & 3], face[(min_i + 3) & 3])
        return (rot[0], rot[3], rot[2], rot[1]) if rot[3] < rot[1] else rot
    if len(set(face)) != m:
        return None
    min_i = min(range(m), key=face.__getitem__)
    rot = tuple(face[min_i:]) + tuple(face[:min_i])
    return (rot[0],) + rot[:0:-1] if rot[-1] < rot[1] else rot


def _dedupe_faces(faces, face_uvs=None):
    """Filter degenerate/duplicate faces matching BMesh ``faces.new`` cyclic semantics."""
    seen, kept = set(), []
    kept_uvs = [] if face_uvs is not None else None
    for fi, f in enumerate(faces):
        key = _canonical_face_key(f)
        if key is None or key in seen:
            continue
        seen.add(key)
        kept.append(f)
        if kept_uvs is not None:
            kept_uvs.append(face_uvs[fi] if fi < len(face_uvs) else None)
    return kept, kept_uvs


def _uniform_arity(faces):
    """Return shared face vertex count (3 or 4) if all faces have that arity, else 0."""
    if _np is not None and isinstance(faces, _np.ndarray):
        return int(faces.shape[1]) if (faces.ndim == 2 and faces.shape[1] in (3, 4)) else 0
    first = len(faces[0])
    if first not in (3, 4):
        return 0
    return first if all(len(f) == first for f in faces) else 0


def _dedupe_uniform_np(f_np):
    """Vectorized BM_face_exists-exact cyclic duplicate/degenerate face filter."""
    arity = f_np.shape[1]
    s = _np.sort(f_np, axis=1)
    valid_mask = (s[:, 1:] != s[:, :-1]).all(axis=1)
    valid_idx = _np.flatnonzero(valid_mask)
    if not valid_idx.size:
        return valid_idx
    if arity == 3:
        canon = _np.ascontiguousarray(s[valid_idx])
    else:
        fv = f_np[valid_idx]
        min_pos = _np.argmin(fv, axis=1)
        rows = _np.arange(len(fv))
        c0 = fv[rows, min_pos]
        c1 = fv[rows, (min_pos + 1) & 3]
        c2 = fv[rows, (min_pos + 2) & 3]
        c3 = fv[rows, (min_pos + 3) & 3]
        flip = c3 < c1
        canon = _np.ascontiguousarray(
            _np.column_stack((c0, _np.where(flip, c3, c1), c2, _np.where(flip, c1, c3)))
        )
    width = canon.dtype.itemsize * arity
    _, first_pos = _np.unique(canon.view(_np.dtype((_np.void, width))).ravel(), return_index=True)
    if first_pos.size == len(f_np) and valid_idx.size == len(f_np):
        return None  # All faces already valid and unique; skip re-indexing copy.
    first_pos.sort()
    return valid_idx[first_pos]


def _compute_face_normals_np(verts_np, loops_np, starts_np, totals_np, arity, f_np=None):
    """Compute BMesh-exact unit face normals in float32 (zero vector for zero-area faces)."""
    nf = len(totals_np)
    if nf == 0:
        return _np.empty((0, 3), dtype=_np.float32)
    if arity == 3 and f_np is not None:
        v0 = verts_np[f_np[:, 0]]
        fn = _np.cross(verts_np[f_np[:, 1]] - v0, verts_np[f_np[:, 2]] - v0)
    elif arity == 4 and f_np is not None:
        fn = _np.cross(verts_np[f_np[:, 0]] - verts_np[f_np[:, 2]],
                       verts_np[f_np[:, 1]] - verts_np[f_np[:, 3]])
    else:
        nl = loops_np.size
        next_idx = _np.arange(nl, dtype=_INT_DTYPE) + 1
        next_idx[starts_np + totals_np - 1] = starts_np
        v_prev = verts_np[loops_np]
        v_curr = verts_np[loops_np[next_idx]]
        d = v_prev - v_curr
        s = v_prev + v_curr
        loop_face = _np.repeat(_np.arange(nf, dtype=_INT_DTYPE), totals_np)
        fn_acc = _np.zeros((nf, 3), dtype=_np.float64)
        _np.add.at(fn_acc[:, 0], loop_face, d[:, 1] * s[:, 2])
        _np.add.at(fn_acc[:, 1], loop_face, d[:, 2] * s[:, 0])
        _np.add.at(fn_acc[:, 2], loop_face, d[:, 0] * s[:, 1])
        fn = fn_acc.astype(_np.float32)
    # Match Blender BLI normalize_v3 threshold (1e-35f) so degenerate faces keep (0, 0, 0).
    norm_sq = _np.einsum("ij,ij->i", fn, fn)
    valid = norm_sq > 1e-35
    inv_len = _np.where(valid, 1.0 / _np.sqrt(_np.where(valid, norm_sq, 1.0)), 0.0).astype(_np.float32)
    return fn * inv_len[:, None]


def _apply_shading_mesh_np(mesh, totals_np, shade, smooth_angle_deg, face_normals):
    """Apply FLAT, SMOOTH, or BMesh-exact dihedral AUTO_SMOOTH via vectorized foreach_set."""
    mode = str(shade or "AUTO_SMOOTH").upper()
    nf, ne = len(mesh.polygons), len(mesh.edges)
    if mode == "FLAT":
        if nf:
            mesh.polygons.foreach_set("use_smooth", _np.zeros(nf, dtype=bool))
        if ne:
            attr = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
            attr.data.foreach_set("value", _np.ones(ne, dtype=bool))
        return face_normals
    if nf:
        mesh.polygons.foreach_set("use_smooth", _np.ones(nf, dtype=bool))
    if mode == "SMOOTH" or ne == 0 or nf < 2:
        return face_normals
    nl = len(mesh.loops)
    if nl == 0:
        return face_normals
    edge_idx = _np.empty(nl, dtype=_INT_DTYPE)
    mesh.loops.foreach_get("edge_index", edge_idx)
    loop_face = _np.repeat(_np.arange(nf, dtype=_INT_DTYPE), totals_np)
    edge_count = _np.bincount(edge_idx, minlength=ne)
    m_idx = _np.flatnonzero(edge_count == 2)
    if not m_idx.size:
        return face_normals
    f_last = _np.zeros(ne, dtype=_INT_DTYPE)
    f_last[edge_idx] = loop_face
    f_sum = _np.rint(_np.bincount(edge_idx, weights=loop_face, minlength=ne)).astype(_np.int64)
    f0 = (f_sum[m_idx] - f_last[m_idx]).astype(_INT_DTYPE)
    f1 = f_last[m_idx]
    n0 = face_normals[f0]
    n1 = face_normals[f1]
    # Exact Blender BLI angle_normalized_v3v3 chord-length formula (math_vector.cc:336-350):
    # avoids float32 dot-product false positives at 0 deg on identical diagonal normals AND matches
    # BMesh's exact pi/3 dihedral angle when one adjacent face is degenerate (normal = 0,0,0).
    dots = _np.einsum("ij,ij->i", n0, n1)
    diff_len = _np.linalg.norm(n0 - n1, axis=1)
    sum_len = _np.linalg.norm(n0 + n1, axis=1)
    angles = _np.where(
        dots >= 0.0,
        2.0 * _np.arcsin(_np.clip(diff_len * 0.5, -1.0, 1.0)),
        math.pi - 2.0 * _np.arcsin(_np.clip(sum_len * 0.5, -1.0, 1.0)),
    )
    thresh = math.radians(float(smooth_angle_deg)) + 1e-6
    sharp_m = angles > thresh
    if sharp_m.any():
        sharp = _np.zeros(ne, dtype=bool)
        sharp[m_idx] = sharp_m
        attr = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
        attr.data.foreach_set("value", sharp)
    return face_normals


def _apply_box_uv_mesh_np(mesh, verts_np, loops_np, totals_np, face_normals, uv_name="UVMap"):
    """Assign deterministic triplanar box-projected UVs in bounded-RAM slabs via foreach_set."""
    nf, nl = len(mesh.polygons), loops_np.size
    if nf == 0 or nl == 0:
        return None
    face_ax = _np.argmax(_np.abs(face_normals), axis=1)
    loop_ax = _np.repeat(face_ax, totals_np)
    u_table = _np.array([1, 0, 0], dtype=_np.intp)
    v_table = _np.array([2, 2, 1], dtype=_np.intp)
    uvs = _np.empty((nl, 2), dtype=_np.float32)
    for s0 in range(0, nl, _UV_SLAB):
        s1 = min(nl, s0 + _UV_SLAB)
        slab_ax = loop_ax[s0:s1]
        slab_co = verts_np[loops_np[s0:s1]]
        ar = _np.arange(s1 - s0)
        uvs[s0:s1, 0] = slab_co[ar, u_table[slab_ax]]
        uvs[s0:s1, 1] = slab_co[ar, v_table[slab_ax]]
    uv_layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name, do_init=False)
    uv_layer.data.foreach_set("uv", uvs.ravel())
    return uv_name


def _flatten_uvs_np(kept_faces, kept_uvs, nl):
    if isinstance(kept_uvs, _np.ndarray):
        arr = _np.ascontiguousarray(kept_uvs, dtype=_np.float32).ravel()
        if arr.size == nl * 2:
            return arr
    if len(kept_uvs) == len(kept_faces) and all(
        fuv is not None and len(fuv) == len(f) for f, fuv in zip(kept_faces, kept_uvs)
    ):
        return _np.fromiter(_CHAIN(_CHAIN(kept_uvs)), dtype=_np.float32, count=nl * 2)
    out = _np.zeros(nl * 2, dtype=_np.float32)
    pos = 0
    for fi, f in enumerate(kept_faces):
        m = len(f)
        fuv = kept_uvs[fi] if fi < len(kept_uvs) else None
        if fuv is not None:
            for k in range(min(m, len(fuv))):
                uv = fuv[k]
                out[pos + k * 2] = float(uv[0])
                out[pos + k * 2 + 1] = float(uv[1])
        pos += m * 2
    return out


def build_mesh_fast(mesh, verts, faces, *, edges=(), face_uvs=None, shade="AUTO_SMOOTH",
                    smooth_angle_deg=35.0, uv_mode="NONE", require_faces=False,
                    error_label="mesh", trusted_unique=False):
    """Populate ``mesh`` via vectorized NumPy ``foreach_set`` when possible, else BMesh fallback."""
    uv_upper = str(uv_mode or "NONE").upper()
    mode_upper = str(shade or "AUTO_SMOOTH").upper()
    n_raw_faces = len(faces)
    n_edges = len(edges)
    use_fast = _np is not None and n_raw_faces > 0 and n_edges == 0
    if use_fast:
        nv = len(verts)
        if isinstance(verts, _np.ndarray):
            verts_np = _np.ascontiguousarray(verts, dtype=_np.float32).reshape(nv, 3)
            verts_flat = verts_np.ravel()
        else:
            verts_flat = _np.fromiter(_CHAIN(verts), dtype=_np.float32, count=nv * 3) if nv else _np.empty(0, dtype=_np.float32)
            verts_np = verts_flat.reshape(nv, 3)
        arity = _uniform_arity(faces)
        kept_uvs = face_uvs if uv_upper == "PARAMETRIC" else None
        f_np = None
        if arity:
            if isinstance(faces, _np.ndarray):
                f_np = _np.ascontiguousarray(faces, dtype=_INT_DTYPE)
            else:
                f_np = _np.fromiter(_CHAIN(faces), dtype=_INT_DTYPE, count=n_raw_faces * arity).reshape(n_raw_faces, arity)
            if f_np.size and (nv == 0 or int(f_np.min()) < 0 or int(f_np.max()) >= nv):
                raise IndexError(f"{error_label} face vertex index out of range [0, {nv - 1}]")
            if not trusted_unique:
                keep_idx = _dedupe_uniform_np(f_np)
                if keep_idx is not None:
                    f_np = f_np[keep_idx]
                    if kept_uvs is not None:
                        if isinstance(kept_uvs, _np.ndarray):
                            kept_uvs = kept_uvs[keep_idx]
                        else:
                            kept_uvs = [kept_uvs[int(i)] if int(i) < len(kept_uvs) else None for i in keep_idx]
            nf = len(f_np)
            nl = nf * arity
            loops_np = f_np.ravel()
            totals_np = _np.full(nf, arity, dtype=_INT_DTYPE)
            starts_np = _np.arange(0, nl, arity, dtype=_INT_DTYPE)
            kept_faces = f_np
        else:
            kept_faces, kept_uvs = _dedupe_faces(faces, kept_uvs) if not trusted_unique else (list(faces), kept_uvs)
            nf = len(kept_faces)
            totals_np = _np.fromiter((len(f) for f in kept_faces), dtype=_INT_DTYPE, count=nf) if nf else _np.empty(0, dtype=_INT_DTYPE)
            nl = int(totals_np.sum()) if nf else 0
            starts_np = _np.empty(nf, dtype=_INT_DTYPE)
            if nf:
                starts_np[0] = 0
                if nf > 1:
                    _np.cumsum(totals_np[:-1], out=starts_np[1:])
            loops_np = _np.fromiter(_CHAIN(kept_faces), dtype=_INT_DTYPE, count=nl) if nl else _np.empty(0, dtype=_INT_DTYPE)
            if loops_np.size and (nv == 0 or int(loops_np.min()) < 0 or int(loops_np.max()) >= nv):
                raise IndexError(f"{error_label} face vertex index out of range [0, {nv - 1}]")

        if nf == 0:
            if require_faces:
                raise RefusalError(f"{error_label} produced no valid faces", code="VALIDATION")
            if nv:
                mesh.vertices.add(nv)
                mesh.vertices.foreach_set("co", verts_flat)
                mesh.update()
            return None

        mesh.vertices.add(nv)
        mesh.loops.add(nl)
        mesh.polygons.add(nf)
        mesh.vertices.foreach_set("co", verts_flat)
        mesh.loops.foreach_set("vertex_index", loops_np)
        mesh.polygons.foreach_set("loop_start", starts_np)
        uv_name = None
        if uv_upper == "PARAMETRIC" and kept_uvs is not None:
            uv_layer = mesh.uv_layers.get("UVMap") or mesh.uv_layers.new(name="UVMap", do_init=False)
            uv_layer.data.foreach_set("uv", _flatten_uvs_np(kept_faces, kept_uvs, nl))
            uv_name = "UVMap"
        if mode_upper == "SMOOTH":
            mesh.polygons.foreach_set("use_smooth", _np.ones(nf, dtype=bool))
        mesh.update(calc_edges=True)
        for sel_attr in (".select_vert", ".select_edge", ".select_poly"):
            attr = mesh.attributes.get(sel_attr)
            if attr is not None:
                mesh.attributes.remove(attr)
        _check_counts(len(mesh.vertices), len(mesh.edges), len(mesh.polygons))
        need_normals = (mode_upper == "AUTO_SMOOTH") or (uv_upper == "BOX")
        face_normals = _compute_face_normals_np(verts_np, loops_np, starts_np, totals_np, arity, f_np) if need_normals else None
        if mode_upper != "SMOOTH":
            _apply_shading_mesh_np(mesh, totals_np, shade, smooth_angle_deg, face_normals)
        if uv_upper == "BOX":
            uv_name = _apply_box_uv_mesh_np(mesh, verts_np, loops_np, totals_np, face_normals, uv_name="UVMap")
        return uv_name

    bm = bmesh.new()
    uv_name = None
    try:
        bm_verts = [bm.verts.new(co) for co in verts]
        uv_layer = bm.loops.layers.uv.new("UVMap") if (uv_upper == "PARAMETRIC" and face_uvs is not None) else None
        if uv_layer is not None:
            uv_name = "UVMap"
        for fi, f in enumerate(faces):
            fverts = tuple(bm_verts[idx] for idx in f)
            if len(set(fverts)) < 3:
                continue
            try:
                bm_face = bm.faces.new(fverts)
            except ValueError:
                continue
            if uv_layer is not None and fi < len(face_uvs) and face_uvs[fi] is not None:
                for loop, uv in zip(bm_face.loops, face_uvs[fi]):
                    loop[uv_layer].uv = uv
        for a, b in edges:
            try:
                bm.edges.new((bm_verts[a], bm_verts[b]))
            except ValueError:
                continue
        if require_faces and not bm.faces:
            raise RefusalError(f"{error_label} produced no valid faces", code="VALIDATION")
        bm.normal_update()
        apply_shading_bm(bm, shade, smooth_angle_deg)
        if uv_upper == "BOX" and bm.faces:
            uv_name = apply_box_uv_bm(bm, uv_name="UVMap")
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return uv_name
