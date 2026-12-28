# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh: the one click, the operators and the + menu row (doc/angelo/flesh.rst).

The deformation is the native Flesh modifier; ``flesh_body`` measures a body and keeps its colliders. Here:

* ``angelo.flesh`` (the chat bar's + menu, Rig > Flesh; F3 > Set Up Flesh): sets flesh up on the selected meshes an
  armature deforms (the active one first) and makes every other selected object with a surface a collider of the
  active body, then opens the card. Scripts and the agent name them instead: ``body`` and ``colliders`` (a JSON list of
  object names), with ``strength`` and ``collider_influence`` when given.
* ``angelo.flesh_measure``: measure the active body again (after editing its rest shape); the modifier's panel offers it.
* ``angelo.flesh_colliders``: add (or remove) colliders of a body.

Every change is one Undo step. Blender pushes no step for an operator a script runs (the + menu runs it from one), so
the operators push their own (``undo_push``) and carry no ``UNDO`` flag, which would add a second step from Blender's
own interface (the Tension map's rule). Inside an agent script (``grant_guard.script_running``) they push none and
open no card: the host makes the script's one step.
"""

import json

import bpy
from bpy.props import FloatProperty, StringProperty, EnumProperty
from bpy.types import Operator

from . import flesh_body, flesh_logic as logic
from .ui_text import iface_, list_join, n_, rpt_

MENU_ID = "rig_flesh"   # The Rig group's row (chat_destinations.RIG_GROUP); register() spells it out for the menu test.
MENU_LABEL = n_("Flesh")
MENU_WHY = n_("Flesh that squashes at bending joints and gives way to whatever presses on it")
UNDO_SETUP, UNDO_COLLIDERS, UNDO_REMOVE = n_("Set up flesh"), n_("Flesh colliders"), n_("Remove flesh")
UNDO_SETTING, UNDO_MEASURE = n_("Flesh setting"), n_("Measure body")
NO_BODY = n_("Select a mesh that an armature poses")
NOT_FOUND = n_("No object named \"{name}\"")
SET_UP = n_("Flesh on {bodies}; {count} colliders")
UNUSABLE = n_("These cannot press into the flesh: {names}")
CYCLE = n_("These read this body back, so they cannot press into it: {names}")
NOTHING_CHANGED = n_("Nothing changed")


def undo_push(message, window_uid=None):
    """One Undo step for a person's change. Inside an agent script the host makes the script's one step (and its
    restore point), so a step here would only split it: none is pushed then."""
    from . import grant_guard, live_windows
    if grant_guard.script_running():
        return
    window = live_windows.find(bpy.context.window_manager, live_windows.session(window_uid)) if window_uid else None
    if window is None:
        bpy.ops.ed.undo_push(message=iface_(message))
        return
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo_push(message=iface_(message))


def editing(context=None, window=None):
    """The name of an object in a mode other than Object or Pose Mode, or None. Flesh refuses to write then: Blender's
    Undo takes its kind of step from the mode (an edited mesh's, a particle cache's, a sculpt's), so a Flesh change
    would not be in it; Pose Mode uses global Undo. Both view layers count: the context's (a scene override's) and the
    window's, whose Undo ``undo_push`` pushes (it runs in that window, which shows its own scene). ``window``: the
    window the step goes to (default: the context's)."""
    context = context or bpy.context
    window = window if window is not None else getattr(context, "window", None)
    layers = [getattr(context, "view_layer", None), getattr(window, "view_layer", None)]
    for layer in layers:
        found = next((o.name for o in getattr(layer, "objects", ()) if o.mode not in ('OBJECT', 'POSE')), None)
        if found is not None:
            return found
    return None


def writable(bodies):
    """The first refusal (``flesh_body.Refused``) for writing to any of ``bodies`` (each and its mesh in Object Mode,
    wherever it is shown), or None."""
    for body in bodies:
        try:
            flesh_body.check_mode(body)
        except flesh_body.Refused as refused:
            return refused
    return None


def mode_refusal(name):
    """The message for ``editing``'s object: Edit Mode's own, else back to Object Mode."""
    obj = bpy.data.objects.get(name)
    return logic.IN_EDIT_MODE if obj is None or obj.mode == 'EDIT' else logic.IN_OTHER_MODE


def _agent_script():
    from . import grant_guard
    return grant_guard.script_running()


def _pose_rig_bodies(context):
    """Editable local meshes in ``context`` with a viewport-enabled Armature modifier pointing at the active posing rig."""
    layer = getattr(context, "view_layer", None)
    active = getattr(getattr(layer, "objects", None), "active", None)
    if active is None or active.type != 'ARMATURE' or active.mode != 'POSE':
        return []
    pool = getattr(layer, "objects", None) or getattr(getattr(context, "scene", None), "objects", ())
    return [o for o in pool if o.type == 'MESH' and o.library is None and getattr(o, "data", None) is not None
            and o.data.library is None and o.data.override_library is None
            and any(m.type == 'ARMATURE' and m.object == active and getattr(m, "show_viewport", True) for m in o.modifiers)]


def selection(context):
    """(bodies, colliders) from the selection; in Pose Mode, resolves an unambiguous viewport-driven local mesh."""
    active, candidates = context.view_layer.objects.active, list(context.selected_objects)
    bodies = logic.body_names([(o, o.type, o.library is None, o == active, flesh_body.has_armature(o)) for o in candidates])
    if not bodies:
        rig_bodies = _pose_rig_bodies(context)
        bodies = rig_bodies if len(rig_bodies) == 1 else []
    return bodies, logic.collider_names([(o, o.type) for o in candidates], bodies)


def _selector(obj, linked_names):
    """Persistent replayable selector for ``obj``: ``[name, library.filepath]`` when linked, ``[name, None]`` when a
    linked object shares ``name``, else bare ``name``."""
    lib = getattr(obj, "library", None)
    if lib is not None:
        return [obj.name, lib.filepath]
    return [obj.name, None] if obj.name in linked_names else obj.name


def _lookup_object(name, lib_path):
    obj = bpy.data.objects.get((name, lib_path))
    if obj is not None or lib_path is None:
        return obj
    import os
    want = os.path.normpath(bpy.path.abspath(lib_path))
    return next((o for o in bpy.data.objects if o.name == name and getattr(o, "library", None) is not None
                 and os.path.normpath(bpy.path.abspath(o.library.filepath)) == want), None)


def _named(names_json):
    """Objects from a JSON list of names or ``[name, library_filepath]`` selectors (or one name, quoted or not)."""
    if not names_json:
        return []
    try:
        names = json.loads(names_json)
    except ValueError:
        names = names_json
    names = [names] if isinstance(names, str) else names
    if not isinstance(names, list):
        raise KeyError(names_json)
    found = []
    for entry in names:
        if isinstance(entry, str):
            obj, label = bpy.data.objects.get(entry), entry
        elif (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], str)
              and (entry[1] is None or isinstance(entry[1], str))):
            obj, label = _lookup_object(entry[0], entry[1]), entry[0]
        else:
            raise KeyError(names_json)
        if obj is None:
            raise KeyError(label)
        found.append(obj)
    return found


def apply_settings(modifier, strength=None, collider_influence=None):
    if strength is not None and strength >= 0.0:
        modifier.strength = strength
    if collider_influence is not None and collider_influence >= 0.0:
        modifier.collider_influence = collider_influence


class ANGELO_OT_flesh(Operator):
    bl_idname = "angelo.flesh"
    bl_label = "Set Up Flesh"
    bl_description = ("Flesh on the selected posed meshes: it squashes and bulges at bending joints, and the other "
                      "selected objects press into it")
    bl_options = {'REGISTER'}   # No UNDO flag: execute pushes its own step (see the module's notes).

    body: StringProperty(name="Body", description="The body by name (default: the selected meshes)", options={'SKIP_SAVE'})
    colliders: StringProperty(name="Colliders", description="JSON list of object names that press into the body (default: the other selected objects)", options={'SKIP_SAVE'})
    strength: FloatProperty(name="Strength", default=-1.0, min=-1.0, max=10.0, options={'SKIP_SAVE'}, description="How strongly the flesh squashes and gives way (unset keeps the current)")
    collider_influence: FloatProperty(name="Collider Influence", default=-1.0, min=-1.0, max=10.0, options={'SKIP_SAVE'}, description="How much colliders shape the flesh around a contact (unset keeps it)")
    card: bpy.props.BoolProperty(name="Card", default=True, options={'SKIP_SAVE', 'HIDDEN'})

    def invoke(self, context, _event):
        if not self.body and editing(context) is None:
            bodies, colliders = selection(context)
            rig_bodies = _pose_rig_bodies(context) if not bodies else ()
            if len(rig_bodies) > 1 and getattr(context, "window_manager", None) is not None:
                linked_names = {o.name for o in bpy.data.objects if getattr(o, "library", None) is not None}
                chosen_colliders = self.colliders or (json.dumps([_selector(c, linked_names) for c in colliders]) if colliders else "")
                def draw(menu, _ctx):
                    for obj in rig_bodies:
                        op = menu.layout.operator(self.bl_idname, text=obj.name, translate=False)
                        op.body, op.colliders = json.dumps([_selector(obj, linked_names)]), chosen_colliders
                        op.strength, op.collider_influence, op.card = self.strength, self.collider_influence, self.card
                context.window_manager.popup_menu(draw, title=iface_(MENU_LABEL))
                return {'INTERFACE'}
        return self.execute(context)

    def execute(self, context):
        try:
            if self.body:
                bodies, colliders = _named(self.body), _named(self.colliders)
            else:
                bodies, colliders = selection(context)
                if self.colliders:
                    colliders = _named(self.colliders)
        except KeyError as missing:
            self.report({'ERROR'}, rpt_(NOT_FOUND, name=missing.args[0]))
            return {'CANCELLED'}
        if editing(context) is not None:
            self.report({'ERROR'}, rpt_(mode_refusal(editing(context)), object=editing(context)))
            return {'CANCELLED'}
        # One scene: every body and collider must be in the scene this operator writes to (a script can run it with
        # one scene in the context while the window shows another, whose selection Blender then gives; W-20).
        scene = context.scene
        elsewhere = [o.name for o in bodies + colliders if scene is not None and scene not in o.users_scene]
        bodies = [o for o in bodies if scene is None or scene in o.users_scene]
        colliders = [o for o in colliders if scene is None or scene in o.users_scene]
        # A body named that cannot take flesh (no armature, or linked from another file) is reported, never dropped
        # silently.
        unusable = elsewhere + [o.name for o in bodies if not flesh_body.has_armature(o) or o.library is not None]
        bodies = [o for o in bodies if flesh_body.has_armature(o) and o.library is None]
        if not bodies:
            self.report({'WARNING'}, rpt_(NO_BODY))
            return {'CANCELLED'}
        usable = [c for c in colliders if c not in bodies and c.type in logic.SURFACE_TYPES]
        unusable += [c.name for c in colliders if c not in usable and c not in bodies]
        try:   # Every body first: nothing is written when one of them cannot take it.
            for body in bodies:
                flesh_body.check_body(body)
        except flesh_body.Refused as refused:
            self.report({'ERROR'}, rpt_(refused.message, **refused.fields))
            return {'CANCELLED'}
        window = context.window.session_uid if context.window else None
        cycle = []
        try:
            for body in bodies:
                modifier = flesh_body.setup(body)
                apply_settings(modifier, self.strength, self.collider_influence)
            if usable:
                cycle = flesh_body.add_colliders(bodies[0], usable)[1]
        finally:   # Whatever was written, even half of it after an unexpected error, is one step to undo.
            undo_push(UNDO_SETUP, window)
        if unusable:
            self.report({'WARNING'}, rpt_(UNUSABLE, names=list_join(unusable)))
        if cycle:
            self.report({'WARNING'}, rpt_(CYCLE, names=list_join(cycle)))
        self.report({'INFO'}, rpt_(SET_UP, bodies=list_join(o.name for o in bodies),
                                   count=len(flesh_body.colliders(bodies[0], context.scene))))
        if self.card and context.window is not None and not _agent_script():   # The person clicked: their card.
            open_card(bodies, window, context.scene)
        return {'FINISHED'}


class ANGELO_OT_flesh_measure(Operator):
    bl_idname = "angelo.flesh_measure"
    bl_label = "Measure Body"
    bl_description = "Measure the body's thickness at rest again, after its rest shape changed"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        obj = context.object
        return obj is not None and obj.type == 'MESH' and obj.library is None

    def execute(self, context):
        # Every object in Object or Pose Mode, the measured one too (``check_body`` keeps its mesh out of Edit Mode):
        # Particle Edit or Sculpt on it would make the Undo step that mode's, without the measurement.
        if editing(context) is not None:
            self.report({'ERROR'}, rpt_(mode_refusal(editing(context)), object=editing(context)))
            return {'CANCELLED'}
        try:
            flesh_body.check_body(context.object)
        except flesh_body.Refused as refused:
            self.report({'ERROR'}, rpt_(refused.message, **refused.fields))
            return {'CANCELLED'}
        try:
            flesh_body.measure(context.object)
        finally:
            undo_push(UNDO_MEASURE, context.window.session_uid if context.window else None)
        return {'FINISHED'}


class ANGELO_OT_flesh_colliders(Operator):
    bl_idname = "angelo.flesh_colliders"
    bl_label = "Flesh Colliders"
    bl_description = "Add the selected objects as colliders of the active body, or remove them"
    bl_options = {'REGISTER'}

    action: EnumProperty(items=(('ADD', "Add", "Press these into the flesh"),
                                ('REMOVE', "Remove", "Stop these pressing into the flesh"),
                                ('CLEAR', "Clear", "No colliders")), default='ADD', options={'SKIP_SAVE'})
    body: StringProperty(name="Body", options={'SKIP_SAVE'})
    colliders: StringProperty(name="Colliders", options={'SKIP_SAVE'})

    def execute(self, context):
        if editing(context) is not None:
            self.report({'ERROR'}, rpt_(mode_refusal(editing(context)), object=editing(context)))
            return {'CANCELLED'}
        try:
            named = _named(self.body) if self.body else [context.view_layer.objects.active]
            if self.action == 'CLEAR':
                chosen = []   # Clear takes every collider: the collider list is not read.
            else:
                chosen = _named(self.colliders) if self.colliders else [
                    o for o in context.selected_objects if o not in named]
        except KeyError as missing:
            self.report({'ERROR'}, rpt_(NOT_FOUND, name=str(missing.args[0])))
            return {'CANCELLED'}
        body = named[0] if len(named) == 1 else None
        scene = context.scene
        chosen = [o for o in chosen if scene is None or scene in o.users_scene]   # One scene (W-20).
        if (body is None or not flesh_body.is_set_up(body) or body.library is not None
                or (scene is not None and scene not in body.users_scene)):
            self.report({'WARNING'}, rpt_(NO_BODY))
            return {'CANCELLED'}
        refused = writable([body])   # In Object Mode wherever it is shown, not only in this view layer.
        if refused is not None:
            self.report({'ERROR'}, rpt_(refused.message, **refused.fields))
            return {'CANCELLED'}
        cycle = []
        if self.action == 'ADD':
            changed, cycle = flesh_body.add_colliders(body, chosen)
        else:
            changed = (flesh_body.clear_colliders(body) if self.action == 'CLEAR'
                       else flesh_body.remove_colliders(body, chosen))
        if cycle:
            self.report({'WARNING'}, rpt_(CYCLE, names=list_join(cycle)))
        if not changed:   # No step to undo for nothing.
            self.report({'INFO'}, rpt_(NOTHING_CHANGED))
            return {'CANCELLED'}
        undo_push(UNDO_COLLIDERS, context.window.session_uid if context.window else None)
        return {'FINISHED'}


def open_card(bodies, window_uid, scene=None):
    from . import card_host, card_scene, flesh_card
    if card_host.is_active(flesh_card.KIND):
        card_host.close("replaced")
    # The card belongs to the scene Setup wrote to. Asked from the person's click in a window showing that scene, the
    # host binds that window and its scene (card_scene.bind); otherwise (a scene override, a timer with no area) the
    # scene itself, explicitly, so the card never shows over another scene, and leaves the queue once its scene is
    # gone (a file load). The source holds the scene too, for its own reads.
    asked = card_scene.asked_from()
    bind = None if scene is None or (asked is not None and asked.scene == scene) else scene
    card_host.request(flesh_card.FleshCard(Live(bodies, window_uid, scene)), scene=bind)
    card_host.pump(lambda: True)


class Live:
    """The card's source: the bodies by identity (``live_target.object_ref``: a rename is followed, a deleted body
    drops out, and another object that takes a body's old name is never it), the scene the card was opened for, and
    its window's selection."""

    def __init__(self, bodies, window_uid=None, scene=None):
        from . import live_target
        self.refs = tuple(live_target.object_ref(body) for body in bodies)
        self.window_uid = window_uid
        self.scene_ref = live_target.scene_ref(scene) if scene is not None else (lambda: bpy.context.scene)
        self.refused = ()   # What the last Add Selected refused (a cycle), shown until the next change.
        self.editing = ""   # An object in Edit Mode that stopped the last change, shown until the next one.

    def screen(self):
        """What the card keeps clear of in the 3D view it is drawn in and the screen rects it covers least of: the posed
        bodies together, then each collider and other selected object, and the edges the view's own regions cover
        (``card_keep_clear.view_screen``; UI/UX audit FL-7, CK-1). Read while the card draws
        (``flesh_card.FleshCard.version``)."""
        from . import card_keep_clear
        bodies = self.bodies()
        others = [o.name for o in self.colliders(bodies)]
        others += [obj.name for obj in bpy.context.selected_objects]
        return card_keep_clear.view_screen([body.name for body in bodies], others)

    def bodies(self):
        """The card's bodies that still have Flesh and are still in its scene (one unlinked from it, kept in another
        scene, is not this card's to change)."""
        scene = self.scene_ref()
        if scene is None:
            return []   # Its scene is gone: nothing of it is the card's any more.
        found = (ref() for ref in self.refs)
        return [obj for obj in found if obj is not None and flesh_body.is_set_up(obj)
                and flesh_body.in_scene(obj, scene)]

    def colliders(self, bodies):
        return flesh_body.colliders(bodies[0], self.scene_ref()) if bodies else []

    def _selectable(self, bodies):
        """The selected objects Add Selected would add: surfaces in the card's scene, not yet pressing (the context's
        selection is its window's view layer, which can show another scene)."""
        scene = self.scene_ref()
        taken = set(self.colliders(bodies)) | set(bodies)
        return [o for o in bpy.context.selected_objects if o not in taken and o.type in logic.SURFACE_TYPES
                and scene is not None and flesh_body.in_scene(o, scene)]

    def snapshot(self):
        bodies = self.bodies()
        first = flesh_body.flesh_modifier(bodies[0]) if bodies else None
        return logic.Snapshot(
            bodies=tuple(o.name for o in bodies), colliders=tuple(o.name for o in self.colliders(bodies)),
            strength=first.strength if first else None, influence=first.collider_influence if first else None,
            shown=bool(first.show_viewport) if first else True,
            selectable=tuple(o.name for o in self._selectable(bodies)) if bodies else (),
            heavy=bool(bodies) and logic.points_at_flesh(len(bodies[0].data.vertices),
                                                         flesh_body.levels_above(bodies[0])) >= logic.HEAVY_POINTS,
            refused=self.refused, editing=self.editing,
            editing_mode=getattr(bpy.data.objects.get(self.editing), "mode", "") if self.editing else "",
            collider_ids=tuple((bodies[0].session_uid, o.session_uid) for o in self.colliders(bodies)))

    def apply(self, action, value, window=None):
        """One change from the card, one Undo step in the window the card is in now (``window``; it may have moved
        since it opened), none when nothing changed."""
        if action == "open_body_jiggle":
            if hasattr(bpy.ops.angelo, "animator_pack_card"):
                try:
                    bpy.ops.angelo.animator_pack_card(target_tab="jiggle")
                except Exception:
                    pass
            return True
        bodies = self.bodies()
        if not bodies:
            return
        self.refused, self.editing = (), ""
        from . import live_windows
        window_uid = window.session_uid if window is not None else self.window_uid
        step_window = window if window is not None else (
            live_windows.find(bpy.context.window_manager, live_windows.session(window_uid)) if window_uid else None)
        stopped = editing(window=step_window)
        if stopped is None:
            refused = writable(bodies)   # Each body (and its mesh) wherever it is shown.
            stopped = refused.fields.get("object", "") if refused is not None else None
        if stopped is not None:
            self.editing = stopped
            return False
        if action in {"strength", "influence"}:
            name = "strength" if action == "strength" else "collider_influence"
            modifiers = [flesh_body.flesh_modifier(body) for body in bodies]
            if all(abs(getattr(m, name) - float(value)) <= 1e-6 for m in modifiers):
                return   # The step already chosen: nothing to undo.
            for modifier in modifiers:
                setattr(modifier, name, float(value))
            undo_push(UNDO_SETTING, window_uid)
        elif action == "show":
            # Every body takes the state the card shows the opposite of (the first body's): bodies shown and hidden
            # at once all end up the same, never swapped.
            shown = not flesh_body.flesh_modifier(bodies[0]).show_viewport
            for body in bodies:
                flesh_body.flesh_modifier(body).show_viewport = shown
            undo_push(UNDO_SETTING, window_uid)
        elif action == "add_selected":
            added, self.refused = flesh_body.add_colliders(bodies[0], self._selectable(bodies))
            self.refused = tuple(self.refused)
            if added:
                undo_push(UNDO_COLLIDERS, window_uid)
        elif action == "drop_collider" and value:
            # The row's own pair, the body and the collider by identity (a local and a linked object can share a
            # name; the first body can change between press and release): a pair that no longer holds removes
            # nothing. A plain name is a stand-in source's row (host tests).
            body_uid, collider_uid = value if isinstance(value, tuple) else (bodies[0].session_uid, value)
            body = next((b for b in bodies if b.session_uid == body_uid), None)
            leaving = [o for o in (self.colliders([body]) if body is not None else [])
                       if o.session_uid == collider_uid or (isinstance(collider_uid, str) and o.name == collider_uid)]
            if body is not None and flesh_body.remove_colliders(body, leaving[:1]):
                undo_push(UNDO_COLLIDERS, window_uid)
        elif action == "remove":
            try:   # Every body first: a refusal (a shared mesh edited elsewhere) changes nothing.
                for body in bodies:
                    flesh_body.check_remove(body)
            except flesh_body.Refused as refused:
                self.editing = refused.fields.get("object", "")
                return False
            changed = [False]   # Set by remove the moment it first changes something.
            try:
                for body in bodies:
                    flesh_body.remove(body, changed)
            finally:   # Whatever was taken off, even part of it after an unexpected error, is one step to undo.
                if changed[0]:
                    undo_push(UNDO_REMOVE, window_uid)
        return True


# Which colliders press is decided at evaluation (only those in the scene), and the graph itself re-evaluates a body
# when that can change (MOD_flesh: each collider collection's hierarchy and the scene's master collection's, which a
# link, an unlink or a relations rebuild tags, such as Convert to a point cloud): no Python runs on an update or a
# frame change for it.


CLASSES = (ANGELO_OT_flesh, ANGELO_OT_flesh_measure, ANGELO_OT_flesh_colliders)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu (chat_destinations.RIG_GROUP).
        "rig_flesh", MENU_LABEL, MENU_WHY, glyph="skeleton", order=56, operator="angelo.flesh", owner="flesh",
        opens=("card", "dialog")))


def unregister():
    from . import card_host, chat_destinations, flesh_card
    chat_destinations.unregister(MENU_ID)
    if card_host.is_active(flesh_card.KIND):
        card_host.close("done")
    card_host.withdraw(flesh_card.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
