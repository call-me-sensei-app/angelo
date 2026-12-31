# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Aggregated Angelo v4.0.0 native-action specs, rules, references & staged dispatch (NO_NUMPY_OK)."""

import copy
import difflib

from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path, require_write_path
from . import action_shade as _shade
from .studios._shared.validation import make_queued_receipt
from .studios.arch_interior import spec as _arch_i
from .studios.audio_spectrum import spec as _aud
from .studios.avatar_opt import spec as _avt
from .studios.bake_skew_cage import spec as _bcage
from .studios.blend_compact import spec as _bcmp
from .studios.body_jiggle import spec as _bjig
from .studios.botanical_growth import spec as _bot
from .studios.cad_bim_remodel import spec as _cadrem
from .studios.cad_sketcher import spec as _cads
from .studios.camera_studio import spec as _cam
from .studios.cornea_eye import spec as _ceye
from .studios.crowd_studio import spec as _crowd
from .studios.dcc_parity import spec as _dcc
from .studios.foot_contact import spec as _fcon
from .studios.game_ready import spec as _grp
from .studios.gnm_head import spec as _gnm
from .studios.gsplat_rig import spec as _gsrig
from .studios.painterly_foliage import spec as _pfol
from .studios.gsplat_studio import spec as _gspl
from .studios.hair_dynamics import spec as _hdyn
from .studios.lidar_scan import spec as _lidar
from .studios.lookdev_turntable import spec as _lkdv
from .studios.material_manager import spec as _matm
from .studios.mocap_studio import spec as _mocap
from .studios.motion_paths import spec as _mpath
from .studios.motion_ref_deck import spec as _mref
from .studios.painterly import spec as _paint
from .studios.photo_peel import spec as _peel
from .studios.pose_library import spec as _pose
from .studios.print_prep import spec as _p3d
from .studios.product_viz import spec as _pviz
from .studios.puppet_25d import spec as _p25d
from .studios.render_queue import spec as _rq
from .studios.rig_anim_studio import spec as _ras
from .studios.roads_facades import spec as _roads
from .studios.shader_translate import spec as _shtr
from .studios.sim_cache import spec as _sim
from .studios.storyboard_previs import spec as _sbrd
from .studios.subd_cage import spec as _subdc
from .studios.treegen import spec as _tgen
from .studios.twist_corrective import spec as _tcorr
from .studios.vat_livelink import spec as _vat
from .studios.vehicle_mech_rig import spec as _veh
from .studios.vfx_matchmove import spec as _vfxm
from .studios.vfx_shot import spec as _vfx
from .studios.vram_relink import spec as _vram
from .studios.weathering import spec as _wthr
from . import action_v410_registry as _v410

V400_SCHEMAS = {
    **_sim.SIM_CACHE_SCHEMAS,
    **_gnm.GNM_HEAD_SCHEMAS,
    **_fcon.FOOT_CONTACT_SCHEMAS,
    **_hdyn.HAIR_DYNAMICS_SCHEMAS,
    **_dcc.DCC_PARITY_SCHEMAS,
    **_pose.POSE_LIB_SCHEMAS,
    **_vat.VAT_LIVELINK_SCHEMAS,
    **_arch_i.ARCH_INTERIOR_SCHEMAS,
    **_p3d.PRINT_PREP_SCHEMAS,
    **_tgen.TREEGEN_SCHEMAS,
    "object_shade": _shade.OBJECT_SHADE_SCHEMA,
    **_cam.CAMERA_STUDIO_SCHEMAS,
    **_rq.RENDER_QUEUE_SCHEMAS,
    **_grp.GAME_READY_SCHEMAS,
    **_avt.AVATAR_OPT_SCHEMAS,
    **_aud.AUDIO_SPECTRUM_SCHEMAS,
    **_mpath.MOTION_PATH_SCHEMAS,
    **_pviz.PRODUCT_VIZ_SCHEMAS,
    **_matm.MATERIAL_MANAGER_SCHEMAS,
    **_peel.PHOTO_PEEL_SCHEMAS,
    **_mocap.MOCAP_STUDIO_SCHEMAS,
    **_vfxm.VFX_MATCHMOVE_SCHEMAS,
    **_bcage.BAKE_SKEW_CAGE_SCHEMAS,
    **_cads.CAD_SKETCHER_SCHEMAS,
    **_veh.VEHICLE_MECH_SCHEMAS,
    **_vram.VRAM_RELINK_SCHEMAS,
    **_bot.BOTANICAL_GROWTH_SCHEMAS,
    **_roads.ROADS_FACADES_SCHEMAS,
    **_sbrd.STORYBOARD_PREVIS_SCHEMAS,
    **_lidar.LIDAR_SCAN_SCHEMAS,
    **_lkdv.LOOKDEV_TURNTABLE_SCHEMAS,
    **_shtr.SHADER_TRANSLATE_SCHEMAS,
    **_gspl.GSPLAT_STUDIO_SCHEMAS,
    **_p25d.PUPPET_25D_SCHEMAS,
    **_ras.RIG_ANIM_STUDIO_SCHEMAS,
    **_gsrig.GSPLAT_RIG_SCHEMAS,
    **_wthr.WEATHERING_SCHEMAS,
    **_mref.MOTION_REF_DECK_SCHEMAS,
    **_ceye.CORNEA_EYE_SCHEMAS,
    **_tcorr.TWIST_CORRECTIVE_SCHEMAS,
    **_pfol.PAINTERLY_FOLIAGE_SCHEMAS,
    **_bjig.BODY_JIGGLE_SCHEMAS,
    **_bcmp.BLEND_COMPACT_SCHEMAS,
    **_cadrem.CAD_BIM_REMODEL_SCHEMAS,
    **_subdc.SUBD_CAGE_SCHEMAS,
    **_vfx.VFX_SHOT_SCHEMAS,
    **_crowd.CROWD_STUDIO_SCHEMAS,
    **_paint.PAINTERLY_STUDIO_SCHEMAS,
    **_v410.V410_SCHEMAS,
}
V400_CREATE_KINDS = frozenset()
V400_CREATES = {}
V400_SCENE_KINDS = (
    set(_sim.SIM_CACHE_SCENE_KINDS)
    | set(_gnm.GNM_HEAD_SCENE_KINDS)
    | set(_fcon.FOOT_CONTACT_SCENE_KINDS)
    | set(_hdyn.HAIR_DYNAMICS_SCENE_KINDS)
    | set(_dcc.DCC_PARITY_SCENE_KINDS)
    | set(_pose.POSE_LIB_SCENE_KINDS)
    | set(_vat.VAT_LIVELINK_SCENE_KINDS)
    | set(_arch_i.ARCH_INTERIOR_SCENE_KINDS)
    | set(_p3d.PRINT_PREP_SCENE_KINDS)
    | set(_tgen.TREEGEN_SCENE_KINDS)
    | set(_cam.CAMERA_STUDIO_SCENE_KINDS)
    | set(_rq.RENDER_QUEUE_SCENE_KINDS)
    | set(_grp.GAME_READY_SCENE_KINDS)
    | set(_avt.AVATAR_OPT_SCENE_KINDS)
    | set(_aud.AUDIO_SPECTRUM_SCENE_KINDS)
    | set(_mpath.MOTION_PATH_SCENE_KINDS)
    | set(_pviz.PRODUCT_VIZ_SCENE_KINDS)
    | set(_matm.MATERIAL_MANAGER_SCENE_KINDS)
    | set(_peel.PHOTO_PEEL_SCENE_KINDS)
    | set(_mocap.MOCAP_STUDIO_SCENE_KINDS)
    | set(_vfxm.VFX_MATCHMOVE_SCENE_KINDS)
    | set(_bcage.BAKE_SKEW_CAGE_SCENE_KINDS)
    | set(_cads.CAD_SKETCHER_SCENE_KINDS)
    | set(_veh.VEHICLE_MECH_SCENE_KINDS)
    | set(_vram.VRAM_RELINK_SCENE_KINDS)
    | set(_bot.BOTANICAL_GROWTH_SCENE_KINDS)
    | set(_roads.ROADS_FACADES_SCENE_KINDS)
    | set(_sbrd.STORYBOARD_PREVIS_SCENE_KINDS)
    | set(_lidar.LIDAR_SCAN_SCENE_KINDS)
    | set(_lkdv.LOOKDEV_TURNTABLE_SCENE_KINDS)
    | set(_shtr.SHADER_TRANSLATE_SCENE_KINDS)
    | set(_gspl.GSPLAT_STUDIO_SCENE_KINDS)
    | set(_p25d.PUPPET_25D_SCENE_KINDS)
    | set(_ras.RIG_ANIM_STUDIO_SCENE_KINDS)
    | set(_gsrig.GSPLAT_RIG_SCENE_KINDS)
    | set(_wthr.WEATHERING_SCENE_KINDS)
    | set(_mref.MOTION_REF_DECK_SCENE_KINDS)
    | set(_ceye.CORNEA_EYE_SCENE_KINDS)
    | set(_tcorr.TWIST_CORRECTIVE_SCENE_KINDS)
    | set(_pfol.PAINTERLY_FOLIAGE_SCENE_KINDS)
    | set(_bjig.BODY_JIGGLE_SCENE_KINDS)
    | set(_bcmp.BLEND_COMPACT_SCENE_KINDS)
    | set(_cadrem.CAD_BIM_REMODEL_SCENE_KINDS)
    | set(_subdc.SUBD_CAGE_SCENE_KINDS)
    | set(_vfx.VFX_SHOT_SCENE_KINDS)
    | set(_crowd.CROWD_STUDIO_SCENE_KINDS)
    | set(_paint.PAINTERLY_STUDIO_SCENE_KINDS)
    | set(_v410.V410_SCENE_KINDS)
)
V400_MUTATIONS = {
    **_sim.SIM_CACHE_MUTATIONS,
    **_gnm.GNM_HEAD_MUTATIONS,
    **_fcon.FOOT_CONTACT_MUTATIONS,
    **_hdyn.HAIR_DYNAMICS_MUTATIONS,
    **_dcc.DCC_PARITY_MUTATIONS,
    **_pose.POSE_LIB_MUTATIONS,
    **_vat.VAT_LIVELINK_MUTATIONS,
    **_arch_i.ARCH_INTERIOR_MUTATIONS,
    **_p3d.PRINT_PREP_MUTATIONS,
    **_tgen.TREEGEN_MUTATIONS,
    "object_shade": ("object", "mesh"),
    **_cam.CAMERA_STUDIO_MUTATIONS,
    **_rq.RENDER_QUEUE_MUTATIONS,
    **_grp.GAME_READY_MUTATIONS,
    **_avt.AVATAR_OPT_MUTATIONS,
    **_aud.AUDIO_SPECTRUM_MUTATIONS,
    **_mpath.MOTION_PATH_MUTATIONS,
    **_pviz.PRODUCT_VIZ_MUTATIONS,
    **_matm.MATERIAL_MANAGER_MUTATIONS,
    **_peel.PHOTO_PEEL_MUTATIONS,
    **_mocap.MOCAP_STUDIO_MUTATIONS,
    **_vfxm.VFX_MATCHMOVE_MUTATIONS,
    **_bcage.BAKE_SKEW_CAGE_MUTATIONS,
    **_cads.CAD_SKETCHER_MUTATIONS,
    **_veh.VEHICLE_MECH_MUTATIONS,
    **_vram.VRAM_RELINK_MUTATIONS,
    **_bot.BOTANICAL_GROWTH_MUTATIONS,
    **_roads.ROADS_FACADES_MUTATIONS,
    **_sbrd.STORYBOARD_PREVIS_MUTATIONS,
    **_lidar.LIDAR_SCAN_MUTATIONS,
    **_lkdv.LOOKDEV_TURNTABLE_MUTATIONS,
    **_shtr.SHADER_TRANSLATE_MUTATIONS,
    **_gspl.GSPLAT_STUDIO_MUTATIONS,
    **_p25d.PUPPET_25D_MUTATIONS,
    **_ras.RIG_ANIM_STUDIO_MUTATIONS,
    **_gsrig.GSPLAT_RIG_MUTATIONS,
    **_wthr.WEATHERING_MUTATIONS,
    **_mref.MOTION_REF_DECK_MUTATIONS,
    **_ceye.CORNEA_EYE_MUTATIONS,
    **_tcorr.TWIST_CORRECTIVE_MUTATIONS,
    **_pfol.PAINTERLY_FOLIAGE_MUTATIONS,
    **_bjig.BODY_JIGGLE_MUTATIONS,
    **_bcmp.BLEND_COMPACT_MUTATIONS,
    **_cadrem.CAD_BIM_REMODEL_MUTATIONS,
    **_subdc.SUBD_CAGE_MUTATIONS,
    **_vfx.VFX_SHOT_MUTATIONS,
    **_crowd.CROWD_STUDIO_MUTATIONS,
    **_paint.PAINTERLY_STUDIO_MUTATIONS,
    **_v410.V410_MUTATIONS,
}
V400_NOTES = {
    **_sim.SIM_CACHE_NOTES,
    **_gnm.GNM_HEAD_NOTES,
    **_fcon.FOOT_CONTACT_NOTES,
    **_hdyn.HAIR_DYNAMICS_NOTES,
    **_dcc.DCC_PARITY_NOTES,
    **_pose.POSE_LIB_NOTES,
    **_vat.VAT_LIVELINK_NOTES,
    **_arch_i.ARCH_INTERIOR_NOTES,
    **_p3d.PRINT_PREP_NOTES,
    **_tgen.TREEGEN_NOTES,
    "object_shade": _shade.OBJECT_SHADE_NOTE,
    **_cam.CAMERA_STUDIO_NOTES,
    **_rq.RENDER_QUEUE_NOTES,
    **_grp.GAME_READY_NOTES,
    **_avt.AVATAR_OPT_NOTES,
    **_aud.AUDIO_SPECTRUM_NOTES,
    **_mpath.MOTION_PATH_NOTES,
    **_pviz.PRODUCT_VIZ_NOTES,
    **_matm.MATERIAL_MANAGER_NOTES,
    **_peel.PHOTO_PEEL_NOTES,
    **_mocap.MOCAP_STUDIO_NOTES,
    **_vfxm.VFX_MATCHMOVE_NOTES,
    **_bcage.BAKE_SKEW_CAGE_NOTES,
    **_cads.CAD_SKETCHER_NOTES,
    **_veh.VEHICLE_MECH_NOTES,
    **_vram.VRAM_RELINK_NOTES,
    **_bot.BOTANICAL_GROWTH_NOTES,
    **_roads.ROADS_FACADES_NOTES,
    **_sbrd.STORYBOARD_PREVIS_NOTES,
    **_lidar.LIDAR_SCAN_NOTES,
    **_lkdv.LOOKDEV_TURNTABLE_NOTES,
    **_shtr.SHADER_TRANSLATE_NOTES,
    **_gspl.GSPLAT_STUDIO_NOTES,
    **_p25d.PUPPET_25D_NOTES,
    **_ras.RIG_ANIM_STUDIO_NOTES,
    **_gsrig.GSPLAT_RIG_NOTES,
    **_wthr.WEATHERING_NOTES,
    **_mref.MOTION_REF_DECK_NOTES,
    **_ceye.CORNEA_EYE_NOTES,
    **_tcorr.TWIST_CORRECTIVE_NOTES,
    **_pfol.PAINTERLY_FOLIAGE_NOTES,
    **_bjig.BODY_JIGGLE_NOTES,
    **_bcmp.BLEND_COMPACT_NOTES,
    **_cadrem.CAD_BIM_REMODEL_NOTES,
    **_subdc.SUBD_CAGE_NOTES,
    **_vfx.VFX_SHOT_NOTES,
    **_crowd.CROWD_STUDIO_NOTES,
    **_paint.PAINTERLY_STUDIO_NOTES,
    **_v410.V410_NOTES,
}
V400_GEOMETRY_KEEPS = (
    set(_sim.SIM_CACHE_GEOMETRY_KEEPS)
    | set(_gnm.GNM_HEAD_GEOMETRY_KEEPS)
    | set(_fcon.FOOT_CONTACT_GEOMETRY_KEEPS)
    | set(_hdyn.HAIR_DYNAMICS_GEOMETRY_KEEPS)
    | set(_dcc.DCC_PARITY_GEOMETRY_KEEPS)
    | set(_pose.POSE_LIB_GEOMETRY_KEEPS)
    | set(_vat.VAT_LIVELINK_GEOMETRY_KEEPS)
    | set(_arch_i.ARCH_INTERIOR_GEOMETRY_KEEPS)
    | set(_p3d.PRINT_PREP_GEOMETRY_KEEPS)
    | set(_tgen.TREEGEN_GEOMETRY_KEEPS)
    | {"object_shade"}
    | set(_cam.CAMERA_STUDIO_GEOMETRY_KEEPS)
    | set(_rq.RENDER_QUEUE_GEOMETRY_KEEPS)
    | set(_grp.GAME_READY_GEOMETRY_KEEPS)
    | set(_avt.AVATAR_OPT_GEOMETRY_KEEPS)
    | set(_aud.AUDIO_SPECTRUM_GEOMETRY_KEEPS)
    | set(_mpath.MOTION_PATH_GEOMETRY_KEEPS)
    | set(_pviz.PRODUCT_VIZ_GEOMETRY_KEEPS)
    | set(_matm.MATERIAL_MANAGER_GEOMETRY_KEEPS)
    | set(_peel.PHOTO_PEEL_GEOMETRY_KEEPS)
    | set(_mocap.MOCAP_STUDIO_GEOMETRY_KEEPS)
    | set(_vfxm.VFX_MATCHMOVE_GEOMETRY_KEEPS)
    | set(_bcage.BAKE_SKEW_CAGE_GEOMETRY_KEEPS)
    | set(_cads.CAD_SKETCHER_GEOMETRY_KEEPS)
    | set(_veh.VEHICLE_MECH_GEOMETRY_KEEPS)
    | set(_vram.VRAM_RELINK_GEOMETRY_KEEPS)
    | set(_bot.BOTANICAL_GROWTH_GEOMETRY_KEEPS)
    | set(_roads.ROADS_FACADES_GEOMETRY_KEEPS)
    | set(_sbrd.STORYBOARD_PREVIS_GEOMETRY_KEEPS)
    | set(_lidar.LIDAR_SCAN_GEOMETRY_KEEPS)
    | set(_lkdv.LOOKDEV_TURNTABLE_GEOMETRY_KEEPS)
    | set(_shtr.SHADER_TRANSLATE_GEOMETRY_KEEPS)
    | set(_gspl.GSPLAT_STUDIO_GEOMETRY_KEEPS)
    | set(_p25d.PUPPET_25D_GEOMETRY_KEEPS)
    | set(_ras.RIG_ANIM_STUDIO_GEOMETRY_KEEPS)
    | set(_gsrig.GSPLAT_RIG_GEOMETRY_KEEPS)
    | set(_wthr.WEATHERING_GEOMETRY_KEEPS)
    | set(_mref.MOTION_REF_DECK_GEOMETRY_KEEPS)
    | set(_ceye.CORNEA_EYE_GEOMETRY_KEEPS)
    | set(_tcorr.TWIST_CORRECTIVE_GEOMETRY_KEEPS)
    | set(_pfol.PAINTERLY_FOLIAGE_GEOMETRY_KEEPS)
    | set(_bjig.BODY_JIGGLE_GEOMETRY_KEEPS)
    | set(_bcmp.BLEND_COMPACT_GEOMETRY_KEEPS)
    | set(_cadrem.CAD_BIM_REMODEL_GEOMETRY_KEEPS)
    | set(_subdc.SUBD_CAGE_GEOMETRY_KEEPS)
    | set(_vfx.VFX_SHOT_GEOMETRY_KEEPS)
    | set(_crowd.CROWD_STUDIO_GEOMETRY_KEEPS)
    | set(_paint.PAINTERLY_STUDIO_GEOMETRY_KEEPS)
    | set(_v410.V410_GEOMETRY_KEEPS)
)

_GNM_EXISTING_HEAD_OPS = frozenset({
    "UPDATE_IDENTITY", "SET_EXPRESSION", "BRIDGE_OPENXR_ARKIT", "STITCH_NECK_SEAM", "VIDEO_FACE_CAPTURE",
    "STABILIZE_FACE", "BAKE_SKIN_PBR", "EDIT_SLIDERS_MM", "HISTORY_REVERT", "INSPECT_HEAD",
    "GROOM_FACIAL_HAIR",
})

_READ_ONLY_V400_OPS = frozenset({
    ("sim_cache_manage", "INSPECT"),
    ("sim_cache_manage", "VERIFY"),
    ("gnm_head_studio", "PACK_STATUS"),
    ("gnm_head_studio", "LIST_SLIDERS"),
    ("gnm_head_studio", "INSPECT_HEAD"),
    ("char_foot_contact", "INSPECT"),
    ("hair_dynamics_sim", "INSPECT"),
    ("pose_library_ops", "LIST"),
    ("pose_library_ops", "SEARCH_BANK"),
    ("pose_library_ops", "INSPECT_POSE"),
    ("treegen_studio", "CATALOG"),
    ("print_prep_ops", "FASTENER_SPEC"),
    ("dcc_parity_tools", "CUTTER_LIST"),
    ("camera_studio_ops", "INSPECT"),
    ("camera_studio_ops", "MATCH_SOLVE"),
    ("camera_studio_ops", "RELIGHT_ESTIMATE"),
    ("render_queue_ops", "STATUS"),
    ("render_queue_ops", "PREFLIGHT"),
    ("game_ready_pipeline", "INSPECT"),
    ("game_ready_pipeline", "PLAN"),
    ("avatar_optimize_ops", "ANALYZE"),
    ("avatar_optimize_ops", "DETECT_HIDDEN"),
    ("avatar_optimize_ops", "PLAN_ATLAS"),
    ("audio_spectrum_ops", "INSPECT"),
    ("audio_spectrum_ops", "ANALYZE"),
    ("motion_path_ops", "SAMPLE_PATH"),
    ("product_viz_ops", "LIST_TEMPLATES"),
    ("product_viz_ops", "INSPECT"),
    ("material_manager_ops", "LIST"),
    ("material_manager_ops", "FIND_DUPLICATES"),
    ("photo_peel_ops", "LIST_SWATCHES"),
    ("photo_peel_ops", "SEGMENT_SURFACES"),
    ("photo_peel_ops", "PLAN_ATLAS"),
    ("photo_peel_ops", "AI_ENHANCE_STATUS"),
    ("mocap_studio_ops", "HELP"),
    ("mocap_studio_ops", "STATUS"),
    ("vfx_matchmove_ops", "INSPECT"),
    ("vfx_matchmove_ops", "DIAGNOSE"),
    ("bake_skew_cage_ops", "INSPECT"),
    ("bake_skew_cage_ops", "DIAGNOSE"),
    ("bake_skew_cage_ops", "MATCH_BY_NAME"),
    ("bake_skew_cage_ops", "BAKE_PREVIEW"),
    ("cad_sketcher_ops", "INSPECT"),
    ("cad_sketcher_ops", "DIAGNOSE"),
    ("vehicle_mech_rig_ops", "INSPECT"),
    ("vehicle_mech_rig_ops", "DIAGNOSE"),
    ("vehicle_mech_rig_ops", "VALIDATE_ENGINE"),
    ("vram_relink_ops", "INSPECT"),
    ("vram_relink_ops", "DIAGNOSE"),
    ("vram_relink_ops", "LIGHT_AUDIT"),
    ("vram_relink_ops", "AUDIT_DEPS"),
    ("vram_relink_ops", "VERIFY_BUNDLE"),
    ("botanical_growth_ops", "INSPECT"),
    ("botanical_growth_ops", "DIAGNOSE"),
    ("roads_facades_ops", "INSPECT"),
    ("roads_facades_ops", "DIAGNOSE"),
    ("storyboard_previs_ops", "INSPECT"),
    ("storyboard_previs_ops", "DIAGNOSE"),
    ("lidar_scan_ops", "INSPECT"),
    ("lidar_scan_ops", "DIAGNOSE"),
    ("lookdev_turntable_ops", "INSPECT"),
    ("lookdev_turntable_ops", "DIAGNOSE"),
    ("lookdev_turntable_ops", "PROBE"),
    ("shader_translate_ops", "INSPECT"),
    ("shader_translate_ops", "DIAGNOSE"),
    ("shader_translate_ops", "TRANSLATE"),
    ("gsplat_studio_ops", "INSPECT"),
    ("gsplat_studio_ops", "DIAGNOSE"),
    ("puppet_25d_ops", "INSPECT"),
    ("rig_anim_studio_ops", "INSPECT"),
    ("rig_anim_studio_ops", "SECONDARY_CHAIN_INSPECT"),
    ("gsplat_rig_ops", "INSPECT"),
    ("weathering_ops", "INSPECT"),
    ("weathering_ops", "DIAGNOSE"),
    ("motion_ref_deck_ops", "INSPECT"),
    ("cornea_eye_ops", "INSPECT"),
    ("cornea_eye_ops", "DETECT"),
    ("twist_corrective_ops", "INSPECT"),
    ("twist_corrective_ops", "DIAGNOSE"),
    ("twist_corrective_ops", "PLAN"),
    ("twist_corrective_ops", "VALIDATE_DEFORM"),
    ("painterly_foliage_ops", "INSPECT"),
    ("body_jiggle_ops", "INSPECT"),
    ("body_jiggle_ops", "TEST_BOUNCE"),
    ("blend_compact_ops", "ANALYZE"),
    ("blend_compact_ops", "VERIFY_ANGELO"),
    ("cad_bim_remodel_ops", "DIAGNOSE"),
    ("subd_cage_ops", "AUDIT"),
    ("vfx_shot_ops", "HELP"),
    ("vfx_shot_ops", "INSPECT"),
    ("vfx_shot_ops", "AUDIT_COLOR"),
    ("vfx_shot_ops", "SOLVE_LENS_GRID"),
    ("vfx_shot_ops", "VERIFY_STMAP_ROUNDTRIP"),
    ("vfx_shot_ops", "VALIDATE_AOVS"),
    ("vfx_shot_ops", "PREFLIGHT_VFX_QUEUE"),
    ("crowd_studio_ops", "INSPECT"),
    ("painterly_studio_ops", "INSPECT"),
    ("painterly_studio_ops", "ESTIMATE"),
}) | _v410.V410_READ_ONLY_OPS

# Canonical per-kind reference specification shared by v400_references, staging, commit hooks & read-only dispatch.
# Tuple format: (scalar_keys, list_keys, dict_list_field_pairs)
V400_REF_SPECS = {
    "fluid_whitewater_sim": (("liquid_object",), (), ()),
    "fluid_vdb_sequence": (("liquid_object",), (), ()),
    "gnm_head_studio": (("body_object",), (), ()),
    "char_foot_contact": (("target_object", "armature", "floor_object"), (), ()),
    "hair_dynamics_sim": (("groom_object", "surface_object", "collider_object"), ("collider_objects",), ()),
    "dcc_parity_tools": (("target_object", "cutter"), ("target_objects",), ()),
    "vat_livelink_ops": (("target_object",), ("target_objects",), ()),
    "print_prep_ops": (("target_object",), ("target_objects",), ()),
    "pose_library_ops": (("armature", "partner_armature"), (), ()),
    "arch_interior_suite": ((), ("cutaway_walls",), ()),
    "camera_studio_ops": (("camera_object", "target_object"), ("target_objects",), ()),
    "game_ready_pipeline": (("source", "target_object"), (), ()),
    "avatar_optimize_ops": (("body",), ("garments", "target_objects"), ()),
    "audio_spectrum_ops": (("target_object",), (), (("targets", "object_name"),)),
    "motion_path_ops": (("target",), (), ()),
    "product_viz_ops": (("target_object",), ("target_objects",), ()),
    "material_manager_ops": (("target_object",), ("target_objects",), ()),
    "photo_peel_ops": (("target_object",), (), ()),
    "mocap_studio_ops": (("target",), (), ()),
    "vfx_matchmove_ops": (("target_object",), (), ()),
    "bake_skew_cage_ops": (("target_object",), ("high_objects",), ()),
    "cad_sketcher_ops": (("target_object", "cutter_object"), (), ()),
    "vehicle_mech_rig_ops": (("target_object", "path_object", "ground_object", "source_object", "driven_object"), ("part_objects",), ()),
    "vram_relink_ops": ((), (), ()),
    "botanical_growth_ops": (("target_object", "host_object"), (), ()),
    "roads_facades_ops": (("target_object", "terrain_object"), (), ()),
    "storyboard_previs_ops": (("gp_object", "armature"), (), ()),
    "lidar_scan_ops": (("target_object",), (), ()),
    "lookdev_turntable_ops": (("target_object",), ("target_objects",), ()),
    "shader_translate_ops": (("target_object",), (), ()),
    "gsplat_studio_ops": (("target_object",), (), ()),
    "puppet_25d_ops": (("target_object", "body_object", "body_armature", "camera_object", "hair_object", "eye_object"), ("linked_objects",), ()),
    "rig_anim_studio_ops": (("armature", "target_mesh", "posed_target_mesh", "pin_target_object", "camera_object", "curve_object", "body_object"), (), ()),
    "gsplat_rig_ops": (("target_object", "source_mesh"), (), ()),
    "weathering_ops": (("ground_object",), ("target_objects", "contact_objects", "scatter_assets"), ()),
    "motion_ref_deck_ops": ((), (), ()),
    "cornea_eye_ops": (("target_object", "head_object"), ("eye_objects",), ()),
    "twist_corrective_ops": (("armature",), ("meshes",), ()),
    "painterly_foliage_ops": (("target_object", "proxy_object", "source_object", "camera_object"), (), ()),
    "body_jiggle_ops": (("target_object", "armature"), ("garments",), ()),
    "blend_compact_ops": ((), (), ()),
    "cad_bim_remodel_ops": ((), ("target_objects",), ()),
    "subd_cage_ops": (("target_object", "reference_object"), (), ()),
    "treegen_studio": (("target_object", "surface_object", "system_object", "parent", "instance_from"), (), ()),
    "vfx_shot_ops": (
        ("camera_object", "target_object", "gsplat_object"),
        ("target_objects", "shadow_catchers"),
        (("light_links", "light"),),
    ),
    "crowd_studio_ops": (("crowd", "surface", "path", "focus", "cull_camera"), ("goals",), ()),
    "painterly_studio_ops": (("target_object", "terrain_object", "sun_object"), ("target_objects", "water_objects", "flow_curves"), ()),
    **_v410.V410_REF_SPECS,
}

_ALL_V400_SCALAR_REF_KEYS = (
    "target_object", "armature", "body_object", "body_armature", "head_name", "head_object", "liquid_object",
    "floor_object", "groom_object", "surface_object", "system_object", "collider_object",
    "camera_object", "source", "source_mesh", "body", "cutter", "target", "gsplat_object",
    "host_object", "terrain_object", "sun_object", "path_object", "ground_object",
    "source_object", "driven_object", "cutter_object", "gp_object", "proxy_object", "reference_object",
    "target_mesh", "posed_target_mesh", "pin_target_object", "curve_object",
    "crowd", "surface", "path", "focus", "cull_camera",
    "facial_mesh", "subject_object",
)

_OWN_STAGED_HOOK_KINDS = frozenset({"fluid_whitewater_sim", "fluid_vdb_sequence"})


def resolve_v400_operation_refs(operation, resolve_fn):
    """Return a deep copy of ``operation`` with every Wave 1 & Wave 2 object reference remapped via ``resolve_fn``."""
    op_copy = copy.deepcopy(operation)
    kind = op_copy.get("kind")
    params = op_copy.get("parameters") or {}
    scalars, lists, dict_lists = V400_REF_SPECS.get(kind, ((), (), ()))
    if kind == "gnm_head_studio" and str(params.get("operation", "")).upper() in _GNM_EXISTING_HEAD_OPS:
        scalars = (*scalars, "head_name")

    def _remap(val):
        if isinstance(val, str) and val.strip():
            obj = resolve_fn(val)
            if obj is not None:
                return obj.name if hasattr(obj, "name") else str(obj)
        return val

    for rk in scalars:
        if rk in params:
            params[rk] = _remap(params[rk])
    for lk in lists:
        if isinstance(params.get(lk), list):
            params[lk] = [_remap(item) for item in params[lk]]
    for dk, subk in dict_lists:
        if isinstance(params.get(dk), list):
            for entry in params[dk]:
                if isinstance(entry, dict) and subk in entry:
                    entry[subk] = _remap(entry[subk])
    if kind == "mocap_studio_ops" and isinstance(params.get("args"), dict):
        margs = params["args"]
        for m_rk in ("target", "source", "partner", "prop_object", "face_mesh", "camera_object"):
            if m_rk in margs:
                margs[m_rk] = _remap(margs[m_rk])
        for m_lk in ("targets", "face_meshes", "surface_objects"):
            if isinstance(margs.get(m_lk), list):
                margs[m_lk] = [_remap(item) for item in margs[m_lk]]
        for m_dk in ("actor_targets", "actor_face_targets"):
            if isinstance(margs.get(m_dk), dict):
                margs[m_dk] = {k: _remap(v) for k, v in margs[m_dk].items()}
    if kind == "flex_folds_ops" and isinstance(params.get("zone"), dict):
        z_dict = params["zone"]
        if isinstance(z_dict.get("proximity_target"), str) and z_dict["proximity_target"].strip():
            z_dict["proximity_target"] = _remap(z_dict["proximity_target"])
    _v410.remap_v410_extra_refs(kind, params, _remap)
    if op_copy.get("target"):
        op_copy["target"] = _remap(op_copy["target"])
    return op_copy


def is_staged_context(context):
    """Fail-closed detection of StagedActionContext (PREVIEW / transactional APPLY) vs live UI card."""
    if getattr(context, "is_live_card", False):
        return False
    return hasattr(context, "track_id") and hasattr(context, "extras")


def v400_spec_rules():
    def _canon_sim_cache(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "RELOCATE" and not p.get("target_dir"):
            raise ValueError("sim_cache_manage RELOCATE requires target_dir")

    def _canon_gnm(result, _raw):
        from .studios.gnm_head.sliders_spec import validate_keep_sliders, validate_sliders_mm

        p = result["parameters"]
        op = p.get("operation")
        if op == "STITCH_NECK_SEAM" and not p.get("body_object"):
            raise ValueError("gnm_head_studio STITCH_NECK_SEAM requires body_object")
        if op == "PHOTO_TO_HEAD":
            lms = p.get("landmarks_2d") or []
            has_p = bool(str(p.get("photo_path") or "").strip()) or bool([s for s in (p.get("photo_paths") or ()) if str(s or "").strip()])
            if lms and len(lms) < 6:
                raise ValueError("gnm_head_studio PHOTO_TO_HEAD requires at least 6 2D landmarks when landmarks_2d is provided")
            if not has_p and len(lms) < 6:
                raise ValueError("gnm_head_studio PHOTO_TO_HEAD requires photo_path, photo_paths, or at least 6 landmarks_2d")
        if op == "BAKE_SKIN_PBR":
            has_p = bool(str(p.get("photo_path") or "").strip()) or bool([s for s in (p.get("photo_paths") or ()) if str(s or "").strip()])
            if not has_p:
                raise ValueError("gnm_head_studio BAKE_SKIN_PBR requires photo_path or photo_paths")
        if op == "EDIT_SLIDERS_MM":
            if p.get("sliders_mm") is not None:
                validate_sliders_mm(p.get("sliders_mm"))
            if p.get("keep_sliders"):
                validate_keep_sliders(p.get("keep_sliders"))

    def _canon_dcc(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "SURFACE_INSPECTION" and p.get("inspection_mode") == "DRAFT_ANGLE":
            axis = p.get("pull_axis") or [0.0, 0.0, 1.0]
            if sum(float(v) * float(v) for v in axis) < 1e-8:
                raise ValueError("dcc_parity_tools DRAFT_ANGLE requires a non-zero pull_axis")
        if op == "MOVE_BY_BASEPOINT" and (not p.get("source_point") or not p.get("target_point")):
            raise ValueError("dcc_parity_tools MOVE_BY_BASEPOINT requires source_point and target_point")
        if op == "CUTTER_ADD" and not p.get("cutter"):
            raise ValueError("dcc_parity_tools CUTTER_ADD requires cutter")
        if op == "MODIFIER_MOVE" and not p.get("modifier_name"):
            raise ValueError("dcc_parity_tools MODIFIER_MOVE requires modifier_name")

    def _canon_pose(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"SAVE_POSE", "SAVE_CLIP", "APPLY_BLEND", "DELETE"} and not p.get("entry_name"):
            raise ValueError(f"pose_library_ops {op} requires entry_name")
        if op == "APPLY_BANK" and not p.get("pose_id") and p.get("random_seed") is None:
            raise ValueError("pose_library_ops APPLY_BANK requires pose_id or random_seed")
        if op in {"SAVE_CLIP", "SECONDARY_OVERLAP"} and int(p.get("frame_end", 24)) < int(p.get("frame_start", 1)):
            raise ValueError(f"pose_library_ops {op} requires frame_end >= frame_start")

    def _canon_vat(result, _raw):
        p = result["parameters"]
        if p.get("operation") in {"VAT_BAKE", "FLIPBOOK_PACK", "LIVE_LINK_V2_EXPORT"}:
            if int(p.get("frame_end", 24)) < int(p.get("frame_start", 1)):
                raise ValueError("vat_livelink_ops requires frame_end >= frame_start")

    def _canon_arch(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "FLOOR_PLAN_TO_BIM":
            poly = p.get("room_polygon") or []
            if poly and len(poly) < 3:
                raise ValueError("arch_interior_suite FLOOR_PLAN_TO_BIM room_polygon requires at least 3 vertices")
        if op == "ONE_CLICK_INTERIOR_SHOT":
            loc = p.get("camera_location") or [0.0, -3.2, 1.5]
            tgt = p.get("camera_target") or [0.0, 1.0, 1.4]
            if sum((float(a) - float(b)) ** 2 for a, b in zip(loc, tgt)) < 1e-6:
                raise ValueError("arch_interior_suite ONE_CLICK_INTERIOR_SHOT camera_location and camera_target must differ")

    def _canon_print(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "EXPORT_MULTIFILAMENT_3MF":
            fp = p.get("output_path")
            if fp and not str(fp).lower().endswith(".3mf"):
                raise ValueError("print_prep_ops EXPORT_MULTIFILAMENT_3MF output_path must end with .3mf")

    def _canon_treegen(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation") or "CATALOG").upper()
        if op == "IMPORT_TREEGEN" and not p.get("recipe_path"):
            raise ValueError("treegen_studio IMPORT_TREEGEN requires recipe_path")
        if p.get("leaf_color"):
            _tgen.normalize_hex_color(p["leaf_color"])
        if p.get("bark_color"):
            _tgen.normalize_hex_color(p["bark_color"])
        for k in (p.get("num_settings") or {}):
            if k not in _tgen.ALLOWED_NUM_SETTINGS:
                raise ValueError(f"treegen_studio unsupported numeric setting: {k!r}")
        for k in (p.get("text_settings") or {}):
            if k not in _tgen.ALLOWED_TEXT_SETTINGS:
                raise ValueError(f"treegen_studio unsupported text setting: {k!r}")

    def _canon_camera_studio(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"MATCH_SOLVE", "MATCH_APPLY"} and len(p.get("lines") or []) < 2:
            raise ValueError(f"camera_studio_ops {op} requires at least 2 vanishing lines")
        if op in {"RIG_ADD", "RIG_BAKE"} and int(p.get("frame_end", 120)) < int(p.get("frame_start", 1)):
            raise ValueError(f"camera_studio_ops {op} requires frame_end >= frame_start")

    def _canon_audio_spectrum(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"ANALYZE", "BIND_FIELD", "BAKE_FCURVES"} and not p.get("audio_path"):
            raise ValueError(f"audio_spectrum_ops {op} requires audio_path")
        if p.get("frame_end") is not None and int(p["frame_end"]) < int(p.get("frame_start", 1)):
            raise ValueError("audio_spectrum_ops requires frame_end >= frame_start")

    def _canon_motion_paths(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if p.get("frame_start") is not None and p.get("frame_end") is not None and int(p["frame_end"]) < int(p["frame_start"]):
            raise ValueError("motion_path_ops requires frame_end >= frame_start")
        if op == "EDIT_KEY" and not (p.get("world_position") or p.get("handle_left_world") or p.get("handle_right_world")):
            raise ValueError("motion_path_ops EDIT_KEY requires world_position, handle_left_world, or handle_right_world")

    def _canon_product_viz(result, _raw):
        p = result["parameters"]
        if int(p.get("frame_end", 48)) < int(p.get("frame_start", 1)):
            raise ValueError("product_viz_ops requires frame_end >= frame_start")

    def _canon_mat_mgr(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"ASSIGN", "SELECT_USERS"} and not p.get("material_name"):
            raise ValueError(f"material_manager_ops {op} requires material_name")
        if op == "CONSOLIDATE" and not p.get("plan_hash") and not p.get("force_pairs"):
            raise ValueError("material_manager_ops CONSOLIDATE requires plan_hash (from FIND_DUPLICATES) or force_pairs")

    def _canon_render_queue(result, _raw):
        p = result["parameters"]
        jobs = p.get("jobs") or []
        if len(jobs) > 256:
            raise ValueError("render_queue_ops accepts at most 256 jobs per call")
        for jb in jobs:
            bp = jb.get("blend_path") if isinstance(jb, dict) else None
            if bp and not str(bp).lower().endswith(".blend"):
                raise ValueError("render_queue_ops job blend_path must end with .blend")
            fs, fe = jb.get("frame_start") if isinstance(jb, dict) else None, jb.get("frame_end") if isinstance(jb, dict) else None
            if fs is not None and fe is not None and int(fe) < int(fs):
                raise ValueError("render_queue_ops job requires frame_end >= frame_start")

    def _canon_game_ready(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "PACK_CHANNELS" and not any(p.get(k) for k in ("ao_path", "roughness_path", "metallic_path")):
            raise ValueError("game_ready_pipeline PACK_CHANNELS requires at least one of ao_path, roughness_path, or metallic_path")

    def _canon_avatar_opt(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "APPLY_MASK" and str(p.get("mode", "")).upper() == "BAKED_OUTFIT":
            raise ValueError("avatar_optimize_ops APPLY_MASK does not bake deletions; use operation='BUILD_EXPORT_COPY'")

    def _canon_photo_peel(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation") or "").upper()
        if op == "EXTRACT_SWATCH" and not p.get("filepath") and not p.get("image_name"):
            raise ValueError("photo_peel_ops EXTRACT_SWATCH requires filepath or image_name")
        if op == "DELETE_SWATCH" and not p.get("swatch_name"):
            raise ValueError("photo_peel_ops DELETE_SWATCH requires swatch_name")
        if op == "PAINT_SURFACE":
            if not p.get("target_object"):
                raise ValueError("photo_peel_ops PAINT_SURFACE requires target_object")
            if not p.get("clear_all") and p.get("surface_id") is None and p.get("face_index") is None and not p.get("face_indices"):
                raise ValueError("photo_peel_ops PAINT_SURFACE requires surface_id, face_index, non-empty face_indices, or clear_all=True")
        if op == "BUILD_ATLAS":
            if not p.get("output_dir") and not p.get("bake_to_mesh"):
                raise ValueError("photo_peel_ops BUILD_ATLAS requires output_dir and/or bake_to_mesh=True")
            if p.get("bake_to_mesh") and not p.get("target_object"):
                raise ValueError("photo_peel_ops BUILD_ATLAS with bake_to_mesh=True requires target_object")
        if p.get("quad_corners") is not None:
            pts = p["quad_corners"]
            area = 0.5 * abs(sum(
                float(pts[i][0]) * float(pts[(i + 1) % 4][1]) - float(pts[(i + 1) % 4][0]) * float(pts[i][1])
                for i in range(4)
            ))
            if area < 1e-6:
                raise ValueError("photo_peel_ops quad_corners define a degenerate zero-area polygon")
        if p.get("turn_degrees", 0) not in (0, 90, 180, 270):
            raise ValueError("photo_peel_ops turn_degrees must be one of 0, 90, 180, 270")
        if p.get("resolution", 1024) not in (0,) and int(p["resolution"]) < 64:
            raise ValueError("photo_peel_ops resolution must be 0 (native) or in 64..4096")

    def _canon_vehicle_mech(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "BAKE_DRIVE":
            if int(p.get("frame_end", 120)) < int(p.get("frame_start", 1)):
                raise ValueError("vehicle_mech_rig_ops BAKE_DRIVE requires frame_end >= frame_start")

    def _canon_shader_translate(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "EXPORT_BUNDLE" and not p.get("output_dir"):
            raise ValueError("shader_translate_ops EXPORT_BUNDLE requires output_dir")

    def _canon_lidar_scan(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "IMPORT" and not p.get("filepath"):
            raise ValueError("lidar_scan_ops IMPORT requires filepath")

    def _canon_vram_relink(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "COLLECT_PROJECT" and not p.get("bundle_dir"):
            raise ValueError("vram_relink_ops COLLECT_PROJECT requires bundle_dir")

    def _canon_cad_sketcher(result, _raw):
        p = result["parameters"]
        if p.get("operation") == "EXPORT" and not p.get("filepath"):
            raise ValueError("cad_sketcher_ops EXPORT requires filepath")

    def _canon_puppet_25d(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "ATTACH_TO_BODY" and not p.get("body_object") and not p.get("body_armature"):
            raise ValueError("puppet_25d_ops ATTACH_TO_BODY requires body_object or body_armature")
        if op == "BAKE_TURN_PREVIEW" and int(p.get("frame_end", 96)) < int(p.get("frame_start", 1)):
            raise ValueError("puppet_25d_ops BAKE_TURN_PREVIEW requires frame_end >= frame_start")
        if op in {"EXPORT_PSD", "DECOMPOSE_IMAGE"} and p.get("output_path") and not str(p["output_path"]).lower().endswith(".psd"):
            raise ValueError(f"puppet_25d_ops {op} output_path must end with .psd")
        if op == "SETUP_CAMERA_FLATTEN" and str(p.get("region_mode") or "").upper() == "CUSTOM_VGROUP" and not p.get("mask_vertex_group"):
            raise ValueError("puppet_25d_ops SETUP_CAMERA_FLATTEN with region_mode=CUSTOM_VGROUP requires mask_vertex_group")
        if p.get("profile_fade_start_deg") is not None and p.get("profile_fade_end_deg") is not None:
            if float(p["profile_fade_end_deg"]) <= float(p["profile_fade_start_deg"]):
                raise ValueError("puppet_25d_ops profile_fade_end_deg must be strictly greater than profile_fade_start_deg")
        if p.get("psd_path") and not str(p["psd_path"]).lower().endswith(".psd"):
            raise ValueError("puppet_25d_ops psd_path must end with .psd")

    def _canon_rig_anim(result, _raw):
        from .studios.rig_anim_studio.spec import RIG_ANIM_ALLOWED_KEYS
        p = result["parameters"]
        op = str(p.get("operation") or "INSPECT").upper()
        allowed_keys = RIG_ANIM_ALLOWED_KEYS.get(op)
        if allowed_keys is not None:
            extra = sorted(set(p) - allowed_keys - {"operation"})
            if extra:
                raise ValueError(
                    f"rig_anim_studio_ops {op} received disallowed parameter(s): {', '.join(extra)}; "
                    f"allowed: {', '.join(sorted(allowed_keys))}"
                )
        if op in {"RIG_REF_LAYER_ADD", "RIG_REF_LAYER_REMOVE"} and not p.get("layer_name"):
            raise ValueError(f"rig_anim_studio_ops {op} requires layer_name")
        if op == "SKIN_LAYER_SET" and str(p.get("layer_op", "SET")).upper() != "LIST" and not p.get("layer_name"):
            raise ValueError("rig_anim_studio_ops SKIN_LAYER_SET requires layer_name")
        if op in {"SHOT_SCULPT_RETIME", "SHOT_SCULPT_REMOVE"} and not p.get("sculpt_name"):
            raise ValueError(f"rig_anim_studio_ops {op} requires sculpt_name")
        if op == "SECONDARY_CHAIN_BUILD" and not p.get("target_mesh"):
            raise ValueError("rig_anim_studio_ops SECONDARY_CHAIN_BUILD requires an explicit target_mesh")
        if op == "SECONDARY_CHAIN_REMOVE":
            if not p.get("armature"):
                raise ValueError("rig_anim_studio_ops SECONDARY_CHAIN_REMOVE requires an explicit armature")
            if not p.get("target_mesh") and not bool(p.get("remove_all", False)):
                raise ValueError("rig_anim_studio_ops SECONDARY_CHAIN_REMOVE requires target_mesh (or explicit remove_all=True)")
        if op == "STICKY_PIN_APPLY" and str(p.get("sticky_op", "APPLY")).upper() in {"RETIME", "REMOVE"} and not p.get("sculpt_name"):
            raise ValueError(f"rig_anim_studio_ops STICKY_PIN_APPLY {p.get('sticky_op')} requires sculpt_name")
        if op == "SHOT_SCULPT_CAPTURE":
            if not p.get("posed_target_mesh") and not p.get("brush_strokes"):
                raise ValueError("rig_anim_studio_ops SHOT_SCULPT_CAPTURE requires posed_target_mesh or brush_strokes")
            for st in p.get("brush_strokes") or ():
                if str(st.get("brush", "GRAB")).upper() == "GRAB" and st.get("delta") is None:
                    raise ValueError("rig_anim_studio_ops SHOT_SCULPT_CAPTURE GRAB stroke requires delta")
        if op == "DIRECT_MESH_POSE":
            if p.get("world_point") is None and (p.get("ray_origin") is None or p.get("ray_direction") is None):
                raise ValueError("rig_anim_studio_ops DIRECT_MESH_POSE requires world_point or ray_origin+ray_direction")
            rd = p.get("ray_direction")
            if rd is not None and (rd[0] * rd[0] + rd[1] * rd[1] + rd[2] * rd[2]) < 1e-12:
                raise ValueError("rig_anim_studio_ops DIRECT_MESH_POSE ray_direction must be non-zero")
        if op == "DEFORMER_APPLY" and str(p.get("deformer_op", "APPLY")).upper() == "APPLY":
            if str(p.get("deformer_kind", "DELTA_MUSH")).upper() in {"RBF_GLOBAL", "VORONOI_GLOBAL"} and not p.get("control_pairs"):
                raise ValueError(f"rig_anim_studio_ops DEFORMER_APPLY {p.get('deformer_kind')} requires control_pairs")
        fs, fe = p.get("frame_start"), p.get("frame_end")
        if fs is not None and fe is not None and int(fe) < int(fs):
            raise ValueError("rig_anim_studio_ops requires frame_end >= frame_start")
        for drv in p.get("driver_overrides") or ():
            from .studios.rig_anim_studio.math_solvers import validate_safe_driver_expr
            validate_safe_driver_expr(drv.get("expression", ""))
            dpath = str(drv.get("data_path") or "")
            idx = int(drv.get("index", -1))
            if dpath in {"location", "rotation_euler", "rotation_quaternion", "scale"} and idx < 0:
                raise ValueError(f"rig_anim_studio_ops driver_overrides on array property {dpath!r} requires index >= 0")

    def _canon_gsplat_rig(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        env_t = result.get("target")
        has_target = bool(p.get("target_object") or (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:")))
        if op == "BAKE_4DGS_SEQUENCE":
            fs = int(p.get("frame_start", 1))
            fe = int(p.get("frame_end", 24))
            step = int(p.get("frame_step", 1))
            if step < 1:
                raise ValueError("gsplat_rig_ops BAKE_4DGS_SEQUENCE requires frame_step >= 1")
            if fe < fs:
                raise ValueError("gsplat_rig_ops BAKE_4DGS_SEQUENCE requires frame_end >= frame_start")
            if ((fe - fs) // step + 1) > 2000:
                raise ValueError("gsplat_rig_ops BAKE_4DGS_SEQUENCE exceeds MAX_4DGS_FRAMES (2000)")
        if "min_stretch" in p and "max_stretch" in p and p["min_stretch"] is not None and p["max_stretch"] is not None:
            if float(p["max_stretch"]) < float(p["min_stretch"]):
                raise ValueError("gsplat_rig_ops requires max_stretch >= min_stretch")
        if op == "MESH_TO_ANIMATED_SPLATS" and not (has_target or p.get("source_mesh")):
            raise ValueError("gsplat_rig_ops MESH_TO_ANIMATED_SPLATS requires target_object or source_mesh")
        if op == "BIND_CAPTURED_SPLATS":
            if not p.get("source_mesh"):
                raise ValueError("gsplat_rig_ops BIND_CAPTURED_SPLATS requires source_mesh")
            if not has_target:
                raise ValueError("gsplat_rig_ops BIND_CAPTURED_SPLATS requires target_object")
        if op in {"UPDATE_RIG_PARAMS", "DENSITY_HEATMAP", "OPTIMIZE_SPLATS", "BAKE_4DGS_SEQUENCE", "UNBIND_RIG", "REMOVE"} and not has_target:
            raise ValueError(f"gsplat_rig_ops {op} requires target_object")

    def _canon_weathering(result, _raw):
        p = result["parameters"]
        _wthr.validate_weathering_params(p)

    def _canon_motion_ref_deck(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "CLIP_ADD" and not p.get("filepath"):
            raise ValueError("motion_ref_deck_ops CLIP_ADD requires filepath")
        if op == "EXPORT_FRAMES" and not p.get("output_path"):
            raise ValueError("motion_ref_deck_ops EXPORT_FRAMES requires output_path")
        if op == "BOARD_EDIT" and str(p.get("board_action") or "").upper() == "RENAME" and not str(p.get("board_name") or "").strip():
            raise ValueError("motion_ref_deck_ops BOARD_EDIT RENAME requires board_name")
        if op == "ANNOTATE":
            aact = str(p.get("annot_action") or "ADD").upper()
            if aact == "ADD":
                if not p.get("points"):
                    raise ValueError("motion_ref_deck_ops ANNOTATE ADD requires points")
                if str(p.get("tool") or "").upper() == "TEXT" and not str(p.get("text") or "").strip():
                    raise ValueError("motion_ref_deck_ops ANNOTATE ADD with tool='TEXT' requires non-empty text")
            elif aact in ("REMOVE", "UPDATE") and not str(p.get("annot_id") or "").strip():
                raise ValueError(f"motion_ref_deck_ops ANNOTATE {aact} requires annot_id")
        if p.get("in_frame") is not None and p.get("out_frame") is not None and int(p["out_frame"]) < int(p["in_frame"]):
            raise ValueError("motion_ref_deck_ops requires out_frame >= in_frame")

    def _canon_cornea_eye(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if p.get("ior") is not None and not (1.0 <= float(p["ior"]) <= 1.6):
            raise ValueError("cornea_eye_ops ior must be within [1.0, 1.6]")
        if p.get("pupil_dilation") is not None and not (0.0 <= float(p["pupil_dilation"]) <= 1.0):
            raise ValueError("cornea_eye_ops pupil_dilation must be within [0.0, 1.0]")
        bs = int(p.get("bake_size", 1024))
        if bs < 128 or bs > 4096 or (bs & (bs - 1)) != 0:
            raise ValueError("cornea_eye_ops bake_size must be a power of two in [128, 4096]")
        if op == "SET_IRIS_IMAGE" and not p.get("iris_image") and not p.get("iris_image_path"):
            raise ValueError("cornea_eye_ops SET_IRIS_IMAGE requires iris_image or iris_image_path")
        if op == "EXPORT_RUNTIME" and not bool(p.get("dry_run", False)) and not p.get("output_dir"):
            raise ValueError("cornea_eye_ops EXPORT_RUNTIME requires output_dir when dry_run=False (or set dry_run=True)")

    def _canon_twist_corrective(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op == "BAKE":
            f0, f1 = p.get("frame_start"), p.get("frame_end")
            if f0 is not None and f1 is not None and int(f1) < int(f0):
                raise ValueError("twist_corrective_ops BAKE requires frame_end >= frame_start")
        if op == "BUILD_CORRECTIVES":
            presets = [str(x).upper() for x in (p.get("presets") or ())]
            if "CUSTOM" in presets and not p.get("custom"):
                raise ValueError("twist_corrective_ops BUILD_CORRECTIVES with CUSTOM preset requires custom object")

    def _canon_foot_contact(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation", "SETUP_SHAPES")).upper()
        if op in {"SETUP_SHAPES", "INSTALL_DRIVERS", "BAKE_ANIMATION", "REMOVE", "EXPORT_ENGINE_RUNTIME"}:
            tgt = p.get("target_object")
            if not isinstance(tgt, str) or not tgt.strip():
                raise ValueError(f"char_foot_contact {op} requires target_object")
        if op == "EXPORT_ENGINE_RUNTIME" and not p.get("output_dir"):
            raise ValueError("char_foot_contact EXPORT_ENGINE_RUNTIME requires output_dir")
        fs, fe = p.get("frame_start"), p.get("frame_end")
        if fs is not None and fe is not None and int(fe) < int(fs):
            raise ValueError("char_foot_contact requires frame_end >= frame_start")

    def _canon_painterly_foliage(result, _raw):
        _pfol.validate_operation_params(result["parameters"], envelope_target=result.get("target"))

    def _canon_body_jiggle(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if p.get("frame_start") is not None and p.get("frame_end") is not None:
            if int(p["frame_end"]) < int(p["frame_start"]):
                raise ValueError("body_jiggle_ops requires frame_end >= frame_start")
        if op == "ADJUST_REGIONS" and not p.get("region_overrides"):
            raise ValueError("body_jiggle_ops ADJUST_REGIONS requires region_overrides")

    def _canon_blend_compact(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if op in {"COMPACT_BLEND", "ENCODE_ANGELO"} and not p.get("output_path"):
            raise ValueError(f"blend_compact_ops {op} requires output_path")
        if op == "DECODE_ANGELO":
            if not p.get("source_path") or not p.get("output_path"):
                raise ValueError("blend_compact_ops DECODE_ANGELO requires source_path and output_path")
        if op == "VERIFY_ANGELO" and not p.get("source_path"):
            raise ValueError("blend_compact_ops VERIFY_ANGELO requires source_path")
        if op == "COMPACT_BLEND" and p.get("output_path") and not str(p["output_path"]).lower().endswith(".blend"):
            raise ValueError("blend_compact_ops COMPACT_BLEND output_path must end with .blend")
        if op == "ENCODE_ANGELO" and p.get("output_path") and str(p.get("bundle_mode") or "AUTO").upper() != "DIRECTORY":
            if not str(p["output_path"]).lower().endswith(".angelo"):
                raise ValueError("blend_compact_ops ENCODE_ANGELO output_path must end with .angelo")
        if op == "COMPACT_BLEND" and str(p.get("bundle_mode") or "AUTO").upper() in {"BUNDLE", "DIRECTORY"}:
            raise ValueError("blend_compact_ops COMPACT_BLEND writes stock .blend; use ENCODE_ANGELO for bundles/directories")

    def _canon_vfx_shot(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation") or "").upper()
        fs, fe = p.get("frame_start"), p.get("frame_end")
        if fs is not None and fe is not None and int(fe) < int(fs):
            raise ValueError(f"vfx_shot_ops {op} requires frame_end >= frame_start")
        if op == "INGEST_PLATE" and not p.get("plate_path"):
            raise ValueError("vfx_shot_ops INGEST_PLATE requires plate_path")
        if op == "INGEST_TIMELINE" and not p.get("timeline_path"):
            raise ValueError("vfx_shot_ops INGEST_TIMELINE requires timeline_path")
        if op == "EXTRACT_CLEAN_PLATE" and len(p.get("clean_plate_paths") or ()) < 3:
            raise ValueError("vfx_shot_ops EXTRACT_CLEAN_PLATE requires at least 3 clean_plate_paths")

    def _canon_crowd_studio(result, _raw):
        p = result["parameters"]
        op = p.get("operation")
        if p.get("frame_start") is not None and p.get("frame_end") is not None:
            if int(p["frame_end"]) < int(p["frame_start"]):
                raise ValueError("crowd_studio_ops requires frame_end >= frame_start")
        if p.get("lod_near") is not None and p.get("lod_far") is not None:
            if float(p["lod_far"]) > 0.0 and float(p["lod_far"]) < float(p["lod_near"]):
                raise ValueError("crowd_studio_ops requires lod_far >= lod_near")
        if str(p.get("formation") or "").upper() == "RVO2_SIM" and p.get("count") is not None and int(p["count"]) > 2000:
            raise ValueError("crowd_studio_ops RVO2_SIM count exceeds 2000")
        if op == "OVERRIDE_INSTANCE" and p.get("agent_id") is None and p.get("at_location") is None:
            raise ValueError("crowd_studio_ops OVERRIDE_INSTANCE requires agent_id or at_location")
        if op == "EXPORT_CROWD" and not p.get("output_dir"):
            raise ValueError("crowd_studio_ops EXPORT_CROWD requires output_dir")

    def _canon_painterly(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation") or "").upper()
        if op == "BAKE_EXPORT":
            exp = p.get("export")
            if not isinstance(exp, dict) or not exp.get("path"):
                raise ValueError("painterly_studio_ops BAKE_EXPORT requires export={mode, path}")
        if isinstance(p.get("animate"), dict):
            a = p["animate"]
            if int(a.get("frame_end", 72)) < int(a.get("frame_start", 1)):
                raise ValueError("painterly_studio_ops animate requires frame_end >= frame_start")

    def _canon_proc_motion(result, _raw):
        p = result["parameters"]
        op = str(p.get("operation") or "").upper()
        if op == "APPLY_BANK_CLIP" and not str(p.get("clip_id") or "").strip():
            raise ValueError("proc_motion_ops APPLY_BANK_CLIP requires clip_id")
        if op == "COMPOSE_TRAVERSAL" and not (p.get("segments") or ()):
            raise ValueError("proc_motion_ops COMPOSE_TRAVERSAL requires at least one segment")
        if op == "COMPOSE_GESTURE" and not (p.get("events") or ()):
            raise ValueError("proc_motion_ops COMPOSE_GESTURE requires at least one gesture event")
        if op == "SOLVE_SPARSE_POSES" and len(p.get("key_frames") or ()) < 3:
            raise ValueError("proc_motion_ops SOLVE_SPARSE_POSES requires at least 3 key_frames")

    def _canon_cine_camera(result, _raw):
        p = result["parameters"]
        fs, fe = p.get("frame_start"), p.get("frame_end")
        if fs is not None and fe is not None and int(fe) < int(fs):
            raise ValueError("cine_camera_ops requires frame_end >= frame_start")
        if p.get("arm") and (p.get("passes") or ()):
            raise ValueError("cine_camera_ops cannot combine spherical arm with mid-shot support passes")

    return {
        "sim_cache_manage": _canon_sim_cache,
        "gnm_head_studio": _canon_gnm,
        "char_foot_contact": _canon_foot_contact,
        "hair_dynamics_sim": _hdyn.canon_hair_dynamics,
        "dcc_parity_tools": _canon_dcc,
        "pose_library_ops": _canon_pose,
        "vat_livelink_ops": _canon_vat,
        "arch_interior_suite": _canon_arch,
        "print_prep_ops": _canon_print,
        "treegen_studio": _canon_treegen,
        "camera_studio_ops": _canon_camera_studio,
        "render_queue_ops": _canon_render_queue,
        "game_ready_pipeline": _canon_game_ready,
        "avatar_optimize_ops": _canon_avatar_opt,
        "audio_spectrum_ops": _canon_audio_spectrum,
        "motion_path_ops": _canon_motion_paths,
        "product_viz_ops": _canon_product_viz,
        "material_manager_ops": _canon_mat_mgr,
        "photo_peel_ops": _canon_photo_peel,
        "vehicle_mech_rig_ops": _canon_vehicle_mech,
        "shader_translate_ops": _canon_shader_translate,
        "lidar_scan_ops": _canon_lidar_scan,
        "vram_relink_ops": _canon_vram_relink,
        "cad_sketcher_ops": _canon_cad_sketcher,
        "puppet_25d_ops": _canon_puppet_25d,
        "rig_anim_studio_ops": _canon_rig_anim,
        "gsplat_rig_ops": _canon_gsplat_rig,
        "weathering_ops": _canon_weathering,
        "motion_ref_deck_ops": _canon_motion_ref_deck,
        "cornea_eye_ops": _canon_cornea_eye,
        "twist_corrective_ops": _canon_twist_corrective,
        "painterly_foliage_ops": _canon_painterly_foliage,
        "body_jiggle_ops": _canon_body_jiggle,
        "blend_compact_ops": _canon_blend_compact,
        "vfx_shot_ops": _canon_vfx_shot,
        "crowd_studio_ops": _canon_crowd_studio,
        "painterly_studio_ops": _canon_painterly,
        "flex_folds_ops": _v410._ff.canonical_flex_folds_ops,
        "vrm_studio_ops": _v410._vrm.canonical_vrm_studio_ops,
        "proc_motion_ops": _canon_proc_motion,
        "cine_camera_ops": _canon_cine_camera,
        **_cadrem.cad_bim_remodel_spec_rules(),
        **_subdc.subd_cage_spec_rules(),
    }


def v400_references(operation):
    kind = operation.get("kind")
    p = operation.get("parameters", {})
    refs = []
    scalars, lists, dict_lists = V400_REF_SPECS.get(kind, ((), (), ()))
    if kind == "gnm_head_studio" and str(p.get("operation", "")).upper() in _GNM_EXISTING_HEAD_OPS:
        scalars = (*scalars, "head_name")
    for k in scalars:
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            vs = v.strip()
            if kind == "puppet_25d_ops" and k == "camera_object" and vs.upper() == "ACTIVE":
                continue
            # Read-only coupling to .usdc-cached MeshSequenceCache APIC liquids (which intentionally omit exact
            # object_revision) may pass a plain liquid name without read_set; handles/aliases still declare normally.
            if k == "liquid_object" and not vs.startswith("$") and not vs.startswith("scn:"):
                if kind == "fluid_vdb_sequence" or (
                    kind == "fluid_whitewater_sim" and str(p.get("bubble_mode") or "").upper() == "SURFACE_BUBBLES"
                ):
                    continue
            refs.append(v)
    for k in lists:
        for v in p.get(k) or ():
            if isinstance(v, str) and v.strip():
                refs.append(v)
    for dk, subk in dict_lists:
        for entry in p.get(dk) or ():
            if isinstance(entry, dict) and isinstance(entry.get(subk), str) and entry[subk].strip():
                refs.append(entry[subk])
    if kind in ("body_jiggle_ops", "puppet_25d_ops"):
        op_tgt = operation.get("target")
        if isinstance(op_tgt, str) and op_tgt.strip() and not op_tgt.startswith("scn:") and op_tgt not in refs:
            refs.append(op_tgt)
    if kind == "flex_folds_ops":
        z_dict = p.get("zone")
        if isinstance(z_dict, dict):
            pt = z_dict.get("proximity_target")
            if isinstance(pt, str) and pt.strip() and pt not in refs:
                refs.append(pt)
    if kind == "hair_dynamics_sim":
        from .studios.airflow.spec import collect_airflow_references
        for r in collect_airflow_references(p.get("airflow")):
            if r not in refs:
                refs.append(r)
    for extra_ref in _v410.extract_v410_extra_refs(kind, operation):
        if extra_ref not in refs:
            refs.append(extra_ref)
    return refs


def v400_written_extra(operation):
    kind = operation.get("kind")
    p = operation.get("parameters", {})
    op = str(p.get("operation", "")).upper()
    if kind == "gnm_head_studio":
        if (kind, op) in _READ_ONLY_V400_OPS:
            return []
        out = []
        if op == "UPDATE_BODY":
            bn = p.get("body_object") or p.get("head_name") or "Angelo_GNM_Body"
            if isinstance(bn, str) and bn.strip():
                out.append(bn)
                out.append(f"{bn}_Rig")
        elif op in _GNM_EXISTING_HEAD_OPS:
            raw_hn = p.get("head_name")
            raw_bn = p.get("body_object")
            use_body = (
                op in {"SET_EXPRESSION", "BRIDGE_OPENXR_ARKIT", "VIDEO_FACE_CAPTURE", "STABILIZE_FACE", "INSPECT_HEAD"}
                and isinstance(raw_bn, str) and raw_bn.strip()
                and (not raw_hn or raw_hn == "Angelo_GNM_Head")
            )
            hn = raw_bn.strip() if use_body else (raw_hn.strip() if isinstance(raw_hn, str) and raw_hn.strip() else "")
            if hn:
                out.append(hn)
                if op in {"GROOM_FACIAL_HAIR", "EDIT_SLIDERS_MM", "HISTORY_REVERT", "UPDATE_IDENTITY", "STITCH_NECK_SEAM"}:
                    out.append(f"{hn}_FacialHair")
                if op in {"EDIT_SLIDERS_MM", "HISTORY_REVERT", "UPDATE_IDENTITY"}:
                    out.extend((f"{hn}_Eye_L", f"{hn}_Eye_R", f"{hn}_Rig"))
                if op in {"STITCH_NECK_SEAM", "STABILIZE_FACE", "VIDEO_FACE_CAPTURE"}:
                    out.append(f"{hn}_Rig")
        if op == "STITCH_NECK_SEAM" and isinstance(p.get("body_object"), str) and p["body_object"].strip():
            out.append(p["body_object"])
        return out
    if kind == "char_foot_contact" and str(p.get("operation", "")).upper() in {"SETUP_SHAPES", "INSTALL_DRIVERS", "BAKE_ANIMATION", "REMOVE"}:
        v = p.get("target_object")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "hair_dynamics_sim" and str(p.get("operation", "")).upper() != "INSPECT":
        out = [v for k in ("groom_object", "surface_object") for v in (p.get(k),) if isinstance(v, str) and v.strip()]
        return out if str(p.get("operation", "")).upper() == "SETUP" else out[:1]
    if kind in {"dcc_parity_tools", "print_prep_ops"}:
        if (kind, op) in _READ_ONLY_V400_OPS:
            return []
        return [v for v in v400_references(operation)]
    if kind == "vat_livelink_ops" and op == "AI_MESH_CLEANUP":
        v = p.get("target_object")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "pose_library_ops" and op in {"APPLY_BLEND", "SECONDARY_OVERLAP"}:
        v = p.get("armature")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "arch_interior_suite" and op in {"ONE_CLICK_INTERIOR_SHOT", "CUTAWAY_RESTORE"}:
        return [w for w in (p.get("cutaway_walls") or ()) if isinstance(w, str) and w.strip()]
    if kind == "treegen_studio":
        out = []
        if op in {"EDIT_PLANT", "BAKE_LODS"}:
            v = p.get("target_object")
            if isinstance(v, str) and v.strip():
                out.append(v)
        if p.get("add_to_palette") and isinstance(p.get("system_object"), str) and p["system_object"].strip():
            out.append(p["system_object"])
        return out
    if kind == "puppet_25d_ops":
        if op in {"INSPECT", "DECOMPOSE_IMAGE", "EXPORT_PSD", "EXPORT_ENGINE_SCRIPTS"}:
            return []
        out = []
        eff_tgt = p.get("target_object")
        if not (isinstance(eff_tgt, str) and eff_tgt.strip()):
            op_tgt = operation.get("target")
            if isinstance(op_tgt, str) and op_tgt.strip() and not op_tgt.startswith("scn:"):
                eff_tgt = op_tgt
        if isinstance(eff_tgt, str) and eff_tgt.strip():
            out.append(eff_tgt)
        for lname in (p.get("linked_objects") or ()):
            if isinstance(lname, str) and lname.strip() and lname not in out:
                out.append(lname)
        if op == "BAKE_TURN_PREVIEW" and isinstance(p.get("camera_object"), str) and p["camera_object"].strip():
            if p["camera_object"].strip().upper() != "ACTIVE":
                out.append(p["camera_object"])
        return out
    if kind == "weathering_ops":
        if op in {"INSPECT", "DIAGNOSE"}:
            return []
        return [t for t in (p.get("target_objects") or ()) if isinstance(t, str) and t.strip()]
    if kind == "gsplat_rig_ops":
        if op in {"INSPECT", "MESH_TO_ANIMATED_SPLATS", "BAKE_4DGS_SEQUENCE"}:
            return []
        if op == "OPTIMIZE_SPLATS" and not bool(p.get("in_place", False)):
            return []
        v = p.get("target_object")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "cornea_eye_ops":
        if op in {"INSPECT", "DETECT", "BUILD_PAIR", "EXPORT_RUNTIME"} or bool(p.get("dry_run", False)):
            return []
        return [v for v in v400_references(operation)]
    if kind == "painterly_foliage_ops":
        if op in {"INSPECT", "CREATE_TREE", "BAKE_GAME_READY"}:
            return []
        if op == "DRESS_PROXY" and not _pfol.resolve_op_bool(op, p, "in_place"):
            return []
        if op == "RESTYLE_MESH" and not _pfol.resolve_op_bool(op, p, "in_place"):
            return []
        try:
            v = _pfol.resolve_op_target(op, p, envelope_target=operation.get("target"))
        except ValueError:
            v = p.get("target_object") or p.get("proxy_object") or p.get("source_object")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "body_jiggle_ops":
        if op in {"INSPECT", "TEST_BOUNCE"} or bool(p.get("dry_run", False)):
            return []
        return [v for v in v400_references(operation)]
    if kind == "crowd_studio_ops":
        if op in {"INSPECT", "CREATE_CROWD", "EXPORT_CROWD"} or bool(p.get("dry_run", False)):
            return []
        v = p.get("crowd")
        return [v] if isinstance(v, str) and v.strip() else []
    if kind == "painterly_studio_ops":
        if op in {"INSPECT", "ESTIMATE", "BAKE_EXPORT"} or bool(p.get("dry_run", False)):
            return []
        # P2-7: Exclude read-only flow_curves and terrain_object from written targets!
        out = []
        for k in ("target_object", "sun_object"):
            v = p.get(k)
            if isinstance(v, str) and v.strip():
                out.append(v)
        for k in ("target_objects", "water_objects"):
            for v in p.get(k) or ():
                if isinstance(v, str) and v.strip():
                    out.append(v)
        return out
    if kind == "flex_folds_ops":
        if op in {"INSPECT", "LIST_PRESETS", "EXPORT_RUNTIME"} or bool(p.get("dry_run", False)):
            return []
        out = []
        v = p.get("target_object")
        if isinstance(v, str) and v.strip():
            out.append(v)
        if op == "PREVIEW_BEND":
            av = p.get("armature")
            if isinstance(av, str) and av.strip():
                out.append(av)
        return out
    if kind == "vrm_studio_ops":
        if op in {"INSPECT", "VALIDATE", "CREATE_HUMANOID", "IMPORT_VRM", "EXPORT_VRM", "EXPORT_VRMA"} or bool(p.get("dry_run", False)):
            return []
        out = []
        for k in ("armature", "target_object"):
            v = p.get(k)
            if isinstance(v, str) and v.strip():
                out.append(v)
        return out
    if kind == "proc_motion_ops":
        if _v410.is_v410_read_only(kind, p) or str(p.get("layer_mode") or "REPLACE").upper() == "SOURCE_ONLY":
            return []
        out = []
        eff_t = p.get("target")
        if not (isinstance(eff_t, str) and eff_t.strip()):
            op_t = operation.get("target")
            if isinstance(op_t, str) and op_t.strip() and not op_t.startswith("scn:") and op_t != "scene":
                eff_t = op_t
        if isinstance(eff_t, str) and eff_t.strip():
            out.append(eff_t)
        fm = p.get("facial_mesh")
        if isinstance(fm, str) and fm.strip() and fm not in out:
            out.append(fm)
        return out
    if kind == "hair_salon_ops":
        if _v410.is_v410_read_only(kind, p) or op == "GUIDE_CAGE_RENDER_4VIEW":
            return []
        if op in {"GUIDE_CAGE_PATCH", "PATCH_STEP", "ZONE_DYE", "BLOW_DRY"}:
            t_ref = str(p.get("target") or p.get("root_name") or "").strip()
            return [t_ref] if t_ref else []
        if op in {"GUIDE_CAGE_BUILD", "COMPILE"}:
            t_ref = str(p.get("target") or "").strip()
            h_ref = str(p.get("head_object") or "").strip()
            return [t_ref] if (t_ref and t_ref != h_ref) else []
        return []
    if kind == "cine_camera_ops":
        if _v410.is_v410_read_only(kind, p):
            return []
        cam = p.get("camera_object")
        if not (isinstance(cam, str) and cam.strip()):
            op_t = operation.get("target")
            if isinstance(op_t, str) and op_t.strip() and not op_t.startswith("scn:") and op_t != "scene":
                cam = op_t
        return [cam] if isinstance(cam, str) and cam.strip() else []
    if kind in {"camera_studio_ops", "game_ready_pipeline", "avatar_optimize_ops", "audio_spectrum_ops",
                "motion_path_ops", "product_viz_ops", "material_manager_ops", "photo_peel_ops",
                "vfx_matchmove_ops", "bake_skew_cage_ops", "cad_sketcher_ops", "vehicle_mech_rig_ops",
                "vram_relink_ops", "botanical_growth_ops", "roads_facades_ops", "storyboard_previs_ops",
                "lidar_scan_ops", "lookdev_turntable_ops", "shader_translate_ops", "gsplat_studio_ops",
                "motion_ref_deck_ops", "twist_corrective_ops", "blend_compact_ops", "cad_bim_remodel_ops",
                "subd_cage_ops", "vfx_shot_ops"}:
        if (kind, op) in _READ_ONLY_V400_OPS or bool(p.get("dry_run", False)) or (kind == "vfx_shot_ops" and _is_read_only_vfx_op(p)):
            return []
        return [v for v in v400_references(operation)]
    if kind == "rig_anim_studio_ops":
        if op in {"INSPECT", "SECONDARY_CHAIN_INSPECT", "CAGE_CACHE_EXPORT"}:
            return []
        if op == "PLAYBACK_CACHE_OP" and str(p.get("cache_op", "STATUS")).upper() in {"STATUS", "BUILD", "CLEAR"}:
            return []
        if op == "SEQUENCE_SHOT_OP" and str(p.get("sequence_op", "LIST")).upper() == "LIST":
            return []
        out = []
        arm_mut_ops = {"DIRECT_MESH_POSE", "RIG_BLUEPRINT_BUILD", "RIG_BLUEPRINT_REBUILD", "RIG_REF_LAYER_ADD", "RIG_REF_LAYER_REMOVE", "SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_REMOVE"}
        mesh_mut_ops = {"SHOT_SCULPT_CAPTURE", "SHOT_SCULPT_RETIME", "SHOT_SCULPT_REMOVE", "STICKY_PIN_APPLY", "SKIN_LAYER_SET", "SKIN_LAYER_COMPILE", "DEFORMER_APPLY", "SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_REMOVE"}
        if op in arm_mut_ops and isinstance(p.get("armature"), str) and p["armature"].strip():
            out.append(p["armature"])
        if op in mesh_mut_ops and isinstance(p.get("target_mesh"), str) and p["target_mesh"].strip():
            out.append(p["target_mesh"])
        return out
    return []


def _is_read_only_vfx_op(params):
    if not isinstance(params, dict):
        return False
    op = str(params.get("operation") or "").upper()
    if op in ("HELP", "INSPECT", "AUDIT_COLOR", "SOLVE_LENS_GRID", "VERIFY_STMAP_ROUNDTRIP", "VALIDATE_AOVS", "PREFLIGHT_VFX_QUEUE"):
        return True
    if op == "MANAGE_LAYERS" and str(params.get("layer_action") or "").upper() == "LIST":
        return True
    return False


def _is_read_only_mocap_op(params):
    if not isinstance(params, dict):
        return False
    op = str(params.get("operation") or "").upper()
    if op in ("HELP", "STATUS"):
        return True
    m_args = params.get("args") if isinstance(params.get("args"), dict) else {}
    if op == "JOB":
        return str(m_args.get("action") or "STATUS").upper() == "STATUS" and not bool(m_args.get("cancel", False))
    if op == "TRIANGULATE":
        return bool(m_args.get("diagnose", False))
    if op == "CLEAN":
        return str(m_args.get("mode") or "").upper() == "CHECK"
    if op == "CONTACTS":
        return str(m_args.get("mode") or "").upper() == "DETECT"
    if op == "LIVE":
        return str(m_args.get("action") or "STATUS").upper() == "STATUS"
    if op == "VCAM":
        return str(m_args.get("mode") or "STATUS").upper() == "STATUS"
    if op == "LAYER":
        return str(m_args.get("mode") or "").upper() == "LIST"
    return False


def v400_read_only_target(operation):
    kind = operation.get("kind")
    params = operation.get("parameters") or {}
    op = str(params.get("operation", "")).upper()
    if kind == "rig_anim_studio_ops":
        if op in {"INSPECT", "SECONDARY_CHAIN_INSPECT"}:
            return True
        if op == "PLAYBACK_CACHE_OP" and str(params.get("cache_op", "STATUS")).upper() == "STATUS":
            return True
        if op == "SEQUENCE_SHOT_OP" and str(params.get("sequence_op", "LIST")).upper() == "LIST":
            return True
        if op == "SKIN_LAYER_SET" and str(params.get("layer_op", "SET")).upper() == "LIST":
            return True
    if kind == "mocap_studio_ops":
        return _is_read_only_mocap_op(params)
    if kind == "cornea_eye_ops":
        if op in {"INSPECT", "DETECT"}:
            return True
        return op == "EXPORT_RUNTIME" and bool(params.get("dry_run", False))
    if kind == "cad_bim_remodel_ops":
        if op == "DIAGNOSE":
            return True
        return op == "INSPECT_REVISION_DIFF" and not bool(params.get("show_overlay", False))
    if kind == "vfx_shot_ops":
        return _is_read_only_vfx_op(params)
    if kind in _v410.V410_SCHEMAS:
        return _v410.is_v410_read_only(kind, params)
    return (kind, op) in _READ_ONLY_V400_OPS


def v400_work_counts(kind, params, base_counts):
    if kind not in V400_SCHEMAS:
        return None
    v, e, f = int(base_counts[0]), int(base_counts[1]), int(base_counts[2])
    if kind == "fluid_whitewater_sim":
        mp = max(64, int(params.get("max_particles", 4096)))
        return max(v, mp), e, f
    if kind == "fluid_vdb_sequence":
        g = max(8, int(params.get("grid_res", 32)))
        return max(v, min(g * g * g, 250000)), e, f
    if kind == "gnm_head_studio":
        g_op = str(params.get("operation", "")).upper()
        if g_op in {"PACK_STATUS", "LIST_SLIDERS", "INSPECT_HEAD"}:
            return max(v, 1), e, f
        if g_op in {"GENERATE_BODY", "UPDATE_BODY"}:
            return max(v, 37105), max(e, 74210), max(f, 37105)
        if g_op in {"GENERATE_HEAD", "UPDATE_IDENTITY", "PHOTO_TO_HEAD"}:
            return max(v, 17821), max(e, 35642), max(f, 17821)
        if g_op == "BAKE_SKIN_PBR":
            pr = max(128, min(2048, int(params.get("pbr_resolution", 1024))))
            return max(v, min(pr * pr // 8, 250000)), e, f
        if g_op == "GROOM_FACIAL_HAIR":
            out_m = str(params.get("facial_hair_output") or "CURVES").upper()
            return (max(v, 16000), max(e, 24000), max(f, 12000)) if out_m == "MESH_STRANDS" else (max(v, 9000), max(e, 9000), f)
        if g_op in {"EDIT_SLIDERS_MM", "HISTORY_REVERT"}:
            return max(v, 17821), max(e, 17821), f
        return max(v, 1800), max(e, 3400), max(f, 1600)
    if kind == "game_ready_pipeline" and str(params.get("operation", "")).upper() in {"RUN", "PACK_CHANNELS"}:
        ts = max(128, min(4096, int(params.get("texture_size", 1024))))
        return max(v, min(ts * ts, 500000)), e, f
    if kind == "avatar_optimize_ops" and str(params.get("operation", "")).upper() == "BUILD_ATLAS":
        ts = max(256, min(4096, int(params.get("atlas_size", 2048))))
        return max(v, min(ts * ts // 4, 250000)), e, f
    if kind == "photo_peel_ops":
        op_u = str(params.get("operation", "")).upper()
        if op_u == "EXTRACT_SWATCH":
            raw_r = int(params.get("resolution", 1024))
            ts = max(128, min(4096, raw_r if raw_r > 0 else 2048))
            return max(v, min(ts * ts // 4, 250000)), e, f
        if op_u == "BUILD_ATLAS":
            ts = max(128, min(4096, int(params.get("atlas_resolution", 2048))))
            return max(v, min(ts * ts // 4, 250000)), e, f
    if kind == "audio_spectrum_ops":
        fs, fe = int(params.get("frame_start", 1)), int(params.get("frame_end") or 250)
        bands = max(4, int(params.get("bands", 8)))
        return max(v, max(1, fe - fs + 1) * bands), e, f
    if kind == "print_prep_ops" and str(params.get("operation", "")).upper() in {
        "THREADED_BOLT", "THREADED_NUT", "GRIDFINITY_BIN", "GRIDFINITY_BASEPLATE"
    }:
        return max(v, 2400), max(e, 4800), max(f, 2400)
    if kind == "puppet_25d_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"BUILD_PUPPET", "ATTACH_TO_BODY"}:
            n_lyrs = max(1, len(params.get("layers") or ())) if params.get("layers") else 18
            gs = max(4, min(32, int(params.get("grid_subdiv", 12))))
            pv = n_lyrs * (gs + 1) * (gs + 1)
            pf = n_lyrs * gs * gs
            return max(v, pv), max(e, pf * 2), max(f, pf)
        if op == "DECOMPOSE_IMAGE":
            res = max(128, min(2048, int(params.get("resolution", 512))))
            return max(v, min(res * res // 4, 250000)), e, f
    if kind == "rig_anim_studio_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"CAGE_CACHE_EXPORT", "PLAYBACK_CACHE_OP"}:
            fs, fe = int(params.get("frame_start") or 1), int(params.get("frame_end") or 24)
            return max(v, max(1, fe - fs + 1) * 512), e, f
        if op == "RIG_BLUEPRINT_BUILD":
            return max(v, 256), max(e, 256), f
    if kind == "gsplat_rig_ops":
        op = str(params.get("operation", "")).upper()
        if op == "MESH_TO_ANIMATED_SPLATS":
            ts = max(64, min(1_000_000, int(params.get("target_splats", 35000))))
            return max(v, ts), e, f
        if op == "OPTIMIZE_SPLATS":
            ts = max(64, min(1_000_000, int(params.get("target_splats") or 35000)))
            return max(v, min(ts, 500000)), e, f
        if op == "BAKE_4DGS_SEQUENCE":
            fs, fe = int(params.get("frame_start", 1)), int(params.get("frame_end", 24))
            step = max(1, int(params.get("frame_step", 1)))
            nf = max(1, (fe - fs) // step + 1)
            return max(v, min(nf * 2000, 500000)), e, f
    if kind == "cornea_eye_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"INSPECT", "DETECT"}:
            return (0, 0, 0)
        if op == "BUILD_PAIR":
            seg = max(16, min(96, int(params.get("segments", 48))))
            rings = max(12, seg // 2)
            pv = 2 * (seg * rings + 2)
            pf = 2 * seg * (rings + 1)
            return max(v, pv), max(e, pf * 2), max(f, pf)
        if op == "BAKE_FALLBACK":
            bs = max(128, min(4096, int(params.get("bake_size", 1024))))
            return max(v, min(bs * bs // 4, 250000)), e, f
    if kind == "twist_corrective_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"BUILD_TWIST", "ADOPT_TWIST", "SMOOTH_RAMP", "BUILD_CORRECTIVES", "BAKE"}:
            return max(v, 1000), max(e, 2000), max(f, 1000)
    if kind == "painterly_foliage_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"CREATE_TREE", "DRESS_PROXY", "BAKE_GAME_READY"}:
            mc = max(64, min(_pfol.MAX_CARDS_CEILING, int(params.get("max_cards") or 8000)))
            est_v = min(mc * _pfol.CARD_VERTICES, 500000)
            return max(v, est_v), max(e, est_v), max(f, mc * 4)
    if kind == "crowd_studio_ops":
        op = str(params.get("operation") or "INSPECT").upper()
        if op == "INSPECT":
            return v, e, f
        fm = str(params.get("formation") or "AUDIENCE").upper()
        cnt = max(1, min(10000, int(params.get("count") or 80)))
        if fm in {"AUDIENCE", "STADIUM", "MARCH"} and (params.get("rows") is not None or params.get("columns") is not None):
            eff_n = max(1, min(10000, int(params.get("rows") or 8) * int(params.get("columns") or 10)))
        else:
            eff_n = cnt
        est = eff_n
        if fm in {"RVO2_SIM", "MARCH"} or op == "SIMULATE_RVO":
            fs = int(params.get("frame_start") or 1)
            fe = max(fs + 1, int(params.get("frame_end") or 120))
            est += min(250000, eff_n * (fe - fs + 1))
        if op in {"CREATE_CROWD", "BAKE_ANIMATION_BANK"}:
            est += 48000
        return max(v, min(500000, est)), e, f
    if kind == "painterly_studio_ops":
        op = str(params.get("operation", "")).upper()
        if op in {"APPLY_LOOK", "PAINT_PASSES", "SET_FLOW", "REBIND"}:
            ms = max(100, min(60000, int(params.get("max_strokes", 18000))))
            return max(v, min(ms * 12, 600000)), e, f
    return v, e, f


def _nearest_scene_names(context, needle, *, obj_type=None):
    scene = getattr(context, "scene", None)
    pool = []
    if scene is not None:
        objs = scene.objects.values() if isinstance(scene.objects, dict) else scene.objects
        for o in objs:
            if obj_type is None or getattr(o, "type", None) == obj_type:
                pool.append(o.name)
    for k in (getattr(context, "objects", None) or {}):
        if k not in pool:
            pool.append(k)
    for k in (getattr(context, "aliases", None) or {}):
        if k not in pool:
            pool.append(k)
    if not needle:
        return pool[:5]
    return difflib.get_close_matches(str(needle), pool, n=5, cutoff=0.35) or pool[:5]


def _resolve_staged_ref(context, ref, label, *, expected_type=None, require_editable=True):
    if not ref:
        return None
    obj = None
    if hasattr(context, "resolve"):
        try:
            obj = context.resolve(ref)
        except Exception:
            obj = None
    if obj is None:
        objs = getattr(context, "objects", {}) or {}
        aliases = getattr(context, "aliases", {}) or {}
        key = ref.lstrip("$") if isinstance(ref, str) else ref
        scene = getattr(context, "scene", None)
        obj = objs.get(ref) or aliases.get(ref) or aliases.get(key) or (scene.objects.get(ref) if scene else None)
    if obj is None:
        near = _nearest_scene_names(context, ref, obj_type=expected_type)
        hint = f" Closest objects: {near}" if near else ""
        raise RefusalError(f"{label} reference {ref!r} not found in scene.{hint}", code="STALE_DEPENDENCY")
    if isinstance(obj, str):
        # Planned name registered in context.aliases by an earlier staged op in this program.
        return None
    if expected_type and getattr(obj, "type", None) != expected_type:
        raise RefusalError(
            f"{label} '{obj.name}' has type {getattr(obj, 'type', None)!r}, expected {expected_type!r}",
            code="VALIDATION",
        )
    if require_editable:
        if getattr(obj, "library", None) is not None:
            raise RefusalError(f"{label} '{obj.name}' is linked from a read-only library", code="READ_ONLY")
        if getattr(obj, "override_library", None) is not None and not getattr(obj, "is_editable", True):
            raise RefusalError(f"{label} '{obj.name}' is a non-editable library override", code="READ_ONLY")
        data = getattr(obj, "data", None)
        if data is not None and getattr(data, "library", None) is not None:
            raise RefusalError(f"{label} data '{data.name}' is linked from a read-only library", code="READ_ONLY")
    return obj


def _raise_if_failed(kind, operation, res, context=None):
    if isinstance(res, dict) and res.get("ok") is False:
        from .refusal_codes import CODES
        err = str(res.get("message") or res.get("error") or f"{kind} failed")
        raw_code = str(res.get("code") or "VALIDATION")
        code_map = {
            "MISSING_MESH": "STALE_DEPENDENCY",
            "MISSING_HEAD": "STALE_DEPENDENCY",
            "MISSING_BODY": "STALE_DEPENDENCY",
            "NOT_FOUND": "STALE_DEPENDENCY",
            "NOT_CONFIGURED": "VALIDATION",
            "NO_FEET_DETECTED": "VALIDATION",
            "UNSUPPORTED_OP": "UNSUPPORTED",
            "ACTION_LINKED": "UNSUPPORTED",
            "ACTION_SHARED": "VALIDATION",
            "ACTION_LAYERED": "VALIDATION",
            "LINKED_DATA": "READ_ONLY",
            "PATH_REFUSED": "READ_ONLY",
            "GRANT_REQUIRED": "DECLINED",
            "PACK_REQUIRED": "UNSUPPORTED",
            "OFFLINE": "UNSUPPORTED",
            "DETECTOR_MISSING": "UNSUPPORTED",
            "PACK_TOPOLOGY_MISMATCH": "CHECK_FAILED",
        }
        code = raw_code if raw_code in CODES else code_map.get(raw_code, "VALIDATION")
        if code == "VALIDATION" and "not found" in err.lower():
            code = "STALE_DEPENDENCY"
            prm = operation.get("parameters") or {}
            if kind == "blend_compact_ops" and prm.get("source_path"):
                from pathlib import Path as _Path
                try:
                    sp = _Path(str(prm["source_path"]))
                    if sp.parent.is_dir():
                        sibs = [f.name for f in sorted(sp.parent.iterdir()) if f.suffix.lower() in (".blend", ".angelo")]
                        near_files = difflib.get_close_matches(sp.name, sibs, n=5, cutoff=0.35) or sibs[:5]
                        if near_files and "Closest" not in err and "nearest_matches" not in err:
                            err = f"{err} (nearest_files={near_files})"
                except OSError:
                    pass
            else:
                ref_keys = V400_REF_SPECS.get(operation.get("kind"), (_ALL_V400_SCALAR_REF_KEYS, (), ()))[0] or _ALL_V400_SCALAR_REF_KEYS
                needle = next((prm.get(k) for k in ref_keys if prm.get(k)), None)
                near = _nearest_scene_names(context, needle)
                if near and "Closest" not in err:
                    err = f"{err} (nearest_matches={near})"
        elif code == "VALIDATION" and ("read-only" in err.lower() or "escapes" in err.lower() or "denied" in err.lower()):
            code = "READ_ONLY"
        details = {}
        if raw_code and raw_code != code:
            details["raw_code"] = raw_code
        for key in ("field", "recovery", "suggested_call", "retryable"):
            val = res.get(key)
            if val is not None:
                details[key] = val
        extra_data = res.get("data") or res.get("details")
        if isinstance(extra_data, dict):
            for key in ("grant_request", "pack", "suggested_call", "recovery"):
                if key in extra_data and key not in details:
                    details[key] = extra_data[key]
        raise RefusalError(err, code=code, details=details or None)
    return res


def dispatch_v400_live(context, operation):
    """Execute a v4.0.0 action directly on ``context`` (used by UI cards and post-commit live hooks)."""
    kind = operation["kind"]
    if kind == "sim_cache_manage":
        from .studios.sim_cache.ops import apply_sim_cache_manage
        return apply_sim_cache_manage(context, operation)
    if kind == "fluid_whitewater_sim":
        from .studios.sim_cache.ops import apply_fluid_whitewater_sim
        return apply_fluid_whitewater_sim(context, operation)
    if kind == "fluid_vdb_sequence":
        from .studios.sim_cache.ops import apply_fluid_vdb_sequence
        return apply_fluid_vdb_sequence(context, operation)
    if kind == "gnm_head_studio":
        from .studios.gnm_head.ops import apply_gnm_head_studio
        return apply_gnm_head_studio(context, operation)
    if kind == "char_foot_contact":
        from .studios.foot_contact.ops import apply_char_foot_contact
        return apply_char_foot_contact(context, operation)
    if kind == "hair_dynamics_sim":
        from .studios.hair_dynamics.ops import apply_hair_dynamics_sim
        return apply_hair_dynamics_sim(context, operation)
    if kind == "dcc_parity_tools":
        from .studios.dcc_parity.ops import apply_dcc_parity_tools
        return apply_dcc_parity_tools(context, operation)
    if kind == "pose_library_ops":
        from .studios.pose_library.ops import apply_pose_library_ops
        return apply_pose_library_ops(context, operation)
    if kind == "vat_livelink_ops":
        from .studios.vat_livelink.ops import apply_vat_livelink_ops
        return apply_vat_livelink_ops(context, operation)
    if kind == "arch_interior_suite":
        from .studios.arch_interior.ops import apply_arch_interior_suite
        return apply_arch_interior_suite(context, operation)
    if kind == "print_prep_ops":
        from .studios.print_prep.ops import apply_print_prep_ops
        return apply_print_prep_ops(context, operation)
    if kind == "treegen_studio":
        from .studios.treegen.ops import apply_treegen_studio
        return apply_treegen_studio(context, operation)
    if kind == "camera_studio_ops":
        from .studios.camera_studio.ops import apply_camera_studio_ops
        return apply_camera_studio_ops(context, operation)
    if kind == "render_queue_ops":
        from .studios.render_queue.ops import apply_render_queue_ops
        return apply_render_queue_ops(context, operation)
    if kind == "game_ready_pipeline":
        from .studios.game_ready.ops import apply_game_ready_pipeline
        return apply_game_ready_pipeline(context, operation)
    if kind == "avatar_optimize_ops":
        from .studios.avatar_opt.ops import apply_avatar_optimize_ops
        return apply_avatar_optimize_ops(context, operation)
    if kind == "audio_spectrum_ops":
        from .studios.audio_spectrum.ops import apply_audio_spectrum_ops
        return apply_audio_spectrum_ops(context, operation)
    if kind == "motion_path_ops":
        from .studios.motion_paths.ops import apply_motion_path_ops
        return apply_motion_path_ops(context, operation)
    if kind == "product_viz_ops":
        from .studios.product_viz.ops import apply_product_viz_ops
        return apply_product_viz_ops(context, operation)
    if kind == "material_manager_ops":
        from .studios.material_manager.ops import apply_material_manager_ops
        return apply_material_manager_ops(context, operation)
    if kind == "photo_peel_ops":
        from .studios.photo_peel.ops import apply_photo_peel_ops
        return apply_photo_peel_ops(context, operation)
    if kind == "mocap_studio_ops":
        from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops
        return apply_mocap_studio_ops(context, operation)
    if kind == "vfx_matchmove_ops":
        from .studios.vfx_matchmove.ops import apply_vfx_matchmove_ops
        return apply_vfx_matchmove_ops(context, operation)
    if kind == "bake_skew_cage_ops":
        from .studios.bake_skew_cage.ops import apply_bake_skew_cage_ops
        return apply_bake_skew_cage_ops(context, operation)
    if kind == "cad_sketcher_ops":
        from .studios.cad_sketcher.ops import apply_cad_sketcher_ops
        return apply_cad_sketcher_ops(context, operation)
    if kind == "vehicle_mech_rig_ops":
        from .studios.vehicle_mech_rig.ops import apply_vehicle_mech_rig_ops
        return apply_vehicle_mech_rig_ops(context, operation)
    if kind == "vram_relink_ops":
        from .studios.vram_relink.ops import apply_vram_relink_ops
        return apply_vram_relink_ops(context, operation)
    if kind == "botanical_growth_ops":
        from .studios.botanical_growth.ops import apply_botanical_growth_ops
        return apply_botanical_growth_ops(context, operation)
    if kind == "roads_facades_ops":
        from .studios.roads_facades.ops import apply_roads_facades_ops
        return apply_roads_facades_ops(context, operation)
    if kind == "storyboard_previs_ops":
        from .studios.storyboard_previs.ops import apply_storyboard_previs_ops
        return apply_storyboard_previs_ops(context, operation)
    if kind == "lidar_scan_ops":
        from .studios.lidar_scan.ops import apply_lidar_scan_ops
        return apply_lidar_scan_ops(context, operation)
    if kind == "lookdev_turntable_ops":
        from .studios.lookdev_turntable.ops import apply_lookdev_turntable_ops
        return apply_lookdev_turntable_ops(context, operation)
    if kind == "shader_translate_ops":
        from .studios.shader_translate.ops import apply_shader_translate_ops
        return apply_shader_translate_ops(context, operation)
    if kind == "gsplat_studio_ops":
        from .studios.gsplat_studio.ops import apply_gsplat_studio_ops
        return apply_gsplat_studio_ops(context, operation)
    if kind == "puppet_25d_ops":
        from .studios.puppet_25d.ops import apply_puppet_25d_ops
        return apply_puppet_25d_ops(context, operation)
    if kind == "rig_anim_studio_ops":
        from .studios.rig_anim_studio.ops import apply_rig_anim_studio_ops
        return apply_rig_anim_studio_ops(context, operation)
    if kind == "gsplat_rig_ops":
        from .studios.gsplat_rig.ops import apply_gsplat_rig_ops
        return apply_gsplat_rig_ops(context, operation)
    if kind == "weathering_ops":
        from .studios.weathering.ops import apply_weathering_ops
        return apply_weathering_ops(context, operation)
    if kind == "motion_ref_deck_ops":
        from .studios.motion_ref_deck.ops import apply_motion_ref_deck_ops
        return apply_motion_ref_deck_ops(context, operation)
    if kind == "cornea_eye_ops":
        from .studios.cornea_eye.ops import apply_cornea_eye_ops
        return apply_cornea_eye_ops(context, operation)
    if kind == "twist_corrective_ops":
        from .studios.twist_corrective.ops import apply_twist_corrective_ops
        return apply_twist_corrective_ops(context, operation)
    if kind == "painterly_foliage_ops":
        from .studios.painterly_foliage.ops import apply_painterly_foliage_ops
        return apply_painterly_foliage_ops(context, operation)
    if kind == "body_jiggle_ops":
        from .studios.body_jiggle.ops import apply_body_jiggle_ops
        return apply_body_jiggle_ops(context, operation)
    if kind == "blend_compact_ops":
        from .studios.blend_compact.ops import apply_blend_compact_ops
        return apply_blend_compact_ops(context, operation)
    if kind == "cad_bim_remodel_ops":
        from .studios.cad_bim_remodel.ops import apply_cad_bim_remodel_ops
        return apply_cad_bim_remodel_ops(context, operation)
    if kind == "subd_cage_ops":
        from .studios.subd_cage.ops import apply_subd_cage_ops
        return apply_subd_cage_ops(context, operation)
    if kind == "vfx_shot_ops":
        from .studios.vfx_shot.ops import apply_vfx_shot_ops
        return apply_vfx_shot_ops(context, operation)
    if kind == "crowd_studio_ops":
        from .studios.crowd_studio.ops import apply_crowd_studio_ops
        return apply_crowd_studio_ops(context, operation)
    if kind == "painterly_studio_ops":
        from .studios.painterly.ops import apply_painterly_studio_ops
        return apply_painterly_studio_ops(context, operation)
    if kind in _v410.V410_SCHEMAS:
        return _v410.dispatch_v410_live(context, operation)
    return None


def _validate_and_queue_staged(context, operation):
    """Fail-closed validation during PREVIEW / staged APPLY; zero disk writes, zero subprocesses, zero scene edits."""
    kind = operation["kind"]
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "").upper()
    queued = context.extras.setdefault("v400_live_ops", [])
    prior_created = {nm for item in queued for nm in item.get("will_create", ())}
    planned_aliases = context.extras.setdefault("v400_planned_aliases", {})
    for ak, av in (*((getattr(context, "aliases", None) or {}).items()), *planned_aliases.items()):
        if isinstance(av, str) and av in prior_created:
            prior_created.add(ak)
            prior_created.add(f"${ak.lstrip('$')}")
    will_create = []
    ext_effects = []

    if kind == "sim_cache_manage":
        if p.get("cache_dir"):
            require_write_path(p["cache_dir"]) if op in {"CLEAR", "RELOCATE", "QUEUE_BAKE"} else require_read_path(p["cache_dir"])
        if op == "RELOCATE":
            if not p.get("target_dir"):
                raise RefusalError("sim_cache_manage RELOCATE requires target_dir", code="VALIDATION")
            require_write_path(p["target_dir"])
    elif kind == "gnm_head_studio":
        if p.get("pack_path"):
            require_read_path(p["pack_path"], forbid_symlinks=True)
        hname = str(p.get("head_name") or "Angelo_GNM_Head")
        bname = str(p.get("body_object") or p.get("head_name") or "Angelo_GNM_Body")
        if bname == "Angelo_GNM_Head":
            bname = "Angelo_GNM_Body"
        if op == "GENERATE_BODY":
            will_create.append(bname)
        elif op == "UPDATE_BODY":
            if bname not in prior_created:
                _resolve_staged_ref(context, bname, "body_object", expected_type="MESH")
        elif op in {"GENERATE_HEAD", "PHOTO_TO_HEAD"}:
            will_create.append(hname)
            if p.get("photo_path"):
                require_read_path(p["photo_path"], forbid_symlinks=True)
            for fp_extra in (p.get("photo_paths") or ()):
                if str(fp_extra or "").strip():
                    require_read_path(fp_extra, forbid_symlinks=True)
            if op == "PHOTO_TO_HEAD":
                lms = p.get("landmarks_2d") or []
                has_p = bool(str(p.get("photo_path") or "").strip()) or bool([s for s in (p.get("photo_paths") or ()) if str(s or "").strip()])
                if lms and len(lms) < 6:
                    raise RefusalError("PHOTO_TO_HEAD requires at least 6 2D landmarks", code="VALIDATION")
                if not has_p and len(lms) < 6:
                    raise RefusalError("PHOTO_TO_HEAD requires photo_path, photo_paths, or at least 6 landmarks_2d", code="VALIDATION")
        elif op in _GNM_EXISTING_HEAD_OPS:
            raw_bn = str(p.get("body_object") or "").strip()
            use_body_ref = (
                op in {"SET_EXPRESSION", "BRIDGE_OPENXR_ARKIT", "VIDEO_FACE_CAPTURE", "STABILIZE_FACE", "INSPECT_HEAD"}
                and bool(raw_bn)
                and hname == "Angelo_GNM_Head"
            )
            target_ref = raw_bn if use_body_ref else hname
            target_field = "body_object" if use_body_ref else "head_name"
            if target_ref not in prior_created:
                _resolve_staged_ref(context, target_ref, target_field, expected_type="MESH")
            if op in {"STABILIZE_FACE", "VIDEO_FACE_CAPTURE"}:
                fs_v = p.get("frame_start")
                fe_v = p.get("frame_end")
                if fs_v is not None and fe_v is not None and int(fe_v) < int(fs_v):
                    raise RefusalError(f"frame_end ({fe_v}) must be >= frame_start ({fs_v})", code="VALIDATION")
            if op == "BAKE_SKIN_PBR":
                if p.get("photo_path"):
                    require_read_path(p["photo_path"], forbid_symlinks=True)
                for fp_extra in (p.get("photo_paths") or ()):
                    if str(fp_extra or "").strip():
                        require_read_path(fp_extra, forbid_symlinks=True)
                has_p = bool(str(p.get("photo_path") or "").strip()) or bool([s for s in (p.get("photo_paths") or ()) if str(s or "").strip()])
                if not has_p:
                    raise RefusalError("BAKE_SKIN_PBR requires photo_path or photo_paths", code="VALIDATION")
            if op == "EDIT_SLIDERS_MM":
                from .studios.gnm_head.sliders_spec import validate_keep_sliders, validate_sliders_mm
                try:
                    if p.get("sliders_mm") is not None:
                        validate_sliders_mm(p.get("sliders_mm"))
                    if p.get("keep_sliders"):
                        validate_keep_sliders(p.get("keep_sliders"))
                except ValueError as exc:
                    raise RefusalError(str(exc), code="VALIDATION") from exc
            if op == "GROOM_FACIAL_HAIR" and not bool(p.get("remove_facial_hair", False)) and str(p.get("facial_hair_preset") or "BROWS_LASHES").upper() != "NONE":
                will_create.append(f"{hname}_FacialHair")
            if op == "STITCH_NECK_SEAM":
                if not p.get("body_object"):
                    raise RefusalError("STITCH_NECK_SEAM requires body_object", code="VALIDATION")
                if p["body_object"] not in prior_created:
                    _resolve_staged_ref(context, p["body_object"], "body_object", expected_type="MESH")
            if op == "VIDEO_FACE_CAPTURE":
                if p.get("video_path"):
                    require_read_path(p["video_path"], forbid_symlinks=True)
                if p.get("params_npz_path"):
                    require_read_path(p["params_npz_path"], forbid_symlinks=True)
                if not (p.get("frames_weights") or p.get("demo_preview") or p.get("video_path") or p.get("params_npz_path")):
                    raise RefusalError(
                        "VIDEO_FACE_CAPTURE requires frames_weights, video_path, params_npz_path, or demo_preview=True",
                        code="VALIDATION",
                    )
    elif kind == "char_foot_contact":
        from .studios.foot_contact.ops import validate_staged_foot_contact
        validate_staged_foot_contact(context, p, op, queued, prior_created, _resolve_staged_ref)
    elif kind == "hair_dynamics_sim":
        _hdyn.validate_staged_hair_dynamics(context, p, op, queued, prior_created, _resolve_staged_ref)
    elif kind == "dcc_parity_tools":
        if op in {"SOFT_SELECTION_HEATMAP", "APPLY_MODIFIERS_KEEP_SHAPE_KEYS", "SURFACE_INSPECTION", "CUTTER_ADD", "CUTTER_APPLY"}:
            if p.get("target_object") and p["target_object"] not in prior_created:
                _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH")
        if op == "CUTTER_ADD":
            if not p.get("cutter"):
                raise RefusalError("CUTTER_ADD requires cutter", code="VALIDATION")
            if p["cutter"] not in prior_created:
                _resolve_staged_ref(context, p["cutter"], "cutter", expected_type="MESH")
        if op == "CUTTER_SET" and p.get("cutter") and p["cutter"] not in prior_created:
            _resolve_staged_ref(context, p["cutter"], "cutter")
        if op == "MOVE_BY_BASEPOINT":
            if not p.get("source_point") or not p.get("target_point"):
                raise RefusalError("MOVE_BY_BASEPOINT requires source_point and target_point", code="VALIDATION")
            for nm in (p.get("target_objects") or ([p["target_object"]] if p.get("target_object") else [])):
                if nm not in prior_created:
                    _resolve_staged_ref(context, nm, "target_object")
        if op == "MODIFIER_MOVE" and p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
    elif kind == "pose_library_ops":
        if p.get("library_dir"):
            if op in {"SAVE_POSE", "SAVE_CLIP", "DELETE"}:
                require_write_path(p["library_dir"])
            else:
                require_read_path(p["library_dir"])
        if op in {"SAVE_POSE", "SAVE_CLIP", "APPLY_BLEND", "COM_HUD", "SECONDARY_OVERLAP"} and p.get("armature"):
            _resolve_staged_ref(context, p["armature"], "armature", expected_type="ARMATURE",
                                require_editable=(op in {"APPLY_BLEND", "SECONDARY_OVERLAP"}))
    elif kind == "vat_livelink_ops":
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        if p.get("target_object"):
            _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH",
                                require_editable=(op == "AI_MESH_CLEANUP"))
    elif kind == "arch_interior_suite":
        if p.get("dxf_path"):
            require_read_path(p["dxf_path"], forbid_symlinks=True)
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        if op in {"ONE_CLICK_INTERIOR_SHOT", "CUTAWAY_RESTORE"}:
            for w in p.get("cutaway_walls") or ():
                if w not in prior_created:
                    _resolve_staged_ref(context, w, "cutaway_walls", expected_type="MESH")
        if op in {"FLOOR_PLAN_TO_BIM", "FLOOR_GENERATOR", "MOLDING_MILLWORK"}:
            will_create.append(str(p.get("room_name") or "LivingRoom"))
    elif kind == "print_prep_ops":
        if p.get("output_path"):
            require_write_path(p["output_path"])
        if op in {"OVERHANG_HEATMAP", "HEATMAP_CLEAR", "HOLLOW_AND_DRAIN", "KEYED_CUT_SPLIT", "EXPORT_MULTIFILAMENT_3MF"}:
            if p.get("target_object") and p["target_object"] not in prior_created:
                _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH",
                                    require_editable=(op != "EXPORT_MULTIFILAMENT_3MF"))
        elif op in {"THREADED_BOLT", "THREADED_NUT", "INSERT_POCKET", "SNAP_FIT", "LIVING_HINGE", "GRIDFINITY_BIN", "GRIDFINITY_BASEPLATE"}:
            will_create.append(str(p.get("name") or f"Angelo_{op}"))
            if op == "INSERT_POCKET" and p.get("apply_boolean_to_target") and p.get("target_object"):
                if p["target_object"] not in prior_created:
                    _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH")
    elif kind == "treegen_studio":
        if op in {"GROW_PLANT", "EDIT_PLANT"} and p.get("species"):
            from .studios.treegen import native as _tg_nat
            if _tg_nat.load_native_library() is not None:
                entry, sugg = _tg_nat.resolve_species_name(p["species"])
                if entry is None:
                    hint = f" Closest matches: {sugg}" if sugg else ""
                    raise RefusalError(f"Unknown TreeGen species '{p['species']}'.{hint}", code="NOT_FOUND")
        if op == "IMPORT_TREEGEN":
            if not p.get("recipe_path"):
                raise RefusalError("treegen_studio IMPORT_TREEGEN requires recipe_path", code="VALIDATION")
            require_read_path(p["recipe_path"], forbid_symlinks=True)
            will_create.append(str(p.get("object_name") or p.get("species") or "Plant"))
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = will_create[-1]
        elif op in {"GROW_PLANT", "GROW_GROUND", "GENERATE_WATER"}:
            will_create.append(str(p.get("object_name") or p.get("species") or "Plant"))
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = will_create[-1]
        elif op in {"EDIT_PLANT", "BAKE_LODS"}:
            tname = p.get("target_object")
            if tname and tname not in prior_created:
                _resolve_staged_ref(context, tname, "target_object", expected_type="MESH",
                                    require_editable=(op == "EDIT_PLANT"))
        if p.get("surface_object") and p["surface_object"] not in prior_created:
            _resolve_staged_ref(context, p["surface_object"], "surface_object", expected_type="MESH", require_editable=False)
        if p.get("system_object") and p["system_object"] not in prior_created:
            _resolve_staged_ref(context, p["system_object"], "system_object", expected_type="MESH", require_editable=True)
    elif kind == "camera_studio_ops":
        if p.get("image_path"):
            require_read_path(p["image_path"], forbid_symlinks=True)
        if op == "MATCH_APPLY":
            if p.get("camera_object") and p["camera_object"] not in prior_created:
                _resolve_staged_ref(context, p["camera_object"], "camera_object", expected_type="CAMERA")
            else:
                will_create.append(str(p.get("camera_name") or "Angelo_Matched_Camera"))
            if bool(p.get("create_floor", True)):
                will_create.append("Angelo_Matched_Floor")
        elif op == "RELIGHT_APPLY":
            if p.get("camera_object") and p["camera_object"] not in prior_created:
                _resolve_staged_ref(context, p["camera_object"], "camera_object", expected_type="CAMERA", require_editable=False)
        elif op in {"SET_EXPOSURE", "LEVEL_VERTICALS", "RIG_ADD", "RIG_BAKE", "RIG_REMOVE"}:
            if p.get("camera_object") and p["camera_object"] not in prior_created:
                _resolve_staged_ref(context, p["camera_object"], "camera_object", expected_type="CAMERA")
            if op in {"RIG_ADD", "RIG_BAKE"}:
                if p.get("target_object") and p["target_object"] not in prior_created:
                    _resolve_staged_ref(context, p["target_object"], "target_object", require_editable=False)
                for nm in p.get("target_objects") or ():
                    if nm not in prior_created:
                        _resolve_staged_ref(context, nm, "target_objects", require_editable=False)
    elif kind == "render_queue_ops":
        if p.get("queue_dir"):
            require_write_path(p["queue_dir"])
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        jobs = p.get("jobs") or ()
        if len(jobs) > 256:
            raise RefusalError("render_queue_ops exceeds MAX_QUEUE_JOBS (256)", code="VALIDATION")
        for jb in jobs:
            if jb.get("blend_path"):
                bp = require_read_path(jb["blend_path"], forbid_symlinks=True)
                if not str(bp).lower().endswith(".blend"):
                    raise RefusalError(f"render_queue_ops job blend_path must be a .blend file: {jb['blend_path']!r}", code="VALIDATION")
            if jb.get("output_dir"):
                require_write_path(jb["output_dir"])
        if op in {"ENQUEUE", "START", "PAUSE", "RESUME", "CANCEL", "REORDER", "CLEAR_DONE", "REVIEW_SHEET"}:
            ext_effects.append(f"render_queue:{op}")
    elif kind == "game_ready_pipeline":
        out_dir = p.get("output_dir") or "Exports/GameReady"
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        if op in {"RUN", "PACK_CHANNELS"}:
            ext_effects.append(f"write_dir:{out_dir}")
        for fk in ("ao_path", "roughness_path", "metallic_path", "normal_path"):
            if p.get(fk):
                require_read_path(p[fk], forbid_symlinks=True)
        src_ref = p.get("source") or p.get("target_object")
        if src_ref and src_ref not in prior_created:
            src_obj = _resolve_staged_ref(context, src_ref, "source", expected_type="MESH")
            resolved_src = src_obj.name if src_obj is not None else src_ref
            if op == "RUN":
                will_create.append(f"{resolved_src}_GameReady")
        elif src_ref and op == "RUN":
            will_create.append(f"{src_ref}_GameReady")
    elif kind == "avatar_optimize_ops":
        out_dir = p.get("output_dir") or "Exports/AvatarAtlas"
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        if op == "BUILD_ATLAS":
            ext_effects.append(f"write_dir:{out_dir}")
        resolved_body = p.get("body")
        if p.get("body") and p["body"] not in prior_created:
            body_obj = _resolve_staged_ref(context, p["body"], "body", expected_type="MESH")
            if body_obj is not None:
                resolved_body = body_obj.name
        if op == "BUILD_EXPORT_COPY" and resolved_body:
            will_create.append(str(p.get("export_copy_name") or f"{resolved_body}_BakedExport"))
        for g in p.get("garments") or ():
            if g not in prior_created:
                _resolve_staged_ref(context, g, "garments", expected_type="MESH", require_editable=False)
        for nm in p.get("target_objects") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "target_objects", expected_type="MESH")
    elif kind == "audio_spectrum_ops":
        if p.get("audio_path"):
            resolved_a = require_read_path(p["audio_path"], forbid_symlinks=True)
            if resolved_a.is_file():
                from .studios.audio_spectrum.decode import detect_audio_format_magic
                try:
                    detect_audio_format_magic(resolved_a)
                except ValueError as err:
                    raise RefusalError(str(err), code="VALIDATION") from err
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
        for t in p.get("targets") or ():
            onm = t.get("object_name") if isinstance(t, dict) else None
            if onm and onm not in prior_created:
                _resolve_staged_ref(context, onm, "targets")
    elif kind == "motion_path_ops":
        if p.get("target") and p["target"] not in prior_created:
            _resolve_staged_ref(context, p["target"], "target")
        elif m_args.get("target") and str(m_args["target"]) not in prior_created:
            _resolve_staged_ref(context, str(m_args["target"]), "args.target")
        if op == "CLEAN":
            cl_mode = str(m_args.get("mode") or "FIX").upper()
            if m_args.get("face_mesh") and str(m_args["face_mesh"]) not in prior_created:
                _resolve_staged_ref(
                    context,
                    str(m_args["face_mesh"]),
                    "args.face_mesh",
                    expected_type="MESH",
                    require_editable=(cl_mode != "CHECK"),
                )
            fs_c = m_args.get("frame_start")
            fe_c = m_args.get("frame_end")
            if fs_c is not None and fe_c is not None and int(fe_c) < int(fs_c):
                raise RefusalError(f"frame_end ({fe_c}) must be >= frame_start ({fs_c})", code="VALIDATION")
    elif kind == "product_viz_ops":
        if p.get("artwork_path"):
            require_read_path(p["artwork_path"], forbid_symlinks=True)
        if op == "CREATE_DIELINE":
            tmpl = str(p.get("template") or "FEFCO_0201_RSC").upper()
            nm = str(p.get("name") or f"Angelo_{tmpl}")
            if tmpl in {"STAND_UP_POUCH", "BOTTLE_LATHE"}:
                will_create.append(nm)
            else:
                will_create.extend([nm, f"{nm}_CreaseRig"])
        elif p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
        for nm in p.get("target_objects") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "target_objects")
    elif kind == "photo_peel_ops":
        ws = str(p.get("workspace_root") or "").strip()
        if p.get("filepath"):
            fp_check = str(p["filepath"])
            if ws:
                from .v330_domain_nodes_scene_spec import validate_workspace_path
                try:
                    fp_check = validate_workspace_path(fp_check, ws)
                except ValueError as err:
                    raise RefusalError(str(err), code="READ_ONLY") from err
            require_read_path(fp_check, forbid_symlinks=True)
        if p.get("output_dir"):
            od_check = str(p["output_dir"])
            if ws:
                from .v330_domain_nodes_scene_spec import validate_workspace_path
                try:
                    od_check = validate_workspace_path(od_check, ws)
                except ValueError as err:
                    raise RefusalError(str(err), code="READ_ONLY") from err
            require_write_path(od_check, forbid_symlinks=True)
            if op == "BUILD_ATLAS":
                ext_effects.append(f"write_dir:{od_check}")
        needs_mesh = (
            op == "PAINT_SURFACE"
            or (op == "BUILD_ATLAS" and bool(p.get("bake_to_mesh", False)))
            or (op == "EXTRACT_SWATCH" and bool(p.get("target_object")) and (
                p.get("surface_id") is not None or p.get("face_index") is not None or bool(p.get("face_indices"))
            ))
        )
        if needs_mesh and p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH")
        elif op == "AI_CLEAN_SWATCH":
            from .studios.photo_peel.ai_enhance import prepare_ai_clean_plan
            plan = prepare_ai_clean_plan(
                str(p.get("swatch_name") or ""),
                connection_id=str(p.get("connection_id") or ""),
                model_id=str(p.get("model_id") or ""),
                confirm_billing=False,
            )
            if not plan.get("ok"):
                raise RefusalError(plan.get("message") or "Image generation provider not configured", code="VALIDATION")
            ext_effects.append("media_studio_image_gen")
    elif kind == "vfx_matchmove_ops":
        if p.get("footage_path"):
            require_read_path(p["footage_path"], forbid_symlinks=True)
        if op == "SOLVE":
            will_create.append(str(p.get("camera_name") or "Angelo_Matchmove_Cam"))
        elif op == "ORIENT":
            will_create.append("Angelo_Matchmove_World")
        elif op == "BUILD_COMP_RIG" and bool(p.get("shadow_catcher", True)):
            will_create.append("Angelo_VFX_ShadowCatcher")
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
    elif kind == "bake_skew_cage_ops":
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH")
        for hn in p.get("high_objects") or ():
            if hn not in prior_created:
                _resolve_staged_ref(context, hn, "high_objects", expected_type="MESH", require_editable=False)
    elif kind == "cad_sketcher_ops":
        if p.get("output_path"):
            require_write_path(p["output_path"])
            ext_effects.append(f"write_file:{p['output_path']}")
        if p.get("cutter_object") and p["cutter_object"] not in prior_created:
            _resolve_staged_ref(context, p["cutter_object"], "cutter_object", expected_type="MESH", require_editable=False)
        if op in {"SKETCH_EDIT", "FEATURE", "REBUILD"}:
            will_create.append(str(p.get("target_object") or p.get("part_name") or "Angelo_CAD_Part"))
        elif op == "EXPORT" and p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH", require_editable=False)
    elif kind == "vehicle_mech_rig_ops":
        for rk in ("path_object", "ground_object", "source_object", "driven_object"):
            if p.get(rk) and p[rk] not in prior_created:
                _resolve_staged_ref(context, p[rk], rk, require_editable=(rk == "driven_object"))
        for pn in p.get("part_objects") or ():
            if pn not in prior_created:
                _resolve_staged_ref(context, pn, "part_objects", expected_type="MESH", require_editable=False)
        if op in {"AUTO_RIG", "ASSIGN_ROLES"}:
            will_create.append(str(p.get("rig_name") or "Angelo_Vehicle_Rig"))
    elif kind == "vram_relink_ops":
        for r in p.get("search_roots") or ():
            require_read_path(r)
        if p.get("manifest_path"):
            require_read_path(p["manifest_path"], forbid_symlinks=True)
        if p.get("cache_dir"):
            require_write_path(p["cache_dir"])
            if op in {"FIT_BUDGET", "STABILIZE_SCENE"} and not bool(p.get("dry_run", True)):
                ext_effects.append(f"write_dir:{p['cache_dir']}")
        if p.get("bundle_dir"):
            require_write_path(p["bundle_dir"])
            if op == "COLLECT_PROJECT" and not bool(p.get("dry_run", True)):
                ext_effects.append(f"write_dir:{p['bundle_dir']}")
    elif kind == "botanical_growth_ops":
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
            if op == "BAKE_WIND":
                ext_effects.append(f"write_dir:{p['output_dir']}")
        if p.get("host_object") and p["host_object"] not in prior_created:
            _resolve_staged_ref(context, p["host_object"], "host_object", expected_type="MESH", require_editable=False)
        if op == "GROW":
            will_create.append(str(p.get("target_object") or p.get("growth_name") or "Angelo_Botanical_Vine"))
        elif p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH")
    elif kind == "roads_facades_ops":
        if p.get("terrain_object") and p["terrain_object"] not in prior_created:
            _resolve_staged_ref(context, p["terrain_object"], "terrain_object", expected_type="MESH")
        if op in {"BUILD_ROADS", "EDIT_NODE", "REBUILD"}:
            will_create.append(str(p.get("target_object") or p.get("network_name") or "Angelo_Road_Network"))
        elif op == "BIND_FACADE":
            will_create.append(str(p.get("facade_name") or "Angelo_Facade"))
    elif kind == "storyboard_previs_ops":
        if p.get("output_path"):
            require_write_path(p["output_path"])
            if op == "PLAYBLAST":
                ext_effects.append(f"write_file:{p['output_path']}")
        if op == "ATTACH_STROKES":
            if p.get("gp_object") and p["gp_object"] not in prior_created:
                _resolve_staged_ref(context, p["gp_object"], "gp_object")
            if p.get("armature") and p["armature"] not in prior_created:
                _resolve_staged_ref(context, p["armature"], "armature", expected_type="ARMATURE", require_editable=False)
    elif kind == "lidar_scan_ops":
        if p.get("filepath"):
            require_read_path(p["filepath"], forbid_symlinks=True)
        if op == "IMPORT":
            will_create.append(str(p.get("target_object") or p.get("cloud_name") or "Angelo_LiDAR_Scan"))
        elif p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
    elif kind == "lookdev_turntable_ops":
        if op == "BUILD_TURNTABLE":
            will_create.append("Angelo_Turntable_Pivot")
            for nm in p.get("target_objects") or ([p["target_object"]] if p.get("target_object") else []):
                if nm not in prior_created:
                    _resolve_staged_ref(context, nm, "target_object")
        elif op == "ADD_LOOKDEV_KIT":
            will_create.extend(["Angelo_Macbeth_24", "Angelo_Lookdev_Grey18", "Angelo_Lookdev_Chrome"])
    elif kind == "shader_translate_ops":
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
            if op in {"BAKE_FALLBACKS", "EXPORT_BUNDLE"}:
                ext_effects.append(f"write_dir:{p['output_dir']}")
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", require_editable=False)
    elif kind == "gsplat_studio_ops":
        if op == "BUILD_SHADOW_CATCHER":
            will_create.append(str(p.get("catcher_name") or "Angelo_3DGS_ShadowCatcher"))
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object")
    elif kind == "vfx_shot_ops":
        for rk in ("plate_path", "lut_path", "hdri_path", "timeline_path"):
            if p.get(rk):
                require_read_path(p[rk], forbid_symlinks=True)
        for lp in (p.get("clean_plate_paths") or ()):
            if lp:
                require_read_path(lp, forbid_symlinks=True)
        for lp in (p.get("projection_images") or ()):
            if lp:
                require_read_path(lp, forbid_symlinks=True)
        for lp in (p.get("hdri_paths") or ()):
            if lp:
                require_read_path(lp, forbid_symlinks=True)
        if p.get("output_dir"):
            require_write_path(p["output_dir"])
        if p.get("output_path"):
            require_write_path(p["output_path"], forbid_symlinks=True)
        if p.get("camera_object") and p["camera_object"] not in prior_created:
            _resolve_staged_ref(context, p["camera_object"], "camera_object", expected_type="CAMERA", require_editable=(op in {"SET_OVERSCAN", "CLEAR_OVERSCAN", "INGEST_PLATE"}))
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(context, p["target_object"], "target_object", require_editable=(op not in {"EXPORT_VFX_CAMERA"}))
        if p.get("gsplat_object") and p["gsplat_object"] not in prior_created:
            _resolve_staged_ref(context, p["gsplat_object"], "gsplat_object", require_editable=False)
        for nm in p.get("target_objects") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "target_objects", require_editable=False)
        for nm in p.get("shadow_catchers") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "shadow_catchers", expected_type="MESH")
        for lk in p.get("light_links") or ():
            if isinstance(lk, dict) and lk.get("light") and lk["light"] not in prior_created:
                _resolve_staged_ref(context, lk["light"], "light_links.light", expected_type="LIGHT", require_editable=True)
        if op == "SPAWN_LOOKDEV_RIG":
            will_create.extend(["VFX_GreyBall_18pct", "VFX_ChromeBall_Mirror", "VFX_ChromeBall_Real", "VFX_Macbeth_ColorChecker24"])
        elif op == "BUILD_LOOKDEV_WEDGE":
            tname = str(p.get("target_object") or "")
            if tname:
                will_create.append(f"Angelo_LookDev_Pivot_{tname}")
        elif op == "SETUP_GSPLAT_SET_EXT":
            gname = str(p.get("gsplat_object") or p.get("target_object") or "")
            if gname:
                will_create.append(f"Angelo_3DGS_ShadowProxy_{gname}")
        elif op == "UNCLIP_HDRI":
            will_create.append("Angelo_VFX_Extracted_Sun")
            ext_effects.append("write_dir:Exports/VFX/HDRI")
        elif op in {"GENERATE_STMAPS", "EXPORT_VFX_CAMERA", "EXPORT_COMP_SCRIPT", "EXTRACT_CLEAN_PLATE", "EXPORT_DAILIES", "BAKE_PROJECTION"}:
            ext_effects.append(f"vfx_export:{op}")
    elif kind == "mocap_studio_ops":
        m_args = p.get("args") or {}
        if m_args.get("filepath"):
            require_read_path(m_args["filepath"], forbid_symlinks=True)
        if m_args.get("session_path"):
            require_read_path(m_args["session_path"], forbid_symlinks=True)
        live_act = str(m_args.get("action") or "").upper()
        if m_args.get("capfile_path"):
            if live_act == "REPLAY_CAPFILE":
                require_read_path(m_args["capfile_path"], forbid_symlinks=True)
            elif op == "LIVE" and live_act == "START":
                require_write_path(m_args["capfile_path"])
        if op == "BATCH":
            if m_args.get("input_dir"):
                require_read_path(m_args["input_dir"])
            if m_args.get("output_dir"):
                require_write_path(m_args["output_dir"])
        if p.get("target") and p["target"] not in prior_created:
            _resolve_staged_ref(context, p["target"], "target")
        elif m_args.get("target") and str(m_args["target"]) not in prior_created:
            _resolve_staged_ref(context, str(m_args["target"]), "args.target")
        if op == "CLEAN":
            cl_mode = str(m_args.get("mode") or "FIX").upper()
            if m_args.get("face_mesh") and str(m_args["face_mesh"]) not in prior_created:
                _resolve_staged_ref(
                    context,
                    str(m_args["face_mesh"]),
                    "args.face_mesh",
                    expected_type="MESH",
                    require_editable=(cl_mode != "CHECK"),
                )
            fs_c = m_args.get("frame_start")
            fe_c = m_args.get("frame_end")
            if fs_c is not None and fe_c is not None and int(fe_c) < int(fs_c):
                raise RefusalError(f"frame_end ({fe_c}) must be >= frame_start ({fs_c})", code="VALIDATION")
    elif kind == "material_manager_ops":
        if op == "CONSOLIDATE" and not p.get("plan_hash") and not p.get("force_pairs"):
            raise RefusalError("material_manager_ops CONSOLIDATE requires plan_hash or force_pairs", code="VALIDATION")
        if op in {"ASSIGN", "SELECT_USERS"} and p.get("material_name"):
            try:
                import bpy as _bpy
            except ImportError:
                _bpy = None
            if _bpy is not None and _bpy.data.materials.get(str(p["material_name"])) is None:
                raise RefusalError(f"Material {p['material_name']!r} not found", code="STALE_DEPENDENCY")
        for nm in p.get("target_objects") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "target_objects")
    elif kind == "puppet_25d_ops":
        from .v300_path_guard import safe_filename as _safe_fn
        for rk in ("image_path", "psd_path", "layers_dir"):
            if p.get(rk):
                require_read_path(p[rk], forbid_symlinks=True)
        for lyr in p.get("layers") or ():
            if isinstance(lyr, dict) and lyr.get("image_path"):
                require_read_path(lyr["image_path"], forbid_symlinks=True)
        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        if p.get("output_path"):
            require_write_path(p["output_path"], forbid_symlinks=True)
        if op in {"DECOMPOSE_IMAGE", "EXPORT_PSD", "EXPORT_ENGINE_SCRIPTS"}:
            ext_effects.append(f"puppet_25d:{op}")
        if op == "BUILD_PUPPET":
            created_nm = _safe_fn(str(p.get("puppet_name") or "Angelo_Puppet25D"))
            will_create.append(created_nm)
            if p.get("alias") and isinstance(getattr(context, "aliases", None), dict):
                context.aliases[str(p["alias"])] = created_nm
        if op == "ATTACH_TO_BODY":
            if p.get("target_object"):
                if p["target_object"] not in prior_created:
                    _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="ARMATURE")
            else:
                created_nm = _safe_fn(str(p.get("puppet_name") or "Angelo_Puppet25D"))
                will_create.append(created_nm)
                if p.get("alias") and isinstance(getattr(context, "aliases", None), dict):
                    context.aliases[str(p["alias"])] = created_nm
            if p.get("body_object") and p["body_object"] not in prior_created:
                _resolve_staged_ref(context, p["body_object"], "body_object", expected_type="MESH", require_editable=False)
            if p.get("body_armature") and p["body_armature"] not in prior_created:
                _resolve_staged_ref(context, p["body_armature"], "body_armature", expected_type="ARMATURE", require_editable=False)
        eff_tgt = p.get("target_object")
        if not (isinstance(eff_tgt, str) and eff_tgt.strip()):
            op_tgt = operation.get("target")
            if isinstance(op_tgt, str) and op_tgt.strip() and not op_tgt.startswith("scn:"):
                eff_tgt = op_tgt
        if op in {
            "SETUP_3D_VIEW_CHEAT", "SETUP_CAMERA_FLATTEN", "TOGGLE_CAMERA_FLATTEN",
            "SETUP_THROUGH_BANGS", "TOGGLE_THROUGH_BANGS",
            "SET_PARAMS", "BAKE_TURN_PREVIEW", "EXPORT_PSD", "EXPORT_ENGINE_SCRIPTS", "REMOVE",
        } and eff_tgt:
            if eff_tgt not in prior_created:
                exp_t = "MESH" if op in {"SETUP_3D_VIEW_CHEAT", "SETUP_CAMERA_FLATTEN"} else None
                req_ed = op not in {"EXPORT_PSD", "EXPORT_ENGINE_SCRIPTS"}
                resolved_tgt = _resolve_staged_ref(context, eff_tgt, "target_object", expected_type=exp_t, require_editable=req_ed)
                tgt_name = getattr(resolved_tgt, "name", None) or str(eff_tgt)
            else:
                tgt_name = str(eff_tgt)
            if op == "SETUP_CAMERA_FLATTEN":
                will_create.append(f"{str(tgt_name)[:42]}_AngeloFlatten_Pivot")
            if op == "SETUP_THROUGH_BANGS":
                eye_ref = str(p.get("eye_object") or "").strip()
                if eye_ref and eye_ref not in prior_created:
                    resolved_eye = _resolve_staged_ref(context, eye_ref, "eye_object", expected_type="MESH", require_editable=False)
                    eye_nm = getattr(resolved_eye, "name", None) or eye_ref
                else:
                    eye_nm = eye_ref or str(tgt_name)
                hair_ref = str(p.get("hair_object") or "").strip()
                if hair_ref and hair_ref not in prior_created:
                    resolved_hair = _resolve_staged_ref(context, hair_ref, "hair_object", expected_type=None, require_editable=False)
                    if getattr(resolved_hair, "type", None) not in ("MESH", "EMPTY"):
                        raise RefusalError(f"hair_object {hair_ref!r} must be a MESH or EMPTY hair root", code="VALIDATION")
                will_create.append(f"{str(eye_nm)[:44]}_ThroughBangsOverlay")
                will_create.append(f"{str(tgt_name)[:44]}_ThroughBangs_Pivot")
        for lname in p.get("linked_objects") or ():
            if isinstance(lname, str) and lname.strip() and lname not in prior_created:
                _resolve_staged_ref(context, lname, "linked_objects", expected_type="MESH", require_editable=True)
        cam_ref = str(p.get("camera_object") or "").strip()
        if cam_ref and cam_ref.upper() != "ACTIVE" and cam_ref not in prior_created:
            _resolve_staged_ref(context, cam_ref, "camera_object", expected_type="CAMERA", require_editable=False)
    elif kind == "rig_anim_studio_ops":
        from .v300_path_guard import safe_filename as _safe_fn
        def _is_pending(ref):
            if not ref:
                return False
            if ref in prior_created:
                return True
            key = ref.lstrip("$") if isinstance(ref, str) else ref
            if key in planned_aliases and planned_aliases[key] in prior_created:
                return True
            aliases = getattr(context, "aliases", None)
            if isinstance(aliases, dict):
                resolved = aliases.get(ref) or aliases.get(key)
                if isinstance(resolved, str) and resolved in prior_created:
                    return True
            return False

        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        if op == "CAGE_CACHE_EXPORT":
            ext_effects.append(f"write_dir:{p.get('output_dir') or 'Exports/CageCache'}")
        if op == "RIG_BLUEPRINT_BUILD" and not p.get("armature"):
            preset = str(p.get("preset") or "HUMANOID_FULL").upper()
            rname = _safe_fn(str(p.get("rig_name") or f"Angelo_Rig_{preset.title().replace('_', '')}"))
            will_create.append(rname)
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = rname
        if op == "SECONDARY_CHAIN_BUILD":
            if not p.get("target_mesh"):
                raise RefusalError("SECONDARY_CHAIN_BUILD requires an explicit target_mesh reference", code="VALIDATION")
            if not p.get("armature"):
                t_raw = str(p["target_mesh"]).lstrip("$")
                rname = f"{t_raw[:44]}_SecRig"
                will_create.append(rname)
                if p.get("alias"):
                    planned_aliases[str(p["alias"]).lstrip("$")] = rname
        if op == "SECONDARY_CHAIN_REMOVE":
            if not p.get("armature"):
                raise RefusalError("SECONDARY_CHAIN_REMOVE requires an explicit armature reference", code="VALIDATION")
            if not p.get("target_mesh") and not bool(p.get("remove_all", False)):
                raise RefusalError("SECONDARY_CHAIN_REMOVE requires target_mesh (or explicit remove_all=True)", code="VALIDATION")
        if p.get("armature") and not _is_pending(p["armature"]):
            req_arm_ed = op in {"DIRECT_MESH_POSE", "RIG_BLUEPRINT_BUILD", "RIG_BLUEPRINT_REBUILD", "RIG_REF_LAYER_ADD", "RIG_REF_LAYER_REMOVE", "SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_REMOVE"}
            _resolve_staged_ref(context, p["armature"], "armature", expected_type="ARMATURE", require_editable=req_arm_ed)
        if p.get("target_mesh") and not _is_pending(p["target_mesh"]):
            req_mesh_ed = op in {"SHOT_SCULPT_CAPTURE", "SHOT_SCULPT_RETIME", "SHOT_SCULPT_REMOVE", "STICKY_PIN_APPLY", "SKIN_LAYER_SET", "SKIN_LAYER_COMPILE", "DEFORMER_APPLY", "SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_REMOVE"}
            _resolve_staged_ref(context, p["target_mesh"], "target_mesh", expected_type="MESH", require_editable=req_mesh_ed)
        if p.get("body_object") and not _is_pending(p["body_object"]):
            _resolve_staged_ref(context, p["body_object"], "body_object", expected_type="MESH", require_editable=False)
        if p.get("posed_target_mesh") and not _is_pending(p["posed_target_mesh"]):
            _resolve_staged_ref(context, p["posed_target_mesh"], "posed_target_mesh", expected_type="MESH", require_editable=False)
        if p.get("curve_object") and not _is_pending(p["curve_object"]):
            _resolve_staged_ref(context, p["curve_object"], "curve_object", expected_type="CURVE", require_editable=False)
        if p.get("pin_target_object") and not _is_pending(p["pin_target_object"]):
            _resolve_staged_ref(context, p["pin_target_object"], "pin_target_object", require_editable=False)
        if p.get("camera_object") and not _is_pending(p["camera_object"]):
            _resolve_staged_ref(context, p["camera_object"], "camera_object", expected_type="CAMERA", require_editable=False)
    elif kind == "weathering_ops":
        try:
            _wthr.validate_weathering_params(p)
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        for tref in (p.get("target_objects") or ()):
            if tref and tref not in prior_created:
                _resolve_staged_ref(context, tref, "target_objects", expected_type="MESH",
                                    require_editable=op not in {"INSPECT", "DIAGNOSE"})
        if p.get("ground_object") and p["ground_object"] not in prior_created:
            _resolve_staged_ref(context, p["ground_object"], "ground_object", expected_type="MESH", require_editable=False)
        for cref in (p.get("contact_objects") or ()):
            if cref and cref not in prior_created:
                _resolve_staged_ref(context, cref, "contact_objects", expected_type="MESH", require_editable=False)
        for sref in (p.get("scatter_assets") or ()):
            if sref and sref not in prior_created:
                _resolve_staged_ref(context, sref, "scatter_assets", expected_type=None, require_editable=False)
        if op == "BAKE":
            out_dir = p.get("output_dir") or "textures/angelo_weathering"
            ext_effects.append(f"write_dir:{out_dir}")
    elif kind == "gsplat_rig_ops":
        from .studios.gsplat_rig.spec import MAX_4DGS_FRAMES as _MAX_4DGS_F, clean_obj_name as _clean_gs_nm
        env_t = operation.get("target")
        env_obj_ref = env_t if (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:")) else None
        tgt_ref = p.get("target_object") or env_obj_ref

        def _planned_base_name(ref, default_nm):
            if not ref:
                return default_nm
            k = str(ref).lstrip("$")
            if k in planned_aliases:
                return str(planned_aliases[k])
            return str(ref)

        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        if op == "BAKE_4DGS_SEQUENCE":
            fs = int(p.get("frame_start", 1))
            fe = int(p.get("frame_end", 24))
            step = max(1, int(p.get("frame_step", 1)))
            if fe < fs or ((fe - fs) // step + 1) > _MAX_4DGS_F:
                raise RefusalError(f"gsplat_rig_ops BAKE_4DGS_SEQUENCE frame count exceeds {_MAX_4DGS_F}", code="VALIDATION")
            out_dir = p.get("output_dir") or "Exports/4DGS"
            ext_effects.append(f"write_dir:{out_dir}")
        if op == "MESH_TO_ANIMATED_SPLATS":
            src_ref = p.get("source_mesh") or tgt_ref
            resolved_src = _planned_base_name(src_ref, "Mesh")
            if src_ref and src_ref not in prior_created:
                src_obj = _resolve_staged_ref(context, src_ref, "target_object", expected_type="MESH", require_editable=False)
                if src_obj is not None:
                    resolved_src = src_obj.name
            created_nm = _clean_gs_nm(p.get("splat_name") or f"{resolved_src}_Anim3DGS", fallback="Angelo_Anim3DGS")
            will_create.append(created_nm)
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = created_nm
        elif op == "BIND_CAPTURED_SPLATS":
            if tgt_ref and tgt_ref not in prior_created:
                _resolve_staged_ref(context, tgt_ref, "target_object", expected_type="POINTCLOUD", require_editable=True)
            if not p.get("source_mesh"):
                raise RefusalError("gsplat_rig_ops BIND_CAPTURED_SPLATS requires source_mesh", code="VALIDATION")
            if p["source_mesh"] not in prior_created:
                _resolve_staged_ref(context, p["source_mesh"], "source_mesh", expected_type="MESH", require_editable=False)
        elif op == "OPTIMIZE_SPLATS":
            in_place = bool(p.get("in_place", False))
            resolved_tgt = _planned_base_name(tgt_ref, "Splats")
            if tgt_ref and tgt_ref not in prior_created:
                tgt_obj = _resolve_staged_ref(context, tgt_ref, "target_object", expected_type="POINTCLOUD", require_editable=in_place)
                if tgt_obj is not None:
                    resolved_tgt = tgt_obj.name
            if not in_place:
                created_nm = _clean_gs_nm(p.get("splat_name") or f"{resolved_tgt}_Optimized", fallback="Angelo_Optimized3DGS")
                will_create.append(created_nm)
                if p.get("alias"):
                    planned_aliases[str(p["alias"]).lstrip("$")] = created_nm
        elif op in {"UPDATE_RIG_PARAMS", "DENSITY_HEATMAP", "BAKE_4DGS_SEQUENCE", "UNBIND_RIG", "REMOVE"}:
            if tgt_ref and tgt_ref not in prior_created:
                req_ed = op != "BAKE_4DGS_SEQUENCE"
                _resolve_staged_ref(context, tgt_ref, "target_object", expected_type="POINTCLOUD", require_editable=req_ed)
            if op == "UPDATE_RIG_PARAMS" and p.get("source_mesh") and p["source_mesh"] not in prior_created:
                _resolve_staged_ref(context, p["source_mesh"], "source_mesh", expected_type="MESH", require_editable=False)
    elif kind == "blend_compact_ops":
        src_checked = None
        if p.get("source_path"):
            src_checked = require_read_path(p["source_path"], forbid_symlinks=True)
        out_checked = None
        if p.get("output_path"):
            out_checked = require_write_path(p["output_path"], forbid_symlinks=True)
            bmode_p = str(p.get("bundle_mode") or "AUTO").upper()
            if op in {"COMPACT_BLEND", "ENCODE_ANGELO", "DECODE_ANGELO"}:
                eff_pfx = "write_dir" if (bmode_p == "DIRECTORY" or (op == "DECODE_ANGELO" and src_checked is not None and src_checked.is_dir())) else "write_file"
                ext_effects.append(f"{eff_pfx}:{out_checked}")
        eff_preset = str(p.get("preset") or "AUTO").upper()
        if eff_preset == "AUTO":
            eff_preset = "RAW" if op == "ENCODE_ANGELO" else "LOSSLESS"
        out_exists = bool(out_checked is not None and out_checked.exists())
        overwrite_p = bool(p.get("overwrite", False))
        preview_est = {
            "will_create": will_create,
            "effective_preset": eff_preset,
            "content_lossy": eff_preset in {"PERCEPTUAL", "AGGRESSIVE"},
            "in_place": bool(p.get("in_place", False)),
            "output_exists": out_exists,
            "will_overwrite": bool(out_exists and overwrite_p),
            "source_exists": bool(src_checked.exists()) if src_checked is not None else True,
        }
        preview_warns = []
        if out_exists and not overwrite_p:
            preview_warns.append(f"Target already exists ({out_checked}): execution will refuse unless overwrite=true.")
        if preview_est["content_lossy"]:
            preview_warns.append(f"Preset {eff_preset} performs perceptual content reduction (lossy).")
        queued.append({"kind": kind, "operation": copy.deepcopy(operation), "will_create": will_create})
        return make_queued_receipt(
            kind,
            op or kind,
            estimated=preview_est,
            warnings=preview_warns,
            external_effects=ext_effects,
        )
    elif kind == "motion_ref_deck_ops":
        from .studios.motion_ref_deck import deck_doc as _mref_dd
        if op == "CLIP_ADD" and not p.get("filepath"):
            raise RefusalError("motion_ref_deck_ops CLIP_ADD requires filepath", code="VALIDATION")
        if op == "EXPORT_FRAMES" and not p.get("output_path"):
            raise RefusalError("motion_ref_deck_ops EXPORT_FRAMES requires output_path", code="VALIDATION")
        if op == "BOARD_EDIT" and str(p.get("board_action") or "").upper() == "RENAME" and not str(p.get("board_name") or "").strip():
            raise RefusalError("motion_ref_deck_ops BOARD_EDIT RENAME requires board_name", code="VALIDATION")
        if op == "ANNOTATE" and str(p.get("annot_action") or "ADD").upper() == "ADD" and not p.get("points"):
            raise RefusalError("motion_ref_deck_ops ANNOTATE ADD requires points", code="VALIDATION")
        if p.get("in_frame") is not None and p.get("out_frame") is not None and int(p["out_frame"]) < int(p["in_frame"]):
            raise RefusalError("motion_ref_deck_ops requires out_frame >= in_frame", code="VALIDATION")
        if p.get("filepath"):
            bdir = ""
            try:
                import bpy as _bpy
                from pathlib import Path as _Path
                bfp = getattr(_bpy.data, "filepath", "") or ""
                bdir = str(_Path(bfp).resolve().parent) if bfp else ""
            except Exception:
                bdir = ""
            try:
                resolved_str = _mref_dd.resolve_stored_path(p["filepath"], blend_dir=bdir)
            except ValueError as err:
                raise RefusalError(str(err), code="VALIDATION") from err
            checked = require_read_path(resolved_str, forbid_symlinks=True)
            if not checked.is_file():
                raise RefusalError(f"Reference media file not found: {checked}", code="STALE_DEPENDENCY")
            try:
                _mref_dd.sniff_media_signature(checked)
            except ValueError as err:
                raise RefusalError(str(err), code="VALIDATION") from err
        if p.get("output_path"):
            require_write_path(p["output_path"], forbid_symlinks=True)
            if op == "EXPORT_FRAMES":
                ext_effects.append(f"write_dir:{p['output_path']}")
            elif op == "CONTACT_SHEET":
                ext_effects.append(f"write_file:{p['output_path']}")
    elif kind == "cornea_eye_ops":
        if p.get("iris_image_path"):
            resolved_img = require_read_path(p["iris_image_path"], forbid_symlinks=True)
            if resolved_img.is_file():
                from .studios._shared.image_io import probe_image_header
                try:
                    probe_image_header(resolved_img)
                except ValueError as err:
                    raise RefusalError(str(err), code="VALIDATION") from err
        if p.get("output_dir") and not (op == "EXPORT_RUNTIME" and bool(p.get("dry_run", False))):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        if op == "EXPORT_RUNTIME" and not bool(p.get("dry_run", False)) and not p.get("output_dir"):
            raise RefusalError("cornea_eye_ops EXPORT_RUNTIME requires output_dir when dry_run=False", code="VALIDATION")
        if op == "BUILD_PAIR":
            from .studios._shared.fingerprint import sanitize_identifier as _san_id
            pref = _san_id(str(p["name_prefix"]), prefix="Eye_") if p.get("name_prefix") else "Angelo_Eye"
            will_create.extend([f"{pref}_L", f"{pref}_R"])
            if bool(p.get("parent_bones", False)):
                for rk in ("head_object", "target_object"):
                    if p.get(rk) and p[rk] not in prior_created:
                        _resolve_staged_ref(context, p[rk], rk, require_editable=False)
        if op == "EXPORT_RUNTIME" and not bool(p.get("dry_run", False)) and p.get("output_dir"):
            ext_effects.append("cornea_eye:EXPORT_RUNTIME")
        if op == "BAKE_FALLBACK" and p.get("output_dir"):
            ext_effects.append("cornea_eye:BAKE_FALLBACK")
        if op in {"APPLY_MATERIAL", "UPGRADE", "SET_IRIS_IMAGE", "BAKE_FALLBACK", "RESTORE"}:
            for rk in ("target_object", "head_object"):
                if p.get(rk) and p[rk] not in prior_created:
                    _resolve_staged_ref(context, p[rk], rk, expected_type="MESH", require_editable=True)
            for nm in p.get("eye_objects") or ():
                if nm and nm not in prior_created:
                    _resolve_staged_ref(context, nm, "eye_objects", expected_type="MESH", require_editable=True)
    elif kind == "twist_corrective_ops":
        if p.get("armature") and p["armature"] not in prior_created:
            _resolve_staged_ref(context, p["armature"], "armature", expected_type="ARMATURE", require_editable=(op not in {"INSPECT", "DIAGNOSE", "PLAN", "VALIDATE_DEFORM", "SMOOTH_RAMP", "ADOPT_TWIST"}))
        for mref in p.get("meshes") or ():
            if mref not in prior_created:
                _resolve_staged_ref(context, mref, "meshes", expected_type="MESH", require_editable=(op not in {"INSPECT", "DIAGNOSE", "PLAN", "VALIDATE_DEFORM", "BAKE"}))
    elif kind == "painterly_foliage_ops":
        import json as _json

        def _unalias(ref):
            if isinstance(ref, str) and ref.startswith("$"):
                ak = ref.lstrip("$")
                if ak in planned_aliases:
                    return planned_aliases[ak]
            return ref

        try:
            _pfol.validate_operation_params(p, envelope_target=operation.get("target"))
            resolved_ref = _pfol.resolve_op_target(op, p, envelope_target=operation.get("target"))
        except ValueError as verr:
            raise RefusalError(str(verr), code="VALIDATION") from verr
        if p.get("custom_alpha_path"):
            require_read_path(p["custom_alpha_path"], forbid_symlinks=True)
        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
            if op == "BAKE_GAME_READY" and str(p.get("export_format") or "NONE").upper() != "NONE":
                ext_effects.append(f"write_dir:{p['output_dir']}")
        cam_ref = _unalias(p.get("camera_object"))
        if cam_ref and str(cam_ref).strip() and cam_ref not in prior_created:
            _resolve_staged_ref(context, cam_ref, "camera_object", expected_type="CAMERA", require_editable=False)
        if op == "CREATE_TREE":
            preset_k = str(p.get("preset") or "BROADLEAF").upper()
            base_nm = str(p.get("name") or f"Painterly_{preset_k.title()}").strip()[:44] or "Painterly_Tree"
            canopy_nm = f"{base_nm}_Canopy"
            will_create.extend([base_nm, canopy_nm, f"{canopy_nm}_ShadowProxy"])
            if preset_k not in {"BUSH", "CLOUD"}:
                will_create.append(f"{base_nm}_Trunk")
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = base_nm
        elif op == "DRESS_PROXY":
            pref = _unalias(resolved_ref)
            in_place = _pfol.resolve_op_bool(op, p, "in_place")
            resolved_nm = pref
            if pref and pref not in prior_created:
                p_obj = _resolve_staged_ref(context, pref, "proxy_object", expected_type="MESH", require_editable=in_place)
                if p_obj is not None:
                    resolved_nm = p_obj.name
            if not in_place and resolved_nm:
                created_nm = f"{resolved_nm}_Painterly"
                will_create.extend([created_nm, f"{created_nm}_ShadowProxy"])
                if p.get("alias"):
                    planned_aliases[str(p["alias"]).lstrip("$")] = created_nm
            elif in_place and resolved_nm:
                will_create.append(f"{resolved_nm}_ShadowProxy")
                if p.get("alias"):
                    planned_aliases[str(p["alias"]).lstrip("$")] = resolved_nm
        elif op == "RESTYLE_MESH":
            sref = _unalias(resolved_ref)
            in_place = _pfol.resolve_op_bool(op, p, "in_place")
            resolved_nm = sref
            if sref and sref not in prior_created:
                s_obj = _resolve_staged_ref(context, sref, "source_object", expected_type="MESH", require_editable=in_place)
                if s_obj is not None:
                    resolved_nm = s_obj.name
            px_ref = _unalias(p.get("proxy_object"))
            if px_ref and px_ref not in prior_created:
                _resolve_staged_ref(context, px_ref, "proxy_object", expected_type="MESH", require_editable=False)
            if not in_place and resolved_nm:
                created_nm = f"{resolved_nm}_Painterly"
                will_create.append(created_nm)
                if p.get("alias"):
                    planned_aliases[str(p["alias"]).lstrip("$")] = created_nm
            elif in_place and resolved_nm and p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = resolved_nm
        elif op in {"SET_PARAMS", "BAKE_GAME_READY", "REMOVE"}:
            tref = _unalias(resolved_ref)
            tgt_obj = None
            if tref and tref not in prior_created:
                tgt_obj = _resolve_staged_ref(context, tref, "target_object", require_editable=(op != "BAKE_GAME_READY"))
            if op == "BAKE_GAME_READY" and tref:
                base_stem = str(tref).removesuffix("_Canopy") or str(tref)
                n_lods = max(1, min(4, int(p.get("lod_count") or 3)))
                will_create.extend(f"{base_stem}_LOD{lv}" for lv in range(n_lods))
            if op in {"SET_PARAMS", "BAKE_GAME_READY"} and not p.get("custom_alpha_path") and tgt_obj is not None:
                for cand in (tgt_obj, getattr(tgt_obj, "parent", None)):
                    raw_meta = cand.get(_pfol.META_KEY) if (cand is not None and hasattr(cand, "get")) else None
                    if isinstance(raw_meta, str) and raw_meta:
                        try:
                            m_dict = _json.loads(raw_meta)
                        except (ValueError, TypeError):
                            m_dict = None
                        inh_path = m_dict.get("custom_alpha_path") if isinstance(m_dict, dict) else None
                        if inh_path:
                            require_read_path(inh_path, forbid_symlinks=True)
                        break
    elif kind == "body_jiggle_ops":
        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
            if op == "EXPORT_PHYSICS" and not bool(p.get("dry_run", False)):
                ext_effects.append(f"write_dir:{p['output_dir']}")
        is_mutating = (op not in {"INSPECT", "TEST_BOUNCE"}) and not bool(p.get("dry_run", False))
        arm_ref = p.get("armature")
        env_t = operation.get("target")
        sc_obj = getattr(context, "scene", None)
        env_obj_ref = (
            env_t
            if (
                isinstance(env_t, str)
                and env_t.strip()
                and not env_t.startswith("scn:")
                and (sc_obj is None or env_t != getattr(sc_obj, "name", None))
            )
            else None
        )
        tgt_ref = p.get("target_object") or (env_obj_ref if not arm_ref else None)
        resolved_p = dict(p)
        if arm_ref and arm_ref not in prior_created:
            req_arm_ed = is_mutating and (op != "EXPORT_PHYSICS" or str(p.get("export_target", "VRM")).upper() in {"VRM", "ALL"})
            a_obj = _resolve_staged_ref(context, arm_ref, "armature", expected_type="ARMATURE", require_editable=req_arm_ed)
            if a_obj is not None:
                resolved_p["armature"] = a_obj.name
        if tgt_ref and tgt_ref not in prior_created:
            req_tgt_ed = is_mutating and op != "EXPORT_PHYSICS"
            t_obj = _resolve_staged_ref(context, tgt_ref, "target_object", require_editable=req_tgt_ed)
            if t_obj is not None:
                if getattr(t_obj, "type", None) not in {"MESH", "ARMATURE"}:
                    raise RefusalError(
                        f"target_object '{t_obj.name}' has type {getattr(t_obj, 'type', None)!r}, expected 'MESH' or 'ARMATURE'",
                        code="VALIDATION",
                    )
                resolved_p["target_object"] = t_obj.name
        resolved_garms = []
        for gnm in p.get("garments") or ():
            if gnm not in prior_created:
                g_obj = _resolve_staged_ref(context, gnm, "garments", expected_type="MESH", require_editable=(is_mutating and op != "EXPORT_PHYSICS"))
                resolved_garms.append(g_obj.name if g_obj is not None else gnm)
            else:
                resolved_garms.append(gnm)
        if resolved_garms:
            resolved_p["garments"] = resolved_garms
        # Run shared preflight when all referenced objects already exist in the live scene (fail fast in PREVIEW!)
        all_refs = [r for r in (arm_ref, tgt_ref, *(p.get("garments") or ())) if r]
        if sc_obj is not None and not any(r in prior_created for r in all_refs):
            from .studios.body_jiggle import ops as bj_ops
            jiggle_modes = context.extras.setdefault("v400_jiggle_modes", {})
            planned_m = jiggle_modes.get(resolved_p.get("armature") or resolved_p.get("target_object"))
            pf = bj_ops.preflight_body_jiggle_staged(sc_obj, resolved_p, operation_target=None, planned_mode=planned_m)
            will_create.extend(pf.get("will_create") or ())
            if op in {"SETUP", "UPDATE", "ADJUST_REGIONS"} and pf.get("mode"):
                for k_m in (pf.get("armature"), resolved_p.get("armature"), resolved_p.get("target_object")):
                    if k_m:
                        jiggle_modes[k_m] = pf["mode"]
            elif op == "REMOVE":
                for k_m in (pf.get("armature"), resolved_p.get("armature"), resolved_p.get("target_object")):
                    if k_m:
                        jiggle_modes.pop(k_m, None)
    elif kind == "cad_bim_remodel_ops":
        if p.get("source_path") and op in {"INSPECT_REVISION_DIFF", "APPLY_REVISION_SYNC"}:
            require_read_path(p["source_path"], forbid_symlinks=True)
        for tref in (p.get("target_objects") or ()):
            if tref and tref not in prior_created:
                _resolve_staged_ref(context, tref, "target_objects", expected_type="MESH",
                                    require_editable=op not in {"DIAGNOSE", "INSPECT_REVISION_DIFF", "REGISTER_BASELINE"} and not bool(p.get("dry_run", True)))
    elif kind == "subd_cage_ops":
        t_o = None
        if p.get("target_object") and p["target_object"] not in prior_created:
            t_o = _resolve_staged_ref(context, p["target_object"], "target_object", expected_type="MESH",
                                      require_editable=op != "AUDIT" and not bool(p.get("dry_run", True)))
        if p.get("target_object") and op == "RECONSTRUCT_CAGE" and bool(p.get("keep_original", False)) and not bool(p.get("dry_run", True)):
            tname = t_o.name if t_o is not None else str(p["target_object"])
            will_create.append(f"{tname}_SubDCage")
        if p.get("reference_object") and p["reference_object"] not in prior_created:
            _resolve_staged_ref(context, p["reference_object"], "reference_object", expected_type="MESH", require_editable=False)
    elif kind == "crowd_studio_ops":
        from .studios.crowd_studio.spec import clean_crowd_name as _clean_cr_nm
        if p.get("output_dir"):
            require_write_path(p["output_dir"], forbid_symlinks=True)
            if op == "EXPORT_CROWD":
                ext_effects.append(f"write_dir:{p['output_dir']}")
        if op == "CREATE_CROWD":
            fm = str(p.get("formation") or "AUDIENCE").upper()
            cname = _clean_cr_nm(p.get("crowd_name") or p.get("crowd") or f"Angelo_Crowd_{fm.title()}")
            will_create.append(cname)
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = cname
        elif op in {"UPDATE_CROWD", "SIMULATE_RVO", "OVERRIDE_INSTANCE", "BAKE_ANIMATION_BANK", "EXPORT_CROWD", "REALIZE", "REMOVE"}:
            cref = p.get("crowd")
            if cref and cref not in prior_created:
                _resolve_staged_ref(context, cref, "crowd", expected_type="MESH", require_editable=(op != "EXPORT_CROWD"))
        if p.get("surface") and p["surface"] not in prior_created:
            _resolve_staged_ref(context, p["surface"], "surface", expected_type="MESH", require_editable=False)
        if p.get("path") and p["path"] not in prior_created:
            exp_p = "CURVE" if str(p.get("formation") or "").upper() == "FOLLOW_CURVE" else None
            _resolve_staged_ref(context, p["path"], "path", expected_type=exp_p, require_editable=False)
        if p.get("focus") and p["focus"] not in prior_created:
            _resolve_staged_ref(context, p["focus"], "focus", require_editable=False)
        if p.get("cull_camera") and p["cull_camera"] not in prior_created:
            _resolve_staged_ref(context, p["cull_camera"], "cull_camera", expected_type="CAMERA", require_editable=False)
        for g_ref in (p.get("goals") or ()):
            if g_ref and g_ref not in prior_created:
                _resolve_staged_ref(context, g_ref, "goals", require_editable=False)
        import bpy as _cr_bpy
        for col_or_obj_key in ("actors", "obstacles"):
            ref_val = str(p.get(col_or_obj_key) or "").strip()
            if ref_val and ref_val not in prior_created and _cr_bpy.data.collections.get(ref_val) is None:
                _resolve_staged_ref(context, ref_val, col_or_obj_key, require_editable=False)
    elif kind == "painterly_studio_ops":
        from .studios.painterly.spec import (
            canonical_export_path as _canon_pa_exp,
            clean_painterly_name as _clean_pa_nm,
        )
        exp = p.get("export")
        if isinstance(exp, dict) and exp.get("path"):
            try:
                norm_exp_path = _canon_pa_exp(str(exp["path"]), str(exp.get("mode") or "REALIZED_CARDS"))
            except ValueError as exc:
                raise RefusalError(str(exc), code="VALIDATION") from exc
            require_write_path(norm_exp_path, forbid_symlinks=True)
            if op == "BAKE_EXPORT":
                ext_effects.append(f"write_file:{norm_exp_path}")
        t_names = []
        if p.get("target_object"):
            t_names.append(str(p["target_object"]))
        for nm in p.get("target_objects") or ():
            if str(nm) not in t_names:
                t_names.append(str(nm))
        for nm in t_names:
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "target_object", expected_type="MESH", require_editable=(op not in {"INSPECT", "ESTIMATE", "BAKE_EXPORT"}))
            if op in {"APPLY_LOOK", "PAINT_PASSES", "SET_FLOW", "REBIND"} and not bool(p.get("dry_run", False)):
                shell_nm = f"{_clean_pa_nm(nm)}.Painterly"
                will_create.append(shell_nm)
                if p.get("alias") and nm == t_names[0]:
                    planned_aliases[str(p["alias"]).lstrip("$")] = shell_nm
        for nm in p.get("water_objects") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "water_objects", expected_type="MESH", require_editable=True)
        for nm in p.get("flow_curves") or ():
            if nm not in prior_created:
                _resolve_staged_ref(context, nm, "flow_curves", expected_type="CURVE", require_editable=False)
        if p.get("terrain_object") and p["terrain_object"] not in prior_created:
            _resolve_staged_ref(context, p["terrain_object"], "terrain_object", expected_type="MESH", require_editable=False)
        if p.get("sun_object") and p["sun_object"] not in prior_created:
            sun_ref = _resolve_staged_ref(context, p["sun_object"], "sun_object", expected_type="LIGHT", require_editable=True)
            if sun_ref is not None and getattr(getattr(sun_ref, "data", None), "type", "SUN") != "SUN":
                raise RefusalError(f"sun_object '{sun_ref.name}' must be a SUN light", code="VALIDATION")
    elif kind == "flex_folds_ops":
        env_t = operation.get("target")
        env_ref = env_t if (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:")) else None
        tref = p.get("target_object") or env_ref
        if tref and tref not in prior_created:
            _resolve_staged_ref(
                context, tref, "target_object", expected_type="MESH",
                require_editable=(op not in {"INSPECT", "LIST_PRESETS", "EXPORT_RUNTIME"}),
            )
        if p.get("armature") and p["armature"] not in prior_created:
            _resolve_staged_ref(
                context, p["armature"], "armature", expected_type="ARMATURE",
                require_editable=(op == "PREVIEW_BEND"),
            )
        z_dict = p.get("zone")
        if isinstance(z_dict, dict) and z_dict.get("proximity_target") and z_dict["proximity_target"] not in prior_created:
            _resolve_staged_ref(context, z_dict["proximity_target"], "zone.proximity_target", require_editable=False)
        if p.get("output_dir") and not (op == "EXPORT_RUNTIME" and bool(p.get("dry_run", False))):
            require_write_path(p["output_dir"], forbid_symlinks=True)
        if op == "EXPORT_RUNTIME" and not bool(p.get("dry_run", False)):
            if not p.get("output_dir"):
                raise RefusalError("flex_folds_ops EXPORT_RUNTIME requires output_dir (or set dry_run=True)", code="VALIDATION")
            ext_effects.append(f"write_dir:{p['output_dir']}")
    elif kind == "proc_motion_ops":
        is_dry = bool(p.get("dry_run", False))
        layer_mode = str(p.get("layer_mode") or "REPLACE").upper()
        env_t = operation.get("target")
        env_ref = env_t if (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:") and env_t != "scene") else None
        tref = p.get("target") or env_ref
        if tref and tref not in prior_created:
            _resolve_staged_ref(
                context, tref, "target", expected_type="ARMATURE",
                require_editable=(not is_dry and layer_mode != "SOURCE_ONLY" and op not in {"INSPECT", "LIST_BANK"}),
            )
        if p.get("facial_mesh") and p["facial_mesh"] not in prior_created:
            _resolve_staged_ref(
                context, p["facial_mesh"], "facial_mesh", expected_type="MESH",
                require_editable=(not is_dry and bool(p.get("apply_facial", False))),
            )
        for lk in ("ground_objects", "exclude_objects"):
            for nm in p.get(lk) or ():
                if nm and nm not in prior_created:
                    _resolve_staged_ref(context, nm, lk, require_editable=False)
        for nested_ref in _v410._iter_proc_motion_nested_refs(p):
            if nested_ref not in prior_created:
                _resolve_staged_ref(context, nested_ref, "traversal_ref", require_editable=False)
        if not is_dry and op in {"GENERATE_GAIT", "COMPOSE_GESTURE", "COMPOSE_TRAVERSAL", "APPLY_BANK_CLIP", "SOLVE_SPARSE_POSES"}:
            if layer_mode == "SOURCE_ONLY" or not tref:
                lbl = str(p.get("label") or p.get("clip_id") or p.get("gait") or "traversal").strip() or "traversal"
                will_create.append(f"Angelo_{lbl}_Src")
    elif kind == "cine_camera_ops":
        is_dry = bool(p.get("dry_run", False))
        env_t = operation.get("target")
        env_ref = env_t if (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:") and env_t != "scene") else None
        cam_ref = p.get("camera_object") or env_ref
        cam_obj = None
        if cam_ref and cam_ref not in prior_created:
            cam_obj = _resolve_staged_ref(
                context, cam_ref, "camera_object", expected_type="CAMERA",
                require_editable=(not is_dry and op not in {"INSPECT", "LIST_CATALOG", "AUDIT_CAMERA", "AUDIT_STORYBOARD"}),
            )
        for sk in ("target_object", "subject_object"):
            if p.get(sk) and p[sk] not in prior_created:
                _resolve_staged_ref(context, p[sk], sk, require_editable=False)
        for lk in ("keep_objects", "exclude_objects"):
            for nm in p.get(lk) or ():
                if nm and nm not in prior_created:
                    _resolve_staged_ref(context, nm, lk, require_editable=False)
        for pull in p.get("pulls") or ():
            if isinstance(pull, dict) and pull.get("target_object") and pull["target_object"] not in prior_created:
                _resolve_staged_ref(context, pull["target_object"], "pulls.target_object", require_editable=False)
        arm = p.get("arm")
        if isinstance(arm, dict) and arm.get("target_object") and arm["target_object"] not in prior_created:
            _resolve_staged_ref(context, arm["target_object"], "arm.target_object", require_editable=False)
        if not is_dry:
            sc_obj = getattr(context, "scene", None)
            sc_cam = getattr(sc_obj, "camera", None) if sc_obj is not None else None
            cam_name = (
                cam_obj.name if cam_obj is not None
                else (str(cam_ref) if cam_ref else (sc_cam.name if sc_cam is not None else str(p.get("camera_name") or "Angelo_Cine_Camera")))
            )
            if op == "COMPILE_SHOT":
                if not cam_ref and sc_cam is None:
                    will_create.append(cam_name)
                will_create.append(f"{cam_name}_CineRig")
                if bool(p.get("spawn_gear_proxy", False)):
                    will_create.append(f"{cam_name}_GearProxy")
            elif op == "SPAWN_GEAR_PROXY":
                will_create.append(f"{cam_name}_GearProxy")
    elif kind == "vrm_studio_ops":
        is_dry = bool(p.get("dry_run", False))
        env_t = operation.get("target")
        env_ref = env_t if (isinstance(env_t, str) and env_t.strip() and not env_t.startswith("scn:") and env_t != "scene") else None
        arm_ref = p.get("armature") or (env_ref if not p.get("target_object") else None)
        if arm_ref and arm_ref not in prior_created:
            _resolve_staged_ref(
                context, arm_ref, "armature", expected_type="ARMATURE",
                require_editable=(not is_dry and op not in {"INSPECT", "VALIDATE", "EXPORT_VRM", "EXPORT_VRMA"}),
            )
        if p.get("target_object") and p["target_object"] not in prior_created:
            _resolve_staged_ref(
                context, p["target_object"], "target_object", expected_type="MESH",
                require_editable=(not is_dry and op == "CONFIGURE_MTOON"),
            )
        if op in {"IMPORT_VRM", "IMPORT_VRMA"} and p.get("filepath"):
            require_read_path(p["filepath"], forbid_symlinks=True)
        elif op in {"EXPORT_VRM", "EXPORT_VRMA"} and not is_dry and p.get("filepath"):
            safe_out = require_write_path(p["filepath"], forbid_symlinks=True)
            ext_effects.append(f"write_file:{safe_out}")
        if op == "CREATE_HUMANOID":
            nm = str(p.get("name") or "VRM_Humanoid").strip() or "VRM_Humanoid"
            will_create.append(nm)
            if p.get("alias"):
                planned_aliases[str(p["alias"]).lstrip("$")] = nm
    elif kind == "hair_salon_ops":
        from .studios.hair_salon.spec import validate_hair_salon_staged
        salon_prior = {nm for item in queued for nm in item.get("will_create", ())}
        for ak in (*(getattr(context, "aliases", None) or ()), *planned_aliases):
            salon_prior.add(f"${str(ak).lstrip('$')}")
        try:
            wc, ee = validate_hair_salon_staged(context, p, salon_prior, _resolve_staged_ref, require_write_path)
        except RefusalError:
            raise
        except (ValueError, KeyError) as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        hair_auth = context.extras.pop("_last_hair_salon_auth", None)
        will_create.extend(wc)
        ext_effects.extend(ee)
        if hair_auth and "has_mesh" in hair_auth and hair_auth.get("resolved_name"):
            context.extras.setdefault("v400_planned_root_has_mesh", {})[str(hair_auth["resolved_name"])] = bool(hair_auth["has_mesh"])
        if p.get("alias") and op != "GUIDE_CAGE_RENDER_4VIEW":
            ak = str(p["alias"]).lstrip("$")
            alias_nm = (hair_auth or {}).get("resolved_name") or (wc[0] if wc else "")
            if alias_nm:
                planned_aliases[ak] = alias_nm
                out_kind = (hair_auth or {}).get("output_kind") or ("hair_guide_cage" if op in ("GUIDE_CAGE_BUILD", "GUIDE_CAGE_PATCH") else "hair_salon")
                context.extras.setdefault("v400_planned_alias_kinds", {})[ak] = out_kind
                context.extras.setdefault("v400_planned_alias_auth", {})[ak] = bool((hair_auth or {}).get("allow_replace"))
        queued.append({"kind": kind, "operation": copy.deepcopy(operation), "will_create": will_create, **({"hair_auth": hair_auth} if hair_auth is not None else {})})
        return make_queued_receipt(kind, op or kind, estimated={"will_create": will_create}, external_effects=ext_effects)

    queued.append({"kind": kind, "operation": copy.deepcopy(operation), "will_create": will_create})
    return make_queued_receipt(
        kind, op or kind,
        estimated={"will_create": will_create},
        external_effects=ext_effects,
    )


def v400_apply_scene_or_create_kernel(context, operation):
    kind = operation["kind"]
    if kind not in V400_SCHEMAS or kind == "object_shade":
        return None
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "").upper()
    if is_staged_context(context):
        _is_v400_ro = (
            v400_read_only_target(operation)
            or (kind == "vfx_shot_ops" and _is_read_only_vfx_op(p))
            or (
                kind in {"cad_bim_remodel_ops", "subd_cage_ops", "vram_relink_ops"}
                and op not in {"INSPECT_REVISION_DIFF", "CLEAR_DIFF_OVERLAY"}
                and bool(p.get("dry_run", True))
                and not bool(p.get("show_overlay", False))
            )
        )
        prior_queued = bool((getattr(context, "extras", None) or {}).get("v400_live_ops"))
        if _is_v400_ro and not (kind == "vfx_shot_ops" and prior_queued):
            if kind == "rig_anim_studio_ops" and op == "SECONDARY_CHAIN_INSPECT":
                queued_ops = context.extras.get("v400_live_ops") or []
                if any(
                    q.get("kind") == "rig_anim_studio_ops"
                    and str((q.get("parameters") or {}).get("operation", "")).upper() in {"SECONDARY_CHAIN_BUILD", "SECONDARY_CHAIN_REMOVE"}
                    for q in queued_ops
                ):
                    raise RefusalError(
                        "rig_anim_studio_ops SECONDARY_CHAIN_INSPECT cannot observe queued SECONDARY_CHAIN_BUILD/REMOVE in the same program; "
                        "commit the build/remove program first, then run SECONDARY_CHAIN_INSPECT.",
                        code="VALIDATION",
                    )
            if kind == "photo_peel_ops" and op in {"LIST_SWATCHES", "PLAN_ATLAS"}:
                queued_ops = context.extras.get("v400_live_ops") or []
                if any(q.get("kind") == "photo_peel_ops" for q in queued_ops):
                    raise RefusalError(
                        f"photo_peel_ops {op} cannot inspect swatches modified earlier in the same staged program; "
                        "commit EXTRACT_SWATCH/DELETE_SWATCH first, then call LIST_SWATCHES or PLAN_ATLAS.",
                        code="VALIDATION",
                    )
            if kind == "hair_salon_ops" and op in {"GUIDE_CAGE_INSPECT", "INSPECT"}:
                queued_ops = context.extras.get("v400_live_ops") or []
                if any(q.get("kind") == "hair_salon_ops" for q in queued_ops):
                    raise RefusalError(
                        f"hair_salon_ops {op} cannot observe queued hair_salon_ops writes in the same staged program; "
                        "commit the build/patch program first, then call GUIDE_CAGE_INSPECT.",
                        code="VALIDATION",
                    )
            # Revision sync dry runs & Hair Guide Cage INSPECT always inspect live_scene where live children/ledgers reside!
            needs_live_ledger = (
                (kind == "cad_bim_remodel_ops" and op in {"INSPECT_REVISION_DIFF", "APPLY_REVISION_SYNC", "REGISTER_BASELINE"})
                or (kind == "hair_salon_ops" and op in {"GUIDE_CAGE_INSPECT", "INSPECT"})
            )
            resolved_staged_any = [False]
            originals_map = getattr(context, "originals", None) or {}
            def _ro_res(ref):
                if needs_live_ledger:
                    orig = originals_map.get(ref)
                    if orig is not None:
                        return orig
                    live_sc = getattr(context, "live_scene", None)
                    if live_sc is not None:
                        lo = live_sc.objects.get(ref)
                        if lo is not None:
                            return lo
                        try:
                            from . import scene_queries as _sq
                            for cand in live_sc.objects:
                                if _sq.object_handle(cand) == ref:
                                    return cand
                        except Exception:
                            pass
                    else:
                        return (getattr(context, "objects", None) or {}).get(ref)
                    return None
                try:
                    obj = _resolve_staged_ref(context, ref, "ref", require_editable=False)
                    if obj is not None:
                        resolved_staged_any[0] = True
                    return obj
                except RefusalError:
                    return None
            op_resolved = resolve_v400_operation_refs(operation, _ro_res)
            # Targeted read-only ops (e.g. AUDIT, RECONSTRUCT_CAGE/CLEAN_PLANAR dry_run=True) resolve handles to
            # staged clones/aliases inside context.scene (seeing any prior staged edits in the same program!);
            # scene-wide untargeted ops & revision sync dry runs inspect live_scene so ledger/lights/meshes are visible.
            has_targets = (not needs_live_ledger) and (resolved_staged_any[0] or bool(v400_references(operation)))
            target_scene = (
                getattr(context, "scene", None)
                if has_targets
                else (getattr(context, "live_scene", None) or getattr(context, "scene", None))
            )
            target_vl = (
                getattr(context, "view_layer", None)
                if has_targets
                else (getattr(context, "live_view_layer", None) or getattr(context, "view_layer", None))
            )
            from types import SimpleNamespace
            ro_wrap = SimpleNamespace(
                scene=target_scene,
                view_layer=target_vl,
                active_object=getattr(context, "active_object", None),
                selected_objects=getattr(context, "selected_objects", []),
                is_read_only=True,
                is_live_card=False,
            )
            return _raise_if_failed(kind, op_resolved, dispatch_v400_live(ro_wrap, op_resolved), context=context)
        if kind in _OWN_STAGED_HOOK_KINDS:
            return _raise_if_failed(kind, operation, dispatch_v400_live(context, operation), context=context)
        return _validate_and_queue_staged(context, operation)
    return dispatch_v400_live(context, operation)
