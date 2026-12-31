# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact "Angelo" submenu inside the 3D View's View header menu.

Blender's F3 menu search indexes only operators drawn in an active editor's header menus (unless Developer Extras is
enabled). Adding one compact Angelo submenu under ``VIEW3D_MT_view`` (which is present in every 3D View mode) gives
Manual users a clean menu path AND makes every documented ``F3 > …`` command searchable without Developer Extras.
"""

import bpy

from .ui_text import iface_


def _draw_ops(layout, operators):
    layout.operator_context = 'INVOKE_REGION_WIN'
    for idname in operators:
        if "." not in idname:
            continue
        group, name = idname.split(".", 1)
        if hasattr(bpy.types, f"{group.upper()}_OT_{name}") and getattr(getattr(bpy.ops, group, None), name, None) is not None:
            layout.operator(idname)


HUB_OPS = (
    "angelo.studio_command_palette",
    "angelo.places_card",
)

MODEL_OPS = (
    "angelo.scatter",
    "angelo.foliage_studio",
    "angelo.jewelry_studio_card",
    "angelo.jewelry_mm_scene",
    "angelo.jewelry_ring_build",
    "angelo.jewelry_gem_build",
    "angelo.jewelry_preflight",
    "angelo.shape_cut",
    "angelo.bevel_edit_tool",
    "angelo.insert_detail",
    "angelo.decals",
    "angelo.pixel_art",
    "angelo.pbr_paint_card",
    "angelo.image_to_pbr_card",
    "angelo.image_to_pbr_generate",
    "angelo.image_to_pbr_export",
    "angelo.image_to_pbr_pick_quad",
    "angelo.image_to_pbr_paint_surface",
    "angelo.pro_scene_card",
    "angelo.mograph_fields_card",
    "angelo.stylized_hair_card",
    "angelo.stylized_hair_draw",
    "angelo.hair_texture_show",
    "angelo.hair_card_studio_card",
    "angelo.hair_card_create",
    "angelo.hair_card_view_mode",
    "angelo.ref_sandbox_card",
    "angelo.ref_sandbox_quick_mannequin",
    "angelo.garment_studio_card",
    "angelo.char_conform_card",
    "angelo.char_precision_card",
    "angelo.char_studio_card",
    "angelo.char_measure",
    "angelo.char_frame_preset",
    "angelo.char_proportion_sculpt",
    "angelo.char_extremity_detail",
    "angelo.char_skin_reduce",
    "angelo.garment_textile_bake",
    "angelo.garment_fit_map",
    "angelo.fracture_damage_card",
    "angelo.fracture_edge_damage",
    "angelo.fracture_bake_shards",
    "angelo.fracture_damage_remove",
    "angelo.volume_array_card",
    "angelo.shelves_migrator_card",
    "angelo.uv_layout",
    "angelo.fit_collision",
    "angelo.retopology",
)

GSPLAT_OPS = (
    "angelo.gsplat_mesh_to_animated",
    "angelo.gsplat_bind_to_mesh",
    "angelo.gsplat_optimize",
    "angelo.gsplat_density_heatmap",
    "angelo.gsplat_unbind_rig",
    "angelo.gsplat_export_4dgs",
    "angelo.mesh_to_gsplat",
    "angelo.gsplat_crop",
    "angelo.gsplat_relight",
    "angelo.gsplat_composite",
    "angelo.gsplat_to_quad_pbr",
    "angelo.splat_to_mesh",
    "angelo.export_splat_ply",
)

PAINTERLY_OPS = (
    "angelo.painterly_foliage_create_tree",
    "angelo.painterly_foliage_dress_proxy",
    "angelo.painterly_foliage_restyle_mesh",
    "angelo.painterly_foliage_bake_game_ready",
)

CROWD_OPS = (
    "angelo.crowd_create",
    "angelo.crowd_from_roads",
    "angelo.crowd_sim_rvo",
    "angelo.crowd_realize",
    "angelo.crowd_export",
)

DETAIL_OPS = (
    "angelo.detail_card",
    "angelo.detail_panels",
    "angelo.detail_cables",
    "angelo.detail_pieces",
    "angelo.detail_kit",
)

HELPER_OPS = (
    "angelo.helper_wheel",
    "angelo.set_down",
    "angelo.place_origin",
    "angelo.line_up",
    "angelo.distribute",
    "angelo.mirror_across",
    "angelo.tidy_mesh",
    "angelo.save_version",
    "angelo.collect",
    "angelo.solo_collection",
    "angelo.add_modifier",
    "angelo.node_graph_arrange",
    "angelo.node_graph_coauthor_tidy",
)

RIG_OPS = (
    "angelo.auto_rig",
    "angelo.pose_body",
    "angelo.retarget_animation",
    "angelo.make_game_rig",
    "angelo.extract_root_motion",
    "angelo.export_action_clips",
    "angelo.add_ik_controls",
    "angelo.set_ik_fk",
    "angelo.set_twist_limits",
    "angelo.ai_motion",
    "angelo.ai_inbetween",
    "angelo.motion_combo",
    "angelo.hand_grab_card",
    "angelo.shape_key_card",
    "angelo.cloth_refit_card",
    "angelo.rig_transfer_card",
    "angelo.animator_pack_card",
    "angelo.anim_leg_antipop",
    "angelo.anim_slider_scrub",
    "angelo.anim_slider_apply",
    "angelo.anim_sliders_toggle",
    "angelo.anim_temp_pivot_create",
    "angelo.anim_temp_pivot_bake",
    "angelo.anim_xform",
    "angelo.anim_global_offset",
    "angelo.anim_repath_extract",
    "angelo.anim_repath_apply",
    "angelo.anim_apply_ease_preset",
    "angelo.anim_even_speed",
    "angelo.anim_face_travel",
    "angelo.anim_mirror_animation",
    "angelo.anim_selection_set",
    "angelo.skin_voxel_card",
    "angelo.v27_char_card",
    "angelo.flesh",
    "angelo.body_jiggle_setup",
    "angelo.body_jiggle_regions_modal",
    "angelo.body_jiggle_test_bounce",
    "angelo.body_jiggle_remove",
    "angelo.anim_layers_show",
)

PHYSICS_OPS = (
    "angelo.v27_physics_card",
    "angelo.v30_fluids_card",
)

FACE_OPS = (
    "angelo.face_card",
    "angelo.face_markers",
    "angelo.face_expressions",
    "angelo.face_controls",
    "angelo.face_capture",
)

MMD_OPS = (
    "angelo.import_pmx",
    "angelo.import_vmd",
    "angelo.export_vmd",
    "angelo.export_pmx",
)

RENDER_OPS = (
    "angelo.bake_maps",
    "angelo.camera_look",
    "angelo.camera_autofocus",
    "angelo.camera_autofocus_bake",
    "angelo.sky",
    "angelo.light_place",
    "angelo.light_rig",
    "angelo.light_list",
    "angelo.light_mixer_card",
    "angelo.takes_card",
    "angelo.openpbr_card",
    "angelo.blockout_video_card",
    "angelo.anime_card",
)

PIPELINE_OPS = (
    "angelo.game_dev_card",
    "angelo.arch_cad_card",
    "angelo.v30_pipeline_card",
    "angelo.places_card",
)

INSPECT_OPS = (
    "angelo.skeleton_check",
    "angelo.engine_export",
    "angelo.vrm_panel",
    "angelo.export_vrm",
    "angelo.export_vrma",
    "angelo.vrm_auto_setup",
    "angelo.vrm_validate",
    "angelo.export_3mf",
    "angelo.export_dae",
    "angelo.export_dxf",
    "angelo.export_x3d",
    "angelo.export_pmx",
    "angelo.import_pmx",
    "angelo.import_vmd",
    "angelo.export_vmd",
    "angelo.save_compact_blend",
    "angelo.open_angelo_scene",
    "angelo.save_back_to_angelo",
    "angelo.analyze_blend_size",
    "angelo.tension_map",
)

LEARN_OPS = (
    "angelo.learn",
    "angelo.learn_coach",
)


class ANGELO_MT_view3d_detail(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_detail"
    bl_label = "Detail Kit"

    def draw(self, _context):
        _draw_ops(self.layout, DETAIL_OPS)


class ANGELO_MT_view3d_helpers(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_helpers"
    bl_label = "Quick Helpers"

    def draw(self, _context):
        _draw_ops(self.layout, HELPER_OPS)


class ANGELO_MT_view3d_gsplat(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_gsplat"
    bl_label = "Gaussian Splats (3DGS / 4DGS)"

    def draw(self, _context):
        layout = self.layout
        if hasattr(bpy.types, "ANGELO_OT_game_dev_card"):
            op = layout.operator("angelo.game_dev_card", text=iface_("3DGS Splat Studio Card"), translate=False)
            op.target_tab = "gsplat_rig"
            layout.separator()
        _draw_ops(layout, GSPLAT_OPS)


class ANGELO_MT_view3d_painterly(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_painterly"
    bl_label = "Painterly Foliage & Trees"

    def draw(self, _context):
        layout = self.layout
        if hasattr(bpy.types, "ANGELO_OT_anime_card"):
            op = layout.operator("angelo.anime_card", text=iface_("Painterly Foliage Studio Card"), translate=False)
            op.target_tab = "painterly_foliage"
            layout.separator()
        _draw_ops(layout, PAINTERLY_OPS)


class ANGELO_MT_view3d_crowds(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_crowds"
    bl_label = "Procedural Crowds"

    def draw(self, _context):
        layout = self.layout
        if hasattr(bpy.types, "ANGELO_OT_pro_scene_card"):
            op = layout.operator("angelo.pro_scene_card", text=iface_("Procedural Crowd Studio"), translate=False)
            op.target_tab = "crowds"
            layout.separator()
        _draw_ops(layout, CROWD_OPS)


class ANGELO_MT_view3d_model(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_model"
    bl_label = "Model"

    def draw(self, _context):
        layout = self.layout
        _draw_ops(layout, MODEL_OPS)
        layout.separator()
        layout.menu(ANGELO_MT_view3d_painterly.bl_idname)
        layout.menu(ANGELO_MT_view3d_gsplat.bl_idname)
        layout.menu(ANGELO_MT_view3d_crowds.bl_idname)
        layout.menu(ANGELO_MT_view3d_detail.bl_idname)
        layout.menu(ANGELO_MT_view3d_helpers.bl_idname)


class ANGELO_MT_view3d_face(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_face"
    bl_label = "Face Expressions"

    def draw(self, _context):
        layout = self.layout
        _draw_ops(layout, FACE_OPS)
        # Guarded face grants (confirming markers, opening the live UDP port) route through the Face Expressions card
        # so F3 search (whose callback carries no button ticket) opens the card's guarded controls cleanly.
        if hasattr(bpy.types, "ANGELO_OT_face_card"):
            layout.operator("angelo.face_card", text=iface_("Markers Look Right"), translate=False)
            layout.operator("angelo.face_card", text=iface_("Live Face Capture"), translate=False)
        if hasattr(bpy.types, "ANGELO_OT_face_live_record"):
            from . import face_rig_live
            receiver = face_rig_live.receiver()
            recording = receiver is not None and receiver.status().get("recording", False)
            label = iface_("Stop and Key") if recording else iface_("Record Live Face")
            op = layout.operator("angelo.face_live_record", text=label, translate=False)
            op.action = "STOP" if recording else "START"


class ANGELO_MT_view3d_mmd(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_mmd"
    bl_label = "MikuMikuDance (PMX / VMD)"

    def draw(self, _context):
        _draw_ops(self.layout, MMD_OPS)


class ANGELO_MT_view3d_rig(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_rig"
    bl_label = "Rig"

    def draw(self, _context):
        layout = self.layout
        _draw_ops(layout, RIG_OPS)
        layout.separator()
        layout.menu(ANGELO_MT_view3d_face.bl_idname)
        layout.menu(ANGELO_MT_view3d_mmd.bl_idname)


class ANGELO_MT_view3d_physics(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_physics"
    bl_label = "Physics & Fluids"

    def draw(self, _context):
        _draw_ops(self.layout, PHYSICS_OPS)


class ANGELO_MT_view3d_render(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_render"
    bl_label = "Render"

    def draw(self, _context):
        _draw_ops(self.layout, RENDER_OPS)


class ANGELO_MT_view3d_pipeline(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_pipeline"
    bl_label = "Game, Arch & Pipeline"

    def draw(self, _context):
        _draw_ops(self.layout, PIPELINE_OPS)


class ANGELO_MT_view3d_inspect(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_inspect"
    bl_label = "Inspect"

    def draw(self, _context):
        _draw_ops(self.layout, INSPECT_OPS)


class ANGELO_MT_view3d_learn(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_learn"
    bl_label = "Learn"

    def draw(self, _context):
        _draw_ops(self.layout, LEARN_OPS)


class ANGELO_MT_view3d_tools(bpy.types.Menu):
    bl_idname = "ANGELO_MT_view3d_tools"
    bl_label = "Angelo"

    def draw(self, _context):
        layout = self.layout
        _draw_ops(layout, HUB_OPS)
        layout.separator()
        layout.menu(ANGELO_MT_view3d_model.bl_idname)
        layout.menu(ANGELO_MT_view3d_rig.bl_idname)
        layout.menu(ANGELO_MT_view3d_physics.bl_idname)
        layout.menu(ANGELO_MT_view3d_render.bl_idname)
        layout.menu(ANGELO_MT_view3d_pipeline.bl_idname)
        layout.menu(ANGELO_MT_view3d_inspect.bl_idname)
        layout.separator()
        layout.menu(ANGELO_MT_view3d_learn.bl_idname)


CLASSES = (
    ANGELO_MT_view3d_detail,
    ANGELO_MT_view3d_helpers,
    ANGELO_MT_view3d_painterly,
    ANGELO_MT_view3d_gsplat,
    ANGELO_MT_view3d_crowds,
    ANGELO_MT_view3d_face,
    ANGELO_MT_view3d_mmd,
    ANGELO_MT_view3d_model,
    ANGELO_MT_view3d_rig,
    ANGELO_MT_view3d_physics,
    ANGELO_MT_view3d_render,
    ANGELO_MT_view3d_pipeline,
    ANGELO_MT_view3d_inspect,
    ANGELO_MT_view3d_learn,
    ANGELO_MT_view3d_tools,
)


def _draw_view_menu(self, _context):
    layout = self.layout
    layout.separator()
    layout.menu(ANGELO_MT_view3d_tools.bl_idname)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_view.append(_draw_view_menu)


def unregister():
    bpy.types.VIEW3D_MT_view.remove(_draw_view_menu)
    for cls in reversed([c for c in CLASSES if getattr(c, "is_registered", False)]):
        bpy.utils.unregister_class(cls)
