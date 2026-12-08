# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Card actions keep their launch's scene and view layer to the end (W-20 review r2 MUSTs 1-3, on the resolver API).

No Blender here: stand-ins and the sources. ``test_blender_card_scope_actions`` proves the same in the app.

* MUST-1, new objects: ``scene_homes.home`` never picks a collection another scene also holds (a Linked Copy scene
  shares its source's collections), falls back to the scene's own root, skips a library or override collection and
  one ``usable`` refuses; every card action that makes a new top-level object goes through it (Scatter, face
  markers and the face control board, decals, bake cages), and the face markers read, moved or vouched for are the
  acting scene's only.
* MUST-2, the launch layer: UV Layout's runner keeps the scene and view layer it started in for every step and its
  drain; Bake Maps' Unwrap starts it under its launch layer; Decals' Place All, Show Decals Again, Photo Drop's
  choices and Scatter's card actions use the launch's view layer, never the window's.
* MUST-3, viewport edits: the Decals hand tool ends once its window shows another scene or that scene is gone;
  UV Checker treats a deleted bound scene as a closed target; Place Light writes its light only while the launch's
  scene still holds it, and lets go of one deleted or moved to another scene without writing it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import scene_homes  # noqa: E402


class Collection:
    def __init__(self, name, children=(), library=None, override=None):
        self.name, self.children = name, list(children)
        self.library, self.override_library = library, override

    def as_pointer(self):
        return id(self)

    session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.


class Named:
    def __init__(self, name):
        self.name = name


class Objects(list):
    def get(self, name):
        return next((obj for obj in self if obj.name == name), None)


class Scene:
    def __init__(self, name, *children, objects=()):
        self.name, self.collection, self.objects = name, Collection(name + " root", children), Objects(objects)


def scenes(*items):
    return mock.patch.dict(sys.modules, {"bpy": SimpleNamespace(data=SimpleNamespace(scenes=list(items)))})


class NewObjectHomes(unittest.TestCase):
    def setUp(self):
        self.shared, self.own = Collection("Props"), Collection("Mine")
        self.a, self.b = Scene("A", self.shared, self.own), Scene("B", self.shared)   # B: a Linked Copy of A.

    def test_a_collection_another_scene_holds_is_never_the_home(self):
        with scenes(self.a, self.b):
            self.assertIs(scene_homes.home(self.a, [self.shared]), self.a.collection)
            self.assertIs(scene_homes.home(self.b, [self.shared]), self.b.collection)

    def test_the_first_collection_only_that_scene_holds_is_kept(self):
        with scenes(self.a, self.b):
            self.assertIs(scene_homes.home(self.a, [self.shared, self.own]), self.own)

    def test_shared_through_a_parent_counts_as_shared(self):
        inner = Collection("Inner")
        parent = Collection("Parent", [inner])
        a, b = Scene("A", parent), Scene("B", parent)
        with scenes(a, b):
            self.assertIs(scene_homes.home(a, [inner]), a.collection)

    def test_library_override_and_unusable_collections_are_skipped(self):
        linked, overridden, hidden = Collection("L", library=object()), Collection("O", override=object()), \
            Collection("H")
        a = Scene("A", linked, overridden, hidden)
        with scenes(a):
            self.assertIs(scene_homes.home(a, [linked, overridden]), a.collection)
            self.assertIs(scene_homes.home(a, [hidden], usable=lambda c: c is not hidden), a.collection)
            self.assertIs(scene_homes.home(a, [hidden]), hidden)

    def test_own_collection_is_never_one_a_linked_copy_shares(self):
        tagged = Collection("Face Markers")
        a, b = Scene("A", tagged), Scene("B", tagged)
        with scenes(a, b):
            self.assertIsNone(scene_homes.own_collection(a, lambda c: c.name == "Face Markers"))
        with scenes(a):
            self.assertIs(scene_homes.own_collection(a, lambda c: c.name == "Face Markers"), tagged)

    def test_in_scene_is_membership_by_identity(self):
        obj, namesake = Named("Head"), Named("Head")   # Equal only to themselves, as Blender's objects.
        a = Scene("A", objects=[namesake])
        self.assertFalse(scene_homes.in_scene(a, obj))
        self.assertTrue(scene_homes.in_scene(a, namesake))
        self.assertFalse(scene_homes.in_scene(None, obj))


def functions(path):
    tree = ast.parse((ADDON / path).read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef))}


def source(path, name):
    return ast.unparse(functions(path)[name])


def method(path, cls, name, **globals_):
    """``cls.name`` from the add-on's source, compiled alone with ``globals_`` (its module imports ``bpy``, which a
    host test has not)."""
    tree = ast.parse((ADDON / path).read_text(encoding="utf-8"))
    owner = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls)
    found = next(n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = dict(globals_)
    exec(compile(ast.Module(body=[found], type_ignores=[]), path, "exec"), namespace)
    return namespace[name]


class EveryNewObjectGoesThroughTheRule(unittest.TestCase):
    """The card actions that make a new top-level object for a scene (MUST-1, its class)."""
    SITES = {"scatter_system.py": "home_collection", "face_rig_blender.py": "_collection",
             "face_rig_controls.py": "build", "decal_collection.py": "where", "bake_cage_host.py": "_home"}

    def test_each_site_uses_scene_homes_and_never_a_first_collection(self):
        for path, name in self.SITES.items():
            body = source(path, name)
            self.assertIn("scene_homes.", body, "%s %s" % (path, name))
            self.assertNotIn("users_collection[0]", body, "%s %s" % (path, name))
            self.assertNotIn("children_recursive", body, "%s %s" % (path, name))

    def test_face_markers_are_read_per_scene(self):
        """Every reader passes a scene: a marker only another scene holds is never read, moved or vouched for."""
        for path in ADDON.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                        node.func.attr in {"markers", "read_markers", "remove_markers", "confirm_markers"} and \
                        ast.unparse(node.func.value) in {"fb", "face_rig_confirm", "confirm"}:
                    self.assertEqual(len(node.args) + len(node.keywords), 2, "%s: %s" % (path.name, ast.unparse(node)))
        self.assertIn("scene_homes.in_scene(scene, obj)", source("face_rig_blender.py", "markers"))

    def test_scatter_picks_its_home_before_making_anything(self):
        body = source("scatter_system.py", "create")
        self.assertLess(body.index("home_collection("), body.index("bpy.data.objects.new("))
        self.assertLess(body.index("home_collection("), body.index("scatter_nodes.build("))


class LaunchLayerThroughTheAction(unittest.TestCase):
    """MUST-2: each step after the launch runs in the launch's scene and view layer."""

    def test_uv_layout_steps_run_in_the_held_scene(self):
        run = source("uv_layout_ui.py", "ANGELO_OT_uv_layout_run")
        self.assertIn("self._layout.advance(scene,", run)
        self.assertNotIn("context.scene", run.split("def modal", 1)[1].split("def cancel", 1)[0])
        self.assertNotIn("bpy.data.objects[", run)   # By name in the file: a namesake. In its view layer instead.

    def test_bake_unwrap_starts_the_runner_in_its_launch_layer(self):
        body = source("bake_maps_card_unwrap.py", "unwrap")
        outer = source("bake_maps_card_unwrap.py", "_outer_context")
        self.assertIn("card_host.context_of(origin_fn())", outer)
        self.assertIn("scene=layer.id_data, view_layer=layer", body)
        self.assertLess(body.index("temp_override(**outer)"), body.index("scene=layer.id_data, view_layer=layer"))
        self.assertLess(body.index("_restore_selection(card)"), body.index("host.after(0.5"))

    def test_card_actions_never_read_the_windows_view_layer(self):
        for path, name in (("decal_picture_ops.py", "Pictures"), ("photo_drop.py", "Drop"),
                           ("scatter_card.py", "_scatter"), ("scatter_card_system.py", "_run"),
                           ("scatter_card_system.py", "read_info"), ("scatter_card_system.py", "system_of")):
            body = source(path, name)
            reads = body.count("window.view_layer")
            allowed = {"Pictures": 1, "Drop": 2}.get(name, 0)   # The fallbacks with no launch (a stand-in, a drop).
            self.assertLessEqual(reads, allowed, "%s %s reads the window's view layer" % (path, name))

    def test_scatter_card_where_is_the_launch_scope(self):
        from angelo_agent import scatter_card_system
        scene, layer = SimpleNamespace(), SimpleNamespace()
        window = SimpleNamespace(scene="WINDOW SCENE", view_layer="WINDOW LAYER")
        scoped = SimpleNamespace(scene_scope=SimpleNamespace(scene=scene, layer_ref=lambda: layer))
        self.assertEqual(scatter_card_system.where(scoped, window), (scene, layer))
        gone = SimpleNamespace(scene_scope=SimpleNamespace(scene=None, layer_ref=lambda: layer))
        self.assertEqual(scatter_card_system.where(gone, window), (None, None))
        gone = SimpleNamespace(scene_scope=SimpleNamespace(scene=scene, layer_ref=lambda: None))   # Layer deleted.
        self.assertEqual(scatter_card_system.where(gone, window), (None, None))
        self.assertEqual(scatter_card_system.where(SimpleNamespace(), window), ("WINDOW SCENE", "WINDOW LAYER"))

    def test_show_decals_again_gets_the_card(self):
        self.assertIn("self._unbake(target, self)", source("decal_card.py", "DecalCard"))
        body = source("decal_ui.py", "_unbake")
        self.assertIn("launch_view.layer_of(card", body)
        self.assertIn("decal_bake.unbake(host, layer)", body)


class ViewportEditsKeepTheirScene(unittest.TestCase):
    """MUST-3: a tool or card that writes while the person works checks its scene and target at each write."""

    def test_decal_tool_ends_once_its_window_leaves_the_scene(self):
        from angelo_agent import card_scene
        from angelo_agent.ui_text import iface_
        held = SimpleNamespace(name="A")
        la, lb = SimpleNamespace(name="LA", id_data=held), SimpleNamespace(name="LB", id_data=held)
        tool = SimpleNamespace(_scene=lambda: held, _layer=lambda: la)
        left = method("decal_tool.py", "ANGELO_OT_decal_place", "_left_scene", iface_=iface_,
                      __name__="angelo_agent.decal_tool", __package__="angelo_agent")
        shows_la = SimpleNamespace(scene=held, view_layer=la)
        self.assertEqual(left(tool, SimpleNamespace(scene=held, window=shows_la)), "")
        other = SimpleNamespace(name="B")
        self.assertIn("A", left(tool, SimpleNamespace(scene=other, window=SimpleNamespace(scene=other))))
        layer_switch = left(tool, SimpleNamespace(scene=held, window=SimpleNamespace(scene=held, view_layer=lb)))
        self.assertIn("LA", layer_switch)   # The same scene, another view layer: ends too (r1 MUST-3).
        tool._scene = lambda: None
        self.assertEqual(left(tool, SimpleNamespace(scene=held, window=shows_la)),
                         card_scene.iface_(card_scene.SCENE_GONE))
        self.assertIn("launch_view.require(context.window, context.view_layer)",
                      source("decal_tool.py", "ANGELO_OT_decal_place"))   # Refused at start, before the modal.
        placing = source("decal_ui.py", "_start_placing")
        self.assertIn("launch_view.layer_of(card", placing)
        self.assertIn("launch_view.shows(target, layer)", placing)
        self.assertIn("self._place(self.item, self)", source("decal_card.py", "DecalCard"))
        modal = source("decal_tool.py", "modal")
        self.assertLess(modal.index("self._left_scene(context)"), modal.index("self._hover("))

    def test_uv_checker_treats_a_deleted_scene_as_closed(self):
        from angelo_agent import uv_checker_card
        card = uv_checker_card.UVCheckerCard.__new__(uv_checker_card.UVCheckerCard)
        card.space_key, card.opened_scene = 1, (lambda: None)   # Bound to a scene since deleted.
        view = SimpleNamespace(type="VIEW_3D", spaces=SimpleNamespace(active=SimpleNamespace(
            as_pointer=lambda: 1, session_uid=1, uv_checker="SETTINGS")))
        window = SimpleNamespace(scene="B")
        fake = SimpleNamespace(context=SimpleNamespace(window_manager=SimpleNamespace(windows=[window])))
        with mock.patch.dict(sys.modules, {"bpy": fake}), \
                mock.patch("angelo_agent.live_windows.windows", lambda wm: [window]), \
                mock.patch("angelo_agent.live_windows.areas", lambda w: [view]):
            self.assertIsNone(card.settings)
            del card.opened_scene   # Bound to nothing: the view is found as before.
            with mock.patch("angelo_agent.card_scene.scene_of", lambda c: "B"):
                self.assertEqual(card.settings, "SETTINGS")

    def test_place_light_writes_only_a_light_its_scene_holds(self):
        held_light = method("light_place_tool.py", "ANGELO_OT_light_place", "_held")
        light = SimpleNamespace(name="Key")
        scope = SimpleNamespace(check=lambda: None, holds=lambda obj: obj is light)
        tool = SimpleNamespace(light_ref=SimpleNamespace(get=lambda: light), scope=scope, target=None)
        self.assertIs(held_light(tool), light)
        self.assertIs(tool.target, light)
        scope.holds = lambda obj: False   # Unlinked from the launch's scene in the Outliner: now B's only.
        self.assertIsNone(held_light(tool))
        scope.holds, scope.check = (lambda obj: True), (lambda: "moved")   # A target it took left the scene.
        self.assertIsNone(held_light(tool))
        scope.check = lambda: None
        tool.light_ref = SimpleNamespace(get=lambda: None)   # Deleted.
        self.assertIsNone(held_light(tool))
        modal = source("light_place_tool.py", "modal")
        self.assertLess(modal.index("self._held()"), modal.index("self._wheel("))
        cancel = source("light_place_tool.py", "_cancel")
        self.assertLess(cancel.index("self._held() is None"), cancel.index("_remove(self.target)"))
        invoke = source("light_place_tool.py", "invoke")
        self.assertIn("scope.take([self.target])", invoke)
        self.assertIn("except RuntimeError", invoke)   # The nested run's refusal is said, never a traceback.

    def test_place_light_reads_the_launch_layers_active_light(self):
        self.assertIn("select_get(view_layer=layer)", source("light_place_tool.py", "_target_light"))
        self.assertIn("self._target_light(context, scope.view_layer(), scope.active())",
                      source("light_place_tool.py", "invoke"))


class LaunchViewTests(unittest.TestCase):
    def test_shows_and_require(self):
        from angelo_agent import card_scene, launch_view
        a, b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
        la, la2 = SimpleNamespace(name="LA", id_data=a), SimpleNamespace(name="LA2", id_data=a)
        self.assertTrue(launch_view.shows(SimpleNamespace(scene=a, view_layer=la), la))
        self.assertFalse(launch_view.shows(SimpleNamespace(scene=a, view_layer=la2), la))
        self.assertFalse(launch_view.shows(None, la))
        launch_view.require(SimpleNamespace(scene=a, view_layer=la), la)
        with self.assertRaises(card_scene.Refused) as layer:
            launch_view.require(SimpleNamespace(scene=a, view_layer=la2), la)
        self.assertIn("LA", str(layer.exception))
        with self.assertRaises(card_scene.Refused) as scene:
            launch_view.require(SimpleNamespace(scene=b, view_layer=la2), la)
        self.assertIn("A", str(scene.exception))

    def test_pointer_tools_require_the_launch_layer(self):
        self.assertIn("launch_view.require(window, layer)", source("photo_drop.py", "open_card"))
        self.assertIn("launch_view.require(context.window, scope.view_layer())",
                      source("light_place_tool.py", "invoke"))
        self.assertIn("launch_view.shows(context.window, self.scope.layer_ref())",
                      source("light_place_tool.py", "modal"))
        self.assertIn("layer=layer", source("photo_drop.py", "open_card"))
        self.assertIn("edit_object=", source("photo_drop.py", "Drop"))


class ReviewR1Tests(unittest.TestCase):
    """W-20 review r1 (this branch's own review): MUSTs 1, 2, 4, 5 and the Place Light SHOULD."""

    def test_uv_runner_gives_blenders_own_members(self):
        run = source("uv_layout_ui.py", "ANGELO_OT_uv_layout_run")
        invoke = run.split("def invoke", 1)[1].split("def modal", 1)[0]
        self.assertIn("uv_layout_context.native(layer, self._layout.objects)", run)
        self.assertIn("active = layer.objects.active", invoke)
        self.assertIn("if _needs_edit_entry(active):", invoke)
        self.assertNotIn("context.mode", invoke)
        self.assertNotIn("context.mode", run.split("def modal", 1)[1].split("def cancel", 1)[0])
        native = ast.unparse(next(n for n in ast.parse((ADDON / "uv_layout_context.py").read_text()).body
                                  if isinstance(n, ast.FunctionDef) and n.name == "native"))
        for member in ("edit_object=", "active_object=", "selected_objects=", "objects_in_mode="):
            self.assertIn(member, native)

    def test_a_removed_view_layer_drains_the_run(self):
        run = source("uv_layout_ui.py", "ANGELO_OT_uv_layout_run")
        branch = run.split("if scene is None or layer is None:", 1)[1].split("with uv_layout_context", 1)[0]
        self.assertIn("_Drain(run).start()", branch)
        self.assertLess(branch.index("if scene is None:"), branch.index("_Drain(run).start()"))

    def test_shared_face_rig_objects_are_refused_before_any_change(self):
        from angelo_agent.display_text import Text
        check_own = next(n for n in ast.parse((ADDON / "face_rig_blender.py").read_text()).body
                         if isinstance(n, ast.FunctionDef) and n.name == "check_own")
        namespace = {"FaceError": ValueError, "Text": Text, "SHARED": "{name} {scene}"}
        exec(compile(ast.Module(body=[check_own], type_ignores=[]), "face_rig_blender.py", "exec"), namespace)
        a, b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
        own, shared = SimpleNamespace(name="eye", users_scene=(a,)), SimpleNamespace(name="nose", users_scene=(a, b))
        namespace["check_own"](a, [own, None])
        with self.assertRaises(ValueError) as refused:
            namespace["check_own"](a, [own, shared])
        self.assertEqual(str(refused.exception), "nose B")
        place, remove = source("face_rig_blender.py", "place_markers"), source("face_rig_blender.py", "remove_markers")
        self.assertLess(place.index("check_own("), place.index("_collection(scene)"))
        self.assertLess(remove.index("check_own("), remove.index("bpy.data.objects.remove"))
        controls = source("face_rig_controls.py", "ANGELO_OT_face_controls")
        self.assertLess(controls.index("fb.check_own(context.scene,"), controls.index("build("))
        self.assertIn("launch_view.NOT_IN_LAYER", controls)

    def test_cables_take_a_home_only_their_scene_holds(self):
        self.assertIn("scene_homes.home(context.scene, [collection])", source("detail_system.py", "home_collection"))

    def test_lights_card_acts_in_its_launch_layer(self):
        self.assertIn("launch_view.layer_of(self, window)", source("light_card.py", "_select"))
        run = source("light_card.py", "_run")
        self.assertIn("launch_view.layer_of(self, window)", run)
        self.assertLess(run.index("temp_override(window=window"), run.index("temp_override(**inner)"))

    def test_place_lights_agent_path_reads_its_resolved_layer(self):
        execute = source("light_place_tool.py", "execute")
        self.assertIn("self._target_light(context, scope.view_layer(), scope.active())", execute)
        self.assertNotIn("context.active_object", execute)


class _Obj:
    def __init__(self, name, layers=None):
        self.name, self.selected_in = name, set(layers or ())

    def as_pointer(self):
        return id(self)

    session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

    def select_get(self, view_layer=None):
        return id(view_layer) in self.selected_in


class _Layer:
    def __init__(self, scene, objects, active=None):
        self.id_data, self.objects = scene, Objects(objects)
        self.objects.active = active


class LaunchTargetTests(unittest.TestCase):
    """W-20 review r4 MUSTs 1-2: a script's explicit targets kept when the launch layer holds them, a foreign one
    refused, and what the window's own other layer gives replaced by the launch layer's own."""

    def setUp(self):
        from angelo_agent import launch_targets
        self.lt = launch_targets
        self.a, self.b = SimpleNamespace(name="A"), SimpleNamespace(name="B")
        self.ground, self.floor, self.pebble = _Obj("Ground"), _Obj("Floor"), _Obj("Pebble")
        self.cam = _Obj("B Camera")
        self.la = _Layer(self.a, [self.ground, self.floor, self.pebble], active=self.ground)
        self.lb = _Layer(self.b, [self.cam], active=self.cam)
        self.ground.selected_in.add(id(self.la))
        self.cam.selected_in.add(id(self.lb))

    def context(self, shown, active, selected):
        return SimpleNamespace(window=SimpleNamespace(view_layer=shown), active_object=active,
                               selected_objects=selected)

    def test_the_windows_other_layer_gives_way_to_the_launch_layers_own(self):
        from angelo_agent import card_scene
        context = self.context(self.lb, self.cam, [self.cam])   # Under temp_override(scene=A): B's objects.
        self.assertIs(self.lt.active(context, self.la), self.ground)
        effective = {id(self.lb): [self.cam], id(self.la): [self.ground]}   # Scope.selected: Blender's, visible.
        with mock.patch.object(card_scene, "Scope", lambda scene, layer: SimpleNamespace(
                selected=lambda: effective[id(layer)])):
            self.assertEqual(self.lt.selected(context, self.la), [self.ground])

    def test_a_scripts_explicit_targets_are_kept_when_the_layer_holds_them(self):
        context = self.context(self.la, self.ground, [self.pebble])   # The window shows A; Floor would be its own.
        self.la.objects.active = self.floor
        self.assertIs(self.lt.active(context, self.la), self.ground)
        self.assertEqual(self.lt.selected(context, self.la), [self.pebble])
        crossed = self.context(self.lb, self.pebble, [self.pebble])   # Given across scenes, held by A's layer.
        self.assertIs(self.lt.active(crossed, self.la), self.pebble)
        from angelo_agent import card_scene
        effective = {id(self.lb): [self.cam], id(self.la): [self.ground]}   # Each layer's own (Scope.selected).
        with mock.patch.object(card_scene, "Scope", lambda scene, layer: SimpleNamespace(
                selected=lambda: effective[id(layer)])):
            self.assertEqual(self.lt.selected(crossed, self.la), [self.pebble])

    def test_an_explicit_selection_unlike_the_windows_is_kept(self):
        """r4 MUST-2: a subset of the window's selection, or an empty list, is a script's own selection."""
        from angelo_agent import card_scene
        floor_b = _Obj("Floor B")
        self.lb.objects.append(floor_b)
        floor_b.selected_in.add(id(self.lb))
        windows = {id(self.lb): [self.cam, floor_b], id(self.la): [self.ground]}
        fake = lambda scene, layer: SimpleNamespace(selected=lambda: windows[id(layer)])
        with mock.patch.object(card_scene, "Scope", fake):
            self.assertEqual(self.lt.selected(self.context(self.lb, self.cam, [self.cam, floor_b]), self.la),
                             [self.ground])   # Exactly the window's: the launch layer's own.
            self.assertEqual(self.lt.selected(self.context(self.lb, self.cam, []), self.la), [])   # Explicit [].
            with self.assertRaises(card_scene.Refused):   # A subset of the window's: explicit, not held by LA.
                self.lt.selected(self.context(self.lb, self.cam, [self.cam]), self.la)

    def test_the_windows_objects_reordered_are_explicit(self):
        """r5 MUST-1: the same objects in another order (slot order picks the assets) are a script's own list."""
        from angelo_agent import card_scene
        self.lb.objects.extend([self.floor, self.pebble])   # Held by both layers (a linked copy's shared objects).
        windows = {id(self.lb): [self.floor, self.pebble], id(self.la): [self.ground]}
        fake = lambda scene, layer: SimpleNamespace(selected=lambda: windows[id(layer)])
        with mock.patch.object(card_scene, "Scope", fake):
            self.assertEqual(self.lt.selected(self.context(self.lb, None, [self.pebble, self.floor]), self.la),
                             [self.pebble, self.floor])   # Kept, in its order.
            self.assertEqual(self.lt.selected(self.context(self.lb, None, [self.floor, self.pebble]), self.la),
                             [self.ground])   # Exactly the window's: the launch layer's own.

    def test_a_foreign_explicit_target_is_refused(self):
        from angelo_agent import card_scene
        context = self.context(self.la, self.cam, [self.cam])
        with self.assertRaises(card_scene.Refused):
            self.lt.active(context, self.la)
        with self.assertRaises(card_scene.Refused):
            self.lt.selected(context, self.la)

    def test_launchers_use_it_and_carry_assets_by_identity(self):
        run = source("scatter_ui.py", "ANGELO_OT_scatter")
        for needle in ("launch_targets.active(context, card_scene.launch_layer(context))",
                       "launch_targets.selected(context, scope.view_layer())", "held={layers[0]['name']: slots}"):
            self.assertIn(needle, run)
        self.assertIn("given if given is not None and given.name == name else _object(name",
                      source("scatter_ui.py", "resolve_assets"))
        self.assertIn("apply_request(bpy.context, surface, request, held=self._slots(request))",
                      source("scatter_card.py", "ScatterCard"))
        self.assertIn("launch_view.layer_of(self, bpy.context.window)", source("scatter_card.py", "_use_selection"))
        pixel = source("pixel_art_ui.py", "ANGELO_OT_pixel_art")
        self.assertIn("launch_targets.active(context, scope.view_layer())", pixel)
        self.assertIn("scope=scope)", pixel)
        self.assertIn("temp_override(scene=scope.scene, view_layer=layer", pixel)
        self.assertIn("self.scope.holds(obj)", source("pixel_art_ui.py", "_object"))
        # The set-up's UV steps run on its scratch mesh: Blender reads their edit object from the window's own layer
        # unless the scratch override names it (found on a build: Smart Project's poll refused under a scene override).
        self.assertIn("edit_object=work", source("pixel_art_layout.py", "_layout_mesh"))
        self.assertIn("override['view_layer'] = layer", source("pixel_art_ui.py", "_context"))


def module_function(path, name, **globals_):
    """A module-level function from the add-on's source, compiled alone with ``globals_``."""
    found = next(n for n in ast.parse((ADDON / path).read_text(encoding="utf-8")).body
                 if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = dict(globals_)
    exec(compile(ast.Module(body=[found], type_ignores=[]), path, "exec"), namespace)
    return namespace[name]


class ReviewR2Tests(unittest.TestCase):
    """This branch's review r2: MUSTs 1-5 and its SHOULDs."""

    def test_a_deleted_launch_layer_is_never_replaced(self):
        from angelo_agent import launch_view
        live, gone = SimpleNamespace(name="LA"), None
        card = SimpleNamespace(scene_scope=SimpleNamespace(layer_ref=lambda: live, view_layer=lambda: "FALLBACK"))
        self.assertIs(launch_view.layer_of(card), live)
        card.scene_scope.layer_ref = lambda: gone
        self.assertIsNone(launch_view.layer_of(card))   # Never Scope.view_layer()'s fallback.
        sites = {"bake_maps_card_unwrap.py": "unwrap", "decal_ui.py": "_start_placing", "light_card.py": "_run",
                 "face_rig_card_run.py": "run", "detail_card_held.py": "in_launch"}
        for path, name in sites.items():
            body = source(path, name)
            self.assertIn("launch_view.layer_of(", body, "%s %s" % (path, name))
            # launch_view.missing gives LAYER_GONE exactly when the launch layer is deleted
            # (test_native_launch_layer_gone pins it); another reason never reads as a deleted layer.
            self.assertTrue("LAYER_GONE" in body or "'layer_gone'" in body or "launch_view.missing(" in body,
                            "%s %s refuses" % (path, name))
        self.assertIn("scope.layer_ref()", source("scatter_card_system.py", "where"))
        self.assertIn("self.scope.layer_ref()", source("light_place_tool.py", "modal"))
        self.assertIn("LAYER_GONE", source("photo_drop.py", "_layer"))
        self.assertNotIn("card_scene.layer_of(", "".join((ADDON / p).read_text() for p in sites))

    def test_the_uv_run_refuses_another_edit_mode_mesh_before_any_change(self):
        run = source("uv_layout_ui.py", "ANGELO_OT_uv_layout_run")
        invoke = run.split("def invoke", 1)[1].split("def modal", 1)[0]
        self.assertNotIn("other_editing(", invoke)
        self.assertLess(invoke.index("require_clean_edit_context(objects, layer, viewport=viewport)"),
                        invoke.index("take_active("))
        self.assertLess(invoke.index("take_active("), invoke.index("enter_edit("))
        self.assertLess(invoke.index("enter_edit("), invoke.index("require_edit_ready(objects)"))
        self.assertLess(invoke.index("require_edit_ready(objects)"), invoke.index("uv_layout_job.Layout("))
        self.assertIn("self._run.give_back = self._give_back", invoke)   # A drain gives it back too (r3 MUST-1).
        self.assertIn("uv_layout_context.give_back(original, self.give_back)", source("uv_layout_ui.py", "_Drain"))
        enter = ast.unparse(next(n for n in ast.parse((ADDON / "uv_layout_context.py").read_text()).body
                                 if isinstance(n, ast.FunctionDef) and n.name == "enter_edit"))
        self.assertIn("give_back(view_layer, given)", enter.split("except RuntimeError:", 1)[1])
        self.assertIn("give_back(", run)

    def test_the_drain_leaves_edit_mode_per_mesh(self):
        self.assertIn("leave_elsewhere(", ast.unparse(next(n for n in ast.parse(
            (ADDON / "uv_layout_ui.py").read_text()).body if isinstance(n, ast.FunctionDef) and n.name == "_leave_edit")))
        elsewhere = module_function("uv_layout_context.py", "leave_elsewhere", bpy=None)
        self.assertTrue(callable(elsewhere))
        body = ast.unparse(next(n for n in ast.parse((ADDON / "uv_layout_context.py").read_text()).body
                                if isinstance(n, ast.FunctionDef) and n.name == "leave_elsewhere"))
        self.assertLess(body.index("item.exclude = False"), body.index("mode_set(mode='OBJECT')"))
        self.assertIn("item.exclude = True", body.split("finally:")[-1])

    def test_face_controls_check_every_user_of_the_faces_mesh_and_the_board_layer(self):
        controls = source("face_rig_controls.py", "ANGELO_OT_face_controls")
        self.assertIn("o.data.as_pointer() in meshes", controls)
        self.assertIn("launch_view.NOT_IN_LAYER", controls)
        self.assertLess(controls.index("check_own("), controls.index("build("))

    def test_detail_runs_every_add_in_its_launch_layer_and_checks_anchors_first(self):
        apply = source("detail_card.py", "_apply")
        self.assertIn("with self.in_launch(bpy, host.window()):", apply)
        cables = apply.split("page == 'cables'", 1)[1]
        self.assertLess(cables.index("self.anchors_shown(bpy)"), cables.index("mode_set(mode='OBJECT')"))
        self.assertIn("isinstance(name, bpy.types.Object)", source("detail_ui.py", "_object"))

    def test_place_lights_poll_reads_the_launch_layer(self):
        poll = source("light_place_tool.py", "poll")
        self.assertIn("card_scene.launch_layer(context)", poll)
        self.assertIn("return context.scene is not None and (active is None or active.mode == 'OBJECT')", poll)

    def test_decals_place_says_why_before_the_card_closes(self):
        card = source("decal_card.py", "DecalCard")
        place = card.split("elif action == 'place':", 1)[1].split("elif", 1)[0]
        self.assertLess(place.index("self._place("), place.index("host.close("))
        placing = source("decal_ui.py", "_start_placing")
        self.assertIn("return str(why)", placing)
        # r5 SHOULD: a window with no 3D view (a card shown over the chat) is said before the card closes.
        self.assertLess(placing.index("return iface_(NO_VIEW)"), placing.index("bpy.app.timers.register("))

    def test_photo_drop_picked_files_skip_the_pointer_layer_check(self):
        body = source("photo_drop.py", "open_card")
        self.assertIn("if event is not None:\n        launch_view.require(window, layer)", body)
        self.assertIn("scope.shown_in(window)", body)


class ReviewR3Tests(unittest.TestCase):
    """This branch's review r3 (effort max): MUSTs 1, 3, 4, 6, 7, the visibility half of 5, the SHOULDs."""

    def test_place_all_and_pixel_cards_never_take_another_layer(self):
        self.assertIn("self.scope.layer_ref()", source("decal_picture_ops.py", "Pictures"))
        self.assertIn("launch_view.LAYER_GONE", source("decal_picture_ops.py", "Pictures"))
        context = source("pixel_art_ui.py", "_context")
        self.assertIn("self.scope.layer_ref()", context)
        self.assertIn("launch_view.LAYER_GONE", context)

    def test_pixel_art_refuses_another_edit_mode_mesh_and_records_refusals(self):
        execute = source("pixel_art_ui.py", "ANGELO_OT_pixel_art").split("def execute", 1)[1]
        self.assertLess(execute.index("_alone_in_edit_mode(layer, obj, getattr(context, 'space_data', None))"),
                        execute.index("pixel_art.setup("))
        self.assertIn("run or _begin(context, 'pixel_art', None)", execute)
        run = source("pixel_art_ui.py", "CardActions").split("def run", 1)[1]
        self.assertLess(run.index("_alone_in_edit_mode("), run.index("pixel_art.setup("))
        alone = ast.unparse(next(n for n in ast.parse((ADDON / "pixel_art_ui.py").read_text()).body
                                 if isinstance(n, ast.FunctionDef) and n.name == "_alone_in_edit_mode"))
        self.assertNotIn("other_editing(", alone)
        self.assertIn("require_clean_edit_context(", alone)
        self.assertIn("viewport=None if confined else viewport", alone)

    def test_the_board_goes_where_its_layer_includes_it(self):
        build = source("face_rig_controls.py", "build")
        self.assertIn("scene_homes.included(context.view_layer)", build)
        self.assertIn("usable=lambda c: c.as_pointer() in shown", build)
        included = module_function("scene_homes.py", "included")
        shown, hidden = Collection("Shown"), Collection("Hidden")
        under = Collection("Under")
        layer = SimpleNamespace(layer_collection=SimpleNamespace(exclude=False, collection=Collection("root"),
                                                                 children=[
            SimpleNamespace(exclude=False, collection=shown, children=[]),
            SimpleNamespace(exclude=True, collection=hidden, children=[
                SimpleNamespace(exclude=False, collection=under, children=[])])]))
        found = included(layer)
        self.assertIn(shown.as_pointer(), found)
        self.assertNotIn(hidden.as_pointer(), found)
        self.assertNotIn(under.as_pointer(), found)   # Under an excluded one: not in the layer either.

    def test_scatter_carries_each_slots_own_object(self):
        resolve = source("scatter_ui.py", "resolve_assets")
        self.assertIn("given if given is not None and given.name == name else _object(", resolve)
        self.assertIn("held={layers[0]['name']: slots}", source("scatter_ui.py", "ANGELO_OT_scatter"))
        self.assertIn("held=self._slots(request)", source("scatter_card.py", "_scatter"))

    def test_the_lights_card_stays_open_when_place_cannot_start(self):
        card = functions("light_card.py")["LightCard"]
        act = ast.unparse(next(n for n in card.body if isinstance(n, ast.FunctionDef) and n.name == "act"))
        place = act.split("action == 'place'", 1)[1].split("elif", 1)[0]
        self.assertLess(place.index("self._run("), place.index("host.close("))
        self.assertIn("return True", source("light_card.py", "_run"))


class ReviewMergedMustTests(unittest.TestCase):
    """Merged UV Layout / Pixel Art r2 MUSTs 1-2 and r3 MUSTs 1-3 through the real production callers."""

    def _mesh(self, name, uid, mode="OBJECT", *, local_visible=True, default_visible=True, selected=True, data=None):
        if data is None:
            data = SimpleNamespace(is_editmode=mode == "EDIT", session_uid=uid * 10)
        obj = SimpleNamespace(
            name=name, type="MESH", session_uid=uid, mode=mode, data=data, selected=selected,
            life=(uid, 99) if mode == "EDIT" else None, as_pointer=lambda: uid,
        )
        obj.select_get = lambda *, view_layer=None: obj.selected
        obj.select_set = lambda val, *, view_layer=None: setattr(obj, "selected", bool(val))
        obj.visible_get = lambda *, view_layer=None, viewport=None: (
            local_visible if getattr(viewport, "local_view", None) is not None else default_visible
        )
        return obj

    def _layer(self, objs, active, scene=None):
        scene = scene or SimpleNamespace(name="Scene")

        class LayerObjs(list):
            def get(self, name):
                return next((o for o in self if o.name == name), None)

        lo = LayerObjs(objs)
        lo.active = active
        return SimpleNamespace(id_data=scene, objects=lo)

    def _window_area(self, scene, layer, *, local_view=False, win_ptr=1001, area_ptr=2002):
        space = SimpleNamespace(type="VIEW_3D", local_view=object() if local_view else None)
        region = SimpleNamespace(type="WINDOW", width=800, height=600)
        area = SimpleNamespace(type="VIEW_3D", regions=[region], spaces=SimpleNamespace(active=space),
                               as_pointer=lambda: area_ptr, session_uid=area_ptr)
        window = SimpleNamespace(scene=scene, view_layer=layer, screen=SimpleNamespace(areas=[area]),
                                 as_pointer=lambda: win_ptr, session_uid=win_ptr,
                                 cursor_modal_set=lambda _c: None, cursor_modal_restore=lambda: None)
        return window, area, region, space

    def _fake_bpy(self, *, scene, layer, window, area, region, space, all_objects):
        import contextlib

        wm = SimpleNamespace(is_interface_locked=False, windows=[window], angelo_pixel_art_receipt="",
                             event_timer_add=lambda *_a, **_kw: object(),
                             event_timer_remove=lambda _t: None, modal_handler_add=lambda _op: True)
        workspace = SimpleNamespace(status_text_set=lambda _text: None)
        ctx = SimpleNamespace(scene=scene, view_layer=layer, window=window, area=area, region=region,
                              space_data=space, active_object=layer.objects.active, object=layer.objects.active,
                              selected_objects=[o for o in layer.objects if o.selected],
                              window_manager=wm, workspace=workspace)

        @contextlib.contextmanager
        def temp_override(**kwargs):
            keys = ("window", "area", "region", "space_data", "scene", "view_layer",
                    "active_object", "object", "selected_objects")
            saved = {k: getattr(ctx, k) for k in keys}
            try:
                if "window" in kwargs:
                    ctx.window = kwargs["window"]
                    if "area" not in kwargs:
                        ctx.area = None
                        ctx.region = None
                        ctx.space_data = None
                if "area" in kwargs:
                    ctx.area = kwargs["area"]
                    ctx.space_data = getattr(getattr(ctx.area, "spaces", None), "active", None)
                if "region" in kwargs:
                    ctx.region = kwargs["region"]
                for k in ("scene", "view_layer", "active_object", "object", "selected_objects"):
                    if k in kwargs:
                        setattr(ctx, k, kwargs[k])
                yield
            finally:
                for k, v in saved.items():
                    setattr(ctx, k, v)

        ctx.temp_override = temp_override
        return SimpleNamespace(context=ctx, data=SimpleNamespace(objects=list(all_objects)),
                               app=SimpleNamespace(background=False), ops=SimpleNamespace(angelo=SimpleNamespace()))

    def _compile_uv_stack(self, fake_bpy, *, confined=False):
        import contextlib
        import json
        from angelo_agent import uv_layout_refusals

        def edit_mode_meshes(layer, *, include_hidden=False, viewport=None, include_shared_data=False):
            return [o for o in layer.objects if o.type == "MESH"
                    and (o.mode == "EDIT" or (include_shared_data and o.data.is_editmode))
                    and (include_hidden or o.visible_get(view_layer=layer, viewport=viewport))]

        # Compile real uv_layout guard functions directly from ADDON / "uv_layout.py".
        uv_tree = ast.parse((ADDON / "uv_layout.py").read_text(encoding="utf-8"))
        uv_body = [n for n in uv_tree.body if (
            isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_UNSET" for t in n.targets)
        ) or (isinstance(n, ast.FunctionDef) and n.name in {
            "foreign_edit_meshes", "require_clean_edit_context", "unique_edit_owners", "require_edit_ready",
        })]
        uv_ns = {
            "bpy": fake_bpy,
            "_edit_mode_meshes": edit_mode_meshes,
            "Refusal": uv_layout_refusals.Refusal,
            "OTHER_EDITING": uv_layout_refusals.OTHER_EDITING,
            "NOT_EDITING": getattr(uv_layout_refusals, "NOT_EDITING",
                                   "UV Layout could not enter Edit Mode ({name})"),
        }
        exec(compile(ast.Module(body=uv_body, type_ignores=[]), "uv_layout.py", "exec"), uv_ns)
        uv_mod = SimpleNamespace(**{k: uv_ns[k] for k in uv_ns if k in {
            "foreign_edit_meshes", "require_clean_edit_context", "unique_edit_owners", "require_edit_ready"}})

        # Compile real uv_layout_context helpers directly from ADDON / "uv_layout_context.py".
        ctx_tree = ast.parse((ADDON / "uv_layout_context.py").read_text(encoding="utf-8"))
        ctx_body = [n for n in ctx_tree.body if isinstance(n, ast.FunctionDef) and n.name in {
            "other_editing", "viewport", "take_active", "give_back",
        }]
        ctx_ns = {"bpy": fake_bpy, "live_target": SimpleNamespace(object_ref=lambda o: (lambda: o))}
        exec(compile(ast.Module(body=ctx_body, type_ignores=[]), "uv_layout_context.py", "exec"), ctx_ns)

        def enter_edit(layer, _objects, given):
            active = layer.objects.active
            if active is None:
                return
            if active.mode != "EDIT" and active.data.is_editmode:
                ctx_ns["give_back"](layer, given)
                raise RuntimeError("Error: Unable to execute 'Edit Mode', error changing modes")
            entered_data = set()
            for o in [active] + [x for x in layer.objects if x is not active]:
                if o.type != "MESH" or (o is not active and not o.selected):
                    continue
                dkey = o.data.session_uid
                if o.data.is_editmode or dkey in entered_data:
                    continue
                o.mode = "EDIT"
                o.data.is_editmode = True
                o.life = o.life or (o.session_uid, 1)
                entered_data.add(dkey)

        ctx_ns["enter_edit"] = enter_edit
        ctx_ns["native"] = lambda layer, objs: fake_bpy.context.temp_override(
            scene=layer.id_data, view_layer=layer,
            active_object=next((o for o in objs if o.mode == "EDIT"), objs[0] if objs else None),
            selected_objects=list(objs),
        )
        uv_ctx = SimpleNamespace(**{k: ctx_ns[k] for k in ctx_ns if k in {
            "other_editing", "viewport", "take_active", "give_back", "enter_edit", "native"}})

        # Compile real ANGELO_OT_uv_layout_run.invoke + helpers from ADDON / "uv_layout_ui.py".
        ui_tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        cls = next(n for n in ui_tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_uv_layout_run")
        invoke = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "invoke")
        ui_helpers = [n for n in ui_tree.body if isinstance(n, ast.FunctionDef)
                      and n.name in {"_needs_edit_entry", "_enter_edit"}]

        class FakeRun:
            def __init__(self, layout, timer, window, layer, opened):
                self.layout, self.timer, self.window, self.layer = layout, timer, window, layer
                self.opened_sessions = dict(opened)

        layouts, running = [], []

        def make_layout(objects, spec):
            uv_mod.require_clean_edit_context(objects)
            if hasattr(uv_mod, "require_edit_ready"):
                objects = uv_mod.require_edit_ready(objects)
            for o in objects:
                if not o.data.is_editmode:
                    raise ValueError("The mesh must be in editmode")
            rec = SimpleNamespace(objects=list(objects), spec=spec)
            layouts.append(rec)
            return rec

        snap_mod = SimpleNamespace(
            is_confined=lambda: confined,
            edit_mode_meshes=edit_mode_meshes,
            edit_lifetime=lambda o: o.life if o.data.is_editmode else None,
        )
        ui_ns = {
            "json": json,
            "iface_": lambda text, **kw: text.format(**kw),
            "live_target": SimpleNamespace(scene_ref=lambda s: (lambda: s), view_layer_ref=lambda vl: (lambda: vl)),
            "uv_layout": uv_mod,
            "uv_layout_snapshot": snap_mod,
            "uv_layout_context": uv_ctx,
            "uv_layout_job": SimpleNamespace(Layout=make_layout),
            "uv_layout_refusals": uv_layout_refusals,
            "_Run": FakeRun,
            "_running": running,
            "NOT_STARTED": "not started",
        }
        exec(compile(ast.Module(body=ui_helpers + [invoke], type_ignores=[]), "uv_layout_ui.py", "exec"), ui_ns)
        return ui_ns["invoke"], uv_mod, uv_ctx, snap_mod, layouts, running

    def _run_pixel_art_callers(self, fake_bpy, uv_mod, uv_ctx, snap_mod, obj, layer, *, confined=False):
        """Exercise BOTH real pixel_art_ui.ANGELO_OT_pixel_art.execute and real pixel_art_ui.CardActions.run."""
        import json
        import angelo_agent
        from angelo_agent import uv_layout_refusals

        tree = ast.parse((ADDON / "pixel_art_ui.py").read_text(encoding="utf-8"))
        helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name in {"_receipt", "_begin", "_report_refusal", "_alone_in_edit_mode"}]
        op_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_pixel_art")
        execute_fn = next(n for n in op_cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
        card_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CardActions")
        card_run_fn = next(n for n in card_cls.body if isinstance(n, ast.FunctionDef) and n.name == "run")

        setup_calls = []

        def fake_setup(target, spec, undo_push=None):
            uv_mod.require_clean_edit_context([target])
            setup_calls.append(target)
            return {"object": target.name, "size": [64, 64], "colours_used": 8, "palette": ["#000000"],
                    "density_px_per_m": {"mean": 32.0}, "image_uid": 101, "mesh_uid": target.data.session_uid}

        pixel_art_mod = SimpleNamespace(DEFAULTS={"density": 32.0}, Refusal=uv_layout_refusals.Refusal,
                                        setup=fake_setup)
        ns = {
            "__name__": "angelo_agent.pixel_art_ui",
            "__package__": "angelo_agent",
            "json": json,
            "uuid4": lambda: SimpleNamespace(hex="run1"),
            "bpy": fake_bpy,
            "pixel_art": pixel_art_mod,
            "uv_layout_refusals": uv_layout_refusals,
            "SUMMARY": "{object}: {width} x {height}",
            "iface_": lambda text, **kw: text.format(**kw),
            "_start_painting": lambda *_a: None,
            "_undo_make": lambda: None,
        }
        exec(compile(ast.Module(body=helpers + [execute_fn, card_run_fn], type_ignores=[]), "pixel_art_ui.py", "exec"), ns)

        fake_card_scene = SimpleNamespace(resolve=lambda ctx: SimpleNamespace(scene=ctx.scene, view_layer=lambda: ctx.view_layer))
        fake_targets = SimpleNamespace(active=lambda _ctx, vl: vl.objects.active)
        fake_confine = SimpleNamespace(confined=lambda: confined)
        patches = {
            "uv_layout": uv_mod, "uv_layout_context": uv_ctx, "uv_layout_snapshot": snap_mod,
            "card_scene": fake_card_scene, "launch_targets": fake_targets, "script_confinement": fake_confine,
        }
        saved_mod = {k: sys.modules.get("angelo_agent." + k) for k in patches}
        saved_attr = {k: getattr(angelo_agent, k, None) for k in patches}
        try:
            for k, v in patches.items():
                sys.modules["angelo_agent." + k] = v
                setattr(angelo_agent, k, v)
            exec_reports = []
            op = SimpleNamespace(spec_json="", density=32.0,
                                 report=lambda kind, msg: exec_reports.append((kind, msg)))
            exec_res = ns["execute"](op, fake_bpy.context)

            override = {"window": fake_bpy.context.window, "area": fake_bpy.context.area,
                        "region": fake_bpy.context.region, "view_layer": layer,
                        "active_object": obj, "object": obj}
            actions = SimpleNamespace(_context=lambda: (override, obj),
                                      _result_image_uid=None, _result_mesh_uid=None)
            card_err = None
            try:
                card_receipt = ns["run"](actions, {"density": 32.0, "start_painting": False})
            except Exception as err:
                card_receipt, card_err = None, err
            return exec_res, exec_reports, card_receipt, card_err, setup_calls
        finally:
            for k, v in saved_mod.items():
                if v is None:
                    sys.modules.pop("angelo_agent." + k, None)
                else:
                    sys.modules["angelo_agent." + k] = v
            for k, v in saved_attr.items():
                if v is None:
                    if hasattr(angelo_agent, k):
                        delattr(angelo_agent, k)
                else:
                    setattr(angelo_agent, k, v)

    def _run_bake_unwrap(self, fake_bpy, uv_invoke, card, name, *, win_ptr, area_ptr,
                         override_uv_op=None):
        """Exercise real bake_maps_card_unwrap.unwrap + real card_host_query.context_of + real Host.origin."""
        import json
        import angelo_agent

        q_tree = ast.parse((ADDON / "card_host_query.py").read_text(encoding="utf-8"))
        context_of_fn = next(n for n in q_tree.body if isinstance(n, ast.FunctionDef) and n.name == "context_of")
        live_win = SimpleNamespace(
            find=lambda wm, ptr: next((w for w in wm.windows if w.as_pointer() == ptr), None),
            areas=lambda w: list(w.screen.areas) if w is not None else [],
            session=lambda number: number,   # The real one tags a stored session number; this find compares it.
        )
        q_ns = {"bpy": fake_bpy, "live_windows": live_win}
        exec(compile(ast.Module(body=[context_of_fn], type_ignores=[]), "card_host_query.py", "exec"), q_ns)

        ch_tree = ast.parse((ADDON / "card_host.py").read_text(encoding="utf-8"))
        host_cls = next(n for n in ch_tree.body if isinstance(n, ast.ClassDef) and n.name == "Host")
        origin_fn = next(n for n in host_cls.body if isinstance(n, ast.FunctionDef) and n.name == "origin")
        ch_ns = {}
        exec(compile(ast.Module(body=[origin_fn], type_ignores=[]), "card_host.py", "exec"), ch_ns)

        unwrap_tree = ast.parse((ADDON / "bake_maps_card_unwrap.py").read_text(encoding="utf-8"))
        unwrap_fns = [n for n in unwrap_tree.body if isinstance(n, ast.FunctionDef)]
        unwrap_ns = {"__name__": "angelo_agent.bake_maps_card_unwrap", "__package__": "angelo_agent", "bpy": fake_bpy}
        exec(compile(ast.Module(body=unwrap_fns, type_ignores=[]), "bake_maps_card_unwrap.py", "exec"), unwrap_ns)

        invoke_contexts = []

        def uv_layout_run_op(_mode="INVOKE_DEFAULT", *, spec="", objects="[]"):
            invoke_contexts.append({
                "window": fake_bpy.context.window,
                "area": fake_bpy.context.area,
                "region": fake_bpy.context.region,
                "space_data": fake_bpy.context.space_data,
                "scene": fake_bpy.context.scene,
                "view_layer": fake_bpy.context.view_layer,
            })
            if override_uv_op is not None:
                return override_uv_op(spec=spec, objects=objects)
            reports = []
            op = SimpleNamespace(spec=spec, objects=objects,
                                 report=lambda kind, msg: reports.append((kind, msg)),
                                 _end=lambda _ctx: None, _show=lambda *_a: None)
            res = uv_invoke(op, fake_bpy.context, None)
            if res == {"CANCELLED"} and reports:
                raise RuntimeError("Error: " + reports[-1][1])
            return res

        fake_bpy.ops.angelo.uv_layout_run = uv_layout_run_op

        after_calls, redraws = [], []
        host_state = SimpleNamespace(window=win_ptr, area=area_ptr)
        host = SimpleNamespace(
            state=host_state,
            window=lambda: live_win.find(fake_bpy.context.window_manager, win_ptr),
            redraw=lambda: redraws.append(True),
            after=lambda delay, fn: after_calls.append((delay, fn)),
        )
        host.origin = lambda: ch_ns["origin"](host)

        fake_card_host = SimpleNamespace(context_of=q_ns["context_of"])
        fake_live_target = SimpleNamespace(view_layer_ref=lambda vl: (lambda: vl))
        import angelo_agent
        patches = {"card_host": fake_card_host, "live_target": fake_live_target}
        saved_mod = {k: sys.modules.get("angelo_agent." + k) for k in patches}
        saved_attr = {k: getattr(angelo_agent, k, None) for k in patches}
        try:
            for k, v in patches.items():
                sys.modules["angelo_agent." + k] = v
                setattr(angelo_agent, k, v)
            unwrap_ns["unwrap"](card, name, host)
            return unwrap_ns["_watch"], host, invoke_contexts, after_calls, redraws
        finally:
            for k, v in saved_mod.items():
                if v is None:
                    sys.modules.pop("angelo_agent." + k, None)
                else:
                    sys.modules["angelo_agent." + k] = v
            for k, v in saved_attr.items():
                if v is None:
                    if hasattr(angelo_agent, k):
                        delattr(angelo_agent, k)
                else:
                    setattr(angelo_agent, k, v)

    def test_must1_local_view_uv_runner_and_pixel_art_callers(self):
        import json

        # 1) Local View: B edits in another window (excluded from Local View, visible globally).
        #    UV runner, Pixel Art execute(), AND Pixel Art CardActions.run() must ALL allow A.
        scene = SimpleNamespace(name="Scene")
        a = self._mesh("LocalA", 1, "OBJECT", local_visible=True, default_visible=True)
        b = self._mesh("LocalB", 2, "EDIT", local_visible=False, default_visible=True)
        layer = self._layer([a, b], active=a, scene=scene)
        win, area, region, space = self._window_area(scene, layer, local_view=True)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=area, region=region,
                                  space=space, all_objects=[a, b])
        invoke, uv_mod, uv_ctx, snap_mod, layouts, running = self._compile_uv_stack(fake_bpy, confined=False)
        with self.subTest("uv_runner_local_view"):
            reports = []
            op = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["LocalA"]),
                                 report=lambda k, m: reports.append((k, m)),
                                 _end=lambda _ctx: None, _show=lambda *_a: None)
            res = invoke(op, fake_bpy.context, None)
            self.assertEqual(res, {"RUNNING_MODAL"}, reports)
            self.assertEqual(reports, [])
            self.assertEqual(len(layouts), 1)
            self.assertEqual(list(running[-1].opened_sessions.keys()), [a.session_uid])
            self.assertEqual(b.mode, "EDIT")

        # Real Pixel Art execute() + CardActions.run() in Local View (unconfined): both succeed.
        with self.subTest("pixel_art_local_view"):
            a.mode, a.data.is_editmode, a.life = "OBJECT", False, None
            exec_res, exec_reports, card_receipt, card_err, setup_calls = self._run_pixel_art_callers(
                fake_bpy, uv_mod, uv_ctx, snap_mod, a, layer, confined=False)
            self.assertEqual(exec_res, {"FINISHED"}, exec_reports)
            self.assertIsNone(card_err)
            self.assertEqual(card_receipt["object"], "LocalA")
            self.assertEqual(setup_calls, [a, a])

        # Under script confinement, Pixel Art stays strict even in Local View (refuses LocalB).
        _inv_c, uv_c, ctx_c, snap_c, _lay_c, _run_c = self._compile_uv_stack(fake_bpy, confined=True)
        c_res, c_reports, c_rec, c_err, c_setups = self._run_pixel_art_callers(
            fake_bpy, uv_c, ctx_c, snap_c, a, layer, confined=True)
        self.assertEqual(c_res, {"CANCELLED"})
        self.assertIn("LocalB", c_reports[0][1])
        self.assertIsNone(c_rec)
        self.assertIn("LocalB", str(c_err))
        self.assertEqual(c_setups, [])

        # 2) Outside Local View, B is visible in the viewport -> UV runner AND both Pixel Art callers refuse GlobalB.
        a2 = self._mesh("GlobalA", 3, "OBJECT", local_visible=True, default_visible=True)
        b2 = self._mesh("GlobalB", 4, "EDIT", local_visible=False, default_visible=True)
        layer2 = self._layer([a2, b2], active=a2, scene=scene)
        win2, area2, reg2, sp2 = self._window_area(scene, layer2, local_view=False)
        fake_bpy2 = self._fake_bpy(scene=scene, layer=layer2, window=win2, area=area2, region=reg2,
                                   space=sp2, all_objects=[a2, b2])
        invoke2, uv2, ctx2, snap2, layouts2, _run2 = self._compile_uv_stack(fake_bpy2, confined=False)
        reports2 = []
        op2 = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["GlobalA"]),
                              report=lambda k, m: reports2.append((k, m)),
                              _end=lambda _ctx: None, _show=lambda *_a: None)
        self.assertEqual(invoke2(op2, fake_bpy2.context, None), {"CANCELLED"})
        self.assertEqual(layouts2, [])
        self.assertEqual(a2.mode, "OBJECT")
        self.assertIn("GlobalB", reports2[0][1])
        g_res, g_reports, g_rec, g_err, g_setups = self._run_pixel_art_callers(
            fake_bpy2, uv2, ctx2, snap2, a2, layer2, confined=False)
        self.assertEqual(g_res, {"CANCELLED"})
        self.assertIn("GlobalB", g_reports[0][1])
        self.assertIsNone(g_rec)
        self.assertIn("GlobalB", str(g_err))
        self.assertEqual(g_setups, [])

    def test_must2_inherited_edit_session_active_object_mode(self):
        import json

        # (a) A active (Object Mode) + B already editing -> A enters Edit Mode, both ready, runner owns ONLY A.
        scene = SimpleNamespace(name="Scene")
        a = self._mesh("InhA", 11, "OBJECT", selected=True)
        b = self._mesh("InhB", 12, "EDIT", selected=True)
        layer = self._layer([a, b], active=a, scene=scene)
        win, area, reg, sp = self._window_area(scene, layer)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=area, region=reg,
                                  space=sp, all_objects=[a, b])
        invoke, _uv, _ctx, _snap, layouts, running = self._compile_uv_stack(fake_bpy, confined=False)
        reports = []
        op = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["InhA", "InhB"]),
                             report=lambda k, m: reports.append((k, m)),
                             _end=lambda _ctx: None, _show=lambda *_a: None)
        res = invoke(op, fake_bpy.context, None)
        self.assertEqual(res, {"RUNNING_MODAL"}, reports)
        self.assertEqual((a.mode, b.mode), ("EDIT", "EDIT"))
        self.assertEqual(len(layouts), 1)
        self.assertEqual(list(running[-1].opened_sessions.keys()), [a.session_uid])

        # (b) B active (Edit Mode) + A Object Mode -> mode entry skipped, readiness refuses BEFORE Layout/snapshot
        #     with NOT_EDITING naming UnreadyA, never closing B.
        a2 = self._mesh("UnreadyA", 13, "OBJECT", selected=True)
        b2 = self._mesh("UnreadyB", 14, "EDIT", selected=True)
        layer2 = self._layer([a2, b2], active=b2, scene=scene)
        win2, area2, reg2, sp2 = self._window_area(scene, layer2)
        fake_bpy2 = self._fake_bpy(scene=scene, layer=layer2, window=win2, area=area2, region=reg2,
                                   space=sp2, all_objects=[a2, b2])
        invoke2, _uv2, _ctx2, _snap2, layouts2, running2 = self._compile_uv_stack(fake_bpy2, confined=False)
        reports2, ended_opened = [], []
        op2 = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["UnreadyA", "UnreadyB"]),
                              report=lambda k, m: reports2.append((k, m)), _show=lambda *_a: None)
        op2._end = lambda _ctx: ended_opened.append(dict(op2._opened))
        res2 = invoke2(op2, fake_bpy2.context, None)
        self.assertEqual(res2, {"CANCELLED"})
        self.assertEqual(layouts2, [])
        self.assertEqual(running2, [])
        self.assertEqual(ended_opened, [{}])
        self.assertEqual((a2.mode, b2.mode), ("OBJECT", "EDIT"))
        self.assertIn("UnreadyA", reports2[0][1])

    def test_r3_must1_linked_duplicates_share_one_edit_owner(self):
        import json

        scene = SimpleNamespace(name="Scene")
        shared = SimpleNamespace(is_editmode=False, session_uid=500)
        dup_a = self._mesh("DupA", 21, "OBJECT", selected=True, data=shared)
        dup_b = self._mesh("DupA_Linked", 22, "OBJECT", selected=True, data=shared)
        layer = self._layer([dup_a, dup_b], active=dup_a, scene=scene)
        win, area, reg, sp = self._window_area(scene, layer)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=area, region=reg,
                                  space=sp, all_objects=[dup_a, dup_b])

        # (a) Both Alt+D duplicates in OBJECT mode: Blender enters Edit Mode on DupA while DupA_Linked stays OBJECT
        #     with data.is_editmode=True -> collapsed to ONE edit owner [DupA] before readiness/Layout.
        invoke, _uv, _ctx, _snap, layouts, running = self._compile_uv_stack(fake_bpy, confined=False)
        reports = []
        op = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["DupA", "DupA_Linked"]),
                             report=lambda k, m: reports.append((k, m)),
                             _end=lambda _ctx: None, _show=lambda *_a: None)
        res = invoke(op, fake_bpy.context, None)
        self.assertEqual(res, {"RUNNING_MODAL"}, reports)
        self.assertEqual((dup_a.mode, dup_b.mode, shared.is_editmode), ("EDIT", "OBJECT", True))
        self.assertEqual([o.name for o in layouts[-1].objects], ["DupA"])
        self.assertEqual(list(running[-1].opened_sessions.keys()), [dup_a.session_uid])

        # (b) DupA already in EDIT mode, DupA_Linked active in OBJECT mode, both requested:
        #     skips mode_set (avoids Blender's 'error changing modes'), collapses to [DupA], opens no new session.
        layer.objects.active = dup_b
        invoke2, _uv2, _ctx2, _snap2, layouts2, running2 = self._compile_uv_stack(fake_bpy, confined=False)
        reports2 = []
        op2 = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["DupA_Linked", "DupA"]),
                              report=lambda k, m: reports2.append((k, m)),
                              _end=lambda _ctx: None, _show=lambda *_a: None)
        res2 = invoke2(op2, fake_bpy.context, None)
        self.assertEqual(res2, {"RUNNING_MODAL"}, reports2)
        self.assertEqual([o.name for o in layouts2[-1].objects], ["DupA"])
        self.assertEqual(running2[-1].opened_sessions, {})
        self.assertEqual(dup_a.mode, "EDIT")

        # (c) Negative: DupA is editing OUTSIDE the request while only DupA_Linked is requested -> refused naming DupA.
        invoke3, _uv3, _ctx3, _snap3, layouts3, _running3 = self._compile_uv_stack(fake_bpy, confined=False)
        reports3 = []
        op3 = SimpleNamespace(spec=json.dumps({}), objects=json.dumps(["DupA_Linked"]),
                              report=lambda k, m: reports3.append((k, m)),
                              _end=lambda _ctx: None, _show=lambda *_a: None)
        res3 = invoke3(op3, fake_bpy.context, None)
        self.assertEqual(res3, {"CANCELLED"})
        self.assertEqual(layouts3, [])
        # The foreign-edit refusal naming exactly the owner (a substring check also took "DupA_Linked").
        from angelo_agent import uv_layout_refusals
        self.assertEqual(reports3, [({"ERROR"}, uv_layout_refusals.text(
            uv_layout_refusals.Refusal(uv_layout_refusals.OTHER_EDITING, name="DupA")))])
        self.assertEqual((dup_a.mode, dup_b.mode), ("EDIT", "OBJECT"))

    def test_r3_must2_bake_unwrap_preserves_local_view_via_host_origin(self):
        # Bake Maps Unwrap in Local View: bystander BakeB edits in another window (excluded from Local View, visible
        # globally). Host.origin() + card_host.context_of() must keep area/region/space_data across temp_override.
        scene = SimpleNamespace(name="Scene")
        bake_a = self._mesh("BakeA", 31, "OBJECT", local_visible=True, default_visible=True, selected=True)
        bake_b = self._mesh("BakeB", 32, "EDIT", local_visible=False, default_visible=True, selected=False)
        layer = self._layer([bake_a, bake_b], active=bake_a, scene=scene)
        win, area, region, space = self._window_area(scene, layer, local_view=True, win_ptr=111, area_ptr=222)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=area, region=region,
                                  space=space, all_objects=[bake_a, bake_b])
        invoke, _uv, _ctx, _snap, layouts, _running = self._compile_uv_stack(fake_bpy, confined=False)
        card = SimpleNamespace(held=SimpleNamespace(get=lambda n: bake_a if n == "BakeA" else None),
                               size=1024, error="", _version=0,
                               scene_scope=SimpleNamespace(layer_ref=lambda: layer))
        _watch, _host, seen_ctx, after_calls, _redraws = self._run_bake_unwrap(
            fake_bpy, invoke, card, "BakeA", win_ptr=111, area_ptr=222)
        self.assertEqual(card.error, "")
        self.assertEqual(len(layouts), 1)
        self.assertEqual(len(after_calls), 1)
        self.assertIs(seen_ctx[0]["area"], area)
        self.assertIs(seen_ctx[0]["region"], region)
        self.assertIs(seen_ctx[0]["space_data"], space)
        self.assertEqual((bake_a.mode, bake_b.mode), ("EDIT", "EDIT"))

        # When the window switched to another view layer (in Local View there), Unwrap must NOT leak that layer's
        # Local View into the card's launch layer LA: BakeB globally visible in LA must still be refused.
        other_layer = self._layer([bake_b], active=bake_b, scene=scene)
        bake_a2 = self._mesh("BakeA2", 33, "OBJECT", local_visible=True, default_visible=True, selected=True)
        la2 = self._layer([bake_a2, bake_b], active=bake_a2, scene=scene)
        win2, area2, reg2, sp2 = self._window_area(scene, other_layer, local_view=True, win_ptr=112, area_ptr=223)
        fake_bpy2 = self._fake_bpy(scene=scene, layer=other_layer, window=win2, area=area2, region=reg2,
                                   space=sp2, all_objects=[bake_a2, bake_b])
        invoke2, _uv2, _ctx2, _snap2, layouts2, _running2 = self._compile_uv_stack(fake_bpy2, confined=False)
        card2 = SimpleNamespace(held=SimpleNamespace(get=lambda n: bake_a2 if n == "BakeA2" else None),
                                size=1024, error="", _version=0,
                                scene_scope=SimpleNamespace(layer_ref=lambda: la2))
        _watch2, _host2, seen_ctx2, after2, _redraws2 = self._run_bake_unwrap(
            fake_bpy2, invoke2, card2, "BakeA2", win_ptr=112, area_ptr=223)
        self.assertIsNone(seen_ctx2[0]["space_data"])
        self.assertIn("BakeB", card2.error)
        self.assertEqual(layouts2, [])
        self.assertEqual(after2, [])

    def test_r3_must3_bake_unwrap_sculpt_mode_and_immediate_restore_on_failed_start(self):
        # (a) Bake Maps Unwrap from Sculpt Mode: keeps Blender's native SCULPT -> EDIT transition, runs readiness
        #     after entry, and _watch polls while mode == 'EDIT' then restores selection once back in OBJECT.
        scene = SimpleNamespace(name="Scene")
        sculpt_a = self._mesh("SculptA", 41, "SCULPT", selected=True)
        layer = self._layer([sculpt_a], active=sculpt_a, scene=scene)
        win, area, reg, sp = self._window_area(scene, layer, local_view=False, win_ptr=121, area_ptr=231)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=area, region=reg,
                                  space=sp, all_objects=[sculpt_a])
        invoke, _uv, _ctx, _snap, layouts, _running = self._compile_uv_stack(fake_bpy, confined=False)
        card = SimpleNamespace(held=SimpleNamespace(get=lambda n: sculpt_a if n == "SculptA" else None),
                               size=1024, error="", _version=0,
                               scene_scope=SimpleNamespace(layer_ref=lambda: layer))
        with self.subTest("sculpt_mode_entry"):
            watch_fn, host, _seen, after_calls, _redraws = self._run_bake_unwrap(
                fake_bpy, invoke, card, "SculptA", win_ptr=121, area_ptr=231)
            self.assertEqual(card.error, "")
            self.assertEqual(sculpt_a.mode, "EDIT")
            self.assertEqual(len(layouts), 1)
            self.assertEqual(len(after_calls), 1)
            self.assertEqual(watch_fn(card, host), 0.5)
            sculpt_a.mode, sculpt_a.data.is_editmode = "OBJECT", False
            self.assertIsNone(watch_fn(card, host))
            self.assertIsNone(card.unwrap_selection)

        # (b) Failed start (refusal on editing bystander): selection & active object restored IMMEDIATELY inside
        #     unwrap(), unwrap_selection cleared, redraw called, and NO _watch timer scheduled.
        with self.subTest("immediate_restore_on_failed_start"):
            prev_f = self._mesh("PrevF", 42, "OBJECT", selected=True)
            target_f = self._mesh("TargetF", 43, "OBJECT", selected=False)
            bystander_f = self._mesh("BystanderF", 44, "EDIT", selected=False)
            layer_f = self._layer([prev_f, target_f, bystander_f], active=prev_f, scene=scene)
            win_f, area_f, reg_f, sp_f = self._window_area(scene, layer_f, local_view=False, win_ptr=122, area_ptr=232)
            fake_bpy_f = self._fake_bpy(scene=scene, layer=layer_f, window=win_f, area=area_f, region=reg_f,
                                        space=sp_f, all_objects=[prev_f, target_f, bystander_f])
            invoke_f, _uv_f, _ctx_f, _snap_f, layouts_f, _run_f = self._compile_uv_stack(fake_bpy_f, confined=False)
            card_f = SimpleNamespace(held=SimpleNamespace(get=lambda n: target_f if n == "TargetF" else None),
                                     size=1024, error="", _version=0,
                                     scene_scope=SimpleNamespace(layer_ref=lambda: layer_f))
            _w_f, _h_f, _s_f, after_f, redraws_f = self._run_bake_unwrap(
                fake_bpy_f, invoke_f, card_f, "TargetF", win_ptr=122, area_ptr=232)
            self.assertIn("BystanderF", card_f.error)
            self.assertEqual(layouts_f, [])
            self.assertIs(layer_f.objects.active, prev_f)
            self.assertTrue(prev_f.selected)
            self.assertFalse(target_f.selected)
            self.assertEqual(after_f, [])
            self.assertIsNone(card_f.unwrap_selection)
            self.assertGreaterEqual(len(redraws_f), 1)
            self.assertGreaterEqual(card_f._version, 1)

        # (c) Failed start returning {"CANCELLED"} without raising still restores selection immediately, no _watch.
        with self.subTest("immediate_restore_on_silent_cancel"):
            card_c = SimpleNamespace(held=SimpleNamespace(get=lambda n: target_f if n == "TargetF" else None),
                                     size=1024, error="", _version=0,
                                     scene_scope=SimpleNamespace(layer_ref=lambda: layer_f))
            _w_c, _h_c, _s_c, after_c, _redraws_c = self._run_bake_unwrap(
                fake_bpy_f, invoke_f, card_c, "TargetF", win_ptr=122, area_ptr=232,
                override_uv_op=lambda **_kw: {"CANCELLED"})
            self.assertIs(layer_f.objects.active, prev_f)
            self.assertTrue(prev_f.selected)
            self.assertFalse(target_f.selected)
            self.assertEqual(after_c, [])
            self.assertIsNone(card_c.unwrap_selection)


    def _split_window(self, scene, layer, *, card_local, other_local, win_ptr=131, card_ptr=241, other_ptr=242):
        """A window split in two 3D views: the card's pane (``card_ptr``) and another, each in Local View or not."""
        win, card_area, card_region, card_space = self._window_area(
            scene, layer, local_view=card_local, win_ptr=win_ptr, area_ptr=card_ptr)
        _w, other_area, other_region, other_space = self._window_area(
            scene, layer, local_view=other_local, win_ptr=win_ptr, area_ptr=other_ptr)
        win.screen.areas = [other_area, card_area]   # Screen order never decides: the card's pane is asked first.
        return win, (card_area, card_region, card_space), (other_area, other_region, other_space)

    def _unwrap_in_split(self, *, card_local, other_local, target_in_local):
        scene = SimpleNamespace(name="Scene")
        target = self._mesh("NoUVs", 51, "OBJECT", local_visible=target_in_local, default_visible=True,
                            selected=True)
        isolated = self._mesh("Isolated", 52, "OBJECT", local_visible=True, default_visible=True, selected=False)
        layer = self._layer([target, isolated], active=target, scene=scene)
        win, card_pane, other_pane = self._split_window(scene, layer, card_local=card_local, other_local=other_local)
        fake_bpy = self._fake_bpy(scene=scene, layer=layer, window=win, area=card_pane[0], region=card_pane[1],
                                  space=card_pane[2], all_objects=[target, isolated])
        invoke, _uv, _ctx, _snap, layouts, _running = self._compile_uv_stack(fake_bpy, confined=False)
        card = SimpleNamespace(held=SimpleNamespace(get=lambda n: target if n == "NoUVs" else None),
                               size=1024, error="", _version=0, scene_scope=SimpleNamespace(layer_ref=lambda: layer))
        _watch, _host, seen, after_calls, _redraws = self._run_bake_unwrap(
            fake_bpy, invoke, card, "NoUVs", win_ptr=131, area_ptr=241)
        return card, seen, layouts, after_calls, card_pane, other_pane, target

    def test_final_bake_unwrap_runs_in_a_viewport_that_shows_the_target(self):
        # W-20 final review MUST: split view, the card's pane in Local View of another mesh, the target (no UVs) shown
        # by the other pane. Unwrap ran in the card's pane, where Smart Project skipped the target and Pack Islands
        # left a default map. It must run (preflight and the native steps alike) in the pane that shows the target.
        card, seen, layouts, after_calls, _card_pane, other_pane, target = self._unwrap_in_split(
            card_local=True, other_local=False, target_in_local=False)
        self.assertEqual(card.error, "")
        self.assertIs(seen[0]["area"], other_pane[0])
        self.assertIs(seen[0]["region"], other_pane[1])
        self.assertIs(seen[0]["space_data"], other_pane[2])
        self.assertEqual([o.name for o in layouts[0].objects], ["NoUVs"])
        self.assertEqual((target.mode, len(after_calls)), ("EDIT", 1))

    def test_final_bake_unwrap_keeps_the_cards_pane_when_it_shows_the_target(self):
        # Both panes show the target (it is in the card pane's Local View): the card's own pane, Local View kept.
        card, seen, layouts, after_calls, card_pane, _other_pane, _target = self._unwrap_in_split(
            card_local=True, other_local=False, target_in_local=True)
        self.assertEqual(card.error, "")
        self.assertIs(seen[0]["area"], card_pane[0])
        self.assertIs(seen[0]["space_data"], card_pane[2])
        self.assertEqual((len(layouts), len(after_calls)), (1, 1))
        # Only the other pane is in Local View, without the target: the card's pane still shows it.
        card, seen, layouts, _after, card_pane, _other_pane, _target = self._unwrap_in_split(
            card_local=False, other_local=True, target_in_local=False)
        self.assertEqual(card.error, "")
        self.assertIs(seen[0]["area"], card_pane[0])

    def test_final_bake_unwrap_falls_back_to_the_window_when_no_viewport_shows_the_target(self):
        # Both panes in Local View without the target: the parent's window-only context (Blender's window-wide
        # view, which no 3D view filters), the base behaviour.
        card, seen, layouts, after_calls, _card_pane, _other_pane, _target = self._unwrap_in_split(
            card_local=True, other_local=True, target_in_local=False)
        self.assertEqual(card.error, "")
        self.assertIsNone(seen[0]["area"])
        self.assertIsNone(seen[0]["space_data"])
        self.assertEqual((len(layouts), len(after_calls)), (1, 1))

    def test_final_cancelled_pack_is_a_refusal(self):
        # Pack Islands returning CANCELLED (no selected UVs: its 3D view skipped the mesh) was ignored, so the
        # layout finished over a default map. It must refuse, so Layout rolls back (the map it made included).
        from angelo_agent import uv_layout_refusals
        tree = ast.parse((ADDON / "uv_layout.py").read_text(encoding="utf-8"))
        pack_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "pack")
        for result, job in (({"CANCELLED"}, True), ({"CANCELLED"}, False), ({"FINISHED"}, True),
                            ({"FINISHED"}, False)):   # Invoked with confirm=False, Pack Islands runs exec: FINISHED.
            calls = []

            def pack_islands(*args, _result=result, **kwargs):
                calls.append((args, kwargs))
                return _result
            ns = {"bpy": SimpleNamespace(ops=SimpleNamespace(uv=SimpleNamespace(pack_islands=pack_islands))),
                  "uvm": SimpleNamespace(mip_margin=lambda *_a: 0.01, PACKERS={"FAST": "AABB"}),
                  "Refusal": uv_layout_refusals.Refusal, "NOTHING_PACKED": uv_layout_refusals.NOTHING_PACKED}
            exec(compile(ast.Module(body=[pack_fn], type_ignores=[]), "uv_layout.py", "exec"), ns)
            spec = {"rotate": True, "texture_size": 1024, "mips": 0, "packer": "FAST", "search": 0}
            step = {"scale": True, "merge": False}
            with self.subTest(result=result, job=job):
                if "CANCELLED" in result:
                    with self.assertRaises(uv_layout_refusals.Refusal) as caught:
                        ns["pack"](spec, step, job=job)
                    self.assertIs(caught.exception.template, uv_layout_refusals.NOTHING_PACKED)
                else:
                    ns["pack"](spec, step, job=job)
                self.assertEqual(len(calls), 1)

class CardScopeGuiBudget(unittest.TestCase):
    """W-20 final review NIT: the GUI suite's per-case waits and its manifest timeout are one budget."""

    def test_the_suite_timeout_is_the_cases_budget(self):
        from native_suite_manifest import SUITES
        tree = ast.parse((Path(__file__).with_name("test_blender_card_scope_gui.py")).read_text(encoding="utf-8"))
        values = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  for t in n.targets if isinstance(t, ast.Name) and t.id in ("ALLOWANCE", "CASES", "STARTUP")}
        allowance, cases = values["ALLOWANCE"], values["CASES"]
        self.assertEqual(set(allowance), set(cases))
        budget = values["STARTUP"] + sum(allowance[kind] * cases[kind] for kind in cases)
        suite = next(s for s in SUITES if s.script == "test_blender_card_scope_gui.py")
        self.assertEqual(suite.timeout, budget)

if __name__ == "__main__":
    unittest.main()
