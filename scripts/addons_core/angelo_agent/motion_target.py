# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which rig AI Motion acts on and where it goes (split from ``motion_card``, 500-line rule; ``motion_card``
re-exports them): the selected character, its destination among the other selected objects, and whether retargeting
can read the rig."""


def character(scope):
    """The selected rig: the active armature, or the armature deforming the active mesh, of the launch's one scene
    (``card_scene.Scope``: its view layer's active object, never another scene's)."""
    obj = scope.active()
    if obj is not None and obj.type == 'ARMATURE':
        return obj
    if obj is not None and obj.type == 'MESH':
        for modifier in obj.modifiers:
            if modifier.type == 'ARMATURE' and modifier.object is not None:
                return modifier.object
        if obj.parent is not None and obj.parent.type == 'ARMATURE':
            return obj.parent
    return None


def destination(scope, rig):
    """(kind, object): a selected curve to follow, or another selected object to walk to, or ("free", None), from the
    launch's one scene (``card_scene.Scope``). The card holds it by identity (card_identity), never by its name."""
    others = [o for o in scope.selected() if o is not rig and o.parent is not rig
              and not any(m.type == 'ARMATURE' and m.object == rig for m in getattr(o, "modifiers", ()))]
    for obj in others:
        if obj.type == 'CURVE':
            return "path", obj
    return ("reach", others[0]) if others else ("free", None)


def _humanoid(rig):
    """Whether retargeting can read the rig (hips and legs found by layout, skeleton_roles), as admission checks."""
    if rig is None:
        return False
    try:
        from .game_rig import role_map
        roles = role_map(rig)[0]
    except Exception:   # noqa: BLE001 - a rig the role mapper can't read is not one motion can go on.
        return False
    return "Hips" in roles and {"LeftUpperLeg", "RightUpperLeg"} <= set(roles)
