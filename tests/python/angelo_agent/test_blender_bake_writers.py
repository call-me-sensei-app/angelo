# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's admission and recovery against real Blender jobs and a real Undo (BACKGROUND, factory process).

Run through ``run_native_suites.py --include test_blender_bake_writers`` or an isolated Angelo with --background
--factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>. Checked against doc/angelo/long_jobs.rst,
"Node maps" (admission waits; scratch image cleanup), 2.2.0 review r24's follow-ups:

* two-scene Undo: Undo goes back to a state where two scenes carry a texture set's record of one scratch image, one
  holding the original and the other a copy under the recorded name. The add-on's own Undo hook (job_ui, registered by
  enabling the add-on) removes the original and keeps the copy with its one reference, whichever scene comes first;
* idle: no preview job uses the document's depsgraph (``_angelo_jobs.document_previews``) and admission's busy check
  passes.

No worker is launched here: an operator called from Python (an Alembic import as a background job) refreshes the view
layer after it returns while its worker already runs, and background Blender has no other way to start one. Real
workers (scene thumbnails, started by an RNA call), the native query under them, the card and the runner's staging:
test_blender_bake_writers_gui.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import unittest
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
ARGUMENTS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
RECEIPT = Path(ARGUMENTS[0]) if ARGUMENTS else Path(os.environ["ANGELO_QA_DIR"]) / "bake-writers.json"
OUT = RECEIPT.parent.resolve()
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_DISABLE_KEYCHAIN="1")
from _bpy import _angelo_jobs, _angelo_undo  # noqa: E402
from angelo_agent import bake_maps_plan, bake_maps_scratch, bake_maps_steps as steps  # noqa: E402
from angelo_agent import bake_maps_writers  # noqa: E402
from angelo_agent import job_settings, ui  # noqa: E402

FACTS = {}


class UndoCases(unittest.TestCase):
    def tag(self, scene, notes):
        scene[job_settings.TAG] = json.dumps({"job": "qa", "values": {}, "extras": {steps.NOTES_KEY: notes}})

    def test_undo_into_two_tagged_scenes_removes_the_original_and_keeps_the_copy(self):
        for original_first in (True, False):
            with self.subTest(original_first=original_first):
                first, second = bpy.data.scenes.new("Undo A"), bpy.data.scenes.new("Undo B")
                holder, other = (first, second) if original_first else (second, first)
                image = steps.scratch_image((8, 8), [])
                record = bake_maps_scratch.scratch_record(image)
                uid = image.session_uid
                notes = dict(steps.new_notes(), images=[record])
                steps.hold_scratch(holder, notes)   # The set's own reference, installed as its runner does.
                self.assertEqual(holder[steps.SCRATCH_REFS][record[1]], image)
                image.name = "UndoOriginal"
                copy = image.copy()
                copy.name = record[0]   # Under the recorded name, in the other scene's reference.
                other[steps.SCRATCH_REFS] = {record[1]: copy}
                for scene in (holder, other):   # The same record on both, as a copy of the scene carries it.
                    self.tag(scene, notes)
                bpy.ops.ed.undo_push(message="Two tagged scenes")
                for scene in (first, second):   # Anything later; Undo goes back to the tagged state.
                    del scene[job_settings.TAG]
                bpy.ops.ed.undo_push(message="Tags gone")
                self.assertEqual(bpy.ops.ed.undo(), {"FINISHED"})
                first, second = bpy.data.scenes["Undo A"], bpy.data.scenes["Undo B"]
                holder, other = (first, second) if original_first else (second, first)
                FACTS["undo_%s" % ("original_first" if original_first else "copy_first")] = {
                    "images": sorted(image.name for image in bpy.data.images),
                    "tags": [job_settings.TAG in scene for scene in (first, second)]}
                self.assertEqual([job_settings.TAG in scene for scene in (first, second)], [False, False],
                                 "the Undo hook put both scenes back")
                self.assertFalse([image for image in bpy.data.images if image.session_uid == uid],
                                 "the scratch image itself was removed")
                kept = bpy.data.images.get(record[0])
                self.assertIsNotNone(kept, "the copy under the recorded name was kept")
                self.assertEqual(other[steps.SCRATCH_REFS][record[1]], kept, "the copy kept its reference")
                self.assertEqual(kept.users, 1, "its one reference is its only user")
                self.assertNotIn(record[1], holder.get(steps.SCRATCH_REFS, {}), "the set's own reference went")
                for scene in (first, second):
                    bpy.data.scenes.remove(scene)
                bpy.data.images.remove(kept)


class IdleCases(unittest.TestCase):
    def test_idle_no_preview_uses_the_documents_depsgraph_and_nothing_refuses(self):
        self.assertIs(_angelo_jobs.document_previews(), False)
        self.assertEqual(bake_maps_writers.writers(), ())
        bake_maps_plan.check_writers()


if __name__ == "__main__":
    ui._authentication.start = lambda *args, **kwargs: None
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)   # Registers job_ui's Undo hook.
    from angelo_agent import job_ui
    assert job_ui._undo_post in bpy.app.handlers.undo_post
    # Background Blender builds no Undo history; keep the document as a window does (as the headless host does).
    bpy.context.preferences.edit.use_global_undo = True
    assert _angelo_undo.keep_background_document()
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(UndoCases),
                                unittest.defaultTestLoader.loadTestsFromTestCase(IdleCases)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    RECEIPT.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "facts": FACTS, "blender": bpy.app.version_string}, indent=2, default=str) + "\n")
    print("RECEIPT " + RECEIPT.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Bake Maps writers failed; see the receipt and process log")
