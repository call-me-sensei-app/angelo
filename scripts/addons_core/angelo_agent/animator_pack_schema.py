# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed operation schemas, canonical validators, references, resource overrides & work-count budgets for Animator Pack."""

from .action_schema_types import NULLABLE_POINTER, array, boolean, enum, integer, nullable, number, obj, text
from .animator_leg_antipop_math import (
    CONTACT_MODES,
    DEFAULT_JITTER_DAMP,
    DEFAULT_MAX_DROP_RATIO,
    DEFAULT_MAX_RATIO,
    DEFAULT_SOFT_RATIO,
    KEY_MODES as ANTIPOP_KEY_MODES,
    LEG_SCOPES,
    LIMB_SCOPES,
    MAX_ANTIPOP_FRAMES,
    MAX_DROP_CAP,
    MAX_MAX_RATIO,
    MAX_SOFT_RATIO,
    MIN_MAX_RATIO,
    MIN_SOFT_RATIO,
    OPERATIONS as ANTIPOP_OPERATIONS,
    OUTPUT_MODES as ANTIPOP_OUTPUT_MODES,
    SOLVE_MODES,
)
from .animator_pivot_math import (
    BASE_MOTION_MODES as PIVOT_BASE_MOTION_MODES,
    DEFAULT_SPARSE_SLIP_MM,
    MAX_MULTI_PIVOTS,
    MAX_PIVOT_KEYS,
    MAX_SPARSE_SLIP_MM,
    MIN_SPARSE_SLIP_MM,
    OUTPUT_MODES as PIVOT_OUTPUT_MODES,
    PIVOT_EASES,
    PIVOT_KEY_MODES,
    PIVOT_SPACES,
)
from .animator_path_timing_math import (
    EASE_CHANNEL_SCOPES,
    EASE_PRESET_IDS,
    OVERSHOOT_MODES,
    TRAVEL_FORWARD_AXES,
    TRAVEL_UP_AXES,
    validate_axis_pair,
    validate_custom_bezier,
)
from .animator_sliders_math import SLIDER_MODES

MAX_SPACE_SWITCH_FRAMES = 10000

BONE_MASK_PRESETS = (
    "ALL",
    "UPPER_BODY",
    "LOWER_BODY",
    "ARMS_ONLY",
    "HANDS_ONLY",
    "HEAD_FACE",
    "SPINE_ONLY",
)
SPACE_TYPES = ("WORLD", "ROOT", "BONE", "OBJECT", "CAMERA")
GHOST_MODES = ("WIREFRAME", "SILHOUETTE", "FACES", "POINTS", "BOTH")
HANDLE_SIDES = ("LEFT", "RIGHT")
MOTION_TOOL_OPERATIONS = (
    "TEMP_PIVOT",
    "MULTI_PIVOT_APPLY",
    "MULTI_PIVOT_INSPECT",
    "PIVOT_BANK_SET",
    "PIVOT_BANK_PRESETS",
    "PIVOT_BANK_ROTATE",
    "PIVOT_BANK_REMOVE",
    "XFORM_HOLD",
    "XFORM_TRANSFER",
    "GLOBAL_OFFSET",
    "REPATH_EXTRACT",
    "REPATH_APPLY",
    "MIRROR_ANIMATION",
    "PATH_INSPECT",
    "APPLY_EASE_PRESET",
    "EVEN_SPEED",
    "FACE_TRAVEL",
    "FACE_TRAVEL_RESTORE",
    "KNOT_NUDGE",
    "HANDLE_NUDGE",
    "SPEED_GHOSTS",
    "SELECTION_SET_SAVE",
    "SELECTION_SET_DELETE",
    "SELECTION_SET_SELECT",
    "SELECTION_SET_KEY",
    "SELECTION_SET_RESET",
    "SELECTION_SET_AUTO_HUMANOID",
    "SELECTION_SET_INSPECT",
)
OFFSET_SPACES = ("WORLD", "LOCAL", "CAMERA")
MIRROR_ANIM_MODES = ("MIRROR_CLIP", "MIRROR_L_TO_R", "MIRROR_R_TO_L")
SELECT_SET_MODES = ("REPLACE", "ADD", "TOGGLE")
SELECT_SET_COLORS = ("BLUE", "TEAL", "AMBER", "CORAL", "VIOLET", "GREEN")

ANIM_SPACE_SWITCH_SCHEMA = obj({
    "bone_name": text(63),
    "space_type": enum(SPACE_TYPES, "WORLD"),
    "parent_bone": nullable(text(63)),
    "target": NULLABLE_POINTER,
    "frame_start": integer(-10000, 100000, 1),
    "frame_end": integer(-10000, 100000, 24),
    "frame_step": integer(1, 24, 1),
    "key_location": boolean(True),
    "key_rotation": boolean(True),
    "mask_preset": enum(BONE_MASK_PRESETS, "ALL"),
}, ["bone_name"])

ANIM_RIG_PICKER_BUILD_SCHEMA = obj({
    "include_deform_only": boolean(False),
    "mask_preset": enum(BONE_MASK_PRESETS, "ALL"),
    "ghost_frames": array(integer(-10000, 100000), 0, 24, []),
    "ghost_mode": enum(GHOST_MODES, "WIREFRAME"),
    "color_by_speed": boolean(False),
    "install_overlay": boolean(False),
}, [])

ANIM_LEG_ANTIPOP_SCHEMA = obj({
    "operation": enum(ANTIPOP_OPERATIONS, "APPLY"),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "legs": enum(LEG_SCOPES, "BOTH"),
    "limb_scope": enum(LIMB_SCOPES, "LEGS"),
    "soft_ratio": number(MIN_SOFT_RATIO, MAX_SOFT_RATIO, DEFAULT_SOFT_RATIO),
    "max_ratio": number(MIN_MAX_RATIO, MAX_MAX_RATIO, DEFAULT_MAX_RATIO),
    "strength": number(0.0, 1.0, 1.0),
    "max_pelvis_drop_ratio": number(0.0, MAX_DROP_CAP, DEFAULT_MAX_DROP_RATIO),
    "solve_mode": enum(SOLVE_MODES, "AUTO"),
    "contact_mode": enum(CONTACT_MODES, "AUTO"),
    "output_mode": enum(ANTIPOP_OUTPUT_MODES, "BASE"),
    "key_mode": enum(ANTIPOP_KEY_MODES, "DENSE"),
    "layer_name": nullable(text(63)),
    "pin_boundaries": nullable({"type": "boolean"}),
    "jitter_damp": number(0.0, 1.0, DEFAULT_JITTER_DAMP),
    "pelvis_bone": nullable(text(63)),
    "left_foot_bone": nullable(text(63)),
    "right_foot_bone": nullable(text(63)),
}, [])

ANIM_SLIDERS_SCHEMA = obj({
    "mode": enum(SLIDER_MODES, "TWEEN"),
    "factor": number(-2.0, 2.0, 0.5),
    "bone_names": array(text(63), 0, 64, []),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "include_shape_keys": boolean(True),
    "layer_name": nullable(text(63)),
    "overshoot": boolean(True),
    "frequency": number(0.01, 10.0, 0.25),
    "amplitude": nullable(number(0.0, 100.0)),
    "seed": integer(0, 10000, 0),
    "max_time_shift": number(0.5, 120.0, 12.0),
    "step_frames": integer(1, 12, 1),
}, ["mode"])

ANIM_MOTION_TOOLS_SCHEMA = obj({
    "operation": enum(MOTION_TOOL_OPERATIONS, "GLOBAL_OFFSET"),
    "bone_name": nullable(text(63)),
    "bone_names": array(text(63), 0, 64, []),
    "source": NULLABLE_POINTER,
    "source_bone": nullable(text(63)),
    "curve": NULLABLE_POINTER,
    "frame": nullable(integer(-10000, 100000)),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "frame_step": integer(1, 24, 1),
    "falloff_frames": integer(0, 60, 0),
    "offset_space": enum(OFFSET_SPACES, "WORLD"),
    "pivot_xyz": nullable(array(number(-10000.0, 10000.0), 3, 3)),
    "delta_location": nullable(array(number(-10000.0, 10000.0), 3, 3)),
    "delta_rotation_deg": nullable(array(number(-3600.0, 3600.0), 3, 3)),
    "preserve_sparse_keys": boolean(True),
    "reference_frame": nullable(integer(-10000, 100000)),
    "maintain_offset": boolean(False),
    "key_location": boolean(True),
    "key_rotation": boolean(True),
    "knot_count": integer(2, 32, 6),
    "align_heading": boolean(True),
    "preserve_speed": boolean(True),
    "sync_ik_followers": boolean(True),
    "bank_strength": number(-2.0, 2.0, 0.0),
    "mirror_mode": enum(MIRROR_ANIM_MODES, "MIRROR_CLIP"),
    "cycle_half_offset": boolean(False),
    "ease_preset": enum(EASE_PRESET_IDS, "CUBIC_IN_OUT"),
    "preserve_path_shape": boolean(False),
    "per_segment": nullable({"type": "boolean"}),
    "custom_bezier": nullable(array(number(-4.0, 4.0), 4, 4)),
    "channel_scope": enum(EASE_CHANNEL_SCOPES, "LOCATION"),
    "overshoot_mode": enum(OVERSHOOT_MODES, "CLAMP"),
    "retime_rotation": boolean(False),
    "forward_axis": enum(TRAVEL_FORWARD_AXES, "+Y"),
    "up_axis": enum(TRAVEL_UP_AXES, "+Z"),
    "full_3d": boolean(False),
    "smoothing": integer(0, 6, 1),
    "handle_side": enum(HANDLE_SIDES, "RIGHT"),
    "aligned": boolean(False),
    "ghost_frames": array(integer(-10000, 100000), 0, 24, []),
    "ghost_mode": enum(GHOST_MODES, "WIREFRAME"),
    "ghost_step": integer(1, 24, 4),
    "ghost_use_range": boolean(False),
    "color_by_speed": boolean(True),
    "install_overlay": boolean(False),
    "set_name": nullable(text(48)),
    "select_mode": enum(SELECT_SET_MODES, "REPLACE"),
    "set_color": enum(SELECT_SET_COLORS, "BLUE"),
    "pivots": array(obj({
        "name": nullable(text(32)),
        "bank_name": nullable(text(32)),
        "at": nullable(array(number(-10000.0, 10000.0), 3, 3)),
        "space": enum(PIVOT_SPACES, "WORLD"),
        "axes_deg": nullable(array(number(-3600.0, 3600.0), 3, 3)),
        "ease": enum(PIVOT_EASES, "SMOOTH"),
        "keys": array(obj({
            "frame": integer(-10000, 100000),
            "rotation_deg": array(number(-3600.0, 3600.0), 3, 3),
            "slide": nullable(array(number(-10000.0, 10000.0), 3, 3)),
        }, ["frame", "rotation_deg"]), 2, MAX_PIVOT_KEYS),
    }, ["keys"]), 0, MAX_MULTI_PIVOTS, []),
    "pivot_name": nullable(text(32)),
    "bank_name": nullable(text(32)),
    "pivot_kind": nullable(text(24)),
    "pivot_space": enum(PIVOT_SPACES, "WORLD"),
    "axes_local_deg": nullable(array(number(-3600.0, 3600.0), 3, 3)),
    "keyframe": nullable({"type": "boolean"}),
    "clear_all": boolean(False),
    "base_motion": enum(PIVOT_BASE_MOTION_MODES, "HOLD"),
    "output_mode": enum(PIVOT_OUTPUT_MODES, "BASE"),
    "key_mode": enum(PIVOT_KEY_MODES, "DENSE"),
    "max_slip_mm": number(MIN_SPARSE_SLIP_MM, MAX_SPARSE_SLIP_MM, DEFAULT_SPARSE_SLIP_MM),
    "layer_name": nullable(text(63)),
}, ["operation"])

ANIMATOR_PACK_SCHEMAS = {
    "anim_space_switch": ANIM_SPACE_SWITCH_SCHEMA,
    "anim_rig_picker_build": ANIM_RIG_PICKER_BUILD_SCHEMA,
    "anim_leg_antipop": ANIM_LEG_ANTIPOP_SCHEMA,
    "anim_sliders": ANIM_SLIDERS_SCHEMA,
    "anim_motion_tools": ANIM_MOTION_TOOLS_SCHEMA,
}
ANIMATOR_PACK_MUTATIONS = {
    "anim_space_switch": ("object", "pose", "animation"),
    "anim_rig_picker_build": ("object", "armature"),
    "anim_leg_antipop": ("object", "pose", "animation"),
    "anim_sliders": ("object", "pose", "animation", "shape_keys"),
    "anim_motion_tools": ("scene", "object", "armature", "pose", "animation"),
}
ANIMATOR_PACK_CREATES = {
    "anim_space_switch": ["action_if_absent"],
    "anim_leg_antipop": ["action_if_absent"],
    "anim_motion_tools": ["action_if_absent", "curve_if_repath_extract"],
}
ANIMATOR_PACK_NOTES = {
    "anim_space_switch": (
        "anim_space_switch: zero-pop space switcher on an ARMATURE target's pose bone. Samples exact world-space "
        "pose matrices across [frame_start, frame_end], installs a per-target AngeloSpace_* CHILD_OF constraint "
        "(WORLD, ROOT, BONE, OBJECT, or CAMERA target), pins pre-switch boundary keys at fs-1/fe+1, and re-keys "
        "compensated local transforms so world trajectory pop is < 0.1 mm. Optionally applies a bone mask preset."
    ),
    "anim_rig_picker_build": (
        "anim_rig_picker_build: auto-generates a normalized collision-free 2D front-body Rig Picker layout stored on "
        "the ARMATURE target (filtered by mask_preset/deform flag) and optionally snapshots 3D Speed Ghosts "
        "(WIREFRAME/SILHOUETTE/FACES/POINTS/BOTH, optional color_by_speed velocity tinting). For standalone Speed Ghosts "
        "on any MESH without rebuilding a rig picker, prefer anim_motion_tools operation='SPEED_GHOSTS'."
    ),
    "anim_leg_antipop": (
        "anim_leg_antipop: inspect (INSPECT/LIVE_SOFT_IK_INSPECT, read-only), install C-driver real-time Soft-IK "
        "(LIVE_SOFT_IK_SET/REMOVE, zero Python handlers, scale-invariant), or bake-fix (APPLY) knee/elbow pop & "
        "hyperextension across limb_scope LEGS|ARMS|ALL with mid-clip IK/FK auto-segmentation, optional jitter_damp, "
        "output_mode BASE|OFFSET_LAYER, and key_mode DENSE|KEYFRAMES_ONLY|CURRENT_FRAME."
    ),
    "anim_sliders": (
        "anim_sliders: applies any of 17 Animbot/Animo-grade keyframe sliders (TWEEN, BLEND_NEIGHBOR, BLEND_DEFAULT, "
        "BLEND_EASE, PUSH_PULL, SCALE_LEFT/RIGHT/AVERAGE/DEFAULT, CONNECT_NEIGHBOR, BLEND_INFINITY, SMOOTH_HARSH, "
        "SIMPLIFY_BAKE, TIME_OFFSET, hierarchy-ordered TIME_OFFSET_STAGGER, WAVE_NOISE, EASE_TANGENTS) across Pose "
        "Bones, Objects, and Mesh Shape Keys on the active Blender 5.3 Action Layer & slot."
    ),
    "anim_motion_tools": (
        "anim_motion_tools: pro animator & motion-path toolkit on an ARMATURE or animated OBJECT (MESH/EMPTY/CAMERA). "
        "Read-only: PATH_INSPECT (path length, physical m/s speeds, CV, knots, handles, reversals, backup status), "
        "SELECTION_SET_INSPECT. Path timing & orientation: APPLY_EASE_PRESET (30 presets + custom_bezier [x1,y1,x2,y2] "
        "with x1,x2 in [0,1]; channel_scope defaults to LOCATION; preserve_path_shape=True bakes supersampled arc-length "
        "keys with overshoot_mode CLAMP/EXTEND_TANGENT; per_segment defaults True except GRAVITY_ARC=False), "
        "EVEN_SPEED (constant arc-length speed; per_segment defaults False; optional retime_rotation), "
        "FACE_TRAVEL (auto-orient forward_axis/up_axis along travel tangent, upright or full_3d, signed inward "
        "bank_strength [-2,2], smoothing, Action-bound backup), FACE_TRAVEL_RESTORE (exact curve + static rotation restore), "
        "KNOT_NUDGE & HANDLE_NUDGE (direct 3D knot/Bezier handle edits), SPEED_GHOSTS (standalone Speed Ghosts on any "
        "MESH or ARMATURE skin with ghost_mode/ghost_step/ghost_use_range/color_by_speed). Also TEMP_PIVOT, "
        "MULTI_PIVOT_APPLY (ordered contact pivots via world 'at' or 'bank_name', BASE|OFFSET_LAYER, DENSE|SPARSE_FIT "
        "minimal keys within max_slip_mm), MULTI_PIVOT_INSPECT (read-only sessions + bank + contact presets), "
        "PIVOT_BANK_SET|PRESETS|ROTATE|REMOVE (persistent Pose-Mode pivot bank on one controller), "
        "XFORM_HOLD, XFORM_TRANSFER, GLOBAL_OFFSET, REPATH_EXTRACT, REPATH_APPLY, MIRROR_ANIMATION, SELECTION_SET_*."
    ),
}

_ARMATURE_DATA_OPS = frozenset({
    "SELECTION_SET_SAVE",
    "SELECTION_SET_DELETE",
    "SELECTION_SET_SELECT",
    "SELECTION_SET_RESET",
    "SELECTION_SET_AUTO_HUMANOID",
})
_READ_ONLY_TARGET_OPS = frozenset({"PATH_INSPECT", "SELECTION_SET_INSPECT", "SPEED_GHOSTS", "MULTI_PIVOT_INSPECT"})
_PIVOT_BANK_META_OPS = frozenset({"PIVOT_BANK_SET", "PIVOT_BANK_PRESETS", "PIVOT_BANK_REMOVE"})
_TIMING_RANGE_OPS = frozenset({"APPLY_EASE_PRESET", "EVEN_SPEED", "FACE_TRAVEL", "PATH_INSPECT"})


def animator_pack_resource_overrides(kind, params):
    """Operation-aware mutation families so non-armature animation ops never swap shared Mesh/Camera data."""
    if kind == "anim_leg_antipop":
        op = str(params.get("operation") or "APPLY").upper()
        if op in ("INSPECT", "LIVE_SOFT_IK_INSPECT", "LIVE_SOFT_IK_SET", "LIVE_SOFT_IK_REMOVE"):
            return ["object"]
        return None
    if kind != "anim_motion_tools":
        return None
    op = str(params.get("operation") or "").upper()
    if op in _READ_ONLY_TARGET_OPS or op in _PIVOT_BANK_META_OPS:
        return ["object"]
    if op == "REPATH_EXTRACT":
        return ["scene", "object"]
    if op in _ARMATURE_DATA_OPS:
        return ["object", "armature", "pose"]
    return ["object", "pose", "animation"]


def canonical_anim_space_switch(result, _raw):
    params = result["parameters"]
    if params["frame_end"] < params["frame_start"]:
        raise ValueError("anim_space_switch frame_end must be >= frame_start")
    if (params["frame_end"] - params["frame_start"] + 1) > MAX_SPACE_SWITCH_FRAMES:
        raise ValueError(f"anim_space_switch frame range exceeds {MAX_SPACE_SWITCH_FRAMES} frames")
    if params["space_type"] == "BONE" and not params.get("parent_bone"):
        raise ValueError("anim_space_switch space_type='BONE' requires parent_bone")
    if params["space_type"] == "OBJECT" and not params.get("target"):
        raise ValueError("anim_space_switch space_type='OBJECT' requires target pointer")


def canonical_anim_leg_antipop(result, _raw):
    params = result["parameters"]
    fs = params.get("frame_start")
    fe = params.get("frame_end")
    if fs is not None and fe is not None:
        if fe < fs:
            raise ValueError("anim_leg_antipop frame_end must be >= frame_start")
        if (fe - fs + 1) > MAX_ANTIPOP_FRAMES:
            raise ValueError(f"anim_leg_antipop frame range exceeds {MAX_ANTIPOP_FRAMES} frames")
    if params["max_ratio"] <= params["soft_ratio"]:
        raise ValueError("anim_leg_antipop max_ratio must be > soft_ratio")


def canonical_anim_sliders(result, _raw):
    params = result["parameters"]
    fs = params.get("frame_start")
    fe = params.get("frame_end")
    if fs is not None and fe is not None and fe < fs:
        raise ValueError("anim_sliders frame_end must be >= frame_start")


def canonical_anim_motion_tools(result, _raw):
    params = result["parameters"]
    op = str(params["operation"]).upper()
    fs = params.get("frame_start")
    fe = params.get("frame_end")
    if fs is not None and fe is not None:
        if op in _TIMING_RANGE_OPS:
            if fe <= fs:
                raise ValueError(f"anim_motion_tools {op} requires frame_end > frame_start")
        elif fe < fs:
            raise ValueError("anim_motion_tools frame_end must be >= frame_start")
        if (fe - fs + 1) > MAX_SPACE_SWITCH_FRAMES:
            raise ValueError(f"FRAME_BUDGET_EXCEEDED: frame range exceeds {MAX_SPACE_SWITCH_FRAMES} frames")
    if op == "APPLY_EASE_PRESET" and params.get("custom_bezier") is not None:
        validate_custom_bezier(params["custom_bezier"])
    if op == "FACE_TRAVEL":
        validate_axis_pair(params.get("forward_axis", "+Y"), params.get("up_axis", "+Z"))
    if op in ("KNOT_NUDGE", "HANDLE_NUDGE"):
        if params.get("frame") is None:
            raise ValueError(f"anim_motion_tools {op} requires frame")
        if params.get("delta_location") is None:
            raise ValueError(f"anim_motion_tools {op} requires delta_location [dx, dy, dz]")
    if op == "PIVOT_BANK_SET":
        if not (params.get("pivot_name") or params.get("bank_name") or "").strip():
            raise ValueError("anim_motion_tools PIVOT_BANK_SET requires pivot_name or bank_name")
    if op == "PIVOT_BANK_REMOVE":
        if not (params.get("pivot_name") or params.get("bank_name") or "").strip() and not bool(params.get("clear_all", False)):
            raise ValueError(
                "anim_motion_tools PIVOT_BANK_REMOVE requires pivot_name/bank_name (or explicit clear_all=True)"
            )
    if op == "PIVOT_BANK_ROTATE":
        d_rot = params.get("delta_rotation_deg")
        if d_rot is None or max(abs(float(c)) for c in d_rot) <= 1e-6:
            raise ValueError("anim_motion_tools PIVOT_BANK_ROTATE requires a nonzero delta_rotation_deg [rx, ry, rz]")
    if op == "MULTI_PIVOT_APPLY":
        pivs = params.get("pivots") or ()
        if not pivs:
            raise ValueError("anim_motion_tools MULTI_PIVOT_APPLY requires at least one entry in pivots")
        all_k_frames = []
        for p_idx, pv in enumerate(pivs):
            has_at = pv.get("at") is not None
            has_bn = bool((pv.get("bank_name") or "").strip())
            if has_at == has_bn:
                raise ValueError(
                    f"anim_motion_tools MULTI_PIVOT_APPLY pivots[{p_idx}] must supply exactly one of 'at' or 'bank_name'"
                )
            k_frames = [int(k["frame"]) for k in pv.get("keys", ())]
            if len(k_frames) < 2 or len(set(k_frames)) != len(k_frames):
                raise ValueError(
                    f"anim_motion_tools MULTI_PIVOT_APPLY pivots[{p_idx}] requires >= 2 unique key frames (no duplicate frames)"
                )
            all_k_frames.extend(k_frames)
        rel = max(0, int(params.get("falloff_frames") or 0))
        eff_fs = min(all_k_frames) if fs is None else min(int(fs), min(all_k_frames))
        eff_fe_default = max(all_k_frames) + rel
        eff_fe = eff_fe_default if fe is None else max(int(fe), eff_fe_default)
        if eff_fe < eff_fs:
            raise ValueError("anim_motion_tools frame_end must be >= frame_start")
        if (eff_fe - eff_fs + 1) > MAX_SPACE_SWITCH_FRAMES:
            raise ValueError(
                f"FRAME_BUDGET_EXCEEDED: MULTI_PIVOT_APPLY effective frame range ({eff_fe - eff_fs + 1}) exceeds {MAX_SPACE_SWITCH_FRAMES} frames"
            )
    if op == "XFORM_TRANSFER" and not params.get("source"):
        raise ValueError("anim_motion_tools XFORM_TRANSFER requires source pointer")
    if op == "REPATH_APPLY" and not params.get("curve"):
        raise ValueError("anim_motion_tools REPATH_APPLY requires curve pointer")
    if op in ("SELECTION_SET_SAVE", "SELECTION_SET_DELETE", "SELECTION_SET_SELECT", "SELECTION_SET_KEY", "SELECTION_SET_RESET"):
        if not (params.get("set_name") or "").strip():
            raise ValueError(f"anim_motion_tools {op} requires set_name")


def animator_pack_spec_rules():
    return {
        "anim_space_switch": canonical_anim_space_switch,
        "anim_leg_antipop": canonical_anim_leg_antipop,
        "anim_sliders": canonical_anim_sliders,
        "anim_motion_tools": canonical_anim_motion_tools,
    }


def animator_pack_references(operation):
    kind = operation.get("kind")
    params = operation.get("parameters") or {}
    if kind == "anim_space_switch":
        tgt = params.get("target")
        return [tgt] if tgt else []
    if kind == "anim_motion_tools":
        return [params[key] for key in ("source", "curve") if params.get(key)]
    return []


def animator_pack_work_counts(kind, params, base_counts):
    """Estimate work counts safely for both catalog topology tuples ``(v, e, f)`` and animation count dicts."""
    if not isinstance(base_counts, dict):
        # action_catalog.estimated_work passes a 3-tuple (vertices, edges, faces) — animation ops do not add mesh topology.
        return base_counts
    if kind in ("anim_leg_antipop", "anim_space_switch", "anim_sliders", "anim_motion_tools"):
        op = str(params.get("operation") or "").upper() if kind in ("anim_motion_tools", "anim_leg_antipop") else ""
        if op in (
            "PATH_INSPECT", "SELECTION_SET_INSPECT", "MULTI_PIVOT_INSPECT",
            "PIVOT_BANK_SET", "PIVOT_BANK_PRESETS", "PIVOT_BANK_REMOVE",
            "INSPECT", "LIVE_SOFT_IK_INSPECT", "LIVE_SOFT_IK_SET", "LIVE_SOFT_IK_REMOVE",
        ):
            return dict(base_counts)
        fs = params.get("frame_start")
        fe = params.get("frame_end")
        frames = (int(fe) - int(fs) + 1) if (fs is not None and fe is not None and fe >= fs) else 60
        uses_step = kind == "anim_space_switch" or (kind == "anim_motion_tools" and op == "TEMP_PIVOT")
        step = max(1, int(params.get("frame_step", 1))) if uses_step else 1
        samples = max(1, (frames + step - 1) // step)
        out = dict(base_counts)
        out["frames"] = max(int(out.get("frames", 0)), samples)
        out["keys"] = max(int(out.get("keys", 0)), samples * 4 if op == "FACE_TRAVEL" else samples * 3)
        return out
    return base_counts
