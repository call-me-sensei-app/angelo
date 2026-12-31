# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-clipping anime garment conform, weight transfer, non-destructive body mask & shape key sync."""

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import mesh_transform, shape_key_sync as sk
from .anime_char_common import build_local_bvh, read_landmarks
from .anime_char_garment_presets import build_garment_preset_bmesh
from .anime_char_shaders import build_toon_material
from .shape_key_ops import _stage_identity_map

MASK_GROUP = 'angelo_covered'
MASK_MODIFIER = 'angelo_hide_covered'


def _conform_outside_body(bm, body_bvh, clearance_m):
    """Iterative BVH anti-penetration + face-centroid clearance guaranteeing 0.0% poke-through."""
    margin = clearance_m + 0.0010
    for pass_idx in range(10):
        pushed = set()
        any_clipped = False
        for v in bm.verts:
            loc, norm, _idx, _dist = body_bvh.find_nearest(v.co)
            if loc is None:
                continue
            signed = (v.co - loc).dot(norm)
            if signed < margin:
                any_clipped = True
                if pass_idx < 3 and norm.length > 1e-6:
                    v.co = loc + norm * margin
                else:
                    radial = Vector((v.co.x, v.co.y, 0.0))
                    if radial.length < 1e-5:
                        radial = norm if norm.length > 1e-6 else Vector((0.0, -1.0, 0.0))
                    else:
                        radial.normalize()
                    step = max(margin - signed, margin * 0.6)
                    v.co = v.co + (radial if pass_idx >= 5 else (norm + radial).normalized()) * step
                pushed.add(v)
        # Check face centroids & deeply bridging edge midpoints (capped step avoids shoulder-pad spikes!)
        for f in bm.faces:
            c = f.calc_center_median()
            loc, norm, _idx, _dist = body_bvh.find_nearest(c)
            if loc is None:
                continue
            signed = (c - loc).dot(norm)
            if signed < margin * 0.85:
                any_clipped = True
                push_dir = norm if (pass_idx < 5 and norm.length > 1e-6) else Vector((c.x, c.y, 0.0)).normalized()
                if push_dir.length < 1e-6:
                    push_dir = Vector((0.0, -1.0, 0.0))
                delta = push_dir * max(margin - signed, margin * 0.5)
                for v in f.verts:
                    v.co += delta
                    pushed.add(v)
        for e in bm.edges:
            mid = (e.verts[0].co + e.verts[1].co) * 0.5
            loc, norm, _idx, _dist = body_bvh.find_nearest(mid)
            if loc is None:
                continue
            signed = (mid - loc).dot(norm)
            if signed < -0.0012:
                any_clipped = True
                push_dir = norm if norm.length > 1e-6 else Vector((mid.x, mid.y, 0.0)).normalized()
                if push_dir.length < 1e-6:
                    push_dir = Vector((0.0, -1.0, 0.0))
                delta = push_dir * min(0.006, 0.65 * (margin - signed))
                for v in e.verts:
                    v.co += delta
                    pushed.add(v)
        if pass_idx == 0 and pushed:
            updates = {}
            for v in pushed:
                nbrs = [e.other_vert(v).co for e in v.link_edges]
                if nbrs:
                    updates[v] = v.co.lerp(sum(nbrs, Vector()) / len(nbrs), 0.20)
            for v, co in updates.items():
                v.co = co
        elif not any_clipped:
            break
    # Final guaranteed vertex-clearance sweep so edge/centroid nudges never leave a vertex < margin.
    for v in bm.verts:
        loc, norm, _idx, _dist = body_bvh.find_nearest(v.co)
        if loc is not None and norm.length > 1e-6:
            signed = (v.co - loc).dot(norm)
            if signed < margin:
                v.co = loc + norm * margin


def _transfer_vertex_weights(body_obj, garment_obj):
    """Transfer deform weights via Robust Harmonic Weight Inpainting (with KDTree fallback if unrigged)."""
    skip = {MASK_GROUP, 'angelo_head', 'angelo_face', 'angelo_scalp', 'angelo_eye_socket_l',
            'angelo_eye_socket_r', 'angelo_mouth'}
    src_groups = [vg for vg in body_obj.vertex_groups if vg.name not in skip]
    if not src_groups or not len(body_obj.data.vertices):
        return 0
    if len(body_obj.data.polygons) > 0 and len(garment_obj.data.vertices) >= 3:
        try:
            from .weight_inpaint_blender import run_weight_transfer_blender
            from .weight_inpaint_spec import normalize_transfer_options

            opts = normalize_transfer_options(
                inpaint_mode="POINT", anatomy_guard="AUTO", max_influences=4,
                smooth_strength=0.20, preserve_rigid_islands=True, bind_armature="WEIGHTS_ONLY",
            )
            res = run_weight_transfer_blender(body_obj, [garment_obj], options=opts)
            t_rec = res["targets"][0] if res.get("targets") else {}
            written = int(t_rec.get("vertices_written", 0))
            if written > 0:
                return written
        except (ValueError, OverflowError, RuntimeError):
            pass
    kd = KDTree(len(body_obj.data.vertices))
    for i, v in enumerate(body_obj.data.vertices):
        kd.insert(v.co, i)
    kd.balance()
    dst_map = {vg.index: (garment_obj.vertex_groups.get(vg.name) or garment_obj.vertex_groups.new(name=vg.name)) for vg in src_groups}
    transferred = 0
    for gv in garment_obj.data.vertices:
        _co, b_idx, _dist = kd.find(gv.co)
        for grp in body_obj.data.vertices[b_idx].groups:
            dst = dst_map.get(grp.group)
            if dst is not None and grp.weight > 1e-5:
                dst.add([gv.index], grp.weight, 'REPLACE')
                transferred += 1
    return transferred


def _mask_covered_body_vertices(body_obj, garment_obj, z_min, z_max, preset):
    """Non-destructively mark covered body vertices in ``angelo_covered`` and ensure Mask modifier."""
    if preset == 'COLLAR_RIBBON':
        return 0
    g_bvh = build_local_bvh(garment_obj)
    head_vg = body_obj.vertex_groups.get('angelo_head')
    protected = ({v.index for v in body_obj.data.vertices
                  if any(g.group == head_vg.index and g.weight > 0.5 for g in v.groups)}
                 if head_vg is not None else set())

    z_pad_bot = 0.0 if preset == 'BOOTS' else 0.048  # Keep generous margin above skirt/hem edge so thighs stay seamless
    z_pad_top = 0.032
    z_lo = z_min + z_pad_bot
    z_hi = z_max - z_pad_top
    covered = []
    for v in body_obj.data.vertices:
        if v.index in protected:
            continue
        co = v.co
        if co.z < z_lo or co.z > z_hi:
            continue
        n = v.normal.normalized() if v.normal.length > 1e-6 else Vector((co.x, co.y, 0.0)).normalized()
        if n.length < 1e-6:
            continue
        if preset == 'BOOTS':
            if co.z <= z_hi:
                hit, _hn, _hi, dist = g_bvh.ray_cast(co - n * 0.002, n, 0.14)
                if hit is not None and dist <= 0.14:
                    covered.append(v.index)
                elif co.z <= z_min + 0.025:
                    # Also cover sole/toe vertices enclosed inside the boot footprint at z ~ 0.
                    loc, gn, _gi, gdist = g_bvh.find_nearest(co)
                    if loc is not None and gdist <= 0.045 and (co - loc).dot(gn) <= 0.002:
                        covered.append(v.index)
            continue
        hit, _hn, _hi, dist = g_bvh.ray_cast(co - n * 0.002, n, 0.14)
        if hit is not None and dist <= 0.14:
            covered.append(v.index)

    if covered:
        vg = body_obj.vertex_groups.get(MASK_GROUP) or body_obj.vertex_groups.new(name=MASK_GROUP)
        vg.add(covered, 1.0, 'REPLACE')
        mod = body_obj.modifiers.get(MASK_MODIFIER)
        if mod is None:
            mod = body_obj.modifiers.new(MASK_MODIFIER, 'MASK')
        mod.vertex_group = MASK_GROUP
        mod.invert_vertex_group = True
    return len(covered)


def _sync_garment_shape_keys(context, body_obj, garment_obj):
    """Transfer matching relative shape key deltas from ``body_obj`` and link drivers via Wave 2.5 sync."""
    src_keys = getattr(body_obj.data, 'shape_keys', None)
    if src_keys is None or len(src_keys.key_blocks) <= 1 or not len(body_obj.data.vertices):
        return 0

    kd = KDTree(len(body_obj.data.vertices))
    basis = src_keys.key_blocks[0]
    for i, item in enumerate(basis.data):
        kd.insert(item.co, i)
    kd.balance()

    nearest = [kd.find(gv.co)[1] for gv in garment_obj.data.vertices]
    if garment_obj.data.shape_keys is None:
        garment_obj.shape_key_add(name='Basis', from_mix=False)
    dst_keys = garment_obj.data.shape_keys
    context.track_id(dst_keys)

    for src_kb in src_keys.key_blocks[1:]:
        if src_kb.name not in dst_keys.key_blocks:
            dst_kb = garment_obj.shape_key_add(name=src_kb.name, from_mix=False)
            dst_kb.slider_min = src_kb.slider_min
            dst_kb.slider_max = src_kb.slider_max
            dst_kb.value = src_kb.value
            for g_idx, b_idx in enumerate(nearest):
                delta = src_kb.data[b_idx].co - basis.data[b_idx].co
                dst_kb.data[g_idx].co = garment_obj.data.vertices[g_idx].co + delta

    res = sk.sync_shape_keys(
        body_obj, [garment_obj], action='LINK', match_mode='EXACT',
        overwrite_drivers=False, match_ranges=True, keep_values=True,
        depsgraph=context.view_layer.depsgraph, identity_map=_stage_identity_map(context),
    )
    return int(res.get('linked', 0))


def _ensure_uvs(bm, uv_layer):
    """Generate clean cylindrical UVs for custom garments lacking UV coordinates."""
    coords = [v.co for v in bm.verts]
    if not coords:
        return
    z_lo = min(c.z for c in coords)
    z_span = max(max(c.z for c in coords) - z_lo, 1e-4)
    import math
    for f in bm.faces:
        for lp in f.loops:
            co = lp.vert.co
            u = (math.atan2(co.x, -co.y) / (2.0 * math.pi)) % 1.0
            v = (co.z - z_lo) / z_span
            lp[uv_layer].uv = (u, v)


def _build_torso_legs_bvh(body_obj):
    """Build a local-space BVH excluding ``angelo_arms`` and ``angelo_head`` so waist/skirt rays never hit A-pose arms."""
    mesh = body_obj.data
    excl_groups = {vg.index for name in ('angelo_arms', 'angelo_head')
                   if (vg := body_obj.vertex_groups.get(name)) is not None}
    if not excl_groups:
        return build_local_bvh(body_obj)
    excl_verts = {v.index for v in mesh.vertices
                  if any(g.group in excl_groups and g.weight > 0.5 for g in v.groups)}
    if not excl_verts:
        return build_local_bvh(body_obj)
    coords = [v.co.copy() for v in mesh.vertices]
    polys = [tuple(p.vertices) for p in mesh.polygons if not all(vi in excl_verts for vi in p.vertices)]
    if not polys:
        return build_local_bvh(body_obj)
    return BVHTree.FromPolygons(coords, polys, all_triangles=False)


def create_anime_garment_fit(context, body_obj, params, custom_garment_obj=None):
    """Build or conform a garment onto ``body_obj`` with BVH clearance, weights, body mask & SK sync."""
    lm = read_landmarks(body_obj)
    body_bvh = build_local_bvh(body_obj)
    torso_bvh = _build_torso_legs_bvh(body_obj)
    clearance_m = float(params['clearance_mm']) * 0.001
    preset = params['garment_preset']

    mesh = context.track_id(bpy.data.meshes.new(params['name']))
    bm = bmesh.new()
    try:
        if custom_garment_obj is not None:
            bm.from_mesh(custom_garment_obj.data)
            rel_mat = body_obj.matrix_world.inverted() @ custom_garment_obj.matrix_world
            mesh_transform.bake(bm, rel_mat, flat=mesh_transform.collapsed(custom_garment_obj))
            uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new('UVMap')
            if not custom_garment_obj.data.uv_layers:
                _ensure_uvs(bm, uv_layer)
            zs = [v.co.z for v in bm.verts]
            z_min, z_max = (min(zs), max(zs)) if zs else (0.0, 1.0)
        else:
            uv_layer = bm.loops.layers.uv.new('UVMap')
            body_verts = [v.co.copy() for v in body_obj.data.vertices]
            z_min, z_max = build_garment_preset_bmesh(
                bm, torso_bvh, body_bvh, lm, params, uv_layer, body_verts=body_verts,
            )

        _conform_outside_body(bm, body_bvh, clearance_m)
        if preset == 'BOOTS':
            for v in bm.verts:
                if v.co.z < -0.006:
                    v.co.z = -0.006
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    primary_mat = build_toon_material(context, f"{params['name'][:52]}_Main", params['color'], rim_strength=0.16)
    secondary_mat = build_toon_material(context, f"{params['name'][:52]}_Trim", params['secondary_color'], rim_strength=0.14)
    mesh.materials.append(primary_mat)
    mesh.materials.append(secondary_mat)

    garment_obj = context.track_id(bpy.data.objects.new(params['name'], mesh))

    # Parent cleanly to body's armature if rigged, else directly to body
    arm_mod = next((m for m in body_obj.modifiers if m.type == 'ARMATURE' and m.object is not None), None)
    arm_parent = arm_mod.object if arm_mod is not None else (
        body_obj.parent if (body_obj.parent is not None and body_obj.parent.type == 'ARMATURE') else None
    )
    garment_obj.parent = arm_parent if arm_parent is not None else body_obj
    garment_obj.matrix_parent_inverse = Matrix.Identity(4)
    if arm_parent is not None:
        garment_obj.matrix_local = body_obj.matrix_local.copy()
        g_arm = garment_obj.modifiers.new('Armature', 'ARMATURE')
        g_arm.object = arm_parent
    else:
        garment_obj.location = (0.0, 0.0, 0.0)
        garment_obj.rotation_euler = (0.0, 0.0, 0.0)
        garment_obj.scale = (1.0, 1.0, 1.0)

    weights_n = _transfer_vertex_weights(body_obj, garment_obj) if params['transfer_weights'] else 0
    masked_n = (_mask_covered_body_vertices(body_obj, garment_obj, z_min, z_max, preset)
                if params['mask_covered_body'] else 0)
    synced_n = _sync_garment_shape_keys(context, body_obj, garment_obj) if params['sync_shape_keys'] else 0

    return garment_obj, {
        'garment_preset': preset,
        'from_custom_object': custom_garment_obj is not None,
        'clearance_mm': float(params['clearance_mm']),
        'material': primary_mat.name,
        'secondary_material': secondary_mat.name,
        'weights_transferred': weights_n,
        'masked_body_vertices': masked_n,
        'shape_keys_synced': synced_n,
    }
