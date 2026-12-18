# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast evaluated world surface & visible-only BVH penetration measurement for clipping sweeps.

Sibling helper for ``cloth_refit_poses`` so every module stays strictly under the 500-line ceiling.
Uses bulk ``foreach_get``, once-per-sweep ``muted_body_masks``, C++17 ``NativeBvh`` acceleration,
and visible-only BVH queries so hidden triangles never occlude real visible-skin clipping.
"""

import contextlib

from .cloth_refit_mask import (
    active_mask_specs,
    classify_masked_tris,
    is_smooth_masked_hit,
    mask_viewport_driver_fcurves,
)
from .cloth_refit_state import first_topology_modifier
from .deformable_bvh_bridge import try_create_native_bvh
from . import mesh_buffers


@contextlib.contextmanager
def muted_body_masks(body_obj, depsgraph):
    """Mute MASK viewport drivers & modifiers ONCE for an entire pose sweep and restore in ``finally``."""
    mask_specs = active_mask_specs(body_obj)
    muted_fcs = []
    saved_vp = []
    try:
        if mask_specs:
            mods = [m for m, *_rest in mask_specs]
            for fc in mask_viewport_driver_fcurves(body_obj, mods):
                muted_fcs.append((fc, bool(fc.mute)))
                fc.mute = True
            for mod in mods:
                saved_vp.append((mod, bool(mod.show_viewport)))
                mod.show_viewport = False
            body_obj.update_tag()
            if depsgraph is not None:
                depsgraph.update()
        yield mask_specs
    finally:
        if saved_vp or muted_fcs:
            for fc, prev_mute in muted_fcs:
                fc.mute = prev_mute
            for mod, prev_vp in saved_vp:
                mod.show_viewport = prev_vp
            body_obj.update_tag()
            if depsgraph is not None:
                depsgraph.update()


def _eval_mesh_world_np(obj, depsgraph):
    """Bulk ``foreach_get`` extraction of evaluated world vertices, triangle indices, and mesh handle."""
    import numpy as np

    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    mesh.calc_loop_triangles()
    n_v = len(mesh.vertices)
    n_t = len(mesh.loop_triangles)
    mw = obj.matrix_world
    mw_arr = np.array(mw, dtype=np.float64)
    if n_v > 0:
        vbuf = np.empty(n_v * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, vbuf)
        verts_np = vbuf.reshape(n_v, 3).astype(np.float64) @ mw_arr[:3, :3].T + mw_arr[:3, 3]
    else:
        verts_np = np.zeros((0, 3), dtype=np.float64)
    if n_t > 0:
        tbuf = np.empty(n_t * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tbuf)
        tris_np = tbuf.reshape(n_t, 3)
        if float(mw.to_3x3().determinant()) < 0.0:
            tris_np = tris_np[:, ::-1].copy()
    else:
        tris_np = np.zeros((0, 3), dtype=np.int32)
    return ev, mesh, verts_np, tris_np


def eval_world_surface(obj, depsgraph, *, mask_specs=None):
    """Build fast evaluated body surface payload (full + visible-only BVHs) for clipping measurement."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    ev, mesh, verts_np, tris_np = _eval_mesh_world_np(obj, depsgraph)
    try:
        topo_matches = (
            first_topology_modifier(obj) is None
            and len(mesh.vertices) == len(obj.data.vertices)
            and len(mesh.polygons) == len(obj.data.polygons)
        )
        tris_list = tris_np.tolist() if len(tris_np) else []
        hidden_tris, smooth_tris = classify_masked_tris(mesh, tris_list, mask_specs or ())
        if len(verts_np) == 0 or len(tris_np) == 0:
            return {
                "bvh": None, "nbvh": None, "vis_bvh": None, "vis_nbvh": None, "vis_tri_map": None,
                "verts_np": verts_np, "tris_np": tris_np, "verts_vec": [], "tris_list": [],
                "hidden_tris": hidden_tris, "smooth_tris": smooth_tris, "topo_ok": topo_matches,
            }
        nbvh = try_create_native_bvh(verts_np, tris_np)
        verts_vec = None
        bvh = None
        if nbvh is None or smooth_tris:
            verts_vec = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in verts_np]
            bvh = BVHTree.FromPolygons(verts_vec, tris_list, all_triangles=True)

        # Build visible-only BVH when MASK modifiers hide triangles so hidden faces never occlude visible skin!
        vis_bvh = vis_nbvh = vis_tri_map = None
        if hidden_tris:
            vis_mask = np.ones(len(tris_np), dtype=bool)
            for ti in hidden_tris:
                if 0 <= ti < len(vis_mask):
                    vis_mask[ti] = False
            vis_tri_map = np.flatnonzero(vis_mask).astype(np.int32)
            if len(vis_tri_map) > 0:
                vis_tris_np = tris_np[vis_tri_map]
                vis_nbvh = try_create_native_bvh(verts_np, vis_tris_np)
                if vis_nbvh is None:
                    if verts_vec is None:
                        verts_vec = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in verts_np]
                    vis_bvh = BVHTree.FromPolygons(verts_vec, vis_tris_np.tolist(), all_triangles=True)
        return {
            "bvh": bvh, "nbvh": nbvh, "vis_bvh": vis_bvh, "vis_nbvh": vis_nbvh, "vis_tri_map": vis_tri_map,
            "verts_np": verts_np, "tris_np": tris_np, "verts_vec": verts_vec, "tris_list": tris_list,
            "hidden_tris": hidden_tris, "smooth_tris": smooth_tris, "topo_ok": topo_matches,
        }
    finally:
        ev.to_mesh_clear()


def close_world_surface(surf):
    if not surf:
        return
    for key in ("nbvh", "vis_nbvh"):
        nb = surf.get(key)
        if nb is not None:
            nb.close()
            surf[key] = None


def eval_world_bvh(obj, depsgraph):
    """Backwards-compatible 6-tuple evaluated world BVH builder with muted Mask drivers."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    with muted_body_masks(obj, depsgraph) as mask_specs:
        surf = eval_world_surface(obj, depsgraph, mask_specs=mask_specs)
        try:
            bvh = surf["bvh"]
            verts_vec = surf["verts_vec"]
            if bvh is None and len(surf["verts_np"]) > 0 and len(surf["tris_list"]) > 0:
                verts_vec = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in surf["verts_np"]]
                bvh = BVHTree.FromPolygons(verts_vec, surf["tris_list"], all_triangles=True)
            return bvh, (verts_vec or []), surf["tris_list"], surf["hidden_tris"], surf["smooth_tris"], surf["topo_ok"]
        finally:
            close_world_surface(surf)


def eval_garment_world(garment_obj, depsgraph):
    ev, _mesh, verts_np, tris_np = _eval_mesh_world_np(garment_obj, depsgraph)
    ev.to_mesh_clear()
    return verts_np, tris_np


def _query_surface_batch(pts, bvh, nbvh, tri_map=None):
    """Query closest ``(loc, norm, signed, orig_tri_idx)`` via ``NativeBvh`` or Blender ``BVHTree``."""
    import numpy as np
    from mathutils import Vector

    n = len(pts)
    if n == 0:
        return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros(0), np.zeros(0, dtype=np.int32)
    if nbvh is not None:
        loc, nrm, sd, ti = nbvh.query(pts, max_radius=0.0, return_tri=True)
        if tri_map is not None:
            ti = np.where((ti >= 0) & (ti < len(tri_map)), tri_map[np.clip(ti, 0, max(len(tri_map) - 1, 0))], -1)
        return loc, nrm, sd, ti
    loc = np.zeros((n, 3), dtype=np.float64)
    nrm = np.zeros((n, 3), dtype=np.float64)
    sd = np.full(n, 1e6, dtype=np.float64)
    ti_out = np.full(n, -1, dtype=np.int32)
    find = bvh.find_nearest
    for i in range(n):
        p = pts[i]
        pv = Vector((float(p[0]), float(p[1]), float(p[2])))
        hl, hn, ti, _d = find(pv)
        if hl is None or hn.length < 1e-6:
            continue
        nn = hn.normalized()
        orig_ti = int(tri_map[int(ti)]) if (tri_map is not None and 0 <= int(ti) < len(tri_map)) else int(ti)
        loc[i], nrm[i] = (hl.x, hl.y, hl.z), (nn.x, nn.y, nn.z)
        sd[i] = float((pv - hl).dot(nn))
        ti_out[i] = orig_ti
    return loc, nrm, sd, ti_out


def _resolve_masked_hits(pts, loc, nrm, sd, ti, surf, clearance_m):
    """For points inside a hidden body triangle, check nearby visible skin so mask holes never fake-clip."""
    import numpy as np

    hidden = surf["hidden_tris"]
    n = len(pts)
    ignore = np.zeros(n, dtype=bool)
    if not hidden or n == 0:
        return ignore
    hid_idx = np.array([i for i in range(n) if int(ti[i]) in hidden], dtype=np.int32)
    if len(hid_idx) == 0:
        return ignore
    # Points under hidden triangles are ignored unless a nearby visible patch is penetrated.
    ignore[hid_idx] = True
    inside_hid = hid_idx[sd[hid_idx] < clearance_m]
    if len(inside_hid) == 0 or (surf["vis_nbvh"] is None and surf["vis_bvh"] is None):
        return ignore
    v_loc, v_nrm, v_sd, v_ti = _query_surface_batch(pts[inside_hid], surf["vis_bvh"], surf["vis_nbvh"], surf["vis_tri_map"])
    v_dist = np.linalg.norm(pts[inside_hid] - v_loc, axis=1)
    max_r = np.maximum(0.015, np.abs(sd[inside_hid]) * 2.0)
    dots = np.einsum("ij,ij->i", nrm[inside_hid], v_nrm)
    real_vis = (v_ti >= 0) & (v_sd < -1e-4) & (v_dist <= max_r) & (dots > 0.35)
    # At an open mask edge the signed distance includes the lateral gap to
    # the edge. An outside point must actually project onto visible skin to
    # count. Keep inside points and direct hits on overlapping skin patches.
    lateral = np.linalg.norm(np.cross(pts[inside_hid] - v_loc, v_nrm), axis=1)
    real_vis &= (sd[inside_hid] < 0.0) | (lateral <= 1e-4)
    if np.any(real_vis):
        ri = inside_hid[real_vis]
        loc[ri], nrm[ri], sd[ri], ti[ri] = v_loc[real_vis], v_nrm[real_vis], v_sd[real_vis], v_ti[real_vis]
        ignore[ri] = False
    return ignore


def measure_surface_penetration(surf, g_verts, g_tris, clearance_m, *, use_visible_bvh=True):
    """Fast batched penetration measurement using ``NativeBvh`` (with watertight full + visible-seam mask check)."""
    import numpy as np
    from mathutils import Vector

    n = len(g_verts)
    pen_depth = np.zeros(n, dtype=np.float64)
    push_world = np.zeros((n, 3), dtype=np.float64)
    hit_body_tris = set()
    if n == 0:
        return 0, 0.0, pen_depth, push_world, hit_body_tris
    if surf["nbvh"] is None and surf["bvh"] is None:
        raise ValueError("Target body has no evaluated surface faces to measure clipping")

    has_hidden = bool(surf["hidden_tris"])
    if use_visible_bvh and has_hidden and surf["vis_nbvh"] is None and surf["vis_bvh"] is None:
        return 0, 0.0, pen_depth, push_world, hit_body_tris

    loc, nrm, sd, ti = _query_surface_batch(g_verts, surf["bvh"], surf["nbvh"], None)
    ignore = _resolve_masked_hits(g_verts, loc, nrm, sd, ti, surf, clearance_m) if (use_visible_bvh and has_hidden) else np.zeros(n, dtype=bool)
    smooth_tris = surf["smooth_tris"] if use_visible_bvh else None
    if smooth_tris:
        bv, bt = surf["verts_vec"], surf["tris_list"]
        for i in range(n):
            if ignore[i]:
                continue
            t_i = int(ti[i])
            if t_i in smooth_tris and is_smooth_masked_hit(Vector((loc[i, 0], loc[i, 1], loc[i, 2])), t_i, bv, bt, smooth_tris):
                ignore[i] = True

    pen_m = (~ignore) & (sd < -1e-4)
    if np.any(pen_m):
        pen_depth[pen_m] = -sd[pen_m]
        hit_body_tris.update(int(x) for x in ti[pen_m] if int(x) >= 0)
    push_m = (~ignore) & (sd < clearance_m)
    if np.any(push_m):
        push_world[push_m] = nrm[push_m] * (clearance_m - sd[push_m])[:, None]

    max_tri_pen = 0.0
    if len(g_tris) > 0:
        min_v_sd = np.minimum(np.minimum(sd[g_tris[:, 0]], sd[g_tris[:, 1]]), sd[g_tris[:, 2]])
        e01 = np.linalg.norm(g_verts[g_tris[:, 1]] - g_verts[g_tris[:, 0]], axis=1)
        e02 = np.linalg.norm(g_verts[g_tris[:, 2]] - g_verts[g_tris[:, 0]], axis=1)
        cand = np.flatnonzero(min_v_sd < np.maximum(e01, e02) + clearance_m + 0.01)
        if len(cand) > 0:
            st = g_tris[cand]
            cents = (g_verts[st[:, 0]] + g_verts[st[:, 1]] + g_verts[st[:, 2]]) / 3.0
            cloc, cnrm, csd, cti = _query_surface_batch(cents, surf["bvh"], surf["nbvh"], None)
            c_ign = _resolve_masked_hits(cents, cloc, cnrm, csd, cti, surf, clearance_m) if (use_visible_bvh and has_hidden) else np.zeros(len(cand), dtype=bool)
            for k in range(len(cand)):
                if c_ign[k]:
                    continue
                t_i = int(cti[k])
                if t_i < 0:
                    continue
                if smooth_tris and t_i in smooth_tris:
                    if is_smooth_masked_hit(Vector((cloc[k, 0], cloc[k, 1], cloc[k, 2])), t_i, surf["verts_vec"], surf["tris_list"], smooth_tris):
                        continue
                sv = float(csd[k])
                if sv < -1e-4:
                    max_tri_pen = max(max_tri_pen, -sv)
                    hit_body_tris.add(t_i)
                if sv < clearance_m * 0.85:
                    delta = cnrm[k] * (clearance_m - sv)
                    dnorm = float(np.linalg.norm(delta))
                    for idx in (int(st[k, 0]), int(st[k, 1]), int(st[k, 2])):
                        if dnorm > float(np.linalg.norm(push_world[idx])):
                            push_world[idx] = delta

    clipped = int(np.count_nonzero(pen_depth > 1e-4))
    max_pen_m = max(float(np.max(pen_depth)) if n else 0.0, max_tri_pen)
    return clipped, max_pen_m, pen_depth, push_world, hit_body_tris


def _merge_inner_garment_bsd(surf, inner_obj, depsgraph, g_verts, g_tris, layer_gap_m, pen_depth, push_world):
    """Detect & push posed outer-garment vertices/triangles past an evaluated posed inner garment (BSD)."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    iv, it = eval_garment_world(inner_obj, depsgraph)
    if len(iv) == 0 or len(it) == 0 or len(g_verts) == 0:
        return 0.0
    max_r = max(float(layer_gap_m) * 6.0, 0.045)
    max_inner_pen = 0.0
    in_nbvh = try_create_native_bvh(iv, it)
    out_nbvh = try_create_native_bvh(g_verts, g_tris) if len(g_tris) > 0 else None
    try:
        # 1. Outer vertices vs inner garment surface
        if in_nbvh is not None:
            in_near, _in_nrm, _in_sd, in_ti = in_nbvh.query(g_verts, max_radius=max_r, return_tri=True)
        else:
            ibvh = BVHTree.FromPolygons([Vector(tuple(p)) for p in iv], it.tolist(), all_triangles=True)
            in_near, _in_nrm, _in_sd, in_ti = _query_surface_batch(g_verts, ibvh, None, None)
        cand = np.flatnonzero(in_ti >= 0)
        if len(cand) > 0:
            d2 = np.sum((g_verts[cand] - in_near[cand]) ** 2, axis=1)
            cand = cand[d2 <= max_r * max_r]
        if len(cand) > 0:
            bo, bno, sdo, _ = _query_surface_batch(g_verts[cand], surf["bvh"], surf["nbvh"], None)
            bi, bni, sdi, _ = _query_surface_batch(in_near[cand], surf["bvh"], surf["nbvh"], None)
            dots = np.einsum("ij,ij->i", bno, bni)
            body_sep = np.linalg.norm(bo - bi, axis=1)
            diff = g_verts[cand] - in_near[cand]
            dn = np.einsum("ij,ij->i", diff, bni)
            dt = np.linalg.norm(diff - bni * dn[:, None], axis=1)
            far_h = sdi > 0.060
            ssep = np.where(far_h, dn, sdo - sdi)
            # Require same body patch (body_sep <= 0.030) so wrist cuffs near thighs never falsely collide with skirts!
            hit = (dots >= 0.55) & (body_sep <= 0.030) & (dt <= max(float(layer_gap_m) * 2.5, 0.010)) & (ssep < layer_gap_m)
            for idx_k in np.flatnonzero(hit):
                vi = int(cand[idx_k])
                sv = float(ssep[idx_k])
                if sv < -1e-4:
                    pen_depth[vi] = max(pen_depth[vi], -sv)
                    max_inner_pen = max(max_inner_pen, -sv)
                delta = bni[idx_k] * min(float(layer_gap_m) - sv, 0.035)
                if float(np.linalg.norm(delta)) > float(np.linalg.norm(push_world[vi])):
                    push_world[vi] = delta

        # 2. Reciprocal: protruding inner vertices vs outer garment triangles (catches armpit/shoulder/skirt pokes)
        if out_nbvh is not None and len(g_tris) > 0:
            out_near, _on, _osd, out_ti, out_bary = out_nbvh.query(iv, max_radius=max_r, return_tri=True, return_bary=True)
            ic = np.flatnonzero(out_ti >= 0)
            if len(ic) > 0:
                bi, bni, sdi, _ = _query_surface_batch(iv[ic], surf["bvh"], surf["nbvh"], None)
                bo, bno, sdo, _ = _query_surface_batch(out_near[ic], surf["bvh"], surf["nbvh"], None)
                dots = np.einsum("ij,ij->i", bni, bno)
                body_sep = np.linalg.norm(bo - bi, axis=1)
                diff = out_near[ic] - iv[ic]
                dn = np.einsum("ij,ij->i", diff, bni)
                dt = np.linalg.norm(diff - bni * dn[:, None], axis=1)
                ssep = np.where(sdi > 0.060, dn, sdo - sdi)
                ihit = (dots >= 0.55) & (body_sep <= 0.030) & (dt <= max(float(layer_gap_m) * 1.8, 0.007)) & (ssep < layer_gap_m)
                for idx_k in np.flatnonzero(ihit):
                    k = int(ic[idx_k])
                    sv = float(ssep[idx_k])
                    if sv < -1e-4:
                        max_inner_pen = max(max_inner_pen, -sv)
                    deficit = min(float(layer_gap_m) - sv, 0.035)
                    tri = g_tris[int(out_ti[k])]
                    bw = out_bary[k]
                    for c in range(3):
                        vi = int(tri[c])
                        delta = bni[idx_k] * (deficit * (0.45 + 0.55 * max(0.0, float(bw[c]))))
                        if float(np.linalg.norm(delta)) > float(np.linalg.norm(push_world[vi])):
                            push_world[vi] = delta
                        if sv < -1e-4:
                            pen_depth[vi] = max(pen_depth[vi], -sv)
    finally:
        if in_nbvh is not None:
            in_nbvh.close()
        if out_nbvh is not None:
            out_nbvh.close()
    return max_inner_pen


def measure_pose_with_inner_layers(
    surf, g_verts, g_tris, clearance_m, *,
    inner_garments=(), depsgraph=None, layer_gap_m=0.0025, use_visible_bvh=True,
):
    """Measure posed body penetration plus optional posed inner-garment BSD inter-layer clearance."""
    import numpy as np

    clipped, max_pen_m, pen_depth, push_world, hit_body_tris = measure_surface_penetration(
        surf, g_verts, g_tris, clearance_m, use_visible_bvh=use_visible_bvh,
    )
    if inner_garments and depsgraph is not None and len(g_verts) > 0:
        for inner_obj in inner_garments:
            if inner_obj is None or getattr(inner_obj, "type", None) != "MESH":
                continue
            mp_in = _merge_inner_garment_bsd(
                surf, inner_obj, depsgraph, g_verts, g_tris, layer_gap_m, pen_depth, push_world,
            )
            max_pen_m = max(max_pen_m, mp_in)
        clipped = int(np.count_nonzero(pen_depth > 1e-4))
    return clipped, max_pen_m, pen_depth, push_world, hit_body_tris


def measure_pose_penetration(
    body_bvh, g_verts, g_tris, clearance_m,
    hidden_body_tris=None, *, body_verts=None, body_tris=None, smooth_mask_tris=None,
):
    """Backwards-compatible wrapper accepting a Blender ``BVHTree``."""
    import numpy as np

    surf = {
        "bvh": body_bvh, "nbvh": None, "vis_bvh": None, "vis_nbvh": None, "vis_tri_map": None,
        "verts_vec": body_verts, "tris_list": body_tris,
        "hidden_tris": hidden_body_tris or set(), "smooth_tris": smooth_mask_tris or {},
    }
    if hidden_body_tris and body_verts and body_tris:
        from mathutils.bvhtree import BVHTree
        vis_map = [i for i in range(len(body_tris)) if i not in hidden_body_tris]
        if vis_map:
            surf["vis_tri_map"] = np.asarray(vis_map, dtype=np.int32)
            surf["vis_bvh"] = BVHTree.FromPolygons(body_verts, [body_tris[i] for i in vis_map], all_triangles=True)
    return measure_surface_penetration(surf, g_verts, g_tris, clearance_m, use_visible_bvh=True)
