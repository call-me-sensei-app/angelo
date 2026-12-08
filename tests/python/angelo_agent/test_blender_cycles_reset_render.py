# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Cycles setting changed from Python reaches the next render of the same process with Persistent Data, whether it is
assigned or reset with ``property_unset`` (doc/angelo/render_engines.rst, "Cycles renders like Blender").

Run through ``run_native_suites.py --include test_blender_cycles_reset_render`` or an isolated Angelo with
--background --factory-startup --python-exit-code 1 --python <this file> -- <receipt.json>. Real Cycles CPU renders of
the factory scene at 96 pixels, Angelo's Final sampling (adaptive 0.01, automatic Min Samples, OpenImageDenoise), so
Stop Sooner When Denoising applies. One process, Persistent Data on, every render of the same frame, and nothing else
touches the scene between renders (output settings are set once before the first; pictures are saved to their own
files and read only after the last render, so no readback tags the scene or Main):

* off (never set), off again (the noise floor of a repeat render), then on: on differs from off;
* on, then ``property_unset``: the picture leaves on and is the off picture again (review r2: the reset left it on);
* on again, then assigned False: the same.

"Is the off picture" is within the repeat render's own difference plus a twentieth of on's; "leaves on" is at least
half of on's difference. The numbers are in the receipt. A build whose reset does not reach the render fails it
(cycles-parity-230 RECORD, negative control).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import unittest
from pathlib import Path

import bpy
import numpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use an isolated factory-startup background instance"

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cycles-reset-render-qa"))
RESULTS = {}
SIZE = 96


def setup():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.use_persistent_data = True
    settings = scene.render.image_settings
    settings.file_format = "OPEN_EXR"
    settings.color_depth = "32"
    cycles = scene.cycles
    cycles.device = "CPU"
    cycles.samples = 1024
    cycles.use_adaptive_sampling = True
    cycles.adaptive_threshold = 0.01
    cycles.adaptive_min_samples = 0
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.seed = 0
    for view_layer in scene.view_layers:
        view_layer.use_pass_z = False   # A pass read undenoised keeps the early stop out (doc: its conditions).
    return scene


def render(label):
    """One F12 render of the current frame, saved as its own EXR; nothing is read back yet."""
    result = bpy.ops.render.render()
    assert result == {"FINISHED"}, (label, result)
    path = OUT / f"{label}.exr"
    bpy.data.images["Render Result"].save_render(str(path))
    return path


def pixels(path):
    loaded = bpy.data.images.load(str(path), check_existing=False)
    try:
        values = numpy.empty(len(loaded.pixels), numpy.float32)
        loaded.pixels.foreach_get(values)
    finally:
        bpy.data.images.remove(loaded)
    return values.reshape(-1, 4)[:, :3]


def mean_abs(a, b):
    return float(numpy.mean(numpy.abs(a - b)))


class ResetReachesTheRender(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        OUT.mkdir(parents=True, exist_ok=True)
        cycles = setup().cycles
        assert not cycles.is_property_set("use_denoise_early_stop")
        paths = {"off": render("off"), "off_again": render("off_again")}
        cycles.use_denoise_early_stop = True
        paths["on"] = render("on")
        cycles.property_unset("use_denoise_early_stop")
        cls.reset_still_set = cycles.is_property_set("use_denoise_early_stop")
        paths["reset"] = render("reset")
        cycles.use_denoise_early_stop = True
        paths["on_again"] = render("on_again")
        cycles.use_denoise_early_stop = False
        paths["assigned_off"] = render("assigned_off")
        p = {label: pixels(path) for label, path in paths.items()}
        RESULTS.update(
            floor=mean_abs(p["off_again"], p["off"]), on_vs_off=mean_abs(p["on"], p["off"]),
            reset_vs_off=mean_abs(p["reset"], p["off"]), reset_vs_on=mean_abs(p["reset"], p["on"]),
            on_again_vs_off=mean_abs(p["on_again"], p["off"]), on_again_vs_reset=mean_abs(p["on_again"], p["reset"]),
            assigned_off_vs_off=mean_abs(p["assigned_off"], p["off"]),
            assigned_off_vs_on_again=mean_abs(p["assigned_off"], p["on_again"]))
        cls.same = RESULTS["floor"] + RESULTS["on_vs_off"] / 20

    def test_the_setting_changes_this_scene(self):
        self.assertGreater(RESULTS["on_vs_off"], 10 * RESULTS["floor"] + 1e-6, RESULTS)
        self.assertGreater(RESULTS["on_again_vs_reset"], RESULTS["on_vs_off"] / 2, RESULTS)

    def test_a_reset_reaches_the_next_render(self):
        self.assertFalse(self.reset_still_set)
        self.assertGreater(RESULTS["reset_vs_on"], RESULTS["on_vs_off"] / 2, RESULTS)
        self.assertLessEqual(RESULTS["reset_vs_off"], self.same, RESULTS)

    def test_an_assignment_reaches_the_next_render(self):
        self.assertGreater(RESULTS["assigned_off_vs_on_again"], RESULTS["on_vs_off"] / 2, RESULTS)
        self.assertLessEqual(RESULTS["assigned_off_vs_off"], self.same, RESULTS)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    receipt = Path(arguments[0]) if arguments else OUT / "cycles-reset-render.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ResetReachesTheRender))
    receipt.write_text(json.dumps({"success": result.wasSuccessful(), "tests": result.testsRun,
                                   "failures": [str(test) for test, _trace in result.failures],
                                   "errors": [str(test) for test, _trace in result.errors],
                                   "numbers": RESULTS, "blender": bpy.app.version_string}, indent=2) + "\n")
    print("RECEIPT " + receipt.read_text())
    if not result.wasSuccessful():
        raise AssertionError("A Cycles setting changed from Python did not reach the next render; see the receipt")
