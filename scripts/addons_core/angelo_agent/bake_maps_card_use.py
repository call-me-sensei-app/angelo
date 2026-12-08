# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake Maps' Use Baked Material (split from ``bake_maps_card``, 500-line rule): each target its baked material, one
Undo step, by identity only (doc/angelo/ui_kit.rst, "Cards hold user data by identity").

* The result must be this card's own finished job (``card.job``, done): a stale or another job's record changes
  nothing.
* Targets are the card's held objects (followed through renames), each still in the card's own scene
  (``card_scene.scene_of``); the materials are the ones the job made, by the session ids it recorded
  (``material_uids``). Every pair is checked before anything is written: a deleted target or material, or a target
  no longer in the card's scene, refuses the whole step with its name.
* A target whose mesh other objects share gets the material on its own (object-linked) slots, so no other object,
  in this scene or another, changes with it.
"""

import bpy

from .card_identity import ELSEWHERE, GONE, find
from .ui_text import iface_


def pairs(card):
    """``(pairs, refusal)``: ``[(object, material)]`` to write, or the refusal (and no pairs)."""
    from . import card_scene
    record = card.record or {}
    if card.phase != "done" or not card.job or record.get("id") != card.job or record.get("status") != "done":
        return [], ""   # Nothing finished here to use (Use shows only on a done card): nothing changes.
    receipt = record.get("receipt", {})
    made, uids = receipt.get("materials") or [], receipt.get("material_uids") or []   # One per target, in order.
    scene = card_scene.scene_of(card)
    in_scene = list(scene.objects) if scene is not None else []   # Compared by identity (==: the same block).
    targets, found = card.blocks(card.aimed()), []
    for index, (key, material_name) in enumerate(zip(card.aimed(), made)):
        if not isinstance(material_name, str):
            continue   # That target's material could not be made: its object keeps its own.
        target, material = targets[key], find("materials", uids[index] if index < len(uids) else None)
        if target is None:
            return [], iface_(GONE, name=card.held.label(key))
        if target not in in_scene:
            return [], iface_(ELSEWHERE, name=target.name)
        if material is None:
            return [], iface_(GONE, name=material_name)
        found.append((target, material))
    return found, ""


def use(card):
    found, refusal = pairs(card)
    if refusal or not found:
        card.error = refusal
        return
    for obj, material in found:
        shared = obj.data is not None and obj.data.users > 1
        for slot in obj.material_slots:
            if shared:
                slot.link = 'OBJECT'   # Its own slot: the mesh's other users keep their materials.
            slot.material = material
    card.error = ""
    bpy.ops.ed.undo_push(message="Use baked material")  # i18n: undo history entry, named in English
