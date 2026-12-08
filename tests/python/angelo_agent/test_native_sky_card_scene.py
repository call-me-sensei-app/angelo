# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun writes only the scene card_host lets it write (``card_scene``), without Blender.

Review of e1714b8b216 (the native sky star merged onto the 2.2.0 candidate), MUST-2: the operator gave the card's
preview ``context.scene`` while ``card_scene.bind`` recorded the window's scene, so under a scene override the host
placed and permitted the card for one scene while Apply, Add Key and Take Off wrote another. ``card_scene.bind`` now
binds the context's scene (every card); here, the card's own guard against a preview of another scene. Contract:
doc/angelo/sky_atmosphere.rst, "The card"; doc/angelo/ui_kit.rst, "Which window a card shows in".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime as dt
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import card_scene, sky_card  # noqa: E402
from test_native_card_identity import swap_modules  # noqa: E402

TODAY = dt.date(2026, 6, 21)


def scene(name):
    return SimpleNamespace(name=name)


class Host:
    def __init__(self, shown):
        self.shown, self.closed = shown, []

    def window(self):
        return SimpleNamespace(scene=self.shown)

    def redraw(self):
        pass

    def close(self, how="done"):
        self.closed.append(how)


class BindingTests(unittest.TestCase):
    def test_sky_and_sun_is_bound_by_card_scene_never_by_hand(self):
        # The class fix lives in card_scene.resolve (test_native_card_scene_resolver: every launcher goes through it);
        # the operator binds the scene its scope resolved, never one of its own, so the two can never disagree.
        source = (ROOT / "scripts/addons_core/angelo_agent/sky_ui.py").read_text(encoding="utf-8")
        self.assertNotIn("card_host.request(card, scene=", source)
        self.assertIn("scope = card_scene.resolve(context)", source)
        self.assertIn("scene = scope.scene", source)
        self.assertIn("current=scene.frame_current, scene=scene), scope=scope)", source)


class WritesOnlyItsSceneTests(unittest.TestCase):
    def setUp(self):
        self.applied = []
        system = SimpleNamespace(apply=lambda s, request, today=None: self.applied.append(("apply", s)) or {},
                                 clear=lambda s: self.applied.append(("clear", s)) or {})
        bpy = SimpleNamespace(ops=SimpleNamespace(ed=SimpleNamespace(undo_push=lambda **_k: None)))
        swap_modules(self, {"bpy": bpy, "angelo_agent.sky_system": system})
        self.enterContext(mock.patch.object(sys.modules["angelo_agent"], "sky_system", system, create=True))

    def card(self, previewed, bound):
        card = sky_card.SkyCard(today=TODAY)
        card.live = SimpleNamespace(scene_of=lambda: previewed, stop=lambda: None)
        if bound is not None:
            card.opened_scene, card.opened_window = (lambda: bound), None
        return card

    def test_every_scene_action_is_refused_while_the_window_shows_another_scene(self):
        a, b = scene("A"), scene("B")
        for action in sorted(sky_card.SkyCard.scene_actions):
            with self.subTest(action=action):
                card = self.card(a, a)
                self.assertTrue(card_scene.refused(card, action, Host(b)))
                self.assertIn("A", card.error)
                self.assertFalse(card_scene.refused(self.card(a, a), action, Host(a)))

    def test_a_preview_of_another_scene_than_the_bound_one_writes_nothing(self):
        a, b = scene("A"), scene("B")
        for clear, key in ((False, False), (False, True), (True, False)):
            with self.subTest(clear=clear, key=key):
                card = self.card(a, b)
                card._apply(Host(b), clear, key=key)
                self.assertEqual(self.applied, [])
                self.assertIn("B", card.error)

    def test_the_bound_scene_is_written(self):
        a = scene("A")
        card = self.card(a, a)
        card._apply(Host(a), False, key=True)
        card._apply(Host(a), True)
        self.assertEqual(self.applied, [("apply", a), ("clear", a)])

    def test_invoked_with_no_asking_window_then_switched_writes_only_its_scene(self):
        # Review of 8fbef3be9bb, MUST-1: Sky and Sun invoked with INVOKE_SCREEN (no area or region) in scene A, its
        # window then switched to B. Bound to A (card_scene.resolve), it is placed only where A shows; Apply, Key at
        # Frame and Take Off are refused while its window shows B, and with A shown again Apply writes A.
        from test_native_card_scene import Window, bpy_with
        a, b = scene("A"), scene("B")
        window = Window(1, a)
        card = self.card(a, None)
        with mock.patch.dict(sys.modules, {"bpy": bpy_with(window, a, area=False)}):
            card_scene.bind(card, None, card_scene.Scope(a, None, window))
        self.assertIs(card.opened_scene(), a)
        self.assertEqual(card_scene.order(card, [Window(2, b), window]), [window])
        window.scene = b
        for action in sorted(sky_card.SkyCard.scene_actions):
            self.assertTrue(card_scene.refused(card, action, Host(b)), action)
        window.scene = a
        self.assertFalse(card_scene.refused(card, "apply", Host(a)))
        card._apply(Host(a), False)
        self.assertEqual(self.applied, [("apply", a)])

    def test_an_unbound_card_writes_the_scene_it_previews(self):
        a = scene("A")
        self.card(a, None)._apply(Host(scene("B")), False)
        self.assertEqual(self.applied, [("apply", a)])


if __name__ == "__main__":
    unittest.main()
