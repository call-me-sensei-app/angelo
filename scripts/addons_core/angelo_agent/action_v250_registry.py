# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v2.5.0 native-action specs, rules, references, and dispatch (no bpy at import time).

Centralizes v2.5.0 extension tables so ``action_schemas``, ``action_catalog``, ``kind_notes``,
``derived_checks``, ``scene_binding``, and ``action_kernels`` stay strictly under the 500-line module budget.
"""

from . import (
    animator_pack_spec as _apack,
    char_conform_spec as _cconf,
    char_precision_spec as _cprec,
    deformable_solver_spec as _dsim,
    garment_pattern_spec as _gpat,
    garment_procedural_spec as _gproc,
    garment_studio_spec as _garm,
    light_mixer_spec as _lmix,
    puppet_pose_spec as _ppose,
    rig_transfer_spec as _rtx,
    takes_spec as _takes,
    volume_array_spec as _vol,
    wrinkle_maps_spec as _wrink,
)

V250_SCHEMAS = {
    **_garm.GARMENT_STUDIO_SCHEMAS,
    **_gpat.GARMENT_PATTERN_SCHEMAS,
    **_gproc.GARMENT_PROCEDURAL_SCHEMAS,
    **_dsim.DEFORMABLE_SCHEMAS,
    **_cprec.CHAR_PRECISION_SCHEMAS,
    **_cconf.CHAR_CONFORM_SCHEMAS,
    **_rtx.RIG_TRANSFER_SCHEMAS,
    **_takes.TAKES_SCHEMAS,
    **_lmix.LIGHT_MIXER_SCHEMAS,
    **_apack.ANIMATOR_PACK_SCHEMAS,
    **_ppose.PUPPET_POSE_SCHEMAS,
    **_vol.VOLUME_ARRAY_SCHEMAS,
    **_wrink.WRINKLE_MAPS_SCHEMAS,
}

V250_INDEXED_KINDS = _cprec.CHAR_PRECISION_INDEXED_KINDS
V250_TOPOLOGY_KINDS = _cprec.CHAR_PRECISION_TOPOLOGY_KINDS
V250_CREATE_KINDS = _garm.GARMENT_STUDIO_CREATE_KINDS
V250_SCENE_KINDS = _takes.TAKES_SCENE_KINDS | _lmix.LIGHT_MIXER_SCENE_KINDS

V250_MUTATIONS = {
    **_garm.GARMENT_STUDIO_MUTATIONS,
    **_gpat.GARMENT_PATTERN_MUTATIONS,
    **_gproc.GARMENT_PROCEDURAL_MUTATIONS,
    **_dsim.DEFORMABLE_MUTATIONS,
    **_cprec.CHAR_PRECISION_MUTATIONS,
    **_cconf.CHAR_CONFORM_MUTATIONS,
    **_rtx.RIG_TRANSFER_MUTATIONS,
    **_takes.TAKES_MUTATIONS,
    **_lmix.LIGHT_MIXER_MUTATIONS,
    **_apack.ANIMATOR_PACK_MUTATIONS,
    **_ppose.PUPPET_POSE_MUTATIONS,
    **_vol.VOLUME_ARRAY_MUTATIONS,
    **_wrink.WRINKLE_MAPS_MUTATIONS,
}

V250_CREATES = {
    **_garm.GARMENT_STUDIO_CREATES,
    "garment_procedural_shell": ["object", "mesh", "material"],
    **_takes.TAKES_CREATES,
    **_lmix.LIGHT_MIXER_CREATES,
    **_apack.ANIMATOR_PACK_CREATES,
    **_ppose.PUPPET_POSE_CREATES,
    **_rtx.RIG_TRANSFER_CREATES,
    **_vol.VOLUME_ARRAY_CREATES,
}

V250_NOTES = {
    **_garm.GARMENT_STUDIO_NOTES,
    **_gpat.GARMENT_PATTERN_NOTES,
    **_gproc.GARMENT_PROCEDURAL_NOTES,
    **_dsim.DEFORMABLE_NOTES,
    **_cprec.CHAR_PRECISION_NOTES,
    **_cconf.CHAR_CONFORM_NOTES,
    **_rtx.RIG_TRANSFER_NOTES,
    **_takes.TAKES_NOTES,
    **_lmix.LIGHT_MIXER_NOTES,
    **_apack.ANIMATOR_PACK_NOTES,
    **_ppose.PUPPET_POSE_NOTES,
    **_vol.VOLUME_ARRAY_NOTES,
    **_wrink.WRINKLE_MAPS_NOTES,
}

V250_SHAPE_KEY_DROPS = frozenset({
    "garment_sew_drape", "garment_quad_finalize", "garment_trim_shade", "garment_stylized_folds",
    "garment_pattern_tools", "garment_flat_retopo", "garment_procedural_shell", "deformable_physics_sim",
    "pose_rbf_corrective", "character_conform", "rig_transfer",
})

V250_GEOMETRY_KEEPS = frozenset({
    "garment_pattern_create", "garment_sew_drape", "garment_quad_finalize", "garment_trim_shade",
    "garment_stylized_folds", "garment_pattern_tools", "garment_flat_retopo", "garment_procedural_shell",
    "deformable_physics_sim", "wrinkle_tension_maps",
    "mesh_set_flow", "mesh_smart_extrude", "pose_rbf_corrective", "ref_board_audit", "character_conform", "rig_transfer",
    "scene_take_manage", "light_mixer_adjust", "light_gobo_ies",
    "anim_space_switch", "anim_rig_picker_build", "anim_leg_antipop", "anim_sliders", "anim_motion_tools",
    "tactile_hand_feel", "puppet_body_pose",
    "volume_sdf_build", "parametric_array_build", "uv_real_world_scale",
})


def v250_spec_rules():
    return {
        **_garm.garment_studio_spec_rules(),
        **_gpat.garment_pattern_spec_rules(),
        **_gproc.garment_procedural_spec_rules(),
        **_dsim.deformable_spec_rules(),
        **_cprec.char_precision_spec_rules(),
        **_cconf.char_conform_spec_rules(),
        **_rtx.rig_transfer_spec_rules(),
        **_takes.takes_spec_rules(),
        **_lmix.light_mixer_spec_rules(),
        **_apack.animator_pack_spec_rules(),
        **_ppose.puppet_pose_spec_rules(),
        **_vol.volume_array_spec_rules(),
        **_wrink.wrinkle_maps_spec_rules(),
    }


def v250_references(operation):
    return (
        _garm.garment_studio_references(operation)
        + _gpat.garment_pattern_references(operation)
        + _gproc.garment_procedural_references(operation)
        + _dsim.deformable_references(operation)
        + _cprec.char_precision_references(operation)
        + _cconf.char_conform_references(operation)
        + _rtx.rig_transfer_references(operation)
        + _takes.takes_references(operation)
        + _lmix.light_mixer_references(operation)
        + _apack.animator_pack_references(operation)
        + _ppose.puppet_pose_references(operation)
        + _vol.volume_array_references(operation)
        + _wrink.wrinkle_maps_references(operation)
    )


def v250_written_extra(operation):
    return (
        _garm.garment_studio_written_extra(operation)
        + _dsim.deformable_written_extra(operation)
        + _cconf.char_conform_written_extra(operation)
        + _rtx.rig_transfer_written_extra(operation)
    )


def v250_read_only_target(operation):
    """Return True when a v2.5.0 operation only reads its target object (does not mutate it)."""
    kind = operation.get("kind")
    if kind == "rig_transfer":
        op_mode = str((operation.get("parameters") or {}).get("operation", "TRANSFER")).upper()
        return op_mode in ("INSPECT", "BUILD_STUDIO_DONOR")
    if kind == "anim_leg_antipop":
        op_mode = str((operation.get("parameters") or {}).get("operation", "APPLY")).upper()
        return op_mode in ("INSPECT", "LIVE_SOFT_IK_INSPECT")
    if kind == "anim_motion_tools":
        op_mode = str((operation.get("parameters") or {}).get("operation", "")).upper()
        return op_mode in ("SELECTION_SET_INSPECT", "PATH_INSPECT", "MULTI_PIVOT_INSPECT")
    if kind == "deformable_physics_sim":
        op_mode = str((operation.get("parameters") or {}).get("operation", "SIMULATE_TIMELINE")).upper()
        return op_mode in ("INSPECT_IPC", "INSPECT_SWEEP", "CHECK_FIT_SLIDE")
    if kind == "garment_procedural_shell":
        op_mode = str((operation.get("parameters") or {}).get("operation", "")).upper()
        return op_mode in ("YARN_WEAVE_INSPECT", "COSTUME_TRIM_INSPECT", "FINISHED_VIEW_INSPECT")
    return False


def v250_resource_overrides(kind, params):
    if kind in _apack.ANIMATOR_PACK_SCHEMAS:
        return _apack.animator_pack_resource_overrides(kind, params)
    return None


def v250_work_counts(kind, params, base_counts):
    if kind in _garm.GARMENT_STUDIO_SCHEMAS:
        return _garm.garment_studio_work_counts(kind, params, base_counts)
    if kind in _gpat.GARMENT_PATTERN_SCHEMAS:
        return _gpat.garment_pattern_work_counts(kind, params, base_counts)
    if kind in _gproc.GARMENT_PROCEDURAL_SCHEMAS:
        return _gproc.garment_procedural_work_counts(kind, params, base_counts)
    if kind in _dsim.DEFORMABLE_SCHEMAS:
        return _dsim.deformable_work_counts(kind, params, base_counts)
    if kind in _cprec.CHAR_PRECISION_SCHEMAS:
        return _cprec.char_precision_work_counts(kind, params, base_counts)
    if kind in _cconf.CHAR_CONFORM_SCHEMAS:
        return _cconf.char_conform_work_counts(kind, params, base_counts)
    if kind in _rtx.RIG_TRANSFER_SCHEMAS:
        return _rtx.rig_transfer_work_counts(kind, params, base_counts)
    if kind in _takes.TAKES_SCHEMAS:
        return _takes.takes_work_counts(kind, params, base_counts)
    if kind in _lmix.LIGHT_MIXER_SCHEMAS:
        return _lmix.light_mixer_work_counts(kind, params, base_counts)
    if kind in _apack.ANIMATOR_PACK_SCHEMAS:
        return _apack.animator_pack_work_counts(kind, params, base_counts)
    if kind in _ppose.PUPPET_POSE_SCHEMAS:
        return _ppose.puppet_pose_work_counts(kind, params, base_counts)
    if kind in _vol.VOLUME_ARRAY_SCHEMAS:
        return _vol.volume_array_work_counts(kind, params, base_counts)
    if kind in _wrink.WRINKLE_MAPS_SCHEMAS:
        return _wrink.wrinkle_maps_work_counts(kind, params, base_counts)
    return None


def v250_apply_scene_or_create_kernel(context, operation):
    """Dispatch v2.5.0 scene-targeted or object-creating kernels (no object target resolved beforehand)."""
    kind = operation["kind"]
    if kind == "garment_pattern_create":
        from .action_garment_studio_ops import apply_garment_pattern_create
        return apply_garment_pattern_create(context, None, operation)
    if kind == "scene_take_manage":
        from .action_takes_ops import apply_scene_take_manage
        return apply_scene_take_manage(context, operation)
    if kind == "light_mixer_adjust":
        from .action_light_mixer_ops import apply_light_mixer_adjust
        return apply_light_mixer_adjust(context, operation)
    return None


def v250_apply_object_kernel(context, obj, operation):
    """Dispatch v2.5.0 object-targeted kernels."""
    kind = operation["kind"]
    if kind in {"garment_sew_drape", "garment_quad_finalize", "garment_trim_shade", "garment_stylized_folds", "wrinkle_tension_maps"}:
        from . import action_garment_studio_ops as garm_ops
        return {
            "garment_sew_drape": garm_ops.apply_garment_sew_drape,
            "garment_quad_finalize": garm_ops.apply_garment_quad_finalize,
            "garment_trim_shade": garm_ops.apply_garment_trim_shade,
            "garment_stylized_folds": garm_ops.apply_garment_stylized_folds,
            "wrinkle_tension_maps": garm_ops.apply_wrinkle_tension_maps,
        }[kind](context, obj, operation)
    if kind == "garment_pattern_tools":
        from .garment_pattern_ops import apply_garment_pattern_tools
        return apply_garment_pattern_tools(context, obj, operation)
    if kind == "garment_flat_retopo":
        from .garment_flat_retopo_ops import apply_garment_flat_retopo
        return apply_garment_flat_retopo(context, obj, operation)
    if kind == "garment_procedural_shell":
        from .garment_procedural_ops import apply_garment_procedural_shell
        return apply_garment_procedural_shell(context, obj, operation)
    if kind == "deformable_physics_sim":
        from .deformable_solver_ops import apply_deformable_physics_sim
        return apply_deformable_physics_sim(context, obj, operation)
    if kind in {"mesh_set_flow", "mesh_smart_extrude", "pose_rbf_corrective", "ref_board_audit"}:
        from . import action_char_precision_ops as cprec_ops
        return {
            "mesh_set_flow": cprec_ops.apply_mesh_set_flow,
            "mesh_smart_extrude": cprec_ops.apply_mesh_smart_extrude,
            "pose_rbf_corrective": cprec_ops.apply_pose_rbf_corrective,
            "ref_board_audit": cprec_ops.apply_ref_board_audit,
        }[kind](context, obj, operation)
    if kind == "character_conform":
        from .action_char_conform_ops import apply_character_conform
        return apply_character_conform(context, obj, operation)
    if kind == "rig_transfer":
        from .action_rig_transfer_ops import apply_rig_transfer
        return apply_rig_transfer(context, obj, operation)
    if kind == "light_gobo_ies":
        from .action_light_mixer_ops import apply_light_gobo_ies
        return apply_light_gobo_ies(context, obj, operation)
    if kind in {"anim_space_switch", "anim_rig_picker_build", "anim_leg_antipop", "anim_sliders", "anim_motion_tools"}:
        from . import action_animator_pack_ops as ap_ops
        return {
            "anim_space_switch": ap_ops.apply_anim_space_switch,
            "anim_rig_picker_build": ap_ops.apply_anim_rig_picker_build,
            "anim_leg_antipop": ap_ops.apply_anim_leg_antipop,
            "anim_sliders": ap_ops.apply_anim_sliders,
            "anim_motion_tools": ap_ops.apply_anim_motion_tools,
        }[kind](context, obj, operation)
    if kind in {"tactile_hand_feel", "puppet_body_pose"}:
        from . import puppet_pose_ops as pp_ops
        return {
            "tactile_hand_feel": pp_ops.apply_tactile_hand_feel,
            "puppet_body_pose": pp_ops.apply_puppet_body_pose,
        }[kind](context, obj, operation)
    if kind in {"volume_sdf_build", "parametric_array_build", "uv_real_world_scale"}:
        from . import action_volume_array_ops as vol_ops
        return {
            "volume_sdf_build": vol_ops.apply_volume_sdf_build,
            "parametric_array_build": vol_ops.apply_parametric_array_build,
            "uv_real_world_scale": vol_ops.apply_uv_real_world_scale,
        }[kind](context, obj, operation)
    return None
