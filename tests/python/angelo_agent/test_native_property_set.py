# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""property_set: allow-list, typed rejections, RNA checks, derived checks and discovery.

Dependency-free: schemas and cross-field rules run directly; the kernel, the
property predicate and the commit transfer run against small RNA stand-ins.
Real RNA definitions, staging, commit and Undo are covered by
test_blender_property_set.py in the compiled app.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import action_properties as properties  # noqa: E402
from angelo_agent.action_catalog import affected_references, catalog, resource_dependencies, validate_operation  # noqa: E402
from angelo_agent.action_property import apply_property_set, check_rna  # noqa: E402
from angelo_agent.action_properties import PROPERTY_PATHS, PropertyPathError  # noqa: E402
from angelo_agent.action_schemas import CAPABILITIES  # noqa: E402
from angelo_agent.derived_checks import derive_checks
from angelo_agent.program_checks import required_checks  # noqa: E402
from angelo_agent.plan_schema import DEFERRED_ACTIONS, DEFERRED_CHECKS, DEFERRED_TOOLS, lookup  # noqa: E402
from angelo_agent.program_jobs import ProgramError  # noqa: E402
from angelo_agent import native_fingerprint, program_preimages, scene_settings  # noqa: E402
from angelo_agent.program_transfers import SettingsReplay, checked_settings_log, record_settings  # noqa: E402
from angelo_agent.program_verification import ProgramVerificationMixin  # noqa: E402
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.scene_spec import validate_scene  # noqa: E402
from angelo_agent.validation_properties import evaluate_property  # noqa: E402
from angelo_agent.validation_reader import Inconclusive  # noqa: E402
from angelo_agent.validation_spec import check_references, validate_check  # noqa: E402

OBJ = "scn:" + "a" * 32 + ":7"
SCENE = "scn:" + "a" * 32 + ":1"
CAM = "scn:" + "a" * 32 + ":9"
REV = "b" * 64


def op(target, **values):
    return {"kind": "property_set", "target": target, "parameters": {"values": values}}


def code_of(callable_, *args):
    try:
        callable_(*args)
    except PropertyPathError as error:
        return error.code
    except ValueError:
        return "VALUE_ERROR"
    return None


class Prop:
    """A minimal RNA property definition."""

    def __init__(self, kind, *, readonly=False, length=0, low=-1e9, high=1e9, length_max=0, fixed="Object", flag=False):
        self.type, self.is_readonly, self.array_length = kind, readonly, length
        self.hard_min, self.hard_max, self.length_max, self.is_enum_flag = low, high, length_max, flag
        self.fixed_type = SimpleNamespace(identifier=fixed)
        self.identifier, self.is_runtime, self.is_hidden, self.subtype = None, False, False, "NONE"
        self.array_dimensions = (length, 0, 0)


class Holder:
    """An RNA struct stand-in; ``clamp`` and ``refuse`` model RNA setters."""

    def __init__(self, props, values, clamp=None, refuse=()):
        object.__setattr__(self, "bl_rna", SimpleNamespace(properties=props, identifier="Struct"))
        for name, prop in props.items():
            prop.identifier = name
        object.__setattr__(self, "_clamp", clamp or {})
        object.__setattr__(self, "_refuse", set(refuse))
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        if name in self._refuse:
            raise TypeError('enum "%s" not found in (...)' % value)
        if name in self._clamp:
            value = min(value, self._clamp[name])
        object.__setattr__(self, name, value)


def object_holder(**overrides):
    props = {"hide_render": Prop("BOOLEAN"), "pass_index": Prop("INT", low=0, high=32767),
             "color": Prop("FLOAT", length=4, low=0, high=1e30), "display_type": Prop("ENUM")}
    values = {"hide_render": False, "pass_index": 0, "color": [1.0, 1.0, 1.0, 1.0], "display_type": "SOLID",
              "type": "MESH", "name": "Cube"}
    holder = Holder(props, values, **overrides)
    return holder


class Context:
    def __init__(self, objects=None, scene=None):
        self.objects, self.aliases = dict(objects or {}), {}
        self.scene, self.scene_handles = scene, frozenset({SCENE}) if scene is not None else frozenset()

    def resolve(self, reference):
        if reference in self.scene_handles:
            raise ValueError("scene handle")
        return self.objects[reference]

    def require_private(self, block):
        return block


class AllowListTests(unittest.TestCase):
    def test_every_path_has_an_owner_kind_and_valid_schema(self):
        for path, spec in PROPERTY_PATHS.items():
            with self.subTest(path=path):
                self.assertIn(spec[0], (properties.OBJECT, properties.SCENE))
                self.assertIn(spec[2], properties.RNA_TYPES)
                owner = SimpleNamespace()
                holder = owner
                for parent in path.split(".")[:-1]:
                    setattr(holder, parent, SimpleNamespace())
                    holder = getattr(holder, parent)
                self.assertEqual(properties.holder_and_name(owner, path), (holder, path.split(".")[-1]))
        self.assertEqual(list(properties.ORDER), list(PROPERTY_PATHS))
        self.assertLess(properties.ORDER["view_settings.view_transform"], properties.ORDER["view_settings.look"])
        self.assertLess(properties.ORDER["unit_settings.system"], properties.ORDER["unit_settings.length_unit"])
        self.assertEqual(properties.data_family("data.dof.use_dof"), "data")
        self.assertEqual(properties.data_family("active_material.roughness"), "material")
        self.assertEqual(properties.data_family("world.mist_settings.start"), "world")
        self.assertIsNone(properties.data_family("hide_render"))
        self.assertIsNone(properties.data_family("render.fps"))

    def test_no_path_reaches_files_scripts_drivers_or_custom_data(self):
        for path in PROPERTY_PATHS:
            lowered = path.lower()
            for word in ("filepath", "directory", "driver", "expression", "script", "[", "animation_data"):
                self.assertNotIn(word, lowered)
        # Datablock pointers: only the scene's active camera, typed CAMERA.
        pointers = [path for path in PROPERTY_PATHS if properties.value_kind(path) == "object"]
        self.assertEqual(pointers, ["camera"])
        self.assertEqual(PROPERTY_PATHS["camera"][3], "CAMERA")


class ValidationTests(unittest.TestCase):
    def test_accepts_and_canonicalizes_in_allow_list_order(self):
        result = validate_operation(op(OBJ, pass_index=3, hide_render=True, color=[1, 0, 0, 1]))
        self.assertEqual(list(result["parameters"]["values"]), ["hide_render", "color", "pass_index"])
        self.assertEqual(result["parameters"]["values"]["color"], [1, 0, 0, 1])  # RNA, not the schema, types it.
        generic = validate_operation(op(OBJ, **{"data.dof.aperture_ratio": 2, "show_shadows": True}))
        self.assertEqual(list(generic["parameters"]["values"]), ["data.dof.aperture_ratio", "show_shadows"])
        scene = validate_operation(op(SCENE, **{"view_settings.look": "Medium Contrast", "view_settings.view_transform": "AgX",
                                                "camera": CAM, "frame_end": 99, "frame_start": 2}))
        self.assertEqual(list(scene["parameters"]["values"])[:2], ["view_settings.view_transform", "view_settings.look"])
        self.assertEqual(affected_references(scene), (SCENE, CAM))
        self.assertEqual(validate_operation(op(SCENE, camera=None))["parameters"]["values"], {"camera": None})

    def test_typed_rejections(self):
        cases = {"render.filepath": "FILE_PATH", "render.image_settings.cache_directory": "FILE_PATH",
                 "animation_data.drivers": "SCRIPT_OR_DRIVER", "data.dof.driver": "SCRIPT_OR_DRIVER",
                 '["custom"]': "CUSTOM_PROPERTY_OR_INDEX", "modifiers[0].levels": "CUSTOM_PROPERTY_OR_INDEX",
                 "parent": "ID_POINTER", "world": "ID_POINTER", "data": "ID_POINTER", "active_material": "ID_POINTER",
                 "data.texture.intensity": "ID_POINTER", "location": "NOT_ALLOWED", "rotation_mode": "NOT_ALLOWED",
                 "Render.Engine": "NOT_ALLOWED", "__class__.__init__": "NOT_ALLOWED", "bl_rna.name": "NOT_ALLOWED",
                 "data.name": "NOT_ALLOWED", "tool_settings.use_snap": "NOT_ALLOWED", "a.b.c.d.e.f": "NOT_ALLOWED"}
        for path, code in cases.items():
            with self.subTest(path=path):
                self.assertEqual(code_of(validate_operation, op(OBJ, **{path: 1})), code)
        self.assertEqual(code_of(validate_operation, op(OBJ)), "EMPTY")
        self.assertEqual(code_of(validate_operation, op(OBJ, hide_render=True, **{"render.fps": 30})), "MIXED_OWNERS")
        self.assertIsNone(code_of(validate_operation, op(OBJ, **{"data.dof.focus_object": {"object": CAM}})))
        self.assertEqual(code_of(validate_operation, op(OBJ, **{"data.size": {"nested": 1}})), "RNA_TYPE_MISMATCH")
        self.assertEqual(code_of(validate_operation, op(SCENE, frame_start=20, frame_end=10)), "NOT_ALLOWED")
        self.assertEqual(code_of(validate_operation, op(SCENE, camera=SCENE)), "VALUE_ERROR")

    def test_schema_types_and_bounds_are_enforced(self):
        for values in ({"hide_render": 1}, {"pass_index": 40000}, {"pass_index": 1.5}, {"color": [1, 0, 0]},
                       {"color": [2, 0, 0, 1]}, {"display_type": "MAGIC"}, {"render.resolution_x": 99999},
                       {"render.engine": "bad\nengine"}, {"view_settings.look": "x" * 65},
                       {"view_settings.look": "bad\nlook"}, {"data.body": ""}, {"data.body": "x" * 1025},
                       {"camera": "not a handle!"}, {"render.fps": float("nan")}):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    validate_operation(op(SCENE, **values))
        # Any registered engine is admitted here (an installed add-on's too); RNA refuses one that is not registered,
        # such as 4.x's BLENDER_EEVEE_NEXT, at the write (doc/angelo/render_engines.rst, "Installed engines").
        for engine in ("CYCLES", "VRAY_RENDER_RT", "BLENDER_EEVEE_NEXT"):
            validate_operation(op(SCENE, **{"render.engine": engine}))
        self.assertEqual(len(dict.fromkeys(validate_operation(op(OBJ, **{f"show_{name}": True for name in ("wire", "name", "axis", "bounds", "in_front")}))["parameters"]["values"])), 5)
        too_many = {"show_setting_%d" % index: True for index in range(properties.MAX_VALUES + 1)}
        self.assertGreater(len(too_many), properties.MAX_VALUES)
        self.assertEqual(code_of(validate_operation, op(OBJ, **too_many)), "NOT_ALLOWED")

    def test_program_binding_rules(self):
        program = {"mode": "APPLY", "read_set": [], "write_set": [{"handle": SCENE, "revision": REV}],
                   "operations": [op(SCENE, camera=CAM)]}
        with self.assertRaises(ValueError):
            validate_program(program)  # The camera is a dependency: declare it.
        program["read_set"] = [{"handle": CAM, "revision": REV}]
        self.assertEqual(validate_program(program)["operations"][0]["parameters"]["values"]["camera"], CAM)
        with self.assertRaises(ValueError):
            validate_program(dict(program, write_set=[], read_set=[{"handle": SCENE, "revision": REV},
                                                                   {"handle": CAM, "revision": REV}]))

    def test_resource_families_are_narrowed_per_owner(self):
        self.assertEqual(resource_dependencies(op(SCENE, **{"render.fps": 30}))["mutates"], ["scene"])
        self.assertEqual(resource_dependencies(op(OBJ, hide_render=True))["mutates"], ["object", "properties"])
        self.assertEqual(resource_dependencies(op(OBJ, **{"data.dof.use_dof": True}))["mutates"], ["object", "data"])
        self.assertEqual(resource_dependencies(op(OBJ, **{"data.extrude": .1, "hide_viewport": True}))["mutates"],
                         ["object", "properties", "data"])
        self.assertEqual(resource_dependencies(op(OBJ, **{"active_material.roughness": .2}))["mutates"],
                         ["object", "properties"])
        self.assertEqual(resource_dependencies(op(SCENE, **{"world.mist_settings.start": 2}))["mutates"], ["scene"])
        self.assertEqual(resource_dependencies(op(OBJ, pass_index=1, hide_render=True))["properties"], ["hide_render", "pass_index"])


class DerivedCheckTests(unittest.TestCase):
    def canonical(self, *operations):
        return [validate_operation(operation) for operation in operations]

    def test_property_check_is_derived_merged_and_keeps_others(self):
        operations = self.canonical(op(OBJ, hide_render=True),
                                    {"kind": "transform", "target": OBJ, "parameters": {"location": [1, 2, 3]}},
                                    op(OBJ, hide_render=False, pass_index=4), op(SCENE, **{"render.fps": 25}))
        derived = derive_checks(operations)
        by_kind = {(check["kind"], check["target"]): check for check in derived}
        self.assertEqual(by_kind[("property", OBJ)]["values"], {"hide_render": False, "pass_index": 4})
        self.assertIn(("transform", OBJ), by_kind)
        self.assertEqual(by_kind[("property", SCENE)]["values"], {"render.fps": 25})
        program = {"operations": operations, "expected_checks": []}
        merged = required_checks(program)
        self.assertEqual(required_checks(program), merged)
        for check in merged:
            self.assertEqual(validate_check(check), check)

    def test_declared_property_check_never_suppresses_other_written_values(self):
        operations = self.canonical(op(OBJ, hide_render=True))
        declared = [validate_check({"kind": "property", "target": OBJ, "values": {"pass_index": 0}})]
        self.assertEqual(required_checks({"operations": operations, "expected_checks": declared}),
                         declared + [{"kind": "property", "target": OBJ, "values": {"hide_render": True}}])

    def test_check_values_are_strict_and_typed(self):
        self.assertEqual(code_of(validate_check, {"kind": "property", "target": OBJ, "values": {"render.filepath": "x"}}), "FILE_PATH")
        self.assertEqual(code_of(validate_check, {"kind": "property", "target": OBJ, "values": {"pass_index": -1}}), "VALUE_ERROR")
        self.assertEqual(code_of(validate_check, {"kind": "property", "target": OBJ, "values": {}}), "EMPTY")
        self.assertEqual(code_of(validate_check, {"kind": "property", "target": OBJ,
                                                  "values": {"hide_render": True, "render.fps": 2}}), "MIXED_OWNERS")
        check = validate_check({"kind": "property", "target": SCENE, "values": {"camera": "$cam", "render.fps": 30}})
        self.assertEqual(check_references(check), (SCENE, "$cam"))


class KernelTests(unittest.TestCase):
    def test_rna_definition_checks(self):
        cases = [(Prop("INT"), "hide_render", True, "RNA_TYPE_MISMATCH"),
                 (Prop("BOOLEAN", readonly=True), "hide_render", True, "RNA_READONLY"),
                 (Prop("FLOAT", length=3), "color", [1, 1, 1, 1], "RNA_ARRAY_LENGTH"),
                 (Prop("INT", length=2), "pass_index", 3, "RNA_ARRAY_LENGTH"),
                 (Prop("INT", low=0, high=10), "pass_index", 11, "RNA_RANGE"),
                 (Prop("ENUM", flag=True), "display_type", "WIRE", "RNA_TYPE_MISMATCH"),
                 (Prop("STRING", length_max=4), "data.body", "abcd", "STRING_TOO_LONG"),
                 (Prop("POINTER", fixed="Material"), "camera", CAM, "ID_POINTER"),
                 (Prop("STRING"), "data.body", 3, "RNA_TYPE_MISMATCH"),
                 (Prop("COLLECTION"), "data.splines", "x", "NOT_A_SETTING")]
        runtime = Prop("INT")
        runtime.is_runtime = True
        cases.append((runtime, "pass_index", 1, "RUNTIME_PROPERTY"))
        path_prop = Prop("STRING")
        path_prop.subtype = "FILE_PATH"
        cases.append((path_prop, "data.body", "x", "FILE_PATH"))
        for prop, path, value, code in cases:
            with self.subTest(code=code, path=path):
                name = path.split(".")[-1]
                holder = Holder({name: prop}, {})
                self.assertEqual(code_of(check_rna, holder, name, path, value), code)
        self.assertEqual(code_of(check_rna, Holder({}, {}), "hide_render", "hide_render", True), "PROPERTY_MISSING_IN_BUILD")

    def test_apply_reports_before_after_and_refuses_unretained_values(self):
        cube = object_holder()
        context = Context({OBJ: cube})
        result = apply_property_set(context, validate_operation(op(OBJ, hide_render=True, pass_index=5)))
        self.assertEqual(result["changes"], [{"path": "hide_render", "before": False, "after": True},
                                             {"path": "pass_index", "before": 0, "after": 5}])
        clamped = Context({OBJ: object_holder(clamp={"pass_index": 3})})
        self.assertEqual(code_of(apply_property_set, clamped, validate_operation(op(OBJ, pass_index=5))), "VALUE_NOT_RETAINED")
        refused = Context({OBJ: object_holder(refuse={"display_type"})})
        self.assertEqual(code_of(apply_property_set, refused, validate_operation(op(OBJ, display_type="WIRE"))),
                         "ENUM_ITEM_UNAVAILABLE")

    def test_owner_rules(self):
        scene = Holder({"fps": Prop("INT", low=1, high=1000)}, {"fps": 24})
        scene_owner = SimpleNamespace(render=scene)
        context = Context({OBJ: object_holder()}, scene=scene_owner)
        result = apply_property_set(context, validate_operation(op(SCENE, **{"render.fps": 30})))
        self.assertEqual((result["owner"], scene.fps), ("SCENE", 30))
        self.assertEqual(code_of(apply_property_set, context, validate_operation(op(OBJ, **{"render.fps": 30}))),
                         "OWNER_TYPE_MISMATCH")
        self.assertEqual(code_of(apply_property_set, context, validate_operation(op(SCENE, hide_render=True))),
                         "OWNER_TYPE_MISMATCH")
        self.assertEqual(code_of(apply_property_set, context, validate_operation(op(OBJ, **{"data.body": "Hi"}))),
                         "PROPERTY_MISSING_IN_BUILD")  # A mesh stand-in has no text data.

    def test_active_camera_must_be_a_camera(self):
        camera_prop = Prop("POINTER")
        scene_owner = Holder({"camera": camera_prop}, {"camera": None})
        lamp = SimpleNamespace(type="LIGHT")
        context = Context({CAM: lamp}, scene=scene_owner)
        self.assertEqual(code_of(apply_property_set, context, validate_operation(op(SCENE, camera=CAM))), "OBJECT_TYPE_MISMATCH")
        lens = SimpleNamespace(type="CAMERA")
        context = Context({CAM: lens}, scene=scene_owner)
        result = apply_property_set(context, validate_operation(op(SCENE, camera=CAM)))
        self.assertEqual(result["changes"], [{"path": "camera", "before": None, "after": CAM}])


class PredicateAndCommitTests(unittest.TestCase):
    def reader(self, targets):
        return SimpleNamespace(context=SimpleNamespace(targets=targets, resolve_target=targets.get),
                               spend=lambda amount: None)

    def test_predicate_passes_fails_and_refuses_animated_settings(self):
        cube = object_holder()
        cube.bl_rna.identifier = "Object"
        cube.hide_render, cube.pass_index, cube.color, cube.animation_data = True, 4, (1., 0., 0., 1.), None
        check = validate_check({"kind": "property", "target": OBJ, "values": {"hide_render": True, "color": [1, 0, 0, 1]}})
        self.assertTrue(evaluate_property(self.reader({OBJ: cube}), cube, check)[0])
        passed, observed = evaluate_property(self.reader({OBJ: cube}), cube,
                                             validate_check({"kind": "property", "target": OBJ, "values": {"pass_index": 5}}))
        self.assertFalse(passed)
        self.assertEqual(observed["mismatched"], ["pass_index"])
        curve = SimpleNamespace(data_path="pass_index")
        layer = SimpleNamespace(strips=[SimpleNamespace(channelbags=[SimpleNamespace(fcurves=[curve])])])
        cube.animation_data = SimpleNamespace(drivers=[], action=SimpleNamespace(layers=[layer]), nla_tracks=[])
        with self.assertRaises(Inconclusive):
            evaluate_property(self.reader({OBJ: cube}), cube,
                              validate_check({"kind": "property", "target": OBJ, "values": {"pass_index": 4}}))
        scene_check = validate_check({"kind": "property", "target": SCENE, "values": {"render.fps": 24}})
        self.assertFalse(evaluate_property(self.reader({OBJ: cube}), cube, scene_check)[0])

    def test_scene_observation_and_predicate_read_unset_group_defaults(self):
        class UnsetScene(Holder):
            @property
            def cycles(self):
                raise AssertionError("Ordinary RNA access materialized the group")

        samples, cycles = Prop("INT"), Prop("POINTER", readonly=True)
        samples.identifier, samples.default = "samples", 11
        cycles.is_runtime = True
        cycles.fixed_type = SimpleNamespace(identifier="CyclesRenderSettings", properties={"samples": samples})
        scene = UnsetScene({"cycles": cycles}, {"animation_data": None})
        scene.bl_rna.identifier = "Scene"
        check = validate_check({"kind": "property", "target": SCENE, "values": {"cycles.samples": 11}})
        with patch.object(properties, "group_pointer_type", return_value=cycles.fixed_type), \
             patch.object(properties, "read_walk_field", return_value=None):
            self.assertEqual(scene_settings.raw_values(scene)["cycles.samples"], 11)
            self.assertTrue(evaluate_property(self.reader({SCENE: scene}), scene, check)[0])

    @staticmethod
    def rollback(journal):
        for holder, name, value in reversed(journal):  # program_commit's settings rollback.
            setattr(holder, name, value)

    def test_replays_a_round_trip_even_when_the_authored_leaf_ends_unchanged(self):
        class Units(Holder):
            def __setattr__(self, name, value):
                super().__setattr__(name, value)
                if name == "system":
                    self.events.append(value)
                    super().__setattr__("length_unit", "DEFAULT")

        def scene():
            units = Units({"system": Prop("ENUM"), "length_unit": Prop("ENUM")},
                          {"system": "METRIC", "length_unit": "CENTIMETERS", "events": []})
            return SimpleNamespace(unit_settings=units)

        live, staged = scene(), scene()
        steps = [op(SCENE, **{"unit_settings.system": mode}) for mode in ("IMPERIAL", "METRIC")]
        context = Context(scene=staged)
        context.extras = {}
        stage = SimpleNamespace(context=context, scene=staged, originals={}, extras=context.extras,
                                binding={"scene": {"handle": SCENE}, "program": {"operations": steps}})
        for operation in steps:
            apply_property_set(context, operation)
            record_settings(context, operation)
        SettingsReplay(SimpleNamespace(scene=live), stage, None).apply(checked_settings_log(stage), [], [], [])
        self.assertEqual(staged.unit_settings.events, ["IMPERIAL", "METRIC"])
        self.assertEqual(live.unit_settings.events, staged.unit_settings.events)
        self.assertEqual(live.unit_settings.length_unit, "DEFAULT")
        stage.extras["settings_writes"].reverse()
        with self.assertRaisesRegex(ProgramError, "differ from the approved program"):
            checked_settings_log(stage)

    def test_replay_resolves_the_holder_after_an_earlier_write_replaces_it(self):
        class Output(Holder):
            def __setattr__(self, name, value):
                super().__setattr__(name, value)
                if name == "color_management":
                    self.view_settings.curve_mapping = curve()

        def curve():
            return Holder({"tone": Prop("ENUM")}, {"tone": "STANDARD"})

        def scene():
            view = Holder({"curve_mapping": Prop("POINTER", fixed="CurveMapping")}, {"curve_mapping": curve()})
            image = Output({"color_management": Prop("ENUM"), "view_settings": Prop("POINTER", fixed="View")},
                           {"color_management": "FOLLOW_SCENE"})
            image.view_settings = view
            return SimpleNamespace(render=SimpleNamespace(image_settings=image))

        live, staged = scene(), scene()
        old = live.render.image_settings.view_settings.curve_mapping
        steps = [op(SCENE, **{"render.image_settings.color_management": "OVERRIDE"}),
                 op(SCENE, **{"render.image_settings.view_settings.curve_mapping.tone": "FILMLIKE"})]
        context = Context(scene=staged)
        context.extras = {}
        stage = SimpleNamespace(context=context, scene=staged, originals={}, extras=context.extras,
                                binding={"scene": {"handle": SCENE}, "program": {"operations": steps}})
        for operation in steps:
            apply_property_set(context, operation)
            record_settings(context, operation)
        SettingsReplay(SimpleNamespace(scene=live), stage, None).apply(checked_settings_log(stage), [], [], [])
        self.assertEqual(old.tone, "STANDARD")
        self.assertEqual(live.render.image_settings.view_settings.curve_mapping.tone, "FILMLIKE")

    def test_whole_state_is_sealed_at_bind_hydration_and_live_verification(self):
        live, staged = [SimpleNamespace(id_type="SCENE", camera=None, bl_rna=None, render=SimpleNamespace(
            bake=SimpleNamespace(cage_object=None)), stored={"explicit": 0, "implicit": 0}) for _ in range(2)]
        backend = SimpleNamespace(scene=live)
        binding = {"originals": {}, "scene": {"handle": SCENE},
                   "program": {"operations": [op(SCENE, **{"render.resolution_x": 900})]}}
        stage = SimpleNamespace(objects={}, scene=staged, binding=binding, extras={}, owned_ids=[],
                                context=SimpleNamespace(aliases={}, created_ids=[]))

        def storage(block, *_args):
            return tuple(block.stored.items())

        with patch.object(native_fingerprint, "settings_storage", side_effect=storage), \
             patch("angelo_agent.stage_links.originals", return_value={}), \
             patch("angelo_agent.rna_fields.property_declarations", return_value={}):  # A projected Scene scalar.
            program_preimages.capture_binding(backend, binding)
            live.stored["implicit"] = 1
            with self.assertRaises(ProgramError) as stale:
                program_preimages.check_binding(backend, binding)
            self.assertEqual(stale.exception.code, "STALE_SETTING")
            live.stored["implicit"] = 0
            staged.stored.update(explicit=900, implicit=2)
            program_preimages.seal(backend, stage)
            program_preimages.verify_stage(backend, stage)
            staged.stored["implicit"] = 3
            with self.assertRaisesRegex(ProgramError, "retained stage"):
                program_preimages.verify_stage(backend, stage)
            live.stored.update(explicit=900, implicit=3)
            with self.assertRaisesRegex(ProgramError, "Live stored settings"):
                program_preimages.verify_live(backend, stage)
            live.stored["implicit"] = 2
            program_preimages.verify_live(backend, stage)

    @staticmethod
    def declared(paths):
        """Every kernel's settings writes come from its declared ``properties`` (resource_dependencies)."""
        return patch("angelo_agent.action_catalog.resource_dependencies",
                     side_effect=lambda operation: {"properties": list(paths.get(operation["kind"], ()))})

    def computed_scene(self, **values):
        view = Holder({"view_transform": Prop("ENUM"), "look": Prop("ENUM")},
                      {"view_transform": "AgX", "look": "None"})
        holder = Holder({"frame_end": Prop("INT", low=0, high=1048574), "camera": Prop("POINTER"),
                         "view_settings": Prop("POINTER", readonly=True, fixed="ColorManagedViewSettings")},
                        {"frame_end": 250, "camera": None})
        object.__setattr__(holder, "view_settings", view)
        for name, value in values.items():
            object.__setattr__(holder, name, value)
        return holder

    def test_every_kernel_logs_its_declared_writes_with_the_values_it_left(self):
        # Held out from the case that exposed it (a studio setup): a computed Look beside an authored view,
        # a computed frame range, and a camera the kernel made without a program reference.
        camera = SimpleNamespace(session_uid=41, users=1, type="CAMERA", name="Cam")
        staged = self.computed_scene(frame_end=96, camera=camera)
        staged.view_settings.view_transform, staged.view_settings.look = "Standard", "Punchy"
        context = Context(scene=staged)
        context.extras = {}
        lighting = {"kind": "anime_lighting", "target": SCENE, "parameters": {"view_transform": "Standard"}}
        studio = {"kind": "scene_studio_setup", "target": SCENE, "parameters": {}}
        paths = {"anime_lighting": ["view_settings.view_transform", "view_settings.look"],
                 "scene_studio_setup": ["frame_end", "camera"]}
        with self.declared(paths):
            record_settings(context, lighting)
            record_settings(context, studio)
            self.assertEqual(context.extras["settings_writes"], [
                (SCENE, "view_settings.view_transform", "Standard"), (SCENE, "view_settings.look", "Punchy"),
                (SCENE, "frame_end", 96), (SCENE, "camera", "#1")])
            # The new camera is named by its stage-local number, not its session number (stage_new_objects).
            self.assertEqual(context.extras["new_object_identities"], {41: 1})
            stage = SimpleNamespace(context=context, scene=SimpleNamespace(objects=[camera]), originals={},
                                    extras=context.extras, changes={SCENE: {"prop:frame_end", "prop:camera"}},
                                    binding={"scene": {"handle": SCENE},
                                             "program": {"operations": [lighting, studio]}})
            self.assertEqual(len(checked_settings_log(stage)), 4)
            replay = SettingsReplay(SimpleNamespace(scene=self.computed_scene()), stage, None)
            self.assertIs(replay.resolve("#1"), camera)
            self.assertIsNone(replay.resolve("#2"))
            self.assertIsNone(replay.resolve("#41"))   # A session number is never a stage-local number.

    def test_a_written_path_missing_from_the_log_is_refused_even_with_an_empty_log(self):
        stage = SimpleNamespace(extras={}, changes={SCENE: {"kind:scene_studio_setup", "prop:frame_end"}},
                                binding={"program": {"operations": [
                                    {"kind": "scene_studio_setup", "target": SCENE, "parameters": {}}]}})
        with self.declared({}):
            with self.assertRaisesRegex(ProgramError, "missing from the replay log: frame_end") as refusal:
                checked_settings_log(stage)
        self.assertEqual(refusal.exception.code, "OWNERSHIP")

    def test_a_computed_value_is_checked_by_path_and_an_authored_value_exactly(self):
        context = Context(scene=self.computed_scene(frame_end=120))
        context.extras = {}
        studio = {"kind": "scene_studio_setup", "target": SCENE, "parameters": {}}
        with self.declared({"scene_studio_setup": ["frame_end"], "property_set": ["frame_end"]}):
            record_settings(context, studio)
            stage = SimpleNamespace(extras=context.extras, changes={},
                                    binding={"program": {"operations": [studio]}})
            self.assertEqual(checked_settings_log(stage), [(SCENE, "frame_end", 120)])
            stage.binding["program"]["operations"] = [op(SCENE, frame_end=121)]
            with self.assertRaisesRegex(ProgramError, "differ from the approved program"):
                checked_settings_log(stage)

    def test_pose_mode_is_admitted_and_modes_with_their_own_undo_are_refused(self):
        for mode, refused in (("OBJECT", False), ("POSE", False), ("EDIT", True), ("SCULPT", True),
                              ("WEIGHT_PAINT", True), ("PARTICLE_EDIT", True), ("EDIT_GREASE_PENCIL", True)):
            with self.subTest(mode=mode):
                data = SimpleNamespace(objects=[SimpleNamespace(mode=mode, name="Rig")])
                self.assertEqual(program_preimages.settings_mode_refusal(data) is not None, refused)

    def test_unlogged_operator_refuses_before_capturing_or_mutating_settings(self):
        binding = {"program": {"operations": [op(SCENE, **{"render.fps": 25}),
                                              {"kind": "operator_run", "target": OBJ, "parameters": {}}]}}
        with patch.object(native_fingerprint, "settings_storage") as storage:
            with self.assertRaisesRegex(ProgramError, "another kernel writes settings") as refusal:
                program_preimages.capture_binding(object(), binding)
        self.assertEqual(refusal.exception.code, "UNSUPPORTED")
        storage.assert_not_called()

    def test_new_kind_check_and_read_tool_are_deferred(self):
        self.assertIn("property_set", DEFERRED_ACTIONS)
        self.assertIn("property", DEFERRED_CHECKS)
        self.assertIn("angelo_scene_settings", DEFERRED_TOOLS)
        exact = lookup("ACTIONS", ["property_set"])["actions"][0]
        self.assertEqual(exact["kind"], "property_set")
        self.assertIn("propertyNames", str(exact["parameters"]))
        self.assertIn("camera", exact["parameters"]["properties"]["values"]["properties"])
        self.assertIn("scene_binding", CAPABILITIES["property_set"])
        self.assertEqual(catalog("property_set")["mutates"], ["object", "properties", "data", "scene"])
        self.assertEqual(resource_dependencies(op(OBJ, **{"data.temperature": 4000.0}))["mutates"], ["object", "data"])
        self.assertEqual(lookup("CHECKS", ["property"])["checks"][0]["properties"]["kind"]["const"], "property")
        self.assertEqual(validate_scene("angelo_scene_settings", {}), {})
        with self.assertRaises(ValueError):
            validate_scene("angelo_scene_settings", {"object": OBJ})

    def test_operations_are_never_mutated_by_validation(self):
        original = op(OBJ, hide_render=True)
        snapshot = copy.deepcopy(original)
        validate_operation(original)
        self.assertEqual(original, snapshot)


if __name__ == "__main__":
    unittest.main()
