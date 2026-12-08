# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What would still hold an object a program uses up (``program_temporaries``), as Blender's delete would see it.

Blender's delete unlinks the object, then nulls every pointer still at it, silently. On the stage a program's
object is used up instead (it leaves the stage and is freed when the stage ends), so anything that would lose a
pointer is refused first, in words the model can act on (break-it 747de59edcd S-3, F1 f017f5a758d S-1/S-2, F2
be5cff256e9 S-1/N-1..N-3):

* The question is asked with the object out of its collections for the moment (``_detached``): a collection or
  scene that only links it no longer holds it, and every holder Blender's user map still reports is a pointer the
  delete would null (a scene's camera or a timeline marker's, custom properties, keying sets, strips, any ID's).
* Object dependents are ``require_deletable``'s. A holder that only objects this program used up keep, directly or
  through IDs between, went with them: the walk up holders (``keepers``) shares one frontier and one visited set
  across every direct holder, so it costs one user-map scan per level; past two levels one full reverse map serves
  the rest. The object's own data pointing back at it does not count.
* Every holder is named as the model knows it: a staged object by its name and alias, any other ID by its public
  name (``stage_names.public``), the stage scene as "the scene". A keeper the program cannot address (an ID nothing
  holds, a scene pointer no kernel sets) is said to be one it cannot clear.
"""

FREE_LEVELS = 2  # Levels walked with a scan of their own frontier; past them one full reverse map serves the rest.


def holders(context, obj, used):
    """``[(words, actionable)]`` for each holder that would still point at ``obj`` once it is used up; ``used`` are
    the private names of the objects this program used up already."""
    import bpy
    with _detached(obj):
        direct = [user for user in bpy.data.user_map(subset={obj}).get(obj, set())
                  if user != obj and not isinstance(user, bpy.types.Object)]
    found = keepers(direct, obj, used)
    rows = []
    for user in direct:
        if user in found:
            kept = found[user]
            words, actionable = describe(context, kept, obj)
            if kept != user:
                words = "%s (kept by %s)" % (describe(context, user, obj)[0], words)
            rows.append((words, actionable))
    return rows


def keepers(datablocks, consuming, used):
    """``{datablock: keeper}`` for each of ``datablocks`` something keeps once ``consuming`` and the objects named in
    ``used`` are gone: any other Object, a Scene or Collection, or an ID nothing holds ends a walk as the keeper.

    One breadth-first walk up holders for all of them, with a visited set (cycle-safe, no depth cap; user maps skip
    loop-back pointers). A holder reached from two of them is walked once, for the first: the answer whether any is
    kept is exact, and the words name at least one keeper."""
    import bpy

    def gone(obj):
        return obj == consuming or (obj.name in used and not obj.users_collection)
    found, origin, frontier = {}, {}, []
    for block in datablocks:
        if isinstance(block, (bpy.types.Scene, bpy.types.Collection)):
            found[block] = block
        else:
            origin[block] = block
            frontier.append(block)
    seen, level, index = set(frontier), 0, None
    while frontier:
        level += 1
        if level > FREE_LEVELS and index is None:
            index = bpy.data.user_map()
        scan = index if index is not None else bpy.data.user_map(subset=set(frontier))
        following = []
        for block in frontier:
            start = origin[block]
            if start in found:
                continue
            holding = [user for user in scan.get(block, ()) if user != block]
            if not holding:
                found[start] = block
                continue
            for holder in holding:
                if isinstance(holder, bpy.types.Object):
                    if not gone(holder):
                        found[start] = holder
                        break
                elif isinstance(holder, (bpy.types.Scene, bpy.types.Collection)):
                    found[start] = holder
                    break
                elif holder not in seen:
                    seen.add(holder)
                    origin[holder] = start
                    following.append(holder)
        frontier = [block for block in following if origin[block] not in found]
    return found


def describe(context, block, obj):
    """``(words, actionable)`` for a holder. A scene says which of its pointers it is where a program sets one (its
    camera, a timeline marker's): whether it holds ``obj`` is the user map's answer, never this list's, and a
    marker's camera becomes the scene's camera when Blender switches cameras."""
    import bpy
    from . import stage_names
    extras = context.extras
    if isinstance(block, bpy.types.Scene):
        parts = (["its camera"] if block.camera == obj else []) + (
            ["a timeline marker"] if any(marker.camera == obj for marker in block.timeline_markers) else [])
        return "the scene" + (" (%s)" % " and ".join(parts) if parts else ""), bool(parts)
    if isinstance(block, bpy.types.Object):
        from .program_names import current_name
        staged = {**getattr(context, "objects", {}), **getattr(context, "aliases", {})}
        reference = next((key for key, item in staged.items() if item == block), None)
        if reference is None:
            from .stage_words import public_text
            return "Object %r" % public_text(block.name, {})[:64], False
        named = "Object %r" % current_name(extras, reference, block)[:64]
        return (named + " (%s)" % reference if reference.startswith("$") else named), True
    # Any other ID is a keeper only when nothing holds it (a Collection: a pointer no kernel sets): nothing to clear.
    return "%s %r" % (type(block).__name__, stage_names.public(extras, block.name)[:64]), False


class _detached:
    """``obj`` out of every collection for the moment, then back with its view layers' state where that differs
    from a new Base (hidden, selected, active): an object checked this way is used up in the same step, or the
    refusal ends the program with its stage, so its place in each collection's order is not kept."""

    def __init__(self, obj):
        self.obj = obj

    def __enter__(self):
        obj = self.obj
        self.collections = tuple(obj.users_collection)
        self.layers, layers = [], [layer for scene in obj.users_scene for layer in scene.view_layers]
        for layer in layers:
            hidden = obj.hide_get(view_layer=layer)  # First: it brings the layer's Bases in sync.
            if layer.objects.get(obj.name) == obj:  # Only a layer with a Base for it has state to give back.
                state = (hidden, obj.select_get(view_layer=layer), layer.objects.active == obj)
                if any(state):
                    self.layers.append((layer, *state))
        for collection in self.collections:
            collection.objects.unlink(obj)
        for layer in layers:
            # The user map reads view layers' Bases as they are; this brings each in sync, so the Base of the object
            # just unlinked is gone and its scene no longer counts as holding it.
            obj.hide_get(view_layer=layer)
        return obj

    def __exit__(self, *_):
        obj = self.obj
        for collection in self.collections:
            if obj.name not in collection.objects:
                collection.objects.link(obj)
        for layer, hidden, selected, active in self.layers:  # A new Base is shown, unselected and not active.
            if hidden:
                obj.hide_set(True, view_layer=layer)
            if selected:
                obj.select_set(True, view_layer=layer)
            if active:
                layer.objects.active = obj
        return False
