# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic garment weight repainting: anatomically guarded surface transfer, sparse smoothing & 4-bone cap.

Re-exports pure-NumPy helpers from ``cloth_refit_weight_math``; Blender wrapper filters source body
regions by garment anatomy & normal alignment (preventing arm/hand leakage onto skirts/torsos and
armpit bat-wing spikes), applies adaptive seam smoothing, and clears ONLY deform-bone groups in-place.
"""

from .cloth_refit_align import detect_rigid_islands, infer_body_frame
from .cloth_refit_rigid import classify_garment_region
from .cloth_refit_sim import compute_vertex_normals
from .cloth_refit_spec import MAX_BODY_SPARSE_K
from .cloth_refit_state import effective_garment_local_coords
from .cloth_refit_weight_math import (  # noqa: F401
    _knn_idw_weights_numpy,
    pack_sparse_row,
    prune_and_normalize_sparse,
    prune_and_normalize_weights,
    smooth_weights_sparse,
    smooth_weights_topology,
    transfer_weights_arrays,
    unify_rigid_island_weights,
    unify_rigid_islands_sparse,
)

_UTILITY_GROUPS = frozenset({
    "angelo_covered", "angelo_head", "angelo_face", "angelo_scalp",
    "angelo_eye_socket_l", "angelo_eye_socket_r", "angelo_mouth",
    "angelo_torso", "angelo_legs", "angelo_arms",
})


def _is_utility_group(name):
    return name in _UTILITY_GROUPS or name.startswith("angelo_covered_")


def _barycentric_on_tri(p, a, b, c):
    """Clamped barycentric weights ``(wa, wb, wc)`` of point ``p`` projected onto triangle ``(a, b, c)``."""
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = float(v0.dot(v0)), float(v0.dot(v1)), float(v1.dot(v1))
    d20, d21 = float(v2.dot(v0)), float(v2.dot(v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = max(0.0, 1.0 - v - w)
    v, w = max(0.0, v), max(0.0, w)
    s = u + v + w
    return (u / s, v / s, w / s) if s > 1e-12 else (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)


def _extract_body_weights_sparse(body_obj, armature_obj, k_cap=MAX_BODY_SPARSE_K):
    """Return ``(group_names, idx_MxK, val_MxK)`` for deform vertex groups on ``body_obj`` (O(M*K) RAM)."""
    import numpy as np

    deform_names = (
        {b.name for b in armature_obj.data.bones if b.use_deform}
        if (armature_obj is not None and armature_obj.type == "ARMATURE")
        else None
    )
    src_groups = [
        vg for vg in body_obj.vertex_groups
        if not _is_utility_group(vg.name) and (deform_names is None or vg.name in deform_names)
    ]
    if not src_groups and deform_names is not None:
        bone_names = {b.name for b in armature_obj.data.bones}
        src_groups = [vg for vg in body_obj.vertex_groups if vg.name in bone_names and not _is_utility_group(vg.name)]

    n_verts, n_bones = len(body_obj.data.vertices), len(src_groups)
    names = [vg.name for vg in src_groups]
    k_eff = max(1, min(int(k_cap), max(1, n_bones)))
    idx = np.full((n_verts, k_eff), -1, dtype=np.int32)
    val = np.zeros((n_verts, k_eff), dtype=np.float32)
    if n_verts == 0 or n_bones == 0:
        return names, idx, val

    col_of = {vg.index: col for col, vg in enumerate(src_groups)}
    for v in body_obj.data.vertices:
        entries = [(col, float(grp.weight)) for grp in v.groups if (col := col_of.get(grp.group)) is not None and grp.weight > 1e-6]
        if not entries:
            continue
        if len(entries) > k_eff:
            entries.sort(key=lambda kv: (-kv[1], kv[0]))
            entries = entries[:k_eff]
        vi = v.index
        for j, (col, wv) in enumerate(entries):
            idx[vi, j], val[vi, j] = col, wv
    return names, idx, val


def find_body_armature(body_obj):
    """Auto-detect target armature from ``body_obj``'s ARMATURE modifier or parent."""
    arm_mod = next((m for m in body_obj.modifiers if m.type == "ARMATURE" and m.object is not None), None)
    if arm_mod is not None:
        return arm_mod.object
    if body_obj.parent is not None and body_obj.parent.type == "ARMATURE":
        return body_obj.parent
    return None


def _ensure_armature_modifier(garment_obj, armature_obj):
    """Ensure ``garment_obj`` has an ARMATURE modifier bound to ``armature_obj`` (above SUBSURF)."""
    if armature_obj is None:
        return False
    existing = next((m for m in garment_obj.modifiers if m.type == "ARMATURE"), None)
    if existing is not None:
        existing.object = armature_obj
        existing.use_vertex_groups = True
        return True
    mod = garment_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = armature_obj
    mod.use_vertex_groups = True
    mods = list(garment_obj.modifiers)
    smooth_idx = next((i for i, m in enumerate(mods) if m.type in ("SUBSURF", "MULTIRES")), None)
    if smooth_idx is not None:
        cur_idx = mods.index(mod)
        if cur_idx > smooth_idx:
            garment_obj.modifiers.move(cur_idx, smooth_idx)
    return True


def _add_sparse_vert(acc, b_idx, b_val, b_vi, scale, banned_cols=None):
    cols, vals = b_idx[b_vi], b_val[b_vi]
    for j in range(len(cols)):
        c = int(cols[j])
        if c < 0:
            break
        if banned_cols and c in banned_cols:
            continue
        w = float(vals[j]) * scale
        if w > 0.0:
            acc[c] = acc.get(c, 0.0) + w


def _bone_chain_sets(arm, bone_names, body_world):
    """Resolve profile-free arm/leg/trunk bone-column sets from armature hierarchy and ``infer_body_frame``."""
    if arm is None or arm.type != "ARMATURE":
        return None, {}
    mw = arm.matrix_world
    bones_info = []
    children = {}
    for b in arm.data.bones:
        h, t = mw @ b.head_local, mw @ b.tail_local
        bones_info.append({
            "name": b.name, "head": (float(h.x), float(h.y), float(h.z)),
            "tail": (float(t.x), float(t.y), float(t.z)),
            "parent": b.parent.name if b.parent else None, "deform": bool(b.use_deform),
        })
        children.setdefault(b.name, [])
        if b.parent is not None:
            children.setdefault(b.parent.name, []).append(b.name)
    frame = infer_body_frame(body_world, bones_info)
    roles = frame.bone_roles
    col_of = {name: i for i, name in enumerate(bone_names)}

    def _desc(root_name):
        out, q = set(), ([root_name] if root_name else [])
        while q:
            cur = q.pop(0)
            if cur not in out:
                out.add(cur)
                q.extend(children.get(cur, ()))
        return {col_of[n] for n in out if n in col_of}

    arm_l = _desc(roles.get("upper_arm_l"))
    arm_r = _desc(roles.get("upper_arm_r"))
    clav = {col_of[roles[r]] for r in ("clavicle_l", "clavicle_r") if roles.get(r) in col_of}
    leg_l = _desc(roles.get("thigh_l"))
    leg_r = _desc(roles.get("thigh_r"))
    trunk = set(range(len(bone_names))) - arm_l - arm_r - leg_l - leg_r
    return frame, {
        "arm_l": arm_l, "arm_r": arm_r, "arm_limb": arm_l | arm_r, "arm_all": arm_l | arm_r | clav,
        "leg_l": leg_l, "leg_r": leg_r, "trunk": trunk,
    }


def _classify_body_verts(body_idx, body_val, chains):
    """Tag each body vertex by anatomical limb chain from its dominant deform weights."""
    import numpy as np

    n = len(body_idx)
    tag = np.zeros(n, dtype=np.int8)  # 0=trunk, 1=arm_l, 2=arm_r, 3=leg_l, 4=leg_r
    if not chains:
        return tag
    arm_l, arm_r, leg_l, leg_r = chains["arm_l"], chains["arm_r"], chains["leg_l"], chains["leg_r"]
    for vi in range(n):
        wl = wr = ll = lr = 0.0
        for j in range(body_idx.shape[1]):
            c = int(body_idx[vi, j])
            if c < 0:
                break
            w = float(body_val[vi, j])
            if c in arm_l:
                wl += w
            elif c in arm_r:
                wr += w
            elif c in leg_l:
                ll += w
            elif c in leg_r:
                lr += w
        if wl >= 0.40:
            tag[vi] = 1
        elif wr >= 0.40:
            tag[vi] = 2
        elif ll >= 0.45:
            tag[vi] = 3
        elif lr >= 0.45:
            tag[vi] = 4
    return tag


def _seam_transition_mask(g_idx, g_val, g_edges, cloth_mask, chains, rings=2):
    """Identify vertices mixing non-adjacent kinematic chains (armpit/crotch) + ``rings`` topological neighbors."""
    import numpy as np

    n = len(g_idx)
    seam = np.zeros(n, dtype=bool)
    if not chains or n == 0:
        return seam
    arm_limb, leg_l, leg_r, trunk = chains["arm_limb"], chains["leg_l"], chains["leg_r"], chains["trunk"]
    for vi in range(n):
        if cloth_mask is not None and not cloth_mask[vi]:
            continue
        has_arm = has_trunk = has_ll = has_lr = False
        for j in range(g_idx.shape[1]):
            c = int(g_idx[vi, j])
            if c < 0 or g_val[vi, j] < 0.04:
                continue
            if c in arm_limb:
                has_arm = True
            elif c in trunk:
                has_trunk = True
            elif c in leg_l:
                has_ll = True
            elif c in leg_r:
                has_lr = True
        if (has_arm and has_trunk) or (has_ll and has_lr) or (has_arm and (has_ll or has_lr)):
            seam[vi] = True
    if not np.any(seam) or len(g_edges) == 0:
        return seam
    e = np.asarray(g_edges, dtype=np.int32).reshape(-1, 2)
    if cloth_mask is not None:
        e = e[cloth_mask[e[:, 0]] & cloth_mask[e[:, 1]]]
    for _ in range(rings):
        nxt = seam.copy()
        s0, s1 = seam[e[:, 0]], seam[e[:, 1]]
        nxt[e[s0, 1]] = True
        nxt[e[s1, 0]] = True
        seam = nxt
    return seam & cloth_mask if cloth_mask is not None else seam


def repaint_garment_weights(
    body_obj,
    garment_obj,
    armature_obj=None,
    *,
    smooth_iters=4,
    preserve_rigid_islands=True,
    max_influences=4,
    cloth_mask=None,
    rigid_islands=None,
    garment_world_co=None,
    pin_groups=(),
):
    """Transfer anatomically guarded, normal-compatible smoothed bone weights from ``body_obj`` onto ``garment_obj``."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree

    arm = armature_obj or find_body_armature(body_obj)
    k_work = max(MAX_BODY_SPARSE_K, int(max_influences) * 2) if int(max_influences) > 0 else MAX_BODY_SPARSE_K
    bone_names, body_idx, body_val = _extract_body_weights_sparse(body_obj, arm, k_cap=k_work)
    n_g = len(garment_obj.data.vertices)
    if not bone_names or n_g == 0 or len(body_obj.data.vertices) == 0:
        bound = _ensure_armature_modifier(garment_obj, arm)
        return {
            "bone_groups_written": 0, "vertices_weighted": 0,
            "rigid_islands_unified": 0, "max_influences_enforced": int(max_influences), "armature_bound": bound,
        }

    bw_mat, gw_mat = body_obj.matrix_world, garment_obj.matrix_world
    b_mesh = body_obj.data
    b_mesh.calc_loop_triangles()
    b_world_vecs = [bw_mat @ v.co for v in b_mesh.vertices]
    b_world_arr = np.array([(v.x, v.y, v.z) for v in b_world_vecs], dtype=np.float64)
    b_tris = [tuple(t.vertices) for t in b_mesh.loop_triangles]
    if b_tris and float(bw_mat.to_3x3().determinant()) < 0.0:
        b_tris = [t[::-1] for t in b_tris]
    b_tris_arr = np.asarray(b_tris, dtype=np.int32) if b_tris else np.zeros((0, 3), dtype=np.int32)
    b_norms = compute_vertex_normals(b_world_arr, b_tris_arr)

    if garment_world_co is not None and len(garment_world_co) == n_g:
        g_world = np.asarray(garment_world_co, dtype=np.float64)
    else:
        g_local = effective_garment_local_coords(garment_obj)
        gw_arr = np.array(gw_mat, dtype=np.float64)
        g_world = g_local @ gw_arr[:3, :3].T + gw_arr[:3, 3]
    g_mesh = garment_obj.data
    g_mesh.calc_loop_triangles()
    g_tris_raw = [tuple(t.vertices) for t in g_mesh.loop_triangles]
    if g_tris_raw and float(gw_mat.to_3x3().determinant()) < 0.0:
        g_tris_raw = [t[::-1] for t in g_tris_raw]
    g_tris_arr = np.asarray(g_tris_raw, dtype=np.int32) if g_tris_raw else np.zeros((0, 3), dtype=np.int32)
    g_norms = compute_vertex_normals(g_world, g_tris_arr)
    g_edges = (
        np.array([(e.vertices[0], e.vertices[1]) for e in g_mesh.edges], dtype=np.int32)
        if len(g_mesh.edges) else np.zeros((0, 2), dtype=np.int32)
    )

    if cloth_mask is None or rigid_islands is None:
        if preserve_rigid_islands:
            cloth_mask, rigid_islands = detect_rigid_islands(g_world, g_edges)
        else:
            cloth_mask, rigid_islands = np.ones(n_g, dtype=bool), []

    # Anatomical region filtering: prevent lower/sleeveless garments from ever sampling hand/arm weights
    body_frame, chains = _bone_chain_sets(arm, bone_names, b_world_arr)
    body_tag = _classify_body_verts(body_idx, body_val, chains)
    c_idx = np.flatnonzero(cloth_mask)
    g_region = "TORSO_TOP"
    if len(c_idx) >= 4:
        e_loc = None
        if len(g_edges):
            in_c = cloth_mask[g_edges[:, 0]] & cloth_mask[g_edges[:, 1]]
            remap = np.full(n_g, -1, dtype=np.int32)
            remap[c_idx] = np.arange(len(c_idx), dtype=np.int32)
            e_loc = remap[g_edges[in_c]]
        g_region = classify_garment_region(g_world[c_idx], e_loc)["region"]

    is_lower = (g_region in ("SKIRT", "PANTS")) or (
        body_frame is not None and len(c_idx) > 0 and float(g_world[c_idx, 2].max()) < body_frame.z_chest - 0.02 * body_frame.height
    )
    is_sleeveless = (g_region in ("TORSO_TOP", "DRESS")) and (not is_lower)
    global_banned = chains["arm_all"] if (chains and is_lower) else (chains["arm_limb"] if (chains and is_sleeveless) else set())
    drop_arm_body = bool(chains and (is_lower or is_sleeveless))

    elig_body = [i for i in range(len(b_world_vecs)) if (not drop_arm_body) or body_tag[i] not in (1, 2)]
    if not elig_body:
        elig_body = list(range(len(b_world_vecs)))
    elig_set = set(elig_body)
    elig_tris = [t for t in b_tris if (not drop_arm_body) or (t[0] in elig_set and t[1] in elig_set and t[2] in elig_set)]
    b_bvh = BVHTree.FromPolygons(b_world_vecs, elig_tris, all_triangles=True) if elig_tris else None
    kd = KDTree(len(elig_body))
    for i in elig_body:
        kd.insert(b_world_vecs[i], i)
    kd.balance()

    # For sleeved tops, tag vertices clearly on torso below armpit vs lateral sleeve branches
    g_zone = np.zeros(n_g, dtype=np.int8)  # 0=neutral/shoulder, 1=sleeve_l, 2=sleeve_r, 3=torso_below_armpit
    if body_frame is not None and g_region == "SLEEVED_UPPER":
        _, _, tr_rx, _ = body_frame.sample_slice(g_world[:, 2])
        dx_c = g_world[:, 0] - body_frame.center_x
        sh_x = body_frame.shoulder_half_x
        z_armpit = body_frame.z_shoulder - 0.11 * body_frame.height
        g_zone[(g_world[:, 2] < z_armpit) & (np.abs(dx_c) < tr_rx * 1.25)] = 3
        g_zone[(dx_c > sh_x * 1.08) & (g_world[:, 2] >= body_frame.z_shoulder - 0.46 * body_frame.height)] = 1
        g_zone[(dx_c < -sh_x * 1.08) & (g_world[:, 2] >= body_frame.z_shoulder - 0.46 * body_frame.height)] = 2

    k_cand = min(18, len(elig_body))
    k_keep = min(6, len(elig_body))

    def _sample_point_dict(pt_xyz, v_norm=None, zone=0):
        p = Vector((float(pt_xyz[0]), float(pt_xyz[1]), float(pt_xyz[2])))
        nbrs = kd.find_n(p, k_cand)
        banned = set(global_banned)
        if chains and zone == 3:
            banned |= chains["arm_limb"]
        elif chains and zone == 1:
            banned |= chains["arm_r"] | chains["leg_l"] | chains["leg_r"]
        elif chains and zone == 2:
            banned |= chains["arm_l"] | chains["leg_l"] | chains["leg_r"]

        filt = []
        for _co, b_vi, dist in nbrs:
            bt = int(body_tag[b_vi])
            if zone == 3 and bt in (1, 2):
                continue
            if zone == 1 and bt in (2, 3, 4):
                continue
            if zone == 2 and bt in (1, 3, 4):
                continue
            n_w = 1.0
            if v_norm is not None:
                nd = float(np.dot(v_norm, b_norms[b_vi]))
                n_w = (0.08 + 0.92 * nd * nd) if nd > 0.12 else 0.015
            filt.append((b_vi, dist, n_w))
        if not filt:
            filt = [(b_vi, dist, 1.0) for _co, b_vi, dist in nbrs[:k_keep]]
        # Prefer normal-compatible candidates when present
        good_n = [item for item in filt if item[2] > 0.05]
        chosen = (good_n if len(good_n) >= 2 else filt)[:k_keep]
        dmin = min(item[1] for item in chosen)
        sigma = max(dmin * 1.5, 0.018)
        idw, wsum = {}, 0.0
        for b_vi, dist, n_w in chosen:
            w = n_w * (2.718281828 ** (-(((dist - dmin) / sigma) ** 2))) / (dist + 1e-5)
            _add_sparse_vert(idw, body_idx, body_val, b_vi, w, banned)
            wsum += w
        if wsum > 1e-12:
            inv = 1.0 / wsum
            for c in list(idw):
                idw[c] *= inv

        if b_bvh is not None:
            loc, t_norm, tri_idx, dist = b_bvh.find_nearest(p)
            if loc is not None and 0 <= tri_idx < len(elig_tris):
                t0, t1, t2 = elig_tris[tri_idx]
                tri_ok = True
                if v_norm is not None and t_norm.length > 1e-6:
                    tn = t_norm.normalized()
                    if float(tn.x * v_norm[0] + tn.y * v_norm[1] + tn.z * v_norm[2]) < 0.20:
                        tri_ok = False
                if tri_ok and zone == 3 and any(body_tag[ti] in (1, 2) for ti in (t0, t1, t2)):
                    tri_ok = False
                if tri_ok and zone in (1, 2):
                    opp = 2 if zone == 1 else 1
                    if any(body_tag[ti] in (opp, 3, 4) for ti in (t0, t1, t2)):
                        tri_ok = False
                if tri_ok:
                    u, v_b, w_b = _barycentric_on_tri(loc, b_world_vecs[t0], b_world_vecs[t1], b_world_vecs[t2])
                    blend_idw = min(1.0, max(0.0, (dist - 0.015) / 0.055))
                    surf_s = 1.0 - blend_idw
                    out_d = {}
                    if surf_s > 0.0:
                        _add_sparse_vert(out_d, body_idx, body_val, t0, u * surf_s, banned)
                        _add_sparse_vert(out_d, body_idx, body_val, t1, v_b * surf_s, banned)
                        _add_sparse_vert(out_d, body_idx, body_val, t2, w_b * surf_s, banned)
                    if blend_idw > 0.0:
                        for c, wv in idw.items():
                            out_d[c] = out_d.get(c, 0.0) + wv * blend_idw
                    if out_d:
                        return out_d
        if idw:
            return idw
        # Safety fallback if banned filter cleared every weight
        fb = {}
        for _co, b_vi, dist in nbrs[:k_keep]:
            _add_sparse_vert(fb, body_idx, body_val, b_vi, 1.0 / (dist + 1e-4))
        return fb

    raw_idx = np.full((n_g, k_work), -1, dtype=np.int32)
    raw_val = np.zeros((n_g, k_work), dtype=np.float64)
    for i in range(n_g):
        cols, vals = pack_sparse_row(_sample_point_dict(g_world[i], g_norms[i], int(g_zone[i])), k_work)
        raw_idx[i], raw_val[i] = cols, vals

    sm_idx, sm_val = smooth_weights_sparse(raw_idx, raw_val, g_edges, cloth_mask=cloth_mask, iterations=smooth_iters)
    if smooth_iters > 0 and chains:
        seam_m = _seam_transition_mask(sm_idx, sm_val, g_edges, cloth_mask, chains, rings=2)
        if np.any(seam_m):
            sm_idx, sm_val = smooth_weights_sparse(
                sm_idx, sm_val, g_edges, cloth_mask=cloth_mask, iterations=8, lam=0.50, active_mask=seam_m,
            )
    if preserve_rigid_islands and rigid_islands:
        sm_idx, sm_val = unify_rigid_islands_sparse(
            sm_idx, sm_val, g_world, rigid_islands, sample_point_fn=lambda pt: _sample_point_dict(pt),
        )
    fin_idx, fin_val = prune_and_normalize_sparse(sm_idx, sm_val, max_influences=max_influences)

    all_v = list(range(n_g))
    target_set = set(bone_names)
    arm_deform = {b.name for b in arm.data.bones if b.use_deform} if (arm is not None and arm.type == "ARMATURE") else set()
    clear_set = (target_set | arm_deform) - set(pin_groups or ())
    for vg in garment_obj.vertex_groups:
        if vg.name in clear_set and not _is_utility_group(vg.name):
            vg.remove(all_v)

    col_buckets = {}
    weighted_mask = np.zeros(n_g, dtype=bool)
    for vi in range(n_g):
        for j in range(fin_idx.shape[1]):
            col = int(fin_idx[vi, j])
            if col < 0:
                break
            wv = float(fin_val[vi, j])
            if wv <= 1e-5:
                continue
            weighted_mask[vi] = True
            col_buckets.setdefault(col, {}).setdefault(round(wv, 6), []).append(vi)

    groups_used = 0
    for col in sorted(col_buckets):
        vg = garment_obj.vertex_groups.get(bone_names[col]) or garment_obj.vertex_groups.new(name=bone_names[col])
        groups_used += 1
        for wv, vlist in col_buckets[col].items():
            vg.add(vlist, wv, "REPLACE")

    bound = _ensure_armature_modifier(garment_obj, arm)
    return {
        "bone_groups_written": groups_used, "vertices_weighted": int(np.count_nonzero(weighted_mask)),
        "rigid_islands_unified": len(rigid_islands) if preserve_rigid_islands else 0,
        "max_influences_enforced": int(max_influences), "armature_bound": bound,
    }
