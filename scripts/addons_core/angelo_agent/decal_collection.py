# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which collection a new decal goes into (``decal.make``): the host mesh's own, in the host's own scene (the
context's scene only for a mesh in no scene)."""

import bpy

from . import live_target, scene_homes


def _included(view_layer):
    """The collections ``view_layer`` shows: not excluded or hidden in the viewport, nor under one that is."""
    found, stack = set(), [view_layer.layer_collection]
    while stack:
        layer = stack.pop()
        if not (layer.exclude or layer.hide_viewport or layer.collection.hide_viewport):   # Excluded, eye, monitor.
            found.add(layer.collection.session_uid)
            stack.extend(layer.children)
    return found


def where(host):
    """Where a new decal goes: the host's first collection of this file that only its scene holds and that scene's view
    layer shows (a linked or overridden one refuses new objects; a hidden one could not show or select it), else that
    scene's own. The scene
    is the host's: the context's when the host is in it, else the first scene that has it, so a decal never lands in
    a scene its mesh is not in (a card or a timer whose window shows another scene, card_scene). A mesh in no scene
    at all falls back to the context's scene, as before."""
    context = bpy.context
    in_context = context.scene is not None and live_target.holds(context.scene.objects, host)
    scene = context.scene if in_context or not host.users_scene else host.users_scene[0]
    layer = context.view_layer if scene == context.scene else scene.view_layers[0]
    shown = _included(layer)
    # Only a collection no other scene holds: a host in a collection a Linked Copy scene shares would otherwise put
    # the decal in both scenes (scene_homes; W-20 r2 MUST-1).
    return scene_homes.home(scene, host.users_collection, usable=lambda collection: collection.session_uid in shown)
