# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals' entry points: ``angelo.decals`` (the card), ``angelo.decal_bake`` and ``angelo.decal_unbake``, and their
place in the chat bar's + menu (Model > Decals). doc/angelo/decals.rst."""

import bpy
from bpy.app.handlers import persistent
from bpy.props import EnumProperty, StringProperty

from . import (decal, decal_bake, decal_edit_ops, decal_panel, decal_picture_ops, decal_preview, decal_props,
               decal_spec, decal_tool)
from .ui_text import iface_, n_, plural_

GONE = n_("{host} is no longer in the file")
STOPPED = n_("The bake stopped: the file was loaded again")
FAILED = n_("The bake stopped: {error}")
RUNNING = n_("A decal bake is already running")
NOT_HERE = n_("{host} is not in this scene")
NO_VIEW = n_("Open a 3D view to place the decal")
UNDONE = n_("The bake stopped: Undo or Redo changed the file")


def _host(context):
    return _decal_host(context.active_object)


def _decal_host(obj):
    """The mesh ``obj``'s decals sit on: itself, or the host of the decal it is."""
    if obj is not None and obj.angelo_decal.is_decal:
        obj = obj.angelo_decal.host
    return obj if obj is not None and obj.type == 'MESH' else None


def _start_placing(item_id, card=None):
    """After the card closes: the hand tool in a 3D viewport of the window the person clicked Place in (by its
    pointer: ``live_windows.deferred`` finds it live, or None once it is gone), in the card's launch view layer
    (``launch_view.layer_of``) held across the timer: it starts only while that window draws that layer, whose
    surfaces it places on (W-20 review r1 MUST-3). Returns why it cannot start (the card says it and stays), or
    None."""
    from . import launch_view, live_target, live_windows
    clicked = bpy.context.window or live_windows.first(bpy.context.window_manager, temporary=False)
    pointer = clicked.session_uid if clicked is not None else 0
    layer = launch_view.layer_of(card, clicked) if card is not None else \
        (clicked.view_layer if clicked is not None else None)
    if launch_view.gone(card) or (card is not None and layer is None):   # Deleted, or its scene not shown: named.
        return launch_view.missing(card)
    try:   # Said on the card, which stays open: the tool places on what its view draws (W-20 r2 SHOULD).
        launch_view.require(clicked, layer)
    except ValueError as why:
        return str(why)
    if not any(area.type == 'VIEW_3D' for area in live_windows.areas(clicked)):   # Said while the card is open (r5).
        return iface_(NO_VIEW)
    held = live_target.view_layer_ref(layer)

    def start(target):
        layer = held()
        if target is None or layer is None or not launch_view.shows(target, layer):
            return None
        for area in live_windows.areas(target):
            if area.type != 'VIEW_3D':
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            with bpy.context.temp_override(window=target, area=area, region=region), \
                    bpy.context.temp_override(scene=layer.id_data, view_layer=layer):
                proj = getattr(card, "projection", "PLANAR") if card is not None else "PLANAR"
                ang = getattr(card, "angle", 175.0 if proj == "CONFORM" else 80.0) if card is not None else 80.0
                crs = getattr(card, "crease", 75.0) if card is not None else 75.0
                fade = getattr(card, "fade", 0.0) if card is not None else 0.0
                bpy.ops.angelo.decal_place('INVOKE_DEFAULT', decal=item_id, projection=proj, angle=ang, crease=crs,
                                           fade=min(float(fade), float(ang)))
            return None
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer), start),
                            first_interval=0.0)
    return None


_baking = {"steps": None, "end": None}   # The running stepped bake (decal_bake.bake_steps), one at a time.


def _in_card_scene(card):
    """Whether the context's scene is the card's own: with no launch layer known, Unbake shows decals again in the
    context's layer, which must then be one of the card's scene."""
    from . import card_scene
    return bpy.context.scene is not None and bpy.context.scene == card_scene.scene_of(card)


def _object(host):
    """The mesh a card action acts on: the card's own (held by identity), or a name read now (a stand-in)."""
    return bpy.data.objects.get(host) if isinstance(host, str) else host


def _bake(host, size, card):
    """Start the card's bake as timer steps, one Cycles bake per tick, so the card shows its progress and Cancel
    works between steps. It bakes in the card's own scene and window, held by identity through every tick, never
    the timer's context (``decal_bake._Bake.where``). Returns an error text (nothing started) or None."""
    from . import card_scene, edit_tool_hold, launch_view, live_target, live_windows, timer_jobs
    name, host = host if isinstance(host, str) else getattr(host, "name", ""), _object(host)
    if host is None:
        return iface_(GONE, host=name)
    if _baking["steps"] is not None:   # One bake at a time: the running one owns the timer.
        return iface_(RUNNING)
    scene = card_scene.scene_of(card)
    if scene is None:
        return iface_(card_scene.SCENE_GONE)
    # The window the card's action came from (it shows the card's scene: Bake is a scene action), else the one the
    # card was opened from while it shows that scene; its view layer is the bake's.
    window = next((w for w in (getattr(bpy.context, "window", None),
                               live_windows.find(bpy.context.window_manager, live_windows.session(getattr(card, "opened_window", None))))
                   if w is not None and w.scene == scene), None)
    layer = launch_view.layer_of(card, window)   # The launch's view layer (else its window's showing the scene).
    if launch_view.gone(card):   # Deleted since: never another. None otherwise: the bake takes the card's scene's
        return iface_(launch_view.LAYER_GONE)   # layer that holds the host (decal_bake._Bake).
    held_window = live_target.window_ref(window) if window is not None else (lambda: None)
    held_scene, held_layer = live_target.scene_ref(scene), (live_target.view_layer_ref(layer) if layer else None)
    # A load or a quit closes it (timer_jobs).
    steps = timer_jobs.track(decal_bake.bake_steps(bpy.context, host, size, scene, layer, window))
    try:
        card.progress(*next(steps))   # The checks run here: a refusal starts nothing.
    except decal_spec.Refused as error:
        steps.close()
        return str(error)
    except StopIteration:
        return None
    except Exception as error:   # A failure in the first step or its report: released, nothing started.
        steps.close()
        return iface_(FAILED, error=str(error))
    _baking["steps"] = steps

    def end(error=None):
        """Every way a tick stops ends the card's bake: whatever a step raised, or a load that closed the job."""
        from . import card_host
        if _baking["steps"] is steps:
            _baking["steps"], _baking["end"] = None, None
        try:
            card.finished(error)
            card_host.refresh("decals")
        except ReferenceError:   # The card's window went with the load.
            pass

    _baking["end"] = end

    @edit_tool_hold.guarded(waiting=True)   # Waits while the person's own operation is in progress.
    def tick():
        from . import card_host
        if _baking["steps"] is not steps:   # Cancelled (``_cancel_bake`` already closed it) or replaced.
            return None
        if timer_jobs.aborted(steps):   # A load or a quit closed it between ticks.
            end(iface_(STOPPED))
            return None
        try:
            step = next(steps)
            if step is None:   # A load or a quit this step ran closed it (timer_jobs).
                end(iface_(STOPPED))
                return None
            card.progress(*step)
        except StopIteration:
            try:   # Under the card's window, then its scene and view layer: the bake's own Undo step.
                target, bound_scene = held_window(), held_scene()
                bound_layer = held_layer() if held_layer is not None else None
                inner = {"scene": bound_scene} if bound_scene is not None else {}
                if bound_layer is not None:
                    inner["view_layer"] = bound_layer
                with bpy.context.temp_override(**({"window": target} if target is not None else {})), \
                        bpy.context.temp_override(**inner):
                    pushed = bpy.ops.ed.undo_push(message="Bake Decals")   # i18n: undo history entry, in English
                if pushed != {'FINISHED'}:
                    raise RuntimeError("no Undo step was recorded")
            except Exception as error:   # Baked, but no Undo step: said, never reported as a clean finish.
                end(iface_(FAILED, error=str(error)))
                return None
            end()
            return None
        except Exception as error:   # Refused, or data freed between steps (an Outliner delete, an Undo): stop.
            steps.close()   # Nothing was written to the host or left in its scene.
            end(str(error) if isinstance(error, decal_spec.Refused) else iface_(FAILED, error=str(error)))
            return None
        else:
            try:
                card_host.refresh("decals")
            except Exception as error:   # A redraw that failed still ends the bake as a failure, never stranded.
                steps.close()
                end(iface_(FAILED, error=str(error)))
                return None
            return 0.01
    try:
        bpy.app.timers.register(tick, first_interval=0.05)
    except Exception as error:   # Not started after all: the job is released.
        _cancel_bake()
        return iface_(FAILED, error=str(error))
    return None


@persistent
def _history_changed(*_args):
    """Undo or Redo during a bake: the data it holds is replaced, so it stops (nothing written to the host yet)."""
    end = _baking["end"]
    if _baking["steps"] is not None:
        _cancel_bake()
        if end is not None:
            end(iface_(UNDONE))   # The card says so (its own Cancel sets its state itself).


def _cancel_bake():
    steps, _baking["steps"], _baking["end"] = _baking["steps"], None, None
    if steps is not None:
        steps.close()   # Nothing was written to the host or left in its scene.


def _unbake(host, card=None):
    """Show Decals Again from the card: an error text (nothing changed) or None. ``card``: its launch's view layer
    is where a decal is shown again (``launch_view.layer_of``), never the window's other layer (W-20 r2 MUST-2)."""
    name, host = host if isinstance(host, str) else getattr(host, "name", ""), _object(host)
    if host is None:
        return iface_(GONE, host=name)
    if _baking["steps"] is not None:   # A bake owns the host until it ends.
        return iface_(RUNNING)
    from . import live_target   # The click came from a window showing the card's scene (a scene action).
    if bpy.context.scene is not None and not live_target.holds(bpy.context.scene.objects, host):
        return iface_(NOT_HERE, host=name)
    from . import launch_view
    layer = launch_view.layer_of(card, bpy.context.window) if card is not None else None
    if launch_view.gone(card) or (card is not None and layer is None and not _in_card_scene(card)):
        return launch_view.missing(card)   # Never the layer of a scene the card does not belong to (unbake's own).
    try:
        decal_bake.unbake(host, layer)
    except decal_spec.Refused as error:
        return str(error)
    if bpy.ops.ed.undo_push(message="Show Decals Again") != {'FINISHED'}:   # i18n: Undo entry, named in English
        return iface_(FAILED, error="no Undo step was recorded")
    return None


class ANGELO_OT_decals(bpy.types.Operator):
    bl_idname = "angelo.decals"
    bl_label = "Decals"
    bl_description = "Place labels, panel lines, bolts and wear on any surface without UVs, or bake them down"
    bl_options = {"REGISTER"}

    start: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})   # The item chosen when it opens (``image:<name>``).

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def invoke(self, context, event):
        from . import card_host, card_scene, decal_card
        if not card_host.is_active("decals"):
            try:   # The host mesh and the surfaces of one scene, the scene its card then writes.
                scope = card_scene.resolve(context)
                host = _decal_host(scope.active())
                scope.take([host])
            except card_scene.Refused as why:
                self.report({"ERROR"}, str(why))
                return {"CANCELLED"}
            decals = decal.decals_of(host) if host is not None else []
            baked = any(obj.angelo_decal.baked for obj in decals)
            has_surface = any(obj.type == 'MESH' and not obj.angelo_decal.is_decal
                              for obj in scope.scene.objects)
            card_host.request(decal_card.DecalCard(
                host.name if host else "", len(decals), baked, _start_placing, _bake, _unbake,
                thumbnails=lambda: {item.id: decal_preview.painter(item) for item in decal_spec.LIBRARY},
                has_surface=has_surface, cancel_bake=_cancel_bake,
                pictures=decal_picture_ops.Pictures(context.window, scope), start=self.start, host=host), scope=scope)
            card_host.pump(lambda: True)
        return {"CANCELLED"}

    def execute(self, context):
        return self.invoke(context, None)


class ANGELO_OT_decal_bake(bpy.types.Operator):
    bl_idname = "angelo.decal_bake"
    bl_label = "Bake Decals into Textures"
    bl_description = ("Bake the active mesh's decals into its color, roughness, metallic and normal maps (its own "
                      "UVs) for export, and hide the decals")
    bl_options = {"REGISTER", "UNDO"}

    size: EnumProperty(name="Size", items=[(str(s), "%d px" % s, "") for s in decal_bake.RESOLUTIONS], default="1024")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and _host(context) is not None

    def execute(self, context):
        host = _host(context)
        if _baking["steps"] is not None:   # One bake at a time, whichever way it was started.
            self.report({"ERROR"}, iface_(RUNNING))
            return {"CANCELLED"}
        try:
            facts = decal_bake.bake(context, host, int(self.size), context.scene, context.view_layer)
        except decal_spec.Refused as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(facts["decals"], "Baked {count} decal of {host} into {size} px textures",
                                      "Baked {count} decals of {host} into {size} px textures",
                                      host=facts["host"], size=facts["size"]))
        return {"FINISHED"}


class ANGELO_OT_decal_unbake(bpy.types.Operator):
    bl_idname = "angelo.decal_unbake"
    bl_label = "Show Decals Again"
    bl_description = "Give the active mesh its materials back and show its baked decals"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        host = _host(context)
        return host is not None and decal_bake.UNBAKED in host and context.mode == "OBJECT"

    def execute(self, context):
        if _baking["steps"] is not None:   # A bake owns the host until it ends.
            self.report({"ERROR"}, iface_(RUNNING))
            return {"CANCELLED"}
        from . import live_target   # A decal here may point at a host in another scene: never changed from this one.
        host = _host(context)
        if not live_target.holds(context.scene.objects, host):
            self.report({"ERROR"}, iface_(NOT_HERE, host=host.name))
            return {"CANCELLED"}
        try:
            decal_bake.unbake(host, context.view_layer)
        except decal_spec.Refused as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


CLASSES = (ANGELO_OT_decals, ANGELO_OT_decal_bake, ANGELO_OT_decal_unbake)


def register():
    from . import chat_destinations
    decal_props.register()
    decal_tool.register()
    decal_edit_ops.register()
    decal_panel.register()
    decal_picture_ops.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _history_changed not in bpy.app.handlers.undo_pre:
        bpy.app.handlers.undo_pre.append(_history_changed)
    if _history_changed not in bpy.app.handlers.redo_pre:
        bpy.app.handlers.redo_pre.append(_history_changed)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "decals", decal_tool.TITLE, decal_tool.WHY, glyph="decal", order=47, section=n_("Model"),
        operator=ANGELO_OT_decals.bl_idname, owner="decal_ui", opens="card"))


def unregister():
    from . import chat_destinations
    _cancel_bake()   # Its timer goes with the add-on: nothing is left half-way.
    while _history_changed in bpy.app.handlers.undo_pre:
        bpy.app.handlers.undo_pre.remove(_history_changed)
    while _history_changed in bpy.app.handlers.redo_pre:
        bpy.app.handlers.redo_pre.remove(_history_changed)
    chat_destinations.unregister("decals")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    decal_picture_ops.unregister()
    decal_panel.unregister()
    decal_edit_ops.unregister()
    decal_tool.unregister()
    decal_props.unregister()
