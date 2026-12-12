# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``camera_autofocus`` operation as declared for the shared typed-operation pattern (``autofocus_ops``),
without Blender: plain data, a valid schema whose defaults validate, every parameter an operator property of
``angelo.camera_autofocus`` (read from its source) with the same default and range, the modes are the operator's,
the registry takes it, and the checks and receipt on snapshots. Contract: doc/angelo/camera_look.rst, "Autofocus".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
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
from angelo_agent import autofocus_ops, wrapped_ops  # noqa: E402


def _literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def module_tree(module):
    return ast.parse((ADDON / module).read_text(encoding="utf-8"))


def operator_properties(module, idname):
    for cls in (n for n in module_tree(module).body if isinstance(n, ast.ClassDef)):
        names = {t.id: _literal(s.value) for s in cls.body if isinstance(s, ast.Assign)
                 for t in s.targets if isinstance(t, ast.Name)}
        if names.get("bl_idname") != idname:
            continue
        props = {}
        for item in cls.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call):
                call = item.annotation
                kind = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
                props[item.target.id] = dict({k.arg: _literal(module_constant(module, k.value.id))
                                              if isinstance(k.value, ast.Name) else _literal(k.value)
                                              for k in call.keywords}, kind=kind)
        return props
    raise AssertionError("no operator %s in %s" % (idname, module))


def module_constant(module, name):
    for node in module_tree(module).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise AssertionError("no %s in %s" % (name, module))


def snapshot(mode="SURFACE", distance=4.2, missed=False, use_dof=True, in_graph=True):
    return {"camera": "Camera", "mode": mode, "use_dof": use_dof, "point": [0.0, 0.0], "rack_time": 0.0,
            "target": None, "focus_distance": distance, "missed": missed, "in_graph": in_graph}


class DeclarationTests(unittest.TestCase):
    op = autofocus_ops.WRAPPED_OPS[0]

    def test_plain_data(self):
        tree = module_tree("autofocus_ops.py")
        self.assertEqual([n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))], [])
        json.dumps(self.op["parameters"])

    @unittest.skipIf(jsonschema is None, required_skip("jsonschema is not installed"))
    def test_schema_and_defaults(self):
        schema = self.op["parameters"]
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate({name: spec["default"] for name, spec in schema["properties"].items()}, schema)
        for bad in ({"point": [0.6, 0.0]}, {"point": [0.0]}, {"rack_time": -1}, {"mode": "AUTO"}, {"other": 1}):
            with self.subTest(bad=bad), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(bad, schema)

    def test_every_parameter_is_an_operator_property_with_its_default(self):
        props = operator_properties("look_autofocus.py", self.op["operator"])
        schema = self.op["parameters"]["properties"]
        self.assertEqual(set(self.op["map"].values()), set(schema))
        for name, spec in schema.items():
            with self.subTest(parameter=name):
                self.assertIn(name, props)
                default = props[name].get("default")
                if isinstance(default, tuple):
                    default = list(default)
                self.assertEqual(default, spec["default"])
        self.assertEqual((props["point"]["min"], props["point"]["max"], props["point"]["size"]), (-0.5, 0.5, 2))
        self.assertEqual((props["rack_time"]["min"], props["rack_time"]["max"]), (0.0, 60.0))
        self.assertEqual(schema["rack_time"]["maximum"], 60.0)

    def test_modes_are_the_operators(self):
        modes = _literal(module_constant("look_autofocus.py", "MODES"))
        self.assertEqual(tuple(modes), autofocus_ops.MODES)
        self.assertEqual(self.op["parameters"]["properties"]["mode"]["enum"], list(autofocus_ops.MODES))

    def test_the_registry_takes_it(self):
        self.assertIn("autofocus_ops", __import__("angelo_agent.wrapped_op_modules",
                                                  fromlist=["MODULES"]).MODULES)
        wrapped_ops.check(dict(self.op), job_kinds=(), taken=set())
        self.assertEqual(set(self.op["mutates"]), {"camera"})
        self.assertFalse(self.op["reads_only"])


class CheckTests(unittest.TestCase):
    checks = staticmethod(autofocus_ops.camera_autofocus_checks)

    def results(self, parameters, before, after):
        return {item["name"]: item["passed"] for item in self.checks(parameters, before, after)}

    def test_surface_found_in_front(self):
        self.assertEqual(self.results({"mode": "SURFACE"}, None, snapshot()),
                         {"mode_set": True, "focus_distance_positive": True, "depth_of_field_on": True,
                          "surface_found": True})

    def test_a_missed_surface_and_dof_off_fail(self):
        result = self.results({"mode": "SURFACE"}, None, snapshot(missed=True, use_dof=False))
        self.assertFalse(result["surface_found"])
        self.assertFalse(result["depth_of_field_on"])

    def test_a_camera_outside_the_graph_never_counts_as_a_surface_found(self):
        # Audit #308: evaluated_get's original-object fallback holds no result; missed alone read False there.
        self.assertFalse(self.results({"mode": "SURFACE"}, None, snapshot(in_graph=False))["surface_found"])
        self.assertTrue(self.results({"mode": "SURFACE"}, None, snapshot(in_graph=True))["surface_found"])

    def test_the_wrong_mode_fails(self):
        self.assertFalse(self.results({"mode": "OBJECT"}, None, snapshot(mode="SURFACE"))["mode_set"])

    def test_off_holds_the_distance(self):
        before = snapshot(distance=3.5)
        self.assertTrue(self.results({"mode": "OFF"}, before, snapshot(mode="OFF", distance=3.5))["focus_held"])
        self.assertFalse(self.results({"mode": "OFF"}, before, snapshot(mode="OFF", distance=9.0))["focus_held"])
        # Keys that can set the focus: held now still reads true, and a separate check says what can change it.
        animated = dict(snapshot(mode="OFF", distance=3.5), focus_animated=True)
        self.assertTrue(self.results({"mode": "OFF"}, before, animated)["focus_held"])
        self.assertFalse(self.results({"mode": "OFF"}, before, animated)["focus_distance_unkeyed"])
        self.assertNotIn("focus_distance_unkeyed", self.results({"mode": "OFF"}, before, snapshot(mode="OFF",
                                                                                                   distance=3.5)))

    def test_receipt_is_names_and_numbers(self):
        receipt = autofocus_ops.camera_autofocus_receipt(snapshot())
        self.assertEqual(set(receipt), {"camera", "mode", "point", "rack_time", "target", "focus_distance", "missed",
                                        "focus_animated", "in_graph"})
        json.dumps(receipt)


class OperatorReports(unittest.TestCase):
    """What ``angelo.camera_autofocus`` reports, run on a stand-in ``bpy`` (an operator returns only its status set,
    so its reports are what the agent and the person read). 2.2.0 final audit: a miss named no distance, though the
    camera falls back to its Focus Distance, and the guide promised a "result" an operator cannot return."""

    def execute(self, receipt):
        import importlib
        from types import ModuleType, SimpleNamespace
        from unittest import mock
        bpy = ModuleType("bpy")
        bpy.types = SimpleNamespace(Operator=object)
        bpy.props = SimpleNamespace(EnumProperty=lambda **_: None, FloatVectorProperty=lambda **_: None,
                                    FloatProperty=lambda **_: None, StringProperty=lambda **_: None)
        with mock.patch.dict(sys.modules, {"bpy": bpy}):
            sys.modules.pop("angelo_agent.look_autofocus", None)
            module = importlib.import_module("angelo_agent.look_autofocus")
        self.addCleanup(sys.modules.pop, "angelo_agent.look_autofocus", None)
        reports = []
        operator = module.ANGELO_OT_camera_autofocus()
        # Every property execute() reads, as the operator's defaults would give it (Rack Time not its default 0,
        # so the test sees it passed on).
        operator.camera, operator.mode, operator.point, operator.target = "", receipt["mode"], (0.0, 0.0), ""
        operator.rack_time = 0.25
        operator.report = lambda kind, text: reports.append((sorted(kind)[0], str(text)))
        self.applied = []
        with mock.patch.object(module, "resolve_camera", lambda scene, name: "Camera"), \
                mock.patch.object(module, "apply", lambda *args: self.applied.append(args) or receipt), \
                mock.patch.object(module, "length_text", lambda scene, value: "%.2f m" % value), \
                mock.patch.object(module, "iface_", lambda text, **values: text.format(**values)):
            status = operator.execute(SimpleNamespace(scene=None, evaluated_depsgraph_get=lambda: None))
        return status, reports

    def test_a_miss_reports_the_focus_distance_it_falls_back_to(self):
        status, reports = self.execute({"camera": "Camera", "mode": "SURFACE", "missed": True,
                                        "focus_distance": 2.75, "focus_animated": False})
        self.assertEqual(status, {"FINISHED"})
        self.assertTrue(any(kind == "WARNING" and "no surface" in text for kind, text in reports), reports)
        self.assertTrue(any("2.75 m" in text for _kind, text in reports), reports)

    def test_a_hit_reports_its_distance_and_no_miss(self):
        status, reports = self.execute({"camera": "Camera", "mode": "SURFACE", "missed": False,
                                        "focus_distance": 4.5, "focus_animated": False})
        self.assertEqual(reports, [("INFO", "Camera focuses at 4.50 m")])
        self.assertEqual(self.applied[0][4], 0.25, "Rack Time reaches apply()")

    def test_the_guide_promises_no_result_an_operator_cannot_return(self):
        # The guide's text as the model reads it (adjacent literals joined), never the source's line layout.
        from angelo_agent.feature_guide_scene import SCENE_GUIDES
        entry = next(guide for guide in SCENE_GUIDES if guide.id == "camera_autofocus")
        text = " ".join((entry.what, entry.reach, entry.agent))
        self.assertNotIn("report and result say", text)
        self.assertIn("the Focus Distance used instead", text)   # What a miss reports.
        self.assertIn("raises as RuntimeError", text)   # A refusal is an error report, which bpy.ops raises.


class ShippedFrameHandlerTests(unittest.TestCase):
    """Bake Autofocus's sampler runs no frame-change handler, so Bake refuses every frame-change callback without a
    playback-equivalence contract declared on the callback itself (``look_autofocus_bake``,
    ``render_extensions.frame_change_refusals``, review r11): shipped or not. Every shipped module that names a
    frame-change handler list is listed here with what it registers there, and every callback it registers in the app
    declares its contract, so a changed or added callback is a decision, not a silent assumption."""

    SHIPPED = {
        "scene_changes.py": "watch(): registers its callers' observers on frame_change_post (each declares its own)",
        "web_preview.py": "an observer through scene_changes.watch: re-exports a changed scene later, by timer",
        "engine_link_follow.py": "an observer through scene_changes.watch: marks the engine link dirty",
        "detail_frame_life.py": "an observer through scene_changes.watch: keeps panels records, and places a panels "
                                "frame waiting for a usable pose (its contract's check refuses while one waits)",
        "stage_guard.py": "holds and releases a stage scene's evaluation (the sampler refuses stage scenes)",
        "pixel_art_paint.py": "drops its cached paint surfaces when their object or mesh changes (frame_change_post "
                              "too): the scene is not touched",
        "pose_space_rbf.py": "evaluates multi-axis/multi-pose quaternion RBF corrective shape keys on frame change "
                             "(its contract's check refuses Bake Autofocus while any scene mesh carries active "
                             "runtime RBF entries)",
        "video_encode_child.py": "the encoder child process only (it never bakes): quits when its parent is gone",
        "render_extensions.py": "reads the lists and keeps the contracts",
        "view_motion.py": "reads the lists (counts handlers for a report)",
    }
    # Callbacks each module registers on a frame-change list, directly or through scene_changes.watch.
    REGISTERED = {"web_preview.py": "_on_depsgraph", "engine_link_follow.py": "_on_depsgraph",
                  "detail_frame_life.py": "on_update", "stage_guard.py": ("_before", "_observed"),
                  "pixel_art_paint.py": "_forget", "pose_space_rbf.py": "_on_rbf_runtime_update"}

    def test_every_shipped_frame_handler_user_is_listed(self):
        found = set()
        for root in (ROOT / "scripts/addons_core/angelo_agent", ROOT / "scripts/startup", ROOT / "scripts/modules"):
            for path in root.rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="replace")
                if "frame_change_pre" in text or "frame_change_post" in text or "scene_changes.watch(" in text:
                    found.add(path.name)
        self.assertEqual(found, set(self.SHIPPED), "a shipped module now names a frame-change handler list: decide "
                         "whether it can change what a camera sees on a frame change, and list it here")

    def test_every_registered_callback_declares_its_contract(self):
        for name, functions in self.REGISTERED.items():
            tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
            declared = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and any(
                "frame_change_contract" in ast.unparse(decorator) for decorator in node.decorator_list)}
            for function in (functions,) if isinstance(functions, str) else functions:
                self.assertIn(function, declared, f"{name}: {function} is registered on a frame-change list "
                              "without a declared contract, so Bake would refuse whenever it is registered")


if __name__ == "__main__":
    unittest.main()
