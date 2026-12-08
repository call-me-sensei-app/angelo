# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Face Expressions card's steps (split from ``face_rig_card``, 500-line rule; ``FaceCard._run`` calls ``run``):
an operator on the face in the face's own scene and view layer, whichever scene its window shows (card_scene).

The overrides nest, as bevel_edit_view: the window (and its 3D view) outside, the face's scene, view layer and
objects inside; a window with another scene drops a scene given beside it, which the context guard refuses (a
TypeError). The selection is set in that view layer, named. Each step is a direct ``bpy.ops.angelo`` call, so the
write-sink reader follows every one (test_native_write_sinks). Main thread only.
"""

import contextlib

import bpy

from . import live_windows
from .display_text import operator_reason
from .ui_text import iface_


def run(card, face, operator, host, **options):
    """``operator`` (find, make, controls, record, record_stop, or capture) on ``face`` and the card's parts; '' when
    it ran, else the reason, said on the card."""
    from . import card_scene
    from .face_rig_card import FAILED_STEP
    parts = card.part_objects()
    window, scene = host.window(), card_scene.scene_of(card)   # The face's scene, also for a stop (card_scene).
    # The launch's view layer (launch_view.layer_of), else its window's while it shows the face's scene, else the
    # first of that scene's that has the face; the face must be in it before any selection changes.
    from . import launch_view
    chosen = launch_view.layer_of(card, window)
    if chosen is None and getattr(card, "scene_scope", None) is not None:   # Its launch layer deleted: never another.
        return iface_(launch_view.LAYER_GONE)
    if chosen is not None:
        layers = [chosen] if any(obj == face for obj in chosen.objects) else []
    else:
        layers = [vl for vl in (scene.view_layers if scene is not None else ())
                  if any(obj == face for obj in vl.objects)]   # By identity: never a linked one of its name.
    if not layers:
        return iface_(card_scene.SCENE_GONE)
    layer = layers[0]
    outer = {"window": window} if window is not None else {}
    area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
    if area is not None:
        outer["area"] = area
    inner = {"scene": scene, "view_layer": layer, "active_object": face, "object": face,
             "selected_objects": [face, *parts]}
    stack = contextlib.ExitStack()
    try:   # Only entering them may raise the context guard's TypeError: said on the card, and nothing ran.
        stack.enter_context(bpy.context.temp_override(**outer))
        stack.enter_context(bpy.context.temp_override(**inner))
    except TypeError as error:
        stack.close()
        return operator_reason(error)
    with stack:
        try:
            for obj in layer.objects:   # That view layer's selection, never the context's (another scene's).
                obj.select_set(obj == face or obj in parts, view_layer=layer)
            layer.objects.active = face
            result = _step(operator, options)
        except (ReferenceError, RuntimeError) as error:   # The operator's own report, or the face left that layer:
            return operator_reason(error)                 # nothing ran, said on the card.
    return "" if result & {"FINISHED", "RUNNING_MODAL"} else iface_(FAILED_STEP)


def _step(operator, options):
    """The step's operator, called directly (never by a computed name)."""
    if operator == "find":
        return bpy.ops.angelo.face_markers("EXEC_DEFAULT", **options)
    if operator == "make":
        return bpy.ops.angelo.face_expressions("EXEC_DEFAULT", **options)
    if operator == "controls":
        return bpy.ops.angelo.face_controls("EXEC_DEFAULT")
    if operator == "record":
        return bpy.ops.angelo.face_live_record("EXEC_DEFAULT", action="START")
    if operator == "record_stop":
        return bpy.ops.angelo.face_live_record("EXEC_DEFAULT", action="STOP")
    return bpy.ops.angelo.face_capture("INVOKE_DEFAULT")   # The take is a file the person picks in the browser.
