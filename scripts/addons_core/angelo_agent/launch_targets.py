# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The active and selected objects a launcher acts on, in its launch's view layer (W-20 review r4 MUSTs 1-2).

Blender's ``context.active_object`` and ``context.selected_objects`` come from the window's own view layer, even
under ``temp_override(scene=...)`` (``screen_context.cc``), unless a script gives them in its override. A launcher
resolves one scene and view layer (``card_scene.launch_layer`` / ``resolve``), so:

* When the window draws that same layer, the context's objects are the launch's: the layer's own, or the ones a
  script gave in its override (``temp_override(active_object=Y)`` targets Y). Each must be held by the layer; one
  that is not is refused before anything is made.
* When the window draws another layer, an object the context gives that is exactly what that window's layer gives
  (its active object, its selection) came from the window, not the script: the launch layer's own is used instead
  (its selection as Blender gives it, with its viewport's visibility: ``card_scene.Scope.selected``; a selection is
  the window's only when it is the same objects in the same order). Anything else the context gives was given by
  the script: held by the launch layer, it is used; else refused.

Stated limit (W-20 review r3): Python cannot tell a script's override that equals the window's own value from no
override, so ``temp_override(scene=A, active_object=X)`` where X is also the window's active object reads as no
override and A's own active object is used.
"""

from .ui_text import iface_


def _window_layer(context):
    window = getattr(context, "window", None)
    return getattr(window, "view_layer", None) if window is not None else None


def _held(layer, obj):
    from . import live_target
    return obj is not None and layer is not None and \
        (layer.objects.get(obj.name) == obj or live_target.holds(layer.objects, obj))


def _refuse(layer, obj):
    from . import card_scene
    raise card_scene.Refused(iface_(card_scene.NOT_IN_SCENE, name=obj.name,
                                    scene=getattr(getattr(layer, "id_data", None), "name", "")))


def active(context, layer):
    """The active object a launch in ``layer`` acts on (see the module): a script's, the window's when it draws
    ``layer``, else ``layer``'s own; ``card_scene.Refused`` for a given one ``layer`` does not hold."""
    if layer is None:
        return None
    given, shown = getattr(context, "active_object", None), _window_layer(context)
    if given is None or (shown is not None and shown != layer and given == shown.objects.active):
        return layer.objects.active
    if not _held(layer, given):
        _refuse(layer, given)
    return given


def selected(context, layer):
    """The selected objects a launch in ``layer`` acts on (see the module), in the context's order;
    ``card_scene.Refused`` for a given one ``layer`` does not hold."""
    if layer is None:
        return []
    given, shown = list(getattr(context, "selected_objects", None) or ()), _window_layer(context)
    if shown is not None and shown != layer:
        from . import card_scene   # Blender's own selection of each layer: selected and visible (Scope.selected).
        # Exactly the window's, in its order (both walk the layer's bases): not a script's, so the launch layer's own
        # is used. Any other list ([] too, or the same objects reordered: slot order picks the assets) is explicit.
        window_selection = [obj.as_pointer() for obj in card_scene.Scope(shown.id_data, shown).selected()]
        if [obj.as_pointer() for obj in given] == window_selection:
            return card_scene.Scope(layer.id_data, layer).selected()
    stray = next((obj for obj in given if not _held(layer, obj)), None)
    if stray is not None:
        _refuse(layer, stray)
    return given
