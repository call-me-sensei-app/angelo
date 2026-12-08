# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``sky`` wrapped operation's cost declaration (``light_sky_ops.WRAPPED_OPS``, ``input_bound=None``) measured on
this machine (doc/angelo/wrapped_ops.rst, "A measured bound"; doc/angelo/sky_atmosphere.rst, "Keys").

The worst a request may be: ``sky_keys.MAX_KEYS`` keys a day apart with every value changing, so its samples fill
``sky_keys.MAX_SAMPLES`` (the request the declaration states as its constant ceiling), with haze, whose volume reach
reads every object's bounding box: the one part of the work that grows with the scene. Applied through the operator
(``bpy.ops.angelo.sky(request=...)``) to scenes of 2, 2,000 and 20,000 objects; each size one untimed warm-up and
``wrapped_op_budget.MIN_TRIALS`` timed trials on a scene with no sky (taken off between trials, untimed), then as many
replacing the keyed sky already on (its ownership walk and keys cleared). Checked: the timeline holds exactly
``MAX_SAMPLES`` samples and the nearest-rank p95 of every size, either way, fits ``TURN_BUDGET_S``; the growth from 2
to 20,000 objects is reported.
Every trial is reported (sky-keys-bound.json under ANGELO_QA_DIR) with the machine: the trials of each platform the
suite runs on (a Linux lane VM, Mac 1's queue, the candidate's Windows build in the release-wide measurement) are what
``bound_from_timings`` takes together.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import platform
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import sky_keys, sky_looks, sky_star, sky_system, wrapped_op_budget as budget  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or ".")


class Report:
    """The suite's report (sky-keys-bound.json): checks, details and facts. Its own, so this suite imports no scene
    helper that can make GPU-drawn scenes (test_native_suite_opengl): it renders nothing."""

    def __init__(self, name):
        self.name = name
        self.data = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}

    def check(self, name, passed, detail=""):
        self.data["checks"][name] = bool(passed)
        self.data["details"][name] = detail

    def fact(self, name, value):
        self.data["facts"][name] = value

    def finish(self):
        failed = [name for name, passed in self.data["checks"].items() if not passed]
        complete = self.data["phase"] == "complete" and not self.data.get("error")   # As the runner judges it.
        self.data.update(failed_checks=failed, success=bool(self.data["checks"]) and not failed and complete)
        (OUT / self.name).write_text(json.dumps(self.data, indent=1, default=float), encoding="utf-8")
        return self.data["success"]


REPORT = Report("sky-keys-bound.json")
SIZES = (2, 2000, 20000)   # Objects in the scene.
# Keys 100 frames apart: each span wants a sample every frame, so the budget fills to exactly MAX_SAMPLES (keys 10
# apart could hold only 4,991: review of 48dc622a515). Checked from the curve written.
WORST = {"place": {"city": "Cape Town"}, "date": "2026-12-01", "haze": "HAZY",
         "keys": [{"frame": 1 + 100 * i, "date": "2026-%02d-%02d" % (1 + i // 28 % 12, 1 + i % 28),
                   "time": "%02d:00" % (i % 24), "look": sky_looks.LOOK_ORDER[i % 10],
                   "star": sky_star.STAR_ORDER[i % 6], "wind": float(i % 7)} for i in range(sky_keys.MAX_KEYS)]}


def scene_of(objects):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    mesh = bpy.data.meshes.new("Box")
    mesh.from_pydata([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (0, 2)], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    for index in range(objects):
        obj = bpy.data.objects.new("Box.%05d" % index, mesh)
        obj.location = ((index % 200) * 3.0, (index // 200) * 3.0, 0.0)
        scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return scene


def trial(scene, request, take_off=True):
    """Seconds of one Apply through the operator (what the agent's call runs); the sky taken off after it (untimed)
    unless ``take_off`` is False: the next Apply then replaces a keyed sky (its ownership walk, its keys cleared)."""
    start = time.perf_counter()
    result = bpy.ops.angelo.sky("EXEC_DEFAULT", request=request)
    elapsed = time.perf_counter() - start
    if result != {"FINISHED"}:
        raise RuntimeError("sky refused: %s" % result)
    if take_off:
        sky_system.clear(scene)
    return elapsed


def samples_written(scene):
    """Keys on the sky's sun elevation curve: every sample the timeline holds."""
    from angelo_agent import sky_nodes
    from angelo_agent.anim_channels import channelbag
    bag = channelbag(scene.world.node_tree)
    curve = bag.fcurves.find('nodes["%s"].sun_elevation' % sky_nodes.SKY_NODE) if bag is not None else None
    return len(curve.keyframe_points) if curve is not None else 0


def main():
    try:
        from angelo_agent import sky_ui   # The add-on is not enabled in a factory-startup background run.
        if not hasattr(bpy.types, "ANGELO_OT_sky"):
            sky_ui.register()
        request = json.dumps(WORST)
        timings, over = {}, {}
        for objects in SIZES:
            scene = scene_of(objects)
            trial(scene, request)   # Warm-up, untimed.
            timings[objects] = [trial(scene, request) for _ in range(budget.MIN_TRIALS)]
            trial(scene, request, take_off=False)   # A keyed sky on: each trial below replaces it.
            if objects == SIZES[0]:
                written = samples_written(scene)
                REPORT.check("the_budget_is_full", written == sky_keys.MAX_SAMPLES,
                             "%d samples written, MAX_SAMPLES %d" % (written, sky_keys.MAX_SAMPLES))
            over[objects] = [trial(scene, request, take_off=False) for _ in range(budget.MIN_TRIALS)]
            sky_system.clear(scene)
        p95 = {objects: max(budget.p95(timings[objects]), budget.p95(over[objects])) for objects in SIZES}
        REPORT.fact("trials_s", {str(k): [round(t, 4) for t in v] for k, v in timings.items()})
        REPORT.fact("trials_over_a_keyed_sky_s", {str(k): [round(t, 4) for t in v] for k, v in over.items()})
        REPORT.fact("p95_fresh_s", {str(k): round(budget.p95(v), 4) for k, v in timings.items()})
        REPORT.fact("p95_over_a_keyed_sky_s", {str(k): round(budget.p95(v), 4) for k, v in over.items()})
        REPORT.fact("p95_s", {str(k): round(v, 4) for k, v in p95.items()})
        REPORT.fact("machine", {"system": platform.system(), "machine": platform.machine(), "cpus": os.cpu_count(),
                                "blender": bpy.app.version_string})
        REPORT.check("every_size_fits_the_turn_budget", all(v <= budget.TURN_BUDGET_S for v in p95.values()),
                     "p95 %s s, budget %s s" % (p95, budget.TURN_BUDGET_S))
        # The growth with the scene is reported, never judged: the contract is the turn budget, and a shared machine's
        # load moves the difference between sizes as much as the code does (2.6 s at load 30, 1.7 s idle).
        REPORT.fact("p95_growth_s", round(p95[SIZES[-1]] - p95[SIZES[0]], 4))
        REPORT.data["phase"] = "complete"
    except Exception:
        REPORT.data["error"] = traceback.format_exc()
    success = REPORT.finish()
    print("ANGELO_SKY_KEYS_BOUND", "PASS" if success else "FAIL", json.dumps(REPORT.data["facts"].get("p95_s")))
    sys.exit(0 if success else 1)


main()
