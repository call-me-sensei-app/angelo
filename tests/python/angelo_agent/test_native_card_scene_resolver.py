# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card launcher goes through the one scene resolver (``card_scene.resolve``; W-20, reviews r4 and r5 of the
sky star merge), checked as source and on stand-ins.

* Every ``card_host.request`` call either passes the launch's ``scope`` (a launcher), or the ``scene`` a timer's or a
  job's request belongs to, or is in a module that asks only for cards holding no scene target (``NO_SCENE``, each
  with why). A new launcher that reads its targets from the context must resolve them, or say here why it need not.
* A function that resolves never also reads the context's selection or active object (``context.selected_objects``
  under ``temp_override(scene=...)`` is the window's other scene's): it reads them from its ``Scope``.
* The GUI suite's held-out cases (``test_blender_card_scene_resolver``: each launcher run under
  ``temp_override(scene=A)`` in a window showing B) cover every operator that resolves.
* ``Scope`` on stand-ins: the view layer is the scene's own (the context's when it is the scene's, else the window's
  when it shows the scene, else the first); a named target the scene does not hold is refused, naming it; a card's
  scene action is refused once a target it took has left the scene (a deleted one is the card's to drop); the card
  is bound to the scene, its asking window kept only while that window shows it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_scene  # noqa: E402

NO_SCENE = {
    "about_card": "the app's version and links",
    "addon_server_notice": "a notice about the add-on server",
    "third_party_mcp_notice": "a one-time notice about a detected third-party Blender MCP add-on",
    "app_notices": "What's New and app notices",
    "chat_hint": "where the chat is",
    "chat_toggle": "a notice that the chat cannot be shown",
    "crash_ui": "crash and GPU notices",
    "engine_export_ui": "an export's report, after the export ran in the operator's own context",
    "engine_link_ui": "a game engine's link requests and notices",
    "engine_suggest_ui": "suggesting the engine live link",
    "headless_window_busy": "a launch's question while another Angelo works for an app without its window: before "
                            "any scene of this launch is the person's",
    "learn_ui": "the Learn card (the chat's lessons)",
    "photo_drop_jobs": "a photo job's notice",
    "providers_sheet": "an AI provider's connection settings",
    "refused_saves": "a refused save's notice",
    "review_card": "a native preview's Review & Accept, whose host holds the preview's own scene",
    "safe_start_notice": "safe start notices",
    "settings_import_ui": "importing settings",
    "splash_setup": "the first-run setup",
    "studio_library_ops": "the asset library's space: Add to Scene adds to the window it is clicked in, at the click",
    "update_restart": "update notices",
    "update_restart_handoff": "the update's save and restart",
    "update_ui": "the update card",
    "version_carry_over_ui": "settings carried over from an earlier version",
    "flesh": "Flesh's launcher moves onto the resolver on flesh-230's branch (W-20 coordination): drop this then",
}
RAW = {"selected_objects", "selected_editable_objects", "active_object", "object"}
# A request that passes ``scene=`` instead of a scope: a finished job's or timer's card, about the scene its own work
# belongs to (no person's launch to resolve).
JOB_SCENE = {("ai_render_card", "_watch_run"): "an AI render's result, about the scene the run was started in",
             ("render_region_card", "show"): "a region render's card, about the scene it rendered"}
# Helpers a launcher hands its context to that still read the window's selection: each is being moved onto the
# launch's scope on the named branch (W-20 r2 split). An entry is dropped once that branch lands (checked below).
PENDING_HELPERS = {}   # Each: (module, helper) -> the lane moving it onto the scope. light_place_tool._target_light
#                       moved (fix/v2.3.0-card-scope-actions): its callers hand it the launch's layer and active object.


def modules():
    for path in sorted(ADDON.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        yield path.stem, source, ast.parse(source)


def calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func).endswith(name)]


def functions(tree):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def enclosing(tree):
    """``{id(call node): function}`` for every node inside a function (the innermost one)."""
    owner = {}
    for function in sorted(functions(tree), key=lambda f: (f.lineno, -(f.end_lineno or f.lineno))):
        for node in ast.walk(function):
            owner[id(node)] = function
    return owner


def resolved_scope(function, value):
    """Whether ``value`` (a ``scope=`` argument in ``function``) is a launch's resolved scope: the call
    ``card_scene.resolve(...)`` itself, a name ``function`` assigns only from that call, or a parameter of
    ``function`` with no default (its callers pass their own)."""
    is_resolve = lambda node: isinstance(node, ast.Call) and ast.unparse(node.func).endswith("card_scene.resolve")
    if is_resolve(value):
        return True
    if not isinstance(value, ast.Name):
        return False
    assigned = [n.value for n in ast.walk(function) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == value.id for t in n.targets)]
    if assigned:
        return all(is_resolve(v) for v in assigned)
    args = function.args
    positional = args.posonlyargs + args.args
    defaults = dict(zip([a.arg for a in positional][len(positional) - len(args.defaults):], args.defaults))
    defaults.update({a.arg: d for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None})
    return value.id in {a.arg for a in positional + args.kwonlyargs} and value.id not in defaults


def raw_reads(function):
    """The context's selection or active object read in ``function``."""
    return [node for node in ast.walk(function) if isinstance(node, ast.Attribute) and node.attr in RAW
            and ast.unparse(node.value) in ("context", "bpy.context")]


def helpers(tree, function):
    """The functions of the same module ``function`` hands its ``context`` to (``f(context)``, ``self.f(context)``),
    and theirs in turn: where a launcher's targets are often picked."""
    by_name = {f.name: f for f in functions(tree)}
    seen, todo = {}, [function]
    while todo:
        current = todo.pop()
        for call in [n for n in ast.walk(current) if isinstance(n, ast.Call)]:
            passes = any(isinstance(a, ast.Name) and a.id == "context" for a in call.args) or \
                any(isinstance(k.value, ast.Name) and k.value.id == "context" for k in call.keywords)
            name = call.func.id if isinstance(call.func, ast.Name) else (
                call.func.attr if isinstance(call.func, ast.Attribute)
                and ast.unparse(call.func.value) in ("self", "cls") else None)
            helper = by_name.get(name)
            if passes and helper is not None and helper is not function and helper.name not in seen:
                seen[helper.name] = helper
                todo.append(helper)
    return list(seen.values())


class ScannerTests(unittest.TestCase):
    def test_every_card_request_carries_its_scope_or_says_why_not(self):
        bare = []
        for module, _source, tree in modules():
            owner = enclosing(tree)
            for call in calls(tree, "card_host.request"):
                keywords = {k.arg: k.value for k in call.keywords}
                function = owner.get(id(call))
                where = "%s.py:%d" % (module, call.lineno)
                if "scope" in keywords:   # A launcher's: its scope must be the one it resolved (never None).
                    if function is None or not resolved_scope(function, keywords["scope"]):
                        bare.append(where + " scope=%s" % ast.unparse(keywords["scope"]))
                    continue
                if "scene" in keywords and (module, getattr(function, "name", None)) in JOB_SCENE:
                    continue
                if module in NO_SCENE:
                    continue
                bare.append(where)
        self.assertEqual([], bare, "a card launcher that does not go through card_scene.resolve")

    def test_the_scope_check_refuses_what_is_not_a_resolved_scope(self):
        # Held out: the forms the check must refuse and accept, so it cannot pass for any ``scope=`` (W-20 r2).
        def verdict(code):
            function = functions(ast.parse(code))[0]
            call = calls(function, "card_host.request")[0]
            return resolved_scope(function, next(k.value for k in call.keywords if k.arg == "scope"))
        refused = ("def f(context):\n    card_host.request(c, scope=None)",
                   "def f(context):\n    scope = None\n    card_host.request(c, scope=scope)",
                   "def f(context):\n    scope = make(context)\n    card_host.request(c, scope=scope)",
                   "def f(context, scope=None):\n    card_host.request(c, scope=scope)",
                   "def f(self, context):\n    card_host.request(c, scope=self.scope)")
        accepted = ("def f(context):\n    card_host.request(c, scope=card_scene.resolve(context))",
                    "def f(context):\n    scope = card_scene.resolve(context)\n    card_host.request(c, scope=scope)",
                    "def f(card, scope):\n    card_host.request(card, scope=scope)")
        self.assertEqual([False] * len(refused), [verdict(code) for code in refused])
        self.assertEqual([True] * len(accepted), [verdict(code) for code in accepted])

    def test_no_module_is_excused_for_nothing(self):
        asked = {module for module, _s, tree in modules() if calls(tree, "card_host.request")}
        self.assertEqual(set(), set(NO_SCENE) - asked, "an excuse for a module asking for no card")
        scene_requests = set()
        for module, _source, tree in modules():
            owner = enclosing(tree)
            scene_requests |= {(module, getattr(owner.get(id(call)), "name", None))
                               for call in calls(tree, "card_host.request")
                               if any(k.arg == "scene" for k in call.keywords)}
        self.assertEqual(set(), set(JOB_SCENE) - scene_requests, "an excuse for a function with no scene= request")

    def test_a_resolving_function_reads_its_targets_from_its_scope(self):
        found, pending_seen = [], set()
        for module, _source, tree in modules():
            for function in functions(tree):
                takes_scope = any(a.arg == "scope" for a in function.args.args + function.args.kwonlyargs)
                if not calls(function, "card_scene.resolve") and not takes_scope:   # A launcher, or its helper.
                    continue
                for reader in [function] + helpers(tree, function):   # And the helpers it hands its context to.
                    if (module, reader.name) in PENDING_HELPERS:
                        if raw_reads(reader):   # Still pending; once it reads no raw selection its entry goes.
                            pending_seen.add((module, reader.name))
                        continue
                    found += ["%s.py:%d %s (in %s)" % (module, node.lineno, ast.unparse(node), reader.name)
                              for node in raw_reads(reader)]
        self.assertEqual([], sorted(set(found)), "a launcher reading the context's selection beside its scope")
        for key in set(PENDING_HELPERS) - pending_seen:   # Moved onto the scope: its entry goes.
            module, name = key
            tree = dict((m, t) for m, _s, t in modules()).get(module)
            reader = next((f for f in functions(tree) if f.name == name), None) if tree is not None else None
            self.assertTrue(reader is not None and raw_reads(reader), "a pending helper no longer pending: %s" % (key,))

    def test_a_helper_handed_the_context_is_inspected(self):
        # Held out: a launcher that resolves but picks its target in a helper given only ``context``.
        tree = ast.parse("def pick(context):\n    return context.active_object\n\n"
                         "def launch(context):\n    scope = card_scene.resolve(context)\n    return pick(context)\n")
        launch = next(f for f in functions(tree) if f.name == "launch")
        self.assertEqual(["pick"], [h.name for h in helpers(tree, launch)])
        self.assertTrue(raw_reads(helpers(tree, launch)[0]))

    def test_the_gui_suite_holds_out_every_resolving_operator(self):
        operators = set()
        for _module, source, tree in modules():
            for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
                body = ast.get_source_segment(source, cls)
                idname = next((s.value.value for s in cls.body if isinstance(s, ast.Assign)
                               and any(getattr(t, "id", "") == "bl_idname" for t in s.targets)
                               and isinstance(s.value, ast.Constant)), None)
                if idname and idname.startswith("angelo.") and (
                        "card_scene.resolve" in body or "detail_card.open_card(" in body):
                    operators.add(idname.split(".", 1)[1])
        suite = (HERE / "test_blender_card_scene_resolver.py").read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(suite)) if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", "") == "CASES")
        held_out = {case[0] for case in ast.literal_eval(node.value)}
        # Render engine setup acts only on an installed engine's add-on: none in the suite, refused there.
        self.assertEqual(set(), operators - held_out - {"render_engine_setup"},
                         "a resolving operator with no held-out case")


class Objects(list):
    def get(self, name):
        return next((o for o in self if o.name == name), None)


class Thing:
    made = []   # Every stand-in, as bpy.data.objects holds them (identity lookups fall back to it).

    def __init__(self, name, selected=False, visible=True):
        self.name, self.selected, self.visible = name, selected, visible
        self.session_uid = 1000 + len(Thing.made)
        Thing.made.append(self)

    def select_get(self, view_layer=None):
        return self.selected

    def visible_get(self, view_layer=None, viewport=None):
        return self.visible


def world(name, *things):
    scene = SimpleNamespace(name=name, objects=Objects(things))
    layer = SimpleNamespace(name="View Layer", id_data=scene, objects=Objects(things))
    layer.objects.active = things[0] if things else None
    scene.view_layers = [layer]
    return scene, layer


class Window:
    def __init__(self, scene, layer):
        self.scene, self.view_layer = scene, layer

    def as_pointer(self):
        return 7

    @property
    def session_uid(self):
        return 7


class ScopeTests(unittest.TestCase):
    def setUp(self):
        # Blender's own module stands in: a stand-in object is held as it is (live_target.object_ref).
        Thing.made = Objects()
        stub = SimpleNamespace(types=SimpleNamespace(Object=type("Object", (), {})),
                               context=SimpleNamespace(space_data=None, window=None,
                                                       temp_override=lambda **kw: contextlib.nullcontext()),
                               data=SimpleNamespace(objects=Thing.made))
        patcher = mock.patch.dict(sys.modules, {"bpy": stub})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.a_mesh, self.b_mesh = Thing("Mesh A", True), Thing("Mesh B", True)
        self.a, self.a_layer = world("A", self.a_mesh)
        self.b, self.b_layer = world("B", self.b_mesh)

    def test_the_selection_is_the_resolved_scenes_never_the_windows(self):
        context = SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=Window(self.b, self.b_layer),
                                  selected_objects=[self.b_mesh])   # As the screen gives it under the override.
        scope = card_scene.resolve(context)
        self.assertIs(scope.scene, self.a)
        self.assertEqual(scope.selected(), [self.a_mesh])
        self.assertIs(scope.active(), self.a_mesh)
        self.assertIsNone(scope.window, "the asking window shows another scene: not kept")
        stray = SimpleNamespace(scene=self.a, view_layer=self.b_layer, window=None)
        self.assertIs(card_scene.resolve(stray).view_layer(), self.a_layer, "another scene's layer is never used")

    def test_a_hidden_selected_object_is_not_selected(self):
        # W-20 r2 SHOULD: Blender's selected_objects leaves out a selected object hidden in the viewport (BASE_SELECTED).
        hidden = Thing("Hidden A", selected=True, visible=False)
        self.a.objects.append(hidden)
        self.a_layer.objects.append(hidden)
        scope = card_scene.resolve(SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=None))
        self.assertEqual(scope.selected(), [self.a_mesh])

    def test_another_layer_of_the_windows_scene_reads_its_own_visibility(self):
        # W-20 r5 MUST: an override's other view layer of the window's own scene was filtered by the window's 3D view
        # (its type filters hid both meshes). The view filters only when it shows the scope's scene AND layer.
        class Filtered(Thing):
            def visible_get(self, view_layer=None, viewport=None):
                return viewport is None   # The window's view hides this type.
        one, two = Filtered("One", True), Filtered("Two", True)
        other = SimpleNamespace(name="Other Layer", id_data=self.a, objects=Objects([one, two]))
        other.objects.active = one
        self.a.objects.extend([one, two])
        self.a.view_layers.append(other)
        view = SimpleNamespace(type="VIEW_3D")
        sys.modules["bpy"].context = SimpleNamespace(space_data=view, window=Window(self.a, self.a_layer),
                                                     temp_override=lambda **kw: contextlib.nullcontext())
        scope = card_scene.resolve(SimpleNamespace(scene=self.a, view_layer=other, window=Window(self.a, self.a_layer)))
        self.assertEqual(scope.selected(), [one, two])
        sys.modules["bpy"].context.window = Window(self.a, other)   # The window shows that layer: its view filters.
        self.assertEqual(scope.selected(), [])

    def test_a_poll_reads_the_launch_layers_active_object(self):
        # W-20 r2 SHOULD: context.active_object is the window's view layer's under a scene override.
        camera = Thing("Camera B")
        self.b_layer.objects.active = camera
        context = SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=Window(self.b, self.b_layer),
                                  active_object=camera)
        self.assertIs(card_scene.active_object(context), self.a_mesh)
        self.assertIs(card_scene.active_object(SimpleNamespace(scene=self.a, view_layer=None,
                                                               window=Window(self.a, self.a_layer))), self.a_mesh)
        self.assertIsNone(card_scene.active_object(SimpleNamespace(scene=None)))

    def test_a_named_target_the_scene_does_not_hold_is_refused(self):
        context = SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=None)
        with self.assertRaises(card_scene.Refused) as refused:
            card_scene.resolve(context, [self.b_mesh])
        self.assertIn("Mesh B", str(refused.exception))
        self.assertEqual(card_scene.resolve(context, [self.a_mesh, None]).scene, self.a)

    def test_a_scene_action_is_refused_once_a_target_left_the_scene(self):
        window = Window(self.a, self.a_layer)
        scope = card_scene.resolve(SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=window))
        scope.take([self.a_mesh])
        card = SimpleNamespace(scene_actions={"apply"}, error="", _version=0)
        card_scene.bind(card, None, scope)
        self.assertEqual((card.opened_scene(), card.opened_window, card.scene_scope), (self.a, 7, scope))
        host = SimpleNamespace(window=lambda: window, close=lambda how: None)
        self.assertFalse(card_scene.refused(card, "apply", host))
        self.a.objects.remove(self.a_mesh)
        self.b.objects.append(self.a_mesh)   # Moved into B by a script.
        self.assertTrue(card_scene.refused(card, "apply", host))
        self.assertIn("Mesh A", card.error)
        self.assertFalse(card_scene.refused(card, "fold", host), "an action that writes no scene always runs")


    def test_a_card_acts_on_the_objects_it_took_never_a_namesake(self):
        # W-20 r1 MUST-2: a target renamed in A and its old name given to another mesh: the action changes the one
        # the launch took, by identity.
        scope = card_scene.resolve(SimpleNamespace(scene=self.a, view_layer=self.a_layer, window=None))
        scope.take([self.a_mesh])
        self.a_mesh.name = "Renamed"
        namesake = Thing("Mesh A")
        self.a.objects.append(namesake)
        self.assertEqual(scope.held(), [self.a_mesh])
        self.a.objects.remove(self.a_mesh)
        self.assertEqual(scope.held(), [], "left the scene: nothing to change")

    def test_the_card_binding_is_its_own_field(self):
        # W-20 r1 MUST-1: AI Render's and Photo Drop's ``scope`` is the billing identity their approval shows.
        card = SimpleNamespace(scope="digest")
        card_scene.bind(card, None, card_scene.Scope(self.a, None, None))
        self.assertEqual(card.scope, "digest")
        self.assertIs(card.scene_scope.scene, self.a)


class EngineSetupOrderTests(unittest.TestCase):
    """W-20 r1 MUST-6, read as source (engine_status is bpy-bound): a held set-up's card is bound to its scene before
    its first check, and turns no add-on on once that scene is gone."""

    def body(self, name):
        source = (ADDON / "engine_status.py").read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
        return ast.get_source_segment(source, node)

    def test_bound_before_the_first_check(self):
        show = self.body("show")
        self.assertLess(show.index("card_scene.bind(card, None, scope)"), show.index("card.refresh()"))

    def test_no_add_on_turned_on_for_a_scene_that_is_gone(self):
        set_up = self.body("_set_up")
        self.assertLess(set_up.index("card_scene.scene_of(self) is None"), set_up.index("engine_setup.set_up("))
        self.assertIn('getattr(self, "opened_scene", None) is not None', set_up, "a bound card's scene, gone")


if __name__ == "__main__":
    unittest.main()
