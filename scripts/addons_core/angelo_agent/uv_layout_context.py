# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The context a UV Layout run's steps run in (``uv_layout_ui``): its meshes, in its own scene and view layer.

Blender's screen context reads the active, edit and selected objects from the window's own view layer, never an
overridden one (``screen_context.cc``). A run started under a card's launch layer (Bake Maps' Unwrap) keeps running
from a window that may show another layer, so a UV operator's poll (``ED_operator_uvedit``: the edit object) and the
mode switch would otherwise read that layer's objects (W-20 review r1 MUST-1). ``native`` gives each step those members
from the run's own meshes, held by the layout.
"""

import contextlib
import logging

import bpy

from . import live_target, live_windows, uv_layout_job

LOG = logging.getLogger(__name__)


def _unique_data(objects):
    """``objects`` with one object per mesh data (Blender's ``objects_in_mode_unique_data``)."""
    return [obj for i, obj in enumerate(objects) if all(obj.data != other.data for other in objects[:i])]


def native(view_layer, objects):
    """An override giving ``objects`` (the run's meshes still there) as Blender's context members, in ``view_layer``
    and its scene; nothing for None. Nest it inside a window's: a window given in the same call drops a scene
    override. The active object is the layer's own when it is one of them, else the first in Edit Mode, else the
    first."""
    if view_layer is None:
        return contextlib.nullcontext()
    objects = [obj for obj in objects if uv_layout_job._alive(obj)]
    active = view_layer.objects.active
    if not any(active == obj for obj in objects):
        active = next((obj for obj in objects if obj.mode == "EDIT"), objects[0] if objects else None)
    editing = [obj for obj in objects if obj.mode == "EDIT"]
    return bpy.context.temp_override(
        scene=view_layer.id_data, view_layer=view_layer, active_object=active, object=active,
        edit_object=active if active is not None and active.mode == "EDIT" else None, selected_objects=objects,
        selected_editable_objects=objects, objects_in_mode=editing, objects_in_mode_unique_data=_unique_data(editing))


def viewport(context, layer):
    """The 3D View space while ``context``'s window draws ``(context.scene, layer)`` (honours Local View without
    leaking another scene/layer's Local View), else None."""
    space = getattr(context, "space_data", None)
    if getattr(space, "type", None) != "VIEW_3D":
        return None
    win = getattr(context, "window", None)
    if win is not None and (getattr(win, "scene", context.scene) != context.scene
                            or getattr(win, "view_layer", layer) != layer):
        return None
    return space


def take_active(view_layer, objects):
    """One of ``objects`` made ``view_layer``'s active object (Blender's mode switch reads the layer's own active
    object, ``object_modes.cc``: an active armature would enter Armature Edit Mode); returns the person's active
    object, held by identity, to give back at the end (``give_back``), or None when it already was one of them."""
    held = view_layer.objects.active
    if not objects or any(held == obj for obj in objects):
        return None
    view_layer.objects.active = objects[0]
    return live_target.object_ref(held) if held is not None else (lambda: None)


def enter_edit(view_layer, objects, given):
    """Edit Mode on the run's meshes (``native``); when Blender refuses (a linked mesh fails its poll) the person's
    active object comes back (``give_back``) before the refusal goes on (W-20 review r3 MUST-1)."""
    try:
        with native(view_layer, objects):
            bpy.ops.object.mode_set(mode="EDIT")
    except RuntimeError:
        give_back(view_layer, given)
        raise


def give_back(view_layer, held):
    """``view_layer``'s active object back to the person's (``take_active``), while both are still there."""
    if held is None or view_layer is None:
        return
    obj = held()
    try:
        if obj is None or view_layer.objects.get(obj.name) == obj:
            view_layer.objects.active = obj
    except (ReferenceError, RuntimeError):   # The layer or the object went meanwhile: nothing to give back.
        pass


def _excluded_with(view_layer, obj):
    """The layer collections of ``view_layer`` that exclude ``obj`` (any whose collection holds it)."""
    found, stack = [], [view_layer.layer_collection]
    while stack:
        item = stack.pop()
        if item.exclude and any(o == obj for o in item.collection.all_objects):
            found.append(item)
        stack.extend(item.children)
    return found


def leave_elsewhere(objects):
    """Object Mode for run meshes the run's view layer does not show (it was removed while the scene stayed; W-20
    review r2 MUST-2): each in a layer of its scene that holds it, else in its scene's first layer with the
    collections excluding it there included for the switch and excluded again after. A mesh in no scene is logged."""
    manager = bpy.context.window_manager
    for obj in objects:
        if obj.mode != "EDIT":
            continue   # A switch before took it out too (Blender leaves every mesh of a layer together).
        scenes = list(obj.users_scene)
        layer = next((vl for scene in scenes for vl in scene.view_layers if vl.objects.get(obj.name) == obj), None)
        included = []
        if layer is None and scenes and len(scenes[0].view_layers):
            layer = scenes[0].view_layers[0]
            included = _excluded_with(layer, obj)
            for item in included:
                item.exclude = False
        try:
            if layer is None or layer.objects.get(obj.name) != obj:
                LOG.warning("UV Layout: %s stays in Edit Mode: no view layer of its scene can show it", obj.name)
                continue
            window = next((w for w in live_windows.windows(manager) if w.view_layer == layer), None) \
                or live_windows.first(manager)
            if window is None:
                continue
            held, layer.objects.active = layer.objects.active, obj
            try:
                with bpy.context.temp_override(window=window), bpy.context.temp_override(
                        scene=layer.id_data, view_layer=layer, active_object=obj, object=obj, edit_object=obj):
                    bpy.ops.object.mode_set(mode="OBJECT")
            finally:
                layer.objects.active = held
        except RuntimeError:   # Its poll failed meanwhile: logged, the other meshes still tried.
            LOG.exception("UV Layout: %s could not leave Edit Mode after its view layer went", obj.name)
        finally:
            for item in included:
                item.exclude = True
