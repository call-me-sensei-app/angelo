# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operator, Space and Modifier session numbers (BKE_angelo_struct_lifetime.hh) and Property.is_python_callback, in
the real app.

* A number is never 0, stays with its struct, differs between structs, and a struct made where a freed one was
  takes a new one (a modifier removed and another added, often at the same address; an operator run again).
* Reading the numbers changes nothing a file holds: two saves around reading every number are the same bytes, and a
  file read gives its spaces and modifiers new numbers (the numbers are runtime-only, Codex r3 / the coordinator).
* ``Property.is_python_callback`` identifies getters, read transforms and dynamic enum items. Exact fingerprints
  omit storage-less getters. Actual reads refuse them by name before dispatch. Static enums keep their identifiers
  and stored dynamic enums contribute numbers without running their items callbacks.

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

REPORT = {"checks": {}}
CHECKS = REPORT["checks"]


def spaces_and_modifiers():
    spaces = [space for screen in bpy.data.screens for area in screen.areas for space in area.spaces]
    modifiers = [modifier for obj in bpy.data.objects for modifier in obj.modifiers]
    return spaces, modifiers


def numbers():
    spaces, modifiers = spaces_and_modifiers()
    operators = list(bpy.context.window_manager.operators)
    return ([space.session_uid for space in spaces], [modifier.session_uid for modifier in modifiers],
            [operator.session_uid for operator in operators])


def schema_generation():
    import _bpy
    from angelo_agent import rna_schema

    # Operator registrations are public in bpy.types. PropertyGroup registrations are private.
    class ANGELO_OT_lifetime_schema(bpy.types.Operator):
        __module__ = "bpy.types"   # A registered class claiming the compiled module is still defined at run time.
        bl_idname, bl_label = "angelo.lifetime_schema", "Lifetime schema"

        def execute(self, context):
            return {'FINISHED'}

    generation = _bpy._rna_declaration_generation()
    bpy.utils.register_class(ANGELO_OT_lifetime_schema)
    obj = bpy.context.active_object or bpy.data.objects[0]
    depth = rna_schema.STRUCT_DEPTH + 1
    try:
        registered = ANGELO_OT_lifetime_schema.bl_rna
        CHECKS["blenders_own_types_are_compiled"] = all(
            not getattr(bpy.types, name).bl_rna.is_runtime and rna_schema._compiled(getattr(bpy.types, name).bl_rna)
            for name in ("Object", "Collection", "Mesh", "Modifier"))
        CHECKS["a_registered_class_is_runtime_whatever_its_module"] = (
            registered.is_runtime and not rna_schema._compiled(registered))
        CHECKS["registering_moves_the_declaration_generation"] = _bpy._rna_declaration_generation() > generation

        schema = rna_schema.properties(obj)
        reaches = rna_schema.reaches("Object", depth)
        descends = rna_schema.descends(obj, depth)
        facts = rna_schema._TYPES
        schema_key = obj.bl_rna.as_pointer()
        reach_key, descend_key = ("Object", depth), (schema_key, depth)
        CHECKS["all_four_declaration_caches_are_primed"] = (
            schema is rna_schema._SCHEMAS[schema_key][0]
            and reaches is rna_schema._REACH[reach_key] and descends is rna_schema._DESCENDS[descend_key]
            and registered.identifier in facts[2]["Operator"] and reaches and descends)
        registered_name = registered.identifier
    finally:
        bpy.utils.unregister_class(ANGELO_OT_lifetime_schema)

    refreshed = rna_schema.properties(obj)
    CHECKS["schema_and_type_facts_rebuilt_after_unregistration"] = (
        refreshed is not schema and refreshed is rna_schema._SCHEMAS[schema_key][0]
        and [prop.identifier for prop in refreshed] == [prop.identifier for prop in schema]
        and rna_schema._TYPES is not facts
        and registered_name not in rna_schema._TYPES[2].get("Operator", ()))
    CHECKS["reach_and_descend_rebuilt_through_their_readers"] = (
        reach_key not in rna_schema._REACH and descend_key not in rna_schema._DESCENDS
        and rna_schema.reaches("Object", depth) is reaches and rna_schema._REACH[reach_key] is reaches
        and rna_schema.descends(obj, depth) is descends and rna_schema._DESCENDS[descend_key] is descends)


def fence_callbacks():
    from angelo_agent import exact_fence, native_programs as native
    from angelo_agent.program_jobs import ProgramError
    from program_qa_helpers import move

    window = bpy.context.window_manager.windows[0]
    mesh = next(obj for obj in window.scene.objects if obj.type == "MESH")
    camera = next(obj for obj in window.scene.objects if obj.type == "CAMERA")
    with exact_fence.fence():
        node_tree_type = bpy.types.Material.bl_rna.properties["node_tree"].fixed_type
        node_base = bpy.types.ShaderNodeOutputMaterial.bl_rna.base
        CHECKS["compiled_rna_metadata_is_readable_inside_a_fence"] = (
            mesh.bl_rna.identifier == "Object" and mesh.data.bl_rna.identifier == "Mesh"
            and node_tree_type.identifier == "NodeTree" and node_base.identifier == "ShaderNode")
    mesh.data.attributes.new("Lifetime packed values", 'FLOAT', 'POINT')
    window.view_layer.update()
    backend = native.BlenderProgramBackend(window)
    programs = {kind: native.validate_program(move(window, obj)) for kind, obj in (("mesh", mesh), ("camera", camera))}
    bindings = {kind: backend.bind(program) for kind, program in programs.items()}
    calls = []

    def getters(value):
        return lambda _self: calls.append(value) or value

    def refused(kind, expected):
        results = []
        for operation in (lambda: backend.bind(programs[kind]), lambda: backend.verify(bindings[kind])):
            calls.clear()
            try:
                operation()
            except ProgramError as error:
                results.append({"code": error.code, "reason": str(error), "calls": len(calls)})
            else:
                results.append({"code": None, "calls": len(calls)})
        REPORT.setdefault("bind_verify_outcomes", {})[expected] = results
        # Bind reads the demanded declaration and refuses it. Verify re-reads only what it checks: a declaration
        # added after bind either refuses there too or is never read (verify's native reads ignore it). Either way
        # its getter never runs.
        bound, verified = results
        return (bound["code"] == "UNSUPPORTED" and expected in bound["reason"] and not bound["calls"]
                and not verified["calls"]
                and (verified["code"] is None or (verified["code"] == "UNSUPPORTED" and expected in verified["reason"])))

    for kind, owner, name, prop, demanded in (
        ("mesh", bpy.types.Object, "angelo_fence_scalar", bpy.props.FloatProperty(get=getters(1.0)), False),
        ("mesh", bpy.types.Object, "angelo_fence_array", bpy.props.FloatVectorProperty(get=getters((1., 2., 3.))), False),
        ("mesh", bpy.types.Object, "angelo_fence_string", bpy.props.StringProperty(get=getters("callback")), False),
        ("mesh", bpy.types.FloatAttributeValue, "angelo_fence_packed", bpy.props.FloatProperty(get=getters(2.0)), False),
        ("camera", bpy.types.Camera, "is_editmode", bpy.props.BoolProperty(get=getters(False)), True),
        ("camera", bpy.types.Camera, "materials", bpy.props.StringProperty(get=getters("callback")), True),
        ("camera", bpy.types.Camera, "shape_keys", bpy.props.BoolProperty(get=getters(False)), True),
    ):
        # The packed element type does not have the ID-property metaclass, but it accepts a computed declaration.
        prop.function(owner, attr=name, **prop.keywords)
        try:
            if demanded:
                CHECKS[f"bind_verify_refuse_{name}_with_zero_calls"] = refused(kind, f"{owner.bl_rna.identifier}.{name}")
            else:
                backend.bind(programs[kind])
                backend.verify(bindings[kind])
                CHECKS[f"bind_verify_skip_{name}_with_zero_calls"] = not calls
        finally:
            bpy.props.RemoveProperty(owner, attr=name)
        calls.clear()
        backend.verify(bindings[kind])

    class AngeloFenceStoredGroup(bpy.types.PropertyGroup):
        value: bpy.props.IntProperty()

    class AngeloFenceConstructor(bpy.types.PropertyGroup):
        value: bpy.props.IntProperty()

        def __init__(self, *args):
            calls.append("constructor")
            super().__init__(*args)

    bpy.utils.register_class(AngeloFenceStoredGroup)
    bpy.types.Object.angelo_fence_stored_group = bpy.props.PointerProperty(type=AngeloFenceStoredGroup)
    try:
        mesh.angelo_fence_stored_group.value = 8
        bpy.utils.register_class(AngeloFenceConstructor)
        bpy.types.Object.angelo_fence_group = bpy.props.PointerProperty(type=AngeloFenceConstructor)
        try:
            mesh.angelo_fence_group.value = 5
            CHECKS["ordinary_rna_constructs_the_registered_wrapper"] = bool(calls)
            calls.clear()
            try:
                with exact_fence.fence():
                    CHECKS["earlier_stored_group_is_readable_after_subclass_registration"] = (
                        mesh.angelo_fence_stored_group.value == 8)
            except ProgramError as error:
                CHECKS["earlier_stored_group_is_readable_after_subclass_registration"] = False
                REPORT["earlier_stored_group_refusal"] = str(error)
            CHECKS["bind_verify_refuse_the_constructor_with_zero_calls"] = refused("mesh", "AngeloFenceConstructor")
        finally:
            mesh.property_unset("angelo_fence_group")
            del bpy.types.Object.angelo_fence_group
            bpy.utils.unregister_class(AngeloFenceConstructor)
    finally:
        mesh.property_unset("angelo_fence_stored_group")
        del bpy.types.Object.angelo_fence_stored_group
        bpy.utils.unregister_class(AngeloFenceStoredGroup)
    backend.verify(bindings["mesh"])


def implicit_name_reads():
    from angelo_agent import exact_fence
    from angelo_agent.program_jobs import ProgramError

    obj = bpy.context.active_object or bpy.data.objects[0]
    calls = []

    def read_name(_item):
        calls.append(True)
        return "key"

    class AngeloFenceNamedItem(bpy.types.PropertyGroup):
        name: bpy.props.StringProperty(get=read_name)

    bpy.utils.register_class(AngeloFenceNamedItem)
    bpy.types.Object.angelo_fence_names = bpy.props.CollectionProperty(type=AngeloFenceNamedItem)
    try:
        items = obj.angelo_fence_names
        items.add()
        CHECKS["ordinary_name_lookup_runs_the_getter"] = items.get("key") is not None and bool(calls)
        calls.clear()
        for method, read in {
            "subscript": lambda: items["key"], "get": lambda: items.get("key"),
            "contains": lambda: "key" in items, "find": lambda: items.find("key"),
            "keys": items.keys, "items": items.items,
        }.items():
            try:
                with exact_fence.program_reads():
                    read()
            except ProgramError as error:
                CHECKS[f"program_scope_refuses_name_{method}"] = (
                    error.code == "UNSUPPORTED" and "AngeloFenceNamedItem.name" in str(error) and not calls
                    and isinstance(error.__cause__, bpy.types._AngeloExactReadRefused)
                    and error.__cause__.__traceback__ is not None)
            else:
                CHECKS[f"program_scope_refuses_name_{method}"] = False
    finally:
        obj.property_unset("angelo_fence_names")
        del bpy.types.Object.angelo_fence_names
        bpy.utils.unregister_class(AngeloFenceNamedItem)


def external_getter():
    """An independent add-on declaration reads a datablock the program cannot bind or stage."""
    import fence_getter_addon as fixture
    from angelo_agent import native_programs as native, program_dependencies, scene_queries as queries
    from program_qa_helpers import move, no_stages

    window = bpy.context.window_manager.windows[0]
    obj = next(obj for obj in window.scene.objects if obj.type == "MESH")
    outside = bpy.data.objects.new("Getter input outside the bound scene", None)
    name, stored = fixture.COMPUTED, fixture.STORED

    def program_check(path, value):
        args = move(window, obj, checks=[{"kind": "property", "target": queries.object_handle(obj),
                                         "values": {path: value}}])
        job = native.begin(window, "angelo_scene_program", args)
        try:
            for _ in range(2000):
                result = job.poll()
                if result.get("ready_to_commit") or result.get("final"):
                    return result
            raise AssertionError("Native getter probe did not settle")
        finally:
            job.cancel()

    calls, group_type = fixture.register(outside)
    try:
        outside.location.x = 2.0
        CHECKS["external_getter_fixture_reads_the_outside_object"] = getattr(obj, name) == 2.0 and bool(calls)
        calls.clear()
        setattr(obj, stored, 3.0)
        before = program_dependencies._fingerprint(obj)
        CHECKS["fingerprint_does_not_create_unset_property_group"] = not obj.is_property_set(fixture.GROUP)
        outside.location.x = 4.0
        CHECKS["outside_getter_input_does_not_change_the_fingerprint"] = (
            outside not in list(program_dependencies._mutable_dependencies(obj))
            and program_dependencies._fingerprint(obj) == before and not calls)
        location = tuple(obj.location)
        plain = program_check(stored, 3.0)
        REPORT["stored_property_program"] = plain.get("error") or plain.get("status")
        CHECKS["program_can_read_stored_value_without_reading_external_getter"] = (
            plain.get("ready_to_commit") and getattr(obj, stored) == 3.0 and not calls)
        result = program_check(name, 4.0)
        REPORT["external_getter_program"] = result
        CHECKS["program_read_of_external_getter_is_refused_without_calling_it"] = (
            result.get("error_code") == "UNSUPPORTED" and f"Object.{name}" in result.get("error", "")
            and "type-level declaration" in result["error"] and not calls
            and tuple(obj.location) == location and no_stages())
        setattr(obj, stored, 5.0)
        CHECKS["changing_stored_value_changes_the_fingerprint"] = program_dependencies._fingerprint(obj) != before
        CHECKS.update(fixture.lazy_group_checks(obj, outside, calls))

        group = getattr(obj, fixture.GROUP)
        rows = getattr(obj, fixture.COLLECTION)
        group.samples, group["name"], group["keys"] = 7, "Calibration", 9
        for samples in (11, 12):
            row = rows.add()
            row.samples, row["name"] = samples, "Shared label"
        CHECKS["ordinary_group_reads_run_the_fixture_callbacks"] = (
            group.name == "4.0" and "keys" in group.keys() and len(calls) == 2)
        calls.clear()
        values = program_dependencies._rna_values(obj)
        references = [values[fixture.GROUP], *values[fixture.COLLECTION]]
        settings = [values["#structs"][reference["rna_reference"][1] - 1] for reference in references]
        CHECKS["property_group_pointer_and_collection_read_stored_fields_only"] = (
            [item["samples"] for item in settings] == [7, 11, 12]
            and [item["#custom"]["name"] for item in settings] == ["Calibration", "Shared label", "Shared label"]
            and settings[0]["#custom"]["keys"] == 9
            and all(not {"name", "keys", "derived"} & item.keys() for item in settings) and not calls)
        before = program_dependencies._fingerprint(obj)
        group["name"] = "Recalibrated"
        raw_edit = program_dependencies._fingerprint(obj)
        rows[1].samples = 13
        CHECKS["raw_group_and_collection_storage_changes_affect_fingerprint"] = (
            raw_edit != before and program_dependencies._fingerprint(obj) != raw_edit and not calls)

        plain = program_check(f"{fixture.GROUP}.samples", 7)
        REPORT["stored_group_program"] = plain.get("error") or plain.get("status")
        CHECKS["program_accepts_stored_group_with_getters_present"] = plain.get("ready_to_commit") and not calls
        result = program_check(f"{fixture.GROUP}.derived", 4.0)
        REPORT["computed_group_program"] = result
        read_site = result.get("refusal_details", {}).get("read_site", {})
        CHECKS["program_refuses_group_getter_at_the_explicit_read_site"] = (
            result.get("error_code") == "UNSUPPORTED" and f"{group_type.__name__}.derived" in result.get("error", "")
            and read_site.get("function") == "evaluate_property" and read_site.get("line", 0) > 0 and not calls
            and result.get("scene_changed") is False and tuple(obj.location) == location and no_stages())
    finally:
        fixture.unregister(obj, group_type)
        bpy.data.objects.remove(outside)


def main():
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    first = cube.modifiers.new("Bevel", 'BEVEL')
    second = cube.modifiers.new("Array", 'ARRAY')
    spaces, modifiers = spaces_and_modifiers()
    space_numbers = [space.session_uid for space in spaces]
    CHECKS["spaces_numbered_distinct_never_zero"] = (bool(spaces) and 0 not in space_numbers
                                                     and len(set(space_numbers)) == len(space_numbers))
    CHECKS["a_number_stays_with_its_struct"] = (first.session_uid == first.session_uid
                                                and [space.session_uid for space in spaces] == space_numbers)
    CHECKS["modifiers_differ"] = first.session_uid != second.session_uid != 0

    # A modifier removed and another made, again and again: never the old number, even at the old address.
    reused, renumbered = 0, True
    for _ in range(20):
        modifier = cube.modifiers.new("Hook", 'HOOK')
        number, address = modifier.session_uid, modifier.as_pointer()
        cube.modifiers.remove(modifier)
        again = cube.modifiers.new("Hook", 'HOOK')
        reused += again.as_pointer() == address
        renumbered = renumbered and again.session_uid != number
        cube.modifiers.remove(again)
    CHECKS["a_modifier_at_a_freed_ones_address_has_a_new_number"] = renumbered
    REPORT["same_address_reused"] = reused   # Evidence only: how often the allocator gave the address back.

    # Operators: each invocation reads its own number while it runs (background mode registers no last operators).
    seen = []

    class ANGELO_OT_lifetime_probe(bpy.types.Operator):
        bl_idname, bl_label = "angelo.lifetime_probe", "Lifetime probe"

        def execute(self, context):
            seen.append((self.session_uid, self.session_uid, self.as_pointer()))
            return {'FINISHED'}

    bpy.utils.register_class(ANGELO_OT_lifetime_probe)
    try:
        for _ in range(10):
            bpy.ops.angelo.lifetime_probe()
    finally:
        bpy.utils.unregister_class(ANGELO_OT_lifetime_probe)
    CHECKS["an_operator_keeps_its_number_while_it_runs"] = all(a == b != 0 for a, b, _ in seen) and len(seen) == 10
    CHECKS["each_invocation_a_new_number"] = len({a for a, _, _ in seen}) == len(seen)
    REPORT["operator_address_reused"] = len(seen) - len({address for _, _, address in seen})

    # Runtime-only: reading every number changes no saved byte, and a file read renumbers.
    folder = Path(tempfile.mkdtemp(prefix="angelo-lifetime-"))
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "a.blend"), copy=True, compress=False)
    read = numbers()
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "b.blend"), copy=True, compress=False)
    CHECKS["reading_numbers_changes_no_saved_byte"] = (folder / "a.blend").read_bytes() == (folder / "b.blend").read_bytes()
    bpy.ops.wm.open_mainfile(filepath=str(folder / "a.blend"), load_ui=True)
    reopened = numbers()
    CHECKS["a_file_read_renumbers"] = (bool(reopened[0]) and not set(reopened[0]) & set(read[0])
                                       and not set(reopened[1]) & set(read[1]))

    schema_generation()

    # Ordinary RNA maps enum items to labels. The fingerprint reads the stored numbers.
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    calls = []
    choices = [("A", "A", "", 7), ("B", "B", "", 19)]

    def items(_self, _context):
        calls.append("items")
        return choices

    computed = {
        "angelo_test_getter": bpy.props.BoolProperty(get=lambda self: calls.append(1) or True),
        "angelo_test_enum_getter": bpy.props.EnumProperty(items=choices, get=lambda self: calls.append(1) or 7),
        "angelo_test_computed_transform": bpy.props.IntProperty(
            get=lambda self: calls.append(1) or 9,
            get_transform=lambda self, value, is_set: calls.append(1) or value + 1),
    }
    stored_transforms = {
        "angelo_test_transform": bpy.props.IntProperty(
            get_transform=lambda self, value, is_set: calls.append(1) or value + 1),
        "angelo_test_enum_transform": bpy.props.EnumProperty(
            items=items, default=7, get_transform=lambda self, value, is_set: calls.append(1) or 19),
    }
    stored_enum = "angelo_test_items"
    plain = {   # Negative controls: a plain and an update-only Python property read nothing of Python.
        "angelo_test_plain": bpy.props.BoolProperty(),
        "angelo_test_update": bpy.props.BoolProperty(update=lambda self, context: None),
        "angelo_test_static_enum": bpy.props.EnumProperty(items=choices, default="A"),
    }
    obj = bpy.context.active_object or bpy.data.objects[0]
    for name, prop in {**computed, **plain, stored_enum: bpy.props.EnumProperty(items=items, default=7)}.items():
        setattr(bpy.types.Object, name, prop)
    try:
        props = bpy.types.Object.bl_rna.properties
        CHECKS["is_python_callback_for_each_read_callback"] = all(
            props[name].is_python_callback for name in (*computed, stored_enum))
        CHECKS["not_for_plain_update_only_or_blenders_own"] = not any(
            props[name].is_python_callback for name in (*plain, "location", "name", "display_type"))
        from angelo_agent import exact_fence, program_dependencies
        from angelo_agent.program_jobs import ProgramError
        defaults = program_dependencies._rna_values(obj)
        before = program_dependencies._fingerprint(obj)
        CHECKS["fingerprint_omits_storage_less_declarations"] = not set(computed) & defaults.keys() and not calls
        for name in computed:
            try:
                with exact_fence.fence():
                    getattr(obj, name)
            except ProgramError as error:
                CHECKS[f"direct_read_refuses_{name}"] = (
                    error.code == "UNSUPPORTED" and f"Object.{name}" in str(error) and not calls)
            else:
                CHECKS[f"direct_read_refuses_{name}"] = False
        for name, prop in stored_transforms.items():
            setattr(bpy.types.Object, name, prop)
            try:
                program_dependencies._fingerprint(obj)
            except ProgramError as error:
                CHECKS[f"fingerprint_refuses_{name}"] = (
                    props[name].is_python_callback and error.code == "UNSUPPORTED"
                    and f"Object.{name}" in str(error) and not calls)
            else:
                CHECKS[f"fingerprint_refuses_{name}"] = False
            finally:
                delattr(bpy.types.Object, name)
        CHECKS["unwritten_enum_uses_the_declared_number_without_allocation"] = (
            defaults[stored_enum] == 7 and defaults["angelo_test_static_enum"] == "A"
            and not obj.is_property_set(stored_enum) and not calls)
        CHECKS["the_fingerprint_reads_plain_and_update_only"] = (
            defaults["angelo_test_plain"] is False and defaults["angelo_test_update"] is False)
        setattr(obj, stored_enum, "B")
        calls.clear()
        CHECKS["ordinary_enum_read_uses_the_items_callback"] = getattr(obj, stored_enum) == "B" and bool(calls)
        calls.clear()
        CHECKS["stored_dynamic_enum_changes_the_fingerprint_without_callbacks"] = (
            program_dependencies._rna_values(obj)[stored_enum] == 19
            and program_dependencies._fingerprint(obj) != before and not calls)
    finally:
        obj.property_unset(stored_enum)
        for name in (*computed, *plain, stored_enum):
            delattr(bpy.types.Object, name)
    fence_callbacks()
    implicit_name_reads()
    external_getter()


try:
    main()
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
REPORT["success"] = bool(CHECKS) and all(CHECKS.values()) and "error" not in REPORT
print(json.dumps(REPORT, default=str))
if REPORT["success"]:
    print("ANGELO_STRUCT_LIFETIME_OK")
sys.exit(0 if REPORT["success"] else 1)
