# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``camera_autofocus`` operation, declared for Angelo's shared typed-operation pattern (``wrapped_ops``).
Plain data and pure functions: no Blender. The shared wrapped-operation runner is not built yet
(doc/angelo/wrapped_ops.rst), so today the agent reaches the operator through reviewed Python
(``bpy.ops.angelo.camera_autofocus``, feature_guide); this declaration is registered and checked so the runner takes it
as it lands. Contract: doc/angelo/camera_look.rst, "Autofocus".

Object-level on the camera, a write handle: it changes the camera's depth-of-field settings only (autofocus, its frame
point and rack time, the focus object, and with Off the focus distance it holds). The focusing itself is native and
needs no keyframes; baking keys is the person's step (``angelo.camera_autofocus_bake``) or a script's.

Snapshot shape these functions read (``look_autofocus.state``): ``{"camera", "mode", "use_dof", "point",
"rack_time", "target", "focus_distance", "missed", "focus_animated", "in_graph"}``, the distance read back from the
evaluated camera (``in_graph`` false: the view layer does not show it, so there is no result); ``focus_distance`` is the depth along the view axis, so it is never negative.
"""

MODES = ("SURFACE", "OBJECT", "OFF")
_HANDLE = {"type": "string", "minLength": 0, "maxLength": 63, "default": ""}
PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "mode": {"enum": list(MODES), "default": "SURFACE",
                 "description": "SURFACE: the nearest surface under the frame point, found every frame; OBJECT: "
                                "follow the target object; OFF: stop following and hold the distance in focus now"},
        "point": {"type": "array", "items": {"type": "number", "minimum": -0.5, "maximum": 0.5},
                  "minItems": 2, "maxItems": 2, "default": [0.0, 0.0],
                  "description": "SURFACE: the frame point as offsets from the frame's centre in shares of its width "
                                 "and height ([0, 0] the centre, [0.25, 0] halfway to the right edge)"},
        "rack_time": {"type": "number", "minimum": 0.0, "maximum": 60.0, "default": 0.0,
                      "description": "Seconds the focus takes to cover 95% of a change in the keys "
                                     "angelo.camera_autofocus_bake writes (0: at once); live focus follows at once"},
        "target": dict(_HANDLE, handle={"object_type": None, "role": "read"},
                       description="OBJECT: the object to follow (empty: the camera's focus object)"),
        "camera": dict(_HANDLE, handle={"object_type": "CAMERA", "role": "write"},
                       description="The camera (empty: the scene's)"),
    },
}


def camera_autofocus_checks(parameters, before, after):
    """What the turn's verifier states after the operation: one check per fact, each ``{"name", "passed",
    "detail"}``."""
    mode = parameters.get("mode", "SURFACE")
    checks = [
        {"name": "mode_set", "passed": after.get("mode") == mode,
         "detail": "the camera's focus follows %s" % after.get("mode", "nothing").lower()},
        {"name": "focus_distance_positive", "passed": after.get("focus_distance", 0.0) > 0.0,
         "detail": "in focus at %.3f along the view axis" % after.get("focus_distance", 0.0)},
    ]
    if mode != "OFF":
        checks.append({"name": "depth_of_field_on", "passed": bool(after.get("use_dof")),
                       "detail": "depth of field is %s" % ("on" if after.get("use_dof") else "off")})
    if mode == "SURFACE":
        checks.append({"name": "surface_found", "passed": after.get("in_graph", False) and not after.get("missed", True),
                       "detail": ("no surface under the frame point at this frame: the camera's focus distance is "
                                  "used") if after.get("missed") else "a surface is under the frame point"})
    if mode == "OFF" and before:   # What is true now, at this frame.
        held = before.get("focus_distance", 0.0)
        now = after.get("focus_distance", 0.0)
        kept = abs(now - held) <= 1e-3 * max(held, 1.0)
        checks.append({"name": "focus_held", "passed": kept, "detail": (
            "held at %.3f" % now if kept else "the focus moved from %.3f to %.3f at this frame" % (held, now))})
    if mode == "OFF" and after.get("focus_animated"):   # What can change it: keys in any state count.
        checks.append({"name": "focus_distance_unkeyed", "passed": False,
                       "detail": "the focus distance has keys or a driver (muted ones and an action set aside by "
                                 "Tweak Mode included): they can set the focus instead of the held distance, now "
                                 "or at another frame"})
    return checks


def camera_autofocus_receipt(after):
    """The camera's focus now: names and numbers only."""
    return {key: after.get(key) for key in ("camera", "mode", "point", "rack_time", "target", "focus_distance",
                                            "missed", "focus_animated", "in_graph")}


WRAPPED_OPS = (
    dict(kind="camera_autofocus", operator="angelo.camera_autofocus", source="angelo", target=None, mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False, creates=None,
         mutates={"camera"},
         # Setting the fields costs nothing that grows with the scene; the native pass that follows is one ray per
         # camera per evaluation (doc/angelo/camera_look.rst, "Autofocus", cost).
         input_bound=None,
         job_kind=None,
         checks=camera_autofocus_checks, receipt=camera_autofocus_receipt, guide="camera_autofocus"),
)
