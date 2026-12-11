# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative hair accessories (ruffled ponytail scrunchies, hairbands) for Angelo 2.4.0 Stylized Hair.

``build_scrunchie_mesh_data`` is pure Python (zero ``bpy`` import at module load) so manifold, UV,
and ruffle math stay unit-tested outside Blender.
"""

import math


def build_scrunchie_mesh_data(
    center_xyz,
    axis_xyz=(0.0, 0.72, 0.69),
    *,
    major_radius_m=0.022,
    minor_radius_m=0.009,
    ruffle_count=14,
    ruffle_amp_m=0.0032,
    seg_u=42,
    seg_v=12,
):
    """Build a closed quad-manifold ruffled scrunchie / hairband torus in pure Python."""
    from . import hair_sculpt_math as hmath

    c = tuple(map(float, center_xyz))
    ax = hmath.v_norm(tuple(map(float, axis_xyz)))
    if hmath.v_len(ax) < 1e-6:
        ax = (0.0, 0.7071, 0.7071)
    ref = (1.0, 0.0, 0.0) if abs(ax[0]) < 0.85 else (0.0, 1.0, 0.0)
    e1 = hmath.v_norm(hmath.v_cross(ax, ref))
    e2 = hmath.v_norm(hmath.v_cross(ax, e1))

    nu, nv = max(12, int(seg_u)), max(6, int(seg_v))
    R, r0 = max(0.005, float(major_radius_m)), max(0.002, float(minor_radius_m))
    rc, ra = max(0, int(ruffle_count)), max(0.0, float(ruffle_amp_m))

    verts = []
    for iu in range(nu):
        u = 2.0 * math.pi * iu / float(nu)
        cu, su = math.cos(u), math.sin(u)
        rad_dir = hmath.v_add(hmath.v_scale(e1, cu), hmath.v_scale(e2, su))
        wave = math.sin(rc * u) if rc > 0 else 0.0
        wave2 = math.cos(rc * u + 0.5) if rc > 0 else 0.0
        r_eff = r0 + ra * 0.65 * wave
        R_eff = R + ra * 0.55 * wave2
        ring_ctr = hmath.v_add(c, hmath.v_scale(rad_dir, R_eff))
        for iv in range(nv):
            v = 2.0 * math.pi * iv / float(nv)
            cv, sv = math.cos(v), math.sin(v)
            local_r = r_eff * (1.0 + 0.22 * max(0.0, cv) * (0.5 + 0.5 * wave))
            off = hmath.v_add(hmath.v_scale(rad_dir, local_r * cv), hmath.v_scale(ax, local_r * sv * 0.92))
            verts.append(hmath.v_add(ring_ctr, off))

    faces, face_uvs = [], []
    for iu in range(nu):
        iu_n = (iu + 1) % nu
        u0, u1 = iu / float(nu), (iu + 1) / float(nu)
        for iv in range(nv):
            iv_n = (iv + 1) % nv
            v0, v1 = iv / float(nv), (iv + 1) / float(nv)
            a, b, d, e = iu * nv + iv, iu_n * nv + iv, iu_n * nv + iv_n, iu * nv + iv_n
            faces.append((a, b, d, e))
            face_uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
    return {'verts': verts, 'faces': faces, 'face_uvs': face_uvs}


def stamp_tie_anchor_metadata(obj, spec, lk, lay):
    """Attach tie-bundle anchor coordinates onto a ``root_anchor='tie'`` lock object for root-hygiene audit."""
    ties = {t.get('id'): t for t in (spec.get('tie_anchors') or ()) if isinstance(t, dict)}
    ta = ties.get(lk.get('tie_id', lay.get('tie_id'))) or next(iter(ties.values()), None)
    t_ctr = lk.get('tie_center_xyz') or (ta.get('center_xyz') if ta else None)
    if t_ctr is not None:
        obj['angelo_tie_anchor'] = [float(v) for v in t_ctr[:3]]
        obj['angelo_tie_radius_m'] = float(lk.get('tie_radius_mm', (ta or {}).get('radius_mm', 20.0))) * 0.001


def build_spec_accessories_blender(spec, scene, head_frame, *, track_id=None, link_to_scene=True):
    """Build optional declarative hair accessories (e.g. ruffled ponytail scrunchies) inside Blender."""
    import bmesh
    import bpy

    from . import hair_sculpt_collision as hcoll, hair_sculpt_spec_geom as sgeom, hair_sculpt_spec_visuals as svis

    defs = []
    for ta in (spec.get('tie_anchors') or ()):
        acc = ta.get('accessory')
        if isinstance(acc, dict):
            item = dict(acc)
            item.setdefault('center_xyz', ta.get('center_xyz'))
            item.setdefault('axis_xyz', ta.get('axis_xyz', (0.0, 0.75, 0.66)))
            defs.append(item)
    for acc in (spec.get('accessories') or ()):
        if isinstance(acc, dict):
            defs.append(dict(acc))
    if not defs:
        return []

    coll = sgeom.ensure_collection(scene, 'Hair_Accessories') if link_to_scene else None
    objs = []
    for idx, acc in enumerate(defs):
        if str(acc.get('type', 'scrunchie')).lower() not in ('scrunchie', 'band', 'hair_tie'):
            continue
        ctr = acc.get('center_xyz')
        if not ctr or len(ctr) < 3:
            continue
        data = build_scrunchie_mesh_data(
            ctr,
            acc.get('axis_xyz', (0.0, 0.75, 0.66)),
            major_radius_m=float(acc.get('major_radius_mm', 22.0)) * 0.001,
            minor_radius_m=float(acc.get('minor_radius_mm', 9.0)) * 0.001,
            ruffle_count=int(acc.get('ruffle_count', 14)),
            ruffle_amp_m=float(acc.get('ruffle_amp_mm', 3.2)) * 0.001,
            seg_u=int(acc.get('seg_u', 40)),
            seg_v=int(acc.get('seg_v', 10)),
        )
        aid = str(acc.get('id') or f'HairAccessory_{idx:02d}')
        mesh = bpy.data.meshes.new(aid)
        if callable(track_id):
            track_id(mesh)
        bm = bmesh.new()
        try:
            uv_l = bm.loops.layers.uv.new('UVMap')
            bvs = [bm.verts.new(co) for co in data['verts']]
            bm.verts.ensure_lookup_table()
            for f_ids, uvs in zip(data['faces'], data['face_uvs']):
                f = bm.faces.new(tuple(bvs[i] for i in f_ids))
                for lp, uv in zip(f.loops, uvs):
                    lp[uv_l].uv = uv
            hcoll.orient_bmesh_outward(bm)
            bm.normal_update()
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.shade_smooth()
        obj = bpy.data.objects.new(aid, mesh)
        if callable(track_id):
            track_id(obj)
        if link_to_scene:
            (coll if coll is not None else scene.collection).objects.link(obj)
        acc_mat_cfg = {
            'highlight_mode': 'anime_comb',
            'base_rgb': acc.get('base_rgb', [0.06, 0.24, 0.62]),
            'shadow_rgb': acc.get('shadow_rgb', [0.024, 0.11, 0.34]),
            'highlight_rgb': acc.get('highlight_rgb', [0.24, 0.50, 0.90]),
            'cel_emission_mix': 0.72,
            'ao_strength': 0.82,
            'fiber_strength': 0.06,
            'comb_amplitude': 0.05,
        }
        mat = svis.build_strand_cel_material(head_frame, acc_mat_cfg, track_id=track_id)
        mat.name = f'{aid}_Mat'
        obj.data.materials.append(mat)
        obj['angelo_hair_accessory'] = True
        objs.append(obj)
    return objs
