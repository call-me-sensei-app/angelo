# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ordered settings replay and the typed transfers for modifier stacks and NLA tracks."""
import copy
import math
from .program_jobs import ProgramError
from .program_dependencies import _RNA_SKIP
from .action_properties import PropertyPathError, data_family, plain, setting_value, value_kind
from .rna_fields import property_declarations

AUTOMATIC_MODE = "AUTO"  # The enum item that makes a paired setting's getter compute its value.


_SETTINGS_UI_FIELDS = frozenset({"is_active", "show_expanded"})
# Added objects a result lists by name (a batch can add a thousand); the count is always complete.
MAX_RESULT_ROWS = 128


def _settings(value, depth=0):
    from .generic_settings import NESTED_SETTINGS_TYPES
    from .rna_rules import DENIED_STRUCTS
    result = {}
    nested = depth or getattr(value, "type", None) in NESTED_SETTINGS_TYPES
    for prop in property_declarations(value.bl_rna).values():
        if (nested and depth < 2 and prop.type == "POINTER" and prop.is_readonly and prop.identifier not in _RNA_SKIP
                and not getattr(prop, "is_runtime", False)):
            # Simulation settings structs (cloth, soft body, collision): copied field by field.
            child = getattr(value, prop.identifier, None)
            if child is not None and not hasattr(child, "users") and child.bl_rna.identifier not in DENIED_STRUCTS:
                result[prop.identifier] = {"__struct__": _settings(child, depth + 1)}
            continue
        if prop.is_readonly or prop.identifier in _RNA_SKIP or prop.identifier in {"name", "type"} | _SETTINGS_UI_FIELDS:
            continue
        if prop.type in {"BOOLEAN", "INT", "FLOAT", "STRING", "ENUM", "POINTER"}:
            item = getattr(value, prop.identifier)
            # PointerProperty has no is_array in supported Blender builds.
            # Preserve ID/RNA identities; only numeric arrays are value tuples.
            # A matrix (two-dimensional array, e.g. Child Of's inverse) stays a
            # Matrix copy: assigning its row tuples would transpose it.
            if prop.type == "FLOAT" and len(getattr(prop, "array_dimensions", ())) > 1 and prop.array_dimensions[1] > 0:
                result[prop.identifier] = item.copy()
            else:
                result[prop.identifier] = tuple(item) if prop.type in {"BOOLEAN", "INT", "FLOAT"} and getattr(prop, "is_array", False) else item
    return result


def _live_id(value, mapping):
    # ``mapping`` (commit's ``source_map``) is keyed by session number: only data-blocks have one.
    uid = getattr(value, "session_uid", None) if value is not None else None
    return value if uid is None else mapping.get(int(uid), value)


def held_exactly(current, expected):
    """Whether ``current`` already holds ``expected`` exactly, so that writing it is a no-op.

    ``==`` is not enough: it calls -0.0 equal to 0.0, and Blender writes -0.0 wherever it computes a value (the
    inverse of an identity matrix is full of them), so a write skipped on ``==`` kept the other zero. Floats compare
    with the sign of zero (NaN holds NaN); arrays, vectors and matrices compare element by element; anything else
    (pointers, enums, flag sets, strings) compares with ``==``.
    """
    if isinstance(current, float) or isinstance(expected, float):
        if not isinstance(current, (int, float)) or not isinstance(expected, (int, float)):
            return False
        if math.isnan(current) or math.isnan(expected):
            return math.isnan(current) and math.isnan(expected)
        return current == expected and math.copysign(1.0, current) == math.copysign(1.0, expected)
    if _is_sequence(current) and _is_sequence(expected):
        return len(current) == len(expected) and all(held_exactly(a, b) for a, b in zip(current, expected))
    return current == expected


def _is_sequence(value):
    """An array value: a tuple, list, RNA array, vector, colour or matrix; never a string, a flag set or a struct."""
    return (not isinstance(value, (str, bytes, set, frozenset, dict)) and not hasattr(value, "bl_rna")
            and hasattr(value, "__len__") and hasattr(value, "__getitem__"))


def _set_settings(value, settings, mapping):
    for name, item in settings.items():
        if isinstance(item, dict) and "__struct__" in item:
            _set_settings(getattr(value, name), item["__struct__"], mapping)
            continue
        expected = _live_id(item, mapping)
        if not held_exactly(getattr(value, name), expected):
            # Only what differs: writing a value it already holds can clamp it (a fresh Build modifier's seed 0, a
            # cloth's goal spring), so a restore into a fresh modifier would change what it should keep. "Holds" is
            # exact (held_exactly): a staged -0.0 over a 0.0 is written.
            setattr(value, name, expected)
        actual = getattr(value, name)
        actual = tuple(actual) if isinstance(expected, tuple) else actual
        if actual != expected:
            raise ProgramError("A committed supported setting did not retain its staged value: " + name, code='INTERNAL_ERROR')


def touched_paths(resources):
    from .program_verification import touched_paths as paths
    return paths(resources)


def modified_row(handle, name, resources):
    from .program_verification import modified_row as row
    return row(handle, name, resources)


SETTINGS_WRITES = "settings_writes"


class _Computed:
    """A settings value the kernel computes: the log records what it left (``record_settings``)."""
    __slots__ = ()

    def __repr__(self):
        return "COMPUTED"

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


COMPUTED = _Computed()
# A computed object pointer to a new object without a program reference: "#<stage-local number>"
# (stage_new_objects.identity), which a file-backed suspension keeps while session numbers change.
UID_REFERENCE = "#"


def settings_steps(operation):
    """Ordered (target, path, value) rows for every settings path the kernel declares writing.

    The declaration is the kernel's ``resource_dependencies(...)["properties"]``, so every kernel that writes settings
    reaches the replay, never only the kinds listed here. The value is the authored one when the operation carries
    it (``parameters.values``); otherwise it is ``COMPUTED``: the kernel computes it (a framed camera, a turntable's
    frame range, a lighting preset's Look) and the log records the value the kernel left.
    """
    from .action_catalog import resource_dependencies

    parameters = operation.get("parameters")
    values = parameters.get("values") if isinstance(parameters, dict) else None
    authored = values if isinstance(values, dict) else {}
    if operation.get("kind") in {"property_set", "property_keyframe"}:
        paths = list(authored)  # Their declared properties are exactly the authored values.
    else:
        try:
            paths = resource_dependencies(operation)["properties"]
        except (ValueError, KeyError, TypeError):
            # Not a valid operation: its kernel never runs, so it logs nothing; a logged write
            # it would hide fails the log comparison closed.
            return []
    return [(operation["target"], path, authored[path] if path in authored else COMPUTED) for path in paths]


def _left_value(context, target, path):
    """The value a kernel left at ``path`` on its staged owner, in the authored (JSON) form."""
    from .action_property import _reference_of

    scene = target in getattr(context, "scene_handles", ())
    owner = context.scene if scene else context.resolve(target)

    def reference_of(obj):
        from .stage_new_objects import identity
        return _reference_of(context, obj) or UID_REFERENCE + str(identity(context.extras, obj))
    return reported_setting(owner, path, reference_of)


def record_settings(context, operation):
    """The successful kernel has written these exact values in this order."""
    rows = settings_steps(operation)
    if not rows:
        return
    log = context.extras.setdefault(SETTINGS_WRITES, [])
    for target, path, value in rows:
        if value is COMPUTED:
            value = _left_value(context, target, path)
        log.append((target, path, copy.deepcopy(value)))


def checked_settings_log(stage):
    """A retained stage may replay exactly the checked program, once and in kernel order.

    Every written setting path (``prop:`` in ``stage.changes``) must be in the log, so no kernel's settings write can
    skip replay and the storage seal, an empty log included.
    """
    expected = [step for operation in getattr(stage, "binding", {}).get("program", {}).get("operations", ())
                for step in settings_steps(operation)]
    writes = stage.extras.get(SETTINGS_WRITES, [])
    if len(writes) != len(expected) or any(
            (target, path) != (want_target, want_path) or (want is not COMPUTED and value != want)
            for (target, path, value), (want_target, want_path, want) in zip(writes, expected)):
        raise ProgramError("The staged settings writes differ from the approved program", code="OWNERSHIP")
    logged = {}
    for target, path, _value in writes:
        logged.setdefault(target, set()).add(path)
    for target, resources in getattr(stage, "changes", {}).items():
        missing = {field[5:] for field in resources if field.startswith("prop:")} - logged.get(target, set())
        if missing:
            raise ProgramError("A staged settings write is missing from the replay log: " + ", ".join(sorted(missing)),
                               code="OWNERSHIP")
    return writes


def reported_setting(owner, path, reference_of):
    from .rna_rules import resolve

    holder, prop = resolve(owner, path, allocate=False)
    value = setting_value(holder, prop)
    if prop.type == "POINTER":
        reference = reference_of(value) if value is not None else None
        return reference if value_kind(path) == "object" or reference is None else {"object": reference}
    return plain(value)


def settings_delta(backend, stage, live, staged, resources):
    """Display authored values and other readable scene changes. The storage seal is independent."""
    paths = touched_paths(resources)
    if not paths:
        return {}
    from .scene_settings import SCENE_PATHS, generic_values
    candidates = dict.fromkeys(paths)
    if live is backend.scene and any(data_family(path) is None for path in paths):
        candidates.update(dict.fromkeys(SCENE_PATHS + tuple(generic_values(live))))
    result = {}
    for path in candidates:
        try:
            before = backend._live_value(live, path)
            after = backend._staged_value(stage, staged, path)
        except (PropertyPathError, AttributeError):
            continue  # A holder can legitimately appear or disappear during the edit.
        if path in paths or not held_exactly(before, after) and not (computed_by_mode(live, path)
                                                                     or computed_by_mode(staged, path)):
            result[path] = {"before": before, "after": after}
    return result


def computed_by_mode(owner, path):
    """Whether ``path`` reads a computed value because its ``<name>_mode`` sibling is AUTO on ``owner``.

    Blender pairs a setting with an enum ``<name>_mode`` whose AUTO item makes the setting's getter report a value it
    computes (``render.threads`` reports the machine's core count while ``threads_mode`` is AUTO). That read is not
    stored state, so a difference beside an AUTO side is not an effect of the commit; a path the program wrote is
    always shown. Display only: the storage seal compares the stored bytes.
    """
    from .rna_rules import resolve
    try:
        holder, prop = resolve(owner, path + "_mode", allocate=False)
    except (PropertyPathError, AttributeError):
        return False
    return prop.type == "ENUM" and getattr(holder, prop.identifier, None) == AUTOMATIC_MODE


class SettingsReplay:
    """Resolve the same path for each setter, so replacement of a holder is safe."""

    def __init__(self, backend, stage, scope):
        self.scene, self.stage, self.scope = backend.scene, stage, scope
        self.scene_binding = stage.binding.get("scene")
        self.live = {**stage.context.aliases, **stage.originals}
        self.copied_data = set()

    def resolve(self, reference):
        if reference.startswith(UID_REFERENCE):
            # A new object a kernel made without a program reference: it commits as itself (commit's source_map).
            from .stage_new_objects import holder
            return holder(self.stage, int(reference[len(UID_REFERENCE):]))
        return self.live.get(reference)

    def apply(self, writes, isolated, replaced_worlds, kept_worlds):
        from .action_property import _write
        from .program_identities import settings_material
        from .program_preimages import isolated_world

        world_copy = None
        for reference, path, value in writes:
            scene_target = self.scene_binding is not None and reference == self.scene_binding["handle"]
            if not scene_target and reference not in self.stage.originals:
                continue  # New IDs are adopted with the result of their staged writes.
            owner = self.scene if scene_target else self.live[reference]
            staged = self.stage.scene if scene_target else self.stage.objects[reference]
            family = data_family(path)
            if family == "data":
                if not self._copy_data(reference, owner, isolated):
                    continue  # Another kernel owns the complete data replacement, including animation.
            elif family == "material":
                material = settings_material(staged.active_material, self.stage)
                from .material_sharing import record_property_edit
                record_property_edit(self.stage, material)
                if material is None:
                    continue  # A newly created material is adopted with its staged settings.
                if owner.active_material != material:
                    raise ProgramError("The edited material is no longer in its bound slot", code="STALE_SETTING")
            elif family == "world" and isolated_world(self.stage) and world_copy is None:
                live_world = owner.world
                world_copy = self._copy_world(live_world, isolated)
                owner.world = world_copy
                replaced_worlds.append((live_world, world_copy))
                kept_worlds.append(world_copy)
            if path == "render.engine" and self.scope is not None:
                self.scope.replay_engine(owner, value)
            else:
                _write(self, owner, path, value)
            if self.scope is not None:
                self.scope.record_transfer(settings_owner(staged, family), settings_owner(owner, family),
                                           "property_owner", path)
        return self.copied_data

    def _copy_world(self, world, isolated):
        from .scene_read_values import label

        isolated.append({"name": label(world.name), "data_users_before": world.users})
        copy = world.copy()
        if self.scope is not None:
            self.scope.record_transfer(self.stage.scene.world, copy, "world_assigned", self.scene_binding["handle"])
        return copy

    def _copy_data(self, reference, owner, isolated):
        if reference in self.copied_data:
            return True
        from .action_catalog import resource_dependencies
        from .program_commit import DATA_SWAP_RESOURCES
        from .scene_read_values import label

        for operation in self.stage.binding["program"]["operations"]:
            if (operation["target"] == reference and operation["kind"] != "property_set"
                    and DATA_SWAP_RESOURCES.intersection(resource_dependencies(operation)["mutates"])):
                return False
        block = owner.data
        if block.users > 1:
            isolated.append({"name": label(self.stage.logical_names[reference]), "data_users_before": block.users})
        owner.data = block.copy()
        self.copied_data.add(reference)
        return True


def settings_owner(root, family):
    attribute = {"data": "data", "material": "active_material", "world": "world"}.get(family)
    return getattr(root, attribute, None) if attribute else root


def _sync_stack(original, staged, journal):
    """Remove the live modifiers the stage removed or applied, then order the stack like the stage.

    Each removed modifier's whole state (``modifier_state.capture``: its settings and every store it owns, Geometry
    Nodes inputs included) is journaled first; ``_restore_stacks`` rebuilds it on rollback. A modifier holding a store
    no rollback could put back is refused here, before anything is removed, never dropped.
    """
    from .modifier_state import Unrestorable, capture
    names = [modifier.name for modifier in staged.modifiers]
    before = [modifier.name for modifier in original.modifiers]
    for index in reversed(range(len(original.modifiers))):
        modifier = original.modifiers[index]
        if modifier.name not in names:
            try:
                state = capture(modifier)
            except Unrestorable as error:
                raise ProgramError("Removing the modifier %r could not be undone: it holds %s (%s)"
                                   % (modifier.name, error.why, error.where), code='UNSUPPORTED') from None
            journal.append(("removed", original, index, state))
            original.modifiers.remove(modifier)
    if [modifier.name for modifier in original.modifiers] != names:
        journal.append(("order", original, before))
        for index, name in enumerate(names):
            current = [modifier.name for modifier in original.modifiers].index(name)
            if current != index:
                original.modifiers.move(current, index)
    if [modifier.name for modifier in original.modifiers] != names:
        raise ProgramError("The committed modifier stack does not match its validated staged order", code='INTERNAL_ERROR')


def _active_shape_key_name(obj):
    active = getattr(obj, "active_shape_key", None)
    return active.name if active is not None else None


def _shape_key_index(blocks, name):
    if hasattr(blocks, "find"):
        return blocks.find(name)
    return next((index for index, block in enumerate(blocks) if block.name == name), -1)


def _journal_shape_key_index(obj):
    """Previous ``active_shape_key_index`` that restores ``ob->shapenr`` exactly on rollback.

    Blender's RNA getter returns ``max(ob->shapenr - 1, 0)``, collapsing ``shapenr == 0`` (no active key)
    and ``shapenr == 1`` (``Basis``) onto ``0``, while the setter writes ``ob->shapenr = value + 1``.
    When ``obj`` holds shape keys and ``active_shape_key`` is ``None`` at index ``0``, ``ob->shapenr`` is
    ``0``, so journaling ``-1`` restores ``ob->shapenr = 0`` cleanly (matching the native fingerprint).

    Limit: when an object has no shape keys (``data.shape_keys is None``), Blender RNA exposes
    ``active_shape_key is None`` and ``active_shape_key_index == 0`` for both ``ob->shapenr == 0`` and
    ``ob->shapenr == 1``. If a program explicitly writes ``active_shape_key_index`` (e.g. ``= 0``) on a
    keyless mesh, the preimage is ambiguous and the journal records ``0``; rolling back that write leaves
    ``ob->shapenr == 1`` on an object that started at ``0``, which the native mesh fingerprint detects
    even though both states expose no active key.
    """
    index = obj.active_shape_key_index
    keys = getattr(getattr(obj, "data", None), "shape_keys", None)
    if index == 0 and keys is not None and len(keys.key_blocks) and getattr(obj, "active_shape_key", None) is None:
        return -1
    return index


def transfer_active_shape_key(original, staged, journal, error_type=None):
    """Copy the staged active shape key onto a live object that has shape keys, journaled for rollback.

    Compares the active key by name (including ``None``) rather than ``active_shape_key_index`` alone:
    Blender reports index ``0`` both when no key is active (``shapenr == 0``, right after swapping in
    data that gained its first shape keys) and when ``Basis`` is active (``shapenr == 1``).
    """
    keys = getattr(getattr(original, "data", None), "shape_keys", None)
    if keys is None or not len(keys.key_blocks):
        return
    staged_name = _active_shape_key_name(staged)
    live_name = _active_shape_key_name(original)
    if staged_name == live_name:
        return
    if staged_name is None:
        if staged.active_shape_key_index != 0:
            return
        target_index = -1
    else:
        target_index = _shape_key_index(keys.key_blocks, staged_name)
        if target_index < 0:
            return
    journal.append((original, "active_shape_key_index", _journal_shape_key_index(original)))
    original.active_shape_key_index = target_index
    if _active_shape_key_name(original) != staged_name:
        raise (error_type or (lambda msg: ProgramError(msg, code='INTERNAL_ERROR')))(
            "A committed active shape key did not retain its staged value")


def active_state(obj):
    """The object's active modifier and active NLA track, for a rollback to set again.

    ``modifiers.new`` and ``nla_tracks.new`` activate what they add, a rollback's
    re-created modifiers included, so commit and rollback move the active flags.
    A track is named by index and name: rebuilt tracks are new RNA, never the old pointer.
    """
    tracks = obj.animation_data.nla_tracks if obj.animation_data else None
    track = next(((index, item.name) for index, item in enumerate(tracks or ()) if item.active), None)
    return obj.modifiers.active.name if obj.modifiers.active else None, track


def restore_active_state(obj, state):
    modifier, track = state
    obj.modifiers.active = obj.modifiers.get(modifier) if modifier is not None else None
    tracks = obj.animation_data.nla_tracks if obj.animation_data else None
    if tracks is not None:
        index, name = track if track is not None else (None, None)
        same = index is not None and index < len(tracks) and tracks[index].name == name
        tracks.active = tracks[index] if same else None


def _restore_stacks(journal):
    for _kind, obj, records in [entry for entry in journal if entry[0] == "constraints"]:
        from .operator_state import restore_constraints  # A constraint stack sync_constraints replaced.
        restore_constraints(obj, records)
    removed = [entry for entry in journal if entry[0] == "removed"]
    for _kind, obj, index, record in sorted(removed, key=lambda entry: entry[2]):
        from .modifier_state import restore
        modifier = obj.modifiers.new(record["name"], record["type"])
        restore(modifier, record, {})   # Every setting and store it had, proven by capturing it again.
        obj.modifiers.move(len(obj.modifiers) - 1, min(index, len(obj.modifiers) - 1))
    for _kind, obj, before in [entry for entry in journal if entry[0] == "order"]:
        for index, name in enumerate(name for name in before if obj.modifiers.get(name) is not None):
            current = [modifier.name for modifier in obj.modifiers].index(name)
            if current != index:
                obj.modifiers.move(current, index)


_STRIP_SETTINGS = ("blend_type", "extrapolation", "influence", "use_animated_influence", "mute", "scale", "repeat",
                   "use_reverse", "use_sync_length", "blend_in", "blend_out")


def _append_tracks(original, staged, journal):
    """Give the live object the NLA tracks staging appended, referencing the staged Actions."""
    source = staged.animation_data
    animation = original.animation_data_create()
    for track in list(source.nla_tracks)[len(animation.nla_tracks):]:
        created = animation.nla_tracks.new()
        journal.append((animation, created))
        created.name = track.name
        for strip in track.strips:
            target = created.strips.new(strip.name, int(strip.frame_start), strip.action)
            if hasattr(strip, "action_slot"):
                target.action_slot = strip.action_slot
            for name in _STRIP_SETTINGS:
                if hasattr(strip, name):
                    setattr(target, name, getattr(strip, name))
            if (target.frame_start, target.frame_end, target.action) != (strip.frame_start, strip.frame_end, strip.action):
                raise ProgramError("A committed NLA strip does not match its staged push-down", code='INTERNAL_ERROR')
