# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun card's live preview without Blender (``sky_preview``, split from test_native_light_sky_cards by the
500-line rule): shown once per choice, waited on while choices change, put back on close, and never kept as history
(the scene's ``MARK`` and ``settle`` after an Undo, a Redo or a file load: break-it review of ab463e585ef, SHOULD-3).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime
import json
import sys
import types
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import sky_card, sky_preview, sky_world_keys  # noqa: E402  (sky_world_keys: no bpy at import)
from test_native_light_sky_cards import TODAY  # noqa: E402
from test_native_look_card import Host  # noqa: E402


class FakeScene(dict):
    """A scene's custom properties (``scene[MARK]``), its name and its session id (``ID.session_uid``)."""
    _next = [100]

    def __init__(self, name="Scene"):
        super().__init__()
        self.name = name
        self._next[0] += 1
        self.session_uid = self._next[0]


class PreviewTests(unittest.TestCase):
    """LS-3: the sky shows live while the card is open; closing without Apply puts back what was there."""

    def setUp(self):
        import angelo_agent
        self.calls, self.refusal_checks = [], []
        self.applied_shown, self.picked, self.refused = True, False, None
        fake = types.SimpleNamespace(apply=lambda scene, request, today=None: self.calls.append(("apply", request)),
                                     clear=lambda scene: self.calls.append(("clear",)),
                                     facts=lambda scene: {"applied": self.applied_shown},
                                     chosen=lambda scene: self.picked, state=lambda scene: {"request": {}},
                                     refusal=lambda scene, removing=False: (
                                         self.refusal_checks.append(removing), self.refused)[1],
                                     settle_clips=lambda: self.calls.append(("settle_clips",)))
        for patch in (mock.patch.dict(sys.modules, {"angelo_agent.sky_system": fake}),
                      mock.patch.object(angelo_agent, "sky_system", fake, create=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def preview(self, applied=None, request=None):
        preview = sky_preview.Preview(applied, TODAY)
        scene = FakeScene()
        preview._scene = lambda: scene
        preview.request_of = lambda: request
        return preview

    def test_shown_once_per_choice_and_cleared_on_close(self):
        request = {"place": {"city": "Lisbon"}, "date": "2026-06-21", "moment": "SUNSET"}
        preview = self.preview(request=request)
        preview.show()
        preview.show()   # The same choices: nothing to do.
        self.assertEqual(self.calls, [("apply", request)])
        preview.restore()
        self.assertEqual(self.calls[-1], ("clear",))
        preview.restore()   # Once only.
        self.assertEqual(len(self.calls), 2)

    def test_a_sky_that_was_on_comes_back(self):
        before = {"place": {"city": "Tokyo"}, "date": "2026-12-21", "moment": "SUNRISE"}
        preview = self.preview(applied=before, request={"place": {"city": "Lisbon"}, "date": "2026-06-21"})
        preview.show()
        preview.restore()
        self.assertEqual(self.calls[-1], ("apply", before))

    def test_nothing_to_restore_without_a_preview_or_after_apply(self):
        self.preview().restore()   # An invalid request never previewed: the scene was never changed.
        preview = self.preview(request={"place": {"city": "Lisbon"}, "date": "2026-06-21"})
        preview.show()
        preview.stop()   # Apply: its result stays.
        preview.restore()
        self.assertEqual(len(self.calls), 1)

    def test_changes_wait_for_the_last_one(self):
        timers = []
        host = types.SimpleNamespace(after=lambda seconds, function: timers.append(function))
        preview = self.preview(request={"place": {"city": "Lisbon"}, "date": "2026-06-21"})
        preview.host = host
        preview.changed()
        preview.changed()
        self.assertEqual(len(timers), 1)   # One timer, pushed back by each change.
        self.assertGreater(timers[0](), 0)   # Not yet: the wait is still running.
        preview.due = 0.0
        self.assertIsNone(timers[0]())
        self.assertEqual(len(self.calls), 1)

    def started(self, applied, window_scene):
        """A card opened (``Preview.start``) while the window shows ``window_scene``."""
        preview = sky_preview.Preview(applied, TODAY)
        shown = {"scene": window_scene}
        host = types.SimpleNamespace(window=lambda: types.SimpleNamespace(scene=shown["scene"]),
                                     after=lambda seconds, function: None)
        bpy = types.SimpleNamespace(context=types.SimpleNamespace(scene=window_scene),
                                    data=types.SimpleNamespace(scenes=[window_scene]))
        patch = mock.patch.dict(sys.modules, {"bpy": bpy})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(sky_preview._LIVE.clear)
        preview.start(host, lambda: None)
        return preview, shown, bpy

    def test_the_card_stays_on_the_scene_it_opened_on(self):
        """Review of d8fad66c626, MUST-3: the window switched scene with the card open; Apply acts where it opened.
        Review of b84e839c987: held by the scene's session id, so a rename keeps it and a deleted scene is none (no
        other scene stands in)."""
        first, second = FakeScene("First"), FakeScene("Second")
        preview, shown, bpy = self.started(None, first)
        bpy.data.scenes.append(second)
        shown["scene"] = second
        self.assertIs(preview.scene_of(), first)
        first.name, second.name = "Second", "First"   # Renamed, even to each other's names.
        self.assertIs(preview.scene_of(), first)
        bpy.data.scenes.remove(first)
        self.assertIsNone(preview.scene_of())

    def test_cancel_leaves_a_world_picked_over_the_sky(self):
        """Review of d8fad66c626, MUST-2: the scene shows a World picked after the sky went on; Cancel takes the
        preview off (Take Off), never the old sky back."""
        before = {"place": {"city": "Tokyo"}, "date": "2026-12-21"}
        for shows_sky, picked, expected in ((True, False, ("apply", before)), (False, False, ("clear",)),
                                            (True, True, ("clear",))):   # Picked while the preview was on.
            self.calls.clear()
            self.applied_shown, self.picked = shows_sky, picked
            preview, _shown, _bpy = self.started(before, FakeScene())
            preview.request_of = lambda: {"place": {"city": "Lisbon"}, "date": "2026-06-21"}
            preview.show()
            preview.restore()
            self.assertEqual(self.calls[-1], expected)

    def test_a_save_and_a_settle_give_back_a_stretch_no_scene_needs(self):
        sky_preview.saving()
        with mock.patch.dict(sys.modules, {"bpy": types.SimpleNamespace(data=types.SimpleNamespace(scenes=[]))}):
            sky_preview._settle()
        self.assertEqual(self.calls, [("settle_clips",), ("settle_clips",)])

    def test_the_card_previews_a_still_sky(self):
        card = sky_card.SkyCard(today=TODAY, frames=(1, 96))
        card.act("through", None, Host())
        self.assertIn("animate", card.request())
        self.assertNotIn("animate", card.preview_request())   # Never keys the World.
        card.place.text = "Atlantis"
        self.assertIsNone(card.preview_request())

    def test_refusal_and_put_back_use_the_sky_system_seam_without_bpy(self):
        """0079: put_back and Preview.refusal go through sky_system, never importing bpy or sky_nodes on host Python,
        and sky_world_keys imports cleanly without bpy."""
        before = {"place": {"city": "Tokyo"}, "date": "2026-12-21"}
        request = {"place": {"city": "Lisbon"}, "date": "2026-06-21"}
        self.assertNotIn("bpy", sys.modules)
        self.assertNotIn("angelo_agent.sky_nodes", sys.modules)
        preview = self.preview(applied=before, request=request)
        preview.show()
        self.refused = "world holds animation"
        self.assertEqual(preview.refusal(), "world holds animation")
        self.assertEqual(self.refusal_checks[-1], False)   # Putting back an earlier sky: not removing the World.
        self.picked = True
        self.assertEqual(preview.refusal(), "world holds animation")
        self.assertEqual(self.refusal_checks[-1], True)    # Picked World over the sky: clearing would remove it.
        self.assertEqual(sky_preview.put_back(FakeScene(), None, TODAY), "world holds animation")
        self.assertEqual(self.calls, [("apply", request)])   # Kept: clear was not called.
        self.assertEqual(sky_world_keys.WIND_DRIFT_PROP, "angelo_wind_drift")
        self.assertEqual(sky_world_keys.OWNER, "_angelo_sky_owner")
        self.assertNotIn("angelo_agent.sky_nodes", sys.modules)

    def test_world_keys_id_tokens_use_bindings_and_uid_never_name(self):
        """Task Q r2: bound IDs fingerprint by role (rename-invariant) and other IDs by type/session_uid/library."""
        self.assertNotIn("bpy", sys.modules)
        scene = types.SimpleNamespace(name="Scene", id_type="SCENE", session_uid=10, library=None)
        world = types.SimpleNamespace(name="Angelo Sky", id_type="WORLD", session_uid=11, library=None)
        other_scene = types.SimpleNamespace(name="Scene", id_type="SCENE", session_uid=12, library=None)
        other_same_name = types.SimpleNamespace(name="Scene", id_type="SCENE", session_uid=13, library=None)
        bindings = (("owner", scene), ("world", world))
        self.assertIsNone(sky_world_keys._id_token(None, bindings))
        before = (sky_world_keys._id_token(scene, bindings), sky_world_keys._id_token(world, bindings))
        self.assertEqual(before, (("bound", "owner"), ("bound", "world")))
        scene.name, world.name = "Renamed Scene", "Renamed Sky"
        self.assertEqual((sky_world_keys._id_token(scene, bindings), sky_world_keys._id_token(world, bindings)), before)
        other_tok = sky_world_keys._id_token(other_scene, bindings)
        self.assertNotEqual(other_tok, before[0])   # Retargeting to another Scene is detected even if names match.
        other_scene.name = "Also Renamed"
        self.assertEqual(sky_world_keys._id_token(other_scene, bindings), other_tok)
        self.assertNotEqual(sky_world_keys._id_token(other_same_name, bindings), other_tok)


class HistoryTests(PreviewTests):
    """SHOULD-3: a state recorded while the preview was on never brings the preview back."""

    def preview(self, applied=None, request=None, scene=None):
        preview = super().preview(applied, request)
        self.scene = scene or FakeScene()
        preview._scene = lambda: self.scene
        preview.scene = self.scene.session_uid
        return preview

    def test_a_shown_preview_marks_the_scene_with_what_to_put_back(self):
        before = {"place": {"city": "Tokyo"}, "date": "2026-12-21", "moment": "SUNRISE"}
        preview = self.preview(applied=before, request={"place": {"city": "Oslo"}, "date": "2026-06-21"})
        preview.show()
        self.assertEqual(json.loads(self.scene[sky_preview.MARK]), {"applied": before, "today": TODAY.isoformat()})
        self.assertTrue(sky_preview.MARK.startswith("_"))   # Hidden from Scene > Custom Properties.
        preview.stop()   # Apply: its own result is no preview.
        self.assertNotIn(sky_preview.MARK, self.scene)
        preview = self.preview(request={"place": {"city": "Oslo"}, "date": "2026-06-21"})
        preview.show()
        preview.restore()   # Cancel: put back, unmarked.
        self.assertNotIn(sky_preview.MARK, self.scene)

    def test_a_marked_state_with_no_card_open_gets_what_it_had_back(self):
        for applied, call in ((None, ("clear",)), ({"place": {"city": "Tokyo"}, "date": "2026-12-21"},
                                                    ("apply", {"place": {"city": "Tokyo"}, "date": "2026-12-21"}))):
            self.calls.clear()
            scene = FakeScene()
            scene[sky_preview.MARK] = json.dumps({"applied": applied})   # Ctrl+Z after Apply came back to this.
            sky_preview.settle([scene, FakeScene("Other")])
            self.assertEqual(self.calls, [call])
            self.assertNotIn(sky_preview.MARK, scene)

    def test_a_request_with_no_date_is_put_back_for_the_cards_day(self):
        days = []
        fake = types.SimpleNamespace(apply=lambda scene, request, today=None: days.append(today),
                                     clear=lambda scene: None, chosen=lambda scene: False,
                                     state=lambda scene: {"request": {}})
        import angelo_agent
        with mock.patch.object(angelo_agent, "sky_system", fake, create=True), \
                mock.patch.dict(sys.modules, {"angelo_agent.sky_system": fake}):
            scene = FakeScene()
            scene[sky_preview.MARK] = json.dumps({"applied": {"place": {"city": "Tokyo"}, "moment": "NOON"},
                                                  "today": "2026-12-21"})
            sky_preview.settle([scene])
        self.assertEqual(days, [datetime.date(2026, 12, 21)])

    def test_the_settle_timer_survives_a_file_load(self):
        """SHOULD-3 of the 79212a9d35a review: a load drops non-persistent timers before load_post, which left
        ``_PENDING`` set for the session. The timer is persistent, and once it ran the next state settles again."""
        registered = []
        bpy = types.SimpleNamespace(app=types.SimpleNamespace(timers=types.SimpleNamespace(
            register=lambda function, **options: registered.append(options))))
        self.addCleanup(sky_preview._PENDING.__setitem__, 0, False)
        sky_preview._PENDING[0] = False
        with mock.patch.dict(sys.modules, {"bpy": bpy}):
            sky_preview.reloaded()   # undo_post
            sky_preview.reloaded()   # load_post in the same tick: one settle pending, not two.
            self.assertEqual(registered, [{"first_interval": 0.0, "persistent": True}])
            with mock.patch.object(sky_preview, "settle", lambda scenes: None):
                bpy.data = types.SimpleNamespace(scenes=[])
                sky_preview._settle()
            sky_preview.reloaded()
        self.assertEqual(len(registered), 2)

    def test_with_the_card_open_its_choices_show_again(self):
        self.addCleanup(sky_preview._LIVE.clear)
        for marked in (True, False):   # A state with some preview, and one from before any.
            timers = []   # A card of its own each time: one card's waiting timer is shared, so it schedules once.
            preview = self.preview(request={"place": {"city": "Oslo"}, "date": "2026-06-21"})
            preview.host = types.SimpleNamespace(after=lambda seconds, function, timers=timers: timers.append(function))
            sky_preview._LIVE[self.scene.session_uid] = preview
            preview.shown = "shown"
            if marked:
                self.scene[sky_preview.MARK] = json.dumps({"applied": None})
            else:
                self.scene.pop(sky_preview.MARK, None)
            sky_preview.settle([self.scene])
            self.assertIsNone(preview.shown)
            self.assertEqual(len(timers), 1)
            self.assertEqual(self.calls, [])   # Nothing put back: the card shows its choices.


if __name__ == "__main__":
    unittest.main()
