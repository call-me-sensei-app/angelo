# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact custom-property values of a program input's datablock, for its bind and commit fingerprint
(program_dependencies._rna_values)."""

import math
from operator import getitem

from . import exact_fence
from .id_session import original_uid as _uid  # noqa: F401 (re-exported by program_dependencies)
from .program_job_state import ProgramError
from .rna_fields import group_pointer_type, property_declarations, skips_fingerprint_read, storage_refusal
from .scene_read_values import hash_value

try:
    from bpy.types import bpy_struct
except ImportError:
    bpy_struct = None

try:
    from bpy.types import _angelo_declared_enum_default, _angelo_group_member, _angelo_walk_pointer
except ImportError:  # Only the native value walk encounters registered groups.
    pass


_NO_ID_PROPERTIES = set()  # Compiled types whose keys() raises in the recorded declaration generation.
_NO_ID_PROPERTIES_GENERATION = None


def raw_custom_items(block):
    """Return the size and a lazy iterator of stored ID properties, including for a PropertyGroup."""
    if bpy_struct is not None and isinstance(block, bpy_struct):
        # The base mapping methods bypass RNA fields and Python overrides.
        keys, read = bpy_struct.keys(block), bpy_struct.__getitem__
    else:
        keys, read = block.keys(), getitem  # Host stand-ins.
    count = len(keys)
    return count, ((key, read(block, key)) for key in keys) if count else ()


def _max_items():
    from .program_dependencies import MAX_FINGERPRINT_ITEMS
    return MAX_FINGERPRINT_ITEMS


def default_group_value(rna):
    """Bind the declaration even when a group has no stored overrides."""
    key = (rna.as_pointer(), exact_fence.declaration_generation())
    return exact_fence.check("property_group_default", key, lambda: _default_group_value(rna))


def _default_group_value(rna):
    # Follow pointer declarations rather than expanding imaginary group instances.
    # Each type appears once, so a recursive declaration has a finite default.
    types, ordinals, records = [rna], {rna.as_pointer(): 0}, []
    remaining = _max_items()
    for group_type in types:
        fields = {}
        for name, prop in property_declarations(group_type, group=True).items():
            if skips_fingerprint_read(prop):
                continue
            kind = prop.type
            is_array = getattr(prop, "is_array", False)
            remaining = _charge_group_work(remaining, 1 + (prop.array_length if is_array else 0))
            if kind == "POINTER":
                child = group_pointer_type(prop)
                if child is None:
                    value = None
                else:
                    ordinal = ordinals.setdefault(child.as_pointer(), len(types))
                    if ordinal == len(types):
                        types.append(child)
                    value = {"group": ordinal}
            elif kind == "COLLECTION":
                value = []
            elif kind == "ENUM":
                if prop.is_python_callback:
                    value = _angelo_declared_enum_default(prop)
                else:
                    value = sorted(prop.default_flag) if prop.is_enum_flag else prop.default
            elif kind in {"BOOLEAN", "INT", "FLOAT", "STRING"}:
                value = [tuple(prop.array_dimensions), tuple(prop.default_array)] if is_array else prop.default
                if kind == "STRING":
                    remaining = _charge_group_work(remaining, len(value))
            else:
                continue
            fields[name] = [kind, value]
        records.append([group_type.identifier, fields])
    try:
        digest = hash_value(records)
    except ValueError as error:
        raise ProgramError("Non-finite PropertyGroup defaults cannot be staged", code="VALIDATION") from error
    return {"rna_group_default": [rna.identifier, digest]}


def _charge_group_work(remaining, count):
    if count > remaining:
        raise ProgramError("PropertyGroup storage and defaults exceed the bounded fingerprint budget", code="LIMIT_EXCEEDED")
    return remaining - count


class GroupStorage:
    """Inspect the backing keys of registered groups once per value walk."""

    def __init__(self):
        self._members_by_address = {}
        self._defaults_by_address = {}
        self._remaining = _max_items()

    def _members(self, group):
        address = bpy_struct.as_pointer(group)
        if address in self._members_by_address:
            return self._members_by_address[address]
        keys = bpy_struct.keys(group)
        count = len(keys)
        self._remaining = _charge_group_work(self._remaining, 1 + count)
        declarations = property_declarations(group.bl_rna, group=True) if count else {}
        members = {}
        for name in keys:
            prop = declarations.get(name)
            if prop is None:
                members[name] = "VALUE"
                continue
            if getattr(prop, "is_array", False):
                self._remaining = _charge_group_work(self._remaining, prop.array_length)
            try:
                state = _angelo_group_member(group, prop)
            except TypeError as error:
                raise storage_refusal(group.bl_rna.identifier, name) from error
            members[name] = "VALUE" if state == "GROUP" and group_pointer_type(prop) is None else state
        self._members_by_address[address] = members
        return members

    def is_default(self, group):
        """A default pointer group contributes no override. Only allocated children need inspection."""
        defaults = self._defaults_by_address
        address = bpy_struct.as_pointer(group)
        if address in defaults:
            return defaults[address]
        stack = [(address, group, iter(self._members(group).items()))]
        while stack:  # IDProperty groups own their children, so each stored child has one parent.
            address, holder, members = stack[-1]
            for name, state in members:
                if state == "DEFAULT":
                    continue
                if state == "GROUP":
                    child = _angelo_walk_pointer(holder, name)
                    child_address = bpy_struct.as_pointer(child)
                    if child_address not in defaults:
                        stack.append((child_address, child, iter(self._members(child).items())))
                        break
                    if defaults[child_address]:
                        continue
                for ancestor, _, _ in stack:
                    defaults[ancestor] = False
                return False
            else:
                defaults[address] = True
                stack.pop()
        return True

    def custom_values(self, group, budget):
        members = self._members(group)
        # The ordinary value walk owns the declared group pointers and collection rows.
        # Keep raw custom keys and non-default scalar storage, including unknown enum numbers.
        keys = [name for name, state in members.items() if state == "VALUE"]
        items = ((name, bpy_struct.__getitem__(group, name)) for name in keys)
        return _custom_properties(group, budget=budget, depth=1, raw_items=(len(keys), items))


def fingerprint_custom_values(value, rna, budget):
    """The struct's ID properties, or None for a type that cannot hold any."""
    global _NO_ID_PROPERTIES_GENERATION
    generation = exact_fence.declaration_generation()
    if generation != _NO_ID_PROPERTIES_GENERATION:
        _NO_ID_PROPERTIES.clear()
        _NO_ID_PROPERTIES_GENERATION = generation
    compiled = getattr(rna, "is_runtime", generation is not None) is False
    if compiled and rna.identifier in _NO_ID_PROPERTIES:
        return None
    try:
        raw_items = raw_custom_items(value)
    except TypeError:  # "This type doesn't support IDProperties": the same for every struct of the type.
        if compiled:
            _NO_ID_PROPERTIES.add(rna.identifier)
        return None
    except AttributeError:  # No mapping protocol at all (host stand-ins).
        return None
    if not raw_items[0]:
        return {}  # The common case, a node or socket without any.
    return _custom_properties(value, budget=budget, depth=1, raw_items=raw_items)


def _custom_properties(block, *, budget=None, depth=0, raw_items=None):
    """Exact custom values, bounded before ID-property group/array expansion."""
    budget = [_max_items()] if budget is None else budget

    def charge(amount, level):
        if level > 16 or amount > budget[0]:
            raise ProgramError("Exact custom-property preconditions exceed the bounded fingerprint budget", code='LIMIT_EXCEEDED')
        budget[0] -= amount

    def clean(value, level):
        charge(1, level)
        if isinstance(value, dict) or hasattr(value, "to_dict"):
            # IDPropertyGroup supports bounded mapping access. Do not call
            # to_dict(), which materializes all descendants before admission.
            count = len(value)
            if count > budget[0]:
                raise ProgramError("Exact custom-property group exceeds the bounded fingerprint budget", code='LIMIT_EXCEEDED')
            result = {}
            for key in value.keys():
                charge(1, level + 1)
                result[str(key)] = clean(value[key], level + 1)
            return result
        if isinstance(value, (list, tuple)) or hasattr(value, "to_list"):
            count = len(value)
            if count > budget[0]:
                raise ProgramError("Exact custom-property array exceeds the bounded fingerprint budget", code='LIMIT_EXCEEDED')
            return [clean(item, level + 1) for item in value]
        if isinstance(value, str):
            charge(len(value), level)
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ProgramError("Non-finite custom-property source values cannot be staged", code='VALIDATION')
            return value
        if isinstance(value, (bool, int)) or value is None:
            return value
        if hasattr(value, "as_pointer"):
            return [value.bl_rna.identifier, _uid(value)]
        raise ProgramError("Unsupported custom property in an exact program input", code='UNSUPPORTED')

    count, items = raw_custom_items(block) if raw_items is None else raw_items
    if count > budget[0]:
        raise ProgramError("Exact custom-property keys exceed the bounded fingerprint budget", code='LIMIT_EXCEEDED')
    result = {}
    for key, item in items:
        charge(1, depth)
        result[str(key)] = clean(item, depth)
    return result
