# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Loose-edge sewing extraction, progressive seam ramping, gather-safe welding & floor/pin utilities.

Pure-Python module-level imports (``NO_NUMPY_OK``); lazy-imports ``numpy`` and ``bmesh`` inside
functions so bare host contract/schema tests remain dependency-free across macOS, Windows, and Linux.
"""

SEW_THREAD_ATTR = "angelo_sew_thread"   # INT edge attr: 1 = primary seam, 2 = secondary tuck/pleat
SEW_REST_ATTR = "angelo_sew_rest"       # FLOAT edge attr: target rest length (meters)
SEW_SCALE_ATTR = "angelo_sew_scale"     # FLOAT edge attr: per-stitch stiffness scale
GATHER_ANCHOR_VGROUP = "Angelo_GatherAnchor"


def _read_edge_attr(mesh, name, default_val):
    attrs = getattr(mesh, "attributes", None)
    attr = attrs.get(name) if attrs is not None else None
    n_e = len(mesh.edges)
    if attr is None or len(attr.data) != n_e:
        return None
    vals = [default_val] * n_e
    try:
        attr.data.foreach_get("value", vals)
    except Exception:
        vals = [getattr(item, "value", default_val) for item in attr.data]
    return vals


def split_mesh_face_and_loose_edges(mesh, *, loose_edge_filter="TAGGED_FIRST"):
    """Split a Blender ``Mesh`` into ``(face_edges, loose_edges, edge_to_polys)`` (sorted ``(a, b)`` pairs).

    Wire-only meshes (zero polygons) keep all edges as structural ``face_edges`` so non-cloth wires still simulate.
    When ``angelo_sew_thread`` exists and ``loose_edge_filter != 'ALL'``, only tagged edges are treated as sewing
    threads so user-authored wires/laces/drawstrings are never shrunk or deleted.
    """
    ef = {}
    face_verts = set()
    for p in mesh.polygons:
        vs = list(p.vertices)
        n = len(vs)
        for k in range(n):
            a, b = int(vs[k]), int(vs[(k + 1) % n])
            face_verts.add(a)
            if a != b:
                ef.setdefault((a, b) if a < b else (b, a), []).append(vs)

    flt = str(loose_edge_filter or "TAGGED_FIRST").upper()
    tags = _read_edge_attr(mesh, SEW_THREAD_ATTR, 0)
    use_tags = (tags is not None) and (flt != "ALL")

    all_edges = []
    seen = set()
    loose_edges = []
    for ei, e in enumerate(mesh.edges):
        a, b = int(e.vertices[0]), int(e.vertices[1])
        if a == b:
            continue
        k = (a, b) if a < b else (b, a)
        if k in seen:
            continue
        seen.add(k)
        all_edges.append(k)
        if ef and k not in ef:
            if use_tags:
                if int(tags[ei]) > 0:
                    loose_edges.append(k)
            elif flt == "TAGGED_ONLY":
                continue
            elif flt == "ALL" or (a in face_verts and b in face_verts):
                loose_edges.append(k)

    if not ef:
        return sorted(all_edges), [], ef

    face_edges = sorted(ef.keys())
    return face_edges, loose_edges, ef


def extract_mesh_sewing_stitches(mesh, *, loose_edge_filter="TAGGED_FIRST", include_pattern=True):
    """Merge pattern ``sim_stitches`` (incl. ``GATHER``) and mesh loose sewing edges with rest/scale/primary arrays."""
    from .deformable_ortho_cloth import read_mesh_seam_data

    nv = len(mesh.vertices) if mesh is not None else 0
    if mesh is None or nv == 0:
        return [], [], [], []

    stitches, rests, scales, primary = [], [], [], []
    seen = set()

    if include_pattern:
        p_pairs, p_rests, p_scales = read_mesh_seam_data(mesh, nv)
        for pair, r_v, s_v in zip(p_pairs, p_rests, p_scales):
            a, b = int(pair[0]), int(pair[1])
            k = (a, b) if a < b else (b, a)
            if k not in seen:
                seen.add(k)
                stitches.append((a, b))
                rests.append(float(r_v))
                scales.append(float(s_v))
                primary.append(True)

    _fe, loose, _ef = split_mesh_face_and_loose_edges(mesh, loose_edge_filter=loose_edge_filter)
    if loose:
        tags = _read_edge_attr(mesh, SEW_THREAD_ATTR, 1)
        rest_a = _read_edge_attr(mesh, SEW_REST_ATTR, 0.0)
        scale_a = _read_edge_attr(mesh, SEW_SCALE_ATTR, 1.0)
        edge_idx = {}
        for ei, e in enumerate(mesh.edges):
            a, b = int(e.vertices[0]), int(e.vertices[1])
            k = (a, b) if a < b else (b, a)
            edge_idx.setdefault(k, ei)
        for a, b in loose:
            k = (a, b) if a < b else (b, a)
            if k in seen:
                continue
            seen.add(k)
            ei = edge_idx.get(k, -1)
            tg = int(tags[ei]) if (tags is not None and ei >= 0) else 1
            rv = float(rest_a[ei]) if (rest_a is not None and ei >= 0) else 0.0
            sv = float(scale_a[ei]) if (scale_a is not None and ei >= 0) else 1.0
            stitches.append((a, b))
            rests.append(max(0.0, rv))
            scales.append(max(0.0, sv))
            primary.append(tg != 2)

    return stitches, rests, scales, primary


def load_pin_group_indices(obj, names=("angelo_pin", GATHER_ANCHOR_VGROUP), *, threshold=0.5):
    """Return sorted vertex indices pinned (weight >= ``threshold``) in any listed vertex group on ``obj``."""
    mesh = getattr(obj, "data", None)
    if obj is None or mesh is None or not getattr(obj, "vertex_groups", None):
        return []
    gids = {vg.index for nm in names if nm and (vg := obj.vertex_groups.get(nm)) is not None}
    if not gids:
        return []
    pinned = []
    for v in mesh.vertices:
        for g in v.groups:
            if g.group in gids and float(g.weight) >= float(threshold):
                pinned.append(int(v.index))
                break
    return pinned


def resolve_floor_enabled(has_floor, verts, colliders=()):
    """Resolve ``has_floor`` (``'AUTO'`` or bool) without crushing origin-centered garments onto ``z=0``."""
    if isinstance(has_floor, bool):
        return has_floor
    mode = str(has_floor if has_floor is not None else "AUTO").strip().upper()
    if mode in ("TRUE", "1", "ON", "YES"):
        return True
    if mode in ("FALSE", "0", "OFF", "NO"):
        return False
    if verts is None or len(verts) == 0:
        return True
    min_z = float(verts[:, 2].min())
    # Origin-centered garments straddling z <= 0 should never get slammed upward onto z=0 automatically.
    if min_z < 0.02:
        return False
    return True


def measure_stitch_gap_mm(pos, stitches, *, stitch_scale=None, primary_mask=None):
    """Return ``(max_gap_mm, mean_gap_mm)`` across active (optionally primary-only) stitch pairs on ``pos``."""
    import numpy as np

    if stitches is None or len(stitches) == 0 or pos is None or len(pos) == 0:
        return 0.0, 0.0
    st = np.asarray(stitches, dtype=np.int32).reshape(-1, 2)
    nv = len(pos)
    ok = (st[:, 0] >= 0) & (st[:, 0] < nv) & (st[:, 1] >= 0) & (st[:, 1] < nv) & (st[:, 0] != st[:, 1])
    if stitch_scale is not None and len(stitch_scale) >= len(st):
        ok &= np.asarray(stitch_scale[:len(st)], dtype=np.float64) > 0.0
    if primary_mask is not None and len(primary_mask) >= len(st):
        pm = np.asarray(primary_mask[:len(st)], dtype=bool)
        if np.any(ok & pm):
            ok &= pm
    if not np.any(ok):
        return 0.0, 0.0
    gaps = np.linalg.norm(pos[st[ok, 0]] - pos[st[ok, 1]], axis=1) * 1000.0
    return round(float(gaps.max()), 2), round(float(gaps.mean()), 2)


def init_live_sew_ramp(session, *, sew_limit=42, min_gap_m=0.015):
    """Initialize progressive stitch rest-length ramp for ``LiveDrapeSession`` (~0.8-1.2s visible cinch)."""
    from .garment_closure import init_seam_ramp, ramped_stitch_rest

    stitches = list(getattr(session, "button_pairs", ()) or ())
    session._sew_ramp = None
    session._sew_ramp_step = 0
    session._sew_ramp_rest = None
    session._sew_ramp_gap_mm = 0.0
    if not stitches or len(session.pos) == 0:
        return False
    st_rest = getattr(session, "_stitch_rest", None)
    st_scale = getattr(session, "_stitch_scale", None)
    ramp = init_seam_ramp(
        session.pos, stitches, stitch_scale=st_scale, stitch_rest=st_rest,
        sew_limit=sew_limit, min_gap_m=min_gap_m, max_ramp_frames=max(8, int(sew_limit * 0.75)),
    )
    if ramp is None:
        return False
    session._sew_ramp = ramp
    session._sew_ramp_step = 0
    rest0 = ramped_stitch_rest(ramp, 0)
    session._sew_ramp_rest = rest0
    session._sew_ramp_gap_mm = measure_stitch_gap_mm(session.pos, stitches, stitch_scale=st_scale)[1]
    if getattr(session, "_gpu_sim", None) is not None and len(session._gpu_sim.stitches) == len(rest0):
        session._gpu_sim.set_cloth_aniso(stitch_rest=rest0, stitch_scale=st_scale)
    return True


def step_live_sew_ramp(session):
    """Advance ``LiveDrapeSession`` sewing ramp by one step; returns active rest array (or ``None`` when finished)."""
    from .garment_closure import ramped_stitch_rest

    ramp = getattr(session, "_sew_ramp", None)
    if ramp is None:
        return None
    step = int(getattr(session, "_sew_ramp_step", 0)) + 1
    session._sew_ramp_step = step
    n_ramp = int(ramp["n_ramp"])
    if step >= n_ramp:
        rest = ramp["orig_rest"]
        session._sew_ramp = None
        session._sew_ramp_rest = None
    else:
        rest = ramped_stitch_rest(ramp, step)
        session._sew_ramp_rest = rest
    stitches = list(getattr(session, "button_pairs", ()) or ())
    st_scale = getattr(session, "_stitch_scale", None)
    session._sew_ramp_gap_mm = measure_stitch_gap_mm(session.pos, stitches, stitch_scale=st_scale)[1]
    gpu = getattr(session, "_gpu_sim", None)
    if gpu is not None and len(gpu.stitches) == len(rest):
        gpu.set_cloth_aniso(stitch_rest=rest)
    return rest


def prepare_deformable_seam_ramp(sess, n_frames, *, enabled=True, min_gap_m=0.015):
    """Initialize progressive stitch rest-length ramp on ``DeformableSimSession`` without overriding user stiffness."""
    from .garment_closure import init_seam_ramp, ramped_stitch_rest

    sess._sew_ramp_active = False
    if not enabled or n_frames < 4 or len(sess.stitches) == 0:
        return None
    ramp = init_seam_ramp(
        sess.pos, sess.stitches, stitch_scale=sess.stitch_scale, stitch_rest=sess.stitch_rest,
        sew_limit=n_frames, min_gap_m=min_gap_m,
    )
    if ramp is None:
        return None
    orig_grav = float(sess.gravity_z)
    orig_sk = float(sess.stitch_k)
    eff_sk = orig_sk if orig_sk > 0.0 else 1800.0
    sess.set_cloth_aniso(stitch_rest=ramped_stitch_rest(ramp, 0))
    sess._sew_ramp_active = True
    return {
        "ramp": ramp, "orig_grav": orig_grav, "orig_sk": orig_sk,
        "eff_sk": eff_sk, "n_ramp": int(ramp["n_ramp"]), "restored": False,
    }


def step_deformable_seam_ramp(sess, ramp_ctx, frame_idx):
    """Update ``DeformableSimSession`` stitch rest lengths & gravity blend at 0-based ``frame_idx``."""
    from .garment_closure import ramped_stitch_rest

    if ramp_ctx is None:
        return False
    ramp = ramp_ctx["ramp"]
    n_ramp = max(1, int(ramp["n_ramp"]))
    if frame_idx < n_ramp:
        rest = ramped_stitch_rest(ramp, frame_idx + 1)
        sess.set_cloth_aniso(stitch_rest=rest)
        g_frac = 0.20 + 0.80 * (float(frame_idx + 1) / float(n_ramp))
        sess.gravity_z = ramp_ctx["orig_grav"] * g_frac
        sess.stitch_k = ramp_ctx["eff_sk"]
        sess._sew_ramp_active = True
        return True
    if not ramp_ctx["restored"]:
        sess.set_cloth_aniso(stitch_rest=ramp["orig_rest"])
        sess.gravity_z = ramp_ctx["orig_grav"]
        sess.stitch_k = ramp_ctx["orig_sk"]
        ramp_ctx["restored"] = True
    sess._sew_ramp_active = False
    return False


def finish_deformable_seam_ramp(sess, ramp_ctx):
    """Restore original gravity/stitch state on ``sess`` after ramped simulation finishes or aborts."""
    if ramp_ctx is None:
        return
    sess.gravity_z = ramp_ctx["orig_grav"]
    sess.stitch_k = ramp_ctx["orig_sk"]
    if not ramp_ctx["restored"]:
        sess.set_cloth_aniso(stitch_rest=ramp_ctx["ramp"]["orig_rest"])
        ramp_ctx["restored"] = True
    sess._sew_ramp_active = False


def remove_loose_edges_from_object(obj, *, loose_edge_filter="TAGGED_FIRST"):
    """Delete sewing loose edges from ``obj`` in place while preserving vertices, faces, UVs, shape keys & user wires."""
    import bmesh

    mesh = getattr(obj, "data", None)
    if mesh is None or len(mesh.edges) == 0:
        return 0
    flt = str(loose_edge_filter or "TAGGED_FIRST").upper()
    tags = _read_edge_attr(mesh, SEW_THREAD_ATTR, 0)
    use_tags = (tags is not None) and (flt != "ALL")

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.edges.ensure_lookup_table()
    tag_l = bm.edges.layers.int.get(SEW_THREAD_ATTR) if use_tags else None
    loose = []
    for e in bm.edges:
        if len(e.link_faces) != 0:
            continue
        if tag_l is not None:
            if int(e[tag_l]) > 0:
                loose.append(e)
        elif flt == "TAGGED_ONLY":
            continue
        elif flt == "ALL" or (len(e.verts[0].link_faces) > 0 and len(e.verts[1].link_faces) > 0):
            loose.append(e)

    count = len(loose)
    if count > 0:
        for e in loose:
            bm.edges.remove(e)
        bm.to_mesh(mesh)
        if tag_l is not None:
            for aname in (SEW_THREAD_ATTR, SEW_REST_ATTR, SEW_SCALE_ATTR):
                a = mesh.attributes.get(aname)
                if a is not None:
                    mesh.attributes.remove(a)
        mesh.update()
    bm.free()
    return count


def filter_gather_safe_weld_groups(bm, groups):
    """Exclude many-to-one union-find groups that would collapse a live mesh face edge (gathered seam protection)."""
    if not groups:
        return {}, 0
    face_edges = set()
    for e in bm.edges:
        if len(e.link_faces) > 0:
            a, b = int(e.verts[0].index), int(e.verts[1].index)
            face_edges.add((a, b) if a < b else (b, a))

    safe_groups = {}
    preserved = 0
    for root, members in groups.items():
        if len(members) >= 3:
            collapses_face_edge = False
            m_list = list(members)
            for i in range(len(m_list)):
                vi = m_list[i]
                for j in range(i + 1, len(m_list)):
                    vj = m_list[j]
                    k = (vi, vj) if vi < vj else (vj, vi)
                    if k in face_edges:
                        collapses_face_edge = True
                        break
                if collapses_face_edge:
                    break
            if collapses_face_edge:
                preserved += 1
                continue
        safe_groups[root] = members
    return safe_groups, preserved


def sync_cloth_rest_attribute(obj, new_vert_ids=None):
    """Ensure ``angelo_cloth_rest`` (if present) has real rest positions for newly added vertices (no (0,0,0) explosion!)."""
    import numpy as np
    from . import mesh_buffers

    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False
    attr = mesh.attributes.get("angelo_cloth_rest")
    nv = len(mesh.vertices)
    if attr is None or len(attr.data) != nv or nv == 0:
        return False
    rest = np.empty(nv * 3, dtype=np.float32)
    attr.data.foreach_get("vector", rest)
    rest_v = rest.reshape(nv, 3)
    cur = np.empty(nv * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, cur)
    cur_v = cur.reshape(nv, 3)
    if new_vert_ids:
        idx = np.asarray([int(i) for i in new_vert_ids if 0 <= int(i) < nv], dtype=np.int32)
        if len(idx):
            rest_v[idx] = cur_v[idx]
    else:
        zero_mask = np.linalg.norm(rest_v, axis=1) < 1e-8
        cur_nonzero = np.linalg.norm(cur_v, axis=1) > 1e-6
        fix = zero_mask & cur_nonzero
        if np.any(fix):
            rest_v[fix] = cur_v[fix]
    attr.data.foreach_set("vector", rest_v.astype(np.float32).ravel())
    return True


def apply_coupled_stitch_attrs(sess, slices, *, loose_edge_filter="TAGGED_FIRST"):
    """Apply per-edge ``stitch_rest``/``stitch_scale`` across coupled targets and return ``(stitch_offsets, primary_mask)``."""
    import numpy as np

    ns = len(sess.stitches)
    offsets = []
    if ns == 0:
        return [0] * len(slices), None
    all_rest, all_scale, all_prim = [], [], []
    cur_off = 0
    for t_obj, _v0, _v1, _t0, _t1 in slices:
        offsets.append(cur_off)
        st, r_arr, s_arr, p_arr = extract_mesh_sewing_stitches(t_obj.data, loose_edge_filter=loose_edge_filter)
        all_rest.extend(r_arr)
        all_scale.extend(s_arr)
        all_prim.extend(p_arr)
        cur_off += len(st)
    if len(all_rest) == ns:
        r_np = np.asarray(all_rest, dtype=np.float32)
        s_np = np.asarray(all_scale, dtype=np.float32)
        if np.any(r_np > 1e-6) or np.any(np.abs(s_np - 1.0) > 1e-4):
            sess.set_cloth_aniso(stitch_rest=r_np, stitch_scale=s_np)
        return offsets, np.asarray(all_prim, dtype=bool)
    return offsets, None

