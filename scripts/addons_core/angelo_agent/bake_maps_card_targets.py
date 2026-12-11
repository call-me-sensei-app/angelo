# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's target modes, sources and shared set controls."""

import bpy

from . import card_kit as kit
from .ui_text import iface_, n_

EACH, HIGH_TO_LOW = n_("Each object"), n_("High to low")
ONTO = n_("Bakes {sources} onto {target}. Angelo measures how far the rays reach, unless the scene's bake settings "
          "set a cage or extrusion.")
PAIRS = n_("Pairs by name: {pairs}. Angelo measures how far each pair's rays reach.")
PAIRS_SCENE = n_("Pairs by name: {pairs}. Every pair uses the scene's bake extrusion and ray distance.")
ATLAS = n_("One Texture Set for All")
ATLAS_WHY = n_("Every object into the same maps; their UVs must not overlap")


def _scene_and_layer(card):
    """The card's bound scene and view layer when bound, falling back to ``bpy.context``."""
    from . import card_scene
    scope = getattr(card, "scene_scope", None)
    if scope is not None or getattr(card, "opened_scene", None) is not None:
        _window, scene, layer = card_scene.scene_and_layer(card, scope)
        if scene is not None:
            return scene, layer or bpy.context.view_layer
    return bpy.context.scene, bpy.context.view_layer


def _pairs_text(card, pairs, most=4):
    """The first named pairs in their own text directions, with the source of their ray distances."""
    from .bake_cage import wanted
    from .rtl_isolate import isolate

    settings = _scene_and_layer(card)[0].render.bake
    name = card.held.label   # Their names now (held by identity: a rename is followed).
    shown = "; ".join("%s ← %s" % (isolate(name(low)), ", ".join(isolate(name(high)) for high in highs))
                      for low, highs in pairs[:most])
    shown += " …" if len(pairs) > most else ""
    measured = wanted({}, None, settings.cage_extrusion, settings.max_ray_distance)
    return iface_(PAIRS if measured else PAIRS_SCENE, pairs=shown)


def draw(card, b):
    if len(card.objects) > 1 and (card.active or card.pairs):
        b.segmented("mode", [("each", iface_(EACH)), ("high", iface_(HIGH_TO_LOW))],
                    "high" if card.high_to_low else "each")
        if card.high_to_low and card.pairs:
            b.gap(6)
            b.paragraph(_pairs_text(card, card.pairs), 12, kit.MUTED)
        elif card.high_to_low:
            b.gap(6)
            b.paragraph(iface_(ONTO, sources=", ".join(card.held.label(key) for key in card.objects[1:4]),
                               target=card.held.label(card.active)), 12, kit.MUTED)
        if card.high_to_low:
            _unmeasurable(card, b)
        b.gap(12)
    if len(card.aimed()) > 1:
        b.toggle("atlas", None, iface_(ATLAS), card.atlas, caption=iface_(ATLAS_WHY))
        b.gap(12)


def _unmeasurable(card, b):
    """Said before the bake when Angelo would measure the rays' reach but a target's scale differs between axes
    (``bake_cage.uniform_scale``): what the bake would refuse, and what to do (``bake_maps_facts.NON_UNIFORM_SCALE``)."""
    import numpy as np
    from .bake_cage import uniform_scale, wanted
    from .bake_maps_facts import NON_UNIFORM_SCALE
    scene, layer = _scene_and_layer(card)
    settings = scene.render.bake
    # Admission's own rule: a single target bakes with the scene's cage object when Cage is on and one is set; pairs
    # never carry one.
    cage = settings.cage_object if settings.use_cage and not card.pairs else None
    if not wanted({}, cage, settings.cage_extrusion, settings.max_ray_distance):
        return
    # As admission reads it: the evaluated object's matrix (a parent, a constraint or a driver included), from the
    # view layer's depsgraph as it stands (drawing never evaluates it).
    depsgraph = layer.depsgraph
    for key, obj in card.blocks(aimed(card)).items():
        if obj is not None and uniform_scale(np.array(obj.evaluated_get(depsgraph).matrix_world)[:3, :3]) is None:
            b.gap(6)
            b.paragraph(iface_(NON_UNIFORM_SCALE, target=card.held.label(key)), 12, kit.MUTED)
            return


def aimed(card):
    """The target of each set, or the targets sharing one."""
    if card.high_to_low and card.pairs:
        return [low for low, _highs in card.pairs]
    if card.high_to_low and card.active:
        return [card.active]
    return list(card.objects)


def node_selection(card):
    """The active node the bake can read, preferring the active object when it is eligible (the card's held
    objects: never another of the same name)."""
    from .bake_maps_card_light import active_node

    if not card.high_to_low:
        keys = [card.active] if card.active else card.objects[:1]
        found = card.blocks(keys)
        return active_node([found[key] for key in keys])
    sources = ([name for _low, highs in card.pairs for name in highs] if card.pairs else
               [name for name in card.objects if name != card.active])
    if card.active in sources:
        sources.remove(card.active)
        sources.insert(0, card.active)
    found = card.blocks(sources)
    return active_node([found[key] for key in sources])


def fields(card, found):
    """Request handles for either named pairs, a bake onto the active object, or separate targets. ``found``:
    ``{key: object}``, the card's held objects (``card.blocks``), every one present."""
    from .scene_queries import object_handle

    objects = [found[key] for key in card.objects]
    if card.high_to_low and card.pairs:
        return {"pairs": [{"target": object_handle(found[low]),
                           "sources": [object_handle(found[high]) for high in highs]}
                          for low, highs in card.pairs]}
    if card.high_to_low and card.active:
        target = found[card.active]
        fields = {"target": object_handle(target), "sources": [object_handle(obj) for obj in objects if obj != target]}
        bake = _scene_and_layer(card)[0].render.bake
        if bake.use_cage and bake.cage_object is not None:
            fields["cage"] = object_handle(bake.cage_object)
        return fields
    return {"targets": [object_handle(obj) for obj in objects]}
