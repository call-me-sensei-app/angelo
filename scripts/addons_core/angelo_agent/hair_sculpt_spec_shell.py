# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-view silhouette-fitted continuous sculpted hair shells for Angelo 2.4.0.

Builds watertight, Genshin-bar sculpted shells (L1 fitted scalp with exact hairline spikes,
L3 closed rear inner volume, L4 continuous curved bob shell) directly from calibrated N-view
(4/6/8-view) silhouette masks over the character's bare head — with zero holes, zero vertical
zebra gaps, zero anatomy hits, subtle vertical strand-fluting, and clean root->tip Hair flow UVs.
"""

import json
import math
from pathlib import Path

import numpy as np

from .hair_sculpt_spec import LAYER_TAG, WALL_META_PROP, WALL_TAG
from .hair_sculpt_spec_shell_math import clamp_elliptical_visual_hull_xy, flute_wave, mask_sdf_jfa_2d


def _load_mask_alpha(path, img_w, img_h):
    import bpy
    im = bpy.data.images.load(str(path), check_existing=False)
    w, h = im.size
    arr = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(arr)
    arr = arr.reshape((h, w, 4))[::-1].copy()
    bpy.data.images.remove(im)
    if h != img_h or w != img_w:
        arr = arr[np.clip(np.round(np.linspace(0, h - 1, img_h)).astype(int), 0, h - 1)][:, np.clip(np.round(np.linspace(0, w - 1, img_w)).astype(int), 0, w - 1)]
    return arr[:, :, 3] > 0.35


def _cam_ortho_pack(cam_obj, scene, img_w, img_h):
    from mathutils import Vector
    mw = cam_obj.matrix_world
    tr, br, bl, tl = [mw @ c for c in cam_obj.data.view_frame(scene=scene)]
    u_vec, v_vec = tr - tl, bl - tl
    return {
        'cam': cam_obj, 'tl': tl, 'u_vec': u_vec, 'v_vec': v_vec,
        'u_dir': u_vec.normalized(), 'v_dir': v_vec.normalized(),
        'm_per_px_x': u_vec.length / max(float(img_w), 1.0), 'm_per_px_y': v_vec.length / max(float(img_h), 1.0),
        'u_len2': max(u_vec.length_squared, 1e-12), 'v_len2': max(v_vec.length_squared, 1e-12),
        'fwd': (mw.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized(), 'ray_back': max(cam_obj.data.clip_start, 0.01) + 0.5,
        'img_w': int(img_w), 'img_h': int(img_h),
    }


def _proj_pt(pack, pt):
    d = pt - pack['tl']
    return (d.dot(pack['u_vec']) / pack['u_len2']) * pack['img_w'], (d.dot(pack['v_vec']) / pack['v_len2']) * pack['img_h']


def _is_occluded(pack, pt, anatomy_bvh, tol_m=0.0025):
    if anatomy_bvh is None:
        return False
    fwd = pack['fwd']
    depth = (pt - pack['tl']).dot(fwd) + pack['ray_back']
    loc, _n, _fi, hit_d = anatomy_bvh.ray_cast(pt - fwd * depth, fwd)
    return loc is not None and hit_d < (depth - tol_m)


def _sample_view_data(spec, base_dir, lname, cams, scene, img_w, img_h, explicit_masks=None):
    base = Path(base_dir)
    refs = spec.get('review_references') or spec.get('references') or {}
    m_map = explicit_masks or refs.get('isolated_masks', {}).get(lname, {})
    views = {}
    for v, rel in m_map.items():
        p = (base / rel).resolve() if (v in cams and rel) else None
        if p is None or not p.exists():
            continue
        m = _load_mask_alpha(p, img_w, img_h)
        sdf, nx, ny = mask_sdf_jfa_2d(m)
        views[v] = {'pack': _cam_ortho_pack(cams[v], scene, img_w, img_h), 'mask': m, 'sdf': sdf, 'nx': nx, 'ny': ny, 'empty': int(m.sum()) <= 10}
    return views


def _finish_shell_mesh(bm, name, lname, center, radii, anatomy_bvh, min_clear_m, scene, track_id, link_to_scene, is_scalp=False):
    import bpy
    from . import hair_sculpt_collision as hcoll, hair_sculpt_spec_geom as sgeom
    hcoll.orient_bmesh_outward(bm)
    if anatomy_bvh is not None:
        hcoll.enforce_mesh_bvh_clearance_ex(bm, anatomy_bvh, max(0.0014, min_clear_m), center, root_exempt_v=0.0)
        sgeom.resolve_face_overlaps(bm, anatomy_bvh, center, step_m=0.0012, max_passes=24)
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    if callable(track_id):
        track_id(mesh)
    bm.to_mesh(mesh)
    mesh.polygons.foreach_set('use_smooth', [True] * len(mesh.polygons))
    mesh.update()
    hcoll.apply_crown_dome_normals(mesh, center, radii, mix_factor=(0.92 if is_scalp else 0.88))
    obj = bpy.data.objects.new(name, mesh)
    if callable(track_id):
        track_id(obj)
    obj[WALL_TAG], obj[LAYER_TAG] = True, lname
    obj[WALL_META_PROP] = json.dumps({'layer': lname, 'is_scalp_cap': is_scalp, 'is_silhouette_shell': True})
    if link_to_scene:
        sgeom.ensure_collection(scene, lname).objects.link(obj)
    return obj


def _cranium_ray(head_bvh, center, radii, ray_r, dir_u):
    from mathutils import Vector

    rx, ry, rz = radii
    loc, _n, _fi, _d = head_bvh.ray_cast(center + dir_u * ray_r, -dir_u)
    if loc is None:
        loc, _n, _fi, _d = head_bvh.find_nearest(center + Vector((dir_u.x * rx, dir_u.y * ry, dir_u.z * rz)))
    if loc is None:
        loc = center + Vector((dir_u.x * rx, dir_u.y * ry, dir_u.z * rz))
    out_d = loc - center
    return loc, (out_d.normalized() if out_d.length > 1e-6 else dir_u)


def _clamp_anatomy(pt, center, anatomy_bvh, min_clear_m):
    if anatomy_bvh is None:
        return pt
    loc, nrm, _fi, dist = anatomy_bvh.find_nearest(pt)
    if loc is None:
        return pt
    inside = nrm is not None and (pt - loc).dot(nrm) < 0.0
    if inside or dist < min_clear_m:
        out_u = (pt - center).normalized() if (pt - center).length > 1e-5 else nrm
        n_u = nrm.normalized() if (nrm is not None and nrm.length > 1e-5) else out_u
        return loc + n_u * min_clear_m
    return pt


def build_silhouette_scalp_shell(
    head_obj, cfg, spec, base_dir, cams, scene, depsgraph, *, anatomy_bvh=None, track_id=None, link_to_scene=True,
):
    """Build L1 fitted scalp cap whose 360-deg hairline rim & thickness match calibrated N-view Sheet 2 masks."""
    import bmesh
    from mathutils import Vector
    from . import hair_sculpt_collision as hcoll, hair_sculpt_core as core

    frame = core.head_world_frame(head_obj, depsgraph)
    center, (rx, ry, rz) = Vector(frame['center']), frame['radii']
    head_bvh = hcoll.build_combined_world_bvh([head_obj], depsgraph)
    ray_r, lname = max(rx, ry, rz) * 2.5, cfg.get('layer', 'L1_Scalp')
    img_w, img_h = int(spec.get('img_w', 512)), int(spec.get('img_h', 512))
    views = _sample_view_data(spec, base_dir, lname, cams, scene, img_w, img_h, cfg.get('mask_views'))
    if not views:
        from . import hair_sculpt_spec_geom as sgeom
        return sgeom.build_fitted_scalp_cap(head_obj, cfg, scene, depsgraph, anatomy_bvh=anatomy_bvh, track_id=track_id, link_to_scene=link_to_scene)

    nu = max(24, int(cfg.get('segments_u', 44)))
    nv = max(10, int(cfg.get('rings_v', 13)))
    base_clear = float(cfg.get('clearance_mm', 2.4)) * 0.001
    max_cap_clear = float(cfg.get('max_clearance_mm', 14.0)) * 0.001
    thick_m = float(cfg.get('thickness_mm', 2.0)) * 0.001

    thetas_rim = []
    for iu in range(nu):
        phi = 2.0 * math.pi * iu / float(nu)
        cp, sp = math.cos(phi), math.sin(phi)
        last_in, started, out_streak = math.radians(46.0), False, 0
        for deg in range(16, 152, 1):
            th = math.radians(float(deg))
            loc, out_d = _cranium_ray(head_bvh, center, (rx, ry, rz), ray_r, Vector((math.sin(th) * cp, math.sin(th) * sp, math.cos(th))))
            pt = loc + out_d * base_clear
            # Use the camera most directly facing this meridian (prevents 180 back from clipping 090 behind-ear spike!)
            best_dot, best_in, best_sd = 0.0, False, 0.0
            for vd in views.values():
                if vd['empty']:
                    continue
                dot_f = out_d.dot(vd['pack']['fwd'])
                if dot_f >= best_dot or _is_occluded(vd['pack'], pt, anatomy_bvh, tol_m=0.003):
                    continue
                px, py = _proj_pt(vd['pack'], pt)
                ix, iy = max(0, min(img_w - 1, int(round(px)))), max(0, min(img_h - 1, int(round(py))))
                best_dot, best_in, best_sd = dot_f, bool(vd['mask'][iy, ix]), float(vd['sdf'][iy, ix])
            if best_dot < -0.15 and (best_in or best_sd <= 0.8):
                last_in, started, out_streak = th, True, 0
            elif started:
                out_streak += 1
                if out_streak >= 3:
                    break
        thetas_rim.append(last_in)
    sm_rim = [0.80 * thetas_rim[i] + 0.10 * (thetas_rim[(i - 1) % nu] + thetas_rim[(i + 1) % nu]) for i in range(nu)]

    top_loc, top_out = _cranium_ray(head_bvh, center, (rx, ry, rz), ray_r, Vector((0.0, 0.0, 1.0)))
    base_locs, base_outs = [], []
    for iv in range(1, nv):
        vf = iv / float(nv - 1)
        rl, ro = [], []
        for iu in range(nu):
            phi, th = 2.0 * math.pi * iu / float(nu), vf * sm_rim[iu]
            loc, out_d = _cranium_ray(head_bvh, center, (rx, ry, rz), ray_r, Vector((math.sin(th) * math.cos(phi), math.sin(th) * math.sin(phi), math.cos(th))))
            rl.append(loc); ro.append(out_d)
        base_locs.append(rl); base_outs.append(ro)

    clear_grid = np.full((nv - 1, nu), base_clear, dtype=np.float32)
    top_clear = base_clear
    for _it in range(12):
        pt_top = top_loc + top_out * top_clear
        d_top = []
        for vd in views.values():
            if vd['empty']:
                continue
            px, py = _proj_pt(vd['pack'], pt_top)
            ix, iy = max(0, min(img_w - 1, int(round(px)))), max(0, min(img_h - 1, int(round(py))))
            col = np.where(vd['mask'][:, ix])[0]
            if len(col):
                d_top.append((iy - int(col[0])) * vd['pack']['m_per_px_y'])
        if d_top:
            top_clear = max(base_clear * 0.7, min(max_cap_clear, top_clear + 0.45 * float(np.median(d_top))))
        for r in range(nv - 1):
            for iu in range(nu):
                loc, out_d = base_locs[r][iu], base_outs[r][iu]
                pt = loc + out_d * float(clear_grid[r, iu])
                deltas = []
                for vd in views.values():
                    if vd['empty']:
                        continue
                    pk = vd['pack']
                    if abs(out_d.dot(pk['fwd'])) > 0.42 or _is_occluded(pk, pt, anatomy_bvh, tol_m=0.002):
                        continue
                    px, py = _proj_pt(pk, pt)
                    ix, iy = max(0, min(img_w - 1, int(round(px)))), max(0, min(img_h - 1, int(round(py))))
                    sd = float(vd['sdf'][iy, ix])
                    if sd > 0.4:
                        deltas.append(-sd * pk['m_per_px_x'])
                    elif sd < -0.5:
                        du_px, dv_px = out_d.dot(pk['u_dir']) / pk['m_per_px_x'], out_d.dot(pk['v_dir']) / pk['m_per_px_y']
                        dn = math.hypot(du_px, dv_px)
                        if dn > 1e-4:
                            du_px /= dn; dv_px /= dn
                            step_px = 0.0
                            while step_px < 36.0:
                                sx, sy = int(round(px + du_px * (step_px + 1.0))), int(round(py + dv_px * (step_px + 1.0)))
                                if sx < 0 or sx >= img_w or sy < 0 or sy >= img_h or not vd['mask'][sy, sx]:
                                    break
                                step_px += 1.0
                            deltas.append(step_px * pk['m_per_px_x'])
                if deltas:
                    clear_grid[r, iu] = max(base_clear * 0.65, min(max_cap_clear, float(clear_grid[r, iu]) + 0.45 * min(deltas)))
        nxt = clear_grid.copy()
        for r in range(nv - 1):
            r0, r1 = max(0, r - 1), min(nv - 2, r + 1)
            for iu in range(nu):
                nxt[r, iu] = 0.50 * clear_grid[r, iu] + 0.125 * (clear_grid[r, (iu - 1) % nu] + clear_grid[r, (iu + 1) % nu] + clear_grid[r0, iu] + clear_grid[r1, iu])
        clear_grid = nxt

    bm = bmesh.new()
    try:
        top_o = bm.verts.new(top_loc + top_out * top_clear)
        top_i = bm.verts.new(top_loc + top_out * max(0.0008, top_clear - thick_m))
        outer_rings = [[bm.verts.new(base_locs[r][iu] + base_outs[r][iu] * float(clear_grid[r, iu])) for iu in range(nu)] for r in range(nv - 1)]
        inner_rings = [[bm.verts.new(base_locs[r][iu] + base_outs[r][iu] * max(0.0008, float(clear_grid[r, iu]) - thick_m)) for iu in range(nu)] for r in range(nv - 1)]
        uv_layer = bm.loops.layers.uv.new('Hair flow')

        def _af(vs, uvs):
            f = bm.faces.new(vs)
            for lp, uv in zip(f.loops, uvs):
                lp[uv_layer].uv = uv

        v_step = 0.90 / float(nv)
        for iu in range(nu):
            nxt_u = (iu + 1) % nu
            u0, u1 = 0.04 + 0.92 * (iu / float(nu)), 0.04 + 0.92 * ((iu + 1) / float(nu))
            _af((top_o, outer_rings[0][iu], outer_rings[0][nxt_u]), [(0.5 * (u0 + u1), 0.02), (u0, 0.02 + v_step), (u1, 0.02 + v_step)])
            _af((top_i, inner_rings[0][nxt_u], inner_rings[0][iu]), [(0.5 * (u0 + u1), 0.02), (u1, 0.02 + v_step), (u0, 0.02 + v_step)])
        for r in range(len(outer_rings) - 1):
            v0, v1 = 0.02 + v_step * (r + 1), 0.02 + v_step * (r + 2)
            for iu in range(nu):
                nxt_u = (iu + 1) % nu
                u0, u1 = 0.04 + 0.92 * (iu / float(nu)), 0.04 + 0.92 * ((iu + 1) / float(nu))
                _af((outer_rings[r][iu], outer_rings[r + 1][iu], outer_rings[r + 1][nxt_u], outer_rings[r][nxt_u]), [(u0, v0), (u0, v1), (u1, v1), (u1, v0)])
                _af((inner_rings[r][nxt_u], inner_rings[r + 1][nxt_u], inner_rings[r + 1][iu], inner_rings[r][iu]), [(u1, v0), (u1, v1), (u0, v1), (u0, v0)])
        v_bot = 0.02 + v_step * nv
        for iu in range(nu):
            nxt_u = (iu + 1) % nu
            u0, u1 = 0.04 + 0.92 * (iu / float(nu)), 0.04 + 0.92 * ((iu + 1) / float(nu))
            _af((outer_rings[-1][iu], inner_rings[-1][iu], inner_rings[-1][nxt_u], outer_rings[-1][nxt_u]),
                [(u0, v_bot), (u0, min(0.98, v_bot + 0.03)), (u1, min(0.98, v_bot + 0.03)), (u1, v_bot)])
        return _finish_shell_mesh(bm, cfg.get('name', 'L1 | Fitted scalp'), lname, center, (rx, ry, rz), anatomy_bvh, base_clear * 0.65, scene, track_id, link_to_scene, is_scalp=True)
    finally:
        bm.free()


def build_silhouette_volume_shell(
    head_obj, lay, shell_cfg, spec, base_dir, cams, scene, depsgraph, *, anatomy_bvh=None, track_id=None, link_to_scene=True,
):
    """Build a watertight sculpted continuous hair volume shell (L3/L4) fitted to N-view Sheet 2 masks."""
    import bmesh
    from mathutils import Vector
    from . import hair_sculpt_core as core

    frame = core.head_world_frame(head_obj, depsgraph)
    center, (rx, ry, rz) = Vector(frame['center']), frame['radii']
    lname = lay['name']
    img_w, img_h = int(spec.get('img_w', 512)), int(spec.get('img_h', 512))
    views = _sample_view_data(spec, base_dir, lname, cams, scene, img_w, img_h, shell_cfg.get('mask_views'))
    if not views:
        return None

    nu = max(25, int(shell_cfg.get('segments_u', 39)) | 1)
    nv = max(10, int(shell_cfg.get('rings_v', 14)))
    mid = nu // 2
    thick_m = float(shell_cfg.get('thickness_mm', 4.0)) * 0.001
    min_clear_m = float(shell_cfg.get('min_clearance_mm', 1.4)) * 0.001
    flute_depth_m = float(shell_cfg.get('flute_depth_mm', 1.6)) * 0.001
    flute_count = float(shell_cfg.get('flute_count', 20.0))
    hem_scallop_m = float(shell_cfg.get('hem_scallop_mm', 1.5)) * 0.001
    part_groove_m = float(shell_cfg.get('part_groove_mm', 0.0)) * 0.001
    front_empty = ('000' in views and views['000']['empty'])

    z_tops, z_bots = [], []
    for vd in views.values():
        if vd['empty']:
            continue
        ys, pk = np.where(vd['mask'].any(axis=1))[0], vd['pack']
        z_tops.append(float((pk['tl'] + pk['v_vec'] * (int(ys[0]) / float(img_h))).z))
        z_bots.append(float((pk['tl'] + pk['v_vec'] * (int(ys[-1]) / float(img_h))).z))
    z_top = float(np.median(z_tops)) if z_tops else (center.z + rz + 0.015)
    z_bot = float(np.median(z_bots)) if z_bots else (center.z - rz * 0.9)

    phi_open = math.radians(float(shell_cfg.get('front_open_deg', 60.0 if front_empty else 32.0)))
    init_off = float(shell_cfg.get('init_offset_mm', 10.0 if front_empty else 22.0)) * 0.001
    r_ix, r_iy = rx + init_off, ry + init_off
    y_pf, y_pb = center.y - ry * (0.28 if front_empty else 0.72), center.y + ry * 0.18

    pts = [[Vector((0.0, 0.0, 0.0)) for _ in range(nu)] for _ in range(nv)]
    for iv in range(nv):
        vf = iv / float(nv - 1)
        z_iv = z_top - (z_top - z_bot) * (vf ** 1.12)
        dome_r = math.sin(min(0.5 * math.pi, vf * 1.65)) if vf <= 0.55 else max(0.75, 1.0 - 0.12 * ((vf - 0.55) / 0.45))
        for iu in range(nu):
            if iv == 0:
                kf = (iu if iu <= mid else (nu - 1 - iu)) / float(mid)
                pts[0][iu] = Vector((center.x, y_pf + (y_pb - y_pf) * kf, z_top - 0.010 * ((1.0 - kf) ** 2)))
            else:
                phi = phi_open + (2.0 * math.pi - 2.0 * phi_open) * (iu / float(nu - 1))
                pts[iv][iu] = Vector((center.x - math.sin(phi) * r_ix * dome_r, center.y - math.cos(phi) * r_iy * dome_r, z_iv))

    non_empty_vs = [v for v, vd in views.items() if not vd['empty']]
    for it in range(36):
        damp = 0.55 if it < 22 else 0.35
        new_pts = [[p.copy() for p in row] for row in pts]
        for iv in range(nv):
            for iu in range(nu):
                if iv == 0 and iu > mid:
                    continue
                p = pts[iv][iu]
                rad3 = (p - center).normalized() if (p - center).length > 1e-5 else Vector((0.0, 0.0, 1.0))
                is_hem, is_arch, is_seam = (iv == nv - 1), (iv > 0 and (iu <= 1 or iu >= nu - 2)), (iv == 0)

                # Combine carve forces cleanly across ALL unoccluded views (never let one view erase an orthogonal view!)
                carve, n_carve = Vector((0.0, 0.0, 0.0)), 0
                for vd in views.values():
                    pk = vd['pack']
                    if _is_occluded(pk, p, anatomy_bvh, tol_m=0.002):
                        continue
                    if vd['empty']:
                        if abs(p.x - center.x) > rx * 0.45:
                            carve += Vector((-(p.x - center.x) * 0.28, 0.0, 0.0))
                            n_carve += 1
                        continue
                    px, py = _proj_pt(pk, p)
                    ix, iy = max(0, min(img_w - 1, int(round(px)))), max(0, min(img_h - 1, int(round(py))))
                    if float(vd['sdf'][iy, ix]) > 0.35:
                        if abs(pk['fwd'].x) > 0.7 and p.y < center.y + 0.015 and not is_seam:
                            xs_back = np.where(vd['mask'][iy, :])[0]
                            u_back = pk['u_dir'].y
                            cand = xs_back[xs_back > ix] if u_back > 0 else xs_back[xs_back < ix]
                            tx = int(cand[0] if u_back > 0 else cand[-1]) if len(cand) else (int(vd['nx'][iy, ix]) if len(xs_back) else ix)
                            dw = pk['u_dir'] * ((tx - px) * pk['m_per_px_x']) if len(xs_back) else Vector((0.0, 0.006, 0.0))
                        else:
                            dw = pk['u_dir'] * ((float(vd['nx'][iy, ix]) - px) * pk['m_per_px_x']) + pk['v_dir'] * ((float(vd['ny'][iy, ix]) - py) * pk['m_per_px_y'])
                        if is_seam:
                            dw.x = 0.0
                        elif dw.dot(rad3) < 0.0 and anatomy_bvh is not None:
                            _al, _an, _af, a_dist = anatomy_bvh.find_nearest(p)
                            if a_dist is not None and a_dist < 0.014:
                                dw = dw - rad3 * dw.dot(rad3)
                        carve += dw
                        n_carve += 1
                if n_carve > 0:
                    p_cand = p + (carve / float(n_carve)) * damp
                else:
                    best_push = Vector((0.0, 0.0, 0.0))
                    dirs = [Vector((0.0, 0.0, 1.0))] if is_seam else ([rad3] + ([Vector((0.0, 0.0, -1.0))] if is_hem else []))
                    if is_arch:
                        dx_in = Vector((center.x - p.x, 0.0, 0.0))
                        dirs.extend(([dx_in.normalized()] if dx_in.length > 1e-4 else []) + [Vector((0.0, -1.0, 0.0))])
                    for d_vec in dirs:
                        allowed = []
                        for v in non_empty_vs:
                            vd, pk = views[v], views[v]['pack']
                            if _is_occluded(pk, p, anatomy_bvh, tol_m=0.002):
                                continue
                            du_px, dv_px = d_vec.dot(pk['u_dir']) / pk['m_per_px_x'], d_vec.dot(pk['v_dir']) / pk['m_per_px_y']
                            if math.hypot(du_px, dv_px) < (0.35 / pk['m_per_px_x']):
                                continue
                            px, py = _proj_pt(pk, p)
                            step_m = 0.0
                            while step_m < 0.032:
                                cand_m = step_m + 0.0015
                                sx, sy = int(round(px + du_px * cand_m)), int(round(py + dv_px * cand_m))
                                if sx < 0 or sx >= img_w or sy < 0 or sy >= img_h or not vd['mask'][sy, sx]:
                                    break
                                step_m = cand_m
                            allowed.append(step_m)
                        if allowed:
                            push_m = min(allowed) * damp * 0.75
                            if push_m > max(0.0004, best_push.length):
                                cand_pt = p + d_vec * push_m
                                if not any(vd['empty'] and abs(cand_pt.x - center.x) > rx * 0.45 and not _is_occluded(vd['pack'], cand_pt, anatomy_bvh, tol_m=0.002) for vd in views.values()):
                                    best_push = d_vec * push_m
                    p_cand = p + best_push
                new_pts[iv][iu] = p_cand
                if is_seam:
                    new_pts[0][nu - 1 - iu] = p_cand.copy()

        sm_pts = [[p.copy() for p in row] for row in new_pts]
        for iv in range(nv):
            for iu in range(nu):
                if iv == 0 and iu > mid:
                    continue
                if iv == 0:
                    q = new_pts[0][iu] * 0.72 + (new_pts[0][max(0, iu - 1)] + new_pts[0][min(mid, iu + 1)]) * 0.14
                    q.x = center.x
                    sm_pts[0][iu] = _clamp_anatomy(q, center, anatomy_bvh, min_clear_m)
                    sm_pts[0][iu].x = center.x
                    sm_pts[0][nu - 1 - iu] = sm_pts[0][iu].copy()
                else:
                    w_sm = 0.16 if (iv == nv - 1 or iu == 0 or iu == nu - 1) else 0.28
                    nbrs = [new_pts[iv - 1][iu]] + ([new_pts[iv + 1][iu]] if iv + 1 < nv else []) + ([new_pts[iv][iu - 1]] if iu > 0 else []) + ([new_pts[iv][iu + 1]] if iu + 1 < nu else [])
                    q = new_pts[iv][iu].lerp(sum(nbrs, Vector((0.0, 0.0, 0.0))) / float(len(nbrs)), w_sm)
                    sm_pts[iv][iu] = _clamp_anatomy(q, center, anatomy_bvh, min_clear_m)
        for iv in range(1, nv):
            cxy = clamp_elliptical_visual_hull_xy([(p.x, p.y) for p in sm_pts[iv]], (center.x, center.y))
            sm_pts[iv] = [_clamp_anatomy(Vector((float(cxy[iu, 0]), float(cxy[iu, 1]), sm_pts[iv][iu].z)), center, anatomy_bvh, min_clear_m) for iu in range(nu)]
        pts = sm_pts

    for iv in range(nv):
        vf = iv / float(nv - 1)
        f_env = math.sin(min(1.0, vf / 0.25) * 0.5 * math.pi) if vf < 0.25 else 1.0
        for iu in range(nu):
            if iv == 0 and iu > mid:
                continue
            p = pts[iv][iu]
            rel = p - center
            rad3 = rel.normalized() if rel.length > 1e-5 else Vector((0.0, 0.0, 1.0))
            phi, edge_f = math.atan2(-rel.x, -rel.y), min(1.0, min(iu, nu - 1 - iu) / 3.0)
            if part_groove_m > 1e-6 and iv <= 2:
                p = p - rad3 * (part_groove_m * (((2 - iv) / 2.0) ** 2))
            if flute_depth_m > 1e-6 and iv > 0:
                p = p + rad3 * (flute_depth_m * 0.5 * flute_wave(phi, flute_count) * f_env * edge_f)
            if hem_scallop_m > 1e-6 and iv >= nv - 3:
                p = p + Vector((0.0, 0.0, hem_scallop_m * flute_wave(phi, flute_count * 0.85, 1.2) * (((iv - (nv - 4)) / 3.0) ** 2) * edge_f))
            pts[iv][iu] = p
            if iv == 0:
                pts[0][nu - 1 - iu] = p.copy()

    bm = bmesh.new()
    try:
        out_v, in_v = [[None] * nu for _ in range(nv)], [[None] * nu for _ in range(nv)]
        for iv in range(nv):
            for iu in range(nu):
                if iv == 0 and iu > mid:
                    out_v[0][iu], in_v[0][iu] = out_v[0][nu - 1 - iu], in_v[0][nu - 1 - iu]
                    continue
                po = pts[iv][iu]
                rad3 = (po - center).normalized() if (po - center).length > 1e-5 else Vector((0.0, 0.0, 1.0))
                pi = _clamp_anatomy(po - rad3 * thick_m, center, anatomy_bvh, min_clear_m * 0.65)
                out_v[iv][iu], in_v[iv][iu] = bm.verts.new(po), bm.verts.new(pi)
        uv_layer = bm.loops.layers.uv.new('Hair flow')

        def _af(vs, uvs):
            uniq, u_uvs = [], []
            for vi, ui in zip(vs, uvs):
                if not uniq or vi != uniq[-1]:
                    uniq.append(vi); u_uvs.append(ui)
            if len(uniq) > 1 and uniq[0] == uniq[-1]:
                uniq.pop(); u_uvs.pop()
            if len(uniq) < 3 or len(set(uniq)) < 3:
                return
            f = bm.faces.new(uniq)
            for lp, uv in zip(f.loops, u_uvs):
                lp[uv_layer].uv = uv

        for iv in range(nv - 1):
            v0, v1 = 0.02 + 0.94 * (iv / float(nv - 1)), 0.02 + 0.94 * ((iv + 1) / float(nv - 1))
            for iu in range(nu - 1):
                u0, u1 = 0.02 + 0.96 * (iu / float(nu - 1)), 0.02 + 0.96 * ((iu + 1) / float(nu - 1))
                _af((out_v[iv][iu], out_v[iv + 1][iu], out_v[iv + 1][iu + 1], out_v[iv][iu + 1]), [(u0, v0), (u0, v1), (u1, v1), (u1, v0)])
                _af((in_v[iv][iu + 1], in_v[iv + 1][iu + 1], in_v[iv + 1][iu], in_v[iv][iu]), [(u1, v0), (u1, v1), (u0, v1), (u0, v0)])
        for iu in range(nu - 1):
            u0, u1 = 0.02 + 0.96 * (iu / float(nu - 1)), 0.02 + 0.96 * ((iu + 1) / float(nu - 1))
            _af((out_v[nv - 1][iu], in_v[nv - 1][iu], in_v[nv - 1][iu + 1], out_v[nv - 1][iu + 1]), [(u0, 0.96), (u0, 0.99), (u1, 0.99), (u1, 0.96)])
        for iv in range(nv - 1):
            v0, v1 = 0.02 + 0.94 * (iv / float(nv - 1)), 0.02 + 0.94 * ((iv + 1) / float(nv - 1))
            _af((in_v[iv][0], in_v[iv + 1][0], out_v[iv + 1][0], out_v[iv][0]), [(0.005, v0), (0.005, v1), (0.02, v1), (0.02, v0)])
            _af((out_v[iv][nu - 1], out_v[iv + 1][nu - 1], in_v[iv + 1][nu - 1], in_v[iv][nu - 1]), [(0.98, v0), (0.98, v1), (0.995, v1), (0.995, v0)])
        return _finish_shell_mesh(bm, shell_cfg.get('name', f'{lname} | Sculpted shell'), lname, center, (rx, ry, rz), anatomy_bvh, min_clear_m, scene, track_id, link_to_scene, is_scalp=False)
    finally:
        bm.free()
