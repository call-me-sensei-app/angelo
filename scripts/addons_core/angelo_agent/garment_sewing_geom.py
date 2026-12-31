# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""World-space boundary-loop, seam-bridge, tuck-ring & high-pass fold-depth geometry helpers for sewing gathers.

Pure-Python module-level imports (``NO_NUMPY_OK``); lazy-imports ``numpy``, ``bmesh``, and ``mathutils`` inside
functions so bare host contract/schema tests remain dependency-free across macOS, Windows, and Linux.
"""

import math


def face_island_map(bm):
    """Return ``({vert_index: island_id}, island_count)`` over connected face components."""
    bm.verts.index_update()
    bm.faces.index_update()
    face_island = {}
    island_id = 0
    for f in bm.faces:
        if f.index in face_island:
            continue
        stack = [f]
        face_island[f.index] = island_id
        while stack:
            cur = stack.pop()
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in face_island:
                        face_island[nf.index] = island_id
                        stack.append(nf)
        island_id += 1
    vert_island = {}
    for f in bm.faces:
        iid = face_island[f.index]
        for v in f.verts:
            vert_island.setdefault(v.index, iid)
    return vert_island, island_id


def _loop_principal_normal_world(pts_w, ctr_w, island_ctr_w=None):
    """Estimate unit outward normal of a boundary loop in world space (Newell method, oriented away from island)."""
    from mathutils import Vector

    n = len(pts_w)
    nx = ny = nz = 0.0
    for i in range(n):
        p0 = pts_w[i] - ctr_w
        p1 = pts_w[(i + 1) % n] - ctr_w
        nx += (p0.y - p1.y) * (p0.z + p1.z)
        ny += (p0.z - p1.z) * (p0.x + p1.x)
        nz += (p0.x - p1.x) * (p0.y + p1.y)
    nrm = Vector((nx, ny, nz))
    if nrm.length < 1e-8:
        nrm = Vector((0.0, 0.0, -1.0))
    else:
        nrm.normalize()
    if island_ctr_w is not None:
        out_v = ctr_w - island_ctr_w
        if out_v.length > 1e-5 and nrm.dot(out_v) < 0.0:
            nrm = -nrm
    return nrm


def extract_ordered_boundary_loops(bm, *, matrix_world=None):
    """Walk all 1-face boundary edges into ordered closed/open vertex chains with world-space geometry metadata."""
    from mathutils import Matrix, Vector

    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    bm.verts.index_update()
    vert_island, n_isl = face_island_map(bm)
    isl_sum = [Vector((0.0, 0.0, 0.0)) for _ in range(max(1, n_isl))]
    isl_cnt = [0] * max(1, n_isl)
    for v in bm.verts:
        iid = vert_island.get(v.index)
        if iid is not None and 0 <= iid < len(isl_sum):
            isl_sum[iid] += mw @ v.co
            isl_cnt[iid] += 1
    isl_ctr = [
        (isl_sum[i] / float(isl_cnt[i])) if isl_cnt[i] > 0 else Vector((0.0, 0.0, 0.0))
        for i in range(len(isl_sum))
    ]

    b_edges = [e for e in bm.edges if len(e.link_faces) == 1]
    if not b_edges:
        return []
    adj = {}
    for e in b_edges:
        u, v = e.verts[0], e.verts[1]
        adj.setdefault(u, []).append((v, e))
        adj.setdefault(v, []).append((u, e))

    used = set()
    loops = []
    for e in b_edges:
        if e in used:
            continue
        used.add(e)
        chain = [e.verts[0], e.verts[1]]
        while True:
            cur = chain[-1]
            nxt = next(((nb, ne) for nb, ne in adj.get(cur, ()) if ne not in used), None)
            if nxt is None:
                break
            nb, ne = nxt
            used.add(ne)
            if nb == chain[0]:
                break
            chain.append(nb)
        closed = any(nb == chain[0] for nb, _ne in adj.get(chain[-1], ()))
        if not closed:
            while True:
                cur = chain[0]
                nxt = next(((nb, ne) for nb, ne in adj.get(cur, ()) if ne not in used), None)
                if nxt is None:
                    break
                nb, ne = nxt
                used.add(ne)
                chain.insert(0, nb)
            closed = any(nb == chain[0] for nb, _ne in adj.get(chain[-1], ()))
        if len(chain) < 3:
            continue
        pts_w = [mw @ v.co for v in chain]
        ctr_w = sum(pts_w, Vector((0.0, 0.0, 0.0))) / float(len(pts_w))
        ctr_l = sum((v.co for v in chain), Vector((0.0, 0.0, 0.0))) / float(len(chain))
        circ_w = sum((pts_w[(i + 1) % len(pts_w)] - pts_w[i]).length for i in range(len(pts_w) if closed else len(pts_w) - 1))
        iid = vert_island.get(chain[0].index, 0)
        nrm_w = _loop_principal_normal_world(pts_w, ctr_w, isl_ctr[iid] if iid < len(isl_ctr) else None)
        loops.append({
            "verts": chain, "closed": closed,
            "center": ctr_l, "center_w": ctr_w,
            "circumference": float(circ_w), "normal_w": nrm_w,
            "island": iid,
        })
    return loops


def opening_axis(opening):
    """Return canonical world-space direction vector for an opening label."""
    from mathutils import Vector

    key = str(opening or "BOTTOM").upper()
    return {
        "BOTTOM": Vector((0.0, 0.0, -1.0)),
        "TOP": Vector((0.0, 0.0, 1.0)),
        "LEFT": Vector((-1.0, 0.0, 0.0)),
        "RIGHT": Vector((1.0, 0.0, 0.0)),
        "FRONT": Vector((0.0, -1.0, 0.0)),
        "BACK": Vector((0.0, 1.0, 0.0)),
    }.get(key, Vector((0.0, 0.0, -1.0)))


def world_axis_for_loop(opening, loop=None):
    """Return world-space growth/opening axis (honors ``LOOP_NORMAL`` for angled sleeves/cuffs)."""
    key = str(opening or "BOTTOM").upper()
    if key == "LOOP_NORMAL" and loop is not None and loop.get("normal_w") is not None:
        return loop["normal_w"].normalized()
    return opening_axis(key)


def orthonormal_plane(axis):
    from mathutils import Vector

    a = axis.normalized() if axis.length > 1e-8 else Vector((0.0, 0.0, -1.0))
    ref = Vector((1.0, 0.0, 0.0)) if abs(a.x) < 0.85 else Vector((0.0, 1.0, 0.0))
    u = a.cross(ref).normalized()
    v = a.cross(u).normalized()
    return u, v


def orient_loop_ccw(verts, center_w, axis_w, *, matrix_world=None):
    """Ensure closed boundary loop runs consistently CCW when viewed along ``axis_w`` in world space."""
    from mathutils import Matrix

    if len(verts) < 3:
        return list(verts)
    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    u, v = orthonormal_plane(axis_w)
    pts = [((mw @ vt.co - center_w).dot(u), (mw @ vt.co - center_w).dot(v)) for vt in verts]
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    return list(reversed(verts)) if area2 < 0.0 else list(verts)


def select_opening_loop(loops, opening):
    """Pick the boundary loop furthest along ``opening`` in world space (preferring closed loops for rims)."""
    if not loops:
        return None
    key = str(opening or "BOTTOM").upper()
    if key == "LOOP_NORMAL":
        closed = [lp for lp in loops if lp["closed"]]
        pool = closed or loops
        return max(pool, key=lambda lp: lp["circumference"])
    axis = opening_axis(key)
    closed = [lp for lp in loops if lp["closed"]]
    pool = closed or loops
    return max(pool, key=lambda lp: float(lp["center_w"].dot(axis)))


def cumulative_loop_arc(verts, closed=True, *, matrix_world=None):
    from mathutils import Matrix

    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    n = len(verts)
    if n == 0:
        return [0.0]
    pts = [mw @ v.co for v in verts]
    cum = [0.0]
    for i in range(n - 1):
        cum.append(cum[-1] + (pts[i + 1] - pts[i]).length)
    if closed and n >= 2:
        cum.append(cum[-1] + (pts[0] - pts[-1]).length)
    return cum


def resample_closed_loop(pts, count, closed=True):
    """Uniformly arc-length resample a polyline/loop of ``Vector`` points into ``count`` points."""
    n = len(pts)
    if n == 0 or count <= 0:
        return []
    if n == 1:
        return [pts[0].copy() for _ in range(count)]
    segs = n if closed else (n - 1)
    cum = [0.0]
    for i in range(segs):
        cum.append(cum[-1] + (pts[(i + 1) % n] - pts[i]).length)
    total = cum[-1]
    if total <= 1e-8:
        return [pts[0].copy() for _ in range(count)]
    out = []
    denom = float(count) if closed else float(max(1, count - 1))
    j = 0
    for k in range(count):
        target = (k / denom) * total
        while j < segs - 1 and cum[j + 1] < target:
            j += 1
        span = max(cum[j + 1] - cum[j], 1e-9)
        t = max(0.0, min(1.0, (target - cum[j]) / span))
        out.append(pts[j].lerp(pts[(j + 1) % n], t))
    return out


def resolve_auto_gather_mode(bm, loops, *, has_garment_object=False, tuck_target="OPENING", has_selection=False):
    """Resolve ``AUTO`` gather mode cleanly from mesh topology, selection & secondary garment argument."""
    if has_garment_object:
        return "BRIDGE_RIMS"
    islands = {lp["island"] for lp in (loops or ())}
    if len(islands) >= 2:
        return "BRIDGE_RIMS"
    tt = str(tuck_target or "OPENING").upper()
    if tt in ("MID_BAND", "SELECTION", "VERTEX_GROUP") or has_selection:
        return "SURFACE_TUCKS"
    if not loops:
        return "SURFACE_TUCKS"
    return "SKIRT_GATHER"


def select_tuck_ring(bm, loops, *, opening="BOTTOM", tuck_target="OPENING", tuck_vertex_group="", obj=None, matrix_world=None):
    """Select an ordered topological vertex ring for ``SURFACE_TUCKS`` (supports OPENING, MID_BAND, SELECTION, VERTEX_GROUP)."""
    from mathutils import Matrix, Vector

    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    tt = str(tuck_target or "OPENING").upper()
    axis_w = opening_axis(opening)

    def _walk_subset(vset):
        if len(vset) < 4:
            return None, False
        sub_edges = [e for e in bm.edges if e.verts[0] in vset and e.verts[1] in vset and len(e.link_faces) > 0]
        if sub_edges:
            adj = {}
            for e in sub_edges:
                u, v = e.verts[0], e.verts[1]
                adj.setdefault(u, []).append((v, e))
                adj.setdefault(v, []).append((u, e))
            used, best_chain, best_closed = set(), [], False
            for e in sub_edges:
                if e in used:
                    continue
                used.add(e)
                ch = [e.verts[0], e.verts[1]]
                while True:
                    nxt = next(((nb, ne) for nb, ne in adj.get(ch[-1], ()) if ne not in used), None)
                    if nxt is None:
                        break
                    used.add(nxt[1])
                    if nxt[0] == ch[0]:
                        break
                    ch.append(nxt[0])
                cl = any(nb == ch[0] for nb, _ne in adj.get(ch[-1], ()))
                if not cl:
                    while True:
                        nxt = next(((nb, ne) for nb, ne in adj.get(ch[0], ()) if ne not in used), None)
                        if nxt is None:
                            break
                        used.add(nxt[1])
                        ch.insert(0, nxt[0])
                    cl = any(nb == ch[0] for nb, _ne in adj.get(ch[-1], ()))
                if len(ch) > len(best_chain):
                    best_chain, best_closed = ch, cl
            if len(best_chain) >= 4:
                return best_chain, best_closed
        pts_w = [mw @ v.co for v in vset]
        ctr_w = sum(pts_w, Vector((0.0, 0.0, 0.0))) / float(len(pts_w))
        u_ax, v_ax = orthonormal_plane(axis_w)
        ring = sorted(vset, key=lambda v: math.atan2((mw @ v.co - ctr_w).dot(v_ax), (mw @ v.co - ctr_w).dot(u_ax)))
        return ring, True

    if tt == "SELECTION":
        sel = {v for v in bm.verts if v.select}
        if len(sel) >= 4:
            ring, cl = _walk_subset(sel)
            if ring:
                return ring, cl
    elif tt == "VERTEX_GROUP" and tuck_vertex_group and obj is not None:
        vg = obj.vertex_groups.get(tuck_vertex_group)
        deform = bm.verts.layers.deform.active
        if vg is not None and deform is not None:
            vset = {v for v in bm.verts if float(v[deform].get(vg.index, 0.0)) >= 0.5}
            if len(vset) >= 4:
                ring, cl = _walk_subset(vset)
                if ring:
                    return ring, cl
    elif tt == "OPENING":
        loop = select_opening_loop(loops, opening)
        if loop is not None and len(loop["verts"]) >= 6:
            ring = orient_loop_ccw(loop["verts"], loop["center_w"], axis_w, matrix_world=mw) if loop["closed"] else list(loop["verts"])
            return ring, loop["closed"]

    # MID_BAND or fallback: walk the topological cross-section ring nearest the mid-height along axis_w.
    all_vs = list(bm.verts)
    if len(all_vs) < 6:
        raise ValueError("SURFACE_TUCKS requires a garment mesh with at least 6 vertices")
    projs = [float((mw @ v.co).dot(axis_w)) for v in all_vs]
    mid_p = 0.5 * (min(projs) + max(projs))
    span = max(max(projs) - min(projs), 1e-4)
    # Find tight horizontal band (narrowest slice containing a full loop).
    for frac in (0.04, 0.08, 0.14):
        vset = {v for v, p in zip(all_vs, projs) if abs(p - mid_p) <= span * frac}
        if len(vset) >= 6:
            ring, cl = _walk_subset(vset)
            if ring and len(ring) >= 6:
                return ring, cl
    band = sorted(all_vs, key=lambda v: abs(float((mw @ v.co).dot(axis_w)) - mid_p))[:max(6, min(28, len(all_vs) // 2))]
    return _walk_subset(set(band))


def merge_second_garment_into_bmesh(bm, dst_obj, src_obj):
    """Copy ``src_obj`` geometry into ``bm`` in ``dst_obj``'s local space (preserving UVs & vertex groups)."""
    import bmesh

    if src_obj is None or src_obj.type != "MESH" or src_obj.data is None or not src_obj.data.polygons:
        raise ValueError("garment_object must be a valid MESH with faces")
    xform = dst_obj.matrix_world.inverted_safe() @ src_obj.matrix_world
    src_bm = bmesh.new()
    src_bm.from_mesh(src_obj.data)
    src_bm.verts.ensure_lookup_table()
    src_bm.verts.index_update()
    # Prepare destination customdata layers BEFORE adding vertices/faces so BMesh never reallocates handles mid-copy.
    src_deform = src_bm.verts.layers.deform.active
    vg_map = {}
    dst_deform = None
    if src_deform is not None and getattr(src_obj, "vertex_groups", None):
        dst_deform = bm.verts.layers.deform.verify()
        for vg in src_obj.vertex_groups:
            dst_vg = dst_obj.vertex_groups.get(vg.name) or dst_obj.vertex_groups.new(name=vg.name)
            vg_map[vg.index] = dst_vg.index
    uv_pairs = []
    for sl in src_bm.loops.layers.uv.values():
        dl = bm.loops.layers.uv.get(sl.name) or bm.loops.layers.uv.new(sl.name)
        uv_pairs.append((sl, dl))
    vmap = [bm.verts.new(xform @ v.co) for v in src_bm.verts]
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    if dst_deform is not None and vg_map:
        for sv, dv in zip(src_bm.verts, vmap):
            for gid, w in sv[src_deform].items():
                if gid in vg_map:
                    dv[dst_deform][vg_map[gid]] = float(w)
    added_faces = 0
    for f in src_bm.faces:
        fvs = [vmap[v.index] for v in f.verts]
        try:
            nf = bm.faces.new(fvs)
        except ValueError:
            continue
        nf.smooth = f.smooth
        for sl, dl in uv_pairs:
            for src_lp, dst_lp in zip(f.loops, nf.loops):
                dst_lp[dl].uv = src_lp[sl].uv.copy()
        added_faces += 1
    src_bm.free()
    return vmap, added_faces


def bridge_gathered_rims_faces(bm, tight_verts, wide_verts, primary_map, *, closed=True):
    """Build a watertight manifold seam strip bridging gathered ``wide_verts`` to ``tight_verts`` along ``primary_map``."""
    nt, nw = len(tight_verts), len(wide_verts)
    if nt < 2 or nw < 2 or not primary_map:
        return 0
    bm.verts.ensure_lookup_table()
    # Map each wide index to its primary tight index.
    t_for_w = {wi: ti for wi, ti in primary_map}
    created = 0
    n_seg = nw if closed else (nw - 1)
    for wi in range(n_seg):
        wn = (wi + 1) % nw
        vw0, vw1 = wide_verts[wi], wide_verts[wn]
        ti0, ti1 = t_for_w.get(wi, 0), t_for_w.get(wn, 0)
        vt0, vt1 = tight_verts[ti0], tight_verts[ti1]
        if not (vw0.is_valid and vw1.is_valid and vt0.is_valid and vt1.is_valid):
            continue
        if ti0 == ti1:
            verts_f = (vt0, vw0, vw1)
        else:
            # Handle multi-step advance on tight loop cleanly with intermediate fan triangles if needed.
            step = (ti1 - ti0) % nt if closed else (ti1 - ti0)
            if step == 1 or not closed:
                verts_f = (vt0, vw0, vw1, vt1)
            elif 1 < step <= max(3, nt // 4):
                cur_t = ti0
                for _ in range(step - 1):
                    nxt_t = (cur_t + 1) % nt
                    try:
                        nf = bm.faces.new((tight_verts[cur_t], vw0, tight_verts[nxt_t]))
                        nf.smooth = True
                        created += 1
                    except ValueError:
                        pass
                    cur_t = nxt_t
                verts_f = (tight_verts[cur_t], vw0, vw1, vt1)
            else:
                verts_f = (vt0, vw0, vw1)
        try:
            nf = bm.faces.new(verts_f)
            nf.smooth = True
            created += 1
        except ValueError:
            pass
    return created


def measure_true_fold_depth_mm(obj, panel_vert_ids, world_axis):
    """Measure true high-pass crest-to-trough fold depth (mm) & estimated fold count (0 mm on pure cone/oval flare)."""
    import numpy as np

    mesh = getattr(obj, "data", None)
    if mesh is None or not panel_vert_ids or len(mesh.vertices) < 8:
        return 0.0, 0
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    idx = np.asarray([int(i) for i in panel_vert_ids if 0 <= int(i) < len(mesh.vertices)], dtype=np.int32)
    if len(idx) < 8:
        return 0.0, 0
    raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    from . import mesh_buffers
    mesh_buffers.read_positions(mesh, raw)
    pts_w = raw.reshape(-1, 3)[idx].astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]

    ax = np.asarray([float(world_axis.x), float(world_axis.y), float(world_axis.z)], dtype=np.float64)
    ax /= max(float(np.linalg.norm(ax)), 1e-8)
    ref = np.array([1.0, 0.0, 0.0]) if abs(ax[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    u = np.cross(ax, ref); u /= max(float(np.linalg.norm(u)), 1e-8)
    v = np.cross(ax, u); v /= max(float(np.linalg.norm(v)), 1e-8)

    proj = pts_w @ ax
    pmin, pmax = float(proj.min()), float(proj.max())
    span = max(pmax - pmin, 1e-4)
    n_bands = max(3, min(8, len(idx) // 16))
    depths, counts = [], []
    for bi in range(n_bands):
        lo = pmin + span * (bi / float(n_bands))
        hi = pmin + span * ((bi + 1) / float(n_bands)) + (1e-6 if bi == n_bands - 1 else 0.0)
        sel = (proj >= lo) & (proj < hi)
        if int(np.sum(sel)) < 8:
            continue
        band = pts_w[sel]
        ctr = band.mean(axis=0)
        rel = band - ctr[None, :]
        du, dv = rel @ u, rel @ v
        ang = np.arctan2(dv, du)
        rad = np.sqrt(du * du + dv * dv)
        z_rel = proj[sel] - float(proj[sel].mean())
        order = np.argsort(ang)
        ang, rad, z_rel = ang[order], rad[order], z_rel[order]
        # Remove mean, linear conical flare, shift, and ovality (harmonics 0, 1, 2) via least squares.
        basis = np.column_stack([np.ones_like(ang), z_rel, np.cos(ang), np.sin(ang), np.cos(2.0 * ang), np.sin(2.0 * ang)])
        coef, *_ = np.linalg.lstsq(basis, rad, rcond=None)
        resid = rad - basis @ coef
        depth = float(np.percentile(resid, 95) - np.percentile(resid, 5)) * 1000.0
        depths.append(depth)
        # Count distinct crests (positive zero crossings above 1.0 mm noise floor).
        if depth >= 2.0:
            signs = np.where(resid > 0.0005, 1, np.where(resid < -0.0005, -1, 0))
            nz = signs[signs != 0]
            if len(nz) >= 4:
                crossings = int(np.sum(nz[:-1] * nz[1:] < 0)) + (1 if nz[-1] * nz[0] < 0 else 0)
                counts.append(max(1, crossings // 2))
    if not depths:
        return 0.0, 0
    return round(float(np.median(depths)), 2), (int(round(float(np.median(counts)))) if counts else 0)
