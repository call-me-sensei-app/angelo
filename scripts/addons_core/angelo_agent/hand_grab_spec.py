# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, canonical validation and helpers for ``hand_grab_prop`` (no bpy).

Shared by the deferred staged action ``hand_grab_prop`` (``action_schemas``,
``action_catalog``) and the read-only RIG solver ``angelo_rig_hand_grab``
(``rig_spec``, ``rig_host``). Pure Python; no Blender imports.
"""

import math
import re

from .action_schema_types import (
    NULLABLE_POINTER, POINTER, array, boolean, enum, integer, nullable, number, obj, text, vector,
)

MODES = ("WRAP", "RESOLVE", "RELEASE")
GRIP_STYLES = ("AUTO", "POWER", "PINCH", "SURFACE")
START_FROM = ("REST", "CURRENT")
HAND_SIDES = ("LEFT", "RIGHT", "BOTH")
DIGIT_ROLES = ("thumb", "index", "middle", "ring", "little")
MAX_PROPS = 8
MAX_LIMITS = 64
MAX_BAKE_FRAMES = 250
MIN_CLEARANCE = -0.25
MAX_CLEARANCE = 2.0
DEFAULT_CLEARANCE = 0.02
MIN_SHELL_THICKNESS = 0.0
MAX_SHELL_THICKNESS = 5.0
DEFAULT_OPEN_SHELL_THICKNESS = 0.35

_SPAN = array(number(-180, 180), 2, 2)
_LIMIT = obj({"bone": text(64), "flex": _SPAN, "spread": _SPAN, "twist": _SPAN}, ["bone"])

HAND_GRAB_PROP_SCHEMA = obj({
    "props": dict(array(POINTER, 0, MAX_PROPS, default=[]), uniqueItems=True),
    "mesh": NULLABLE_POINTER,
    "hand": nullable(text(64)),
    "side": nullable(enum(HAND_SIDES)),
    "thumb": nullable(text(64)),
    "palm_normal": nullable(vector(limit=1000)),
    "mode": enum(MODES, "WRAP"),
    "grip_style": enum(GRIP_STYLES, "AUTO"),
    "start_from": enum(START_FROM, "REST"),
    "digits": nullable(dict(array(enum(DIGIT_ROLES), 1, len(DIGIT_ROLES)), uniqueItems=True)),
    "clearance": number(MIN_CLEARANCE, MAX_CLEARANCE, DEFAULT_CLEARANCE),
    "shell_thickness": nullable(number(MIN_SHELL_THICKNESS, MAX_SHELL_THICKNESS)),
    "spread_to_fit": boolean(True),
    "open_factor": number(0.0, 1.0, 1.0),
    "limits": nullable(array(_LIMIT, 1, MAX_LIMITS)),
    "keyframe": boolean(False),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "frame_step": integer(1, 100, 1),
})


def limits_map(entries):
    """Validate and convert ``[{bone, flex|spread|twist: [lo, hi]}]`` to ``{bone: {axis: [lo, hi]}}``."""
    if entries is None:
        return None
    if isinstance(entries, dict):
        if not all(isinstance(axes, dict) for axes in entries.values()):
            raise ValueError("limits must list 1-%d bones with their ranges" % MAX_LIMITS)
        entries = [dict(axes, bone=bone) for bone, axes in entries.items()]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_LIMITS:
        raise ValueError("limits must list 1-%d bones with their ranges" % MAX_LIMITS)
    out = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("bone"), str) or not 1 <= len(entry["bone"]) <= 64:
            raise ValueError("Each limits entry names its bone: {bone, flex|spread|twist: [low, high]}")
        bone = entry["bone"]
        axes = {k: v for k, v in entry.items() if k != "bone"}
        if not axes or bone in out:
            raise ValueError("Limits for %r: give each bone once, with at least one of flex, spread, twist" % bone[:64])
        out[bone] = {}
        for axis, span in axes.items():
            if axis not in ("flex", "spread", "twist"):
                raise ValueError("A joint limit axis is flex, spread or twist")
            if (not isinstance(span, list) or len(span) != 2
                    or any(isinstance(x, bool) or not isinstance(x, (int, float))
                           or not math.isfinite(x) or not -180 <= x <= 180 for x in span)
                    or span[0] > span[1]):
                raise ValueError("Limit %s of %r must be [low, high] degrees within -180..180, low first"
                                 % (axis, bone[:64]))
            out[bone][axis] = [float(span[0]), float(span[1])]
    return out


def validate_prop_count(props, mode):
    """Shared prop-count admission check for staged actions, RIG tools and the live operator."""
    if len(props) > MAX_PROPS:
        raise ValueError("hand_grab_prop accepts at most %d target props (got %d)" % (MAX_PROPS, len(props)))
    if mode != "RELEASE" and not props:
        raise ValueError("hand_grab_prop requires 1 to %d target prop meshes in %s mode" % (MAX_PROPS, mode))


def validate_bake_range(frame_start, frame_end, frame_step):
    """Shared multi-frame bake range admission check for staged actions and the live operator."""
    if (frame_start is None) != (frame_end is None):
        raise ValueError("Give both frame_start and frame_end for multi-frame baking")
    if frame_start is None:
        return 1
    if frame_step < 1 or frame_step > 100:
        raise ValueError("frame_step (%d) must be within 1..100" % frame_step)
    if frame_start > frame_end:
        raise ValueError("frame_start (%d) must be at most frame_end (%d)" % (frame_start, frame_end))
    count = ((frame_end - frame_start) // frame_step) + 1
    if count > MAX_BAKE_FRAMES:
        raise ValueError("Multi-frame bake spans %d frames; at most %d frames per call" % (count, MAX_BAKE_FRAMES))
    return count


def canonical(result, _raw=None):
    """Cross-field validation for a schema-validated ``hand_grab_prop`` operation, in place."""
    params = result["parameters"]
    target = result["target"]
    mode = params["mode"]
    props = params["props"]
    validate_prop_count(props, mode)
    if target in props:
        raise ValueError("hand_grab_prop props must be target mesh objects, not the armature itself")
    if params["mesh"] is not None and params["mesh"] == target:
        raise ValueError("hand_grab_prop mesh must be a skinned mesh object, not the armature itself")
    if params["hand"] is not None and params["side"] is not None:
        raise ValueError("Give either hand (bone name) or side (LEFT, RIGHT, BOTH), not both")
    if params["palm_normal"] is not None:
        norm = math.sqrt(sum(v * v for v in params["palm_normal"]))
        if norm < 1e-9:
            raise ValueError("palm_normal must be a nonzero direction [x, y, z]")
        params["palm_normal"] = [float(v) / norm for v in params["palm_normal"]]
    if params["limits"] is not None:
        limits_map(params["limits"])
    validate_bake_range(params["frame_start"], params["frame_end"], params["frame_step"])


def prop_references(params):
    """All read-only object handle/alias references declared by ``hand_grab_prop`` parameters."""
    refs = list(params.get("props") or ())
    if params.get("mesh") is not None:
        refs.append(params["mesh"])
    return refs


def keys_animation(params):
    """Whether ``hand_grab_prop`` writes Animation keyframes (requires private Action commit)."""
    return bool(params.get("keyframe") or params.get("frame_start") is not None)


def families(params):
    """Commit mutation families for ``hand_grab_prop``."""
    return ["object", "pose", "animation"] if keys_animation(params) else ["object", "pose"]


def validate_grab_options(args, out):
    """Shared validation of grab options for ``angelo_rig_hand_grab`` (``rig_spec.validate_rig``)."""
    if "mode" in args:
        if args["mode"] not in MODES:
            raise ValueError("mode must be one of: " + ", ".join(MODES))
        out["mode"] = args["mode"]
    if "grip_style" in args:
        if args["grip_style"] not in GRIP_STYLES:
            raise ValueError("grip_style must be one of: " + ", ".join(GRIP_STYLES))
        out["grip_style"] = args["grip_style"]
    if "start_from" in args:
        if args["start_from"] not in START_FROM:
            raise ValueError("start_from must be one of: " + ", ".join(START_FROM))
        out["start_from"] = args["start_from"]
    if "side" in args:
        if args["side"] not in HAND_SIDES:
            raise ValueError("side must be one of: " + ", ".join(HAND_SIDES))
        if "hand" in out:
            raise ValueError("Give either hand or side, not both")
        out["side"] = args["side"]
    if "digits" in args:
        digits = args["digits"]
        if (not isinstance(digits, list) or not 1 <= len(digits) <= len(DIGIT_ROLES)
                or len(set(map(str, digits))) != len(digits) or any(d not in DIGIT_ROLES for d in digits)):
            raise ValueError("digits must list 1-%d distinct of: %s" % (len(DIGIT_ROLES), ", ".join(DIGIT_ROLES)))
        out["digits"] = list(digits)
    if "clearance" in args:
        val = args["clearance"]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not (
                MIN_CLEARANCE <= val <= MAX_CLEARANCE):
            raise ValueError("clearance must be finger radii within %g..%g" % (MIN_CLEARANCE, MAX_CLEARANCE))
        out["clearance"] = float(val)
    if "shell_thickness" in args:
        val = args["shell_thickness"]
        if val is not None:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not (
                    MIN_SHELL_THICKNESS <= val <= MAX_SHELL_THICKNESS):
                raise ValueError("shell_thickness must be finger radii within %g..%g"
                                 % (MIN_SHELL_THICKNESS, MAX_SHELL_THICKNESS))
            out["shell_thickness"] = float(val)
        else:
            out["shell_thickness"] = None
    if "spread_to_fit" in args:
        if type(args["spread_to_fit"]) is not bool:
            raise ValueError("spread_to_fit must be true or false")
        out["spread_to_fit"] = args["spread_to_fit"]
    if "open_factor" in args:
        val = args["open_factor"]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not (0.0 <= val <= 1.0):
            raise ValueError("open_factor must be a number within 0..1")
        out["open_factor"] = float(val)


# Priority 1: terminal side suffix (.L/.R, _L/_R, -L/-R, " L"/" R", .left/.right, optional .001).
_SUFFIX_LEFT = re.compile(r"(?:^|[._\-\s:])(left|l)(?:\.\d{3})?$", re.IGNORECASE)
_SUFFIX_RIGHT = re.compile(r"(?:^|[._\-\s:])(right|r)(?:\.\d{3})?$", re.IGNORECASE)
# Priority 2: explicit word-delimited or CamelCase side tokens (never raw substring like "bright").
_WORD_LEFT = re.compile(r"(?:^|[._\-\s:])left(?:$|[._\-\s:0-9])|(?:^|[._\-\s:])l(?:$|[._\-\s:])", re.IGNORECASE)
_WORD_RIGHT = re.compile(r"(?:^|[._\-\s:])right(?:$|[._\-\s:0-9])|(?:^|[._\-\s:])r(?:$|[._\-\s:])", re.IGNORECASE)
_CAMEL_LEFT = re.compile(r"(?:^|[^A-Za-z]|[a-z])Left(?=$|[^a-z])")
_CAMEL_RIGHT = re.compile(r"(?:^|[^A-Za-z]|[a-z])Right(?=$|[^a-z])")


def _chirality_side(hand):
    """Anatomical handedness from ``(axis x palm_normal) . thumb_side`` when palm_normal is set."""
    palm = getattr(hand, "palm_normal", None)
    skel = getattr(hand, "skeleton", None)
    fingers = getattr(hand, "fingers", None)
    if palm is None or skel is None or not fingers or len(fingers) < 2:
        return None
    axis = hand.axis()
    thumb_side = skel.heads[fingers[0].joints[0]] - skel.heads[fingers[-1].joints[0]]
    cross = (
        float(axis[1] * palm[2] - axis[2] * palm[1]),
        float(axis[2] * palm[0] - axis[0] * palm[2]),
        float(axis[0] * palm[1] - axis[1] * palm[0]),
    )
    dot = cross[0] * float(thumb_side[0]) + cross[1] * float(thumb_side[1]) + cross[2] * float(thumb_side[2])
    norm = math.sqrt(sum(float(v) * float(v) for v in thumb_side))
    if norm < 1e-9 or abs(dot) <= 1e-3 * norm:
        return None
    return "LEFT" if dot < 0.0 else "RIGHT"


def hand_side(hand, all_hands=()):
    """Infer ``'LEFT'`` or ``'RIGHT'`` from terminal suffix, explicit side tokens, or geometry/chirality."""
    name = hand.name
    # 1. Terminal suffix wins unconditionally (e.g. L0_hand.R -> RIGHT, BrightHand.L -> LEFT).
    suf_l = bool(_SUFFIX_LEFT.search(name))
    suf_r = bool(_SUFFIX_RIGHT.search(name))
    if suf_l != suf_r:
        return "LEFT" if suf_l else "RIGHT"
    # 2. Explicit word-delimited or CamelCase tokens (never matches "bright" as "right").
    tok_l = bool(_WORD_LEFT.search(name) or _CAMEL_LEFT.search(name))
    tok_r = bool(_WORD_RIGHT.search(name) or _CAMEL_RIGHT.search(name))
    if tok_l != tok_r:
        return "LEFT" if tok_l else "RIGHT"
    # 3. Geometry fallback: X separation when clear, else anatomical chirality, else raise ambiguous.
    if len(all_hands) >= 2:
        xs = [float(h.wrist[0]) for h in all_hands]
        mean_x = sum(xs) / len(xs)
        if max(xs) - min(xs) > 1e-4 and abs(float(hand.wrist[0]) - mean_x) > 1e-5:
            return "LEFT" if float(hand.wrist[0]) > mean_x else "RIGHT"
        # Equal-X tie: break via anatomical chirality (rotation-invariant).
        ch = _chirality_side(hand)
        if ch is not None:
            return ch
        raise ValueError("Cannot infer LEFT/RIGHT side for ambiguous hand %r; pass hand bone name explicitly"
                         % name[:64])
    if abs(float(hand.wrist[0])) > 1e-5:
        return "LEFT" if float(hand.wrist[0]) > 0.0 else "RIGHT"
    ch = _chirality_side(hand)
    if ch is not None:
        return ch
    raise ValueError("Cannot infer LEFT/RIGHT side for hand %r at X=0; pass hand bone name explicitly" % name[:64])


def select_hands(skins, side=None):
    """Filter ``[HandSkin]`` by optional ``side`` (``LEFT``, ``RIGHT``, ``BOTH`` or None)."""
    if side is None or side == "BOTH":
        return list(skins)
    all_hands = [hs.hand for hs in skins]
    picked = [hs for hs in skins if hand_side(hs.hand, all_hands) == side]
    if not picked:
        raise ValueError("No %s hand found on this armature (detected: %s)"
                         % (side.lower(), ", ".join(h.name[:64] for h in all_hands) or "none"))
    return picked
