# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 certified ``operator_run`` families and context contracts (NO_NUMPY_OK).

Every operator listed here is verified against live Blender 5.3.1:
- C operator (``bpy.types.Operator.bl_rna_get_subclass_py(call.idname()) is None``),
- ``UNDO`` capable and free of modal/interactive/cursor/internal/macro flags,
- zero file/disk-IO, ID/object-creating, pointer, or collection RNA properties,
- disjoint from ``action_operator_spec.ALLOWED``, ``action_operator_families.ALLOWED``,
  ``action_operator_spec.DENIED``, and baseline ``COVERED_OPERATORS``,
- paired with an explicit execution context contract in ``CONTEXT_CONTRACTS_V330``.
"""

from . import read_only

_KEEP, _DOUBLE, _GROW = (1, {}), (2, {}), (4, {})

ALL_OBJECT_TYPES = (
    "MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME",
    "GREASEPENCIL", "ARMATURE", "LATTICE", "EMPTY", "LIGHT", "LIGHT_PROBE", "CAMERA", "SPEAKER",
)
DEFORM_TYPES = ("MESH", "CURVE", "SURFACE", "LATTICE", "GREASEPENCIL", "CURVES")
ANIM_TYPES = ALL_OBJECT_TYPES


def _module(module, entries):
    return {module + "." + name: spec for name, spec in entries.items()}


def _same(spec, names):
    return {name: spec for name in names.split()}


_NODE_DYNAMIC_ITEMS = " ".join(
    f"{stem}_item_{act}"
    for stem in (
        "bake_node", "capture_attribute", "closure_input", "closure_output", "closure_to_list",
        "combine_bundle", "combine_list", "enum_definition", "evaluate_closure_input",
        "evaluate_closure_output", "field_to_grid", "field_to_list",
        "foreach_geometry_element_zone_generation", "foreach_geometry_element_zone_input",
        "foreach_geometry_element_zone_main", "format_string", "geometry_nodes_viewer",
        "index_switch", "rasterize_points", "repeat_zone", "sample_attribute_items",
        "separate_bundle", "simulation_zone",
    )
    for act in ("add", "move", "remove")
)

ALLOWED_V330 = {
    **_module("mesh", {
        **_same(_KEEP, "convex_hull curve_edge_loops_between_selected mark_freestyle_edge "
                       "mark_freestyle_face relax_edge_loops"),
        "primitive_quad_sphere_add": (4, {"segments": "square"}),
    }),
    **_module("armature", _same(_KEEP, "select_deform")),
    **_module("curves", _same(_KEEP, "set_selection_domain")),
    **_module("uv", _same(_KEEP, "inspect_select")),
    **_module("mball", {
        **_same(_KEEP, "delete_metaelems hide_metaelems reveal_metaelems select_all "
                       "select_random_metaelems select_similar"),
        "duplicate_metaelems": _DOUBLE,
    }),
    **_module("pointcloud", {
        **_same(_KEEP, "attribute_set delete select_all select_random"),
        "duplicate": _DOUBLE,
    }),
    **_module("surface", _same(_GROW, (
        "primitive_nurbs_surface_circle_add primitive_nurbs_surface_curve_add "
        "primitive_nurbs_surface_cylinder_add primitive_nurbs_surface_sphere_add "
        "primitive_nurbs_surface_surface_add primitive_nurbs_surface_torus_add"
    ))),
    **_module("geometry", _same(_KEEP, (
        "attribute_add attribute_convert attribute_remove color_attribute_add "
        "color_attribute_convert color_attribute_duplicate color_attribute_remove "
        "geometry_randomization"
    ))),
    **_module("sculpt", _same(_KEEP, (
        "detail_flood_fill face_sets_create face_sets_init "
        "face_sets_randomize_colors mask_filter mask_from_boundary "
        "mask_from_cavity mask_init set_persistent_base set_pivot_position"
    ))),
    **_module("sculpt_curves", _same(_KEEP, "select_grow select_random")),
    **_module("paint", _same(_KEEP, (
        "add_simple_uvs add_texture_paint_slot face_select_all face_select_hide "
        "face_select_less face_select_linked face_select_loop face_select_more "
        "face_vert_reveal vert_select_all vert_select_hide vert_select_less "
        "vert_select_linked vert_select_loop vert_select_more vert_select_ungrouped "
        "vertex_color_brightness_contrast vertex_color_from_weight vertex_color_hsv "
        "vertex_color_invert vertex_color_levels vertex_color_set vertex_color_smooth "
        "visibility_filter weight_from_bones weight_set"
    ))),
    **_module("grease_pencil", {
        **_same(_KEEP, "bake_grease_pencil_animation set_curve_resolution set_selection_mode "
                       "set_stroke_type vertex_color_brightness_contrast vertex_color_hsv "
                       "vertex_color_invert vertex_color_levels vertex_color_set "
                       "vertex_group_normalize vertex_group_normalize_all vertex_group_smooth "
                       "weight_invert weight_toggle_direction"),
        "interpolate_sequence": (2, {"step": "linear"}),
    }),
    **_module("gpencil", _same(_KEEP, (
        "annotation_active_frame_delete annotation_add layer_annotation_add "
        "layer_annotation_move layer_annotation_remove"
    ))),
    **_module("pose", _same(_KEEP, (
        "select_all select_constrained_by_selection select_deform select_grouped "
        "select_hierarchy select_linked select_mirror select_parent select_scaled"
    ))),
    **_module("object", _same(_KEEP, (
        "collection_link collection_objects_select collection_remove "
        "collection_unlink constraints_clear "
        "hook_assign hook_recenter hook_remove hook_reset hook_select "
        "light_linking_blockers_link light_linking_blockers_select "
        "light_linking_receivers_link light_linking_receivers_select "
        "light_linking_unlink_from_collection make_links_data "
        "modifier_add_node_group particle_system_remove select_all select_by_type "
        "select_grouped select_less select_linked select_mirror select_more "
        "select_random select_same_collection shade_auto_smooth_bake "
        "update_shapes voxel_remesh"
    ))),
    **_module("collection", _same(_KEEP, "objects_add_active objects_remove_active objects_remove_all")),
    **_module("rigidbody", _same(_KEEP, (
        "constraint_add constraint_remove mass_calculate object_add object_remove "
        "objects_add objects_remove shape_change"
    ))),
    **_module("dpaint", _same(_KEEP, "output_toggle surface_slot_add surface_slot_remove type_toggle")),
    **_module("boid", _same(_KEEP, (
        "rule_add rule_del rule_move_down rule_move_up "
        "state_add state_del state_move_down state_move_up"
    ))),
    **_module("particle", {
        **_same(_KEEP, (
            "connect_hair copy_particle_systems delete disconnect_hair "
            "dupliob_copy dupliob_move_down dupliob_move_up dupliob_refresh dupliob_remove "
            "edited_clear hide mirror new_target particle_system_remove_all "
            "remove_doubles reveal select_all select_less select_linked select_more "
            "select_random select_roots select_tips target_move_down target_move_up "
            "target_remove unify_length weight_set"
        )),
        "rekey": (1, {"keys_number": "linear"}),
        "subdivide": _DOUBLE,
    }),
    **_module("node", {
        **_same(_KEEP, _NODE_DYNAMIC_ITEMS),
        **_same(_KEEP, (
            "cryptomatte_layer_add cryptomatte_layer_remove "
            "group_edit group_insert group_separate hide_socket_toggle join_nodes "
            "select_all select_grouped select_linked_from select_linked_to "
            "select_same_type_step sockets_sync"
        )),
    }),
    **_module("scene", _same(_KEEP, (
        "add_compositor_effect duplicate_compositor_effect "
        "remove_compositor_effect render_view_remove"
    ))),
    **_module("image", {
        **_same(_KEEP, "tile_fill tile_remove"),
        "tile_add": (1, {"count": "linear"}),
    }),
    **_module("anim", _same(_KEEP, (
        "channel_select_keys channels_clean_empty channels_collapse "
        "channels_editable_toggle channels_expand channels_fcurves_enable "
        "channels_group channels_move channels_select_all channels_ungroup "
        "end_frame_set keying_set_active_set keyingset_button_add "
        "keyingset_button_remove merge_animation previewrange_clear "
        "previewrange_set replace_action rotation_mode_convert "
        "separate_slots start_frame_set"
    ))),
    **_module("graph", _same(_KEEP, (
        "driver_delete_invalid equalize_handles ghost_curves_clear "
        "ghost_curves_create hide keys_to_samples previewrange_set reveal "
        "samples_to_keys select_all select_column select_key_handles "
        "select_leftright select_less select_linked select_more"
    ))),
    **_module("nla", _same(_KEEP, (
        "apply_scale fmodifier_add make_single_user meta_add meta_remove "
        "previewrange_set select_leftright split swap transition_add "
        "tweakmode_enter tweakmode_exit"
    ))),
    **_module("action", _same(_KEEP, (
        "markers_make_local previewrange_set select_all select_by_type "
        "select_column select_leftright select_less select_linked select_more"
    ))),
    **_module("marker", _same(_KEEP, "select_all select_leftright")),
    **_module("view3d", _same(_KEEP, "snap_selected_to_active snap_selected_to_grid")),
}

EDIT_MODULES_V330 = {
    "mball": ("META",),
    "pointcloud": ("POINTCLOUD",),
    "surface": ("SURFACE",),
}
OBJECT_MODE_MODULES_V330 = {
    "geometry": ("MESH", "CURVES", "POINTCLOUD"),
    "rigidbody": ("MESH", "EMPTY"),
    "dpaint": ("MESH",),
    "boid": ("MESH",),
    "particle": ("MESH",),
    "sculpt": ("MESH",),
    "sculpt_curves": ("CURVES",),
    "paint": ("MESH",),
    "gpencil": ALL_OBJECT_TYPES,
    "view3d": ALL_OBJECT_TYPES,
}
POSE_MODULES_V330 = {
    "pose": ("ARMATURE",),
}
SCENE_MODULES_V330 = {
    "scene": (),
    "collection": (),
    "image": (),
    "node": (),
    "anim": (),
    "graph": (),
    "nla": (),
    "action": (),
    "marker": (),
}

MODULE_TARGETS_V330 = {
    "mesh": ("MESH",),
    "armature": ("ARMATURE",),
    "curves": ("CURVES",),
    "uv": ("MESH",),
    "grease_pencil": ("GREASEPENCIL",),
    "object": ALL_OBJECT_TYPES,
    **EDIT_MODULES_V330,
    **OBJECT_MODE_MODULES_V330,
    **POSE_MODULES_V330,
    **SCENE_MODULES_V330,
}

_PAINT_VERTEX_OPS = frozenset({
    "paint.vertex_color_brightness_contrast", "paint.vertex_color_from_weight",
    "paint.vertex_color_hsv", "paint.vertex_color_invert", "paint.vertex_color_levels",
    "paint.vertex_color_set", "paint.vertex_color_smooth",
})
_PAINT_WEIGHT_OPS = frozenset({"paint.weight_from_bones", "paint.weight_set"})
_PAINT_TEXTURE_OPS = frozenset({"paint.add_simple_uvs", "paint.add_texture_paint_slot"})
_GP_WEIGHT_OPS = frozenset({
    "grease_pencil.vertex_group_normalize", "grease_pencil.vertex_group_normalize_all",
    "grease_pencil.vertex_group_smooth", "grease_pencil.weight_invert",
    "grease_pencil.weight_toggle_direction",
})
_GP_VERTEX_OPS = frozenset({
    "grease_pencil.vertex_color_brightness_contrast", "grease_pencil.vertex_color_hsv",
    "grease_pencil.vertex_color_invert", "grease_pencil.vertex_color_levels",
    "grease_pencil.vertex_color_set",
})
_PARTICLE_EDIT_OPS = frozenset({
    "particle.delete", "particle.hide", "particle.mirror", "particle.rekey",
    "particle.remove_doubles", "particle.reveal", "particle.select_all",
    "particle.select_less", "particle.select_linked", "particle.select_more",
    "particle.select_random", "particle.select_roots", "particle.select_tips",
    "particle.subdivide", "particle.unify_length", "particle.weight_set",
})

_MODULE_DEFAULTS = {
    "mesh": ("EDIT", ("MESH",), None, ("object", "data"), True, True),
    "armature": ("EDIT", ("ARMATURE",), None, ("object", "data", "pose"), True, False),
    "curves": ("EDIT", ("CURVES",), None, ("object", "data"), True, False),
    "uv": ("EDIT", ("MESH",), "IMAGE_EDITOR", ("object", "data"), True, True),
    "mball": ("EDIT", ("META",), None, ("object", "data"), True, False),
    "pointcloud": ("EDIT", ("POINTCLOUD",), None, ("object", "data"), True, False),
    "surface": ("EDIT", ("SURFACE",), None, ("object", "data"), True, False),
    "geometry": ("OBJECT", ("MESH", "CURVES", "POINTCLOUD"), None, ("object", "data"), True, False),
    "sculpt": ("SCULPT", ("MESH",), "VIEW_3D", ("object", "data"), True, False),
    "sculpt_curves": ("SCULPT_CURVES", ("CURVES",), "VIEW_3D", ("object", "data"), True, False),
    "paint": ("VERTEX_PAINT", ("MESH",), "VIEW_3D", ("object", "data"), True, False),
    "grease_pencil": ("EDIT", ("GREASEPENCIL",), "VIEW_3D", ("object", "data"), True, False),
    "gpencil": ("OBJECT", ALL_OBJECT_TYPES, "VIEW_3D", ("scene", "data"), False, False),
    "pose": ("POSE", ("ARMATURE",), None, ("object", "pose"), True, False),
    "object": ("OBJECT", ALL_OBJECT_TYPES, "VIEW_3D", ("object", "scene"), True, False),
    "collection": ("OBJECT", ALL_OBJECT_TYPES, None, ("scene",), False, False),
    "rigidbody": ("OBJECT", ("MESH", "EMPTY"), None, ("scene", "object"), True, False),
    "dpaint": ("OBJECT", ("MESH",), None, ("object", "modifiers"), True, False),
    "boid": ("OBJECT", ("MESH",), None, ("object", "particles"), True, False),
    "particle": ("OBJECT", ("MESH",), None, ("object", "particles"), True, False),
    "node": ("OBJECT", ALL_OBJECT_TYPES, "NODE_EDITOR", ("node_groups",), False, False),
    "scene": ("OBJECT", ALL_OBJECT_TYPES, None, ("scene",), False, False),
    "image": ("OBJECT", ALL_OBJECT_TYPES, "IMAGE_EDITOR", ("images",), False, False),
    "anim": ("OBJECT", ALL_OBJECT_TYPES, "DOPESHEET_EDITOR", ("animation", "scene"), False, False),
    "graph": ("OBJECT", ALL_OBJECT_TYPES, "GRAPH_EDITOR", ("animation",), False, False),
    "nla": ("OBJECT", ALL_OBJECT_TYPES, "NLA_EDITOR", ("animation",), False, False),
    "action": ("OBJECT", ALL_OBJECT_TYPES, "DOPESHEET_EDITOR", ("animation",), False, False),
    "marker": ("OBJECT", ALL_OBJECT_TYPES, "DOPESHEET_EDITOR", ("scene",), False, False),
    "view3d": ("OBJECT", ALL_OBJECT_TYPES, "VIEW_3D", ("object", "transforms"), True, True),
}


def _build_contract(idname):
    mod = idname.split(".", 1)[0]
    mode, targets, area, fams, needs_active, needs_sel = _MODULE_DEFAULTS[mod]
    if idname in _PAINT_VERTEX_OPS:
        mode = "VERTEX_PAINT"
    elif idname in _PAINT_WEIGHT_OPS:
        mode = "WEIGHT_PAINT"
    elif idname in _PAINT_TEXTURE_OPS:
        mode = "TEXTURE_PAINT"
    elif idname in _GP_WEIGHT_OPS:
        mode = "WEIGHT_GREASE_PENCIL"
    elif idname in _GP_VERTEX_OPS:
        mode = "VERTEX_GREASE_PENCIL"
    elif idname == "grease_pencil.bake_grease_pencil_animation":
        mode = "OBJECT"
    elif idname in _PARTICLE_EDIT_OPS:
        mode = "PARTICLE_EDIT"
        needs_sel = True
    elif idname in ("object.voxel_remesh", "object.shade_auto_smooth_bake"):
        targets, fams = ("MESH",), ("object", "data")
    elif idname.startswith("object.hook_"):
        mode, targets, fams = "EDIT", ("MESH", "CURVE", "LATTICE"), ("object", "modifiers")
    elif idname == "object.constraints_clear":
        fams = ("object", "constraints")
    elif idname == "object.modifier_add_node_group":
        targets, fams = DEFORM_TYPES, ("object", "modifiers", "node_groups")
    elif idname.startswith("object.light_linking_"):
        targets, fams = ("LIGHT",), ("object", "scene")
    elif idname in ("object.select_all", "object.select_by_type", "object.select_random"):
        needs_active = False
    return {
        "mode": mode,
        "target_types": targets,
        "area": area,
        "families": fams,
        "needs_active": needs_active,
        "needs_selection": needs_sel,
        "undo": True,
    }


CONTEXT_CONTRACTS_V330 = {idn: _build_contract(idn) for idn in ALLOWED_V330}
OPERATOR_TARGETS_V330 = {idn: c["target_types"] for idn, c in CONTEXT_CONTRACTS_V330.items()}
OPERATOR_FAMILIES_V330 = {idn: list(c["families"]) for idn, c in CONTEXT_CONTRACTS_V330.items()}

CAPS_V330 = {
    "blur_steps": 25,
    "count": 64,
    "height": 4096,
    "keys_number": 64,
    "mips": 16,
    "propagation_steps": 20,
    "resolution": 64,
    "resolution_u": 64,
    "resolution_v": 64,
    "resolution_w": 64,
    "smooth_iterations": 50,
    "smooth_steps": 3,
    "step": 100,
    "texture_size": 4096,
    "width": 4096,
}

BENIGN_INTS_V330 = frozenset({
    "frame_end",
    "frame_start",
    "frame_target",
    "new_session_uid",
    "node_identifier",
})


def contract_for(idname):
    """Return the certified execution context contract for a v3.3.0 operator, or None."""
    return CONTEXT_CONTRACTS_V330.get(idname)


# All 28 v3.3.0 typed action kinds -> verified Blender 5.3 agent-relevant bpy.ops equivalents.
def _ops(s):
    return tuple(s.split())


V330_TYPED_ACTION_CREDITS = {
    "mesh_from_data": _ops("object.shade_smooth object.shade_flat mesh.primitive_quad_sphere_add"),
    "mesh_profile": _ops("mesh.spin mesh.screw mesh.bridge_edge_loops"),
    "mesh_heightfield": _ops("mesh.primitive_grid_add"),
    "mesh_parametric": _ops("mesh.primitive_torus_add"),
    "repeat": _ops("mesh.extrude_repeat object.duplicates_make_real object.make_single_user"),
    "generate": _ops("mesh.primitive_monkey_add"),
    "scene_assemble": _ops("object.align object.make_links_data"),
    "bone_constraint_manage": _ops("pose.constraint_add pose.constraint_add_with_targets pose.constraints_clear pose.constraints_copy constraint.delete constraint.move_up constraint.move_down constraint.move_to_index"),
    "ik_setup": _ops("pose.ik_add pose.ik_clear"),
    "bones_from_data": _ops("armature.symmetrize armature.extrude armature.extrude_move armature.subdivide armature.duplicate armature.duplicate_move armature.delete armature.fill armature.calculate_roll armature.align"),
    "skin_bind": _ops("paint.weight_from_bones object.vertex_group_set_active"),
    "weights_op": _ops("object.vertex_group_normalize_all object.vertex_group_normalize object.vertex_group_limit_total object.vertex_group_clean object.vertex_group_smooth object.vertex_group_mirror object.vertex_group_levels object.vertex_group_quantize object.vertex_group_remove object.vertex_group_remove_from object.vertex_group_invert object.vertex_group_copy object.vertex_group_copy_to_selected paint.weight_set"),
    "driver_set": _ops("anim.driver_button_add anim.driver_button_remove graph.driver_delete_invalid graph.driver_variables_copy graph.driver_variables_paste"),
    "keyframes_set": _ops("anim.keyframe_insert_menu pose.visual_transform_apply nla.fmodifier_add"),
    "modifier_input_set": _ops("object.modifier_add_node_group object.modifier_copy object.modifiers_clear"),
    "node_graph_patch": _ops("node.new_node_tree node.group_edit node.group_insert node.group_separate node.sockets_sync scene.add_compositor_effect scene.duplicate_compositor_effect scene.remove_compositor_effect node.repeat_zone_item_add node.repeat_zone_item_remove node.simulation_zone_item_add node.simulation_zone_item_remove node.foreach_geometry_element_zone_main_item_add node.foreach_geometry_element_zone_main_item_remove"),
    "material_pbr_setup": _ops("object.material_slot_remove object.material_slot_copy object.material_slot_move"),
    "image_manage": _ops("image.new image.open image.pack image.unpack image.resize image.flip image.invert image.save_as image.save image.tile_add image.tile_fill image.tile_remove"),
    "attribute_fill": _ops("geometry.attribute_add geometry.attribute_convert geometry.attribute_remove geometry.color_attribute_add geometry.color_attribute_convert geometry.color_attribute_remove mesh.attribute_set"),
    "rigidbody_setup": _ops("rigidbody.world_add rigidbody.world_remove rigidbody.object_add rigidbody.object_remove rigidbody.objects_add rigidbody.objects_remove rigidbody.constraint_add rigidbody.constraint_remove rigidbody.shape_change rigidbody.mass_calculate"),
    "gp_draw": _ops("grease_pencil.primitive_line grease_pencil.primitive_arc grease_pencil.primitive_box grease_pencil.primitive_circle grease_pencil.primitive_polyline grease_pencil.primitive_curve grease_pencil.layer_add grease_pencil.insert_blank_frame"),
    "scene_hygiene_ops": _ops("object.data_transfer object.datalayout_transfer object.collection_link object.collection_unlink object.collection_remove collection.objects_add_active collection.objects_remove_active collection.objects_remove_all scene.view_layer_add scene.view_layer_remove scene.view_layer_add_aov scene.view_layer_remove_aov scene.view_layer_add_lightgroup scene.view_layer_remove_lightgroup object.light_linking_receivers_link object.light_linking_blockers_link"),
    "asset_import": _ops("import_scene.gltf import_scene.fbx wm.obj_import wm.stl_import"),
    "asset_export": _ops("export_scene.gltf export_scene.fbx wm.obj_export wm.stl_export"),
    "texture_bake": _ops("object.bake"),
    "mesh_loop_cut": _ops("mesh.loopcut mesh.loopcut_slide mesh.subdivide_edgering"),
    "mesh_remesh": _ops("object.voxel_remesh object.quadriflow_remesh"),
    "shape_key_edit": _ops("object.shape_key_add object.shape_key_remove object.shape_key_mirror object.shape_key_clear"),
    "fcurve_edit": _ops("graph.interpolation_type graph.handle_type graph.extrapolation_type graph.fmodifier_add graph.clean"),
    **{k: () for k in ("char_measure", "char_proportion_sculpt", "char_extremity_detail", "char_skin_reduce", "garment_textile_bake", "garment_fit_map")},
}

V330_TYPED_COVERED_OPERATORS = {op: f"{kind} (v3.3.0)" for kind, ops in V330_TYPED_ACTION_CREDITS.items() for op in ops}


read_only.seal(
    globals(),
    "ALLOWED_V330", "EDIT_MODULES_V330", "OBJECT_MODE_MODULES_V330",
    "POSE_MODULES_V330", "SCENE_MODULES_V330", "MODULE_TARGETS_V330",
    "CONTEXT_CONTRACTS_V330", "OPERATOR_TARGETS_V330", "OPERATOR_FAMILIES_V330",
    "CAPS_V330", "V330_TYPED_ACTION_CREDITS", "V330_TYPED_COVERED_OPERATORS",
)
