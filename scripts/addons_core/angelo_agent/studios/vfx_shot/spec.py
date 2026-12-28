# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native action schemas for Angelo v4.0.0 VFX Shot Studio (NO_NUMPY_OK).

Covers all 6 pure-native, cross-platform VFX pillars under one operation-dispatched
verb ``vfx_shot_ops`` (zero extra deferred MCP tool footprint):
1. Plate Ingest, OCIO / ACES 1.3 & 2.0 Auditor & Macbeth Calibration
2. Native Camera Overscan, Lens-Grid Calibration, Paired 32-bit STMaps & VFX Camera Exchange
3. Calibrated LookDev Reference Rig (18% Grey / Chrome / Macbeth), Turntable Wedge & Clipped-HDRI Sun Extractor
4. CG-to-Plate Integration: Shadow Catcher Pro, Sampled Plate Grain Match, Optical Light Wrap & Edge Defringe
5. Declarative VFX View Layers / Holdouts / Light Linking, Multi-Layer EXR Presets & Nuke .nk / Fusion .comp Bridge
6. 2.5D Feathered Camera Projection, Temporal Clean Plate, 3DGS Set Extension, OTIO/EDL Ingest & OCIO Slate Dailies
"""

from ...action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

VFX_SHOT_OPS = (
    # Discovery / inspection
    "HELP",
    "INSPECT",
    # Pillar 1: Color / OCIO / ACES / Plate Ingest / Macbeth
    "AUDIT_COLOR",
    "FIX_COLOR",
    "SET_OCIO_PROFILE",
    "INGEST_PLATE",
    "CALIBRATE_MACBETH",
    # Pillar 2: Lens / Overscan / STMap / Camera Exchange
    "SET_OVERSCAN",
    "CLEAR_OVERSCAN",
    "SOLVE_LENS_GRID",
    "GENERATE_STMAPS",
    "VERIFY_STMAP_ROUNDTRIP",
    "EXPORT_VFX_CAMERA",
    # Pillar 3: LookDev & Clipped-HDRI Unclipper
    "SPAWN_LOOKDEV_RIG",
    "REMOVE_LOOKDEV_RIG",
    "BUILD_LOOKDEV_WEDGE",
    "UNCLIP_HDRI",
    # Pillar 4: CG-to-Plate Integration & Shadow Catcher Pro
    "SETUP_SHADOW_CATCHER_PRO",
    "MATCH_PLATE_GRAIN",
    "TUNE_INTEGRATION",
    # Pillar 5: Render Layers / AOVs / Nuke-Fusion Bridge
    "MANAGE_LAYERS",
    "APPLY_AOV_PRESET",
    "VALIDATE_AOVS",
    "EXPORT_COMP_SCRIPT",
    # Pillar 6: 2.5D Projection, 3DGS Set Extension, OTIO & Dailies
    "SETUP_PROJECTION",
    "BAKE_PROJECTION",
    "EXTRACT_CLEAN_PLATE",
    "SETUP_GSPLAT_SET_EXT",
    "INGEST_TIMELINE",
    "EXPORT_DAILIES",
    "PREFLIGHT_VFX_QUEUE",
)

VFX_READ_ONLY_OPS = frozenset({
    "HELP",
    "INSPECT",
    "AUDIT_COLOR",
    "SOLVE_LENS_GRID",
    "VERIFY_STMAP_ROUNDTRIP",
    "VALIDATE_AOVS",
    "PREFLIGHT_VFX_QUEUE",
})

OCIO_PROFILES = ("ACES_2_0", "ACES_1_3", "AGX", "STANDARD")
CAMERA_LOG_PROFILES = (
    "LINEAR_EXR",
    "ACESCG",
    "SRGB",
    "ARRI_LOGC4",
    "ARRI_LOGC3",
    "SONY_SLOG3",
    "RED_LOG3G10",
    "CANON_LOG2",
    "APPLE_LOG",
)
VFX_EXCHANGE_TARGETS = ("NUKE", "HOUDINI", "MAYA", "AFTER_EFFECTS")
AOV_PRESETS = (
    "VFX_COMP_STANDARD",
    "VFX_RELIGHT_LIGHTGROUPS",
    "VFX_CRYPTOMATTE_FULL",
    "VFX_DATA_UTILITY",
)
EXR_CODECS = ("DWAA", "ZIP", "PIZ", "ZIPS", "NONE")
COMP_SCRIPT_TARGETS = ("NUKE", "FUSION", "BLENDER")
VFX_LAYER_ROLES = ("INCLUDE", "HOLDOUT", "INDIRECT_ONLY", "EXCLUDE")

VFX_SHOT_SCHEMA = obj({
    "operation": enum(VFX_SHOT_OPS, "INSPECT"),
    # Common targeting / IO
    "camera_object": nullable(text(64)),
    "target_object": nullable(text(64)),
    "target_objects": array(text(64), 0, 64, []),
    "output_dir": nullable(text(512)),
    "output_path": nullable(text(512)),
    "shot_name": nullable(text(64)),
    "show_name": nullable(text(64)),
    "sequence_name": nullable(text(64)),
    "version": nullable(integer(1, 9999)),
    "artist_name": nullable(text(64)),
    "frame_start": nullable(integer(-1000000, 1000000)),
    "frame_end": nullable(integer(-1000000, 1000000)),
    "handles": nullable(integer(0, 240)),
    "fps": nullable(number(1.0, 240.0)),
    # Pillar 1: Color / OCIO / Plate / LUT / Macbeth
    "ocio_profile": enum(OCIO_PROFILES, "ACES_2_0"),
    "plate_path": nullable(text(512)),
    "log_profile": enum(CAMERA_LOG_PROFILES, "ARRI_LOGC4"),
    "lut_path": nullable(text(512)),
    "cdl_slope": array(number(0.0, 10.0), 3, 3, [1.0, 1.0, 1.0]),
    "cdl_offset": array(number(-2.0, 2.0), 3, 3, [0.0, 0.0, 0.0]),
    "cdl_power": array(number(0.1, 4.0), 3, 3, [1.0, 1.0, 1.0]),
    "cdl_saturation": number(0.0, 3.0, 1.0),
    "macbeth_samples": array(array(number(0.0, 100.0), 3, 3), 0, 24, []),
    "macbeth_corners": array(array(number(0.0, 1.0), 2, 2), 0, 4, []),
    "fix_exr_output": boolean(False),
    # Pillar 2: Lens / Overscan / STMap / VFX Camera Exchange
    "overscan_percent": nullable(number(0.0, 50.0)),
    "k1": number(-1.0, 1.0, 0.0),
    "k2": number(-1.0, 1.0, 0.0),
    "p1": number(-0.5, 0.5, 0.0),
    "p2": number(-0.5, 0.5, 0.0),
    "principal_offset": array(number(-0.5, 0.5), 2, 2, [0.0, 0.0]),
    "grid_observed": array(array(number(-1e5, 1e5), 2, 2), 0, 512, []),
    "grid_ideal": array(array(number(-1e5, 1e5), 2, 2), 0, 512, []),
    "stmap_width": nullable(integer(32, 8192)),
    "stmap_height": nullable(integer(32, 8192)),
    "exchange_target": enum(VFX_EXCHANGE_TARGETS, "NUKE"),
    "export_formats": array(enum(("ABC", "USD", "CHAN"), "ABC"), 0, 3, ["ABC", "CHAN"]),
    "subframe_samples": integer(1, 8, 1),
    "shutter_angle_deg": number(1.0, 360.0, 180.0),
    # Pillar 3: LookDev & Clipped-HDRI Unclipper
    "rig_scale": number(0.02, 5.0, 0.12),
    "rig_distance": number(0.2, 50.0, 1.5),
    "hdri_paths": array(text(512), 0, 16, []),
    "hdri_path": nullable(text(512)),
    "clip_threshold": number(1.0, 10000.0, 10.0),
    "sun_boost": number(1.0, 100.0, 8.0),
    "turntable_frames": integer(8, 720, 72),
    "include_wire_clay": boolean(True),
    # Pillar 4: Plate Integration & Shadow Catcher Pro
    "shadow_catchers": array(text(64), 0, 32, []),
    "shadow_tint": array(number(0.0, 2.0), 3, 3, [0.88, 0.93, 1.0]),
    "shadow_density": number(0.0, 2.0, 1.0),
    "gi_bounce_gain": number(0.0, 4.0, 1.0),
    "reflection_gain": number(0.0, 4.0, 1.0),
    "ao_strength": number(0.0, 2.0, 0.35),
    "grain_patch_uv": array(number(0.0, 1.0), 4, 4, [0.4, 0.4, 0.6, 0.6]),
    "grain_strength": number(0.0, 3.0, 1.0),
    "grain_size_px": number(0.5, 6.0, 1.25),
    "light_wrap_intensity": number(0.0, 2.0, 0.35),
    "light_wrap_radius_px": number(1.0, 128.0, 14.0),
    "black_floor_rgb": array(number(0.0, 0.5), 3, 3, [0.01, 0.01, 0.012]),
    "white_ceiling_rgb": array(number(0.5, 20.0), 3, 3, [1.0, 1.0, 1.0]),
    "edge_soften_px": number(0.0, 4.0, 0.35),
    "chromatic_aberration": number(0.0, 0.05, 0.002),
    # Pillar 5: Render Layers, AOVs & Comp Bridge
    "layer_name": nullable(text(64)),
    "layer_action": enum(("CREATE_OR_UPDATE", "DELETE", "RESYNC", "LIST"), "CREATE_OR_UPDATE"),
    "collection_rules": array(
        obj({
            "collection": text(64),
            "role": enum(VFX_LAYER_ROLES, "INCLUDE"),
        }, required=("collection", "role")),
        0, 64, [],
    ),
    "light_links": array(
        obj({
            "light": text(64),
            "collection": text(64),
            "shadow_link": boolean(False),
        }, required=("light", "collection")),
        0, 64, [],
    ),
    "aov_preset": enum(AOV_PRESETS, "VFX_COMP_STANDARD"),
    "exr_half_float": boolean(True),
    "exr_codec": enum(EXR_CODECS, "DWAA"),
    "comp_target": enum(COMP_SCRIPT_TARGETS, "NUKE"),
    "exr_source_pattern": nullable(text(512)),
    "include_stmap_redistort": boolean(True),
    # Pillar 6: 2.5D Projection, Clean Plate, 3DGS Set Ext, OTIO & Dailies
    "projection_frames": array(integer(-1000000, 1000000), 0, 7, []),
    "projection_images": array(text(512), 0, 7, []),
    "grazing_falloff": number(0.5, 8.0, 2.0),
    "bake_resolution": integer(256, 8192, 2048),
    "clean_plate_paths": array(text(512), 0, 64, []),
    "gsplat_object": nullable(text(64)),
    "proxy_budget_tris": integer(500, 100000, 12000),
    "floater_percentile": number(0.0, 25.0, 2.5),
    "timeline_path": nullable(text(512)),
    "dailies_format": enum(("PNG_SLATE", "REVIEW_HTML", "MP4", "PRORES_MOV"), "PNG_SLATE"),
    "burnin_notes": nullable(text(256)),
    "kitsu_ayon_manifest": boolean(True),
    "vram_budget_gb": number(2.0, 256.0, 16.0),
}, required=("operation",))

# Per-operation required/optional parameter guide used by HELP and semantic validation.
VFX_OP_PARAM_GUIDE = {
    "HELP": {"required": (), "optional": ()},
    "INSPECT": {"required": (), "optional": ("camera_object",)},
    "AUDIT_COLOR": {"required": (), "optional": ()},
    "FIX_COLOR": {"required": (), "optional": ("fix_exr_output", "exr_half_float", "exr_codec")},
    "SET_OCIO_PROFILE": {"required": (), "optional": ("ocio_profile",)},
    "INGEST_PLATE": {"required": ("plate_path",), "optional": ("camera_object", "log_profile", "lut_path", "cdl_slope", "cdl_offset", "cdl_power", "cdl_saturation")},
    "CALIBRATE_MACBETH": {"required": (), "optional": ("macbeth_samples", "plate_path", "macbeth_corners")},
    "SET_OVERSCAN": {"required": (), "optional": ("camera_object", "overscan_percent")},
    "CLEAR_OVERSCAN": {"required": (), "optional": ("camera_object",)},
    "SOLVE_LENS_GRID": {"required": ("grid_observed", "grid_ideal"), "optional": ("stmap_width", "stmap_height", "camera_object")},
    "GENERATE_STMAPS": {"required": (), "optional": ("camera_object", "k1", "k2", "p1", "p2", "principal_offset", "overscan_percent", "stmap_width", "stmap_height", "shot_name", "output_dir", "output_path")},
    "VERIFY_STMAP_ROUNDTRIP": {"required": (), "optional": ("camera_object", "k1", "k2", "p1", "p2", "principal_offset", "overscan_percent", "stmap_width", "stmap_height")},
    "EXPORT_VFX_CAMERA": {"required": (), "optional": ("camera_object", "exchange_target", "export_formats", "frame_start", "frame_end", "subframe_samples", "shutter_angle_deg", "shot_name", "target_objects", "output_dir", "output_path")},
    "SPAWN_LOOKDEV_RIG": {"required": (), "optional": ("camera_object", "rig_scale", "rig_distance")},
    "REMOVE_LOOKDEV_RIG": {"required": (), "optional": ()},
    "BUILD_LOOKDEV_WEDGE": {"required": (), "optional": ("target_object", "turntable_frames", "frame_start", "hdri_paths", "include_wire_clay")},
    "UNCLIP_HDRI": {"required": (), "optional": ("hdri_path", "clip_threshold", "sun_boost", "shot_name", "output_dir")},
    "SETUP_SHADOW_CATCHER_PRO": {"required": (), "optional": ("shadow_catchers", "shadow_tint", "shadow_density", "gi_bounce_gain", "reflection_gain", "ao_strength")},
    "MATCH_PLATE_GRAIN": {"required": (), "optional": ("plate_path", "grain_patch_uv", "grain_strength", "grain_size_px")},
    "TUNE_INTEGRATION": {"required": (), "optional": ("light_wrap_intensity", "light_wrap_radius_px", "black_floor_rgb", "white_ceiling_rgb", "edge_soften_px", "chromatic_aberration")},
    "MANAGE_LAYERS": {"required": (), "optional": ("layer_name", "layer_action", "collection_rules", "light_links")},
    "APPLY_AOV_PRESET": {"required": (), "optional": ("layer_name", "aov_preset", "exr_half_float", "exr_codec")},
    "VALIDATE_AOVS": {"required": (), "optional": ("layer_name",)},
    "EXPORT_COMP_SCRIPT": {"required": (), "optional": ("comp_target", "layer_name", "exr_source_pattern", "plate_path", "include_stmap_redistort", "shot_name", "version", "output_dir", "output_path")},
    "SETUP_PROJECTION": {"required": ("projection_images",), "optional": ("target_object", "camera_object", "projection_frames", "grazing_falloff")},
    "BAKE_PROJECTION": {"required": (), "optional": ("target_object", "bake_resolution", "shot_name", "output_dir", "output_path")},
    "EXTRACT_CLEAN_PLATE": {"required": ("clean_plate_paths",), "optional": ("shot_name", "output_dir", "output_path")},
    "SETUP_GSPLAT_SET_EXT": {"required": (), "optional": ("gsplat_object", "target_object", "proxy_budget_tris", "floater_percentile")},
    "INGEST_TIMELINE": {"required": ("timeline_path",), "optional": ("shot_name", "handles", "fps")},
    "EXPORT_DAILIES": {"required": (), "optional": ("camera_object", "plate_path", "dailies_format", "show_name", "sequence_name", "shot_name", "version", "artist_name", "frame_start", "frame_end", "handles", "fps", "burnin_notes", "kitsu_ayon_manifest", "output_dir", "output_path")},
    "PREFLIGHT_VFX_QUEUE": {"required": (), "optional": ("vram_budget_gb", "layer_name")},
}

VFX_SHOT_SCHEMAS = {"vfx_shot_ops": VFX_SHOT_SCHEMA}
VFX_SHOT_SCENE_KINDS = frozenset({"vfx_shot_ops"})
# Scene-level post-commit live hook: avoids program_commit CUSTOM_WORLD_GRAPH / object_settings KeyError.
VFX_SHOT_MUTATIONS = {
    "vfx_shot_ops": ("scene",),
}
VFX_SHOT_GEOMETRY_KEEPS = frozenset({"vfx_shot_ops"})
VFX_SHOT_NOTES = {
    "vfx_shot_ops": (
        "vfx_shot_ops: Pure-native cross-platform VFX Shot Studio covering OCIO/ACES 2.0 color auditing, "
        "camera log plate ingest + LUT/CDL + Macbeth calibration, native camera overscan + lens-grid calibration + "
        "paired 32-bit STMap EXRs + Nuke/Houdini/Maya/AE camera exchange, LookDev 18%-grey/chrome/Macbeth rig + "
        "clipped-HDRI sun extractor, Shadow Catcher Pro + sampled plate grain + optical light wrap, declarative "
        "VFX View Layers/Holdouts/AOVs + 1-click Nuke .nk / Fusion .comp / Blender beauty-rebuild bridge, "
        "2.5D feathered projection + temporal clean plate + 3DGS shadow-catcher set extension, and OTIO/EDL "
        "shot ingest + OCIO slate/burn-in dailies + VRAM preflight."
    ),
}
