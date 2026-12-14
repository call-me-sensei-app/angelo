# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Smooth multi-rail clumps (nu=5), HoYoverse-style multi-tip sculpted sheets, and 8-view turntable rendering.

Pure-Python geometry builders (``build_spline_3d_rails_nu``, ``build_sculpted_sheet_data``) require no ``bpy``
and are unit-tested for strict closed 2-manifold topology, outward normals, and non-degenerate UVs.
"""

import math

from . import hair_sculpt_math as hmath, hair_sculpt_spec_fairing as fairing
from . import hair_sculpt_spec_prongs as prongs


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _smoothstep(t):
    t = _clamp(float(t), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def build_spline_3d_rails_nu(
    spine_pts,
    widths_m,
    *,
    cross_sections=5,
    twists_deg=None,
    face_axis=None,
    arch_ratio=0.16,
    ref_center=None,
    root_u_dir=None,
    root_blend_v=0.30,
    sample_us=None,
    smooth_pchip=False,
):
    """Build curvature-safe 3D rails with ``cross_sections`` in ``{3, 5}`` across lock width.

    With ``cross_sections=5``, wide sculpted hero clumps (45-75 px) receive a silky-smooth rounded
    parabolic pillow dome across width instead of a hard 2-face diamond center ridge.
    """
    from . import hair_sculpt_spec_spline3d as s3d

    nu = 5 if int(cross_sections) >= 5 else 3
    rails3 = s3d.build_spline_3d_rails(
        spine_pts, widths_m, twists_deg=twists_deg, arch_ratio=arch_ratio,
        ref_center=ref_center, root_u_dir=root_u_dir, root_blend_v=root_blend_v,
        sample_us=sample_us, smooth_pchip=smooth_pchip, face_axis=face_axis,
    )
    if nu == 3:
        return rails3
    left_3d, ctr_3d, right_3d = rails3
    mid_l, mid_r = [], []
    # For each ring, interpolate smooth parabolic arch between outer edges and raised center ridge!
    # At u = +-0.5, parabolic dome height = (1 - 0.5^2)^0.72 = 0.812 of full center arch height.
    for pl, pc, pr in zip(left_3d, ctr_3d, right_3d):
        base_mid = hmath.v_lerp(pl, pr, 0.5)
        arch_vec = hmath.v_sub(pc, base_mid)
        ml_base = hmath.v_lerp(pl, base_mid, 0.5)
        mr_base = hmath.v_lerp(base_mid, pr, 0.5)
        mid_l.append(hmath.v_add(ml_base, hmath.v_scale(arch_vec, 0.81)))
        mid_r.append(hmath.v_add(mr_base, hmath.v_scale(arch_vec, 0.81)))
    return [left_3d, mid_l, ctr_3d, mid_r, right_3d]


def _strand_frames(pts, ref_center):
    """Compute smooth outward-anchored normal/side frames along a 3D strand curve."""
    n = len(pts)
    rc = tuple(map(float, ref_center))
    outs, sides = [], []
    prev_out = None
    prev_side = None
    for i, p in enumerate(pts):
        p0 = pts[max(0, i - 1)]
        p1 = pts[min(n - 1, i + 1)]
        tang = hmath.v_sub(p1, p0)
        tang = hmath.v_norm(tang) if hmath.v_len(tang) > 1e-7 else (0.0, 0.0, -1.0)
        rad = hmath.v_sub(p, rc)
        rad = hmath.v_norm(rad) if hmath.v_len(rad) > 1e-5 else (0.0, -1.0, 0.0)
        rad_o = hmath.v_sub(rad, hmath.v_scale(tang, hmath.v_dot(rad, tang)))
        rlen = hmath.v_len(rad_o)
        if prev_out is None:
            if rlen > 1e-4:
                out_v = hmath.v_scale(rad_o, 1.0 / rlen)
            else:
                fb = (0.0, -1.0, 0.0) if abs(tang[1]) < 0.85 else (1.0, 0.0, 0.0)
                out_v = hmath.v_norm(hmath.v_sub(fb, hmath.v_scale(tang, hmath.v_dot(fb, tang))))
            side_v = hmath.v_norm(hmath.v_cross(tang, out_v))
        else:
            pt_o = hmath.v_sub(prev_out, hmath.v_scale(tang, hmath.v_dot(prev_out, tang)))
            pt_o = hmath.v_norm(pt_o) if hmath.v_len(pt_o) > 1e-5 else prev_out
            if rlen > 0.18:
                ru = hmath.v_scale(rad_o, 1.0 / rlen)
                if hmath.v_dot(pt_o, ru) > 0.25:
                    pt_o = hmath.v_norm(hmath.v_lerp(pt_o, ru, 0.40))
            out_v = pt_o
            side_v = hmath.v_norm(hmath.v_cross(tang, out_v))
            if hmath.v_dot(side_v, prev_side) < 0.0:
                side_v = hmath.v_scale(side_v, -1.0)
                out_v = hmath.v_scale(out_v, -1.0)
        outs.append(out_v)
        sides.append(side_v)
        prev_out, prev_side = out_v, side_v
    return outs, sides


def build_sculpted_sheet_data(
    strand_curves,
    *,
    split_v=0.58,
    samples_v=16,
    subdiv_u=2,
    thickness_m=0.0036,
    root_thickness_m=0.0016,
    tip_thickness_m=0.0010,
    tip_density_bias=0.30,
    edge_wing_m=0.006,
    arch_ratio=0.10,
    strand_relief_m=0.0,
    ref_center=(0.0, 0.0, 0.11),
    include_strips=False,
    prong_profiles=None,
):
    """Build a closed 2-manifold HoYoverse-style continuous crown sheet splitting into K tapered 3D tips.

    Above ``split_v``, all ``K`` strands form one seamless sculpted surface with zero internal ridges.
    Below ``split_v``, each strand splits cleanly into an independent tapered 3D prong collapsing to a
    sharp razor tip vertex with airy breathing notches between tips.

    Set include_strips to retain paired surface indices through each tip for fairing.
    """
    from . import hair_sculpt_spec_spline3d as s3d

    k_strands = len(strand_curves)
    if k_strands < 2:
        raise ValueError('sculpted_sheet requires at least 2 ordered strands')
    nv = max(8, int(samples_v))
    sub = max(2, int(subdiv_u))
    split_r = max(2, min(nv - 3, int(round(_clamp(float(split_v), 0.25, 0.85) * (nv - 1)))))

    # 1. Resample all K strand spines and build continuous (K+1) boundary seam curves across the upper sheet.
    spines = [s3d.catmull_rom_3d(c, samples=nv, tip_bias=float(tip_density_bias)) for c in strand_curves]
    sp_outs, sp_sides = [], []
    for sp in spines:
        outs, sides = _strand_frames(sp, ref_center)
        sp_outs.append(outs)
        sp_sides.append(sides)

    # Outer left/right wings extend past first/last spine by edge_wing_m (or half neighbor spacing).
    seams = [[] for _ in range(k_strands + 1)]
    seam_outs = [[] for _ in range(k_strands + 1)]
    for r in range(nv):
        for s in range(1, k_strands):
            seams[s].append(hmath.v_lerp(spines[s - 1][r], spines[s][r], 0.5))
            seam_outs[s].append(hmath.v_norm(hmath.v_lerp(sp_outs[s - 1][r], sp_outs[s][r], 0.5)))
        # Left outer edge (extrapolated away from seam 1)
        dl = hmath.v_sub(spines[0][r], seams[1][r])
        dl_len = hmath.v_len(dl)
        wl = min(max(dl_len, 0.004), max(float(edge_wing_m), dl_len))
        seams[0].append(hmath.v_add(spines[0][r], hmath.v_scale(dl, wl / max(dl_len, 1e-5))))
        seam_outs[0].append(sp_outs[0][r])
        # Right outer edge (extrapolated away from seam K-1)
        dr = hmath.v_sub(spines[-1][r], seams[k_strands - 1][r])
        dr_len = hmath.v_len(dr)
        wr = min(max(dr_len, 0.004), max(float(edge_wing_m), dr_len))
        seams[k_strands].append(hmath.v_add(spines[-1][r], hmath.v_scale(dr, wr / max(dr_len, 1e-5))))
        seam_outs[k_strands].append(sp_outs[-1][r])

    def _row_thickness(r):
        tv = r / float(nv - 1)
        if tv < 0.25:
            u = _smoothstep(tv / 0.25)
            return float(root_thickness_m) * (1.0 - u) + float(thickness_m) * u
        if tv > 0.78:
            u = _smoothstep((tv - 0.78) / 0.22)
            return float(thickness_m) * (1.0 - u) + float(tip_thickness_m) * u
        return float(thickness_m)

    # 2. Sample upper continuous grid rows r = 0..split_r with (k_strands * sub + 1) columns.
    nu_tot = k_strands * sub + 1
    verts = []
    upper_f = [[0] * nu_tot for _ in range(split_r + 1)]
    upper_b = [[0] * nu_tot for _ in range(split_r + 1)]
    ring_groups = []

    def _add_v(pt):
        idx = len(verts)
        verts.append((float(pt[0]), float(pt[1]), float(pt[2])))
        return idx

    for r in range(split_r + 1):
        th_r = _row_thickness(r)
        tv = r / float(nv - 1)
        rel_env = _smoothstep(tv / 0.35) if float(strand_relief_m) > 1e-6 else 0.0
        row_ids = []
        for c in range(nu_tot):
            k = min(k_strands - 1, c // sub)
            loc_i = c - k * sub
            t_u = loc_i / float(sub)
            # Smooth quadratic interpolation [seam_L -> spine_k -> seam_R] so upper sheet hugs all spines!
            p_l, p_m, p_r = seams[k][r], spines[k][r], seams[k + 1][r]
            n_l, n_m, n_r = seam_outs[k][r], sp_outs[k][r], seam_outs[k + 1][r]
            if t_u <= 0.5:
                s = t_u * 2.0
                base = hmath.v_lerp(p_l, p_m, s)
                nrm = hmath.v_norm(hmath.v_lerp(n_l, n_m, s))
            else:
                s = (t_u - 0.5) * 2.0
                base = hmath.v_lerp(p_m, p_r, s)
                nrm = hmath.v_norm(hmath.v_lerp(n_m, n_r, s))
            # Soft rounded cross-section bulge + optional Genshin sculpted strand wave relief + tapered outer borders
            edge_fac = 0.55 if (c == 0 or c == nu_tot - 1) else 1.0
            sin_u = math.sin(math.pi * t_u)
            local_arch = sin_u * float(arch_ratio) * 0.5 * hmath.v_dist(p_l, p_r) * 0.25 + (sin_u ** 0.85) * float(strand_relief_m) * rel_env
            pf = hmath.v_add(base, hmath.v_scale(nrm, 0.5 * th_r * edge_fac + local_arch))
            pb = hmath.v_sub(base, hmath.v_scale(nrm, 0.5 * th_r * edge_fac))
            fi, bi = _add_v(pf), _add_v(pb)
            upper_f[r][c] = fi
            upper_b[r][c] = bi
            row_ids.extend((fi, bi))
        ring_groups.append((r / float(nv - 1), row_ids))

    # 3. Sample K independent tapered lower prongs for rows r = split_r+1 .. nv-2, plus razor tip at nv-1!
    prong_f = []  # [k][dr][loc_i] where dr=0 is row split_r (reuses upper_f!), dr=1.. is new verts
    prong_b = []
    prong_tip = []
    lower_row_buckets = {r: [] for r in range(split_r + 1, nv)}

    for k in range(k_strands):
        pf_k = [[upper_f[split_r][k * sub + i] for i in range(sub + 1)]]
        pb_k = [[upper_b[split_r][k * sub + i] for i in range(sub + 1)]]
        profile = prong_profiles[k] if prong_profiles is not None else None
        rows = prongs.edge_rows(spines[k], sp_sides[k], seams[k], seams[k + 1], split_r, profile)
        for r, tau, p_l, p_m, p_r in rows:
            th_r = _row_thickness(r)
            n_m = sp_outs[k][r]
            row_f, row_b = [], []
            for i in range(sub + 1):
                t_u = i / float(sub)
                base = hmath.v_lerp(p_l, p_m, t_u * 2.0) if t_u <= 0.5 else hmath.v_lerp(p_m, p_r, (t_u - 0.5) * 2.0)
                edge_fac = 0.45 if (i == 0 or i == sub) else 1.0
                sin_u = math.sin(math.pi * t_u)
                arch_h = sin_u * float(arch_ratio) * 0.5 * hmath.v_dist(p_l, p_r) + (sin_u ** 0.85) * float(strand_relief_m) * (1.0 - tau)
                fi = _add_v(hmath.v_add(base, hmath.v_scale(n_m, 0.5 * th_r * edge_fac + arch_h)))
                bi = _add_v(hmath.v_sub(base, hmath.v_scale(n_m, 0.5 * th_r * edge_fac)))
                row_f.append(fi)
                row_b.append(bi)
                lower_row_buckets[r].extend((fi, bi))
            pf_k.append(row_f)
            pb_k.append(row_b)
        tip_idx = _add_v(spines[k][nv - 1])
        lower_row_buckets[nv - 1].append(tip_idx)
        prong_f.append(pf_k)
        prong_b.append(pb_k)
        prong_tip.append(tip_idx)

    for r in range(split_r + 1, nv):
        if lower_row_buckets[r]:
            ring_groups.append((r / float(nv - 1), lower_row_buckets[r]))

    # 4. Assemble strictly closed 2-manifold faces with continuous strand-aligned (U, V) coordinates!
    faces, face_uvs = [], []

    def _add_face(idxs, uvs):
        faces.append(tuple(idxs))
        face_uvs.append(tuple(uvs))

    # Upper continuous front, back, left wall, right wall, and top root cap
    for r in range(split_r):
        v0, v1 = r / float(nv - 1), (r + 1) / float(nv - 1)
        for c in range(nu_tot - 1):
            u0, u1 = c / float(nu_tot - 1), (c + 1) / float(nu_tot - 1)
            # Front (outward normal): (r,c) -> (r+1,c) -> (r+1,c+1) -> (r,c+1)
            _add_face(
                (upper_f[r][c], upper_f[r + 1][c], upper_f[r + 1][c + 1], upper_f[r][c + 1]),
                ((u0, v0), (u0, v1), (u1, v1), (u1, v0)),
            )
            # Back (reversed winding): (r,c+1) -> (r+1,c+1) -> (r+1,c) -> (r,c)
            _add_face(
                (upper_b[r][c + 1], upper_b[r + 1][c + 1], upper_b[r + 1][c], upper_b[r][c]),
                ((u1, v0), (u1, v1), (u0, v1), (u0, v0)),
            )
        # Outer left & right side walls on upper sheet
        _add_face(
            (upper_b[r][0], upper_b[r + 1][0], upper_f[r + 1][0], upper_f[r][0]),
            ((0.0, v0), (0.0, v1), (0.02, v1), (0.02, v0)),
        )
        _add_face(
            (upper_f[r][-1], upper_f[r + 1][-1], upper_b[r + 1][-1], upper_b[r][-1]),
            ((0.98, v0), (0.98, v1), (1.0, v1), (1.0, v0)),
        )

    # Top root cap (r = 0)
    for c in range(nu_tot - 1):
        u0, u1 = c / float(nu_tot - 1), (c + 1) / float(nu_tot - 1)
        _add_face(
            (upper_b[0][c], upper_f[0][c], upper_f[0][c + 1], upper_b[0][c + 1]),
            ((u0, 0.0), (u0, 0.02), (u1, 0.02), (u1, 0.0)),
        )

    # Lower K prongs: front, back, left wall, right wall, and razor tip triangle fan!
    for k in range(k_strands):
        pf_k, pb_k, tip_i = prong_f[k], prong_b[k], prong_tip[k]
        u_base = (k * sub) / float(nu_tot - 1)
        u_step = 1.0 / float(nu_tot - 1)
        n_rows_p = len(pf_k)
        for dr in range(n_rows_p - 1):
            r_glob = split_r + dr
            v0, v1 = r_glob / float(nv - 1), (r_glob + 1) / float(nv - 1)
            for i in range(sub):
                u0, u1 = u_base + i * u_step, u_base + (i + 1) * u_step
                _add_face((pf_k[dr][i], pf_k[dr + 1][i], pf_k[dr + 1][i + 1], pf_k[dr][i + 1]), ((u0, v0), (u0, v1), (u1, v1), (u1, v0)))
                _add_face((pb_k[dr][i + 1], pb_k[dr + 1][i + 1], pb_k[dr + 1][i], pb_k[dr][i]), ((u1, v0), (u1, v1), (u0, v1), (u0, v0)))
            _add_face((pb_k[dr][0], pb_k[dr + 1][0], pf_k[dr + 1][0], pf_k[dr][0]), ((u_base, v0), (u_base, v1), (u_base + 0.01, v1), (u_base + 0.01, v0)))
            u_r = u_base + sub * u_step
            _add_face((pf_k[dr][sub], pf_k[dr + 1][sub], pb_k[dr + 1][sub], pb_k[dr][sub]), ((u_r - 0.01, v0), (u_r - 0.01, v1), (u_r, v1), (u_r, v0)))
        v_last, u_mid, last_f, last_b = (nv - 2) / float(nv - 1), u_base + 0.5 * sub * u_step, pf_k[-1], pb_k[-1]
        for i in range(sub):
            u0, u1 = u_base + i * u_step, u_base + (i + 1) * u_step
            _add_face((last_f[i], tip_i, last_f[i + 1]), ((u0, v_last), (u_mid, 1.0), (u1, v_last)))
            _add_face((last_b[i + 1], tip_i, last_b[i]), ((u1, v_last), (u_mid, 1.0), (u0, v_last)))
        _add_face((last_b[0], tip_i, last_f[0]), ((u_base, v_last), (u_mid, 1.0), (u_base + 0.01, v_last)))
        u_r = u_base + sub * u_step
        _add_face((last_f[sub], tip_i, last_b[sub]), ((u_r - 0.01, v_last), (u_mid, 1.0), (u_r, v_last)))

    # Orient consistently outward relative to ref_center using signed volume around centroid
    # (Quick check on first upper front quad normal vs outward radial)
    if len(verts) >= 4 and faces:
        f0 = faces[0]
        a, b, c = verts[f0[0]], verts[f0[1]], verts[f0[2]]
        n_f = hmath.v_cross(hmath.v_sub(b, a), hmath.v_sub(c, a))
        out_r = hmath.v_sub(a, ref_center)
        if hmath.v_dot(n_f, out_r) < 0.0:
            faces = [tuple(reversed(f)) for f in faces]
            face_uvs = [tuple(reversed(uv)) for uv in face_uvs]

    root_verts = sorted(set(upper_f[0] + upper_b[0]))
    return {
        'verts': verts, 'faces': faces, 'face_uvs': face_uvs,
        'root_vert_indices': root_verts, 'ring_groups': ring_groups,
        'tip_count': k_strands, 'split_r': split_r,
        'strips': fairing.sheet_strips(upper_f, upper_b, prong_f, prong_b, prong_tip) if include_strips else None,
    }


def build_sculpted_sheet_object(
    lid, lk, lay, cams, scene, img_w, img_h, anatomy_bvh, ref_center, head_frame, common_kw, *, include_strips=False,
):
    """Build a Blender MESH object for ``mode == 'sculpted_sheet'`` with anatomy clearance & smooth normals."""
    import bmesh
    import bpy
    from mathutils import Vector

    from . import hair_sculpt_collision as hcoll, hair_sculpt_depth_fit as dfit
    from .hair_sculpt_spec import LAYER_TAG, WALL_TAG

    strands = lk.get('strands') or []
    curves = [st['points_xyz'] for st in strands if st.get('points_xyz') and len(st['points_xyz']) >= 2]
    if len(curves) < 2:
        raise ValueError(f'sculpted_sheet {lid!r} requires at least 2 strands with points_xyz')

    data = build_sculpted_sheet_data(
        curves,
        split_v=float(lk.get('split_v', lay.get('split_v', 0.58))),
        samples_v=int(lk.get('samples_v', lay.get('samples_v', 15))),
        subdiv_u=int(lk.get('subdiv_u', lay.get('subdiv_u', 2))),
        thickness_m=float(lk.get('thickness_mm', lay.get('thickness_mm', 3.4))) * 0.001,
        root_thickness_m=float(lk.get('root_thickness_mm', lay.get('root_thickness_mm', 1.5))) * 0.001,
        tip_thickness_m=float(lk.get('tip_thickness_mm', lay.get('tip_thickness_mm', 0.9))) * 0.001,
        tip_density_bias=float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.30))),
        edge_wing_m=float(lk.get('edge_wing_mm', lay.get('edge_wing_mm', 7.0))) * 0.001,
        arch_ratio=float(lk.get('arch_ratio', lay.get('arch_ratio', 0.10))),
        strand_relief_m=float(lk.get('strand_relief_mm', lay.get('strand_relief_mm', 0.0))) * 0.001,
        ref_center=ref_center, include_strips=include_strips, prong_profiles=prongs.profiles(lk),
    )

    from .hair_sculpt_core import _track
    track = common_kw.get('track_id')
    mesh = _track(bpy.data.meshes.new(lid), track)
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        bverts = [bm.verts.new(co) for co in data['verts']]
        bm.verts.ensure_lookup_table()
        for f_ids, uvs in zip(data['faces'], data['face_uvs']):
            f = bm.faces.new(tuple(bverts[i] for i in f_ids))
            for lp, uv in zip(f.loops, uvs):
                lp[uv_layer].uv = uv
        hcoll.orient_bmesh_outward(bm)
        bm.normal_update()
        sharp_cos = math.cos(math.radians(66.0))
        for e in bm.edges:
            if len(e.link_faces) == 2:
                e.smooth = (e.link_faces[0].normal.dot(e.link_faces[1].normal) >= sharp_cos)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.shade_smooth()

    obj = _track(bpy.data.objects.new(lid, mesh), track)
    obj[WALL_TAG] = True
    obj[LAYER_TAG] = lay.get('name', '')
    obj['angelo_spec_sheet'] = True
    obj['angelo_sheet_strands'] = len(curves)
    obj['angelo_sheet_split'] = data['split_r'] / float(len(data['ring_groups']) - 1)
    obj['angelo_sheet_root_verts'] = data['root_vert_indices']

    # Project outer boundary curves onto primary camera for overlay diagnostics
    cam_a = cams[lk.get('view') or next(iter(cams))]
    traced_l = [dfit.world_to_camera_px(cam_a, scene, Vector(p), img_w, img_h) for p in curves[0]]
    traced_r = [dfit.world_to_camera_px(cam_a, scene, Vector(p), img_w, img_h) for p in curves[-1]]
    return obj, {'traced_left_px': traced_l, 'traced_right_px': traced_r,
                 'tip_count': data['tip_count'], 'strips': data['strips']}


def render_turntable_8view(
    scene, result, orig_mesh_objs, tmp_dir, out_path, *,
    render_fn, resize_fn, over_white_fn, save_fn, set_vis_fn, set_mat_fn, cell=256,
):
    """Render 2x8 full-360 turntable (000/045/090/135/180/225/270/315) in Cel+Outlined and Warm Clay."""
    import bpy
    import numpy as np
    from mathutils import Vector

    from . import hair_sculpt_spec_visuals as svis

    hf = result['head_frame']
    rc = Vector(hf['center'])
    dist = 0.65
    angles = (0, 45, 90, 135, 180, 225, 270, 315)
    cam_d = bpy.data.cameras.new('_Spec_TurnCam')
    cam_d.type = 'ORTHO'
    cam_d.ortho_scale = float(result.get('ref_ortho_scale', 0.330))
    cam_o = bpy.data.objects.new('_Spec_TurnCam', cam_d)
    scene.collection.objects.link(cam_o)
    all_h = [o for objs in result['built_by_layer'].values() for o in objs]
    acc_o = list(result.get('accessory_objs') or ())
    acc_m = [list(o.data.materials) for o in acc_o]
    outline_cfg = result.get('outline_cfg') or {'enabled': False, 'mode': 'none'}
    use_hull = outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both')
    use_id = outline_cfg.get('enabled') and outline_cfg.get('mode') in ('id_edge', 'both')

    def _pose(deg):
        rad = math.radians(deg)
        loc = rc + Vector((math.sin(rad) * dist, -math.cos(rad) * dist, 0.004))
        cam_o.location = loc
        cam_o.rotation_euler = ((rc + Vector((0.0, 0.0, 0.004))) - loc).to_track_quat('-Z', 'Y').to_euler()

    cel_row, clay_row = [], []
    try:
        set_vis_fn(orig_mesh_objs, True); set_vis_fn(all_h, True); set_vis_fn(acc_o, True)
        set_mat_fn(all_h, result['cel_mat'], outline_mat=result.get('outline_mat'))
        svis.set_outlines_enabled(all_h, use_hull)
        for deg in angles:
            _pose(deg)
            cel_row.append(resize_fn(over_white_fn(render_fn(scene, cam_o, tmp_dir / f'turn_cel_{deg:03d}.png')), cell, cell))

        svis.set_outlines_enabled(all_h, False)
        set_mat_fn(all_h + acc_o, result['clay_mat'])
        for deg in angles:
            _pose(deg)
            clay_row.append(resize_fn(over_white_fn(render_fn(scene, cam_o, tmp_dir / f'turn_clay_{deg:03d}.png')), cell, cell))

        if use_id:
            id_mats = []
            for o in orig_mesh_objs + acc_o: o.is_holdout = True
            for li, o in enumerate(all_h):
                m = bpy.data.materials.new(f'_TurnID_{li}'); m.use_nodes = True
                nt = m.node_tree; nt.nodes.clear(); em = nt.nodes.new('ShaderNodeEmission')
                import colorsys
                r, g, b = colorsys.hsv_to_rgb((li * 0.61803398875) % 1.0, 0.65, 0.85)
                em.inputs['Color'].default_value = (r, g, b, 1.0)
                nt.links.new(em.outputs['Emission'], nt.nodes.new('ShaderNodeOutputMaterial').inputs['Surface'])
                from . import material_display_sync
                material_display_sync.sync(m, material_display_sync.CREATED)
                set_mat_fn([o], m); id_mats.append(m)
            for idx, deg in enumerate(angles):
                _pose(deg)
                idp = resize_fn(render_fn(scene, cam_o, tmp_dir / f'turn_id_{deg:03d}.png'), cell, cell)
                cel_row[idx] = svis.composite_id_outlines(cel_row[idx], idp, color_rgb=outline_cfg['color_rgb'], strength=outline_cfg['id_edge_strength'], inner_ratio=outline_cfg.get('inner_edge_ratio', 0.58))
            for o in orig_mesh_objs + acc_o: o.is_holdout = False
            for m in id_mats: bpy.data.materials.remove(m, do_unlink=True)

        save_fn(np.vstack([np.hstack(cel_row), np.hstack(clay_row)]), out_path)
    finally:
        for o in orig_mesh_objs + acc_o: o.is_holdout = False
        for o, ms in zip(acc_o, acc_m):
            o.data.materials.clear()
            for m in ms: o.data.materials.append(m)
        set_vis_fn(orig_mesh_objs, True); set_vis_fn(all_h, True); set_vis_fn(acc_o, True)
        set_mat_fn(all_h, result['cel_mat'], outline_mat=result.get('outline_mat'))
        svis.set_outlines_enabled(all_h, False)
        bpy.data.objects.remove(cam_o, do_unlink=True)
