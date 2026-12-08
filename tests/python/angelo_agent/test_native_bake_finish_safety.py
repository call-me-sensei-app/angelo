# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mixed texture-bake results and verified recovery, with planted pixel buffers.

The runner, evidence and restoration code are real; no bake job or renderer runs.
``test_blender_bake_output_safety.py`` repeats the core cases with native images.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from array import array
import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

BEFORE = array("f", [0.0, 0.0, 0.0, 1.0])
AFTER = array("f", [1.0, 0.5, 0.0, 1.0])


class Pixels(list):
    def foreach_get(self, values):
        values[:] = array("f", self)

    def foreach_set(self, values):
        self[:] = values


class Image:
    def __init__(self, name, changed=False):
        self.name = name
        self.session_uid = suite_isolation.next_session_uid()
        self.angelo_pixel_revision, self.angelo_source_revision = int(changed), 0
        self.pixels = Pixels(AFTER if changed else BEFORE)
        self.updates = 0

    def update(self):
        self.updates += 1
        self.angelo_pixel_revision += 1


class BakeFinishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(sys.modules, {"bpy": ModuleType("bpy")}):
            cls.bakes = importlib.import_module("angelo_agent.job_bakes")
            cls.targets = importlib.import_module("angelo_agent.job_bake_targets")

    def runner(self, changed, *, restorable=True):
        runner = self.bakes.TextureBakeRunner.__new__(self.bakes.TextureBakeRunner)
        runner.images = [Image("Material%d" % index, wrote) for index, wrote in enumerate(changed)]
        runner.snapshots = [(image, BEFORE[:]) for image in runner.images] if restorable else []
        runner.destination_evidence = {   # Keyed as the native handoff is: destination_uid (32-bit session UID).
            self.targets.destination_uid(image): self.targets.DestinationWrite(
                self.targets.destination_revisions(image), wrote, False)
            for image, wrote in zip(runner.images, changed)
        }
        runner._outputs = lambda: []  # File naming is independent of the pixels under test.
        return runner

    def test_cleanup_before_a_runner_has_allocated_any_state(self):
        runner = self.bakes.TextureBakeRunner.__new__(self.bakes.TextureBakeRunner)
        runner.abandon()
        self.assertEqual(runner._finish(True), ("cancelled", "", {"note": self.bakes.NOT_PUBLISHED}))

    def evidence(self, runner):
        return self.targets.destination_results(runner.images, runner.destination_evidence)[0]

    def test_a_refused_image_keeps_the_change_and_every_other_image_goes_back(self):
        """A destination edited before a write belongs to the artist. Another job-owned write goes back."""
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                runner = self.runner([False, True])
                edited = runner.images[0]
                edited.pixels.foreach_set(AFTER)
                edited.update()
                runner.destination_evidence[self.targets.destination_uid(edited)] = self.targets.DestinationWrite((0, 0), False, True)
                status, reason, receipt = runner._finish(stopped)
                self.assertEqual(runner.images[0].pixels, list(AFTER), "the refused image keeps the person's change")
                self.assertEqual(runner.images[1].pixels, list(BEFORE), "what the bake wrote goes back")
                self.assertEqual(receipt["note"], self.bakes.PUT_BACK)
                self.assertEqual(status, "cancelled" if stopped else "failed")
                if not stopped:
                    self.assertEqual(reason, self.bakes.DESTINATION_CHANGED)

    def test_mixed_result_restores_every_image_before_discarding_backups(self):
        runner = self.runner([True, False])
        self.assertEqual(self.evidence(runner), [True, False])
        status, reason, receipt = runner._finish(False)
        self.assertEqual((status, reason, receipt["note"]),
                         ("failed", self.bakes.NOT_ALL_BAKED, self.bakes.PUT_BACK))
        self.assertTrue(all(image.pixels == list(BEFORE) for image in runner.images))
        self.assertEqual(runner.snapshots, [])

    def test_mixed_result_without_backups_reports_partial(self):
        runner = self.runner([True, False], restorable=False)
        self.assertEqual(runner._finish(False),
                         ("failed", self.bakes.NOT_ALL_BAKED, {"note": self.bakes.PARTIAL}))
        self.assertEqual(runner.images[0].pixels, list(AFTER))

    def test_missing_evidence_never_overwrites_pixels(self):
        runner = self.runner([True, False])
        runner.destination_evidence = None
        self.assertEqual(runner._finish(False)[2]["note"], self.bakes.PARTIAL)
        self.assertEqual(runner.images[0].pixels, list(AFTER))

    def test_wholly_untouched_images_are_not_written_back(self):
        runner = self.runner([False, False])
        self.assertEqual(runner._finish(False), ("failed", self.bakes.NOT_BAKED, {"note": self.bakes.NOT_PUBLISHED}))
        self.assertEqual([image.updates for image in runner.images], [0, 0])

    def test_success_retains_baked_pixels_and_releases_backups(self):
        runner = self.runner([True, True])
        self.assertEqual(runner._finish(False)[0], "done")
        self.assertTrue(all(image.pixels == list(AFTER) for image in runner.images))
        self.assertEqual(runner.snapshots, [])

    def test_cancel_and_native_failure_restore_pixels(self):
        for stopped, status in ((True, "cancelled"), (False, "failed")):
            with self.subTest(stopped=stopped):
                runner = self.runner([True, False])
                result = runner._finish(stopped)
                self.assertEqual((result[0], result[2]["note"]), (status, self.bakes.PUT_BACK))
                self.assertTrue(all(image.pixels == list(BEFORE) for image in runner.images))

    def test_native_input_refusal_survives_cancel_callback_and_preserves_edited_pixels(self):
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                runner = self.runner([True, True])
                runner.input_refusal = "Native input refusal"
                runner.images[0].update()  # A destination changed after a proven write.
                status, reason, receipt = runner._finish(stopped)
                self.assertEqual(status, "cancelled" if stopped else "failed")
                self.assertEqual(reason, "" if stopped else runner.input_refusal)
                self.assertEqual(receipt.get("error_code"), None if stopped else "STALE_REVISION")
                self.assertEqual(runner.images[0].pixels, list(AFTER))
                self.assertEqual(runner.images[1].pixels, list(BEFORE))

    def test_a_silent_write_failure_is_partial_on_failure_and_cancel(self):
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                runner = self.runner([True, False])
                runner.images[0].pixels.foreach_set = lambda values: None
                self.assertEqual(runner._finish(stopped)[2]["note"], self.bakes.PARTIAL)
                self.assertEqual(runner.images[0].pixels, list(AFTER))

    def test_one_image_restore_exception_does_not_abandon_other_images(self):
        for error in (ReferenceError, RuntimeError, ValueError):
            with self.subTest(error=error):
                runner = self.runner([True, True, False])

                def refuse(values):
                    raise error("image no longer accepts its pixels")

                runner.images[0].pixels.foreach_set = refuse
                self.assertEqual(runner._finish(False)[2]["note"], self.bakes.PARTIAL)
                self.assertEqual(runner.images[1].pixels, list(BEFORE))

    def test_resized_image_cannot_claim_to_restore_its_original_pixels(self):
        runner = self.runner([True, False])
        runner.images[0].pixels.extend(AFTER)
        self.assertEqual(runner._finish(False)[2]["note"], self.bakes.PARTIAL)
        self.assertEqual(len(runner.images[0].pixels), 8)

    def test_stop_during_sampling_does_not_restore_a_destination_only_edit(self):
        runner = self.runner([False, False])
        edited = runner.images[0]
        edited.pixels.foreach_set(AFTER)
        edited.update()
        self.assertEqual(runner._finish(True)[0], "cancelled")
        self.assertEqual(edited.pixels, list(AFTER))
        self.assertEqual([image.updates for image in runner.images], [1, 0])

    def test_rollback_checks_source_revision_even_when_pixels_still_match(self):
        runner = self.runner([True, True])
        runner.images[0].angelo_source_revision += 1
        self.assertEqual(runner._finish(True)[2]["note"], self.bakes.PARTIAL)
        self.assertEqual(runner.images[0].pixels, list(AFTER))
        self.assertEqual(runner.images[1].pixels, list(BEFORE))

    def test_abandon_restores_live_pixels_and_closes_the_watch_even_if_cleanup_raises(self):
        # The stand-in bpy stays installed: abandon() imports the lifecycle module itself, and leaving patch.dict
        # removes every module imported inside it.
        with patch.dict(sys.modules, {"bpy": ModuleType("bpy")}):
            self.abandon_case(importlib.import_module("angelo_agent.bake_maps_lifecycle"))

    def abandon_case(self, lifecycle):
        runner = self.runner([True, True])
        runner.scene, runner.identity, runner.watching_inputs = {}, "abandoned", True
        runner.overrides = Mock()
        runner._release = Mock(side_effect=RuntimeError("staging cleanup failed"))
        runner.images[0].update()
        evidence = runner.destination_evidence
        with patch.object(lifecycle, "destination_evidence", return_value=evidence), \
                patch.object(lifecycle, "_input_control", return_value=True) as native, \
                patch.dict(lifecycle._copy_restorers, {runner.identity: Mock()}):
            with self.assertRaisesRegex(RuntimeError, "staging cleanup failed"):
                runner.abandon()
            self.assertNotIn(runner.identity, lifecycle._copy_restorers)
            native.assert_called_with(runner.identity, "CLOSE")
        self.assertEqual(runner.images[0].pixels, list(AFTER))
        self.assertEqual(runner.images[1].pixels, list(BEFORE))
        runner.overrides.restore.assert_called_once()


class BakeOutputsTests(unittest.TestCase):
    """The real ``_outputs`` (the cases above stand it in): a bake with no output names what it wrote and checks no
    folder; one with an output checks its folder before Blender saves into it (the 2.0.0 cut's Mac GUI round on
    3fc1f94: the folder check ran for a bake without an output, whose staging is None, and failed every such job)."""

    @classmethod
    def setUpClass(cls):
        with patch.dict(sys.modules, {"bpy": ModuleType("bpy")}):
            cls.bakes = importlib.import_module("angelo_agent.job_bakes")   # The cases patch its own targets module.

    def outputs(self, runner, order=None):
        world = ModuleType("angelo_agent.action_world")
        world.image_id = lambda image: "img:" + image.name
        checked = []

        def check(path):   # The write check, recorded where it ran among the folder's verify and the saves.
            checked.append(path)
            if order is not None:
                order.append(("check", path))
            return path
        with patch.dict(sys.modules, {"angelo_agent.action_world": world}), \
                patch.object(self.bakes.targets, "is_tiled", lambda image: False), \
                patch.object(self.bakes.owned_paths, "require_writable", check):
            return runner._outputs(), checked

    def runner(self, output, staging):
        runner = self.bakes.TextureBakeRunner.__new__(self.bakes.TextureBakeRunner)
        runner.images, runner.request, runner.tiles = [Image("Baked", True)], {"bake_type": "NORMAL"}, {}
        runner.output, runner.staging = output, staging
        return runner

    def test_a_bake_without_an_output_lists_what_it_wrote_and_checks_no_folder(self):
        entries, checked = self.outputs(self.runner(None, None))
        self.assertEqual((entries, checked), ([{"image": "img:Baked", "name": "Baked", "map": "NORMAL"}], []))

    def test_a_bake_with_an_output_checks_its_folder_before_saving_into_it(self):
        order = []
        staging = type("Staging", (), {"path": Path("/staged"), "verify": lambda self: order.append("verify")})()
        image = Image("Baked", True)
        image.save = lambda filepath, save_copy: order.append(("save", filepath))
        runner = self.runner(Path("maps"), staging)
        runner.images = [image]
        with patch.object(self.bakes.targets, "copy_name", lambda image, taken: "Baked.png"):
            entries, checked = self.outputs(runner, order)
        self.assertEqual(checked, [Path("/staged")])
        self.assertEqual(order, [("check", Path("/staged")), "verify", ("save", str(Path("/staged") / "Baked.png"))])
        self.assertEqual(entries[0]["file"], "Baked.png")


if __name__ == "__main__":
    unittest.main()
