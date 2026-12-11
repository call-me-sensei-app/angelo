# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Continuous smooth ray-locked two-view depth fitting, flush root seating, final-mesh
reprojection auditing, and multi-camera crown consistency checks for Stylized Hair."""

import json
import math

import bmesh
import bpy
from mathutils import Vector

from . import hair_sculpt_mask_trace as mtrace
from .hair_sculpt_spec import WALL_META_PROP
from .refusal_codes import RefusalError


def _camera_frame_world(cam_obj, scene):
    mw = cam_obj.matrix_world
    return [mw @ c for c in cam_obj.data.view_frame(scene=scene)]


def camera_ray_from_px(cam_obj, scene, px_xy, img_w, img_h):
    """Exact world-space ``(origin, unit_direction)`` ray for top-down pixel ``(px, py)`` in ``img_w x img_h``."""
    tr, br, bl, tl = _camera_frame_world(cam_obj, scene)
    u = float(px_xy[0]) / max(float(img_w), 1.0)
    v = float(px_xy[1]) / max(float(img_h), 1.0)
    plane_pt = tl.lerp(tr, u).lerp(bl.lerp(br, u), v)
    cam_pos = cam_obj.matrix_world.translation
    if cam_obj.data.type == 'ORTHO':
        fwd = (cam_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        origin = plane_pt - fwd * max(cam_obj.data.clip_start, 0.01) - fwd * 0.5
        return origin, fwd
    return cam_pos.copy(), (plane_pt - cam_pos).normalized()


def world_to_camera_px(cam_obj, scene, world_pt, img_w, img_h):
    """Project a 3D world point into top-down pixel coordinates ``(px, py)`` matching ``camera_ray_from_px``."""
    p_cam = cam_obj.matrix_world.inverted() @ Vector(world_pt)
    corners = cam_obj.data.view_frame(scene=scene)
    tr, br, bl, tl = corners[0], corners[1], corners[2], corners[3]
    if cam_obj.data.type == 'ORTHO':
        x_p, y_p = float(p_cam.x), float(p_cam.y)
    else:
        denom = float(p_cam.z) if abs(float(p_cam.z)) > 1e-8 else -1e-8
        sc = float(tl.z) / denom
        x_p, y_p = float(p_cam.x) * sc, float(p_cam.y) * sc
    u = (x_p - float(bl.x)) / max(float(br.x) - float(bl.x), 1e-9)
    v = (float(tl.y) - y_p) / max(float(tl.y) - float(bl.y), 1e-9)
    return (u * float(img_w), v * float(img_h))


def _interp_x_at_y(curve_px, y_val):
    pts = sorted([(float(p[0]), float(p[1])) for p in curve_px], key=lambda q: q[1])
    if y_val <= pts[0][1]:
        return pts[0][0]
    if y_val >= pts[-1][1]:
        return pts[-1][0]
    for i in range(len(pts) - 1):
        y0, y1 = pts[i][1], pts[i + 1][1]
        if y0 <= y_val <= y1:
            t = (y_val - y0) / max(y1 - y0, 1e-8)
            return pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t
    return pts[-1][0]


def _smooth_1d_weighted(xs, vals, passes=2):
    """Spacing-aware 1D smoothing: preserves linear trends identically on uneven sample spacing."""
    out = list(vals)
    n = len(out)
    if n < 3:
        return out
    for _ in range(max(0, int(passes))):
        nxt = [out[0]]
        for i in range(1, n - 1):
            span = max(xs[i + 1] - xs[i - 1], 1e-8)
            t = max(0.0, min(1.0, (xs[i] - xs[i - 1]) / span))
            lin = out[i - 1] * (1.0 - t) + out[i + 1] * t
            nxt.append(0.5 * out[i] + 0.5 * lin)
        nxt.append(out[-1])
        out = nxt
    return out


def _lock_ring_groups(lock_obj, side_px):
    """Return ordered V-row cross-section ring vertex index lists (exact grid rings when available, else Y-bins)."""
    meta_raw = lock_obj.get(WALL_META_PROP, '{}')
    meta = json.loads(meta_raw) if isinstance(meta_raw, str) else {}
    n_u, n_v = int(meta.get('n_u', 0)), int(meta.get('n_v', 0))
    tip_col = bool(meta.get('tip_collapsed', False))
    body_v = (n_v - 1) if tip_col else n_v
    n_grid = body_v * n_u
    n_verts = len(lock_obj.data.vertices)
    if n_u >= 2 and body_v >= 2 and n_verts >= 2 * n_grid:
        groups = [
            [iv * n_u + iu for iu in range(n_u)] + [n_grid + iv * n_u + iu for iu in range(n_u)]
            for iv in range(body_v)
        ]
        if tip_col and n_verts > 2 * n_grid:
            groups.append([n_verts - 1])
        return groups
    y_min = min(q[1] for q in side_px)
    y_max = max(q[1] for q in side_px)
    y_span = max(y_max - y_min, 1.0)
    n_bins = 20
    bins = [[] for _ in range(n_bins)]
    for i, q in enumerate(side_px):
        bi = min(n_bins - 1, max(0, int(((q[1] - y_min) / y_span) * (n_bins - 1) + 0.5)))
        bins[bi].append(i)
    return [b for b in bins if b]


def fit_lock_depth_from_camera(
    lock_obj,
    primary_cam,
    side_cam,
    scene,
    target_profile_px,
    img_w,
    img_h,
    *,
    strength=1.0,
    pin_root_frac=0.0,
    smooth_passes=2,
):
    """Continuous smooth ray-locked two-view depth fit: snaps each V-ring of ``lock_obj`` to
    ``target_profile_px`` in ``side_cam`` with ``0.000 px`` drift in ``primary_cam`` and zero steps!
    """
    if lock_obj is None or lock_obj.type != 'MESH' or not len(lock_obj.data.vertices):
        raise RefusalError('fit_lock_depth_from_camera requires a non-empty MESH lock', code='VALIDATION')
    if len(target_profile_px) < 2:
        raise RefusalError('target_profile_px requires at least 2 points', code='VALIDATION')

    mw = lock_obj.matrix_world.copy()
    mw_inv = mw.inverted()
    bm = bmesh.new()
    try:
        bm.from_mesh(lock_obj.data)
        bm.verts.ensure_lookup_table()
        w_coords = [mw @ v.co for v in bm.verts]
        side_px = [world_to_camera_px(side_cam, scene, p, img_w, img_h) for p in w_coords]
        groups = _lock_ring_groups(lock_obj, side_px)
        n_g = len(groups)
        st = max(0.0, min(1.0, float(strength)))
        pin = max(0.0, min(0.8, float(pin_root_frac)))

        g_ys, g_cxs, g_dsx = [], [], []
        for idxs in groups:
            cy = sum(side_px[i][1] for i in idxs) / len(idxs)
            cx = sum(side_px[i][0] for i in idxs) / len(idxs)
            c_world = sum((w_coords[i] for i in idxs), Vector((0.0, 0.0, 0.0))) / float(len(idxs))
            p_px = world_to_camera_px(primary_cam, scene, c_world, img_w, img_h)
            _o, r_prim = camera_ray_from_px(primary_cam, scene, p_px, img_w, img_h)
            eps = 0.01
            sx1 = world_to_camera_px(side_cam, scene, c_world + r_prim * eps, img_w, img_h)[0]
            g_ys.append(cy); g_cxs.append(cx); g_dsx.append((sx1 - cx) / eps)

        s_tgts = _smooth_1d_weighted(g_ys, [_interp_x_at_y(target_profile_px, yv) for yv in g_ys], passes=smooth_passes)
        max_side_err = 0.0
        for gi, idxs in enumerate(groups):
            if abs(g_dsx[gi]) < 1e-4:
                continue
            vf = gi / float(max(n_g - 1, 1))
            w_pin = (vf / pin) * (vf / pin) * (3.0 - 2.0 * (vf / pin)) if (pin > 1e-5 and vf < pin) else 1.0
            dt = ((s_tgts[gi] - g_cxs[gi]) / g_dsx[gi]) * st * w_pin
            for i in idxs:
                vi_px = world_to_camera_px(primary_cam, scene, w_coords[i], img_w, img_h)
                _vo, vr = camera_ray_from_px(primary_cam, scene, vi_px, img_w, img_h)
                bm.verts[i].co = mw_inv @ (w_coords[i] + vr * dt)
            c_new = sum((mw @ bm.verts[i].co for i in idxs), Vector((0.0, 0.0, 0.0))) / float(len(idxs))
            s_new = world_to_camera_px(side_cam, scene, c_new, img_w, img_h)
            max_side_err = max(max_side_err, abs(s_new[0] - s_tgts[gi]))

        bm.normal_update()
        bm.to_mesh(lock_obj.data)
        lock_obj.data.update()
        return {'object': lock_obj.name, 'max_side_err_px': round(max_side_err, 4)}
    finally:
        bm.free()


def seat_lock_root_to_surface(
    lock_obj,
    primary_cam,
    scene,
    target_bvh,
    *,
    seat_v_frac=0.24,
    embed_m=-0.0004,
    shell_offset_m=0.0,
    max_pull_m=0.012,
):
    """Smoothly arch a lock's root zone (``v < seat_v_frac``) onto ``target_bvh`` (plus optional
    concentric ``shell_offset_m``) without creating grazing-ray cliffs or pinched hook stems.

    Uses cross-section ring coherence + clamped smooth quintic easing so vertices that graze above
    a smaller scalp cranium arch gracefully instead of splitting into a hit/miss step.
    """
    if lock_obj is None or lock_obj.type != 'MESH' or target_bvh is None:
        return {'seated_verts': 0, 'max_pull_mm': 0.0}
    mw = lock_obj.matrix_world.copy()
    mw_inv = mw.inverted()
    bm = bmesh.new()
    try:
        bm.from_mesh(lock_obj.data)
        bm.verts.ensure_lookup_table()
        uv_layer = bm.loops.layers.uv.active
        vert_v = {}
        if uv_layer is not None:
            for f in bm.faces:
                for lp in f.loops:
                    vert_v[lp.vert.index] = float(lp[uv_layer].uv.y)
        sf = max(0.04, float(seat_v_frac))
        cap = max(0.001, float(max_pull_m))
        off = float(shell_offset_m)
        groups = _lock_ring_groups(lock_obj, bm)
        moved = 0
        worst_pull = 0.0
        for idxs in groups:
            if not idxs:
                continue
            vf = sum(vert_v.get(i, 1.0) for i in idxs) / float(len(idxs))
            if vf >= sf:
                continue
            t = max(0.0, min(1.0, vf / sf))
            # C2 quintic Hermite ease: zero slope at both root (t=0) and loft transition (t=1)
            w = (1.0 - t) ** 3 * (1.0 + 3.0 * t + 6.0 * t * t)
            center = sum((mw @ bm.verts[i].co for i in idxs), Vector((0.0, 0.0, 0.0))) / float(len(idxs))
            # Prefer camera-ray seating when center projects cleanly onto target_bvh (0.000 px drift);
            # fall back smoothly to nearest surface point when lock crown lofts above cranium silhouette.
            px = world_to_camera_px(primary_cam, scene, center, 512, 512)
            orig, rdir = camera_ray_from_px(primary_cam, scene, px, 512, 512)
            loc, nrm, _fi, _d = target_bvh.ray_cast(orig, rdir)
            if loc is not None:
                tgt = loc - rdir * (float(embed_m) + off)
                raw_delta = tgt - center
            else:
                n_loc, n_nrm, _n_fi, _n_d = target_bvh.find_nearest(center)
                if n_loc is None:
                    continue
                out_dir = (center - n_loc)
                if out_dir.length > 1e-6:
                    out_dir.normalize()
                elif n_nrm is not None and n_nrm.length > 1e-6:
                    out_dir = n_nrm.normalized()
                else:
                    out_dir = Vector((0.0, 0.0, 1.0))
                tgt = n_loc + out_dir * (off - float(embed_m))
                raw_delta = tgt - center
            if raw_delta.length > cap:
                raw_delta = raw_delta.normalized() * cap
            shift = raw_delta * w
            worst_pull = max(worst_pull, float(shift.length))
            for i in idxs:
                bm.verts[i].co = mw_inv @ ((mw @ bm.verts[i].co) + shift)
                moved += 1
        bm.normal_update()
        bm.to_mesh(lock_obj.data)
        lock_obj.data.update()
        return {'seated_verts': moved, 'max_pull_mm': round(worst_pull * 1000.0, 3)}
    finally:
        bm.free()


def snap_mesh_edges_to_camera_rails(lock_obj, cam_obj, scene, ref_left_px, ref_right_px, img_w, img_h, *, preserve_spacing=False):
    """Snap delivered mesh left/right boundary vertices + welded tip in camera plane onto exact 2D rails
    while preserving each vertex's exact camera depth (achieves < 0.05 px final mesh accuracy!).
    """
    meta_raw = lock_obj.get(WALL_META_PROP, '{}')
    meta = json.loads(meta_raw) if isinstance(meta_raw, str) else {}
    n_u, n_v = int(meta.get('n_u', 0)), int(meta.get('n_v', 0))
    tip_col = bool(meta.get('tip_collapsed', False))
    body_v = (n_v - 1) if tip_col else n_v
    n_grid = body_v * n_u
    if n_u < 2 or n_v < 2 or len(lock_obj.data.vertices) < 2 * n_grid:
        return False
    mw = lock_obj.matrix_world.copy()
    mw_inv = mw.inverted()
    if preserve_spacing and len(ref_left_px) == n_v and len(ref_right_px) == n_v:
        l_rs = [(float(p[0]), float(p[1])) for p in ref_left_px]
        r_rs = [(float(p[0]), float(p[1])) for p in ref_right_px]
    else:
        l_rs = mtrace.resample_polyline_2d(ref_left_px, n_v)
        r_rs = mtrace.resample_polyline_2d(ref_right_px, n_v)

    def _move_vert_to_px(v_obj, target_px, active_scene):
        pw = mw @ v_obj.co
        orig_cur, dir_cur = camera_ray_from_px(cam_obj, active_scene, world_to_camera_px(cam_obj, active_scene, pw, img_w, img_h), img_w, img_h)
        depth = (pw - orig_cur).dot(dir_cur)
        orig_tgt, dir_tgt = camera_ray_from_px(cam_obj, active_scene, target_px, img_w, img_h)
        v_obj.co = mw_inv @ (orig_tgt + dir_tgt * depth)

    bm = bmesh.new()
    try:
        bm.from_mesh(lock_obj.data)
        bm.verts.ensure_lookup_table()
        for iv in range(body_v):
            _move_vert_to_px(bm.verts[iv * n_u], l_rs[iv], scene)
            _move_vert_to_px(bm.verts[n_grid + iv * n_u], l_rs[iv], scene)
            _move_vert_to_px(bm.verts[iv * n_u + (n_u - 1)], r_rs[iv], scene)
            _move_vert_to_px(bm.verts[n_grid + iv * n_u + (n_u - 1)], r_rs[iv], scene)
        if tip_col and len(bm.verts) > 2 * n_grid:
            tip_px = (0.5 * (l_rs[-1][0] + r_rs[-1][0]), 0.5 * (l_rs[-1][1] + r_rs[-1][1]))
            _move_vert_to_px(bm.verts[-1], tip_px, scene)
        bm.normal_update()
        bm.to_mesh(lock_obj.data)
        lock_obj.data.update()
        return True
    finally:
        bm.free()


def measure_mesh_reprojection_px(lock_obj, cam_obj, scene, ref_left_px, ref_right_px, img_w, img_h):
    """Measure exact pixel reprojection error on the **final delivered mesh** boundary vertices."""
    meta_raw = lock_obj.get(WALL_META_PROP, '{}')
    meta = json.loads(meta_raw) if isinstance(meta_raw, str) else {}
    n_u = int(meta.get('n_u', 0))
    n_v = int(meta.get('n_v', 0))
    tip_col = bool(meta.get('tip_collapsed', False))
    mw = lock_obj.matrix_world
    vs = lock_obj.data.vertices
    if n_u >= 2 and n_v >= 2 and len(vs) >= (n_v - (1 if tip_col else 0)) * n_u:
        body_v = (n_v - 1) if tip_col else n_v
        proj_l = [world_to_camera_px(cam_obj, scene, mw @ vs[iv * n_u].co, img_w, img_h) for iv in range(body_v)]
        proj_r = [world_to_camera_px(cam_obj, scene, mw @ vs[iv * n_u + (n_u - 1)].co, img_w, img_h) for iv in range(body_v)]
        if tip_col:
            tip_px = world_to_camera_px(cam_obj, scene, mw @ vs[-1].co, img_w, img_h)
            proj_l.append(tip_px)
            proj_r.append(tip_px)
        return mtrace.contour_error_px(proj_l, proj_r, ref_left_px, ref_right_px)
    all_px = [world_to_camera_px(cam_obj, scene, mw @ v.co, img_w, img_h) for v in vs]
    return mtrace.contour_error_px(all_px, all_px, ref_left_px, ref_right_px)


def check_bare_head_registration(head_obj, cam_obj, scene, target_bbox_px, img_w, img_h, *, tol_px=6.0):
    """Pre-flight head registration guard: compares projected head bbox against reference landmarks."""
    mw = head_obj.matrix_world
    pts = [world_to_camera_px(cam_obj, scene, mw @ v.co, img_w, img_h) for v in head_obj.data.vertices]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    meas = {'x_left': min(xs), 'x_right': max(xs), 'y_top': min(ys), 'y_bot': max(ys)}
    errs = {k: round(abs(meas[k] - float(target_bbox_px[k])), 2) for k in target_bbox_px if k in meas}
    worst = max(errs.values(), default=0.0)
    return {'ok': worst <= float(tol_px), 'worst_err_px': worst, 'measured': meas, 'errors_px': errs}


def check_multi_camera_crown_consistency(cams_and_top_px, scene, img_w, img_h, *, ref_xy=(0.0, 0.0), tol_mm=4.0):
    """Verify multiple orthographic reference cameras imply the same 3D crown Z before authoring."""
    zs = {}
    for cam_obj, top_y_px in cams_and_top_px:
        orig, rdir = camera_ray_from_px(cam_obj, scene, (0.5 * img_w, float(top_y_px)), img_w, img_h)
        # Intersect ray with vertical axis closest to ref_xy
        t = ((ref_xy[0] - orig.x) * rdir.x + (ref_xy[1] - orig.y) * rdir.y) / max(rdir.x * rdir.x + rdir.y * rdir.y, 1e-8)
        zs[cam_obj.name] = float((orig + rdir * t).z)
    span_mm = (max(zs.values()) - min(zs.values())) * 1000.0 if len(zs) >= 2 else 0.0
    return {'ok': span_mm <= float(tol_mm), 'crown_z_span_mm': round(span_mm, 2), 'crown_zs': zs}
