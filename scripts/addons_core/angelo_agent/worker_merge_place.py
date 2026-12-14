# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Placement transform, collection mirroring, view-layer visibility and scripted-datablock helpers for ``worker_merge``."""

from contextlib import suppress

LIMIT = 4096   # Names per kind a view state carries (as ``live_layout``).


def _matrix(placement):
    from mathutils import Euler, Matrix, Vector
    return Matrix.LocRotScale(Vector(placement["location"]), Euler(placement["rotation"]).to_quaternion(),
                              Vector(placement["scale"]))


def _remap(copy, mapping):
    """Object pointers of ``copy``'s modifiers and constraints that point inside the part point inside the copy."""
    for stack in (copy.modifiers, copy.constraints):
        for item in stack:
            for prop in item.bl_rna.properties:
                if prop.type == "POINTER" and getattr(prop, "fixed_type", None) is not None \
                        and prop.fixed_type.identifier == "Object" and not prop.is_readonly:
                    target = getattr(item, prop.identifier)
                    if target is not None and target in mapping:
                        setattr(item, prop.identifier, mapping[target])


def view_state(scene, view_layer):
    """The worker's view-layer visibility (its layout's ``view``, sent with each save): its collections excluded or
    hidden in the view layer and its objects hidden there. None of it is in what a merge appends."""
    excluded, hidden = [], []
    stack = list(view_layer.layer_collection.children)
    while stack:
        item = stack.pop()
        if item.exclude:
            excluded.append(item.collection.name)
        if item.hide_viewport:
            hidden.append(item.collection.name)
        stack.extend(item.children)
    objects = [obj.name for obj in scene.objects if obj.hide_get(view_layer=view_layer)]
    return {"excluded": excluded[:LIMIT], "hidden": hidden[:LIMIT], "objects": objects[:LIMIT]}


def clean_view(value):
    """A view state from the worker, checked (it crosses a process boundary); empty when it is not one."""
    clean = {}
    for key in ("excluded", "hidden", "objects"):
        items = value.get(key) if isinstance(value, dict) else None
        listed = items if isinstance(items, list) else []
        clean[key] = [item for item in listed if isinstance(item, str) and item][:LIMIT]
    return clean


def _tree(objects, collections, layout):
    """(top collections, objects directly in the scene) of the part as its worker's scene holds them: its layout's
    names when the worker reported them, else what nothing else holds (an object no collection holds is then
    taken as the scene's own)."""
    if layout is not None and not layout.get("truncated"):
        return ([collections[name] for name in layout["collections"] if name in collections],
                [objects[name] for name in layout["objects"] if name in objects])
    children = {child for collection in collections.values() for child in collection.children}
    held = {obj for collection in collections.values() for obj in collection.objects}
    return ([c for c in collections.values() if c not in children], [o for o in objects.values() if o not in held])


def _mirror(collection, instance, made, own):
    """``collection`` again for one copy of the part: its own visibility, its children, and the copy's objects."""
    if collection in made:
        return made[collection]
    import bpy
    copy = made[collection] = own(bpy.data.collections.new(collection.name))
    for flag in ("hide_viewport", "hide_render", "hide_select"):
        setattr(copy, flag, getattr(collection, flag))
    for obj in collection.objects:
        if obj in instance:
            copy.objects.link(instance[obj])
    for child in collection.children:
        copy.children.link(_mirror(child, instance, made, own))
    return copy


def _layer_collections(layer, found):
    for child in layer.children:
        found.setdefault(child.collection, []).append(child)
        _layer_collections(child, found)
    return found


def _identity(placement):
    return (placement["location"] == [0.0, 0.0, 0.0] and placement["rotation"] == [0.0, 0.0, 0.0]
            and placement["scale"] == [1.0, 1.0, 1.0])


def _hide(view_layer, hidden):
    """The workers' view-layer visibility on the lead's view layer: objects first (an excluded collection's objects
    have no Base to hide), then hidden and excluded collections."""
    for view, _collections, objects in hidden:
        for name in view["objects"]:
            obj = objects.get(name)
            if obj is not None:
                with suppress(RuntimeError):   # Only in collections this view layer excludes: no Base, nothing shows.
                    obj.hide_set(True, view_layer=view_layer)
    layers = _layer_collections(view_layer.layer_collection, {}) if any(v["hidden"] or v["excluded"]
                                                                        for v, _c, _o in hidden) else {}
    for key, field in (("hidden", "hide_viewport"), ("excluded", "exclude")):
        for view, collections, _objects in hidden:
            for name in view[key]:
                for item in layers.get(collections.get(name), ()):
                    setattr(item, field, True)


def _holder_key(obj, pinned):
    """Stable identity key for Blender RNA wrappers (``as_pointer()``) or pure-Python test doubles (pinned ``id()``
    so CPython cannot recycle wrapper addresses while traversing)."""
    as_ptr = getattr(obj, "as_pointer", None)
    if callable(as_ptr):
        try:
            ptr = int(as_ptr())
            if ptr:
                return ("ptr", type(obj).__qualname__, ptr)
        except Exception:  # noqa: BLE001
            pass
    pinned.append(obj)
    return ("id", id(obj))


def embedded_holders(block, *, seen=None, pinned=None):
    """Yield ``(holder, label_suffix)`` for ``block`` and any embedded sub-IDs (node trees on materials, worlds,
    lights, textures, line styles, scenes; shape keys; compositor node groups; nested node trees). Uses Blender's
    underlying C pointer (``as_pointer()``) so recycled ``BPy_StructRNA`` wrappers never skip distinct trees or
    re-traverse shared DAGs quadratically."""
    if seen is None:
        seen = set()
    if pinned is None:
        pinned = []
    stack = [(block, "")]
    while stack:
        current, suffix = stack.pop()
        if current is None:
            continue
        ident = _holder_key(current, pinned)
        if ident in seen:
            continue
        seen.add(ident)
        yield current, suffix
        for attr, tag in (("node_tree", " (node tree)"), ("compositing_node_group", " (compositor)"),
                          ("shape_keys", " (shape keys)")):
            sub = getattr(current, attr, None)
            if sub is not None and _holder_key(sub, pinned) not in seen:
                stack.append((sub, suffix + tag))
        nodes = getattr(current, "nodes", None)
        if nodes is not None:
            for node in nodes:
                sub = getattr(node, "node_tree", None)
                if sub is not None and _holder_key(sub, pinned) not in seen:
                    stack.append((sub, suffix + " (nested node tree)"))


def _scripted_datablocks(bpy, owned_uids):
    """Return names of appended datablocks carrying SCRIPTED Python drivers (including embedded node trees / shape
    keys) or ``use_module`` text scripts."""
    from . import render_drivers
    from .worker_material_check import added_kinds
    found = []
    seen, pinned = set(), []
    kinds = list(dict.fromkeys((*added_kinds(bpy), *render_drivers.DATA, "texts")))
    for kind in kinds:
        for item in getattr(bpy.data, kind, ()):
            if int(getattr(item, "session_uid", -1)) not in owned_uids:
                continue
            if kind == "texts" and getattr(item, "use_module", False):
                found.append(f"text:{item.name}")
                if len(found) >= 8:
                    return found
                continue
            for holder, suffix in embedded_holders(item, seen=seen, pinned=pinned):
                anim = getattr(holder, "animation_data", None)
                if anim is None:
                    continue
                for fc in getattr(anim, "drivers", ()):
                    drv = getattr(fc, "driver", None)
                    if drv is not None and getattr(drv, "type", None) == "SCRIPTED":
                        found.append(f"{kind}:{item.name}{suffix}")
                        break
                if len(found) >= 8:
                    return found
    return found
