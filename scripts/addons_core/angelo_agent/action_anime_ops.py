# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernels for the 6 anime & stylized 3D production ops.

All operations run strictly on disposable staged IDs owned by ``StagedActionContext``
and commit atomically with full rollback/Undo support across Metal, Vulkan and OpenGL.
"""

import math

import bpy
from mathutils import Matrix, Vector

from . import material_display_sync
from .action_anime_helpers import (
    build_hair_curve, build_hair_mesh, ellipsoid_normal, fit_ellipsoid, hair_spine_and_scale,
    populate_proxy_mesh, proxy_matches_ellipsoid, unique_object_name, vertex_group_weights,
)
from .action_anime_shaders import STYLE_ENGINES, build_cel_shader, build_ink_outline_material
from .action_budget import _modifier_bound
from .action_camera_light_spec import look_at_euler
from .action_context import _mesh, _readback, _set_initial_transform
from .action_object_management import MASTER_COLLECTION
from .anime_bone_normals import (
    BONE_NORMALS_ATTR_NAME, BONE_NORMALS_MOD_NAME, configure_bone_radial_modifier,
    create_or_update_bone_normal_origin, find_owned_bone_normal_origin, resolve_bone_radial_ellipsoid,
)
from .studios.puppet_25d.camera_flatten_nodes import socket_id_map
from .program_names import NAMED, committed_name, current_name, name_created
from .refusal_codes import RefusalError


def _outline_modifiers(obj):
    return [m for m in obj.modifiers if m.type == 'SOLIDIFY' and m.material_offset > 0]


def apply_anime_cel_shader(context, obj, operation):
    """Build and assign a 2/3-band cel/toon material on a staged mesh."""
    mesh = _mesh(context, obj, slots=True)
    params = operation['parameters']
    slot_index = params['slot_index']
    outline_mods = _outline_modifiers(obj)
    ink_slot = (len(mesh.materials) - 1) if (outline_mods and len(mesh.materials) > 0) else None

    if slot_index is not None and slot_index >= 0:
        if ink_slot is not None and slot_index >= ink_slot:
            raise RefusalError(
                f'anime_cel_shader slot_index {slot_index} would overwrite or displace outline ink slot '
                f'{ink_slot}; omit slot_index to insert before the ink slot',
                code='VALIDATION',
            )
        if slot_index > len(mesh.materials) or slot_index >= 32:
            raise RefusalError('anime_cel_shader slot_index must be existing or next append slot (< 32)',
                               code='VALIDATION')
        slot = slot_index
        insert_before_ink = False
    elif ink_slot is not None:
        if len(mesh.materials) == 2 and mesh.materials[0] is None:
            slot = 0
            insert_before_ink = False
        else:
            if len(mesh.materials) >= 32:
                raise RefusalError('anime_cel_shader exceeds maximum of 32 material slots', code='VALIDATION')
            slot = ink_slot
            insert_before_ink = True
    else:
        slot = len(mesh.materials)
        if slot >= 32:
            raise RefusalError('anime_cel_shader exceeds maximum of 32 material slots', code='VALIDATION')
        insert_before_ink = False

    material = context.track_id(bpy.data.materials.new(params['material_name']))
    nodes_count, links_count = build_cel_shader(context, material, params)
    material_display_sync.sync(material, material_display_sync.CREATED)
    if insert_before_ink:
        ink_mat = mesh.materials[ink_slot]
        mesh.materials.append(ink_mat)
        mesh.materials[ink_slot] = material
        new_ink_slot = ink_slot + 1
        for mod in outline_mods:
            mod.material_offset = new_ink_slot
    elif slot == len(mesh.materials):
        mesh.materials.append(material)
    else:
        mesh.materials[slot] = material

    if slot_index is None or slot_index < 0 or len(mesh.materials) == 1:
        for poly in mesh.polygons:
            poly.material_index = slot
    obj.active_material_index = slot

    style = params['style']
    supported_engines = STYLE_ENGINES[style]
    extra = {'supported_engines': supported_engines}
    if supported_engines == 'eevee_only' and context.scene.render.engine == 'CYCLES':
        extra['engine_warning'] = (
            f"style {style!r} uses EEVEE-only shader nodes and will not render accurately in CYCLES; "
            f"use style='CYCLES_TOON' or switch render.engine to BLENDER_EEVEE"
        )
    rs_val, bl_val = params.get('ridge_safe_rim'), params.get('backlit_strength')
    return _readback(
        obj, operation, material=material.name, slot=slot, style=style, bands=params['bands'],
        nodes=nodes_count, links=links_count, has_rim=float(params['rim_strength']) > 1e-6,
        ridge_safe_rim=bool(style == 'TOUMEIKAN') if rs_val is None else bool(rs_val),
        backlit_strength=float(0.45 if style == 'TOUMEIKAN' else 0.0) if bl_val is None else float(bl_val),
        has_hair_specular=bool(params['hair_specular']), has_texture=params['base_texture'] is not None, **extra,
    )


def apply_anime_outline(context, obj, operation):
    """Add an inverted-hull Solidify outline + backface-culled shadowless ink material."""
    mesh = _mesh(context, obj, slots=True)
    params = operation['parameters']
    vg_name = params['vertex_group']
    if vg_name is not None and obj.vertex_groups.get(vg_name) is None:
        raise RefusalError(f'anime_outline vertex_group {vg_name!r} does not exist on target mesh',
                           code='VALIDATION')

    base_label = current_name(context.extras, operation['target'], obj)
    mod_name = params['modifier_name'] or 'AnimeOutline'
    existing_mod = obj.modifiers.get(mod_name)
    if existing_mod is not None and existing_mod.type != 'SOLIDIFY':
        raise RefusalError(f'anime_outline modifier {mod_name!r} already exists with type {existing_mod.type}',
                           code='VALIDATION')
    if existing_mod is None and len(obj.modifiers) >= 16:
        raise RefusalError('anime_outline exceeds maximum of 16 modifiers', code='VALIDATION')

    mat_name = params['material_name'] or (base_label[:52] + '_InkOutline')
    reuse_ink_slot = (
        existing_mod is not None
        and existing_mod.material_offset > 0
        and len(mesh.materials) >= 2
        and all(p.material_index != len(mesh.materials) - 1 for p in mesh.polygons)
    )
    if not reuse_ink_slot:
        slots_after_pad = max(1, len(mesh.materials))
        if slots_after_pad >= 32:
            raise RefusalError('anime_outline exceeds maximum of 32 material slots', code='VALIDATION')

    ink_mat = build_ink_outline_material(context, mat_name, params['color'])
    if reuse_ink_slot:
        ink_slot = len(mesh.materials) - 1
        mesh.materials[ink_slot] = ink_mat
    else:
        if len(mesh.materials) == 0:
            mesh.materials.append(None)  # Keep original faces on slot 0 so they do not turn solid ink.
        ink_slot = len(mesh.materials)
        mesh.materials.append(ink_mat)

    mod = existing_mod if existing_mod is not None else obj.modifiers.new(mod_name, 'SOLIDIFY')
    # Negative thickness with offset=-1.0 extrudes outward along +normal while flipping shell normals inward.
    even_offset = (not bool(obj.get('angelo_hair_wall'))) if params['even_offset'] is None else bool(params['even_offset'])
    t_clamp = float(params['thickness_clamp'])
    mod.thickness, mod.offset, mod.use_flip_normals, mod.use_rim = -float(params['thickness']), -1.0, True, False
    mod.use_even_offset, mod.material_offset = even_offset, ink_slot
    if hasattr(mod, 'thickness_clamp'):
        mod.thickness_clamp = t_clamp
    if vg_name is not None:
        mod.vertex_group, mod.thickness_vertex_group = vg_name, float(params['thickness_factor'])
    else:
        mod.vertex_group = ''

    _modifier_bound(context, obj, prospective=True)
    return _readback(
        obj, operation, modifier=mod.name, material=ink_mat.name, ink_slot=ink_slot,
        thickness=float(params['thickness']), offset=-1.0, use_flip_normals=True,
        use_even_offset=even_offset, thickness_clamp=t_clamp, backface_culling=True, vertex_group=vg_name,
    )


def apply_anime_face_normals(context, obj, operation):
    """Transfer smooth ellipsoidal normals to a face mesh via live DATA_TRANSFER or direct custom-normal bake."""
    mesh = _mesh(context, obj)
    params = operation['parameters']
    vg_name = params['vertex_group']
    weights = None
    if vg_name is not None:
        vg = obj.vertex_groups.get(vg_name)
        if vg is None:
            raise RefusalError(f'anime_face_normals vertex_group {vg_name!r} does not exist on target mesh',
                               code='VALIDATION')
        weights = vertex_group_weights(mesh, vg.index)

    mode = str(params.get('mode') or 'DATA_TRANSFER').upper()
    if mode == 'BONE_RADIAL' and params['apply']:
        raise RefusalError(
            "anime_face_normals mode='BONE_RADIAL' creates a live deformation-immune Geometry Nodes modifier "
            "and cannot be statically baked with apply=True; pass apply=False for live bone-radial normals, "
            "or mode='DATA_TRANSFER' with apply=True for static baked custom split normals.", code='VALIDATION',
        )
    explicit_arm = None
    if params.get('armature') is not None:
        explicit_arm = context.resolve(params['armature'])
        if explicit_arm.type != 'ARMATURE':
            raise RefusalError('anime_face_normals armature must resolve to an ARMATURE object', code='VALIDATION')
    if mode == 'BONE_RADIAL':
        center, radii = resolve_bone_radial_ellipsoid(
            obj, mesh, weights, params['center'], params['radii'],
            armature=explicit_arm, bone_name=params.get('bone_name') or '', scene=context.scene,
        )
    else:
        center, radii = fit_ellipsoid(mesh, weights, params['center'], params['radii'])
    mix_factor = float(params['mix_factor'])
    mesh.shade_smooth()

    if mode == 'BONE_RADIAL':
        mod_name = params['modifier_name'] or BONE_NORMALS_MOD_NAME
        existing_mod = obj.modifiers.get(mod_name)
        if existing_mod is not None and existing_mod.type != 'NODES':
            raise RefusalError(f'anime_face_normals modifier {mod_name!r} already exists with type {existing_mod.type}', code='VALIDATION')
        if existing_mod is None and len(obj.modifiers) >= 16:
            raise RefusalError('anime_face_normals exceeds maximum of 16 modifiers', code='VALIDATION')
        existing_origin = find_owned_bone_normal_origin(obj, mod_name=mod_name)
        origin_obj, arm_name, bone_name = create_or_update_bone_normal_origin(
            context, obj, center, armature=explicit_arm, bone_name=params.get('bone_name') or '',
            origin_offset=params.get('origin_offset') or (0.0, 0.0, 0.0),
            existing_origin=existing_origin, strict_bone=bool(params.get('bone_name')),
        )
        if existing_origin is not None and origin_obj == existing_origin:
            committed_origin = committed_name(context.extras, origin_obj) if origin_obj in context.owned_ids else origin_obj.name
        else:
            committed_origin = name_created(context, origin_obj, origin_obj.name, None, bpy.data.objects.get)
        mod = configure_bone_radial_modifier(
            obj, origin_obj=origin_obj, radii=radii, mix_factor=mix_factor, mask_vg=vg_name or '',
            store_smooth_rim=bool(params.get('store_smooth_rim', True)), mod_name=mod_name, context=context,
        )
        sids = list(socket_id_map(mod.node_group).values())
        context.extras.setdefault('v330_gn_inputs', {}).setdefault(operation['target'], {})[mod.name] = {'sids': sids, 'toggles': {}}
        _modifier_bound(context, obj, prospective=True)
        return _readback(
            obj, operation, applied=False, mode='BONE_RADIAL', modifier=mod.name, origin_object=committed_origin,
            armature=arm_name, bone_name=bone_name,
            smooth_rim_attribute=BONE_NORMALS_ATTR_NAME if params.get('store_smooth_rim', True) else None,
            center=center, radii=radii, mix_factor=mix_factor, vertex_group=vg_name,
        )

    mod_name = params['modifier_name'] or 'AnimeFaceNormals'
    existing_mod = obj.modifiers.get(mod_name)

    if params['apply']:
        orig_normals = [Vector(cn.vector) for cn in mesh.corner_normals]
        vert_ellip = [ellipsoid_normal(v.co, center, radii) for v in mesh.vertices]
        loop_normals = []
        for loop_idx, loop in enumerate(mesh.loops):
            vi = loop.vertex_index
            w = mix_factor if weights is None else mix_factor * weights[vi]
            if w <= 1e-6:
                blended = orig_normals[loop_idx]
            elif w >= 1.0 - 1e-6:
                blended = vert_ellip[vi]
            else:
                blended = orig_normals[loop_idx] * (1.0 - w) + vert_ellip[vi] * w
                blended = blended.normalized() if blended.length > 1e-8 else vert_ellip[vi]
            loop_normals.append((float(blended.x), float(blended.y), float(blended.z)))
        mesh.normals_split_custom_set(loop_normals)
        removed_mod = None
        if existing_mod is not None and existing_mod.type == 'DATA_TRANSFER':
            old_proxy = existing_mod.object
            obj.modifiers.remove(existing_mod)
            removed_mod = mod_name
            if (old_proxy is not None and old_proxy in context.owned_ids
                    and old_proxy not in context.objects.values()
                    and old_proxy not in context.aliases.values()
                    and old_proxy.name in context.collection.objects):
                old_name = committed_name(context.extras, old_proxy)
                context.collection.objects.unlink(old_proxy)
                context.extras.get(NAMED, {}).pop(old_name, None)
        return _readback(
            obj, operation,
            applied=True,
            custom_normals=bool(mesh.has_custom_normals),
            removed_modifier=removed_mod,
            center=center,
            radii=radii,
            mix_factor=mix_factor,
            vertex_group=vg_name,
        )

    if existing_mod is not None and existing_mod.type != 'DATA_TRANSFER':
        raise RefusalError(f'anime_face_normals modifier {mod_name!r} already exists with type {existing_mod.type}',
                           code='VALIDATION')
    if existing_mod is None and len(obj.modifiers) >= 16:
        raise RefusalError('anime_face_normals exceeds maximum of 16 modifiers', code='VALIDATION')

    old_proxy = existing_mod.object if existing_mod is not None else None
    if (old_proxy is not None and old_proxy in context.owned_ids
            and old_proxy.type == 'MESH' and old_proxy.data in context.owned_ids
            and old_proxy.name in context.collection.objects):
        populate_proxy_mesh(old_proxy.data, center, radii)
        proxy_obj = old_proxy
        committed_proxy = committed_name(context.extras, proxy_obj)
    elif old_proxy is not None and old_proxy not in context.owned_ids:
        if proxy_matches_ellipsoid(old_proxy, center, radii):
            proxy_obj = old_proxy
            committed_proxy = old_proxy.name
        else:
            raise RefusalError(
                f'anime_face_normals modifier {mod_name!r} already references live proxy {old_proxy.name!r} '
                f'with different geometry; delete the old proxy first, use apply=true to bake and remove '
                f'the modifier, or choose a different modifier_name',
                code='VALIDATION',
            )
    else:
        base_label = current_name(context.extras, operation['target'], obj)
        proxy_label = unique_object_name(context, base_label[:50] + '_NormalProxy')
        proxy_mesh = context.track_id(bpy.data.meshes.new(proxy_label))
        populate_proxy_mesh(proxy_mesh, center, radii)
        proxy_obj = context.track_id(bpy.data.objects.new(proxy_label, proxy_mesh))
        proxy_obj.parent = obj
        proxy_obj.matrix_parent_inverse = Matrix.Identity(4)
        proxy_obj.location = (0.0, 0.0, 0.0)
        proxy_obj.rotation_euler = (0.0, 0.0, 0.0)
        proxy_obj.scale = (1.0, 1.0, 1.0)
        proxy_obj.hide_viewport = True
        proxy_obj.hide_render = True
        proxy_obj.display_type = 'WIRE'
        context.add_object(proxy_obj)
        committed_proxy = name_created(context, proxy_obj, proxy_label, None, bpy.data.objects.get)

    mod = existing_mod if existing_mod is not None else obj.modifiers.new(mod_name, 'DATA_TRANSFER')
    mod.object = proxy_obj
    mod.use_object_transform = True
    mod.use_loop_data = True
    mod.data_types_loops = {'CUSTOM_NORMAL'}
    mod.loop_mapping = 'POLYINTERP_NEAREST'
    mod.mix_factor = mix_factor
    mod.vertex_group = vg_name or ''
    _modifier_bound(context, obj, prospective=True)
    return _readback(
        obj, operation,
        applied=False,
        modifier=mod.name,
        proxy_object=committed_proxy,
        center=center,
        radii=radii,
        mix_factor=mix_factor,
        vertex_group=vg_name,
    )


def _validate_lineart_collection(context, col_name):
    if col_name is None or col_name == MASTER_COLLECTION:
        return MASTER_COLLECTION
    known = set(context.extras.get('scene_collections', ())) | {MASTER_COLLECTION}
    created = set(context.extras.get('created_collections', ()))
    linked = set(context.extras.get('linked_collections', ()))
    if col_name in linked:
        raise RefusalError(
            f'anime_lineart LINKED: {col_name[:64]!r} comes from a library; choose a local collection of the bound scene',
            code='VALIDATION',
        )
    if col_name not in known and col_name not in created:
        raise RefusalError(
            'anime_lineart COLLECTION_NOT_FOUND: no collection of the bound scene is named ' + repr(col_name[:64]),
            code='VALIDATION',
        )
    return col_name


def apply_anime_lineart(context, operation):
    """Create a Blender 5.3 Grease Pencil v3 object with a configured LINEART ink modifier."""
    params = operation['parameters']
    source_type = params['source_type']
    source_obj = None
    col_name = None
    if source_type == 'OBJECT':
        source_obj = context.resolve(operation['target'])
        if source_obj.type != 'MESH':
            raise RefusalError('anime_lineart with source_type OBJECT requires a staged mesh target', code='VALIDATION')
    else:
        if operation['target'] not in getattr(context, 'scene_handles', ()):
            raise RefusalError('anime_lineart with source_type COLLECTION/SCENE requires the scene handle as target',
                               code='VALIDATION')
        if source_type == 'COLLECTION':
            col_name = _validate_lineart_collection(context, params['collection'])

    gp_data = context.track_id(bpy.data.grease_pencils.new(params['name']))
    layer = gp_data.layers.new('Lines', set_active=True)
    layer.frames.new(min(context.scene.frame_start, context.scene.frame_current))

    gp_mat = context.track_id(bpy.data.materials.new(params['name'][:56] + '_Ink'))
    bpy.data.materials.create_gpencil_data(gp_mat)
    gp_mat.grease_pencil.show_stroke = True
    gp_mat.grease_pencil.show_fill = False
    gp_mat.grease_pencil.color = tuple(params['color'])
    material_display_sync.sync(gp_mat, material_display_sync.CREATED)
    gp_data.materials.append(gp_mat)

    gp_obj = context.track_id(bpy.data.objects.new(params['name'], gp_data))
    context.add_object(gp_obj, params['alias'])
    alias = ('$' + params['alias']) if params['alias'] else None
    committed = name_created(context, gp_obj, params['name'], alias, bpy.data.objects.get)
    if committed != params['name']:
        raise RefusalError('anime_lineart NAME_TAKEN: another object is named ' + repr(params['name'][:64]),
                           code='VALIDATION')

    la = gp_obj.modifiers.new('LineArt', 'LINEART')
    la.source_type = source_type
    if source_type == 'OBJECT':
        la.source_object = source_obj
    elif source_type == 'COLLECTION':
        la.source_collection = context.collection
        context.extras.setdefault('lineart_collections', {})[committed] = col_name
    la.target_layer = layer.name
    la.target_material = gp_mat
    radius = min(1.0, max(0.0001, float(params['thickness']) * 0.0005))
    la.radius = radius
    la.crease_threshold = math.radians(float(params['crease_threshold']))
    la.use_contour = bool(params['use_contour'])
    la.use_crease = bool(params['use_crease'])
    la.use_material = bool(params['use_material'])
    la.use_edge_mark = bool(params['use_edge_mark'])

    return _readback(
        gp_obj, operation,
        created=True,
        alias=alias, object=committed, name=committed, modifier=la.name, material=gp_mat.name,
        source_type=source_type, thickness=float(params['thickness']), radius=radius,
        crease_threshold_deg=float(params['crease_threshold']),
    )


def apply_anime_hair_strand(context, operation):
    """Generate a stylized tapered anime hair lock as an all-quad UV-mapped mesh or editable curve."""
    params = operation['parameters']
    spine, scales = hair_spine_and_scale(params)
    data = (build_hair_mesh(context, params, spine, scales) if params['convert_to_mesh']
            else build_hair_curve(context, params, spine, scales))
    obj = context.track_id(bpy.data.objects.new(params['name'], data))
    _set_initial_transform(obj, params)
    context.add_object(obj, params['alias'])
    alias = ('$' + params['alias']) if params['alias'] else None
    committed = name_created(context, obj, params['name'], alias, bpy.data.objects.get)
    if committed != params['name']:
        raise RefusalError('anime_hair_strand NAME_TAKEN: another object is named ' + repr(params['name'][:64]), code='VALIDATION')
    return _readback(
        obj, operation, created=True, alias=alias, object=committed, name=committed,
        profile=params['profile'], segments=len(spine) - 1,
        convert_to_mesh=bool(params['convert_to_mesh']), uv_map='UVMap' if params['convert_to_mesh'] else None,
    )


def _find_staged_light(context, wanted_name):
    for obj in context.collection.objects:
        if obj.type == 'LIGHT' and obj in context.owned_ids and committed_name(context.extras, obj) == wanted_name:
            return obj
    return None


def apply_anime_lighting(context, operation):
    """Create a crisp 3-point stylized anime light rig and optionally configure scene color management."""
    if operation['target'] not in getattr(context, 'scene_handles', ()):
        raise RefusalError('anime_lighting edits the bound scene: pass the scene handle as target', code='VALIDATION')
    params = operation['parameters']
    prefix = params['prefix']
    specs = (
        (f'{prefix}_KeyLight', (4.0, -4.0, 6.0), params['key_energy'], params['key_color'], math.radians(float(params['key_angle_deg'])), True),
        (f'{prefix}_FillLight', (-4.5, -3.0, 2.5), params['fill_energy'], params['fill_color'], math.radians(30.0), False),
        (f'{prefix}_RimLight', (-3.0, 4.5, 3.5), params['rim_energy'], params['rim_color'], math.radians(5.0), False),
    )
    created_names = []
    for base_name, loc, energy, color, angle, use_shadow in specs:
        existing = _find_staged_light(context, base_name)
        if existing is not None and existing.data in context.owned_ids:
            light_data, light_obj = existing.data, existing
            light_data.type = 'SUN'
            committed = base_name
        else:
            light_data = context.track_id(bpy.data.lights.new(base_name, 'SUN'))
            light_obj = context.track_id(bpy.data.objects.new(base_name, light_data))
        light_data.energy, light_data.color = float(energy), tuple(float(c) for c in color)
        light_data.angle, light_data.use_shadow = float(angle), bool(use_shadow)
        light_obj.location, light_obj.rotation_mode = loc, 'XYZ'
        light_obj.rotation_euler = look_at_euler(loc, (0.0, 0.0, 1.0))
        if existing is None or existing.data not in context.owned_ids:
            context.add_object(light_obj)
            committed = name_created(context, light_obj, base_name, None, bpy.data.objects.get)
            if committed != base_name:
                raise RefusalError(
                    f'anime_lighting NAME_TAKEN: light {base_name!r} already exists; delete existing {prefix!r} lights first or choose a different prefix',
                    code='VALIDATION',
                )
        created_names.append(committed)

    wanted_vt = params['view_transform']
    if wanted_vt is not None:
        try:
            context.scene.view_settings.view_transform = wanted_vt
        except (TypeError, ValueError) as error:
            raise RefusalError(f'anime_lighting view_transform {wanted_vt!r} is unavailable in this OCIO configuration: {error}', code='UNSUPPORTED') from None
        if context.scene.view_settings.view_transform != wanted_vt:
            raise RefusalError(f'anime_lighting could not retain view_transform {wanted_vt!r}', code='UNSUPPORTED')

    return {
        'kind': 'anime_lighting', 'target': operation['target'], 'lights': created_names,
        'key_angle_deg': float(params['key_angle_deg']),
        'view_transform': context.scene.view_settings.view_transform, 'look': context.scene.view_settings.look,
    }
