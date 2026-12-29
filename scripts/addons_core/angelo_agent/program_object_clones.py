# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private object and dependency copies for a native program's stage."""

import contextlib

from . import exact_fence, stage_names
from .legacy_names import PROGRAM_STAGE
from .program_dependencies import MAX_STAGE_IDS, _uid
from .program_jobs import ProgramError


# Stage-only ID property mapping a cloned material/node-group back to its live source on commit.
MATERIAL_SOURCE = "_angelo_stage_source_uid"

_OBJECT_ONLY_KINDS = frozenset({"transform", "parent_set", "visibility_set", "collection_link",
                                "rename", "constraint_add", "constraint_configure"})


def _object_only_program(binding):
    """True only when APPLY operations provably write Object-level DNA fields, never Object.data."""
    program = binding.get("program") if isinstance(binding, dict) else None
    if not isinstance(program, dict) or program.get("mode") != "APPLY":
        return False
    operations = program.get("operations") or ()
    if not operations:
        return False
    from .action_properties import data_family
    for operation in operations:
        kind = operation.get("kind")
        if kind in _OBJECT_ONLY_KINDS:
            continue
        if kind == "property_set":
            params = operation.get("parameters") or {}
            paths = list((params.get("properties") or {}).keys())
            if params.get("path"):
                paths.append(params["path"])
            if paths and all(data_family(path) is None for path in paths):
                continue
        return False
    return True


class ProgramObjectClonesMixin:
    def _track(self, stage, block):
        if block is None:
            return None
        key = _uid(block)
        if key:
            owned_uids = stage.extras.get("_owned_uids")
            if owned_uids is None or len(owned_uids) != len(stage.owned_ids):
                owned_uids = {_uid(item) for item in stage.owned_ids if _uid(item)}
                stage.extras["_owned_uids"] = owned_uids
            if key not in owned_uids:
                stage.owned_ids.append(block)
                owned_uids.add(key)
                if len(stage.owned_ids) > MAX_STAGE_IDS:
                    raise ProgramError("The private stage exceeds its dependency ID budget", code='LIMIT_EXCEEDED')
        elif not any(item == block for item in stage.owned_ids):
            stage.owned_ids.append(block)
            if len(stage.owned_ids) > MAX_STAGE_IDS:
                raise ProgramError("The private stage exceeds its dependency ID budget", code='LIMIT_EXCEEDED')
        return block


    def _clone_action(self, stage, block):
        animation = getattr(block, "animation_data", None)
        if animation is None:
            return
        if animation.use_tweak_mode:   # Blender keeps the tweaked strip's Action fixed: no private copy can stand in.
            from .scene_read_values import label
            raise ProgramError("%s's NLA is in tweak mode; exit tweak mode first" % label(block.name),
                               code='UNSUPPORTED')
        if animation.action:
            slot_handle = getattr(animation, "action_slot_handle", None)
            live = animation.action
            animation.action = stage_names.hide(stage.extras, self._track(stage, live.copy()), live.name)
            if slot_handle is not None:
                with contextlib.suppress(AttributeError, TypeError):
                    animation.action_slot_handle = slot_handle
        for track in animation.nla_tracks:
            for strip in track.strips:
                if strip.action:
                    live = strip.action
                    copy = self._track(stage, live.copy())
                    strip.action = stage_names.hide(stage.extras, copy, live.name)


    def _clone_tree(self, stage, tree, stack=None):
        if tree is None:
            return None
        stack = set() if stack is None else set(stack)
        uid = _uid(tree)
        if uid in stack:
            raise ProgramError("Recursive node groups cannot be isolated by bounded native programs", code='UNSUPPORTED')
        stack.add(uid)
        result = self._track(stage, tree.copy())
        if not tree.is_embedded_data:
            stage_names.hide(stage.extras, result, tree.name)
            result[MATERIAL_SOURCE] = int(tree.session_uid)
            from .program_material_facts import record_clone
            record_clone(stage, tree, result, "group")
        self._clone_action(stage, result)
        for node in result.nodes:
            if getattr(node, "node_tree", None):
                node.node_tree = self._clone_tree(stage, node.node_tree, stack)
        return result


    def _clone_material(self, stage, material):
        private = stage_names.hide(stage.extras, self._track(stage, material.copy()), material.name)
        # No kernel edits an existing material (material kinds create new ones),
        # so commit gives the live object its original back (program_commit).
        private[MATERIAL_SOURCE] = int(material.session_uid)
        from .program_material_facts import record_clone
        record_clone(stage, material, private, "live")
        self._clone_action(stage, private)
        if private.node_tree:
            if private.node_tree == material.node_tree:
                raise ProgramError("This material's node tree did not become private", code='INTERNAL_ERROR')
            self._track(stage, private.node_tree)
            self._clone_action(stage, private.node_tree)
            for node in private.node_tree.nodes:
                if getattr(node, "node_tree", None):
                    node.node_tree = self._clone_tree(stage, node.node_tree)
        return private


    def unborrow(self, stage):
        """Give a resident stage private clones of the live materials it borrows (stage_borrowing.privatize)."""
        from .stage_borrowing import privatize

        def clone(material):
            tracked = len(stage.owned_ids)
            private = self._clone_material(stage, material)
            if stage.context is not None:  # Kernels' ownership checks read the context's set.
                stage.context.owned_ids.update(stage.owned_ids[tracked:])
            return private
        privatize(stage, clone)


    def copy_object(self, stage, handle, *, pre_copy=None):
        exact_fence.end()
        if handle in stage.objects:
            return  # Native preparation already isolated the complete graph.
        obj = stage.originals[handle]
        from . import stage_copy
        duplicate = (pre_copy if pre_copy is not None
                     else stage_copy.copy_isolated(obj, lambda block: self._track(stage, block)))
        stage.logical_names[handle] = obj.name
        duplicate.name = "__angelo_copy_" + stage.scene[PROGRAM_STAGE[0]][:8] + "_" + obj.name
        from . import stage_borrowing
        data_shared = False
        if obj.data is not None:
            cow_key = None
            if _object_only_program(stage.binding):
                data_mats = getattr(obj.data, "materials", ())
                if not any(m is not None and stage_borrowing.borrows(stage, m) for m in data_mats):
                    cow_key = _uid(obj.data)
            cow_map = stage.extras.setdefault("_cow_data_clones", {}) if cow_key is not None else None
            if cow_map is not None and cow_key in cow_map:
                duplicate.data = cow_map[cow_key]
                data_shared = True
            else:
                duplicate.data = stage_names.hide(stage.extras, self._track(stage, obj.data.copy()), obj.data.name)
                if getattr(duplicate.data, "shape_keys", None):
                    if duplicate.data.shape_keys == obj.data.shape_keys:
                        raise ProgramError("This object's shape-key data cannot be isolated safely", code='INTERNAL_ERROR')
                    stage_names.hide(stage.extras, self._track(stage, duplicate.data.shape_keys), obj.data.shape_keys.name)
                    # Shape-key animation is private too: a staged key edit never writes the live Action.
                    self._clone_action(stage, duplicate.data.shape_keys)
                self._clone_action(stage, duplicate.data)
                if cow_map is not None:
                    cow_map[cow_key] = duplicate.data
        self._clone_action(stage, duplicate)
        # One private copy per live material, however many of the object's slots hold it: two copies split one
        # material's faces between two names, and a check over all its faces counted half of them. A material
        # the program cannot write stays live in its slots instead (stage_borrowing).
        clones = {}

        def clone(material):
            uid = _uid(material)
            if uid not in clones:
                clones[uid] = self._clone_material(stage, material)
            return clones[uid]

        if not data_shared and hasattr(duplicate.data, "materials"):
            for index, material in enumerate(tuple(duplicate.data.materials)):
                if material is None:
                    continue
                if stage_borrowing.borrows(stage, material):
                    stage_borrowing.record(stage, handle, "DATA", index, material)
                    continue
                duplicate.data.materials[index] = clone(material)
        # OBJECT-linked material slots are independent from the copied data.
        for index, slot in enumerate(duplicate.material_slots):
            if slot.link == "OBJECT" and slot.material:
                if stage_borrowing.borrows(stage, slot.material):
                    stage_borrowing.record(stage, handle, "OBJECT", index, slot.material)
                    continue
                slot.material = clone(slot.material)
        if duplicate.modifiers:
            for modifier in duplicate.modifiers:
                if getattr(modifier, "node_group", None):
                    modifier.node_group = self._clone_tree(stage, modifier.node_group)
        if getattr(duplicate, "particle_systems", ()):
            from .action_particles import clone_settings
            clone_settings(self, stage, duplicate)  # Shared ParticleSettings: each system gets a marked private copy.
        stage.objects[handle] = duplicate
        stage.collection.objects.link(duplicate)
