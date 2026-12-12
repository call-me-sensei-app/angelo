# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable per-part body weight context & anatomical sampler for clothing refit.

Builds per-part compatible ``KDTree`` + ``BVHTree`` acceleration structures ONCE per body (reusable
across stacked multi-layer garments), evaluates morphed body shape keys via ``eval_body_rest_world``,
never fails open to banned bones on dense meshes, and maps rigid accessory islands to their bound cloth
anatomical part so sleeve cufflinks/buttons receive arm weights instead of torso weights.
Lazy-imports ``numpy`` and ``mathutils``.
"""

from .cloth_body_eval import eval_body_rest_world, mesh_world_arrays_fast
from .cloth_geodesic_seeds import PART_TRUNK
from .cloth_geodesic_weights import (
    SPRING_HEM_GROUP,
    banned_bone_cols_for_part,
    compatible_body_tag,
)
from .cloth_refit_align import infer_body_frame
from .cloth_refit_sim import compute_vertex_normals
from .cloth_refit_spec import MAX_BODY_SPARSE_K

_UTILITY_GROUPS = frozenset({
    "angelo_covered", "angelo_head", "angelo_face", "angelo_scalp",
    "angelo_eye_socket_l", "angelo_eye_socket_r", "angelo_mouth",
    "angelo_torso", "angelo_legs", "angelo_arms", SPRING_HEM_GROUP,
})


def is_utility_group(name):
    return name in _UTILITY_GROUPS or name.startswith("angelo_covered_")


def barycentric_on_tri(p, a, b, c):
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


def extract_body_weights_sparse(body_obj, armature_obj, k_cap=MAX_BODY_SPARSE_K):
    """Return ``(group_names, idx_MxK, val_MxK)`` for deform vertex groups on ``body_obj`` (O(M*K) RAM)."""
    import numpy as np

    deform_names = (
        {b.name for b in armature_obj.data.bones if b.use_deform}
        if (armature_obj is not None and armature_obj.type == "ARMATURE")
        else None
    )
    src_groups = [
        vg for vg in body_obj.vertex_groups
        if not is_utility_group(vg.name) and (deform_names is None or vg.name in deform_names)
    ]
    if not src_groups and deform_names is not None:
        bone_names = {b.name for b in armature_obj.data.bones}
        src_groups = [vg for vg in body_obj.vertex_groups if vg.name in bone_names and not is_utility_group(vg.name)]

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


def add_sparse_vert(acc, b_idx, b_val, b_vi, scale, banned_cols=None):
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


def bone_chain_sets(arm, bone_names, body_world):
    """Resolve profile-free arm/leg/trunk bone-column sets + bone geometry list from armature."""
    if arm is None or arm.type != "ARMATURE":
        return None, {}, []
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
    }, bones_info


def classify_body_verts(body_idx, body_val, chains):
    """Vectorized anatomical limb-chain tagging of body vertices (0=trunk, 1=arm_l, 2=arm_r, 3=leg_l, 4=leg_r)."""
    import numpy as np

    n = len(body_idx)
    tag = np.zeros(n, dtype=np.int8)
    if not chains or n == 0:
        return tag
    n_cols = int(np.max(body_idx)) + 1 if np.any(body_idx >= 0) else 0
    if n_cols <= 0:
        return tag
    col_part = np.zeros(n_cols, dtype=np.int8)
    for key, code in (("arm_l", 1), ("arm_r", 2), ("leg_l", 3), ("leg_r", 4)):
        for c in chains.get(key, ()):
            if 0 <= c < n_cols:
                col_part[c] = code
    safe_idx = np.maximum(body_idx, 0)
    vp = np.where(body_idx >= 0, col_part[safe_idx], 0)
    wv = np.where(body_idx >= 0, body_val, 0.0)
    wl = np.sum(np.where(vp == 1, wv, 0.0), axis=1)
    wr = np.sum(np.where(vp == 2, wv, 0.0), axis=1)
    ll = np.sum(np.where(vp == 3, wv, 0.0), axis=1)
    lr = np.sum(np.where(vp == 4, wv, 0.0), axis=1)
    tag[lr >= 0.45] = 4
    tag[ll >= 0.45] = 3
    tag[wr >= 0.40] = 2
    tag[wl >= 0.40] = 1
    return tag


class BodyWeightContext:
    """Reusable body geometry, sparse deform weights, and lazily built per-part KDTree/BVHTree indices."""

    def __init__(self, body_obj, arm, k_work=MAX_BODY_SPARSE_K):
        import numpy as np
        from mathutils import Vector

        self.body_obj = body_obj
        self.arm = arm
        self.k_work = int(k_work)
        self.bone_names, self.body_idx, self.body_val = extract_body_weights_sparse(body_obj, arm, k_cap=k_work)
        # Respect active shape keys (morphed body rest pose!) while preserving exact body vertex indexing.
        b_world, _b_edges, b_tris, _b_src = eval_body_rest_world(body_obj)
        if len(b_world) != len(body_obj.data.vertices):
            b_world, _b_edges, b_tris = mesh_world_arrays_fast(body_obj)
        self.b_world = b_world
        self.b_tris = b_tris
        self.b_norms = compute_vertex_normals(b_world, b_tris)
        self.b_world_vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in b_world]
        self.b_tris_list = [tuple(int(x) for x in t) for t in b_tris] if len(b_tris) else []
        self.body_frame, self.chains, self.bones_info = bone_chain_sets(arm, self.bone_names, b_world)
        self.body_tag = classify_body_verts(self.body_idx, self.body_val, self.chains)
        self._part_cache = {}
        self._fallback_col = None
        if self.body_frame is not None and self.bone_names:
            col_of = {nm: i for i, nm in enumerate(self.bone_names)}
            for role in ("hips", "spine", "chest"):
                bn = self.body_frame.bone_roles.get(role)
                if bn in col_of:
                    self._fallback_col = col_of[bn]
                    break

    def _get_part_index(self, key, elig_indices):
        from mathutils.bvhtree import BVHTree
        from mathutils.kdtree import KDTree

        cached = self._part_cache.get(key)
        if cached is not None:
            return cached
        elig = list(elig_indices) if len(elig_indices) else list(range(len(self.b_world_vecs)))
        elig_set = set(elig)
        elig_tris = [t for t in self.b_tris_list if (t[0] in elig_set and t[1] in elig_set and t[2] in elig_set)]
        bvh = BVHTree.FromPolygons(self.b_world_vecs, elig_tris, all_triangles=True) if elig_tris else None
        kd = KDTree(len(elig))
        for i in elig:
            kd.insert(self.b_world_vecs[i], i)
        kd.balance()
        entry = (kd, bvh, elig_tris, len(elig))
        self._part_cache[key] = entry
        return entry

    def get_index_for(self, part_id, *, use_geodesic=True, drop_arm_body=False):
        if use_geodesic and self.chains:
            key = ("GEO", int(part_id), bool(drop_arm_body))
            if key not in self._part_cache:
                elig = [
                    i for i in range(len(self.b_world_vecs))
                    if compatible_body_tag(int(part_id), int(self.body_tag[i]))
                    and ((not drop_arm_body) or int(self.body_tag[i]) not in (1, 2))
                ]
                return self._get_part_index(key, elig)
            return self._part_cache[key]
        key = ("SURF", bool(drop_arm_body))
        if key not in self._part_cache:
            elig = [i for i in range(len(self.b_world_vecs)) if (not drop_arm_body) or int(self.body_tag[i]) not in (1, 2)]
            return self._get_part_index(key, elig)
        return self._part_cache[key]

    def sample_point(self, pt_xyz, v_norm=None, part_id=0, *, use_geodesic=True, is_lower=False, is_sleeveless=False):
        """Sample weights from the part-compatible body KDTree/BVH without ever failing open to banned bones."""
        import numpy as np
        from mathutils import Vector

        drop_arm = bool(self.chains and (is_lower or is_sleeveless))
        kd, bvh, elig_tris, n_elig = self.get_index_for(part_id, use_geodesic=use_geodesic, drop_arm_body=drop_arm)
        p = Vector((float(pt_xyz[0]), float(pt_xyz[1]), float(pt_xyz[2])))
        k_cand = min(18, n_elig)
        k_keep = min(6, n_elig)
        nbrs = kd.find_n(p, k_cand) if k_cand > 0 else []
        banned = (
            banned_bone_cols_for_part(int(part_id), self.chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
            if (use_geodesic and self.chains)
            else (self.chains["arm_all"] if (self.chains and is_lower) else (self.chains["arm_limb"] if (self.chains and is_sleeveless) else set()))
        )
        filt = []
        for _co, b_vi, dist in nbrs:
            n_w = 1.0
            if v_norm is not None:
                nd = float(np.dot(v_norm, self.b_norms[b_vi]))
                n_w = (0.08 + 0.92 * nd * nd) if nd > 0.12 else 0.015
            filt.append((b_vi, dist, n_w))
        good_n = [item for item in filt if item[2] > 0.05]
        chosen = (good_n if len(good_n) >= 2 else filt)[:k_keep]
        idw, wsum = {}, 0.0
        if chosen:
            dmin = min(item[1] for item in chosen)
            sigma = max(dmin * 1.5, 0.018)
            for b_vi, dist, n_w in chosen:
                w = n_w * (2.718281828 ** (-(((dist - dmin) / sigma) ** 2))) / (dist + 1e-5)
                add_sparse_vert(idw, self.body_idx, self.body_val, b_vi, w, banned)
                wsum += w
            if wsum > 1e-12:
                inv = 1.0 / wsum
                for c in list(idw):
                    idw[c] *= inv

        if bvh is not None:
            loc, t_norm, tri_idx, dist = bvh.find_nearest(p)
            if loc is not None and 0 <= tri_idx < len(elig_tris):
                t0, t1, t2 = elig_tris[tri_idx]
                tri_ok = True
                if v_norm is not None and t_norm.length > 1e-6:
                    tn = t_norm.normalized()
                    if float(tn.x * v_norm[0] + tn.y * v_norm[1] + tn.z * v_norm[2]) < 0.20:
                        tri_ok = False
                if tri_ok:
                    u, v_b, w_b = barycentric_on_tri(loc, self.b_world_vecs[t0], self.b_world_vecs[t1], self.b_world_vecs[t2])
                    blend_idw = min(1.0, max(0.0, (dist - 0.015) / 0.055))
                    surf_s = 1.0 - blend_idw
                    out_d = {}
                    if surf_s > 0.0:
                        add_sparse_vert(out_d, self.body_idx, self.body_val, t0, u * surf_s, banned)
                        add_sparse_vert(out_d, self.body_idx, self.body_val, t1, v_b * surf_s, banned)
                        add_sparse_vert(out_d, self.body_idx, self.body_val, t2, w_b * surf_s, banned)
                    if blend_idw > 0.0:
                        for c, wv in idw.items():
                            out_d[c] = out_d.get(c, 0.0) + wv * blend_idw
                    if out_d:
                        return out_d
        if idw:
            return idw
        # Strict non-banned fallback: search wider neighbors on compatible KDTree before trunk bone fallback.
        fb = {}
        for _co, b_vi, dist in nbrs:
            add_sparse_vert(fb, self.body_idx, self.body_val, b_vi, 1.0 / (dist + 1e-4), banned)
        if fb:
            return fb
        if self._fallback_col is not None and self._fallback_col not in banned:
            return {self._fallback_col: 1.0}
        for _co, b_vi, dist in nbrs[:k_keep]:
            add_sparse_vert(fb, self.body_idx, self.body_val, b_vi, 1.0 / (dist + 1e-4))
        return fb


def map_rigid_island_parts(g_world, g_tris, cloth_mask, g_part, rigid_islands):
    """Assign each rigid island the anatomical part ID of its nearest bound cloth surface."""
    import numpy as np

    if not rigid_islands:
        return []
    c_idx = np.flatnonzero(cloth_mask)
    if len(c_idx) == 0:
        return [PART_TRUNK] * len(rigid_islands)
    c_pts = g_world[c_idx]
    c_parts = g_part[c_idx]
    out = []
    for comp in rigid_islands:
        if not comp:
            out.append(PART_TRUNK)
            continue
        cent = g_world[np.asarray(comp, dtype=np.int32)].mean(axis=0)
        d2 = np.sum((c_pts - cent[None, :]) ** 2, axis=1)
        k = min(3, len(c_idx))
        top = np.argpartition(d2, k - 1)[:k] if k < len(c_idx) else np.arange(len(c_idx))
        vals, counts = np.unique(c_parts[top], return_counts=True)
        out.append(int(vals[int(np.argmax(counts))]))
    return out
