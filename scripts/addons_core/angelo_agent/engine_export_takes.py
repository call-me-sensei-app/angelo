# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Named take evidence from the source, the written file, and the imported action slots."""

from collections import defaultdict
from dataclasses import dataclass, field

from .engine_reimport import _stem
from .rna_fields import property_declarations


@dataclass
class Inventory:
    spans: dict = field(default_factory=dict)
    bindings: dict = field(default_factory=dict)   # Take -> owner -> reference (action, slot).
    aliases: dict = field(default_factory=dict)    # FBX single-contributor stack name -> intended take name.
    findings: list = field(default_factory=list)   # Source bindings the preset cannot verify separately.

    def add(self, name, owner, action, slot, span=None):
        bindings = self.bindings.setdefault(name, {})
        binding = action, slot
        if owner in bindings and bindings[owner] != binding:
            raise ValueError("Ambiguous action slots for one owner in an export take")
        low, high = action.frame_range if span is None else span
        previous = self.spans.get(name, (low, high))
        self.spans[name] = min(previous[0], low), max(previous[1], high)
        bindings[owner] = binding


def _object_owners(obj):
    yield obj
    if (keys := getattr(obj.data, "shape_keys", None)) is not None:
        yield keys
    if obj.type == "CAMERA":
        yield obj.data


def _fbx_source_takes(objects, options, found):
    import bpy
    from io_scene_fbx.export_fbx_bin import _animated_bindings, _single_fit_action_slot, _take_claim_scope
    from io_scene_fbx.fbx_utils import BLENDER_OTHER_OBJECT_TYPES, get_blenderID_name
    from .engine_reimport_channels import conflicting_fbx_slot

    types = options.get("object_types")
    if types is None:
        types = {"EMPTY", "CAMERA", "LIGHT", "ARMATURE", "MESH", "OTHER"}
    if "OTHER" in types:
        types = set(types) | BLENDER_OTHER_OBJECT_TYPES
    objects_by_owner = defaultdict(set)
    for obj in objects:
        if obj.type in types:
            for owner in _object_owners(obj):
                objects_by_owner[owner].add(obj)
    if not objects_by_owner or not bpy.data.actions:
        return

    names, other_names, other_action_users = _take_claim_scope(objects_by_owner)
    assignments = defaultdict(dict)
    for owner in objects_by_owner:
        if (data := owner.animation_data) is not None:
            for action, slot in _animated_bindings(data, ()):
                if slot is not None:
                    assignments[action].setdefault(owner, {})[slot.handle] = slot

    aliases = defaultdict(set)
    for action in bpy.data.actions:
        used = assignments.get(action, {})
        bindings = {owner: next(iter(slots.values())) for owner, slots in used.items()}
        used_elsewhere = action in other_action_users
        # In the absence of a direct assignment, action slot order decides between name and user claims.
        for slot in action.slots:
            slot_type = slot.target_id_type
            name_key = slot_type, slot.name_display
            used_elsewhere = used_elsewhere or name_key in other_names
            for owner in names.get(name_key, ()):
                bindings.setdefault(owner, slot)
            for owner in slot.users():  # Includes NLA strips and Action constraints.
                if owner not in objects_by_owner:
                    used_elsewhere = True
                elif owner.id_type == slot_type:
                    bindings.setdefault(owner, slot)
                    used.setdefault(owner, {})[slot.handle] = slot

        if not bindings:
            if used_elsewhere:
                continue
            fit = _single_fit_action_slot(action, objects_by_owner)
            if fit is None:
                continue
            owner, slot = fit
            bindings[owner] = slot

        contributors = {obj for owner in bindings for obj in objects_by_owner[owner]}
        if len(contributors) == 1:
            name = get_blenderID_name((next(iter(contributors)), action))
        else:
            name = get_blenderID_name(action)
            for obj in contributors:
                aliases[get_blenderID_name((obj, action))].add(name)
        if name in found.spans:
            raise ValueError("Duplicate intended FBX take names")
        for owner, slot in bindings.items():
            found.add(name, owner, action, slot)
            slots = {slot.handle: slot} | used.get(owner, {})
            if len(slots) > 1:
                found.findings.extend(conflicting_fbx_slot(name, owner, other) for other in slots.values())
    # Losing all but one contributor changes the writer's stack name. Match surviving evidence when the alias
    # is unambiguous, without allowing it to take the place of another intended take.
    found.aliases = {alias: next(iter(names)) for alias, names in aliases.items()
                     if alias not in found.spans and len(names) == 1}


def _gltf_assignments(owner, include_nla):
    data = owner.animation_data
    if data.action is not None and data.action_slot is not None:
        yield data.action, data.action_slot
    if include_nla:
        for track in data.nla_tracks:
            strips = [strip for strip in track.strips if strip.action is not None and not strip.mute]
            if len(strips) == 1 and strips[0].action_slot is not None:
                yield strips[0].action, strips[0].action_slot


def _gltf_armature_takes(objects, found, options):
    """The glTF Actions preset also exports inactive bone actions when there is just one animated rig."""
    if (options.get("export_animation_mode", "ACTIONS") != "ACTIONS"
            or not options.get("export_anim_single_armature", True)):
        return
    rigs = [obj for obj in objects if obj.type == "ARMATURE"]
    if len(rigs) != 1 or rigs[0].animation_data is None:
        return
    import bpy
    from io_scene_gltf2.blender.com.data_path import get_channelbag_for_slot, is_bone_anim_channel
    rig = rigs[0]
    used = {bindings[rig][0] for bindings in found.bindings.values() if rig in bindings}
    for action in bpy.data.actions:
        if action in used or action == rig.animation_data.action:
            continue
        slots = []
        for slot in action.slots:
            if slot.target_id_type != "OBJECT":
                continue
            bag = get_channelbag_for_slot(action, slot)
            if bag and any(is_bone_anim_channel(curve.data_path) for curve in bag.fcurves):
                slots.append(slot)
        for index, slot in enumerate(slots):
            name = action.name if index == 0 else action.name + "-" + slot.name_display
            found.add(name, rig, action, slot)


def source_takes(objects, fmt, options):
    """All intended takes and their claimed owners, including slots of inactive actions."""
    found = Inventory()
    if not options.get("bake_anim" if fmt == "FBX" else "export_animations", True):
        return found
    if fmt == "FBX":
        _fbx_source_takes(objects, options, found)
        return found
    mode = options.get("export_animation_mode", "ACTIONS")
    merged_name = None
    if mode == "ACTIVE_ACTIONS":
        merged_name = options.get("export_nla_strips_merged_animation_name") or "Animation"
    owners = dict.fromkeys(owner for obj in objects for owner in _object_owners(obj))
    include_nla = mode == "ACTIONS"
    for owner in owners:
        if owner.id_type == "CAMERA" or owner.animation_data is None:
            continue
        seen = defaultdict(set)
        for action, slot in _gltf_assignments(owner, include_nla):
            slots = seen[action]
            # glTF merges by action name. Additional slots of that action on the same owner get their own name.
            handle = slot.handle
            has_other_slot = bool(slots) and (len(slots) > 1 or handle not in slots)
            name = merged_name or (action.name + "-" + slot.name_display if has_other_slot else action.name)
            slots.add(handle)
            found.add(name, owner, action, slot)
    _gltf_armature_takes(objects, found, options)
    return found


def file_takes(path, fmt, document=None):
    """The exact FBX stacks, or the glTF track names and their original animation names."""
    if fmt == "FBX":
        from .engine_export_fbx import stacks
        return stacks(path)
    from io_scene_gltf2.blender.com.gltf2_blender_utils import find_unused_name
    from .gltf_checks import read_document
    names = {}
    document = read_document(path) if document is None else document
    for index, animation in enumerate(document.get("animations", [])):
        name = animation.get("name") or "Anim_%d" % index
        names[find_unused_name(names, name)] = name
    if len(set(names.values())) != len(names):
        raise ValueError("Duplicate glTF animation names")
    return names


def match_fbx_aliases(stacks, aliases):
    """Use a single-contributor name only when the intended stack has exactly one candidate."""
    candidates = defaultdict(list)
    for name in stacks.keys() & aliases.keys():
        intended = aliases[name]
        if intended not in stacks:
            candidates[intended].append(name)
    return {names[0]: take for take, names in candidates.items() if len(names) == 1}


def python_name(name):
    from io_scene_fbx.import_fbx import validate_blend_names
    return validate_blend_names(name.encode("utf-8"))


def _prefix(name, size):
    return name.encode("utf-8")[:size].decode("utf-8", errors="ignore")


def _id_name_matches(actual, requested):
    if actual == requested:
        return True
    import bpy
    size = property_declarations(bpy.types.ID.bl_rna)["name"].length_max - 1  # Capacity includes the terminator.
    requested = _prefix(requested, size)
    if actual == requested:
        return True
    stem = _stem(actual)
    return stem != actual and stem == _prefix(_stem(requested), size - len(actual[len(stem):]))


def _created_actions(expected, actions, compatible):
    """Associate file records with new IDs in creation order, checking the name Blender could allocate."""
    created = list(actions)
    if len(expected) == len(created) and all(compatible(record, action) for record, action in zip(expected, created)):
        yield from zip(expected, created)
        return
    # With missing or additional actions, order alone cannot identify the surviving ones.
    candidates = [[index for index, record in enumerate(expected) if compatible(record, action)] for action in created]
    counts = defaultdict(int)
    for matches in candidates:
        for index in matches:
            counts[index] += 1
    for action, matches in zip(created, candidates):
        if len(matches) == 1 and counts[matches[0]] == 1:
            yield expected[matches[0]], action


def _keyed_span(action, slot):
    from io_scene_fbx.export_fbx_bin import action_slot_curves
    ranges = [curve.range() for curve in action_slot_curves(action, slot)
              if not curve.mute and (len(curve.keyframe_points) or len(curve.sampled_points))]
    if ranges:
        return min(bounds[0] for bounds in ranges), max(bounds[1] for bounds in ranges)
    return None


def _record(found, name, owner, action, slot):
    if (span := _keyed_span(action, slot)) is not None:
        found.add(name, owner, action, slot, span)


def _resolve_targets(objects, pairs, importer):
    by_source = {pairs.get(obj.name, obj.name): obj for obj in objects}
    by_stem, materials = defaultdict(list), defaultdict(set)
    for obj in objects:
        by_stem[_stem(obj.name)].append(obj)
        for slot in obj.material_slots:
            if slot.material is not None:
                materials[_stem(slot.material.name)].add(slot.material)
    converted = python_name if importer == "PYTHON" else lambda name: name

    def resolve(target):
        for name in target.names:
            if target.kind == "MATERIAL":
                matches = materials[_stem(converted(name))]
                if len(matches) == 1:
                    yield next(iter(matches))
                continue
            obj = by_source.get(name)
            if obj is None:
                matches = by_stem[_stem(converted(name))]
                obj = matches[0] if len(matches) == 1 else None
            if obj is None:
                continue
            if target.kind == "OBJECT" and obj.type == "MESH" and obj.parent and obj.parent.type == "ARMATURE":
                continue   # Both FBX readers omit a rigged mesh's separate object animation.
            yield from (owner for owner in _object_owners(obj) if owner.id_type == target.kind)

    return resolve


def _python_bindings(found, actions, stacks, resolve):
    requests = []
    for stack in stacks.values():
        name, layer = python_name(stack.name), python_name(stack.layer)
        suffix = name if name == layer else name + "|" + layer
        owners = dict.fromkeys(owner for target in stack.targets for owner in resolve(target))
        requests.extend((stack.name, owner, owner.name + "|" + suffix) for owner in owners)

    def compatible(record, action):
        _, owner, requested = record
        return (len(action.slots) == 1 and action.slots[0].target_id_type == owner.id_type
                and _id_name_matches(action.name, requested))

    for (name, owner, _), action in _created_actions(requests, actions, compatible):
        _record(found, name, owner, action, action.slots[0])


def _native_bindings(found, actions, stacks, resolve):
    requests = [stack for stack in stacks.values() if any(owner for target in stack.keyed for owner in resolve(target))]
    for stack, action in _created_actions(requests, actions,
                                          lambda stack, action: _id_name_matches(action.name, stack.name)):
        owners = {(owner.id_type, owner.name): owner for target in stack.keyed for owner in resolve(target)}
        for slot in action.slots:
            owner = owners.get((slot.target_id_type, slot.name_display))
            if owner is not None:
                _record(found, stack.name, owner, action, slot)


def imported_takes(objects, actions, importer, takes, pairs, aliases=None):
    found = Inventory()
    if importer == "GLTF":
        actions = set(actions)
        owners = dict.fromkeys(owner for obj in objects for owner in _object_owners(obj)
                               if owner.animation_data is not None)
        for owner in owners:
            for track in owner.animation_data.nla_tracks:
                name = takes.get(track.name)
                if name is None or len(track.strips) != 1:
                    continue
                strip = track.strips[0]
                if strip.action in actions and strip.action_slot is not None:
                    _record(found, name, owner, strip.action, strip.action_slot)
    else:
        resolve = _resolve_targets(objects, pairs, importer)
        ordered = sorted(actions, key=lambda action: action.session_uid)
        if importer == "PYTHON":
            _python_bindings(found, ordered, takes, resolve)
        else:
            _native_bindings(found, ordered, takes, resolve)
    for written, intended in (aliases or {}).items():
        if written in found.spans:
            found.spans[intended] = found.spans.pop(written)
            found.bindings[intended] = found.bindings.pop(written)
    return found


def slot_evidence(objects, inventory, offsets):
    """One record per take and owning object/data role. Importers may rename or split the source slots."""
    from .engine_reimport_channels import describe_slot
    owners = defaultdict(list)
    for obj in objects:
        for owner in _object_owners(obj):
            owners[owner].append((obj.name, owner.id_type))
    evidence = {}
    for name, bindings in inventory.bindings.items():
        low, _end = inventory.spans[name]
        frames = [low + offset for offset in offsets.get(name, ())]
        evidence[name] = by_owner = {}
        for owner, (action, slot) in bindings.items():
            if owners[owner]:
                record = describe_slot(action, slot, frames)
                by_owner.update(dict.fromkeys(owners[owner], record))
    return evidence
