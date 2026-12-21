# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Outward-safe multi-collider BVH clearance, cranium framing, and crown dome normals for Stylized Hair."""

import math

import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .action_anime_helpers import ellipsoid_normal
from .refusal_codes import RefusalError


def orient_bmesh_outward(bm):
    """Ensure a closed or mostly-closed BMesh has outward-pointing face normals even when det > 0.

    Some imported or mirrored sub-meshes carry inverted face winding with a positive object scale
    determinant; area-weighted signed flux relative to centroid reliably detects inward shells.
    """
    if not bm.faces or not bm.verts:
        return False
    bm.normal_update()
    centroid = sum((v.co for v in bm.verts), Vector((0.0, 0.0, 0.0))) / float(len(bm.verts))
    flux = 0.0
    for f in bm.faces:
        area = f.calc_area()
        if area > 1e-12:
            flux += (f.calc_center_median() - centroid).dot(f.normal) * area
    if flux < -1e-9:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.normal_update()
        return True
    return False


def _ray_parity_inside(tree, p, axis):
    direction = Vector(axis).normalized()
    q = Vector(p)
    hits = 0
    for _ in range(32):
        loc, _n, _idx, _d = tree.ray_cast(q, direction)
        if loc is None:
            return (hits % 2) == 1
        hits += 1
        q = loc + direction * 1e-5
    return False


def _is_point_inside_bvh(tree, p):
    """3-ray odd-even parity containment test so small/concave colliders never deflect distant exterior points."""
    votes = 0
    for axis in ((0.835, 0.417, 0.361), (-0.594, 0.791, -0.168), (0.173, -0.340, 0.926)):
        if _ray_parity_inside(tree, p, axis):
            votes += 1
    return votes >= 2


class MultiColliderBVH:
    """Drop-in ``BVHTree`` wrapper over multiple outward-oriented colliders so overlapping meshes never mask each other."""

    def __init__(self, trees):
        self.trees = tuple(trees)

    def find_nearest(self, co, distance=1e30):
        best_hit = None
        best_signed = float('inf')
        p = Vector(co)
        for tree in self.trees:
            loc, norm, idx, dist = tree.find_nearest(p, distance)
            if loc is None:
                continue
            delta = p - loc
            out_n = norm.normalized() if norm.length > 1e-6 else (
                delta.normalized() if dist > 1e-8 else Vector((0.0, 0.0, 1.0))
            )
            proj = delta.dot(out_n)
            if proj < 0.0:
                if _is_point_inside_bvh(tree, p):
                    signed = -dist
                    if dist > 1e-8:
                        out_n = (-delta).normalized()
                else:
                    signed = dist
                    if dist > 1e-8:
                        out_n = delta.normalized()
            else:
                signed = dist
            if signed < best_signed:
                best_signed = signed
                best_hit = (loc, out_n, idx, dist)
        return best_hit if best_hit is not None else (None, None, None, None)

    def ray_cast(self, origin, direction, distance=1e30):
        best_hit = (None, None, None, None)
        best_d = float(distance)
        for tree in self.trees:
            loc, norm, idx, dist = tree.ray_cast(origin, direction, best_d)
            if loc is not None and dist < best_d:
                best_d = dist
                best_hit = (loc, norm, idx, dist)
        return best_hit


def build_combined_world_bvh(objects, depsgraph=None):
    """Build outward-oriented world-space ``BVHTree`` (or ``MultiColliderBVH``) across 1+ MESH objects."""
    valid = [o for o in objects if o is not None]
    if not valid:
        raise RefusalError('Scalp BVH requires at least one MESH object', code='VALIDATION')
    trees = []
    for obj in valid:
        if obj.type != 'MESH' or obj.data is None:
            raise RefusalError(
                f'Hair collision object {getattr(obj, "name", obj)!r} must be a MESH object',
                code='VALIDATION',
            )
        eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
        mesh = eval_obj.to_mesh() if depsgraph is not None else obj.data
        try:
            tmp = bmesh.new()
            try:
                tmp.from_mesh(mesh)
                mw = eval_obj.matrix_world
                from . import mesh_transform
                mesh_transform.bake(tmp, mw)
                orient_bmesh_outward(tmp)
                tmp.normal_update()
                trees.append(BVHTree.FromBMesh(tmp))
            finally:
                tmp.free()
        finally:
            if depsgraph is not None:
                eval_obj.to_mesh_clear()
    res = trees[0] if len(trees) == 1 else MultiColliderBVH(trees)
    from .hair_collision_native import get_cached_native_collider
    nat = get_cached_native_collider(valid, depsgraph=depsgraph)
    if nat is not None and isinstance(res, MultiColliderBVH):
        res._native_bvh = nat
    elif nat is not None:
        res = MultiColliderBVH(trees)
        res._native_bvh = nat
    return res


def trim_neck_coords(coords):
    """Trim a narrow lower neck column from a standalone head-with-neck mesh when framing the cranium.

    Returns ``coords`` unchanged for spheres, heads without necks, or already-cropped craniums.
    """
    if len(coords) < 24:
        return coords
    zs = [c.z for c in coords]
    xs = [c.x for c in coords]
    ys = [c.y for c in coords]
    z_min, z_max = min(zs), max(zs)
    h = z_max - z_min
    w_x = max(xs) - min(xs)
    w_y = max(ys) - min(ys)
    max_w = max(w_x, w_y, 1e-5)
    # Only suspect an attached neck when height clearly exceeds head width/depth.
    if h <= 1.18 * max_w:
        return coords

    n_bins = 16
    bin_w = []
    for b in range(n_bins):
        zlo = z_min + (b / float(n_bins)) * h
        zhi = z_min + ((b + 1) / float(n_bins)) * h
        pts = [c for c in coords if zlo <= c.z <= zhi]
        if len(pts) >= 3:
            bx = max(c.x for c in pts) - min(c.x for c in pts)
            by = max(c.y for c in pts) - min(c.y for c in pts)
            bin_w.append(max(bx, by))
        else:
            bin_w.append(0.0)

    upper_peak = max(bin_w[n_bins // 3:], default=0.0)
    if upper_peak <= 1e-5:
        return coords
    # Find the narrowest lower-half neck bin (< 58% of upper cranium width).
    lower_nonempty = [(b, bin_w[b]) for b in range(n_bins // 2) if bin_w[b] > 1e-5]
    if not lower_nonempty:
        return coords
    neck_b, neck_w = min(lower_nonempty, key=lambda pair: pair[1])
    if neck_w >= 0.58 * upper_peak:
        return coords
    # If the narrowest bin is the very bottom slice, require >= 2 narrow bottom bins so a pointed chin alone is untouched.
    if neck_b == 0 and sum(1 for b in range(min(4, n_bins // 2)) if 0.0 < bin_w[b] < 0.58 * upper_peak) < 2:
        return coords

    # Walk upward from the narrow neck waist until the jaw/head widens >= 62% of cranium peak.
    cut_bin = 0
    for b in range(neck_b + 1, n_bins):
        if bin_w[b] >= 0.62 * upper_peak:
            cut_bin = max(0, b - 1)
            break
    if cut_bin <= 0:
        return coords
    z_cut = z_min + (cut_bin / float(n_bins)) * h
    trimmed = [c for c in coords if c.z >= z_cut]
    return trimmed if len(trimmed) >= 12 else coords


def project_points_to_bvh(points, bvh, clearance_m=0.0025, ref_center=None, *, snap_to_surface=False):
    """Ensure every point clears ``bvh`` by at least ``clearance_m`` (or snaps onto ``bvh + clearance_m``)."""
    if bvh is None:
        return list(points)
    margin = max(0.0, float(clearance_m))
    rc = Vector(ref_center) if ref_center is not None else None
    out = []
    for raw in points:
        p = Vector((float(raw[0]), float(raw[1]), float(raw[2])))
        loc, norm, _idx, _dist = bvh.find_nearest(p)
        if loc is None:
            out.append((p.x, p.y, p.z))
            continue
        out_n = norm.normalized() if norm.length > 1e-6 else (
            (p - rc).normalized() if (rc is not None and (p - rc).length > 1e-6) else Vector((0.0, -1.0, 0.0))
        )
        if snap_to_surface:
            p = loc + out_n * margin
        else:
            signed = (p - loc).dot(out_n)
            if signed < margin:
                p = loc + out_n * (margin + 0.0002)
        out.append((float(p.x), float(p.y), float(p.z)))
    return out


def _smoothstep(edge0, edge1, x):
    span = edge1 - edge0
    if abs(span) < 1e-9:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / span))
    return t * t * (3.0 - 2.0 * t)


def enforce_mesh_bvh_clearance_ex(
    bm, bvh, clearance_m, ref_center=None, *, root_exempt_v=0.0, ring_groups=None,
):
    """Push clipped vertices/rings outside ``bvh`` with optional root-zone exemption & rigid-ring shifts.

    - ``root_exempt_v > 0`` fades clearance from 0 at ``v=0`` to full clearance at ``v=root_exempt_v``
      so lock roots can seat cleanly into a crown or lower layer without spiking upward.
    - ``ring_groups`` (list of ``(v_frac, [vert_indices])``) shifts each cross-section ring rigidly
      by its worst penetration vector, preserving ribbon smoothness around sharp ear edges.
    """
    if bvh is None or clearance_m <= 0.0:
        return
    if hasattr(bvh, "_native_bvh") and bvh._native_bvh is not None:
        from .hair_collision_native import try_native_bmesh_clearance
        if try_native_bmesh_clearance(bm, bvh._native_bvh, clearance_m, root_exempt_v=root_exempt_v, ring_groups=ring_groups):
            return
    margin = float(clearance_m) + 0.0004
    rc = Vector(ref_center) if ref_center is not None else None
    exempt = max(0.0, float(root_exempt_v))

    if ring_groups:
        bm.verts.ensure_lookup_table()
        n_v = len(bm.verts)
        orig_co = [v.co.copy() for v in bm.verts] if exempt > 1e-5 else None
        for _pass_idx in range(4):
            moved = False
            for vf, idxs in ring_groups:
                if exempt > 1e-5 and vf <= 1e-5:
                    continue
                best_pen, best_push = 0.0, None
                for vi in idxs:
                    if not (0 <= vi < n_v):
                        continue
                    v = bm.verts[vi]
                    loc, norm, _fidx, _dist = bvh.find_nearest(v.co)
                    if loc is None:
                        continue
                    out_n = norm.normalized() if norm.length > 1e-6 else ((v.co - rc).normalized() if (rc is not None and (v.co - rc).length > 1e-5) else Vector((0.0, -1.0, 0.0)))
                    signed = (v.co - loc).dot(out_n)
                    if signed < margin and (margin - signed) > best_pen:
                        best_pen = margin - signed
                        best_push = out_n * (best_pen + 0.0001)
                if best_push is not None:
                    moved = True
                    for vi in idxs:
                        if 0 <= vi < n_v:
                            bm.verts[vi].co += best_push
            if not moved:
                break
        if orig_co is not None:
            for vf, idxs in ring_groups:
                w = _smoothstep(0.0, exempt, vf)
                if w < 1.0 - 1e-5:
                    for vi in idxs:
                        if 0 <= vi < n_v:
                            bm.verts[vi].co = orig_co[vi].lerp(bm.verts[vi].co, w)
        return

    uv_layer = bm.loops.layers.uv.active if exempt > 1e-5 else None
    vert_v = {}
    orig_map = {}
    if uv_layer is not None:
        for f in bm.faces:
            for lp in f.loops:
                vert_v[lp.vert] = float(lp[uv_layer].uv.y)
        orig_map = {v: v.co.copy() for v in bm.verts}

    for pass_idx in range(6):
        moved = False
        for v in bm.verts:
            if exempt > 1e-5 and vert_v.get(v, 1.0) <= 1e-5:
                continue
            loc, norm, _idx, _dist = bvh.find_nearest(v.co)
            if loc is None:
                continue
            out_n = norm.normalized() if norm.length > 1e-6 else Vector((0.0, -1.0, 0.0))
            signed = (v.co - loc).dot(out_n)
            if signed < margin:
                moved = True
                if pass_idx < 3 and norm.length > 1e-6:
                    v.co = loc + out_n * margin
                elif rc is not None and (v.co - rc).length > 1e-5:
                    v.co = v.co + (v.co - rc).normalized() * max(margin - signed, margin * 0.5)
                else:
                    v.co = loc + out_n * margin
        if not moved:
            break
    if orig_map:
        for v, oco in orig_map.items():
            w = _smoothstep(0.0, exempt, vert_v.get(v, 1.0))
            if w < 1.0 - 1e-5:
                v.co = oco.lerp(v.co, w)


def apply_crown_dome_normals(mesh, ref_center, radii=(0.11, 0.12, 0.12), *, mix_factor=0.85, z_low=None, z_high=None):
    """Blend smooth ellipsoidal crown normals onto upper vertices of ``mesh`` (local space).

    Preserves crisp faceted/ribbon shading on lower tips (below ``z_low``) while unifying upper
    crown locks into a smooth anime hair dome without harsh per-lock seams.
    """
    mix = max(0.0, min(1.0, float(mix_factor)))
    if mix <= 1e-4 or not len(mesh.loops) or not len(mesh.vertices):
        return False
    rc = Vector(ref_center) if ref_center is not None else Vector((0.0, 0.0, 0.0))
    rad = tuple(max(float(r), 0.01) for r in radii)
    zs = [v.co.z for v in mesh.vertices]
    z_lo = float(z_low) if z_low is not None else (rc.z - 0.15 * rad[2])
    z_hi = float(z_high) if z_high is not None else (rc.z + 0.35 * rad[2])
    if z_hi <= z_lo + 1e-4:
        z_hi = max(zs)
        z_lo = min(zs)

    mesh.shade_smooth()
    n_loops = len(mesh.loops)
    if hasattr(mesh, 'corner_normals') and len(mesh.corner_normals) == n_loops:
        orig_list = [Vector(cn.vector) for cn in mesh.corner_normals]
    else:
        if hasattr(mesh, 'calc_normals_split'):
            mesh.calc_normals_split()
        orig_list = [Vector(lp.normal) for lp in mesh.loops]
    loop_poly_normal = [None] * n_loops
    for poly in mesh.polygons:
        pn = Vector(poly.normal)
        for li in poly.loop_indices:
            loop_poly_normal[li] = pn
    custom = []
    for lp_idx, lp in enumerate(mesh.loops):
        v = mesh.vertices[lp.vertex_index]
        w = mix * _smoothstep(z_lo, z_hi, v.co.z)
        orig = orig_list[lp_idx]
        if orig.length < 1e-6:
            orig = Vector(v.normal)
        orig_n = orig.normalized() if orig.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        pn = loop_poly_normal[lp_idx]
        if w <= 1e-4:
            custom.append(tuple(orig_n))
            continue
        en = ellipsoid_normal(v.co, rc, rad)
        # Hemisphere-safe blending: only apply outward crown dome normals on exterior-facing faces
        # so reverse/inner faces of closed hair walls never flip inside-out into dark back-faces!
        if pn is not None and pn.length > 1e-6 and pn.dot(en) <= 0.05:
            custom.append(tuple(orig_n))
            continue
        blended = orig_n.lerp(en, w)
        blended = blended.normalized() if blended.length > 1e-6 else en
        if pn is not None and pn.length > 1e-6 and blended.dot(pn) < 0.12:
            blended = orig_n
        custom.append(tuple(blended))
    if len(custom) == n_loops:
        mesh.normals_split_custom_set(custom)
        return True
    return False


def enforce_radial_layer_clearance(
    bm, prev_bvh, clearance_m, ref_center, *,
    root_exempt_v=0.12, ring_groups=None, max_buried_m=0.024, max_push_m=0.020,
):
    """Push outer-layer hair rings/verts cleanly outside lower hair layers without flattening lock thickness."""
    if prev_bvh is None or clearance_m <= 1e-6 or ref_center is None:
        return 0
    rc, margin, exempt = Vector(ref_center), float(clearance_m) + 0.00025, max(0.0, float(root_exempt_v))
    max_b, max_p = max(0.004, float(max_buried_m)), max(margin, float(max_push_m))
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    n_v = len(bm.verts)
    if n_v == 0:
        return 0

    def _axis_and_dir(co):
        orig = Vector((rc.x, rc.y, rc.z if co.z > rc.z else co.z))
        rv = co - orig
        return orig, rv

    def _needed_push(co):
        orig, rv = _axis_and_dir(co)
        r_dist = rv.length
        if r_dist < 1e-5:
            return 0.0
        r_dir, ray_len = rv / r_dist, max(0.55, r_dist + 0.25)
        loc, _n, _idx, _d = prev_bvh.ray_cast(orig + r_dir * ray_len, -r_dir, ray_len)
        if loc is None and co.z > rc.z:
            h_orig = Vector((rc.x, rc.y, co.z))
            h_rv = co - h_orig
            if h_rv.length > 1e-4:
                h_dir = h_rv / h_rv.length
                loc, _n, _idx, _d = prev_bvh.ray_cast(h_orig + h_dir * ray_len, -h_dir, ray_len)
                if loc is not None: orig, r_dir, r_dist = h_orig, h_dir, h_rv.length
        if loc is None: return 0.0
        hit_r = (loc - orig).dot(r_dir)
        return min(max_p, (hit_r + margin) - r_dist) if (hit_r - max_b <= r_dist < hit_r + margin) else 0.0

    moved_count = 0
    if ring_groups:
        n_r = len(ring_groups)
        for _it in range(3):
            raw = [max((_needed_push(bm.verts[vi].co) for vi in idxs if 0 <= vi < n_v), default=0.0) for _vf, idxs in ring_groups]
            if max(raw, default=0.0) <= 1e-5:
                break
            push = list(raw)
            for _ in range(2):
                nxt = list(push)
                for ri in range(1, n_r - 1):
                    nxt[ri] = max(raw[ri], 0.25 * push[ri - 1] + 0.50 * push[ri] + 0.25 * push[ri + 1])
                push = nxt
            step_moved = 0
            for ri, (vf, idxs) in enumerate(ring_groups):
                amt = push[ri] * (_smoothstep(0.0, exempt, vf) if exempt > 1e-5 else 1.0)
                if amt <= 1e-6:
                    continue
                valid = [bm.verts[vi] for vi in idxs if 0 <= vi < n_v]
                if not valid:
                    continue
                cent = sum((v.co for v in valid), Vector((0.0, 0.0, 0.0))) / float(len(valid))
                _orig, r_dir = _axis_and_dir(cent)
                if r_dir.length < 1e-5:
                    continue
                shift = r_dir.normalized() * amt
                for v in valid: v.co += shift
                step_moved += len(valid)
            moved_count += step_moved
            if step_moved == 0: break
        return moved_count

    uv_lay, v_frac = bm.loops.layers.uv.active, [1.0] * n_v
    if uv_lay is not None:
        for v in bm.verts:
            if v.link_loops: v_frac[v.index] = min(float(lp[uv_lay].uv.y) for lp in v.link_loops)
    for _it in range(3):
        raw_v = [_needed_push(v.co) for v in bm.verts]
        if max(raw_v, default=0.0) <= 1e-5: break
        push_v = list(raw_v)
        for _ in range(2):
            nxt = list(push_v)
            for v in bm.verts:
                nbrs = [e.other_vert(v).index for e in v.link_edges]
                if nbrs: nxt[v.index] = max(raw_v[v.index], 0.5 * push_v[v.index] + 0.5 * sum(push_v[ni] for ni in nbrs) / float(len(nbrs)))
            push_v = nxt
        step_moved = 0
        for v in bm.verts:
            amt = push_v[v.index] * (_smoothstep(0.0, exempt, v_frac[v.index]) if exempt > 1e-5 else 1.0)
            if amt > 1e-6:
                _orig, rv = _axis_and_dir(v.co)
                if rv.length > 1e-5:
                    v.co += rv.normalized() * amt; step_moved += 1
        moved_count += step_moved
        if step_moved == 0: break
    return moved_count


def world_bvh_from_object(obj):
    """Build a world-space ``BVHTree`` directly from a mesh object's current mesh data."""
    from . import mesh_transform
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        mesh_transform.bake(bm, obj.matrix_world)
        return BVHTree.FromBMesh(bm)
    finally:
        bm.free()
