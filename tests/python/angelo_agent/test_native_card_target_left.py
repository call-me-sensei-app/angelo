# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's own reason for a target that left its scene comes before the generic one (R12 GUI red,
test_blender_look_card_scenes a_camera_no_longer_in_the_shot_refuses).

W-20 (6f3d26d5af1) made every launcher take its targets (``card_scene.Scope.take``) and refuse a scene-writing
action once one of them is only in another scene (``card_scene.refused`` -> ``Scope.check``: "“Camera” is not in the
scene"). That generic sentence came before the card's own, more specific one, which the card's action never reached:
Camera Look said "not in the scene" where its own check says the camera it was opened for is gone. ``refused`` now
asks the card first (``target_left(obj)``) and keeps the generic sentence for a card without one. These cases run the
real ``card_scene.refused`` and the real ``LookCard.target_left``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_scene  # noqa: E402
from angelo_agent.ui_text import iface_  # noqa: E402


class Scope:
    """``card_scene.Scope``'s problem and taken, for a launch that took ``taken`` (one by default) of which ``moved``
    left ``scene``."""

    def __init__(self, scene, moved, taken=None):
        self.scene, self._moved = scene, moved
        self._taken = taken if taken is not None else [moved]

    def taken(self):
        return list(self._taken)

    def problem(self):
        if self._moved is None:
            return None, None
        return iface_(card_scene.NOT_IN_SCENE, name=self._moved.name, scene=self.scene.name), self._moved

    def check(self):
        return self.problem()[0]


def card(scope, **extra):
    shot = scope.scene
    return SimpleNamespace(scene_actions=frozenset({"apply"}), scene_scope=scope, opened_scene=lambda: shot,
                           opened_window=0, error="", _version=0, **extra)


class TargetLeftTests(unittest.TestCase):
    def setUp(self):
        self.shot, self.camera = SimpleNamespace(name="Shot"), SimpleNamespace(name="Camera")
        self.other = SimpleNamespace(name="Other shot")
        self.window = SimpleNamespace(scene=self.shot)   # The card's window still shows its scene.
        self.host = SimpleNamespace(close=lambda how: None, window=lambda: self.window)

    def test_the_cards_own_reason_comes_first(self):
        asked = []
        own = card(Scope(self.shot, self.camera), target_left=lambda obj: asked.append(obj) or "its own reason")
        self.assertTrue(card_scene.refused(own, "apply", self.host))
        self.assertEqual((own.error, asked), ("its own reason", [self.camera]))

    def test_a_card_without_its_own_reason_keeps_the_generic_one(self):
        plain = card(Scope(self.shot, self.camera))
        self.assertTrue(card_scene.refused(plain, "apply", self.host))
        self.assertEqual(plain.error, iface_(card_scene.NOT_IN_SCENE, name="Camera", scene="Shot"))
        silent = card(Scope(self.shot, self.camera), target_left=lambda obj: None)   # None: no reason of its own.
        self.assertTrue(card_scene.refused(silent, "apply", self.host))
        self.assertEqual(silent.error, iface_(card_scene.NOT_IN_SCENE, name="Camera", scene="Shot"))

    def test_nothing_left_refuses_nothing(self):
        held = card(Scope(self.shot, None), target_left=lambda obj: self.fail("asked with nothing moved"))
        held_window = SimpleNamespace(scene=self.shot)
        self.assertFalse(card_scene.refused(held, "apply", SimpleNamespace(window=lambda: held_window)))

    def test_a_switched_window_keeps_the_reason_that_names_the_shot(self):
        # The camera left the shot AND the card's window shows another scene: the card's own "reopen" wording would
        # hide which shot it was opened for (review-tk-lookorder MUST), so the generic reason naming it stays.
        self.window.scene = self.other
        own = card(Scope(self.shot, self.camera), target_left=lambda obj: self.fail("asked though switched"))
        self.assertTrue(card_scene.refused(own, "apply", self.host))
        self.assertEqual(own.error, iface_(card_scene.NOT_IN_SCENE, name="Camera", scene="Shot"))

    def test_a_launch_with_more_targets_keeps_the_generic_reason(self):
        # Another taken target (here deleted: None) could be the real reason; the card's wording is for one target.
        own = card(Scope(self.shot, self.camera, taken=[self.camera, None]),
                   target_left=lambda obj: self.fail("asked with another target"))
        self.assertTrue(card_scene.refused(own, "apply", self.host))
        self.assertEqual(own.error, iface_(card_scene.NOT_IN_SCENE, name="Camera", scene="Shot"))

    def test_camera_look_says_its_camera_is_gone(self):
        from angelo_agent import look_card
        own = card(Scope(self.shot, self.camera), target_left=look_card.LookCard.target_left.__get__(object()))
        self.assertTrue(card_scene.refused(own, "apply", self.host))
        self.assertEqual(own.error, iface_(look_card.CAMERA_GONE))


if __name__ == "__main__":
    unittest.main()
