# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a new object an action makes for one scene goes, and which existing objects are that scene's.

A collection can be in several scenes at once: Blender's **New Scene ▸ Linked Copy** links the source scene's
collections into the copy (``scene_edit.cc``), and a person can link one collection under two scenes. An object in such
a collection shows in all of them. So "one of the target's collections that this scene holds" is not where an action
run for scene A may put a NEW object: that collection can also be scene B's, and the new object then appears in B,
which the action was never asked to change (W-20 review r2 MUST-1, r1 MUST-5).

The rule, for every card action:

* A new top-level object an action makes for a scene (a scatter system, face markers, a face control board, a decal,
  a bake cage) goes into a collection that ONLY that scene holds (``home``): the first such one of the target's own
  collections that can take a new object, else the scene's own root collection, which no other scene ever holds.
* A part attached to an existing object (a scatter system's wind, a light's gobo card, realized copies replacing what
  a scatter draws) follows its owner's links on purpose: it belongs to that object wherever it shows.
* An existing object an action moves or edits must be held by the scene (``card_scene.Scope.holds``); an object of a
  shared target that only another scene holds is never that scene's (``in_scene``).

Collections are walked through Blender's own ``children`` links (never the Python ``children_recursive`` accessor,
which an add-on property can shadow, ``light_owner``).
"""

from . import live_target


def tree(scene):
    """``scene``'s root collection and every collection under it, each once."""
    found, seen, stack = [], set(), [scene.collection]
    while stack:
        collection = stack.pop()
        key = collection.session_uid
        if key not in seen:
            seen.add(key)
            found.append(collection)
            stack.extend(reversed(list(collection.children)))
    return found


def exclusive(scene):
    """The session numbers of the collections in ``scene``'s hierarchy that no other scene's hierarchy holds."""
    import bpy
    own = {collection.session_uid for collection in tree(scene)}
    for other in bpy.data.scenes:
        if other != scene:
            own.difference_update(collection.session_uid for collection in tree(other))
    return own


def _takes_objects(collection):
    """Whether a new object can be linked into ``collection``: this file's own (a library's or an override's
    refuses one)."""
    return collection.library is None and collection.override_library is None


def home(scene, candidates=(), usable=None):
    """Where a new object made for ``scene`` goes: the first of ``candidates`` (usually the target's
    ``users_collection``) that only ``scene`` holds, takes new objects and passes ``usable`` (e.g. shown in the view
    layer); else ``scene.collection``. Never a collection another scene also holds."""
    own = exclusive(scene)
    for collection in candidates:
        if collection.session_uid in own and _takes_objects(collection) and (usable is None or usable(collection)):
            return collection
    return scene.collection


def included(view_layer):
    """The session numbers of the collections ``view_layer`` includes (not excluded, nor under an excluded one): an
    object linked only to others is not in that view layer, and cannot be made its active object."""
    found, stack = set(), [view_layer.layer_collection]
    while stack:
        item = stack.pop()
        if not item.exclude:
            found.add(item.collection.session_uid)
            stack.extend(item.children)
    return found


def own_collection(scene, wanted):
    """The first collection in ``scene``'s hierarchy that only ``scene`` holds and ``wanted(collection)`` accepts,
    else None: a tagged collection an action reuses (face markers) is never one another scene shares."""
    own = exclusive(scene)
    return next((collection for collection in tree(scene)
                 if collection.session_uid in own and _takes_objects(collection) and wanted(collection)), None)


def in_scene(scene, obj):
    """Whether ``scene`` holds ``obj`` itself (a linked and a local object can share a name)."""
    if scene is None or obj is None:
        return False
    return scene.objects.get(obj.name) == obj or live_target.holds(scene.objects, obj)
