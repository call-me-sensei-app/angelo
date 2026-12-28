# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Capture ordinary object dependencies and the geometry reached through Flesh collections."""

from . import field_encodings
from .action_flesh_dependencies import (COLLIDER_KINDS, collider_modifier_problem, collection_membership,
                                        object_collection_pointers, scene_member_ids)
from .generic_settings import foreign_ids
from .object_dependencies import object_pointers as rna_object_pointers
from .refusal_codes import refusal_code
from .scene_read_fields import KNOWN_CONSTRAINTS
from .scene_read_values import BudgetExceeded, SceneQueryError, hash_value, label, session_uid, vector


def _collection_targets(scene, obj, assignments, targets, work):
    """Add collection geometry edges without overriding an ordinary edge's nested-dependency rules. Returns
    ``(collections, geometry_only, closure, reaches)``: ``reaches`` maps each collider to the closure targets that
    only colliders read (``detach`` clears them with the collection, tk-flesh4 MUST 8)."""
    collections, geometry_only, closure, reaches = {}, set(), set(), {}
    ordinary = {identity for identity, (_target, mirror_only) in targets.items() if not mirror_only}
    for collection in assignments.values():
        uid = session_uid(collection)
        if uid in collections:
            continue
        rows, members = collection_membership(collection, lambda items: work.take(items=items))
        if members:
            scene_ids = scene_member_ids(scene, work)
            members = tuple(member for member in members if session_uid(member) in scene_ids)
        # Delete can unlink an object from the scene and leave every link under the collider collection intact.
        collections[uid] = rows, tuple(session_uid(member) for member in members)
        for target in members:
            # The deform modifier skips its owner, and presses only with COLLIDER_KINDS: another member (a rig, a
            # Grease Pencil guide) is read only as what a collider's evaluation links to (its closure).
            if target == obj or target.type not in COLLIDER_KINDS:
                continue
            identity = session_uid(target)
            # Geometry-only against the body's own ordinary edges, never against what another collider's closure
            # added first: each collider's reachability is its own, whatever order the assignments are visited in
            # (review tk-flesh6 MUST 4: A shrinkwrapped to B, a collider of another layer).
            if identity in ordinary:
                continue   # An ordinary edge keeps its guards.
            geometry_only.add(identity)
            targets[identity] = target, False
            if identity in reaches:
                continue   # Already walked for another assignment.
            reads = collider_closure(target, work)   # Its parents, constraint and modifier targets...
            if obj in reads:
                continue   # Reading the body (its stale self in a copy) blocks.
            closure.add(identity)
            reached = reaches.setdefault(identity, set())
            for dependency in reads:
                targets.setdefault(session_uid(dependency), (dependency, False))
                closure.add(session_uid(dependency))
                if session_uid(dependency) not in ordinary:
                    reached.add(session_uid(dependency))
    return collections, geometry_only, closure, reaches


def collider_closure(obj, work=None):
    """Every other object ``obj``'s evaluation reads (the collider's private copy reads their copies): its parent
    chain, constraint and bone-constraint targets (an Armature constraint's ``targets`` included), modifier objects
    and the objects its data points at (a curve's bevel and taper objects), transitively, found from RNA by the
    collection-aware walk (``object_dependencies.object_pointers``). Each is a revision row, so a moved parent,
    pivot or control rig is a new revision (tk-flesh4 MUST 7). ``work`` meters each object read once per pass and
    keeps its direct reads, so several pieces on one rig walk the rig once."""
    found, queue, root = {}, [obj], session_uid(obj)
    while queue:
        for target in _direct_reads(queue.pop(), work):
            identity = session_uid(target)
            if identity != root and identity not in found:
                found[identity] = target
                queue.append(target)
    return list(found.values())


def _direct_reads(item, work):
    from .object_dependencies import object_pointers
    shared = getattr(work, "shared", None)
    key = ("flesh_closure_reads", session_uid(item))
    if shared is not None and key in shared:
        return shared[key]
    pose = getattr(item, "pose", None)
    owners = [*getattr(item, "constraints", ()), *getattr(item, "modifiers", ()),
              *(owner for bone in (getattr(pose, "bones", None) or ()) for owner in bone.constraints)]
    if work is not None:
        work.take(items=1 + len(owners))
    data = getattr(item, "data", None)
    reads = [getattr(item, "parent", None), *(object_pointers(data, collections=False) if data is not None else ())]
    reads += [target for owner in owners for target in object_pointers(owner)]
    reads = [target for target in reads if target is not None]
    if shared is not None:
        shared[key] = reads
    return reads


_BENIGN_RIGGED_MODS = frozenset({
    "MASK", "SUBSURF", "SOLIDIFY", "SMOOTH", "CORRECTIVE_SMOOTH", "WEIGHTED_NORMAL",
    "BEVEL", "TRIANGULATE", "EDGE_SPLIT", "WELD",
})


def _rigged_body_armatures(target, scene_ids, *, _depth=0):
    """When ``target`` is a non-physics MESH with benign self-contained/ARMATURE modifiers and optional clean
    in-scene ARMATURE parent (or 1-hop parent to another clean rigged MESH, e.g. garment -> body -> rig),
    return ``(extra_deps, body_mesh_ids)`` so every parent mesh & armature is fingerprinted cleanly; else None."""
    if getattr(target, "type", None) != "MESH" or getattr(target, "constraints", None):
        return None
    if getattr(target, "rigid_body", None) or getattr(target, "rigid_body_constraint", None):
        return None
    mods = list(getattr(target, "modifiers", ()) or ())
    parent = getattr(target, "parent", None)
    if not mods and parent is None:
        return None
    extra_deps, seen_ids, body_ids = [], set(), set()
    if parent is not None:
        ptype = getattr(parent, "type", None)
        pid = session_uid(parent)
        if scene_ids is not None and pid not in scene_ids:
            return None
        if ptype == "ARMATURE":
            if getattr(parent, "parent", None) is not None or getattr(parent, "modifiers", None) or getattr(parent, "constraints", None):
                return None
            seen_ids.add(pid)
            extra_deps.append(parent)
        elif ptype == "MESH" and _depth == 0:
            sub = _rigged_body_armatures(parent, scene_ids, _depth=1)
            if sub is None:
                return None
            sub_deps, sub_bodies = sub
            seen_ids.add(pid)
            extra_deps.append(parent)
            body_ids.add(pid)
            body_ids.update(sub_bodies)
            for dep in sub_deps:
                did = session_uid(dep)
                if did not in seen_ids:
                    seen_ids.add(did)
                    extra_deps.append(dep)
        else:
            return None
    has_rig_or_benign = bool(extra_deps)
    for mod in mods:
        mtype = getattr(mod, "type", None)
        if mtype in _BENIGN_RIGGED_MODS:
            has_rig_or_benign = True
            continue
        if mtype == "MIRROR" and getattr(mod, "mirror_object", None) is None:
            has_rig_or_benign = True
            continue
        if mtype == "ARMATURE":
            arm = getattr(mod, "object", None)
            if arm is None:
                has_rig_or_benign = True
                continue
            if (getattr(arm, "type", None) != "ARMATURE" or getattr(arm, "parent", None) is not None
                    or getattr(arm, "modifiers", None) or getattr(arm, "constraints", None)):
                return None
            aid = session_uid(arm)
            if scene_ids is not None and aid not in scene_ids:
                return None
            if aid not in seen_ids:
                seen_ids.add(aid)
                extra_deps.append(arm)
            has_rig_or_benign = True
            continue
        return None
    if not (extra_deps or (has_rig_or_benign and _depth == 0 and any(getattr(m, "type", None) == "ARMATURE" for m in mods))):
        return None
    return extra_deps, body_ids


def _target_state(reader, target, work, unsupported, mirror_only, collider, closure=False, scene=None,
                  rigged_body_ids=frozenset()):
    mesh = reader.geometry.mesh(target, work)
    metadata = reader.metadata
    row = {"object": reader.object_handle(target), "matrix_world": [vector(axis) for axis in target.matrix_world],
           "transform": metadata.settings(target, ("location", "rotation_mode", "rotation_euler", "rotation_quaternion",
                                                  "rotation_axis_angle", "scale", "delta_location", "delta_rotation_euler",
                                                  "delta_rotation_quaternion", "delta_scale", "hide_viewport", "hide_render")),
           "geometry": mesh["geometry_revision"] if mesh else None,
           "mesh_limitations": mesh.get("revision_limitations", []) if mesh else [],
           "rig": metadata.rig(target, work), "animation": metadata.animation(target, work),
           "data_animation": metadata.animation(target.data, work) if target.data else None,
           "shape_key_animation": metadata.animation(target.data.shape_keys, work) if getattr(target.data, "shape_keys", None) else None,
           "materials": metadata.materials(target, work)}
    unsupported.extend(row["mesh_limitations"])
    if target.type in {"CURVE", "FONT", "SURFACE"}:
        row["curve_data"] = reader.curve_data(target, work, unsupported, objects_are_rows=closure)
    elif target.type == "LATTICE":
        row["lattice_data"] = reader.lattice_data(target, work, unsupported)
    elif target.type in {"CAMERA", "LIGHT"}:
        row["camera_light"] = metadata.camera_light(target, work)
    elif target.type == "ARMATURE":
        # Every writable bone and pose-bone setting, B-Bone curves and segments included, and the armature's own
        # (Rest Position): what the rig deforms with beyond the pose channels (review tk-flesh8 MUST 4). Cached in
        # work.shared so several garments sharing one rig hash the rig once per pass instead of hitting work budgets.
        shared = getattr(work, "shared", None)
        arm_key = ("dep_armature_bones_hash", session_uid(target))
        if shared is not None and arm_key in shared:
            row["bones"] = shared[arm_key]
        else:
            from .bone_state import armature_state
            bhash = hash_value(armature_state(target, work, lambda value: label(value.name)))
            if shared is not None:
                shared[arm_key] = bhash
            row["bones"] = bhash
    elif target.type == "POINTCLOUD":
        row["pointcloud_data"] = reader.pointcloud_data(target, work, unsupported)
    elif target.type not in {"MESH", "EMPTY", "ARMATURE"}:
        unsupported.append("unfingerprinted_dependency_data:" + target.type)
    # Only the modifier-stack refusal is role-specific. Parents, constraints, drivers and live Sculpt keep
    # their existing guards. Physics may affect the transform independently of these fields.
    mirror_transform = mirror_only and not (getattr(target, "rigid_body", None) or
                                            getattr(target, "rigid_body_constraint", None))
    # A Flesh collider and what its evaluation reads (``closure``: parents, constraint and modifier targets, each a
    # row of this revision) are copied for the stage: their stacks are read by their settings, and their own parent
    # and constraints are rows too, so neither blocks an exact revision.
    bounded_stack = (closure and (target.type == "MESH" or not collider)
                     and not any(map(collider_modifier_problem, target.modifiers)))
    # Self-contained MASK modifiers (e.g. garment body-hiding masks) carry zero external pointers and cannot move the
    # dependency's transform; fingerprinting them keeps parented garments editable/deletable by typed programs.
    self_mask_only = (bool(target.modifiers) and all(getattr(m, "type", None) == "MASK" for m in target.modifiers)
                      and not (getattr(target, "rigid_body", None) or getattr(target, "rigid_body_constraint", None)))
    # A rigged character body (MESH with MASK/ARMATURE modifiers and optional ARMATURE parent whose armature is also
    # fingerprinted as a dependency row) keeps parented garments/accessories editable with exact revision tracking.
    rigged_body_only = (session_uid(target) in rigged_body_ids)
    if rigged_body_only and target.parent is not None:
        row["parent"] = reader.object_handle(target.parent)
    if target.modifiers and (bounded_stack or self_mask_only or rigged_body_only):
        row["modifiers"], limits = metadata.modifiers(target, work, textures=scene)
        unsupported.extend(limits)
    # An armature whose pose-bone constraints are strictly self-contained (e.g. COR helper Copy Rotation / Damped Track
    # or twist bones referencing only bones on the same armature, with known constraint types and no foreign IDs)
    # introduces no external nested object dependency; fingerprinting its bone_constraints keeps revision tracking exact.
    self_armature_constraints = False
    if target.type == "ARMATURE" and not target.constraints and target.parent is None and target.pose is not None:
        shared = getattr(work, "shared", None)
        sc_key = ("dep_armature_self_con", session_uid(target))
        if shared is not None and sc_key in shared:
            self_armature_constraints = shared[sc_key]
        else:
            has_con, all_self = False, True
            for bone in target.pose.bones:
                for entry in bone.constraints:
                    has_con = True
                    work.take(items=1)
                    if entry.type not in KNOWN_CONSTRAINTS or foreign_ids(entry):
                        all_self = False
                        break
                    if not all(ptr == target for ptr in rna_object_pointers(entry)):
                        all_self = False
                        break
                if not all_self:
                    break
            self_armature_constraints = has_con and all_self
            if shared is not None:
                shared[sc_key] = self_armature_constraints
    if (closure or self_armature_constraints) and (target.constraints or (target.pose and any(b.constraints for b in target.pose.bones))):
        shared = getattr(work, "shared", None)
        bc_key = ("dep_armature_con_rows", session_uid(target))
        if shared is not None and bc_key in shared:
            row["constraints"], row["bone_constraints"] = shared[bc_key]
        else:
            cons = [metadata.constraint(entry, work) for entry in target.constraints]
            bcons = [[bone.name, [metadata.constraint(entry, work) for entry in bone.constraints]]
                     for bone in (target.pose.bones if target.pose else ()) if bone.constraints]
            if shared is not None:
                shared[bc_key] = (cons, bcons)
            row["constraints"], row["bone_constraints"] = cons, bcons
    if ((target.modifiers and not (mirror_transform or bounded_stack or self_mask_only or rigged_body_only))
            or (not closure and (
                target.constraints or (target.parent and not rigged_body_only)
                or (not self_armature_constraints and target.pose and any(b.constraints for b in target.pose.bones))))):
        unsupported.append("nested_dependency_configuration")
    if target.mode == "SCULPT":
        unsupported.append("live_sculpt_dependency_requires_exact_sculpt_observation")
    return row, field_encodings.mesh_encoding(mesh)


def capture_dependencies(reader, scene, obj, work, targets, fields, captured, unsupported, detaching, offer_detach,
                         encodings=None):
    """Return completeness and the modifier names whose collider reads blocked a full revision."""
    assignments = {modifier.name: collection for modifier, _, collection in object_collection_pointers(obj)
                   if modifier.name not in detaching}
    collections, complete = None, True
    unread, dependencies, dependency_encodings, reaches, failed = set(), [], {}, {}, {}
    try:
        collections, geometry_only, closure, reaches = _collection_targets(scene, obj, assignments, targets, work)
        # Include clean in-scene ARMATUREs driving a rigged MESH dependency (e.g. garment -> body -> rig) so every
        # bone/pose change invalidates the revision cleanly instead of tripping nested_dependency_configuration.
        rigged_body_ids = set()
        scene_ids = None
        for identity, (target, mirror_only) in list(targets.items()):
            if mirror_only or identity in closure or getattr(target, "type", None) != "MESH":
                continue
            if getattr(target, "modifiers", None) or getattr(target, "parent", None) is not None:
                if scene_ids is None and scene is not None:
                    scene_ids = scene_member_ids(scene, work)
                res = _rigged_body_armatures(target, scene_ids)
                if res is not None:
                    extra_deps, sub_bodies = res
                    rigged_body_ids.add(identity)
                    rigged_body_ids.update(sub_bodies)
                    for dep in extra_deps:
                        dep_id = session_uid(dep)
                        if dep_id != session_uid(obj):
                            targets.setdefault(dep_id, (dep, False))
        # Only colliders read these: a failed read of any of them is cleared by detaching each assignment reaching it.
        detachable = geometry_only.union(*reaches.values())
        if offer_detach:
            unread.update(detachable)
        if collections:
            fields["modifier_collections"] = hash_value(list(collections.values()))
            captured["invalidation_ids"].extend(uid for rows, _ in collections.values() for uid, _ in rows)
        for identity, (target, mirror_only) in targets.items():
            work.take(items=1)
            collider = identity in geometry_only
            limit_count = len(unsupported)
            try:
                row, mesh_encoding = _target_state(reader, target, work, unsupported, mirror_only, collider,
                                                   closure=identity in closure, scene=scene,
                                                   rigged_body_ids=rigged_body_ids)
            except SceneQueryError as error:
                if identity not in detachable or refusal_code(error) != "UNSUPPORTED":
                    raise
                unsupported.append("unreadable_collider_geometry")
                failed[identity] = target.name, ["unreadable_collider_geometry"]
                continue
            dependency_encodings[row["object"]] = mesh_encoding
            dependencies.append(row)
            limits = unsupported[limit_count:] + nested_limitations(row)
            if identity in detachable and limits:
                # The stated reason of the collider's own stack beside the closed code (review tk-flesh8 MUST 6).
                reason = next(filter(None, map(collider_modifier_problem, getattr(target, "modifiers", ()))), None)
                failed[identity] = target.name, sorted(set(limits)) + ([reason] if reason else [])
            if identity in unread and not limits:
                unread.remove(identity)
        fields["dependencies"] = hash_value(dependencies)
        if encodings is not None:
            encodings["dependencies"] = field_encodings.dependencies_label(dependency_encodings)   # Targets' readers.
        captured["dependency_ids"] = list(targets)
        captured["dependencies"] = dependencies
    except BudgetExceeded:
        complete = False
    # Which collider input stopped the revision, for each assignment reaching it: a refusal names it, its reason
    # and the way out (program_flesh.revision_refusal; review tk-flesh6 MUST 5).
    captured["flesh_blockers"] = [
        {"modifier": name, "collection": collection.name, "object": failed[identity][0],
         "limitations": failed[identity][1][-4:]}
        for name, collection in sorted(assignments.items()) if collections is not None
        for identity in sorted(_reached(collections[session_uid(collection)][1], reaches) & set(failed))][:8]
    blocked = tuple(sorted(name for name, collection in assignments.items()
                           if offer_detach and (collections is None or not unread.isdisjoint(
                               _reached(collections[session_uid(collection)][1], reaches)))))
    return complete, blocked


def _reached(members, reaches):
    """A collection's colliders and the collider-only objects they read."""
    found = set(members)
    for member in members:
        found.update(reaches.get(member, ()))
    return found


def nested_limitations(value):
    """Revision limitations anywhere in captured dicts and lists, including unsupported drivers."""
    found, stack = [], [value]
    while stack:  # A material graph alone holds hundreds of containers.
        value = stack.pop()
        if isinstance(value, dict):
            found.extend(value.get("revision_limitations", ()))
            if any(not isinstance(driver, dict) or not driver.get("native") for driver in value.get("drivers") or ()):
                found.append("animation_driver_expressions")
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return found
