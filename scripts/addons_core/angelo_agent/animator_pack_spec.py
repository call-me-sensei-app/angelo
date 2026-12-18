# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure bone-mask/picker/motion-trail math for Animator Tactile Pack (no bpy, no numpy)."""

import json
import math
import re
from types import MappingProxyType

from .animator_pack_schema import (
    ANIM_LEG_ANTIPOP_SCHEMA,
    ANIM_MOTION_TOOLS_SCHEMA,
    ANIM_RIG_PICKER_BUILD_SCHEMA,
    ANIM_SLIDERS_SCHEMA,
    ANIM_SPACE_SWITCH_SCHEMA,
    ANIMATOR_PACK_CREATES,
    ANIMATOR_PACK_MUTATIONS,
    ANIMATOR_PACK_NOTES,
    ANIMATOR_PACK_SCHEMAS,
    BONE_MASK_PRESETS,
    GHOST_MODES,
    MAX_SPACE_SWITCH_FRAMES,
    MIRROR_ANIM_MODES,
    MOTION_TOOL_OPERATIONS,
    OFFSET_SPACES,
    SELECT_SET_COLORS,
    SELECT_SET_MODES,
    SPACE_TYPES,
    animator_pack_references,
    animator_pack_resource_overrides,
    animator_pack_spec_rules,
    animator_pack_work_counts,
    canonical_anim_leg_antipop,
    canonical_anim_motion_tools,
    canonical_anim_sliders,
    canonical_anim_space_switch,
)

RIG_PICKER_PROP = "angelo_rig_picker_v1"
SPACE_CONSTRAINT_TITLE = "Angelo_SpaceSwitch"
SPACE_CONSTRAINT_PREFIX = "AngeloSpace_"

_TOKEN_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")

# Multi-character safe substrings (never false-positive inside unrelated bone names) + whole-token short keywords.
_REGION_KEYWORDS = MappingProxyType({
    "HEAD": ("head", "neck", "jaw", "eye", "brow", "lid", "lip", "chin", "face", "ear", "hair",
             "頭", "首", "目", "両目", "顔", "眉", "口", "髪"),
    "HAND": ("hand", "wrist", "thumb", "index", "middle", "ring", "pinky", "little", "finger", "palm", "metacarp",
             "手首", "親指", "人指", "中指", "薬指", "小指", "手先"),
    "ARM": ("shoulder", "clavicle", "collar", "upperarm", "upper_arm", "forearm", "lowerarm", "lower_arm", "arm", "elbow",
            "肩", "腕", "ひじ", "肘", "手捩", "腕捩"),
    "SPINE": ("spine", "chest", "torso", "rib", "waist", "abdomen", "pelvis", "hips", "hip", "root",
              "上半身", "下半身", "腰", "センター", "グルーブ", "全ての親"),
    "LEG": ("thigh", "upperleg", "upper_leg", "shin", "calf", "lowerleg", "lower_leg", "knee", "foot", "ankle", "toe", "heel", "leg",
            "足首", "足", "ひざ", "膝", "つま先", "踵", "かかと"),
})

# Short English tokens that must match as whole word tokens (e.g., "ear" must not match "forearm.R").
_WHOLE_TOKEN_ONLY = frozenset({"ear", "eye", "lid", "lip", "jaw", "arm", "leg", "hip", "rib", "toe"})

# Japanese compound checks ordered from most specific (足首/手首) to general (首) so "左足首" never matches "首"->HEAD.
_JP_REGION_RULES = (
    ("HAND", ("手首", "親指", "人指", "中指", "薬指", "小指", "手先")),
    ("LEG", ("足首", "つま先", "ひざ", "膝", "踵", "かかと", "足")),
    ("ARM", ("手捩", "腕捩", "ひじ", "肘", "肩", "腕")),
    ("SPINE", ("上半身", "下半身", "全ての親", "センター", "グルーブ", "腰")),
    ("HEAD", ("両目", "頭", "首", "目", "顔", "眉", "口", "髪")),
)


def _ascii_tokens(text):
    return [t.lower() for t in _TOKEN_RE.findall(str(text or ""))]


def _detect_side(text):
    raw = str(text or "")
    low = raw.lower()
    if "左" in raw:
        return "L"
    if "右" in raw:
        return "R"
    tokens = _ascii_tokens(raw)
    if "left" in tokens or low.endswith((".l", "_l", "-l", " l")) or low.startswith(("l_", "l.", "l-")):
        return "L"
    if "right" in tokens or low.endswith((".r", "_r", "-r", " r")) or low.startswith(("r_", "r.", "r-")):
        return "R"
    # Check standalone L/R tokens (e.g., "arm_L_001" -> ["arm", "l", "001"]).
    for tok in reversed(tokens):
        if tok == "l":
            return "L"
        if tok == "r":
            return "R"
    return "C"


def _match_region_text(raw):
    if not raw:
        return None
    for region, jp_keys in _JP_REGION_RULES:
        if any(k in raw for k in jp_keys):
            return region
    low = raw.lower()
    tokens = set(_ascii_tokens(raw))
    # Check ARM before HEAD and HAND/LEG before HEAD so compound names like "forearm" or "foot" win cleanly.
    for region in ("HAND", "LEG", "ARM", "SPINE", "HEAD"):
        for k in _REGION_KEYWORDS[region]:
            if any(ord(ch) > 127 for ch in k):
                continue
            if k in _WHOLE_TOKEN_ONLY:
                if k in tokens:
                    return region
            elif k in low:
                return region
    return None


def classify_bone_region(bone_name, role=None):
    """Classify a bone name (English, Japanese MMD, or canonical role hint) into semantic picker region + side (L/R/C)."""
    if role:
        rside = _detect_side(role)
        if rside == "C":
            rside = _detect_side(bone_name)
        reg = _match_region_text(str(role))
        if reg is not None:
            return f"{reg}_{rside}" if reg in ("ARM", "HAND", "LEG") and rside in ("L", "R") else reg
    raw = str(bone_name or "")
    side = _detect_side(raw)
    reg = _match_region_text(raw)
    if reg is not None:
        return f"{reg}_{side}" if reg in ("ARM", "HAND", "LEG") and side in ("L", "R") else reg
    return "OTHER"


def filter_bones_by_mask(bone_names, preset="ALL", explicit_bones=None, collection_bones=None, bone_roles=None):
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

    roles_map = bone_roles or {}
    out = []
    for name in all_names:
        low = name.lower()
        reg = classify_bone_region(name, role=roles_map.get(name))
        if preset == "LOWER_BODY" and any(k in low or k in name for k in ("pelvis", "hips", "hip", "root", "下半身", "腰", "センター", "全ての親")):
            out.append(name)
        elif reg in allowed_regions:
            out.append(name)
    return out


def project_rig_picker_layout(bone_rest_heads, bone_roles=None):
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

    roles_map = bone_roles or {}
    buttons = []
    for name, (x, _y, z) in items:
        # Front view faces character: character +X (left side) appears on viewer's right (u > 0.5)
        u = 0.08 + 0.84 * ((x - min_x) / span_x) if (max_x - min_x) > 1e-4 else 0.5
        v = 0.08 + 0.84 * (1.0 - (z - min_z) / span_z) if (max_z - min_z) > 1e-4 else 0.5
        buttons.append({"bone": name, "region": classify_bone_region(name, role=roles_map.get(name)), "u": u, "v": v})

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
                        ux, uy = 1.0, 0.0
                        push = 0.5 * min_dist
                    else:
                        ux, uy = du / dist, dv / dist
                        push = 0.5 * (min_dist - dist)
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
