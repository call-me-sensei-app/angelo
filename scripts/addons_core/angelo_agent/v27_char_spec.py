# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v2.7.0 Neural Deformer, Hair/Fur/Feather Grooming & Non-Humanoid Rigging/Locomotion (NO_NUMPY_OK)."""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

from .studios.anyhair.presets import (
    CARD_STYLES as MESH_TO_HAIR_CARD_STYLES,
    FACIAL_PRESETS as MESH_TO_HAIR_FACIAL_PRESETS,
    FACIAL_TOPOLOGY_MODES as MESH_TO_HAIR_FACIAL_TOPO,
    FLOW_PRECISION_MODES as MESH_TO_HAIR_FLOW,
    GROOM_MODES as MESH_TO_HAIR_MODES,
    GROOM_PRESETS as MESH_TO_HAIR_GROOM_PRESETS,
    HAIR_STYLE_PRESETS as MESH_TO_HAIR_STYLE_PRESETS,
    PARTING_MODES as MESH_TO_HAIR_PARTING,
    PREFAB_SCALP_PRESETS,
    SOLVER_BACKENDS as MESH_TO_HAIR_BACKENDS,
    XGEN_PROFILES,
    XGEN_SCALE_MODES,
)

NEURAL_DEFORM_PROP = "angelo_neural_deformer_v1"

NEURAL_OPS = ("TRAIN_FROM_SIM", "EVALUATE_POSE", "EXPORT_WEIGHTS", "EXPORT_ONNX", "EXPORT_HLSL", "INSTALL_LIVE_HOOK", "REMOVE_LIVE_HOOK")
NEURAL_ARCHS = ("RBF_RIDGE", "MLP_2LAYER")
GROOM_TYPES = ("REALISTIC_HAIR", "FUR_COAT", "PROCEDURAL_FEATHERS", "FIT_PREFAB_SCALP", "EXPORT_XGEN")
GROOM_BRUSH_MODES = ("NONE", "COMB", "CUT", "LENGTH", "PUFF")
MESH_TO_HAIR_OUTPUTS = ("CURVES", "HAIR_CARDS", "POLY_CURVE")
MESH_TO_HAIR_CHROMA_MODES = ("AUTO", "FORCE", "OFF")
MESH_TO_HAIR_SHADERS = ("PRINCIPLED_HAIR_HUANG", "PRINCIPLED_HAIR_CHIANG", "ANISOTROPIC_CARD", "NONE")
MESH_TO_HAIR_REGIONS = ("HEAD_HAIR", "MUSTACHE", "BEARD", "STUBBLE", "EYEBROWS")
MESH_TO_HAIR_FACING = ("AUTO", "-Y", "+Y", "+X", "-X")
GROOM_ABC_PRESETS = ("ALEMBIC_YUP_CM", "UE5_ZUP_CM", "BLENDER_ZUP_M")
CREATURE_TYPES = ("QUADRUPED", "ARACHNID", "HEXAPOD", "WINGED_CREATURE", "SERPENTINE")
CREATURE_GAITS = ("WALK", "TROT", "GALLOP", "WING_FLAP", "SLITHER")

NEURAL_DEFORMER_SCHEMA = obj({
    "operation": enum(NEURAL_OPS, "TRAIN_FROM_SIM"),
    "architecture": enum(NEURAL_ARCHS, "MLP_2LAYER"),
    "armature": nullable(text(64)),
    "pose_samples": integer(4, 64, 12),
    "hidden_basis": integer(2, 32, 8),
    "hidden_dim": integer(8, 64, 24),
    "regularization": number(1e-6, 1.0, 1e-3),
    "export_path": nullable(text(512)),
    "pose_vector": nullable(array(number(-6.2832, 6.2832), 1, 64)),
}, required=("operation",))

GROOM_STACK_SCHEMA = obj({
    "groom_type": enum(GROOM_TYPES, "REALISTIC_HAIR"),
    "strand_count": integer(8, 2000, 96),
    "segments_per_strand": integer(4, 24, 10),
    "length": number(0.01, 5.0, 0.35),
    "parting_x": number(-2.0, 2.0, 0.0),
    "clump_strength": number(0.0, 1.0, 0.55),
    "clump_count": integer(2, 64, 10),
    "curl_amplitude": number(0.0, 0.5, 0.02),
    "curl_frequency": number(0.0, 20.0, 3.0),
    "frizz_strength": number(0.0, 0.5, 0.015),
    "cut_mask_noise": number(0.0, 0.9, 0.12),
    "child_multiplier": integer(1, 64, 1),
    "brush_mode": enum(GROOM_BRUSH_MODES, "NONE"),
    "brush_origin": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "brush_direction": array(number(-1.0, 1.0), 3, 3, [0.0, 0.0, -1.0]),
    "brush_radius": number(0.01, 5.0, 0.18),
    "brush_strength": number(0.01, 1.0, 0.65),
    "simulate_dynamics": boolean(False),
    "sim_frames": integer(1, 60, 10),
    "prefab_preset": enum(PREFAB_SCALP_PRESETS, "AUTO"),
    "prefab_resolution": integer(12, 96, 32),
    "facing_axis": enum(MESH_TO_HAIR_FACING, "-Y"),
    "export_xgen_path": nullable(text(512)),
    "xgen_profile": enum(XGEN_PROFILES, "GUIDES"),
    "xgen_scale_mode": enum(XGEN_SCALE_MODES, "SCENE_METERS_TO_CM"),
    "xgen_scale_cm": number(0.01, 10000.0, 100.0),
    "groom_name": text(64, "Angelo_Groom"),
    "seed": integer(0, 100000, 19),
}, required=("groom_type",))

MESH_TO_HAIR_SCHEMA = obj({
    "scalp_object": nullable(text(64)),
    "collision_object": nullable(text(64)),
    "output_mode": enum(MESH_TO_HAIR_OUTPUTS, "CURVES"),
    "chroma_key_mode": enum(MESH_TO_HAIR_CHROMA_MODES, "AUTO"),
    "chroma_key_color": array(number(0.0, 1.0), 4, 4, [0.22, 0.92, 0.22, 1.0]),
    "chroma_key_threshold": number(0.05, 0.9, 0.36),
    "strand_count": nullable(integer(16, 64000)),
    "segments_per_strand": nullable(integer(4, 48)),
    "macro_lock_count": nullable(integer(4, 4096)),
    "child_multiplier": integer(1, 64, 12),
    "clump_strength": number(0.0, 1.0, 0.55),
    "curl_amplitude": number(0.0, 0.25, 0.008),
    "curl_frequency": number(0.0, 20.0, 2.5),
    "frizz_strength": number(0.0, 0.2, 0.005),
    "strand_radius": number(0.0002, 0.02, 0.0018),
    "card_width": number(0.002, 0.15, 0.018),
    "collision_margin": number(0.0, 0.05, 0.003),
    "sample_albedo": boolean(True),
    "despill_strength": number(0.0, 1.0, 0.85),
    "base_color": array(number(0.0, 1.0), 4, 4, [0.18, 0.11, 0.07, 1.0]),
    "hair_shader": enum(MESH_TO_HAIR_SHADERS, "PRINCIPLED_HAIR_HUANG"),
    "simulate_dynamics": boolean(False),
    "sim_frames": integer(1, 60, 8),
    "wind_strength": number(0.0, 20.0, 0.35),
    "keep_isolated_mesh": boolean(False),
    "hide_source_mesh": boolean(False),
    "enable_facial_hair": boolean(False),
    "enabled_regions": nullable(array(enum(MESH_TO_HAIR_REGIONS, "HEAD_HAIR"), 1, 5)),
    "facing_axis": enum(MESH_TO_HAIR_FACING, "AUTO"),
    "reconstruct_dermis": boolean(False),
    "despill_v2": boolean(True),
    "write_ue5_attributes": boolean(True),
    "export_abc_path": nullable(text(512)),
    "export_abc_preset": enum(GROOM_ABC_PRESETS, "ALEMBIC_YUP_CM"),
    "export_abc_cubic": boolean(False),
    "export_groups": nullable(array(integer(0, 4), 1, 5)),
    "ue5_scale": number(0.01, 100.0, 1.0),
    "ue5_offset_cm": array(number(-1e4, 1e4), 3, 3, [0.0, 0.0, 0.0]),
    "solver_backend": enum(MESH_TO_HAIR_BACKENDS, "AUTO"),
    "groom_mode": enum(MESH_TO_HAIR_MODES, "HEAD_HAIR"),
    "groom_preset": nullable(enum(MESH_TO_HAIR_GROOM_PRESETS)),
    "hair_style_preset": enum(MESH_TO_HAIR_STYLE_PRESETS, "DEFAULT"),
    "facial_preset": enum(MESH_TO_HAIR_FACIAL_PRESETS, "SHORT_BEARD"),
    "facial_topology_mode": enum(MESH_TO_HAIR_FACIAL_TOPO, "AUTO"),
    "parting_mode": enum(MESH_TO_HAIR_PARTING, "AUTO"),
    "flow_precision": enum(MESH_TO_HAIR_FLOW, "AUTO"),
    "card_style": enum(MESH_TO_HAIR_CARD_STYLES, "AUTO"),
    "card_triangle_budget": integer(1000, 120000, 16000),
    "card_atlas_resolution": integer(256, 4096, 1024),
    "under_scalp_root_cap": boolean(False),
    "export_xgen_path": nullable(text(512)),
    "xgen_profile": enum(XGEN_PROFILES, "GUIDES"),
    "xgen_scale_mode": enum(XGEN_SCALE_MODES, "SCENE_METERS_TO_CM"),
    "xgen_scale_cm": number(0.01, 10000.0, 100.0),
    "groom_name": text(64, "Angelo_MeshHair"),
    "seed": integer(0, 100000, 19),
})

CREATURE_RIG_SCHEMA = obj({
    "creature_type": enum(CREATURE_TYPES, "QUADRUPED"),
    "gait": enum(CREATURE_GAITS, "WALK"),
    "rig_name": text(64, "Angelo_CreatureRig"),
    "target_mesh": nullable(text(64)),
    "body_length": number(0.2, 20.0, 1.8),
    "body_height": number(0.1, 15.0, 0.95),
    "leg_count": integer(0, 8, 4),
    "generate_walk_cycle": boolean(True),
    "cycle_frames": integer(8, 120, 24),
    "stride_length": number(0.1, 5.0, 0.75),
    "step_height": number(0.02, 2.0, 0.18),
    "terrain_object": nullable(text(64)),
}, required=("creature_type",))

V27_CHAR_SCHEMAS = {
    "neural_deformer_ops": NEURAL_DEFORMER_SCHEMA,
    "groom_stack_ops": GROOM_STACK_SCHEMA,
    "mesh_to_hair_groom": MESH_TO_HAIR_SCHEMA,
    "creature_rig_locomotion": CREATURE_RIG_SCHEMA,
}
V27_CHAR_SCENE_KINDS = frozenset({"creature_rig_locomotion"})
V27_CHAR_MUTATIONS = {
    "neural_deformer_ops": ("object", "mesh"),
    "groom_stack_ops": ("object", "curve", "mesh"),
    "mesh_to_hair_groom": ("object", "curve", "mesh"),
    "creature_rig_locomotion": ("object", "armature"),
}
V27_CHAR_GEOMETRY_KEEPS = frozenset(V27_CHAR_SCHEMAS.keys())
V27_CHAR_NOTES = {
    "neural_deformer_ops": (
        "neural_deformer_ops: trains a compact local PCA + RBF-MLP neural pose-space deformer from "
        "simulated cloth/soft-tissue poses for sub-millisecond evaluation and portable game-engine export."
    ),
    "groom_stack_ops": (
        "groom_stack_ops: builds layered artist grooming (area-weighted roots, parting maps, clump, "
        "curl, frizz, cut mask, and procedural feathers) optionally coupled with dynamic XPBD hair strands."
    ),
    "mesh_to_hair_groom": (
        "mesh_to_hair_groom: converts sculpted or AI-generated hairstyle and beard/facial-hair meshes into "
        "Blender 5.3 volumetric Hair Curves (up to 64k native C++20 strands with scalp binding) or Cards v2 "
        "(VRoid anime 3D blades or MetaHuman alpha strips), with UE5 5um cubic .abc & Maya XGen export."
    ),
    "creature_rig_locomotion": (
        "creature_rig_locomotion: auto-rigs quadrupeds, arachnids, hexapods, winged and serpentine creatures "
        "with BVH terrain-adapting procedural walk/trot cycles and zero foot penetration."
    ),
}


def v27_char_spec_rules():
    def _canon_nd(result, _raw):
        p = result["parameters"]
        if p["operation"] in {"EXPORT_WEIGHTS", "EXPORT_ONNX", "EXPORT_HLSL"} and not p.get("export_path"):
            raise ValueError(f"neural_deformer_ops {p['operation']} requires export_path")

    def _canon_groom(result, _raw):
        p = result["parameters"]
        if p.get("groom_type") == "EXPORT_XGEN":
            ep = p.get("export_xgen_path")
            if not ep or not str(ep).strip().lower().endswith(".abc"):
                raise ValueError("groom_stack_ops EXPORT_XGEN requires export_xgen_path ending with '.abc'")

    def _canon_m2h(result, _raw):
        p = result["parameters"]
        paths = {}
        for key in ("export_abc_path", "export_xgen_path"):
            ep = p.get(key)
            if ep is not None and str(ep).strip():
                if str(p.get("output_mode") or "CURVES").upper() != "CURVES":
                    raise ValueError(f"mesh_to_hair_groom {key} requires output_mode='CURVES'")
                if not str(ep).strip().lower().endswith(".abc"):
                    raise ValueError(f"mesh_to_hair_groom {key} must end with '.abc'")
                paths[key] = str(ep).strip().lower()
        if "export_abc_path" in paths and "export_xgen_path" in paths and paths["export_abc_path"] == paths["export_xgen_path"]:
            raise ValueError("mesh_to_hair_groom export_abc_path and export_xgen_path must be distinct files")

    return {"neural_deformer_ops": _canon_nd, "groom_stack_ops": _canon_groom, "mesh_to_hair_groom": _canon_m2h}


def v27_char_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    if kind == "neural_deformer_ops" and isinstance(p.get("armature"), str) and p["armature"].strip():
        return [p["armature"]]
    if kind == "mesh_to_hair_groom":
        return [p[k] for k in ("scalp_object", "collision_object") if isinstance(p.get(k), str) and p[k].strip()]
    if kind == "creature_rig_locomotion":
        return [p[k] for k in ("terrain_object", "target_mesh") if isinstance(p.get(k), str) and p[k].strip()]
    return []
