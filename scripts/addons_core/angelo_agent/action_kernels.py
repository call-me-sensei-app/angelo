# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Public typed-kernel entry point, exclusively for disposable staged IDs.

The executor API remains here. Context/ownership, evaluation budgets, closed
node graphs and concrete domain actions live in explicit sibling modules.
Allocated IDs stay journaled for executor rollback/commit; no kernel resolves
global names, applies/deletes modifiers or touches filesystem/network resources."""

import bpy
from .refusal_codes import RefusalError
from .action_catalog import action_capabilities, validate_operation
from .action_context import StagedActionContext, _guard_index_scope
from .action_budget import assert_evaluation_budget
from .action_node_graphs import node_metadata, restore_node_metadata
from .action_mesh import _primitive, _mesh_edit, _uv_project, _uv_unwrap, _uv_smart_project, _uv_pack
from .action_modifiers import _modifier, _remove_modifier, _move_modifier, _apply_modifier
from .action_nodes import _material, _geometry
from .action_object import _transform, _parent, _constraint, _keyframe, _armature, _bind
from . import action_camera_light
from .action_property import apply_property_set
from .program_transfers import record_settings
from .action_world import apply_world_configure
from . import action_object_management as management
from . import action_animation as animation
from . import action_join_separate as join_separate
from . import action_visibility as visibility
from . import action_curves as curves
from . import action_constraints as constraints
from . import action_bones as bones
from . import action_particles as particles
from . import action_operators as operators
from . import anim_keys, anim_key_edits, anim_fmodifiers, anim_copy, anim_actions, anim_nla, anim_markers, anim_layers
from .action_schemas import CONSTRAINT_SETTINGS, WRAPPED_KINDS


_ANIMATION_KERNELS = {'keyframe_edit': anim_key_edits.edit, 'fcurve_modifier': anim_fmodifiers.apply,
                      'keyframe_copy': anim_copy.apply, 'action_set': anim_actions.apply, 'nla_edit': anim_nla.apply,
                      'anim_layer': anim_layers.apply_typed}


def runtime_capabilities():
    """Catalog plus actual build availability; never advertise a silent no-op."""
    result = action_capabilities()
    opensubdiv = bool(bpy.app.build_options.opensubdiv)
    result['runtime_features'] = {'opensubdiv': opensubdiv}
    result['unavailable_in_this_build'] = [] if opensubdiv else [
        'modifier SUBSURF with nonzero levels', 'geometry node SUBDIVIDE_MESH with nonzero Level']
    return result



def apply_operation(context, operation):
    """Execute one validated action. Caller owns atomic staging/commit/rollback."""
    if not isinstance(context, StagedActionContext):
        raise RefusalError('Native kernels require an explicit StagedActionContext', code='INTERNAL_ERROR')
    operation = validate_operation(operation)
    result = _apply(context, operation)
    # Whatever the kind: the settings paths it declares writing reach replay and the storage seal.
    record_settings(context, operation)
    return result


def _apply(context, operation):
    kind = operation['kind']
    if kind in WRAPPED_KINDS:   # One of Angelo's reviewed operators on its staged target (wrapped_op_runner).
        from . import wrapped_op_runner
        obj = context.resolve(operation['target'])
        assert_evaluation_budget(context, obj)
        return wrapped_op_runner.run(context, obj, operation)
    if kind == 'create_primitive':
        return _primitive(context, operation)
    if kind == 'armature_create':
        return _armature(context, operation)
    if kind in {'camera_create', 'light_create'}:
        return action_camera_light.create(context, operation)
    if kind in {'property_set', 'property_keyframe'}:
        # The owner may be the stage scene, which has no evaluation budget of its own.
        apply = apply_property_set if kind == 'property_set' else animation.key_properties
        return apply(context, operation)
    if kind == 'world_configure':
        return apply_world_configure(context, operation)
    if kind == 'visibility_set':
        return visibility.apply(context, operation)
    if kind == 'object_duplicate':
        return management.duplicate(context, operation)
    if kind == 'object_convert':
        return curves.convert(context, operation)
    if kind == 'create_object':
        return management.create_object(context, operation)
    if kind == 'marker_edit':  # Timeline markers of the stage scene, the bound scene's stand-in.
        return anim_markers.apply(context, operation)
    if kind == 'node_edit':  # An object's tree or the stage scene's World; the kernel resolves and bounds its target.
        from . import node_edit
        return node_edit.apply(context, operation)
    if kind == 'batch':  # Copies of a staged unit; the kernel resolves and bounds its sources.
        from . import action_batch
        return action_batch.apply(context, operation)
    if kind == 'anime_hair_strand':
        from .action_anime_ops import apply_anime_hair_strand
        return apply_anime_hair_strand(context, operation)
    if kind == 'anime_lineart':
        from .action_anime_ops import apply_anime_lineart
        return apply_anime_lineart(context, operation)
    if kind == 'anime_lighting':
        from .action_anime_ops import apply_anime_lighting
        return apply_anime_lighting(context, operation)
    if kind == 'create_lathe':
        from .action_parametric_ops import apply_create_lathe
        return apply_create_lathe(context, operation)
    if kind == 'create_sweep':
        from .action_parametric_ops import apply_create_sweep
        return apply_create_sweep(context, operation)
    if kind == 'scene_studio_setup':
        from .action_studio_ops import apply_scene_studio_setup
        return apply_scene_studio_setup(context, operation)
    if kind == 'object_arrange':
        from .action_placement_ops import apply_object_arrange
        return apply_object_arrange(context, operation)
    if kind == 'anime_character_base':
        from .anime_char_ops import apply_anime_character_base
        return apply_anime_character_base(context, operation)
    if kind == 'stylized_hair_panel':
        from .action_hair_ops import apply_stylized_hair_panel
        return apply_stylized_hair_panel(context, operation)
    if kind == 'stylized_hair_wall':
        from .action_hair_ops import apply_stylized_hair_wall
        return apply_stylized_hair_wall(context, operation)
    if kind == 'stylized_hair_braid':
        from .action_hair_ops import apply_stylized_hair_braid
        return apply_stylized_hair_braid(context, operation)
    if kind == 'stylized_hair_spec':
        from .action_hair_ops import apply_stylized_hair_spec
        return apply_stylized_hair_spec(context, operation)
    from . import action_v250_registry as _v250, action_v260_registry as _v260
    v250_scene_res = _v250.v250_apply_scene_or_create_kernel(context, operation)
    if v250_scene_res is not None:
        return v250_scene_res
    v260_scene_res = _v260.v260_apply_scene_or_create_kernel(context, operation)
    if v260_scene_res is not None:
        return v260_scene_res
    obj = context.resolve(operation['target'])
    assert_evaluation_budget(context, obj)
    _guard_index_scope(context, obj, operation)
    if kind == 'material_pbr_preset':
        from .action_pbr_ops import apply_material_pbr_preset
        return apply_material_pbr_preset(context, obj, operation)
    if kind == 'object_place_on_surface':
        from .action_placement_ops import apply_object_place_on_surface
        return apply_object_place_on_surface(context, obj, operation)
    if kind == 'anime_cel_shader':
        from .action_anime_ops import apply_anime_cel_shader
        return apply_anime_cel_shader(context, obj, operation)
    if kind == 'anime_outline':
        from .action_anime_ops import apply_anime_outline
        return apply_anime_outline(context, obj, operation)
    if kind == 'anime_face_normals':
        from .action_anime_ops import apply_anime_face_normals
        return apply_anime_face_normals(context, obj, operation)
    if kind in {'anime_eye_kit', 'anime_hair_style', 'anime_face_sdf_shader', 'anime_garment_fit', 'anime_character_check'}:
        from .anime_char_ops import dispatch_anime_character_op
        return dispatch_anime_character_op(context, obj, operation)
    if kind == 'stylized_hair_highlight':
        from .action_hair_ops import apply_stylized_hair_highlight
        return apply_stylized_hair_highlight(context, obj, operation)
    if kind == 'stylized_hair_texture':
        from .action_hair_ops import apply_stylized_hair_texture
        return apply_stylized_hair_texture(context, obj, operation)
    if kind == 'transform':
        return _transform(context, obj, operation)
    if kind == 'object_shade':
        from .action_shade import apply_object_shade
        return apply_object_shade(context, obj, operation)
    if kind == 'object_align':
        from .action_spatial import apply_object_align
        return apply_object_align(context, obj, operation)
    if kind == 'mesh_separate':
        return join_separate.separate(context, obj, operation)
    if kind == 'mesh_boolean':
        from .action_boolean_ops import apply_mesh_boolean
        return apply_mesh_boolean(context, obj, operation)
    if kind == 'mesh_cleanup':
        from .action_mesh_hygiene_ops import apply_mesh_cleanup
        return apply_mesh_cleanup(context, obj, operation)
    if kind == 'mesh_bridge_fill':
        from .action_mesh_hygiene_ops import apply_mesh_bridge_fill
        return apply_mesh_bridge_fill(context, obj, operation)
    v250_obj_res = _v250.v250_apply_object_kernel(context, obj, operation)
    if v250_obj_res is not None:
        return v250_obj_res
    v260_obj_res = _v260.v260_apply_object_kernel(context, obj, operation)
    if v260_obj_res is not None:
        return v260_obj_res
    if kind == 'curve_points':
        return curves.set_points(context, obj, operation)
    if kind == 'operator_run':
        return operators.run(context, obj, operation)
    if kind == 'object_join':
        return join_separate.join(context, obj, operation)
    if kind.startswith('mesh_') or kind in {'pattern_linear', 'pattern_radial'}:
        return _mesh_edit(context, obj, operation)
    if kind in {'modifier_add', 'modifier_configure'}:
        return _modifier(context, obj, operation)
    if kind == 'modifier_remove':
        return _remove_modifier(context, obj, operation)
    if kind == 'modifier_move':
        return _move_modifier(context, obj, operation)
    if kind == 'modifier_apply':
        return _apply_modifier(context, obj, operation)
    if kind == 'object_rename':
        return management.rename(context, obj, operation)
    if kind == 'object_delete':
        return management.delete(context, obj, operation)
    if kind == 'transform_apply':
        return management.apply_transform(context, obj, operation)
    if kind == 'origin_set':
        return management.set_origin(context, obj, operation)
    if kind == 'collection_link':
        return management.link_collection(context, obj, operation)
    if kind == 'keyframe_delete':
        return animation.delete_key(context, obj, operation)
    if kind == 'keyframe_configure':
        return anim_keys.configure(context, obj, operation)
    if kind in _ANIMATION_KERNELS:
        return _ANIMATION_KERNELS[kind](context, obj, operation)
    if kind == 'shape_key_add':
        return animation.add_shape_key(context, obj, operation)
    if kind == 'shape_key_value':
        return animation.set_shape_key(context, obj, operation)
    if kind in {'shape_key_sync', 'shape_key_cleanup', 'shape_key_batch'}:
        from . import shape_key_ops
        return {'shape_key_sync': shape_key_ops.apply_sync, 'shape_key_cleanup': shape_key_ops.apply_cleanup,
                'shape_key_batch': shape_key_ops.apply_batch}[kind](context, obj, operation)
    if kind == 'cloth_refit_multilayer':
        from . import cloth_multilayer_ops
        return cloth_multilayer_ops.apply_cloth_refit_multilayer(context, obj, operation)
    if kind in {'cloth_refit_avatar', 'cloth_refit_clipping_fix', 'cloth_refit_export_toggle'}:
        from . import action_cloth_refit_ops
        return {'cloth_refit_avatar': action_cloth_refit_ops.apply_cloth_refit_avatar,
                'cloth_refit_clipping_fix': action_cloth_refit_ops.apply_cloth_refit_clipping_fix,
                'cloth_refit_export_toggle': action_cloth_refit_ops.apply_cloth_refit_export_toggle}[kind](context, obj, operation)
    if kind == 'nla_push_down':
        return animation.push_down(context, obj, operation)
    if kind in {'material_principled', 'shader_nodes'}:
        return _material(context, obj, operation)
    if kind == 'material_assign':
        from .action_materials import assign
        return assign(context, obj, operation)
    if kind == 'geometry_nodes':
        return _geometry(context, obj, operation)
    if kind == 'uv_project':
        return _uv_project(context, obj, operation)
    if kind == 'uv_unwrap':
        return _uv_unwrap(context, obj, operation)
    if kind == 'uv_smart_project':
        return _uv_smart_project(context, obj, operation)
    if kind == 'uv_pack':
        return _uv_pack(context, obj, operation)
    if kind == 'parent_set':
        return _parent(context, obj, operation)
    if kind == 'constraint_add' and operation['parameters']['type'] not in CONSTRAINT_SETTINGS:
        return constraints.add(context, obj, operation)
    if kind == 'constraint_add':
        return _constraint(context, obj, operation)
    if kind == 'constraint_configure':
        return constraints.configure(context, obj, operation)
    if kind == 'keyframe_insert':
        return _keyframe(context, obj, operation)
    if kind == 'armature_bind':
        return _bind(context, obj, operation)
    if kind in {'camera_configure', 'light_configure'}:
        return action_camera_light.configure(context, obj, operation)
    if kind == 'bone_set':
        return bones.apply(context, obj, operation)
    if kind == 'hand_grab_prop':
        from . import hand_grab_ops
        return hand_grab_ops.apply_staged(context, obj, operation)
    if kind == 'particle_set':
        return particles.apply(context, obj, operation)
    raise RefusalError('No kernel is registered for this catalog action', code='INTERNAL_ERROR')
