# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-lock anime outlines, strand-aligned shading, parting-dip audit, and review annotations.

Pure-NumPy visual helpers (``composite_id_outlines``, ``stamp_inferred_badge``, ``measure_parting_dip_from_points``)
are unit-testable without ``bpy``. Blender helpers handle 3D inverted-hull Solidify outlines and
strand-UV cel shading.
"""

import math

OUTLINE_MOD_NAME = 'Angelo_Hair_Outline'

_GLYPHS_5X7 = {
    'I': ('11111', '00100', '00100', '00100', '00100', '00100', '11111'),
    'N': ('10001', '11001', '10101', '10011', '10001', '10001', '10001'),
    'F': ('11111', '10000', '10000', '11110', '10000', '10000', '10000'),
    'E': ('11111', '10000', '10000', '11110', '10000', '10000', '11111'),
    'R': ('11110', '10001', '10001', '11110', '10100', '10010', '10001'),
    'D': ('11110', '10001', '10001', '10001', '10001', '10001', '11110'),
    ' ': ('00000', '00000', '00000', '00000', '00000', '00000', '00000'),
}


def parse_outline_cfg(spec):
    """Normalize optional ``material.outline`` config into canonical dict."""
    mat_cfg = (spec or {}).get('material') or {}
    raw = mat_cfg.get('outline')
    if raw is True:
        raw = {'enabled': True}
    elif not isinstance(raw, dict):
        return {'enabled': False, 'mode': 'none', 'thickness_mm': 0.85,
                'color_rgb': (0.06, 0.025, 0.018), 'id_edge_strength': 0.72}
    enabled = bool(raw.get('enabled', True))
    mode = str(raw.get('mode', 'id_edge' if enabled else 'none')).lower()
    if not enabled or mode == 'none':
        return {'enabled': False, 'mode': 'none', 'thickness_mm': 0.45,
                'color_rgb': (0.075, 0.032, 0.022), 'id_edge_strength': 0.65}
    col = raw.get('color_rgb', (0.075, 0.032, 0.022))
    return {
        'enabled': True,
        'mode': mode if mode in ('inverted_hull', 'id_edge', 'both') else 'id_edge',
        'thickness_mm': max(0.15, min(2.5, float(raw.get('thickness_mm', 0.45)))),
        'color_rgb': (float(col[0]), float(col[1]), float(col[2])),
        'id_edge_strength': max(0.0, min(1.0, float(raw.get('id_edge_strength', 0.65)))),
        'inner_edge_ratio': max(0.0, min(1.0, float(raw.get('inner_edge_ratio', 0.58)))),
    }


def composite_id_outlines(cel_rgba, id_rgba, *, color_rgb=(0.075, 0.032, 0.022), strength=0.68, inner_ratio=0.58):
    """Composite two-weight anime ink outlines: crisp outer silhouette + delicate inner lock creases."""
    import numpy as np

    cel = np.array(cel_rgba, dtype=np.float32, copy=True)
    idp = np.asarray(id_rgba, dtype=np.float32)
    if idp.shape[:2] != cel.shape[:2]:
        ys = np.clip(np.round(np.linspace(0, idp.shape[0] - 1, cel.shape[0])).astype(int), 0, idp.shape[0] - 1)
        xs = np.clip(np.round(np.linspace(0, idp.shape[1] - 1, cel.shape[1])).astype(int), 0, idp.shape[1] - 1)
        idp = idp[ys][:, xs]
    rgb = idp[:, :, :3]
    is_bg = (idp[:, :, 3] < 0.5) | ((rgb[:, :, 0] > 0.94) & (rgb[:, :, 1] > 0.94) & (rgb[:, :, 2] > 0.94))
    hair = ~is_bg
    dx = np.max(np.abs(rgb[:, 1:, :] - rgb[:, :-1, :]), axis=2) > 0.045
    dy = np.max(np.abs(rgb[1:, :, :] - rgb[:-1, :, :]), axis=2) > 0.045
    # Outer silhouette edge: boundary between hair and background/face (bold anime contour!)
    bg_dx = is_bg[:, 1:] ^ is_bg[:, :-1]
    bg_dy = is_bg[1:, :] ^ is_bg[:-1, :]
    outer = np.zeros(rgb.shape[:2], dtype=bool)
    outer[:, :-1] |= bg_dx & hair[:, :-1]
    outer[:, 1:] |= bg_dx & hair[:, 1:]
    outer[:-1, :] |= bg_dy & hair[:-1, :]
    outer[1:, :] |= bg_dy & hair[1:, :]
    # Inner strand-to-strand seam: boundary between two different hair locks (delicate 1px anime crease!)
    inner = np.zeros(rgb.shape[:2], dtype=bool)
    inner[:, :-1] |= dx & hair[:, :-1] & hair[:, 1:]
    inner[:-1, :] |= dy & hair[:-1, :] & hair[1:, :]
    inner &= ~outer
    s = max(0.0, min(1.0, float(strength)))
    ink = np.asarray(color_rgb, dtype=np.float32)
    s_in = s * max(0.0, min(1.0, float(inner_ratio)))
    cel[inner, :3] = cel[inner, :3] * (1.0 - s_in) + ink * s_in
    cel[outer, :3] = cel[outer, :3] * (1.0 - s) + ink * s
    cel[inner | outer, 3] = 1.0
    return cel


def stamp_inferred_badge(rgba, text='INFERRED'):
    """Stamp a crisp high-contrast corner label onto an RGBA tile (pure NumPy, zero PIL)."""
    import numpy as np

    out = np.array(rgba, dtype=np.float32, copy=True)
    h, w = out.shape[:2]
    scale = 2 if w >= 320 else 1
    pad_x, pad_y = 6 * scale, 4 * scale
    glyph_w, glyph_h, gap = 5 * scale, 7 * scale, 1 * scale
    text = text.upper()
    box_w = len(text) * (glyph_w + gap) - gap + 2 * pad_x
    box_h = glyph_h + 2 * pad_y
    x0, y0 = 6, 6
    if x0 + box_w >= w or y0 + box_h >= h:
        return out
    out[y0:y0 + box_h, x0:x0 + box_w, :3] = out[y0:y0 + box_h, x0:x0 + box_w, :3] * 0.25 + np.array([0.08, 0.08, 0.10], dtype=np.float32) * 0.75
    out[y0:y0 + box_h, x0:x0 + box_w, 3] = 1.0
    cx = x0 + pad_x
    cy = y0 + pad_y
    for ch in text:
        rows = _GLYPHS_5X7.get(ch, _GLYPHS_5X7[' '])
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit == '1':
                    out[cy + ry * scale:cy + (ry + 1) * scale, cx + rx * scale:cx + (rx + 1) * scale, :3] = (0.98, 0.94, 0.75)
        cx += glyph_w + gap
    return out


def measure_parting_dip_from_points(points_world, parting_pts, head_center, head_radii):
    """Pure-Python measurement of concave crown parting dip (mm) along ``parting_pts``.

    Compares the upper surface radial envelope right at the parting valley (tangential dist <= 9 mm)
    against flanking left/right crown pillow crests (dist in [16, 38] mm). Positive ``dip_mm``
    indicates a genuine concave parting dip; ``<= 0`` indicates a flat or convex dome.
    """
    if not points_world or not parting_pts or len(parting_pts) < 2:
        return {'dip_mm': 0.0, 'valley_r_mm': 0.0, 'left_pillow_r_mm': 0.0, 'right_pillow_r_mm': 0.0, 'has_visible_dip': False}
    rc = tuple(map(float, head_center))
    rz = max(float(head_radii[2]), 1e-4)
    z_min = rc[2] + rz * 0.45
    # Parting axis tangent in XY plane
    p_start, p_end = tuple(map(float, parting_pts[0])), tuple(map(float, parting_pts[-1]))
    tx, ty = p_end[0] - p_start[0], p_end[1] - p_start[1]
    tlen = math.hypot(tx, ty)
    tx, ty = (tx / tlen, ty / tlen) if tlen > 1e-6 else (0.0, 1.0)
    # Side normal pointing roughly +X (character Left)
    sx, sy = ty, -tx
    if sx < 0.0:
        sx, sy = -sx, -sy
    p_mid_x = sum(float(p[0]) for p in parting_pts) / len(parting_pts)
    p_mid_y = sum(float(p[1]) for p in parting_pts) / len(parting_pts)
    p_half_len = 0.5 * tlen + 0.015

    valley_rs, left_rs, right_rs = [], [], []
    for pt in points_world:
        px, py, pz = float(pt[0]), float(pt[1]), float(pt[2])
        if pz < z_min:
            continue
        dx, dy = px - p_mid_x, py - p_mid_y
        along = dx * tx + dy * ty
        if abs(along) > p_half_len:
            continue
        signed_lat = dx * sx + dy * sy
        rad = math.sqrt((px - rc[0]) ** 2 + (py - rc[1]) ** 2 + (pz - rc[2]) ** 2)
        alat = abs(signed_lat)
        if alat <= 0.009:
            valley_rs.append(rad)
        elif 0.016 <= alat <= 0.038:
            (left_rs if signed_lat > 0.0 else right_rs).append(rad)

    def _p95(vals):
        if not vals:
            return None
        s = sorted(vals)
        return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]

    vr, lr, rr = _p95(valley_rs), _p95(left_rs), _p95(right_rs)
    if vr is None or (lr is None and rr is None):
        return {'dip_mm': 0.0, 'valley_r_mm': 0.0, 'left_pillow_r_mm': 0.0, 'right_pillow_r_mm': 0.0, 'has_visible_dip': False}
    pillow = 0.5 * ((lr if lr is not None else rr) + (rr if rr is not None else lr))
    dip_mm = (pillow - vr) * 1000.0
    return {
        'dip_mm': round(dip_mm, 2),
        'valley_r_mm': round(vr * 1000.0, 2),
        'left_pillow_r_mm': round((lr or 0.0) * 1000.0, 2),
        'right_pillow_r_mm': round((rr or 0.0) * 1000.0, 2),
        'has_visible_dip': dip_mm >= 3.5,
    }


# ---------------------------------------------------------------------------
# Blender material, inverted-hull outline, and multi-view audit helpers
# ---------------------------------------------------------------------------

def build_outline_material(color_rgb=(0.06, 0.025, 0.018), track_id=None):
    """Build a Cycles + EEVEE compatible backface-culled shadowless ink outline material."""
    import bpy

    mat = bpy.data.materials.new('Angelo_Hair_Ink_Outline')
    if callable(track_id):
        track_id(mat)
    mat.use_nodes = True
    for attr in ('use_backface_culling', 'use_backface_culling_shadow', 'use_transparent_shadow'):
        if hasattr(mat, attr):
            setattr(mat, attr, True)
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    lp = nt.nodes.new('ShaderNodeLightPath')
    geom = nt.nodes.new('ShaderNodeNewGeometry')
    mask = nt.nodes.new('ShaderNodeMath')
    mask.operation = 'MAXIMUM'
    mask.use_clamp = True
    transp = nt.nodes.new('ShaderNodeBsdfTransparent')
    em = nt.nodes.new('ShaderNodeEmission')
    em.inputs['Color'].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
    em.inputs['Strength'].default_value = 1.0
    # Shadow rays OR backfacing outer shell walls render transparent; visible flipped rim renders pure ink!
    mix = nt.nodes.new('ShaderNodeMixShader')
    nt.links.new(lp.outputs['Is Shadow Ray'], mask.inputs[0])
    nt.links.new(geom.outputs['Backfacing'], mask.inputs[1])
    nt.links.new(mask.outputs['Value'], mix.inputs['Fac'])
    nt.links.new(em.outputs['Emission'], mix.inputs[1])
    nt.links.new(transp.outputs['BSDF'], mix.inputs[2])
    nt.links.new(mix.outputs['Shader'], out.inputs['Surface'])
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def apply_hair_outlines(built_by_layer, outline_cfg, track_id=None):
    """Attach inverted-hull Solidify outline modifiers to every non-scalp hair lock."""
    if not outline_cfg.get('enabled') or outline_cfg.get('mode') not in ('inverted_hull', 'both'):
        return None
    ink_mat = build_outline_material(outline_cfg['color_rgb'], track_id=track_id)
    thick_m = float(outline_cfg['thickness_mm']) * 0.001
    for lname, objs in built_by_layer.items():
        if lname == 'L1_Scalp':
            continue
        for o in objs:
            if o.type != 'MESH' or o.data is None:
                continue
            if len(o.data.materials) < 2:
                o.data.materials.append(ink_mat)
            else:
                o.data.materials[1] = ink_mat
            mod = o.modifiers.get(OUTLINE_MOD_NAME) or o.modifiers.new(OUTLINE_MOD_NAME, 'SOLIDIFY')
            mod.thickness = -thick_m
            mod.offset = -1.0
            mod.use_flip_normals = True
            mod.use_rim = False
            mod.use_even_offset = False
            mod.material_offset = 1
            mod.show_render = True
            mod.show_viewport = True
    return ink_mat


def set_outlines_enabled(objs, enabled):
    """Toggle Angelo hair outline Solidify modifiers on/off cleanly without removing them."""
    flag = bool(enabled)
    for o in objs:
        mod = o.modifiers.get(OUTLINE_MOD_NAME) if hasattr(o, 'modifiers') else None
        if mod is not None:
            mod.show_render = flag
            mod.show_viewport = flag


def build_strand_cel_material(head_frame, style_cfg=None, track_id=None):
    """Genshin/HSR-inspired anime cel hair material (supports ``strand_uv`` and comb-broken ``anime_comb``)."""
    from . import hair_sculpt_spec_shader as sshader

    return sshader.build_anime_hair_cel_material(head_frame, style_cfg=style_cfg, track_id=track_id)


def measure_multiview_reproj_px(obj, lk, cams, scene, img_w, img_h, *, tip_bias=0.0):
    """Measure TRUE final post-anchor/post-curl centerline error in both primary & secondary cameras."""
    from mathutils import Vector

    from . import hair_sculpt_depth_fit as dfit, hair_sculpt_spec_parting as spart, hair_sculpt_spec_runner as runner

    parsed = spart._read_lock_rings(obj)
    if parsed is None:
        return {}
    rings, nu, _nv, tip_idx = parsed
    ctrs = [sum(f + b, Vector((0, 0, 0))) / float(2 * nu) for f, b in rings]
    if 0 <= tip_idx < len(obj.data.vertices):
        ctrs.append(obj.matrix_world @ obj.data.vertices[tip_idx].co)
    if len(ctrs) < 2:
        return {}
    out = {}
    mid_start = max(1, int(round(0.35 * len(ctrs))))
    # Match epipolar y for secondary view on spline_3d so measurement matches construction!
    from . import hair_sculpt_spec_spline3d as s3d
    pri_pts = lk.get('center_px')
    pri_tgt = runner.catmull_rom_2d(pri_pts, len(ctrs), tip_bias=float(tip_bias)) if (pri_pts and len(pri_pts) >= 2) else None
    for key, view_k, pts_k in (('primary', 'view', 'center_px'), ('secondary', 'side_view', 'side_profile_px')):
        vname = lk.get(view_k)
        pts = lk.get(pts_k)
        if not vname or vname not in cams or not pts or len(pts) < 2:
            continue
        cam = cams[vname]
        if key == 'secondary' and lk.get('mode') == 'spline_3d' and pri_tgt is not None:
            tgt = s3d.match_secondary_epipolar_2d(pri_tgt, runner.catmull_rom_2d(pts, max(32, len(ctrs) * 2), tip_bias=0.0))
        else:
            tgt = pri_tgt if (key == 'primary' and pri_tgt is not None) else runner.catmull_rom_2d(pts, len(ctrs), tip_bias=float(tip_bias))
        proj = [dfit.world_to_camera_px(cam, scene, c, img_w, img_h) for c in ctrs]
        errs = [math.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(proj, tgt)]
        mt = errs[mid_start:] or errs
        out[key] = {
            'view': vname,
            'mean_px': round(sum(errs) / len(errs), 2),
            'max_px': round(max(errs), 2),
            'mid_tip_mean_px': round(sum(mt) / len(mt), 2),
            'mid_tip_max_px': round(max(mt), 2),
        }
    return out


def compute_anatomy_and_layer_stats(result, dg):
    """Compute anatomy BVH overlap counts, bare-head preservation, per-layer tris & width stats."""
    import bmesh
    import bpy
    from mathutils.bvhtree import BVHTree

    from . import hair_sculpt_collision as hcoll, hair_sculpt_spec_geom as sgeom, mesh_transform

    anat_bvh = hcoll.build_combined_world_bvh(result['anatomy_objs'], dg)
    anat_trees = anat_bvh.trees if hasattr(anat_bvh, 'trees') else (anat_bvh,)
    anat_hits, anat_hit_names, layer_tris, built_trees = 0, [], {}, []
    for lname, objs in result['built_by_layer'].items():
        layer_tris[lname] = sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in objs)
        for o in objs:
            bm = bmesh.new()
            try:
                bm.from_mesh(o.data)
                mesh_transform.bake(bm, o.matrix_world)
                tr = BVHTree.FromBMesh(bm)
                if any(tr.overlap(t) for t in anat_trees):
                    anat_hits += 1
                    anat_hit_names.append(o.name)
                if lname != 'L1_Scalp':
                    built_trees.append((lname, o.name, tr))
            finally:
                bm.free()
    inter_pairs = []
    for i in range(len(built_trees)):
        la, na, ta = built_trees[i]
        for j in range(i + 1, len(built_trees)):
            lb, nb, tb = built_trees[j]
            ov = ta.overlap(tb)
            if ov:
                inter_pairs.append((len(ov), la, na, lb, nb))
    inter_pairs.sort(reverse=True)
    preserved = sum(
        1 for n, s in result['orig_sigs'].items()
        if n in bpy.data.objects and sgeom.object_mesh_signature(bpy.data.objects[n]) == s
    )
    widths = [r['width_px']['median_px'] for r in result['lock_records']]
    layer_widths = {}
    for lname in result['built_by_layer']:
        l_recs = [r for r in result['lock_records'] if r['layer'] == lname]
        if l_recs:
            l_med = sorted(r['width_px']['median_px'] for r in l_recs)
            layer_widths[lname] = {
                'count': len(l_recs),
                'median_px': round(l_med[len(l_med) // 2], 2),
                'max_px': round(max(r['width_px']['max_px'] for r in l_recs), 2),
            }
    return {
        'total_tris': sum(layer_tris.values()), 'layer_tris': layer_tris, 'layer_width_stats': layer_widths,
        'anatomy_intersecting_locks': anat_hits, 'anatomy_intersecting_names': anat_hit_names,
        'inter_lock_intersecting_pairs': len(inter_pairs),
        'cross_layer_intersecting_pairs': sum(1 for _, la, _, lb, _ in inter_pairs if la != lb),
        'inter_lock_intersecting_tris': sum(p[0] for p in inter_pairs),
        'inter_lock_top_pairs': [
            {'tris': c, 'layer_a': la, 'lock_a': na, 'layer_b': lb, 'lock_b': nb}
            for c, la, na, lb, nb in inter_pairs[:15]
        ],
        'bare_head_preserved': f'{preserved}/{len(result["orig_sigs"])}',
        'bare_head_intact': preserved == len(result['orig_sigs']),
        'lock_median_width_px': round(sorted(widths)[len(widths) // 2], 2) if widths else 0.0,
        'lock_max_width_px': round(max((r['width_px']['max_px'] for r in result['lock_records']), default=0.0), 2),
    }


def render_crown_closeup(scene, result, orig_mesh_objs, tmp_dir, out_path, *, render_fn, resize_fn, over_white_fn, save_fn, set_vis_fn, set_mat_fn, cell=256):
    """Render 2x4 close-up (Overhead | High Front | High Back | Rear Nape L1+L2) in Cel & Calibrated Clay."""
    import bpy
    import numpy as np
    from mathutils import Vector

    hf = result['head_frame']
    rc, rz = Vector(hf['center']), float(hf['radii'][2])
    crown_pt = Vector((rc.x, rc.y + 0.008, rc.z + rz + 0.008))
    nape_pt = Vector((rc.x, rc.y + float(hf['radii'][1]) * 0.65, rc.z - rz * 0.48))
    c_mat = bpy.data.materials.new('_Spec_CrownClay'); c_mat.use_nodes = True
    nt = c_mat.node_tree; nt.nodes.clear()
    out_n, bsdf = nt.nodes.new('ShaderNodeOutputMaterial'), nt.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.inputs['Base Color'].default_value = (0.30, 0.25, 0.22, 1.0); bsdf.inputs['Roughness'].default_value = 0.84
    nt.links.new(bsdf.outputs['BSDF'], out_n.inputs['Surface'])
    from . import material_display_sync
    material_display_sync.sync(c_mat, material_display_sync.CREATED)
    old_e = [(o, o.data.energy) for o in bpy.data.objects if o.type == 'LIGHT']
    for o, e in old_e: o.data.energy = e * 0.30
    def _l(col, n, off, en, sz):
        ld = bpy.data.lights.new(n, type='AREA'); ld.energy, ld.size = en, sz
        lo = bpy.data.objects.new(n, ld); lo.location = crown_pt + Vector(off)
        lo.rotation_euler = (crown_pt - lo.location).to_track_quat('-Z', 'Y').to_euler()
        col.objects.link(lo); return lo
    k_o, f_o = _l(scene.collection, '_CrownKey', (0.40, -0.35, 0.45), 4.2, 0.40), _l(scene.collection, '_CrownFill', (-0.38, 0.42, 0.35), 2.4, 0.60)
    cam_d = bpy.data.cameras.new('_Spec_CrownCam'); cam_d.type = 'ORTHO'
    cam_o = bpy.data.objects.new('_Spec_CrownCam', cam_d); scene.collection.objects.link(cam_o)
    all_h = [o for objs in result['built_by_layer'].values() for o in objs]
    l12 = [o for k, objs in result['built_by_layer'].items() if k.startswith(('L1', 'L2')) for o in objs]
    poses = [('top', crown_pt + Vector((0, 0, 0.55)), crown_pt, 0.245, all_h),
             ('front_hi', crown_pt + Vector((-0.24, -0.44, 0.40)), crown_pt - Vector((0, 0, 0.022)), 0.245, all_h),
             ('back_hi', crown_pt + Vector((0, 0.46, 0.40)), crown_pt - Vector((0, 0, 0.022)), 0.245, all_h),
             ('nape_l1l2', nape_pt + Vector((0, 0.52, -0.02)), nape_pt, 0.220, l12 or all_h)]
    outline_cfg = result.get('outline_cfg') or {'enabled': False, 'mode': 'none'}
    use_hull = outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both')
    rows = []
    try:
        set_vis_fn(orig_mesh_objs, True)
        for mtag, mat in (('cel', result['cel_mat']), ('clay', c_mat)):
            set_mat_fn(all_h, mat, outline_mat=(result.get('outline_mat') if mtag == 'cel' else None))
            set_outlines_enabled(all_h, use_hull and mtag == 'cel')
            row = []
            for pname, loc, tgt, sc, vs in poses:
                set_vis_fn(all_h, False); set_vis_fn(vs, True); cam_d.ortho_scale, cam_o.location = sc, loc
                cam_o.rotation_euler = (0.0, 0.0, 0.0) if pname == 'top' else (tgt - loc).to_track_quat('-Z', 'Y').to_euler()
                row.append(resize_fn(over_white_fn(render_fn(scene, cam_o, tmp_dir / f'crown_{mtag}_{pname}.png')), cell, cell))
            rows.append(np.hstack(row))
        save_fn(np.vstack(rows), out_path)
    finally:
        set_vis_fn(all_h, True); set_mat_fn(all_h, result['cel_mat'], outline_mat=result.get('outline_mat'))
        set_outlines_enabled(all_h, False)
        for o, e in old_e: o.data.energy = e
        for tmp_o in (cam_o, k_o, f_o): bpy.data.objects.remove(tmp_o, do_unlink=True)
        bpy.data.materials.remove(c_mat, do_unlink=True)
