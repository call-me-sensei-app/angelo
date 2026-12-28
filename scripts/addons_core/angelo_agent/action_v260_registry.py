# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v2.6.0 native-action specs, rules, references, and dispatch (NO_NUMPY_OK)."""

from . import action_v300_registry as _v300
from . import blockout_video_spec as _bv
from . import mograph_fields_spec as _mg
from . import openpbr_spec as _opbr
from . import pbr_paint_spec as _pbr
from . import pro_scene_spec as _ps
from . import skin_voxel_spec as _sv


V260_SCHEMAS = {
    **_bv.BLOCKOUT_VIDEO_SCHEMAS,
    **_pbr.PBR_PAINT_SCHEMAS,
    **_opbr.OPENPBR_SCHEMAS,
    **_mg.MOGRAPH_SCHEMAS,
    **_ps.PRO_SCENE_SCHEMAS,
    **_sv.SKIN_VOXEL_SCHEMAS,
    **_v300.V300_SCHEMAS,
}

V260_INDEXED_KINDS = frozenset()
V260_TOPOLOGY_KINDS = frozenset()
V260_CREATE_KINDS = _v300.V300_CREATE_KINDS
V260_SCENE_KINDS = (
    _bv.BLOCKOUT_VIDEO_SCENE_KINDS
    | _opbr.OPENPBR_SCENE_KINDS
    | _mg.MOGRAPH_SCENE_KINDS
    | _ps.PRO_SCENE_SCENE_KINDS
    | _sv.SKIN_VOXEL_SCENE_KINDS
    | _v300.V300_SCENE_KINDS
)

V260_MUTATIONS = {
    **_bv.BLOCKOUT_VIDEO_MUTATIONS,
    **_pbr.PBR_PAINT_MUTATIONS,
    **_opbr.OPENPBR_MUTATIONS,
    **_mg.MOGRAPH_MUTATIONS,
    **_ps.PRO_SCENE_MUTATIONS,
    **_sv.SKIN_VOXEL_MUTATIONS,
    **_v300.V300_MUTATIONS,
}

V260_CREATES = dict(_v300.V300_CREATES)

V260_NOTES = {
    **_bv.BLOCKOUT_VIDEO_NOTES,
    **_pbr.PBR_PAINT_NOTES,
    **_opbr.OPENPBR_NOTES,
    **_mg.MOGRAPH_NOTES,
    **_ps.PRO_SCENE_NOTES,
    **_sv.SKIN_VOXEL_NOTES,
    **_v300.V300_NOTES,
}

V260_GEOMETRY_KEEPS = frozenset({
    "blockout_video_render",
    "pbr_paint_layer",
    *_opbr.OPENPBR_GEOMETRY_KEEPS,
    *_mg.MOGRAPH_GEOMETRY_KEEPS,
    *_ps.PRO_SCENE_GEOMETRY_KEEPS,
    *_sv.SKIN_VOXEL_GEOMETRY_KEEPS,
    *_v300.V300_GEOMETRY_KEEPS,
})


def v260_spec_rules():
    return {
        **_bv.blockout_video_spec_rules(),
        **_pbr.pbr_paint_spec_rules(),
        **_opbr.openpbr_spec_rules(),
        **_mg.mograph_spec_rules(),
        **_ps.pro_scene_spec_rules(),
        **_sv.skin_voxel_spec_rules(),
        **_v300.v300_spec_rules(),
    }


def v260_references(operation):
    return (list(_bv.blockout_video_references(operation))
            + list(_opbr.openpbr_references(operation))
            + list(_mg.mograph_references(operation))
            + list(_ps.pro_scene_references(operation))
            + list(_sv.skin_voxel_references(operation))
            + list(_v300.v300_references(operation)))


def v260_written_extra(operation):
    return list(_v300.v300_written_extra(operation))


def v260_read_only_target(operation):
    return _v300.v300_read_only_target(operation)


def v260_work_counts(kind, params, base_counts):
    if kind in _bv.BLOCKOUT_VIDEO_SCHEMAS:
        return _bv.blockout_video_work_counts(kind, params, base_counts)
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind in _pbr.PBR_PAINT_SCHEMAS or kind in _opbr.OPENPBR_SCHEMAS or kind in _sv.SKIN_VOXEL_SCHEMAS:
        return v, e, f
    if kind == "mograph_cloner_effector":
        n = max(1, int(params.get("count_x", 1)) * int(params.get("count_y", 1)) * int(params.get("count_z", 1)))
        return v * n, e * n, f * n
    if kind == "voronoi_fracture":
        cells = max(2, int(params.get("cell_count", 8)))
        return v + cells * 16, e + cells * 24, f + cells * 12
    if kind == "motion_text_3d":
        n_ch = max(1, len(str(params.get("text", "ANGELO"))))
        return max(v, n_ch * 48), max(e, n_ch * 72), max(f, n_ch * 28)
    if kind in _mg.MOGRAPH_SCHEMAS:
        return v, e, f
    if kind == "live_primitive_update":
        seg = max(4, int(params.get("segments", 24)))
        rings = max(3, int(params.get("rings", 12)))
        return max(v, seg * rings), max(e, seg * rings * 2), max(f, seg * rings)
    if kind in _ps.PRO_SCENE_SCHEMAS:
        return v, e, f
    return _v300.v300_work_counts(kind, params, base_counts)


def v260_apply_scene_or_create_kernel(context, operation):
    kind = operation["kind"]
    if kind == "blockout_video_render":
        from .blockout_video_ops import apply_blockout_video_render
        return apply_blockout_video_render(context, operation)
    if kind == "materialx_io":
        from .openpbr_ops import apply_materialx_io
        return apply_materialx_io(context, operation)
    if kind == "mograph_tracer":
        from .mograph_fx_ops import apply_mograph_tracer
        return apply_mograph_tracer(context, operation)
    if kind == "scene_group_object":
        from .pro_scene_ops import apply_scene_group_object
        return apply_scene_group_object(context, operation)
    if kind == "instanced_modifier_sync":
        from .pro_scene_ops import apply_instanced_modifier_sync
        return apply_instanced_modifier_sync(context, operation)
    if kind == "multi_object_property_edit":
        from .pro_scene_ops import apply_multi_object_property_edit
        return apply_multi_object_property_edit(context, operation)
    if kind == "playback_cache_manage":
        from .skin_voxel_ops import apply_playback_cache_manage
        return apply_playback_cache_manage(context, operation)
    return _v300.v300_apply_scene_or_create_kernel(context, operation)


def v260_apply_object_kernel(context, obj, operation):
    kind = operation["kind"]
    if kind == "pbr_paint_layer":
        from .pbr_paint_ops import apply_pbr_paint_layer
        return apply_pbr_paint_layer(context, obj, operation)
    if kind == "openpbr_material":
        from .openpbr_ops import apply_openpbr_material
        return apply_openpbr_material(context, obj, operation)
    if kind == "parallax_occlusion_map":
        from .openpbr_ops import apply_parallax_occlusion_map
        return apply_parallax_occlusion_map(context, obj, operation)
    if kind == "mograph_field_stack":
        from .mograph_fields_ops import apply_mograph_field_stack
        return apply_mograph_field_stack(context, obj, operation)
    if kind == "mograph_cloner_effector":
        from .mograph_fields_ops import apply_mograph_cloner_effector
        return apply_mograph_cloner_effector(context, obj, operation)
    if kind == "voronoi_fracture":
        from .mograph_fx_ops import apply_voronoi_fracture
        return apply_voronoi_fracture(context, obj, operation)
    if kind == "motion_text_3d":
        from .mograph_fx_ops import apply_motion_text_3d
        return apply_motion_text_3d(context, obj, operation)
    if kind == "live_primitive_update":
        from .pro_scene_ops import apply_live_primitive_update
        return apply_live_primitive_update(context, obj, operation)
    if kind == "spline_pro_ops":
        from .spline_pro_ops import apply_spline_pro_ops
        return apply_spline_pro_ops(context, obj, operation)
    if kind == "skin_voxel_bind":
        from .skin_voxel_ops import apply_skin_voxel_bind
        return apply_skin_voxel_bind(context, obj, operation)
    if kind == "skin_weight_layer":
        from .skin_voxel_ops import apply_skin_weight_layer
        return apply_skin_weight_layer(context, obj, operation)
    return _v300.v300_apply_object_kernel(context, obj, operation)
