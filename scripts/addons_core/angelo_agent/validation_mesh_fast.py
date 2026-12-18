# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized ``foreach_get`` mesh observation helpers for ``validation_reader``.

Preserves exact index-validity, finiteness, topology and material-assignment
semantics of ``ValidationReader`` while reading Blender RNA collections in
single C passes into NumPy arrays. Falls back cleanly on mock/non-RNA meshes.
"""

import numpy as np
from . import mesh_buffers


class MeshObservation(dict):
    """Base-mesh observation dict with lazy Python-list materialization.

    Internal readers (dimensions, topology, degeneracy) use the compact NumPy
    arrays directly; callers/tests inspecting ``mesh["coordinates"]``,
    ``mesh["edges"]`` or ``mesh["faces"]`` still see exact Python lists/tuples.
    """

    def __getitem__(self, key):
        if key not in self:
            if key == "coordinates" and "_coords_np" in self:
                val = self["_coords_np"].tolist()
                dict.__setitem__(self, key, val)
                return val
            if key == "edges" and "_edges_np" in self:
                val = [tuple(e) for e in self["_edges_np"].tolist()]
                dict.__setitem__(self, key, val)
                return val
            if key == "faces" and "_loop_verts" in self:
                starts = self["_loop_starts"].tolist()
                totals = self["_loop_totals"].tolist()
                verts = self["_loop_verts"].tolist()
                val = [tuple(verts[s:s + t]) for s, t in zip(starts, totals)]
                dict.__setitem__(self, key, val)
                return val
        return dict.__getitem__(self, key)


def supports_foreach(data, loops):
    return (loops is not None
            and hasattr(data.vertices, "foreach_get")
            and hasattr(data.edges, "foreach_get")
            and hasattr(data.polygons, "foreach_get")
            and hasattr(loops, "foreach_get"))


def _get_attr(data, name, domain, data_type, prop, out):
    attrs = getattr(data, "attributes", None)
    if attrs is None:
        return False
    attr = attrs.get(name)
    if attr is None or attr.domain != domain or attr.data_type != data_type:
        return False
    try:
        attr.data.foreach_get(prop, out)
        return True
    except (AttributeError, TypeError, RuntimeError):
        return False


def read_mesh_fast(data, nv, ne, nf, nl):
    """Vectorized base-mesh read via ``foreach_get``; returns ``MeshObservation`` or None on API fallback."""
    try:
        coords32 = np.empty(nv * 3, dtype=np.float32)
        if nv and not _get_attr(data, "position", "POINT", "FLOAT_VECTOR", "vector", coords32):
            mesh_buffers.read_positions(data, coords32)
        coords = coords32.astype(np.float64).reshape(nv, 3)

        edges = np.empty(ne * 2, dtype=np.int32)
        if ne and not _get_attr(data, ".edge_verts", "EDGE", "INT32_2D", "value", edges):
            data.edges.foreach_get("vertices", edges)
        edges = edges.reshape(ne, 2)

        loop_starts = np.empty(nf, dtype=np.int32)
        loop_totals = np.empty(nf, dtype=np.int32)
        if nf:
            data.polygons.foreach_get("loop_start", loop_starts)
            data.polygons.foreach_get("loop_total", loop_totals)
        loop_verts = np.empty(nl, dtype=np.int32)
        if nl and not _get_attr(data, ".corner_vert", "CORNER", "INT", "value", loop_verts):
            data.loops.foreach_get("vertex_index", loop_verts)
    except (AttributeError, TypeError, RuntimeError):
        return None

    finite = bool(np.isfinite(coords).all())
    invalid = int(np.count_nonzero(
        (edges[:, 0] < 0) | (edges[:, 0] >= nv) | (edges[:, 1] < 0) | (edges[:, 1] >= nv)
    )) if ne else 0

    contiguous = False
    if nf:
        bad_face = (loop_totals < 3) | (loop_starts < 0) | (loop_starts.astype(np.int64) + loop_totals > nl)
        total_loops = int(loop_totals.sum())
        if not bad_face.any() and total_loops == nl and loop_starts[0] == 0:
            contiguous = (nf == 1) or bool(np.array_equal(loop_starts[1:], np.cumsum(loop_totals[:-1])))
        if nl:
            bad_vert = (loop_verts < 0) | (loop_verts >= nv)
            if bad_vert.any():
                if contiguous:
                    poly_of_loop = np.repeat(np.arange(nf, dtype=np.int32), loop_totals)
                    bad_face[poly_of_loop[bad_vert]] = True
                else:
                    for fi in range(nf):
                        if not bad_face[fi]:
                            s, t = int(loop_starts[fi]), int(loop_totals[fi])
                            if bad_vert[s:s + t].any():
                                bad_face[fi] = True
        invalid += int(np.count_nonzero(bad_face))
    else:
        contiguous = (nl == 0)

    if finite and not invalid:
        lengths = np.linalg.norm(coords[edges[:, 0]] - coords[edges[:, 1]], axis=1) if ne else np.empty(0, np.float64)
        if nf:
            try:
                areas32 = np.empty(nf, dtype=np.float32)
                data.polygons.foreach_get("area", areas32)
                areas = areas32.astype(np.float64)
            except (AttributeError, TypeError, RuntimeError):
                return None
        else:
            areas = np.empty(0, dtype=np.float64)
        finite = bool(np.isfinite(lengths).all()) and bool(np.isfinite(areas).all())
    else:
        lengths = np.empty(0, dtype=np.float64)
        areas = np.empty(0, dtype=np.float64)

    return MeshObservation({
        "data": data, "vertices": nv, "edge_count": ne, "face_count": nf, "loop_count": nl,
        "finite": finite, "invalid_indices": invalid, "lengths": lengths, "areas": areas,
        "_coords_np": coords, "_edges_np": edges, "_loop_starts": loop_starts,
        "_loop_totals": loop_totals, "_loop_verts": loop_verts, "_contiguous": contiguous,
    })


def topology_fast(mesh):
    """Exact vectorized manifold/boundary/wire/loose/vertex-fan topology metrics for ``MeshObservation``."""
    nv, ne, nf, nl = mesh["vertices"], mesh["edge_count"], mesh["face_count"], mesh["loop_count"]
    edges = mesh["_edges_np"]
    stride = np.int64(nv + 1)

    if ne:
        eu = np.minimum(edges[:, 0], edges[:, 1]).astype(np.int64)
        ev = np.maximum(edges[:, 0], edges[:, 1]).astype(np.int64)
        uniq_ekeys = np.unique(eu * stride + ev)
    else:
        uniq_ekeys = np.empty(0, dtype=np.int64)

    if not nf:
        return {"boundary_edges": 0, "nonmanifold_edges": 0, "nonmanifold_vertices": 0,
                "wire_edges": int(uniq_ekeys.size), "loose_vertices": nv, "missing_edges": 0,
                "invalid_geometry": False}

    loop_starts = mesh["_loop_starts"]
    loop_totals = mesh["_loop_totals"]
    loop_verts = mesh["_loop_verts"]
    if mesh.get("_contiguous"):
        hf = np.repeat(np.arange(nf, dtype=np.int32), loop_totals)
        ha = loop_verts
        nxt = np.arange(nl, dtype=np.int32) + 1
        nxt[loop_starts + loop_totals - 1] = loop_starts
        hb = loop_verts[nxt]
    else:
        parts_a, parts_b, parts_f = [], [], []
        for fi in range(nf):
            s, t = int(loop_starts[fi]), int(loop_totals[fi])
            v = loop_verts[s:s + t]
            parts_a.append(v)
            parts_b.append(np.roll(v, -1))
            parts_f.append(np.full(t, fi, dtype=np.int32))
        ha, hb, hf = np.concatenate(parts_a), np.concatenate(parts_b), np.concatenate(parts_f)

    u = np.minimum(ha, hb).astype(np.int64)
    v = np.maximum(ha, hb).astype(np.int64)
    f_keys = u * stride + v
    order = np.argsort(f_keys, kind="stable")
    sorted_keys = f_keys[order]
    change = np.empty(sorted_keys.size + 1, dtype=bool)
    change[0] = True
    change[-1] = True
    change[1:-1] = sorted_keys[1:] != sorted_keys[:-1]
    breaks = np.flatnonzero(change)
    first_idx = breaks[:-1]
    counts = np.diff(breaks)
    uniq_fkeys = sorted_keys[first_idx]

    boundary = int(np.count_nonzero(counts == 1))
    is_two = counts == 2
    idx2 = first_idx[is_two]
    o0 = order[idx2]
    o1 = order[idx2 + 1]
    same_dir = ha[o0] == ha[o1]
    bad_orient_2 = (ha[o0] != hb[o1]) | (hb[o0] != ha[o1])
    self_loop = (uniq_fkeys // stride) == (uniq_fkeys % stride)
    nonmanifold_mask = (counts > 2) | self_loop
    nonmanifold_mask[is_two] |= bad_orient_2
    nonmanifold = int(np.count_nonzero(nonmanifold_mask))

    if uniq_fkeys.size == uniq_ekeys.size and np.array_equal(uniq_fkeys, uniq_ekeys):
        missing_edges = wire_edges = 0
    else:
        shared = int(np.intersect1d(uniq_fkeys, uniq_ekeys, assume_unique=True).size)
        missing_edges = int(uniq_fkeys.size - shared)
        wire_edges = int(uniq_ekeys.size - shared)

    v_used = np.zeros(nv, dtype=bool)
    v_used[ha] = True
    loose_vertices = int(nv - np.count_nonzero(v_used))

    # Vertex-fan connectivity across length-2 edges directly on loop slots (no second sort / searchsorted).
    # Verify no face revisits a vertex across non-adjacent corners before taking the corner-only path.
    has_repeated_fv = False
    if mesh.get("_contiguous") and not self_loop.any():
        max_poly = int(loop_totals.max()) if nf else 0
        if max_poly == 4:
            q = loop_starts[loop_totals == 4]
            has_repeated_fv = bool(((loop_verts[q] == loop_verts[q + 2]) | (loop_verts[q + 1] == loop_verts[q + 3])).any())
        elif max_poly > 4:
            q = loop_starts[loop_totals == 4]
            if q.size:
                has_repeated_fv = bool(((loop_verts[q] == loop_verts[q + 2]) | (loop_verts[q + 1] == loop_verts[q + 3])).any())
            if not has_repeated_fv:
                for fi in np.flatnonzero(loop_totals > 4).tolist():
                    s, t = int(loop_starts[fi]), int(loop_totals[fi])
                    if len(set(loop_verts[s:s + t].tolist())) != t:
                        has_repeated_fv = True
                        break
    if mesh.get("_contiguous") and not self_loop.any() and not has_repeated_fv:
        f1, f2 = hf[o0], hf[o1]
        diff_faces = f1 != f2
        if diff_faces.any():
            d0, d1, sd = o0[diff_faces], o1[diff_faces], same_dir[diff_faces]
            n0, n1 = nxt[d0], nxt[d1]
            # Opposite orientation: d0(a)->n1(a) and n0(b)->d1(b). Same orientation: d0(a)->d1(a) and n0(b)->n1(b).
            src = np.concatenate((d0, n0))
            dst = np.concatenate((np.where(sd, d1, n1), np.where(sd, n1, d1)))
            parent = np.arange(nl, dtype=np.int32)
            step = 0
            while src.size:
                ps, pd = parent[src], parent[dst]
                diff = ps != pd
                if not diff.any():
                    break
                src, dst = src[diff], dst[diff]
                ps, pd = ps[diff], pd[diff]
                lo, hi = np.minimum(ps, pd), np.maximum(ps, pd)
                if step & 1:
                    parent[hi[::-1]] = lo[::-1]
                else:
                    parent[hi] = lo
                while True:
                    nxt_p = parent[parent]
                    if np.array_equal(nxt_p, parent):
                        break
                    parent = nxt_p
                step += 1
            root_v = ha[parent == np.arange(nl, dtype=np.int32)]
            nonmanifold_vertices = int(np.count_nonzero(np.bincount(root_v, minlength=nv) > 1))
        else:
            nonmanifold_vertices = int(np.count_nonzero(np.bincount(ha, minlength=nv) > 1))
    else:
        f_stride = np.int64(nf + 1)
        uniq_vf = np.unique(ha.astype(np.int64) * f_stride + hf.astype(np.int64))
        m = uniq_vf.size
        v_of_node = (uniq_vf // f_stride).astype(np.int32)
        f1, f2 = hf[o0], hf[o1]
        diff_faces = f1 != f2
        if diff_faces.any():
            e_u = (uniq_fkeys[is_two][diff_faces] // stride).astype(np.int64)
            e_v = (uniq_fkeys[is_two][diff_faces] % stride).astype(np.int64)
            f1d, f2d = f1[diff_faces].astype(np.int64), f2[diff_faces].astype(np.int64)
            src = np.searchsorted(uniq_vf, np.concatenate((e_u * f_stride + f1d, e_v * f_stride + f1d))).astype(np.int32)
            dst = np.searchsorted(uniq_vf, np.concatenate((e_u * f_stride + f2d, e_v * f_stride + f2d))).astype(np.int32)
            parent = np.arange(m, dtype=np.int32)
            while True:
                ps, pd = parent[src], parent[dst]
                diff = ps != pd
                if not diff.any():
                    break
                ps, pd = ps[diff], pd[diff]
                parent[np.maximum(ps, pd)] = np.minimum(ps, pd)
                parent = parent[parent]
                parent = parent[parent]
            while True:
                nxt_p = parent[parent]
                if np.array_equal(nxt_p, parent):
                    break
                parent = nxt_p
            root_v = v_of_node[parent == np.arange(m, dtype=np.int32)]
            nonmanifold_vertices = int(np.count_nonzero(np.bincount(root_v, minlength=nv) > 1))
        else:
            nonmanifold_vertices = int(np.count_nonzero(np.bincount(v_of_node, minlength=nv) > 1))

    return {"boundary_edges": boundary, "nonmanifold_edges": nonmanifold,
            "nonmanifold_vertices": nonmanifold_vertices, "wire_edges": wire_edges,
            "loose_vertices": loose_vertices, "missing_edges": missing_edges, "invalid_geometry": False}


def dimensions_fast(coords, space, matrix, axis_scale_fn):
    """Batched NumPy WORLD/LOCAL extents from (N, 3) float64 coords."""
    if space == "WORLD":
        mat = np.asarray(matrix, dtype=np.float64)
        world = coords @ mat[:3, :3].T + mat[:3, 3]
        return (world.max(axis=0) - world.min(axis=0)).tolist()
    extents = (coords.max(axis=0) - coords.min(axis=0)).tolist()
    return axis_scale_fn(extents, matrix)


def material_assignments_fast(polygons, nf):
    """Vectorized per-face material_index counts via bounded ``bincount`` or sparse ``unique``."""
    if not nf:
        return {}
    mats = np.empty(nf, dtype=np.int32)
    polygons.foreach_get("material_index", mats)
    lo, hi = int(mats.min()), int(mats.max())
    if lo >= 0 and hi <= max(nf * 2, 4096):
        bc = np.bincount(mats)
        return {int(i): int(c) for i, c in enumerate(bc) if c}
    vals, cnts = np.unique(mats, return_counts=True)
    return {int(v): int(c) for v, c in zip(vals, cnts)}
