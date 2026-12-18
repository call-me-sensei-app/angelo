# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernels for the Stylized Hair Toolkit scene-program verbs.

All operations run strictly on disposable staged IDs owned by ``StagedActionContext``
with atomic commit/rollback, strict refusal codes, and zero mutation of linked/read-only targets.
"""

import bpy

from . import (
    hair_pose_lock as pose_lock,
    hair_sculpt_core as core,
    hair_sculpt_extrude as extrude,
    hair_sculpt_live as hlive,
    hair_sculpt_profiles as hprof,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback, _set_initial_transform
from .anime_char_shaders import build_stylized_hair_highlight_material
from .hair_sculpt_spec import SCALP_REF_PROP, highlight_preset_params
from .program_names import current_name, name_created
from .refusal_codes import RefusalError


def _resolve_colliders(context, scalp_ref, extra_refs, depsgraph):
    """Resolve ``scalp_object`` + ``collision_objects`` into ``(scalp_obj, bvh, ref_center, radii)``."""
    scalp_obj = None
    colliders, seen = [], set()
    if scalp_ref is not None:
        scalp_obj = context.resolve(scalp_ref)
        _mesh(context, scalp_obj, readonly=True)
        colliders.append(scalp_obj)
        seen.add(scalp_obj.session_uid)
    for ref in extra_refs or ():
        c_obj = context.resolve(ref)
        _mesh(context, c_obj, readonly=True)
        if c_obj.session_uid not in seen:
            colliders.append(c_obj)
            seen.add(c_obj.session_uid)
    bvh = core.build_multi_world_bvh(colliders, depsgraph=depsgraph) if colliders else None
    frame_src = scalp_obj if scalp_obj is not None else (colliders[0] if colliders else None)
    wf = core.head_world_frame(frame_src, depsgraph=depsgraph) if frame_src is not None else None
    ref_center = wf['center'] if wf is not None else None
    radii = wf['radii'] if wf is not None else None
    return scalp_obj, bvh, ref_center, radii


def _register_created(context, obj, wanted_name, alias_raw, kind):
    context.add_object(obj, alias_raw)
    alias = ('$' + alias_raw) if alias_raw else None
    committed = name_created(context, obj, wanted_name, alias, bpy.data.objects.get)
    if committed != wanted_name:
        raise RefusalError(f'{kind} NAME_TAKEN: another object is named {wanted_name[:64]!r}', code='VALIDATION')
    return committed, alias


def apply_stylized_hair_panel(context, operation):
    """Build a curved 3D Drawing Panel guide shell anchored to optional ``head_object``."""
    params = operation['parameters']
    head_obj = None
    head_live_name = None
    depsgraph = None
    if params['head_object'] is not None:
        head_obj = context.resolve(params['head_object'])
        _mesh(context, head_obj, readonly=True)
        _update_stage(context)
        depsgraph = context.view_layer.depsgraph
        head_live_name = current_name(context.extras, params['head_object'], head_obj)

    panel_obj = core.build_panel_object(
        params['name'], params['preset'], head_obj=head_obj,
        side=params['side'], clearance_mm=params['clearance_mm'],
        width=params['width'], length=params['length'], arch=params['arch'],
        segments_u=params['segments_u'], segments_v=params['segments_v'],
        track_id=context.track_id, head_name=head_live_name, depsgraph=depsgraph,
    )
    if head_obj is None or params['preset'] == 'FREE_RIBBON':
        _set_initial_transform(panel_obj, params)
    committed, alias = _register_created(context, panel_obj, params['name'], params['alias'], 'stylized_hair_panel')
    _update_stage(context)
    return _readback(
        panel_obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        preset=params['preset'],
        side=params['side'],
        head_object=head_live_name,
        clearance_mm=float(params['clearance_mm']),
    )


def apply_stylized_hair_wall(context, operation):
    """Bridge 2+ guide curves/points (or 1 spine with single_spine_width) into a hair wall."""
    params = operation['parameters']
    if (params['curves'] or params['scalp_object'] is not None or params['collision_objects']
            or params['armature'] is not None):
        _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    curves_world = []
    curve_names = []
    for ref in params['curves']:
        c_obj = context.resolve(ref)
        if c_obj.type != 'CURVE':
            raise RefusalError(f'stylized_hair_wall curve reference {c_obj.name!r} is not a CURVE object',
                               code='VALIDATION')
        curves_world.append(core.sample_curve_world(c_obj, samples_v=params['samples_v']))
        curve_names.append(current_name(context.extras, ref, c_obj))
    for raw_pts in params['guide_points']:
        curves_world.append([(float(p[0]), float(p[1]), float(p[2])) for p in raw_pts])

    scalp_obj, scalp_bvh, ref_center, head_radii = _resolve_colliders(
        context, params['scalp_object'], params['collision_objects'], depsgraph,
    )

    arm_obj = None
    if params['armature'] is not None:
        arm_obj = context.resolve(params['armature'])
        if arm_obj.type != 'ARMATURE':
            raise RefusalError(f'stylized_hair_wall armature {arm_obj.name!r} is not an ARMATURE object',
                               code='VALIDATION')

    extras = []
    if abs(float(params['curl_turns'])) > 1e-4:
        extras.append({'kind': 'CURL', 'turns': float(params['curl_turns']),
                       'radius': float(params['curl_radius']), 'thin_crowded': True})
    if float(params['noise_amplitude']) > 1e-5:
        extras.append({'kind': 'NOISE', 'amplitude': float(params['noise_amplitude']),
                       'frequency': float(params['noise_frequency'])})
    custom_prof = params['profile_points'] if len(params['profile_points']) >= 3 else params['custom_profile']
    prof_mid = params['profile_mid_points'] if len(params['profile_mid_points']) >= 3 else None
    prof_tip = params['profile_tip_points'] if len(params['profile_tip_points']) >= 3 else None

    wall_kw = dict(
        samples_v=params['samples_v'], cyclic_u=params['cyclic_u'], auto_order=params['auto_order'],
        weld_radius=params['weld_radius'], clearance_m=float(params['clearance_mm']) * 0.001,
        extrude_thickness=params['extrude_thickness'], profile=params['profile'],
        root_taper=params['root_taper'], tip_taper=params['tip_taper'],
        tip_collapse=params['tip_collapse'], tip_collapse_start=params['tip_collapse_start'],
        preserve_drawn_width=params['preserve_drawn_width'], compact_profile=params['compact_profile'],
        close_top_pole=params['close_top_pole'], single_spine_width=params['single_spine_width'],
        roll_deg=params['roll_deg'], arch_ratio=params['arch_ratio'],
        root_exempt_v=params['root_exempt_v'], rigid_ring_clearance=params['rigid_ring_clearance'],
        crown_normal_mix=params['crown_normal_mix'], layer_name=params['layer_name'],
        custom_profile=custom_prof, profile_mid=prof_mid, profile_tip=prof_tip,
        extras=extras, split_end_v=params['split_end_v'], split_spread=params['split_spread'],
        loop_guide_zs=params['loop_guide_zs'],
    )
    wall_obj, info = core.build_wall_object(
        params['name'], curves_world, scalp_bvh=scalp_bvh, ref_center=ref_center,
        crown_normal_radii=head_radii, track_id=context.track_id, **wall_kw,
    )
    scalp_live = current_name(context.extras, params['scalp_object'], scalp_obj) if scalp_obj is not None else ''
    if scalp_obj is not None:
        wall_obj[SCALP_REF_PROP] = scalp_live
    mirror_committed = None
    if params['mirror_x']:
        cx = float(ref_center[0]) if ref_center is not None else 0.0
        m_curves = hprof.mirror_curves_x(curves_world, center_x=cx)
        m_kw = dict(wall_kw)
        if len(m_curves) == 1:
            m_kw['roll_deg'] = -float(m_kw['roll_deg'])
        m_name = params['name'][:54] + '_Mirror'
        m_obj, _m_info = core.build_wall_object(
            m_name, m_curves, scalp_bvh=scalp_bvh, ref_center=ref_center,
            crown_normal_radii=head_radii, track_id=context.track_id, **m_kw,
        )
        if scalp_obj is not None:
            m_obj[SCALP_REF_PROP] = scalp_live
        mirror_committed, _ma = _register_created(context, m_obj, m_name, None, 'stylized_hair_wall')
    if params['live'] and curve_names:
        col_names = [current_name(context.extras, r, context.resolve(r)) for r in params['collision_objects']]
        hlive.attach_live_recipe(
            wall_obj, curve_names, scalp_name=scalp_live, collision_names=col_names,
            mirror_x=bool(params['mirror_x']), mirror_partner=mirror_committed or '', live=True, params=wall_kw,
        )
    committed, alias = _register_created(context, wall_obj, params['name'], params['alias'], 'stylized_hair_wall')
    _update_stage(context)

    pose_receipt = None
    if params['unpose_to_rest']:
        def _stage_dg():
            _update_stage(context)
            return context.view_layer.depsgraph
        pose_receipt = pose_lock.unpose_object_to_rest(wall_obj, scalp_obj, arm_obj, eval_depsgraph=_stage_dg)

    extra = {'pose_lock': pose_receipt} if pose_receipt is not None else {}
    if mirror_committed:
        extra['mirror_object'] = mirror_committed
    if params['live'] and curve_names:
        extra['live'] = True
    return _readback(
        wall_obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        profile=params['profile'],
        uv_map='UVMap',
        **info,
        **extra,
    )


def apply_stylized_hair_braid(context, operation):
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

    _scalp_obj, scalp_bvh, ref_center, _radii = _resolve_colliders(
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
    committed, alias = _register_created(context, braid_obj, params['name'], params['alias'], 'stylized_hair_braid')
    _update_stage(context)
    return _readback(
        braid_obj, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        uv_map='UVMap',
        **info,
    )


def apply_stylized_hair_texture(context, obj, operation):
    from .hair_texture_ops import apply_texture
    _mesh(context, obj)
    try:
        receipt = apply_texture(obj, operation["parameters"], stage=context)
    except RefusalError:
        raise
    except ValueError as error:
        raise RefusalError(str(error), code="VALIDATION") from error
    return _readback(obj, operation, **receipt)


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
        slot = slot_index
        insert_before_ink = False
    elif len(non_ink_slots) > 1 and len(used_non_ink) > 1:
        active = obj.active_material_index
        slot = active if (0 <= active < len(mesh.materials) and active != ink_slot) else non_ink_slots[0]
        insert_before_ink = False
    elif ink_slot is not None:
        if len(mesh.materials) == 2 and mesh.materials[0] is None and ink_slot == 1:
            slot = 0
            insert_before_ink = False
        else:
            if len(mesh.materials) >= 32:
                raise RefusalError('stylized_hair_highlight exceeds maximum of 32 material slots', code='VALIDATION')
            slot = ink_slot
            insert_before_ink = True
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
        'hair_color': params['hair_color'],
        'tip_color': params['tip_color'],
        'shadow_color': params['shadow_color'],
        'highlight_color': params['highlight_color'],
        'projection_mode': params['projection_mode'],
        'head_center': head_center,
        'dome_height': dome_height,
        'strand_crevice_strength': float(params['strand_crevice_strength']),
    })
    for key in (
        'highlight_strength', 'band_height', 'band_width', 'comb_breakup',
        'comb_frequency', 'view_tilt', 'secondary_strength',
    ):
        if params[key] is not None:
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
        obj, operation,
        material=material.name,
        slot=slot,
        preset=params['preset'],
        projection_mode=params['projection_mode'],
        supported_engines='eevee_and_cycles',
        band_height=float(shader_params['band_height']),
        band_width=float(shader_params['band_width']),
        highlight_strength=float(shader_params['highlight_strength']),
        strand_crevice_strength=float(shader_params['strand_crevice_strength']),
    )


def apply_stylized_hair_spec(context, operation):
    """Build a declarative multi-layer hair assembly exclusively via Angelo's native tracers."""
    import hashlib
    import json
    from pathlib import Path

    from . import hair_sculpt_spec_runner as hrunner

    params = operation['parameters']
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
    spec['head_object'] = head_obj.name
    spec['anatomy_colliders'] = collider_names
    spec['cameras'] = cam_map
    if params.get('construction_method') is not None:
        spec['construction_method'] = params['construction_method']
    base_dir = Path(params['base_dir']) if params.get('base_dir') else Path('.')

    # Camera.view_frame uses scene aspect. A disposable stage starts in widescreen,
    # even for square plates. Scope the reference frame to this operation only.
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

    # Parent all generated locks cleanly under a named Empty root so the program commits atomically with Undo!
    root = context.track_id(bpy.data.objects.new(params['name'], None))
    root.empty_display_type = 'PLAIN_AXES'
    root.empty_display_size = 0.03
    committed, alias = _register_created(context, root, params['name'], params['alias'], 'stylized_hair_spec')
    created_names = []
    for o in all_built:
        o.parent = root
        context.add_object(o, None)
        child_name = name_created(context, o, o.name, None, bpy.data.objects.get)
        created_names.append(child_name)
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
        # Store directly on the staged root Empty so previews, commits, and Blender Undo stay 100% atomic.
        root['angelo_hair_spec_json'] = json.dumps(saved_spec, indent=2)
        root['angelo_hair_spec_sha256'] = spec_sha256
        if result.get('construction_method'):
            root['angelo_hair_construction_method'] = result['construction_method']
        root['angelo_hair_spec_audit'] = json.dumps({
            'construction_method': result.get('construction_method'),
            'paint_over_ready': bool(result.get('paint_over_ready', False)),
            'total_locks': audit['total_locks'],
            'total_tris': audit['total_tris'],
            'anatomy_intersecting_locks': audit['anatomy_intersecting_locks'],
            **quality,
        })
        persisted = True

    return _readback(
        root, operation,
        created=True,
        alias=alias,
        object=committed,
        name=committed,
        construction_method=result.get('construction_method'),
        paint_over_ready=bool(result.get('paint_over_ready', False)),
        spec_sha256=spec_sha256,
        persisted_on_root=persisted,
        total_locks=audit['total_locks'],
        total_tris=audit['total_tris'],
        layer_width_stats=audit['layer_width_stats'],
        preflight_violations=sum(len(v['violations']) for v in preflight.values()),
        anatomy_intersecting_locks=audit['anatomy_intersecting_locks'],
        boundary_edges=audit['native']['boundary_edges'],
        uv_degenerate_faces=audit['native']['uv_degenerate_faces'],
        created_objects=len(created_names),
        **quality,
    )
