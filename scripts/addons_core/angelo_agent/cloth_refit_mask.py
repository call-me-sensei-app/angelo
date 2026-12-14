# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Covered-body Mask modifier classification, Smooth-Mask boundary sampling, and mask writing.

Evaluates morphed body shape keys during ray-casting, protects multilingual rigs' head/hands/feet
via geometry-inferred bone descendants, and cleanly clears stale mask vertices whenever coverage shrinks.
"""

from .cloth_body_eval import eval_body_rest_world, find_body_armature
from .cloth_refit_align import infer_body_frame
from .cloth_refit_sim import compute_vertex_normals
from .cloth_refit_spec import mask_group_name, mask_modifier_name
from .cloth_refit_state import (
    check_invertible_matrix,
    check_mask_modifier_slot,
    effective_garment_local_coords,
    first_topology_modifier,
)


def active_mask_specs(obj):
    """Collect active vertex-group MASK modifiers on ``obj``: ``[(mod, vg_idx, invert, thr, smooth), ...]``."""
    specs = []
    for mod in getattr(obj, "modifiers", ()):
        if mod.type == "MASK" and mod.show_viewport and getattr(mod, "mode", "VERTEX_GROUP") == "VERTEX_GROUP":
            vg = obj.vertex_groups.get(mod.vertex_group) if mod.vertex_group else None
            if vg is not None:
                specs.append((
                    mod, vg.index, bool(mod.invert_vertex_group),
                    float(getattr(mod, "threshold", 0.0)), bool(getattr(mod, "use_smooth", False)),
                ))
    return specs


def mask_viewport_driver_fcurves(obj, mods):
    """Find driver F-Curves controlling ``show_viewport`` for any modifier in ``mods``."""
    import bpy

    anim = getattr(obj, "animation_data", None)
    if anim is None or not mods:
        return []
    wanted = set()
    for mod in mods:
        esc = bpy.utils.escape_identifier(mod.name)
        wanted.add('modifiers["%s"].show_viewport' % esc)
        wanted.add("modifiers['%s'].show_viewport" % esc)
        wanted.add('modifiers["%s"].show_viewport' % mod.name)
    return [fc for fc in anim.drivers if fc.data_path in wanted]


def _barycentric_vec(p, a, b, c):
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


def classify_masked_tris(mesh, tris, mask_specs):
    """Classify fully hidden triangles and Smooth-Mask straddling triangles."""
    hidden_tris = set()
    smooth_mask_tris = {}
    if not mask_specs or not tris:
        return hidden_tris, smooth_mask_tris

    n_v = len(mesh.vertices)
    for _mod, vgi, invert, thr, use_smooth in mask_specs:
        weights = [0.0] * n_v
        hidden_v = [False] * n_v
        for v in mesh.vertices:
            w = 0.0
            for g in v.groups:
                if g.group == vgi:
                    w = float(g.weight)
                    break
            weights[v.index] = w
            hidden_v[v.index] = (w > thr) if invert else (w <= thr)
        for ti, tri in enumerate(tris):
            if ti in hidden_tris:
                continue
            h0, h1, h2 = hidden_v[tri[0]], hidden_v[tri[1]], hidden_v[tri[2]]
            if not use_smooth:
                if h0 or h1 or h2:
                    hidden_tris.add(ti)
            else:
                if h0 and h1 and h2:
                    hidden_tris.add(ti)
                elif h0 or h1 or h2:
                    smooth_mask_tris.setdefault(ti, []).append(
                        (weights[tri[0]], weights[tri[1]], weights[tri[2]], invert, thr)
                    )
    return hidden_tris, smooth_mask_tris


def is_smooth_masked_hit(loc, tri_idx, body_verts, body_tris, smooth_mask_tris):
    """Return True iff interpolated Smooth-Mask weight at ``loc`` falls on the hidden side."""
    if not smooth_mask_tris or tri_idx not in smooth_mask_tris or not body_verts or not body_tris:
        return False
    t0, t1, t2 = body_tris[tri_idx]
    b0, b1, b2 = _barycentric_vec(loc, body_verts[t0], body_verts[t1], body_verts[t2])
    for w0, w1, w2, invert, thr in smooth_mask_tris[tri_idx]:
        w_hit = b0 * w0 + b1 * w1 + b2 * w2
        if (w_hit > thr) if invert else (w_hit <= thr):
            return True
    return False


def _protected_body_verts(body_obj, gh, b_world):
    """Collect exposed anatomical body vertices (head, face, hands, feet) using geometry-inferred roles + tokens."""
    protected = set()
    for gname in ("angelo_head", "angelo_face", "angelo_scalp"):
        vg = body_obj.vertex_groups.get(gname)
        if vg is not None:
            for v in body_obj.data.vertices:
                if any(g.group == vg.index and g.weight > 0.35 for g in v.groups):
                    protected.add(v.index)
    if gh >= 0.20:
        arm = find_body_armature(body_obj)
        prot_names = set()
        if arm is not None and arm.type == "ARMATURE":
            mw = arm.matrix_world
            bones_info, children = [], {}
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
            roles = infer_body_frame(b_world, bones_info).bone_roles if len(b_world) >= 4 else {}

            def _collect_desc(root_name, include_self=True):
                q = ([root_name] if include_self else list(children.get(root_name, ()))) if root_name else []
                while q:
                    cur = q.pop(0)
                    if cur not in prot_names:
                        prot_names.add(cur)
                        q.extend(children.get(cur, ()))

            _collect_desc(roles.get("head"), include_self=True)
            for limb_end in ("forearm_l", "forearm_r", "shin_l", "shin_r"):
                _collect_desc(roles.get(limb_end), include_self=False)

        prot_tokens = ("hand", "finger", "thumb", "index", "middle", "ring", "pinky", "palm", "wrist", "foot", "toe", "head")
        prot_groups = {
            vg.index for vg in body_obj.vertex_groups
            if vg.name in prot_names or any(tok in vg.name.lower() for tok in prot_tokens)
        }
        if prot_groups:
            for v in body_obj.data.vertices:
                if sum(g.weight for g in v.groups if g.group in prot_groups) > 0.40:
                    protected.add(v.index)
    return protected


def _inner_wall_ray_hit(g_bvh, origin, rdir, wn, max_dist):
    """Return True iff ray along ``rdir`` hits the garment's inner covering wall (not an exterior face)."""
    hit, hn, _hi, dist = g_bvh.ray_cast(origin, rdir, max_dist)
    if hit is None or dist > max_dist or hn.length < 1e-6:
        return False
    align = float(hn.normalized().dot(wn))
    if align > 0.15:
        return True
    if align < -0.15:
        hit2, hn2, _hi2, dist2 = g_bvh.ray_cast(hit + rdir * 0.0005, rdir, 0.015)
        if hit2 is not None and dist2 <= 0.015 and hn2.length > 1e-6 and float(hn2.normalized().dot(wn)) > 0.15:
            return True
    return False


def update_covered_body_mask(
    body_obj, garment_obj, *,
    mask_group=None, mask_modifier=None, extra_body_verts=None, verified_base_indices=True,
):
    """Non-destructively mark strictly covered body vertices in ``mask_group`` and ensure ``MASK`` modifier."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree

    eff_group = mask_group_name(garment_obj.name, mask_group)
    eff_mod = mask_modifier_name(mask_modifier, garment_name=garment_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    check_mask_modifier_slot(body_obj, eff_mod)

    g_mesh = garment_obj.data
    g_mesh.calc_loop_triangles()
    gmw = garment_obj.matrix_world
    g_local = effective_garment_local_coords(garment_obj)
    g_verts = [gmw @ Vector((float(p[0]), float(p[1]), float(p[2]))) for p in g_local]
    g_tris = [tuple(t.vertices) for t in g_mesh.loop_triangles]
    if not g_verts or not g_tris:
        return 0
    if float(gmw.to_3x3().determinant()) < 0.0:
        g_tris = [t[::-1] for t in g_tris]
    g_bvh = BVHTree.FromPolygons(g_verts, g_tris, all_triangles=True)

    edge_uses = {}
    for poly in g_mesh.polygons:
        vs = poly.vertices
        m = len(vs)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            k = (a, b) if a < b else (b, a)
            edge_uses[k] = edge_uses.get(k, 0) + 1
    border_pts = [g_verts[vi] for vi in {v for (a, b), c in edge_uses.items() if c == 1 for v in (a, b)}]
    border_kd = None
    if border_pts:
        border_kd = KDTree(len(border_pts))
        for i, pt in enumerate(border_pts):
            border_kd.insert(pt, i)
        border_kd.balance()

    gz_min = min(v.z for v in g_verts)
    gz_max = max(v.z for v in g_verts)
    gh = max(gz_max - gz_min, 1e-4)
    z_lo = gz_min + min(0.032, 0.08 * gh)
    z_hi = gz_max - min(0.028, 0.07 * gh)
    border_margin = min(0.028, 0.14 * gh)
    max_ray = min(0.080, max(0.045, 0.16 * gh))

    # Evaluate active body morph shape keys so morphed body skin is ray-cast accurately.
    b_world, _b_edges, b_tris, _b_src = eval_body_rest_world(body_obj)
    b_norms = compute_vertex_normals(b_world, b_tris)
    protected = _protected_body_verts(body_obj, gh, b_world)

    covered = set()
    strict_covered = set()
    tilt = 0.30
    n_bv = len(body_obj.data.vertices)
    for vi in range(min(n_bv, len(b_world))):
        if vi in protected:
            continue
        p = b_world[vi]
        if p[2] < z_lo or p[2] > z_hi:
            continue
        wco = Vector((float(p[0]), float(p[1]), float(p[2])))
        bdist = 1e6
        if border_kd is not None:
            _bco, _bi, bdist = border_kd.find(wco)
            if bdist < border_margin:
                continue
        nv = b_norms[vi]
        wn = Vector((float(nv[0]), float(nv[1]), float(nv[2])))
        if wn.length < 1e-6:
            wn = Vector((wco.x, wco.y, 0.0))
        if wn.length < 1e-6:
            continue
        wn.normalize()
        origin = wco - wn * 0.002
        hits = 1 if _inner_wall_ray_hit(g_bvh, origin, wn, wn, max_ray) else 0
        if hits > 0:
            ref = Vector((0.0, 0.0, 1.0)) if abs(wn.z) < 0.85 else Vector((1.0, 0.0, 0.0))
            t1 = wn.cross(ref).normalized()
            t2 = wn.cross(t1).normalized()
            for rdir in ((wn + t1 * tilt).normalized(), (wn - t1 * tilt).normalized(), (wn + t2 * tilt).normalized()):
                if _inner_wall_ray_hit(g_bvh, origin, rdir, wn, max_ray):
                    hits += 1
        if hits >= 2:
            covered.add(vi)
            if hits >= 3 and bdist >= border_margin * 1.35:
                strict_covered.add(vi)

    if covered and len(body_obj.data.edges) > 0:
        adj = {vi: [] for vi in covered}
        for e in body_obj.data.edges:
            a, b = int(e.vertices[0]), int(e.vertices[1])
            if a in adj:
                adj[a].append(b)
            if b in adj:
                adj[b].append(a)
        eroded = {vi for vi, nbs in adj.items() if nbs and all(nb in covered for nb in nbs)}
        covered = eroded if eroded else strict_covered

    if extra_body_verts and verified_base_indices and first_topology_modifier(body_obj) is None:
        for vi in extra_body_verts:
            idx = int(vi)
            if 0 <= idx < n_bv and idx not in protected:
                covered.add(idx)

    # Always clear stale weights from previous runs (including when coverage shrinks to zero!).
    existing_vg = body_obj.vertex_groups.get(eff_group)
    if existing_vg is not None and n_bv > 0:
        existing_vg.remove(list(range(n_bv)))
    if not covered:
        return 0
    vg = existing_vg or body_obj.vertex_groups.new(name=eff_group)
    vg.add(sorted(covered), 1.0, "REPLACE")
    mod = body_obj.modifiers.get(eff_mod)
    if mod is None:
        mod = body_obj.modifiers.new(eff_mod, "MASK")
    mod.vertex_group = eff_group
    mod.invert_vertex_group = True
    return len(covered)
