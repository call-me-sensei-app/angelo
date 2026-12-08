# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``sky``, ``light_rig``, ``light_place`` and ``light_adjust`` as declared for the shared typed-operation
pattern (``light_sky_ops``), without Blender: they register, their schemas are valid with defaults that validate,
every parameter is an operator property of the same name and default (read from the operators' source), their
enums are the models', and the checks pass good snapshots and name what is wrong in bad ones. Also the + menu rows
and the feature guide's entries. Contracts: doc/angelo/sky_atmosphere.rst, doc/angelo/light_tools.rst.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import math
import sys
import unittest
from pathlib import Path

try:
    import jsonschema
except ImportError:  # CI installs it (run_host_tests --max-skips 0).
    jsonschema = None
from host_test_policy import required_skip  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (chat_destinations, feature_guide, light_sky_ops as ops, light_spec, sky_spec,  # noqa: E402
                          wrapped_op_modules, wrapped_ops)

OPERATOR_SOURCES = {"angelo.sky": "sky_ui.py", "angelo.light_rig": "light_ui.py",
                    "angelo.light_place": "light_place_tool.py", "angelo.light_adjust": "light_ui.py",
                    "angelo.light_shape": "light_ui.py"}


def _literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def operator_properties(module, idname):
    tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        names = {t.id: _literal(s.value) for s in cls.body if isinstance(s, ast.Assign)
                 for t in s.targets if isinstance(t, ast.Name)}
        if names.get("bl_idname") != idname:
            continue
        props = {}
        for item in cls.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call):
                call = item.annotation
                kind = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
                props[item.target.id] = dict({k.arg: _literal(k.value) for k in call.keywords}, kind=kind)
        return props
    raise AssertionError("no operator %s in %s" % (idname, module))


def declaration(kind):
    return next(op for op in ops.WRAPPED_OPS if op["kind"] == kind)


class DeclarationTests(unittest.TestCase):
    def test_listed_and_registered(self):
        self.assertIn("light_sky_ops", wrapped_op_modules.MODULES)
        registered = wrapped_ops.register(ops.WRAPPED_OPS)
        self.assertEqual(set(registered), {"sky", "light_rig", "light_place", "light_adjust", "light_shape"})

    @unittest.skipIf(jsonschema is None, required_skip("jsonschema is not installed"))
    def test_schemas_and_defaults(self):
        for op in ops.WRAPPED_OPS:
            schema = op["parameters"]
            jsonschema.Draft202012Validator.check_schema(schema)
            defaults = {name: spec["default"] for name, spec in schema["properties"].items() if "default" in spec}
            defaults.update({"light": "Key Light", "action": "SOLO"} if op["kind"] == "light_adjust" else {})
            defaults.update({"light": "Key Light"} if op["kind"] == "light_shape" else {})
            jsonschema.validate(defaults, schema)

    def test_every_parameter_is_an_operator_property_with_its_default(self):
        for op in ops.WRAPPED_OPS:
            props = operator_properties(OPERATOR_SOURCES[op["operator"]], op["operator"])
            schema = op["parameters"]["properties"]
            for name, prop in op["map"].items():
                self.assertIn(prop, props, (op["kind"], name))
                default = props[prop].get("default")
                if name in ops.JSON_PARAMETERS.get(op["kind"], ()):
                    self.assertEqual((props[prop]["kind"], default), ("StringProperty", ""), name)
                elif name in ops.SET_PARAMETERS.get(op["kind"], ()):
                    self.assertEqual(set(default), set(schema[name]["default"]), name)
                elif "default" in schema[name]:
                    expected = schema[name]["default"]
                    self.assertEqual(list(default) if isinstance(default, tuple) else default, expected,
                                     (op["kind"], name))

    def test_enums_are_the_models(self):
        sky = declaration("sky")["parameters"]["properties"]
        self.assertEqual(sky["moment"]["enum"], list(sky_spec.MOMENT_ORDER))
        self.assertEqual(sky["clouds"]["enum"], list(sky_spec.CLOUD_ORDER))
        self.assertEqual(sky["haze"]["enum"], list(sky_spec.HAZE_ORDER))
        rig = declaration("light_rig")["parameters"]["properties"]
        self.assertEqual(rig["roles"]["items"]["enum"], list(light_spec.ROLE_ORDER))
        self.assertEqual(declaration("light_place")["parameters"]["properties"]["mode"]["enum"],
                         list(light_spec.MODES))
        props = operator_properties("sky_ui.py", "angelo.sky")
        self.assertIsNotNone(props["moment"])

    def test_no_budget_and_no_bound(self):
        for op in ops.WRAPPED_OPS:   # Constant cost per call: the turn budget's p95 still applies (wrapped_ops.rst).
            self.assertNotIn("budget_s", op)
            self.assertIsNone(op["input_bound"])


def sky_snapshot(elevation, haze=None, applied=True, shadow=True, star=5772.0, keys=None, frame=1, rotation=None):
    return {"sky": {"applied": applied, "world": "Angelo Sky", "sky_type": "MULTIPLE_SCATTERING",
                    "sun_elevation": elevation, "sun_rotation": rotation, "sun_disc": True, "eevee_sun_shadow": shadow, "clouds": 0.0,
                    "haze": haze, "star_temperature": star, "frame_current": frame,
                    **({"keys": keys} if keys is not None else {})}, "worlds": ["World", "Angelo Sky"]}


class SkyCheckTests(unittest.TestCase):
    params = {"city": "Lisbon", "date": "2026-06-21", "time": "17:40", "haze": "HAZY"}

    def by_name(self, after, params=None, before=None):
        return {c["name"]: c for c in ops.sky_checks(params or self.params, before or {"sky": {"world": "World"}},
                                                     after)}

    def test_a_good_sky_passes(self):
        expected = ops._expected_sky(self.params)
        result = self.by_name(sky_snapshot(round(expected["apparent_elevation"], 3),
                                           {"object": "Angelo Haze", "visibility_km": 5.0},
                                           rotation=round(expected["rotation"], 5)))
        self.assertTrue(all(c["passed"] for c in result.values()), result)
        # Review of 9caa0ca7d14 (SHOULD): the sun's direction, not its height alone: a compass turned by 90 degrees
        # (north) at the right height fails (held out: 1 and 180 degrees).
        for turn in (90.0, 1.0, 180.0):
            turned = self.by_name(sky_snapshot(round(expected["apparent_elevation"], 3),
                                               {"object": "Angelo Haze", "visibility_km": 5.0},
                                               rotation=round(expected["rotation"] + math.radians(turn), 5)))
            self.assertFalse(turned["sun_where_asked"]["passed"], turn)

    def test_through_the_day_is_read_where_its_animation_starts(self):
        # Reviews of 48dc622a515 and e00d22477a4 (SHOULD): a run through the day is checked against the run its
        # animation draws: its first and last keys at the asked frames (0: the scene's range) and its first and last
        # suns the asked start's and end's. A run left by an earlier call fails: a wrong start, the right start ending
        # at noon instead of sunset, or other frames (held out: an explicit frame range).
        from angelo_agent import sky_animate
        for frames, scene_range in (((0, 0), (1, 120)), ((10, 90), (1, 250))):
            params = dict(self.params, time="07:00", animate_to="SUNSET", frame_start=frames[0], frame_end=frames[1])
            asked = [frames[0] or scene_range[0], frames[1] or scene_range[1]]
            run = sky_animate.samples(dict(ops._flat_request(params), animate={"to": "SUNSET", "frames": asked}))
            noon = sky_animate.samples(dict(ops._flat_request(params), animate={"to": "NOON", "frames": asked}))

            def snap(first, last):
                shot = sky_snapshot(10.0, {"object": "Angelo Haze", "visibility_km": 5.0})
                shot["sky"].update(animated=True, frame_range=list(scene_range), **{
                    name: {"frame": frame, "sun_elevation": round(sky["apparent_elevation"], 3),
                           "sun_rotation": round(sky["rotation"], 5)}
                    for name, (frame, sky) in (("animated_start", first), ("animated_end", last))})
                return shot
            ranged = {"sky": {"world": "World", "frame_range": list(scene_range)}}   # The scene before the call.
            self.assertTrue(self.by_name(snap(run[0], run[-1]), params, ranged)["sun_where_asked"]["passed"], frames)
            # Without the scene's range before the call, a defaulted end cannot be checked: it fails.
            if 0 in frames:
                self.assertFalse(self.by_name(snap(run[0], run[-1]), params)["sun_where_asked"]["passed"])
            moved = dict(run[0][1], apparent_elevation=run[0][1]["apparent_elevation"] + 4.0)
            for first, last in (((run[0][0], moved), run[-1]), (run[0], noon[-1]),
                                ((run[0][0] + 5, run[0][1]), run[-1])):
                self.assertFalse(self.by_name(snap(first, last), params, ranged)["sun_where_asked"]["passed"],
                                 frames)
            stale = sky_snapshot(10.0, {"object": "Angelo Haze", "visibility_km": 5.0})
            stale["sky"].update(animated=True)
            self.assertFalse(self.by_name(stale, params)["sun_where_asked"]["passed"])
            # Review of 52aec06d66b (SHOULD): keys are stored as floats (a frame computed as 7.000000000000001 is
            # 7.0), and a default range is the scene's before the call: a bake that also moved the range fails.
            drifted = snap((run[0][0] + 1e-12, run[0][1]), (run[-1][0] - 1e-12, run[-1][1]))
            self.assertTrue(self.by_name(drifted, params, ranged)["sun_where_asked"]["passed"], frames)
            if frames == (0, 0):
                moved = sky_animate.samples(dict(ops._flat_request(params), animate={"to": "SUNSET",
                                                                                      "frames": [1, 250]}))
                shot = snap(moved[0], moved[-1])
                shot["sky"]["frame_range"] = [1, 250]
                before = {"sky": {"world": "World", "frame_range": list(scene_range)}}
                checks = {c["name"]: c for c in ops.sky_checks(params, before, shot)}
                self.assertFalse(checks["sun_where_asked"]["passed"])

    def test_a_haze_object_rendering_nothing_reads_unlimited(self):
        # The haze facts' contract (sky_system.facts): the object is named even where nothing renders (an unlinked
        # output, a keyed clear key), with visibility None. Asked clear, it passes; asked hazy, it fails, never raises.
        expected = ops._expected_sky(self.params)["apparent_elevation"]
        nothing = {"object": "Angelo Haze", "visibility_km": None, "eevee_volumetric_end": 100.0}
        clear = {k: v for k, v in self.params.items() if k != "haze"}
        self.assertTrue(self.by_name(sky_snapshot(expected, nothing), clear)["haze_as_asked"]["passed"])
        hazy = self.by_name(sky_snapshot(expected, nothing))["haze_as_asked"]
        self.assertFalse(hazy["passed"])
        self.assertIn("unlimited", hazy["detail"])

    def test_wrong_sun_missing_haze_or_no_eevee_shadow_fail(self):
        expected = ops._expected_sky(self.params)["apparent_elevation"]
        self.assertFalse(self.by_name(sky_snapshot(expected + 1.0))["sun_where_asked"]["passed"])
        self.assertFalse(self.by_name(sky_snapshot(expected))["haze_as_asked"]["passed"])
        self.assertFalse(self.by_name(sky_snapshot(expected, shadow=False))["eevee_matches_cycles"]["passed"])

    def test_clear(self):
        result = ops.sky_checks({"clear": True}, {}, sky_snapshot(None, applied=False))
        self.assertTrue(result[0]["passed"])


def rig_snapshot(roles, key=3.0, aim=0.0):
    return {"rig": [{"light": role.title() + " Light", "role": role, "aim_error": aim, "distance": 3.0,
                     "irradiance": key * 2 ** light_spec.ROLES[role][2]} for role in roles], "lights": []}


class LightCheckTests(unittest.TestCase):
    def by_name(self, params, after):
        return {c["name"]: c for c in ops.rig_checks(params, {}, after)}

    def test_a_good_rig_passes(self):
        result = self.by_name({"roles": ["KEY", "FILL", "RIM"]}, rig_snapshot(["KEY", "FILL", "RIM"]))
        self.assertTrue(all(c["passed"] for c in result.values()), result)

    def test_missing_role_bad_aim_and_wrong_ratio_fail(self):
        self.assertFalse(self.by_name({"roles": ["KEY", "RIM"]}, rig_snapshot(["KEY"]))["every_role_placed"]["passed"])
        self.assertFalse(self.by_name({"roles": ["KEY"]}, rig_snapshot(["KEY"], aim=1.0))["aimed_at_target"]["passed"])
        self.assertFalse(self.by_name({"roles": ["KEY"], "key_irradiance": 5.0},
                                      rig_snapshot(["KEY"]))["ratios_as_stated"]["passed"])

    def test_solo(self):
        lights = [{"name": "A", "type": "AREA", "on": True, "solo": True}, {"name": "B", "type": "AREA", "on": False,
                                                                            "solo": False},
                  {"name": "World", "type": "WORLD", "on": True, "solo": False}]
        self.assertTrue(ops.adjust_checks({"light": "A", "action": "SOLO"}, {}, {"lights": lights})[0]["passed"])
        lights[1]["on"] = True
        self.assertFalse(ops.adjust_checks({"light": "A", "action": "SOLO"}, {}, {"lights": lights})[0]["passed"])


class ShapeAndWorldTests(unittest.TestCase):
    def test_shape_checks(self):
        lights = [{"name": "Key Light", "type": "SPOT", "gobo": "BLINDS", "ies": "NARROW"}]
        result = {c["name"]: c["passed"] for c in ops.shape_checks(
            {"light": "Key Light", "gobo": "BLINDS", "ies": "NARROW"}, {}, {"lights": lights})}
        self.assertEqual(result, {"gobo_as_asked": True, "ies_as_asked": True})
        result = {c["name"]: c["passed"] for c in ops.shape_checks({"light": "Key Light"}, {}, {"lights": lights})}
        self.assertEqual(result, {"gobo_as_asked": False, "ies_as_asked": False})

    def test_world_use(self):
        lights = [{"name": "Studio", "type": "WORLD", "on": True, "solo": False}]
        self.assertTrue(ops.adjust_checks({"light": "Studio", "action": "USE"}, {}, {"lights": lights})[0]["passed"])
        self.assertFalse(ops.adjust_checks({"light": "Sky", "action": "USE"}, {}, {"lights": lights})[0]["passed"])


class PlaceToolSourceTests(unittest.TestCase):
    """bpy is a stand-in here, so the operator's shape is read from its source."""
    SOURCE = (ROOT / "scripts/addons_core/angelo_agent/light_place_tool.py").read_text(encoding="utf-8")

    def method(self, name):
        cls = next(n for n in ast.parse(self.SOURCE).body
                   if isinstance(n, ast.ClassDef) and n.name.startswith("ANGELO_OT"))
        return next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name), None)

    def test_blender_ending_the_tool_cleans_up_as_esc_does(self):
        """SHOULD-1: a window closing or a file opening ends the modal through ``cancel``."""
        cancel = self.method("cancel")
        self.assertIsNotNone(cancel)
        calls = {n.func.attr for n in ast.walk(cancel) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertIn("_cancel", calls)

    def test_execute_checks_its_inputs_before_it_makes_a_light(self):
        """MUST-3: every refusal it can know of comes before ``_target_light``; a later one removes the made light."""
        execute = self.method("execute")
        lines = {n.lineno for n in ast.walk(execute) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", "") == "_target_light"}
        raises = sorted(n.lineno for n in ast.walk(execute) if isinstance(n, ast.Raise) and n.exc is not None)
        self.assertEqual(len(lines), 1)
        self.assertTrue(raises and max(raises) < min(lines), (raises, lines))
        handlers = [n for n in ast.walk(execute) if isinstance(n, ast.ExceptHandler)]
        # A refusal and any other failure after it (79212a9d35a review, N3) both remove a made light.
        self.assertEqual({getattr(h.type, "id", getattr(h.type, "attr", None)) for h in handlers},
                         {"LightError", "Exception"})
        for handler in handlers:
            self.assertIn("_remove", {getattr(n.func, "id", "") for n in ast.walk(handler)
                                      if isinstance(n, ast.Call)})


class ReachTests(unittest.TestCase):
    def test_render_tools_rows(self):
        for feature in ("sky", "light_place", "light_list"):
            self.assertEqual(chat_destinations.PARENTS[feature], chat_destinations.RENDER_GROUP)
            self.assertIn(feature, chat_destinations.SHIPPED)

    def test_feature_guide_entries(self):
        guides = {guide.id: guide for guide in feature_guide.GUIDES}
        self.assertEqual(guides["sky"].requires, ("angelo.sky",))
        self.assertIn("angelo.light_rig", guides["light_tools"].requires)
        for op in ops.WRAPPED_OPS:
            self.assertIn(op["guide"], guides)


if __name__ == "__main__":
    unittest.main()
