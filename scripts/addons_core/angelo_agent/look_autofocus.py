# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera autofocus: the person's and the agent's way to it (doc/angelo/camera_look.rst, "Autofocus").

The focusing itself is native: after every evaluation Angelo finds the surface under the camera's frame point and
focuses there (``BKE_camera_autofocus.hh``); Cycles and EEVEE read the same distance, and a frame focuses the same
however it is reached. ``angelo.camera_autofocus`` only sets the camera's depth-of-field settings (the mode: the
surface under a frame point, a focus object, or off; the point and the rack time) as one Undo step, and reads the
result back from the evaluated scene. Invoked by a person it is a dialog; the agent runs it from its properties
(``autofocus_ops``). Off keeps the distance in focus at that moment, unless animation sets the focus distance.
Nothing is keyed here: ``angelo.camera_autofocus_bake`` (``look_autofocus_bake``) keys the focus, easing it between
subjects over the rack time, which applies to those keys only.
"""

import bpy

from .look_autofocus_anim import AUTOFOCUS, FOCUS_DISTANCE, can_set
from .ui_text import iface_, n_

TITLE = n_("Camera Autofocus")
WHY = n_("The camera keeps the surface under a point of its frame in focus, every frame")
GLYPH = "autofocus"

MODES = ("SURFACE", "OBJECT", "OFF")
MODE_ITEMS = (
    ("SURFACE", n_("Surface Under Point"), n_("Focus on the nearest surface under a point of the frame")),
    ("OBJECT", n_("Focus Object"), n_("Focus on an object, or a bone of an armature")),
    ("OFF", n_("Off"), n_("Stop following and keep the distance in focus now")),
)
RACK_MAX = 60.0
RACK_WHEN = n_("Rack time is applied when you Bake Autofocus")
RACK_WHY = n_("Seconds the focus takes to cover most of a change in the keys Bake Autofocus writes (0 follows at once)")


class AutofocusError(Exception):
    """A refusal: ``str()`` is the English sentence (logs, the agent's result); ``display()`` translates the
    template at display time. ``code`` is what the agent's operation reports."""

    def __init__(self, template, code="VALIDATION", **fields):
        english = {key: ", ".join(value) if isinstance(value, (list, tuple)) else value
                   for key, value in fields.items()}
        super().__init__(template.format(**english) if fields else template)
        self.template, self.fields, self.code = template, fields, code

    def display(self):
        """The template in the interface's language; a list field (property names) is translated name by name."""
        shown = {key: ", ".join(iface_(item) for item in value) if isinstance(value, (list, tuple)) else value
                 for key, value in self.fields.items()}
        return iface_(self.template, **shown)


NO_CAMERA = n_("Autofocus is a camera's: name a camera or set the scene's")
BAD_MODE = n_("Autofocus is Surface Under Point, Focus Object or Off")
BAD_POINT = n_("The frame point is two offsets from the centre, each from -0.5 to 0.5")
BAD_RACK = n_("The rack time is 0 to 60 seconds")
NO_TARGET = n_("Focus Object needs an object to follow")
SELF_TARGET = n_("A camera cannot focus on itself")
NOT_EDITABLE = n_("{camera}'s camera data cannot be edited in this file")
NOT_IN_LAYER = n_("{camera} is not in this view layer: show it here to focus with it")
KEYED_TOGGLE = n_("{camera}'s autofocus has keys or a driver that can switch it again, so {mode} cannot hold it")
PROJECTION_AXIS = n_("This projection focuses on its view axis")
ANIMATED_FOCUS = n_("Autofocus off on {camera}: its Focus Distance has keys or a driver, which can set the focus "
                     "instead")


def length_text(scene, value):
    """A length in the scene's units, as Blender's fields show it."""
    units = scene.unit_settings
    return bpy.utils.units.to_string(units.system, "LENGTH", value * units.scale_length, precision=3)


def resolve_camera(scene, name, session_uid=0):
    """The camera object with this session id (the panel's Bake button names the camera it shows that way, so a
    linked and a local camera of one name stay apart), else the local object named ``name``, else the scene's
    camera."""
    if session_uid:
        camera = next((obj for obj in bpy.data.objects if obj.session_uid == session_uid), None)
    elif name:
        camera = bpy.data.objects.get(name)
    else:
        camera = scene.camera
    if camera is None or camera.type != "CAMERA":
        raise AutofocusError(NO_CAMERA)
    return camera


def mode_of(camera):
    """``SURFACE``, ``OBJECT`` or ``OFF``, read from the camera's settings."""
    dof = camera.data.dof
    if dof.use_autofocus:
        return "SURFACE"
    return "OBJECT" if dof.focus_object is not None else "OFF"


def state(camera, depsgraph):
    """What the camera focuses on, read back from the evaluated scene (the operation's snapshot)."""
    evaluated = camera.evaluated_get(depsgraph)
    in_graph = evaluated.is_evaluated   # Outside the graph evaluated_get gives the original: no autofocus result.
    dof = evaluated.data.dof   # As evaluated: animation of the settings is included.
    return {"camera": camera.name, "mode": mode_of(evaluated), "use_dof": dof.use_dof, "in_graph": in_graph,
            "point": [round(value, 4) for value in dof.autofocus_point],
            "rack_time": round(dof.autofocus_rack_time, 4),
            "target": dof.focus_object.name if dof.focus_object else None,
            "focus_distance": evaluated.angelo_focus_distance,
            "missed": bool(evaluated.angelo_autofocus_missed) or not in_graph,
            "focus_animated": can_set(camera, FOCUS_DISTANCE)}


# The depth-of-field fields each mode writes, checked for editability before any is written.
WRITTEN_FIELDS = {"OFF": ("use_autofocus", "focus_object", "focus_distance"),
                  "SURFACE": ("use_dof", "autofocus_rack_time", "use_autofocus", "autofocus_point"),
                  "OBJECT": ("use_dof", "autofocus_rack_time", "use_autofocus", "focus_object")}


def apply(scene, camera, mode, point=(0.0, 0.0), rack_time=0.0, target="", depsgraph=None):
    """Sets the camera's autofocus; returns ``state`` after the scene is evaluated again. Refuses before any
    change."""
    if mode not in MODES:
        raise AutofocusError(BAD_MODE)
    if len(point) != 2 or not all(-0.5 <= value <= 0.5 for value in point):
        raise AutofocusError(BAD_POINT)
    if not 0.0 <= rack_time <= RACK_MAX:   # NaN fails too.
        raise AutofocusError(BAD_RACK)
    dof = camera.data.dof
    focus = None
    if mode == "OBJECT":
        focus = bpy.data.objects.get(target) if target else dof.focus_object
        if focus is None:
            raise AutofocusError(NO_TARGET)
        if focus == camera:
            raise AutofocusError(SELF_TARGET)
    if not camera.data.is_editable or any(dof.is_property_readonly(name) for name in WRITTEN_FIELDS[mode]):
        raise AutofocusError(NOT_EDITABLE, camera=camera.name)
    if mode != "OFF" and depsgraph is not None and not camera.evaluated_get(depsgraph).is_evaluated:
        # A camera this view layer does not show has no evaluated result to report or follow here.
        raise AutofocusError(NOT_IN_LAYER, camera=camera.name)
    if can_set(camera, AUTOFOCUS):   # Every mode writes the toggle; keys or a driver on it would switch it again.
        raise AutofocusError(KEYED_TOGGLE, camera=camera.name, mode=(MODE_ITEMS[MODES.index(mode)][1],))
    if mode == "OFF":
        evaluated = camera.evaluated_get(depsgraph) if depsgraph else None
        # Outside the graph there is no autofocus result: the focus object's or the camera's own distance.
        held = (evaluated if evaluated is not None and evaluated.is_evaluated else camera).angelo_focus_distance
        dof.use_autofocus = False
        dof.focus_object = None
        dof.focus_distance = max(held, 0.0)   # Animation, where there is any, sets it again: the report says so.
    else:
        dof.use_dof = True
        dof.autofocus_rack_time = rack_time
        if mode == "SURFACE":
            dof.use_autofocus = True
            dof.autofocus_point = point
        else:
            dof.use_autofocus = False
            dof.focus_object = focus
    if depsgraph is None:
        return None
    depsgraph.update()
    return state(camera, depsgraph)


class ANGELO_OT_camera_autofocus(bpy.types.Operator):
    bl_idname = "angelo.camera_autofocus"
    bl_label = TITLE
    bl_description = WHY
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(name="Focus On", items=MODE_ITEMS, default="SURFACE")
    point: bpy.props.FloatVectorProperty(
        name="Frame Point", size=2, default=(0.0, 0.0), min=-0.5, max=0.5,
        description="The point of the frame whose surface is in focus, from its centre in shares of its width and "
                    "height")
    rack_time: bpy.props.FloatProperty(name="Rack Time", default=0.0, min=0.0, max=RACK_MAX, soft_max=5.0,
                                       subtype="TIME_ABSOLUTE", description=RACK_WHY)
    target: bpy.props.StringProperty(name="Focus Object", default="",
                                     description="The object to follow (Focus Object; empty keeps the camera's)")
    camera: bpy.props.StringProperty(name="Camera", default="", options={"SKIP_SAVE"},
                                     description="The camera (empty: the scene's)")

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, event):
        try:
            camera = resolve_camera(context.scene, self.camera)
        except AutofocusError as error:
            self.report({"ERROR"}, error.display())
            return {"CANCELLED"}
        dof = camera.data.dof
        current = mode_of(camera)
        self.mode = "SURFACE" if current == "OFF" else current
        self.point = tuple(dof.autofocus_point)
        self.rack_time = dof.autofocus_rack_time
        self.target = dof.focus_object.name if dof.focus_object else ""
        return context.window_manager.invoke_props_dialog(self, confirm_text=iface_("Apply"), translate=False)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "mode")
        if self.mode == "SURFACE":
            try:
                camera = resolve_camera(context.scene, self.camera)
                maps_point = camera.data.type in {"PERSP", "ORTHO"}
            except AutofocusError:
                maps_point = True
            row = layout.row()
            row.active = maps_point
            row.prop(self, "point")
            if not maps_point:
                layout.label(text=iface_(PROJECTION_AXIS), icon="INFO", translate=False)
        elif self.mode == "OBJECT":
            layout.prop_search(self, "target", bpy.data, "objects")
        if self.mode != "OFF":
            layout.prop(self, "rack_time")
            layout.label(text=iface_(RACK_WHEN), icon="INFO", translate=False)

    def execute(self, context):
        try:
            camera = resolve_camera(context.scene, self.camera)
            receipt = apply(context.scene, camera, self.mode, tuple(self.point), self.rack_time, self.target,
                            context.evaluated_depsgraph_get())
        except AutofocusError as error:
            self.report({"ERROR"}, error.display())
            return {"CANCELLED"}
        distance = length_text(context.scene, receipt["focus_distance"])
        if receipt["mode"] == "OFF" and receipt["focus_animated"]:
            self.report({"WARNING"}, iface_(ANIMATED_FOCUS, camera=receipt["camera"]))
        elif receipt["mode"] == "OFF":
            self.report({"INFO"}, iface_("Autofocus off on {camera}: focus held at {distance}",
                                         camera=receipt["camera"], distance=distance))
        elif receipt["missed"]:   # And the distance it falls back to (2.2.0 final audit: the miss said none); the
            self.report({"INFO"}, iface_("{camera} focuses at {distance}", camera=receipt["camera"],   # warning last,
                                         distance=distance))   # so the status bar (its last report) shows the miss.
            self.report({"WARNING"}, iface_("{camera} finds no surface under the frame point; its Focus Distance "
                                            "is used until one is there", camera=receipt["camera"]))
        else:
            self.report({"INFO"}, iface_("{camera} focuses at {distance}", camera=receipt["camera"],
                                         distance=distance))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_camera_autofocus,)


def register_feature():
    """The chat bar's + menu entries (Render group, after Camera Look), registered from here so their text and glyphs
    are this module's own constants (called from look_ui.register, with Camera Look)."""
    from . import chat_destinations, look_autofocus_bake
    chat_destinations.register(chat_destinations.Feature(
        "camera_autofocus", TITLE, WHY, glyph=GLYPH, order=26, operator=ANGELO_OT_camera_autofocus.bl_idname,
        owner="look_autofocus", opens="dialog"))
    chat_destinations.register(chat_destinations.Feature(
        "camera_autofocus_bake", look_autofocus_bake.BAKE_TITLE, look_autofocus_bake.BAKE_WHY, glyph="autofocus_bake",
        order=27, operator="angelo.camera_autofocus_bake", owner="look_autofocus", opens=("dialog", "done")))


def unregister_feature():
    """Removes the + menu entries ``register_feature`` added (called from look_ui.unregister)."""
    from . import chat_destinations
    chat_destinations.unregister("camera_autofocus")
    chat_destinations.unregister("camera_autofocus_bake")
