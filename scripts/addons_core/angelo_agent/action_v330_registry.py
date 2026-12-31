# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v3.3.0 coding-agent native-action registry (NO_NUMPY_OK).

Unifies WS-1 (procedural geometry + repeat), WS-2 (scene_assemble + 13 generate
kits), and WS-3 (rig/anim + nodes/compositor/scene domains) into a single
pure-Python registry plugged cleanly into ``action_v300_registry``.
"""

from . import char_lod_spec as _clod
from . import char_portrait_spec as _cprt
from . import char_pose_spec as _cpos
from . import char_studio_spec as _cstu
from . import face_eye_spec as _feye
from . import fracture_damage_spec as _fdmg
from . import gltf_conformance_spec as _gltfc
from . import hair_card_studio_spec as _hcs
from . import hand_motion_spec as _hmot
from . import ref_sandbox_spec as _rsb
from . import motion_studio_v330_spec as _mstu
from . import generate_kit_spec as _gen
from . import mesh_from_data_spec as _mfd
from . import mesh_profile_spec as _mpr
from . import mesh_surface_spec as _msf
from . import repeat_spec as _rep
from . import scene_assemble_spec as _asm
from . import v330_asset_io_spec as _aio
from . import v330_domain_nodes_scene_spec as _dns
from . import v330_domain_rig_anim_spec as _dra
from . import v330_mesh_pipeline_spec as _mpipe
from . import v330_texture_bake_spec as _tbk

V330_SCHEMAS = {
    **_mfd.MESH_FROM_DATA_SCHEMAS,
    **_mpr.MESH_PROFILE_SCHEMAS,
    **_msf.MESH_SURFACE_SCHEMAS,
    **_rep.REPEAT_SCHEMAS,
    **_gen.GENERATE_KIT_SCHEMAS,
    **_asm.SCENE_ASSEMBLE_SCHEMAS,
    **_dra.V330_RIG_ANIM_SCHEMAS,
    **_dns.V330_NODES_SCENE_SCHEMAS,
    **_aio.V330_ASSET_IO_SCHEMAS,
    **_tbk.V330_TEXTURE_BAKE_SCHEMAS,
    **_mpipe.V330_MESH_PIPELINE_SCHEMAS,
    **_cstu.CHAR_STUDIO_SCHEMAS,
    **_fdmg.FRACTURE_DAMAGE_SCHEMAS,
    **_mstu.MOTION_STUDIO_V330_SCHEMAS,
    **_hmot.HAND_MOTION_SCHEMAS,
    **_feye.FACE_EYE_SCHEMAS,
    **_cpos.CHAR_POSE_SCHEMAS,
    **_cprt.CHAR_PORTRAIT_SCHEMAS,
    **_clod.CHAR_LOD_SCHEMAS,
    **_gltfc.GLTF_CONF_SCHEMAS,
    **_hcs.HAIR_CARD_STUDIO_SCHEMAS,
    **_rsb.REF_SANDBOX_SCHEMAS,
}

V330_CREATE_KINDS = (
    _mfd.MESH_FROM_DATA_CREATE_KINDS
    | _mpr.MESH_PROFILE_CREATE_KINDS
    | _msf.MESH_SURFACE_CREATE_KINDS
    | _rep.REPEAT_CREATE_KINDS
    | _gen.GENERATE_KIT_CREATE_KINDS
    | _asm.SCENE_ASSEMBLE_CREATE_KINDS
    | _dra.V330_RIG_ANIM_CREATE_KINDS
    | _dns.V330_NODES_SCENE_CREATE_KINDS
    | _aio.V330_ASSET_IO_CREATE_KINDS
    | _tbk.V330_TEXTURE_BAKE_CREATE_KINDS
    | _mpipe.V330_MESH_PIPELINE_CREATE_KINDS
    | _cstu.CHAR_STUDIO_CREATE_KINDS
    | _fdmg.FRACTURE_DAMAGE_CREATE_KINDS
    | _mstu.MOTION_STUDIO_V330_CREATE_KINDS
    | _hmot.HAND_MOTION_CREATE_KINDS
    | _feye.FACE_EYE_CREATE_KINDS
    | _cpos.CHAR_POSE_CREATE_KINDS
    | _cprt.CHAR_PORTRAIT_CREATE_KINDS
    | _clod.CHAR_LOD_CREATE_KINDS
    | _gltfc.GLTF_CONF_CREATE_KINDS
    | _hcs.HAIR_CARD_STUDIO_CREATE_KINDS
    | _rsb.REF_SANDBOX_CREATE_KINDS
)

V330_SCENE_KINDS = (
    _mfd.MESH_FROM_DATA_SCENE_KINDS
    | _mpr.MESH_PROFILE_SCENE_KINDS
    | _msf.MESH_SURFACE_SCENE_KINDS
    | _rep.REPEAT_SCENE_KINDS
    | _gen.GENERATE_KIT_SCENE_KINDS
    | _asm.SCENE_ASSEMBLE_SCENE_KINDS
    | _dra.V330_RIG_ANIM_SCENE_KINDS
    | _dns.V330_NODES_SCENE_SCENE_KINDS
    | (_aio.V330_ASSET_IO_SCENE_KINDS - {"asset_export"})
    | _tbk.V330_TEXTURE_BAKE_SCENE_KINDS
    | _mpipe.V330_MESH_PIPELINE_SCENE_KINDS
    | _cstu.CHAR_STUDIO_SCENE_KINDS
    | _fdmg.FRACTURE_DAMAGE_SCENE_KINDS
    | _mstu.MOTION_STUDIO_V330_SCENE_KINDS
    | _hmot.HAND_MOTION_SCENE_KINDS
    | _feye.FACE_EYE_SCENE_KINDS
    | _cpos.CHAR_POSE_SCENE_KINDS
    | _cprt.CHAR_PORTRAIT_SCENE_KINDS
    | _clod.CHAR_LOD_SCENE_KINDS
    | _gltfc.GLTF_CONF_SCENE_KINDS
    | _hcs.HAIR_CARD_STUDIO_SCENE_KINDS
    | _rsb.REF_SANDBOX_SCENE_KINDS
)

V330_MUTATIONS = {
    **_mfd.MESH_FROM_DATA_MUTATIONS,
    **_mpr.MESH_PROFILE_MUTATIONS,
    **_msf.MESH_SURFACE_MUTATIONS,
    **_rep.REPEAT_MUTATIONS,
    **_gen.GENERATE_KIT_MUTATIONS,
    **_asm.SCENE_ASSEMBLE_MUTATIONS,
    **_dra.V330_RIG_ANIM_MUTATIONS,
    **_dns.V330_NODES_SCENE_MUTATIONS,
    **_aio.V330_ASSET_IO_MUTATIONS,
    **_tbk.V330_TEXTURE_BAKE_MUTATIONS,
    **_mpipe.V330_MESH_PIPELINE_MUTATIONS,
    **_cstu.CHAR_STUDIO_MUTATIONS,
    **_fdmg.FRACTURE_DAMAGE_MUTATIONS,
    **_mstu.MOTION_STUDIO_V330_MUTATIONS,
    **_hmot.HAND_MOTION_MUTATIONS,
    **_feye.FACE_EYE_MUTATIONS,
    **_cpos.CHAR_POSE_MUTATIONS,
    **_cprt.CHAR_PORTRAIT_MUTATIONS,
    **_clod.CHAR_LOD_MUTATIONS,
    **_gltfc.GLTF_CONF_MUTATIONS,
    **_hcs.HAIR_CARD_STUDIO_MUTATIONS,
    **_rsb.REF_SANDBOX_MUTATIONS,
}

V330_CREATES = {
    **getattr(_mfd, "MESH_FROM_DATA_CREATES", {}),
    **getattr(_mpr, "MESH_PROFILE_CREATES", {}),
    **getattr(_msf, "MESH_SURFACE_CREATES", {}),
    **getattr(_rep, "REPEAT_CREATES", {}),
    **getattr(_gen, "GENERATE_KIT_CREATES", {}),
    **getattr(_asm, "SCENE_ASSEMBLE_CREATES", {}),
    **getattr(_aio, "V330_ASSET_IO_CREATES", {}),
    **{k: ("object", "armature") for k in _dra.V330_RIG_ANIM_CREATE_KINDS},
    **{k: ("object", "armature") for k in _mstu.MOTION_STUDIO_V330_CREATE_KINDS},
    **{k: ("object",) for k in _dns.V330_NODES_SCENE_CREATE_KINDS},
    **_hcs.HAIR_CARD_STUDIO_CREATES,
    **_rsb.REF_SANDBOX_CREATES,
}

V330_NOTES = {
    **_mfd.MESH_FROM_DATA_NOTES,
    **_mpr.MESH_PROFILE_NOTES,
    **_msf.MESH_SURFACE_NOTES,
    **_rep.REPEAT_NOTES,
    **_gen.GENERATE_KIT_NOTES,
    **_asm.SCENE_ASSEMBLE_NOTES,
    **_dra.V330_RIG_ANIM_NOTES,
    **_dns.V330_NODES_SCENE_NOTES,
    **_aio.V330_ASSET_IO_NOTES,
    **_tbk.V330_TEXTURE_BAKE_NOTES,
    **_mpipe.V330_MESH_PIPELINE_NOTES,
    **_cstu.CHAR_STUDIO_NOTES,
    **_fdmg.FRACTURE_DAMAGE_NOTES,
    **_mstu.MOTION_STUDIO_V330_NOTES,
    **_hmot.HAND_MOTION_NOTES,
    **_feye.FACE_EYE_NOTES,
    **_cpos.CHAR_POSE_NOTES,
    **_cprt.CHAR_PORTRAIT_NOTES,
    **_clod.CHAR_LOD_NOTES,
    **_gltfc.GLTF_CONF_NOTES,
    **_hcs.HAIR_CARD_STUDIO_NOTES,
    **_rsb.REF_SANDBOX_NOTES,
}

V330_GEOMETRY_KEEPS = (
    _mfd.MESH_FROM_DATA_GEOMETRY_KEEPS
    | _mpr.MESH_PROFILE_GEOMETRY_KEEPS
    | _msf.MESH_SURFACE_GEOMETRY_KEEPS
    | _rep.REPEAT_GEOMETRY_KEEPS
    | _gen.GENERATE_KIT_GEOMETRY_KEEPS
    | _asm.SCENE_ASSEMBLE_GEOMETRY_KEEPS
    | _dra.V330_RIG_ANIM_GEOMETRY_KEEPS
    | _dns.V330_NODES_SCENE_GEOMETRY_KEEPS
    | _aio.V330_ASSET_IO_GEOMETRY_KEEPS
    | _tbk.V330_TEXTURE_BAKE_GEOMETRY_KEEPS
    | _mpipe.V330_MESH_PIPELINE_GEOMETRY_KEEPS
    | _cstu.CHAR_STUDIO_GEOMETRY_KEEPS
    | _fdmg.FRACTURE_DAMAGE_GEOMETRY_KEEPS
    | _mstu.MOTION_STUDIO_V330_GEOMETRY_KEEPS
    | _hmot.HAND_MOTION_GEOMETRY_KEEPS
    | _feye.FACE_EYE_GEOMETRY_KEEPS
    | _cpos.CHAR_POSE_GEOMETRY_KEEPS
    | _cprt.CHAR_PORTRAIT_GEOMETRY_KEEPS
    | _clod.CHAR_LOD_GEOMETRY_KEEPS
    | _gltfc.GLTF_CONF_GEOMETRY_KEEPS
    | _hcs.HAIR_CARD_STUDIO_GEOMETRY_KEEPS
    | _rsb.REF_SANDBOX_GEOMETRY_KEEPS
)


def v330_spec_rules():
    return {
        **_mfd.mesh_from_data_spec_rules(),
        **_mpr.mesh_profile_spec_rules(),
        **_msf.mesh_surface_spec_rules(),
        **_rep.repeat_spec_rules(),
        **_gen.generate_kit_spec_rules(),
        **_asm.scene_assemble_spec_rules(),
        **_dra.v330_rig_anim_spec_rules(),
        **_dns.v330_nodes_scene_spec_rules(),
        **_aio.v330_asset_io_spec_rules(),
        **_tbk.v330_texture_bake_spec_rules(),
        **_mpipe.v330_mesh_pipeline_spec_rules(),
        **_cstu.char_studio_spec_rules(),
        **_fdmg.fracture_damage_spec_rules(),
        **_mstu.motion_studio_v330_spec_rules(),
        **_hmot.hand_motion_spec_rules(),
        **_feye.face_eye_spec_rules(),
        **_cpos.char_pose_spec_rules(),
        **_cprt.char_portrait_spec_rules(),
        **_clod.char_lod_spec_rules(),
        **_gltfc.gltf_conformance_spec_rules(),
        **_rsb.ref_sandbox_spec_rules(),
    }


def v330_references(operation):
    kind = operation.get("kind")
    if kind in _mfd.MESH_FROM_DATA_SCHEMAS:
        return list(_mfd.mesh_from_data_references(operation))
    if kind in _mpr.MESH_PROFILE_SCHEMAS:
        return list(_mpr.mesh_profile_references(operation))
    if kind in _msf.MESH_SURFACE_SCHEMAS:
        return list(_msf.mesh_surface_references(operation))
    if kind in _rep.REPEAT_SCHEMAS:
        return list(_rep.repeat_references(operation))
    if kind in _gen.GENERATE_KIT_SCHEMAS:
        return list(_gen.generate_kit_references(operation))
    if kind in _asm.SCENE_ASSEMBLE_SCHEMAS:
        return list(_asm.scene_assemble_references(operation))
    if kind in _dra.V330_RIG_ANIM_SCHEMAS:
        return list(_dra.v330_rig_anim_references(operation))
    if kind in _dns.V330_NODES_SCENE_SCHEMAS:
        return list(_dns.v330_nodes_scene_references(operation))
    if kind in _aio.V330_ASSET_IO_SCHEMAS:
        return list(_aio.v330_asset_io_references(operation))
    if kind in _tbk.V330_TEXTURE_BAKE_SCHEMAS:
        return list(_tbk.v330_texture_bake_references(operation))
    if kind in _mpipe.V330_MESH_PIPELINE_SCHEMAS:
        return list(_mpipe.v330_mesh_pipeline_references(operation))
    if kind in _cstu.CHAR_STUDIO_SCHEMAS:
        return list(_cstu.char_studio_references(operation))
    if kind in _fdmg.FRACTURE_DAMAGE_SCHEMAS:
        return list(_fdmg.fracture_damage_references(operation))
    if kind in _mstu.MOTION_STUDIO_V330_SCHEMAS:
        return list(_mstu.motion_studio_v330_references(operation))
    if kind in _hmot.HAND_MOTION_SCHEMAS:
        return list(_hmot.hand_motion_references(operation))
    if kind in _feye.FACE_EYE_SCHEMAS:
        return list(_feye.face_eye_references(operation))
    if kind in _cpos.CHAR_POSE_SCHEMAS:
        return list(_cpos.char_pose_references(operation))
    if kind in _cprt.CHAR_PORTRAIT_SCHEMAS:
        return list(_cprt.char_portrait_references(operation))
    if kind in _clod.CHAR_LOD_SCHEMAS:
        return list(_clod.char_lod_references(operation))
    if kind in _gltfc.GLTF_CONF_SCHEMAS:
        return list(_gltfc.gltf_conformance_references(operation))
    if kind in _hcs.HAIR_CARD_STUDIO_SCHEMAS:
        return list(_hcs.hair_card_studio_references(operation))
    if kind in _rsb.REF_SANDBOX_SCHEMAS:
        return list(_rsb.ref_sandbox_references(operation))
    return []


def v330_written_extra(operation):
    kind = operation.get("kind")
    p = operation.get("parameters") or {}
    if kind == "scene_hygiene_ops" and p.get("operation") == "DATA_TRANSFER" and isinstance(p.get("target_object"), str):
        return [p["target_object"]]
    if kind in _cstu.CHAR_STUDIO_SCHEMAS:
        return list(_cstu.char_studio_written_extra(operation))
    if kind in _mstu.MOTION_STUDIO_V330_SCHEMAS:
        return list(_mstu.motion_studio_v330_written_extra(operation))
    if kind in _cpos.CHAR_POSE_SCHEMAS:
        return list(_cpos.char_pose_written_extra(operation))
    if kind in _cprt.CHAR_PORTRAIT_SCHEMAS:
        return list(_cprt.char_portrait_written_extra(operation))
    if kind in _hcs.HAIR_CARD_STUDIO_SCHEMAS:
        return list(_hcs.hair_card_studio_written_extra(operation))
    return []


def v330_work_counts(kind, params, base_counts):
    if kind in _mfd.MESH_FROM_DATA_SCHEMAS:
        return _mfd.mesh_from_data_work_counts(kind, params, base_counts)
    if kind in _mpr.MESH_PROFILE_SCHEMAS:
        return _mpr.mesh_profile_work_counts(kind, params, base_counts)
    if kind in _msf.MESH_SURFACE_SCHEMAS:
        return _msf.mesh_surface_work_counts(kind, params, base_counts)
    if kind in _rep.REPEAT_SCHEMAS:
        return _rep.repeat_work_counts(kind, params, base_counts)
    if kind in _gen.GENERATE_KIT_SCHEMAS:
        return _gen.generate_kit_work_counts(kind, params, base_counts)
    if kind in _asm.SCENE_ASSEMBLE_SCHEMAS:
        return _asm.scene_assemble_work_counts(kind, params, base_counts)
    if kind in _dra.V330_RIG_ANIM_SCHEMAS:
        return _dra.v330_rig_anim_work_counts(kind, params, base_counts)
    if kind in _dns.V330_NODES_SCENE_SCHEMAS:
        return _dns.v330_nodes_scene_work_counts(kind, params, base_counts)
    if kind in _aio.V330_ASSET_IO_SCHEMAS:
        return _aio.v330_asset_io_work_counts(kind, params, base_counts)
    if kind in _tbk.V330_TEXTURE_BAKE_SCHEMAS:
        return _tbk.v330_texture_bake_work_counts(kind, params, base_counts)
    if kind in _mpipe.V330_MESH_PIPELINE_SCHEMAS:
        return _mpipe.v330_mesh_pipeline_work_counts(kind, params, base_counts)
    if kind in _cstu.CHAR_STUDIO_SCHEMAS:
        return _cstu.char_studio_work_counts(kind, params, base_counts)
    if kind in _fdmg.FRACTURE_DAMAGE_SCHEMAS:
        return _fdmg.fracture_damage_work_counts(kind, params, base_counts)
    if kind in _mstu.MOTION_STUDIO_V330_SCHEMAS:
        return _mstu.motion_studio_v330_work_counts(kind, params, base_counts)
    if kind in _hmot.HAND_MOTION_SCHEMAS:
        return _hmot.hand_motion_work_counts(kind, params, base_counts)
    if kind in _rsb.REF_SANDBOX_SCHEMAS:
        return _rsb.ref_sandbox_work_counts(kind, params, base_counts)
    return None


def v330_apply_scene_or_create_kernel(context, operation):
    kind = operation["kind"]
    if kind == "mesh_from_data":
        from .mesh_from_data_ops import apply_mesh_from_data
        return apply_mesh_from_data(context, operation)
    if kind == "mesh_profile":
        from .mesh_profile_ops import apply_mesh_profile
        return apply_mesh_profile(context, operation)
    if kind == "mesh_heightfield":
        from .mesh_surface_ops import apply_mesh_heightfield
        return apply_mesh_heightfield(context, operation)
    if kind == "mesh_parametric":
        from .mesh_surface_ops import apply_mesh_parametric
        return apply_mesh_parametric(context, operation)
    if kind == "repeat":
        from .repeat_ops import apply_repeat
        return apply_repeat(context, operation)
    if kind == "generate":
        from .generate_kit_ops import apply_generate
        return apply_generate(context, operation)
    if kind == "scene_assemble":
        from .scene_assemble_ops import apply_scene_assemble
        return apply_scene_assemble(context, operation)
    if kind in _dra.V330_RIG_ANIM_CREATE_KINDS or kind in _dra.V330_RIG_ANIM_SCENE_KINDS:
        from .v330_domain_rig_anim_ops import apply_v330_rig_anim_op
        return apply_v330_rig_anim_op(context, None, operation)
    if kind in _dns.V330_NODES_SCENE_SCHEMAS:
        from .v330_domain_nodes_scene_ops import apply_v330_nodes_scene_scene_op
        res = apply_v330_nodes_scene_scene_op(context, operation)
        if res is not None:
            return res
    if kind in _aio.V330_ASSET_IO_SCHEMAS:
        from .v330_asset_io_ops import apply_asset_io_scene_op
        res = apply_asset_io_scene_op(context, operation)
        if res is not None:
            return res
    if kind in _mstu.MOTION_STUDIO_V330_SCHEMAS:
        from .motion_studio_v330_ops import apply_motion_studio_v330_scene_op
        res = apply_motion_studio_v330_scene_op(context, operation)
        if res is not None:
            return res
    if kind == "hand_motion_catalog":
        from .hand_motion_ops import apply_hand_motion_op
        return apply_hand_motion_op(context, None, operation)
    if kind == "gltf_conformance_check":
        from .gltf_sanitize import apply_gltf_conformance_check
        return apply_gltf_conformance_check(context, operation)
    if kind == "create_hair_cards":
        from .hair_card_studio_ops import apply_create_hair_cards
        return apply_create_hair_cards(context, None, operation)
    if kind == "inspect_hair_cards":
        from .hair_card_studio_ops import run_inspect_hair_cards
        return run_inspect_hair_cards(context, operation)
    if kind == "ref_sandbox_stage":
        from .ref_sandbox_ops import apply_ref_sandbox_stage
        return apply_ref_sandbox_stage(context, operation)
    if kind == "ref_sandbox_pose":
        from .ref_sandbox_ops import apply_ref_sandbox_pose
        return apply_ref_sandbox_pose(context, None, operation)
    if kind == "ref_sandbox_look":
        from .ref_sandbox_ops import apply_ref_sandbox_look
        return apply_ref_sandbox_look(context, None, operation)
    return None


def v330_apply_object_kernel(context, obj, operation):
    kind = operation["kind"]
    if kind in _dra.V330_RIG_ANIM_SCHEMAS:
        from .v330_domain_rig_anim_ops import apply_v330_rig_anim_op
        return apply_v330_rig_anim_op(context, obj, operation)
    if kind in _dns.V330_NODES_SCENE_SCHEMAS:
        from .v330_domain_nodes_scene_ops import apply_v330_nodes_scene_object_op
        return apply_v330_nodes_scene_object_op(context, obj, operation)
    if kind in _aio.V330_ASSET_IO_SCHEMAS:
        from .v330_asset_io_ops import apply_asset_io_object_op
        return apply_asset_io_object_op(context, obj, operation)
    if kind in _tbk.V330_TEXTURE_BAKE_SCHEMAS:
        from .v330_texture_bake_ops import apply_texture_bake
        return apply_texture_bake(context, obj, operation)
    if kind in _mpipe.V330_MESH_PIPELINE_SCHEMAS:
        from .v330_mesh_pipeline_ops import apply_v330_mesh_pipeline_op
        return apply_v330_mesh_pipeline_op(context, obj, operation)
    if kind in _cstu.CHAR_STUDIO_SCHEMAS:
        from .char_studio_ops import apply_char_studio_op
        return apply_char_studio_op(context, obj, operation)
    if kind in _fdmg.FRACTURE_DAMAGE_SCHEMAS:
        from .fracture_damage_ops import apply_fracture_damage_op
        return apply_fracture_damage_op(context, obj, operation)
    if kind in _mstu.MOTION_STUDIO_V330_SCHEMAS:
        from .motion_studio_v330_ops import apply_motion_studio_v330_object_op
        return apply_motion_studio_v330_object_op(context, obj, operation)
    if kind in _hmot.HAND_MOTION_SCHEMAS:
        from .hand_motion_ops import apply_hand_motion_op
        return apply_hand_motion_op(context, obj, operation)
    if kind in _feye.FACE_EYE_SCHEMAS:
        from .face_eye_ops import apply_face_eye_motion
        return apply_face_eye_motion(context, obj, operation)
    if kind in _cpos.CHAR_POSE_SCHEMAS:
        from .char_pose_ops import apply_char_pose_support
        return apply_char_pose_support(context, obj, operation)
    if kind in _cprt.CHAR_PORTRAIT_SCHEMAS:
        from .char_portrait_ops import apply_char_portrait_skin_bake
        return apply_char_portrait_skin_bake(context, obj, operation)
    if kind in _clod.CHAR_LOD_SCHEMAS:
        from .char_lod_ops import apply_char_lod_chain
        return apply_char_lod_chain(context, obj, operation)
    if kind == "edit_hair_cards":
        from .hair_card_studio_ops import apply_edit_hair_cards
        return apply_edit_hair_cards(context, obj, operation)
    if kind == "view_hair_cards":
        from .hair_card_studio_ops import apply_view_hair_cards
        return apply_view_hair_cards(context, obj, operation)
    if kind == "inspect_hair_cards":
        from .hair_card_studio_ops import run_inspect_hair_cards
        return run_inspect_hair_cards(context, operation)
    if kind == "ref_sandbox_pose":
        from .ref_sandbox_ops import apply_ref_sandbox_pose
        return apply_ref_sandbox_pose(context, obj, operation)
    if kind == "ref_sandbox_look":
        from .ref_sandbox_ops import apply_ref_sandbox_look
        return apply_ref_sandbox_look(context, obj, operation)
    return None
