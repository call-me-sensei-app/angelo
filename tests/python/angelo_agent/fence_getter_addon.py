# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixture add-on whose computed RNA reads a datablock outside the program's scene."""

import bpy

COMPUTED = "qa_external_measure"
STORED = "qa_stored_measure"
GROUP = "qa_measurement"
COLLECTION = "qa_measurement_rows"

CHOICES = [("MEAN", "Mean", "", 7), ("PEAK", "Peak", "", 19)]


class AngeloFixtureCalibration(bpy.types.PropertyGroup):
    enabled: bpy.props.BoolProperty(default=True)
    correction: bpy.props.FloatProperty(default=2.5)
    levels: bpy.props.IntVectorProperty(default=(2, 4, 8))
    weights: bpy.props.FloatVectorProperty(default=(0.25, 0.5, 0.75))
    notes: bpy.props.StringProperty(default="factory")
    source: bpy.props.PointerProperty(type=bpy.types.Object)


def register(source):
    calls = []

    def computed(_owner):
        calls.append(True)
        return source.location.x

    def enum_items(_owner, _context):
        calls.append(True)
        return CHOICES

    class AngeloFixtureMeasurement(bpy.types.PropertyGroup):
        name: bpy.props.StringProperty(get=lambda owner: str(computed(owner)))
        derived: bpy.props.FloatProperty(get=computed)
        samples: bpy.props.IntProperty(default=3)
        mode: bpy.props.EnumProperty(items=enum_items, default=7)
        calibration: bpy.props.PointerProperty(type=AngeloFixtureCalibration)
        presets: bpy.props.CollectionProperty(type=AngeloFixtureCalibration)

        def keys(self):
            computed(self)
            return super().keys()

    bpy.utils.register_class(AngeloFixtureCalibration)
    bpy.utils.register_class(AngeloFixtureMeasurement)
    setattr(bpy.types.Object, COMPUTED, bpy.props.FloatProperty(get=computed))
    setattr(bpy.types.Object, STORED, bpy.props.FloatProperty())
    setattr(bpy.types.Object, GROUP, bpy.props.PointerProperty(type=AngeloFixtureMeasurement))
    setattr(bpy.types.Object, COLLECTION, bpy.props.CollectionProperty(type=AngeloFixtureMeasurement))
    return calls, AngeloFixtureMeasurement


def lazy_group_checks(owner, outside, calls):
    from angelo_agent import program_dependencies as dependencies
    from angelo_agent.program_admission import assert_supported_custom_links
    from angelo_agent.program_job_state import ProgramError

    def write_defaults(group):
        group.samples = 3
        group["mode"] = 7  # Store the declared integer without asking ordinary RNA for enum items.
        calibration = group.calibration
        calibration.enabled = True
        calibration.correction = 2.5
        calibration.levels = (2, 4, 8)
        calibration.weights = (0.25, 0.5, 0.75)
        calibration.notes = "factory"
        calibration.source = None
        group.presets.add()
        group.presets.clear()

    try:
        before = dependencies._fingerprint(owner)
        before_values = dependencies._rna_values(owner)
        before_links = list(dependencies._embedded_links(owner))
        assert_supported_custom_links(owner)
        unset = not owner.is_property_set(GROUP)
        group = getattr(owner, GROUP)  # An unrelated ordinary RNA read creates the group.
        lazy_equal = (unset and owner.is_property_set(GROUP) and group.samples == 3
                      and dependencies._fingerprint(owner) == before and not calls)
        no_nested_storage = not group.is_property_set("calibration")
        write_defaults(group)
        assert_supported_custom_links(owner)
        explicit_equal = (group.is_property_set("samples") and group.is_property_set("mode")
                          and group.calibration.is_property_set("source") and group.is_property_set("presets")
                          and dependencies._rna_values(owner) == before_values
                          and dependencies._fingerprint(owner) == before
                          and list(dependencies._embedded_links(owner)) == before_links and not calls)

        group["mode"] = 19
        nondefault_enum = dependencies._fingerprint(owner) != before and not calls
        group["mode"] = 7
        group.calibration.correction = 4.5
        nondefault_nested = dependencies._fingerprint(owner) != before and not calls
        group.calibration.correction = 2.5

        group.calibration.source = outside
        found_link = any(block == outside for _, _, block in dependencies._embedded_links(owner))
        try:
            assert_supported_custom_links(owner)
        except ProgramError as error:
            refused_link = error.code == "UNSUPPORTED" and "ID-valued custom properties" in str(error)
        else:
            refused_link = False
        group.calibration.source = None

        row = getattr(owner, COLLECTION).add()
        row_before = dependencies._fingerprint(owner)
        row_unset = not row.is_property_set("calibration")
        row_default = row.calibration.enabled  # An ordinary read creates only the nested group's storage.
        row_lazy_equal = row_unset and row_default and dependencies._fingerprint(owner) == row_before
        write_defaults(row)
        row_defaults_equal = dependencies._fingerprint(owner) == row_before
        row.samples = 5
        row_edit = dependencies._fingerprint(owner) != row_before

        group_type = type(group)
        owner.property_unset(COLLECTION)
        owner.property_unset(GROUP)
        declaration = group_type.__annotations__["samples"]
        try:
            group_type.samples = bpy.props.IntProperty(default=6)
            default_changed = dependencies._fingerprint(owner) != before and not owner.is_property_set(GROUP)
        finally:
            group_type.samples = declaration
        return {
            "fingerprint_ignores_lazy_registered_group_allocation": lazy_equal and no_nested_storage,
            "fingerprint_ignores_explicit_registered_group_defaults": explicit_equal,
            "fingerprint_of_an_unallocated_group_binds_its_declared_default": default_changed and not calls,
            "fingerprint_tracks_nondefault_group_enum_without_callbacks": nondefault_enum,
            "fingerprint_tracks_nondefault_nested_group_value": nondefault_nested,
            "registered_group_links_are_still_discovered_and_admitted_safely": found_link and refused_link,
            "default_collection_row_is_present_but_its_storage_is_canonical": (
                row_before != before and row_lazy_equal and row_defaults_equal
                and row_edit and not calls),
        }
    finally:
        owner.property_unset(COLLECTION)
        owner.property_unset(GROUP)


def unregister(owner, group_type):
    for name in (COLLECTION, GROUP, STORED):
        owner.property_unset(name)
        delattr(bpy.types.Object, name)
    delattr(bpy.types.Object, COMPUTED)
    bpy.utils.unregister_class(group_type)
    bpy.utils.unregister_class(AngeloFixtureCalibration)
