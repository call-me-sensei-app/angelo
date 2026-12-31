# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Layered anime eyes, sculpted 3D lashes, brows & mouth interior geometry builder.

All facial attachments project directly onto the target head's BVH surface with calibrated
millimeter offsets so there is ZERO skin clipping across all presets and slider settings.
"""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from .anime_char_common import build_local_bvh, read_landmarks
from .anime_char_shaders import build_flat_emissive_material, build_iris_material, build_sclera_material


def _project_face_with_normal(bvh, x, z, head_center, head_ry, offset_m):
    """Project (x, z) onto front (-Y) face surface, returning ``(pos, outward_normal)``."""
    y_start = head_center.y - head_ry * 2.5 - 0.10
    hit, norm, _idx, _dist = bvh.ray_cast(Vector((x, y_start, z)), Vector((0.0, 1.0, 0.0)), head_ry * 4.5 + 0.25)
    if hit is not None:
        out = (norm * 0.65 + Vector((0.0, -1.0, 0.0)) * 0.35).normalized()
        return hit + out * offset_m, out
    dx = (x - head_center.x) / max(head_ry, 1e-4)
    dz = (z - head_center.z) / max(head_ry, 1e-4)
    y_est = head_center.y - head_ry * math.sqrt(max(0.05, 1.0 - min(0.95, 0.65 * (dx * dx + dz * dz))))
    out = Vector((dx * 0.5, -1.0, dz * 0.3)).normalized()
    return Vector((x, y_est, z)) + out * offset_m, out


def _project_face(bvh, x, z, head_center, head_ry, offset_m):
    """Project (x, z) onto the front (-Y) face surface and push outward by ``offset_m``."""
    return _project_face_with_normal(bvh, x, z, head_center, head_ry, offset_m)[0]


def _eye_contour(u, shape):
    """Return ``(z_upper, z_lower)`` in [-1, 1] vertical units for u in [-1 (inner), +1 (outer)]."""
    base = math.sqrt(max(0.0, 1.0 - u * u))
    if shape == 'ROUND':
        return 1.08 * base, -0.98 * base
    if shape == 'CAT':
        return (0.96 * base + 0.26 * u + 0.08 * u * u), (-0.72 * base + 0.22 * u)
    if shape == 'STAR':
        return 1.05 * base + 0.05 * u, -0.92 * base + 0.04 * u
    if shape == 'DROOPY':
        return (0.94 * base - 0.22 * u), (-0.82 * base - 0.14 * u)
    peak = 0.10 * math.exp(-((u + 0.12) / 0.55) ** 2)
    return (0.96 * base + peak + 0.06 * u), (-0.76 * base + 0.08 * u)


def _add_ribbon(bm, bvh, head_c, head_ry, pts_xz, widths, depth_t, offset_m, uv_layer, mat_idx, vset):
    """Build a clean all-quad 3D sculpted ribbon strip projected onto the face surface."""
    n = len(pts_xz)
    if n < 2:
        return
    front_top, front_bot, back_top, back_bot = [], [], [], []
    for i, ((x, z), w) in enumerate(zip(pts_xz, widths)):
        if i == 0:
            dx, dz = pts_xz[1][0] - x, pts_xz[1][1] - z
        elif i == n - 1:
            dx, dz = x - pts_xz[i - 1][0], z - pts_xz[i - 1][1]
        else:
            dx, dz = pts_xz[i + 1][0] - pts_xz[i - 1][0], pts_xz[i + 1][1] - pts_xz[i - 1][1]
        seg_l = max(math.hypot(dx, dz), 1e-6)
        nx, nz = -dz / seg_l, dx / seg_l
        if nz < 0:
            nx, nz = -nx, -nz
        hw = 0.5 * w
        p_t, out_t = _project_face_with_normal(bvh, x + nx * hw, z + nz * hw, head_c, head_ry, offset_m)
        p_b, out_b = _project_face_with_normal(bvh, x - nx * hw, z - nz * hw, head_c, head_ry, offset_m)
        vt, vb = bm.verts.new(p_t), bm.verts.new(p_b)
        # Extrude back face along local inward surface normal so ribbons seat flush with zero air gap!
        vtb, vbb = bm.verts.new(p_t - out_t * depth_t), bm.verts.new(p_b - out_b * depth_t)
        vset.update((vt, vb, vtb, vbb))
        front_top.append(vt)
        front_bot.append(vb)
        back_top.append(vtb)
        back_bot.append(vbb)

    for i in range(n - 1):
        u0, u1 = i / (n - 1), (i + 1) / (n - 1)
        for q in (
            (front_bot[i], front_bot[i + 1], front_top[i + 1], front_top[i]),
            (front_top[i], front_top[i + 1], back_top[i + 1], back_top[i]),
            (back_bot[i + 1], back_bot[i], front_bot[i], front_bot[i + 1]),
            (back_top[i], back_top[i + 1], back_bot[i + 1], back_bot[i]),
        ):
            f = bm.faces.new(q)
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0))):
                lp[uv_layer].uv = uv
    for q in ((front_bot[0], front_top[0], back_top[0], back_bot[0]),
              (front_top[-1], front_bot[-1], back_bot[-1], back_top[-1])):
        f = bm.faces.new(q)
        f.material_index = mat_idx
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)


def _add_eye_pair(bm, bvh, lm, params, uv_layer, vgroups, *, skip_roles=()):
    """Build symmetric left/right curved sclera dishes, parallax iris discs, lashes, crease & brows."""
    skip = set(skip_roles or ())
    head_c = Vector(lm['head_center'])
    head_ry = float(lm.get('head_radii', [0.1, 0.11, 0.12])[1])
    scale = float(params['eye_scale'])
    eye_w, eye_h = float(lm['eye_size'][0]) * scale, float(lm['eye_size'][1]) * scale
    shape = params['eye_shape']
    brow_rad = math.radians(float(params['brow_angle_deg']))

    nu, nv = 12, 8
    for side in (1, -1):
        ec = Vector(lm['eye_l'] if side == 1 else lm['eye_r'])
        bc = Vector(lm['brow_l'] if side == 1 else lm['brow_r'])
        s_key = 'l' if side == 1 else 'r'

        # 1. Curved recessed Sclera dish (mat_idx = 0)
        sc_grid = []
        for j in range(nv + 1):
            v_f = j / nv
            row = []
            for i in range(nu + 1):
                u_n = -1.0 + 2.0 * (i / nu)
                zu, zl = _eye_contour(u_n, shape)
                px = ec.x + side * (0.5 * eye_w * u_n)
                pz = ec.z + 0.5 * eye_h * (zl + (zu - zl) * v_f)
                dome = max(0.0, 1.0 - 0.65 * (u_n * u_n + (2.0 * v_f - 1.0) ** 2))
                vt = bm.verts.new(_project_face(bvh, px, pz, head_c, head_ry, 0.0004 + 0.0005 * dome))
                vgroups[f'eye_{s_key}'].add(vt)
                row.append(vt)
            sc_grid.append(row)
        for j in range(nv):
            for i in range(nu):
                q = (sc_grid[j][i], sc_grid[j][i + 1], sc_grid[j + 1][i + 1], sc_grid[j + 1][i])
                if side == -1:
                    q = tuple(reversed(q))
                f = bm.faces.new(q)
                f.material_index = 0
                for lp, uv in zip(f.loops, (
                    (i / nu, j / nv), ((i + 1) / nu, j / nv),
                    ((i + 1) / nu, (j + 1) / nv), (i / nu, (j + 1) / nv),
                )):
                    lp[uv_layer].uv = uv

        # 2. Depth-offset parallax Anime Iris disc (mat_idx = 1) — tall, tucked & soulful
        iris_rx, iris_rz, iris_z_off = 0.30 * eye_w, 0.45 * eye_h, 0.065 * eye_h
        n_ir = 10
        ir_grid = []
        for j in range(n_ir + 1):
            vn = -1.0 + 2.0 * (j / n_ir)
            row = []
            for i in range(n_ir + 1):
                un = -1.0 + 2.0 * (i / n_ir)
                du = un * math.sqrt(max(0.0, 1.0 - 0.5 * vn * vn))
                dv = vn * math.sqrt(max(0.0, 1.0 - 0.5 * un * un))
                px = ec.x + side * (du * iris_rx)
                pz = ec.z + iris_z_off + dv * iris_rz
                u_eye = max(-0.95, min(0.95, (px - ec.x) * side / max(0.5 * eye_w, 1e-5)))
                zu, zl = _eye_contour(u_eye, shape)
                pz = max(ec.z + 0.5 * eye_h * zl + 0.0004, min(ec.z + 0.5 * eye_h * zu - 0.0004, pz))
                r2 = min(1.0, du * du + dv * dv)
                vt = bm.verts.new(_project_face(bvh, px, pz, head_c, head_ry, 0.0012 - 0.0002 * (1.0 - r2)))
                vgroups[f'iris_{s_key}'].add(vt)
                row.append(vt)
            ir_grid.append(row)
        for j in range(n_ir):
            for i in range(n_ir):
                q = (ir_grid[j][i], ir_grid[j][i + 1], ir_grid[j + 1][i + 1], ir_grid[j + 1][i])
                if side == -1:
                    q = tuple(reversed(q))
                f = bm.faces.new(q)
                f.material_index = 1
                for lp in f.loops:
                    co = lp.vert.co
                    # Unmirrored horizontal UV so catchlights align to ONE consistent light side on BOTH eyes!
                    uu = 0.5 + 0.5 * ((co.x - ec.x) / max(iris_rx, 1e-5))
                    vv = 0.5 + 0.5 * ((co.z - (ec.z + iris_z_off)) / max(iris_rz, 1e-5))
                    lp[uv_layer].uv = (max(0.0, min(1.0, uu)), max(0.0, min(1.0, vv)))

        # 3. Sculpted 3D Upper Eyelash Ribbon + Tapered Curved Outer Wing (mat_idx = 2, flush seated)
        if 'UPPER_LASH' not in skip:
            lash_pts, lash_ws = [], []
            for k in range(15):
                u_n = -1.00 + 2.18 * (k / 14.0)
                zu, _zl = _eye_contour(max(-0.99, min(0.99, u_n)), shape)
                wing_t = max(0.0, (u_n - 0.72) / 0.46)
                wing_lift = (0.28 if shape in ('CAT', 'ALMOND') else 0.14) * (wing_t ** 1.4)
                lash_pts.append((ec.x + side * (0.5 * eye_w * u_n), ec.z + 0.5 * eye_h * (zu + wing_lift) + 0.03 * eye_h))
                t_k = k / 14.0
                outer_boost = math.exp(-((t_k - 0.66) / 0.34) ** 2)
                tip_fade = math.sin(math.pi * max(0.04, min(0.96, t_k))) ** 0.75
                lash_ws.append(eye_h * (0.04 + 0.18 * tip_fade * (0.55 + 0.75 * outer_boost)))
            _add_ribbon(bm, bvh, head_c, head_ry, lash_pts, lash_ws, 0.0024, 0.0018, uv_layer, 2, vgroups[f'lashes_{s_key}'])

        # 4. Delicate Partial Lower Lash Accent (mat_idx = 2) + Soft Warm Eyelid Crease (mat_idx = 8)
        low_pts, low_ws, cr_pts, cr_ws = [], [], [], []
        for k in range(9):
            u_l = -0.10 + 1.06 * (k / 8.0)
            _zu, zl = _eye_contour(max(-0.98, min(0.98, u_l)), shape)
            low_pts.append((ec.x + side * (0.5 * eye_w * u_l), ec.z + 0.5 * eye_h * zl - 0.015 * eye_h))
            low_ws.append(eye_h * (0.012 + 0.020 * math.sin(math.pi * (k / 8.0))))
            u_c = -0.78 + 1.62 * (k / 8.0)
            zu_c, _ = _eye_contour(max(-0.98, min(0.98, u_c)), shape)
            cr_pts.append((ec.x + side * (0.5 * eye_w * u_c), ec.z + 0.5 * eye_h * zu_c + 0.21 * eye_h))
            cr_ws.append(eye_h * (0.011 + 0.012 * math.sin(math.pi * (k / 8.0))))
        if 'LOWER_LASH' not in skip:
            _add_ribbon(bm, bvh, head_c, head_ry, low_pts, low_ws, 0.0016, 0.0011, uv_layer, 2, vgroups[f'lashes_{s_key}'])
        if 'CREASE' not in skip:
            _add_ribbon(bm, bvh, head_c, head_ry, cr_pts, cr_ws, 0.0012, 0.0007, uv_layer, 8, vgroups[f'lashes_{s_key}'])

        # 5. Flush-Seated Stylized Eyebrow Ribbon (mat_idx = 3 — zero profile air gap!)
        if 'BROW' not in skip:
            br_pts, br_ws = [], []
            brow_len = eye_w * 1.12
            for k in range(11):
                s = -0.5 + (k / 10.0)
                dx_l = s * brow_len
                dz_l = 0.14 * eye_h * math.cos(math.pi * s) + dx_l * math.tan(brow_rad)
                br_pts.append((bc.x + side * dx_l, bc.z + dz_l))
                taper = math.sin(math.pi * max(0.06, min(0.94, k / 10.0))) * (1.15 - 0.45 * (k / 10.0))
                br_ws.append(eye_h * (0.04 + 0.10 * taper))
            _add_ribbon(bm, bvh, head_c, head_ry, br_pts, br_ws, 0.0015, 0.0008, uv_layer, 3, vgroups[f'brows_{s_key}'])


def _add_mouth_assembly(bm, bvh, lm, uv_layer, vgroups, include_interior, *, skip_roles=()):
    """Build stylized closed anime mouth line + recessed upper/lower teeth & tongue interior."""
    skip = set(skip_roles or ())
    head_c = Vector(lm['head_center'])
    radii = lm.get('head_radii', [0.1, 0.11, 0.12])
    head_rx, head_ry = float(radii[0]), float(radii[1])
    mc = Vector(lm['mouth_center'])
    # Delicate dark-warm-rose anime smile line (mat_idx = 6) + subtle lower-lip shadow tint (mat_idx = 7)
    mouth_w = head_rx * 0.31
    m_pts, m_ws, lip_pts, lip_ws = [], [], [], []
    for k in range(11):
        u = -1.0 + 2.0 * (k / 10.0)
        m_pts.append((mc.x + 0.5 * mouth_w * u, mc.z + 0.0022 * (u * u) - 0.0004 * math.cos(math.pi * u)))
        m_ws.append(0.00055 + 0.00055 * (math.cos(0.5 * math.pi * u) ** 0.8))
    if 'MOUTH' not in skip:
        _add_ribbon(bm, bvh, head_c, head_ry, m_pts, m_ws, 0.0012, 0.0007, uv_layer, 6, vgroups['mouth_interior'])

    for k in range(7):
        u = -1.0 + 2.0 * (k / 6.0)
        lip_pts.append((mc.x + 0.26 * mouth_w * u, mc.z - 0.0044 + 0.0008 * (u * u)))
        lip_ws.append(0.0008 + 0.0014 * math.cos(0.5 * math.pi * u))
    _add_ribbon(bm, bvh, head_c, head_ry, lip_pts, lip_ws, 0.0009, 0.00045, uv_layer, 7, vgroups['mouth_interior'])

    if not include_interior:
        return
    inner_y = mc.y + 0.011
    for z_off, h_strip in ((0.004, 0.0055), (-0.004, 0.0050)):
        w_t = mouth_w * 0.82
        rows = []
        for r in range(2):
            zz = mc.z + z_off + (0.5 if r == 1 else -0.5) * h_strip
            row = []
            for k in range(7):
                ang = (-1.0 + 2.0 * (k / 6.0)) * 0.65
                co = Vector((mc.x + 0.5 * w_t * math.sin(ang) / math.sin(0.65),
                             inner_y + 0.008 * (1.0 - math.cos(ang)), zz))
                vt = bm.verts.new(co)
                vgroups['mouth_interior'].add(vt)
                row.append(vt)
            rows.append(row)
        for k in range(6):
            f = bm.faces.new((rows[0][k], rows[0][k + 1], rows[1][k + 1], rows[1][k]))
            f.material_index = 4
            for lp in f.loops:
                lp[uv_layer].uv = (0.5, 0.5)

    t_w, t_d = mouth_w * 0.60, 0.014
    t_grid = []
    for j in range(4):
        vf = j / 3.0
        row = []
        for i in range(5):
            un = -1.0 + 2.0 * (i / 4.0)
            vt = bm.verts.new(Vector((mc.x + 0.5 * t_w * un, inner_y + 0.003 + t_d * vf,
                                      mc.z - 0.0035 + 0.002 * math.sin(math.pi * vf))))
            vgroups['mouth_interior'].add(vt)
            row.append(vt)
        t_grid.append(row)
    for j in range(3):
        for i in range(4):
            f = bm.faces.new((t_grid[j][i], t_grid[j][i + 1], t_grid[j + 1][i + 1], t_grid[j + 1][i]))
            f.material_index = 5
            for lp in f.loops:
                lp[uv_layer].uv = (i / 4.0, j / 3.0)


def create_anime_eye_kit(context, target_obj, params):
    """Build and attach the layered anime eye/brow/mouth kit parented cleanly to ``target_obj``."""
    lm = read_landmarks(target_obj)
    bvh = build_local_bvh(target_obj)
    prefix = params['name_prefix']
    mesh = context.track_id(bpy.data.meshes.new(prefix))

    vgroups = {
        'eye_l': set(), 'eye_r': set(), 'iris_l': set(), 'iris_r': set(),
        'lashes_l': set(), 'lashes_r': set(), 'brows_l': set(), 'brows_r': set(),
        'mouth_interior': set(),
    }
    has_param_curves = (
        str(params.get('face_curve_preset') or 'NONE').upper() != 'NONE'
        or bool(params.get('face_curves_mm'))
        or str(params.get('pupil_shape') or 'CIRCLE').upper() != 'CIRCLE'
    )
    skip_roles = ()
    extra_curve_mats = []
    extra_color_cache = {}
    if has_param_curves:
        from .studios.parametric_character.face_curves import add_art_traced_face_curves_to_bmesh, overridden_face_roles
        skip_roles = overridden_face_roles(params)

    def _custom_color_slot(role, rgba):
        key = tuple(round(float(c), 4) for c in rgba[:4])
        if key not in extra_color_cache:
            extra_color_cache[key] = 10 + len(extra_curve_mats)
            extra_curve_mats.append((f'{prefix}_Curve_{role}_{len(extra_curve_mats)}', list(key)))
        return extra_color_cache[key]

    bm = bmesh.new()
    curve_info = {'face_curves_built': 0, 'pupil_shape': str(params.get('pupil_shape') or 'CIRCLE'), 'pupil_accents': 0}
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        _add_eye_pair(bm, bvh, lm, params, uv_layer, vgroups, skip_roles=skip_roles)
        _add_mouth_assembly(bm, bvh, lm, uv_layer, vgroups, bool(params['include_mouth_interior']), skip_roles=skip_roles)
        if has_param_curves:
            curve_info = add_art_traced_face_curves_to_bmesh(
                bm, bvh, lm, params, uv_layer, vgroups,
                {
                    'UPPER_LASH': 2, 'LOWER_LASH': 2, 'CREASE': 8, 'BROW': 3,
                    'MOUTH': 6, 'NOSE_LINE': 8, 'BLUSH_ARC': 7, 'IRIS_RING': 1, 'PUPIL_STAR': 9, 'DEFAULT': 2,
                },
                custom_color_slot_fn=_custom_color_slot,
            )
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        vg_indices = {name: sorted(v.index for v in verts if v.is_valid) for name, verts in vgroups.items()}
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    mats = [
        build_sclera_material(context, f'{prefix}_Sclera', params['sclera_color']),
        build_iris_material(context, f'{prefix}_Iris', params),
        build_flat_emissive_material(context, f'{prefix}_Lashes', params['lash_color']),
        build_flat_emissive_material(context, f'{prefix}_Brows', params['brow_color']),
        build_flat_emissive_material(context, f'{prefix}_Teeth', [0.98, 0.96, 0.95, 1.0]),
        build_flat_emissive_material(context, f'{prefix}_Tongue', [0.85, 0.42, 0.46, 1.0]),
        build_flat_emissive_material(context, f'{prefix}_MouthLine', [0.54, 0.24, 0.26, 1.0]),
        build_flat_emissive_material(context, f'{prefix}_LipTint', [0.92, 0.66, 0.64, 1.0]),
        build_flat_emissive_material(context, f'{prefix}_Crease', [0.64, 0.44, 0.44, 1.0]),
        build_flat_emissive_material(context, f'{prefix}_PupilAccent', [1.0, 0.94, 0.72, 1.0]),
    ]
    for cname, crgba in extra_curve_mats:
        mats.append(build_flat_emissive_material(context, cname, crgba))
    for m in mats:
        mesh.materials.append(m)

    kit_obj = context.track_id(bpy.data.objects.new(prefix, mesh))
    kit_obj.parent = target_obj
    kit_obj.matrix_parent_inverse = Matrix.Identity(4)
    kit_obj.location = (0.0, 0.0, 0.0)
    kit_obj.rotation_euler = (0.0, 0.0, 0.0)
    kit_obj.scale = (1.0, 1.0, 1.0)
    for vg_name, idxs in vg_indices.items():
        if idxs:
            vg = kit_obj.vertex_groups.new(name=vg_name)
            vg.add(idxs, 1.0, 'REPLACE')
    if curve_info['face_curves_built'] > 0 or curve_info['pupil_accents'] > 0:
        from .studios.parametric_character.anchors import resolve_live_name
        from .studios.parametric_character.face_curves import anchor_eye_kit_to_head
        anchor_eye_kit_to_head(
            kit_obj, target_obj, host_name=resolve_live_name(context, target_obj),
            subset_indices=vg_indices.get('angelo_face_curves') or None,
        )
    kit_obj['angelo_face_curves_count'] = int(curve_info['face_curves_built'])
    kit_obj['angelo_pupil_shape'] = str(curve_info['pupil_shape'])
    kit_obj['angelo_pupil_accents'] = int(curve_info['pupil_accents'])
    return kit_obj, mats
