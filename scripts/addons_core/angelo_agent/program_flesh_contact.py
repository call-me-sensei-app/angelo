# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contact-free Flesh body detachment checks and opening-edit detachments."""

from .action_flesh_dependencies import (EVALUATION_SETTINGS, collection_membership, object_collection_pointers)
from .program_dependencies import MAX_STAGE_IDS, _bpy, _embedded_links, _mutable_dependencies, _uid
from .program_jobs import ProgramError

# Strictly contact-free typed edit kinds for a Flesh body (APPLY mode only).
# None of these mutate geometry coordinates, transforms, modifiers, pose/rig, or collider collections,
# and none read evaluated Flesh geometry.
CONTACT_FREE_KINDS = frozenset({
    "object_rename",
    "visibility_set",
    "collection_link",
    "material_principled",
    "material_assign",
    "shader_nodes",
    "material_pbr_preset",
    "node_edit",
    "property_set",
})

# Exact allowlist of object-level property_set paths that never affect Flesh geometry,
# transforms, modifiers or rest_position (display, render visibility, pass & export metadata).
CONTACT_FREE_OBJECT_PROPERTIES = frozenset({
    "hide_viewport", "hide_render", "hide_select",
    "display_type", "display_bounds_type",
    "show_wire", "show_in_front", "show_name", "show_axis", "show_bounds",
    "show_transparent", "show_texture_space",
    "color", "pass_index",
    "visible_camera", "visible_shadow", "visible_diffuse", "visible_glossy",
    "visible_transmission", "visible_volume_scatter",
    "is_holdout", "is_shadow_catcher",
    "hide_probe_volume", "hide_probe_sphere", "hide_probe_plane",
    "angelo_physics.body", "angelo_physics.mass", "angelo_physics.shape",
    "angelo_physics.fit", "angelo_physics.axis", "angelo_physics.size",
    "angelo_physics.radius", "angelo_physics.height", "angelo_physics.offset",
    "angelo_physics.collision_only",
})

# Authored check kinds that never read evaluated Flesh geometry, bounds or spatial clearance.
# Explicitly excludes dimensions, mesh_clearance, mesh_section, aim (and any unknown future check).
CONTACT_FREE_CHECK_KINDS = frozenset({
    "object_name", "object_type", "object_exists", "object_count",
    "visibility", "collection_membership",
    "material_assignment", "material_values", "node_graph", "property",
    "modifier_stack", "modifier", "constraint_values",
    "transform", "parent", "uv_layer",
    "mesh_counts", "mesh_degenerate", "mesh_manifold", "finite_coordinates",
    "shape_key", "shape_key_audit", "armature_binding",
    "keyframes", "nla", "fcurve_modifier", "animation",
})

_FLESH_SCENE_PATHS = frozenset({"frame_current"} | {"render." + name for name in EVALUATION_SETTINGS})


def initial_detachments(originals, operations):
    """Skip old pointers only for the opening edits that discard them before reading any evaluated result."""
    detached = {}
    for operation in operations:
        kind, params = operation["kind"], operation["parameters"]
        clears = (kind == "modifier_configure" and params["type"] == "FLESH"
                  and "colliders" in params["settings"] and params["settings"]["colliders"] is None)
        if kind != "modifier_remove" and not clears:
            break
        obj = originals.get(operation["target"])
        modifier = obj.modifiers.get(params["modifier"]) if obj is not None else None
        if modifier is None or modifier.type != "FLESH":
            break
        if modifier.collection is not None:
            detached.setdefault(obj, set()).add(modifier.name)
    return {obj: tuple(sorted(names)) for obj, names in detached.items()}


def _is_contact_free_property_path(path):
    return isinstance(path, str) and (path in CONTACT_FREE_OBJECT_PROPERTIES or path.startswith("active_material."))


def _is_contact_free_operation(operation):
    """Whether ``operation`` neither mutates geometry/transforms/modifiers/rig nor reads evaluated Flesh."""
    kind = operation.get("kind")
    if kind not in CONTACT_FREE_KINDS:
        return False
    params = operation.get("parameters") or {}
    if kind == "visibility_set":
        return params.get("collection") is None
    if kind == "node_edit":
        return params.get("material") is not None and params.get("modifier") is None and not params.get("world")
    if kind == "property_set":
        from . import action_properties
        values = params.get("values")
        if not isinstance(values, dict) or not values:
            return False
        if action_properties.references(values):
            return False
        return all(_is_contact_free_property_path(path) for path in values)
    return True


def _check_mentions_handle(value, handle):
    if isinstance(value, str):
        return value == handle
    if isinstance(value, dict):
        return any(_check_mentions_handle(item, handle) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_check_mentions_handle(item, handle) for item in value)
    return False


def _is_contact_free_check(check, handle):
    if not _check_mentions_handle(check, handle):
        return True
    kind = check.get("kind")
    if kind not in CONTACT_FREE_CHECK_KINDS:
        return False
    if kind == "node_graph":
        return check.get("material") is not None and check.get("modifier") is None
    if kind == "property":
        values = check.get("values")
        return isinstance(values, dict) and all(_is_contact_free_property_path(path) for path in values)
    return True


def _edits_body_collider_collections(scene, originals, obj, operations):
    """True when any ``collection_link`` in ``operations`` touches ``obj``'s Flesh collider collections."""
    link_ops = [op for op in operations if op.get("kind") == "collection_link"]
    if not link_ops:
        return False
    protected_uids, protected_names, protected_member_uids = set(), set(), set()
    remaining = MAX_STAGE_IDS

    def take(items):
        nonlocal remaining
        remaining -= items
        if remaining < 0:
            raise ProgramError("FLESH colliders exceed the stage dependency budget", code="LIMIT_EXCEEDED")

    try:
        for _mod, _field, collection in object_collection_pointers(obj):
            rows, members = collection_membership(collection, take)
            protected_uids.add(int(getattr(collection, "session_uid", 0)))
            protected_names.add(collection.name)
            for uid, row in rows:
                protected_uids.add(uid)
                protected_names.add(row[0])
            for member in members:
                if member != obj:
                    protected_member_uids.add(int(getattr(member, "session_uid", 0)) or id(member))
    except ProgramError:
        return True  # Fail closed when collider collection tree exceeds budget.
    for op in link_ops:
        params = op.get("parameters") or {}
        if params.get("mode") == "MOVE":
            target_obj = originals.get(op.get("target"))
            if target_obj is not None and (int(getattr(target_obj, "session_uid", 0)) or id(target_obj)) in protected_member_uids:
                return True
    links = [op["parameters"] for op in link_ops]
    if scene is not None and getattr(scene, "collection", None) is not None:
        from .program_collection_guard import live_collection_lookup
        _, local_by_name, _, resolve_dest = live_collection_lookup(scene)
        created = {link["collection"] for link in links
                   if link.get("create") and link["collection"] not in local_by_name}
        return any(
            link["collection"] not in created
            and (resolved := resolve_dest(link["collection"])) is not None
            and int(getattr(resolved, "session_uid", 0)) in protected_uids
            for link in links)
    return any(link["collection"] in protected_names for link in links)


def _stub_object_links(current, root):
    """Best-effort stand-in object link extraction when running host tests without Blender ``bpy``."""
    parent = getattr(current, "parent", None)
    if parent is not None:
        yield parent
    for mod in getattr(current, "modifiers", ()) or ():
        for attr in ("object", "target", "mirror_object", "offset_object", "curve", "auxiliary_target", "origin",
                     "start_cap", "end_cap"):
            linked = getattr(mod, attr, None)
            if linked is not None:
                yield linked
        col = getattr(mod, "collection", None)
        if col is not None and not (current is root and getattr(mod, "type", None) == "FLESH"):
            stack = [col]
            seen_cols = set()
            while stack:
                c = stack.pop()
                cid = _uid(c)
                if cid in seen_cols:
                    continue
                seen_cols.add(cid)
                for member in getattr(c, "objects", ()) or ():
                    yield member
                stack.extend(getattr(c, "children", ()) or ())
    pose = getattr(current, "pose", None)
    cons = list(getattr(current, "constraints", ()) or ())
    for pbone in (getattr(pose, "bones", None) or ()):
        cons.extend(getattr(pbone, "constraints", ()) or ())
    for con in cons:
        for attr in ("target", "space_object", "camera", "object"):
            linked = getattr(con, attr, None)
            if linked is not None:
                yield linked
        for sub in getattr(con, "targets", ()) or ():
            linked = getattr(sub, "target", None)
            if linked is not None:
                yield linked


def _stub_dependency_handles(by_uid, obj):
    found, queue, visited = set(), [obj], {_uid(obj)}
    while queue:
        current = queue.pop()
        for dep in _stub_object_links(current, obj):
            uid = _uid(dep)
            if uid in visited:
                continue
            if len(visited) >= MAX_STAGE_IDS:
                return set(by_uid.values())
            visited.add(uid)
            dep_handle = by_uid.get(uid)
            if dep_handle is not None:
                found.add(dep_handle)
            queue.append(dep)
    return found


def _dependency_handles(originals, handle, obj):
    """Handles in ``originals`` (other than ``handle``) that ``obj`` transitively links to via RNA."""
    if not hasattr(obj, "session_uid") or any(not hasattr(other, "session_uid") for other in originals.values()):
        return set(originals) - {handle}
    by_uid = {_uid(other): other_handle for other_handle, other in originals.items() if other_handle != handle}
    if not by_uid:
        return set()
    try:
        bpy = _bpy()
    except ImportError:
        if (getattr(obj, "bl_rna", None) is not None
                or any(getattr(other, "bl_rna", None) is not None for other in originals.values())):
            return set(by_uid.values())
        return _stub_dependency_handles(by_uid, obj)
    except Exception:
        return set(by_uid.values())  # Fail closed on _bpy() error.
    found, queue, visited = set(), [obj], {_uid(obj)}
    try:
        while queue:
            current = queue.pop()
            for block in _mutable_dependencies(current):
                for holder, prop, dependency in _embedded_links(block):
                    if isinstance(dependency, bpy.types.Object):
                        uid = _uid(dependency)
                        if uid in visited:
                            continue
                        if len(visited) >= MAX_STAGE_IDS:
                            return set(by_uid.values())
                        visited.add(uid)
                        dep_handle = by_uid.get(uid)
                        if dep_handle is not None:
                            found.add(dep_handle)
                        queue.append(dependency)
                    elif isinstance(dependency, bpy.types.Collection):
                        if (current is obj and isinstance(holder, bpy.types.Modifier)
                                and getattr(holder, "type", None) == "FLESH"
                                and getattr(prop, "identifier", None) == "collection"):
                            continue
                        remaining = MAX_STAGE_IDS - len(visited)

                        def _take(items):
                            nonlocal remaining
                            remaining -= items
                            if remaining < 0:
                                raise ProgramError("dependency budget exceeded", code="LIMIT_EXCEEDED")

                        _rows, members = collection_membership(dependency, _take)
                        for member in members:
                            uid = _uid(member)
                            if uid in visited:
                                continue
                            if len(visited) >= MAX_STAGE_IDS:
                                return set(by_uid.values())
                            visited.add(uid)
                            dep_handle = by_uid.get(uid)
                            if dep_handle is not None:
                                found.add(dep_handle)
                            queue.append(member)
    except Exception:
        return set(by_uid.values())  # Fail closed if link walk cannot run or exceeds budget.
    return found


def _program_writes_flesh_scene_settings(operations, originals):
    for op in operations:
        if op.get("target") in originals:
            continue
        if op.get("kind") == "property_set":
            values = (op.get("parameters") or {}).get("values") or {}
            if any(path in _FLESH_SCENE_PATHS for path in values):
                return True
    return False


def contact_free_detachments(scene, originals, program):
    """Flesh modifiers whose colliders need not be staged because ``program`` is strictly contact-free for their body.

    Applies ONLY in ``APPLY`` mode (never ``PREVIEW``, which renders staged geometry), when every operation
    referencing the body is in ``CONTACT_FREE_KINDS`` (with allowlisted property/material scopes), no dependency
    of the body or Flesh scene evaluation setting is mutated non-contact-freely, no ``collection_link`` edits
    the body's collider collections, and no authored check reads evaluated Flesh geometry/bounds/clearance.
    Commit never touches ``original.modifiers`` for these bodies, preserving live Flesh pointers intact.
    """
    if (program or {}).get("mode") != "APPLY":
        return {}
    operations = list((program or {}).get("operations") or ())
    if not operations or _program_writes_flesh_scene_settings(operations, originals):
        return {}
    from .action_catalog import affected_references, written_references

    checks = list((program or {}).get("expected_checks") or ())
    op_affected, op_written, op_free = [], [], []
    for op in operations:
        try:
            op_affected.append(set(affected_references(op)))
            op_written.append(set(written_references(op)))
        except (ValueError, KeyError, TypeError):
            return {}
        op_free.append(_is_contact_free_operation(op))

    flesh_by_handle = {
        handle: tuple(sorted(mod.name for mod, _, _ in object_collection_pointers(obj)))
        for handle, obj in originals.items()
    }
    if not any(flesh_by_handle.values()):
        return {}
    deps_by_handle = {h: _dependency_handles(originals, h, o) for h, o in originals.items()}
    rev_deps = {h: set() for h in originals}
    for src_handle, targets in deps_by_handle.items():
        for target_handle in targets:
            if target_handle in rev_deps:
                rev_deps[target_handle].add(src_handle)

    result = {}
    for handle, obj in originals.items():
        flesh_mods = flesh_by_handle[handle]
        if not flesh_mods:
            continue
        # Every operation referencing this body must be strictly contact-free.
        if any(handle in refs and not free for refs, free in zip(op_affected, op_free)):
            continue
        # Any object in originals that depends on this body evaluates its Flesh surface (e.g. Shrinkwrap,
        # Data Transfer, Surface/Mesh Deform, Boolean, modifier_apply, delta bounds, or evaluated checks).
        if rev_deps.get(handle):
            continue
        # No dependency of this body (parent, rig, constraint/modifier target) may be mutated non-contact-freely.
        deps = deps_by_handle.get(handle, set())
        if deps and any(not deps.isdisjoint(written) and not free for written, free in zip(op_written, op_free)):
            continue
        # No collection_link in the program may alter this body's collider collections.
        if _edits_body_collider_collections(scene, originals, obj, operations):
            continue
        # No authored check may read evaluated geometry, bounds, or spatial clearance of this body.
        if any(not _is_contact_free_check(check, handle) for check in checks):
            continue
        result[obj] = flesh_mods
    return result


