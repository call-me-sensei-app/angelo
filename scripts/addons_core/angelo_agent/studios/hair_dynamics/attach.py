# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Upstream-faithful Blender 5.3 scalp attachment, UV overlap guard & input groom conversion."""

import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from ...refusal_codes import RefusalError
from .math import detect_uv_overlap
from .spec import HAIR_ATTACH_UV_NAME, HAIR_CAPTURE_REST_MOD_NAME


def _surface_world_to_local_roots(curves_obj, surface_obj):
    """Return root positions of ``curves_obj`` in ``surface_obj`` local rest space."""
    cd = curves_obj.data
    n_curves = len(cd.curves)
    n_pts = len(cd.points)
    if n_curves == 0 or n_pts == 0:
        raise RefusalError(f"hair_dynamics_sim: groom '{curves_obj.name}' has no curves", code="VALIDATION")
    pos_buf = np.empty(n_pts * 3, dtype=np.float32)
    cd.attributes["position"].data.foreach_get("vector", pos_buf)
    pos_local = pos_buf.reshape(n_pts, 3).astype(np.float64)

    offsets = np.zeros(n_curves, dtype=np.int32)
    cur_off = 0
    for ci, curve in enumerate(cd.curves):
        offsets[ci] = cur_off
        cur_off += len(curve.points)
    roots_c = pos_local[offsets]

    # Convert groom local -> world -> surface local
    c_mw = np.array(curves_obj.matrix_world, dtype=np.float64)
    if abs(float(surface_obj.matrix_world.determinant())) < 1e-12:
        raise RefusalError(f"hair_dynamics_sim: surface '{surface_obj.name}' has singular transform", code="VALIDATION")
    s_inv = np.array(surface_obj.matrix_world.inverted(), dtype=np.float64)
    xform = s_inv @ c_mw
    roots_s = roots_c @ xform[:3, :3].T + xform[:3, 3][None, :]
    return roots_s, pos_local, offsets


def _tri_barycentric(loc, v0, v1, v2):
    e0 = v1 - v0
    e1 = v2 - v0
    e2 = loc - v0
    d00 = e0.dot(e0)
    d01 = e0.dot(e1)
    d11 = e1.dot(e1)
    d20 = e2.dot(e0)
    d21 = e2.dot(e1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) > 1e-12:
        v = (d11 * d20 - d01 * d21) / denom
        w = (d00 * d21 - d01 * d20) / denom
        u = 1.0 - v - w
        # Clamp mildly inside triangle to stay numerically well-conditioned
        u = max(0.0, min(1.0, u))
        v = max(0.0, min(1.0, v))
        w = max(0.0, min(1.0, w))
        s = u + v + w
        if s > 1e-9:
            return u / s, v / s, w / s
    return 1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0


def compute_barycentric_surface_uvs(surface_obj, uv_map_name, roots_local_to_surface):
    """Sample exact nearest-triangle UV, outward normal & snapped position on ``surface_obj`` rest mesh."""
    me = surface_obj.data
    if me is None or len(me.polygons) == 0:
        raise RefusalError(f"hair_dynamics_sim: surface '{surface_obj.name}' has no faces", code="VALIDATION")
    me.calc_loop_triangles()
    uv_layer = me.uv_layers.get(uv_map_name)
    if uv_layer is None:
        raise RefusalError(f"hair_dynamics_sim: surface '{surface_obj.name}' missing UV map {uv_map_name!r}", code="VALIDATION")
    uv_data = uv_layer.data
    verts = [v.co.copy() for v in me.vertices]
    tris = [tuple(lt.vertices) for lt in me.loop_triangles]
    bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)

    n = len(roots_local_to_surface)
    uvs = np.zeros((n, 2), dtype=np.float32)
    normals = np.zeros((n, 3), dtype=np.float32)
    snapped = np.zeros((n, 3), dtype=np.float32)
    for i, pt in enumerate(roots_local_to_surface):
        loc, nrm, ti, _dist = bvh.find_nearest(Vector((float(pt[0]), float(pt[1]), float(pt[2]))))
        if ti is None:
            normals[i] = (0.0, 0.0, 1.0)
            snapped[i] = pt
            continue
        lt = me.loop_triangles[ti]
        v0, v1, v2 = verts[lt.vertices[0]], verts[lt.vertices[1]], verts[lt.vertices[2]]
        u, v, w = _tri_barycentric(loc, v0, v1, v2)
        uv0 = uv_data[lt.loops[0]].uv
        uv1 = uv_data[lt.loops[1]].uv
        uv2 = uv_data[lt.loops[2]].uv
        uvs[i, 0] = u * uv0.x + v * uv1.x + w * uv2.x
        uvs[i, 1] = u * uv0.y + v * uv1.y + w * uv2.y
        if nrm.length > 1e-6:
            nrm = nrm.normalized()
            normals[i] = (nrm.x, nrm.y, nrm.z)
        else:
            normals[i] = (0.0, 0.0, 1.0)
        snapped[i] = (loc.x, loc.y, loc.z)
    return uvs, normals, snapped


def _build_non_overlapping_uv_layer(surface_obj, uv_name=HAIR_ATTACH_UV_NAME):
    """Create a guaranteed non-overlapping per-triangle packed UV atlas on ``surface_obj``."""
    me = surface_obj.data
    me.calc_loop_triangles()
    existing = me.uv_layers.get(uv_name)
    if existing is not None:
        me.uv_layers.remove(existing)
    uv_layer = me.uv_layers.new(name=uv_name, do_init=False)
    uv_data = uv_layer.data

    # Pack every polygon into its own disjoint grid cell in [0, 1]^2 (guaranteed zero UV overlap!).
    n_polys = len(me.polygons)
    grid = max(1, int(math.ceil(math.sqrt(float(max(1, n_polys))))))
    cell = 1.0 / float(grid)
    pad = cell * 0.08
    span = cell - 2.0 * pad
    for pi, poly in enumerate(me.polygons):
        gx = pi % grid
        gy = pi // grid
        ox = gx * cell + pad
        oy = gy * cell + pad
        loops = list(poly.loop_indices)
        k = len(loops)
        if k == 3:
            coords = ((ox, oy), (ox + span, oy), (ox, oy + span))
            for li, (u, v) in zip(loops, coords):
                uv_data[li].uv = (u, v)
        elif k == 4:
            coords = ((ox, oy), (ox + span, oy), (ox + span, oy + span), (ox, oy + span))
            for li, (u, v) in zip(loops, coords):
                uv_data[li].uv = (u, v)
        else:
            cx, cy = ox + 0.5 * span, oy + 0.5 * span
            rad = 0.48 * span
            for j, li in enumerate(loops):
                ang = (2.0 * math.pi * j) / float(max(1, k))
                uv_data[li].uv = (cx + rad * math.cos(ang), cy + rad * math.sin(ang))
    return uv_name


def ensure_non_overlapping_uv(surface_obj, roots_local_to_surface):
    """Return a UV map name on ``surface_obj`` verified free of overlap under ``roots_local_to_surface``.

    Reuses the active UV map when present and non-overlapping; otherwise builds ``Angelo_HairAttachUV``
    without altering the artist's active render UV map.
    Returns ``(uv_map_name, created_dedicated_uv, overlap_count)``.
    """
    me = surface_obj.data
    me.calc_loop_triangles()
    active_uv = me.uv_layers.active
    if active_uv is not None and active_uv.name != HAIR_ATTACH_UV_NAME:
        uv_name = active_uv.name
        sample_uvs, _nrms, _snapped = compute_barycentric_surface_uvs(surface_obj, uv_name, roots_local_to_surface)
        uv_data = active_uv.data
        tri_uvs = [
            (
                (float(uv_data[lt.loops[0]].uv.x), float(uv_data[lt.loops[0]].uv.y)),
                (float(uv_data[lt.loops[1]].uv.x), float(uv_data[lt.loops[1]].uv.y)),
                (float(uv_data[lt.loops[2]].uv.x), float(uv_data[lt.loops[2]].uv.y)),
            )
            for lt in me.loop_triangles
        ]
        # Check degenerate/out-of-range UVs as well as overlapping triangles
        uv_span = float(np.ptp(sample_uvs[:, 0]) + np.ptp(sample_uvs[:, 1])) if len(sample_uvs) > 1 else 1.0
        has_ov, ov_cnt, _checked = detect_uv_overlap(tri_uvs, [(float(u), float(v)) for u, v in sample_uvs])
        if not has_ov and uv_span > 1e-4:
            return uv_name, False, 0
        # Active UV has mirrored/overlapping islands under hair roots -> build dedicated non-overlapping UV map
        ded_name = _build_non_overlapping_uv_layer(surface_obj, HAIR_ATTACH_UV_NAME)
        return ded_name, True, int(ov_cnt)

    if me.uv_layers.get(HAIR_ATTACH_UV_NAME) is not None:
        return HAIR_ATTACH_UV_NAME, False, 0
    ded_name = _build_non_overlapping_uv_layer(surface_obj, HAIR_ATTACH_UV_NAME)
    return ded_name, True, 0


def resample_curves_if_needed(curves_obj, max_seg_m):
    """Ensure every guide curve segment is <= ``max_seg_m`` to guard against thin-finger edge misses.

    Preserves curve-domain attributes (``strand_color``, ``macro_lock_id``, ``growth_zone_id``,
    ``groom_group_id``, ``groom_guide``, ``groom_root_uv``) and interpolates ``radius``.
    """
    if max_seg_m is None or max_seg_m <= 1e-4:
        return False
    cd = curves_obj.data
    n_curves = len(cd.curves)
    n_pts = len(cd.points)
    if n_curves == 0 or n_pts == 0:
        return False
    pos_buf = np.empty(n_pts * 3, dtype=np.float32)
    cd.attributes["position"].data.foreach_get("vector", pos_buf)
    pos = pos_buf.reshape(n_pts, 3).astype(np.float64)

    rad_attr = cd.attributes.get("radius")
    if rad_attr is not None and len(rad_attr.data) == n_pts:
        rad = np.empty(n_pts, dtype=np.float32)
        rad_attr.data.foreach_get("value", rad)
    else:
        rad = np.full(n_pts, 0.0015, dtype=np.float32)

    # Measure current worst segment length across guides
    offsets = []
    cur = 0
    worst_seg = 0.0
    for c in cd.curves:
        ln = len(c.points)
        offsets.append((cur, ln))
        if ln >= 2:
            segs = np.linalg.norm(pos[cur + 1:cur + ln] - pos[cur:cur + ln - 1], axis=1)
            worst_seg = max(worst_seg, float(segs.max()))
        cur += ln
    if worst_seg <= float(max_seg_m) * 1.15:
        return False

    # Preserve CURVE-domain attributes before rebuilding point topology
    saved_curve_attrs = []
    for attr in cd.attributes:
        if attr.domain != "CURVE" or attr.name in {"curve_type", "surface_uv_coordinate", "surface_normal"}:
            continue
        dt = attr.data_type
        if dt == "INT":
            buf = np.empty(n_curves, dtype=np.int32)
            attr.data.foreach_get("value", buf)
            saved_curve_attrs.append((attr.name, dt, "value", buf))
        elif dt == "FLOAT":
            buf = np.empty(n_curves, dtype=np.float32)
            attr.data.foreach_get("value", buf)
            saved_curve_attrs.append((attr.name, dt, "value", buf))
        elif dt == "FLOAT2":
            buf = np.empty(n_curves * 2, dtype=np.float32)
            attr.data.foreach_get("vector", buf)
            saved_curve_attrs.append((attr.name, dt, "vector", buf))
        elif dt == "FLOAT_VECTOR":
            buf = np.empty(n_curves * 3, dtype=np.float32)
            attr.data.foreach_get("vector", buf)
            saved_curve_attrs.append((attr.name, dt, "vector", buf))
        elif dt == "FLOAT_COLOR":
            buf = np.empty(n_curves * 4, dtype=np.float32)
            attr.data.foreach_get("color", buf)
            saved_curve_attrs.append((attr.name, dt, "color", buf))

    new_counts = []
    new_pos = []
    new_rad = []
    for start, ln in offsets:
        p = pos[start:start + ln]
        r = rad[start:start + ln]
        if ln < 2:
            new_counts.append(ln)
            new_pos.append(p)
            new_rad.append(r)
            continue
        seg_l = np.linalg.norm(p[1:] - p[:-1], axis=1)
        arc = np.concatenate([[0.0], np.cumsum(seg_l)])
        total = float(arc[-1])
        target_n = max(ln, min(64, int(math.ceil(total / float(max_seg_m))) + 1))
        if target_n <= ln or total < 1e-6:
            new_counts.append(ln)
            new_pos.append(p)
            new_rad.append(r)
            continue
        t_dst = np.linspace(0.0, total, target_n)
        px = np.interp(t_dst, arc, p[:, 0])
        py = np.interp(t_dst, arc, p[:, 1])
        pz = np.interp(t_dst, arc, p[:, 2])
        pr = np.interp(t_dst, arc, r.astype(np.float64))
        new_counts.append(target_n)
        new_pos.append(np.column_stack([px, py, pz]))
        new_rad.append(pr.astype(np.float32))

    # Replace Curves datablock contents in-place
    new_cd = bpy.data.hair_curves.new(cd.name + "_Resamp")
    new_cd.add_curves(new_counts)
    all_p = np.vstack(new_pos).astype(np.float32)
    all_r = np.concatenate(new_rad).astype(np.float32)
    new_cd.attributes["position"].data.foreach_set("vector", all_p.ravel())
    ra = new_cd.attributes.get("radius") or new_cd.attributes.new("radius", "FLOAT", "POINT")
    ra.data.foreach_set("value", all_r)
    for aname, dt, prop, buf in saved_curve_attrs:
        a = new_cd.attributes.get(aname) or new_cd.attributes.new(aname, dt, "CURVE")
        a.data.foreach_set(prop, buf)
    new_cd.surface = cd.surface
    new_cd.surface_uv_map = cd.surface_uv_map
    for mat in cd.materials:
        new_cd.materials.append(mat)

    old_cd = cd
    old_name = old_cd.name
    curves_obj.data = new_cd
    bpy.data.hair_curves.remove(old_cd)
    new_cd.name = old_name
    return True


def _ensure_capture_rest_modifier(surface_obj, ng_capture_rest):
    """Place Blender's ``Capture Rest Geometry`` modifier at index 0 of ``surface_obj`` (before Armature)."""
    existing = next(
        (m for m in surface_obj.modifiers
         if m.type == "NODES" and m.node_group is not None
         and (m.node_group.name == HAIR_CAPTURE_REST_MOD_NAME
              or m.node_group.name.startswith(HAIR_CAPTURE_REST_MOD_NAME + ".")
              or m.name == HAIR_CAPTURE_REST_MOD_NAME)),
        None,
    )
    created = False
    if existing is None:
        existing = surface_obj.modifiers.new(HAIR_CAPTURE_REST_MOD_NAME, "NODES")
        existing.node_group = ng_capture_rest
        created = True
    # Move to top of stack so it captures undeformed rest geometry BEFORE Armature / Shape Keys!
    idx = list(surface_obj.modifiers).index(existing)
    if idx > 0:
        surface_obj.modifiers.move(idx, 0)
    surface_obj.add_rest_position_attribute = True
    return existing, created


def attach_curves_to_surface(curves_obj, surface_obj, ng_capture_rest, *, snap_roots=True, max_seg_m=None):
    """Attach ``curves_obj`` cleanly to ``surface_obj`` matching Blender 5.3's Hair Dynamics contract.

    - Ensures a non-overlapping UV map on ``surface_obj`` (never clobbering artist render UVs).
    - Parents ``curves_obj`` to ``surface_obj`` in ``surface_obj``'s local frame so rest positions align.
    - Writes exact barycentric ``surface_uv_coordinate`` (CURVE, FLOAT2) & ``surface_normal`` (CURVE, FLOAT_VECTOR).
    - Places ``Capture Rest Geometry`` at modifier index 0 of ``surface_obj`` and enables rest_position.
    """
    if max_seg_m is not None:
        resample_curves_if_needed(curves_obj, max_seg_m)

    roots_s, pos_local, offsets = _surface_world_to_local_roots(curves_obj, surface_obj)
    uv_name, created_uv, overlap_cnt = ensure_non_overlapping_uv(surface_obj, roots_s)
    uvs, normals, snapped_s = compute_barycentric_surface_uvs(surface_obj, uv_name, roots_s)

    # Transform all curve points into surface_obj's local frame and parent cleanly (identity relative matrix),
    # matching Blender's own ``object_curves_empty_hair_add_exec`` so Hair Dynamics space matches surface space!
    cd = curves_obj.data
    c_mw = np.array(curves_obj.matrix_world, dtype=np.float64)
    s_inv = np.array(surface_obj.matrix_world.inverted(), dtype=np.float64)
    xform = s_inv @ c_mw
    pts_in_surf = pos_local @ xform[:3, :3].T + xform[:3, 3][None, :]

    if snap_roots:
        n_curves = len(cd.curves)
        for ci in range(n_curves):
            start = int(offsets[ci])
            end = int(offsets[ci + 1]) if ci + 1 < n_curves else len(pts_in_surf)
            delta = snapped_s[ci].astype(np.float64) - pts_in_surf[start]
            # Only snap small alignment gaps (< 2 cm) so intentionally floating locks aren't teleported
            if float(np.linalg.norm(delta)) < 0.02:
                pts_in_surf[start:end] += delta[None, :]

    cd.attributes["position"].data.foreach_set("vector", pts_in_surf.astype(np.float32).ravel())
    curves_obj.parent = surface_obj
    curves_obj.parent_type = "OBJECT"
    curves_obj.matrix_parent_inverse.identity()
    curves_obj.location = (0.0, 0.0, 0.0)
    curves_obj.rotation_euler = (0.0, 0.0, 0.0)
    curves_obj.scale = (1.0, 1.0, 1.0)

    cd.surface = surface_obj
    cd.surface_uv_map = uv_name

    def _set_curve_attr(name, data_type, prop, arr):
        attr = cd.attributes.get(name)
        if attr is not None and (attr.domain != "CURVE" or attr.data_type != data_type):
            cd.attributes.remove(attr)
            attr = None
        if attr is None:
            attr = cd.attributes.new(name, data_type, "CURVE")
        attr.data.foreach_set(prop, arr)

    _set_curve_attr("surface_uv_coordinate", "FLOAT2", "vector", uvs.astype(np.float32).ravel())
    _set_curve_attr("surface_normal", "FLOAT_VECTOR", "vector", normals.astype(np.float32).ravel())

    _cap_mod, cap_created = _ensure_capture_rest_modifier(surface_obj, ng_capture_rest)
    return {
        "surface_object": surface_obj.name,
        "uv_map": uv_name,
        "created_dedicated_uv": bool(created_uv),
        "active_uv_overlaps_detected": int(overlap_cnt),
        "capture_rest_created": bool(cap_created),
        "attached_curves": len(cd.curves),
    }


def _looks_like_feather_curve(curve_obj):
    name_l = curve_obj.name.lower()
    if "feather" in name_l or str(curve_obj.get("angelo_groom_type", "")).upper() == "PROCEDURAL_FEATHERS":
        return True
    splines = getattr(curve_obj.data, "splines", ())
    if len(splines) >= 12:
        two_pt = sum(1 for sp in splines if (len(sp.bezier_points) if sp.type == "BEZIER" else len(sp.points)) == 2)
        if two_pt > len(splines) * 0.65:
            return True
    return False


def convert_source_to_curves(scene, source_obj):
    """Convert legacy ``CURVE`` groom or ``PARTICLE_SYSTEM`` hair mesh into a Blender 5.3 ``CURVES`` groom."""
    if source_obj is None:
        raise RefusalError("hair_dynamics_sim: groom_object not found", code="STALE_DEPENDENCY")
    if source_obj.type == "CURVES":
        return source_obj, {"converted": False, "source_type": "CURVES"}

    if source_obj.type == "CURVE":
        if _looks_like_feather_curve(source_obj):
            raise RefusalError(
                f"hair_dynamics_sim: '{source_obj.name}' appears to be a procedural feather groom (detached barbule "
                "splines without scalp roots); feather barbules are not supported by strand Hair Dynamics.",
                code="UNSUPPORTED",
            )
        counts, pts_all, rads_all = [], [], []
        bevel_r = max(0.0005, float(getattr(source_obj.data, "bevel_depth", 0.002) or 0.002))
        for sp in source_obj.data.splines:
            if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
                pts = [tuple(bp.co) for bp in sp.bezier_points]
                rads = [max(0.0002, float(bp.radius) * bevel_r) for bp in sp.bezier_points]
            elif len(sp.points) >= 2:
                pts = [tuple(pt.co[:3]) for pt in sp.points]
                rads = [max(0.0002, float(pt.radius) * bevel_r) for pt in sp.points]
            else:
                continue
            counts.append(len(pts))
            pts_all.extend(pts)
            rads_all.extend(rads)
        if not counts:
            raise RefusalError(f"hair_dynamics_sim: CURVE '{source_obj.name}' has no splines with >= 2 points", code="VALIDATION")
        cd = bpy.data.hair_curves.new(f"{source_obj.name[:48]}_HairCurves")
        cd.add_curves(counts)
        cd.attributes["position"].data.foreach_set("vector", np.asarray(pts_all, dtype=np.float32).ravel())
        ra = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
        ra.data.foreach_set("value", np.asarray(rads_all, dtype=np.float32))
        for mat in source_obj.data.materials:
            cd.materials.append(mat)
        new_obj = bpy.data.objects.new(f"{source_obj.name[:48]}_HairCurves", cd)
        new_obj.matrix_world = source_obj.matrix_world.copy()
        scene.collection.objects.link(new_obj)
        source_obj.hide_viewport = True
        source_obj.hide_render = True
        return new_obj, {"converted": True, "source_type": "CURVE", "source_object": source_obj.name}

    if source_obj.type == "MESH":
        ps = next((p for p in getattr(source_obj, "particle_systems", ()) if p.settings and p.settings.type == "HAIR"), None)
        if ps is None:
            raise RefusalError(
                f"hair_dynamics_sim: '{source_obj.name}' is a polygon/card MESH with no HAIR particle system. "
                "For stylized polygon or hair-card meshes, use hair_physics_rig (bone chains + SpringBones) instead.",
                code="UNSUPPORTED",
            )
        orig_child = ps.settings.child_type
        try:
            ps.settings.child_type = "NONE"
            ev_obj = source_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            ev_psys = next((p for p in ev_obj.particle_systems if p.name == ps.name), None)
            if ev_psys is None or len(ev_psys.particles) == 0:
                raise RefusalError(f"hair_dynamics_sim: particle hair on '{source_obj.name}' produced 0 guides", code="VALIDATION")
            counts, pts_all = [], []
            for p in ev_psys.particles:
                if len(p.hair_keys) >= 2:
                    counts.append(len(p.hair_keys))
                    pts_all.extend(tuple(hk.co) for hk in p.hair_keys)
        finally:
            ps.settings.child_type = orig_child
        if not counts:
            raise RefusalError(f"hair_dynamics_sim: particle hair on '{source_obj.name}' had no valid guide keys", code="VALIDATION")
        cd = bpy.data.hair_curves.new(f"{source_obj.name[:44]}_ParticleHair")
        cd.add_curves(counts)
        cd.attributes["position"].data.foreach_set("vector", np.asarray(pts_all, dtype=np.float32).ravel())
        ra = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
        ra.data.foreach_set("value", np.full(len(pts_all), 0.0016, dtype=np.float32))
        new_obj = bpy.data.objects.new(f"{source_obj.name[:44]}_ParticleHair", cd)
        new_obj.matrix_world = source_obj.matrix_world.copy()
        scene.collection.objects.link(new_obj)
        return new_obj, {"converted": True, "source_type": "PARTICLE_HAIR", "source_object": source_obj.name, "inferred_surface": source_obj.name}

    raise RefusalError(
        f"hair_dynamics_sim: unsupported groom object type {source_obj.type!r}; expected CURVES, CURVE, or Particle Hair MESH.",
        code="VALIDATION",
    )
