# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged kernels for ``stylized_hair_braid``, ``stylized_hair_highlight``, and ``stylized_hair_spec``."""

import bpy

from . import hair_sculpt_core as core, hair_sculpt_extrude as extrude
from .action_budget import _update_stage
from .action_context import _mesh, _readback, _set_initial_transform
from .anime_char_shaders import build_stylized_hair_highlight_material
from .hair_sculpt_spec import highlight_preset_params
from .program_names import current_name, name_created
from .refusal_codes import RefusalError


def apply_stylized_hair_braid(context, operation, *, resolve_colliders, register_created):
    """Sweep a modular all-quad link-based braid array along a curve or inline guide points."""
    params = operation['parameters']
    if params['curve'] is not None or params['scalp_object'] is not None or params['collision_objects']:
        _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    if params['curve'] is not None:
        c_obj = context.resolve(params['curve'])
        if c_obj.type != 'CURVE':
            raise RefusalError(f'stylized_hair_braid curve {c_obj.name!r} is not a CURVE object', code='VALIDATION')
        spine_world = core.sample_curve_world(c_obj, samples_v=max(16, int(params['link_count']) * 2))
        has_custom_spine = True
    elif params['guide_points'] is not None:
        spine_world = [(float(p[0]), float(p[1]), float(p[2])) for p in params['guide_points']]
        has_custom_spine = True
    else:
        spine_world = [(0.0, 0.0, -0.45 * (i / 12.0)) for i in range(13)]
        has_custom_spine = False

    _scalp_obj, scalp_bvh, ref_center, _radii = resolve_colliders(
        context, params['scalp_object'], params['collision_objects'], depsgraph,
    )

    braid_obj, info = core.build_braid_object(
        params['name'], spine_world,
        link_count=params['link_count'], strands=params['strands'],
        width=params['width'], thickness=params['thickness'],
        twist_deg=params['twist_deg'], weave_tightness=params['weave_tightness'],
        root_taper=params['root_taper'], tip_taper=params['tip_taper'],
        profile=params['profile'], scalp_bvh=scalp_bvh,
        clearance_m=float(params['clearance_mm']) * 0.001,
        ref_center=ref_center, track_id=context.track_id,
    )
    if not has_custom_spine:
        _set_initial_transform(braid_obj, params)
    committed, alias = register_created(context, braid_obj, params['name'], params['alias'], 'stylized_hair_braid')
    _update_stage(context)
    return _readback(
        braid_obj, operation, created=True, alias=alias, object=committed, name=committed, uv_map='UVMap', **info,
    )


def apply_stylized_hair_highlight(context, obj, operation):
    """Build and assign an EEVEE Next + Cycles stylized anime hair highlight material on ``obj``."""
    mesh = _mesh(context, obj, slots=True)
    params = operation['parameters']
    slot_index = params['slot_index']
    outline_mods, ink_slot = extrude.resolve_outline_ink_slot(obj)
    used_slots = {p.material_index for p in mesh.polygons}
    non_ink_slots = [i for i in range(len(mesh.materials)) if i != ink_slot]
    used_non_ink = used_slots - ({ink_slot} if ink_slot is not None else set())

    if slot_index is not None and slot_index >= 0:
        if ink_slot is not None and slot_index >= ink_slot:
            raise RefusalError(
                f'stylized_hair_highlight slot_index {slot_index} would overwrite outline ink slot {ink_slot}',
                code='VALIDATION',
            )
        if slot_index > len(mesh.materials) or slot_index >= 32:
            raise RefusalError('stylized_hair_highlight slot_index must be existing or next append slot (< 32)',
                               code='VALIDATION')
        slot, insert_before_ink = slot_index, False
    elif len(non_ink_slots) > 1 and len(used_non_ink) > 1:
        active = obj.active_material_index
        slot = active if (0 <= active < len(mesh.materials) and active != ink_slot) else non_ink_slots[0]
        insert_before_ink = False
    elif len(non_ink_slots) == 1 and mesh.materials[non_ink_slots[0]] is not None and mesh.materials[non_ink_slots[0]].name.startswith(('StylizedHairHighlight', 'AnimeHairHighlight')):
        slot, insert_before_ink = non_ink_slots[0], False
    elif ink_slot is not None:
        if len(mesh.materials) == 2 and mesh.materials[0] is None and ink_slot == 1:
            slot, insert_before_ink = 0, False
        else:
            if len(mesh.materials) >= 32:
                raise RefusalError('stylized_hair_highlight exceeds maximum of 32 material slots', code='VALIDATION')
            slot, insert_before_ink = ink_slot, True
    else:
        slot = len(mesh.materials)
        if slot >= 32:
            raise RefusalError('stylized_hair_highlight exceeds maximum of 32 material slots', code='VALIDATION')
        insert_before_ink = False

    head_center = params['head_center']
    dome_height = float(params['dome_height'])
    if params['projection_mode'] == 'HEAD_DOME' and head_center is None:
        if len(mesh.vertices):
            world_co = [obj.matrix_world @ v.co for v in mesh.vertices]
            lo = [min(c[a] for c in world_co) for a in range(3)]
            hi = [max(c[a] for c in world_co) for a in range(3)]
            head_center = [0.5 * (lo[a] + hi[a]) for a in range(3)]
            dome_height = max(dome_height, hi[2] - lo[2])
        else:
            head_center = [0.0, 0.0, 0.0]

    shader_params = highlight_preset_params(params['preset'])
    shader_params.update({
        'hair_color': params['hair_color'], 'tip_color': params['tip_color'],
        'shadow_color': params['shadow_color'], 'highlight_color': params['highlight_color'],
        'projection_mode': params['projection_mode'], 'head_center': head_center,
        'dome_height': dome_height, 'strand_crevice_strength': float(params['strand_crevice_strength']),
    })
    for key in (
        'highlight_strength', 'band_height', 'band_width', 'comb_breakup',
        'comb_frequency', 'view_tilt', 'secondary_strength',
        'parallax_depth', 'parallax_layers', 'skin_bleed_strength',
        'skin_bleed_color', 'backlit_strength', 'ridge_safe_rim', 'shadow_softness',
    ):
        if params.get(key) is not None:
            shader_params[key] = params[key]
    material = build_stylized_hair_highlight_material(context, params['material_name'], shader_params)

    if insert_before_ink:
        mesh.materials.append(None)
        for idx in range(len(mesh.materials) - 1, ink_slot, -1):
            mesh.materials[idx] = mesh.materials[idx - 1]
        mesh.materials[ink_slot] = material
        for poly in mesh.polygons:
            if poly.material_index >= ink_slot:
                poly.material_index += 1
        new_ink_slot = ink_slot + 1
        new_offset = new_ink_slot if new_ink_slot == len(mesh.materials) - 1 else (new_ink_slot - slot)
        for mod in outline_mods:
            mod.material_offset = new_offset
    elif slot == len(mesh.materials):
        mesh.materials.append(material)
    else:
        mesh.materials[slot] = material

    if (slot_index is None or slot_index < 0 or len(mesh.materials) == 1) and len(used_non_ink) <= 1:
        for poly in mesh.polygons:
            poly.material_index = slot
    obj.active_material_index = slot

    return _readback(
        obj, operation, material=material.name, slot=slot, preset=params['preset'],
        projection_mode=params['projection_mode'], supported_engines='eevee_and_cycles',
        band_height=float(shader_params['band_height']), band_width=float(shader_params['band_width']),
        highlight_strength=float(shader_params['highlight_strength']),
        strand_crevice_strength=float(shader_params['strand_crevice_strength']),
        parallax_depth=float(shader_params.get('parallax_depth') or 0.0),
        parallax_layers=int(shader_params.get('parallax_layers') or 3),
        skin_bleed_strength=float(shader_params.get('skin_bleed_strength') or 0.0),
        backlit_strength=float(shader_params.get('backlit_strength') or 0.0),
        ridge_safe_rim=bool(shader_params.get('ridge_safe_rim', True)),
        shadow_softness=float(shader_params.get('shadow_softness') or 0.035),
    )


def apply_stylized_hair_spec(context, operation, *, register_created):
    """Build a declarative multi-layer hair assembly exclusively via Angelo's native tracers."""
    import hashlib
    import json
    from pathlib import Path

    from . import hair_sculpt_spec_runner as hrunner

    params = operation['parameters']
    if params.get('patch_ops') and params.get('target_root') is not None:
        from .hair_lock_patch import apply_staged_hair_spec_patch
        return apply_staged_hair_spec_patch(context, operation)
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph

    head_obj = context.resolve(params['head_object'])
    _mesh(context, head_obj, readonly=True)
    collider_names = [head_obj.name]
    live_colliders = [current_name(context.extras, params['head_object'], head_obj)]
    seen_uids = {head_obj.session_uid}
    for ref in params['anatomy_colliders']:
        c_obj = context.resolve(ref)
        _mesh(context, c_obj, readonly=True)
        if c_obj.session_uid not in seen_uids:
            collider_names.append(c_obj.name)
            live_colliders.append(current_name(context.extras, ref, c_obj))
            seen_uids.add(c_obj.session_uid)

    cam_map, live_cameras = {}, {}
    for vk, cref in zip(params['camera_views'], params['cameras']):
        cam_obj = context.resolve(cref)
        if cam_obj.type != 'CAMERA':
            raise RefusalError(f'stylized_hair_spec camera {cam_obj.name!r} is not a CAMERA object', code='VALIDATION')
        cam_map[str(vk)] = cam_obj.name
        live_cameras[str(vk)] = current_name(context.extras, cref, cam_obj)

    spec = json.loads(params['spec_json'])
    spec['head_object'], spec['anatomy_colliders'], spec['cameras'] = head_obj.name, collider_names, cam_map
    if params.get('construction_method') is not None:
        spec['construction_method'] = params['construction_method']
    base_dir = Path(params['base_dir']) if params.get('base_dir') else Path('.')

    render = context.scene.render
    prior_frame = render.resolution_x, render.resolution_y, render.pixel_aspect_x, render.pixel_aspect_y
    try:
        render.resolution_x, render.resolution_y = int(spec.get('img_w', 512)), int(spec.get('img_h', 512))
        render.pixel_aspect_x = render.pixel_aspect_y = 1.0
        result = hrunner.build_hair_from_spec(
            spec, base_dir, context.scene, depsgraph=depsgraph, track_id=context.track_id, link_collections=False,
        )
    finally:
        render.resolution_x, render.resolution_y, render.pixel_aspect_x, render.pixel_aspect_y = prior_frame
    all_built = [o for objs in result['built_by_layer'].values() for o in objs] + list(result.get('accessory_objs') or ())
    if not all_built:
        raise RefusalError('stylized_hair_spec produced zero hair objects', code='VALIDATION')

    root = context.track_id(bpy.data.objects.new(params['name'], None))
    root.empty_display_type, root.empty_display_size = 'PLAIN_AXES', 0.03
    committed, alias = register_created(context, root, params['name'], params['alias'], 'stylized_hair_spec')
    created_names = []
    for o in all_built:
        o.parent = root
        context.add_object(o, None)
        created_names.append(name_created(context, o, o.name, None, bpy.data.objects.get))
    _update_stage(context)

    audit = hrunner.audit_spec_build(context.scene, result, depsgraph=context.view_layer.depsgraph)
    from . import hair_sculpt_spec_deep_audit as hdeep
    audit.update(hdeep.audit_built_hair_geometry(result, spec))
    hdeep.annotate_observed_and_viewport_links(audit, result['built_by_layer'], inferred_locks=audit.get('inferred_locks', ()))
    preflight = hrunner.preflight_spec_widths(spec)
    saved_spec = dict(spec, head_object=live_colliders[0], anatomy_colliders=live_colliders, cameras=live_cameras)
    spec_sha256 = hashlib.sha256(json.dumps(saved_spec, sort_keys=True).encode('utf-8')).hexdigest()
    quality_fields = ('hard_gates', 'silhouette_smoothness', 'silhouette_fairing', 'mask_warnings')
    quality = {key: audit[key] for key in quality_fields if key in audit}
    rw = audit.get('all_layer_root_widths') or {}
    hu = audit.get('hidden_undersides') or {}
    quality['deep_hair_audit'] = {
        'pinched_roots': int(rw.get('pinched_count', 0)), 'min_root_width_mm': rw.get('min_root_width_mm', 0.0),
        'hollow_undersides': int(hu.get('hollow_underside_count', 0)), 'inferred_locks': len(audit.get('inferred_locks', ())),
    }
    persisted = False
    if params.get('persist_datablock', True):
        root['angelo_hair_spec_json'] = json.dumps(saved_spec, indent=2)
        root['angelo_hair_spec_sha256'] = spec_sha256
        if result.get('construction_method'):
            root['angelo_hair_construction_method'] = result['construction_method']
        root['angelo_hair_spec_audit'] = json.dumps({
            'construction_method': result.get('construction_method'),
            'paint_over_ready': bool(result.get('paint_over_ready', False)),
            'total_locks': audit['total_locks'], 'total_tris': audit['total_tris'],
            'anatomy_intersecting_locks': audit['anatomy_intersecting_locks'], **quality,
        })
        persisted = True

    return _readback(
        root, operation, created=True, alias=alias, object=committed, name=committed,
        construction_method=result.get('construction_method'),
        paint_over_ready=bool(result.get('paint_over_ready', False)),
        spec_sha256=spec_sha256, persisted_on_root=persisted,
        total_locks=audit['total_locks'], total_tris=audit['total_tris'],
        layer_width_stats=audit['layer_width_stats'],
        preflight_violations=sum(len(v['violations']) for v in preflight.values()),
        anatomy_intersecting_locks=audit['anatomy_intersecting_locks'],
        boundary_edges=audit['native']['boundary_edges'],
        uv_degenerate_faces=audit['native']['uv_degenerate_faces'],
        created_objects=len(created_names), **quality,
    )
