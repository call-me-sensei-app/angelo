# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v3.3.0 expanded safe editable RNA paths & clamps (NO_NUMPY_OK).

Unblocks verified, callback-free Blender 5.3.1 RNA subtrees:
- Cycles settings on Scene, Scene.cycles_curves, World, Light, Material, Object,
- ``Scene.display`` (Workbench / viewport shading) and ``Scene.rigidbody_world``
  (keeping ``PointCache`` and file paths strictly denied),
- ``Object.pose`` / ``Object.animation_visualization`` / ``Object.motion_path``
  (whitelisting ``motion_path`` from the ``*_path`` file-path heuristic),
- a curated allowlist of 62 deterministic, non-UI ``Scene.tool_settings`` paths,
- resource clamps (``SAFE_CYCLES_CLAMPS``) and ``safe_enum_items`` guarding
  against Blender 5.3.1 dynamic-enum ``ReferenceError``.
"""

from . import read_only
from .rna_fields import property_declarations

# New Scene root segments opened in v3.3.0 (to union with rna_rules.SCENE_ROOTS).
SCENE_ROOTS_V330 = frozenset({"cycles_curves"})

# Segments unblocked from the *_path file-path false positive (motion_path is 3D viz, never a file).
UNBLOCKED_SEGMENTS_V330 = frozenset({"motion_path"})

# Structs allowed for controlled traversal in v3.3.0 (PointCache, ToolSettings, RigidBodyWorld,
# MotionPath, AnimData, Library, Image, SequenceEditor, View3DCursor, Preferences, Bone/PoseBone/EditBone stay denied).
UNBLOCKED_STRUCTS_V330 = frozenset({
    "AnimViz",
    "AnimVizMotionPaths",
    "Pose",
    "CyclesRenderSettings",
    "CyclesCurveRenderSettings",
    "CyclesWorldSettings",
    "CyclesVisibilitySettings",
    "CyclesMaterialSettings",
    "CyclesLightSettings",
    "CyclesObjectSettings",
    "AngeloPhysicsSettings",
})

RUNTIME_STRUCT_OWNERS_V330 = {
    "CyclesRenderSettings": "Scene",
    "CyclesCurveRenderSettings": "Scene",
    "CyclesWorldSettings": "World",
    "CyclesVisibilitySettings": "World",
    "CyclesMaterialSettings": "Material",
    "CyclesLightSettings": "Light",
    "CyclesObjectSettings": "Object",
    "AngeloPhysicsSettings": "Object",
}

# Runtime PointerProperty roots that are safe to descend into (only leaves in
# PROVEN_RUNTIME_V330 / ADMITTED_RUNTIME are admitted).
RUNTIME_STRUCT_POINTERS_V330 = frozenset({
    "cycles",
    "cycles_curves",
    "cycles_visibility",
    "angelo_physics",
})

# Verified callback-free Cycles properties per owner (audited against Blender 5.3.1
# cycles/properties.py: zero get/set/update/poll/callable-items callbacks).
CYCLES_CURVES_PLAIN = ("shape", "subdivisions")
CYCLES_WORLD_PLAIN = (
    "is_caustics_light",
    "sampling_method",
    "sample_map_resolution",
    "max_bounces",
    "volume_sampling",
    "volume_interpolation",
    "volume_step_size",
    "use_shadows",
)
CYCLES_WORLD_VISIBILITY_PLAIN = (
    "camera",
    "diffuse",
    "glossy",
    "transmission",
    "shadow",
    "scatter",
)
CYCLES_MATERIAL_PLAIN = (
    "emission_sampling",
    "use_bump_map_correction",
    "volume_sampling",
    "volume_interpolation",
    "volume_step_rate",
)
CYCLES_LIGHT_PLAIN = (
    "max_bounces",
    "use_multiple_importance_sampling",
    "is_portal",
    "is_caustics_light",
)
CYCLES_OBJECT_PLAIN = (
    "use_motion_blur",
    "use_deform_motion",
    "motion_steps",
    "use_camera_cull",
    "use_distance_cull",
    "shadow_terminator_offset",
    "shadow_terminator_geometry_offset",
    "ao_distance",
    "is_caustics_caster",
    "is_caustics_receiver",
)

# Relative paths admitted per ID owner for v3.3.0 runtime PropertyGroups
# (Scene/Object inherit base PROVEN_RUNTIME / GAME_PHYSICS via rna_rules.ADMITTED_RUNTIME).
PROVEN_RUNTIME_BY_OWNER_V330 = {
    "Scene": frozenset("cycles_curves." + name for name in CYCLES_CURVES_PLAIN),
    "World": (frozenset("cycles." + name for name in CYCLES_WORLD_PLAIN)
              | frozenset("cycles_visibility." + name for name in CYCLES_WORLD_VISIBILITY_PLAIN)),
    "Material": frozenset("cycles." + name for name in CYCLES_MATERIAL_PLAIN),
    "Light": frozenset("cycles." + name for name in CYCLES_LIGHT_PLAIN),
    "Object": frozenset("cycles." + name for name in CYCLES_OBJECT_PLAIN),
}

# Flat union of full & owner-prefixed v3.3.0 proven runtime paths (unioned into
# rna_rules.ADMITTED_RUNTIME without creating a top-level import cycle).
PROVEN_RUNTIME_V330 = (
    frozenset("cycles_curves." + n for n in CYCLES_CURVES_PLAIN)
    | frozenset("cycles." + n for n in CYCLES_WORLD_PLAIN)
    | frozenset("world.cycles." + n for n in CYCLES_WORLD_PLAIN)
    | frozenset("cycles_visibility." + n for n in CYCLES_WORLD_VISIBILITY_PLAIN)
    | frozenset("world.cycles_visibility." + n for n in CYCLES_WORLD_VISIBILITY_PLAIN)
    | frozenset("cycles." + n for n in CYCLES_MATERIAL_PLAIN)
    | frozenset("active_material.cycles." + n for n in CYCLES_MATERIAL_PLAIN)
    | frozenset("cycles." + n for n in CYCLES_LIGHT_PLAIN)
    | frozenset("data.cycles." + n for n in CYCLES_LIGHT_PLAIN)
    | frozenset("cycles." + n for n in CYCLES_OBJECT_PLAIN)
)

# Curated 62 deterministic, non-UI Scene.tool_settings properties verified in Blender 5.3.1:
# snapping, proportional edit, mesh select mode, auto-merge, auto-keying, UV sync,
# transform pivot/options, weight normalization, and GP stroke placement.
TOOL_SETTINGS_ALLOWLIST_V330 = frozenset("tool_settings." + name for name in (
    # Mesh selection & auto-merge
    "mesh_select_mode",
    "double_threshold",
    "use_mesh_automerge",
    "use_mesh_automerge_and_split",
    "use_edge_path_live_unwrap",
    # Transform pivot & attribute correction
    "transform_pivot_point",
    "use_transform_pivot_point_align",
    "use_transform_data_origin",
    "use_transform_data_pivot",
    "use_transform_skip_children",
    "use_transform_correct_face_attributes",
    "use_transform_correct_keep_connected",
    "lock_object_mode",
    # Snapping (3D, UV, anim, node)
    "use_snap",
    "snap_elements",
    "snap_elements_base",
    "snap_elements_individual",
    "snap_elements_tool",
    "snap_target",
    "snap_face_nearest_steps",
    "snap_angle_increment_2d",
    "snap_angle_increment_2d_precision",
    "snap_angle_increment_3d",
    "snap_angle_increment_3d_precision",
    "use_snap_align_rotation",
    "use_snap_backface_culling",
    "use_snap_edit",
    "use_snap_nonedit",
    "use_snap_grid_absolute",
    "use_snap_peel_object",
    "use_snap_rotate",
    "use_snap_scale",
    "use_snap_translate",
    "use_snap_selectable",
    "use_snap_self",
    "use_snap_to_same_target",
    "use_snap_uv",
    "snap_uv_element",
    "use_snap_anim",
    "snap_anim_element",
    "use_snap_node",
    # Proportional editing
    "use_proportional_edit",
    "use_proportional_edit_objects",
    "use_proportional_connected",
    "use_proportional_projected",
    "use_proportional_action",
    "use_proportional_fcurve",
    "proportional_edit_falloff",
    "proportional_size",
    "proportional_distance",
    # Auto-keying & animation helpers
    "use_keyframe_insert_auto",
    "auto_keying_mode",
    "keyframe_type",
    "use_keyframe_cycle_aware",
    "use_record_with_nla",
    "lock_markers",
    # UV editing
    "use_uv_select_sync",
    "uv_select_mode",
    "uv_sticky_select_mode",
    "use_uv_select_island",
    # Weight paint & Grease Pencil deterministic settings
    "use_auto_normalize",
    "vertex_group_weight",
))

# Upper resource clamps for Cycles settings (keyed by leaf path suffix).
SAFE_CYCLES_CLAMPS = {
    "cycles.samples": (1, 65536),
    "cycles.preview_samples": (0, 4096),
    "cycles.adaptive_min_samples": (0, 65536),
    "cycles.preview_adaptive_min_samples": (0, 4096),
    "cycles.max_bounces": (0, 128),
    "cycles.diffuse_bounces": (0, 128),
    "cycles.glossy_bounces": (0, 128),
    "cycles.transmission_bounces": (0, 128),
    "cycles.volume_bounces": (0, 128),
    "cycles.transparent_max_bounces": (0, 128),
    "cycles.min_light_bounces": (0, 128),
    "cycles.min_transparent_bounces": (0, 128),
    "cycles.ao_bounces": (0, 16),
    "cycles.ao_bounces_render": (0, 16),
    "cycles.volume_max_steps": (1, 4096),
    "cycles.max_subdivisions": (0, 12),
    "cycles.tile_size": (16, 4096),
    "cycles.sample_map_resolution": (16, 4096),
    "cycles.motion_steps": (1, 32),
    "cycles_curves.subdivisions": (0, 8),
}


def build_admitted_runtime_by_owner(proven_runtime, game_physics):
    """Build frozen owner-keyed admitted runtime property sets (OPUS-18)."""
    return read_only.frozen({
        "Scene": proven_runtime | PROVEN_RUNTIME_BY_OWNER_V330["Scene"],
        "Object": game_physics | PROVEN_RUNTIME_BY_OWNER_V330["Object"],
        "World": PROVEN_RUNTIME_BY_OWNER_V330["World"],
        "Material": PROVEN_RUNTIME_BY_OWNER_V330["Material"],
        "Light": PROVEN_RUNTIME_BY_OWNER_V330["Light"],
    })


def runtime_owner_of(holder_or_rna, path=""):
    """Infer canonical ID owner ('Scene', 'World', 'Material', 'Light', 'Object') for a runtime property check."""
    rna = None
    if holder_or_rna is not None:
        bl_rna = getattr(holder_or_rna, "bl_rna", None)
        # In Blender Python, bpy.types.Struct itself exposes .bl_rna whose identifier is "Struct".
        rna = bl_rna if (bl_rna is not None and getattr(bl_rna, "identifier", None) != "Struct") else holder_or_rna
    if rna is not None:
        ident = getattr(rna, "identifier", None)
        if ident in RUNTIME_STRUCT_OWNERS_V330:
            return RUNTIME_STRUCT_OWNERS_V330[ident]
        for base in _bases(rna):
            bname = getattr(base, "identifier", None)
            if bname in ("Scene", "World", "Material", "Light", "Object"):
                return bname
        if ident:
            return ident
    if path.startswith("world."):
        return "World"
    if path.startswith("active_material."):
        return "Material"
    if path.startswith("data."):
        return "Light"
    if path.startswith("angelo_physics."):
        return "Object"
    return "Scene"


def is_admitted_runtime_for(holder_or_rna, path, by_owner):
    """True only when ``path`` is explicitly admitted for ``holder_or_rna``'s owner type (OPUS-18)."""
    owner = runtime_owner_of(holder_or_rna, path)
    rel = path
    for prefix in ("world.", "active_material.", "data."):
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
            break
    return rel in by_owner.get(owner, frozenset())


def clamp_cycles_value(path, value):
    """Clamp or validate a numeric Cycles setting against SAFE_CYCLES_CLAMPS."""
    key = path
    for prefix in ("world.", "active_material.", "data."):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    bounds = SAFE_CYCLES_CLAMPS.get(key)
    if bounds is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    lo, hi = bounds
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def safe_enum_items(prop, limit=48):
    """Return enum item identifiers, safely catching Blender 5.3.1 ReferenceError."""
    try:
        raw = getattr(prop, "enum_items", ())
        out = []
        for idx, item in enumerate(raw):
            if idx >= limit:
                break
            ident = getattr(item, "identifier", None)
            if isinstance(ident, str):
                out.append(ident)
        return out
    except (ReferenceError, AttributeError, TypeError, ValueError, RuntimeError):
        return []


def _bases(rna):
    while rna is not None:
        yield rna
        rna = getattr(rna, "base", None)


def _screen_path_v330(path, owner_id="Scene", struct=False):
    """Screen a path using v3.3.0 unblocked segments while preserving all safety rules."""
    from . import rna_rules as _rr
    segments = str(path).split(".")
    if segments[0] == "tool_settings":
        return path in TOOL_SETTINGS_ALLOWLIST_V330
    # Replace v3.3.0-unblocked safe segments with harmless placeholders for base screening.
    masked = []
    for seg in segments:
        if seg in UNBLOCKED_SEGMENTS_V330:
            masked.append("v330_" + seg.replace("_path", "_track"))
        else:
            masked.append(seg)
    try:
        _rr.screen_path(".".join(masked), struct=struct)
    except _rr.PropertyPathError:
        return False
    # Explicitly ensure segments still in DENIED_SEGMENTS - UNBLOCKED_SEGMENTS_V330 remain blocked.
    still_denied = _rr.DENIED_SEGMENTS - UNBLOCKED_SEGMENTS_V330
    if any(seg in still_denied for seg in segments):
        return False
    return True


def is_v330_admitted_path(owner_id, rel_path, prop=None):
    """True when ``rel_path`` (relative to ``owner_id``) is admitted under v3.3.0 rules."""
    from . import rna_rules as _rr
    if not rel_path or rel_path.endswith(".name") or rel_path == "name":
        return False
    if owner_id == "Scene":
        root = rel_path.split(".", 1)[0]
        if root not in (_rr.SCENE_ROOTS | SCENE_ROOTS_V330):
            return False
    if not _screen_path_v330(rel_path, owner_id=owner_id, struct=owner_id not in ("Object", "PoseBone")):
        return False
    if prop is None:
        return True
    if prop.type not in _rr.LEAF_TYPES or prop.is_readonly or getattr(prop, "is_hidden", False):
        return False
    if prop.type == "STRING" and getattr(prop, "subtype", "NONE") in _rr.FILE_SUBTYPES:
        return False
    if prop.type == "POINTER":
        if getattr(getattr(prop, "fixed_type", None), "identifier", None) != "Object":
            return False
    dims = tuple(getattr(prop, "array_dimensions", None) or (0, 0, 0))
    if prop.type in {"BOOLEAN", "INT", "FLOAT"} and len(dims) > 1 and dims[1] > 0:
        return False
    if getattr(prop, "is_runtime", False):
        allowed_rt = PROVEN_RUNTIME_BY_OWNER_V330.get(owner_id, frozenset())
        return rel_path in allowed_rt or rel_path in _rr.ADMITTED_RUNTIME
    return True


def writable_settings_v330(rna, owner_id, prefix="", depth=0, max_depth=3, out=None, limit=5000):
    """Walk an RNA struct under v3.3.0 unblocked rules and return safe writable leaf paths."""
    from . import rna_rules as _rr
    out = [] if out is None else out
    denied_structs = _rr.DENIED_STRUCTS - UNBLOCKED_STRUCTS_V330
    for prop in property_declarations(rna).values():
        if len(out) >= limit:
            break
        rel_path = prefix + prop.identifier
        if prop.type == "POINTER" and getattr(prop.fixed_type, "identifier", None) not in (None, "Object", "ID"):
            fixed = prop.fixed_type
            is_id = any(base.identifier == "ID" for base in _bases(fixed))
            is_rt = getattr(prop, "is_runtime", False)
            rt_allowed = (not is_rt) or (prop.identifier in RUNTIME_STRUCT_POINTERS_V330)
            if depth < max_depth and not is_id and rt_allowed and fixed.identifier not in denied_structs:
                if owner_id == "Scene" and depth == 0 and prop.identifier not in (_rr.SCENE_ROOTS | SCENE_ROOTS_V330):
                    continue
                if prop.identifier in (_rr.DENIED_SEGMENTS - UNBLOCKED_SEGMENTS_V330):
                    continue
                writable_settings_v330(fixed, owner_id, rel_path + ".", depth + 1, max_depth, out, limit)
            continue
        if is_v330_admitted_path(owner_id, rel_path, prop):
            entry = {"path": rel_path, "type": prop.type}
            if prop.type == "ENUM":
                entry["items"] = safe_enum_items(prop)
            out.append(entry)
    return out


read_only.seal(
    globals(),
    "PROVEN_RUNTIME_BY_OWNER_V330",
    "SAFE_CYCLES_CLAMPS",
    "RUNTIME_STRUCT_OWNERS_V330",
)
