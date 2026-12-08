# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scene's asset preview when no window or script ever evaluated that scene (BACKGROUND, factory process).

Run through ``run_native_suites.py --include test_blender_scene_preview_eval`` or an isolated Angelo with --background
--factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>.

A scene preview draws the scene's own depsgraph for its default render view layer. For a scene nothing has shown, that
graph was only allocated, its evaluated scene null, and drawing it crashed Blender (2.2.0 exposure sweep B10; upstream
Blender too). render_preview.cc's set-up (``scene_preview_depsgraph``) now evaluates such a graph on the main thread
before drawing, both for the job and for the synchronous render that background Blender takes here:

* a scene made in this file and never shown gets a preview, and its graph is evaluated with its camera;
* held out, a scene appended from another file and never shown, the same;
* a graph that was evaluated before is left as it is by the set-up (a preview worker may still be drawing it): the
  evaluated camera keeps its old place after the original moved;
* an agent's stage scene is never evaluated for a preview (its evaluations are released only by the add-on's check);
  its preview stays empty.

The job path (a thumbnail started in the running app) is test_blender_bake_writers_gui's scene thumbnail.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import unittest
from pathlib import Path

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"
ARGUMENTS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
RECEIPT = Path(ARGUMENTS[0]) if ARGUMENTS else Path(os.environ["ANGELO_QA_DIR"]) / "scene-preview-eval.json"
OUT = RECEIPT.parent.resolve()
OUT.mkdir(parents=True, exist_ok=True)

FACTS = {}


def camera_scene(name, location=(0.0, -6.0, 0.0)):
    scene = bpy.data.scenes.new(name)
    camera = bpy.data.objects.new(name + " Camera", bpy.data.cameras.new(name + " Camera"))
    camera.location, camera.rotation_euler = location, (1.5708, 0.0, 0.0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    cube = bpy.data.objects.new(name + " Cube", bpy.data.meshes.new(name + " Cube"))
    cube.data.from_pydata([(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1),
                           (-1, 1, 1)], [], [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3),
                                         (3, 7, 4, 0)])
    scene.collection.objects.link(cube)
    return scene


def preview_facts(scene):
    """The preview's size and whether anything was drawn into it."""
    preview = scene.preview
    size = tuple(preview.image_size) if preview is not None else (0, 0)
    pixels = list(preview.image_pixels_float) if preview is not None and size[0] else []
    return {"size": size, "drawn": any(value > 0.0 for value in pixels[3::4])}


class ScenePreviewCases(unittest.TestCase):
    def never_evaluated_gets_its_preview(self, scene, key):
        layer = scene.view_layers[0]
        self.assertIsNone(layer.depsgraph, "nothing has built this scene's graph yet")
        scene.asset_generate_preview()   # Background Blender: the synchronous render (ED_preview_icon_render).
        graph = layer.depsgraph
        self.assertIsNotNone(graph, "the preview's set-up made the scene's own graph")
        scene_eval = graph.scene_eval
        self.assertIsNotNone(scene_eval, "and evaluated it")
        self.assertEqual(scene_eval.camera.name, scene.camera.name)
        FACTS[key] = preview_facts(scene)
        self.assertGreater(FACTS[key]["size"][0], 0, "a preview image was made")
        self.assertTrue(FACTS[key]["drawn"], "the scene was drawn into it (needs_opengl: Workbench draws it)")

    def test_a_scene_this_file_made_and_never_showed(self):
        self.never_evaluated_gets_its_preview(camera_scene("Made Here"), "made_here")

    def test_held_out_a_scene_appended_from_another_file_and_never_shown(self):
        library = OUT / "scene-preview-library.blend"
        camera_scene("From Library")
        bpy.data.libraries.write(str(library), {bpy.data.scenes["From Library"]}, fake_user=True)
        bpy.data.scenes.remove(bpy.data.scenes["From Library"])
        with bpy.data.libraries.load(str(library), link=False) as (source, target):
            target.scenes = ["From Library"]
        self.never_evaluated_gets_its_preview(target.scenes[0], "appended")

    def test_an_agents_stage_scene_is_never_evaluated_for_a_preview(self):
        # A stage's evaluations are released only by the add-on's check of every link (BKE_angelo_stage_held):
        # a preview never evaluates one unchecked; it stays empty instead.
        scene = camera_scene("Stage Scene")
        scene["_angelo_program_stage"] = "qa-stage"
        scene.asset_generate_preview()
        # Nothing is even allocated for it (reading an unevaluated graph's scene would assert: review r34).
        self.assertIsNone(scene.view_layers[0].depsgraph, "a graph was made for the stage scene")
        FACTS["stage"] = preview_facts(scene)
        self.assertFalse(FACTS["stage"]["drawn"])

    def test_an_evaluated_graph_is_left_as_it_is(self):
        scene = camera_scene("Evaluated Before")
        layer = scene.view_layers[0]
        layer.update()
        before = tuple(layer.depsgraph.scene_eval.camera.location)
        scene.camera.location = (0.0, -9.0, 0.0)   # The original moves; its graph is not evaluated again here.
        scene.asset_generate_preview()
        self.assertEqual(tuple(layer.depsgraph.scene_eval.camera.location), before)
        FACTS["evaluated_before"] = preview_facts(scene)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ScenePreviewCases)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    RECEIPT.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "facts": FACTS, "blender": bpy.app.version_string}, indent=2, default=str) + "\n")
    print("RECEIPT " + RECEIPT.read_text())
    if not result.wasSuccessful():
        raise AssertionError("Scene previews of unevaluated scenes failed; see the receipt and process log")
