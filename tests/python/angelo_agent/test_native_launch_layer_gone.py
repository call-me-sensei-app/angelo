# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's launch layer: deleted is refused, unknown is not "deleted" (R11 CI red, test_blender_decal_bake_audit).

W-20 r2 (ff3b8b7cbfb) refuses a card's action once its launch view layer is deleted, never acting in another layer.
``launch_view.layer_of`` is also None for a card without a launch scope while no window shows its scene, and every
caller read that None as "deleted": the Decals card's bake, in its own scene with another scene current, was refused
with "The view layer this was asked for is gone". ``launch_view.gone`` tells the two apart and ``launch_view.missing``
names the real reason; the decal bake, which takes its scene's layer that holds the host when none is given
(``decal_bake._Bake``), starts then. These cases run the real ``launch_view`` and ``decal_ui._bake``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core"
sys.path.insert(0, str(ADDON))

from angelo_agent import card_scene, launch_view  # noqa: E402
from angelo_agent.ui_text import iface_  # noqa: E402


def scene(name, *layers):
    found = SimpleNamespace(name=name, objects=[])
    found.view_layers = [SimpleNamespace(name=layer, id_data=found) for layer in layers]
    return found


def scoped(layer, own):
    """A card with a launch scope (``card_scene.Scope.bind``) whose launch layer is ``layer()``."""
    return SimpleNamespace(scene_scope=SimpleNamespace(layer_ref=layer, view_layer=lambda: "FALLBACK"),
                           opened_scene=lambda: own, opened_window=0, progress=lambda *_a: None)


def unscoped(own):
    """A card bound to its scene without a launch scope (``card_scene.bind`` with ``scene=``: a timer or a job)."""
    return SimpleNamespace(opened_scene=lambda: own, opened_window=0, progress=lambda *_a: None)


class GoneTests(unittest.TestCase):
    def test_only_a_deleted_launch_layer_is_gone(self):
        b = scene("Hangar", "View Layer", "Lit")
        lit = b.view_layers[1]
        self.assertFalse(launch_view.gone(scoped(lambda: lit, b)))
        self.assertTrue(launch_view.gone(scoped(lambda: None, b)))
        self.assertFalse(launch_view.gone(unscoped(b)))   # No launch layer to lose.
        self.assertFalse(launch_view.gone(None))

    def test_missing_names_the_real_reason(self):
        b = scene("Hangar", "View Layer", "Lit")
        self.assertEqual(launch_view.missing(scoped(lambda: None, b)), iface_(launch_view.LAYER_GONE))
        self.assertEqual(launch_view.missing(unscoped(b)), iface_(card_scene.NOT_SHOWN, scene="Hangar"))

    def test_a_scoped_card_keeps_its_live_launch_layer_whatever_the_window_shows(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer", "Lit")
        lit = b.view_layers[1]
        window = SimpleNamespace(scene=a, view_layer=a.view_layers[0])
        self.assertIs(launch_view.layer_of(scoped(lambda: lit, b), window), lit)
        self.assertIsNone(launch_view.layer_of(scoped(lambda: None, b), window))   # Never the scene's fallback.


class DecalBakeTests(unittest.TestCase):
    """The real ``decal_ui._bake`` up to its first step: a stand-in ``bake_steps`` refuses, naming the layer it was
    given, so the returned text says whether the bake started and where."""

    def bake(self, card, context_scene):
        tree = ast.parse((ADDON / "angelo_agent/decal_ui.py").read_text(encoding="utf-8"))
        bake_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_bake")

        class Refused(Exception):
            pass

        def bake_steps(_context, host, _size, scene_, layer, _window):
            raise Refused("STARTED %s %s" % (scene_.name, getattr(layer, "name", None)))
            yield   # A generator, as the real one is.

        window = SimpleNamespace(scene=context_scene, view_layer=context_scene.view_layers[0], as_pointer=lambda: 1)
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=window, window_manager=SimpleNamespace(windows=[window])),
                                   data=SimpleNamespace(objects=SimpleNamespace(get=lambda name: None)))
        ns = {"__name__": "angelo_agent.decal_ui", "__package__": "angelo_agent", "bpy": fake_bpy, "iface_": iface_,
              "GONE": "{host} gone", "RUNNING": "running", "FAILED": "failed: {error}", "_baking": {"steps": None},
              "_object": lambda host: host,
              "decal_bake": SimpleNamespace(bake_steps=bake_steps), "decal_spec": SimpleNamespace(Refused=Refused)}
        exec(compile(ast.Module(body=[bake_fn], type_ignores=[]), "decal_ui.py", "exec"), ns)
        fakes = {"angelo_agent.edit_tool_hold": SimpleNamespace(),
                 "angelo_agent.live_target": SimpleNamespace(window_ref=lambda w: (lambda: w),
                                                             scene_ref=lambda s: (lambda: s),
                                                             view_layer_ref=lambda layer: (lambda: layer)),
                 "angelo_agent.timer_jobs": SimpleNamespace(track=lambda steps: steps)}
        import angelo_agent
        with mock.patch.dict(sys.modules, fakes), \
                mock.patch.multiple(angelo_agent, create=True, **{k.split(".")[1]: v for k, v in fakes.items()}):
            return ns["_bake"](SimpleNamespace(name="Wing"), 512, card)

    def test_a_card_without_a_launch_bakes_in_its_own_scene_with_another_current(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer", "Lit")
        # No window shows B: the bake is given no layer and takes B's layer holding the host (decal_bake._Bake).
        self.assertEqual(self.bake(unscoped(b), a), "STARTED Hangar None")

    def test_a_scoped_card_bakes_in_its_live_launch_layer_with_another_scene_current(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer", "Lit")
        self.assertEqual(self.bake(scoped(lambda: b.view_layers[1], b), a), "STARTED Hangar Lit")

    def test_a_deleted_launch_layer_still_refuses_and_starts_nothing(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer")
        self.assertEqual(self.bake(scoped(lambda: None, b), a), iface_(launch_view.LAYER_GONE))


class DecalUnbakeTests(unittest.TestCase):
    """The real ``decal_ui._unbake``: with no launch layer known, Show Decals Again runs only from the card's own scene
    (Unbake shows decals again in the context's layer); from another scene it names the card's scene and changes
    nothing (R11 reds review, SHOULD-1: the host and decals linked into both scenes)."""

    def unbake(self, card, context_scene):
        tree = ast.parse((ADDON / "angelo_agent/decal_ui.py").read_text(encoding="utf-8"))
        wanted = {"_unbake", "_in_card_scene"}
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
        calls = []
        window = SimpleNamespace(scene=context_scene, view_layer=context_scene.view_layers[0])
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=window, scene=context_scene),
                                   ops=SimpleNamespace(ed=SimpleNamespace(undo_push=lambda **_kw: {'FINISHED'})))
        ns = {"__name__": "angelo_agent.decal_ui", "__package__": "angelo_agent", "bpy": fake_bpy, "iface_": iface_,
              "GONE": "{host} gone", "RUNNING": "running", "NOT_HERE": "{host} not here", "_baking": {"steps": None},
              "FAILED": "failed: {error}",
              "_object": lambda host: host, "decal_spec": SimpleNamespace(Refused=ValueError),
              "decal_bake": SimpleNamespace(unbake=lambda host, layer: calls.append(getattr(layer, "name", None)))}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "decal_ui.py", "exec"), ns)
        fakes = {"angelo_agent.live_target": SimpleNamespace(holds=lambda objects, host: True)}
        import angelo_agent
        with mock.patch.dict(sys.modules, fakes), mock.patch.object(angelo_agent, "live_target", fakes[
                "angelo_agent.live_target"], create=True):
            result = ns["_unbake"](SimpleNamespace(name="Wing"), card)
        return result, calls

    def test_from_another_scene_an_unscoped_card_names_its_scene_and_changes_nothing(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer", "Lit")
        result, calls = self.unbake(unscoped(b), a)
        self.assertEqual((result, calls), (iface_(card_scene.NOT_SHOWN, scene="Hangar"), []))

    def test_from_its_own_scene_an_unscoped_card_unbakes(self):
        b = scene("Hangar", "View Layer", "Lit")
        result, calls = self.unbake(unscoped(b), b)
        self.assertEqual((result, len(calls)), (None, 1))

    def test_a_deleted_launch_layer_refuses(self):
        a, b = scene("Scene", "View Layer"), scene("Hangar", "View Layer")
        result, calls = self.unbake(scoped(lambda: None, b), a)
        self.assertEqual((result, calls), (iface_(launch_view.LAYER_GONE), []))


if __name__ == "__main__":
    unittest.main()
