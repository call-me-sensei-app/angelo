# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's Unwrap: an object to bake onto without a UV map gets one, from the card's notice.

Contract: doc/angelo/long_jobs.rst, "Texture sets" (The Bake Maps card). UV Layout's own runner (``angelo.uv_layout_run``,
Smart Project at the card's size) on that object only; the card redraws until it has UVs and Bake comes back. Main
thread only.
"""

import bpy


def _shows(area, obj, layer):
    """``area``'s main region when it is a 3D view that draws ``obj`` from ``layer`` (its Local View and local
    collections included: Blender's UV operators skip a mesh the context's 3D view does not show), else None."""
    if getattr(area, "type", None) != "VIEW_3D":
        return None
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    space = getattr(getattr(area, "spaces", None), "active", None)
    return region if region is not None and obj.visible_get(view_layer=layer, viewport=space) else None


def _outer_context(host, window, layer, obj):
    """The window, area and main region Unwrap runs in: while ``window`` shows ``layer``, a 3D view of it that shows
    ``obj`` (the card's own area first, ``Host.origin()``), so the run's checks and Smart Project and Pack Islands
    see the same mesh; else ``{"window": window}``, Blender's window-wide view (no 3D view filters the mesh out).
    The card's area alone is not enough: a split view's other pane may be in Local View without ``obj``, and Smart
    Project then skipped it while Pack Islands left a default map (W-20 final review MUST)."""
    from . import card_host, live_windows
    same_view = (getattr(window, "scene", layer.id_data) == layer.id_data
                 and getattr(window, "view_layer", layer) == layer)
    if not same_view:
        return {"window": window}
    origin_fn = getattr(host, "origin", None)
    found = card_host.context_of(origin_fn()) if callable(origin_fn) else {}
    own = found.get("area") if found.get("window") == window else None   # The card's area, in this window only.
    areas = ([own] if own is not None else []) + [
        a for a in live_windows.areas(window) if own is None or a.as_pointer() != own.as_pointer()]
    for area in areas:
        region = _shows(area, obj, layer)
        if region is not None:
            return {"window": window, "area": area, "region": region}
    return {"window": window}


def _restore_selection(card):
    """Put the launch view layer's selection and active object back (``unwrap``), never raising from a timer."""
    saved = getattr(card, "unwrap_selection", None)
    card.unwrap_selection = None
    held = getattr(card, "unwrap_layer", None)
    layer = held() if held is not None else None   # The view layer it changed, whatever its window shows now.
    if layer is None or saved is None:
        return
    selected, active = saved
    objects = layer.objects
    try:   # In the view layer it changed, by identity: a timer's context is the first window's, maybe another scene.
        for other in objects:
            other.select_set(other.session_uid in selected, view_layer=layer)
        objects.active = next((other for other in objects if other.session_uid == active), None) if active else None
    except (ReferenceError, RuntimeError):   # That view layer or an object went meanwhile: nothing to put back.
        pass


def unwrap(card, name, host):
    """Angelo's UV Layout (Smart Project, this card's size) on that one object, as a job the card waits for. Edit
    Mode follows the view layer's selection and active object, not a context override, so the object is made the
    only selected and the active one while it runs; the person's selection comes back when it ends (or at once if
    the runner fails to start)."""
    import json
    from . import uv_layout_ops
    window, obj = host.window(), card.held.get(name)   # ``name``: the card's key, held by identity.
    if obj is None or window is None:
        return
    from . import launch_view, live_target
    from .ui_text import iface_
    layer = launch_view.layer_of(card, window)   # The launch's view layer (Unwrap is a scene action), None once gone.
    if layer is None:   # Deleted since, or (a card without a launch) no window shows its scene.
        card.error = launch_view.missing(card)
        return
    if not any(other == obj for other in layer.objects):
        return   # Moved out of that view layer meanwhile: nothing to unwrap there.
    card.unwrap_layer = live_target.view_layer_ref(layer)   # Where the selection goes back (_watch).
    objects = layer.objects
    # Every read and write names that view layer: a timer's context is another window's (_watch), never this one.
    card.unwrap_selection = ([o.session_uid for o in objects if o.select_get(view_layer=layer)],   # By identity:
                             getattr(objects.active, "session_uid", None))   # a rename keeps them, a new name is not.
    for other in objects:
        other.select_set(other == obj, view_layer=layer)
    objects.active = obj
    layout = uv_layout_ops.to_layout({"unwrap": "SMART", "texture_size": card.size})   # Else its defaults.
    outer = _outer_context(host, window, layer, obj)
    started = set()
    try:   # A 3D view showing the object outside (``_outer_context``), launch scene and view layer nested inside
        # (Blender drops a scene given beside a window showing another). UV Layout's runner keeps them for every step.
        with bpy.context.temp_override(**outer), \
                bpy.context.temp_override(scene=layer.id_data, view_layer=layer, active_object=obj, object=obj,
                                          selected_objects=[obj]):
            started = bpy.ops.angelo.uv_layout_run('INVOKE_DEFAULT', spec=json.dumps(layout),
                                                   objects=json.dumps([obj.name]))
    except (RuntimeError, TypeError) as error:   # UV Layout's own refusal, or the context guard's: on the card.
        card.error = " ".join(str(error).split()).removeprefix("Error: ")
    if not (started & {"RUNNING_MODAL"}):
        _restore_selection(card)
        card._version += 1
        host.redraw()
        return
    host.after(0.5, lambda: _watch(card, host))


def _watch(card, host):
    """Redraw while a UV layout started from the card runs, so Bake comes back when the object has UVs; then put
    the person's selection back (``unwrap``)."""
    card._version += 1
    host.redraw()
    held = getattr(card, "unwrap_layer", None)
    layer = held() if held is not None else None   # The view layer it changed, whatever its window shows now.
    if layer is not None and getattr(layer.objects.active, "mode", None) == 'EDIT':
        return 0.5   # Still laying out (in Edit Mode).
    _restore_selection(card)
    return None
