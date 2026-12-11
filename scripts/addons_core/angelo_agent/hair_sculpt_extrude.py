# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic hair-wall extrusion planning and outline-preserving highlight material assignment."""

import json
import math

import bmesh
import bpy
from mathutils import Vector

from . import hair_sculpt_lock_math as hlock, hair_sculpt_math as hmath, mesh_transform, scene_homes
from .anime_char_common import LANDMARK_PROP
from .hair_pose_lock_validate import require_local_object
from .hair_sculpt_spec import PANEL_TAG, WALL_META_PROP, WALL_TAG
from .refusal_codes import RefusalError

HIGHLIGHT_MAT_PROP = 'angelo_hair_highlight'


def unique_name(collection, base):
    candidate = base[:64]
    if collection.get(candidate) is None:
        return candidate
    for idx in range(1, 999):
        trial = candidate[:60] + f'.{idx:03d}'
        if collection.get(trial) is None:
            return trial
    return candidate


def home_collection(context, target=None):
    candidates = list(getattr(target, 'users_collection', ())) if target is not None else []
    layer_col = getattr(context, 'layer_collection', None)
    if layer_col is not None and getattr(layer_col, 'collection', None) is not None:
        candidates.append(layer_col.collection)
    return scene_homes.home(context.scene, candidates)


def ordered_selected(context, kind=None):
    active = getattr(context, 'active_object', None)
    raw = list(getattr(context, 'selected_objects', ()))
    if active is not None and active not in raw:
        raw.insert(0, active)
    seen, out = set(), []
    for obj in ([o for o in raw if o is active] + [o for o in raw if o is not active]):
        if obj is not None and obj.session_uid not in seen and (kind is None or obj.type == kind):
            seen.add(obj.session_uid)
            out.append(obj)
    return out


def is_character_mesh(obj):
    return obj is not None and obj.type == 'MESH' and (
        bool(obj.get(LANDMARK_PROP)) or any(m.type == 'ARMATURE' for m in obj.modifiers)
    )


def select_exclusive(context, obj):
    layer = getattr(context, 'view_layer', None)
    if layer is None:
        return
    if obj.name not in layer.objects:
        layer.update()
    if obj.name not in layer.objects:
        return
    for other in layer.objects:
        other.select_set(other == obj, view_layer=layer)
    layer.objects.active = obj


def find_scalp_mesh(context, exclude=()):
    excl = {o.session_uid for o in exclude if o is not None}
    for obj in ordered_selected(context, 'MESH'):
        if obj.session_uid not in excl and not obj.get(PANEL_TAG):
            return obj
    return None


def _is_highlight_material(mat):
    if mat is None:
        return False
    return bool(mat.get(HIGHLIGHT_MAT_PROP)) or mat.name.startswith('AnimeHairHighlight')


def resolve_outline_ink_slot(obj):
    """Return ``(outline_mods, ink_slot)`` accurately resolved from Solidify ``material_offset``."""
    mesh = obj.data
    outline_mods = [m for m in obj.modifiers if m.type == 'SOLIDIFY' and m.material_offset > 0]
    if not outline_mods or not len(mesh.materials):
        return outline_mods, None
    used_slots = {p.material_index for p in mesh.polygons}
    max_slot = len(mesh.materials) - 1
    base_slot = min(used_slots) if used_slots else 0
    targets = {min(base_slot + m.material_offset, max_slot) for m in outline_mods}
    unused_targets = [s for s in sorted(targets, reverse=True) if s not in used_slots]
    ink_slot = unused_targets[0] if unused_targets else max(targets)
    return outline_mods, ink_slot


def assign_material_preserving_outline(obj, material):
    """Assign ``material`` to ``obj``, reusing highlight slots and preserving outline & multi-material slots."""
    mesh = obj.data
    outline_mods, ink_slot = resolve_outline_ink_slot(obj)
    non_ink_slots = [i for i in range(len(mesh.materials)) if i != ink_slot]
    used_slots = {p.material_index for p in mesh.polygons}

    existing_hl = next((i for i in non_ink_slots if _is_highlight_material(mesh.materials[i])), None)
    if existing_hl is not None:
        old_mat = mesh.materials[existing_hl]
        mesh.materials[existing_hl] = material
        if len(used_slots - ({ink_slot} if ink_slot is not None else set())) <= 1 and len(non_ink_slots) <= 1:
            for poly in mesh.polygons:
                poly.material_index = existing_hl
        obj.active_material_index = existing_hl
        if old_mat is not None and old_mat != material and old_mat.users == 0:
            bpy.data.materials.remove(old_mat)
        return existing_hl

    # On multi-material meshes, replace only the active non-ink slot without reassigning other faces.
    used_non_ink = used_slots - ({ink_slot} if ink_slot is not None else set())
    if len(non_ink_slots) > 1 and len(used_non_ink) > 1:
        active = obj.active_material_index
        slot = active if (0 <= active < len(mesh.materials) and active != ink_slot) else non_ink_slots[0]
        mesh.materials[slot] = material
        obj.active_material_index = slot
        return slot

    if ink_slot is not None:
        if len(mesh.materials) == 2 and mesh.materials[0] is None and ink_slot == 1:
            slot = 0
            mesh.materials[0] = material
        else:
            if len(mesh.materials) >= 32:
                raise RefusalError('Exceeded maximum of 32 material slots', code='VALIDATION')
            mesh.materials.append(None)
            for idx in range(len(mesh.materials) - 1, ink_slot, -1):
                mesh.materials[idx] = mesh.materials[idx - 1]
            mesh.materials[ink_slot] = material
            slot = ink_slot
            for poly in mesh.polygons:
                if poly.material_index >= ink_slot:
                    poly.material_index += 1
            new_ink_slot = ink_slot + 1
            new_offset = new_ink_slot if new_ink_slot == len(mesh.materials) - 1 else (new_ink_slot - slot)
            for mod in outline_mods:
                mod.material_offset = new_offset
    else:
        if len(mesh.materials) >= 32:
            raise RefusalError('Exceeded maximum of 32 material slots', code='VALIDATION')
        slot = len(mesh.materials)
        mesh.materials.append(material)

    for poly in mesh.polygons:
        poly.material_index = slot
    obj.active_material_index = slot
    return slot


def _plan_generic_wall_bmesh(
    wall_obj, thickness, root_taper, tip_taper, scalp_bvh, clearance_m, ref_center, enforce_clearance_fn,
):
    """Build thickened BMesh for an open artist-edited wall without mutating ``wall_obj``."""
    bm = bmesh.new()
    try:
        bm.from_mesh(wall_obj.data)
        if not bm.faces:
            raise RefusalError(f'Hair wall {wall_obj.name!r} has no faces to extrude', code='VALIDATION')
        boundary = [e for e in bm.edges if len(e.link_faces) == 1]
        if not boundary:
            raise RefusalError(
                f'Hair wall {wall_obj.name!r} is already a closed solid and cannot be thickened again',
                code='VALIDATION',
            )
        bm.normal_update()
        uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new('UVMap')
        vert_v = {lp.vert: float(lp[uv_layer].uv.y) for f in bm.faces for lp in f.loops}
        z_vals = [v.co.z for v in bm.verts]
        z_lo, z_span = min(z_vals), max(max(z_vals) - min(z_vals), 1e-4)
        orig_verts, orig_faces, back_map = list(bm.verts), list(bm.faces), {}
        for v in orig_verts:
            t_v = vert_v.get(v, 1.0 - (v.co.z - z_lo) / z_span)
            env = hmath.taper_envelope(t_v, root_taper=root_taper, tip_taper=tip_taper)
            n = v.normal.normalized() if v.normal.length > 1e-6 else Vector((0.0, -1.0, 0.0))
            half = 0.5 * float(thickness) * env
            v.co = v.co + n * half
            back_map[v] = bm.verts.new(v.co - n * (2.0 * half))
        for f in orig_faces:
            try:
                bf = bm.faces.new([back_map[v] for v in reversed(f.verts)])
            except ValueError:
                continue
            for lp, uv in zip(bf.loops, [tuple(lp[uv_layer].uv) for lp in reversed(f.loops)]):
                lp[uv_layer].uv = uv
        for e in boundary:
            v0, v1 = e.verts[0], e.verts[1]
            if v0 not in back_map or v1 not in back_map or not e.link_faces:
                continue
            f_ref = e.link_faces[0]
            uv0 = next((tuple(lp[uv_layer].uv) for lp in f_ref.loops if lp.vert is v0), (0.0, 0.0))
            uv1 = next((tuple(lp[uv_layer].uv) for lp in f_ref.loops if lp.vert is v1), (0.0, 1.0))
            try:
                rf = bm.faces.new((v0, v1, back_map[v1], back_map[v0]))
            except ValueError:
                continue
            for lp, uv in zip(rf.loops, (uv0, uv1, uv1, uv0)):
                lp[uv_layer].uv = uv
        if scalp_bvh is not None and clearance_m > 0.0:
            mw = wall_obj.matrix_world
            mesh_transform.bake(bm, mw)
            enforce_clearance_fn(bm, scalp_bvh, clearance_m, ref_center=ref_center)
            mesh_transform.bake(bm, mw.inverted())
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return bm
    except Exception:
        bm.free()
        raise


def plan_extrude_wall_object(
    wall_obj, *, thickness=0.018, profile='DIAMOND', root_taper=0.72, tip_taper=0.09,
    scalp_bvh=None, clearance_m=0.0025, ref_center=None, enforce_clearance_fn=None,
    tip_collapse=False, compact_profile=False, preserve_drawn_width=False,
    root_exempt_v=0.0, rigid_ring_clearance=False,
):
    """Validate & precompute E (Extrude Wall Thickness) for ``wall_obj`` without mutating it."""
    require_local_object(wall_obj, 'Hair wall')
    if wall_obj.type != 'MESH' or wall_obj.data is None or not len(wall_obj.data.polygons):
        raise RefusalError('Extrude Hair Wall requires a non-empty MESH object', code='VALIDATION')
    if float(thickness) <= 1e-6:
        raise RefusalError('Extrude Hair Wall requires positive thickness', code='VALIDATION')
    if any(m.type == 'ARMATURE' and (m.show_viewport or m.show_render) for m in wall_obj.modifiers):
        raise RefusalError(
            f'Hair wall {wall_obj.name!r} has an active Armature modifier; thicken before Pose Lock bake',
            code='VALIDATION',
        )
    meta = None
    meta_raw = wall_obj.get(WALL_META_PROP)
    if isinstance(meta_raw, str):
        try:
            meta = json.loads(meta_raw)
        except (ValueError, TypeError):
            meta = None
    if isinstance(meta, dict) and meta.get('thickened'):
        raise RefusalError(f'Hair wall {wall_obj.name!r} is already thickened', code='VALIDATION')

    mesh = wall_obj.data
    mw = wall_obj.matrix_world.copy()
    det = mw.to_3x3().determinant()
    if not math.isfinite(det) or abs(det) < 1e-8:
        raise RefusalError(f'Hair wall {wall_obj.name!r} has zero scale; apply positive scale first', code='VALIDATION')
    mw_inv = mw.inverted()
    if isinstance(meta, dict) and int(meta.get('n_u', 0)) * int(meta.get('n_v', 0)) == len(mesh.vertices):
        use_enhanced = any((tip_collapse, compact_profile, preserve_drawn_width, rigid_ring_clearance))
        try:
            world_pts = [tuple(mw @ v.co) for v in mesh.vertices]
            if use_enhanced:
                solid = hlock.extrude_wall_enhanced(
                    world_pts, int(meta['n_u']), int(meta['n_v']),
                    thickness=thickness, profile=profile, root_taper=root_taper, tip_taper=tip_taper,
                    cyclic_u=bool(meta.get('cyclic_u', False)), ref_center=ref_center,
                    tip_collapse=tip_collapse, compact_profile=compact_profile,
                    preserve_drawn_width=preserve_drawn_width,
                )
            else:
                solid = hmath.extrude_wall_data(
                    world_pts, int(meta['n_u']), int(meta['n_v']),
                    thickness=thickness, profile=profile, root_taper=root_taper, tip_taper=tip_taper,
                    cyclic_u=bool(meta.get('cyclic_u', False)), ref_center=ref_center,
                )
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from None
        return {
            'kind': 'grid', 'wall_obj': wall_obj, 'profile': profile, 'mw': mw, 'mw_inv': mw_inv,
            'local_verts': [tuple(mw_inv @ Vector(co)) for co in solid['verts']],
            'faces': solid['faces'], 'face_uvs': solid['face_uvs'],
            'meta': dict(meta, thickened=True, profile=profile, tip_collapsed=bool(solid.get('tip_collapsed', False))),
            'scalp_bvh': scalp_bvh, 'clearance_m': float(clearance_m), 'ref_center': ref_center,
            'root_exempt_v': float(root_exempt_v),
            'ring_groups': solid.get('ring_groups') if rigid_ring_clearance else None,
        }
    bm = _plan_generic_wall_bmesh(
        wall_obj, thickness, root_taper, tip_taper, scalp_bvh, clearance_m, ref_center, enforce_clearance_fn,
    )
    return {'kind': 'bmesh', 'wall_obj': wall_obj, 'profile': profile, 'bm': bm}


def discard_extrude_wall_plans(plans):
    for plan in plans:
        bm = plan.pop('bm', None)
        if bm is not None:
            bm.free()


def commit_extrude_wall_plan(plan, *, populate_mesh_fn, enforce_clearance_fn):
    """Apply a pre-validated wall thickening plan atomically."""
    wall_obj, profile = plan['wall_obj'], plan['profile']
    mesh = wall_obj.data
    if plan['kind'] == 'grid':
        populate_mesh_fn(mesh, plan['local_verts'], plan['faces'], plan['face_uvs'])
        if plan['scalp_bvh'] is not None and plan['clearance_m'] > 0.0:
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                mesh_transform.bake(bm, plan['mw'])
                enforce_clearance_fn(
                    bm, plan['scalp_bvh'], plan['clearance_m'], ref_center=plan['ref_center'],
                    root_exempt_v=plan.get('root_exempt_v', 0.0), ring_groups=plan.get('ring_groups'),
                )
                mesh_transform.bake(bm, plan['mw_inv'])
                bm.normal_update()
                bm.to_mesh(mesh)
            finally:
                bm.free()
        wall_obj[WALL_META_PROP] = json.dumps(plan['meta'], sort_keys=True)
    else:
        bm = plan.pop('bm')
        try:
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.shade_smooth()
        wall_obj[WALL_TAG] = True
        wall_obj[WALL_META_PROP] = json.dumps({'thickened': True, 'profile': profile}, sort_keys=True)
    return {'object': wall_obj.name, 'profile': profile, 'verts': len(mesh.vertices), 'faces': len(mesh.polygons)}
