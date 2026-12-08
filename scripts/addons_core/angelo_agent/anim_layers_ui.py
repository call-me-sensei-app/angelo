# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Animation Layers panel and its operators: the active object's layers, top layer first, each with mute, solo
and influence; the active one is keyed into and shown by the Dope Sheet and Graph Editor. Every button is one Undo
step. The panel sits in the 3D view's sidebar (Animation tab), the Dope Sheet's (Action tab) and the Graph
Editor's (F-Curve tab); the chat bar's + menu (Rig > Animation Layers) opens the 3D view's. The agent runs the same
implementation through ``angelo.anim_layer`` (``anim_layers.run``). Contract: doc/angelo/animation_layers.rst.
"""

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, Panel, UIList

from . import anim_layer_rules as rules
from . import anim_layers
from . import anim_layers_spec as spec
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_, tip_

MENU_LABEL = n_("Animation Layers")
MENU_WHY = n_("Stack additive and override layers on an animation, with weights, mute and solo")
PANEL_LABEL = n_("Animation Layers")
NO_OBJECT = n_("Select an object to see its animation layers")
NO_ANIMATION = n_("No animation yet: add a layer to start one")
NEW_LAYER = n_("Layer")
LINKED = n_("This object is linked from another file, so its animation layers cannot change here")
LINKED_ACTION = n_("This object's animation is linked or overridden, so its layers cannot change here")
TWEAK = n_("Exit NLA tweak mode to change the animation layers")
BOTTOM_NOTE = n_("The bottom layer plays as it is; the layers above blend onto it")
NOTHING_BELOW = n_("The bottom layer has no layer below it to merge into")
UNMUTE_TO_MERGE = n_("Unmute this layer and the one below it to merge them")
ZERO_BELOW = n_("The layer below has no influence, so nothing merged into it would play: raise its influence")
SILENT_LAYER = n_("This layer has no influence, so merging it would only delete its keys: raise its influence first, "
                  "or remove it")
ONE_PLAYING = n_("Only one layer plays, so there is nothing to merge")
CLEAR_SOLO = n_("Clear solo first, so that every playing layer is merged")
ZERO_PLAYING = n_("A playing layer has no influence, so nothing merged into it would play: raise it or mute it")
NO_VIEW = n_("This window has no 3D view to show the Animation Layers panel in")
# The panel's words for a rule's reason (anim_layer_rules), shown as a button's poll message.
POLL_NOTES = {"NOTHING_BELOW": NOTHING_BELOW, "LAYER_MUTED": UNMUTE_TO_MERGE, "SOLO_SET": CLEAR_SOLO,
              "ONE_PLAYING": ONE_PLAYING, "LINKED": LINKED_ACTION, "TWEAK_MODE": TWEAK}
# ... and for the refusals a button meets only when it runs (the rules' messages are the agent's English).
SAMPLED_BELOW = n_("{path} in {layer} is baked to samples, so the merge has no keys to replace: convert it back to "
                   "keys first")
UNRESOLVED = n_("{path} in {layer} does not resolve, so its keys would be lost: fix or remove the curve first")
LOCKED_BELOW = n_("{path} in {layer} is muted or locked: unmute or unlock it first")
NO_USER = n_("{layer} animates a slot nothing uses, so its channels cannot be merged")
LONG_RANGE = n_("The scene's frame range has too many frames to merge at this step: use a larger step")
MANY_LAYERS = n_("An Action holds at most {count} layers")
RUN_NOTES = {"MERGE_SAMPLED": SAMPLED_BELOW, "MERGE_UNRESOLVED": UNRESOLVED, "MERGE_LOCKED": LOCKED_BELOW,
             "SLOT_NO_USER": NO_USER, "MERGE_TOO_MANY_SAMPLES": LONG_RANGE, "TOO_MANY_LAYERS": MANY_LAYERS,
             "LAYER_ZERO_INFLUENCE": ZERO_BELOW, "LAYER_SILENT": SILENT_LAYER, **POLL_NOTES}
MIX_ITEMS = (
    ('OFFSET', n_("Offset"), n_("Adds to the layers below: offsets from rest, rotations compose, scale multiplies")),
    ('REPLACE', n_("Replace"), n_("Overrides the layers below by the layer's influence")),
    ('ADD', n_("Add"), n_("Adds the layer's values to the layers below, channel by channel")),
    ('SUBTRACT', n_("Subtract"), n_("Subtracts the layer's values from the layers below, channel by channel")),
    ('MULTIPLY', n_("Multiply"), n_("Multiplies the layers below by the layer's values, channel by channel")),
)
# The agent's operation: the same modes, or KEEP to leave a layer's.
MIX_OR_KEEP_ITEMS = (
    ('KEEP', n_("Keep"), n_("Leave the layer's mix mode as it is")),
    ('OFFSET', n_("Offset"), n_("Adds to the layers below: offsets from rest, rotations compose, scale multiplies")),
    ('REPLACE', n_("Replace"), n_("Overrides the layers below by the layer's influence")),
    ('ADD', n_("Add"), n_("Adds the layer's values to the layers below, channel by channel")),
    ('SUBTRACT', n_("Subtract"), n_("Subtracts the layer's values from the layers below, channel by channel")),
    ('MULTIPLY', n_("Multiply"), n_("Multiplies the layers below by the layer's values, channel by channel")),
)
OPERATION_ITEMS = (
    ('ADD', n_("Add"), n_("A new layer on top")), ('SET', n_("Set"), n_("Change a layer")),
    ('ACTIVATE', n_("Activate"), n_("Make a layer the one keys go into")),
    ('MOVE', n_("Move"), n_("Move a layer in the stack")), ('REMOVE', n_("Remove"), n_("Delete a layer")),
    ('MERGE_DOWN', n_("Merge Down"), n_("Bake a layer into the one below")),
    ('FLATTEN', n_("Flatten"), n_("Bake every playing layer into one")),
)


def target(context):
    obj = context.active_object
    return obj if obj is not None and obj.library is None else None


def locked(obj):
    """The panel's words for why ``obj``'s animation cannot change (a linked or overridden Action, tweak mode), or
    None (``anim_layer_rules.editable``, the rule ``run`` applies)."""
    try:
        rules.editable(obj)
    except RefusalError as error:
        return POLL_NOTES.get(rules.reason_of(error), LINKED_ACTION)
    return None


def _undo(message):
    """One Undo step for a person's change. The operators carry no ``UNDO`` flag (a script, like the chat bar's +
    menu, gets no step from Blender, and the flag would add a second one from the interface: flesh.undo_push's rule).
    Inside an agent script the host makes the script's one step, so none is pushed; nor where Undo cannot run (no
    screen: background, a headless worker), where the push would raise after the change was made."""
    from . import grant_guard
    if grant_guard.script_running() or not bpy.ops.ed.undo_push.poll():
        return
    bpy.ops.ed.undo_push(message=iface_(message))


def _refused(operator, error):
    """A refusal changes nothing (every merge is checked before it writes), so no Undo step."""
    details = getattr(error, "details", {})
    note = RUN_NOTES.get(details.get("reason"))
    fields = {key: details.get(key, "") for key in ("path", "layer", "count")}
    # A rule's reason in the panel's words, translated; anything else is the message as it is.
    operator.report({'ERROR'}, rpt_(note, **fields) if note else rpt_(str(error)))
    return {'CANCELLED'}


def _note(layout, message, icon, context=None):
    """A sentence on as many lines as the sidebar's width needs (game_physics_ui's wrap: RTL kept whole)."""
    from .game_physics_ui import _wrapped
    _wrapped(layout, context or bpy.context, iface_(message), icon)


def _action(context):
    obj = target(context)
    return anim_layers.action_and_slot(obj)[0] if obj is not None else None


def _data_name(message):
    """A new layer's name is data: translated only when Blender translates new data names (its preference), as
    Blender's own DATA_ names are."""
    return bpy.app.translations.pgettext_data(message)


def _unique_name(action, base):
    """``base``, or ``base.001``, ``base.002``... (the native rule for layer names, as for other data names)."""
    names = {layer.name for layer in action.layers} if action is not None else set()
    name, number = base, 0
    while name in names:
        number += 1
        name = "%s.%03d" % (base, number)
    return name


_FLAG_ITEMS = (('KEEP', n_("Keep"), n_("Leave it as it is")), ('ON', n_("On"), n_("Turn it on")),
               ('OFF', n_("Off"), n_("Turn it off")))


class ANGELO_OT_anim_layer(Operator):
    """One ``anim_layer`` operation (anim_layers_spec.PARAMETERS, one property each; keys and frame_range as JSON, the
    keys on ``keys_json``: RNA reserves ``keys``, a mapping's accessor): what the agent and scripts run"""
    bl_idname = "angelo.anim_layer"
    bl_label = "Animation Layer"
    bl_description = "Add, change, reorder, merge or remove an animation layer of the active object"
    bl_options = {'REGISTER', 'INTERNAL'}

    operation: EnumProperty(name="Operation", items=OPERATION_ITEMS, default='ADD')
    layer: StringProperty(name="Layer", maxlen=spec.NAME_MAX, options={'SKIP_SAVE'})
    name: StringProperty(name="Name", maxlen=spec.NAME_MAX, options={'SKIP_SAVE'})
    mix_mode: EnumProperty(name="Mix", items=MIX_OR_KEEP_ITEMS, default='KEEP', options={'SKIP_SAVE'})
    influence: FloatProperty(name="Influence", min=-1.0, max=1.0, default=-1.0, options={'SKIP_SAVE'})
    mute: EnumProperty(name="Mute", items=_FLAG_ITEMS, default='KEEP', options={'SKIP_SAVE'})
    solo: EnumProperty(name="Solo", items=_FLAG_ITEMS, default='KEEP', options={'SKIP_SAVE'})
    to_index: IntProperty(name="Index", min=0, max=spec.MAX_LAYERS - 1, default=0, options={'SKIP_SAVE'})
    keys_json: StringProperty(name="Keys", description="JSON list of channels to key", default="[]",
                              options={'SKIP_SAVE'})
    cyclic: BoolProperty(name="Cyclic", default=False, options={'SKIP_SAVE'})
    frame_range: StringProperty(name="Frame Range", description="JSON [first, last]; empty for the scene's",
                                default="[]", options={'SKIP_SAVE'})
    step: FloatProperty(name="Step", min=0.1, max=100.0, default=1.0, options={'SKIP_SAVE'})

    JSON_FIELDS = ("keys", "frame_range")
    # A parameter whose name RNA reserves (``RNA_validate_identifier``: Python keywords, ``keys``/``values``/
    # ``items``/``get``) travels on a property named apart from it; raw() gives it back its parameter's name.
    PROPERTY_OF = {"keys": "keys_json"}

    def raw(self):
        """The properties set to other than their defaults, as the operation's JSON parameters."""
        defaults = spec.defaults()
        raw = {"operation": self.operation}
        for key, default in defaults.items():
            value = getattr(self, self.PROPERTY_OF.get(key, key))
            if key in self.JSON_FIELDS:
                value = json.loads(value or "[]")
            if value != default:
                raw[key] = value
        return raw

    def execute(self, context):
        obj = target(context)
        if obj is None:
            return _refused(self, NO_OBJECT)
        try:
            receipt = anim_layers.run(context, obj, self.raw())
        except (RefusalError, ValueError) as error:
            return _refused(self, error)
        _undo(PANEL_LABEL)
        # The receipt, for the agent (model-visible English, never translated).
        self.report({'INFO'}, json.dumps(receipt, sort_keys=True))
        return {'FINISHED'}


class _LayerOperator:
    """The panel's buttons: one ``anim_layer`` operation each (a mixin: each button is a direct Operator subclass,
    as Blender's message extraction finds operators)."""
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        action = _action(context)
        if action is None or not len(action.layers):
            return False
        reason = locked(target(context)) or cls.refusal(action)
        if reason:
            cls.poll_message_set(tip_(reason))
        return not reason

    @classmethod
    def refusal(cls, action):
        """Why the button cannot act on this stack now (English, translated where shown), or None."""
        return None

    def params(self, context):
        raise NotImplementedError

    def execute(self, context):
        try:   # The person's own bake: the agent's merge bounds do not apply (anim_layer_rules).
            anim_layers.run(context, target(context), self.params(context), bounded=False)
        except RefusalError as error:
            return _refused(self, error)
        _undo(self.bl_label)   # Named as the button's label (Title Case), one step per button.
        return {'FINISHED'}


class ANGELO_OT_anim_layer_add(_LayerOperator, Operator):
    bl_idname = "angelo.anim_layer_add"
    bl_label = "Add Animation Layer"
    bl_description = "Add a layer on top of the active object's animation; it becomes the layer you key into"

    mix_mode: EnumProperty(name="Mix", items=MIX_ITEMS, default='OFFSET')
    influence: FloatProperty(name="Influence", min=0.0, max=1.0, default=1.0, subtype='FACTOR')

    @classmethod
    def poll(cls, context):
        obj = target(context)
        reason = locked(obj) if obj is not None else None
        if reason:
            cls.poll_message_set(tip_(reason))
        return obj is not None and not reason

    def params(self, context):
        action = _action(context)
        return {"operation": "ADD", "layer": _unique_name(action, _data_name(NEW_LAYER)), "mix_mode": self.mix_mode,
                "influence": self.influence}


class ANGELO_OT_anim_layer_remove(_LayerOperator, Operator):
    bl_idname = "angelo.anim_layer_remove"
    bl_label = "Remove Animation Layer"
    bl_description = "Delete the active layer and its keys"

    def invoke(self, context, event):
        # Its keys go with it: confirm first (Undo still brings it back).
        return context.window_manager.invoke_confirm(self, event)

    def params(self, context):
        return {"operation": "REMOVE"}


class ANGELO_OT_anim_layer_move(_LayerOperator, Operator):
    bl_idname = "angelo.anim_layer_move"
    bl_label = "Move Animation Layer"
    bl_description = "Move the active layer up or down the stack; higher layers blend over lower ones"

    direction: EnumProperty(items=(('UP', n_("Up"), ""), ('DOWN', n_("Down"), "")), default='UP',
                            options={'SKIP_SAVE'})

    def params(self, context):
        action = _action(context)
        index = action.layers.active_index + (1 if self.direction == 'UP' else -1)
        return {"operation": "MOVE", "to_index": max(0, min(index, len(action.layers) - 1))}


class ANGELO_OT_anim_layer_merge(_LayerOperator, Operator):
    bl_idname = "angelo.anim_layer_merge"
    bl_label = "Merge Animation Layer Down"
    bl_description = ("Bake the active layer into the layer below it over the scene's frame range, keeping how the "
                      "animation plays, and remove it")

    @classmethod
    def refusal(cls, action):
        layer = action.layers.active
        refused = rules.merge_down_reason(action, layer) if layer is not None else ("NOTHING_BELOW", "")
        return {"LAYER_ZERO_INFLUENCE": ZERO_BELOW, "LAYER_SILENT": SILENT_LAYER}.get(
            refused[0], POLL_NOTES.get(refused[0])) if refused else None

    step: FloatProperty(name="Step", description="Frames between the keys the merge writes", min=0.1, max=100.0,
                        default=1.0)

    def params(self, context):
        return {"operation": "MERGE_DOWN", "step": self.step}


class ANGELO_OT_anim_layer_flatten(_LayerOperator, Operator):
    bl_idname = "angelo.anim_layer_flatten"
    bl_label = "Merge All Animation Layers"
    bl_description = "Bake every playing layer into one over the scene's frame range, keeping how the animation plays"

    @classmethod
    def refusal(cls, action):
        refused = rules.flatten_plan(action)[0]
        return {"LAYER_ZERO_INFLUENCE": ZERO_PLAYING}.get(refused[0], POLL_NOTES.get(refused[0])) if refused else None

    step: FloatProperty(name="Step", description="Frames between the keys the merge writes", min=0.1, max=100.0,
                        default=1.0)

    def params(self, context):
        return {"operation": "FLATTEN", "step": self.step}


class ANGELO_UL_anim_layers(UIList):
    # Top layer first, as a stack reads; the bottom layer carries no influence (it is taken whole).
    bl_idname = "ANGELO_UL_anim_layers"
    bl_description = ""

    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index=0, flt_flag=0):
        row = layout.row(align=True)
        obj = target(context)   # The rule the buttons follow (a linked or overridden Action, tweak mode).
        row.enabled = obj is not None and locked(obj) is None
        row.prop(item, "name", text="", emboss=False)
        if index > 0 or item.influence <= 0:   # A bottom layer at 0 does not play: its influence shows to raise it.
            sub = row.row(align=True)
            sub.ui_units_x = 3.5
            sub.prop(item, "influence", text="", slider=True)
        row.prop(item, "solo", text="", emboss=False, icon='SOLO_ON' if item.solo else 'SOLO_OFF')
        row.prop(item, "mute", text="", emboss=False, icon='CHECKBOX_DEHLT' if item.mute else 'CHECKBOX_HLT')

    def filter_items(self, context, data, propname):
        count = len(getattr(data, propname))
        return [], list(reversed(range(count)))


class _LayersPanel:
    bl_region_type = 'UI'
    bl_label = PANEL_LABEL

    def draw(self, context):
        layout = self.layout
        obj = target(context)
        if obj is None:
            linked = context.active_object is not None and context.active_object.library is not None
            _note(layout, LINKED if linked else NO_OBJECT, 'LINKED' if linked else 'INFO', context)
            return
        action, slot = anim_layers.action_and_slot(obj)
        reason = locked(obj)
        if reason:   # The buttons are disabled with the same words.
            _note(layout, reason, 'LOCKED', context)
        if action is None or not len(action.layers):
            _note(layout, NO_ANIMATION, 'INFO', context)
            layout.operator(ANGELO_OT_anim_layer_add.bl_idname, icon='ADD')
            return
        row = layout.row()
        listed = row.row()
        listed.enabled = not reason   # Choosing the active layer is an edit too.
        listed.template_list(ANGELO_UL_anim_layers.bl_idname, "", action, "layers", action.layers, "active_index",
                             rows=4)
        side = row.column(align=True)
        side.operator(ANGELO_OT_anim_layer_add.bl_idname, icon='ADD', text="")
        side.operator(ANGELO_OT_anim_layer_remove.bl_idname, icon='REMOVE', text="")
        side.separator()
        index, count = action.layers.active_index, len(action.layers)
        up = side.row(align=True)
        up.enabled = index < count - 1   # Already on top: nothing above to move past.
        up.operator(ANGELO_OT_anim_layer_move.bl_idname, icon='TRIA_UP', text="").direction = 'UP'
        down = side.row(align=True)
        down.enabled = index > 0
        down.operator(ANGELO_OT_anim_layer_move.bl_idname, icon='TRIA_DOWN', text="").direction = 'DOWN'
        layer = action.layers.active
        if layer is not None and index == 0:
            _note(layout, BOTTOM_NOTE, 'INFO', context)   # Its influence and mix mode do not apply.
        elif layer is not None:
            col = layout.column(align=True)
            col.enabled = not reason
            col.prop(layer, "mix_mode", text=iface_("Mix"), translate=False)
            col.prop(layer, "influence", slider=True)
        row = layout.column(align=True)   # Stacked: side by side, German and Russian labels are cut.
        row.operator(ANGELO_OT_anim_layer_merge.bl_idname, text=iface_("Merge Down"), icon='TRIA_DOWN_BAR',
                     translate=False)
        row.operator(ANGELO_OT_anim_layer_flatten.bl_idname, text=iface_("Merge All"), icon='NLA_PUSHDOWN',
                     translate=False)


TAB = "Animation"   # The 3D view sidebar's tab the panel is on (Blender's own Animation tab).


class ANGELO_PT_anim_layers_view3d(_LayersPanel, Panel):
    bl_space_type = 'VIEW_3D'
    bl_category = TAB


class ANGELO_PT_anim_layers_dopesheet(_LayersPanel, Panel):
    bl_space_type = 'DOPESHEET_EDITOR'
    bl_category = "Action"


class ANGELO_PT_anim_layers_graph(_LayersPanel, Panel):
    bl_space_type = 'GRAPH_EDITOR'
    bl_category = "F-Curve"


class ANGELO_OT_anim_layers_show(Operator):
    """The + menu's row: the 3D view's sidebar on its Animation tab, where the layers panel is"""
    bl_idname = "angelo.anim_layers_show"
    bl_label = "Animation Layers"
    bl_description = "Show the active object's animation layers in the 3D view's sidebar"
    bl_options = {'REGISTER'}

    def execute(self, context):
        from . import live_windows
        window = context.window
        area = live_windows.largest_area(window) if window else None
        if area is None:   # A popped-out chat's window, for one.
            self.report({'WARNING'}, rpt_(NO_VIEW))
            return {'CANCELLED'}
        area.spaces.active.show_region_ui = True
        area.tag_redraw()
        _show_tab(window.session_uid, area.session_uid, tries=20)
        return {'FINISHED'}


def _show_tab(window_pointer, area_pointer, tries):
    """The sidebar's tabs exist only once it has drawn, so its tab is chosen on a later tick (a few at most)."""
    from . import live_windows

    def choose(window):   # The live window (live_windows.deferred waits while it is between screens), or None: gone.
        area = next((item for item in live_windows.areas(window) if item.session_uid == area_pointer), None) \
            if window else None
        region = next((item for item in area.regions if item.type == 'UI'), None) if area else None
        if region is None:
            return None
        try:
            region.active_panel_category = TAB
            area.tag_redraw()
            return None
        except (AttributeError, TypeError):   # Not drawn yet: no tabs.
            choose.tries -= 1
            return 0.05 if choose.tries > 0 else None
    choose.tries = tries
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer), choose),
                            first_interval=0.05)


classes = (ANGELO_OT_anim_layer, ANGELO_OT_anim_layer_add, ANGELO_OT_anim_layer_remove, ANGELO_OT_anim_layer_move,
           ANGELO_OT_anim_layer_merge, ANGELO_OT_anim_layer_flatten, ANGELO_UL_anim_layers,
           ANGELO_PT_anim_layers_view3d, ANGELO_PT_anim_layers_dopesheet, ANGELO_PT_anim_layers_graph,
           ANGELO_OT_anim_layers_show)


def register():
    from . import chat_destinations, engine_preflight
    for cls in classes:
        bpy.utils.register_class(cls)
    engine_preflight.add_section("animation_layers", anim_layers.export_section, 50)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "anim_layers", MENU_LABEL, MENU_WHY, glyph="layers", order=58, operator="angelo.anim_layers_show",
        owner="anim_layers_ui", opens="sidebar"))


def unregister():
    from . import chat_destinations, engine_preflight
    engine_preflight.remove_section("animation_layers")
    chat_destinations.unregister("anim_layers")
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
