# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The hand-rigging tools (the RIG family): their schemas and argument checks. No Blender dependency.

Every RIG tool only reads: it measures an armature's hand and the mesh skinned to it, skins candidate poses itself
(``hand_rig``, ``hand_pose``) and draws pictures off-screen (``rig_views``), so the scene, its pose and Undo never
change. A pose the tools solve comes back as ``bone_set`` operations, which the agent applies through a scene
program like any other edit (approval, preview and one Undo step). The workflow guidance is
``agent_guidance.HAND_GUIDANCE`` (doc/angelo/hand_rigging.rst).
"""

import math
import re

from .scene_spec import HANDLE
from . import hand_grab_spec as _grab, read_only

MAX_LIMITS = 64
BONE_NAME = {"type": "string", "minLength": 1, "maxLength": 64}
VIEWS = ("BACK", "PALM", "THUMB_SIDE", "LITTLE_SIDE", "PALM_THUMB")
DEFAULT_VIEWS = ("BACK", "PALM", "THUMB_SIDE", "LITTLE_SIDE")
MAX_SHEETS = 5
_SPAN = {"type": "array", "items": {"type": "number", "minimum": -180, "maximum": 180}, "minItems": 2, "maxItems": 2}
_LIMIT = {"type": "object", "properties": {"bone": BONE_NAME, "flex": _SPAN, "spread": _SPAN, "twist": _SPAN},
          "required": ["bone"], "additionalProperties": False}
_COMMON = {
    "armature": dict(HANDLE),
    "mesh": dict(HANDLE),
    "hand": BONE_NAME,
    "thumb": BONE_NAME,
    "palm_normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
}
_LIMITS = {"type": "array", "items": _LIMIT, "minItems": 1, "maxItems": MAX_LIMITS}
_ANGLE = {"type": "object", "properties": {"bone": BONE_NAME, "flex": {"type": "number", "minimum": -180, "maximum": 180},
                                           "spread": {"type": "number", "minimum": -180, "maximum": 180},
                                           "twist": {"type": "number", "minimum": -180, "maximum": 180}},
          "required": ["bone"], "additionalProperties": False}
_HAND_NOTE = (" armature=rig, mesh=skinned mesh (default: sole mesh using it), hand=hand bone (default: all), "
              "thumb=thumb bone if needed, palm_normal=world palm-out vector only if asked.")


def _tool(name, description, properties, required=("armature",)):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}


RIG_TOOLS = [
    _tool("angelo_rig_hand_inspect",
          "Read-only. Detect each hand by bone layout (not names), joint frames, anatomy checklist, out-of-limit "
          "angles, fused fingers, and weight issues (hard cuts, finger weight behind knuckle, non-arm weights)."
          + _HAND_NOTE + " limits overrides ranges: [{bone, flex|spread|twist:[low,high] deg}].",
          dict(_COMMON, limits=_LIMITS)),
    _tool("angelo_rig_hand_contact",
          "Read-only. Current-pose hand skin contact: neighbor-finger & thumb-finger gaps/depths, fingertip palm "
          "depth, and out-of-limit joints. Uses skin (rest webs excluded)." + _HAND_NOTE,
          dict(_COMMON, limits=_LIMITS)),
    _tool("angelo_rig_hand_range",
          "Read-only. Sweep each hand joint (back, rest, forward) until skin penetrates; returns reach & blocker. "
          "pictures=true adds per-digit sheets (rest/back/half/forward) at view." + _HAND_NOTE
          + " joints restricts bones.",
          dict(_COMMON, limits=_LIMITS, joints={"type": "array", "items": BONE_NAME, "minItems": 1, "maxItems": 20},
               pictures={"type": "boolean"}, view={"type": "string", "enum": list(VIEWS)})),
    _tool("angelo_rig_hand_fist",
          "Read-only solver. Solve a closed fist per hand to joint limits with skin contact (knuckles, middle/end "
          "joints to palm, closed fingers, thumb across index/middle). Returns angles, contacts, and bone_set ops "
          "for one angelo_scene_program. pictures=true adds solved-vs-rest views." + _HAND_NOTE,
          dict(_COMMON, limits=_LIMITS, pictures={"type": "boolean"},
               views={"type": "array", "items": {"type": "string", "enum": list(VIEWS)}, "minItems": 1,
                      "maxItems": len(VIEWS), "uniqueItems": True})),
    _tool("angelo_rig_hand_pose",
          "Read-only solver. Hand pose from anatomical angles (deg from rest: flex->palm, spread->thumb, twist), "
          "independent of bone roll. Unlisted joints stay; unlisted end follows middle; over-limit angles clamp "
          "and report. Returns bone_set ops for one angelo_scene_program & contacts. pictures=true adds pose-vs-rest "
          "views." + _HAND_NOTE,
          dict(_COMMON, limits=_LIMITS, angles={"type": "array", "items": _ANGLE, "minItems": 1, "maxItems": 20},
               pictures={"type": "boolean"},
               views={"type": "array", "items": {"type": "string", "enum": list(VIEWS)}, "minItems": 1,
                      "maxItems": len(VIEWS), "uniqueItems": True}),
          required=("armature", "angles")),
    _tool("angelo_rig_hand_views",
          "Read-only pose-vs-rest hand views (rest defects are mesh, not weight): BACK, PALM, THUMB_SIDE, "
          "LITTLE_SIDE, PALM_THUMB in hand frame. Deep skin interpenetration is red; markers=true marks joints."
          + _HAND_NOTE,
          dict(_COMMON, views={"type": "array", "items": {"type": "string", "enum": list(VIEWS)}, "minItems": 1,
                               "maxItems": len(VIEWS), "uniqueItems": True},
               markers={"type": "boolean"})),
    _tool("angelo_rig_hand_grab",
          "Read-only finger-to-prop skinned-mesh solver. Wraps, resolves or releases fingers/thumb around 1-8 props "
          "(or self mesh) with exact SDF, joint limits and finger separation. Returns per-digit metrics and bone_set "
          "ops for one angelo_scene_program. pictures=true adds solved-vs-rest views." + _HAND_NOTE,
          dict(_COMMON, limits=_LIMITS,
               props={"type": "array", "items": dict(HANDLE), "minItems": 0, "maxItems": _grab.MAX_PROPS,
                      "uniqueItems": True},
               side={"type": "string", "enum": list(_grab.HAND_SIDES)},
               mode={"type": "string", "enum": list(_grab.MODES)},
               grip_style={"type": "string", "enum": list(_grab.GRIP_STYLES)},
               start_from={"type": "string", "enum": list(_grab.START_FROM)},
               digits={"type": "array", "items": {"type": "string", "enum": list(_grab.DIGIT_ROLES)},
                       "minItems": 1, "maxItems": len(_grab.DIGIT_ROLES), "uniqueItems": True},
               clearance={"type": "number", "minimum": _grab.MIN_CLEARANCE, "maximum": _grab.MAX_CLEARANCE},
               shell_thickness={"type": "number", "minimum": _grab.MIN_SHELL_THICKNESS,
                                "maximum": _grab.MAX_SHELL_THICKNESS},
               spread_to_fit={"type": "boolean"},
               open_factor={"type": "number", "minimum": 0.0, "maximum": 1.0},
               pictures={"type": "boolean"},
               views={"type": "array", "items": {"type": "string", "enum": list(VIEWS)}, "minItems": 1,
                      "maxItems": len(VIEWS), "uniqueItems": True})),
]
RIG_NAMES = frozenset(tool["name"] for tool in RIG_TOOLS)
# The RIG tools whose results carry pictures (plan_recovery, providers.tool_content, the controller's view store).
RIG_IMAGE_TOOLS = frozenset({"angelo_rig_hand_range", "angelo_rig_hand_fist", "angelo_rig_hand_pose",
                             "angelo_rig_hand_views", "angelo_rig_hand_grab"})
_HANDLE = re.compile(HANDLE["pattern"])


RIG_PROPERTIES = read_only.frozen({t['name']: list(t['inputSchema']['properties']) for t in RIG_TOOLS})


def validate_rig(name, args):
    """The checked arguments of a RIG tool call (ValueError with the reason)."""
    properties = RIG_PROPERTIES.get(name)   # As registered: a spec's dict changed later reaches no check.
    if properties is None:
        raise ValueError("Unknown hand-rigging tool")
    extra = set(args) - set(properties)
    if extra:
        raise ValueError("%s does not take: %s" % (name, ", ".join(sorted(extra))))
    out = {}
    for key in ("armature", "mesh"):
        if key in args:
            if not isinstance(args[key], str) or not _HANDLE.fullmatch(args[key]):
                raise ValueError("%s must be an observed object handle" % key)
            out[key] = args[key]
    if "armature" not in out:
        raise ValueError("Name the armature (an object handle)")
    for key in ("hand", "thumb"):
        if key in args:
            if not isinstance(args[key], str) or not 1 <= len(args[key]) <= 64:
                raise ValueError("%s must be a bone name of 1-64 characters" % key)
            out[key] = args[key]
    if "palm_normal" in args:
        v = args["palm_normal"]
        if (not isinstance(v, list) or len(v) != 3 or any(isinstance(x, bool) or not isinstance(x, (int, float))
                                                          or not math.isfinite(x) for x in v)
                or math.sqrt(sum(x * x for x in v)) < 1e-9):
            raise ValueError("palm_normal must be a non-zero direction [x, y, z]")
        out["palm_normal"] = [float(x) for x in v]
    if "limits" in args:
        out["limits"] = _limits(args["limits"])
    for key in ("pictures", "markers"):
        if key in args:
            if type(args[key]) is not bool:
                raise ValueError("%s must be true or false" % key)
            out[key] = args[key]
    if "view" in args:
        if args["view"] not in VIEWS:
            raise ValueError("view must be one of: " + ", ".join(VIEWS))
        out["view"] = args["view"]
    if "views" in args:
        views = args["views"]
        if (not isinstance(views, list) or not 1 <= len(views) <= len(VIEWS) or len(set(map(str, views))) != len(views)
                or any(v not in VIEWS for v in views)):
            raise ValueError("views must list 1-%d distinct of: %s" % (len(VIEWS), ", ".join(VIEWS)))
        out["views"] = list(views)
    if "joints" in args:
        joints = args["joints"]
        if (not isinstance(joints, list) or not 1 <= len(joints) <= 20
                or any(not isinstance(j, str) or not 1 <= len(j) <= 64 for j in joints)):
            raise ValueError("joints must list 1-20 bone names")
        out["joints"] = list(dict.fromkeys(joints))
    if "angles" in args:
        out["angles"] = _angles(args["angles"])
    elif name == "angelo_rig_hand_pose":
        raise ValueError("Give angles: [{bone, flex, spread, twist}] in degrees")
    if name == "angelo_rig_hand_grab":
        _grab.validate_grab_options(args, out)
        if "props" in args:
            props = args["props"]
            if (not isinstance(props, list) or len(props) > _grab.MAX_PROPS
                    or any(not isinstance(h, str) or not _HANDLE.fullmatch(h) for h in props)
                    or len(set(props)) != len(props)):
                raise ValueError("props must list up to %d distinct observed object handles" % _grab.MAX_PROPS)
            if out["armature"] in props:
                raise ValueError("props must be target mesh objects, not the armature itself")
            out["props"] = list(props)
        if out.get("mode", "WRAP") != "RELEASE" and not out.get("props"):
            raise ValueError("Give props: 1-%d target prop object handles" % _grab.MAX_PROPS)
    return out


def _angles(value):
    """[{bone, flex, spread, twist}] -> {bone: {axis: degrees}}; an axis left out keeps its current angle. Checked
    arguments are checked again by the host (``rig_host.execute``): the map form is accepted as the list's."""
    if isinstance(value, dict):
        if not all(isinstance(axes, dict) for axes in value.values()):
            raise ValueError("angles must list 1-20 joints: [{bone, flex, spread, twist}] in degrees")
        value = [dict(axes, bone=bone) for bone, axes in value.items()]
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise ValueError("angles must list 1-20 joints: [{bone, flex, spread, twist}] in degrees")
    out = {}
    for entry in value:
        if not isinstance(entry, dict) or not isinstance(entry.get("bone"), str) or not 1 <= len(entry["bone"]) <= 64:
            raise ValueError("Each angles entry names its bone: {bone, flex, spread, twist}")
        axes = {k: v for k, v in entry.items() if k != "bone"}
        if not axes or entry["bone"] in out or set(axes) - {"flex", "spread", "twist"}:
            raise ValueError("Angles for %r: give each bone once, with flex, spread or twist" % entry["bone"][:64])
        for axis, v in axes.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not -180 <= v <= 180:
                raise ValueError("Angle %s of %r must be degrees within -180..180" % (axis, entry["bone"][:64]))
        out[entry["bone"]] = {axis: float(v) for axis, v in axes.items()}
    return out


def _limits(value):
    """[{bone, flex|spread|twist: [low, high]}] -> {bone: {axis: [low, high]}} (hand_rig.limits_for); the map form
    is accepted as the list's (the host checks checked arguments again)."""
    if isinstance(value, dict):
        if not all(isinstance(axes, dict) for axes in value.values()):
            raise ValueError("limits must list 1-%d bones with their ranges" % MAX_LIMITS)
        value = [dict(axes, bone=bone) for bone, axes in value.items()]
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_LIMITS:
        raise ValueError("limits must list 1-%d bones with their ranges" % MAX_LIMITS)
    out = {}
    for entry in value:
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
                    or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not -180 <= x <= 180 for x in span)
                    or span[0] > span[1]):
                raise ValueError("Limit %s of %r must be [low, high] degrees within -180..180, low first"
                                 % (axis, bone[:64]))
            out[bone][axis] = [float(span[0]), float(span[1])]
    return out
