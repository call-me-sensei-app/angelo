# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v2.7.0 + v3.0.0 native-action specs, rules, references & dispatch (NO_NUMPY_OK)."""

from . import action_v330_registry as _v330
from . import action_v400_registry as _v400
from . import agent_ux_spec as _aux
from . import arch_bim_spec as _arch
from . import foliage_program as _fol
from . import game_dev_spec as _gdev
from . import garment_pattern_graph_spec as _gpat
from . import hair_multiview_spec as _hmv
from . import hair_v330_spec as _h330
from . import image_to_pbr_spec as _i2pbr
from . import jewelry_spec as _jwl
from . import pro_dcc_spec as _pdcc
from . import v27_char_spec as _char
from . import v27_physics_spec as _phys
from . import v27_world_spec as _world
from . import v30_anim_comp_spec as _anim
from . import v30_fluids_spec as _fl
from . import v30_pipeline_spec as _pipe


V300_SCHEMAS = {
    **_phys.V27_PHYSICS_SCHEMAS,
    **_char.V27_CHAR_SCHEMAS,
    **_world.V27_WORLD_SCHEMAS,
    **_fl.V30_FLUIDS_SCHEMAS,
    **_pipe.V30_PIPELINE_SCHEMAS,
    **_anim.V30_ANIM_COMP_SCHEMAS,
    **_aux.AGENT_UX_SCHEMAS,
    **_gdev.GAME_DEV_SCHEMAS,
    **_arch.ARCH_BIM_SCHEMAS,
    **_pdcc.PRO_DCC_SCHEMAS,
    **_fol.FOLIAGE_SCHEMAS,
    **_gpat.GARMENT_PATTERN_GRAPH_SCHEMAS,
    **_h330.HAIR_V330_SCHEMAS,
    **_hmv.HAIR_MULTIVIEW_SCHEMAS,
    **_i2pbr.IMAGE_TO_PBR_SCHEMAS,
    **_jwl.JEWELRY_SCHEMAS,
    **_v330.V330_SCHEMAS,
    **_v400.V400_SCHEMAS,
}

V300_CREATE_KINDS = _v330.V330_CREATE_KINDS | _v400.V400_CREATE_KINDS | _hmv.HAIR_MULTIVIEW_CREATE_KINDS
V300_CREATES = {**_v330.V330_CREATES, **_v400.V400_CREATES, **_hmv.HAIR_MULTIVIEW_CREATES}

V300_SCENE_KINDS = (
    _phys.V27_PHYSICS_SCENE_KINDS
    | _char.V27_CHAR_SCENE_KINDS
    | _world.V27_WORLD_SCENE_KINDS
    | _fl.V30_FLUIDS_SCENE_KINDS
    | _pipe.V30_PIPELINE_SCENE_KINDS
    | _anim.V30_ANIM_COMP_SCENE_KINDS
    | _aux.AGENT_UX_SCENE_KINDS
    | _gdev.GAME_DEV_SCENE_KINDS
    | _arch.ARCH_BIM_SCENE_KINDS
    | _pdcc.PRO_DCC_SCENE_KINDS
    | _fol.FOLIAGE_SCENE_KINDS
    | _gpat.GARMENT_PATTERN_GRAPH_SCENE_KINDS
    | _h330.HAIR_V330_SCENE_KINDS
    | _hmv.HAIR_MULTIVIEW_SCENE_KINDS
    | _i2pbr.IMAGE_TO_PBR_SCENE_KINDS
    | _jwl.JEWELRY_SCENE_KINDS
    | _v330.V330_SCENE_KINDS
    | _v400.V400_SCENE_KINDS
)

V300_MUTATIONS = {
    **_phys.V27_PHYSICS_MUTATIONS,
    **_char.V27_CHAR_MUTATIONS,
    **_world.V27_WORLD_MUTATIONS,
    **_fl.V30_FLUIDS_MUTATIONS,
    **_pipe.V30_PIPELINE_MUTATIONS,
    **_anim.V30_ANIM_COMP_MUTATIONS,
    **_aux.AGENT_UX_MUTATIONS,
    **_gdev.GAME_DEV_MUTATIONS,
    **_arch.ARCH_BIM_MUTATIONS,
    **_pdcc.PRO_DCC_MUTATIONS,
    **_fol.FOLIAGE_MUTATIONS,
    **_gpat.GARMENT_PATTERN_GRAPH_MUTATIONS,
    **_h330.HAIR_V330_MUTATIONS,
    **_hmv.HAIR_MULTIVIEW_MUTATIONS,
    **_i2pbr.IMAGE_TO_PBR_MUTATIONS,
    **_jwl.JEWELRY_MUTATIONS,
    **_v330.V330_MUTATIONS,
    **_v400.V400_MUTATIONS,
}

V300_NOTES = {
    **_phys.V27_PHYSICS_NOTES,
    **_char.V27_CHAR_NOTES,
    **_world.V27_WORLD_NOTES,
    **_fl.V30_FLUIDS_NOTES,
    **_pipe.V30_PIPELINE_NOTES,
    **_anim.V30_ANIM_COMP_NOTES,
    **_aux.AGENT_UX_NOTES,
    **_gdev.GAME_DEV_NOTES,
    **_arch.ARCH_BIM_NOTES,
    **_pdcc.PRO_DCC_NOTES,
    **_fol.FOLIAGE_NOTES,
    **_gpat.GARMENT_PATTERN_GRAPH_NOTES,
    **_h330.HAIR_V330_NOTES,
    **_hmv.HAIR_MULTIVIEW_NOTES,
    **_i2pbr.IMAGE_TO_PBR_NOTES,
    **_jwl.JEWELRY_NOTES,
    **_v330.V330_NOTES,
    **_v400.V400_NOTES,
}

V300_GEOMETRY_KEEPS = (
    _phys.V27_PHYSICS_GEOMETRY_KEEPS
    | _char.V27_CHAR_GEOMETRY_KEEPS
    | _world.V27_WORLD_GEOMETRY_KEEPS
    | _fl.V30_FLUIDS_GEOMETRY_KEEPS
    | _pipe.V30_PIPELINE_GEOMETRY_KEEPS
    | _anim.V30_ANIM_COMP_GEOMETRY_KEEPS
    | _aux.AGENT_UX_GEOMETRY_KEEPS
    | _gdev.GAME_DEV_GEOMETRY_KEEPS
    | _arch.ARCH_BIM_GEOMETRY_KEEPS
    | _pdcc.PRO_DCC_GEOMETRY_KEEPS
    | _fol.FOLIAGE_GEOMETRY_KEEPS
    | _gpat.GARMENT_PATTERN_GRAPH_GEOMETRY_KEEPS
    | _h330.HAIR_V330_GEOMETRY_KEEPS
    | _hmv.HAIR_MULTIVIEW_GEOMETRY_KEEPS
    | _i2pbr.IMAGE_TO_PBR_GEOMETRY_KEEPS
    | _jwl.JEWELRY_GEOMETRY_KEEPS
    | _v330.V330_GEOMETRY_KEEPS
    | _v400.V400_GEOMETRY_KEEPS
)


def v300_spec_rules():
    return {
        **_phys.v27_physics_spec_rules(),
        **_char.v27_char_spec_rules(),
        **_world.v27_world_spec_rules(),
        **_fl.v30_fluids_spec_rules(),
        **_pipe.v30_pipeline_spec_rules(),
        **_anim.v30_anim_comp_spec_rules(),
        **_aux.agent_ux_spec_rules(),
        **_gdev.game_dev_spec_rules(),
        **_arch.arch_bim_spec_rules(),
        **_pdcc.pro_dcc_spec_rules(),
        **_fol.foliage_spec_rules(),
        **_gpat.garment_pattern_graph_spec_rules(),
        **_h330.hair_v330_spec_rules(),
        **_hmv.hair_multiview_spec_rules(),
        **_i2pbr.image_to_pbr_spec_rules(),
        **_jwl.jewelry_spec_rules(),
        **_v330.v330_spec_rules(),
        **_v400.v400_spec_rules(),
    }


def v300_references(operation):
    return (
        list(_phys.v27_physics_references(operation))
        + list(_char.v27_char_references(operation))
        + list(_world.v27_world_references(operation))
        + list(_fl.v30_fluids_references(operation))
        + list(_pipe.v30_pipeline_references(operation))
        + list(_anim.v30_anim_comp_references(operation))
        + list(_gdev.game_dev_references(operation))
        + list(_arch.arch_bim_references(operation))
        + list(_pdcc.pro_dcc_references(operation))
        + list(_fol.foliage_references(operation))
        + list(_gpat.garment_pattern_graph_references(operation))
        + list(_h330.hair_v330_references(operation))
        + list(_hmv.hair_multiview_references(operation))
        + list(_i2pbr.image_to_pbr_references(operation))
        + list(_jwl.jewelry_references(operation))
        + list(_v330.v330_references(operation))
        + list(_v400.v400_references(operation))
    )


def v300_written_extra(operation):
    kind = operation.get("kind")
    p = operation.get("parameters") or {}
    if kind == "game_preflight_export":
        if p.get("operation") in {"AUTO_FIX_AND_EXPORT", "RETARGET_SKELETON", "BAKE_PIVOT_PAINTER"}:
            return list(_gdev.game_dev_references(operation))
    if kind == "arch_bim_build" and p.get("host_wall"):
        return [p["host_wall"]]
    if kind == "arch_sun_study" and p.get("operation") == "DAYLIGHT_HEATMAP" and p.get("probe_object"):
        return [p["probe_object"]]
    if kind == "arch_2d_drawing" and p.get("operation") == "SECTION_CUT_POCHE":
        return [h for h in p.get("target_objects", ()) if isinstance(h, str) and h]
    if kind == "fluid_liquid_sim":
        return [h for k in ("coupled_rigid_objects", "coupled_cloth_objects") for h in p.get(k, ()) if isinstance(h, str) and h]
    if kind == "multiphysics_coupled_sim":
        if str(p.get("operation", "SIMULATE")).upper() != "SIMULATE":
            return []
        return [h for k in ("cloth_objects", "strand_objects", "rigid_objects", "soft_body_objects") for h in p.get(k, ()) if isinstance(h, str) and h]
    if kind == "time_editor_clips":
        return [p[k] for k in ("armature", "face_mesh", "camera_object") if isinstance(p.get(k), str) and p.get(k)]
    if kind in {"anim_polish_ops", "heavy_scene_perf"} and p.get("target_object"):
        return [p["target_object"]]
    if kind == "garment_pattern_graph" and p.get("operation") not in ("INSPECT", "SUGGEST_SEAMS") and p.get("garment_object"):
        return [p["garment_object"]]
    if kind == "jewelry_ring_build" and p.get("operation") == "RESIZE" and p.get("target_ring"):
        return [p["target_ring"]] + [h for h in p.get("crown_objects", ()) if isinstance(h, str) and h]
    if kind == "jewelry_setting_build" and p.get("host_object"):
        op = str(p.get("operation", "")).upper()
        if op == "SEAT_CUT" or (op == "RING_ENGRAVE" and p.get("apply_boolean", True)):
            return [p["host_object"]]
    if kind == "hair_physics_rig" and p.get("target_armature"):
        return [p["target_armature"]]
    if kind == "jewelry_preflight":
        op = str(p.get("operation", "")).upper()
        if op == "THICKEN_THIN_WALLS" or (op == "PREFLIGHT_CHECK" and p.get("create_heatmap", True)):
            return [h for h in p.get("target_objects", ()) if isinstance(h, str) and h]
    if kind in _v400.V400_SCHEMAS:
        return _v400.v400_written_extra(operation)
    return _v330.v330_written_extra(operation)


def v300_read_only_target(operation):
    kind = operation.get("kind")
    op_mode = str((operation.get("parameters") or {}).get("operation", "")).upper()
    if kind == "fluid_liquid_sim":
        return (op_mode or "SIMULATE") == "INSPECT_APIC"
    if kind == "multiphysics_coupled_sim":
        return op_mode in ("DOMAIN_PREVIEW", "INSPECT_FLOW", "INSPECT_RECIPE")
    if kind == "garment_pattern_graph":
        return op_mode in ("INSPECT", "SUGGEST_SEAMS")
    if kind in _v400.V400_SCHEMAS:
        return _v400.v400_read_only_target(operation)
    return False


def v300_work_counts(kind, params, base_counts):
    if kind not in V300_SCHEMAS:
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "material_fracture_sim":
        n = max(2, int(params.get("shard_count", 8)))
        return v + n * 16, e + n * 24, f + n * 12
    if kind == "terrain_erosion_sim":
        g = max(8, int(params.get("grid_size", 48)))
        return max(v, g * g), max(e, 2 * g * (g - 1)), max(f, (g - 1) * (g - 1))
    if kind == "groom_stack_ops":
        sc = max(4, int(params.get("strand_count", 24)))
        pts = max(3, int(params.get("points_per_strand", 8)))
        return v + sc * pts, e + sc * (pts - 1), f
    if kind == "mesh_to_hair_groom":
        from .studios.anyhair.presets import estimate_mesh_to_hair_counts
        est = estimate_mesh_to_hair_counts(params, native_available=True)
        if est["output_mode"] == "HAIR_CARDS":
            tb = est["triangle_budget"]
            return v + tb, e + tb * 2, f + tb
        tp = min(est["total_points"], 4_000_000)
        ep = min(est["curves"] * max(1, est["points_per_curve"] - 1), 4_000_000)
        return v + tp, e + ep, f
    if kind == "crowd_navmesh_sim":
        ag = max(1, int(params.get("agent_count", 8)))
        return v + ag * 24, e + ag * 36, f + ag * 12
    if kind == "fluid_smoke_fire_sim":
        g = max(8, int(params.get("grid_res", 16)))
        return max(v, min(g * g * g, 200000)), e, f
    if kind == "fluid_liquid_sim":
        if str(params.get("operation", "SIMULATE")).upper() == "INSPECT_APIC":
            return v, e, f
        pc = max(16, int(params.get("particle_count", 256)))
        if str(params.get("solver_mode", "AUTO")).upper() != "PBF":
            pc = min(pc, 65536)
        return max(v, pc * 4), max(e, pc * 6), max(f, pc * 2)
    if kind == "field_particle_sim":
        pc = max(16, int(params.get("particle_count", 256)))
        return max(v, pc * 4), max(e, pc * 6), max(f, pc * 2)
    if kind == "garment_pattern_graph":
        return _gpat.garment_pattern_graph_work_counts(kind, params, base_counts)
    if kind == "jewelry_ring_build":
        rs = max(24, int(params.get("ring_segments", 96)))
        ps = max(12, int(params.get("profile_segments", 24)))
        return v + rs * ps, e + rs * ps * 2, f + rs * ps
    if kind == "jewelry_gem_build":
        return v + 128, e + 240, f + 120
    if kind == "time_editor_clips":
        blend = max(0, int(params.get("blend_frames", 6)))
        layers = 1 + (1 if params.get("face_action") else 0) + (1 if params.get("camera_action") else 0)
        return max(v, 32 * layers + blend * 4), e, f
    if kind == "jewelry_setting_build":
        op = str(params.get("operation", "PRONG_HEAD")).upper()
        if op == "PAVE_CURVE":
            n_est = min(512, max(12, int(2.0 * 3.1416 * float(params.get("halo_radius_mm", 8.8)) / max(0.8, float(params.get("start_gem_mm", 1.5)) + float(params.get("gap_mm", 0.2))))))
            return v + n_est * 75, e + n_est * 150, f + n_est * 80
        if op == "RING_ENGRAVE":
            tl = max(4, len(str(params.get("engrave_text", "18K"))))
            return v + tl * 120, e + tl * 240, f + tl * 120
        return v + 600, e + 1200, f + 600
    if kind in _hmv.HAIR_MULTIVIEW_SCHEMAS:
        return _hmv.hair_multiview_work_counts(kind, params, base_counts)
    if kind in _v330.V330_SCHEMAS:
        res = _v330.v330_work_counts(kind, params, base_counts)
        if res is not None:
            return res
    if kind in _v400.V400_SCHEMAS:
        res = _v400.v400_work_counts(kind, params, base_counts)
        if res is not None:
            return res
    return v, e, f


def v300_apply_scene_or_create_kernel(context, operation):
    kind = operation["kind"]
    if kind == "multiphysics_coupled_sim":
        from .multiphysics_ops import apply_multiphysics_coupled_sim
        return apply_multiphysics_coupled_sim(context, operation)
    if kind == "creature_rig_locomotion":
        from .groom_rig_ops import apply_creature_rig_locomotion
        return apply_creature_rig_locomotion(context, operation)
    if kind == "crowd_navmesh_sim":
        from .terrain_crowd_ops import apply_crowd_navmesh_sim
        return apply_crowd_navmesh_sim(context, operation)
    if kind == "cad_import_ops":
        from .cad_import_ops import apply_cad_import_ops
        return apply_cad_import_ops(context, operation)
    if kind == "fluid_smoke_fire_sim":
        from .fluid_sim_ops import apply_fluid_smoke_fire_sim
        return apply_fluid_smoke_fire_sim(context, operation)
    if kind == "fluid_liquid_sim":
        from .fluid_sim_ops import apply_fluid_liquid_sim
        return apply_fluid_liquid_sim(context, operation)
    if kind == "field_particle_sim":
        from .particle_field_ops import apply_field_particle_sim
        return apply_field_particle_sim(context, operation)
    if kind == "usd_stage_edit":
        from .usd_stage_ops import apply_usd_stage_edit
        return apply_usd_stage_edit(context, operation)
    if kind == "batch_pipeline_flow":
        from .batch_pipeline_ops import apply_batch_pipeline_flow
        return apply_batch_pipeline_flow(context, operation)
    if kind == "engine_asset_link":
        from .engine_asset_ops import apply_engine_asset_link
        return apply_engine_asset_link(context, operation)
    if kind == "time_editor_clips":
        from .flesh_time_ops import apply_time_editor_clips
        return apply_time_editor_clips(context, operation)
    if kind == "heavy_scene_perf":
        from .perf_deep_exr_ops import apply_heavy_scene_perf
        return apply_heavy_scene_perf(context, operation)
    if kind == "deep_exr_exchange":
        from .perf_deep_exr_ops import apply_deep_exr_exchange
        return apply_deep_exr_exchange(context, operation)
    if kind == "scene_checkpoint":
        from .scene_checkpoint_ops import apply_scene_checkpoint
        return apply_scene_checkpoint(context, operation)
    if kind == "scene_verify_snapshot":
        from .agent_verify_ux import apply_scene_verify_snapshot
        return apply_scene_verify_snapshot(context, operation)
    if kind == "action_catalog_search":
        from .agent_verify_ux import apply_action_catalog_search
        return apply_action_catalog_search(context, operation)
    if kind == "game_preflight_export":
        from .game_uv_engine_ops import apply_game_preflight_export
        return apply_game_preflight_export(context, operation)
    if kind == "arch_bim_build":
        from .arch_parametric_ops import apply_arch_bim_build
        return apply_arch_bim_build(context, operation)
    if kind == "arch_ifc_io":
        from .arch_ifc_ops import apply_arch_ifc_io
        return apply_arch_ifc_io(context, operation)
    if kind == "arch_sun_study":
        from .arch_sun_ops import apply_arch_sun_study
        return apply_arch_sun_study(context, operation)
    if kind == "arch_2d_drawing":
        from .arch_drawing_site_ops import apply_arch_2d_drawing
        return apply_arch_2d_drawing(context, operation)
    if kind == "arch_site_context":
        from .arch_drawing_site_ops import apply_arch_site_context
        return apply_arch_site_context(context, operation)
    if kind == "mpm_continuum_sim":
        from .pro_dcc_ops import apply_mpm_continuum_sim
        return apply_mpm_continuum_sim(context, operation)
    if kind == "wedge_dependency_graph":
        from .pro_dcc_ops import apply_wedge_dependency_graph
        return apply_wedge_dependency_graph(context, operation)
    if kind == "digital_asset_package":
        from .pro_dcc_ops import apply_digital_asset_package
        return apply_digital_asset_package(context, operation)
    if kind == "modular_rail_sweep":
        from .pro_dcc_ops import apply_modular_rail_sweep
        return apply_modular_rail_sweep(context, operation)
    if kind == "frustum_scatter":
        from .pro_dcc_ops import apply_frustum_scatter
        return apply_frustum_scatter(context, operation)
    if kind == "anim_polish_ops":
        from .pro_dcc_anim_ops import apply_anim_polish_ops
        return apply_anim_polish_ops(context, operation)
    if kind == "foliage_studio":
        from .foliage_program import apply_foliage_studio
        return apply_foliage_studio(context, operation)
    if kind == "foliage_generate":
        from .foliage_program import apply_foliage_generate
        return apply_foliage_generate(context, operation)
    if kind == "garment_pattern_graph":
        from .garment_pattern_graph_ops import apply_garment_pattern_graph
        return apply_garment_pattern_graph(context, operation)
    if kind == "jewelry_ring_build":
        from .jewelry_program import apply_jewelry_ring_build
        return apply_jewelry_ring_build(context, operation)
    if kind == "jewelry_gem_build":
        from .jewelry_program import apply_jewelry_gem_build
        return apply_jewelry_gem_build(context, operation)
    if kind == "jewelry_setting_build":
        from .jewelry_program import apply_jewelry_setting_build
        return apply_jewelry_setting_build(context, operation)
    if kind == "jewelry_preflight":
        from .jewelry_program import apply_jewelry_preflight
        return apply_jewelry_preflight(context, operation)
    if kind == "hair_multiview_trace":
        from .hair_multiview_program import apply_hair_multiview_trace
        return apply_hair_multiview_trace(context, operation)
    if kind == "hair_turnaround_compare":
        from .hair_multiview_program import apply_hair_turnaround_compare
        return apply_hair_turnaround_compare(context, operation)
    if kind in _v400.V400_SCHEMAS:
        return _v400.v400_apply_scene_or_create_kernel(context, operation)
    return _v330.v330_apply_scene_or_create_kernel(context, operation)


def v300_apply_object_kernel(context, obj, operation):
    kind = operation["kind"]
    if kind == "edit_poly_stack":
        from .pro_dcc_ops import apply_edit_poly_stack
        return apply_edit_poly_stack(context, obj, operation)
    if kind == "game_cage_bake":
        from .game_cage_bake_ops import apply_game_cage_bake
        return apply_game_cage_bake(context, obj, operation)
    if kind == "game_lod_impostor":
        from .game_lod_hulls_ops import apply_game_lod_impostor
        return apply_game_lod_impostor(context, obj, operation)
    if kind == "game_collision_hulls":
        from .game_lod_hulls_ops import apply_game_collision_hulls
        return apply_game_collision_hulls(context, obj, operation)
    if kind == "game_uv_kit":
        from .game_uv_engine_ops import apply_game_uv_kit
        return apply_game_uv_kit(context, obj, operation)
    if kind == "material_fracture_sim":
        from .material_fracture_ops import apply_material_fracture_sim
        return apply_material_fracture_sim(context, obj, operation)
    if kind == "neural_deformer_ops":
        from .neural_deformer_ops import apply_neural_deformer_ops
        return apply_neural_deformer_ops(context, obj, operation)
    if kind == "groom_stack_ops":
        from .groom_rig_ops import apply_groom_stack_ops
        return apply_groom_stack_ops(context, obj, operation)
    if kind == "mesh_to_hair_groom":
        from .mesh_to_hair_ops import apply_mesh_to_hair_groom
        return apply_mesh_to_hair_groom(context, obj, operation)
    if kind == "terrain_erosion_sim":
        from .terrain_crowd_ops import apply_terrain_erosion_sim
        return apply_terrain_erosion_sim(context, obj, operation)
    if kind == "sculpt_layer_ops":
        from .sculpt_proc_ops import apply_sculpt_layer_ops
        return apply_sculpt_layer_ops(context, obj, operation)
    if kind == "proc_texture_graph":
        from .sculpt_proc_ops import apply_proc_texture_graph
        return apply_proc_texture_graph(context, obj, operation)
    if kind == "geonodes_math_expr":
        from .sculpt_proc_ops import apply_geonodes_math_expr
        return apply_geonodes_math_expr(context, obj, operation)
    if kind == "attribute_visualizer":
        from .sculpt_proc_ops import apply_attribute_visualizer
        return apply_attribute_visualizer(context, obj, operation)
    if kind == "flesh_dynamic_sim":
        from .flesh_time_ops import apply_flesh_dynamic_sim
        return apply_flesh_dynamic_sim(context, obj, operation)
    if kind in _h330.HAIR_V330_SCHEMAS:
        from .hair_v330_program import apply_hair_v330_op
        return apply_hair_v330_op(context, obj, operation)
    if kind == "image_to_pbr":
        from .image_to_pbr_ops import apply_image_to_pbr
        return apply_image_to_pbr(context, obj, operation)
    return _v330.v330_apply_object_kernel(context, obj, operation)
