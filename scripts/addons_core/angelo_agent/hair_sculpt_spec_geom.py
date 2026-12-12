# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender geometry & shading helpers for Angelo 2.4.0's declarative Hair Spec Runner."""

import hashlib
import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import hair_sculpt_collision as hcoll
from . import hair_sculpt_core as core
from . import hair_sculpt_depth_fit as dfit
from .hair_sculpt_spec import LAYER_TAG, WALL_META_PROP, WALL_TAG


def object_mesh_signature(obj):
    """Deterministic SHA-256 over object transform, mesh verts, and polygon indices."""
    h = hashlib.sha256()
    h.update(obj.type.encode('utf-8'))
    for row in obj.matrix_world:
        for val in row:
            h.update(f'{float(val):.6f},'.encode('ascii'))
    if obj.type == 'MESH' and obj.data is not None:
        m = obj.data
        h.update(f'V{len(m.vertices)}P{len(m.polygons)}'.encode('ascii'))
        for v in m.vertices:
            h.update(f'{v.co.x:.6f},{v.co.y:.6f},{v.co.z:.6f};'.encode('ascii'))
        for p in m.polygons:
            h.update(','.join(str(i) for i in p.vertices).encode('ascii') + b';')
    return h.hexdigest()


def ensure_collection(scene, name):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        scene.collection.children.link(coll)
    return coll


def move_to_collection(obj, target_coll):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    target_coll.objects.link(obj)


def build_concentric_guide_bvh(
    head_frame, cfg, parting_pts=None, groove_sigma_m=0.020, groove_depth_m=0.0085, valley_clear_m=0.003, pillow_lift_m=0.0,
):
    """Build an in-memory smooth rounded 3D anime bob guide BVH for ray-projecting traced locks.

    Never added to the scene; acts purely as a smooth concentric depth canvas so 2D traced locks
    outside the bare skull silhouette land on a coherent rounded anime bob dome.
    """
    center = Vector(head_frame['center'])
    rx, ry, rz = (float(r) for r in head_frame['radii'])
    dome_off = float(cfg.get('dome_offset_mm', 14.0)) * 0.001
    front_off = float(cfg.get('front_offset_mm', dome_off * 1000.0)) * 0.001
    back_off = float(cfg.get('back_offset_mm', dome_off * 1000.0)) * 0.001
    side_off = float(cfg.get('side_offset_mm', dome_off * 1000.0)) * 0.001
    top_off = float(cfg.get('top_offset_mm', dome_off * 1000.0)) * 0.001
    hem_flare = float(cfg.get('hem_flare_mm', 16.0)) * 0.001
    hem_tuck = float(cfg.get('hem_tuck_mm', 5.0)) * 0.001
    hem_z = float(cfg.get('hem_z_m', center.z - rz * 1.55))
    crown_z = center.z + rz + top_off

    nu, nv = 48, 36
    bm = bmesh.new()
    try:
        rings = []
        top_v = bm.verts.new(Vector((center.x, center.y, crown_z)))
        for iv in range(1, nv):
            t = iv / float(nv - 1)
            if t <= 0.45:
                theta = (t / 0.45) * (0.5 * math.pi)
                z = center.z + (rz + top_off) * math.cos(theta)
                s_lat = math.sin(theta)
                flare = 0.0
            else:
                u_skirt = (t - 0.45) / 0.55
                z = center.z + (hem_z - center.z) * u_skirt
                s_lat = 1.0
                swell = math.sin(min(1.0, u_skirt / 0.85) * 0.5 * math.pi)
                tuck = max(0.0, (u_skirt - 0.78) / 0.22) ** 2
                flare = hem_flare * swell - hem_tuck * tuck
            ring = []
            for iu in range(nu):
                phi = 2.0 * math.pi * iu / float(nu)
                cp, sp = math.cos(phi), math.sin(phi)
                ry_dir = front_off if sp < 0.0 else back_off
                ax = (rx + side_off) * s_lat + flare
                ay = (ry + ry_dir) * s_lat + flare * (0.55 if sp < 0.0 else 1.05)
                ring.append(bm.verts.new(Vector((center.x + ax * cp, center.y + ay * sp, z))))
            rings.append(ring)
        bot_v = bm.verts.new(Vector((center.x, center.y, hem_z)))
        for iu in range(nu):
            nxt = (iu + 1) % nu
            bm.faces.new((top_v, rings[0][iu], rings[0][nxt]))
        for r in range(len(rings) - 1):
            for iu in range(nu):
                nxt = (iu + 1) % nu
                bm.faces.new((rings[r][iu], rings[r + 1][iu], rings[r + 1][nxt], rings[r][nxt]))
        for iu in range(nu):
            nxt = (iu + 1) % nu
            bm.faces.new((rings[-1][iu], bot_v, rings[-1][nxt]))
        if parting_pts:
            from . import hair_sculpt_spec_parting as spart
            spart.carve_parting_valley_on_bmesh(
                bm, parting_pts, head_frame,
                groove_sigma_m=groove_sigma_m, groove_depth_m=groove_depth_m,
                valley_clear_m=valley_clear_m, pillow_lift_m=pillow_lift_m,
            )
        hcoll.orient_bmesh_outward(bm)
        bm.normal_update()
        return BVHTree.FromBMesh(bm)
    finally:
        bm.free()


def build_fitted_scalp_cap(head_obj, cfg, scene, depsgraph, anatomy_bvh=None, track_id=None, link_to_scene=True):
    """Extract a sleek, closed, hairline-fitted scalp cap clinging cleanly to ``head_obj`` cranium."""
    frame = core.head_world_frame(head_obj, depsgraph)
    center = Vector(frame['center'])
    rx, ry, rz = (float(r) for r in frame['radii'])
    head_bvh = hcoll.build_combined_world_bvh([head_obj], depsgraph)
    clearance_m = float(cfg.get('clearance_mm', 1.8)) * 0.001
    thick_m = float(cfg.get('thickness_mm', 1.0)) * 0.001
    front_z = float(cfg.get('hairline_front_z', center.z + rz * 0.42))
    temple_z = float(cfg.get('hairline_temple_z', center.z + rz * 0.10))
    ear_z = float(cfg.get('hairline_ear_z', center.z - rz * 0.08))
    nape_z = float(cfg.get('hairline_nape_z', center.z - rz * 0.62))
    ear_arch_m = float(cfg.get('ear_arch_mm', 12.0)) * 0.001
    nu, nv = max(12, int(cfg.get('segments_u', 24))), max(6, int(cfg.get('segments_v', 10)))
    ray_r = 2.6 * max(rx, ry, rz)

    def _hairline_z(phi):
        rel = abs(math.atan2(math.cos(phi), -math.sin(phi)))
        frac = rel / math.pi  # 0=front(-Y), 0.5=side/ear, 1.0=back nape(+Y)
        if frac < 0.28:
            u = frac / 0.28
            return front_z + (temple_z - front_z) * (u * u * (3.0 - 2.0 * u))
        if frac < 0.56:
            u = (frac - 0.28) / 0.28
            return temple_z + (ear_z - temple_z) * u + ear_arch_m * math.sin(u * math.pi)
        u = (frac - 0.56) / 0.44
        return ear_z + (nape_z - ear_z) * (u * u * (3.0 - 2.0 * u))

    def _sample_cranium(dir_unit):
        origin = center + dir_unit * ray_r
        loc, _nrm, _fi, _d = head_bvh.ray_cast(origin, -dir_unit)
        if loc is None:
            loc, _nrm, _fi, _d = head_bvh.find_nearest(center + Vector((dir_unit.x * rx, dir_unit.y * ry, dir_unit.z * rz)))
        if loc is None:
            loc = center + Vector((dir_unit.x * rx, dir_unit.y * ry, dir_unit.z * rz))
        out_d = loc - center
        out_d = out_d.normalized() if out_d.length > 1e-6 else dir_unit
        return loc, out_d

    bm = bmesh.new()
    try:
        outer_rings, inner_rings = [], []
        t_loc, t_out = _sample_cranium(Vector((0.0, 0.0, 1.0)))
        top_o = bm.verts.new(t_loc + t_out * clearance_m)
        top_i = bm.verts.new(t_loc + t_out * max(0.0004, clearance_m - thick_m))

        for iv in range(1, nv):
            vf = iv / float(nv - 1)
            o_ring, i_ring = [], []
            for iu in range(nu):
                phi = 2.0 * math.pi * iu / float(nu)
                z_rim = _hairline_z(phi)
                theta_rim = math.atan2(max(rx, ry), z_rim - center.z)
                theta = vf * theta_rim
                st, ct = math.sin(theta), math.cos(theta)
                sph = Vector((st * math.cos(phi), st * math.sin(phi), ct)).normalized()
                loc, out_d = _sample_cranium(sph)
                o_ring.append(bm.verts.new(loc + out_d * clearance_m))
                i_ring.append(bm.verts.new(loc + out_d * max(0.0004, clearance_m - thick_m)))
            outer_rings.append(o_ring)
            inner_rings.append(i_ring)

        uv_layer = bm.loops.layers.uv.new('Hair flow')

        def _add_face(verts, uvs):
            f = bm.faces.new(verts)
            for lp, uv in zip(f.loops, uvs):
                lp[uv_layer].uv = uv
            return f

        v_step = 0.90 / float(nv)
        for iu in range(nu):
            nxt = (iu + 1) % nu
            u0 = 0.04 + 0.92 * (iu / float(nu))
            u1 = 0.04 + 0.92 * ((iu + 1) / float(nu))
            um = 0.5 * (u0 + u1)
            _add_face((top_o, outer_rings[0][iu], outer_rings[0][nxt]), [(um, 0.02), (u0, 0.02 + v_step), (u1, 0.02 + v_step)])
            _add_face((top_i, inner_rings[0][nxt], inner_rings[0][iu]), [(um, 0.02), (u1, 0.02 + v_step), (u0, 0.02 + v_step)])
        for r in range(len(outer_rings) - 1):
            v0 = 0.02 + v_step * (r + 1)
            v1 = 0.02 + v_step * (r + 2)
            for iu in range(nu):
                nxt = (iu + 1) % nu
                u0 = 0.04 + 0.92 * (iu / float(nu))
                u1 = 0.04 + 0.92 * ((iu + 1) / float(nu))
                _add_face(
                    (outer_rings[r][iu], outer_rings[r + 1][iu], outer_rings[r + 1][nxt], outer_rings[r][nxt]),
                    [(u0, v0), (u0, v1), (u1, v1), (u1, v0)],
                )
                _add_face(
                    (inner_rings[r][nxt], inner_rings[r + 1][nxt], inner_rings[r + 1][iu], inner_rings[r][iu]),
                    [(u1, v0), (u1, v1), (u0, v1), (u0, v0)],
                )
        v_bot = 0.02 + v_step * nv
        for iu in range(nu):
            nxt = (iu + 1) % nu
            u0 = 0.04 + 0.92 * (iu / float(nu))
            u1 = 0.04 + 0.92 * ((iu + 1) / float(nu))
            _add_face(
                (outer_rings[-1][iu], inner_rings[-1][iu], inner_rings[-1][nxt], outer_rings[-1][nxt]),
                [(u0, v_bot), (u0, min(0.98, v_bot + 0.03)), (u1, min(0.98, v_bot + 0.03)), (u1, v_bot)],
            )

        hcoll.orient_bmesh_outward(bm)
        if anatomy_bvh is not None:
            hcoll.enforce_mesh_bvh_clearance_ex(bm, anatomy_bvh, max(0.0008, clearance_m * 0.65), center, root_exempt_v=0.0)
            resolve_face_overlaps(bm, anatomy_bvh, center, step_m=0.0008, max_passes=8)
        bm.normal_update()
        name = cfg.get('name', 'L1 | Fitted scalp')
        lname = cfg.get('layer', 'L1_Scalp')
        mesh = bpy.data.meshes.new(name)
        if callable(track_id):
            track_id(mesh)
        bm.to_mesh(mesh)
        mesh.polygons.foreach_set('use_smooth', [True] * len(mesh.polygons))
        mesh.update()
        hcoll.apply_crown_dome_normals(mesh, center, (rx, ry, rz), mix_factor=0.92)
        obj = bpy.data.objects.new(name, mesh)
        if callable(track_id):
            track_id(obj)
        obj[WALL_TAG] = True
        obj[LAYER_TAG] = lname
        obj[WALL_META_PROP] = json.dumps({'layer': lname, 'is_scalp_cap': True})
        if link_to_scene:
            ensure_collection(scene, lname).objects.link(obj)
        return obj
    finally:
        bm.free()


def resolve_face_overlaps(bm, anatomy_bvh, ref_center, *, step_m=0.0008, max_passes=8):
    """Nudge vertices of any face whose triangle chords graze ``anatomy_bvh`` outward until 0 overlaps."""
    if anatomy_bvh is None:
        return 0
    trees = anatomy_bvh.trees if hasattr(anatomy_bvh, 'trees') else (anatomy_bvh,)
    rc = Vector(ref_center)
    total_nudged = 0
    for _ in range(int(max_passes)):
        bm.faces.ensure_lookup_table()
        tr = BVHTree.FromBMesh(bm)
        hit_faces = set()
        for t in trees:
            for fa, _fb in tr.overlap(t):
                hit_faces.add(fa)
        if not hit_faces:
            break
        hit_verts = {v for fi in hit_faces if fi < len(bm.faces) for v in bm.faces[fi].verts}
        for v in hit_verts:
            loc, nrm, _fi, _d = anatomy_bvh.find_nearest(v.co)
            out_n = nrm.normalized() if (nrm is not None and nrm.length > 1e-6) else (
                (v.co - rc).normalized() if (v.co - rc).length > 1e-6 else Vector((0.0, 0.0, 1.0))
            )
            v.co += out_n * float(step_m)
            total_nudged += 1
    return total_nudged


def apply_lock_tip_curl(lock_obj, ref_center, cfg, layer_cfg=None):
    """Apply smooth C2 crown root tuck, mid-lock volume arch, and tangent-aligned 3D spiral/belly curl shaping."""
    from . import hair_sculpt_lock_math as hlock

    lcfg = layer_cfg or {}
    curl_out = float(cfg.get('curl_out_mm', lcfg.get('curl_out_mm', 0.0))) * 0.001
    curl_up = float(cfg.get('curl_up_mm', lcfg.get('curl_up_mm', 0.0))) * 0.001
    curl_side = float(cfg.get('curl_side_mm', lcfg.get('curl_side_mm', 0.0))) * 0.001
    arch_out = float(cfg.get('arch_out_mm', lcfg.get('arch_out_mm', 0.0))) * 0.001
    root_tuck = float(cfg.get('root_tuck_mm', lcfg.get('root_tuck_mm', 0.0))) * 0.001
    curl_roll = float(cfg.get('curl_roll_deg', lcfg.get('curl_roll_deg', 0.0)))
    curl_twist = float(cfg.get('curl_twist_deg', lcfg.get('curl_twist_deg', 0.0)))
    curl_belly = float(cfg.get('curl_belly_scale', lcfg.get('curl_belly_scale', 1.0)))
    if max(abs(curl_out), abs(curl_up), abs(curl_side), abs(arch_out), abs(root_tuck),
           abs(curl_roll), abs(curl_twist), abs(curl_belly - 1.0)) < 1e-6:
        return False
    start_v = max(0.25, min(0.92, float(cfg.get('curl_start_v', lcfg.get('curl_start_v', 0.68)))))
    tuck_v = max(0.06, min(0.35, float(cfg.get('root_tuck_v', lcfg.get('root_tuck_v', 0.14)))))
    mw = lock_obj.matrix_world.copy()
    mw_inv = mw.inverted()
    rc = tuple(float(c) for c in Vector(ref_center))
    bm = bmesh.new()
    try:
        bm.from_mesh(lock_obj.data)
        bm.verts.ensure_lookup_table()
        groups = [g for g in dfit._lock_ring_groups(lock_obj, bm) if g]
        if len(groups) < 2:
            return False
        ring_pts = [[tuple(float(c) for c in (mw @ bm.verts[i].co)) for i in g] for g in groups]
        curved = hlock.apply_tip_curl_to_ring_points(
            ring_pts, rc,
            curl_out_m=curl_out, curl_up_m=curl_up, curl_side_m=curl_side,
            arch_out_m=arch_out, root_tuck_m=root_tuck, start_v=start_v, tuck_v=tuck_v,
            curl_roll_deg=curl_roll, curl_twist_deg=curl_twist, curl_belly_scale=curl_belly,
        )
        for g, new_pts in zip(groups, curved):
            for idx, pt in zip(g, new_pts):
                bm.verts[idx].co = mw_inv @ Vector(pt)
        bm.normal_update()
        bm.to_mesh(lock_obj.data)
        lock_obj.data.update()
        return True
    finally:
        bm.free()


def store_spec_in_blend(spec, spec_sha256, audit_summary=None):
    """Persist validated Hair Spec JSON + revision log as Blender text datablocks for resumability."""
    txt_name = 'AngeloHairSpec.json'
    txt = bpy.data.texts.get(txt_name) or bpy.data.texts.new(txt_name)
    txt.clear()
    txt.write(json.dumps(spec, indent=2))

    hist_name = 'AngeloHairSpec_history.json'
    hist_txt = bpy.data.texts.get(hist_name) or bpy.data.texts.new(hist_name)
    try:
        entries = json.loads(hist_txt.as_string()) if hist_txt.as_string().strip() else []
        if not isinstance(entries, list):
            entries = []
    except Exception:
        entries = []
    entry = {'spec_sha256': str(spec_sha256)}
    if isinstance(audit_summary, dict):
        for k in ('total_locks', 'total_tris', 'anatomy_intersecting_locks', 'orig_silhouette_iou'):
            if k in audit_summary:
                entry[k] = audit_summary[k]
    if not entries or entries[-1].get('spec_sha256') != entry['spec_sha256']:
        entries.append(entry)
    entries = entries[-24:]
    hist_txt.clear()
    hist_txt.write(json.dumps(entries, indent=2))
    return txt_name


def load_spec_from_blend(root_obj=None):
    """Prefer an explicitly selected staged assembly over a previous file-based build."""
    if root_obj is not None:
        raw = root_obj.get('angelo_hair_spec_json')
        if isinstance(raw, str) and raw.strip():
            return json.loads(raw)
    txt = bpy.data.texts.get('AngeloHairSpec.json')
    if txt is not None and txt.as_string().strip():
        return json.loads(txt.as_string())
    if root_obj is not None:
        return None
    for o in bpy.data.objects:
        raw = o.get('angelo_hair_spec_json') if o is not None else None
        if isinstance(raw, str) and raw.strip():
            return json.loads(raw)
    return None


def build_id_matte_material(track_id=None):
    """Flat emission shader reading Object Info Color for 1-sample per-lock Color ID mattes."""
    mat = bpy.data.materials.new('Angelo_Hair_ID_Matte')
    if callable(track_id):
        track_id(mat)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    info = nt.nodes.new('ShaderNodeObjectInfo')
    em = nt.nodes.new('ShaderNodeEmission')
    em.inputs['Strength'].default_value = 1.0
    nt.links.new(info.outputs['Color'], em.inputs['Color'])
    nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def assign_lock_id_colors(built_by_layer):
    """Assign distinct sRGB-spaced per-lock object colors and return a legend mapping lock id -> RGB/hex."""
    import colorsys

    legend = {}
    idx = 0
    for lname, objs in built_by_layer.items():
        for o in objs:
            if lname == 'L1_Scalp' or o.name.startswith('L1 |'):
                rgb = (0.14, 0.14, 0.14)
            else:
                hue = (idx * 0.618033988749895) % 1.0
                sat = 0.78 if (idx % 3 != 2) else 0.62
                val = 0.88 if (idx % 2 == 0) else 0.66
                rgb = colorsys.hsv_to_rgb(hue, sat, val)
                idx += 1
            o.color = (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
            rgb255 = [int(round(c * 255.0)) for c in rgb]
            srgb255 = [int(round((12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055) * 255.0)) for c in rgb]
            legend[o.name] = {
                'layer': lname,
                'mode': str(o.get('angelo_spec_mode', '')),
                'view': str(o.get('angelo_spec_view', '')),
                'rgb_255': rgb255,
                'srgb_255': srgb255,
                'hex': f'#{rgb255[0]:02x}{rgb255[1]:02x}{rgb255[2]:02x}',
            }
    return legend


def build_hair_materials(head_frame, style_cfg=None, track_id=None, create_clay_mat=True, create_cel_mat=True):
    """Build anime cel shader (continuous 360-deg radial angel-ring) and matte warm clay shader."""
    cfg = style_cfg or {}
    base_rgb = tuple(cfg.get('base_rgb', (0.058, 0.026, 0.018)))
    shadow_rgb = tuple(cfg.get('shadow_rgb', (0.028, 0.012, 0.010)))
    hi_rgb = tuple(cfg.get('highlight_rgb', (0.21, 0.115, 0.082)))
    center = head_frame['center']
    rz = head_frame['radii'][2]

    mat = None
    if create_cel_mat:
        mat = bpy.data.materials.new('Angelo_Hair_Chestnut_Cel')
        if callable(track_id):
            track_id(mat)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
        bsdf.inputs['Roughness'].default_value = 0.86
        if 'Specular IOR Level' in bsdf.inputs:
            bsdf.inputs['Specular IOR Level'].default_value = 0.08
        geom = nt.nodes.new('ShaderNodeNewGeometry')
        sub = nt.nodes.new('ShaderNodeVectorMath')
        sub.operation = 'SUBTRACT'
        sub.inputs[1].default_value = (center[0], center[1], center[2] + rz * 0.18)
        nt.links.new(geom.outputs['Position'], sub.inputs[0])
        norm_v = nt.nodes.new('ShaderNodeVectorMath')
        norm_v.operation = 'NORMALIZE'
        nt.links.new(sub.outputs['Vector'], norm_v.inputs[0])
        sep_n = nt.nodes.new('ShaderNodeSeparateXYZ')
        nt.links.new(norm_v.outputs['Vector'], sep_n.inputs['Vector'])
        ramp = nt.nodes.new('ShaderNodeValToRGB')
        elts = ramp.color_ramp.elements
        elts[0].position = 0.0; elts[0].color = (*shadow_rgb, 1.0)
        elts[1].position = 0.58; elts[1].color = (*base_rgb, 1.0)
        e2 = elts.new(0.74); e2.color = (*hi_rgb, 1.0)
        e3 = elts.new(0.86); e3.color = (*base_rgb, 1.0)
        nt.links.new(sep_n.outputs['Z'], ramp.inputs['Fac'])
        nt.links.new(ramp.outputs['Color'], bsdf.inputs['Base Color'])
        # Subtle anime ambient fill so back/sides stay rich while front never clips under studio key!
        em = nt.nodes.new('ShaderNodeEmission')
        em.inputs['Strength'].default_value = 0.85
        nt.links.new(ramp.outputs['Color'], em.inputs['Color'])
        mix = nt.nodes.new('ShaderNodeMixShader')
        mix.inputs['Fac'].default_value = 0.24
        nt.links.new(bsdf.outputs['BSDF'], mix.inputs[1])
        nt.links.new(em.outputs['Emission'], mix.inputs[2])
        nt.links.new(mix.outputs['Shader'], out.inputs['Surface'])
        from . import material_display_sync
        material_display_sync.sync(mat, material_display_sync.CREATED)

    if not create_clay_mat:
        return mat, None

    clay = bpy.data.materials.new('Angelo_Hair_Warm_Clay')
    if callable(track_id):
        track_id(clay)
    clay.use_nodes = True
    cnt = clay.node_tree
    cnt.nodes.clear()
    c_out = cnt.nodes.new('ShaderNodeOutputMaterial')
    c_bsdf = cnt.nodes.new('ShaderNodeBsdfPrincipled')
    c_col = (0.21, 0.175, 0.155, 1.0)
    c_bsdf.inputs['Base Color'].default_value = c_col
    c_bsdf.inputs['Roughness'].default_value = 0.88
    if 'Specular IOR Level' in c_bsdf.inputs:
        c_bsdf.inputs['Specular IOR Level'].default_value = 0.05
    c_em = cnt.nodes.new('ShaderNodeEmission')
    c_em.inputs['Color'].default_value = c_col
    c_em.inputs['Strength'].default_value = 0.55
    c_mix = cnt.nodes.new('ShaderNodeMixShader')
    c_mix.inputs['Fac'].default_value = 0.16
    cnt.links.new(c_bsdf.outputs['BSDF'], c_mix.inputs[1])
    cnt.links.new(c_em.outputs['Emission'], c_mix.inputs[2])
    cnt.links.new(c_mix.outputs['Shader'], c_out.inputs['Surface'])
    from . import material_display_sync
    material_display_sync.sync(clay, material_display_sync.CREATED)
    return mat, clay
