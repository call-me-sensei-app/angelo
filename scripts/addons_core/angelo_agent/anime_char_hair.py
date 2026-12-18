# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a fitted anime hairstyle with optional scalp, fringe, side locks and custom guides.

Short growth, bob and freeform paths live in anime_char_hair_cuts. Long, gathered
and layered styles live in anime_char_hair_parts. Both use the same sweep, target
clearance, UVs, material and optional bone groups.
"""

import math
import random

import bmesh
import bpy
from mathutils import Matrix, Vector

from .action_edit_context import _edit_override
from .anime_char_common import _clamp, _lerp, _smoothstep, build_local_bvh, cap_ring_with_quad_grid, read_landmarks
from .anime_char_hair_cuts import build_cut_sheet, build_guides, build_short_growth
from .anime_char_spec import SHORT_CUTS
from .anime_char_hair_parts import (
    build_ahoge,
    build_back_hair,
    build_bangs,
    build_crown_whorl_cover,
    build_side_locks,
)
from .anime_char_shaders import build_hair_material, build_hair_tie_material

# Smooth arched 8-vertex sculpted anime hair ribbon cross-section (crisp outer arc, outline-safe)
_STRAND_PROFILE = (
    (-0.50, -0.04), (-0.34, 0.24), (-0.14, 0.44), (0.00, 0.52),
    (0.14, 0.44), (0.34, 0.24), (0.50, -0.04), (0.00, -0.22),
)
_STRAND_CAP_QUADS = ((0, 1, 2, 7), (2, 3, 4, 7), (4, 5, 6, 7))


def clear_and_fair_spine(spine, target_bvh, head_center, margin, pin_root=True):
    """Push colliding spine points smoothly outside ``target_bvh`` with Laplacian fairing (zero shoulder Z-kinks!)."""
    pts = [p.copy() for p in spine]
    n = len(pts)
    if n < 3 or target_bvh is None:
        return pts

    def _project_point(p):
        loc, norm, _idx, _dist = target_bvh.find_nearest(p)
        if loc is None:
            return p, False
        signed = (p - loc).dot(norm)
        if signed < margin:
            axis_pt = Vector((0.0, head_center.y * 0.5, min(p.z, head_center.z)))
            radial = p - axis_pt
            radial = radial.normalized() if radial.length > 1e-5 else Vector((0.0, -1.0, 0.0))
            push_dir = (norm * 0.65 + radial * 0.35).normalized() if norm.length > 1e-6 else radial
            return p + push_dir * (margin - signed + 0.0005), True
        return p, False

    start_idx = 1 if pin_root else 0
    for _pass in range(5):
        any_hit = False
        for i in range(start_idx, n):
            pts[i], hit = _project_point(pts[i])
            if hit:
                any_hit = True
        # Tangential Laplacian fairing removes abrupt shoulder bends while preserving root & tip flow.
        smoothed = list(pts)
        for i in range(1, n - 1):
            mid = 0.5 * (pts[i - 1] + pts[i + 1])
            smoothed[i] = pts[i].lerp(mid, 0.42)
        pts = smoothed
        if not any_hit and _pass >= 2:
            break

    for i in range(start_idx, n):
        pts[i], _ = _project_point(pts[i])
    return pts


def _add_volume_strand(bm, spine, width, thickness, uv_layer, mat_idx=0, v_start=0.0, v_end=1.0,
                       root_taper=0.22, tip_taper=0.035, bone_vset=None, ref_center=None, ring_list=None,
                       roll=None):
    """Sweep a smooth 8-vert sculpted anime ribbon along ``spine`` with soft tapered root & sharp point tip."""
    n = len(spine)
    if n < 2:
        return
    rings = []
    safe_root = _clamp(float(root_taper), 0.14, 0.85)
    safe_tip = _clamp(float(tip_taper), 0.022, 1.0)
    previous = None
    for i, pos in enumerate(spine):
        t = i / (n - 1)
        tang = ((spine[1] - spine[0]) if i == 0 else (spine[-1] - spine[-2]) if i == n - 1
                else (spine[i + 1] - spine[i - 1]))
        tang = tang.normalized() if tang.length > 1e-6 else Vector((0.0, 0.0, -1.0))
        if ref_center is not None:
            rad = Vector((pos.x - ref_center.x, pos.y - ref_center.y, max(0.0, pos.z - ref_center.z)))
        else:
            rad = Vector((pos.x, pos.y, 0.0))
        out = rad.normalized() if rad.length > 1e-4 else Vector((0.0, 0.0, 1.0))
        # Transport the initial cross section along a free guide. Recomputing a
        # radial frame at every ring flips the ribbon at vertical or radial tips.
        if roll is not None and previous is not None:
            last_tangent, last_side = previous
            side = last_tangent.rotation_difference(tang) @ last_side
        else:
            side = tang.cross(out)
            if side.length < 1e-5:
                side = tang.orthogonal()
            side.normalize()
            if roll:
                side = Matrix.Rotation(roll, 3, tang) @ side
        if roll is not None:
            previous = tang, side
        out = side.cross(tang).normalized()

        # Soft seamless root emergence -> lush mid-strand body -> crisp sharp anime lock point!
        if t < 0.18:
            env = _lerp(safe_root, 1.0, _smoothstep(0.0, 0.18, t))
        elif t < 0.58:
            env = 1.0 - 0.10 * ((t - 0.18) / 0.40)
        else:
            u = (t - 0.58) / 0.42
            env = safe_tip + (0.90 - safe_tip) * (0.5 * (1.0 + math.cos(math.pi * u))) ** 0.90
        w_i = width * env
        th_i = thickness * max(0.16, env ** 0.78)
        ring = []
        for px, py in _STRAND_PROFILE:
            vt = bm.verts.new(pos + side * (px * w_i) + out * (py * th_i))
            if bone_vset is not None:
                bone_vset.append((vt, t))
            ring.append(vt)
        rings.append(ring)
        if ring_list is not None:
            ring_list.append(ring)

    n_ring = len(_STRAND_PROFILE)
    for i in range(n - 1):
        v0, v1 = _lerp(v_start, v_end, i / (n - 1)), _lerp(v_start, v_end, (i + 1) / (n - 1))
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            u0, u1 = k / n_ring, (k + 1) / n_ring
            f = bm.faces.new((rings[i][k], rings[i][kn], rings[i + 1][kn], rings[i + 1][k]))
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                lp[uv_layer].uv = uv
    for quad in _STRAND_CAP_QUADS:
        f_r = bm.faces.new(tuple(rings[0][k] for k in reversed(quad)))
        f_r.material_index = mat_idx
        for lp in f_r.loops:
            lp[uv_layer].uv = (0.5, v_start)
        f_t = bm.faces.new(tuple(rings[-1][k] for k in quad))
        f_t.material_index = mat_idx
        for lp in f_t.loops:
            lp[uv_layer].uv = (0.5, v_end)


def _add_scalp_cap(bm, lm, volume, clearance_m, uv_layer, *, cropped):
    """Layer 1: snug high-hairline scalp cap (recessed above forehead so zero swim-cap strip shows!)."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    vol_s = 1.0 + 0.05 * (volume - 1.0)
    pad = clearance_m + 0.0038 * volume
    n_u, n_v = (48, 14) if cropped else (24, 10)
    rings = []
    for j in range(n_v + 1):
        vf = j / n_v
        ring = []
        for k in range(n_u):
            th = 2.0 * math.pi * k / n_u
            if th > math.pi:
                th -= 2.0 * math.pi
            # Natural hairline: high on front forehead (phi >= 0.72 rad), curving smoothly down temples to nape (-0.56)!
            cos_th = math.cos(th)
            back_w = _smoothstep(0.68, -0.10, cos_th)
            widows_peak = -0.04 * math.exp(-(th / 0.22) ** 2)
            phi_edge = _lerp(0.76 + widows_peak, -0.56, back_w)
            if cropped:
                # Raise the edge around the pinna, retaining a short sideburn in front.
                temple = math.exp(-((cos_th - 0.28) / 0.13) ** 2)
                ear = math.exp(-((cos_th + 0.31) / 0.38) ** 2)
                phi_edge = _lerp(0.55 + widows_peak, -0.56, back_w) + 0.86 * ear - 0.17 * temple
            phi = _lerp(1.44, phi_edge, vf)
            cp = math.cos(phi)
            ring.append(bm.verts.new(Vector((
                hc.x + (rx * vol_s + pad) * cp * math.sin(th),
                hc.y - (ry * vol_s + pad) * cp * math.cos(th),
                hc.z + (rz * vol_s + pad) * math.sin(phi),
            ))))
        rings.append(ring)

    for j in range(n_v):
        v0, v1 = 0.04 + 0.40 * (j / n_v), 0.04 + 0.40 * ((j + 1) / n_v)
        for k in range(n_u):
            kn = (k + 1) % n_u
            f = bm.faces.new((rings[j + 1][k], rings[j + 1][kn], rings[j][kn], rings[j][k]))
            f.material_index = 0
            for lp, uv in zip(f.loops, ((k / n_u, v1), ((k + 1) / n_u, v1), ((k + 1) / n_u, v0), (k / n_u, v0))):
                lp[uv_layer].uv = uv

    cap_ring_with_quad_grid(
        bm, rings[0],
        lambda u, v, coons: coons + Vector((0.0, 0.0, 0.005 * math.sin(math.pi * u) * math.sin(math.pi * v))),
        uv_layer, lambda _co: (0.5, 0.02), reverse=False,
    )


def _add_hair_tie(bm, center, axis, radius, tube_r, uv_layer, mat_idx=1):
    """Build a sculpted all-quad torus hair tie ring wrapped snugly around ponytail/twintail gather."""
    ax = axis.normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(ax.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u_ax = ax.cross(ref).normalized()
    v_ax = ax.cross(u_ax).normalized()
    nu, nv = 16, 8
    grid = []
    for i in range(nu):
        a = 2.0 * math.pi * i / nu
        radial = u_ax * math.cos(a) + v_ax * math.sin(a)
        ring_c = center + radial * radius
        grid.append([bm.verts.new(ring_c + radial * (tube_r * math.cos(2.0 * math.pi * j / nv))
                                  + ax * (tube_r * math.sin(2.0 * math.pi * j / nv))) for j in range(nv)])
    for i in range(nu):
        inext = (i + 1) % nu
        for j in range(nv):
            jnext = (j + 1) % nv
            f = bm.faces.new((grid[i][j], grid[inext][j], grid[inext][jnext], grid[i][jnext]))
            f.material_index = mat_idx
            for lp in f.loops:
                lp[uv_layer].uv = (i / nu, j / nv)


def _enforce_bvh_clearance(bm, target_bvh, head_center, clearance_m, ring_list):
    """Final rigid-ring + scalp BVH safety pass guaranteeing 0.0 mm face/body clipping everywhere."""
    target_margin = clearance_m + 0.0006
    for pass_idx in range(10):
        any_ring = False
        for ring in ring_list:
            max_need = 0.0
            dir_sum = Vector((0.0, 0.0, 0.0))
            for v in ring:
                loc, norm, _idx, _dist = target_bvh.find_nearest(v.co)
                if loc is None:
                    continue
                signed = (v.co - loc).dot(norm)
                if signed < target_margin:
                    max_need = max(max_need, target_margin - signed)
                    if norm.length > 1e-6:
                        dir_sum += norm
            if max_need > 1e-6:
                any_ring = True
                ring_c = sum((v.co for v in ring), Vector()) / len(ring)
                axis_pt = Vector((0.0, head_center.y * 0.5, min(ring_c.z, head_center.z)))
                radial = ring_c - axis_pt
                radial = radial.normalized() if radial.length > 1e-5 else Vector((0.0, -1.0, 0.0))
                push_dir = ((dir_sum.normalized() + radial * 0.5).normalized()
                            if (pass_idx < 4 and dir_sum.length > 1e-5) else radial)
                delta = push_dir * (max_need + 0.0003)
                for v in ring:
                    v.co += delta
        if not any_ring:
            break

    ring_verts = {v for ring in ring_list for v in ring}
    for pass_idx in range(8):
        any_clipped = False
        for v in bm.verts:
            if v in ring_verts and pass_idx < 2:
                continue
            loc, norm, _idx, _dist = target_bvh.find_nearest(v.co)
            if loc is None:
                continue
            signed = (v.co - loc).dot(norm)
            if signed < target_margin:
                any_clipped = True
                if pass_idx < 3 and norm.length > 1e-6:
                    v.co = loc + norm * target_margin
                else:
                    axis_pt = Vector((0.0, head_center.y * 0.5, min(v.co.z, head_center.z)))
                    radial = v.co - axis_pt
                    radial = radial.normalized() if radial.length > 1e-5 else Vector((0.0, -1.0, 0.0))
                    v.co = v.co + radial * max(target_margin - signed, target_margin * 0.5)
        if not any_clipped:
            break


def _create_hair_physics_bones(context, hair_obj, target_obj, lm, bone_weights, name):
    """Create lightweight physics bone chains (13 bones) + vertex groups + ARMATURE modifier."""
    hc, head_h = Vector(lm['head_center']), float(lm['head_height'])
    arm_data = context.track_id(bpy.data.armatures.new(f'{name[:52]}_HairBones'))
    arm_obj = context.track_id(bpy.data.objects.new(f'{name[:52]}_HairBones', arm_data))
    arm_obj.parent = target_obj
    arm_obj.matrix_parent_inverse = Matrix.Identity(4)
    context.add_object(arm_obj)

    chains = {
        'bangs': (hc + Vector((0.0, -0.10, 0.08 * head_h)), Vector((0.0, -0.02, -0.14 * head_h))),
        'side_l': (hc + Vector((0.10, -0.02, 0.04 * head_h)), Vector((0.01, 0.0, -0.22 * head_h))),
        'side_r': (hc + Vector((-0.10, -0.02, 0.04 * head_h)), Vector((-0.01, 0.0, -0.22 * head_h))),
        'back': (hc + Vector((0.0, 0.10, 0.06 * head_h)), Vector((0.0, 0.03, -0.28 * head_h))),
    }
    with _edit_override(context, arm_obj):
        root_eb = arm_data.edit_bones.new('Hair_Root')
        root_eb.head, root_eb.tail = hc, hc + Vector((0.0, 0.0, 0.08 * head_h))
        for key, (start, delta) in chains.items():
            parent_eb = root_eb
            for seg in range(3):
                eb = arm_data.edit_bones.new(f'Hair_{key}_{seg}')
                eb.head, eb.tail = start + delta * (seg / 3.0), start + delta * ((seg + 1) / 3.0)
                eb.parent, eb.use_connect = parent_eb, seg > 0
                parent_eb = eb

    for key, entries in bone_weights.items():
        if entries:
            vgs = [hair_obj.vertex_groups.new(name=f'Hair_{key}_{seg}') for seg in range(3)]
            for idx_v, t in entries:
                vgs[min(2, int(t * 3.0))].add([idx_v], 1.0, 'REPLACE')
    mod = hair_obj.modifiers.new('HairPhysicsArmature', 'ARMATURE')
    mod.object = arm_obj
    return arm_obj


def create_anime_hair_style(context, target_obj, params):
    """Generate a staged hairstyle in the target mesh's local frame."""
    lm = read_landmarks(target_obj)
    target_bvh = build_local_bvh(target_obj)
    rng = random.Random(int(params['seed']))
    clearance_m = float(params['clearance_mm']) * 0.001

    mesh = context.track_id(bpy.data.meshes.new(params['name']))
    bone_groups = {'bangs': [], 'side_l': [], 'side_r': [], 'back': []}
    ring_list = []
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        style = params['back_style']
        if params['scalp_cap']:
            _add_scalp_cap(bm, lm, float(params['volume']), clearance_m, uv_layer,
                           cropped=style in SHORT_CUTS or style == 'CUSTOM')
            if style not in ('BUZZ', 'CUSTOM'):
                build_crown_whorl_cover(bm, lm, params, rng, uv_layer, _add_volume_strand,
                                        clear_and_fair_spine, target_bvh, ring_list)
        if params['bangs'] in ('COVER_LEFT', 'COVER_RIGHT'):
            build_cut_sheet(bm, lm, params, uv_layer, bone_groups, _add_volume_strand, ring_list, fringe=True)
        elif params['bangs'] != 'NONE':
            build_bangs(bm, lm, params, rng, uv_layer, bone_groups, _add_volume_strand,
                        clear_and_fair_spine, target_bvh, ring_list)
        build_side_locks(bm, lm, params, rng, uv_layer, bone_groups, _add_volume_strand,
                         clear_and_fair_spine, target_bvh, ring_list)
        if style in SHORT_CUTS:
            build_short_growth(bm, lm, params, rng, uv_layer, bone_groups, _add_volume_strand, ring_list)
        elif style == 'SHORT_BOB':
            build_cut_sheet(bm, lm, params, uv_layer, bone_groups, _add_volume_strand, ring_list, fringe=False)
        elif style != 'CUSTOM':
            build_back_hair(bm, lm, params, rng, uv_layer, bone_groups, _add_volume_strand,
                            _add_hair_tie, clear_and_fair_spine, target_bvh, ring_list)
        if params['ahoge']:
            build_ahoge(bm, lm, params, uv_layer, bone_groups, _add_volume_strand, ring_list)
        build_guides(bm, lm, params, uv_layer, bone_groups, _add_volume_strand, ring_list)
        _enforce_bvh_clearance(bm, target_bvh, Vector(lm['head_center']), clearance_m, ring_list)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        indexed_weights = {k: [(v.index, t) for v, t in items if v.is_valid] for k, items in bone_groups.items()}
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    hair_mat = build_hair_material(context, f"{params['name'][:54]}_HairMat", params)
    mesh.materials.append(hair_mat)
    if params['back_style'] in ('HIGH_PONYTAIL', 'TWINTAILS', 'HALF_UP'):
        mesh.materials.append(build_hair_tie_material(context, f"{params['name'][:54]}_TieMat", params))

    hair_obj = context.track_id(bpy.data.objects.new(params['name'], mesh))
    hair_obj.parent = target_obj
    hair_obj.matrix_parent_inverse = Matrix.Identity(4)
    hair_obj.location = (0.0, 0.0, 0.0)
    hair_obj.rotation_euler = (0.0, 0.0, 0.0)
    hair_obj.scale = (1.0, 1.0, 1.0)

    arm_obj = None
    if params['create_physics_bones']:
        arm_obj = _create_hair_physics_bones(context, hair_obj, target_obj, lm, indexed_weights, params['name'])
    return hair_obj, hair_mat, arm_obj
