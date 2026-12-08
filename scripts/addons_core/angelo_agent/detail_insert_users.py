# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preflight Insert Detail's source removal against Blender's reference graph."""

from collections import Counter, defaultdict


def _collection_parents(data, direct):
    """Find ancestors through collection membership, including unlinked collections."""
    parents = defaultdict(set)
    for collection in data.collections:
        for child in collection.children:
            parents[child].add(collection)
    ancestors, pending = set(direct), list(direct)
    while pending:
        for parent in parents[pending.pop()] - ancestors:
            ancestors.add(parent)
            pending.append(parent)
    return ancestors, parents


def _scene_memberships(scene, detail, collections):
    # The ID walk counts the Scene's embedded root plus the weak links in each view layer.
    root = scene.collection
    count = Counter(collection for collection in root.children if collection in collections)
    count[detail] = int(root.objects.get(detail.name) == detail)
    for layer in scene.view_layers:
        count[detail] += int(layer.objects.get(detail.name) == detail)
        pending = list(layer.layer_collection.children)
        while pending:
            child = pending.pop()
            if child.collection in collections:
                count[child.collection] += 1
            pending.extend(child.children)
    return count


def _tool_setting_links(scene, detail):
    """Particle edit's object follows the active object in an interactive session: transient editor state Blender
    clears with the object, never a dependent. Authored tool settings (a Copy/Paste Transform relative object, a
    sculpt gravity object) are dependents like any other reference."""
    return int(scene.tool_settings.particle_edit.object == detail)


def _consumed_brush(scene, detail):
    """A Dynamic Paint brush is found by canvases through the view layer, not an ID reference: removing it would
    take it from any canvas in the scene."""
    if not any(mod.type == 'DYNAMIC_PAINT' and mod.brush_settings is not None for mod in detail.modifiers):
        return False
    return any(mod.type == 'DYNAMIC_PAINT' and mod.canvas_settings is not None
               for obj in scene.objects if obj != detail for mod in obj.modifiers)


def has_source_dependents(data, scene, detail):
    """Ordinary links in the current scene may go. A reference outside those links must survive."""
    if any(owner != scene for owner in detail.users_scene) or _consumed_brush(scene, detail):
        return True
    direct = set(detail.users_collection)
    collections, parents = _collection_parents(data, direct - {scene.collection})
    # A collection with no scene base can still be saved as an asset or with a fake user.
    # Ancestors can retain the same contents even when the direct collection is ordinary.
    scoped = {scene.collection, *scene.collection.children_recursive}
    if (not direct or not (direct | collections) <= scoped or detail.asset_data or detail.use_fake_user or
            any(c.library or c.override_library or c.asset_data or c.use_fake_user for c in direct | collections)):
        return True
    scene_links = _scene_memberships(scene, detail, collections)
    scene_links[detail] += _tool_setting_links(scene, detail)
    # The ID walk includes modifier and constraint targets, used driver variable targets, and
    # references inside embedded IDs. Walking collection users also finds nested instances and
    # tools (e.g. Collection Info nodes) that consume the collection contents.
    for used, users in data.user_map(subset=collections | {detail}).items():
        membership = direct if used == detail else parents[used]
        for owner in users - {detail}:
            allowed = scene_links[used] if owner == scene else int(owner in membership)
            if allowed == 0 or owner.user_of_id(used) > allowed:
                return True
    return False
