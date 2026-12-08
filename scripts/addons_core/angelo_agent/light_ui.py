# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Rig, the light list and their chat-bar rows (doc/angelo/light_tools.rst).

* ``angelo.light_rig``: role lights (key, fill, rim, back, top) around the subject as the scene's camera sees it
  (``light_system.rig``); the agent's ``light_rig`` (``light_sky_ops``).
* ``angelo.light_adjust``: one change to one light: on, off, solo, power in stops, colour temperature
  (``light_system.adjust``); the light list's buttons and the agent's ``light_adjust``.
* ``angelo.light_list``: the Lights card (``light_card``), every light and the World in one list.
Light Place (``light_place_tool``) is registered here too, with the + menu's rows in the Render group.
"""

import json

import bpy

from . import light_owner, light_place_tool, light_spec, light_system
from .ui_text import iface_, n_, rpt_

RIG_TITLE = n_("Light Rig")
RIG_WHY = n_("Key, fill and rim lights around the subject, placed for the camera")
LIST_TITLE = n_("Lights", "Angelo")   # Blender's own "Lights" would otherwise win in nine languages.
LIST_WHY = n_("Every light in one list: solo, turn off, power and color")
ROLE_ITEMS = (("KEY", n_("Key", "Angelo"), n_("The main light, to one side of the camera")),
              ("FILL", n_("Fill", "Angelo"), n_("Softens the key's shadows from the other side")),
              ("RIM", n_("Rim", "Angelo"), n_("Behind and to one side: a bright edge on the silhouette")),
              ("BACK", n_("Back", "Angelo"), n_("Behind and above: lifts the subject off the background")),
              ("TOP", n_("Top", "Angelo"), n_("Overhead and soft")))
SIDE_ITEMS = (("AUTO", n_("Usual Side"), n_("Each role's usual side")), ("LEFT", n_("Camera Left"), ""),
              ("RIGHT", n_("Camera Right"), ""))
TYPE_ITEMS = (("AREA", n_("Area", "Angelo"), ""), ("SPOT", n_("Spot", "Angelo"), ""),
              ("POINT", n_("Point", "Angelo"), ""))
ACTION_ITEMS = tuple((name, name.title(), "") for name in ("ON", "OFF", "SOLO", "STOPS", "TEMPERATURE", "USE"))
GOBO_ITEMS = (("NONE", n_("None", "Angelo"), ""), ("WINDOW", n_("Window", "Angelo"), n_("Four panes and their frame")),
              ("BLINDS", n_("Blinds", "Angelo"), n_("Slats")), ("LEAVES", n_("Leaves", "Angelo"), n_("Foliage")),
              ("DAPPLE", n_("Dapple", "Angelo"), n_("Light through a canopy")),
              ("BREAKUP", n_("Breakup", "Angelo"), n_("Soft, uneven light")))
IES_ITEMS = (("NONE", n_("None", "Angelo"), ""), ("DOWNLIGHT", n_("Downlight", "Angelo"), n_("A 35° beam")),
             ("NARROW", n_("Narrow Spot", "Angelo"), n_("An 8° beam")),
             ("BATWING", n_("Wall Wash", "Angelo"), n_("Brightest 40° off its axis")),
             ("FLOOD", n_("Flood", "Angelo"), n_("Wide and even")))


def subjects(context, names):
    scene = context.scene
    if names:
        found = [scene.objects.get(name) for name in names]
        missing = [name for name, obj in zip(names, found) if obj is None]
        if missing:
            raise light_spec.LightError("no object %s in this scene" % ", ".join(map(repr, missing)),
                                        code="NOT_FOUND")
        return found
    from . import card_scene   # The selection of the scene it lights, never the window's other scene's.
    chosen = [o for o in card_scene.resolve(context).selected() if o.type not in {"LIGHT", "CAMERA"}]
    if chosen:
        return chosen
    return [o for o in scene.objects if o.type == "MESH" and not o.hide_render and o.visible_get()
            and not o.hide_select]



def shown(error):
    """A refusal as the person reads it: its template translated when it has one (``LightError``); the agent reads
    the same reason in the report."""
    template = getattr(error, "template", None)
    return rpt_(template, **error.fields) if template else str(error)

class ANGELO_OT_light_rig(bpy.types.Operator):
    bl_idname = "angelo.light_rig"
    bl_label = RIG_TITLE
    bl_description = RIG_WHY
    bl_options = {"REGISTER", "UNDO"}

    roles: bpy.props.EnumProperty(name="Roles", items=ROLE_ITEMS, options={"ENUM_FLAG"},
                                  default={"KEY", "FILL", "RIM"}, translation_context="Angelo")
    side: bpy.props.EnumProperty(name="Side", items=SIDE_ITEMS, default="AUTO",
                                 description="Where the key (and a single role) comes from, as the camera sees it")
    light_type: bpy.props.EnumProperty(name="Type", items=TYPE_ITEMS, default="AREA", translation_context="Angelo")
    subjects: bpy.props.StringProperty(name="Subjects", default="", options={"SKIP_SAVE"},
                                       description="JSON list of object names (empty: the selection, else every "
                                                   "visible mesh)")
    key_irradiance: bpy.props.FloatProperty(name="Key Light", default=3.0, min=0.001,
                                            max=10000.0, description="W/m² from the key on the subject")
    temperature: bpy.props.FloatProperty(name="Temperature", default=0.0, min=0.0, max=20000.0,
                                         description="Kelvin for every rig light (0: white)")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        try:
            light_owner.guard(scene)   # Before the first read through a name an add-on could take (update, below).
            context.view_layer.update()   # World matrices of objects a script just made (the camera, the subject).
            if scene.camera is None:
                raise light_spec.LightError("a rig is placed for the scene's camera: add one or set it")
            names = json.loads(self.subjects) if self.subjects else []
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                raise light_spec.LightError("subjects is a JSON list of object names")
            roles = [role for role in light_spec.ROLE_ORDER if role in self.roles]
            if not roles:
                raise light_spec.LightError("choose at least one role")
            key_side = None if self.side == "AUTO" else self.side
            opposite = {"LEFT": "RIGHT", "RIGHT": "LEFT"}
            pairs = []
            for role in roles:   # A stated side is the key's: fill opposite it, rim behind on the fill's side.
                side = light_spec.DEFAULT_SIDE[role] if key_side is None else (
                    key_side if role in {"KEY", "BACK", "TOP"} or len(roles) == 1 else opposite[key_side])
                pairs.append((role, side))
            receipt = light_system.rig(scene, pairs, subjects(context, names),
                                       tuple(scene.camera.matrix_world.translation), self.key_irradiance,
                                       self.light_type, self.temperature or None)
        except (light_spec.LightError, ValueError) as error:
            self.report({"ERROR"}, shown(error))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("{count} lights placed for the camera", count=len(receipt["lights"])))
        return {"FINISHED"}


class ANGELO_OT_light_adjust(bpy.types.Operator):
    bl_idname = "angelo.light_adjust"
    bl_label = n_("Adjust Light")
    bl_description = n_("Turn a light on or off, solo it, or change its power or color")
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    light: bpy.props.StringProperty(name="Light")
    action: bpy.props.EnumProperty(name="Action", items=ACTION_ITEMS, default="SOLO")
    value: bpy.props.FloatProperty(name="Value", default=0.0, description="Stops, or Kelvin (0: no temperature)")

    def execute(self, context):
        try:
            light_system.adjust(context.scene, self.light, self.action,
                                self.value if self.action in {"STOPS", "TEMPERATURE"} else None)
        except light_spec.LightError as error:
            self.report({"ERROR"}, shown(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_light_shape(bpy.types.Operator):
    bl_idname = "angelo.light_shape"
    bl_label = n_("Shape Light")
    bl_description = n_("A pattern in front of a light (gobo, every engine) or an IES profile (Cycles)")
    bl_options = {"REGISTER", "UNDO"}

    light: bpy.props.StringProperty(name="Light", default="")
    gobo: bpy.props.EnumProperty(name="Pattern", items=GOBO_ITEMS, default="NONE", translation_context="Angelo")
    ies: bpy.props.EnumProperty(name="IES Profile", items=IES_ITEMS, default="NONE", translation_context="Angelo")

    def execute(self, context):
        from . import light_shape
        try:
            light_shape.set_gobo(context.scene, self.light, self.gobo)
            cycles_only = light_shape.set_ies(context.scene, self.light, self.ies)
        except light_spec.LightError as error:
            self.report({"ERROR"}, shown(error))
            return {"CANCELLED"}
        if cycles_only and context.scene.render.engine != "CYCLES":
            self.report({"WARNING"}, iface_("The IES profile shows in Cycles; EEVEE draws the light unshaped"))
        return {"FINISHED"}


class ANGELO_OT_light_list(bpy.types.Operator):
    bl_idname = "angelo.light_list"
    bl_label = LIST_TITLE
    bl_description = LIST_WHY
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def invoke(self, context, event):
        """The Lights card; it changes nothing until a row's button runs ``light_system.adjust``."""
        from . import card_host, card_scene, light_card
        if not card_host.is_active("light_list"):
            card_host.request(light_card.LightCard(), scope=card_scene.resolve(context))   # The lights of one scene.
            card_host.pump(lambda: True)
        return {"CANCELLED"}

    def execute(self, context):
        return self.invoke(context, None)


CLASSES = (light_place_tool.ANGELO_OT_light_place, ANGELO_OT_light_rig, ANGELO_OT_light_adjust,
           ANGELO_OT_light_shape, ANGELO_OT_light_list)
FEATURE_IDS = ("light_place", "light_list")


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The + menu's Render group, after Sky and Sun.
        "light_place", light_place_tool.TITLE, light_place_tool.WHY, glyph="light_place", order=27,
        operator=light_place_tool.ANGELO_OT_light_place.bl_idname, owner="light_ui", opens="tool"))
    chat_destinations.register(chat_destinations.Feature(
        "light_list", LIST_TITLE, LIST_WHY, glyph="light_list", order=28,
        operator=ANGELO_OT_light_list.bl_idname, owner="light_ui", opens="card"))


def unregister():
    from . import chat_destinations
    for feature_id in FEATURE_IDS:
        chat_destinations.unregister(feature_id)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
