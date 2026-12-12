# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure bone-mask/picker/motion-trail math for Animator Tactile Pack (no bpy, no numpy)."""

import json
import math
from types import MappingProxyType

from .action_schema_types import NULLABLE_POINTER, array, boolean, enum, integer, nullable, obj, text

RIG_PICKER_PROP = "angelo_rig_picker_v1"
SPACE_CONSTRAINT_TITLE = "Angelo_SpaceSwitch"

BONE_MASK_PRESETS = (
    "ALL",
    "UPPER_BODY",
    "LOWER_BODY",
    "ARMS_ONLY",
    "HANDS_ONLY",
    "HEAD_FACE",
    "SPINE_ONLY",
)
SPACE_TYPES = ("WORLD", "ROOT", "BONE", "OBJECT")
GHOST_MODES = ("WIREFRAME", "SILHOUETTE", "BOTH")

_REGION_KEYWORDS = MappingProxyType({
    "HEAD": ("head", "neck", "jaw", "eye", "brow", "lid", "lip", "chin", "face", "ear", "hair"),
    "HAND": ("hand", "wrist", "thumb", "index", "middle", "ring", "pinky", "little", "finger", "palm", "metacarp"),
    "ARM": ("shoulder", "clavicle", "collar", "upperarm", "upper_arm", "forearm", "lowerarm", "lower_arm", "arm", "elbow"),
    "SPINE": ("spine", "chest", "torso", "rib", "waist", "abdomen", "pelvis", "hips", "hip", "root"),
    "LEG": ("thigh", "upperleg", "upper_leg", "shin", "calf", "lowerleg", "lower_leg", "knee", "foot", "ankle", "toe", "heel", "leg"),
})


def classify_bone_region(bone_name):
    """Classify a bone name into semantic picker region + side (L/R/C)."""
    low = str(bone_name or "").lower()
    side = "C"
    if any(low.endswith(s) or s in low for s in (".l", "_l", "left")):
        side = "L"
    elif any(low.endswith(s) or s in low for s in (".r", "_r", "right")):
        side = "R"
    for region in ("HAND", "HEAD", "ARM", "LEG", "SPINE"):
        if any(k in low for k in _REGION_KEYWORDS[region]):
            return f"{region}_{side}" if region in ("ARM", "HAND", "LEG") and side in ("L", "R") else region
    return "OTHER"


def filter_bones_by_mask(bone_names, preset="ALL", explicit_bones=None, collection_bones=None):
    """Return ordered list of bone names admitted by a preset, collection, or explicit bone set."""
    all_names = list(bone_names or ())
    if explicit_bones:
        wanted = set(explicit_bones)
        return [b for b in all_names if b in wanted]
    if collection_bones is not None:
        wanted = set(collection_bones)
        return [b for b in all_names if b in wanted]
    if preset == "ALL":
        return all_names

    allowed_regions = {
        "UPPER_BODY": {"HEAD", "SPINE", "ARM_L", "ARM_R", "ARM", "HAND_L", "HAND_R", "HAND"},
        "LOWER_BODY": {"LEG_L", "LEG_R", "LEG"},
        "ARMS_ONLY": {"ARM_L", "ARM_R", "ARM", "HAND_L", "HAND_R", "HAND"},
        "HANDS_ONLY": {"HAND_L", "HAND_R", "HAND"},
        "HEAD_FACE": {"HEAD"},
        "SPINE_ONLY": {"SPINE"},
    }.get(preset, set())

    out = []
    for name in all_names:
        low = name.lower()
        reg = classify_bone_region(name)
        if preset == "LOWER_BODY" and any(k in low for k in ("pelvis", "hips", "hip", "root")):
            out.append(name)
        elif reg in allowed_regions:
            out.append(name)
    return out


def project_rig_picker_layout(bone_rest_heads):
    """Project 3D rest bone head positions into collision-free 2D front-body picker buttons in [0.06, 0.94]^2.

    Input: ``[(bone_name, (x, y, z)), ...]`` (armature local coordinates, +Z up, +X left).
    Output: list of dicts ``{bone, region, u, v}`` sorted top-to-bottom.
    """
    items = [(str(name), (float(p[0]), float(p[1]), float(p[2]))) for name, p in (bone_rest_heads or ())]
    if not items:
        return []
    xs = [p[0] for _, p in items]
    zs = [p[2] for _, p in items]
    min_x, max_x = min(xs), max(xs)
    min_z, max_z = min(zs), max(zs)
    span_x = max(max_x - min_x, 1e-4)
    span_z = max(max_z - min_z, 1e-4)

    buttons = []
    for name, (x, _y, z) in items:
        # Front view faces character: character +X (left side) appears on viewer's right (u > 0.5)
        u = 0.08 + 0.84 * ((x - min_x) / span_x) if (max_x - min_x) > 1e-4 else 0.5
        v = 0.08 + 0.84 * (1.0 - (z - min_z) / span_z) if (max_z - min_z) > 1e-4 else 0.5
        buttons.append({"bone": name, "region": classify_bone_region(name), "u": u, "v": v})

    # Deterministic relaxation pass to prevent overlapping 2D picker buttons
    min_dist = 0.055
    for _ in range(12):
        moved = False
        for i in range(len(buttons)):
            for j in range(i + 1, len(buttons)):
                du = buttons[j]["u"] - buttons[i]["u"]
                dv = buttons[j]["v"] - buttons[i]["v"]
                dist = math.hypot(du, dv)
                if dist < min_dist:
                    if dist < 1e-6:
                        du, dv, dist = 1.0, 0.0, 1.0
                    push = 0.5 * (min_dist - dist)
                    ux, uy = du / dist, dv / dist
                    buttons[i]["u"] = max(0.06, min(0.94, buttons[i]["u"] - ux * push))
                    buttons[i]["v"] = max(0.06, min(0.94, buttons[i]["v"] - uy * push))
                    buttons[j]["u"] = max(0.06, min(0.94, buttons[j]["u"] + ux * push))
                    buttons[j]["v"] = max(0.06, min(0.94, buttons[j]["v"] + uy * push))
                    moved = True
        if not moved:
            break

    for b in buttons:
        b["u"] = round(b["u"], 4)
        b["v"] = round(b["v"], 4)
    buttons.sort(key=lambda b: (b["v"], b["u"], b["bone"]))
    return buttons


def sample_cubic_trail(knot_frames, knot_positions, frame_start, frame_end):
    """Evaluate smooth Catmull-Rom 3D motion trail positions across integer frames."""
    pairs = sorted(zip(knot_frames, knot_positions), key=lambda pair: pair[0])
    if not pairs:
        return []
    frames = [int(f) for f, _ in pairs]
    pts = [(float(p[0]), float(p[1]), float(p[2])) for _, p in pairs]
    n = len(frames)
    out = []
    for f in range(int(frame_start), int(frame_end) + 1):
        if f <= frames[0]:
            out.append((f, pts[0]))
            continue
        if f >= frames[-1]:
            out.append((f, pts[-1]))
            continue
        seg = 0
        while seg + 1 < n and frames[seg + 1] < f:
            seg += 1
        f0, f1 = frames[seg], frames[seg + 1]
        t = (f - f0) / max(1, f1 - f0)
        p0 = pts[max(0, seg - 1)]
        p1 = pts[seg]
        p2 = pts[min(n - 1, seg + 1)]
        p3 = pts[min(n - 1, seg + 2)]
        t2, t3 = t * t, t * t * t
        pos = tuple(
            0.5 * (
                (2.0 * p1[k])
                + (-p0[k] + p2[k]) * t
                + (2.0 * p0[k] - 5.0 * p1[k] + 4.0 * p2[k] - p3[k]) * t2
                + (-p0[k] + 3.0 * p1[k] - 3.0 * p2[k] + p3[k]) * t3
            )
            for k in range(3)
        )
        out.append((f, pos))
    return out


def nudge_trail_knot(knot_positions, knot_index, delta_xyz):
    """Return new knot positions with ``knot_index`` nudged by ``delta_xyz``."""
    pts = [tuple(float(c) for c in p) for p in knot_positions]
    if not (0 <= knot_index < len(pts)):
        raise IndexError("Motion trail knot index out of range")
    dx, dy, dz = float(delta_xyz[0]), float(delta_xyz[1]), float(delta_xyz[2])
    px, py, pz = pts[knot_index]
    pts[knot_index] = (px + dx, py + dy, pz + dz)
    return pts


def serialize_picker_layout(buttons):
    return json.dumps({"version": 1, "buttons": list(buttons)}, sort_keys=True, separators=(",", ":"))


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
    "ghost_frames": array(integer(-10000, 100000), 0, 16, []),
    "ghost_mode": enum(GHOST_MODES, "WIREFRAME"),
    "install_overlay": boolean(False),
}, [])

ANIMATOR_PACK_SCHEMAS = {
    "anim_space_switch": ANIM_SPACE_SWITCH_SCHEMA,
    "anim_rig_picker_build": ANIM_RIG_PICKER_BUILD_SCHEMA,
}
ANIMATOR_PACK_MUTATIONS = {
    "anim_space_switch": ("object", "pose", "animation"),
    "anim_rig_picker_build": ("object", "armature"),
}
ANIMATOR_PACK_CREATES = {
    "anim_space_switch": ["action_if_absent"],
}
ANIMATOR_PACK_NOTES = {
    "anim_space_switch": (
        "anim_space_switch: zero-pop space switcher on an ARMATURE target's pose bone. Samples exact world-space "
        "pose matrices across [frame_start, frame_end], switches/installs the Angelo_SpaceSwitch CHILD_OF constraint "
        "(WORLD, ROOT, BONE, or OBJECT target), and re-keys compensated local transforms so world trajectory pop is "
        "< 0.1 mm. Optionally applies a non-destructive bone mask preset to the Action's F-Curves."
    ),
    "anim_rig_picker_build": (
        "anim_rig_picker_build: auto-generates a normalized collision-free 2D front-body Rig Picker layout stored on "
        "the ARMATURE target (filtered by mask_preset/deform flag) and optionally snapshots 3D onion-skin ghost frames."
    ),
}


def canonical_anim_space_switch(result, _raw):
    params = result["parameters"]
    if params["frame_end"] < params["frame_start"]:
        raise ValueError("anim_space_switch frame_end must be >= frame_start")
    if params["space_type"] == "BONE" and not params.get("parent_bone"):
        raise ValueError("anim_space_switch space_type='BONE' requires parent_bone")
    if params["space_type"] == "OBJECT" and not params.get("target"):
        raise ValueError("anim_space_switch space_type='OBJECT' requires target pointer")


def animator_pack_spec_rules():
    return {"anim_space_switch": canonical_anim_space_switch}


def animator_pack_references(operation):
    if operation.get("kind") != "anim_space_switch":
        return []
    tgt = (operation.get("parameters") or {}).get("target")
    return [tgt] if tgt else []


def animator_pack_work_counts(_kind, _params, base_counts):
    return base_counts
