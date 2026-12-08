# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card shows and which scene its actions change (card_scene.py), on stand-ins. Covered: a card asked for
with no window binds nothing and behaves as before, and so does one asked for from a timer or a handler (the first
window as context with no area or region), unless it passes the scene its request belongs to or a launcher's scope;
placement puts the window it was asked from first, then windows showing its scene, then (a card holding no scene state) the rest; a card holding scene state never shows in a window
showing another scene and leaves the queue once its scene is gone; only a declared scene-writing action is refused,
and only while its window shows another scene (or none: the scene gone), with the scene named; every other action
(folding, menus, closing an erroring card) passes; a card without an error line closes; a declared method works as
a set does."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))

from angelo_agent import card_scene  # noqa: E402
from angelo_agent.ui_text import iface_  # noqa: E402


class Window:
    def __init__(self, pointer, scene):
        self.pointer, self.scene = pointer, scene

    def as_pointer(self):
        return self.pointer

    @property
    def session_uid(self):   # The same number: this branch keys by session number.
        return self.pointer

    def __repr__(self):
        return "Window(%d)" % self.pointer


class Host:
    def __init__(self, window):
        self._window, self.closed = window, None

    def window(self):
        return self._window

    def close(self, how="done"):
        self.closed = how


class Card:
    def __init__(self, actions=None, error=True):
        if actions is not None:
            self.scene_actions = actions
        if error:
            self.error, self._version = "", 0


def scene(name):
    return SimpleNamespace(name=name)


def bpy_with(window, context_scene=None, area=True):
    """A context: a person's event has its window and the area it came from; a timer or a handler has the first
    window and no area or region (``area=False``)."""
    return SimpleNamespace(context=SimpleNamespace(window=window, scene=context_scene,
                                                   area=object() if area and window else None, region=None))


class CardSceneTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = scene("Shot"), scene("Other shot")
        self.w1, self.w2, self.w3 = Window(1, self.b), Window(2, self.a), Window(3, self.a)

    def bind(self, card, window, area=True, scene=None):
        with mock.patch.dict(sys.modules, {"bpy": bpy_with(window, window.scene if window else None, area)}):
            if scene is None:
                card_scene.bind(card)
            else:
                card_scene.bind(card, scene)
        return card

    def test_a_timer_binds_nothing_from_its_context(self):
        """A timer runs with the first window as context (w1, showing another scene) and no area or region: the
        card never takes that window or its scene."""
        card = self.bind(Card({"apply"}), self.w1, area=False)
        self.assertIsNone(getattr(card, "opened_scene", None))
        self.assertEqual(card_scene.order(card, [self.w1, self.w2]), [self.w1, self.w2])   # As before: anywhere.

    def test_a_timer_passing_its_scene_binds_that_scene_and_no_window(self):
        card = self.bind(Card({"apply"}), self.w1, area=False, scene=self.a)
        self.assertIs(card.opened_scene(), self.a)
        self.assertIsNone(card.opened_window)
        every = [self.w1, self.w2, self.w3]
        self.assertEqual(card_scene.order(card, every), [self.w2, self.w3], "only windows showing its scene")
        plain = self.bind(Card(), self.w1, area=False, scene=self.a)
        self.assertEqual(card_scene.order(plain, every), [self.w2, self.w3, self.w1])
        self.assertIs(card_scene.scene(card, Host(self.w1)), None)   # Its scene writes: never the timer's window's.
        self.assertTrue(card_scene.refused(card, "apply", Host(self.w1)))
        self.assertFalse(card_scene.refused(card, "apply", Host(self.w2)))

    def test_an_explicit_scene_wins_over_a_persons_window(self):
        card = self.bind(Card({"apply"}), self.w1, scene=self.a)
        self.assertIs(card.opened_scene(), self.a)
        self.assertIsNone(card.opened_window)

    def test_a_launcher_binds_the_scene_it_resolved(self):
        """An operator run with ``temp_override(scene=A)`` in a window showing B: its launcher resolves every target
        in A (``card_scene.resolve``) and binds its card to A with no window (none shows A), whatever the window's
        selection (W-20; reviews of the sky star merge e1714b8b216 MUST-2, 1ec68e8969d MUST-1, r4/r5: Tension Map's
        Remove edited B's mesh from A). Held out: the window's own scene keeps the asking window; a card asked for
        with no scope binds the asking window's scene; a timer and a card's action bind as before."""
        def bound(window, context_scene, scope=None, area=True):
            with mock.patch.dict(sys.modules, {"bpy": bpy_with(window, context_scene, area)}):
                card = Card({"apply"})
                card_scene.bind(card, None, scope)
            return card
        declared = bound(self.w1, self.a, card_scene.Scope(self.a, None, self.w1))
        self.assertEqual((declared.opened_scene(), declared.opened_window), (self.a, None))
        self.assertEqual(card_scene.order(declared, [self.w1, self.w2, self.w3]), [self.w2, self.w3])
        self.assertTrue(card_scene.refused(declared, "apply", Host(self.w1)))
        self.assertFalse(card_scene.refused(declared, "apply", Host(self.w2)))
        unscoped = bound(self.w1, self.a)
        self.assertEqual((unscoped.opened_window, unscoped.opened_scene()), (1, self.b), "the asking window's")
        own = bound(self.w2, self.a, card_scene.Scope(self.a, None, self.w2))
        self.assertEqual((own.opened_window, own.opened_scene()), (2, self.a), "its own window kept")
        timer = bound(self.w1, self.a, area=False)
        self.assertIsNone(getattr(timer, "opened_scene", None), "a timer still binds nothing")
        with card_scene.asking(self.w2):
            acting = bound(self.w1, self.b, area=False)
        self.assertEqual((acting.opened_window, acting.opened_scene()), (2, self.a), "a card's action: its window")

    def test_a_scoped_card_binds_its_scene_when_no_persons_window_asks(self):
        """An operator run with INVOKE_SCREEN (no area or region): no window asks, and the launcher's scope binds its
        card to the scene it resolved, a card holding scene state or not (review of 8fbef3be9bb, MUST-1; W-20)."""
        with mock.patch.dict(sys.modules, {"bpy": bpy_with(self.w1, self.a, area=False)}):
            card, plain = Card({"apply"}), Card()
            card_scene.bind(card, None, card_scene.Scope(self.a, None, None))
            card_scene.bind(plain, None, card_scene.Scope(self.a, None, None))
        self.assertEqual((card.opened_scene(), card.opened_window), (self.a, None))
        self.assertIs(plain.opened_scene(), self.a)
        self.assertEqual(card_scene.order(card, [self.w1, self.w2, self.w3]), [self.w2, self.w3])
        self.assertTrue(card_scene.refused(card, "apply", Host(self.w1)))
        self.assertFalse(card_scene.refused(card, "apply", Host(self.w2)))

    def test_a_cards_action_asks_from_the_cards_window(self):
        with card_scene.asking(self.w2):
            card = self.bind(Card({"apply"}), self.w1, area=False)   # The card host's context: no area.
        self.assertEqual((card.opened_window, card.opened_scene()), (2, self.a))
        after = self.bind(Card({"apply"}), self.w1, area=False)
        self.assertIsNone(getattr(after, "opened_scene", None), "the asking ended with the action")

    def test_a_scene_holding_card_whose_scene_is_gone_shows_nowhere(self):
        holding, plain = self.bind(Card({"apply"}), self.w2), self.bind(Card(), self.w2)
        holding.opened_scene = plain.opened_scene = lambda: None
        every = [self.w1, self.w2, self.w3]
        self.assertEqual(card_scene.order(holding, every), [], "not even the window it was asked from")
        self.assertEqual(card_scene.order(plain, every), [self.w2, self.w1, self.w3])

    def test_no_window_binds_nothing_and_behaves_as_before(self):
        card = self.bind(Card({"apply"}), None)
        self.assertIsNone(getattr(card, "opened_scene", None))
        self.assertEqual(card_scene.order(card, [self.w1, self.w2]), [self.w1, self.w2])
        with mock.patch.dict(sys.modules, {"bpy": bpy_with(None, self.a)}):
            self.assertIs(card_scene.scene(card, Host(self.w1)), self.b)   # Its window's, as before.
            self.assertIs(card_scene.scene_of(card), self.a)               # The context's.
        self.assertFalse(card_scene.refused(card, "apply", Host(self.w1)))
        self.assertTrue(card_scene.can_show(card, None))

    def test_binds_once(self):
        card = self.bind(Card(), self.w2)
        self.bind(card, self.w1)
        self.assertIs(card.opened_scene(), self.a)
        self.assertEqual(card.opened_window, 2)

    def test_placement_opener_first_then_its_scene_then_the_rest(self):
        holding, plain = self.bind(Card({"apply"}), self.w2), self.bind(Card(), self.w2)
        every = [self.w1, self.w3, self.w2]
        self.assertEqual(card_scene.order(holding, every), [self.w2, self.w3])
        self.assertEqual(card_scene.order(plain, every), [self.w2, self.w3, self.w1])
        self.w2.scene = self.b   # The opener switched away: its scene's other window, nothing else for scene state.
        self.assertEqual(card_scene.order(holding, every), [self.w3])
        self.assertEqual(card_scene.order(plain, every), [self.w3, self.w1, self.w2])
        self.w3.scene = self.b   # No window shows it: a card holding scene state waits.
        self.assertEqual(card_scene.order(holding, every), [])
        self.w2.scene = self.a   # Switched back: it shows there.
        self.assertEqual(card_scene.order(holding, every), [self.w2])

    def test_gone_scene_leaves_the_queue_only_for_scene_state(self):
        holding, plain = self.bind(Card({"apply"}), self.w2), self.bind(Card(), self.w2)
        self.assertTrue(card_scene.can_show(holding, None))
        holding.opened_scene = plain.opened_scene = lambda: None
        self.assertFalse(card_scene.can_show(holding, None))
        self.assertTrue(card_scene.can_show(plain, None))
        self.assertTrue(card_scene.refused(holding, "apply", Host(self.w2)))
        self.assertEqual(holding.error, iface_(card_scene.SCENE_GONE))

    def test_a_bound_window_that_closed_leaves_the_queue(self):
        card = self.bind(Card(), self.w2)
        card.bound_window, card.window_pointer = True, 9
        manager = SimpleNamespace(windows=[self.w1, self.w2])
        with mock.patch.object(card_scene.live_windows, "find", lambda wm, pointer: None):
            self.assertFalse(card_scene.can_show(card, manager))

    def test_only_scene_writes_are_refused_and_only_away_from_its_scene(self):
        card, host = self.bind(Card({"apply"}), self.w2), Host(self.w2)
        self.assertFalse(card_scene.refused(card, "apply", host))   # Its window shows its scene.
        self.assertIs(card_scene.scene(card, host), self.a)
        self.w2.scene = self.b
        for local in ("collapse", "preset_open", "field", "close", "dismiss"):
            self.assertFalse(card_scene.refused(card, local, host), local)
        self.assertTrue(card_scene.refused(card, "apply", host))
        self.assertEqual(card.error, iface_(card_scene.SCENE_CHANGED, scene="Shot"))
        self.assertEqual(card._version, 1)
        self.assertIsNone(card_scene.scene(card, host))
        self.assertIs(card_scene.scene_of(card), self.a)   # Its own scene, for a poll or a close.
        self.assertFalse(card_scene.refused(card, "close", host))   # An erroring card still closes.
        self.assertIsNone(host.closed)

    def test_a_card_without_an_error_line_closes(self):
        card, host = self.bind(Card({"apply"}, error=False), self.w2), Host(self.w1)
        self.assertTrue(card_scene.refused(card, "apply", host))
        self.assertEqual(host.closed, "lost")

    def test_a_card_holding_no_scene_state_is_never_refused(self):
        card, host = self.bind(Card(), self.w2), Host(self.w1)
        self.assertFalse(card_scene.holds_scene(card))
        self.assertFalse(card_scene.refused(card, "apply", host))

    def test_a_declared_method(self):
        card = self.bind(Card(lambda action: action.startswith("write")), self.w2)
        self.w2.scene = self.b
        self.assertTrue(card_scene.refused(card, "write_wind", Host(self.w2)))
        self.assertFalse(card_scene.refused(card, "fold", Host(self.w2)))

    def test_scope_layer_rebinds_across_undo_redo_but_not_deletion_or_replacement(self):
        """A Blender ViewLayer reconstructed in place by Undo/Redo rebinds on Scope, while real deletion or a
        non-undo replacement with a namesake still returns None."""
        SceneType = type("Scene", (), {"__module__": "bpy.types"})
        LayerType = type("ViewLayer", (), {"__module__": "bpy.types"})

        class Layers(list):
            def get(self, name):
                return next((item for item in self if item.name == name), None)

        def make_layer(owner, name, lifetime):
            item = LayerType()
            item.id_data, item.name, item.angelo_lifetime = owner, name, lifetime
            return item

        sc = SceneType()
        sc.name, sc.session_uid = "Shot", 77
        first = make_layer(sc, "ViewLayer", 101)
        sc.view_layers = Layers([first])
        fake_bpy = SimpleNamespace(data=SimpleNamespace(scenes=[sc]))
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            scope = card_scene.Scope(sc, first)
            self.assertIs(scope.layer_ref(), first)
            # Undo reconstructs the live layer (new runtime lifetime, same name).
            card_scene.before_history()
            rebuilt = make_layer(sc, "ViewLayer", 102)
            sc.view_layers[:] = [rebuilt]
            card_scene.after_history()
            self.assertIs(scope.layer_ref(), rebuilt)
            # Rename before Redo: before_history captures the live name and rebinds to it.
            rebuilt.name = "Renamed"
            card_scene.before_history()
            redone = make_layer(sc, "Renamed", 103)
            sc.view_layers[:] = [redone]
            card_scene.after_history()
            self.assertIs(scope.layer_ref(), redone)
            # Non-undo replacement with a namesake (no history hooks): stays None.
            replaced = make_layer(sc, "Renamed", 104)
            sc.view_layers[:] = [replaced]
            self.assertIsNone(scope.layer_ref())
            # A later undo must not revive a layer that was already gone before history ran.
            card_scene.before_history()
            sc.view_layers[:] = [make_layer(sc, "Renamed", 105)]
            card_scene.after_history()
            self.assertIsNone(scope.layer_ref())
            # Real deletion during Undo (layer absent after history): stays None even if later recreated.
            live = make_layer(sc, "Temp", 201)
            sc.view_layers[:] = [live]
            scope2 = card_scene.Scope(sc, live)
            card_scene.before_history()
            sc.view_layers[:] = []
            card_scene.after_history()
            self.assertIsNone(scope2.layer_ref())
            sc.view_layers[:] = [make_layer(sc, "Temp", 202)]
            self.assertIsNone(scope2.layer_ref())


if __name__ == "__main__":
    unittest.main()
